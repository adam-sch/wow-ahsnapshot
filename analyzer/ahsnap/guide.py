"""Usual prices for the addon's tooltips: what an item often dips to ("buy at"), what a listing usually gets
("sell at"), and the highest price of each of the last seven days. For the player's own auction house, worked out
again at every import from the feed's hours and the player's own scans.

The seven days replace the peaks of Tuesday and Saturday nights: over 12-14 to 12-24, only 3 to 5% of 710 items had
the high of their week on such a night, no more than on any other. What did hold on later days (6,828 cases,
12-21 to 12-23) is how many of the seven days were at least 10% dearer than now: with 5 to 7 of them the price rose
10% within a day in 62% of cases, with 2 to 4 in 38%, with 0 or 1 in 18%.

The settings of buy and sell were chosen on 2026-12-14 to 12-21, judged only on later days than the ones a
price was made from. In that test a dip to "buy at" came within 48 hours for 79% of items, and a listing at
"sell at" sold within 48 hours for about 7 in 10. A second test on 12-16 to 12-19 found much the same, but that
is the week the settings came from.

How sure a price is (level()) rests mostly on how well the last ten days' prices were foreseen by the days
before them. Over 12-06 to 12-19 the usual price was within 10% of the next two days' in 76% of "high" cases,
within 20% in 72% of "medium" and within 35% in 70% of "low" ones; items left out were off by more.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from . import chance, hotfixes, ledger, periods, umbral
from .market import CUT, HOUSE, PLAN_TZ

LOOK_H = 168                       # hours of prices behind buy and sell, the later ones counting more
HALF_LIFE_H = 24
BUY_Q, SELL_Q = 0.25, 0.70
MIN_HOURS = 24                     # with a price; 48 were no better in the test
MOVED_UP, MOVED_DOWN = 1.5, 0.67   # now over this times "sell at" or under this times "buy at": the price has moved
# peaks
HISTORY_D = 14                     # days of scans anything here looks at
HIGH_D = 7
DEARER = 1.10                      # times the price now: a day that high was a better one to sell on
HELD_S = 110 * 60                  # a price counts when the scans of the next two hours or so still had it
GAP_S = 75 * 60                    # with no more than this between them
FREAK = 5                          # times the usual cheapest price: somebody's dream, not a price
SHELF = 0.2                        # a scan with less than this share of the usual units on sale does not count
FEED_LAG_S = 25 * 60               # a scan the feed labels 14:00 was taken between about 14:15 and 14:35
OPENS_H = 9                        # Pacific: a day's high is one between 09:00 and midnight, when the player lists
RATE_MAX_AGE = 2 * 3600            # points are labelled by the hour: up to about an hour and a half old in truth
# what you hold
MIN_GAIN = 0.05                    # least profit, as a share of what it cost, to call a price good enough
TOP = 1.3                          # times the usual selling price: listings above that were rarely reached again
DEPOSIT_SHARE = 0.25               # list for the longest time whose deposit is at most this share of the profit
OWN_SHARE = {2: 0.25, 8: 0.5, 72: 2.0}     # of an hour's flow, by hours on sale (72: relisted over three days)
MORE = 0.10                        # list more than one surely sells while all deposits stay under this share of the profit on that
FLOW_PER_SOLD = 5                  # flow() against the regional sales figure, where there are too few hours


@dataclass
class Point:
    ts: int
    minp: float
    mkt: float
    qty: float
    n: float | None = None         # auctions
    med: float | None = None       # median asking price of the units on sale


@dataclass
class Guide:
    key: str
    buy: int = 0                   # copper; 0 = not known
    sell: int = 0
    high: int = 0                  # highest price of the last 7 days, and when (unix seconds)
    high_at: int = 0
    week: list = field(default_factory=list)       # the highest price of each of the last 7 finished days, oldest first; 0 = not known
    sure: int = 0                  # 3 high, 2 medium, 1 low, 0 not shown
    now: int | None = None         # latest cheapest listing
    mid: float | None = None       # median market value of the last 3 whole days
    flow: float = 0.0              # units that change hands here in an hour, see flow()
    name: str = ""
    only_held: bool = False        # shown because the player holds it, not because its price can be trusted
    hotfix: bool = False           # named in a note of the last week: old prices may no longer hold
    pts: list = field(default_factory=list, repr=False)     # the last week's hours
    # the chances, see chance.py
    day: int = 0                   # median market value of the last 24 hours; 0 = no rating of a buy
    start: int = 0
    stock: int = 0                 # units usually on sale
    glut: bool = False             # far more than that now
    low: int = 0                   # the cheapest price of the last 24 hours
    won: float = 0.0
    peaks: list = field(default_factory=list)      # empty = no rating of a listing
    cost: float = 0.0              # of a unit, for as many as chance.py buys
    good: float | None = None      # chance that buying at `cost` makes gold
    sells: float | None = None     # chance that a listing just under `now` sells
    sells_at: float | None = None  # and one at `sell`


def _floor3(copper: float) -> int:
    """Rounded down to three digits, so a price is never a little too good."""
    if copper < 1:
        return 0
    step = 10 ** max(0, int(math.log10(copper)) - 2)
    return int(copper // step * step)


def name_of(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT name FROM items WHERE key = ?", (key,)).fetchone()
    return row and row[0]


def _houses(conn: sqlite3.Connection) -> list[tuple[str, int]]:
    return [(r, h) for r, h in conn.execute("SELECT DISTINCT region, house_id FROM ext_scans WHERE source = ? AND house = ?",
                                            (umbral.SOURCE, HOUSE))]


def _feed(conn: sqlite3.Connection, key: str, since: int, until: int):
    """(time, cheapest, market value, units, auctions or None, median) of the feed's hours; a stored scan wins over the
    item's history. umbral.series() reads the same rows, but looks through every house: too slow for a thousand items."""
    for region, house_id in _houses(conn):
        rows = {r[0]: r for r in conn.execute(
            "SELECT ts, minp, mkt, COALESCE(qty, 0), NULL, med FROM ext_hourly WHERE source = ? AND region = ? AND house_id = ? AND key = ? "
            "AND ts BETWEEN ? AND ? AND minp > 0 AND mkt > 0", (umbral.SOURCE, region, house_id, key, since, until))}
        rows.update({r[0]: r for r in conn.execute(
            "SELECT s.updated, p.minp, p.mkt, COALESCE(p.qty, 0), p.n, p.med FROM ext_scans s JOIN ext_prices p ON p.scan_id = s.id AND p.key = ? "
            "WHERE s.source = ? AND s.region = ? AND s.house_id = ? AND s.updated BETWEEN ? AND ? AND p.minp > 0 AND p.mkt > 0",
            (key, umbral.SOURCE, region, house_id, since, until))})
        yield from rows.values()


