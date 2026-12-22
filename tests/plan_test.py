"""Trading plan test: limits worked out from synthetic hourly and daily prices, buy and list
windows, trading days, sales caps, smelting arithmetic and the CLI. No network.

Run: python tests/plan_test.py
"""

from __future__ import annotations

import json
import random
import sqlite3
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analyzer"))
from ahsnap import cli, hotfixes, ledger, plan, plan_html, rhythm, store, sync, umbral  # noqa: E402

TZ = plan.PLAN_TZ
HOUSE = 110
failures = 0


def check(cond: bool, label: str) -> None:
    global failures
    print(f"  [{'ok' if cond else 'FAIL'}] {label}")
    failures += not cond


def build(db: Path, start: datetime, days: int, price_at, sold: dict[str, float],
          daily: dict[str, list[float]] | None = None) -> sqlite3.Connection:
    """Hourly points for every plan item (`price_at(key, local dt) -> (mkt, minp)` in copper),
    one stored scan at the end (so the house is named Alliance), sales and daily values."""
    conn = store.connect(db)
    last = None
    for h in range(days * 24):
        dt = start + timedelta(hours=h)
        ts = int(dt.timestamp())
        for key in plan.keys():
            mkt, minp = price_at(key, dt)
            conn.execute("INSERT INTO ext_hourly VALUES ('umbral','us',?,?,?,?,?,?,?)",
                         (HOUSE, key, ts, minp, mkt, mkt, 100))
        last = ts
    for key in plan.keys():
        conn.execute("INSERT INTO items(key, item_id, vendor) VALUES (?, ?, 0)", (key, key))
    conn.execute("INSERT INTO ext_scans VALUES (?, 'umbral', 'us', ?, 'Alliance', 'pvp', ?, ?, 0)",
                 (umbral.scan_id("us", HOUSE, last - 86400 * 30), HOUSE, last - 86400 * 30, last - 86400 * 30))
    for key, n in sold.items():
        conn.execute("INSERT INTO ext_sales VALUES ('us', ?, '2026-12-20', ?, 0.5, 0)", (key, n))
    for key, values in (daily or {}).items():
        for i, g in enumerate(values):
            v = int(g * 10000)
            day = (start + timedelta(days=i)).strftime("%Y-%m-%d")
            conn.execute("INSERT INTO ext_daily VALUES ('umbral','us',?,?,?,?,?,?,100)", (HOUSE, key, day, v, v, v))
    conn.commit()
    return conn


def spike_world(key: str, dt: datetime) -> tuple[int, int]:
    """Firewater 1.00g all day, 1.60g at 15-18h; Dark Rune flat 2.00g (no spike); ore 0.30g,
    Dark Iron Bar 3.80g in the evening; Heavy Thorium ore 0.30g, bar 0.33g; others 1g."""
    if key == "12820":
        g = 1.6 if dt.hour in (15, 16, 17, 18) else 1.0
    elif key == "20520":
        g = 2.0
    elif key == "11370":
        g = 0.30
    elif key == "11371":
        g = 3.8 if dt.hour >= 19 or dt.hour <= 1 else 3.0
    elif key == "248815":
        g = 0.30
    elif key == "251291":
        g = 0.33
    elif key == "250341":
        g = 0.70 if dt.weekday() >= 5 else 1.0
    else:
        g = 1.0
    c = int(g * 10000)
    return c, c


OLD = tuple(t for t in plan.TRADES if t.kind != "timed")
PARKED = tuple(t for t in plan.TRADES if t.kind in ("spike", "swing", "weekly"))      # they still work when asked for


def line(p: plan.Plan, key: str) -> plan.Line:
    return next(ln for tp in p.trades for ln in tp.lines if ln.key == key)


