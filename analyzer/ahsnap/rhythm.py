"""When an item is cheapest and dearest: by the hour of the day and by the day of the week, for one
auction house, from the prices umbral.py keeps. Worked out again on every run, so it follows new days.

Hours: what buying at one hour (market value) and selling at another (the cheapest listing, so a sale
needs no luck) made on each day of the last weeks; the later days count more (half-life
HALF_LIFE_DAYS). Days: each day's market value against the average of the seven days around it, which
takes slow climbs and falls out; weeks in which the price broke (a hotfix) are left out. Feed scans are labelled with the hour but
taken about half past it (compared with our own scans on 2026-12-21), so times are given as hh:30.

A pattern in a few days of prices is easily chance. honest() therefore tests each item's best hours on
days that had no part in choosing them, and the result is what the word for how sure it is rests on.
"""

from __future__ import annotations

import sqlite3
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from . import ledger, umbral
from .market import CUT, PLAN_TZ, SHORT_H

HOURS = range(9, 24)               # labels of the feed's scans the player can act on: 09:30 to 23:30
SELL_HOURS = range(12, 24)
HALF_LIFE_DAYS = 7
LOOK_DAYS = 28
MIN_HOURS = 11                     # of HOURS, for a day to count
MIN_DAYS = 5
MIN_REST = 3                       # of them, left to choose the hours from
BREAK = 0.35                       # a change from one day to the next that is a hotfix, not a weekly rhythm
MIN_WEEKS = 2
WD = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass
class Rhythm:
    key: str
    buy_hour: int
    sell_hour: int
    next_day: bool                 # sold on the day after it is bought
    buy_price: float               # copper: what it cost at that hour, latest days counting most
    sell_price: float
    gain: float                    # typical result of the honest test, after the cut and one lost deposit
    won: int                       # days that test made money, of `days`
    days: int
    worst: float
    cheap_day: str | None = None   # the 16:00-to-16:00 day it is cheapest / dearest on
    dear_day: str | None = None
    day_gap: float | None = None   # dearest against cheapest day
    cheap_weeks: tuple[int, int] = (0, 0)           # weeks the cheapest day was under its week's average, of all
    dear_weeks: tuple[int, int] = (0, 0)
    sure: str = "weak"
    by_hour: list = field(default_factory=list)     # [label hour, share of the day's median]


def _weighted_median(pairs) -> float | None:
    pairs = sorted((v, w) for v, w in pairs if v is not None and w > 0)
    if not pairs:
        return None
    half, run = sum(w for _, w in pairs) / 2, 0.0
    for v, w in pairs:
        run += w
        if run >= half:
            return v
    return pairs[-1][0]


def _weight(day: date, last: date) -> float:
    return 0.5 ** ((last - day).days / HALF_LIFE_DAYS)


def day_table(conn: sqlite3.Connection, key: str, at: datetime,
              house: str = "Alliance") -> dict[date, dict[int, tuple[float, float]]]:
    """{Pacific day: {label hour: (market value, cheapest listing)}} for days with enough hours."""
    out: dict[date, dict[int, tuple[float, float]]] = defaultdict(dict)
    since = int((at - timedelta(days=LOOK_DAYS)).timestamp())
    for p in umbral.series(conn, key, house=house, since=since):
        t = datetime.fromtimestamp(p["ts"], PLAN_TZ)
        if p["mkt"] and p["minp"] and t <= at and t.hour in HOURS:
            out[t.date()][t.hour] = (p["mkt"], p["minp"])
    return {d: v for d, v in out.items() if len(v) >= MIN_HOURS}


def _pairs(days: dict[date, dict[int, tuple[float, float]]], fee: float) -> dict[tuple[int, int, int], dict[date, float]]:
    """{(next day?, buy hour, sell hour): {day bought: return}}."""
    out = {}
    for later in (0, 1):
        for b in HOURS:
            for s in SELL_HOURS:
                if not later and s <= b + 1:       # it has to be bought, listed and up for a while
                    continue
                r = {}
                for d, v in days.items():
                    w = days.get(d + timedelta(days=later))
                    if w and b in v and s in w:
                        r[d] = (w[s][1] * (1 - CUT) - v[b][0] - fee) / v[b][0]
                if len(r) >= MIN_DAYS - later:
                    out[later, b, s] = r
    return out


def _best(pairs, last: date, skip: date | None = None):
    """The best pair of hours. With `skip`, no price of that day or the next counts: a trade that starts on
    it may end the day after, and one that started the day before may end on it."""
    unseen = {skip, skip + timedelta(days=1)} if skip else set()
    scored = []
    for key, r in pairs.items():
        rest = [(x, _weight(d, last)) for d, x in r.items() if not unseen & {d, d + timedelta(days=key[0])}]
        if len(rest) >= MIN_REST:
            scored.append((_weighted_median(rest), key))
    return max(scored, key=lambda x: (x[0], -x[1][0])) if scored else None      # on a tie, the same day


