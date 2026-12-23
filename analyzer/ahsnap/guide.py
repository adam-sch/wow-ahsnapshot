"""Usual prices for the addon's tooltips: what an item often dips to ("buy at"), what a listing usually
gets ("sell at") and what it reaches in about two weeks out of three when you can wait ("ideal weekly
sell"). For the player's own auction house, worked out again at every import from the feed's hours and
the player's own scans.

The settings were chosen on 2026-12-14 to 12-21 (buy, sell) and on four weeks of days (weekly), each
judged only on later days than the ones a price was made from.
How sure a price is (level()) rests mostly on how well the last ten days' prices were foreseen by the days
before them. Over 12-06 to 12-19 the usual price was within 10% of the next two days' in 76% of "high" cases,
within 20% in 72% of "medium" and within 35% in 70% of "low" ones; items left out were off by more. In that test a dip to "buy at" came within
48 hours for 79% of items, a listing at "sell at" sold within 48 hours for about 7 in 10, and the weekly
price was reached within 7 days by 65% of items. A second test of this code on 12-16 to 12-19 found much the
same or better, but that is the week the settings came from. Weeks from 2026-12-22 on are the first real check.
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

from . import hotfixes, ledger, umbral
from .market import CRASH, CUT, HOUSE, PLAN_TZ, PLAYER_HOURS

LOOK_H = 168
HALF_LIFE_H = 24
BUY_Q, SELL_Q = 0.25, 0.70
MIN_HOURS = 24                     # with a price; 48 were no better in the test
MARGIN = 0.05                      # least return after the cut and one lost deposit to call it a margin
MARGIN_DAYS = 5                    # days with prices before a margin is called one
MOVED_UP, MOVED_DOWN = 1.5, 0.67   # now over this times "sell at" or under this times "buy at": the price has moved
STOCK_DAYS = 6                     # with more days of sales than this on the market, listings wait too long
# weekly
BLOCKS = 4                         # weeks of days looked at, each older one counting 0.7 times the next
DAILY_BRIDGE = 1.35                # a week's hourly high against its dearest day (measured on one week)
WEEK_CAP = 2.0
HOLD_H = 3                         # a price counts when the cheapest listing stayed there this many scans
# what you hold
MIN_GAIN = 0.05                    # least profit, as a share of what it cost, to call a price good enough
TOP = 1.3                          # times the usual selling price: listings above that were rarely reached again
DEPOSIT_SHARE = 0.25               # list for the longest time whose deposit is at most this share of the profit
OWN_SHARE = {2: 0.25, 8: 0.5, 72: 2.0}     # of an hour's flow, by hours on sale (72: relisted over three days)
FLOW_PER_SOLD = 5                  # flow() against the regional sales figure, where there are too few hours
WEEK_MIN_GAIN = 1.05               # below this over the 3-day price, there is no weekly peak worth a wait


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
    week: int = 0
    sure: int = 0                  # 3 high, 2 medium, 1 low, 0 not shown
    margin: float | None = None    # share of `buy` left after the cut and one lost deposit, when it can be relied on
    now: int | None = None         # latest cheapest listing
    hours: int = 0                 # of the last week, with a price
    mid: float | None = None       # median market value of the last 3 whole days
    sold: float = 0.0              # units an average US auction house sells in a day
    flow: float = 0.0              # units that change hands here in an hour, see flow()
    name: str = ""
    only_held: bool = False        # shown because the player holds it, not because its price can be trusted
    hotfix: bool = False           # named in a note of the last week: old prices may no longer hold
    pts: list = field(default_factory=list, repr=False)     # the last week's hours
    usual: float = 0.0             # median market value of the last 72 hours


def _floor3(copper: float) -> int:
    """Rounded down to three digits, so a price is never a little too good."""
    if copper < 1:
        return 0
    step = 10 ** max(0, int(math.log10(copper)) - 2)
    return int(copper // step * step)


def _houses(conn: sqlite3.Connection) -> list[tuple[str, int]]:
    return [(r, h) for r, h in conn.execute("SELECT DISTINCT region, house_id FROM ext_scans WHERE source = ? AND house = ?",
                                            (umbral.SOURCE, HOUSE))]


def points(conn: sqlite3.Connection, key: str, at_ts: int, look_h: int) -> list[Point]:
    """One point per clock hour: the feed's scan and the player's own scans of that hour, their median."""
    since = at_ts - look_h * 3600
    found: dict[int, list[tuple]] = defaultdict(list)
    # umbral.series() reads the same rows, but looks through every house: too slow for a thousand items
    for region, house_id in _houses(conn):
        feed = {ts: (low, mkt, qty or 0, None, med) for ts, low, mkt, qty, med in conn.execute(
            "SELECT ts, minp, mkt, qty, med FROM ext_hourly WHERE source = ? AND region = ? AND house_id = ? AND key = ? "
            "AND ts BETWEEN ? AND ?", (umbral.SOURCE, region, house_id, key, since, at_ts)) if low and mkt}
        feed.update({ts: (low, mkt, qty or 0, n, med) for ts, low, mkt, qty, n, med in conn.execute(
            "SELECT s.updated, p.minp, p.mkt, p.qty, p.n, p.med FROM ext_scans s JOIN ext_prices p ON p.scan_id = s.id AND p.key = ? "
            "WHERE s.source = ? AND s.region = ? AND s.house_id = ? AND s.updated BETWEEN ? AND ?",
            (key, umbral.SOURCE, region, house_id, since, at_ts)) if low and mkt})
        for ts, row in feed.items():
            found[ts // 3600].append(row)
    for ts, low, p10, qty, n, med in conn.execute(
            "SELECT s.ts, p.min, p.p10, p.quantity, p.auctions, p.p50 FROM prices p JOIN snapshots s ON s.id = p.snapshot_id "
            "WHERE p.key = ? AND s.house = ? AND s.no_buyout < 0.05 * s.auctions AND s.ts BETWEEN ? AND ?",
            (key, HOUSE, since, at_ts)):
        found[ts // 3600].append((low, p10, qty, n, med))
    out = []
    for h, rows in sorted(found.items()):
        low, mkt, qty, n, med = zip(*rows)
        n, med = [x for x in n if x is not None], [x for x in med if x]
        out.append(Point(h * 3600, statistics.median(low), statistics.median(mkt), statistics.median(qty),
                         statistics.median(n) if n else None, statistics.median(med) if med else None))
    return out


def under(p: Point, price: float) -> float:
    """About how many units were on sale for less than `price`, from what is known of the book: the cheapest,
    the average of the cheapest 15% and the median. Never more than half of it."""
    if price <= p.minp:
        return 0.0
    mkt, med = max(p.mkt, p.minp), max(p.med or 0, p.mkt, p.minp)
    marks = [(p.minp, min(0.05, 1 / (p.n or 50))), (mkt, 0.10), (med, 0.50)]
    for (x0, s0), (x1, s1) in zip(marks, marks[1:]):
        if price <= x1:
            return p.qty * (s0 + (s1 - s0) * (price - x0) / (x1 - x0) if x1 > x0 else s0)
    return p.qty * 0.50


def flow(pts: list[Point], at_ts: int) -> float:
    """Units gone from under the next cheapest price in an hour, averaged over the last week. That is what
    buyers, resellers and cancellations take off the market together, not sales alone: compared with
    15-minute scans and our own sales, one seller gets a part of it (OWN_SHARE)."""
    last = [p for p in pts if p.ts > at_ts - LOOK_H * 3600]
    gone = [under(a, b.minp) for a, b in zip(last, last[1:]) if b.ts - a.ts == 3600]
    return statistics.mean(gone) if len(gone) >= 12 else 0.0


def own_units(flow_h: float, hours: int) -> int:
    """Units one seller can expect to get rid of with a listing that long."""
    return int(OWN_SHARE.get(hours, 0.25) * flow_h)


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


def held_high(pts: list[Point]) -> dict[date, float]:
    """Each Pacific day's highest price that the cheapest listing kept for HOLD_H scans running."""
    out: dict[date, float] = {}
    rows = [(p, datetime.fromtimestamp(p.ts, PLAN_TZ)) for p in pts]
    for i in range(len(rows) - HOLD_H + 1):
        run = rows[i:i + HOLD_H]
        if (run[-1][0].ts - run[0][0].ts == (HOLD_H - 1) * 3600 and all(t.hour in PLAYER_HOURS for _, t in run)
                and run[0][1].date() == run[-1][1].date()):
            d = run[0][1].date()
            out[d] = max(out.get(d, 0), min(p.minp for p, _ in run))
    return out


