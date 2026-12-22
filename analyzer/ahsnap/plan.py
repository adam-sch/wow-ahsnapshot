"""A daily trading plan: what to buy and list now, at what prices and in what amounts.

The rules come from a study of the Alliance auction house of the US PvP Forever realms over
the hourly and daily prices that umbral.py downloads (December 2026). Each trade is one of:

- timed:   three items that jump on most evenings between 16:30 and 19:30, and two of them (one more
           besides) that look cheap from Friday evening to Saturday afternoon. Buy in the item's
           buying hours at or under the 3-day median, list at 14:30 for 8 hours at 1.2 times it.
           Each keeps a record of every evening since the test began and is dropped when it fails.
- weekly:  raid consumables, bought from Friday evening to Saturday under their 3-day price and sold
           at the going price from Tuesday evening to Thursday. Not proven (see WEEKLY): it buys
           only when the weekend before would have made a profit.
- swing:   items whose price swings every day or two. Buy at or under the usual night and morning
           price of the last 3 days, list straight away just under the usual daily
           high. Picked on one house and checked on three others, see SWINGS.
- spike:   items that buyers clear every afternoon before raids. Buy whenever the price is at or
           under the usual night and morning price, list before the afternoon so the
           listing is up for the afternoon.
- smelt:   buy ore when a bar sells for enough to cover it after the cut, smelt, list the bars
           in the evening.

The weekly basket, the swings and the spikes are parked: judged on days that had no part in choosing
them, none was better than chance. Smelting is parked too: Dark Iron needs the Black Forge inside a
dungeon, and Heavy Thorium reportedly a Molten Foundry. Parked trades are left out unless asked for (`plan --all`).

Every trade counts the deposit (ledger.deposit). It is lost when a listing runs out, so a price has
to leave its margin after one failed listing, and dear-to-list items go up for 8 hours, not 24.

Nothing is bought while a price is far under its 3-day level or a hotfix of the last week names the
item: a price that has just broken is not a bargain until the reason is known (docs/GAME-FACTS.md).

Purchases are cut to the gold that is left after what you hold, best return first.

Limits are not fixed prices: each one is worked out again from the last days of data, so the
plan follows the market. Amounts are capped by a share of what sells in a day
(TradeSkillMaster's sold-per-day), by a gold budget per trade, by the gold available and by
what you already hold, when the addon has recorded your trades (ledger.py).

Hours are Pacific time (the realms' raid evenings) whatever --tz says. A trading day runs
from 04:00 to 03:59, so 01:00 belongs to the evening before.
"""

from __future__ import annotations

import sqlite3
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import hotfixes, ledger, umbral

PLAN_TZ = ZoneInfo("America/Los_Angeles")
DAY_START_HOUR = 4                 # a trading day runs 04:00-03:59
CUT = 0.05                         # faction auction house cut on a sale
SALES_SHARE = 0.30                 # never plan to sell more than this share of a day's sales
STALE_AFTER = 3 * 3600             # a price older than this is reported as stale
TRADING_HOURS = tuple(range(9, 24))     # the hours the player can buy and post (from 09:30 to midnight)
TRIAL = ("Every trade here is a small test, from one week of prices. Each is scored every evening and dropped when "
         "it fails.")
MIN_ALERT_G = 5                    # don't send an alert for a purchase smaller than this
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass(frozen=True)
class Item:
    key: str
    name: str
    max_units: int                 # per trading day, before the sales cap


@dataclass(frozen=True)
class Trade:
    id: str
    kind: str                      # timed, weekly, swing, spike, smelt
    title: str
    items: tuple[Item, ...]        # smelt: (ore, bar)
    budget_g: float                # gold per trade per day, at a 600 g bankroll
    buy_hours: tuple[int, ...]
    list_hours: tuple[int, ...]
    buy_days: tuple[str, ...] = DAYS
    list_days: tuple[str, ...] = DAYS
    markup: float = 1.25           # list price as a multiple of the buy price
    per_bar: int = 1               # smelt: ore per bar
    bar_cost_g: float = 0.0        # smelt: allowance per bar for the trip
    buy_slots: dict | None = None  # timed: {weekday: hours}, Pacific
    list_slots: dict | None = None
    misses: int = 2                # timed: dropped after this many failed evenings of the last four it lists on
    parked: bool = False           # left out of the plan unless asked for
    note: str = ""
    short: str = ""                # timed: the item's name on the week's calendar


# Swing items: (key, name, buys, share sold within 36 hours, average return in %), over seven large
# houses other than the one the search began on (three US, four EU), one week in December 2026. The cut
# and lost deposits are counted, and unsold units are dumped at the cheapest price. The list was cut
# down after a replay of this plan on all eight houses, so expect less than these figures from it.
SWINGS = (
    ("18335", "Pristine Black Diamond", 7, 100, 34),
    ("277493", "Scroll of Cat Familiar", 14, 57, 20),
    ("21151", "Rumsey Rum Black Label", 13, 69, 25),
    ("248711", "Waylaid Crate: Artisan Fabrics", 17, 82, 15),
    ("2775", "Silver Ore", 11, 82, 16),
    ("7077", "Heart of Fire", 19, 79, 16),
    ("7078", "Essence of Fire", 17, 82, 16),
    ("273050", "Blackmaw Pouch", 25, 88, 21),
    ("12223", "Meaty Bat Wing", 16, 81, 35),
)
# Raid consumables for the weekly trade: (key, name). All elixirs, flasks and potions that trade 70 g or
# more a day and whose 24 hour deposit is at most 2% of the price; none was left out for its results.
# Bought at Saturday's average market value and sold at the average of Tuesday's and Wednesday's (UTC
# days), less the cut and one lost deposit, 45 such items made a median +19% on the PvP Alliance house,
# +18% on three other PvP houses and +14% on four PvE ones over four weekends (11-21 to 12-12; by week
# -2%, +29%, +28%, +9%). Ores, cloth and leather lost money the same way. An equal basket of the 19
# below and Firewater, bought only under the 3-day price and with at most 6 days of stock, and sold on Wednesday and
# Thursday, gained in 31 of 32 house-weeks (this house: +11%, +83%, +50%, +4%). Firewater is left to the
# spike trade, so that one stack never gets two prices.
# That record does not show a weekly rhythm: raids opened about 12-09, so three of the four weekends lie
# in the climb before it, and the fourth in the rebound after the hotfix of 12-11. weekend_test() decides.
WEEKLY = (
    ("13512", "Flask of Supreme Power"), ("13511", "Flask of Distilled Wisdom"),
    ("13510", "Flask of the Titans"), ("250341", "Greater Mageblood Elixir"), ("250337", "Elixir of the Owl"),
    ("9264", "Elixir of Shadow Power"), ("250329", "Elixir of the Phalanx"), ("250937", "Major Spellblasting Potion"),
    ("250351", "Elixir of the Grizzly"), ("21546", "Elixir of Holy Power"), ("250348", "Elixir of the Whale"),
    ("250943", "Major Frenzy Potion"), ("246948", "Distilled Firewater"), ("250333", "Greater Cleric's Elixir"),
    ("250955", "Potion of Beast Slaying"), ("250335", "Elixir of Greater Fortitude"), ("250338", "Elixir of Sages"),
    ("3387", "Limited Invulnerability Potion"), ("9036", "Magic Resistance Potion"),
)
WEEKLY_BUY = {"Fri": range(16, 24), "Sat": range(9, 24)}                        # Pacific
WEEKLY_SELL = {"Tue": range(16, 24), "Wed": range(9, 24), "Thu": range(9, 16)}
WEEKLY_ITEM_SHARE = 0.10           # of the plan's gold, at most, in one consumable
WEEKLY_SHARE = 0.50                # of the plan's gold, at most, in the weekly trade
WEEKLY_PASS = 0.03                 # the last weekend's basket must have made this much after fees
WEEKLY_MIN_ITEMS = 12              # of the basket, with prices for both its buying and selling hours
CRASH = 0.70                       # under this share of its 3-day median, a price has broken: don't buy
MAX_STOCK_DAYS = 6                 # do not buy what has more than this many days of sales on the market
QUICK_SHARE = 0.40                 # of the plan's gold, at most, in the swing and spike trades (on trial)

