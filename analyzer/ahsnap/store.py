"""SQLite storage: import AHSnapshot SavedVariables into a durable database.

The game file only keeps the most recent N snapshots (and you can /ahs clear it),
so the database is the long-term history. Importing is idempotent.
"""

from __future__ import annotations

import contextlib
import glob
import gzip
import os
import re
import shutil
import sqlite3
import statistics
from dataclasses import dataclass
from datetime import date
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
CREATE INDEX IF NOT EXISTS items_by_id ON items(item_id);
CREATE TABLE IF NOT EXISTS listings (
    snapshot_id TEXT NOT NULL REFERENCES snapshots(id),
    key         TEXT NOT NULL,
    price       INTEGER NOT NULL,    -- buyout in copper of one single-unit auction
    band        INTEGER              -- time left: 1 <30m, 2 30m-2h, 3 2-12h, 4 >12h; NULL = unknown, before addon 0.14.0 also 4
);
CREATE INDEX IF NOT EXISTS listings_key ON listings(key, snapshot_id);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE INDEX IF NOT EXISTS snapshots_by_ts ON snapshots(ts);
"""

# Prices from an external price source (Umbral Market, see umbral.py). They are kept apart
# from the game's own snapshots: a different measurement (lowest buyout, market value and
# median per item) that the existing analyses must not mix up with recorded scans.
TRADES_SCHEMA = """
CREATE TABLE IF NOT EXISTS trades (  -- your own auction house trades (addon 0.7.0 and later)
    ts     INTEGER NOT NULL,         -- server epoch; for a sale, when its money was taken from the mail
    seq    INTEGER NOT NULL,         -- the addon's running number, keeps equal trades apart
    kind   TEXT NOT NULL,            -- B bought, P posted, S sold, G gone (given away or used up; `ahs.py gone`)
    key    TEXT NOT NULL,            -- item key, or the item's name if no item of that name is known yet
    qty    INTEGER NOT NULL,
    amount INTEGER,                  -- copper: B total paid, P buyout per unit, S sale price before the cut
    extra  INTEGER,                  -- P duration (1-3), S the cut in copper
    PRIMARY KEY (ts, seq, kind, qty)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS fates (   -- what became of your auctions (addon 0.15.0 and later); see outcomes.py
    ts     INTEGER NOT NULL,
    seq    INTEGER NOT NULL,
    kind   TEXT NOT NULL,            -- P post, A auction in your list, G gone from it, C cancelled, M mail, F find of a scan
    ref    TEXT NOT NULL,            -- auction ID; M: S sold, E expired, R cancelled; F: its kind
    key    TEXT NOT NULL,            -- item key, or "n:Name" of a mail
    info   TEXT NOT NULL,            -- the other fields as the addon wrote them, see AHSnapshot.lua
    PRIMARY KEY (ts, seq, kind, ref)
) WITHOUT ROWID;
"""

EXT_SCHEMA = """
CREATE TABLE IF NOT EXISTS ext_scans (
    id       TEXT PRIMARY KEY,       -- source|region|house_id|updated, e.g. "umbral|us|110|1797847200"
    source   TEXT NOT NULL,          -- "umbral"
    region   TEXT NOT NULL,          -- "us" or "eu"
    house_id INTEGER NOT NULL,       -- the source's auction house id (unique within a region)
    house    TEXT,                   -- "Alliance", "Horde" or "Neutral"
    ruleset  TEXT,                   -- "pvp", "normal", "rp", "rppvp"
    updated  INTEGER NOT NULL,       -- when Blizzard published this scan, unix UTC
    fetched  INTEGER NOT NULL,       -- when it was downloaded, unix UTC
    items    INTEGER                 -- price rows stored
);
CREATE INDEX IF NOT EXISTS ext_scans_by_house ON ext_scans(source, region, house_id, updated);
CREATE TABLE IF NOT EXISTS ext_prices (
    scan_id TEXT NOT NULL REFERENCES ext_scans(id),
    key     TEXT NOT NULL,           -- same item keys as prices: "itemID" or "itemID:<suffix>"
    minp    INTEGER,                 -- lowest buyout, copper per unit
    mkt     INTEGER,                 -- market value: average of the cheapest 15% of units
    med     INTEGER,                 -- median unit buyout
    qty     INTEGER,                 -- units listed
    n       INTEGER,                 -- auctions
    PRIMARY KEY (scan_id, key)
);
CREATE INDEX IF NOT EXISTS ext_prices_by_key ON ext_prices(key, scan_id);
-- Hourly points of single items from the source's item history (a backfill for the hours
-- before ext_scans began). Kept out of ext_scans/ext_prices because each point covers one
-- item, not a whole scan; where both have the same hour, ext_prices wins (see umbral.series).
CREATE TABLE IF NOT EXISTS ext_hourly (
    source   TEXT NOT NULL,
    region   TEXT NOT NULL,
    house_id INTEGER NOT NULL,
    key      TEXT NOT NULL,
    ts       INTEGER NOT NULL,       -- publish time of the scan the point is from, unix UTC
    minp     INTEGER,
    mkt      INTEGER,
    med      INTEGER,
    qty      INTEGER,
    PRIMARY KEY (source, region, house_id, key, ts)
);
CREATE TABLE IF NOT EXISTS ext_daily (
    source   TEXT NOT NULL,
    region   TEXT NOT NULL,
    house_id INTEGER NOT NULL,
    key      TEXT NOT NULL,          -- plain items only: the source keeps no daily history per suffix
    day      TEXT NOT NULL,          -- YYYY-MM-DD (UTC)
    minp     INTEGER,                -- lowest buyout of the day
    mkt      INTEGER,                -- market value, median and units averaged over the day's scans
    med      INTEGER,
    qty      REAL,
    PRIMARY KEY (source, region, house_id, key, day)
);
-- TradeSkillMaster's region-wide sales values per item ID, as the source passes them on;
-- one row per item and day.
CREATE INDEX IF NOT EXISTS ext_hourly_by_key ON ext_hourly(key);
CREATE INDEX IF NOT EXISTS ext_daily_by_key ON ext_daily(key);
CREATE TABLE IF NOT EXISTS ext_sales (
    region       TEXT NOT NULL,
    key          TEXT NOT NULL,      -- plain item ID
    day          TEXT NOT NULL,      -- YYYY-MM-DD (UTC) of the values
    sold_per_day REAL,               -- units sold per day in one auction house (average)
    sale_rate    REAL,               -- share of auctions that sell
    avg_sale     INTEGER,            -- average sale price, copper
    PRIMARY KEY (region, key, day)
);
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


