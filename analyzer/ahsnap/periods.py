"""Days that were not like the others: holidays, events and launches that may have moved prices.

A day is marked by its date alone, so prices recorded long ago are marked as soon as a period is listed here, and
nothing has to be stored with them. `python ahs.py periods` shows how far prices in each stood from the weeks around it.

Its days are days on the player's clock (Pacific). Hourly prices are matched exactly. Daily prices have only a UTC date, which
runs from 16:00 to 16:00 here: they go by that date, so the evening before a period counts with its first day.

Each period has a weight: how much its days count where days are weighed against each other. All are 1 for now, which
changes nothing: one Christmas cannot tell its effect from the week's own trend. To let one count less, set its weight
(0.5 = half), run the tests, and compare the advice with and without it on days it has not seen. Never 0: a look-back
that lies wholly inside the period would have nothing left; equal weights cancel out there, as they should.

Weighed: "buy at" and "sell at" (guide.prices), best hours and weekdays (rhythm), the weekday bars of the dashboard.
Not weighed, because they take medians, maxima or counts: flow, the highs of the last days, price confidence,
evening trades (off), deals. Not cured by a weight: the ratings in chance.py, fitted on 2026-12-15 to 12-23. Fit them again on ordinary weeks."""

from __future__ import annotations

import sqlite3
import statistics
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .market import HOUSE, PLAN_TZ


@dataclass(frozen=True)
class Period:
    name: str
    first: date                    # days on the player's clock, both included
    last: date
    note: str = ""
    weight: float = 1.0            # over 0, at most 1

    def __post_init__(self):
        if self.first > self.last or not 0 < self.weight <= 1:
            raise ValueError(f"periods.py, {self.name}: its last day must not be before its first, and its weight must be over 0 and at most 1")


PERIODS = (
    Period("Launch", date(2026, 11, 4), date(2026, 11, 30), "out on November 4, 15:00 Pacific (Blizzard); everyone levels. Its end is a guess."),
    Period("Thanksgiving", date(2026, 11, 26), date(2026, 11, 29), "a long weekend."),
    Period("First raids", date(2026, 12, 9), date(2026, 12, 14), "three raids from December 9, 15:00 Pacific (Blizzard), to the first weekly reset."),
    Period("Winter Veil", date(2026, 12, 15), date(2027, 1, 2), "the game's own holiday (Blizzard)."),
    Period("Christmas week", date(2026, 12, 21), date(2026, 12, 27), "schools are out, raids are fewer. On the 24th and 25th about a fifth less left the market; prices fell by 1 to 2%."),
    Period("New Year week", date(2026, 12, 28), date(2027, 1, 3), "schools are out, a long weekend at its end."),
    Period("Hardcore launch", date(2027, 2, 4), date(2027, 2, 10), "new Hardcore realms from February 4, 15:00 Pacific (Blizzard): players may leave for them."),
    # To add once Blizzard names the days: the raids and dungeons of spring 2027. The Darkmoon Faire moves a few
    # items only and is in opps.EVENTS; the weekly raid reset is a weekday, which rhythm.py finds by itself.
)

AROUND_D = 14                      # days before and after to compare a period with
MIN_DAYS = 4                       # with a price, on each side


def on(day: date) -> list[Period]:
    """The periods a day belongs to."""
    return [p for p in PERIODS if p.first <= day <= p.last]


def weight(day: date) -> float:
    """How much a day counts: the least weight of its periods, 1 on an ordinary day."""
    return min((p.weight for p in on(day)), default=1.0)


def weight_at(ts: float) -> float:
    return weight(datetime.fromtimestamp(ts, PLAN_TZ).date())


def _ordinary(day: date, period: Period) -> bool:
    """A day to compare the period with: in none of the others, but for a longer one that the period itself is a part of."""
    return not any(p.last < period.last or p.first > period.first for p in on(day) if p is not period)


def skew(conn: sqlite3.Connection, period: Period, keys: list[str], today: date) -> tuple[int, int, float, float, bool] | None:
    """(days with prices, items, price, amount on sale, compared with both sides?) of a period against the ordinary days up to two weeks before and after
    it: medians over the items, 1.0 = the same. With days on one side only, the trend of the market is in it too."""
    from . import umbral
    end, price, amount, seen, both = min(period.last, today - timedelta(days=1)), [], [], set(), 0
    if end < period.first:
        return None
    for key in keys:
        inside, before, after = [], [], []
        for r in umbral.daily(conn, key, house=HOUSE):
            day = date.fromisoformat(r["day"])
            if not r["mkt"] or not r["qty"] or day >= today:
                continue
            if period.first <= day <= end:
                inside.append((r["mkt"], r["qty"]))
                seen.add(day)
            elif _ordinary(day, period) and timedelta(0) < period.first - day <= timedelta(days=AROUND_D):
                before.append((r["mkt"], r["qty"]))
            elif _ordinary(day, period) and timedelta(0) < day - period.last <= timedelta(days=AROUND_D):
                after.append((r["mkt"], r["qty"]))
        sides = [s for s in (before, after) if len(s) >= MIN_DAYS]
        if inside and sides:                       # each side counts the same, however many days it has
            both += len(sides) == 2
            usual = [statistics.mean(statistics.median(x[i] for x in s) for s in sides) for i in (0, 1)]
            price.append(statistics.median(x[0] for x in inside) / usual[0])
            amount.append(statistics.median(x[1] for x in inside) / usual[1])
    return (len(seen), len(price), statistics.median(price), statistics.median(amount), 2 * both > len(price)) if price else None
