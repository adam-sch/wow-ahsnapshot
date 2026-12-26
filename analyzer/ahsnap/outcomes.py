"""What became of your own auctions, and how that compares with the chance the addon showed when you posted them.

Read from the records the addon keeps since 0.15.0 (`fates` in AHSnapshot.lua): the post with its chance, the auctions in
the game's own list, cancellations, and the mails of auctions that sold or ran out. An auction that left the list before
its time without being cancelled was sold. One that ran out unseen is settled by its mail, or stays "not known".
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

HOURS = {1: 2, 2: 8, 3: 24}      # by the duration code of a post
MAIL_LIFE = 30 * 86400           # of a mail with goods that ran out, from the end of the auction; a sale's mail comes up to an hour later
SLACK = 3 * 3600                 # a mail may come this long after the auction ended
BANDS = (("high", 70, 101), ("medium", 40, 70), ("low", 0, 40))


@dataclass
class Post:
    ts: int
    key: str
    name: str | None
    units: int
    price: int
    hours: int
    chance: int | None           # percent, as shown; None when it could not be rated
    cheapest: int | None
    ahead: int | None            # units on sale for the same price or less
    auction: str = ""
    result: str = "not known"    # sold, part, expired, cancelled, up, not known
    sold: int | None = None      # units
    by: int | None = None        # known to be sold by then


def _number(text) -> int | None:
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def posts(conn: sqlite3.Connection, now: int) -> list[Post]:
    """Your posts, oldest first, each with what became of it."""
    names = dict(conn.execute("SELECT key, name FROM items WHERE key IN (SELECT key FROM fates WHERE kind = 'P')"))
    out, seen, gone, cancelled, mails = [], {}, {}, {}, []
    for ts, _seq, kind, ref, key, info in conn.execute("SELECT ts, seq, kind, ref, key, info FROM fates ORDER BY ts, seq"):
        a = (info.split("|") + [""] * 9)[:9]
        if kind == "P":
            out.append(Post(ts, key, names.get(key), _number(a[0]) or 1, _number(a[1]) or 0, HOURS.get(_number(a[2]), 24),
                            _number(a[3]), _number(a[4]), _number(a[5]), ref))
        elif kind == "A":
            seen.setdefault(ref, []).append((ts, key, _number(a[0]) or 0, _number(a[1]), _number(a[2]) or 0))
        elif kind == "G":
            gone[ref] = ts
        elif kind == "C":
            cancelled[ref] = ts
        elif kind == "M" and ref in ("S", "E"):
            mails.append([ts + (_number(a[2]) or 0) - MAIL_LIFE, ref, key.removeprefix("n:"), _number(a[0]) or 1])
    linked = {p.auction for p in out if p.auction}
    for p in out:
        if not p.auction:        # the game gave no number: the first auction like it that appeared after the post
            fits = [(rows[0][0], ref) for ref, rows in seen.items() if ref not in linked
                    and rows[0][1:4] == (p.key, p.units, p.price) and p.ts <= rows[0][0] < p.ts + p.hours * 3600]
            if fits:
                p.auction = min(fits)[1]
                linked.add(p.auction)
    unseen = []
    for p in out:
        ends, rows = p.ts + p.hours * 3600, seen.get(p.auction, [])
        left = rows[-1][2] if rows else p.units
        done = next((r[0] for r in rows if r[4] == 1), None)
        away = gone.get(p.auction)
        if away and rows and rows[-1][0] > away:
            away = None          # it came back: the list had not been whole
        if p.auction in cancelled:
            p.result, p.sold = "cancelled", max(0, p.units - left)
        elif done or away and away < ends:
            p.result, p.sold, p.by = "sold", p.units, done or away
            owed = p.units       # its mails must not settle another post
            for m in [m for m in mails if m[1] == "S" and m[2] == p.name and p.ts <= m[0] <= p.by + SLACK]:
                if m[3] <= owed:
                    mails.remove(m)
                    owed -= m[3]
        elif now < ends:
            p.result = "up"
        else:
            unseen.append((p, ends, left))
    # the mail that fits best settles its post first: as many units as were left, then the nearest time
    pairs = sorted(((m[3] != left, abs(m[0] - ends), n, k) for n, (p, ends, left) in enumerate(unseen) for k, m in enumerate(mails)
                    if m[1] == "E" and m[2] == p.name and m[3] <= p.units and abs(m[0] - ends) <= SLACK))
    used, settled = set(), set()
    for _, _, n, k in pairs:
        if n not in settled and k not in used:
            settled.add(n)
            used.add(k)
            p = unseen[n][0]
            p.sold = p.units - mails[k][3]
            p.result = "part" if p.sold else "expired"
    for n, (p, ends, _) in enumerate(unseen):
        came = [k for k, m in enumerate(mails) if n not in settled and k not in used and m[1] == "S" and m[2] == p.name
                and p.ts <= m[0] <= ends + SLACK and m[3] == p.units]
        if came:
            used.add(came[0])
            p.result, p.sold, p.by = "sold", p.units, mails[came[0]][0]
    return out


def by_band(rows: list[Post], hours: int = 8) -> list[tuple[str, int, int, int, int, int, int]]:
    """(chance shown, posts settled, sold out, sold in part, ran out, not known, the share foretold in percent), for posts of
    that many hours. The chance is one for 8 hours, so posts of 2 hours sell less often than it says. Many not known make the share look too good, as sales are seen sooner."""
    out = []
    for word, low, high in BANDS:
        band = [p for p in rows if p.chance is not None and low <= p.chance < high and p.hours == hours]
        done = [p for p in band if p.result in ("sold", "part", "expired")]
        count = [sum(p.result == r for p in band) for r in ("sold", "part", "expired", "not known")]
        out.append((word, len(done), *count, round(sum(p.chance for p in done) / len(done)) if done else 0))
    return out