def wow_roots() -> list[str]:
    """Folders where a World of Warcraft install may live on this PC ($WOW_DIR first)."""
    roots = list(_WOW_ROOTS)
    if os.environ.get("WOW_DIR"):
        roots.insert(0, os.environ["WOW_DIR"])
    return roots


def find_saved_variables() -> list[Path]:
    """Locate AHSnapshot.lua for every account and game flavor (_forever_, _retail_, ...)."""
    roots = wow_roots()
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
# Columns added to items after the first release:
#   vendor: vendor sell price per unit, copper; NULL = unknown (0 = vendors pay nothing)
_ADDED_ITEM_COLUMNS = (("vendor", "INTEGER"),)
# Scan-health columns, recorded by addon 0.5.0 and later; NULL for older files:
#   pending_no_info: auctions recorded before their item data loaded
#   closed_after:    seconds into processing when the auction house window closed mid-scan;
#                    NULL when it stayed open
_ADDED_SCAN_COLUMNS = (("pending_no_info", "INTEGER"), ("closed_after", "INTEGER"))


# --------------------------------------------------------------------------- broken scans

# A scan in which more than this share of auctions has no buyout is incomplete: when item
# data timed out, the auctions that never loaded were recorded without a buyout, and the
# cheap listings among them went missing. Such scans overstate the cheapest prices, so
# analysis leaves them out by default.
MAX_NO_BUYOUT_SHARE = 0.05


