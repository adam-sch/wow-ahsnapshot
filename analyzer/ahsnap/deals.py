"""Deal finder: listings in a snapshot that are well below the item's usual price.

A snapshot only stores a summary per item (cheapest price, quantity-weighted 10th/25th/50th
percentile, total quantity, auctions), not every listing. So the finder works with lower
bounds: if the 25th percentile is under the buy-below price, at least 25% of the units listed
cost no more than that, and so on.

"Usual price" comes from the item's earlier snapshots in the history window: the median
10th-percentile price over those snapshots, roughly what the cheapest listings normally cost,
i.e. what you'd have to match to resell. That works for stackables (food, ore, herbs), which
keep exactly this rule. For thin items (a median of `thin_qty_suffix` units listed or fewer for
random-suffix keys, `thin_qty` for plain item IDs; mostly gear) it is only what sellers ask: an overpriced listing that never sells sits in many scans in
a row and sets the usual price. So by default the finder applies these restrictions, each a
Settings field; `loose()` turns them all off and gives the original finder:

  R0 pooled    Skip a plain item ID ("N") when random-suffix keys of it ("N:suffix") exist:
               the plain key pools suffixes whose names hadn't loaded.
  R1 repeats   Thin items: scans in a row with an identical row (quantity, min, p10, p25,
               p50) count as one observation, so a listing that sits unsold votes once.
  R2 days      Thin items: the usual price is the median of per-day values (local days), and
               the item needs observations on at least `min_days` days.
  R9 look-back Thin items take their usual price from `thin_history_seconds` (30 days). The
               presence and minimum-observation checks still use the history window.
  R3 trolls    Thin items: observations priced above `trim_ratio` times the median are left out.
  R4 thin      Thin items: the usual price is the lower quartile of each day's cheapest price.
  Broken scans A scan whose share of auctions without a buyout is above `max_no_buyout` is
               incomplete. It stays in the price history but is never used as the "next" scan
               (for cleared listings, listing sell-through and the backtest).
  R5 cleared   Thin items: an earlier cheapest listing cleared if, by the next good scan within
               `max_clear_gap`, the item was gone, or had fewer auctions and a cheapest price
               more than `clear_rise` higher; and the same price didn't reappear within
               `relist_seconds` (a relist). Shown as evidence. Optional: cap the resale price at
               the median cleared price (`cap_cleared`) and skip thin items with no cleared price
               near the resale price (`require_cleared`).
  R6 family    A thin "itemID:suffix" item's usual price is capped at `family_ratio` times its
               family reference, unless a cleared price backs it. The reference is the median
               cheapest price of the item's other suffixes times the suffix's premium: the
               median, over items, of that suffix's cheapest price divided by its item's median
               over all suffixes (1.0 for suffixes seen on fewer than `premium_min_items`
               items). Both come from the good scans in the thin look-back window.
  R7 vendor    Off unless asked for. Marks deals whose buy price is at or below the vendor price
               in the item's data. That is no guarantee: some items have a vendor price although
               no vendor buys them (Blinding Powder), so check in the game first.
  R8 listings  Where individual listings were recorded, a listing that vanished before it could
               have expired sold early. A thin item with at least `min_sold_early` such sales
               uses their median as its usual price, in place of R4 to R6.
  R10 recent   Thin items: no deal if the cheapest price was already at or below the buy-below
               price in a good scan within `thin_stale_seconds` (48 h), not only the scan just
               before. --all turns it off along with the stale check.
  R11 max      With 2 or fewer units listed, the other listing (the snapshot's max price) is the
               next listing up when it is above the buy-below price, and caps the resale price.
  Haircut      Thin items are relisted at `thin_resale` times the usual price, or at the next
               listing up if that is lower, since such listings sell slowly and often below the
               asking price. A real competing listing is undercut as it is, not cut further.
"""

from __future__ import annotations

import math
import sqlite3
import statistics
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace

from .store import MAX_NO_BUYOUT_SHARE, is_broken
from .store import no_buyout_share as _share

AH_CUT = 0.05     # the auction house keeps 5% of the sale price
FRACTIONS = (("min", None), ("p10", 0.10), ("p25", 0.25), ("p50", 0.50))
_REF_SIGHTINGS = 3      # R6: good sightings a suffix key needs for a reference price
_PREMIUM_FAMILY = 6     # R6: suffixes with a reference price an item needs to count towards premiums


