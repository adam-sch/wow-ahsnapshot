"""Share snapshots between PCs through a common folder (network share, NAS, synced drive).

Each gaming PC runs `push`, which writes every snapshot in its game file to the shared
folder as its own small file:

    <sync dir>/<Realm>_<Faction>_<epoch>.json.gz

One file per snapshot means PCs never overwrite or conflict with each other, and
re-pushing is harmless (existing files are left alone). The analysis PC runs `import`,
which reads new files from the folder into its local SQLite database.

A PC without Python can instead drop its whole game file into the folder's `raw`
subfolder as `<PC>_<account>.lua` (tools/windows/ahs-upload.ps1 does this on a schedule).
`import` splits each new or changed raw file into per-snapshot files, then imports them.
"""

from __future__ import annotations

import gzip
import json
import os
import re
import socket
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from . import store

FORMAT = 1
SUFFIX = ".json.gz"
RAW_DIR = "raw"
CONFIG_PATH = Path(__file__).resolve().parent.parent / "ahs_config.json"


# --------------------------------------------------------------------------- config

def load_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def sync_dir(override: str | None = None) -> Path | None:
    """Shared folder: --to/--from argument, else AHS_SYNC_DIR, else `ahs.py config --sync-dir`."""
    value = override or os.environ.get("AHS_SYNC_DIR") or load_config().get("sync_dir")
    return Path(value) if value else None


def folder_problem(folder: Path) -> str | None:
    """None if the shared folder can be used, else a short reason it can't."""
    try:
        if folder.is_dir():
            return None
        return "folder not found"
    except OSError as exc:
        if getattr(exc, "winerror", None) in (1326, 5, 86, 1219):
            # bad/missing credentials, access denied, wrong password, conflicting sign-in
            return ("Windows has no working sign-in for this share. Open the share in File Explorer, "
                    "sign in, and tick 'Remember my credentials'.")
        return exc.strerror or str(exc)


# --------------------------------------------------------------------------- push

def snapshot_filename(snap: dict) -> str:
    def clean(text: str) -> str:
        return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-") or "unknown"
    return f"{clean(snap.get('realm') or '?')}_{clean(snap.get('faction') or 'none')}_{int(snap['t'])}{SUFFIX}"


@dataclass
class PushResult:
    source: Path
    written: int = 0
    already_there: int = 0
    outdated: int = 0
    newest: int | None = None   # epoch of the newest snapshot in the game file


def push_file(saved_vars: Path, dest: Path, machine: str | None = None,
              account: str | None = None) -> PushResult:
    snapshots, names = store.read_saved_variables(saved_vars)
    return _push(snapshots, names, dest, PushResult(saved_vars), machine or socket.gethostname(),
                 account or saved_vars.parent.parent.name)


