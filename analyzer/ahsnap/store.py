"""SQLite storage: import AHSnapshot SavedVariables into a durable database.

The game file only keeps the most recent N snapshots (and you can /ahs clear it),
so the database is the long-term history. Importing is idempotent.
"""

from __future__ import annotations

import glob
import os
import sqlite3
import statistics
from dataclasses import dataclass
from pathlib import Path

from . import luatable

SAVED_VAR = "AHSnapshot.lua"
SAVED_VAR_GLOBAL = "AHSnapshotDB"

PRICE_FIELDS = ("auctions", "quantity", "min", "p10", "p25", "p50", "max")
METRICS = ("min", "p10", "p25", "p50")

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    id        TEXT PRIMARY KEY,      -- realm|faction|server epoch
    ts        INTEGER NOT NULL,      -- server epoch seconds (UTC)
    tz_offset INTEGER,               -- player's local UTC offset when recorded
    realm     TEXT NOT NULL,         -- realm name used for analysis (after realm aliases)
    faction   TEXT,                  -- the player's faction
    auctions  INTEGER,
    no_buyout INTEGER,
    items     INTEGER,
    source    TEXT
);
CREATE TABLE IF NOT EXISTS items (
    key     TEXT PRIMARY KEY,        -- "itemID" or "itemID:<suffix>", e.g. "15216:of the Bear"
    item_id INTEGER NOT NULL,
    suffix  TEXT,                    -- random suffix ("of the Bear"), NULL for plain items
    name    TEXT,
    quality INTEGER
);
CREATE TABLE IF NOT EXISTS prices (
    snapshot_id TEXT NOT NULL REFERENCES snapshots(id),
    key         TEXT NOT NULL,
    auctions    INTEGER NOT NULL,
    quantity    INTEGER NOT NULL,
    min         INTEGER NOT NULL,    -- copper per unit
    p10         INTEGER NOT NULL,    -- quantity-weighted percentiles of unit buyout
    p25         INTEGER NOT NULL,
    p50         INTEGER NOT NULL,
    max         INTEGER NOT NULL,
    PRIMARY KEY (snapshot_id, key)
);
CREATE INDEX IF NOT EXISTS prices_by_key ON prices(key);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE INDEX IF NOT EXISTS snapshots_by_ts ON snapshots(ts);
"""

DEFAULT_DB = Path(__file__).resolve().parent.parent / "ahsnapshot.sqlite"

_WOW_ROOTS = [
    r"C:\Program Files (x86)\World of Warcraft",
    r"C:\Program Files\World of Warcraft",
    r"D:\World of Warcraft",
    r"D:\Games\World of Warcraft",
    "/Applications/World of Warcraft",
    "/mnt/c/Program Files (x86)/World of Warcraft",  # Windows game folder seen from WSL
]


def find_saved_variables() -> list[Path]:
    """Locate AHSnapshot.lua for every account and game flavor (_forever_, _retail_, ...)."""
    roots = list(_WOW_ROOTS)
    if os.environ.get("WOW_DIR"):
        roots.insert(0, os.environ["WOW_DIR"])
    found: list[Path] = []
    for root in roots:
        pattern = os.path.join(root, "*", "WTF", "Account", "*", "SavedVariables", SAVED_VAR)
        found.extend(Path(p) for p in glob.glob(pattern))
    return sorted(set(found), key=lambda p: p.stat().st_mtime, reverse=True)


# Columns added after the first release; connect() adds them to older databases.
#   realm_raw: realm name exactly as the addon recorded it ("?" if empty)
#   house:     which auction house the snapshot is of: "Alliance", "Horde" or "Neutral"
#   house_src: "addon" (recorded in game), "faction" (assumed from the player's faction) or
#              "guess" (judged Neutral from its size, see infer_houses)
_ADDED_COLUMNS = (("realm_raw", "TEXT"), ("house", "TEXT"), ("house_src", "TEXT"))


def connect(db_path: Path | str = DEFAULT_DB) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    have = {r["name"] for r in conn.execute("PRAGMA table_info(snapshots)")}
    added = [c for c in _ADDED_COLUMNS if c[0] not in have]
    if added:
        with conn:
            for name, kind in added:
                conn.execute(f"ALTER TABLE snapshots ADD COLUMN {name} {kind}")
            conn.execute("UPDATE snapshots SET realm_raw = realm WHERE realm_raw IS NULL")
            conn.execute("UPDATE snapshots SET house = faction, house_src = 'faction' WHERE house IS NULL")
        refresh_markets(conn)
    return conn


# --------------------------------------------------------------------------- markets

# A snapshot this much smaller than the faction auction house's usual size is a goblin
# (neutral) auction house. Neutral houses run at roughly a fifth of the faction size.
NEUTRAL_SIZE_RATIO = 0.4
NEIGHBOR_WINDOW = 7 * 86400
MIN_NEIGHBORS = 3


def infer_houses(conn: sqlite3.Connection) -> int:
    """Decide which auction house snapshots from addon versions before 0.4 were taken at.

    Those versions recorded only the player's faction, so a visit to Booty Bay, Gadgetzan or
    Everlook was stored as a faction snapshot. The neutral house is far smaller, so a snapshot
    with under 40% of the auctions of the same realm and faction's other snapshots within a week
    is marked Neutral. Returns how many snapshots are marked Neutral this way.
    """
    snaps = conn.execute("SELECT id, ts, realm, faction, auctions, house, house_src FROM snapshots "
                         "ORDER BY ts").fetchall()
    faction_size = [s for s in snaps if s["auctions"] and not (s["house_src"] == "addon" and s["house"] == "Neutral")]
    guessed = 0
    with conn:
        for s in snaps:
            if s["house_src"] not in ("faction", "guess") or not s["auctions"]:
                continue
            near = [o["auctions"] for o in faction_size
                    if o["id"] != s["id"] and o["realm"] == s["realm"] and o["faction"] == s["faction"]
                    and abs(o["ts"] - s["ts"]) <= NEIGHBOR_WINDOW]
            neutral = len(near) >= MIN_NEIGHBORS and s["auctions"] < NEUTRAL_SIZE_RATIO * statistics.median(near)
            house, src = ("Neutral", "guess") if neutral else (s["faction"] or "", "faction")
            guessed += neutral
            if (house, src) != (s["house"], s["house_src"]):
                conn.execute("UPDATE snapshots SET house = ?, house_src = ? WHERE id = ?", (house, src, s["id"]))
    return guessed


def realm_aliases(conn: sqlite3.Connection) -> dict[str, str]:
    row = conn.execute("SELECT value FROM meta WHERE key = 'realm_aliases'").fetchone()
    if not row:
        return {}
    return dict(line.split("\t", 1) for line in row["value"].splitlines() if "\t" in line)


def set_realm_alias(conn: sqlite3.Connection, raw: str, name: str | None) -> None:
    """Treat snapshots recorded under realm name `raw` as realm `name` (None removes the alias)."""
    aliases = realm_aliases(conn)
    if name:
        aliases[raw] = name
    else:
        aliases.pop(raw, None)
    with conn:
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('realm_aliases', ?)",
                     ("\n".join(f"{k}\t{v}" for k, v in sorted(aliases.items())),))
    refresh_markets(conn)


def refresh_markets(conn: sqlite3.Connection) -> None:
    """Apply realm aliases and re-judge old snapshots' auction house. Run after importing."""
    aliases = realm_aliases(conn)
    with conn:
        conn.execute("UPDATE snapshots SET realm = realm_raw")
        for raw, name in aliases.items():
            conn.execute("UPDATE snapshots SET realm = ? WHERE realm_raw = ?", (name, raw))
    infer_houses(conn)