@dataclass
class Deal:
    realm: str
    faction: str
    key: str
    name: str
    ts: int                 # snapshot time
    price: int              # cheapest unit now
    usual: float            # usual price of the cheapest listings (see `method`)
    buy_below: float        # usual * (1 - discount)
    units: int              # at least this many units cost <= buy_at
    buy_at: int             # ... and this is the most any of those cost
    resale: float           # price to relist at: the usual price (thin items: times Settings.thin_resale),
                            # or the next listing up if that's lower
    profit_unit: float      # resale minus the AH cut, minus what the cheapest unit costs
    profit: float           # lower bound for buying `units` and reselling at `resale`
    quantity: int           # units listed now
    usual_qty: float        # median units listed in earlier snapshots
    seen: int               # earlier snapshots the item appeared in
    history: int            # earlier snapshots in the window
    spread: float           # (p75 - p25) / median of the prices the usual price is taken from
    dip_rate: float         # share of earlier snapshots with a price this low or lower
    cheap_for: int          # consecutive earlier snapshots already under buy_below (0 = new)
    # evidence behind the usual price
    observations: int = 0   # earlier snapshots in the window, identical rows in a row counted once (R1)
    days: int = 0           # local days with an observation in the history used for the usual price
    method: str = "median"  # median (of p10s), days (median of per-day p10s), low (thin item: lower
                            # quartile of each day's cheapest), family (capped by other suffixes), sold (R8)
    trimmed: int = 0        # observations left out as far too high (R3)
    thin: bool = False      # median units listed <= Settings.thin_qty (thin_qty_suffix for "id:suffix")
    cleared: int | None = None      # earlier cheapest listings that cleared (thin items, R5); None = not checked
    family_ref: float | None = None  # R6: other suffixes' median cheapest price x this suffix's premium
    sold_early: int = 0     # listings that vanished before they could have expired (R8)
    sell_rate: float | None = None  # sold_early / listings seen (R8)
    vendor: int | None = None       # vendor sell price per unit, copper (R7); None = unknown

    @property
    def discount_pct(self) -> float:
        return (1 - self.price / self.usual) * 100

    @property
    def vendor_safe(self) -> bool:
        """Every unit to buy costs no more than the vendor price in the item's data (see R7: not proof)."""
        return self.vendor is not None and self.buy_at <= self.vendor

    @property
    def evidence(self) -> str:
        """Short summary, e.g. "8d low 3 clr" or "5d sold 4 (60%) vendor"."""
        parts = [f"{self.observations} obs" if self.method == "median" else f"{self.days}d"]
        if self.trimmed:
            parts.append(f"-{self.trimmed} high")
        if self.method in ("low", "family"):
            parts.append({"low": "low", "family": "fam"}[self.method])
        if self.method == "sold":
            parts.append(f"sold {self.sold_early}"
                         + (f" ({self.sell_rate:.0%})" if self.sell_rate is not None else ""))
        elif self.cleared is not None:
            parts.append(f"{self.cleared} clr")
        if self.vendor_safe:
            parts.append("vendor")
        return " ".join(parts)


@dataclass(frozen=True)
class Settings:
    discount: float = 0.30          # flag listings at least this far under the usual price
    min_seen: int = 6               # earlier observations the item must have (thin items: after R1)
    min_presence: float = 0.25      # share of the history window's snapshots the item must be listed in
    min_profit: int = 10000         # copper; estimated total profit must reach this
    min_usual: int = 0              # copper; ignore items usually cheaper than this
    max_spread: float | None = 0.5  # skip items whose usual price is this jumpy
    include_stale: bool = False     # also show listings that were already this cheap last snapshot
    history_seconds: int = 14 * 86400
    # Restrictions, see the module docstring. loose() turns them all off.
    skip_pooled: bool = True                    # R0
    thin_qty: float = 3                         # thin plain item ID: median units listed in the history window
    thin_qty_suffix: float = 6                  # thin random-suffix key ("id:suffix"); 6 = the addon's listings limit
    collapse_repeats: bool = True               # R1
    per_day: bool = True                        # R2: usual price = median of per-day values
    min_days: int = 2                           # R2: local days with an observation; 0 = any
    thin_history_seconds: int | None = 30 * 86400   # R9
    trim_ratio: float | None = 3.0              # R3: leave out observations above this times the median
    thin_quantile: float | None = 0.25          # R4: thin usual = this quantile of each day's cheapest price
    max_no_buyout: float | None = MAX_NO_BUYOUT_SHARE   # broken scan: more than this share lack a buyout
    max_clear_gap: int | None = 12 * 3600       # R5: the next good scan must come this soon to judge a listing
    clear_rise: float = 0.02                    # R5: ... and its cheapest price be this much higher, or gone
    relist_seconds: int | None = 48 * 3600      # R5: not cleared if the price reappears this soon
    relist_tolerance: float = 0.005             # R5: "the same price": within this share ...
    relist_min: int = 100                       # ... or this many copper, whichever is larger
    require_cleared: bool = False               # R5: skip thin items with no cleared price near the resale price
    cap_cleared: bool = False                   # R5: cap thin items' resale price at the median cleared price
    cleared_support: float = 0.90               # R5, R6: a cleared price at least this share of a price backs it
    family_ratio: float | None = 1.5            # R6: cap at this times the family reference
    family_min: int = 2                         # R6: other suffixes with enough history needed for a reference
    premium_min_items: int = 5                  # R6: items a suffix must be seen on for its own premium
    vendor: bool = False                        # R7
    listings: bool = True                       # R8
    min_sold_early: int = 2                     # R8
    # R8: (time-left band, seconds): a listing in that band can't expire sooner than this.
    # Bands: 0 under 30 min, 1 30 min-2 h, 2 2-12 h, 3 over 12 h.
    expiry_gaps: tuple = ((1, 30 * 60), (2, 2 * 3600), (3, 12 * 3600))
    thin_stale_seconds: int | None = 48 * 3600  # R10: thin items cheap in a good scan this recently are stale
    next_max: bool = True                       # R11: with 2 or fewer units, the max price is the next listing up
    thin_resale: float = 0.85                   # thin items' relist price is multiplied by this; 1 = off


