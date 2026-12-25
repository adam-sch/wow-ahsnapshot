"""How likely a trade is to work out, as a chance measured on days (sell) or on days and items (buy) that the
formula had not seen. Both rest on one week before Christmas; neither is proven on the player's own trades.

Buy: would half an hour's flow, at most 150 g of it, bought now make gold within three days, after the cut and
the deposits? Sold in five visits a day with 2-hour listings 2% under the going price, 8-hour ones at night, for
10% at least; after two days for 2%, and at the end 5% under the market. Two replays of 2026-12-15 to 12-19,
written independently, differ in how fast listings sell: what is called high won 66 to 76% of the time and
brought 8 to 16% on average, 0% if only half the units that left the market count; low won 36 to 39% and lost 9 to
14%. A lost trade cost about a quarter of the stake. Most of it is the price against the last day's: high needs a
dip of 10%, others called high won about half the time. With over twice the usual amount on sale such buys won 41%
and lost 8% (82 cases of 5 g and more, 2026-12-15 to 12-21), against 66% and +9% for the others: those are low. The level moves with the market: say "in the test week".
High also needs the lowest price of the last 24 hours. Sold within a day, such buys won 68% (12-15 to 12-19), 62% (to
12-22) and 59% (12-22 evening to 12-23, not seen by the fit; only 22 cases), the other high ones 56, 46 and 49%. The cut was
chosen with all of these days in view. Low kept losing on the unseen hours too (21% won); medium against high is not settled
there. The percentage did not hold on those hours, so only the word is shown.

Sell: would the units one seller can place be bought within 8 hours, when listed now at a price and relisted at
that price when a 2-hour listing runs out? "Bought" is read from the hourly scans: the cheapest price rose above
ours and at least that many units went from our price upwards. Checked against 20 of the player's own posts with a
known result, by two ways of matching them: 0 to 2 false hits, 1 to 3 of 10 sales missed.

Fitted on 2026-12-16 to 12-22 on the items of the price guide. With each day judged by the others, a listing
1 copper under the cheapest sold in 17-24% of the cases called low, 49-61% of the medium and 79-87% of the high
ones, by day. One 2-hour listing without relisting sold in 55% of the high cases. 19 posts of the player's own were
too few to confirm it. On 16,591 cases of 12-22 evening to 12-23 it was 3 to 6 points too high, so its start was lowered
from -0.67 to -0.92. Of 28 posts of the player's own, high sold out in 7 of 11, medium in 5 of 7 and low in 5 of 10: the
scans miss sales at the front that do not move the cheapest price, so low is too gloomy there. It says nothing about profit.

The analyzer works out what the last three days say (record()), the addon does the rest from its own scan:
keep both formulas the same as in AHSnapshot.lua (tests/chance_test.py compares them)."""

from __future__ import annotations

import math
import statistics

# start, level among the peaks, price against the market, price over "sell at", stock, nobody under us, record, 17:00-21:00
SELL = (-0.92, 0.54, -6.00, -1.80, -0.54, 0.50, 0.44, -0.30)
POINTS = (0.1, 0.3, 0.5, 0.7, 0.9)
LOOK_H, PEAK_H = 80, 8             # hours looked back, and how long a listing gets
MIN_SEEN, MIN_SPAN_H = 24, 72      # hours with a price, and how far back they have to reach
LEVELS = {"high": 3, "medium": 2, "low": 1}
MIN_PRICE = 10                     # copper: below this a copper is a step of over 10%
BUSY = range(17, 21)               # Pacific: many sellers, listings are undercut sooner

# how much a price under and over the last day's counts
BUY_UNDER, BUY_OVER = 3.0, 6.8
BUY_HIGH, BUY_MEDIUM = 0.65, 0.60
BUY_DIP = 0.90                     # high only at this share of the last day's price or less: others won about half the time
BUY_FLOOR = 0.65                   # a price under this share of the last day's has broken: no rating
BUY_MIN = 50000                    # 5 g: the gains of smaller trades could not be believed
GLUT, GLUT_CHANCE = 2.0, 0.40      # times the usual units on sale: more is coming than goes; and what is left of the chance
STOCK_H, STOCK_SEEN = 72, 20       # the usual: the median of so many hours, with at least so many prices
BUY_CAP, BUY_BOOK = 1500000, 0.3   # copper in one trade, and at most this share of what is on sale


def _logit(x: float) -> float:
    x = min(0.97, max(0.03, x))
    return math.log(x / (1 - x))


def _point(values: list[float], q: float) -> float:
    values, at = sorted(values), q * (len(values) - 1)
    i = int(at)
    return values[i] + (values[min(i + 1, len(values) - 1)] - values[i]) * (at - i)