# Timed trades, all tests on the US PvP Alliance auction house (2026-12-15 to 12-21, strict selling: a
# later cheapest price above ours). Buying 09:30-12:30 and listing at 14:30 sold on the first evening on
# 7 of 7 days (Cat Familiar, whose jump has been shrinking), 6 of 6 (Rumsey Rum) and 4 of 5 (Firewater);
# on the other days the morning price was over the limit. The notes below count every evening.
# The factors 1.0 and 1.2 were chosen on that week, so only evenings from TEST_START count as proof.
# Weekends: over 11-17 to 12-21, trend and hotfix days taken out, Firewater and Dark Rune alone were
# cheap from Friday 16:00 to Saturday 16:00 and dear from Monday evening more than chance allows.
TEST_START = date(2026, 12, 22)
TIMED_MARKUP = 1.20
TIMED_SHARE = 0.50                 # of the plan's gold, at most, in the timed trades
_MORNING, _AFTERNOON = range(9, 13), range(14, 16)
_EVERY = {d: _MORNING for d in DAYS}
WEEKEND_BUY = {"Fri": range(16, 24), "Sat": range(9, 16)}

SWING_LOOK_H = 72                  # hours of prices that set a swing's limit and list price
SWING_MARGIN = 0.15                # least return after the cut, if it sells at the list price
SWING_SHARE = 0.15                 # of a day's sales, and of the units listed (what the market value covers)
LONG_H, SHORT_H = 24, 8            # listing times (Forever offers 2, 8 and 24 hours)
LONG_LISTING_MAX = 0.02            # list for LONG_H if that deposit is at most this share of the price, else SHORT_H
MAX_DEPOSIT = 0.02                 # never buy what costs more than this share of its price to list for SHORT_H
SWING_BUDGET_G = 60                # gold per swing item at a 600 g bankroll

TRADES: tuple[Trade, ...] = (
    Trade("cat", "timed", "Scroll of Cat Familiar: evening jump", (Item("277493", "Scroll of Cat Familiar", 24),), 40,
          (), (), buy_slots=_EVERY, list_slots={d: _AFTERNOON for d in DAYS}, misses=1,
          short="Cat Familiar",
          note="test: jumped on 7 of 7 evenings, by less each day"),
    Trade("rum", "timed", "Rumsey Rum Black Label: evening jump", (Item("21151", "Rumsey Rum Black Label", 60),), 40,
          (), (), buy_slots=_EVERY, list_slots={d: _AFTERNOON for d in DAYS},
          short="Rumsey Rum",
          note="test: jumped on 7 of 7 evenings"),
    Trade("fire", "timed", "Winterfall Firewater: evening jump and weekend dip",
          (Item("12820", "Winterfall Firewater", 15),), 40, (), (),
          buy_slots={d: _MORNING for d in ("Sun", "Mon", "Tue", "Wed", "Thu")} | WEEKEND_BUY,
          list_slots={d: _AFTERNOON for d in DAYS if d != "Sat"},
          short="Firewater",
          note="test: jumped on 6 of 7 evenings; cheap on Friday evening and Saturday in 4 of 4 weekends"),
    Trade("rune", "timed", "Dark Rune: weekend dip", (Item("20520", "Dark Rune", 10),), 40, (), (),
          buy_slots=WEEKEND_BUY, list_slots={d: _AFTERNOON for d in ("Mon", "Tue", "Wed")}, misses=3,
          short="Dark Rune",
          note="test: cheap from Friday evening to Saturday; paid on 2 of 4 weekends by Tuesday, 3 of 3 by Friday"),
    Trade("firewater", "spike", "Winterfall Firewater: afternoon spike",
          (Item("12820", "Winterfall Firewater", 105),), 150, TRADING_HOURS, tuple(range(11, 15)),
          parked=True, note="09:00 to the afternoon peak beat the cut on 23 of 24 days across 4 houses"),
    Trade("dark_rune", "spike", "Dark Rune: afternoon spike",
          (Item("20520", "Dark Rune", 35),), 85, TRADING_HOURS, tuple(range(11, 15)),   # listed late in the morning, 8 h span the rush
          parked=True, note="09:00 to the afternoon peak beat the cut on 20 of 24 days across 4 houses"),
    Trade("dark_iron", "smelt", "Dark Iron Ore -> Dark Iron Bar (8 ore a bar, Black Forge)",
          (Item("11370", "Dark Iron Ore", 248), Item("11371", "Dark Iron Bar", 31)), 110, TRADING_HOURS, (19,),
          per_bar=8, bar_cost_g=0.30, parked=True,
          note="smelting paid in 87% of hours over a week"),
    Trade("heavy_thorium", "smelt", "Heavy Thorium Ore -> Heavy Thorium Bar (1 ore a bar)",
          (Item("248815", "Heavy Thorium Ore", 100), Item("251291", "Heavy Thorium Bar", 100)), 32,
          TRADING_HOURS, (19,), per_bar=1, bar_cost_g=0.03, parked=True,
          note="smelting paid in 93% of hours, by about 0.05 g a bar"),
) + tuple(
    Trade(f"weekly_{key}", "weekly", name, (Item(key, name, 10 ** 6),), 0, (), (), parked=True,
          note="on trial: raid opening and two hotfixes explain most of its past results")
    for key, name in WEEKLY) + tuple(
    Trade(f"swing_{key}", "swing", name, (Item(key, name, 10 ** 6),), SWING_BUDGET_G, TRADING_HOURS, TRADING_HOURS, parked=True,
          note=f"on 7 other houses: {buys} buys, {sold}% sold within 36 h, {gain:+d}% on average after fees")
    for key, name, buys, sold, gain in SWINGS)
ACTIVE = tuple(t for t in TRADES if not t.parked)

# hours whose prices set a spike trade's buy limit: the night and morning lows
SPIKE_LOW_HOURS = (23, 0, 1, 9)
# hours whose cheapest listing shows what a spike listing can fetch (each day's highest)
SPIKE_PEAK_HOURS = (15, 16, 17, 18)
SMELT_SELL_HOURS = (19, 20, 21, 22, 23, 0, 1)
# a spike listing is priced at most this share of the usual daily peak, so it sells on most days
PEAK_SHARE = 1.0


def trading_day(dt: datetime) -> datetime:
    """The trading day (as a date at midnight) that a local time belongs to."""
    d = dt - timedelta(hours=DAY_START_HOUR)
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


def day_name(dt: datetime) -> str:
    return DAYS[trading_day(dt).weekday()]


@dataclass
class Line:
    """One item's advice for the moment the plan is made for."""
    key: str
    name: str
    action: str                    # BUY, WAIT, LIST, HOLD, SKIP
    now_price: int | None = None   # copper: mkt for buying, cheapest listing for selling
    buy_limit: int | None = None   # copper per unit
    list_price: int | None = None  # copper per unit
    units: int = 0                 # most to buy now
    held: int = 0                  # units you hold, from your recorded trades (bars for a bar)
    listed: int = 0                # of those, posted and still running
    hours: int = LONG_H            # how long to list for
    deposit: float = 0.0           # copper per unit for one such listing, lost if it does not sell
    target: int | None = None      # the price to wait for with what you hold, before the market is above it
    put_up: int | None = None      # units to list now, when that is less than all you have not listed
    record: str = ""               # timed: how the trade did on its test evenings
    usual: float | None = None     # median market value of the last 3 days
    blocked: str = ""              # why it is not to be bought, whatever its price
    lost: float = 0.0              # copper per held unit already lost to listings that ran out
    unit_cost: float | None = None # what those cost, copper per unit
    reason: str = ""
    stale_hours: float | None = None


@dataclass
class TradePlan:
    trade: Trade
    lines: list[Line] = field(default_factory=list)
    next_buy: str = ""
    next_list: str = ""


@dataclass
class Plan:
    at: datetime                   # local Pacific time the plan is for
    data_through: datetime | None
    gold: float
    held_g: float = 0.0            # gold in what you hold and its deposits, from your recorded trades
    weekend: "WeekendTest | None" = None
    notes_old: bool = False        # Blizzard's hotfix notes were not read in the last day
    free_g: float = 0.0            # gold left for purchases before any the plan suggests now
    quick_g: float = 0.0           # the part of it the quick trades may use
    timed_g: float = 0.0           # the part of it the timed trades may use
    weekly_g: float = 0.0          # the part of it the weekly trade may use
    trades: list[TradePlan] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)   # keys with too little data


def _local(ts: int) -> datetime:
    return datetime.fromtimestamp(ts, PLAN_TZ)


def _points(conn, key: str, at_ts: int, days: float) -> list[dict]:
    return [p for p in umbral.series(conn, key, house="Alliance", since=int(at_ts - days * 86400))
            if p["ts"] <= at_ts]


def _median(values) -> float | None:
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def _at_hours(points, hours, field_name, days, at_ts) -> float | None:
    since = at_ts - days * 86400
    return _median(p[field_name] for p in points if p["ts"] >= since and _local(p["ts"]).hour in hours)


