"""Import Auctionator's daily price history.

Auctionator (a separate addon) keeps, per realm and item, the lowest and highest
"cheapest listing" price it saw on each day it scanned, and the most units listed that
day. It keeps only the last 21 days (its default), so this module copies those days
into the database, where they are kept for good.

The data is one price per item per day, with no time of day, so it fills in daily
price history (trends, an item's usual price) but cannot help the day/night comparison.
Auctionator stores every visit under the realm and player faction, so a day's high can
include a visit to a goblin (neutral) auction house.

File layout (Auctionator.lua, SavedVariable AUCTIONATOR_PRICE_DATABASE):

    { __dbversion = N,
      ["<ruleset or realm> <faction>"] = <realm data>, ... }

<realm data> is either a plain table (the realm last played, kept unpacked) or
{ [1] = <CBOR bytes>, [2] = ..., serialized = true }, each part a CBOR map of
dbKey -> { m = last min price, l = {day: lowest}, h = {day: highest}, a = {day: units} }.
Days are counted from 2020-01-01, local time; prices are copper per unit.
dbKey is "<itemID>", "gr:<itemID>:<suffix index>" for random-suffix gear, "g:<itemID>:<item level>"
or "p:<speciesID>" for battle pets.
"""

from __future__ import annotations

import glob
import os
import re
import sqlite3
import struct
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from . import luatable, store

SAVED_VAR = "Auctionator.lua"
DAY_ZERO = date(2020, 1, 1)
SOURCE_DIR = "auctionator"

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_prices (
    realm_raw TEXT NOT NULL,         -- Auctionator's realm label, e.g. "PvP"
    faction   TEXT NOT NULL,
    key       TEXT NOT NULL,         -- same item keys as the prices table
    day       TEXT NOT NULL,         -- local date, YYYY-MM-DD
    low       INTEGER NOT NULL,      -- lowest cheapest-listing price seen that day, copper per unit
    high      INTEGER NOT NULL,      -- highest cheapest-listing price seen that day
    available INTEGER,               -- most units listed at once that day
    PRIMARY KEY (realm_raw, faction, key, day)
);
CREATE TABLE IF NOT EXISTS daily_files (
    name   TEXT PRIMARY KEY,
    status TEXT NOT NULL
);
"""


# --------------------------------------------------------------------------- CBOR

class CBORError(ValueError):
    pass


def cbor_loads(data: bytes):
    """Decode one CBOR item (RFC 8949): integers, strings, arrays, maps, floats, simple values."""
    value, pos = _cbor(data, 0)
    return value


def _cbor(b: bytes, i: int):
    if i >= len(b):
        raise CBORError("truncated CBOR data")
    ib = b[i]
    major, info = ib >> 5, ib & 31
    i += 1
    if major == 7:
        if info == 20:
            return False, i
        if info == 21:
            return True, i
        if info in (22, 23):
            return None, i
        if info == 25:
            return _half(b[i:i + 2]), i + 2
        if info == 26:
            return struct.unpack(">f", b[i:i + 4])[0], i + 4
        if info == 27:
            return struct.unpack(">d", b[i:i + 8])[0], i + 8
        if info < 20:
            return None, i
        raise CBORError(f"unsupported simple value {info}")
    if info < 24:
        arg = info
    elif info in (24, 25, 26, 27):
        n = 1 << (info - 24)
        if i + n > len(b):
            raise CBORError("truncated CBOR data")
        arg = int.from_bytes(b[i:i + n], "big")
        i += n
    elif info == 31 and major in (2, 3, 4, 5):
        arg = None  # indefinite length
    else:
        raise CBORError(f"bad additional info {info} for major type {major}")

    if major == 0:
        return arg, i
    if major == 1:
        return -1 - arg, i
    if major in (2, 3):
        if arg is None:
            chunks = []
            while b[i] != 0xFF:
                chunk, i = _cbor(b, i)
                chunks.append(chunk)
            i += 1
            return "".join(chunks), i
        raw = b[i:i + arg]
        if len(raw) < arg:
            raise CBORError("truncated CBOR data")
        # WoW encodes Lua strings as byte strings; they are text here
        return raw.decode("utf-8", "replace"), i + arg
    if major == 4:
        out = []
        while (arg is None and b[i] != 0xFF) or (arg is not None and len(out) < arg):
            v, i = _cbor(b, i)
            out.append(v)
        return out, i + (1 if arg is None else 0)
    if major == 5:
        out = {}
        n = 0
        while (arg is None and b[i] != 0xFF) or (arg is not None and n < arg):
            k, i = _cbor(b, i)
            v, i = _cbor(b, i)
            out[k] = v
            n += 1
        return out, i + (1 if arg is None else 0)
    if major == 6:
        return _cbor(b, i)  # tag: return the tagged item itself
    raise CBORError(f"unknown major type {major}")


def _half(two: bytes) -> float:
    h = int.from_bytes(two, "big")
    exp, frac = (h >> 10) & 0x1F, h & 0x3FF
    sign = -1.0 if h & 0x8000 else 1.0
    if exp == 0:
        return sign * frac * 2.0 ** -24
    if exp == 31:
        return sign * float("inf") if frac == 0 else float("nan")
    return sign * (1 + frac / 1024) * 2.0 ** (exp - 15)


# --------------------------------------------------------------------------- reading the file

def _as_bytes(s: str) -> bytes:
    # The file is read as Latin-1 so every byte survives; luatable turns a string that is
    # valid UTF-8 back into text, so undo that too.
    try:
        return s.encode("latin-1")
    except UnicodeEncodeError:
        return s.encode("utf-8")


def _realm_items(raw) -> dict:
    """A realm's dbKey -> price data, unpacking CBOR parts (possibly nested) if needed."""
    if isinstance(raw, str):
        data = cbor_loads(_as_bytes(raw))
        return _realm_items(data) if isinstance(data, dict) and data.get("serialized") else (data or {})
    if not isinstance(raw, dict):
        return {}
    if not raw.get("serialized") and not isinstance(raw.get(1), str):
        return raw
    out: dict = {}
    i = 1
    while i in raw:
        part = raw[i]
        if isinstance(part, str):
            part = cbor_loads(_as_bytes(part))
        if isinstance(part, dict) and (part.get("serialized") or isinstance(part.get(1), str)):
            part = _realm_items(part)
        if isinstance(part, dict):
            out.update(part)
        i += 1
    return out