def weekly(days: dict[date, float], highs: dict[date, float], covered: set[date], today: date) -> tuple[float, float] | None:
    """(3-day price, weekly price) from daily market values and, for the days that have them, the hourly highs.

    Each past week's high is compared with that week's middle price, so a falling market does not leave an
    old peak as the target, and half of that rise (on a log scale) is asked for on top of today's price."""
    if sum(today - timedelta(days=n) in days for n in range(1, 15)) < 13:
        return None
    last = [days[d] for d in (today - timedelta(days=n) for n in range(1, 4)) if d in days]
    if len(last) < 2:
        return None
    mid = statistics.median(last)
    rise, weight = 0.0, 0.0
    for k in range(BLOCKS):
        block = [today - timedelta(days=n) for n in range(1 + 7 * k, 8 + 7 * k)]
        have = [days[d] for d in block if d in days]
        if len(have) < 5:
            continue
        usual = statistics.median(have)
        by_day = DAILY_BRIDGE * math.log(max(have) / usual)
        seen = [highs[d] for d in block if d in covered and d in highs]
        share = sum(d in covered for d in block) / 7 if seen else 0.0
        by_hour = max(0.0, math.log(max(seen) / usual)) if seen else 0.0
        w = 0.5 ** (k / 2)
        rise += w * (share * by_hour + (1 - share) * by_day)
        weight += w
    if not weight:
        return None
    return mid, mid * math.sqrt(min(WEEK_CAP, math.exp(rise / weight)))