def _push(snapshots: list[dict], names: dict, dest: Path, result: PushResult, machine: str,
          account: str) -> PushResult:
    for snap in snapshots:
        result.newest = max(result.newest or 0, int(snap["t"]))
        if (snap.get("kv") or 1) < store.MIN_KEY_VERSION:
            result.outdated += 1
            continue
        target = dest / snapshot_filename(snap)
        if target.exists():
            result.already_there += 1
            continue
        keys = [str(k) for k in (snap.get("items") or {})]
        payload = {
            "format": FORMAT,
            "machine": machine,
            "account": account,
            "snapshot": snap,
            "names": {k: names[k] for k in keys if k in names},
        }
        # write to a temp name, then rename: a half-copied file is never visible as a snapshot
        tmp = target.with_name(target.name + f".{machine}.tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump(payload, f, separators=(",", ":"))
        os.replace(tmp, target)
        result.written += 1
    return result


def push_database(conn: sqlite3.Connection, dest: Path, machine: str | None = None) -> PushResult:
    """Write every snapshot in a local database to the shared folder.

    For moving history to the shared folder from a PC whose game file no longer holds it
    (the addon keeps only its newest snapshots). Snapshot ids match the original push,
    so snapshots already in the folder are left alone.
    """
    names = {r["key"]: {"n": r["name"], "q": r["quality"], "v": r["vendor"]}
             for r in conn.execute("SELECT key, name, quality, vendor FROM items "
                                   "WHERE name IS NOT NULL OR vendor IS NOT NULL")}
    snapshots = []
    for s in conn.execute("SELECT * FROM snapshots ORDER BY ts"):
        realm_raw, faction = s["id"].rsplit("|", 2)[:2]
        snap = {"kv": 3, "t": s["ts"], "tz": s["tz_offset"], "realm": realm_raw, "faction": faction,
                "auctions": s["auctions"], "noBuyout": s["no_buyout"]}
        if s["house_src"] == "addon":
            snap["house"] = s["house"]
        cols = s.keys()
        if "pending_no_info" in cols and s["pending_no_info"] is not None:
            snap["pendingNoInfo"] = s["pending_no_info"]
        if "closed_after" in cols and s["closed_after"] is not None:
            snap["closedAfter"] = s["closed_after"]
        snap["items"] = {r["key"]: ",".join(str(r[f]) for f in store.PRICE_FIELDS) for r in conn.execute(
            "SELECT * FROM prices WHERE snapshot_id = ?", (s["id"],))}
        listings: dict[str, list[str]] = {}
        # through prices: listings is indexed by (key, snapshot_id), prices by (snapshot_id, key)
        for r in conn.execute("SELECT l.key, l.price, l.band FROM prices p JOIN listings l"
                              " ON l.key = p.key AND l.snapshot_id = p.snapshot_id"
                              " WHERE p.snapshot_id = ? ORDER BY l.key, l.rowid", (s["id"],)):
            listings.setdefault(r["key"], []).append(f"{r['price']}:{'' if r['band'] is None else r['band']}")
        if listings:
            snap["listings"] = {k: ",".join(v) for k, v in listings.items()}
        snapshots.append(snap)
    return _push(snapshots, names, dest, PushResult(Path(str(conn.execute("PRAGMA database_list").fetchone()[2]))),
                 machine or socket.gethostname(), "database")


# --------------------------------------------------------------------------- raw drops

@dataclass
class RawResult:
    files: int = 0
    changed: int = 0
    written: int = 0
    errors: list[str] = field(default_factory=list)


def split_raw_files(conn: sqlite3.Connection, folder: Path) -> RawResult:
    """Turn new or changed game files in <folder>/raw into per-snapshot files in <folder>."""
    conn.executescript(SYNC_SCHEMA)
    result = RawResult()
    raw = folder / RAW_DIR
    if not raw.is_dir():
        return result
    for path in sorted(raw.glob("*.lua")):
        result.files += 1
        st = path.stat()
        stamp = f"{st.st_size}:{int(st.st_mtime)}"
        name = f"{RAW_DIR}/{path.name}"
        row = conn.execute("SELECT status FROM synced_files WHERE name = ?", (name,)).fetchone()
        if row and row[0] == stamp:
            continue
        result.changed += 1
        machine, _, account = path.stem.partition("_")
        try:
            r = push_file(path, folder, machine=machine or path.stem, account=account or "?")
        except (OSError, ValueError) as exc:  # half-copied or unreadable: retried next time
            result.errors.append(f"{name}: {exc}")
            continue
        result.written += r.written
        with conn:
            conn.execute("INSERT OR REPLACE INTO synced_files(name, status) VALUES (?, ?)", (name, stamp))
    return result


# --------------------------------------------------------------------------- import

SYNC_SCHEMA = """
CREATE TABLE IF NOT EXISTS synced_files (
    name     TEXT PRIMARY KEY,
    status   TEXT NOT NULL
);
"""


@dataclass
class SyncImportResult:
    folder: Path
    files: int = 0
    new_files: int = 0
    imported: int = 0
    skipped: int = 0     # snapshot already in the database (e.g. imported from the local game file)
    outdated: int = 0
    prices: int = 0
    errors: list[str] = field(default_factory=list)


def import_folder(conn: sqlite3.Connection, folder: Path) -> SyncImportResult:
    conn.executescript(SYNC_SCHEMA)
    result = SyncImportResult(folder)
    seen = {r[0] for r in conn.execute("SELECT name FROM synced_files")}
    for path in sorted(folder.glob("*" + SUFFIX)):
        result.files += 1
        if path.name in seen:
            continue
        result.new_files += 1
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                payload = json.load(f)
            snap = payload["snapshot"]
        except (OSError, ValueError, KeyError) as exc:
            result.errors.append(f"{path.name}: {exc}")  # not recorded, so it's retried next time
            continue
        with conn:
            store.upsert_names(conn, payload.get("names") or {})
            source = f"{payload.get('machine', '?')}:{path.name}"
            status, n = store.import_snapshot(conn, snap, source)
            conn.execute("INSERT INTO synced_files(name, status) VALUES (?, ?)", (path.name, status))
        setattr(result, status, getattr(result, status) + 1)
        result.prices += n
    if result.imported:
        store.infer_houses(conn)
    return result