def no_buyout_share(no_buyout, auctions) -> float | None:
    """Share of a scan's auctions recorded without a buyout; None when unknown."""
    if no_buyout is None or not auctions:
        return None
    return no_buyout / auctions


def is_broken(share: float | None, threshold: float | None = MAX_NO_BUYOUT_SHARE) -> bool:
    """True when a scan is incomplete: its no-buyout share (see no_buyout_share) is above
    `threshold`. An unknown share, or a threshold of None, never counts as broken."""
    return threshold is not None and share is not None and share > threshold


def broken_sql(alias: str = "s") -> str:
    """SQL condition, true for incomplete scans; bind the threshold share as its parameter."""
    a = f"{alias}." if alias else ""
    return f"({a}no_buyout IS NOT NULL AND {a}auctions > 0 AND {a}no_buyout > ? * {a}auctions)"


def backup(conn: sqlite3.Connection, folder: Path, today: date | None = None) -> Path | None:
    """Once a day, a checked and compressed copy of the whole database in `folder`, one for each day of the week.
    To restore: stop everything that uses the database, unpack the copy over it, start again."""
    today = today or date.today()
    target = folder / f"ahsnapshot-{today:%a}.sqlite.gz"
    if target.exists() and date.fromtimestamp(target.stat().st_mtime) == today:
        return None
    folder.mkdir(exist_ok=True)
    source = conn.execute("PRAGMA database_list").fetchone()[2]
    if not source:
        return None
    copy, packed = Path(source + ".copy"), target.with_name(target.name + ".tmp")
    try:
        with contextlib.closing(sqlite3.connect(copy)) as out:
            conn.backup(out)
            if out.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("the database is damaged; the older copies are kept")
        with open(copy, "rb") as f, gzip.open(packed, "wb", compresslevel=1) as z:
            shutil.copyfileobj(f, z, 1 << 20)
        os.replace(packed, target)
    finally:
        copy.unlink(missing_ok=True)
        packed.unlink(missing_ok=True)
    return target


def connect(db_path: Path | str = DEFAULT_DB) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.executescript(EXT_SCHEMA)
    conn.executescript(TRADES_SCHEMA)
    have = {r["name"] for r in conn.execute("PRAGMA table_info(snapshots)")}
    added = [c for c in _ADDED_COLUMNS if c[0] not in have]
    if added:
        with conn:
            for name, kind in added:
                conn.execute(f"ALTER TABLE snapshots ADD COLUMN {name} {kind}")
            conn.execute("UPDATE snapshots SET realm_raw = realm WHERE realm_raw IS NULL")
            conn.execute("UPDATE snapshots SET house = faction, house_src = 'faction' WHERE house IS NULL")
        refresh_markets(conn)
    have = {r["name"] for r in conn.execute("PRAGMA table_info(snapshots)")}
    added = [c for c in _ADDED_SCAN_COLUMNS if c[0] not in have]
    if added:
        with conn:
            for name, kind in added:
                conn.execute(f"ALTER TABLE snapshots ADD COLUMN {name} {kind}")
    have = {r["name"] for r in conn.execute("PRAGMA table_info(items)")}
    added = [c for c in _ADDED_ITEM_COLUMNS if c[0] not in have]
    if added:
        with conn:
            for name, kind in added:
                conn.execute(f"ALTER TABLE items ADD COLUMN {name} {kind}")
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
    trades: int = 0  # new trade records


# Item-key scheme the addon writes into each snapshot ("kv"). v1 snapshots merged every
# random suffix of an item under its itemID, so they're skipped.
MIN_KEY_VERSION = 2


def _parse_key(key: str) -> tuple[int, str | None]:
    item_id, _, suffix = key.partition(":")
    return int(item_id), (suffix or None)


