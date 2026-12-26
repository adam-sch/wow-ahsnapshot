"""Opportunities: what to buy now because it should sell for clearly more, soon or in some weeks, and what
to do with the stock you hold. Small trades are left out: they are not worth the walk.

Three kinds survived tests on days, and on seven other auction houses, that had no part in setting them
(2026-12-22; WORKLOG has the figures). Every one is still a test, from one or two weeks of prices:

- layer:   someone dumps a small stack far under an otherwise normal market. It is gone within the hour, so
           only the addon can show it, from its own scan. This module sends it each item's usual price and
           how many units one seller can get rid of.
- evening: items whose cheapest price between 15:30 and 22:30 beat the morning's by more than the fees on most
           of the last five days. Buy between 09:30 and 13:30 at or under the usual price, list from 14:30.
           Off since 2026-12-25 (EVENINGS): of ten replayed four won, and they lost gold.
- event:   goods handed in at the Darkmoon Faire, bought well before it opens and sold while it runs.

What did not work, so that nobody tries it again: ordinary dips and overreactions, buying out the cheap end
to list higher, prices under the regional average, rebounds after a crash, multi-week lows, shrinking supply,
climbers, weekday rhythms, and carrying goods to or from the neutral house.

Amounts follow the flow of goods on this auction house (guide.flow), not the regional sales figure.
"""

from __future__ import annotations

import math
import sqlite3
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from . import guide, hotfixes, ledger, umbral
from .market import CUT, DAY_START_HOUR, HOUSE, PLAN_TZ, PLAYER_HOURS, STALE_AFTER, coin

TRADE_MAX = 150_0000               # copper in one trade
MIN_UNIT = 300                     # copper: cheaper goods come by the thousand and block the bags and the mailbox
MIN_GAIN = 5_0000                  # least gain of a trade worth the effort, after fees
LIST_GAIN = 20000                  # 2 g: less profit from your stock is no reason to walk to the auction house
EVENING_GAIN = 8_0000              # of an evening trade: in a replay they brought a third of what they promised
LEAVING_HOUR = 22                  # from then on, a listing should last the night

LAYER_FLOW = 2                     # units an hour: slower things did not sell again in time

# Buying in the morning for the evening is not offered since 2026-12-25: replayed over 12-18 to 12-24 with all fees, 4 of 10
# such trades won and they lost 40 g together, 38 of it on the last three days. Try them again on days after the holidays.
EVENINGS = False
EVENING_DAYS, EVENING_SEEN = 5, 4  # days looked at, and needed
EVENING_SHARE = 0.66               # of them on which the evening paid more than the fees
EVENING_BEAT = 1.10                # evening price after the cut against the morning's
EVENING_TOP = 1.5                  # the list price: the rise three evenings in four reached, at most this
EVENING_FLOOR = 0.75               # of the 3-day price: under it something has happened
BUY_HOURS = range(9, 14)
RUSH = range(15, 23)

ALERT_CHARS = 200                  # a phone message is cut after that
NOTICE_HOURS = range(8, 23)     # only something to buy or list is worth a push at night
EVENT_RETURN = 1.25                # least return at the last event's prices
EVENT_BUY = (14, 3)                # days before it opens: first and last day to buy
EVENT_LISTINGS = 10                # more listings of 2 hours than that are too much work
EVENT_GAIN = 10_0000               # least expected gain of goods held for weeks
DEAD = 1.2                         # times the cheapest price: a listing over that hardly sells
NEAR = 0.97                        # of the price to wait for: close enough
SLOW_DAYS = 2.5                    # held that long with the price never there: say what selling now brings


@dataclass(frozen=True)
class Event:
    """Dated demand: what sold for more while the last one ran."""
    name: str
    opens: date
    closes: date                   # sell before this day
    last: tuple[date, date]        # the days of the last one whose prices are the target
    items: tuple[str, ...]


# Dates of January's Faire from the game files (kami-labs.fr calendar), not from Blizzard: look at the calendar in
# the game before buying. In December these rose by 32 to 54% while the Faire ran; other turn-ins did not cover
# the fees, and Glowing Scorpid Blood rose no more than the whole market. One Faire is one observation, and the quests stop at a reputation, so demand may be lower.
EVENTS = (
    Event("Darkmoon Faire", date(2027, 1, 4), date(2027, 1, 11), (date(2026, 12, 7), date(2026, 12, 12)),
          ("Dense Grinding Stone", "Rugged Armor Kit", "Thorium Widget")),
)