def read_file(path: Path | str) -> dict[str, dict]:
    """{realm label: {dbKey: price data}} from an Auctionator.lua SavedVariables file."""
    with open(path, encoding="latin-1") as f:
        data = luatable.loads(f.read()).get("AUCTIONATOR_PRICE_DATABASE")
    if not isinstance(data, dict):
        raise ValueError(f"{path} has no AUCTIONATOR_PRICE_DATABASE table")
    return {str(k): _realm_items(v) for k, v in data.items() if k != "__dbversion"}


# --------------------------------------------------------------------------- suffix names

def suffix_names(paths: list[Path] | None = None) -> dict[int, str]:
    """Auctionator's suffix index -> suffix name ("of the Bear"), read from the installed addon.

    Auctionator ships the table (Data_Forever/Suffixes.lua); it is read from this PC's
    copy rather than bundled here. Without it, suffix gear keeps keys like "15216:#7".
    """
    if paths is None:
        paths = []
        roots = list(store._WOW_ROOTS)
        if os.environ.get("WOW_DIR"):
            roots.insert(0, os.environ["WOW_DIR"])
        for root in roots:
            paths += [Path(p) for p in glob.glob(os.path.join(
                root, "*", "Interface", "AddOns", "Auctionator", "Data_Forever", "Suffixes.lua"))]
    names: dict[int, str] = {}
    for p in paths:
        try:
            text = Path(p).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for index, name in re.findall(r"\]\s*=\s*(\d+)\s*,\s*--\s*(of [^\r\n]+)", text):
            names.setdefault(int(index), name.strip())
    return names


def item_key(db_key: str, suffixes: dict[int, str]) -> str | None:
    """Auctionator dbKey -> this database's item key, or None for keys that have no equivalent."""
    if db_key.isdigit():
        return db_key
    parts = db_key.split(":")
    if parts[0] == "gr" and len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
        name = suffixes.get(int(parts[2]))
        return f"{parts[1]}:{name}" if name else f"{parts[1]}:#{parts[2]}"
    return None  # battle pets ("p:"), item-level gear keys ("g:") and anything unknown


def split_realm(label: str) -> tuple[str, str]:
    """'PvP Alliance' -> ('PvP', 'Alliance')."""
    realm, _, faction = label.rpartition(" ")
    return (realm or label), (faction if realm else "")


# --------------------------------------------------------------------------- import