def item(conn: sqlite3.Connection, key: str, at: datetime, house: str = "Alliance") -> Rhythm | None:
    days = day_table(conn, key, at, house)
    if len(days) < MIN_DAYS:
        return None
    last = max(days)
    fee = ledger.deposit(ledger.vendor_price(conn, key), SHORT_H)
    pairs = _pairs(days, fee)
    top = _best(pairs, last)
    if not top:
        return None
    (later, b, s) = top[1]
    honest = []
    for d in sorted({d for r in pairs.values() for d in r}):
        chosen = _best(pairs, last, skip=d)
        if chosen and d in pairs[chosen[1]]:
            honest.append((pairs[chosen[1]][d], _weight(d, last)))
    if not honest:
        return None
    gains = [x for x, _ in honest]
    weigh = [(d, _weight(d, last)) for d in days]
    r = Rhythm(key, b, s, bool(later), _weighted_median((days[d][b][0], w) for d, w in weigh if b in days[d]),
               _weighted_median((days[d][s][1], w) for d, w in weigh if s in days[d]), _weighted_median(honest),
               sum(x > 0 for x in gains), len(gains), min(gains))
    med = {d: statistics.median(m for m, _ in v.values()) for d, v in days.items()}
    r.by_hour = [[h, round(x, 4)] for h in HOURS
                 for x in [_weighted_median((days[d][h][0] / med[d], w) for d, w in weigh if h in days[d])] if x]
    if r.gain >= 0.05 and r.won >= 0.75 * r.days:
        r.sure = "good" if r.days >= 10 else "promising"
    elif r.gain > 0 and r.won >= 0.6 * r.days:
        r.sure = "weak"
    else:
        r.sure = "none"
    _week(conn, r, at, house)
    return r


def _week(conn: sqlite3.Connection, r: Rhythm, at: datetime, house: str) -> None:
    """The cheapest and dearest day of the week. Daily rows are UTC days: 16:00 to 16:00 Pacific."""
    today = at.astimezone(timezone.utc).strftime("%Y-%m-%d")
    rows = {date.fromisoformat(d["day"]): d["mkt"] for d in umbral.daily(conn, r.key, house=house,
            since=int((at - timedelta(days=45)).timestamp())) if d["mkt"] and d["day"] < today}
    if not rows:
        return
    last, by = max(rows), defaultdict(list)
    for d in rows:
        around = [rows.get(d + timedelta(days=n)) for n in range(-3, 4)]
        if None in around or any(abs(b / a - 1) > BREAK for a, b in zip(around, around[1:])):
            continue
        by[d.weekday()].append((rows[d] / statistics.mean(around), _weight(d, last)))
    if len(by) < 7 or min(len(v) for v in by.values()) < MIN_WEEKS:
        return
    prof = {w: _weighted_median(v) for w, v in by.items()}
    lo, hi = min(prof, key=prof.get), max(prof, key=prof.get)
    r.cheap_day, r.dear_day, r.day_gap = _span(lo), _span(hi), prof[hi] / prof[lo] - 1
    r.cheap_weeks = sum(x < 1 for x, _ in by[lo]), len(by[lo])
    r.dear_weeks = sum(x > 1 for x, _ in by[hi]), len(by[hi])


def _span(weekday: int) -> str:
    """A UTC day in Pacific time: from 16:00 the day before to 16:00."""
    return f"{WD[(weekday + 6) % 7]}-{WD[weekday]}"


# Raid consumables, food, herbs and a few others worth knowing the times of. Chosen by what
# they sell in a day (60 g or more), not by how their prices behaved.
ITEMS = (
    "277493", "21151", "12820", "20520", "11370", "11371", "248815", "251291", "13512", "13511",
    "13510", "250341", "250337", "9264", "250329", "250937", "250351", "21546", "250348", "250943",
    "246948", "250333", "250955", "250335", "250338", "3387", "9036", "18335", "248711", "2775",
    "7077", "7078", "273050", "12223", "13444", "13443", "13446", "13442", "13452", "9187",
    "9206", "274273", "13458", "13457", "18262", "13933", "13935", "249870", "13468", "13463",
    "13466", "13465", "8838", "8839",
)
_RANK = {"good": 0, "promising": 1, "weak": 2, "none": 3}


def table(conn: sqlite3.Connection, keys, at: datetime) -> list[dict]:
    """The rhythm of each of `keys` and of ITEMS, the surest and best first. Prices are copper."""
    out = []
    for key in dict.fromkeys([*keys, *ITEMS]):
        r = item(conn, key, at)
        name = conn.execute("SELECT name FROM items WHERE key = ?", (key,)).fetchone()
        if r is None or not name or not name[0]:
            continue
        out.append({"key": key, "name": name[0], "buy": f"{r.buy_hour:02}:30", "sell": f"{r.sell_hour:02}:30",
                    "next": r.next_day, "low": r.buy_price, "high": r.sell_price, "gain": r.gain, "won": r.won,
                    "days": r.days, "worst": r.worst, "sure": r.sure, "hours": r.by_hour,
                    "cheap": r.cheap_day, "cheapWeeks": r.cheap_weeks, "dear": r.dear_day, "dearWeeks": r.dear_weeks})
    return sorted(out, key=lambda r: (_RANK[r["sure"]], -r["gain"]))