def record(pts, flow_h: float, under) -> tuple[float, list[int]] | None:
    """(share of the hours in which a listing 1 copper under the cheapest sold within 2 hours, the 10, 30, 50, 70
    and 90% points of the highest cheapest price in the 8 hours after each hour), over the last three days.
    `under` tells how many units of a point stand under a price. None with too little to go by."""
    by = {p.ts // 3600: p for p in pts}
    if not by or max(by) - min(by) < MIN_SPAN_H:
        return None
    last, unit, won, peaks = max(by), max(1, int(0.25 * flow_h)), [], []
    for h in range(last - LOOK_H, last - 1):
        first = by.get(h)
        if not first:
            continue
        if h >= last - LOOK_H + 6:
            price, gone, before = first.minp - 1, 0.0, first
            for then in (by.get(h + 1), by.get(h + 2)):
                if then:
                    if then.minp > price:
                        gone += max(0.0, under(before, then.minp) - under(before, price))
                    before = then
            won.append(gone >= unit)
        if h <= last - PEAK_H:
            after = [by[h + k].minp for k in range(1, PEAK_H + 1) if h + k in by]
            if after:
                peaks.append(max(after))
    if len(won) < MIN_SEEN or len(peaks) < MIN_SEEN:
        return None
    return sum(won) / len(won), [max(1, round(_point(peaks, q))) for q in POINTS]


def _level(price: float, peaks: list[int]) -> float:
    """How often the market was above this price at some time in the next 8 hours."""
    if price < peaks[0]:
        return 0.95
    for i in range(4):
        if peaks[i] <= price < peaks[i + 1]:
            return 1 - (POINTS[i] + 0.2 * (price - peaks[i]) / (peaks[i + 1] - peaks[i]))
    return 0.05


def sell(price: float, *, first: bool, market: float, units: float, flow: float, usual: float,
         won: float, peaks: list[int], hour: int) -> float:
    """The chance that a listing at `price` sells within 8 hours. `first`: hardly anything stands under it.
    `market` and `units` are the scan's, `usual` is the guide's "sell at", `hour` is Pacific."""
    a, level, dear, over, stock, front, rec, busy = SELL
    x = (a + level * _logit(_level(price, peaks)) + dear * max(math.log(price / market), math.log(0.85))
         + over * min(1.0, max(0.0, math.log(price / usual)))
         + stock * max(math.log((units + 1) / (24 * flow + 1)), math.log(1 / 3))
         + front * first + rec * _logit(won) + busy * (hour in BUSY))
    return 1 / (1 + math.exp(-x))


def steady(pts, flow_h: float, price_at) -> tuple[int, int] | None:
    """(usual price, start of the buy formula times 100) from the last day: the median market value, how far above
    it the going price stood in the best fifth of the hours, and how many days of stock there are.
    `price_at(point, units)` is the price at which that many units are reached."""
    last = [p for p in pts if p.ts > pts[-1].ts - 86400] if pts else []
    if len(last) < 12 or flow_h < 1:
        return None
    usual = _point([p.mkt for p in last], 0.5)
    up = math.log(_point([price_at(p, 0.25 * flow_h) for p in last], 0.8) / usual)
    stock = math.log(max(1, last[-1].qty) / (24 * flow_h))
    return round(usual), round(100 * (-0.28 + 3.3 * min(0.3, max(0.0, up)) - 0.36 * min(4.0, max(-1.0, stock))))


def stock(pts) -> int:
    """The units usually on sale, from the last three days without the latest price; 0 when not known."""
    seen = [p.qty for p in pts[:-1] if p.ts > pts[-1].ts - STOCK_H * 3600]
    return round(statistics.median(seen)) if len(seen) >= STOCK_SEEN else 0


def lowest(pts) -> int:
    """The cheapest price of the last 24 hours, the latest included."""
    return round(min((p.minp for p in pts if p.ts >= pts[-1].ts - 86400), default=0))


def buy(price: float, usual: float, start: float, glut: bool = False, at_low: bool = True) -> float | None:
    """The chance that buying at `price` (the average of the units to buy) makes gold within three days.
    `glut`: over GLUT times the usual units are on sale. `at_low`: the cheapest unit costs no more than the lowest
    price of the last 24 hours."""
    if not usual or price < BUY_FLOOR * usual:
        return None
    d = math.log(price / usual)
    chance = 1 / (1 + math.exp(-(start / 100 - (BUY_UNDER * max(d, -0.2) if d < 0 else BUY_OVER * min(d, 0.25)))))
    return min(chance, GLUT_CHANCE if glut else 1.0 if price <= BUY_DIP * usual and at_low else BUY_MEDIUM)


def buy_shown(chance: float) -> int:
    """In steps of 5%, rounded down, from 20 to 75."""
    return min(75, max(20, 5 * int(chance * 20 + 1e-9)))


def buy_word(chance: float) -> str:
    return "high" if chance >= BUY_HIGH else "medium" if chance >= BUY_MEDIUM else "low"


def high_under(usual: float, start: float, low: float = math.inf) -> int:
    """Up to this price a buy is rated high; 0 when there is no such price, also when one freak listing was the lowest."""
    gap = _logit(BUY_HIGH) - start / 100
    limit = 0 if gap > BUY_UNDER * 0.2 else int(min(low, usual * min(BUY_DIP, math.exp(-gap / BUY_UNDER))))
    return limit if limit >= BUY_FLOOR * usual else 0


def shown(chance: float) -> int:
    """In steps of 10%, from 10 to 90: finer would claim more than one week of prices can tell."""
    return min(90, max(10, 10 * int(chance * 10 + 0.5)))


def word(percent: int) -> str:
    return "high" if percent >= 70 else "medium" if percent >= 40 else "low"