_LOOSE = dict(skip_pooled=False, collapse_repeats=False, per_day=False, min_days=0, thin_history_seconds=None,
              trim_ratio=None, thin_quantile=None, max_no_buyout=None, max_clear_gap=None, require_cleared=False,
              cap_cleared=False, family_ratio=None, vendor=False, listings=False, thin_stale_seconds=None,
              next_max=False, thin_resale=1.0)

# Restrictions that can remove a deal, in the order they are applied (R7 only marks deals).
RESTRICTIONS = (
    ("R0", ("skip_pooled",)), ("R1", ("collapse_repeats",)), ("R2", ("per_day", "min_days")),
    ("R9", ("thin_history_seconds",)), ("R3", ("trim_ratio",)), ("R4", ("thin_quantile",)),
    ("broken", ("max_no_buyout",)), ("R5", ("max_clear_gap", "require_cleared", "cap_cleared")),
    ("R6", ("family_ratio",)), ("R8", ("listings",)), ("R10", ("thin_stale_seconds",)), ("R11", ("next_max",)),
    ("haircut", ("thin_resale",)),
)


def loose(cfg: Settings | None = None) -> Settings:
    """`cfg` with every restriction off: the finder's original behaviour."""
    return replace(cfg or Settings(), **_LOOSE)


@dataclass
class Tally:
    """What the restrictions did to the deals the loose finder flags."""
    kept: int = 0               # flagged with and without the restrictions
    new: int = 0                # flagged only with the restrictions
    cast: Counter = field(default_factory=Counter)  # reason -> loose deals the restrictions removed

    def line(self) -> str:
        if not self.cast and not self.new:
            return ""
        total = sum(self.cast.values())
        text = (f"Cast out {total} of the {total + self.kept} deals --loose finds"
                + (": " + ", ".join(f"{n} {why}" for why, n in self.cast.most_common()) if total else "") + ".")
        if self.new:
            text += f" {self.new} flagged here that --loose would not flag."
        return text


def _label(restriction: str, reason: str) -> str:
    if restriction == "R1":
        return "repeats-only" if reason == "repeats" else "repeat votes"
    if restriction == "R2":
        return "too few days" if reason == "days" else "per-day usual"
    if restriction == "R5":
        return "unproven resale" if reason == "unproven" else "cleared-price cap"
    return {"R0": "pooled key", "R9": "30-day usual", "R3": "troll prices", "R4": "thin-item usual",
            "broken": "broken scans", "R6": "suffix family", "R8": "listing sell-through",
            "R10": "cheap in last 48 h", "R11": "other listing", "haircut": "resale haircut"}[restriction]


def _quantile(values: list, q: float) -> float:
    """Quantile of sorted values, interpolating between the closest ranks."""
    pos = q * (len(values) - 1)
    lo = math.floor(pos)
    if lo + 1 >= len(values):
        return values[-1]
    return values[lo] + (values[lo + 1] - values[lo]) * (pos - lo)


def _backed(cleared: list, price: float, cfg: Settings) -> bool:
    return any(c >= cfg.cleared_support * price for c in cleared)


def _auctions(row: tuple) -> int:
    return row[5] if len(row) > 5 else row[0]


# --------------------------------------------------------------------------- loading

def _load(conn: sqlite3.Connection, realm: str | None, faction: str | None, since: int | None):
    """All snapshots (oldest first), grouped by market: (realm, auction house)."""
    clauses, params = [], []
    if realm:
        clauses.append("realm = ? COLLATE NOCASE")
        params.append(realm)
    if faction:
        clauses.append("house = ? COLLATE NOCASE")
        params.append(faction)
    if since:
        clauses.append("ts >= ?")
        params.append(since)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    have = {r[1] for r in conn.execute("PRAGMA table_info(snapshots)")}
    extra = "".join(f", {c}" for c in ("no_buyout", "auctions") if c in have)
    snaps = conn.execute(f"SELECT id, ts, tz_offset, realm, house AS faction{extra} FROM snapshots{where} ORDER BY ts",
                         params).fetchall()
    markets: dict[tuple[str, str], list] = defaultdict(list)
    for s in snaps:
        markets[(s["realm"], s["faction"] or "")].append(s)
    return markets


def _rows(conn: sqlite3.Connection, snapshot_ids: list[str]) -> dict[str, dict[str, tuple]]:
    """snapshot id -> key -> (quantity, min, p10, p25, p50, auctions, max)."""
    out: dict[str, dict[str, tuple]] = {}
    for sid in snapshot_ids:
        out[sid] = {r[0]: r[1:] for r in conn.execute(
            "SELECT key, quantity, min, p10, p25, p50, auctions, max FROM prices WHERE snapshot_id = ?", (sid,))}
    return out


def _vendor(conn: sqlite3.Connection) -> dict[str, int]:
    """key -> vendor sell price per unit (copper), if the database records it."""
    if "vendor" not in {r[1] for r in conn.execute("PRAGMA table_info(items)")}:
        return {}
    return {r[0]: r[1] for r in conn.execute("SELECT key, vendor FROM items WHERE vendor IS NOT NULL")}


def _suffixed(conn: sqlite3.Connection) -> set[str]:
    """Item IDs known to have random-suffix keys ("N:suffix")."""
    return {str(r[0]) for r in conn.execute("SELECT DISTINCT item_id FROM items WHERE key LIKE '%:%'")}


