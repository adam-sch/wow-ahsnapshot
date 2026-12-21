"""Hourly auction house prices from Umbral Market, without a scan in game.

Umbral Market (https://umbralmarket.com/forever) reads every WoW: Forever auction house from
Blizzard's API about once an hour and offers the prices through a free JSON API. This module
downloads them into the local database, next to the game's own snapshots:

- ext_scans / ext_prices: each house's latest scan (/items), one row per item and variant, at
  most one download per house per hour and only when Blizzard has published a newer scan.
- ext_sales: TradeSkillMaster's sales values that come with /items, once per item and day.
- ext_daily: up to 90 days of daily prices per plain item (/history for a whole house).
- ext_hourly: up to 7 days of hourly prices for single items (/history/{id}), a backfill for
  the hours before ext_scans began. These points live in their own table, not as made-up
  scans in ext_scans, because each one covers a single item. series() merges both, and a
  real scan wins where both have the same hour.

Rules of the API that this module keeps: a User-Agent naming this tool, gzip, a pause
between requests, Retry-After on HTTP 429, one /items request per house per hour, and the
credit line (CREDIT) wherever these prices are shown. The data stays in the local database;
it is never published.
"""

from __future__ import annotations

import gzip
import http.client
import json
import socket
import sqlite3
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

SOURCE = "umbral"
BASE_URL = "https://umbralmarket.com/api/forever/v1"
CREDIT = "Data by Umbral Market: https://umbralmarket.com/forever"
USER_AGENT = "wow-ahsnapshot (personal price analysis; https://github.com/adam-sch/wow-ahsnapshot)"

REGIONS = ("us", "eu")
SETS = ("A", "B", "C", "D", "E")
FACTIONS = {"alliance": "Alliance", "horde": "Horde", "neutral": "Neutral"}

# A house's /items is downloaded only when /houses shows a newer publish time than the stored
# scan, and never twice within this many seconds (Blizzard publishes about once an hour).
MIN_ITEMS_INTERVAL = 45 * 60
# Item histories (/history/{id}) newer than this are not downloaded again.
HOURLY_REFRESH = 6 * 3600


class UmbralError(Exception):
    """A request to the price API failed, or its answer was not what was expected."""


# --------------------------------------------------------------------------- house specs

@dataclass(frozen=True)
class HouseSpec:
    region: str     # "us" or "eu"
    set: str        # realm type key A-E (A = PvP in us)
    faction: str    # "alliance", "horde" or "neutral" (Blackwater)

    def __str__(self) -> str:
        return f"{self.region}:{self.set}:{self.faction}"


def parse_houses(spec) -> list[HouseSpec]:
    """Parse "us:A:alliance,neutral" (also a list of such strings) into HouseSpecs.

    A token with colons names region:set:faction; a bare faction reuses the region and set
    before it, so "us:A:alliance,neutral,eu:B:horde" names three houses. Raises ValueError.
    """
    parts = spec if isinstance(spec, (list, tuple)) else [spec]
    tokens = [t.strip() for p in parts for t in str(p).split(",") if t.strip()]
    out: list[HouseSpec] = []
    region = set_ = None
    for tok in tokens:
        bits = [b.strip() for b in tok.split(":")]
        if len(bits) == 3:
            region, set_, faction = bits[0].lower(), bits[1].upper(), bits[2].lower()
        elif len(bits) == 1 and region:
            faction = bits[0].lower()
        else:
            raise ValueError(f"{tok!r}: expected REGION:SET:FACTION, e.g. us:A:alliance")
        if region not in REGIONS:
            raise ValueError(f"{tok!r}: region must be one of {', '.join(REGIONS)}")
        if set_ not in SETS:
            raise ValueError(f"{tok!r}: set must be one of {', '.join(SETS)} (A = PvP, B = PvE in us)")
        if faction not in FACTIONS:
            raise ValueError(f"{tok!r}: faction must be alliance, horde or neutral")
        h = HouseSpec(region, set_, faction)
        if h not in out:
            out.append(h)
    return out