@dataclass
class ImportResult:
    source: Path
    snapshots_in_file: int
    imported: int
    skipped: int
    outdated: int   # recorded by an addon version with the old (merged) item keys
    prices: int


# Item-key scheme the addon writes into each snapshot ("kv"). v1 snapshots merged every
# random suffix of an item under its itemID, so they're skipped.
MIN_KEY_VERSION = 2


def _parse_key(key: str) -> tuple[int, str | None]:
    item_id, _, suffix = key.partition(":")
    return int(item_id), (suffix or None)


def read_saved_variables(path: Path | str) -> tuple[list[dict], dict]:
    """Return (snapshots, item names) from an AHSnapshot.lua SavedVariables file."""
    data = luatable.load(path).get(SAVED_VAR_GLOBAL)
    if not isinstance(data, dict):
        raise ValueError(f"{path} has no {SAVED_VAR_GLOBAL} table")
    snapshots = data.get("snapshots") or []
    if isinstance(snapshots, dict):  # sparse table after trimming edge cases
        snapshots = [snapshots[k] for k in sorted(snapshots)]
    # v1 files cached names under merged keys, so don't trust them
    names = (data.get("items") or {}) if (data.get("version") or 1) >= MIN_KEY_VERSION else {}
    return snapshots, names


def snapshot_id(snap: dict) -> str:
    return f"{snap.get('realm') or '?'}|{snap.get('faction') or ''}|{int(snap['t'])}"