def _unpack(parts: list) -> dict[str, str]:
    """A table that addon 0.7.0 and later stores as "key=value;key=value" strings."""
    return dict(entry.split("=", 1) for part in parts for entry in str(part).split(";") if "=" in entry)


@dataclass
class GameFile:
    snapshots: list[dict]
    names: dict
    trades: list[str]       # the addon's trade records, see parse_trade
    fates: list[str]        # its records of what became of your auctions, see import_fates


def read_game_file(path: Path | str) -> GameFile:
    """Everything the analyzer uses from an AHSnapshot.lua SavedVariables file."""
    data = luatable.load(path).get(SAVED_VAR_GLOBAL)
    if not isinstance(data, dict):
        raise ValueError(f"{path} has no {SAVED_VAR_GLOBAL} table")
    snapshots = data.get("snapshots") or []
    if isinstance(snapshots, dict):  # sparse table after trimming edge cases
        snapshots = [snapshots[k] for k in sorted(snapshots)]
    for snap in snapshots:
        for name in ("items", "listings"):
            if isinstance(snap.get(name), list):
                snap[name] = _unpack(snap[name])
    # v1 files cached names under merged keys, so don't trust them
    names = (data.get("items") or {}) if (data.get("version") or 1) >= MIN_KEY_VERSION else {}
    trades, fates = ([x[k] for k in sorted(x)] if isinstance(x, dict) else x for x in (data.get("trades") or [], data.get("fates") or []))
    return GameFile(snapshots, names, trades, fates)


def parse_trade(text) -> tuple | None:
    """(ts, seq, kind, item, qty, amount, extra) from "seq|epoch|kind|item|quantity|amount|extra";
    None for anything else. item is an item key, or "n:Name"."""
    parts = str(text).split("|")
    if len(parts) != 7 or parts[2] not in ("B", "P", "S") or not parts[3]:
        return None
    try:
        seq, ts, qty = int(parts[0]), int(parts[1]), int(parts[4])
        amount, extra = (int(x) if x else None for x in parts[5:])
    except ValueError:
        return None
    return (ts, seq, parts[2], parts[3], qty, amount, extra) if qty > 0 else None


def import_trades(conn: sqlite3.Connection, trades: list[str]) -> int:
    """Store trade records; returns how many were new. Sale mails give only the item's name: it is
    replaced by the item key once an item of that name is known (a plain item before a suffixed one)."""
    parsed = [t for t in map(parse_trade, trades) if t]
    if not parsed:
        return 0
    with conn:
        new = conn.executemany(
            "INSERT OR IGNORE INTO trades VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(*t[:3], re.sub(r"\s*\(\d+\)$", "", t[3][2:]) if t[3].startswith("n:") else t[3], *t[4:])
             for t in parsed]).rowcount
        for (name,) in conn.execute("SELECT DISTINCT key FROM trades WHERE key NOT GLOB '[0-9]*'").fetchall():
            row = conn.execute("SELECT key FROM items WHERE name = ? ORDER BY instr(key, ':') > 0, key LIMIT 1",
                               (name,)).fetchone()
            if row:
                conn.execute("UPDATE trades SET key = ? WHERE key = ?", (row[0], name))
    return new


def import_fates(conn: sqlite3.Connection, fates: list[str]) -> int:
    """Store the records "seq|epoch|kind|id|item|the rest"; returns how many were new. Others are left out."""
    rows = []
    for text in fates:
        parts = str(text).split("|", 5)
        if len(parts) >= 4 and parts[0].isdigit() and parts[1].isdigit() and parts[2] in ("P", "A", "G", "C", "M", "F"):
            rows.append((int(parts[1]), int(parts[0]), *parts[2:4], *(parts[4:] + ["", ""])[:2]))
    if not rows:
        return 0
    with conn:
        return conn.executemany("INSERT OR IGNORE INTO fates VALUES (?, ?, ?, ?, ?, ?)", rows).rowcount


