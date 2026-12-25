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

`push` also keeps <sync dir>/dist current: the addon and the uploader script from this
checkout's last commit, with a manifest of SHA-256 hashes. The uploader on each gaming PC
reads it and updates the installed addon and itself when they differ.
"""

from __future__ import annotations

import glob
import gzip
import hashlib
import json
import os
import re
import socket
import sqlite3
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import store

FORMAT = 1
SUFFIX = ".json.gz"
RAW_DIR = "raw"
FAILED = "unreadable "            # before the stamp of a raw file that could not be read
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
    trades: list[str] = field(default_factory=list)   # the file's trade records; the raw import stores them
    fates: list[str] = field(default_factory=list)    # likewise, what became of your auctions


def push_file(saved_vars: Path, dest: Path, machine: str | None = None,
              account: str | None = None) -> PushResult:
    game = store.read_game_file(saved_vars)
    return _push(game.snapshots, game.names, dest, PushResult(saved_vars, trades=game.trades, fates=game.fates),
                 machine or socket.gethostname(), account or saved_vars.parent.parent.name)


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
    trades: int = 0      # new trade records, stored straight in the database
    errors: list[str] = field(default_factory=list)


def has_new(conn: sqlite3.Connection, folder: Path) -> bool:
    """Has a game file or a snapshot arrived that has not been read yet? Reads no file's contents. A file that
    could not be read counts as old here, or every check would start an import; the hourly import retries it."""
    conn.executescript(SYNC_SCHEMA)
    seen = dict(conn.execute("SELECT name, status FROM synced_files"))
    for path in (folder / RAW_DIR).glob("*.lua"):
        st = path.stat()
        stamp = f"{st.st_size}:{int(st.st_mtime)}"
        if seen.get(f"{RAW_DIR}/{path.name}") not in (stamp, FAILED + stamp):
            return True
    return any(path.name not in seen and path.stat().st_mtime > time.time() - 600 for path in folder.glob("*" + SUFFIX))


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
            with conn:
                conn.execute("INSERT OR REPLACE INTO synced_files(name, status) VALUES (?, ?)", (name, FAILED + stamp))
            continue
        result.written += r.written
        result.trades += store.import_trades(conn, r.trades)
        store.import_fates(conn, r.fates)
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


# --------------------------------------------------------------------------- dist

DIST_DIR = "dist"
DIST_FORMAT = 1
MANIFEST = "manifest.json"
REPO_ROOT = Path(__file__).resolve().parents[2]
ADDON_FOLDER = "AHSnapshot"
ADDON_SRC = f"addon/{ADDON_FOLDER}"
UPLOADER = "ahs-upload.ps1"
UPLOADER_SRC = f"tools/windows/{UPLOADER}"
_PER_RUN_KEYS = ("published", "host")   # change on every write, so not compared


@dataclass
class DistResult:
    folder: Path
    version: str = "?"
    source: str = ""
    written: list[str] = field(default_factory=list)   # dist files (re)written, manifest excluded
    removed: list[str] = field(default_factory=list)   # files no longer part of the addon
    manifest_written: bool = False
    skipped: str | None = None                          # why nothing was published


def _git(root: Path, *args: str) -> bytes | None:
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _dist_name(repo_path: str) -> str:
    if repo_path == UPLOADER_SRC:
        return UPLOADER
    return ADDON_FOLDER + "/" + repo_path[len(ADDON_SRC) + 1:]


def dist_sources(root: Path = REPO_ROOT, use_git: bool = True) -> tuple[dict[str, bytes], dict]:
    """Files to publish, keyed by their path under dist/, and where they came from.

    In a git checkout they come from the last commit, so edits in progress never reach the
    gaming PCs. Otherwise (or with use_git=False) they come from the files on disk.
    """
    top = _git(root, "rev-parse", "--show-toplevel") if use_git else None
    if top is not None and Path(top.decode().strip()).resolve() == root.resolve():
        listing = _git(root, "ls-tree", "-r", "-z", "--name-only", "HEAD", "--", ADDON_SRC, UPLOADER_SRC)
        head = _git(root, "log", "-1", "--format=%H %ct", "HEAD")
        if listing is not None and head:
            files = {}
            for name in sorted(n for n in listing.decode().split("\0") if n):
                data = _git(root, "cat-file", "blob", f"HEAD:{name}")
                if data is None:
                    raise OSError(f"git could not read {name} from HEAD")
                files[_dist_name(name)] = data
            commit, committed = head.decode().split()
            return files, {"commit": commit, "committed": int(committed)}
    files = {}
    for path in sorted((root / ADDON_SRC).rglob("*")):
        if path.is_file() and not path.name.startswith(".") and not path.name.endswith(".tmp"):
            files[_dist_name(path.relative_to(root).as_posix())] = path.read_bytes()
    uploader = root / UPLOADER_SRC
    if uploader.is_file():
        files[UPLOADER] = uploader.read_bytes()
    return files, {"commit": None, "committed": None}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _toc_field(toc: str, name: str) -> str | None:
    m = re.search(rf"^##\s*{name}:\s*(\S+)", toc, re.MULTILINE)
    return m.group(1) if m else None


def build_manifest(files: dict[str, bytes], origin: dict) -> dict:
    toc = files.get(f"{ADDON_FOLDER}/{ADDON_FOLDER}.toc", b"").decode("utf-8", "replace")
    prefix = ADDON_FOLDER + "/"
    return {
        "format": DIST_FORMAT,
        "addon": {
            "folder": ADDON_FOLDER,
            "version": _toc_field(toc, "Version") or "?",
            "interface": _toc_field(toc, "Interface") or "?",
            "files": [{"path": name[len(prefix):], "sha256": _sha256(data), "size": len(data)}
                      for name, data in sorted(files.items()) if name.startswith(prefix)],
        },
        "uploader": {"path": UPLOADER, "sha256": _sha256(files[UPLOADER]), "size": len(files[UPLOADER])},
        "source": origin,
    }


def read_manifest(path: Path) -> dict | None:
    """The published manifest, or None if it is missing or unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _version_key(version) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", str(version or "")))


