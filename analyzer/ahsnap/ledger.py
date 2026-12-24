"""What you hold and what it cost, from the trades the addon records (table `trades`).

Units are matched first in, first out. A purchase older than MAX_AGE days no longer counts as
held: most stock trades within days, and units you used up yourself leave no trade record,
so without a limit they would count as held for ever and block new purchases. `ahs.py gone` records what
was given away or used up (kind G): what it cost is then a loss.

Deposits: the auction house keeps the deposit of what does not sell and returns it, unit by unit,
with a sale. Cancelling loses it too. The game records no loss of its own, so it is worked out here
from the posts that ran out unsold.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

MAX_AGE = 30                       # days a purchase counts as held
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
    bought: int = 0
    paid: int = 0
    posted: int = 0                # units put up, relisted units counted again
    sold: int = 0
    received: int = 0              # after the cut
    listed: int = 0                # units posted, not yet expired and not known to be sold
    lost_deposits: float = 0.0     # copper, on listings that ran out unsold
    lost_on_held: float = 0.0      # the part of it lost since the oldest unit still held was bought
    gone: int = 0                  # given away or used up
    profit: float = 0.0            # on sold units whose purchase is on record, less lost deposits and what is gone
    matched: int = 0               # sold units matched to a recorded purchase
    position: Position = field(default_factory=Position)


def result(conn: sqlite3.Connection, key: str, at: int) -> ItemResult:
    """Trades in one item up to `at`."""
    out = ItemResult(key)
    lots: list[list] = []          # [ts, units, copper per unit or None]
    vendor = vendor_price(conn, key)
    posts: list[list] = []         # [end, units not known to be sold, deposit per unit, start]
    for ts, kind, qty, amount, extra in conn.execute(
            "SELECT ts, kind, qty, amount, extra FROM trades WHERE key = ? AND ts <= ? ORDER BY ts, seq", (key, at)):
        if kind == "B":
            out.bought += qty
            out.paid += amount or 0
            lots.append([ts, qty, amount / qty if amount else None])
        elif kind == "P":
            out.posted += qty
            hours = DURATION_H.get(extra, 24)
            posts.append([ts + hours * 3600, qty, deposit(vendor, hours), ts])
        elif kind in "SG":
            net = (amount or 0) - (extra or 0)
            if kind == "S":
                out.sold += qty
                out.received += net
            else:
                out.gone += qty
            # which listing sold is not on record: the newest are taken first, since what older
            # ones had left came back and was posted again
            gone = qty if kind == "S" else 0
            for post in reversed(posts):
                took = min(gone, post[1])
                post[1] -= took
                gone -= took
            left = qty
            while left and lots:
                if ts - lots[0][0] > MAX_AGE * 86400:
                    lots.pop(0)
                    continue
                take = min(left, lots[0][1])
                if lots[0][2] is not None:
                    out.profit += net * take / qty - take * lots[0][2]
                    out.matched += take if kind == "S" else 0
                lots[0][1] -= take
                left -= take
                if not lots[0][1]:
                    lots.pop(0)
    held = [x for x in lots if at - x[0] <= MAX_AGE * 86400]
    pos = out.position
    pos.units = sum(x[1] for x in held)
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


def held_keys(conn: sqlite3.Connection, at: int) -> list[str]:
    return [k for k in traded_keys(conn, at - MAX_AGE * 86400) if result(conn, k, at).position.units]
