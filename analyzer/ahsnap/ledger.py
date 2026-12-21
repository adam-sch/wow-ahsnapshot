"""What you hold and what it cost, from the trades the addon records (table `trades`).

Units are matched first in, first out. A purchase older than MAX_AGE days no longer counts as
held: the plan's items trade within days, and units you used up yourself leave no trade record,
so without a limit they would count as held for ever and block new purchases.

Deposits: the auction house keeps the deposit of what does not sell and returns it, unit by unit,
with a sale. Cancelling loses it too. The
game records no loss of its own, so it is worked out here from the posts that ran out unsold.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

MAX_AGE = 7                        # days a purchase counts as held
# Deposit for a 24 hour listing, as a share of the vendor sell price; other durations in proportion.
# Read off the game on 2026-12-21: 269 Dark Iron Ore (vendor price 5s) cost 8g 7s for 24 hours.
DEPOSIT_24H = 0.60
DURATION_H = {1: 2, 2: 8, 3: 24}   # hours an auction runs in Forever, by the duration recorded with a post


def deposit(vendor: float | None, hours: float) -> float:
    """Copper per unit to list for `hours`. 0 for items vendors do not buy (the game may charge a small
    minimum for the whole listing) and for an unknown vendor price: callers check for that."""
    return (vendor or 0) * DEPOSIT_24H * hours / 24


def vendor_price(conn: sqlite3.Connection, key: str) -> int | None:
    row = conn.execute("SELECT vendor FROM items WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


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
    lost_deposits: float = 0.0     # copper, on listings that ran out unsold
    lost_on_held: float = 0.0      # the part of it lost since the oldest unit still held was bought
    profit: float = 0.0            # on sold units whose purchase is on record, less lost deposits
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
    vendor = vendor_price(conn, key)
    posts: list[list] = []         # [end, units not known to be sold, deposit per unit, start]
    for ts, kind, k, qty, amount, extra in _rows(conn, [key] + ([ore] if ore else []), at):
        n = qty / per if k == ore else qty
        if kind == "B":
            out.bought += n
            out.paid += amount or 0
            lots.append([ts, n, amount / n if amount else None])
        elif kind == "P" and k == key:
            out.posted += qty
            hours = DURATION_H.get(extra, 24)
            posts.append([ts + hours * 3600, qty, deposit(vendor, hours), ts])
        elif kind == "S":
            net = (amount or 0) - (extra or 0)
            if k == key:
                out.sold += qty
                # which listing sold is not on record: the newest are taken first, since what older
                # ones had left came back and was posted again
                gone = qty
                for post in reversed(posts):
                    took = min(gone, post[1])
                    post[1] -= took
                    gone -= took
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
    out.listed = min(sum(p[1] for p in posts if p[0] > at), pos.units)
    out.lost_deposits = sum(p[1] * p[2] for p in posts if p[0] <= at)
    if held:
        out.lost_on_held = sum(q * fee for end, q, fee, began in posts if end <= at and began >= held[0][0])
    out.profit -= out.lost_deposits
    pos.priced = sum(x[1] for x in held if x[2] is not None)
    pos.cost = sum(x[1] * x[2] for x in held if x[2] is not None)
    return out


def traded_keys(conn: sqlite3.Connection, since: int = 0) -> list[str]:
    return [r[0] for r in conn.execute("SELECT key FROM trades WHERE ts >= ? GROUP BY key ORDER BY MAX(ts) DESC",
                                       (since,))]