def _days(conn: sqlite3.Connection, key: str, today: date) -> dict[date, float]:
    """Market value of each finished UTC day in the look-back."""
    return {date.fromisoformat(day): mkt for region, house_id in _houses(conn) for day, mkt in conn.execute(
        "SELECT day, mkt FROM ext_daily WHERE source = ? AND region = ? AND house_id = ? AND key = ? AND day BETWEEN ? AND ?",
        (umbral.SOURCE, region, house_id, key, str(today - timedelta(days=7 * BLOCKS + 1)), str(today - timedelta(days=1)))) if mkt}


def prices(conn: sqlite3.Connection, key: str, at: datetime, week_pts: list[Point] | None = None,
           days: dict[date, float] | None = None) -> Guide | None:
    """The three prices of one item, without a word yet on how sure they are; None with too little data."""
    at_ts = int(at.timestamp())
    week_pts = points(conn, key, at_ts, 7 * BLOCKS * 24) if week_pts is None else week_pts
    pts = [p for p in week_pts if p.ts > at_ts - LOOK_H * 3600]
    if len(pts) < MIN_HOURS:
        return None
    weight = {p.ts: 0.5 ** ((at_ts - p.ts) / 3600 / HALF_LIFE_H) for p in pts}
    g = Guide(key, _floor3(quantile([(p.mkt, weight[p.ts]) for p in pts], BUY_Q)),
              _floor3(quantile([(p.minp, weight[p.ts]) for p in pts], SELL_Q)), now=int(pts[-1].minp), hours=len(pts))
    g.margin, g.pts = _margin(conn, g, pts, at_ts), pts
    today = at.astimezone(timezone.utc).date()
    days = _days(conn, key, today) if days is None else days
    hours: dict[date, int] = defaultdict(int)
    for p in week_pts:
        t = datetime.fromtimestamp(p.ts, PLAN_TZ)
        hours[t.date()] += t.hour in PLAYER_HOURS
    found = weekly(days, held_high(week_pts), {d for d, n in hours.items() if n >= 11}, today)
    if found:
        g.mid, target = found
        if g.now >= CRASH * g.mid and target >= WEEK_MIN_GAIN * g.mid:
            g.week = _floor3(target) if _floor3(target) > g.sell else 0
    return g