def configured_houses(cfg: dict) -> list[HouseSpec]:
    """Houses set with 'ahs.py config --umbral'; [] when off or unreadable."""
    try:
        return parse_houses(cfg.get("umbral") or [])
    except ValueError:
        return []


# --------------------------------------------------------------------------- HTTP client

Transport = Callable[[str, dict, float], tuple[int, dict, bytes]]


def _urlopen(url: str, headers: dict, timeout: float) -> tuple[int, dict, bytes]:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()


class Client:
    """GET requests to the price API with pacing, retries and gzip.

    `transport(url, headers, timeout) -> (status, headers, body)` does the request; tests pass
    a fake one. HTTP errors arrive as urllib.error.HTTPError, network errors as URLError/OSError.
    """

    def __init__(self, base_url: str = BASE_URL, *, transport: Transport | None = None, pause: float = 0.5,
                 timeout: float = 60, attempts: int = 4, max_retry_after: float = 300,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        self.base_url = base_url.rstrip("/")
        self.transport = transport or _urlopen
        self.pause = max(pause, 0.4)
        self.timeout = timeout
        self.attempts = attempts
        self.max_retry_after = max_retry_after
        self.sleep = sleep
        self.clock = clock
        self.requests = 0
        self._last: float | None = None

    def _wait_turn(self) -> None:
        if self._last is not None:
            left = self._last + self.pause - self.clock()
            if left > 0:
                self.sleep(left)
        self._last = self.clock()

    def get(self, path: str, **params) -> dict:
        query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        url = f"{self.base_url}{path}" + (f"?{query}" if query else "")
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json", "Accept-Encoding": "gzip"}
        problem = ""
        for attempt in range(self.attempts):
            self._wait_turn()
            self.requests += 1
            try:
                status, resp_headers, body = self.transport(url, headers, self.timeout)
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    wait = _retry_after(exc.headers.get("Retry-After") if exc.headers else None)
                    if wait > self.max_retry_after:
                        raise UmbralError(f"rate limited for {wait:.0f} s: {url}") from exc
                    problem = "HTTP 429 (rate limited)"
                    self.sleep(wait)
                    continue
                if exc.code >= 500:
                    problem = f"HTTP {exc.code}"
                    self.sleep(2 * 2 ** attempt)
                    continue
                detail = ""
                try:
                    detail = exc.read()[:200].decode("utf-8", "replace")
                except Exception:
                    pass
                raise UmbralError(f"HTTP {exc.code} for {url}" + (f": {detail}" if detail else "")) from exc
            except (urllib.error.URLError, http.client.HTTPException, socket.timeout, OSError) as exc:
                problem = str(getattr(exc, "reason", exc)) or type(exc).__name__
                self.sleep(2 * 2 ** attempt)
                continue
            if (resp_headers.get("content-encoding") or "").lower() == "gzip" or body[:2] == b"\x1f\x8b":
                try:
                    body = gzip.decompress(body)
                except OSError as exc:
                    raise UmbralError(f"bad gzip answer from {url}: {exc}") from exc
            try:
                data = json.loads(body.decode("utf-8"))
            except ValueError as exc:
                raise UmbralError(f"answer from {url} is not JSON: {exc}") from exc
            if not isinstance(data, dict):
                raise UmbralError(f"unexpected answer from {url}")
            return data
        raise UmbralError(f"gave up after {self.attempts} tries: {url} ({problem})")


def _retry_after(value) -> float:
    try:
        return max(1.0, float(value))
    except (TypeError, ValueError):
        return 30.0


# --------------------------------------------------------------------------- fetching

def fetch_houses(client: Client, region: str) -> dict:
    return client.get("/houses", region=region)


@dataclass
class HouseInfo:
    house_id: int
    ruleset: str | None
    updated: int | None     # Blizzard's publish time of the newest scan
    empty: bool


def house_info(houses: dict, spec: HouseSpec) -> HouseInfo:
    """Look up a house in a /houses answer. Raises UmbralError if it is not there."""
    for s in houses.get("sets") or []:
        if str(s.get("set", "")).upper() == spec.set:
            hid = (s.get("houses") or {}).get(spec.faction)
            if not isinstance(hid, int):
                break
            updated = s.get("updated", houses.get("updated"))
            return HouseInfo(hid, s.get("ruleset"), int(updated) if updated else None, bool(s.get("empty")))
    raise UmbralError(f"no auction house {spec} in the {spec.region} house list")


def fetch_items(client: Client, region: str, set_: str, faction: str) -> dict:
    """The whole latest scan of one house: the /items answer (rows under "rows")."""
    data = client.get("/items", region=region, set=set_, faction=faction)
    if not isinstance(data.get("rows"), list) or not isinstance(data.get("fields"), list):
        raise UmbralError(f"/items answer for {region}:{set_}:{faction} has no rows")
    return data


def item_rows(data: dict) -> list[dict]:
    """The rows of an /items answer as dicts keyed by its field names."""
    fields = data.get("fields") or []
    return [dict(zip(fields, r)) for r in data.get("rows") or [] if isinstance(r, list)]


def fetch_history_daily(client: Client, region: str, house_id: int) -> dict:
    data = client.get("/history", region=region, house=house_id)
    if not isinstance(data.get("days"), list) or not isinstance(data.get("items"), dict):
        raise UmbralError(f"/history answer for house {house_id} has no days or items")
    return data


def fetch_item_history(client: Client, region: str, item_id: int, house_id: int, period: str = "7d",
                       bkey: str = "") -> dict:
    """One item's history in one house: hourly points for 24h and 7d, daily for 30d and all."""
    data = client.get(f"/history/{int(item_id)}", region=region, house=house_id, period=period,
                      bkey=bkey or None)
    if not isinstance(data.get("points"), list):
        raise UmbralError(f"/history/{item_id} answer has no points")
    return data


# --------------------------------------------------------------------------- storing

def item_key(item_id, sfx: str | None, bkey: str | None = None) -> str:
    """Our item key for a row: "itemID", or "itemID:<suffix>" for a random-suffix variant."""
    if sfx:
        return f"{int(item_id)}:{sfx}"
    if bkey:
        return f"{int(item_id)}:#{bkey}"   # a variant without a suffix name (none seen so far)
    return str(int(item_id))


def _int(v) -> int | None:
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return int(round(v))


def _num(v) -> float | None:
    return None if v is None or isinstance(v, bool) or not isinstance(v, (int, float)) else float(v)


def _day(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def scan_id(region: str, house_id: int, updated: int) -> str:
    return f"{SOURCE}|{region}|{int(house_id)}|{int(updated)}"


@dataclass
class StoreResult:
    scan_id: str
    added: bool         # False: this scan was already stored
    prices: int = 0
    new_items: int = 0  # items rows created (names the database did not have)
    sales: int = 0      # ext_sales rows added


def _upsert_items(conn: sqlite3.Connection, entries: list[tuple[str, int, str | None, str | None, int | None]]) -> int:
    """Add names and quality where the database has none; names recorded in game are kept."""
    before = conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    conn.executemany(
        """INSERT INTO items(key, item_id, suffix, name, quality) VALUES (?,?,?,?,?)
           ON CONFLICT(key) DO UPDATE SET
             name = COALESCE(items.name, excluded.name),
             quality = COALESCE(items.quality, excluded.quality)""", entries)
    return conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] - before


def store_items(conn: sqlite3.Connection, data: dict, region: str | None = None, ruleset: str | None = None,
                fetched: int | None = None) -> StoreResult:
    """Store an /items answer as one ext_scans row with its ext_prices rows. Idempotent: a scan
    with the same publish time is stored once."""
    region = (region or data.get("region") or "").lower()
    house_id, updated = data.get("house"), data.get("ts")
    if not region or not isinstance(house_id, int) or not isinstance(updated, (int, float)):
        raise UmbralError("/items answer lacks region, house or ts")
    sid = scan_id(region, house_id, updated)
    if conn.execute("SELECT 1 FROM ext_scans WHERE id = ?", (sid,)).fetchone():
        return StoreResult(sid, False)
    prices: dict[str, tuple] = {}
    names: dict[str, tuple] = {}
    sales: dict[str, tuple] = {}
    sales_day = _day(int(data.get("tsm_ts") or updated))
    for r in item_rows(data):
        try:
            item_id = int(r["id"])
        except (KeyError, TypeError, ValueError):
            continue
        sfx = (r.get("sfx") or "").strip() or None
        key = item_key(item_id, sfx, r.get("bkey"))
        row = (sid, key, _int(r.get("minp")), _int(r.get("mkt")), _int(r.get("med")), _int(r.get("qty")),
               _int(r.get("n")))
        old = prices.get(key)
        if old is None or (row[2] is not None and (old[2] is None or row[2] < old[2])):
            prices[key] = row
        name = r.get("name")
        full = f"{name} {sfx}" if name and sfx else name
        names.setdefault(key, (key, item_id, key.partition(":")[2] or None, full, _int(r.get("q"))))
        spd, rate, avg = _num(r.get("sold_per_day")), _num(r.get("sale_rate")), _int(r.get("avg_sale"))
        if spd is not None or rate is not None or avg is not None:
            sales.setdefault(str(item_id), (region, str(item_id), sales_day, spd, rate, avg))
    with conn:
        new_items = _upsert_items(conn, list(names.values()))
        conn.execute("INSERT INTO ext_scans(id, source, region, house_id, house, ruleset, updated, fetched, items)"
                     " VALUES (?,?,?,?,?,?,?,?,?)",
                     (sid, SOURCE, region, house_id, FACTIONS.get(str(data.get("faction", "")).lower()),
                      ruleset or _ruleset(data), int(updated), int(fetched or time.time()), len(prices)))
        conn.executemany("INSERT INTO ext_prices(scan_id, key, minp, mkt, med, qty, n) VALUES (?,?,?,?,?,?,?)",
                         list(prices.values()))
        before = conn.total_changes
        conn.executemany("INSERT OR IGNORE INTO ext_sales(region, key, day, sold_per_day, sale_rate, avg_sale)"
                         " VALUES (?,?,?,?,?,?)", list(sales.values()))
        added_sales = conn.total_changes - before
    return StoreResult(sid, True, len(prices), new_items, added_sales)


_LABEL_RULESET = {"pve": "normal", "pvp": "pvp", "roleplay": "rp", "roleplay pvp": "rppvp"}


def _ruleset(data: dict) -> str | None:
    return data.get("ruleset") or _LABEL_RULESET.get(str(data.get("label", "")).lower())


def store_history_daily(conn: sqlite3.Connection, data: dict, region: str, house_id: int) -> int:
    """Store a /history (whole house) answer in ext_daily. Days already stored are replaced,
    since today's values change as the day goes on. Returns the item-days written."""
    days = [_day(int(d)) for d in data.get("days") or []]
    fields = data.get("fields") or ["minp", "mkt", "med", "qty"]
    pos = {f: i for i, f in enumerate(fields)}
    rows = []
    for item_id, values in (data.get("items") or {}).items():
        try:
            key = str(int(item_id))
        except (TypeError, ValueError):
            continue
        for day, v in zip(days, values or []):
            if not isinstance(v, list):
                continue
            get = lambda f: v[pos[f]] if f in pos and pos[f] < len(v) else None  # noqa: E731
            rows.append((SOURCE, region, int(house_id), key, day, _int(get("minp")), _int(get("mkt")),
                         _int(get("med")), _num(get("qty"))))
    with conn:
        conn.executemany("INSERT OR REPLACE INTO ext_daily(source, region, house_id, key, day, minp, mkt, med, qty)"
                         " VALUES (?,?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def store_item_history(conn: sqlite3.Connection, data: dict, region: str, house_id: int, key: str) -> int:
    """Store the hourly points of a /history/{id} answer in ext_hourly, leaving out hours that a
    stored ext_scans row of the same house already covers. Returns the points added."""
    if data.get("res") not in (None, "1h"):
        raise UmbralError(f"expected hourly points for {key}, got resolution {data.get('res')!r}")
    fields = data.get("fields") or ["ts", "minp", "mkt", "med", "qty"]
    pos = {f: i for i, f in enumerate(fields)}
    if "ts" not in pos:
        raise UmbralError(f"history of {key} has no ts field")
    have = {r[0] for r in conn.execute("SELECT updated FROM ext_scans WHERE source = ? AND region = ? AND house_id = ?",
                                       (SOURCE, region, int(house_id)))}
    rows = []
    for p in data.get("points") or []:
        if not isinstance(p, list) or len(p) <= pos["ts"] or not isinstance(p[pos["ts"]], (int, float)):
            continue
        ts = int(p[pos["ts"]])
        if ts in have:
            continue
        get = lambda f: p[pos[f]] if f in pos and pos[f] < len(p) else None  # noqa: E731
        rows.append((SOURCE, region, int(house_id), key, ts, _int(get("minp")), _int(get("mkt")), _int(get("med")),
                     _int(get("qty"))))
    with conn:
        before = conn.total_changes
        conn.executemany("INSERT OR IGNORE INTO ext_hourly(source, region, house_id, key, ts, minp, mkt, med, qty)"
                         " VALUES (?,?,?,?,?,?,?,?,?)", rows)
        return conn.total_changes - before


# --------------------------------------------------------------------------- jobs

def _meta_get(conn, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def _meta_set(conn, key: str, value) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, str(value)))


def latest_updated(conn, region: str, house_id: int) -> int | None:
    row = conn.execute("SELECT MAX(updated) FROM ext_scans WHERE source = ? AND region = ? AND house_id = ?",
                       (SOURCE, region, int(house_id))).fetchone()
    return row[0]


@dataclass
class FetchResult:
    spec: HouseSpec
    house_id: int | None = None
    status: str = ""            # "stored", "unchanged", "too soon", "empty", "error"
    detail: str = ""
    store: StoreResult | None = None


def fetch_latest(conn: sqlite3.Connection, client: Client, specs: list[HouseSpec],
                 now: float | None = None) -> list[FetchResult]:
    """Download each house's latest scan if Blizzard has published one since the stored scan.

    Asks /houses once per region first, so a house that has not changed costs no /items
    request, and never requests one house's /items twice within MIN_ITEMS_INTERVAL. A failure
    for one house is reported in its result; a failing /houses request raises UmbralError.
    """
    now = time.time() if now is None else now
    results = []
    houses_by_region = {}
    for spec in specs:
        if spec.region not in houses_by_region:
            houses_by_region[spec.region] = fetch_houses(client, spec.region)
        res = FetchResult(spec)
        results.append(res)
        try:
            info = house_info(houses_by_region[spec.region], spec)
        except UmbralError as exc:
            res.status, res.detail = "error", str(exc)
            continue
        res.house_id = info.house_id
        if info.empty:
            res.status, res.detail = "empty", "the source lists no auctions for this realm type"
            continue
        last = latest_updated(conn, spec.region, info.house_id)
        if last is not None and info.updated is not None and info.updated <= last:
            res.status, res.detail = "unchanged", f"newest scan already stored ({_day(last)} {_hm(last)} UTC)"
            continue
        meta_key = f"umbral_items_request|{spec.region}|{info.house_id}"
        asked = _meta_get(conn, meta_key)
        if asked and now - float(asked) < MIN_ITEMS_INTERVAL:
            res.status, res.detail = "too soon", f"asked {int((now - float(asked)) // 60)} min ago"
            continue
        _meta_set(conn, meta_key, int(now))
        try:
            data = fetch_items(client, spec.region, spec.set, spec.faction)
            if data.get("house") != info.house_id:
                raise UmbralError(f"asked for house {info.house_id}, got {data.get('house')}")
            res.store = store_items(conn, data, spec.region, info.ruleset, int(now))
        except UmbralError as exc:
            res.status, res.detail = "error", str(exc)
            continue
        res.status = "stored" if res.store.added else "unchanged"
        if not res.store.added:
            res.detail = "the source has not published a newer scan yet"
    return results


def _hm(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%H:%M")


def backfill_daily(conn: sqlite3.Connection, client: Client, region: str, house_id: int,
                   updated: int | None = None) -> int | None:
    """Download a house's 90-day daily history into ext_daily. Skipped (None) when it was
    already downloaded for the same publish time `updated`."""
    meta_key = f"umbral_history|{region}|{int(house_id)}"
    if updated is not None and _meta_get(conn, meta_key) == str(updated):
        return None
    n = store_history_daily(conn, fetch_history_daily(client, region, house_id), region, house_id)
    if updated is not None:
        _meta_set(conn, meta_key, updated)
    return n


def liquid_items(conn: sqlite3.Connection, region: str, house_id: int, limit: int) -> list[str]:
    """The `limit` plain stackable items with the most auctions in a house's newest stored scan.
    Stackable means more units listed than auctions."""
    last = latest_updated(conn, region, house_id)
    if last is None or limit <= 0:
        return []
    return [r[0] for r in conn.execute(
        "SELECT key FROM ext_prices WHERE scan_id = ? AND instr(key, ':') = 0 AND qty > n "
        "ORDER BY n DESC, qty DESC, key LIMIT ?", (scan_id(region, house_id, last), limit))]


@dataclass
class HourlyResult:
    items: int = 0          # items whose history was downloaded
    skipped: int = 0        # items with a history downloaded within HOURLY_REFRESH
    points: int = 0
    errors: list[str] | None = None


def backfill_hourly(conn: sqlite3.Connection, client: Client, region: str, house_id: int, keys: list[str],
                    period: str = "7d", now: float | None = None) -> HourlyResult:
    """Download hourly item histories into ext_hourly, one request per item (plain items)."""
    now = time.time() if now is None else now
    res = HourlyResult(errors=[])
    for key in keys:
        newest = conn.execute("SELECT MAX(ts) FROM ext_hourly WHERE source = ? AND region = ? AND house_id = ? "
                              "AND key = ?", (SOURCE, region, int(house_id), key)).fetchone()[0]
        if newest is not None and now - newest < HOURLY_REFRESH:
            res.skipped += 1
            continue
        item_id, _, sfx = key.partition(":")
        if sfx:
            res.errors.append(f"{key}: only plain items are backfilled")
            continue
        try:
            data = fetch_item_history(client, region, int(item_id), house_id, period)
            res.points += store_item_history(conn, data, region, house_id, key)
            res.items += 1
        except UmbralError as exc:
            res.errors.append(f"{key}: {exc}")
    return res


# --------------------------------------------------------------------------- reading

def sales(conn: sqlite3.Connection, key: str, region: str | None = None) -> dict | None:
    """Newest TradeSkillMaster sales values for an item (a suffix key uses its item ID):
    {"day", "region", "sold_per_day", "sale_rate", "avg_sale"}, or None when there are none."""
    item_id = str(key).partition(":")[0]
    sql = "SELECT region, day, sold_per_day, sale_rate, avg_sale FROM ext_sales WHERE key = ?"
    params: list = [item_id]
    if region:
        sql += " AND region = ?"
        params.append(region)
    row = conn.execute(sql + " ORDER BY day DESC LIMIT 1", params).fetchone()
    if not row:
        return None
    return {"region": row[0], "day": row[1], "sold_per_day": row[2], "sale_rate": row[3], "avg_sale": row[4]}


def _house_names(conn) -> dict[tuple[str, int], str]:
    return {(r[0], r[1]): r[2] for r in conn.execute(
        "SELECT DISTINCT region, house_id, house FROM ext_scans WHERE source = ? AND house IS NOT NULL", (SOURCE,))}


def series(conn: sqlite3.Connection, key: str, *, house: str | None = None, since: int | None = None) -> list[dict]:
    """One item's hourly prices from this source, oldest first: stored scans (origin "scan")
    and backfilled item history (origin "history") for hours no stored scan covers.

    Each point: ts, region, house_id, house, minp, mkt, med, qty, n (None for history), origin.
    `house` filters by "Alliance", "Horde" or "Neutral".
    """
    names = _house_names(conn)
    out = []
    for r in conn.execute(
            "SELECT s.updated, s.region, s.house_id, s.house, p.minp, p.mkt, p.med, p.qty, p.n FROM ext_prices p "
            "JOIN ext_scans s ON s.id = p.scan_id WHERE p.key = ? AND s.source = ? AND s.updated >= ?",
            (key, SOURCE, since or 0)):
        out.append({"ts": r[0], "region": r[1], "house_id": r[2], "house": r[3], "minp": r[4], "mkt": r[5],
                    "med": r[6], "qty": r[7], "n": r[8], "origin": "scan"})
    for r in conn.execute(
            "SELECT h.ts, h.region, h.house_id, h.minp, h.mkt, h.med, h.qty FROM ext_hourly h "
            "WHERE h.key = ? AND h.source = ? AND h.ts >= ? AND NOT EXISTS (SELECT 1 FROM ext_scans s "
            "WHERE s.source = h.source AND s.region = h.region AND s.house_id = h.house_id AND s.updated = h.ts)",
            (key, SOURCE, since or 0)):
        out.append({"ts": r[0], "region": r[1], "house_id": r[2], "house": names.get((r[1], r[2])),
                    "minp": r[3], "mkt": r[4], "med": r[5], "qty": r[6], "n": None, "origin": "history"})
    if house:
        out = [p for p in out if (p["house"] or "").lower() == house.lower()]
    out.sort(key=lambda p: (p["ts"], p["region"], p["house_id"]))
    return out


def daily(conn: sqlite3.Connection, key: str, *, house: str | None = None, since: int | None = None) -> list[dict]:
    """One plain item's daily prices (ext_daily), oldest first."""
    names = _house_names(conn)
    since_day = _day(since) if since else "0000-00-00"
    rows = [{"day": r[0], "region": r[1], "house_id": r[2], "house": names.get((r[1], r[2])), "minp": r[3],
             "mkt": r[4], "med": r[5], "qty": r[6]} for r in conn.execute(
        "SELECT day, region, house_id, minp, mkt, med, qty FROM ext_daily WHERE key = ? AND source = ? AND day >= ? "
        "ORDER BY day, region, house_id", (key.partition(":")[0], SOURCE, since_day))]
    if house:
        rows = [r for r in rows if (r["house"] or "").lower() == house.lower()]
    return rows


def hourly_profile(conn: sqlite3.Connection, key: str, *, field: str = "mkt", tz=None, house: str | None = None,
                   since: int | None = None):
    """Like analysis.hourly_profile, over this source's hourly prices (`field`: minp, mkt or med)."""
    from .analysis import HourRow, local_dt
    by_hour: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for p in series(conn, key, house=house, since=since):
        if p[field] is not None:
            by_hour[local_dt(p["ts"], tz).hour].append((p[field], p["qty"] or 0))
    out = []
    for h in range(24):
        vals = by_hour.get(h, [])
        if not vals:
            out.append(HourRow(h, 0, None, None, None, None))
            continue
        prices = sorted(v[0] for v in vals)
        q = statistics.quantiles(prices, n=4, method="inclusive") if len(prices) >= 2 else [prices[0]] * 3
        out.append(HourRow(h, len(vals), statistics.median(prices), q[0], q[2],
                           statistics.median(v[1] for v in vals)))
    return out


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Row counts of the source's tables."""
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("ext_scans", "ext_prices", "ext_hourly", "ext_daily", "ext_sales")}
