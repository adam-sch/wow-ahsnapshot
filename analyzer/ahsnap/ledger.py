"""What you hold and what it cost, from the trades the addon records (table `trades`).

Units are matched first in, first out. A purchase older than MAX_AGE days no longer counts as
held: the plan's items trade within days, and units you used up yourself leave no trade record,
so without a limit they would count as held for ever and block new purchases.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

MAX_AGE = 7                        # days a purchase counts as held
DURATION_H = {1: 12, 2: 24, 3: 48} # hours an auction runs, by the duration recorded with a post


@dataclass
class Position:
    units: int = 0                 # still held (or listed)
    cost: float = 0.0              # copper paid for those units; units with no known price left out
    priced: int = 0                # held units whose price is known

    @property
    def unit_cost(self) -> float | None:
        return self.cost / self.priced if self.priced else None


@dataclass
class ItemResult:
    key: str
    bought: float = 0              # with made_from: ore counted as the bars it makes
    paid: int = 0
    posted: int = 0                # units put up, relisted units counted again
    sold: int = 0
    received: int = 0              # after the cut
    listed: int = 0                # units posted, not yet expired and not known to be sold
    profit: float = 0.0            # on sold units whose purchase is on record
    matched: int = 0               # sold units matched to a recorded purchase
    position: Position = field(default_factory=Position)


def _rows(conn: sqlite3.Connection, keys, at: int):
    marks = ",".join("?" * len(keys))
    return conn.execute(f"SELECT ts, kind, key, qty, amount, extra FROM trades WHERE key IN ({marks}) AND ts <= ? "
                        "ORDER BY ts, seq", (*keys, at)).fetchall()


def result(conn: sqlite3.Connection, key: str, at: int, *, made_from: tuple[str, int] | None = None) -> ItemResult:
    """Trades in one item up to `at`. With made_from = (ore key, ore per bar), `key` is the bar:
    ore purchases count as bars, so the position is in bars whether or not the ore is smelted yet."""
    ore, per = made_from or (None, 1)
    out = ItemResult(key)
    lots: list[list] = []          # [ts, units, copper per unit or None]
    for ts, kind, k, qty, amount, extra in _rows(conn, [key] + ([ore] if ore else []), at):
        n = qty / per if k == ore else qty
        if kind == "B":
            out.bought += n
            out.paid += amount or 0
            lots.append([ts, n, amount / n if amount else None])
        elif kind == "P" and k == key:
            out.posted += qty
            if at - ts < DURATION_H.get(extra, 12) * 3600:
                out.listed += qty
        elif kind == "S":
            net = (amount or 0) - (extra or 0)
            if k == key:
                out.sold += qty
                out.listed = max(0, out.listed - qty)
            out.received += net
            left = n
            while left > 1e-9 and lots:
                if ts - lots[0][0] > MAX_AGE * 86400:
                    lots.pop(0)
                    continue
                take = min(left, lots[0][1])
                if lots[0][2] is not None:
                    out.profit += net * take / n - take * lots[0][2]
                    out.matched += take
                lots[0][1] -= take
                left -= take
                if lots[0][1] <= 1e-9:
                    lots.pop(0)
    held = [x for x in lots if at - x[0] <= MAX_AGE * 86400]
    pos = out.position
    pos.units = int(sum(x[1] for x in held) + 1e-6)
    out.listed = min(out.listed, pos.units)
    pos.priced = sum(x[1] for x in held if x[2] is not None)
    pos.cost = sum(x[1] * x[2] for x in held if x[2] is not None)
    return out


def traded_keys(conn: sqlite3.Connection, since: int = 0) -> list[str]:
    return [r[0] for r in conn.execute("SELECT key FROM trades WHERE ts >= ? GROUP BY key ORDER BY MAX(ts) DESC",
                                       (since,))]