def _is_newer(published: dict, ours: dict) -> bool:
    """True if the shared folder holds a newer addon than this checkout (never downgrade it)."""
    a = _version_key((published.get("addon") or {}).get("version"))
    b = _version_key(ours["addon"]["version"])
    if a != b:
        return a > b
    t_pub = (published.get("source") or {}).get("committed")
    t_ours = ours["source"]["committed"]
    return isinstance(t_pub, int) and (t_ours is None or t_pub > t_ours)


def _write_atomic(target: Path, data: bytes, machine: str) -> None:
    tmp = target.with_name(target.name + f".{machine}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)


PLAN_DATA = f"{ADDON_FOLDER}/PlanData.lua"     # the addon's buy list: rewritten from the plan, not from the repo


def publish_dist(folder: Path, root: Path = REPO_ROOT, use_git: bool = True,
                 machine: str | None = None, plan_data: bytes | None = None, notify: str | None = None) -> DistResult:
    """Keep <folder>/dist in step with this checkout's addon and uploader script.
    `notify` is the address the uploaders call after sending a file (serve.py).

    Files are written under a temporary name and renamed, and only when their contents
    changed; the manifest is written last, so a PC never sees a manifest that points at
    files not yet in place (and it checks each file's hash before installing it anyway).
    """
    machine = machine or socket.gethostname()
    result = DistResult(folder / DIST_DIR)
    files, origin = dist_sources(root, use_git)
    result.source = f"commit {origin['commit'][:7]}" if origin["commit"] else "files on disk"
    if PLAN_DATA in files:
        try:       # without new data, what is published stays
            files[PLAN_DATA] = plan_data or (folder / DIST_DIR / PLAN_DATA).read_bytes()
        except OSError:
            pass
    if f"{ADDON_FOLDER}/{ADDON_FOLDER}.toc" not in files or UPLOADER not in files:
        result.skipped = f"addon .toc or {UPLOADER} not found in {root}"
        return result
    manifest = build_manifest(files, origin)
    if notify:
        manifest["notify"] = notify
    result.version = manifest["addon"]["version"]
    dist = result.folder
    current = read_manifest(dist / MANIFEST)
    if current and _is_newer(current, manifest):
        result.skipped = (f"the shared folder already has a newer addon "
                          f"({(current.get('addon') or {}).get('version')}, published by {current.get('host')})")
        return result
    for name, data in files.items():
        target = dist / name
        try:
            if target.read_bytes() == data:
                continue
        except OSError:
            pass
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(target, data, machine)
        result.written.append(name)
    same = current is not None and {k: v for k, v in current.items() if k not in _PER_RUN_KEYS} == manifest
    if result.written or not same:
        manifest["published"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        manifest["host"] = machine
        _write_atomic(dist / MANIFEST, (json.dumps(manifest, indent=1) + "\n").encode("ascii"), machine)
        result.manifest_written = True
    addon_dir = dist / ADDON_FOLDER
    if addon_dir.is_dir():
        for path in sorted(addon_dir.rglob("*")):
            name = path.relative_to(dist).as_posix()
            if path.is_file() and name not in files and not path.name.endswith(".tmp"):
                path.unlink()
                result.removed.append(name)
    return result


@dataclass
class LocalInstall:
    folder: Path                      # <game>/<flavor>/Interface/AddOns/AHSnapshot
    installed: str | None             # version found before this run
    version: str                      # version of this checkout
    written: list[str] = field(default_factory=list)
    skipped: str | None = None


def find_local_addons(roots: list[str] | None = None) -> list[Path]:
    """AHSnapshot folders already installed in a game on this PC (every flavor)."""
    if roots is None:
        # $WOW_DIR, when set, names the one game install to update
        roots = [os.environ["WOW_DIR"]] if os.environ.get("WOW_DIR") else store.wow_roots()
    found = set()
    for root in roots:
        pattern = os.path.join(root, "*", "Interface", "AddOns", ADDON_FOLDER, f"{ADDON_FOLDER}.toc")
        found.update(Path(p).parent for p in glob.glob(pattern))
    return sorted(found)


def install_local_addon(root: Path = REPO_ROOT, use_git: bool = True, roots: list[str] | None = None,
                        machine: str | None = None, plan_data: bytes | None = None) -> list[LocalInstall]:
    """Bring the addon in this PC's own game install up to this checkout's version.

    The PC that runs `push` (the hub) has no uploader task to update its addon, so `push`
    does it here. Only folders where the addon is already installed are touched, a newer
    installed version is never replaced, and files are written only when they differ. The
    game picks the change up on /reload or the next login.
    """
    machine = machine or socket.gethostname()
    files, _ = dist_sources(root, use_git)
    prefix = ADDON_FOLDER + "/"
    addon = {name[len(prefix):]: data for name, data in files.items() if name.startswith(prefix)}
    if plan_data and "PlanData.lua" in addon:
        addon["PlanData.lua"] = plan_data
    toc = addon.get(f"{ADDON_FOLDER}.toc")
    if toc is None:
        return []
    ours = _toc_field(toc.decode("utf-8", "replace"), "Version") or "?"
    results = []
    for folder in find_local_addons(roots):
        try:
            installed = _toc_field((folder / f"{ADDON_FOLDER}.toc").read_text("utf-8", "replace"), "Version")
        except OSError as exc:
            results.append(LocalInstall(folder, None, ours, skipped=f"could not read the .toc: {exc}"))
            continue
        r = LocalInstall(folder, installed, ours)
        results.append(r)
        if _version_key(installed) > _version_key(ours):
            r.skipped = f"the installed addon ({installed}) is newer than this checkout"
            continue
        try:
            for name, data in sorted(addon.items()):
                target = folder / name
                try:
                    if target.read_bytes() == data:
                        continue
                except OSError:
                    pass
                target.parent.mkdir(parents=True, exist_ok=True)
                _write_atomic(target, data, machine)
                r.written.append(name)
        except OSError as exc:
            r.skipped = f"could not write: {exc}"
    return results


# --------------------------------------------------------------------------- status

STATUS_DIR = "status"


DIST_GRACE = 2 * 3600      # seconds a PC may be behind the newest dist before `status` says so


@dataclass
class PcStatus:
    computer: str
    user: str
    last_run: datetime | None = None
    powershell: str | None = None
    addon_version: str | None = None
    up_to_date: bool | None = None       # None: nothing published in dist to compare with
    behind: list[str] = field(default_factory=list)   # what is out of date
    last_error: str | None = None
    last_error_time: datetime | None = None
    copied: int = 0
    found: int = 0


@dataclass
class StatusReport:
    folder: Path
    dist_version: str | None = None
    pcs: list[PcStatus] = field(default_factory=list)
    no_status: list[str] = field(default_factory=list)   # PCs that upload game files but report no status
    errors: list[str] = field(default_factory=list)


def _parse_time(value) -> datetime | None:
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def read_pc_status(folder: Path) -> StatusReport:
    """What each gaming PC's uploader last reported in <folder>/status, against the current dist."""
    report = StatusReport(folder)
    manifest = read_manifest(folder / DIST_DIR / MANIFEST)
    if manifest:
        report.dist_version = (manifest.get("addon") or {}).get("version")
    for path in sorted((folder / STATUS_DIR).glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict) or not data.get("computer"):
                raise ValueError("not a status file")
        except (OSError, ValueError) as exc:
            report.errors.append(f"{path.name}: {exc}")
            continue
        pc = PcStatus(str(data["computer"]), str(data.get("user") or "?"), _parse_time(data.get("last_run")),
                      data.get("powershell"))
        addons = [a for a in (data.get("addon") or []) if isinstance(a, dict)]
        pc.addon_version = ", ".join(sorted({str(a.get("version") or "?") for a in addons})) or None
        err = data.get("last_error") or {}
        if isinstance(err, dict) and err.get("message"):
            pc.last_error, pc.last_error_time = str(err["message"]), _parse_time(err.get("time"))
        copy = data.get("data") or {}
        pc.copied, pc.found = int(copy.get("copied") or 0), int(copy.get("found") or 0)
        if manifest:
            if data.get("updates") is False:
                pc.behind.append("updates turned off")
            seen, now = (data.get("dist") or {}).get("published"), manifest.get("published")
            late = _parse_time(now) and pc.last_run and (pc.last_run - _parse_time(now)).total_seconds()
            # the buy list is published every hour: a PC that has not run since then is not behind,
            # unless it has missed several runs or lacks the addon's current version
            version = (data.get("dist") or {}).get("addon_version")
            if seen != now and (version != report.dist_version or late is None or late < -DIST_GRACE):
                pc.behind.append("has not checked the latest dist")
            if not addons:
                pc.behind.append("addon not installed")
            elif any(a.get("matches_dist") is not True for a in addons):
                pc.behind.append("addon")
            if (data.get("script") or {}).get("matches_dist") is not True:
                pc.behind.append("uploader")
            pc.up_to_date = not pc.behind
        report.pcs.append(pc)
    reporting = {pc.computer.upper() for pc in report.pcs}
    raw = folder / RAW_DIR
    if raw.is_dir():
        uploading = {p.stem.partition("_")[0].upper() for p in raw.glob("*.lua")}
        report.no_status = sorted(uploading - reporting)
    return report


SILENT_AFTER = 2 * 86400    # a PC not heard from for so long after a new version is named once


def outdated(conn: sqlite3.Connection, folder: Path, now: int | None = None) -> list[tuple[str, str, bool]]:
    """(id, text, repeat daily) of each PC with an old addon. One whose uploader ran after the new version came
    out should have it: that is a failure. One that did not run since is only named after two days, once. What
    counts is the PC's last run by any of its Windows users: they share the addon folder."""
    now, report = now or int(time.time()), read_pc_status(folder)
    newest = report.dist_version
    if not newest:
        return []
    row = conn.execute("SELECT value FROM meta WHERE key = 'addon_out'").fetchone()
    version, _, since = (row[0] if row else "").partition("|")
    if version != newest or not since.isdigit():   # seen for the first time; the manifest's own time changes every hour
        since = now
        with conn:
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('addon_out', ?)", (f"{newest}|{now}",))
    since, last = int(since), {}
    for pc in report.pcs:
        if pc.last_run and (pc.computer not in last or pc.last_run > last[pc.computer].last_run):
            last[pc.computer] = pc
    out = []
    for name, pc in sorted(last.items()):
        old = [v for v in (pc.addon_version or "").split(", ") if v != newest]        # one PC can have several game folders
        if not old:
            continue
        has = f"has addon {old[0]}, newest is {newest}" if old[0] else f"has no addon, newest is {newest}"
        if pc.last_run.timestamp() > since:
            why = "updates are turned off" if "updates turned off" in pc.behind else "it did not install the update"
            out.append((f"old|{name}", f"{name} {has}: {why}", True))
        elif now - since > SILENT_AFTER:
            out.append((f"silent|{name}|{newest}", f"{name} {has}: type /reload there twice", False))
    return out