def _own(conn: sqlite3.Connection, key: str, since: int, until: int):
    """The same of the player's own complete scans."""
    return conn.execute("SELECT s.ts, p.min, p.p10, p.quantity, p.auctions, p.p50 FROM prices p JOIN snapshots s ON s.id = p.snapshot_id "
                        "WHERE p.key = ? AND s.house = ? AND s.no_buyout < 0.05 * s.auctions AND s.ts BETWEEN ? AND ?", (key, HOUSE, since, until))


def points(conn: sqlite3.Connection, key: str, at_ts: int, look_h: int) -> list[Point]:
    """One point per clock hour: the feed's scan and the player's own scans of that hour, their median. For the last hour it
    is the newest of them: prices can double within an hour, and an average of old and new was never asked by anybody."""
    since = at_ts - look_h * 3600
    found: dict[int, list[tuple]] = defaultdict(list)
    for ts, *row in (*_feed(conn, key, since, at_ts), *_own(conn, key, since, at_ts)):
        found[ts // 3600].append((ts, *row))
    out, last = [], max(found, default=0)
    for h, rows in sorted(found.items()):
        if h == last:
            rows = [max(rows, key=lambda r: r[0])]
        _, low, mkt, qty, n, med = zip(*rows)
        n, med = [x for x in n if x is not None], [x for x in med if x]
        out.append(Point(h * 3600, statistics.median(low), statistics.median(mkt), statistics.median(qty),
                         statistics.median(n) if n else None, statistics.median(med) if med else None))
    return out


def under(p: Point, price: float) -> float:
    """About how many units were on sale for less than `price`, from what is known of the book: the cheapest,
    the average of the cheapest 15% and the median. Never more than half of it."""
    if price <= p.minp:
        return 0.0
    marks = _marks(p)
    for (x0, s0), (x1, s1) in zip(marks, marks[1:]):
        if price <= x1:
            return p.qty * (s0 + (s1 - s0) * (price - x0) / (x1 - x0) if x1 > x0 else s0)
    return p.qty * 0.50


def _marks(p: Point) -> list[tuple[float, float]]:
    """(price, share of the units on sale up to it): what is known of a point's book."""
    mkt, med = max(p.mkt, p.minp), max(p.med or 0, p.mkt, p.minp)
    return [(p.minp, min(0.05, 1 / (p.n or 50))), (mkt, 0.10), (med, 0.50)]


def price_at(p: Point, units: float) -> float:
    """About the price at which that many units are reached, from the cheapest up."""
    share, marks = units / max(1, p.qty), _marks(p)
    for (x0, s0), (x1, s1) in zip(marks, marks[1:]):
        if share <= s1:
            return x0 + (x1 - x0) * max(0.0, share - s0) / (s1 - s0)
    return marks[-1][0]


def average_cost(p: Point, units: float) -> float:
    """About what a unit costs on average when that many are bought, from the cheapest up."""
    share, marks = min(0.5, units / max(1, p.qty)), _marks(p)
    paid = min(share, marks[0][1]) * p.minp
    for (x0, s0), (x1, s1) in zip(marks, marks[1:]):
        part = min(share, s1) - s0
        if part > 0:
            paid += part * (x0 + (x1 - x0) * part / (s1 - s0) / 2)
    return paid / share


def flow(pts: list[Point], at_ts: int) -> float:
    """Units gone from under the next cheapest price in an hour, averaged over the last week. That is what
    buyers, resellers and cancellations take off the market together, not sales alone: compared with
    15-minute scans and our own sales, one seller gets a part of it (OWN_SHARE)."""
    last = [p for p in pts if p.ts > at_ts - LOOK_H * 3600]
    gone = [under(a, b.minp) for a, b in zip(last, last[1:]) if b.ts - a.ts == 3600]
    return statistics.mean(gone) if len(gone) >= 12 else 0.0


def item_flow(conn: sqlite3.Connection, key: str, pts: list[Point], at_ts: int) -> float:
    """flow(), or with too few hours what the regional sales figure suggests."""
    sales = umbral.sales(conn, key)
    return flow(pts, at_ts) or FLOW_PER_SOLD * ((sales["sold_per_day"] if sales else 0) or 0) / 24


def own_units(flow_h: float, hours: int) -> int:
    """Units one seller can expect to get rid of with a listing that long."""
    return int(OWN_SHARE.get(hours, 0.25) * flow_h)


def list_units(flow_h: float, hours: int, deposit: float, profit: float) -> int:
    """Units worth listing: what sells for sure, and more while the deposits for all of it stay a small share of the
    profit on that. In the replay of 2026-12-23 stock sold more than twice as fast this way, for about the same gold."""
    sells = max(1, own_units(flow_h, hours))
    return max(sells, int(MORE * sells * profit / deposit)) if deposit > 0 else 10 ** 9


def quantile(values: list[tuple[float, float]], q: float) -> float:
    """The first value whose share of the weight, from the cheapest up, reaches q."""
    values = sorted(values)
    need, run = q * sum(w for _, w in values), 0.0
    for v, w in values:
        run += w
        if run >= need:
            return v
    return values[-1][0]


def target(g: Guide, cost: float | None, lost: float = 0.0) -> int:
    """The price to wait for with what you hold: its usual selling price, or more when you paid more."""
    return max(g.sell, math.ceil((cost * (1 + MIN_GAIN) + lost) / (1 - CUT)) if cost else 0)


def list_hours(vendor: float | None, price: float, cost: float | None, lost: float = 0.0, longest: int = 8) -> int:
    """How long to list for at `price`: 8 or 2 hours, at most `longest`; 0 when even 2 hours cost too much of the
    profit. Deposits cost the same by the hour, and four listings of 2 hours, repriced, sold more than one of 8."""
    profit = price * (1 - CUT) - (cost or 0) - lost
    return next((h for h in (8, 2) if h <= longest and ledger.deposit(vendor, h) <= DEPOSIT_SHARE * profit), 0)


def readings(conn: sqlite3.Connection, key: str, at_ts: int) -> list[tuple[int, int]]:
    """(time, cheapest listing) of every scan of the last two weeks, the feed's and the player's own, but for those
    with hardly any on sale or a freak price: nobody pays what the last two sellers ask."""
    since = at_ts - HISTORY_D * 86400 + 1
    out = {ts + FEED_LAG_S: (low, qty) for ts, low, _, qty, *_ in _feed(conn, key, since, at_ts)}
    out.update({ts: (low, qty) for ts, low, _, qty, *_ in _own(conn, key, since, at_ts)})
    if not out:
        return []
    enough = SHELF * statistics.median(qty for _, qty in out.values())
    most = FREAK * statistics.median(low for low, _ in out.values())
    return sorted((ts, low) for ts, (low, qty) in out.items() if ts <= at_ts and qty >= enough and low <= most)


def peak(seen: list[tuple[int, int]], wanted=lambda t: True) -> tuple[int, int]:
    """(price, time) of the highest price that held for about two hours, from a scan whose local time is wanted: one
    that is gone at the next look was hardly paid. (0, 0) when there is none."""
    best = (0, 0)
    for i, (ts, low) in enumerate(seen):
        if low <= best[0] or not wanted(datetime.fromtimestamp(ts, PLAN_TZ)):
            continue
        before = ts
        for later, then in seen[i + 1:]:
            low = min(low, then)
            if later - before > GAP_S or low <= best[0]:
                break
            if later - ts >= HELD_S:
                best = (low, ts)
                break
            before = later
    return best


def daily_highs(seen: list[tuple[int, int]], at: datetime) -> list[int]:
    """The highest price, held for about two hours, of each of the last 7 finished days, oldest first; 0 where none is known."""
    today, by_day = at.astimezone(PLAN_TZ).date(), defaultdict(list)
    for ts, low in seen:
        t = datetime.fromtimestamp(ts, PLAN_TZ)
        if t.hour >= OPENS_H:
            by_day[t.date()].append((ts, low))
        elif t.hour < 3:                               # whether the last evening price held
            by_day[t.date() - timedelta(days=1)].append((ts, low))
    out = []
    for n in range(HIGH_D, 0, -1):
        day = today - timedelta(days=n)
        out.append(peak(by_day[day], lambda t: t.date() == day)[0])
    return out


def day_letters(at: datetime) -> str:
    """The first letters of the days of daily_highs()."""
    today = at.astimezone(PLAN_TZ).date()
    return "".join("MTWTFSS"[(today - timedelta(days=n)).weekday()] for n in range(HIGH_D, 0, -1))


def dearer(g: Guide) -> tuple[int, int]:
    """On how many of the last 7 days the price got at least DEARER times the latest one, and how many are known."""
    return sum(x >= DEARER * g.now for x in g.week if g.now), sum(x > 0 for x in g.week)


def chances(g: Guide, at_ts: int) -> None:
    """What the chances rest on, and the chances themselves at the latest prices when those are fresh."""
    p = g.pts[-1]
    young = at_ts - p.ts <= RATE_MAX_AGE
    found = chance.steady(g.pts, g.flow, price_at)
    if found:
        g.day, g.start = found
        g.stock, g.low = chance.stock(g.pts), chance.lowest(g.pts)
        g.glut = 0 < chance.GLUT * g.stock < p.qty
        units = max(1.0, min(0.5 * g.flow, chance.BUY_CAP / max(p.mkt, p.minp), chance.BUY_BOOK * p.qty))
        g.cost = average_cost(p, units)
        if young and units * g.cost >= chance.BUY_MIN:
            g.good = chance.buy(g.cost, g.day, g.start, g.glut, p.minp <= g.low)
    found = chance.record(g.pts, g.flow, under)
    if found and g.sell:
        g.won, g.peaks = found
        hour, going = datetime.fromtimestamp(at_ts, PLAN_TZ).hour, price_at(p, 0.25 * g.flow)

        def ask(price: float) -> float:
            return chance.sell(price, first=price <= going, market=max(p.mkt, p.minp), units=p.qty, flow=g.flow,
                               usual=g.sell, won=g.won, peaks=g.peaks, hour=hour)
        if young and going > chance.MIN_PRICE:
            g.sells, g.sells_at = ask(going - 1), ask(g.sell)


def _days(conn: sqlite3.Connection, key: str, today: date) -> dict[date, float]:
    """Market value of each finished UTC day in the look-back."""
    return {date.fromisoformat(day): mkt for region, house_id in _houses(conn) for day, mkt in conn.execute(
        "SELECT day, mkt FROM ext_daily WHERE source = ? AND region = ? AND house_id = ? AND key = ? AND day BETWEEN ? AND ?",
        (umbral.SOURCE, region, house_id, key, str(today - timedelta(days=HISTORY_D + 1)), str(today - timedelta(days=1)))) if mkt}


def prices(conn: sqlite3.Connection, key: str, at: datetime, all_pts: list[Point] | None = None,
           days: dict[date, float] | None = None) -> Guide | None:
    """The prices of one item, without a word yet on how sure they are; None with too little data."""
    at_ts = int(at.timestamp())
    all_pts = points(conn, key, at_ts, HISTORY_D * 24) if all_pts is None else all_pts
    pts = [p for p in all_pts if p.ts > at_ts - LOOK_H * 3600]
    if len(pts) < MIN_HOURS:
        return None
    weight = {p.ts: 0.5 ** ((at_ts - p.ts) / 3600 / HALF_LIFE_H) * periods.weight_at(p.ts) for p in pts}
    g = Guide(key, _floor3(quantile([(p.mkt, weight[p.ts]) for p in pts], BUY_Q)),
              _floor3(quantile([(p.minp, weight[p.ts]) for p in pts], SELL_Q)), now=int(pts[-1].minp), pts=pts)
    today = at.astimezone(timezone.utc).date()
    days = _days(conn, key, today) if days is None else days
    last = [days[d] for d in (today - timedelta(days=n) for n in range(1, 4)) if d in days]
    g.mid = statistics.median(last) if len(last) >= 2 else None
    seen = readings(conn, key, at_ts)
    g.high, g.high_at = peak([r for r in seen if r[0] > at_ts - HIGH_D * 86400])
    g.week = daily_highs(seen, at)
    return g


# How sure a price is -------------------------------------------------------------------------------------
HIGH, MEDIUM, LOW = 3, 2, 1
WORDS = {HIGH: "high", MEDIUM: "medium", LOW: "low"}
KEEP_RUNS = 6                      # a changed level is shown after this many hourly runs agree on it
_STATE = "guide_levels"            # in `meta`: {key: [shown level, runs with another one]}
_NOT_GEAR = re.compile(r"^(Recipe|Pattern|Plans|Formula|Schematic|Design|Manual|Codex|Tome|Book|Libram|Grimoire|"
                       r"Blueprint|Technique)\b|\b(Bag|Pack|Backpack|Knapsack|Sack|Pouch|Satchel|Quiver)\b")


@dataclass
class Facts:
    """What level() decides on, from prices up to now only."""
    usual: float                   # median market value of the last 72 hours
    track: float | None            # on 8 of the last 10 days, the days before foresaw the price this closely (log)
    scored: int                    # of those days, with enough data
    drift: float                   # last 24 hours against `usual` (log)
    present: float                 # share of the scanned hours in which it was on sale
    auctions: float
    units: float
    stacks: bool                   # several units in one auction: a trade good, not gear
    gap: float | None              # the player's own scans against the feed, with 5 or more hours in common


def facts(pts: list[Point], days: dict[date, float], scanned: set[int], at_ts: int, gap: float | None = None) -> Facts | None:
    now_h = at_ts // 3600
    by_hour = {p.ts // 3600: p for p in pts}
    by_day: dict[date, list[float]] = defaultdict(list)
    for p in pts:
        by_day[datetime.fromtimestamp(p.ts, timezone.utc).date()].append(p.mkt)
    today = datetime.fromtimestamp(at_ts, timezone.utc).date()

    def day(d: date) -> float | None:
        seen = by_day.get(d, [])
        return statistics.median(seen) if len(seen) >= 6 else days.get(d) or (statistics.median(seen) if seen else None)
    errors = []
    for n in range(1, 11):
        d = today - timedelta(days=n)
        before = [x for x in (day(d - timedelta(days=k)) for k in (1, 2, 3)) if x]
        if len(before) >= 2 and day(d):
            errors.append(abs(math.log(statistics.median(before) / day(d))))
    errors.sort()
    last = range(now_h - 71, now_h + 1)
    values = []
    for h in last:
        if h in by_hour:
            values.append(by_hour[h].mkt)
        elif h not in scanned:                         # no scan of that hour at all: that day's price
            d = datetime.fromtimestamp(h * 3600, timezone.utc).date()
            if d < today and day(d):
                values.append(day(d))
    here = [by_hour[h] for h in last if h in by_hour]
    known = [h for h in last if h in scanned]
    if not values or not here or not known:
        return None
    usual = statistics.median(values)
    recent = [by_hour[h].mkt for h in last[-24:] if h in by_hour] or [here[-1].mkt]
    count = [p.n for p in here if p.n is not None]
    return Facts(usual, errors[math.ceil(0.8 * len(errors)) - 1] if errors else None, len(errors),
                 abs(math.log(statistics.median(recent) / usual)), len(here) / len(known),
                 statistics.median(count) if count else 0, statistics.median(p.qty for p in here),
                 any(p.n is not None and p.qty > p.n for p in pts), gap)


def level(f: Facts, name: str, quality: int | None, sold: float, rate: float, avg_sale: float | None, shown: int = 0) -> int:
    """HIGH, MEDIUM, LOW or 0 (not shown). `shown` is the level shown so far: it is kept until looser limits
    break, so an item at an edge does not come and go."""
    gear = not f.stacks and (quality or 0) >= 2 and not _NOT_GEAR.search(name)

    def holds(lv: int) -> bool:
        keep = shown >= lv
        track_x, drift_x, size_x = (1.25, 1.75, 0.7) if keep else (1.0, 1.0, 1.0)
        if not quality or f.track is None or f.usual < 5 * size_x or f.present < (0.8 if keep else 0.9):
            return False
        if gear and lv == LOW:                         # greens and blues only when they really trade
            return False
        need = ({HIGH: (20, 10, .15), MEDIUM: (15, 10, .15), LOW: (10, 5, .15)}[lv] if f.stacks else
                (30, 20, .30) if gear else (20, 20 if lv == HIGH else 10, .30))
        if f.auctions < need[0] * size_x or sold < need[1] * size_x or rate < need[2] * size_x:
            return False
        if f.stacks and f.units < 50 * size_x:
            return False
        if not f.stacks and avg_sale and f.usual > 2.5 / size_x * avg_sale:
            return False
        if lv >= MEDIUM and f.gap is not None and f.gap > (0.25 if keep else 0.18):
            return False
        if lv == HIGH:
            return (f.scored >= (6 if f.gap is not None and f.gap <= 0.10 else 8)
                    and f.track <= 0.10 * track_x and f.drift <= 0.15 * drift_x)
        if lv == MEDIUM:
            return f.scored >= 6 and f.track <= 0.20 * track_x and f.drift <= 0.20 * drift_x
        deep = f.stacks and f.auctions >= 20 * size_x and sold >= 20 * size_x and rate >= 0.3 * size_x
        return f.scored >= 4 and (f.track <= 0.35 * track_x and f.drift <= 0.35 * drift_x
                                  or deep and f.track <= 0.75 * track_x and f.drift <= 0.20 * drift_x)
    return next((lv for lv in (HIGH, MEDIUM, LOW) if holds(lv)), 0)


def _own_gap(conn: sqlite3.Connection, key: str, at_ts: int) -> float | None:
    """How far the player's own scans stand from the feed in the hours both have (last 10 days)."""
    since, own = at_ts - 10 * 86400, defaultdict(list)
    feed = {ts // 3600: mkt for ts, _, mkt, *_ in _feed(conn, key, since, at_ts)}
    for ts, _, p10, *_ in _own(conn, key, since, at_ts):
        own[ts // 3600].append(p10)
    gaps = [abs(math.log(statistics.median(v) / feed[h])) for h, v in own.items() if h in feed and statistics.median(v) > 0]
    return statistics.median(gaps) if len(gaps) >= 5 else None


def build(conn: sqlite3.Connection, at: datetime | None = None, remember: bool = False, also: list[str] = ()) -> list[Guide]:
    """The guide: every item whose price can be trusted enough to show, with its prices.
    `remember` stores the levels shown; only the hourly import does that, and an hour counts as one run.
    `also` are items to show in any case, marked LOW: what the player holds."""
    at = at or datetime.now(timezone.utc)
    at_ts = int(at.timestamp())
    today = at.astimezone(timezone.utc).date()
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (_STATE,)).fetchone()
    state = json.loads(row[0]) if row else {}
    scanned = {ts // 3600 for region, house_id in _houses(conn) for (ts,) in conn.execute(
        "SELECT updated FROM ext_scans WHERE source = ? AND region = ? AND house_id = ? AND updated BETWEEN ? AND ?",
        (umbral.SOURCE, region, house_id, at_ts - 73 * 3600, at_ts))}
    scanned |= {ts // 3600 for (ts,) in conn.execute("SELECT ts FROM snapshots WHERE house = ? AND ts BETWEEN ? AND ?",
                                                     (HOUSE, at_ts - 73 * 3600, at_ts))}
    out, levels = [], {}
    fresh_run = at_ts - state.get("at", 0) >= 45 * 60
    for key, name, quality, sold, rate, avg_sale in conn.execute(
            "SELECT i.key, i.name, i.quality, s.sold_per_day, s.sale_rate, s.avg_sale FROM items i JOIN ext_sales s ON s.key = i.key "
            "WHERE i.suffix IS NULL AND i.quality >= 1 AND i.name IS NOT NULL AND s.sold_per_day >= 3.5 AND s.sale_rate >= 0.1 "
            "AND s.day = (SELECT MAX(day) FROM ext_sales x WHERE x.key = s.key AND x.region = s.region) "
            "AND NOT EXISTS (SELECT 1 FROM items v WHERE v.item_id = i.item_id AND v.suffix IS NOT NULL) "
            "GROUP BY i.key ORDER BY i.item_id").fetchall():
        pts, days = points(conn, key, at_ts, HISTORY_D * 24), _days(conn, key, today)
        f = facts(pts, days, scanned | {p.ts // 3600 for p in pts}, at_ts, _own_gap(conn, key, at_ts))
        if f is None:
            continue
        shown, runs = state.get("levels", {}).get(key, [None, 0])
        now = level(f, name, quality, sold, rate, avg_sale, shown or 0)
        if shown is not None and now != shown:
            runs += fresh_run
            if runs < KEEP_RUNS:
                now = shown
            else:
                runs = 0
        else:
            runs = 0
        if now or shown:
            levels[key] = [now, runs]
        g = prices(conn, key, at, pts, days) if now else None
        if g:
            g.sure, g.name = now, name
            g.flow = flow(pts, at_ts) or FLOW_PER_SOLD * sold / 24
            if g.now > MOVED_UP * g.sell or g.now < MOVED_DOWN * g.buy:
                g.sure = LOW
            if hotfixes.naming(conn, name, at.astimezone(PLAN_TZ).date()):      # its old prices may no longer hold
                g.sure, g.hotfix = LOW, True
            else:
                chances(g, at_ts)
            out.append(g)
    have = {g.key for g in out}
    for key in also:
        g = prices(conn, key, at) if key not in have else None
        if g:
            g.sure, g.only_held, g.name = LOW, True, name_of(conn, key) or key
            g.flow = item_flow(conn, key, g.pts, at_ts)
            out.append(g)
    if remember:
        with conn:
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                         (_STATE, json.dumps({"at": at_ts if fresh_run else state.get("at", 0), "levels": levels}, separators=(",", ":"))))
    return out