def _margin(conn: sqlite3.Connection, g: Guide, pts: list[Point], at_ts: int) -> float | None:
    """What buying at `buy` and selling at `sell` leaves after the cut and one lost 24-hour deposit, as a
    share of `buy`. None unless both prices came up on half of the last days and stock does not pile up."""
    vendor = ledger.vendor_price(conn, g.key)
    sales = umbral.sales(conn, g.key)
    sold = sales["sold_per_day"] if sales else None
    if vendor is None or not sold or not g.buy or pts[-1].qty > STOCK_DAYS * sold:
        return None
    left = (g.sell * (1 - CUT) - ledger.deposit(vendor, 24) - g.buy) / g.buy
    dips, peaks = [], []
    for k in range(7):
        block = [p for p in pts if k * 86400 <= at_ts - p.ts < (k + 1) * 86400]
        awake = [p for p in block if datetime.fromtimestamp(p.ts, PLAN_TZ).hour in PLAYER_HOURS]
        if len(awake) >= 3:
            dips.append(any(p.mkt <= g.buy for p in awake))
            peaks.append(any(p.minp > g.sell for p in block))
    if len(dips) < MARGIN_DAYS or left < MARGIN or 2 * sum(dips) < len(dips) or 2 * sum(peaks) < len(peaks):
        return None
    return left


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
    since, feed, own = at_ts - 10 * 86400, {}, defaultdict(list)
    for region, house_id in _houses(conn):
        for ts, mkt in conn.execute("SELECT ts, mkt FROM ext_hourly WHERE source = ? AND region = ? AND house_id = ? AND key = ? "
                                    "AND ts BETWEEN ? AND ?", (umbral.SOURCE, region, house_id, key, since, at_ts)):
            feed[ts // 3600] = mkt
        for ts, mkt in conn.execute("SELECT s.updated, p.mkt FROM ext_scans s JOIN ext_prices p ON p.scan_id = s.id AND p.key = ? WHERE "
                                    "s.source = ? AND s.region = ? AND s.house_id = ? AND s.updated BETWEEN ? AND ?",
                                    (key, umbral.SOURCE, region, house_id, since, at_ts)):
            feed[ts // 3600] = mkt
    for ts, p10 in conn.execute("SELECT s.ts, p.p10 FROM prices p JOIN snapshots s ON s.id = p.snapshot_id WHERE p.key = ? AND "
                                "s.house = ? AND s.no_buyout < 0.05 * s.auctions AND s.ts BETWEEN ? AND ?", (key, HOUSE, since, at_ts)):
        own[ts // 3600].append(p10)
    gaps = [abs(math.log(statistics.median(v) / feed[h])) for h, v in own.items() if feed.get(h) and statistics.median(v) > 0]
    return statistics.median(gaps) if len(gaps) >= 5 else None


def build(conn: sqlite3.Connection, at: datetime | None = None, remember: bool = False, also: list[str] = ()) -> list[Guide]:
    """The guide: every item whose price can be trusted enough to show, with its three prices.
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
        pts, days = points(conn, key, at_ts, 7 * BLOCKS * 24), _days(conn, key, today)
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
            g.sure, g.sold, g.name = now, sold, name
            g.flow = flow(pts, at_ts) or FLOW_PER_SOLD * sold / 24
            if g.now > MOVED_UP * g.sell or g.now < MOVED_DOWN * g.buy:
                g.sure, g.margin = LOW, None
            g.usual = f.usual
            if hotfixes.naming(conn, name, at.astimezone(PLAN_TZ).date()):      # its old prices may no longer hold
                g.sure, g.week, g.margin, g.hotfix = LOW, 0, None, True
            out.append(g)
    have = {g.key for g in out}
    for key in also:
        g = prices(conn, key, at) if key not in have else None
        if g:
            sales = umbral.sales(conn, key)
            named = conn.execute("SELECT name FROM items WHERE key = ?", (key,)).fetchone()
            g.name = (named and named[0]) or key
            g.sure, g.only_held, g.sold = LOW, True, (sales["sold_per_day"] if sales else 0) or 0
            g.flow = flow(points(conn, key, at_ts, LOOK_H), at_ts) or FLOW_PER_SOLD * g.sold / 24
            out.append(g)
    if remember:
        with conn:
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                         (_STATE, json.dumps({"at": at_ts if fresh_run else state.get("at", 0), "levels": levels}, separators=(",", ":"))))
    return out