def _daily_peak(points, hours, days, at_ts) -> float | None:
    """Median over the last `days` trading days of each day's highest cheapest-listing price
    in `hours`: what a listing put up in the morning could sell for during the rush."""
    since = at_ts - days * 86400
    peaks: dict = {}
    for p in points:
        if p["ts"] < since or p["minp"] is None:
            continue
        dt = _local(p["ts"])
        if dt.hour in hours:
            day = trading_day(dt)
            peaks[day] = max(peaks.get(day, 0), p["minp"])
    return _median(peaks.values())


def swing_prices(points: list[dict], at_ts: int) -> tuple[float, float] | None:
    """(buy limit, list price) of a swing item from the last SWING_LOOK_H hours: the median night and
    morning market value, and just under the middle one of the three days' highest cheapest listing."""
    lows, peaks = [], {}
    for p in points:
        age = at_ts - p["ts"]
        if not 0 <= age <= SWING_LOOK_H * 3600 or not p["minp"] or not p["mkt"]:
            continue
        hour = _local(p["ts"]).hour
        if hour in SPIKE_LOW_HOURS:
            lows.append(p["mkt"])
        if hour >= TRADING_HOURS[0]:
            day = min(int(age // 86400), SWING_LOOK_H // 24 - 1)
            peaks[day] = max(peaks.get(day, 0), p["minp"])
    if len(lows) < 6 or len(peaks) < SWING_LOOK_H // 24:
        return None
    return statistics.median(lows), 0.99 * statistics.median_low(peaks.values())


def _sales_cap(conn, key: str, max_units: int, share: float = SALES_SHARE) -> tuple[int, float | None]:
    s = umbral.sales(conn, key)
    sold = s["sold_per_day"] if s else None
    if sold is None:
        return max_units, None
    return max(0, min(max_units, int(sold * share))), sold


def _units(limit_c: float | None, budget_g: float, cap: int) -> int:
    if not limit_c or limit_c <= 0:
        return 0
    return max(0, min(cap, int(budget_g * 10000 // limit_c)))


def _next_at(at: datetime, hours: tuple[int, ...], days: tuple[str, ...]) -> str:
    """The next of `hours`, on an allowed trading day, from `at` (inclusive of this hour)."""
    base = at.replace(minute=0, second=0, microsecond=0)
    for step in range(0, 8 * 24):
        t = base + timedelta(hours=step)
        if t.hour in hours and day_name(t) in days:
            return "now" if step == 0 else t.strftime("%a %H:%M")
    return "-"


def _in_window(at: datetime, hours: tuple[int, ...], days: tuple[str, ...]) -> bool:
    """In one of `hours`, on an allowed trading day."""
    return at.hour in hours and day_name(at) in days


def make_plan(conn: sqlite3.Connection, at: datetime | None = None, gold: float = 600.0,
              trades: tuple[Trade, ...] = ACTIVE) -> Plan:
    at = (at or datetime.now(timezone.utc)).astimezone(PLAN_TZ)
    at_ts = int(at.timestamp())
    plan = Plan(at, None, gold)
    scale = gold / 600.0
    newest = 0
    for t in trades:
        tp = TradePlan(t, next_buy=_next_at(at, t.buy_hours, t.buy_days),
                       next_list=_next_at(at, t.list_hours, t.list_days))
        plan.trades.append(tp)
        budget = t.budget_g * scale
        if t.kind == "smelt":
            ore, bar = t.items
            tp.lines.extend(_smelt(conn, t, ore, bar, at, at_ts, budget, plan))
        elif t.kind == "timed":
            tp.lines.append(_timed(conn, t, t.items[0], at, at_ts, budget, plan))
            tp.next_buy, tp.next_list = _next_slot(at, t.buy_slots), _next_slot(at, t.list_slots)
        elif t.kind == "weekly":
            tp.lines.append(_weekly(conn, t.items[0], at, at_ts, plan))
            tp.next_buy, tp.next_list = _next_slot(at, WEEKLY_BUY), _next_slot(at, WEEKLY_SELL)
        elif t.kind == "swing":
            line = _swing(conn, t, t.items[0], at, at_ts, budget, plan)
            tp.lines.append(line)
        else:
            per_item = budget / len(t.items)
            for item in t.items:
                tp.lines.append(_single(conn, t, item, at, at_ts, per_item, plan))
        for line in tp.lines:
            if line.stale_hours is not None:
                newest = max(newest, at_ts - int(line.stale_hours * 3600))
    plan.data_through = _local(newest) if newest else None
    plan.weekend = weekend_test(conn, at)
    read = hotfixes.checked(conn)
    plan.notes_old = read is None or (at - read).total_seconds() > 86400
    _guard(conn, plan, at_ts)
    # what you hold of anything else: its price to wait for, and its gold is not free either
    shown = {ln.key for tp in plan.trades for ln in tp.lines}
    shown |= {t.items[0].key for t in trades if t.kind == "smelt"}
    for key in ledger.traded_keys(conn, at_ts - ledger.MAX_AGE * 86400):
        if key not in shown and (line := _held(conn, key, at, at_ts)):
            plan.trades.append(TradePlan(Trade(f"own_{key}", "own", line.name, (Item(key, line.name, 0),), 0, (), ()), [line]))
    _share_gold(plan)
    return plan


NO_VENDOR = "its vendor price is not known yet, so neither is the deposit (scan once)"


def break_even(line: Line) -> float | None:
    """Copper per unit at which what you hold makes nothing, with the deposits it has already lost."""
    return (line.unit_cost + line.lost) / (1 - CUT) if line.unit_cost else None


def _own(conn, line: Line, at_ts: int, hours: int, made_from=None) -> None:
    """Fill in what you hold of a line's item, and what listing it costs."""
    own = ledger.result(conn, line.key, at_ts, made_from=made_from)
    line.held, line.listed, line.unit_cost = own.position.units, own.listed, own.position.unit_cost
    line.lost = own.lost_on_held / line.held if line.held else 0.0
    line.hours, line.deposit = hours, ledger.deposit(ledger.vendor_price(conn, line.key), hours)


@dataclass
class WeekendTest:
    """What the weekly basket of a past weekend would have made: bought at the average market value of
    its buying hours, sold at that of its selling hours, after the cut and one lost deposit an item."""
    start: datetime                # its Friday 16:00
    result: float | None           # average return over the items; None before any selling hour
    items: int
    done: bool                     # the selling hours are over

    @property
    def passed(self) -> bool:
        return (self.done and self.result is not None and self.items >= WEEKLY_MIN_ITEMS
                and self.result >= WEEKLY_PASS)


def weekend_test(conn: sqlite3.Connection, at: datetime) -> WeekendTest | None:
    """The test of the last weekend whose buying hours are over. Every weekly item counts, bought or not."""
    base = at.replace(minute=0, second=0, microsecond=0)
    friday = next(d for d in (base - timedelta(days=n) for n in range(1, 9)) if d.weekday() == 4).replace(hour=16)
    if friday + timedelta(hours=32) > at:              # still buying: judge the weekend before
        friday -= timedelta(days=7)
    end = friday + timedelta(days=5, hours=24)         # Thursday 16:00
    returns = []
    for key, _ in WEEKLY:
        buys, sells = [], []
        for p in umbral.series(conn, key, house="Alliance", since=int(friday.timestamp())):
            t = _local(p["ts"])
            if not p["mkt"] or t > at or t > end:
                continue
            if t < friday + timedelta(hours=32) and _in_slot(t, WEEKLY_BUY):
                buys.append(p["mkt"])
            elif t > friday + timedelta(days=2) and _in_slot(t, WEEKLY_SELL):
                sells.append(p["mkt"])
        if buys and sells:
            cost = statistics.mean(buys)
            fee = ledger.deposit(ledger.vendor_price(conn, key), LONG_H)
            returns.append((statistics.mean(sells) * (1 - CUT) - fee - cost) / cost)
    return WeekendTest(friday, statistics.mean(returns) if returns else None, len(returns), at >= end)


def weekend_text(test: WeekendTest | None) -> str:
    if test is None or test.items == 0:
        return "last weekend's basket can't be judged before its selling hours, Tuesday 16:00 to Thursday 16:00"
    made = f"last weekend's basket {'made' if test.done else 'stands at'} {test.result:+.0%} after fees"
    if test.items < WEEKLY_MIN_ITEMS:
        made += f", but only {test.items} of {len(WEEKLY)} items have prices"
    return made + ("" if test.passed else f"; the plan buys again only after one that made {WEEKLY_PASS:.0%} or more")


def _guard(conn: sqlite3.Connection, plan: Plan, at_ts: int) -> None:
    """Turn a purchase into WAIT when its low price needs an explanation first."""
    for tp in plan.trades:
        for ln in tp.lines:
            if not ln.buy_limit:
                continue
            why = None
            if tp.trade.kind == "weekly" and not (plan.weekend and plan.weekend.passed):
                why = "on hold: " + weekend_text(plan.weekend)
            usual = ln.usual = _median(p["mkt"] for p in _points(conn, ln.key, at_ts, 3))
            if usual and ln.now_price and ln.now_price < CRASH * usual:
                why = f"{1 - ln.now_price / usual:.0%} under its 3-day price: find out why before buying"
            note = hotfixes.naming(conn, ln.name, plan.at.date())
            if note:
                why = f"a hotfix of {note[0]} names it: look at what changed before buying"
            if why:
                ln.blocked, ln.units = why, 0
                if ln.action in ("BUY", "WAIT", "HOLD") and not (ln.action == "HOLD" and ln.held):
                    ln.action = "WAIT" if ln.action != "HOLD" else "HOLD"
                    if "h old" not in ln.reason:       # old prices are the first thing to fix
                        ln.reason = why


def _share_gold(plan: Plan) -> None:
    """Fit the purchases to the gold not already tied up in what you hold, best return first."""
    # a bar's holding is its ore, which is counted with the ore when that is a trade of its own
    own = {ln.key: ln for tp in plan.trades if tp.trade.kind != "smelt" for ln in tp.lines}
    ores = {tp.trade.items[1].key: tp.trade.items[0].key for tp in plan.trades if tp.trade.kind == "smelt"}
    lines = [ln for tp in plan.trades for ln in tp.lines]
    # an item can be in two trades (Firewater): what you hold of it counts once. Deposits are out of the
    # purse too: paid for what is listed, about to be for the rest you hold.
    weekly = {ln.key for tp in plan.trades if tp.trade.kind == "weekly" for ln in tp.lines}
    held = {ln.key: ln.held * ((ln.unit_cost or 0) + ln.deposit) / 10000
            for ln in lines if ores.get(ln.key) not in own}
    plan.held_g = sum(held.values())
    left = max(0.0, plan.gold - plan.held_g) * 10000
    timed = {ln.key for tp in plan.trades if tp.trade.kind == "timed" for ln in tp.lines}
    quick = max(0.0, plan.gold * QUICK_SHARE - sum(v for k, v in held.items() if k not in weekly | timed)) * 10000
    evening = min(left, max(0.0, plan.gold * TIMED_SHARE - sum(v for k, v in held.items() if k in timed)) * 10000)
    plan.timed_g = evening / 10000
    slow = min(left, max(0.0, plan.gold * WEEKLY_SHARE - sum(v for k, v in held.items() if k in weekly)) * 10000)
    plan.weekly_g = slow / 10000
    plan.free_g, plan.quick_g = left / 10000, min(left, quick) / 10000
    weekly_lines = {id(ln) for tp in plan.trades if tp.trade.kind == "weekly" for ln in tp.lines}
    timed_lines = {id(ln) for tp in plan.trades if tp.trade.kind == "timed" for ln in tp.lines}
    buys = [ln for ln in lines if ln.action == "BUY" and ln.now_price]
    # the timed trades first, then the weekly basket, each by its return
    buys.sort(key=lambda ln: (id(ln) not in timed_lines, id(ln) not in weekly_lines,
                              -((ln.list_price or ln.buy_limit or 0) * (1 - CUT) - ln.deposit) / ln.now_price))
    seen = set()
    for ln in buys:
        if ln.key in seen:
            ln.action, ln.units, ln.reason = "WAIT", 0, "already in another trade above"
            continue
        seen.add(ln.key)
        each = ln.now_price + ln.deposit                                     # buying it and listing it
        is_weekly = id(ln) in weekly_lines
        is_timed = id(ln) in timed_lines
        units = min(ln.units, int(min(left, evening if is_timed else slow if is_weekly else quick) // each))
        if units <= 0:
            ln.action, ln.units = "WAIT", 0
            ln.reason = ("under its limit, but your gold is tied up" if is_weekly or is_timed else
                         "under its limit, but the gold set aside for quick trades is in use")
            continue
        ln.units = units
        left -= units * each
        slow -= units * each if is_weekly else 0
        evening -= units * each if is_timed else 0
        quick -= 0 if is_weekly or is_timed else units * each


def _latest(points) -> dict | None:
    return points[-1] if points else None


def _stale(p, at_ts) -> float | None:
    return None if p is None else round((at_ts - p["ts"]) / 3600, 3)


def _single(conn, t: Trade, item: Item, at: datetime, at_ts: int, budget: float, plan: Plan) -> Line:
    pts = _points(conn, item.key, at_ts, 15)
    cur = _latest(pts)
    line = Line(item.key, item.name, "WAIT", stale_hours=_stale(cur, at_ts))
    if cur is None or len(pts) < 24:
        plan.missing.append(item.key)
        line.action, line.reason = "SKIP", "not enough hourly prices yet (run fetch --history)"
        return line
    cap, sold = _sales_cap(conn, item.key, item.max_units)
    _own(conn, line, at_ts, LONG_H)
    if line.deposit > LONG_LISTING_MAX * (_latest(pts)["minp"] or 0):
        _own(conn, line, at_ts, SHORT_H)
    if ledger.vendor_price(conn, item.key) is None:
        line.action, line.reason = "SKIP", NO_VENDOR
        return line
    limit = _at_hours(pts, SPIKE_LOW_HOURS, "mkt", 3, at_ts)
    peak = _daily_peak(pts, SPIKE_PEAK_HOURS, 3, at_ts)
    if limit is None or peak is None:
        line.action, line.reason = "SKIP", "no prices at the low or peak hours in the last 3 days"
        return line
    list_price = min(limit * t.markup, peak * PEAK_SHARE)
    # a return of 5% must be left after the cut and one listing that failed
    no_margin = list_price * (1 - CUT) - line.deposit < limit * 1.05
    line.buy_limit, line.list_price = int(limit), int(list_price)
    line.units = 0 if no_margin else max(0, _units(limit, budget, cap) - line.held)
    price = cur["mkt"] or cur["minp"]
    line.now_price = price
    cap_note = f"cap {cap}/day ({SALES_SHARE:.0%} of {sold:.0f} sold a day)" if sold else f"cap {cap}/day"
    buy_now = _in_window(at, t.buy_hours, t.buy_days)
    list_now = _in_window(at, t.list_hours, t.list_days)
    list_note = f"list what you hold at {_g(list_price)} or more, {line.hours} h"
    if no_margin:
        why = "the afternoon peak is too close to the low: no margin today"
        line.action, line.reason = ("LIST", f"{list_note}; don't buy: {why}") if list_now and line.held else ("SKIP", why)
        return line
    if buy_now and _too_old(line):
        line.action, line.reason = "WAIT", f"prices are {line.stale_hours:.0f} h old: run fetch, then check again"
        return line
    if buy_now and price is not None and price <= limit and line.units > 0:
        line.action, line.reason = "BUY", cap_note + ("; also " + list_note if list_now else "")
    elif list_now and line.held > line.listed:
        line.action, line.reason = "LIST", list_note + (f"; don't buy: {_no_buy(line)}" if buy_now else "")
    elif buy_now:
        line.action, line.reason = "WAIT", _no_buy(line)
    else:
        line.action, line.reason = "HOLD", cap_note
    return line


def _clock(hour: int) -> str:
    """The time an hour of a slot begins for the player, who is there from 09:30; timed sales go up at 14:30."""
    return f"{hour:02}:{'30' if hour in (9, 14) else '00'}"


def _opens(start: int) -> int:
    """The unix time a slot begins for the player: half past nine and half past two, see _clock()."""
    return start + (1800 if _local(start).hour in (9, 14) else 0)


def _in_slot(at: datetime, slots: dict) -> bool:
    return at.hour in slots.get(DAYS[at.weekday()], ())


def _next_slot(at: datetime, slots: dict) -> str:
    base = at.replace(minute=0, second=0, microsecond=0)
    for step in range(8 * 24):
        t = base + timedelta(hours=step)
        if _in_slot(t, slots):
            return "now" if step == 0 else f"{t:%a} {_clock(t.hour)}"
    return "-"


@dataclass
class Evening:
    """What a timed trade's listing would have done on one day, whether you made it or not."""
    day: date
    asked: float                   # copper
    sold: bool


def record(conn: sqlite3.Connection, t: Trade, at: datetime, since: date = TEST_START) -> list[Evening]:
    """The evenings since `since` on which the trade lists, finished ones only (after 22:30). Listed at 14:30
    at 1.2 times the 3-day median of then; sold when a cheapest price of the next 8 hours was above that, so a listing at that price
    was the cheapest one for a time. It says nothing about what you paid, nor how many would have sold."""
    pts = [p for p in umbral.series(conn, t.items[0].key, house="Alliance",
                                    since=int(datetime(since.year, since.month, since.day, tzinfo=PLAN_TZ).timestamp()) - 3 * 86400)
           if p["mkt"] and p["minp"]]

    def median_at(ts):
        return _median(p["mkt"] for p in pts if ts - 72 * 3600 <= p["ts"] <= ts)
    out, day = [], since
    while day <= at.date():
        here = [(p, _local(p["ts"])) for p in pts if _local(p["ts"]).date() == day]
        listed = datetime(day.year, day.month, day.day, 14, tzinfo=PLAN_TZ)
        usual = median_at(listed.timestamp())
        evening = [p["minp"] for p, d in here if 14 < d.hour <= 22]
        whole = len(evening) >= 6 or (usual and evening and max(evening) > usual * TIMED_MARKUP)      # else a gap in the feed
        if at >= listed + timedelta(hours=9) and usual and whole and DAYS[day.weekday()] in t.list_slots:
            out.append(Evening(day, usual * TIMED_MARKUP, max(evening) > usual * TIMED_MARKUP))
        day += timedelta(days=1)
    return out


def record_text(evenings: list[Evening]) -> str:
    if not evenings:
        return f"test starts {TEST_START:%b} {TEST_START.day}"
    return f"reached its price on {sum(e.sold for e in evenings)} of {len(evenings)} test evenings"


def _timed(conn, t: Trade, item: Item, at: datetime, at_ts: int, budget: float, plan: Plan) -> Line:
    pts = _points(conn, item.key, at_ts, 3)
    cur = _latest(pts)
    line = Line(item.key, item.name, "HOLD", stale_hours=_stale(cur, at_ts))
    if cur is None or len(pts) < 24:
        plan.missing.append(item.key)
        line.action, line.reason = "SKIP", "not enough hourly prices yet (run fetch --history)"
        return line
    if ledger.vendor_price(conn, item.key) is None:
        line.action, line.reason = "SKIP", NO_VENDOR
        return line
    _own(conn, line, at_ts, SHORT_H)
    usual = _median(p["mkt"] for p in pts)
    if not usual:
        plan.missing.append(item.key)
        line.action, line.reason = "SKIP", "no market value in the last 3 days"
        return line
    evenings = record(conn, t, at)
    line.record = record_text(evenings)
    line.now_price, line.buy_limit = cur["mkt"] or cur["minp"], int(usual)
    line.target = line.list_price = int(max(usual * TIMED_MARKUP, (break_even(line) or 0) * 1.02))
    line.units = max(0, _units(usual, budget, item.max_units) - line.held)
    lost = sum(not e.sold for e in evenings[-4:])
    if lost >= t.misses:
        line.blocked, line.units = f"dropped: {line.record}", 0
    unlisted = line.held - line.listed
    buying, listing = _in_slot(at, t.buy_slots), _in_slot(at, t.list_slots)
    # the price is already there: don't wait for the afternoon with what you hold
    early = at.hour in TRADING_HOURS and unlisted > 0 and (cur["minp"] or 0) > line.list_price
    if (buying or listing or early) and _too_old(line):
        line.action, line.reason = "WAIT", f"prices are {line.stale_hours:.0f} h old: run fetch, then check again"
    elif early:
        line.list_price = cur["minp"] - 1
        line.action, line.reason = "LIST", f"{unlisted} at {_g(line.list_price)} for {line.hours} h: the price is already up"
    elif listing and unlisted > 0:
        line.action, line.reason = "LIST", f"{unlisted} at {_g(line.list_price)} for {line.hours} h"
    elif line.blocked:
        line.action, line.reason = "WAIT", line.blocked
    elif buying and line.now_price <= usual and line.units > 0:
        line.action = "BUY"
        line.reason = f"list them {_next_slot(at, t.list_slots)} for {line.hours} h"
    elif buying:
        line.action, line.reason = "WAIT", _no_buy(line)
    elif line.held:
        line.reason = "all listed" if unlisted <= 0 else f"list {unlisted} on {_next_slot(at, t.list_slots)}"
    else:
        line.reason = f"buy from {_next_slot(at, t.buy_slots)}"
    return line


def schedule(plan: Plan, days: int = 4) -> list[tuple[int, int, str, str]]:
    """What to be back for: (from, to, "Buy" or "List", names) in unix seconds, for the panel in the game."""
    out: dict[tuple[int, int, str], list[str]] = {}
    for tp in plan.trades:
        if tp.trade.kind != "timed" or not tp.lines:
            continue
        for what, slots in (("Buy", tp.trade.buy_slots), ("List", tp.trade.list_slots)):
            if what == "Buy" and tp.lines[0].blocked:
                continue
            at = plan.at
            while (run := _next_window(at, slots)) and run[0] < plan.at.timestamp() + days * 86400:
                out.setdefault((_opens(run[0]), run[1], what), []).append(tp.trade.short or tp.lines[0].name)
                at = _local(run[1])
    return [(a, b, what, ", ".join(names)) for (a, b, what), names in sorted(out.items())]


def week(plan: Plan) -> list[dict]:
    """The next seven days, today first: which timed trades to buy and which to list, and when."""
    runs = [(tp.trade, tp.lines[0]) for tp in plan.trades if tp.trade.kind == "timed" and tp.lines]
    out = []
    for n in range(7):
        day = plan.at + timedelta(days=n)
        rows: dict[tuple, list[str]] = {}
        for t, ln in runs:
            for what, slots in (("Buy", t.buy_slots), ("List", t.list_slots)):
                hours = slots.get(DAYS[day.weekday()])
                if not hours or (n == 0 and hours[-1] < day.hour) or (what == "Buy" and ln.blocked):
                    continue
                end = "24:00" if hours[-1] == 23 else "12:30" if hours[-1] == 12 else f"{hours[-1] + 1}:00"
                when = _clock(hours[0]) + ("" if what == "List" else "-" + end)
                rows.setdefault((hours[0], what, when), []).append(t.short or ln.name)
        out.append({"day": DAYS[day.weekday()], "date": f"{day:%b} {day.day}",
                    "rows": [{"what": w, "when": when, "names": names} for (_, w, when), names in sorted(rows.items())]})
    return out


def _weekly(conn, item: Item, at: datetime, at_ts: int, plan: Plan) -> Line:
    pts = _points(conn, item.key, at_ts, 3)
    cur = _latest(pts)
    line = Line(item.key, item.name, "HOLD", stale_hours=_stale(cur, at_ts))
    if cur is None or len(pts) < 24:
        plan.missing.append(item.key)
        line.action, line.reason = "SKIP", "not enough hourly prices yet (run fetch --history)"
        return line
    if ledger.vendor_price(conn, item.key) is None:
        line.action, line.reason = "SKIP", NO_VENDOR
        return line
    _own(conn, line, at_ts, LONG_H)
    price = cur["mkt"] or cur["minp"]
    limit = _median(p["mkt"] for p in pts)
    cap, sold = _sales_cap(conn, item.key, item.max_units)
    if price is None or limit is None or not sold:
        line.action, line.reason = "SKIP", "no recent price or no sales figures"
        return line
    line.now_price, line.buy_limit = price, int(limit)
    stock_days = (cur["qty"] or 0) / sold
    cap = min(cap, int(SWING_SHARE * (cur["qty"] or 0)))
    # at least one of the dear flasks, however small the budget
    line.units = max(0, min(cap, max(1, _units(limit, plan.gold * WEEKLY_ITEM_SHARE, cap))) - line.held)
    if _in_slot(at, WEEKLY_SELL) and line.held and _too_old(line):
        line.action, line.reason = "WAIT", f"prices are {line.stale_hours:.0f} h old: run fetch, then check again"
    elif _in_slot(at, WEEKLY_SELL) and line.held:
        even = break_even(line) or 0
        line.list_price = int(max((cur["minp"] or price) - 1, even * 1.02))
        unlisted = line.held - line.listed
        line.action = "LIST" if unlisted else "HOLD"
        line.reason = (f"{unlisted} at {_g(line.list_price)} for {line.hours} h, 1 copper under the cheapest"
                       if unlisted else "all listed")
    elif _in_slot(at, WEEKLY_BUY):
        if _too_old(line):
            line.action, line.reason = "WAIT", f"prices are {line.stale_hours:.0f} h old: run fetch, then check again"
        elif stock_days > MAX_STOCK_DAYS:
            line.action, line.reason, line.units = "WAIT", f"too many on sale: {stock_days:.0f} days of sales", 0
        elif price <= limit and line.units > 0:
            line.action, line.reason = "BUY", "keep it until Tuesday 16:00, then list it at the going price"
        else:
            line.action, line.reason = "WAIT", _no_buy(line)
    elif line.held:
        line.reason = "keep it until Tuesday 16:00"
    else:
        line.reason = f"buy from {_next_slot(at, WEEKLY_BUY)}"
    return line


def _held(conn, key: str, at: datetime, at_ts: int) -> Line | None:
    """Advice on something you hold that no trade of the plan covers: list it once the market is at its usual
    selling price (guide.py), and name the price to wait for until then."""
    from . import guide                      # it needs this module's settings
    line = Line(key, key, "HOLD")
    _own(conn, line, at_ts, SHORT_H)
    if not line.held:
        return None
    name = conn.execute("SELECT name FROM items WHERE key = ?", (key,)).fetchone()
    line.name = (name and name[0]) or key
    g = guide.prices(conn, key, at)
    cur = _latest(_points(conn, key, at_ts, 3))
    if g is None or cur is None:
        line.reason = "no usual price known: look at what others ask"
        return line
    line.stale_hours, line.now_price = _stale(cur, at_ts), cur["minp"]
    vendor, unlisted = ledger.vendor_price(conn, key), line.held - line.listed
    sold = (umbral.sales(conn, key) or {"sold_per_day": None})["sold_per_day"]
    line.target = line.list_price = guide.target(g, line.unit_cost, line.lost)
    hours = guide.list_hours(vendor, max(line.list_price, line.now_price - 1), line.unit_cost, line.lost)
    line.hours, line.deposit = hours or SHORT_H, ledger.deposit(vendor, hours or SHORT_H)
    if sold and unlisted > 0:                # no more than sell while it is up: the rest only costs deposits
        line.put_up = unlisted = min(unlisted, max(0, max(1, int(sold * line.hours / 24)) - line.listed))
    if unlisted <= 0:
        line.reason = "all listed" if line.held <= line.listed else "your listings cover what sells: wait until they are gone"
    elif at.hour in TRADING_HOURS and _too_old(line):
        line.action, line.reason = "WAIT", f"prices are {line.stale_hours:.0f} h old: run fetch, then check again"
    elif at.hour in TRADING_HOURS and line.now_price >= line.list_price and hours:
        line.list_price = min(line.now_price - 1, max(line.target, int(g.sell * guide.TOP)))
        line.action, line.reason = "LIST", f"{unlisted} at {_g(line.list_price)} for {line.hours} h: the price is up"
    else:
        line.reason = f"wait until the cheapest is {_g(line.list_price)}"
    return line


def _swing(conn, t: Trade, item: Item, at: datetime, at_ts: int, budget: float, plan: Plan) -> Line:
    pts = _points(conn, item.key, at_ts, SWING_LOOK_H / 24)
    cur = _latest(pts)
    line = Line(item.key, item.name, "HOLD", stale_hours=_stale(cur, at_ts))
    prices = swing_prices(pts, at_ts)
    if cur is None or prices is None:
        plan.missing.append(item.key)
        line.action, line.reason = "SKIP", "not enough hourly prices yet (run fetch --history)"
        return line
    limit, target = prices
    vendor = ledger.vendor_price(conn, item.key)
    _own(conn, line, at_ts, LONG_H if ledger.deposit(vendor, LONG_H) <= LONG_LISTING_MAX * target else SHORT_H)
    if vendor is None:
        line.action, line.reason = "SKIP", NO_VENDOR
        return line
    if line.deposit > MAX_DEPOSIT * target:
        line.list_price, line.now_price = int(target), cur["mkt"] or cur["minp"]
        line.action, line.reason = "SKIP", f"too dear to list: {line.deposit / target:.0%} of its price every {line.hours} h"
        return line
    # never pay so much that the list price leaves less than the margin after the cut and one failed listing
    limit = min(limit, (target * (1 - CUT) - line.deposit) / (1 + SWING_MARGIN))
    line.buy_limit = max(0, int(limit))
    line.list_price, line.now_price = int(target), cur["mkt"] or cur["minp"]
    cap, sold = _sales_cap(conn, item.key, item.max_units, SWING_SHARE)
    cap = min(cap, int(SWING_SHARE * (cur["qty"] or 0)))
    line.units = max(0, _units(limit, budget, cap) - line.held)
    stock_days = (cur["qty"] or 0) / sold if sold else MAX_STOCK_DAYS + 1     # no sales figures: don't buy
    if stock_days > MAX_STOCK_DAYS:
        line.units = 0
    open_now = _in_window(at, t.buy_hours, t.buy_days)
    unlisted = line.held - line.listed
    if open_now and _too_old(line):
        line.action, line.reason = "WAIT", f"prices are {line.stale_hours:.0f} h old: run fetch, then check again"
    elif open_now and line.now_price <= limit and line.units > 0:
        line.action, line.reason = "BUY", f"then list at {_g(target)} straight away for {line.hours} h"
    elif open_now and unlisted > 0:
        line.action, line.reason = "LIST", f"{unlisted} at {_g(target)} for {line.hours} h"
    elif open_now:
        line.action = "WAIT"
        line.reason = (f"too many on sale: {stock_days:.0f} days of sales" if stock_days > MAX_STOCK_DAYS else
                       _no_buy(line) if line.units or line.held else
                       "too few on sale to buy without raising the price")
    return line


def _smelt(conn, t: Trade, ore: Item, bar: Item, at: datetime, at_ts: int, budget: float, plan: Plan) -> list[Line]:
    ore_pts, bar_pts = _points(conn, ore.key, at_ts, 15), _points(conn, bar.key, at_ts, 15)
    o, b = _latest(ore_pts), _latest(bar_pts)
    ore_line = Line(ore.key, ore.name, "WAIT", stale_hours=_stale(o, at_ts))
    bar_line = Line(bar.key, bar.name, "HOLD", stale_hours=_stale(b, at_ts))
    for line, pts, key in ((ore_line, ore_pts, ore.key), (bar_line, bar_pts, bar.key)):
        if len(pts) < 24:
            plan.missing.append(key)
            line.action, line.reason = "SKIP", "not enough hourly prices yet (run fetch --history)"
    if ore_line.action == "SKIP" or bar_line.action == "SKIP":
        return [ore_line, bar_line]
    bar_ref = _at_hours(bar_pts, SMELT_SELL_HOURS, "minp", 3, at_ts)
    if bar_ref is None:
        bar_line.action, bar_line.reason = "SKIP", "no evening bar prices in the last 3 days"
        return [ore_line, bar_line]
    _own(conn, bar_line, at_ts, SHORT_H, made_from=(ore.key, t.per_bar))
    limit = ((1 - CUT) * bar_ref - bar_line.deposit - t.bar_cost_g * 10000) / t.per_bar
    ore_cap, sold_ore = _sales_cap(conn, ore.key, ore.max_units)
    bar_cap, sold_bar = _sales_cap(conn, bar.key, bar.max_units)
    cap = min(ore_cap, bar_cap * t.per_bar)
    ore_line.buy_limit = int(limit) if limit > 0 else 0
    units = max(0, _units(limit, budget, cap) - bar_line.held * t.per_bar)
    ore_line.units = units - units % t.per_bar       # whole bars
    ore_line.now_price = o["mkt"] or o["minp"]
    bar_line.now_price = b["minp"]
    if limit <= 0:
        ore_line.action = "SKIP"
        ore_line.reason = f"evening bars ({_g(bar_ref)}) don't cover the cut and the cost of smelting"
        bar_line.list_price = int(b["minp"]) if b["minp"] else None
        return [ore_line, bar_line]
    # what the bars must fetch: from what the ore did cost when that is on record, else from its price
    # now, but never from more than the limit, which is the most the plan has you pay (ore gets dearer
    # in the evening, just when the bars are listed)
    cost = bar_line.unit_cost or min(ore_line.now_price or limit, limit) * t.per_bar
    floor = (cost + bar_line.lost) / (1 - CUT)
    bar_line.list_price = int(max((b["minp"] or bar_ref) - 1, floor * 1.02))
    bar_line.reason = (f"you break even at {_g(floor)} a bar "
                       + (f"(your ore cost {_g(cost)} a bar)" if bar_line.unit_cost else
                          f"with ore at {_g(cost / t.per_bar)}; work out your own if you paid more")
                       + f"; at most {bar_cap} bars a day")
    if _in_window(at, t.buy_hours, t.buy_days) and _too_old(ore_line):
        ore_line.reason = f"prices are {ore_line.stale_hours:.0f} h old: run fetch, then check again"
    elif _in_window(at, t.buy_hours, t.buy_days):
        if ore_line.now_price is not None and limit > 0 and ore_line.now_price <= limit and ore_line.units > 0:
            ore_line.action = "BUY"
            ore_line.reason = f"= {ore_line.units // t.per_bar} bars; bars sell near {_g(bar_ref)} in the evening"
        else:
            ore_line.reason = f"{_no_buy(ore_line)} (bars sell near {_g(bar_ref)} in the evening)"
    else:
        ore_line.action = "HOLD"
        ore_line.reason = f"bars sell near {_g(bar_ref)} in the evening"
    if _in_window(at, t.list_hours, t.list_days):
        bar_line.action = "LIST"
    return [ore_line, bar_line]


def _no_buy(line: Line) -> str:
    """Why a line in its buying hours is not a BUY."""
    if line.now_price is not None and line.buy_limit and line.now_price <= line.buy_limit:
        return "you already hold as much as should sell"
    return "above the buy limit"


def _too_old(line: Line) -> bool:
    return line.stale_hours is not None and line.stale_hours * 3600 > STALE_AFTER


def _g(copper) -> str:
    """Gold, with a third decimal under 1 g and a fourth under 10 s, so a rounded limit is never a silver too high."""
    if copper is None:
        return "-"
    return f"{copper / 10000:.{4 if 0 < abs(copper) < 995 else 3 if 0 < abs(copper) < 9995 else 2}f}g"


ROUTINE = (
    "09:30-12:30  read the hotfix notes, then buy what is at or under its limit, up to the number given.",
    "14:30  list it for 8 h at the price shown. The jump is mostly between 16:30 and 19:30.",
    "Friday 16:00 to Saturday 16:00  the weekend test: a few Firewater (list from Sunday) and Dark Rune (from Monday).",
    "Unsold: list it once more the next day at 14:30. Never cancel to undercut: that loses the deposit.",
)


def to_list(line: Line) -> int:
    """Units this line is about listing: what it says to buy, or what you hold and have not listed."""
    if line.action != "BUY" and line.put_up is not None:
        return line.put_up
    return line.units if line.action == "BUY" else max(0, line.held - line.listed)


def fee_text(line: Line) -> str:
    n = to_list(line)
    if not n or line.action not in ("BUY", "LIST"):
        return ""
    total = n * line.deposit
    if total < 100:
        return f"deposit for {line.hours} h: next to nothing (if the game asks for more, don't list)"
    return f"deposit for {n} for {line.hours} h: about {_g(total)}, lost on what does not sell"


def _fee_short(line: Line) -> str:
    total = to_list(line) * line.deposit
    return f" (deposit {_g(total)})" if total >= 5000 else ""


def render(plan: Plan) -> str:
    out = [f"Trading plan for {plan.at:%a %Y-%m-%d %H:%M} Pacific (trading day {day_name(plan.at)}), "
           f"{plan.gold:.0f} g bankroll" + (f", {plan.held_g:.0f} g of it in stock" if plan.held_g >= 1 else "")]
    if plan.data_through:
        age = (plan.at - plan.data_through).total_seconds() / 3600
        out.append(f"Prices up to {plan.data_through:%a %H:%M}" + (f" - {age:.0f} h old, run fetch" if age > 3 else ""))
    acts = [(tp, ln) for tp in plan.trades for ln in tp.lines if ln.action in ("BUY", "LIST") or ln.held]
    rest = [(tp, ln) for tp in plan.trades for ln in tp.lines if not (ln.action in ("BUY", "LIST") or ln.held)]
    weekend = [ln for tp, ln in rest if tp.trade.kind == "weekly"]
    rest = [(tp, ln) for tp, ln in rest if tp.trade.kind != "weekly"]
    out += ["", "NOW" if acts else "Nothing to do now."]
    for tp, ln in acts:
        parts = [f"  {ln.action:<4} {ln.name}"]
        if ln.now_price is not None:
            parts.append(f"now {_g(ln.now_price)}")
        if ln.buy_limit is not None:
            parts.append(f"buy <= {_g(ln.buy_limit)}")
        if ln.list_price is not None:
            parts.append(f"list {_g(ln.list_price)}")
        if ln.units and ln.action == "BUY":
            parts.append(f"up to {ln.units}")
        out.append("  ".join(parts))
        if ln.held:
            out.append(f"       you hold {ln.held}" + (f" ({ln.listed} listed)" if ln.listed else "") + (
                f", bought at {_g(ln.unit_cost)} (break even {_g(break_even(ln))})" if ln.unit_cost else ""))
        if ln.reason:
            out.append(f"       {ln.reason}")
        fee = fee_text(ln)
        if fee:
            out.append(f"       {fee}")
        if tp.trade.note:
            out.append(f"       {tp.trade.note}" + (f"; {ln.record}" if ln.record else ""))
    if rest:
        out += ["", f"{'WATCHING':<34}{'now':>8}{'buy at':>9}{'list at':>9}  up to"]
        for tp, ln in sorted(rest, key=lambda x: (x[1].now_price or 1e12) / (x[1].buy_limit or 1)):
            why = "" if ln.action == "WAIT" and ln.reason == "above the buy limit" else f"  {ln.reason}"
            why += f" ({ln.record})" if ln.record and not ln.blocked else ""
            out.append(f"  {ln.name:<32}{_g(ln.now_price):>8}{_g(ln.buy_limit):>9}{_g(ln.list_price):>9}"
                       f"  {ln.units or '-'}{why}")
    if weekend:
        out += ["", "Weekend trade: " + weekend_text(plan.weekend) + "."]
        out += ["", f"{'WEEKEND BUYS (from ' + _next_slot(plan.at, WEEKLY_BUY) + ')':<34}{'now':>8}{'buy at':>9}  up to"]
        for ln in sorted(weekend, key=lambda ln: (ln.now_price or 1e12) / (ln.buy_limit or 1)):
            why = "" if ln.reason.startswith(("buy from", "above", "on hold")) else f"  {ln.reason}"
            out.append(f"  {ln.name:<32}{_g(ln.now_price):>8}{_g(ln.buy_limit):>9}  {ln.units or '-'}{why}")
    out.append("")
    out.append("Routine (Pacific):")
    out.extend("  " + r for r in ROUTINE)
    out.append("")
    out.append("Buy prices are market values (the cheapest 15% of units); buying a whole stack line can cost more.")
    if plan.notes_old:
        out.append("The hotfix notes have not been read for over a day: look at them before buying (ahs.py hotfixes).")
    out.append(TRIAL)
    out.append(umbral.CREDIT)
    return "\n".join(out)


def render_brief(plan: Plan) -> str:
    """Only what to do now, one line per item, for a phone notice."""
    out = []
    for tp in plan.trades:
        for ln in tp.lines:
            if ln.action == "BUY":
                out.append(f"BUY {ln.name} now {_g(ln.now_price)} (max {_g(ln.buy_limit)}) x{ln.units}"
                           + (f", list {_g(ln.list_price)} {ln.hours}h" if ln.list_price else ""))
            elif ln.action == "LIST":
                out.append(f"LIST {ln.name} at {_g(ln.list_price)} {ln.hours}h{_fee_short(ln)}")
    stale = [ln for tp in plan.trades for ln in tp.lines if ln.action == "WAIT" and "h old" in ln.reason]
    head = f"AH plan {plan.at:%a %H:%M}"
    if stale:
        return f"{head}: prices are {stale[0].stale_hours:.0f} h old, run fetch"
    if not out:
        return f"{head}: nothing under its buy limit, nothing to list"
    return "\n".join([head] + out)


def alerts(plan: Plan) -> list[tuple[str, str]]:
    """(id, text) for each thing worth a phone notice now: a price at or under its buy limit, or
    stock of yours to list in its listing hour."""
    out = []
    for tp in plan.trades:
        for ln in tp.lines:
            if ln.action == "BUY" and ln.units * ln.now_price >= MIN_ALERT_G * 10000 and tp.trade.kind != "weekly":
                out.append((f"buy|{ln.key}", f"BUY {ln.name} now {_g(ln.now_price)} (max {_g(ln.buy_limit)}) x{ln.units}"
                            + (f", list {_g(ln.list_price)} {ln.hours}h" if ln.list_price else "")))
            if ln.held > ln.listed and ln.list_price and (
                    ln.action == "LIST" or _in_window(plan.at, tp.trade.list_hours, tp.trade.list_days)):
                out.append((f"list|{ln.key}", ("SMELT and " if tp.trade.kind == "smelt" else "")
                            + f"LIST your {ln.held - ln.listed if ln.put_up is None else ln.put_up} {ln.name} at {_g(ln.list_price)} {ln.hours}h{_fee_short(ln)}"))
    return out


def weekend_alert(plan: Plan) -> list[tuple[str, str]]:
    """The weekend purchases as one entry, not one per item."""
    lines = [ln for tp in plan.trades if tp.trade.kind == "weekly" for ln in tp.lines if ln.action == "BUY"]
    if not lines:
        return []
    lines.sort(key=lambda ln: -ln.units * ln.now_price)
    total = sum(ln.units * ln.now_price for ln in lines)
    names = ", ".join(f"{ln.units} {ln.name} (max {_g(ln.buy_limit)})" for ln in lines[:6])
    return [("weekend", f"WEEKEND BUYS about {_g(total)}: {names}" + (f" and {len(lines) - 6} more" if len(lines) > 6 else ""))]


def hotfix_alert(conn: sqlite3.Connection, plan: Plan) -> list[tuple[str, str]]:
    """New hotfix notes that name an item of the plan or can move the market, as one entry a day."""
    names = sorted({i.name for t in TRADES for i in t.items})
    notes = [n for n in hotfixes.touching(conn, names, plan.at.date(), days=2) if n["first_seen"] > plan.at.timestamp() - 20 * 3600]      # so each is told on one day only
    if not notes:
        return []
    notes.sort(key=lambda n: not n["named"])
    more = f" (and {len(notes) - 1} more: ahs.py hotfixes)" if len(notes) > 1 else ""
    return [(f"hotfix|{notes[0]['day']}|{len(notes)}", f"HOTFIX {notes[0]['day'][5:]}: {notes[0]['line'][:180]}{more}")]


def new_alerts(conn: sqlite3.Connection, plan: Plan) -> str:
    """The alerts not given yet this trading day, as one message ("" when there are none), and
    remember them, so an hourly check speaks up once per item and day."""
    day = trading_day(plan.at).strftime("%Y-%m-%d")
    fresh = [(i, text) for i, text in hotfix_alert(conn, plan) + weekend_alert(plan) + alerts(plan)
             if not conn.execute("SELECT 1 FROM meta WHERE key = ? AND value = ?", (f"plan_alert|{i}", day)).fetchone()]
    with conn:
        conn.executemany("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                         [(f"plan_alert|{i}", day) for i, _ in fresh])
    return "\n".join([f"AH {plan.at:%a %H:%M}"] + [text for _, text in fresh]) if fresh else ""


def _next_window(at: datetime, slots: dict) -> tuple[int, int] | None:
    """(start, end) of the current or next run of hours in `slots`, as unix seconds. Slots that are only
    a night apart (Friday evening, Saturday from the morning) are one run."""
    base = at.replace(minute=0, second=0, microsecond=0)
    hours = [base + timedelta(hours=h) for h in range(-48, 9 * 24)]
    runs: list[list[datetime]] = []
    for t in (t for t in hours if _in_slot(t, slots)):
        if runs and t - runs[-1][1] <= timedelta(hours=12):
            runs[-1][1] = t
        else:
            runs.append([t, t])
    for start, end in runs:
        if end + timedelta(hours=1) > at:
            return int(start.timestamp()), int((end + timedelta(hours=1)).timestamp())
    return None


def game_file(plan: Plan, seen: int = 0, guide=(), known=()) -> bytes:
    """PlanData.lua for the addon: the buy limits it compares each scan with, the usual prices of guide.build(),
    what you hold and when to be back. `known` are the (time, item) of the purchases it counts; `seen` is the time of the newest trade the plan knows of: the addon takes off what you bought since."""
    window = _next_window(plan.at, WEEKLY_BUY)
    rows = []
    for tp in plan.trades:
        for ln in tp.lines:
            weekly = tp.trade.kind == "weekly"
            timed = tp.trade.kind == "timed"
            pot = "timed" if timed else "weekly" if weekly else "quick"
            purse = plan.timed_g if timed else plan.weekly_g if weekly else plan.quick_g
            each = (ln.buy_limit or 0) + ln.deposit
            units = min(ln.units, int(purse * 10000 // each)) if each else 0
            fields = ([f"limit = {ln.buy_limit}", f"units = {units}", f"usual = {int(ln.usual or 0)}", f'pot = "{pot}"']
                      if ln.buy_limit and units > 0 else [])
            if ln.list_price and not weekly:
                fields += [f"list = {ln.list_price}", f"hours = {ln.hours}"]
            own = _next_window(plan.at, tp.trade.buy_slots) if timed else window if weekly else None
            if own and timed and fields:                 # the first time to list what is bought in that window
                when = _next_window(max(plan.at, _local(own[0])), tp.trade.list_slots)
                fields += [f"when = {_opens(when[0])}"] if when else []
            if own and ln.buy_limit and units > 0:
                fields += [f"from = {_opens(own[0])}", f"to = {own[1]}"]
            if fields and ln.key.isdigit():
                rows.append(f"[{ln.key}] = {{ {', '.join(fields)} }},")
    lines = ["-- Written by ahs.py; do not edit. Buy limits from the plan, in copper per unit.",
             "AHSnapshotPlanData = {", f"made = {int(plan.at.timestamp())},", f"seen = {seen},",
             f"free = {{ all = {int(plan.free_g * 10000)}, weekly = {int(plan.weekly_g * 10000)}, quick = {int(plan.quick_g * 10000)}, "
             f"timed = {int(plan.timed_g * 10000)} }},", "items = {", *rows, "},",
             "guide = {", *_guide_rows(guide), "},", "own = {", *_own_rows(plan), "},",
             "sched = {", *(f'{{ {a}, {b}, "{what}", "{_plain(names)}" }},' for a, b, what, names in schedule(plan)), "},",
             "cheap = {", *_cheap_rows(guide), "},", "known = {", *(f'["{ts}|{_plain(key)}"] = true,' for ts, key in known), "},", "}", ""]
    return "\n".join(lines).encode("ascii")


def _plain(text: str) -> str:
    """Text that is safe between the quotes of a Lua string."""
    return "".join(c for c in text if c.isascii() and c.isprintable() and c not in '"\\')


def _guide_rows(guide) -> list[str]:
    """[item ID] = { buy, sell, weekly, how sure, sold a day, return in % }"""
    # a dip above the selling price is no price to buy at
    return [f"[{g.key}] = {{ {g.buy if g.buy < g.sell else 0}, {g.sell}, {g.week}, {g.sure}, {max(1, round(g.sold)) if g.sold else 0}, {round((g.margin or 0) * 100)} }},"
            for g in guide if g.key.isdigit()]


def _cheap_rows(guide) -> list[str]:
    """[item ID] = { buy, sell, 3-day price, most units }: what the panel may call cheap, as a test. Only with a
    margin that came up on most days and at least medium confidence: with either left out, such buys lost money."""
    return [f"[{g.key}] = {{ {g.buy}, {g.sell}, {int(g.usual)}, {max(1, int(g.sold * SWING_SHARE))} }},"
            for g in guide if g.margin and g.sure >= 2 and g.key.isdigit()]


def _own_rows(plan: Plan) -> list[str]:
    out = []
    for tp in plan.trades:
        for ln in tp.lines:
            if not ln.held or not ln.target or not ln.key.isdigit() or tp.trade.kind == "smelt":
                continue
            fields = [f"n = {ln.held - ln.listed}"] + ([f"cost = {ln.unit_cost:.0f}"] if ln.unit_cost else [])
            fields += [f"lost = {ln.lost:.0f}", f"target = {ln.target}", f"hours = {ln.hours}"]
            slot = _next_window(plan.at, tp.trade.list_slots) if tp.trade.kind == "timed" else None
            if slot:
                fields += [f"from = {_opens(slot[0])}", f"to = {slot[1]}"]
            out.append(f"[{ln.key}] = {{ {', '.join(fields)} }},")
    return out


def keys(trades: tuple[Trade, ...] = TRADES) -> list[str]:
    """Every item the plan reads, for the hourly history backfill."""
    return list(dict.fromkeys(i.key for t in trades for i in t.items))