def snapshot_id(snap: dict) -> str:
    return f"{snap.get('realm') or '?'}|{snap.get('faction') or ''}|{int(snap['t'])}"


def _vendor_price(value) -> int | None:
    """An item's vendor sell price (copper) from the addon's `v` field; None if absent or invalid."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 2 ** 62:
        return None
    return int(value)


def _scan_count(value) -> int | None:
    """A non-negative whole number from a snapshot's scan-health fields; None if absent or invalid."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 2 ** 62:
        return None
    return int(round(value))


def _closed_after(value) -> int | None:
    """closedAfter: seconds into processing when the auction house closed; a bare true counts as 0."""
    if value is True:
        return 0
    return _scan_count(value)


def upsert_names(conn: sqlite3.Connection, names: dict) -> None:
    for key, info in names.items():
        key = str(key)
        try:
            item_id, suffix = _parse_key(key)
        except ValueError:
            continue
        info = info if isinstance(info, dict) else {}
        conn.execute(
            """INSERT INTO items(key, item_id, suffix, name, quality, vendor) VALUES (?,?,?,?,?,?)
               ON CONFLICT(key) DO UPDATE SET
                 name = COALESCE(excluded.name, items.name),
                 quality = COALESCE(excluded.quality, items.quality),
                 vendor = COALESCE(excluded.vendor, items.vendor)""",
            (key, item_id, suffix, info.get("n"), info.get("q"), _vendor_price(info.get("v"))),
        )


def parse_listings(encoded) -> list[tuple[int, int | None]] | None:
    """Decode one key's listings, "price:band,price:band,...", into (price, band) pairs.

    band is None when the addon couldn't read it. Returns None if the text is malformed, so a
    key is either imported with every listing or not at all.
    """
    if not isinstance(encoded, str) or not encoded:
        return None
    out = []
    for part in encoded.split(","):
        price, sep, band = part.partition(":")
        if not sep or not (price.isascii() and price.isdigit()) or band not in ("", "0", "1", "2", "3", "4"):
            return None
        if not 0 < int(price) < 2 ** 62:  # SQLite integers are 64-bit
            return None
        out.append((int(price), int(band) if band else None))
    return out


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
        " realm_raw, house, house_src, pending_no_info, closed_after)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (snap_id, int(snap["t"]), snap.get("tz"), realm_aliases(conn).get(realm, realm), faction,
         snap.get("auctions"), snap.get("noBuyout"), len(rows), source, realm, house, house_src,
         _scan_count(snap.get("pendingNoInfo")), _closed_after(snap.get("closedAfter"))),
    )
    conn.executemany(
        "INSERT INTO prices(snapshot_id, key, auctions, quantity, min, p10, p25, p50, max)"
        " VALUES (?,?,?,?,?,?,?,?,?)", rows)

    # Individual listings of thin single-unit items (addon 0.5.0+), only for keys with a price row.
    listings = snap.get("listings")
    if isinstance(listings, dict) and listings:
        priced = {r[1] for r in rows}
        listing_rows = []
        for key, encoded in listings.items():
            key = str(key)
            pairs = parse_listings(encoded) if key in priced else None
            if pairs:
                listing_rows.extend((snap_id, key, price, band) for price, band in pairs)
        conn.executemany("INSERT INTO listings(snapshot_id, key, price, band) VALUES (?,?,?,?)", listing_rows)
    return "imported", len(rows)


def import_file(conn: sqlite3.Connection, path: Path | str) -> ImportResult:
    """Import a game SavedVariables file (AHSnapshot.lua)."""
    path = Path(path)
    game = read_game_file(path)
    snapshots, names = game.snapshots, game.names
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
    import_fates(conn, game.fates)
    return ImportResult(path, len(snapshots), counts["imported"], counts["skipped"], counts["outdated"],
                        price_rows, import_trades(conn, game.trades))