def old_plan(conn, **how) -> plan.Plan:
    return plan.make_plan(conn, trades=PARKED, **how)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ahs-plan-"))
    start = datetime(2026, 12, 14, 4, 0, tzinfo=TZ)          # a Monday, 04:00
    conn = build(tmp / "a.sqlite", start, 7, spike_world,
                 {"12820": 100, "11370": 900, "11371": 40})

    print("trading days")
    check(plan.day_name(datetime(2026, 12, 21, 1, 0, tzinfo=TZ)) == "Sun", "01:00 Monday belongs to Sunday")
    check(plan.day_name(datetime(2026, 12, 21, 4, 0, tzinfo=TZ)) == "Mon", "04:00 Monday starts Monday")

    print("spike trades")
    at = datetime(2026, 12, 20, 12, 10, tzinfo=TZ)             # Sunday 12:10, inside the buy and list hours
    p = old_plan(conn, at=at)
    fw = line(p, "12820")
    check(fw.buy_limit == 10000, "buy limit is the median night and morning price (1.00g)")
    check(fw.list_price == 12500, "list price is 1.25 x the limit when the daily peak is higher (1.25g < 1.60g)")
    check(fw.action == "BUY" and "also list" in fw.reason, "midday is both a buying and a listing time")
    check(fw.units == 30, "units capped at 30% of the 100 sold a day")
    dr = line(p, "20520")
    check(dr.action == "SKIP" and "no margin" in dr.reason, "no afternoon spike: no trade")
    noon = old_plan(conn, at=datetime(2026, 12, 20, 20, 0, tzinfo=TZ))
    check(line(noon, "12820").action == "BUY" and "list what" not in line(noon, "12820").reason,
          "a price at the limit is a BUY at any trading hour, not only in the listing hours")
    p2 = old_plan(conn, at=datetime(2026, 12, 20, 6, 0, tzinfo=TZ))
    check(line(p2, "12820").action == "HOLD", "outside the trading hours: hold")
    check(p2.trades[0].next_buy == "Sun 09:00" and p2.trades[0].next_list == "Sun 11:00", "next buy and list hours")
    check({t.kind for t in plan.ACTIVE} == {"timed"}, "only the timed tests are bought by default")

    print("swing trades")
    orb = "21151"                              # Rumsey Rum, one of the swing items

    def swing(key, dt):                        # 1.00 g, up to 1.50 g at 20:00 (2.00 g on the last day but one)
        if key == orb and dt.hour == 20:
            return (20000, 20000) if dt.day == 19 else (15000, 15000)
        return spike_world(key, dt)
    sw = build(tmp / "s.sqlite", start, 7, swing, {orb: 100, "7077": 1000, "12820": 1000})
    noon20 = datetime(2026, 12, 20, 12, 10, tzinfo=TZ)

    def vendor(db, key, copper):
        db.execute("INSERT OR REPLACE INTO items(key, item_id, name, vendor) VALUES (?, ?, ?, ?)", (key, key, key, copper))
    sw.execute("UPDATE items SET vendor = NULL")
    check(line(old_plan(sw, at=noon20), "12820").action == "SKIP", "the same goes for spike items")
    o = line(old_plan(sw, at=noon20), orb)
    check(o.action == "SKIP" and "vendor price" in o.reason, "vendor price unknown: no buying, the deposit is unknown")
    for k in (orb, "7077", "12820"):
        vendor(sw, k, 0)
    o = line(old_plan(sw, at=noon20), orb)
    check(o.action == "BUY" and o.buy_limit == 10000 and o.list_price == 14850,
          "buy at the usual low; list 1% under the middle one of three daily highs, not the freak one")
    check(o.units == 15, "at most 15% of a day's sales, and of the 100 units on sale")
    flat = line(old_plan(sw, at=noon20), "7077")
    check(flat.action == "WAIT" and flat.buy_limit == int(9900 * 0.95 / 1.15), "a flat price leaves no margin: limit below it")
    early = line(old_plan(sw, at=datetime(2026, 12, 15, 20, 10, tzinfo=TZ)), orb)
    check(early.action == "SKIP", "fewer than three days of prices: skipped")
    ts = int(noon20.timestamp())
    store.import_trades(sw, [f"1|{ts - 7200}|B|{orb}|15|150000|"])
    o = line(old_plan(sw, at=noon20), orb)
    check(o.action == "LIST" and o.held == 15 and "15 at 1.49g" in o.reason, "what you hold and have not listed: list it")
    store.import_trades(sw, [f"2|{ts - 3600}|P|{orb}|15|14850|3"])
    o = line(old_plan(sw, at=noon20 + timedelta(hours=5)), orb)
    check(o.action == "WAIT" and o.listed == 15 and "already hold" in o.reason, "listed for 24 h: nothing more to do")
    sw.execute("DELETE FROM trades")
    poor = plan.make_plan(sw, at=noon20, gold=30, trades=tuple(
        plan.Trade(k, "swing", k, (plan.Item(k, k, 9),), 6000, plan.TRADING_HOURS, plan.TRADING_HOURS) for k in (orb, "12820")))
    check(line(poor, "12820").units + line(poor, orb).units == 12 and line(poor, "12820").units == 9
          and line(poor, "12820").list_price > line(poor, orb).list_price, "gold runs out: the best return is filled first")

    print("smelting")
    p_all = plan.make_plan(conn, at=at, trades=OLD)     # smelting comes before the swings in it
    ore, bar = line(p_all, "11370"), line(p_all, "11371")
    limit = (0.95 * 38000 - 3000) / 8
    check(ore.buy_limit == int(limit), "ore limit = (0.95 x evening bar price - 0.30g) / 8")
    check(ore.action == "BUY" and ore.units == min(248, 270, 12 * 8),
          "ore bought up to 30% of the bars sold a day, in whole bars of 8 ore")
    check(bar.list_price == 30000 - 1 and "break even at 2.53g" in bar.reason,
          "bars listed at the cheapest listing less 1c when that clears what the ore costs now (8 x 0.30g / 0.95)")
    def dear_evening(key, dt):                 # ore doubles in the evening
        g = 0.60 if key == "11370" and dt.hour >= 19 else None
        return (int(g * 10000),) * 2 if g else spike_world(key, dt)
    ev = build(tmp / "e.sqlite", start, 7, dear_evening, {"11370": 900, "11371": 40})
    bar_ev = line(plan.make_plan(ev, at=datetime(2026, 12, 20, 19, 10, tzinfo=TZ), trades=plan.TRADES), "11371")
    check(bar_ev.action == "LIST" and bar_ev.list_price == 38000 - 1,
          "dear ore in the evening does not raise the price of bars made from ore bought under the limit")
    ht = line(p_all, "248815")
    check(ht.action == "WAIT", "Heavy Thorium ore above its limit (bar 0.33g does not cover 0.30g ore)")

    print("deposits")
    check(round(ledger.deposit(500, 24) * 269) == 80700 and ledger.deposit(500, 8) * 3 == ledger.deposit(500, 24) and ledger.deposit(None, 8) == 0,
          "269 Dark Iron Ore for 24 h cost 8g 7s, as in the game")
    sw.execute("DELETE FROM trades")
    vendor(sw, orb, 200)                       # 24 h: 120 copper, under 2% of 1.49g
    o = line(old_plan(sw, at=noon20), orb)
    check(o.hours == 24 and o.deposit == 120 and "for 24 h: about 0.180g" in plan.fee_text(o), "a cheap deposit: list for 24 h")
    vendor(sw, orb, 900)                       # 24 h: 540 copper; 8 h: 180
    o = line(old_plan(sw, at=noon20), orb)
    check(o.hours == 8 and o.deposit == 180 and o.action == "BUY", "a dear one: 8 h")
    vendor(sw, orb, 1600)                      # 8 h: 320 copper, over 2% of 1.49g
    o = line(old_plan(sw, at=noon20), orb)
    check(o.action == "SKIP" and "too dear to list" in o.reason and o.units == 0, "over 2% for 8 h: not bought at all")
    vendor(sw, "7077", 900)
    f = line(old_plan(sw, at=noon20), "7077")
    check(f.buy_limit == int((9900 * 0.95 - 180) / 1.15), "the buy limit leaves the margin after one lost deposit")
    vendor(sw, orb, 900)
    store.import_trades(sw, [f"1|{ts - 40 * 3600}|B|{orb}|10|100000|", f"2|{ts - 39 * 3600}|P|{orb}|10|14850|2",
                             f"3|{ts - 20 * 3600}|P|{orb}|10|14850|2", f"4|{ts - 9 * 3600}|S|{orb}|4|59400|2970",
                             f"5|{ts - 3600}|P|{orb}|6|14850|2"])
    r = ledger.result(sw, orb, ts)
    check(r.lost_deposits == (10 + 6) * 180 and r.listed == 6 and r.position.units == 6
          and round(r.profit) == 59400 - 2970 - 40000 - 16 * 180,
          "what runs out unsold loses its deposit, what sells does not, and the profit counts it")
    o = line(old_plan(sw, at=noon20), orb)
    check(round(plan.break_even(o)) == round((10000 + 16 * 180 / 6) / 0.95), "break even includes the deposits already lost")
    store.import_trades(sw, [f"6|{ts - 1800}|S|{orb}|6|89100|4455", f"7|{ts - 900}|B|{orb}|3|30000|"])
    o = line(old_plan(sw, at=noon20), orb)
    check(o.held == 3 and round(plan.break_even(o)) == round(10000 / 0.95), "deposits lost on stock long sold don't count again")
    sw.execute("DELETE FROM trades WHERE seq > 5")
    rich = old_plan(sw, at=noon20, gold=1000)
    check(abs(rich.held_g - (6 * 10000 + 6 * 180) / 10000) < 1e-6, "gold in stock includes deposits of running listings")
    ore_t = int(at.timestamp())
    check(not any(ln.key == "248815" for tp in p.trades for ln in tp.lines), "items no longer bought are not shown")
    store.import_trades(conn, [f"1|{ore_t - 3600}|B|248815|20|50000|"])
    ex = line(old_plan(conn, at=at), "248815")
    check(ex.action == "LIST" and ex.buy_limit is None and ex.units == 0, "while you hold some, they are priced to sell, never to buy")
    conn.execute("DELETE FROM trades")
    conn.commit()

    stale = old_plan(conn, at=datetime(2026, 12, 21, 9, 10, tzinfo=TZ))   # newest price is 03:00, 6 h before
    check(line(stale, "12820").action == "WAIT" and "h old" in line(stale, "12820").reason,
          "old prices never give a BUY")

    print("weekly trade")
    fri = datetime(2026, 12, 18, 17, 10, tzinfo=TZ)
    owl = "250337"

    def raid(key, dt):                         # 1.00 g, 0.80 g from Friday 16:00 to Saturday, 1.30 g from Tuesday 16:00
        cheap = (dt.weekday() == 4 and dt.hour >= 16) or dt.weekday() == 5
        dear = dt.weekday() == 2 or (dt.weekday() == 1 and dt.hour >= 16)
        g = 0.8 if cheap else 1.3 if dear else 1.0
        return int(g * 10000), int(g * 10000)
    wk = build(tmp / "w.sqlite", datetime(2026, 12, 7, 4, 0, tzinfo=TZ), 17, raid, {k: 100 for k, _ in plan.WEEKLY})

    def own(when, gold=200.0):
        return plan.make_plan(wk, at=when, gold=gold, trades=tuple(t for t in plan.TRADES if t.kind == "weekly"))
    w = own(fri)
    o = line(w, owl)
    check(o.action == "BUY" and o.buy_limit == 10000 and o.units == 15, "Friday evening under the 3-day price: buy, 10% of the gold at most and 15% of the units on sale")
    check(sum(ln.units * ln.now_price for tp in w.trades for ln in tp.lines if ln.action == "BUY") <= 200 * 10000, "the basket fits the gold")
    check(line(own(datetime(2026, 12, 17, 17, 10, tzinfo=TZ)), owl).action == "HOLD"
          and line(own(datetime(2026, 12, 20, 12, 10, tzinfo=TZ)), owl).action == "HOLD", "Thursday and Sunday: no buying")
    wk.execute("UPDATE ext_sales SET sold_per_day = 10 WHERE key = ?", (owl,))
    check("too many on sale: 10 days" in line(own(fri), owl).reason, "over 6 days of stock: not bought")
    wk.execute("UPDATE ext_sales SET sold_per_day = 100 WHERE key = ?", (owl,))
    msg = plan.new_alerts(wk, own(fri))
    check(msg.count("\n") == 1 and "WEEKEND BUYS about" in msg and plan.new_alerts(wk, own(fri + timedelta(hours=2))) == "",
          "one phone line for the whole basket, once a day")
    ft = int(fri.timestamp())
    store.import_trades(wk, [f"1|{ft}|B|{owl}|15|120000|"])
    check(line(own(datetime(2026, 12, 21, 12, 10, tzinfo=TZ)), owl).action == "HOLD", "Monday: keep it")
    tue = own(datetime(2026, 12, 22, 17, 10, tzinfo=TZ))
    o = line(tue, owl)
    check(o.action == "LIST" and o.list_price == 12999 and "LIST your 15" in plan.new_alerts(wk, tue),
          "Tuesday evening: list 1 copper under the cheapest, with an alert")
    store.import_trades(wk, [f"2|{ft + 60}|B|9264|10|200000|"])
    o = line(own(datetime(2026, 12, 22, 17, 10, tzinfo=TZ)), "9264")
    check(o.list_price == int(20000 / 0.95 * 1.02), "never listed under break even")
    keys_of = lambda kind: {i.key for t in plan.TRADES if t.kind == kind for i in t.items}  # noqa: E731
    check(not keys_of("weekly") & (keys_of("spike") | keys_of("swing")), "no item is in two active trades")
    wk.execute("DELETE FROM ext_sales WHERE key = '250348'")
    wk.execute("UPDATE ext_hourly SET mkt = NULL WHERE key = '250351'")
    gaps = own(fri)
    check(line(gaps, "250348").action == "SKIP" and line(gaps, "250351").action == "SKIP",
          "no sales figures or no recent price: skipped, and the rest of the plan still works")

    print("checks before buying")
    wt = plan.weekend_test(wk, fri)
    check(wt.start == datetime(2026, 12, 11, 16, 0, tzinfo=TZ) and wt.done and wt.passed and wt.items == 18
          and abs(wt.result - ((1.3 * 23 + 1.0 * 7) / 30 * 0.95 - 0.8) / 0.8) < 1e-9,
          "last weekend's basket: its average cost, its average midweek price, less the cut")
    half = plan.weekend_test(wk, datetime(2026, 12, 22, 20, 0, tzinfo=TZ))
    check(half.start.day == 18 and not half.done and not half.passed and half.result > 0, "a running test is shown, but does not count yet")
    check(plan.weekend_test(wk, datetime(2026, 12, 21, 12, 0, tzinfo=TZ)).result is None, "no selling hour yet: no result")
    edges = {(18, 15, 59): 11, (18, 16, 0): 11, (19, 23, 59): 11, (20, 0, 0): 18, (22, 16, 0): 18}
    check(all(plan.weekend_test(wk, datetime(2026, 12, d, h, m, tzinfo=TZ)).start.day == want for (d, h, m), want in edges.items())
          and not plan.weekend_test(wk, datetime(2026, 12, 17, 15, 59, tzinfo=TZ)).done
          and plan.weekend_test(wk, datetime(2026, 12, 17, 16, 0, tzinfo=TZ)).done
          and plan.weekend_test(wk, datetime(2027, 1, 2, 12, 0, tzinfo=TZ)).start.date().isoformat() == "2026-12-25",
          "which weekend is judged, at the edges and over the new year")
    few = plan.WeekendTest(fri, 0.5, 3, True)
    check(not few.passed and "only 3 of 19" in plan.weekend_text(few), "three items are no basket")
    flat_db = build(tmp / "f.sqlite", datetime(2026, 12, 7, 4, 0, tzinfo=TZ), 14, lambda k, d: (10000, 10000),
                    {k: 100 for k, _ in plan.WEEKLY})
    fp = old_plan(flat_db, at=fri, gold=200)
    o = line(fp, owl)
    check(o.action == "WAIT" and o.units == 0 and "on hold" in o.reason and "-5%" in o.reason and "limit = " not in "".join(
        x for x in plan.game_file(fp).decode().splitlines() if owl in x), "the last basket lost: no weekend buying, nor in the game")

    def crash(key, dt):                        # Firewater falls to 0.60 g on Sunday
        return (6000, 6000) if key == "12820" and dt.day == 20 and dt.hour >= 9 else spike_world(key, dt)
    cr = build(tmp / "c.sqlite", start, 7, crash, {"12820": 1000})
    o = line(old_plan(cr, at=datetime(2026, 12, 20, 12, 10, tzinfo=TZ)), "12820")
    check(o.action == "WAIT" and o.units == 0 and "40% under its 3-day price" in o.reason, "a price that has just broken is not bought")
    note = json.dumps({"post_stream": {"posts": [{"cooked": "<p><strong>December 19, 2026</strong></p><p><strong>Items</strong></p><ul><li>"
        "<strong>Alchemy</strong><ul><li>Winterfall Firewater now lasts 5 minutes &amp; needs a vial.</li></ul></li>"
        "<li>Fixed a bug in a dungeon far away.</li></ul><p><strong>December 9, 2026</strong></p><ul><li>Dark Rune drops more often now.</li></ul>"}]}})

    def web(url, headers, timeout):
        return 200, {}, note.encode()
    check(hotfixes.fetch(conn, web, now=1000) == 3 and hotfixes.fetch(conn, web, now=2000) is None
          and hotfixes.fetch(conn, web, now=20000) == 0, "hotfix notes: every dated line once, and not asked for too often")
    o = line(old_plan(conn, at=at), "12820")
    check(o.action == "WAIT" and o.units == 0 and "hotfix of 2026-12-19" in o.reason, "an item a recent note names is not bought")
    check(line(old_plan(conn, at=at), "20520").action != "WAIT" and [n["day"] for n in hotfixes.touching(
        conn, ["Winterfall Firewater", "Dark Rune"], at.date())] == ["2026-12-19", "2026-12-09"], "a note older than a week no longer blocks")
    check(hotfixes._names(["Arthas' Tears", "Dark Rune"]).search("needs 1 Arthas\u2019 Tears") is not None
          and hotfixes._names(["Dark Rune"]).search("two Dark Runes") is not None
          and hotfixes._names(["Dark Rune"]).search("Dark Runecloth") is None, "names match in the plural and with either apostrophe")

    def down(url, headers, timeout):
        raise OSError("down")
    tries = []
    for when in (40000, 40600, 42000):
        try:
            tries.append(hotfixes.fetch(conn, down, now=when))
        except OSError:
            tries.append("error")
    check(tries == ["error", None, "error"], "a forum that is down is asked again after half an hour, not every time")
    check(old_plan(conn, at=at).notes_old and "have not been read" in plan.render(old_plan(conn, at=at)), "old notes are said to be old")
    note = note.replace("a dungeon far away.", "the auction house deposit.")
    hotfixes.fetch(conn, web, now=int(at.timestamp()) - 60)
    msg = plan.new_alerts(conn, old_plan(conn, at=at))
    check("HOTFIX 12-19: Fixed a bug in the auction house deposit." in msg and "Firewater" not in msg, "a new note about the market reaches the phone, old ones don't")
    conn.execute("DELETE FROM hotfixes")
    conn.execute("DELETE FROM meta")
    conn.commit()

    print("timed trades")
    CAT, RUNE = "277493", "20520"
    timed_only = tuple(t for t in plan.TRADES if t.kind == "timed")

    def evening(key, dt):                      # 1.00 g, 1.50 g from 16:00 to 19:59; Cat Familiar misses its jump on the 23rd
        up = 16 <= dt.hour < 20 and not (key == CAT and dt.day == 23)
        return (15000, 15000) if up else (10000, 10000)
    tw = build(tmp / "timed.sqlite", datetime(2026, 12, 18, 4, 0, tzinfo=TZ), 9, evening, {})

    def timed(d, h, m=5, **how):
        return plan.make_plan(tw, at=datetime(2026, 12, d, h, m, tzinfo=TZ), trades=timed_only, **{"gold": 300} | how)
    tue = timed(22, 10)
    o = line(tue, CAT)
    check(o.action == "BUY" and o.buy_limit == 10000 and o.list_price == 12000 and o.hours == 8 and "list them Tue 14:30" in o.reason,
          "morning, at the 3-day median: buy, and list at 14:30 at 1.2 times it")
    check(o.units == 20 and tue.timed_g == 150 and sum(ln.units for tp in tue.trades for ln in tp.lines if ln.action == "BUY") <= 150,
          "20 g an item at 300 g, and no more than half of the gold in all")
    check(line(tue, RUNE).action == "HOLD" and "buy from Fri 16:00" in line(tue, RUNE).reason
          and line(timed(25, 20), RUNE).action == "BUY" and line(timed(25, 10), "12820").action == "HOLD",
          "Dark Rune only from Friday 16:00, Firewater not on Friday morning")
    check(line(timed(22, 17), CAT).action == "HOLD", "during the jump: no buying")
    trade = {t.id: t for t in timed_only}
    ev = plan.record(tw, trade["cat"], datetime(2026, 12, 24, 10, 0, tzinfo=TZ))
    check([(e.day.day, e.sold) for e in ev] == [(22, True), (23, False)] and "on 1 of 2 test evenings" in plan.record_text(ev),
          "every evening since the start is scored, whether you traded or not")
    check(len(plan.record(tw, trade["cat"], datetime(2026, 12, 22, 22, 59, tzinfo=TZ))) == 0
          and len(plan.record(tw, trade["cat"], datetime(2026, 12, 22, 23, 1, tzinfo=TZ))) == 1, "an evening counts once its listing is over")
    check([e.day.day for e in plan.record(tw, trade["rune"], datetime(2026, 12, 26, 12, 0, tzinfo=TZ))] == [22, 23]
          and [e.day.day for e in plan.record(tw, trade["fire"], datetime(2026, 12, 27, 3, 0, tzinfo=TZ))] == [22, 23, 24, 25],
          "only the days a trade lists on count")
    o = line(timed(24, 10), CAT)
    check(o.action == "WAIT" and o.units == 0 and "dropped" in o.reason and line(timed(24, 10), "21151").action == "BUY",
          "a trade that failed too often is dropped, the others go on")
    lua = plan.game_file(timed(24, 10)).decode()
    check(f"[{CAT}] = {{ list = " in lua and 'pot = "timed"' in lua and "timed = " in lua.split("items")[0], "and is not on the buy list in the game")
    f, t = datetime(2026, 12, 25, 16, 0, tzinfo=TZ), datetime(2026, 12, 26, 16, 0, tzinfo=TZ)
    check(f"[{RUNE}] = " in lua and f"from = {int(f.timestamp())}, to = {int(t.timestamp())} " in lua, "weekend buying is one window in the game")
    early_lua = plan.game_file(timed(22, 10)).decode()
    tue_ts, mon_ts = (int(datetime(2026, 12, d, 14, 30, tzinfo=TZ).timestamp()) for d in (22, 28))
    check(f"when = {mon_ts}," in lua and early_lua.count(f"when = {tue_ts},") == 3 and early_lua.count(f"when = {mon_ts},") == 1, "and the game says when to list it")
    n22 = int(datetime(2026, 12, 22, 10, 0, tzinfo=TZ).timestamp())
    store.import_trades(tw, [f"1|{n22}|B|{CAT}|12|240000|"])
    o = line(timed(22, 14), CAT)
    check(o.action == "LIST" and o.held == 12 and o.list_price == int(20000 / 0.95 * 1.02), "14:30: list it, never under break even")
    check("LIST your 12 Item" in plan.new_alerts(tw, timed(22, 14)).replace("Scroll of Cat Familiar", "Item"), "with a phone alert")
    tw.execute("UPDATE trades SET amount = 120000")
    o = line(timed(22, 17), CAT)
    check(o.action == "LIST" and o.list_price == 14999 and "already up" in o.reason, "the price is already over the list price: list now, 1 copper under the cheapest")
    tw.execute("UPDATE trades SET amount = 240000")
    check("list 12 on Wed 14:30" in line(timed(22, 17), CAT).reason and line(timed(22, 11), CAT).units == 8, "what you hold comes off the amount")
    w = plan.week(timed(25, 10))
    check(len(w) == 7 and [(r["what"], r["when"]) for r in w[0]["rows"]] == [("Buy", "09:30-12:30"), ("List", "14:30"), ("Buy", "16:00-24:00")]
          and w[0]["rows"][2]["names"] == ["Firewater", "Dark Rune"] and "Cat Familiar" not in str([r for d in w for r in d["rows"] if r["what"] == "Buy"]),
          "the week, day by day, without buying what was dropped")

    print("best times")
    rw = build(tmp / "rhythm.sqlite", datetime(2026, 12, 11, 4, 0, tzinfo=TZ), 9, lambda k, d: (
        (8000, 8000) if d.hour == 10 else (15000, 14000) if d.hour == 18 else (10000, 10000)) if k == CAT else (10000, 10000), {})
    now = datetime(2026, 12, 20, 2, 0, tzinfo=TZ)
    r = rhythm.item(rw, CAT, now)
    check((r.buy_hour, r.sell_hour, r.next_day) == (10, 18, False) and r.buy_price == 8000 and r.sell_price == 14000
          and abs(r.gain - (14000 * 0.95 - 8000) / 8000) < 1e-9 and r.won == r.days == 9 and r.sure == "promising",
          "cheapest and dearest hour, sold at the cheapest listing, after the cut")
    flat_r = rhythm.item(rw, RUNE, now)
    check(flat_r.sure == "none" and flat_r.gain < 0, "a flat price: nothing to gain")
    check(rhythm.item(rw, CAT, datetime(2026, 12, 13, 12, 0, tzinfo=TZ)) is None, "too few days: no answer")
    noise = random.Random(5)
    nw = build(tmp / "noise.sqlite", datetime(2026, 12, 11, 4, 0, tzinfo=TZ), 9,
               lambda k, d: (int(noise.uniform(8000, 12000)),) * 2, {})
    found = [rhythm.item(nw, k, now) for k in plan.keys()]
    check(sum(x.sure in ("promising", "good") for x in found) <= len(found) * 0.1, "prices without any rhythm seldom look promising")

    pairs = {(1, 9, 18): {date(2026, 12, d): 9.0 if d == 13 else 0.1 for d in range(12, 19)},
             (0, 9, 18): {date(2026, 12, d): 0.2 for d in range(12, 20)}}
    seen = []
    real = rhythm._weighted_median
    rhythm._weighted_median = lambda p: (seen.append([v for v, _ in p]), real(p))[1]
    try:
        rhythm._best(pairs, date(2026, 12, 19), skip=date(2026, 12, 14))
    finally:
        rhythm._weighted_median = real
    check(len(seen[0]) == 4 and 9.0 not in seen[0] and len(seen[1]) == 6, "the scored day is not used to choose its hours, nor a trade that ends on it")
    tw.execute("UPDATE ext_hourly SET mkt = NULL WHERE key = '21151'")
    check(line(timed(22, 10), "21151").action == "SKIP", "no market values at all: skipped, and the plan still works")

    def days_of(values):                       # one market value a day, from Monday 11-16 (UTC days)
        rw.execute("DELETE FROM ext_daily")
        for i, v in enumerate(values):
            rw.execute("INSERT INTO ext_daily VALUES ('umbral','us',?,?,?,?,?,?,100)",
                       (HOUSE, CAT, (datetime(2026, 11, 16) + timedelta(days=i)).strftime("%Y-%m-%d"), v, v, v))
        return rhythm.item(rw, CAT, now)
    weekly = [10000, 11500, 10000, 10000, 10000, 9000, 10000] * 5
    r = days_of(weekly)
    check(r.cheap_day == "Fri-Sat" and r.dear_day == "Mon-Tue" and r.cheap_weeks[0] == r.cheap_weeks[1] >= 3, "cheapest and dearest day, 16:00 to 16:00")
    check(days_of([10000] * 18 + [5000] * 17).cheap_weeks[1] <= 4 and days_of([10000, 5000] * 17).cheap_day is None, "weeks in which the price broke don't count")

    print("gold and missing data")
    half = old_plan(conn, at=at, gold=60)
    check(line(half, "12820").units == 15, "budgets scale with the bankroll (15 g for Firewater at 60 g)")
    empty = store.connect(tmp / "b.sqlite")
    pe = plan.make_plan(empty, at=at, trades=plan.TRADES)
    check(all(ln.action == "SKIP" for tp in pe.trades for ln in tp.lines) and set(pe.missing) == set(plan.keys()),
          "no prices: every line is skipped and listed as missing")
    text = plan.render(p_all)
    check(umbral.CREDIT in text and "Routine" in text,
          "rendered plan carries the credit line and the routine")

    print("brief and export")
    brief = plan.render_brief(p)
    check(brief.startswith("AH plan Sun 12:10") and "BUY Winterfall Firewater now 1.00g (max 1.00g) x30" in brief
          and "HOLD" not in brief and len(brief.splitlines()) <= 10, "brief plan lists only what to act on")
    check("nothing under its buy limit" in plan.render_brief(p2), "brief plan says when there is nothing to do")
    check("run fetch" in plan.render_brief(stale), "brief plan says when prices are too old")
    share = tmp / "share"
    share.mkdir()
    real_load = sync.load_config
    try:
        sync.load_config = lambda: {}
        cli._export_plan(conn, share)
        off = not (share / "exports").exists()
        sync.load_config = lambda: {"plan_export": True}
        cli._export_plan(conn, share)
        page = (share / "exports" / "plan.html").read_text(encoding="utf-8")
        written = (share / "exports" / "plan.txt").read_text(encoding="utf-8")
        cli._export_plan(empty, tmp / "share2")
    finally:
        sync.load_config = real_load
    check(off and umbral.CREDIT in written and "Routine" in written and not (tmp / "share2").exists()
          and not list((share / "exports").glob("*.tmp")),
          "import writes exports/plan.txt only when plan export is on and there are prices")

    print("your trades")
    t0 = int(at.timestamp())
    tr = store.connect(tmp / "t.sqlite")
    tr.execute("INSERT INTO items(key, item_id, name) VALUES ('11371', 11371, 'Dark Iron Bar')")
    recs = [f"1|{t0 - 16 * 86400}|B|11370|80|240000|", f"2|{t0 - 9000}|B|11370|160|480000|",
            f"3|{t0 - 8000}|P|11371|20|33400|1", f"4|{t0 - 7000}|S|n:Dark Iron Bar|5|165000|8250",
            f"5|{t0 - 7000}|S|n:Dark Iron Bar|5|165000|8250", "junk", f"6|{t0}|Q|1|1|1|", f"7|{t0}|B|1|0|1|"]
    check(store.import_trades(tr, recs) == 5 and store.import_trades(tr, recs) == 0,
          "trades import once, bad records are skipped, equal sales stay apart")
    r = ledger.result(tr, "11371", t0, made_from=("11370", 8))
    check(r.sold == 10 and r.posted == 20 and r.received == 2 * (165000 - 8250), "sales by name land on the item")
    check(r.position.units == 10 and round(r.position.unit_cost) == 24000
          and round(r.profit) == 2 * (165000 - 8250) - 10 * 24000,
          "ore counts as bars at 8 to 1, first in first out; purchases over two weeks old are not held")

    def with_trades(*rows):
        conn.execute("DELETE FROM trades")
        store.import_trades(conn, list(rows))
        return rows
    with_trades(f"1|{t0 - 7200}|B|11370|80|224000|", f"2|{t0 - 7200}|B|12820|10|90000|")
    pt = plan.make_plan(conn, at=at, trades=OLD)
    check(line(pt, "12820").units == 20 and line(pt, "12820").held == 10, "units already held come off the amount to buy")
    check(line(pt, "11370").units == 96 - 80 and line(pt, "11371").held == 10
          and "break even at 2.36g" in line(pt, "11371").reason, "bars: what you hold and what your own ore cost")
    check("you hold 10, bought at 0.900g (break even 0.947g)" in plan.render(pt), "the plan shows your holding and its cost")
    with_trades(f"1|{t0 - 7200}|B|12820|30|300000|")
    full = line(old_plan(conn, at=at), "12820")
    check(full.units == 0 and full.action == "LIST" and "already hold" in full.reason, "holding the full amount: no more buying")

    print("alerts")
    with_trades(f"1|{t0 - 7200}|B|12820|10|100000|")
    def alert(when):
        return plan.new_alerts(conn, old_plan(conn, at=when))
    first = alert(at)
    check("list 1.25g 24h" in first, "alerts say how long to list for")
    check("BUY Winterfall Firewater now 1.00g (max 1.00g) x20" in first
          and "LIST your 10 Winterfall Firewater at 1.25g" in first, "first check of the day reports buys and your stock to list")
    check(alert(at) == "" and alert(at + timedelta(hours=5)) == "", "nothing is repeated the same trading day")
    check("Winterfall Firewater" in alert(at - timedelta(days=1)), "another trading day reports again")
    posted = f"2|{t0 - 600}|P|12820|10|12500|1"
    with_trades(f"1|{t0 - 7200}|B|12820|10|100000|", posted)
    check(not any("LIST" in text for _, text in plan.alerts(old_plan(conn, at=at)))
          and "you hold 10 (10 listed)" in plan.render(old_plan(conn, at=at)), "stock already listed is not asked for again")
    with_trades(f"1|{t0 - 86400}|B|12820|10|100000|", posted.replace(str(t0 - 600), str(t0 - 13 * 3600)))
    check(any("LIST your 10" in text for _, text in plan.alerts(old_plan(conn, at=at))), "an expired listing is")
    check(alert(datetime(2026, 12, 20, 6, 0, tzinfo=TZ)) == "", "no alert outside the trading hours")
    conn.execute("DELETE FROM trades")
    conn.commit()

    data = plan_html.page_data(conn, p)
    first = data["items"][0]
    check(data["title"] == "Buy Winterfall Firewater now" and first["action"] == "BUY"
          and first["limit"] == 10000 and first["t"][-1] <= data["at"] and len(first["t"]) == len(first["p"]),
          "page: the title says what to buy, buys come first, prices up to the plan's time")
    check(first["t"][0] <= int(start.timestamp()) and len({datetime.fromtimestamp(t, TZ).weekday() for t in first["t"]}) == 7,
          "page: a full week of hourly prices, every weekday in it")
    check(page.startswith("<!DOCTYPE html>") and "__DATA__" not in page and "umbralmarket.com/forever" in page
          and "://" not in page.split("<script>")[1].replace("http://www.w3.org/2000/svg", "").replace(umbral.CREDIT, ""),
          "page: exported next to plan.txt, credited, and loads nothing from outside")
    store.import_trades(conn, [f"1|{int(at.timestamp()) - 7200}|B|13934|10|15000|",
                               f"2|{int(at.timestamp()) - 3600}|P|13934|4|2000|3"])
    conn.execute("INSERT OR REPLACE INTO items(key, item_id, name) VALUES ('13934', 13934, 'Steak </script>')")
    conn.execute("INSERT INTO ext_hourly VALUES ('umbral','us',?,'13934',?,1800,1900,1900,50)", (HOUSE, int(at.timestamp()) - 1800))
    own_data = plan_html.page_data(conn, old_plan(conn, at=at), {"commands": [{"name": "x", "how": "y", "text": "z"}]})
    h = own_data["holdings"][0]
    check(h["key"] == "13934" and h["units"] == 10 and h["listed"] == 4 and round(h["gain"]) == round((1800 * 0.95 - 1500) * 10)
          and own_data["trades"][0]["kind"] == "P" and own_data["commands"][0]["text"] == "z",
          "page: holdings outside the plan are shown at the cheapest price less the cut")
    check("Steak </script>" not in plan_html.render(conn, old_plan(conn, at=at)), "page: names cannot break out of the script")
    conn.execute("DELETE FROM trades")
    conn.commit()

    print("buy list for the addon")
    lua = plan.game_file(own(datetime(2026, 12, 18, 12, 10, tzinfo=TZ))).decode()
    f, t = datetime(2026, 12, 18, 16, 0, tzinfo=TZ), datetime(2026, 12, 20, 0, 0, tzinfo=TZ)
    check(f"made = {int(datetime(2026, 12, 18, 12, 10, tzinfo=TZ).timestamp())}," in lua
          and f"from = {int(f.timestamp())}, to = {int(t.timestamp())} " in lua, "weekend items carry the next buying window")
    sat = plan.game_file(own(datetime(2026, 12, 19, 10, 0, tzinfo=TZ))).decode()
    check(f"from = {int(datetime(2026, 12, 18, 16, 0, tzinfo=TZ).timestamp())}" in sat, "on Saturday, the window that is open")
    rich = plan.game_file(old_plan(conn, at=at)).decode()
    check("[12820] = { limit = 10000, units = " in rich and 'pot = "quick", list = 12500, hours = 24 }' in rich and "free = { all = " in rich and "list = " not in lua,
          "other items carry what to list at")
    poor_lua = plan.game_file(old_plan(conn, at=at, gold=0.5)).decode()
    check("limit = " not in poor_lua, "no gold left: nothing to buy")

    print("cli")
    out = subprocess.run([sys.executable, str(ROOT / "analyzer" / "ahs.py"), "plan", "--all", "--db", str(tmp / "a.sqlite"),
                          "--at", "2026-12-20 12:10", "--out", str(tmp / "plan.txt")],
                         capture_output=True, text=True)
    check(out.returncode == 0 and "BUY  Winterfall Firewater" in out.stdout
          and (tmp / "plan.txt").read_text(encoding="utf-8").strip() == out.stdout.strip(),
          "ahs.py plan --at prints the plan and writes --out")
    out = subprocess.run([sys.executable, str(ROOT / "analyzer" / "ahs.py"), "plan", "--db", str(tmp / "b.sqlite")],
                         capture_output=True, text=True)
    check(out.returncode != 0 and "fetch --history" in out.stderr, "no Umbral prices: says how to get them")

    now = int(datetime.now().timestamp())      # the command counts holdings as of now
    tr.execute("DELETE FROM trades")
    store.import_trades(tr, [f"1|{now - 900}|B|11370|160|480000|", f"2|{now - 600}|S|n:Dark Iron Bar|10|330000|16500"])
    tr.close()
    out = subprocess.run([sys.executable, str(ROOT / "analyzer" / "ahs.py"), "trades", "--db", str(tmp / "t.sqlite")],
                         capture_output=True, text=True)
    check(out.returncode == 0 and "Dark Iron Bar" in out.stdout and "+7.35g" in out.stdout and "2g 40s" in out.stdout,
          "ahs.py trades shows profit, holdings and their cost")

    print(f"\n{'FAILED: ' + str(failures) if failures else 'all passed'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