@dataclass
class Opp:
    kind: str                      # evening, event
    key: str
    name: str
    units: int
    limit: int                     # copper per unit, at most
    sell: int                      # copper per unit, to list at
    gain: float                    # copper after the cut and one lost deposit, when all is bought at the limit and sold
    hours: int                     # listing time
    buy_from: int                  # unix seconds
    buy_to: int
    list_from: int
    list_to: int
    why: str
    now: int | None = None         # latest market value
    have: int = 0                  # units of it you hold already

    @property
    def want(self) -> int:
        return max(0, self.units - self.have)

    @property
    def brings(self) -> float:
        """The gain on the units still to buy."""
        return self.gain * self.want / self.units if self.units else 0.0

    def open(self, at_ts: int) -> bool:
        return self.buy_from <= at_ts < self.buy_to

    def good(self, at_ts: int) -> bool:
        """The price is right and it is the time to buy."""
        return self.open(at_ts) and bool(self.now) and self.now <= self.limit and self.brings >= MIN_GAIN


@dataclass
class Layer:
    """What the addon needs to spot a dumped stack in its own scan."""
    key: str
    usual: int                     # copper per unit
    units: int


@dataclass
class Holding:
    key: str
    name: str
    held: int
    listed: int
    cost: float | None             # copper per unit
    lost: float = 0.0              # deposits lost per unit
    even: float | None = None
    now: int | None = None         # cheapest listing
    target: int | None = None      # list once the cheapest is there
    price: int | None = None       # what to list at now
    units: int = 0                 # to list now
    hours: int = 2
    deposit: float = 0.0           # for those units
    action: str = "WAIT"           # LIST, WAIT, UP (all listed)
    why: str = ""
    list_from: int | None = None
    list_to: int | None = None
    slow: bool = False             # the price has not been there for days


@dataclass
class Board:
    at: datetime
    through: datetime | None = None
    opps: list[Opp] = field(default_factory=list)
    layers: list[Layer] = field(default_factory=list)
    stock: list[Holding] = field(default_factory=list)
    guide: list = field(default_factory=list)
    notes_old: bool = False

    @property
    def stale(self) -> bool:
        return self.through is None or (self.at - self.through).total_seconds() > STALE_AFTER + 1800

    @property
    def names(self) -> list[str]:
        """What you hold or could buy."""
        return sorted({o.name for o in self.opps} | {h.name for h in self.stock})

    def buys(self) -> list[Opp]:
        return [] if self.stale else [o for o in self.opps if o.good(int(self.at.timestamp()))]


def _local(ts: int) -> datetime:
    return datetime.fromtimestamp(ts, PLAN_TZ)


def _at(day: date, hour: int, minute: int = 0) -> int:
    return int(datetime(day.year, day.month, day.day, hour, minute, tzinfo=PLAN_TZ).timestamp())


def _median_since(pts: list, at_ts: int, hours: int, name: str) -> float | None:
    values = [getattr(p, name) for p in pts if p.ts > at_ts - hours * 3600]
    return statistics.median(values) if values else None