def _listings(conn: sqlite3.Connection, snapshot_ids: list[str]) -> dict[str, dict[str, list]]:
    """key -> snapshot id -> [(price, band)], if the database records individual listings."""
    out: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'listings'").fetchone():
        return out
    for i in range(0, len(snapshot_ids), 500):
        chunk = snapshot_ids[i:i + 500]
        for sid, key, price, band in conn.execute(
                f"SELECT snapshot_id, key, price, band FROM listings WHERE snapshot_id IN ({','.join('?' * len(chunk))})",
                chunk):
            out[key][sid].append((price, band))
    return out


def _field(snap, name: str):
    try:
        return snap[name]
    except (KeyError, IndexError):
        return None


def no_buyout_share(snap) -> float | None:
    """Share of a snapshot's auctions without a buyout price; None if unknown."""
    return _share(_field(snap, "no_buyout"), _field(snap, "auctions"))


class Market:
    """One market's snapshots, indexed once so that each snapshot can be judged quickly."""

    def __init__(self, snaps: list, rows: dict[str, dict[str, tuple]], vendor: dict | None = None,
                 listings: dict | None = None, suffixed: set | None = None):
        self.snaps = snaps
        self.ts = [s["ts"] for s in snaps]
        self.day = [(s["ts"] + (_field(s, "tz_offset") or 0)) // 86400 for s in snaps]   # local day number
        self.share = [no_buyout_share(s) for s in snaps]
        self.at = [rows[s["id"]] for s in snaps]
        hist: dict[str, tuple[list, list]] = {}     # key -> (snapshot indexes, rows), oldest first
        for j, snap_rows in enumerate(self.at):
            for key, row in snap_rows.items():
                h = hist.get(key)
                if h is None:
                    hist[key] = ([j], [row])
                else:
                    h[0].append(j)
                    h[1].append(row)
        self.hist = hist
        self.vendor = vendor or {}
        bases = set(suffixed or ())
        bases.update(k.split(":", 1)[0] for k in hist if ":" in k)
        self.pooled = {k for k in hist if ":" not in k and k in bases}     # R0
        pos = {s["id"]: j for j, s in enumerate(snaps)}
        self.listings: dict[str, dict[int, list]] = {}   # key -> snapshot index -> [(price, band)]
        for key, by_snap in (listings or {}).items():
            mine = {pos[sid]: v for sid, v in by_snap.items() if sid in pos}
            if mine:
                self.listings[key] = mine
        self._families: dict[str, list] | None = None
        self._good: dict = {}
        self._next: dict = {}
        self._clears: dict = {}
        self._pairs: dict = {}

    def broken(self, j: int, threshold: float | None) -> bool:
        return is_broken(self.share[j], threshold)

    def good(self, threshold: float | None) -> list[bool]:
        """For each snapshot, whether it is complete (not broken)."""
        if threshold not in self._good:
            self._good[threshold] = [not self.broken(j, threshold) for j in range(len(self.ts))]
        return self._good[threshold]

    def next_scans(self, threshold: float | None) -> list:
        """For each snapshot, the index of the next one that isn't broken (None if there is none)."""
        if threshold not in self._next:
            nxt, following = [None] * len(self.ts), None
            for j in range(len(self.ts) - 1, -1, -1):
                nxt[j] = following
                if not self.broken(j, threshold):
                    following = j
            self._next[threshold] = nxt
        return self._next[threshold]

    def vendor_of(self, key: str) -> int | None:
        v = self.vendor.get(key)
        if v is None and ":" in key:                # suffixes share the base item's vendor price
            v = self.vendor.get(key.split(":", 1)[0])
        return v

    def families(self) -> dict[str, list]:
        if self._families is None:
            self._families = defaultdict(list)
            for key in self.hist:
                if ":" in key:
                    self._families[key.split(":", 1)[0]].append(key)
        return self._families

    def clears(self, key: str, cfg: Settings) -> list[tuple]:
        """Per sighting of `key` (R5): (cleared by the next good scan, that scan's index,
        index of the first scan where the price reappeared, or None)."""
        ck = (key, cfg.max_clear_gap, cfg.max_no_buyout, cfg.clear_rise, cfg.relist_seconds,
              cfg.relist_tolerance, cfg.relist_min)
        if ck in self._clears:
            return self._clears[ck]
        nxt = self.next_scans(cfg.max_no_buyout)
        out = []
        for j, row in zip(*self.hist[key]):
            nx = nxt[j]
            if self.broken(j, cfg.max_no_buyout) or nx is None or self.ts[nx] - self.ts[j] > cfg.max_clear_gap:
                out.append((False, None, None))
                continue
            later = self.at[nx].get(key)
            if later is not None and not (_auctions(later) < _auctions(row)
                                          and later[1] > row[1] * (1 + cfg.clear_rise)):
                out.append((False, nx, None))
                continue
            again = None
            if cfg.relist_seconds:
                price = row[1]
                tolerance = max(cfg.relist_min, cfg.relist_tolerance * price)
                for j2 in range(nx, len(self.ts)):
                    if self.ts[j2] - self.ts[nx] > cfg.relist_seconds:
                        break
                    r2 = self.at[j2].get(key)
                    if r2 is not None and any(abs(p - price) <= tolerance for p in r2[1:5]):
                        again = j2
                        break
            out.append((True, nx, again))
        self._clears[ck] = out
        return out

    def listing_pairs(self, key: str, gaps: tuple, threshold: float | None) -> list[tuple]:
        """(snapshot index, next good snapshot index, prices sold early, listings still there next,
        listings) for each snapshot whose listings of `key` can be compared with the next good one (R8)."""
        ck = (key, gaps, threshold)
        if ck in self._pairs:
            return self._pairs[ck]
        limit = dict(gaps)
        nxt = self.next_scans(threshold)
        mine = self.listings.get(key, {})
        out = []
        for j in sorted(mine):
            nx = nxt[j]
            if nx is None or self.broken(j, threshold):
                continue
            if key not in self.at[nx]:
                later = ()                  # nothing listed any more
            elif nx in mine:
                later = mine[nx]
            else:
                continue                    # still listed, but its listings weren't recorded
            gap = self.ts[nx] - self.ts[j]
            left = Counter(p for p, _ in later)
            by_price = defaultdict(list)
            for p, band in mine[j]:
                by_price[p].append(band)
            sold, stayed = [], 0
            for p, bands in by_price.items():
                keep = min(len(bands), left[p])
                stayed += keep
                # the listings that went are taken to be the ones closest to expiring
                bands.sort(key=lambda b: -1 if b is None else b)
                for band in bands[:len(bands) - keep]:
                    if band in limit and gap < limit[band]:
                        sold.append(p)
            out.append((j, nx, sold, stayed, len(mine[j])))
        self._pairs[ck] = out
        return out

    def sold_early(self, key: str, lo: int, index: int, gaps: tuple,
                   threshold: float | None) -> tuple[list, float | None]:
        """Prices of listings in snapshots lo..index-1 that sold early (judged no later than
        snapshot `index`), and the share of the listings seen there that did."""
        sold, seen, prev_next, prev_stayed = [], 0, None, 0
        for j, nx, s, stayed, n in self.listing_pairs(key, gaps, threshold):
            if lo <= j and nx <= index:
                seen += n - (prev_stayed if prev_next == j else 0)     # listings new in snapshot j
                sold += s
                prev_next, prev_stayed = nx, stayed
        return sold, (len(sold) / seen if seen else None)


# --------------------------------------------------------------------------- judging

class _Window:
    """The history window before one snapshot of a market."""

    def __init__(self, market: Market, index: int, cfg: Settings, names: dict[str, str]):
        self.m = market
        self.index = index
        self.lo = self.start(cfg.history_seconds)
        self.n = index - self.lo
        self.target = market.snaps[index]
        self.names = names
        self._suffix: dict = {}     # (look-back start, broken threshold, premium_min_items) -> suffix_refs()

    def start(self, seconds: int) -> int:
        """Index of the first snapshot within `seconds` before this one."""
        ts = self.m.ts
        return bisect_left(ts, ts[self.index] - seconds, 0, self.index)

    def thin_lo(self, cfg: Settings) -> int:
        """First snapshot of the history thin items take their usual price from (R9)."""
        return self.start(cfg.thin_history_seconds) if cfg.thin_history_seconds else self.lo

    def span(self, key: str) -> tuple[int, int]:
        """Positions in `key`'s history of the window's first snapshot and of this one."""
        idx = self.m.hist[key][0]
        b = bisect_left(idx, self.index)
        return bisect_left(idx, self.lo, 0, b), b

    def suffix_refs(self, cfg: Settings) -> tuple[dict[str, dict[str, float]], dict[str, float]]:
        """R6: (base item -> suffix -> reference price, suffix -> premium), from the good scans in
        the thin look-back window before this snapshot. A suffix key's reference price is its median
        cheapest price over at least _REF_SIGHTINGS sightings. A suffix's premium is the median, over
        items with at least _PREMIUM_FAMILY referenced suffixes, of its reference price divided by
        the item's median reference price; suffixes seen on fewer than `premium_min_items` such
        items have none (1.0)."""
        lo = self.thin_lo(cfg)
        ck = (lo, cfg.max_no_buyout, cfg.premium_min_items)
        if ck in self._suffix:
            return self._suffix[ck]
        m = self.m
        good = m.good(cfg.max_no_buyout)
        refs: dict[str, dict[str, float]] = {}
        for base, keys in m.families().items():
            by = {}
            for k in keys:
                idx, rws = m.hist[k]
                a = bisect_left(idx, lo)
                b = bisect_left(idx, self.index, a)
                mins = [rws[p][1] for p in range(a, b) if good[idx[p]]]
                if len(mins) >= _REF_SIGHTINGS:
                    by[k.split(":", 1)[1]] = statistics.median(mins)
            if by:
                refs[base] = by
        ratios: dict[str, list] = defaultdict(list)
        for by in refs.values():
            if len(by) >= _PREMIUM_FAMILY:
                mid = statistics.median(by.values())
                if mid > 0:
                    for suffix, ref in by.items():
                        ratios[suffix].append(ref / mid)
        premium = {sfx: statistics.median(v) for sfx, v in ratios.items() if len(v) >= cfg.premium_min_items}
        self._suffix[ck] = refs, premium
        return refs, premium

    def family_ref(self, key: str, cfg: Settings) -> float | None:
        """R6: the median reference price of the other suffixes of `key`'s item, times `key`'s
        suffix premium; None if fewer than `family_min` other suffixes have one."""
        refs, premium = self.suffix_refs(cfg)
        base, suffix = key.split(":", 1)
        others = [ref for sfx, ref in refs.get(base, {}).items() if sfx != suffix]
        if len(others) < cfg.family_min:
            return None
        return statistics.median(others) * premium.get(suffix, 1.0)


class _Hist:
    __slots__ = ("thin", "observations", "days", "trimmed", "hi", "start", "lo", "values", "lows")


def _history(w: _Window, key: str, a: int, b: int, cfg: Settings) -> _Hist | str:
    """The earlier sightings of `key` its usual price is built from, or the reason there aren't
    enough. a..b-1 are the positions of the history window's sightings in `key`'s history."""
    n = b - a
    if n < cfg.min_seen or n < cfg.min_presence * w.n:
        return "history"
    m = w.m
    idx, rws = m.hist[key]
    h = _Hist()
    h.trimmed, h.hi, h.start, h.lo = 0, None, a, w.lo
    h.thin = statistics.median([r[0] for r in rws[a:b]]) <= (cfg.thin_qty_suffix if ":" in key else cfg.thin_qty)
    if not h.thin:                                              # stackables: the original rule
        h.observations = n
        h.days = len({m.day[j] for j in idx[a:b]})
        h.values, h.lows = sorted(r[2] for r in rws[a:b]), None
        return h
    h.lo = w.thin_lo(cfg)                                       # R9
    h.start = bisect_left(idx, h.lo, 0, b)
    js, obs = idx[h.start:b], rws[h.start:b]
    if cfg.collapse_repeats:                                    # R1
        nxt = m.next_scans(cfg.max_no_buyout)
        cj, co, last_j, last_row = [], [], None, None
        for j, row in zip(js, obs):
            if last_j is None or (j != last_j + 1 and j != nxt[last_j]) or row[:5] != last_row[:5]:
                cj.append(j)
                co.append(row)
                last_row = row
            last_j = j
        js, obs = cj, co
    recent = [j for j in js if j >= w.lo]           # the checks use the history window
    h.observations = len(recent)
    if len(recent) < cfg.min_seen:
        return "repeats"
    if len({m.day[j] for j in recent}) < cfg.min_days:          # R2
        return "days"
    h.days = len({m.day[j] for j in js})
    if cfg.trim_ratio:                                          # R3
        mid = statistics.median([r[2] for r in obs])
        if mid > 0:
            h.hi = cfg.trim_ratio * mid
            keep = [k for k, r in enumerate(obs) if r[2] <= h.hi]
            h.trimmed = len(obs) - len(keep)
            if h.trimmed:
                js, obs = [js[k] for k in keep], [obs[k] for k in keep]
    if cfg.per_day:                                             # R2
        by_day: dict[int, list] = {}
        for j, row in zip(js, obs):
            by_day.setdefault(m.day[j], []).append(row)
        h.values = sorted(statistics.median([r[2] for r in day]) for day in by_day.values())
        h.lows = sorted(min(r[1] for r in day) for day in by_day.values())
    else:
        h.values = sorted(r[2] for r in obs)
        h.lows = sorted(r[1] for r in obs)
    return h


def _base_usual(h: _Hist, cfg: Settings) -> tuple[float, str, list]:
    """(usual price, method, the prices it was taken from) before R5 to R8."""
    if h.thin and cfg.thin_quantile is not None:                # R4
        return _quantile(h.lows, cfg.thin_quantile), "low", h.lows
    return statistics.median(h.values), ("days" if h.thin and cfg.per_day else "median"), h.values


def _judge(w: _Window, key: str, now: tuple, a: int, b: int, cfg: Settings) -> Deal | str:
    """A deal for `key` in the window's snapshot, or the reason it isn't one."""
    m = w.m
    if cfg.skip_pooled and key in m.pooled:                     # R0
        return "pooled"
    h = _history(w, key, a, b, cfg)
    if isinstance(h, str):
        return h
    idx, rws = m.hist[key]
    qty, pmin, p10, p25, p50 = now[:5]
    usual, method, series = _base_usual(h, cfg)
    cleared, sold, sell_rate, family_ref = None, [], None, None
    if h.thin:
        if cfg.listings and key in m.listings:                  # R8
            sold, sell_rate = m.sold_early(key, h.lo, w.index, cfg.expiry_gaps, cfg.max_no_buyout)
            if len(sold) >= cfg.min_sold_early:
                series = sorted(sold)
                usual, method = statistics.median(series), "sold"
        if pmin > usual * (1 - cfg.discount):
            return "price"                                      # R5 and R6 only lower the usual price
        if method != "sold":
            if cfg.max_clear_gap:                               # R5
                found = m.clears(key, cfg)
                cleared = [rws[k][1] for k in range(h.start, b)
                           if found[k][0] and found[k][1] <= w.index
                           and (found[k][2] is None or found[k][2] > w.index)
                           and (h.hi is None or rws[k][1] <= h.hi)]
            if cfg.family_ratio and ":" in key:                 # R6
                family_ref = w.family_ref(key, cfg)
                if (family_ref and usual > cfg.family_ratio * family_ref
                        and not _backed(cleared or [], usual, cfg)):
                    usual, method = cfg.family_ratio * family_ref, "family"
    if usual <= 0 or usual < cfg.min_usual:
        return "cheap item"
    buy_below = usual * (1 - cfg.discount)
    if pmin > buy_below:
        return "price"
    mid = statistics.median(series)
    q1, _, q3 = statistics.quantiles(series, n=4, method="inclusive") if len(series) > 1 else (mid,) * 3
    spread = (q3 - q1) / mid if mid > 0 else 0.0
    if cfg.max_spread is not None and spread > cfg.max_spread:
        return "jumpy"

    cheap_for, k = 0, b - 1                 # earlier snapshots in a row with the item this cheap
    while k >= a and idx[k] == w.index - 1 - cheap_for and rws[k][1] <= buy_below:
        cheap_for += 1
        k -= 1
    if cheap_for and not cfg.include_stale:
        return "stale"
    if h.thin and cfg.thin_stale_seconds and not cfg.include_stale:      # R10
        good = m.good(cfg.max_no_buyout)
        first = bisect_left(m.ts, m.ts[w.index] - cfg.thin_stale_seconds, 0, w.index)
        if any(good[idx[k]] and rws[k][1] <= buy_below for k in range(bisect_left(idx, first, 0, b), b)):
            return "recent"

    # After buying the cheap units you compete with the next listing up. Its price is at most
    # the first current percentile above buy_below. If every percentile is that cheap and there
    # are more than a couple of units, the whole market has moved down: not a deal.
    above = [p for p in (p10, p25, p50) if p > buy_below]
    if above:
        nxt = above[0]
    elif qty <= 2:
        top = now[6] if len(now) > 6 else None                  # R11: the other listing
        nxt = top if cfg.next_max and top is not None and top > buy_below else None
    else:
        return "market drop"
    own = usual
    if cleared is not None:                                     # R5, thin items only
        if cfg.cap_cleared and cleared:
            own = min(own, statistics.median(cleared))
        if cfg.require_cleared and not _backed(cleared, own if nxt is None else min(own, nxt), cfg):
            return "unproven"
    if h.thin:
        own *= cfg.thin_resale                                  # haircut: on the usual price only
    relist = own if nxt is None else min(own, nxt)              # a real listing up is undercut, not cut
    resale = relist * (1 - AH_CUT)

    # best provable lower bound on profit: "at least N units cost at most P"
    best = (0.0, 1, pmin)
    for (_, frac), price in zip(FRACTIONS, (pmin, p10, p25, p50)):
        if price > buy_below:
            break
        n = 1 if frac is None else max(1, math.ceil(frac * qty))
        gain = n * (resale - price)
        if gain > best[0]:
            best = (gain, n, price)
    profit, units, buy_at = best
    if profit < cfg.min_profit:
        return "profit"
    seen = rws[a:b]
    target = w.target
    return Deal(
        realm=target["realm"], faction=target["faction"] or "", key=key,
        name=w.names.get(key) or f"item {key}", ts=target["ts"],
        price=pmin, usual=usual, buy_below=buy_below, units=units, buy_at=buy_at,
        resale=relist, profit_unit=resale - pmin, profit=profit, quantity=qty,
        usual_qty=statistics.median(r[0] for r in seen), seen=len(seen), history=w.n,
        spread=spread, dip_rate=sum(r[1] <= pmin for r in seen) / len(seen), cheap_for=cheap_for,
        observations=h.observations, days=h.days, method=method, trimmed=h.trimmed, thin=h.thin,
        cleared=None if cleared is None else len(cleared), family_ref=family_ref,
        sold_early=len(sold), sell_rate=sell_rate, vendor=m.vendor_of(key) if cfg.vendor else None,
    )


def _blame(w: _Window, key: str, now: tuple, a: int, b: int, cfg: Settings) -> str:
    """Which restriction removed a deal the loose finder flags: turn them on one at a time, in
    order, and take the last one that turned a deal into no deal."""
    cur, was_deal, label = loose(cfg), True, "other"
    for name, fields in RESTRICTIONS:
        values = {f: getattr(cfg, f) for f in fields}
        if all(getattr(cur, f) == v for f, v in values.items()):
            continue                        # this restriction is off in cfg
        cur = replace(cur, **values)
        res = _judge(w, key, now, a, b, cur)
        is_deal = isinstance(res, Deal)
        if was_deal and not is_deal:
            label = _label(name, res)
        was_deal = is_deal
    return label


def deals_at(index: int, snaps: list, rows: dict[str, dict[str, tuple]], names: dict[str, str],
             cfg: Settings, market: Market | None = None, tally: Tally | None = None) -> list[Deal]:
    """Deals in snaps[index], judged against the snapshots before it in the history window.

    Pass a Market built from the same snaps and rows to reuse it across snapshots, and a Tally
    to count what the restrictions removed.
    """
    m = market or Market(snaps, rows)
    w = _Window(m, index, cfg, names)
    if not w.n:
        return []
    base = loose(cfg) if tally is not None else None
    keep_off = 1 - cfg.discount
    lo_any = min(w.lo, w.thin_lo(cfg))
    out: list[Deal] = []
    for key, now in m.at[index].items():
        idx, rws = m.hist[key]
        b = bisect_left(idx, index)
        a = bisect_left(idx, w.lo, 0, b)
        if b - a < cfg.min_seen or b - a < cfg.min_presence * w.n:
            continue
        # The usual price never exceeds the highest earlier p10, except from sold listings (R8).
        if not (cfg.listings and key in m.listings) and \
                now[1] > max((r[2] for r in rws[bisect_left(idx, lo_any, 0, a):b]), default=0) * keep_off:
            continue
        res = _judge(w, key, now, a, b, cfg)
        if isinstance(res, Deal):
            out.append(res)
        if tally is not None:
            was = isinstance(_judge(w, key, now, a, b, base), Deal)
            if isinstance(res, Deal):
                tally.kept += was
                tally.new += not was
            elif was:
                tally.cast[_blame(w, key, now, a, b, cfg)] += 1
    out.sort(key=lambda d: -d.profit)
    return out


def _names(conn: sqlite3.Connection) -> dict[str, str]:
    return {r[0]: r[1] for r in conn.execute("SELECT key, name FROM items WHERE name IS NOT NULL")}


def _market(conn: sqlite3.Connection, snaps: list, cfg: Settings, vendor: dict,
            suffixed: set) -> tuple[dict, Market]:
    ids = [s["id"] for s in snaps]
    rows = _rows(conn, ids)
    return rows, Market(snaps, rows, vendor, _listings(conn, ids) if cfg.listings else None, suffixed)


def _look_back(cfg: Settings) -> int:
    return max(cfg.history_seconds, cfg.thin_history_seconds or 0)


def find_deals(conn: sqlite3.Connection, cfg: Settings, *, realm=None, faction=None,
               tally: Tally | None = None) -> list[Deal]:
    """Deals in the newest snapshot of each market (realm and auction house)."""
    names = _names(conn)
    vendor = _vendor(conn) if cfg.vendor else {}
    suffixed = _suffixed(conn) if cfg.skip_pooled else set()
    out: list[Deal] = []
    for snaps in _load(conn, realm, faction, None).values():
        earliest = snaps[-1]["ts"] - _look_back(cfg)
        snaps = [s for s in snaps if s["ts"] >= earliest]
        rows, market = _market(conn, snaps, cfg, vendor, suffixed)
        out += deals_at(len(snaps) - 1, snaps, rows, names, cfg, market=market, tally=tally)
    out.sort(key=lambda d: -d.profit)
    return out


def broken_scans(conn: sqlite3.Connection, threshold: float, *, realm=None, faction=None) -> list[tuple]:
    """(realm, auction house, share of auctions without a buyout) for each market whose newest
    snapshot looks incomplete: more than `threshold` of its auctions have no buyout."""
    out = []
    for (r, f), snaps in _load(conn, realm, faction, None).items():
        share = no_buyout_share(snaps[-1])
        if is_broken(share, threshold):
            out.append((r, f, share))
    return out


@dataclass
class Backtest:
    snapshots: int = 0          # snapshots that had a following snapshot soon enough to check
    deals: int = 0
    gone: int = 0               # cheapest price was back above buy-below in the next snapshot
    partly: int = 0             # still cheap, but fewer units listed
    still: int = 0              # same or more units still listed that cheap
    delisted: int = 0           # item not listed at all in the next snapshot
    profit_gone: float = 0.0    # estimated profit of deals that were gone
    normal: int = 0             # comparison: cheapest listings at a normal price (within 10% of usual)
    normal_gone: int = 0        # ... whose price was gone by the next snapshot


def backtest(conn: sqlite3.Connection, cfg: Settings, *, max_gap: int = 3 * 3600,
             realm=None, faction=None, since=None, tally: Tally | None = None) -> Backtest:
    """Replay every snapshot: were its deals gone in the next good snapshot (bought, or cancelled)?"""
    names = _names(conn)
    vendor = _vendor(conn) if cfg.vendor else {}
    suffixed = _suffixed(conn) if cfg.skip_pooled else set()
    bt = Backtest()
    for snaps in _load(conn, realm, faction, since).values():
        rows, market = _market(conn, snaps, cfg, vendor, suffixed)
        following = market.next_scans(cfg.max_no_buyout)       # broken scans are looked past
        for i in range(1, len(snaps) - 1):
            j = following[i]
            if j is None or snaps[j]["ts"] - snaps[i]["ts"] > max_gap:
                continue
            bt.snapshots += 1
            nxt = rows[snaps[j]["id"]]
            _baseline(bt, i, snaps, rows, nxt, cfg)
            for d in deals_at(i, snaps, rows, names, cfg, market=market, tally=tally):
                bt.deals += 1
                r = nxt.get(d.key)
                if r is None:
                    bt.delisted += 1
                    bt.gone += 1
                    bt.profit_gone += d.profit
                elif r[1] > d.buy_below:
                    bt.gone += 1
                    bt.profit_gone += d.profit
                elif r[0] < d.quantity:
                    bt.partly += 1
                else:
                    bt.still += 1
    return bt


def _baseline(bt: Backtest, index: int, snaps: list, rows: dict, nxt: dict, cfg: Settings) -> None:
    """How often an ordinary cheapest listing disappears between two snapshots (`nxt` is the
    next good snapshot's rows)."""
    earliest = snaps[index]["ts"] - cfg.history_seconds
    earlier = [rows[s["id"]] for s in snaps[:index] if s["ts"] >= earliest]
    for key, (_, pmin, *_rest) in rows[snaps[index]["id"]].items():
        seen = [r[key] for r in earlier if key in r]
        if len(seen) < cfg.min_seen or len(seen) < cfg.min_presence * len(earlier):
            continue
        usual = statistics.median(r[2] for r in seen)
        if not 0.9 * usual <= pmin <= 1.1 * usual:
            continue
        bt.normal += 1
        r = nxt.get(key)
        bt.normal_gone += r is None or r[1] > pmin