@dataclass
class DailyResult:
    source: str
    realms: list[str] = field(default_factory=list)
    days: int = 0
    rows: int = 0            # item-days added or widened
    unresolved_suffixes: int = 0


def connect(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def import_file(conn: sqlite3.Connection, path: Path | str, suffixes: dict[int, str] | None = None) -> DailyResult:
    """Merge one Auctionator.lua into daily_prices. Re-importing, or importing an older copy, adds nothing."""
    connect(conn)
    suffixes = suffix_names() if suffixes is None else suffixes
    result = DailyResult(str(path))
    days: set[str] = set()
    before = conn.total_changes
    with conn:
        for label, items in read_file(path).items():
            realm_raw, faction = split_realm(label)
            result.realms.append(label)
            gear_with_suffix = {k.split(":")[1] for k in items if str(k).startswith("gr:")}
            for db_key, info in items.items():
                db_key = str(db_key)
                if not isinstance(info, dict):
                    continue
                if db_key in gear_with_suffix:
                    continue  # the plain key of suffix gear mixes every suffix's price
                key = item_key(db_key, suffixes)
                if key is None:
                    continue
                if ":#" in key:
                    result.unresolved_suffixes += 1
                # an empty Lua table comes out as an empty CBOR array
                highs, lows, avail = (info.get(x) if isinstance(info.get(x), dict) else {}
                                      for x in ("h", "l", "a"))
                for day_no, high in highs.items():
                    try:
                        day = (DAY_ZERO + timedelta(days=int(day_no))).isoformat()
                        high = int(high)
                    except (TypeError, ValueError):
                        continue
                    low = lows.get(day_no)
                    low = int(low) if isinstance(low, (int, float)) and 0 < low < high else high
                    units = avail.get(day_no)
                    units = int(units) if isinstance(units, (int, float)) else None
                    days.add(day)
                    conn.execute(
                        """INSERT INTO daily_prices(realm_raw, faction, key, day, low, high, available)
                           VALUES (?,?,?,?,?,?,?)
                           ON CONFLICT(realm_raw, faction, key, day) DO UPDATE SET
                             low = MIN(low, excluded.low), high = MAX(high, excluded.high),
                             available = MAX(COALESCE(available, 0), COALESCE(excluded.available, 0))
                           WHERE excluded.low < low OR excluded.high > high
                              OR COALESCE(excluded.available, 0) > COALESCE(available, 0)""",
                        (realm_raw, faction, key, day, low, high, units))
                    conn.execute("INSERT OR IGNORE INTO items(key, item_id, suffix) VALUES (?,?,?)",
                                 (key, int(key.split(":")[0]), key.split(":", 1)[1] if ":" in key else None))
    result.days = len(days)
    result.rows = conn.total_changes - before
    return result


def find_local_files() -> list[Path]:
    """Auctionator.lua next to every AHSnapshot.lua found on this PC."""
    found = []
    for sv in store.find_saved_variables():
        p = sv.with_name(SAVED_VAR)
        if p.exists():
            found.append(p)
    return found


def import_if_changed(conn: sqlite3.Connection, path: Path, name: str,
                      suffixes: dict[int, str] | None = None) -> DailyResult | None:
    """Import an Auctionator file unless this exact version (size and time) was imported before."""
    connect(conn)
    st = path.stat()
    stamp = f"{st.st_size}:{int(st.st_mtime)}"
    row = conn.execute("SELECT status FROM daily_files WHERE name = ?", (name,)).fetchone()
    if row and row[0] == stamp:
        return None
    r = import_file(conn, path, suffixes)
    with conn:
        conn.execute("INSERT OR REPLACE INTO daily_files(name, status) VALUES (?, ?)", (name, stamp))
    return r


def import_folder(conn: sqlite3.Connection, folder: Path, suffixes: dict[int, str] | None = None
                  ) -> tuple[list[DailyResult], list[str]]:
    """Import new or changed Auctionator files from <shared folder>/auctionator. Returns (results, errors)."""
    results, errors = [], []
    src = folder / SOURCE_DIR
    if not src.is_dir():
        return results, errors
    suffixes = suffix_names() if suffixes is None else suffixes
    for path in sorted(src.glob("*.lua")):
        try:
            r = import_if_changed(conn, path, f"{SOURCE_DIR}/{path.name}", suffixes)
        except (OSError, ValueError) as exc:  # half-copied or unreadable: retried next time
            errors.append(f"{SOURCE_DIR}/{path.name}: {exc}")
            continue
        if r:
            results.append(r)
    return results, errors


def archive_name(machine: str, account: str, today: date | None = None) -> str:
    """Dated name for a copy of an Auctionator file in the shared folder."""
    return f"{machine}_{account}_{(today or date.today()).isoformat()}.lua"


def archive_local(folder: Path, machine: str, today: date | None = None) -> list[Path]:
    """Copy this PC's Auctionator files to <shared folder>/auctionator under a dated name.

    Auctionator forgets days older than three weeks, so keeping one copy per day in the
    shared folder keeps its history for good. Writing the same day again replaces that day's copy.
    """
    written = []
    dest = folder / SOURCE_DIR
    for src in find_local_files():
        dest.mkdir(exist_ok=True)
        target = dest / archive_name(machine, src.parent.parent.name, today)
        if target.exists() and target.stat().st_size == src.stat().st_size and \
                target.stat().st_mtime >= src.stat().st_mtime:
            continue
        tmp = target.with_name(target.name + f".{machine}.tmp")
        tmp.write_bytes(src.read_bytes())
        os.replace(tmp, target)
        written.append(target)
    return written


# --------------------------------------------------------------------------- queries

def _realm_map(conn: sqlite3.Connection) -> dict[str, str]:
    return store.realm_aliases(conn)


def item_days(conn: sqlite3.Connection, key: str, realm: str | None = None, faction: str | None = None) -> list[dict]:
    """One item's daily rows (merged over realm labels that alias to the same realm)."""
    connect(conn)
    aliases = _realm_map(conn)
    by_day: dict[tuple, dict] = {}
    for r in conn.execute("SELECT * FROM daily_prices WHERE key = ? ORDER BY day", (key,)):
        name = aliases.get(r["realm_raw"], r["realm_raw"])
        if (realm and name.lower() != realm.lower()) or (faction and r["faction"].lower() != faction.lower()):
            continue
        k = (name, r["faction"], r["day"])
        cur = by_day.get(k)
        if cur is None:
            by_day[k] = {"realm": name, "faction": r["faction"], "day": r["day"], "low": r["low"],
                         "high": r["high"], "available": r["available"]}
        else:
            cur["low"] = min(cur["low"], r["low"])
            cur["high"] = max(cur["high"], r["high"])
            cur["available"] = max(cur["available"] or 0, r["available"] or 0) or None
    return sorted(by_day.values(), key=lambda d: (d["realm"], d["faction"], d["day"]))


@dataclass
class MarketDay:
    day: str
    items: int
    compared_with: str | None = None   # earlier day this one is measured against
    shared: int = 0                    # items listed on both days
    change: float | None = None        # median price change of those items
    index: float | None = None         # chained price level, first measured day = 1.00


def market_index(conn: sqlite3.Connection, *, realm: str | None = None, faction: str | None = None,
                 min_items: int = 200) -> list[MarketDay]:
    """Whole-market price level by day.

    Each day is compared with the latest earlier day that shares at least `min_items` items,
    using the median change of those items' cheapest listing, and the changes are chained.
    """
    connect(conn)
    import statistics
    aliases = _realm_map(conn)
    by_day: dict[str, dict[str, int]] = {}
    for r in conn.execute("SELECT realm_raw, faction, key, day, low FROM daily_prices"):
        name = aliases.get(r["realm_raw"], r["realm_raw"])
        if (realm and name.lower() != realm.lower()) or (faction and r["faction"].lower() != faction.lower()):
            continue
        d = by_day.setdefault(r["day"], {})
        d[r["key"]] = min(d.get(r["key"], r["low"]), r["low"])
    out: list[MarketDay] = []
    measured: list[MarketDay] = []
    for day in sorted(by_day):
        prices = by_day[day]
        md = MarketDay(day, len(prices))
        for prev in reversed(measured):
            shared = [k for k in prices if k in by_day[prev.day] and by_day[prev.day][k] > 0]
            if len(shared) >= min_items:
                md.compared_with, md.shared = prev.day, len(shared)
                md.change = statistics.median(prices[k] / by_day[prev.day][k] for k in shared) - 1
                md.index = prev.index * (1 + md.change)
                break
        if md.index is None and not measured and len(prices) >= min_items:
            md.index = 1.0  # first day with enough items is the reference
        if md.index is not None:
            measured.append(md)
        out.append(md)
    return out