def upsert_names(conn: sqlite3.Connection, names: dict) -> None:
    for key, info in names.items():
        key = str(key)
        try:
            item_id, suffix = _parse_key(key)
        except ValueError:
            continue
        info = info if isinstance(info, dict) else {}
        conn.execute(
            """INSERT INTO items(key, item_id, suffix, name, quality) VALUES (?,?,?,?,?)
               ON CONFLICT(key) DO UPDATE SET
                 name = COALESCE(excluded.name, items.name),
                 quality = COALESCE(excluded.quality, items.quality)""",
            (key, item_id, suffix, info.get("n"), info.get("q")),
        )


def import_snapshot(conn: sqlite3.Connection, snap: dict, source: str) -> tuple[str, int]:
    """Add one snapshot. Returns ("imported" | "skipped" | "outdated", price rows added)."""
    if (snap.get("kv") or 1) < MIN_KEY_VERSION:
        return "outdated", 0
    snap_id = snapshot_id(snap)
    if conn.execute("SELECT 1 FROM snapshots WHERE id = ?", (snap_id,)).fetchone():
        return "skipped", 0

    entries = snap.get("items") or {}
    rows = []
    for key, encoded in entries.items():
        key = str(key)
        parts = str(encoded).split(",")
        if len(parts) != len(PRICE_FIELDS):
            continue
        try:
            item_id, suffix = _parse_key(key)
        except ValueError:
            continue
        rows.append((snap_id, key, *map(int, parts)))
        conn.execute("INSERT OR IGNORE INTO items(key, item_id, suffix) VALUES (?,?,?)",
                     (key, item_id, suffix))
    if (snap.get("kv") or 1) == 2:
        # kv 2 (addon 0.2.0) put the first auctions of each suffix item under the plain
        # itemID before the base name had loaded: a mix of suffixes. Drop those rows.
        suffixed = {k.split(":", 1)[0] for k in map(str, entries) if ":" in k}
        rows = [r for r in rows if ":" in r[1] or r[1] not in suffixed]

    realm = snap.get("realm") or "?"
    faction = snap.get("faction") or ""
    house, house_src = (snap["house"], "addon") if snap.get("house") else (faction, "faction")
    conn.execute(
        "INSERT INTO snapshots(id, ts, tz_offset, realm, faction, auctions, no_buyout, items, source,"
        " realm_raw, house, house_src) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (snap_id, int(snap["t"]), snap.get("tz"), realm_aliases(conn).get(realm, realm), faction,
         snap.get("auctions"), snap.get("noBuyout"), len(rows), source, realm, house, house_src),
    )
    conn.executemany(
        "INSERT INTO prices(snapshot_id, key, auctions, quantity, min, p10, p25, p50, max)"
        " VALUES (?,?,?,?,?,?,?,?,?)", rows)
    return "imported", len(rows)


def import_file(conn: sqlite3.Connection, path: Path | str) -> ImportResult:
    """Import a game SavedVariables file (AHSnapshot.lua)."""
    path = Path(path)
    snapshots, names = read_saved_variables(path)
    counts = {"imported": 0, "skipped": 0, "outdated": 0}
    price_rows = 0
    with conn:
        upsert_names(conn, names)
        for snap in snapshots:
            status, n = import_snapshot(conn, snap, str(path))
            counts[status] += 1
            price_rows += n
    if counts["imported"]:
        infer_houses(conn)
    return ImportResult(path, len(snapshots), counts["imported"], counts["skipped"], counts["outdated"],
                        price_rows)