def layer(item: guide.Guide, at_ts: int) -> Layer | None:
    """The price an item normally starts at: the lower of its last day and its last three days."""
    if item.flow < LAYER_FLOW:
        return None
    pts = [p for p in item.pts if p.ts > at_ts - 72 * 3600]
    if len(pts) >= 60:
        usual = min(_median_since(pts, at_ts, 24, "minp") or 0, _median_since(pts, at_ts, 72, "minp"))
    else:
        usual = item.mid
    units = guide.own_units(item.flow, 8)
    # even a stack at a third of its price would not make enough
    if not usual or usual < MIN_UNIT or units < 1 or units * usual * 0.6 < MIN_GAIN:
        return None
    return Layer(item.key, int(usual), min(units, max(1, int(TRADE_MAX // (usual * 0.5)))))


def evening(item: guide.Guide, vendor: int | None, at: datetime) -> Opp | None:
    """An item that is dearer on most evenings than in the morning, by more than the fees."""
    at_ts = int(at.timestamp())
    if vendor is None or not item.pts:
        return None
    today = at.date() if at.hour < BUY_HOURS.stop else at.date() + timedelta(days=1)     # the next buying hours
    by_day: dict[date, dict[int, object]] = {}
    for p in item.pts:
        t = _local(p.ts)
        by_day.setdefault(t.date(), {})[t.hour] = p
    ratios = []
    for n in range(1, EVENING_DAYS + 1):
        hours = by_day.get(today - timedelta(days=n), {})
        morning = [hours[h].mkt for h in BUY_HOURS if h in hours]
        rush = [hours[h].minp for h in RUSH if h in hours]
        if len(morning) >= 3 and len(rush) >= 5:
            ratios.append(max(rush) / statistics.median(morning))
    wins = sum(r * (1 - CUT) > EVENING_BEAT for r in ratios)
    if len(ratios) < EVENING_SEEN or wins < EVENING_SHARE * len(ratios):
        return None
    day3 = _median_since(item.pts, at_ts, 72, "mkt")
    limit = int(min(_median_since(item.pts, at_ts, 24, "mkt") or day3, day3))
    sell = int(limit * min(EVENING_TOP, statistics.quantiles(ratios, n=4, method="inclusive")[0]))
    last = item.pts[-1]
    units = int(min(guide.own_units(item.flow, 8), 0.15 * last.qty, TRADE_MAX // limit))
    each = sell * (1 - CUT) - limit - ledger.deposit(vendor, 8)
    if units < 1 or limit < MIN_UNIT or units * each < EVENING_GAIN or limit > item.sell or each < 0.10 * limit or last.mkt < EVENING_FLOOR * day3:
        return None
    return Opp("evening", item.key, item.name, units, limit, sell, units * each, 8, _at(today, 9, 30), _at(today, 13, 59),
               _at(today, 14, 30), _at(today, 18), f"dearer in the evening on {wins} of the last {len(ratios)} days", int(last.mkt))


def event(conn: sqlite3.Connection, ev: Event, name: str, at: datetime, held: bool = False) -> Opp | None:
    """Goods for a dated event, at a price that leaves a quarter even at the last event's prices. With `held`,
    also after the buying days: what they are to be sold for, until it closes."""
    row = conn.execute("SELECT key, vendor FROM items WHERE name = ? AND suffix IS NULL", (name,)).fetchone()
    first, last = ev.opens - timedelta(days=EVENT_BUY[0]), ev.opens - timedelta(days=EVENT_BUY[1])
    if not row or row[1] is None or not first <= at.date() <= (ev.closes if held else last):
        return None
    key, vendor = row
    then = [(d["minp"] + d["mkt"]) / 2 for d in umbral.daily(conn, key, house=HOUSE, since=_at(ev.last[0], 0) - 86400)
            if d["minp"] and d["mkt"] and str(ev.last[0]) <= d["day"] <= str(ev.last[1])]
    at_ts = int(at.timestamp())
    pts = guide.points(conn, key, at_ts, guide.LOOK_H)
    if len(then) < 4 or not (pts or held):
        return None
    level = statistics.median(then)
    fee = ledger.deposit(vendor, 8)
    limit = int((level * (1 - CUT) - fee) / EVENT_RETURN)
    units = int(min(EVENT_LISTINGS * guide.own_units(guide.item_flow(conn, key, pts, at_ts), 2), TRADE_MAX // max(limit, 1)))
    gain = units * (level * (1 - CUT) - limit - fee)
    if not held and (units < 1 or limit < MIN_UNIT or gain < EVENT_GAIN):
        return None
    return Opp("event", key, name, units, limit, int(level), gain, 8, _at(first, 9, 30), _at(last, 23, 59),
               _at(ev.opens - timedelta(days=2), 9, 30), _at(ev.closes - timedelta(days=1), 22),
               f"for the {ev.name}, {ev.opens:%b} {ev.opens.day} to {ev.closes.day}, at December's prices; check its date in the game's calendar first", int(pts[-1].mkt) if pts else None)


def hold(conn: sqlite3.Connection, key: str, at: datetime, opps: list[Opp]) -> Holding | None:
    """Advice on something you hold: list it once the market is at its usual selling price, else wait."""
    at_ts = int(at.timestamp())
    own = ledger.result(conn, key, at_ts)
    if not own.position.units:
        return None
    h = Holding(key, guide.name_of(conn, key) or key, own.position.units, own.listed, own.position.unit_cost)
    h.lost = own.lost_on_held / h.held
    h.even = (h.cost + h.lost) / (1 - CUT) if h.cost else None
    item = guide.prices(conn, key, at)
    if item is None:
        h.why = "no usual price known: look at what others ask"
        return h
    pts, h.now = item.pts, item.now
    h.target = guide.target(item, h.cost, h.lost)
    opp = next((o for o in opps if o.key == key and at_ts < o.list_to), None)      # after that, its usual price
    if opp:                                  # bought for its evening or its event: that price, at that time
        h.target = max(opp.sell, math.ceil(h.even or 0))
        h.list_from, h.list_to = opp.list_from, opp.list_to
    vendor, free = ledger.vendor_price(conn, key), h.held - h.listed
    slot = bool(h.list_from) and h.list_from <= at_ts < h.list_to and h.now >= 0.6 * h.target
    top = max(h.target, int(item.sell * guide.TOP))
    if min(p.minp for p in pts[-3:]) > top:          # it has stood there for hours: the market has really gone up
        top = h.now
    first = conn.execute("SELECT MIN(ts) FROM trades WHERE key = ? AND kind = 'B' AND ts > ?", (key, at_ts - ledger.MAX_AGE * 86400)).fetchone()[0]
    h.slow = bool(not opp and first and at_ts - first > SLOW_DAYS * 86400
                  and 0 < max((p.minp for p in pts if p.ts > at_ts - SLOW_DAYS * 86400), default=0) < NEAR * h.target)
    h.price = max(h.target, h.now - 1) if slot else min(h.now - 1, top)
    h.hours = guide.list_hours(vendor, max(h.price, h.target), h.cost, h.lost, 8 if slot or at.hour >= LEAVING_HOUR else 2)
    dear, h.hours = not h.hours, h.hours or 2
    fee = ledger.deposit(vendor, h.hours)
    flow, ask = guide.item_flow(conn, key, pts, at_ts), _asked(conn, key, at_ts) if own.listed else 0
    share = guide.list_units(flow, h.hours, fee, h.price * (1 - CUT) - (h.cost or 0) - h.lost) if vendor is not None else max(1, guide.own_units(flow, h.hours))
    if ask < DEAD * h.now:                           # what is up already is part of it; listings far over the market do not count
        share -= h.listed
    h.units = max(0, min(free, share))
    h.deposit = h.units * fee
    before = pts[-2].minp if len(pts) > 1 and pts[-1].ts - pts[-2].ts < 3 * 3600 else 0     # one hour alone can be a freak
    if free <= 0:
        h.action, h.why = "UP", _up(conn, key, at_ts, h.now)
    elif dear and h.now >= NEAR * h.target:
        h.why = "the deposit is too dear for this price"
    elif at.hour not in PLAYER_HOURS or at_ts - pts[-1].ts > STALE_AFTER + 1800:
        h.why = "no fresh price"
    elif not slot and h.now >= NEAR * h.target > before:
        h.why = "the price is up in the last hour only: look at it in the game"
    elif slot or h.now >= NEAR * h.target and h.now > (h.even or 0):
        h.action = "LIST"
        if not slot:
            h.price = min(h.price, before - 1)
        if ask == h.now and h.price == ask - 1:      # the cheapest is your own: more at the same price, not one copper less
            h.price = ask
        h.why = "in time for its event" if slot else "the price is up"
        if not h.units:
            h.action, h.why = "UP", "enough listed for now" + (f", at {coin(ask)}" if ask else "")
    elif h.list_from and at_ts < h.list_from:
        h.why = f"list it from {_local(h.list_from):%a %b} {_local(h.list_from).day} {_local(h.list_from):%H:%M}"
    else:
        h.why = f"wait until the cheapest is {coin(h.target)}"
        if h.slow:
            h.why += f"; low for days, now worth {coin(free * h.now * (1 - CUT))}: sell only if you need the gold"
    return h


def _asked(conn: sqlite3.Connection, key: str, at_ts: int) -> int:
    """The price of the player's last post of an item, 0 when not known."""
    row = conn.execute("SELECT amount FROM trades WHERE key = ? AND kind = 'P' AND ts <= ? ORDER BY ts DESC LIMIT 1", (key, at_ts)).fetchone()
    return row[0] or 0 if row else 0


def _up(conn: sqlite3.Connection, key: str, at_ts: int, now: int) -> str:
    """What to say of goods that are all listed: the price asked last, and the cheapest one now."""
    ask = _asked(conn, key, at_ts)
    if not ask:
        return "all listed"
    return f"all listed, at {coin(ask)}; the cheapest is {coin(now)}" + (", so it will hardly sell" if ask >= DEAD * now else "")


def worth(h: Holding) -> bool:
    """Whether listing it is worth a card or an alert: 5 g of goods, and 2 g of profit where the cost is known."""
    return h.units * h.price >= MIN_GAIN and (not h.cost or h.units * (h.price * (1 - CUT) - h.cost - h.lost) >= LIST_GAIN)


def build(conn: sqlite3.Connection, at: datetime | None = None, remember: bool = False) -> Board:
    at = (at or datetime.now(timezone.utc)).astimezone(PLAN_TZ)
    at_ts = int(at.timestamp())
    board = Board(at)
    held = ledger.held_keys(conn, at_ts)
    board.guide = guide.build(conn, at, remember=remember, also=held)
    newest = max((i.pts[-1].ts for i in board.guide if i.pts), default=None)
    board.through = _local(newest) if newest else None
    read = hotfixes.checked(conn)
    board.notes_old = read is None or (at - read).total_seconds() > 86400
    for item in board.guide:
        if item.only_held or item.hotfix:
            continue
        if spot := layer(item, at_ts):
            board.layers.append(spot)
        if EVENINGS and (opp := evening(item, ledger.vendor_price(conn, item.key), at)):
            board.opps.append(opp)
    for ev in EVENTS:
        for name in ev.items:
            if opp := event(conn, ev, name, at):
                board.opps.append(opp)
    # for stock, an evening counts from its buying hours to the end of its listing hours, not the day after
    board.stock = [h for k in held if (h := hold(conn, k, at, _bought_for(conn, k, board.opps, at)))]
    for o in board.opps:                     # the addon gets the full amount: it knows of newer purchases
        o.have = next((h.held for h in board.stock if h.key == o.key), 0)
    board.opps.sort(key=lambda o: (not o.good(at_ts), -o.brings))
    board.stock.sort(key=lambda h: -(h.held * (h.cost or h.now or 0)))
    return board


def _bought_for(conn: sqlite3.Connection, key: str, opps: list[Opp], at: datetime) -> list[Opp]:
    """The opportunity a purchase belongs to: bought in its buying time, at or a little over its limit."""
    name = guide.name_of(conn, key)
    later = [o for ev in EVENTS if name in ev.items and (o := event(conn, ev, name, at, held=True))]
    day = later or [o for o in opps if o.key == key]
    if EVENINGS and at.hour >= BUY_HOURS.stop and not any(o.kind == "event" for o in day):     # the evening of today, not tomorrow's
        noon = at.replace(hour=BUY_HOURS.stop - 1, minute=30, second=0, microsecond=0)
        day, item = [], guide.prices(conn, key, noon)
        if item:
            item.flow = guide.flow(item.pts, int(noon.timestamp()))
            day = [o] if (o := evening(item, ledger.vendor_price(conn, key), noon)) else []
    bought = conn.execute("SELECT ts, amount / qty FROM trades WHERE key = ? AND kind = 'B' ORDER BY ts DESC LIMIT 1", (key,)).fetchone()
    return [o for o in day if bought and o.buy_from <= bought[0] < o.list_to and (bought[1] or 0) <= o.limit * 1.05]


# What others read ---------------------------------------------------------------------------------------

def render(board: Board) -> str:
    at_ts = int(board.at.timestamp())
    out = [f"Auction house, {board.at:%a %Y-%m-%d %H:%M} Pacific" + (f", prices of {board.through:%a %H:%M}" if board.through else "")]
    if board.stale:
        out.append("The prices are too old to buy or sell on: run fetch.")
    buys = board.buys()
    out += ["", "BUY NOW (each is a test)" if buys else "Nothing to buy right now."]
    for o in buys:
        out.append(f"  {o.want} {o.name}  at {coin(o.limit)} or less, now {coin(o.now)}  ({coin(o.want * o.limit)} in all)")
        out.append(f"       list {_when(o.list_from, at_ts)} at {coin(o.sell)} for {o.hours} h, up to {coin(o.brings)} to gain; {o.why}")
    later = [o for o in board.opps if o not in buys and o.brings >= MIN_GAIN]
    if later:
        out += ["", "WATCH"]
        for o in later:
            out.append(f"  {o.want} {o.name}  at {coin(o.limit)} or less, now {coin(o.now)}; buy {_when(o.buy_from, at_ts)}, "
                       f"sell {_when(o.list_from, at_ts)} at {coin(o.sell)}, up to {coin(o.brings)}; {o.why}")
    if board.stock:
        known = [h for h in board.stock if h.cost and h.now]
        out += ["", "YOUR STOCK"]
        if known:
            tied = sum(h.held * h.cost for h in known)
            out[-1] += f": {coin(tied)} tied up, {coin(sum(h.held * (h.now * (1 - CUT) - h.cost) for h in known))} if all sold at the cheapest price now"
        for h in board.stock:
            paid = f", paid {coin(h.cost)}" if h.cost else ""
            out.append(f"  {h.held} {h.name}{f' ({h.listed} listed)' if h.listed else ''}{paid}, now {coin(h.now)}: "
                       + (f"LIST {h.units} at {coin(h.price)} for {h.hours} h, deposit {coin(h.deposit)}" if h.action == "LIST" else h.why))
    out += ["", "Stacks dumped far under the market show up only in the game, after a scan."]
    if board.notes_old:
        out.append("The hotfix notes have not been read for over a day: look at them before buying (ahs.py hotfixes).")
    out.append(umbral.CREDIT)
    return "\n".join(out)


def _when(ts: int, now: int) -> str:
    t, n = _local(ts), _local(now)
    if ts <= now:
        return "now"
    return f"{t:%H:%M}" if t.date() == n.date() else f"{t:%a} {t:%H:%M}" if ts - now < 6 * 86400 else f"from {t:%b} {t.day}"


def alerts(board: Board) -> list[tuple[str, str]]:
    """(id, text) of what is worth a phone notice now."""
    at_ts = int(board.at.timestamp())
    out = [(f"buy|{o.key}", f"BUY {o.want} {o.name} at {coin(o.limit)} or less (now {coin(o.now)}), list {_when(o.list_from, at_ts)} "
            f"at {coin(o.sell)} {o.hours}h, up to +{coin(o.brings)}") for o in board.buys()]
    if not board.stale:
        out += [(f"list|{h.key}", f"LIST {h.units} {h.name} at {coin(h.price)} {h.hours}h") for h in board.stock
                if h.action == "LIST" and worth(h)]
    return out


def hotfix_alert(conn: sqlite3.Connection, board: Board) -> list[tuple[str, str]]:
    """New hotfix notes that name something you hold or could buy, or can move the market, as one entry a day."""
    notes = [n for n in hotfixes.touching(conn, board.names, board.at.date(), days=2)
             if n["first_seen"] > board.at.timestamp() - 20 * 3600]      # so each is told on one day only
    if not notes:
        return []
    notes.sort(key=lambda n: not n["named"])
    more = f" (and {len(notes) - 1} more: ahs.py hotfixes)" if len(notes) > 1 else ""
    return [(f"hotfix|{notes[0]['day']}|{len(notes)}", f"HOTFIX {notes[0]['day'][5:]}: {notes[0]['line'][:180]}{more}")]


def _short(text: str) -> str:
    return text if len(text) <= ALERT_CHARS - 15 else text[:ALERT_CHARS - 16].rstrip() + "…"


def new_alerts(conn: sqlite3.Connection, board: Board, pcs: list[tuple[str, str, bool]] = ()) -> str:
    """The alerts not given yet this playing day, as one message ("" when there are none), and remember
    them, so an hourly check speaks up once per item and day. `pcs`: see sync.outdated()."""
    day = f"{board.at - timedelta(hours=DAY_START_HOUR):%Y-%m-%d}"
    told = [(i, text, day) for i, text in alerts(board)]                               # first: a long message is cut at its end
    if board.at.hour in NOTICE_HOURS:
        told += [(i, text, day) for i, text in hotfix_alert(conn, board)] + [(i, text, day if daily else "once") for i, text, daily in pcs]
    fresh = [(i, _short(text), mark) for i, text, mark in told
             if not conn.execute("SELECT 1 FROM meta WHERE key = ? AND value = ?", (f"plan_alert|{i}", mark)).fetchone()]
    head = f"AH {board.at:%a %H:%M}"
    while len("\n".join([head] + [text for _, text, _ in fresh])) > ALERT_CHARS:      # the rest comes an hour later
        fresh.pop()
    with conn:
        conn.executemany("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                         [(f"plan_alert|{i}", mark) for i, _, mark in fresh])
    return "\n".join([head] + [text for _, text, _ in fresh]) if fresh else ""


def _plain(text: str) -> str:
    """Text that is safe between the quotes of a Lua string."""
    return "".join(c for c in text if c.isascii() and c.isprintable() and c not in '"\\')


def game_file(board: Board, known=(), scans=()) -> bytes:
    """PlanData.lua for the addon: usual prices, what to look for in its scan, and what you hold. `known` are
    the (time, item) of the purchases counted here: the addon adds the others itself. `scans` are
    the times of the scans safely imported: the addon need not keep them."""
    rows = {"guide": [], "layers": [], "buys": [], "own": []}
    for i in board.guide:
        if i.key.isdigit():      # a dip above the selling price is no price to buy at
            rows["guide"].append(f"[{i.key}] = {{ {i.buy if i.buy < i.sell else 0}, {i.sell}, {i.high}, {i.sure}, {i.flow:.1f}, "
                                 f"{i.high_at}, 0, 0, 0, 0, {i.day}, {i.start}"
                                 + (f", {i.won:.2f}, " + ", ".join(map(str, i.peaks)) if i.peaks else ", nil" * 6 if i.day else "")
                                 + (f", {i.stock}, {i.low}" if i.day else "")
                                 + (f", week = {{ {', '.join(map(str, i.week))} }}" if any(i.week) else "") + " },")
    for s in [] if board.stale else board.layers:                # from old prices, nothing to buy
        if s.key.isdigit():
            rows["layers"].append(f"[{s.key}] = {{ {s.usual}, {s.units} }},")
    for o in [] if board.stale else board.opps:
        if o.key.isdigit():
            rows["buys"].append(f'[{o.key}] = {{ kind = "{o.kind}", limit = {o.limit}, sell = {o.sell}, units = {o.units}, hours = {o.hours}, '
                                f'from = {o.buy_from}, to = {o.buy_to}, list = {o.list_from}, last = {o.list_to}, why = "{_plain(o.why)}" }},')
    for h in board.stock:
        if h.key.isdigit() and h.target:
            fields = [f"n = {h.held - h.listed}"] + ([f"cost = {h.cost:.0f}"] if h.cost else [])
            fields += [f"lost = {h.lost:.0f}", f"target = {h.target}"]
            if h.list_from:
                fields += [f"from = {h.list_from}", f"to = {h.list_to}"]
            if h.slow:
                fields.append("slow = true")
            rows["own"].append(f"[{h.key}] = {{ {', '.join(fields)} }},")
    lines = ["-- Written by ahs.py; do not edit. Prices in copper per unit.", "AHSnapshotPlanData = {",
             f'days = "{guide.day_letters(board.at)}",',
             f"made = {int(board.at.timestamp())}," + (f" prices = {int(board.through.timestamp())}," if board.through else "")]
    for name, body in rows.items():
        lines += [f"{name} = {{", *body, "},"]
    lines += ["known = {", *(f'["{ts}|{_plain(key)}"] = true,' for ts, key in known), "},",
              "scans = {", *(f"[{ts}] = true," for ts in scans), "},", "}", ""]
    return "\n".join(lines).encode("ascii")
