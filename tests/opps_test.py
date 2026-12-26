"""Opportunities test: evening jumps, goods for an event, the data the addon needs to spot dumped stacks, advice on
stock, recorded trades, alerts, the game file and the commands. Synthetic prices, no network.

Run: python tests/opps_test.py
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analyzer"))
sys.path.insert(0, str(ROOT / "tests"))
import guide_test  # noqa: E402
from ahsnap import cli, guide, hotfixes, ledger, market, opps, plan_html, store, sync, umbral  # noqa: E402

TZ = market.PLAN_TZ
failures = 0


def check(cond: bool, label: str) -> None:
    global failures
    print(f"  [{'ok' if cond else 'FAIL'}] {label}")
    failures += not cond


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=TZ)


def jump(t: datetime) -> float:
    """1 g in the morning, 1.50 g from 16:00 to 20:59."""
    return 15000 if 16 <= t.hour < 21 else 10000


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ahs-opps-"))
    guide_test.AT = at(22, 23, 40)
    w = guide_test.World(tmp, hours=216)
    conn = w.conn
    w.add("100", jump, name="Moonberry", qty=20000, n=200)
    w.add("101", lambda t: 10000, name="Flat Bread", qty=20000, n=200)
    w.add("102", lambda t: jump(t) if t.day in (17, 20) else 10000, name="Rare Riser", qty=20000, n=200)
    w.add("103", jump, name="Dear Listing", vendor=20000, qty=20000, n=200)
    w.add("104", jump, name="Thin Thing", qty=40, n=20)
    w.add("105", lambda t: 5000 if t >= at(22, 6) else jump(t), name="Broken", qty=20000, n=200)
    w.add("107", lambda t: 13000 if t >= at(22, 11, 30) else 8500 if t >= at(22, 6) else 10000, name="Freak Hour", qty=20000, n=200)
    w.add("106", lambda t: 1600 if t.hour % 2 else 1700, name="Dense Grinding Stone", vendor=0, qty=90000, n=300,
          days=lambda d: 2400 if date(2026, 12, 7) <= d <= date(2026, 12, 12) else 1700)

    print("evening jumps")
    check(not any(o.kind == "evening" for o in opps.build(conn, at(22, 10, 10)).opps), "trades for the evening are not offered: they lost gold")
    opps.EVENINGS = True                                         # but still work
    board = opps.build(conn, at(22, 10, 10))
    by = {o.key: o for o in board.opps}
    o = by.get("100")
    check(o is not None and o.kind == "evening" and o.limit == 10000 and o.sell == 15000 and o.hours == 8, "buy at the usual price, list at what most evenings reach")
    check(o.units * o.limit <= opps.TRADE_MAX and o.units <= guide.own_units(next(g for g in board.guide if g.key == "100").flow, 8)
          and o.gain == o.units * (15000 * 0.95 - 10000), "no more than one seller gets rid of in 8 hours, nor than 150 g")
    check((o.buy_from, o.buy_to, o.list_from) == tuple(int(at(22, *x).timestamp()) for x in ((9, 30), (13, 59), (14, 30))), "bought until 14:00, listed from 14:30")
    check(o.good(int(at(22, 10).timestamp())) and not o.good(int(at(22, 15).timestamp())) and board.buys() and board.buys()[0].key == "100", "worth buying in those hours only")
    check(not {"101", "102", "103", "104", "105"} & set(by), "flat, seldom, dear to list, hardly traded or broken: not offered")
    late = {o.key: o for o in opps.build(conn, at(22, 15, 10)).opps}
    check(late["100"].buy_from == int(at(23, 9, 30).timestamp()), "after 14:00 it is about tomorrow")
    item = next(g for g in board.guide if g.key == "100")
    short = guide.Guide("100", pts=[p for p in item.pts if p.ts > at(19, 0).timestamp()], flow=item.flow)
    check(opps.evening(short, 0, at(22, 10, 10)) is None, "fewer than four days of hours: no")
    check(opps.evening(item, None, at(22, 10, 10)) is None, "vendor price unknown, so the deposit too: no")

    opps.MIN_UNIT, usual = 10001, opps.MIN_UNIT
    check(opps.evening(item, 0, at(22, 10, 10)) is None and opps.layer(item, int(at(22, 10, 10).timestamp())) is None, "too cheap a unit: thousands of them block the mailbox")
    opps.MIN_UNIT = usual
    check(opps.evening(item, 0, at(22, 10, 10)) is not None and opps.layer(item, int(at(22, 10, 10).timestamp())) is not None, "from 3 s a unit on: offered")

    print("goods for an event")
    e = by.get("106")
    check(e is not None and e.kind == "event" and e.sell == 2400 and e.limit == int(2400 * 0.95 / 1.25), "a quarter must be left even at the last Faire's prices")
    check(e.buy_to == int(datetime(2027, 1, 1, 23, 59, tzinfo=TZ).timestamp()) and e.list_from == int(datetime(2027, 1, 2, 9, 30, tzinfo=TZ).timestamp()),
          "bought until three days before it opens, listed from two days before")
    check(all(opps.event(conn, opps.EVENTS[0], "Dense Grinding Stone", t) is None for t in (at(20, 12), datetime(2027, 1, 2, 12, tzinfo=TZ))),
          "not before nor after those days")
    check(opps.event(conn, opps.EVENTS[0], "Thorium Widget", at(22, 12)) is None, "an item without prices is left out")

    held = opps.event(conn, opps.EVENTS[0], "Dense Grinding Stone", at(22, 10, 10), held=True)
    check(held.sell == e.sell, "what is held for it keeps its price")

    print("dumped stacks, for the addon")
    spots = {s.key: s for s in board.layers}
    check(spots["100"].usual == 10000 and spots["100"].units >= 1 and "104" not in spots, "the usual cheapest price and how many can be sold again")
    check("105" in {s.key for s in opps.build(conn, at(22, 5)).layers}, "every item that trades enough is watched")

    print("your stock")
    noon = int(at(22, 12).timestamp())
    store.import_trades(conn, [f"1|{int(at(22, 10, 30).timestamp())}|B|100|20|200000|", f"2|{noon - 90000}|B|101|30|240000|",
                               f"3|{noon - 90000}|B|105|10|100000|", f"4|{noon - 90000}|B|107|10|80000|"])

    def stock(t: datetime) -> dict[str, opps.Holding]:
        return {h.key: h for h in opps.build(conn, t).stock}
    h = stock(at(22, 12, 10))
    check(h["100"].action == "WAIT" and h["100"].target == 15000 and "list it from Tue" in h["100"].why, "bought for the evening: wait for 14:30")
    check(h["101"].action == "LIST" and h["101"].price == 9999 and h["101"].hours == 2, "at its usual selling price: list it, for 2 hours")
    check(h["105"].action == "WAIT" and h["105"].target == 14300 or h["105"].target >= int(10000 * 1.05 / 0.95), "under what it cost: wait")
    check(h["107"].action == "WAIT" and "last hour only" in h["107"].why and "Freak Hour" not in str(opps.alerts(opps.build(conn, at(22, 12, 10)))),
          "a price that is up for one hour only is no reason to list")
    check(not opps.worth(opps.Holding("1", "x", 100, 0, 9400, price=10000, units=100)) and opps.worth(opps.Holding("1", "x", 100, 0, 9000, price=10000, units=100)),
          "100 g of goods for 1 g of profit are not worth an alert")
    e14 = stock(at(22, 14, 40))["100"]
    check(e14.action == "LIST" and e14.price == 15000 and e14.hours == 8, "14:30: listed at the evening's price, for 8 hours")
    night = stock(at(22, 22, 10))
    check(night["101"].hours == 8, "late in the evening: 8 hours")
    check(night["100"].target < 15000, "the evening is over: its usual selling price counts again")
    store.import_trades(conn, [f"5|{noon}|P|101|30|9999|1"])
    up = stock(at(22, 12, 10))["101"]
    check(up.action == "UP" and up.why == "all listed, at 99s 99c; the cheapest is 1g", f"all listed, with your price and the cheapest: {up.why}")
    check(opps._up(conn, "101", noon + 60, 8000).endswith("; the cheapest is 80s, so it will hardly sell"), "far over the market: said")
    check([market.coin(c) for c in (993, 24480, 123456, 1500099, -347200, 0, None)] == ["9s 93c", "2g 44s 80c", "12g 34s", "150g", "-34g 72s", "0c", "-"], "prices as the game writes them")
    check("101" in stock(at(22, 15)) and stock(at(22, 15))["101"].action == "LIST", "and to be listed again once that has run out")
    conn.execute("DELETE FROM trades")
    bought = f"4|{noon - 90000}|B|101|3000|24000000|"
    store.import_trades(conn, [bought])
    conn.execute("UPDATE items SET vendor = NULL WHERE key = '101'")
    unknown = stock(at(22, 12, 10))["101"]
    conn.execute("UPDATE items SET vendor = 2000 WHERE key = '101'")
    free = stock(at(22, 12, 10))["101"]
    check(0 < unknown.units <= free.units < 3000, f"vendor price unknown: only what sells for sure, {unknown.units} of {free.units}")
    store.import_trades(conn, [f"5|{noon}|P|101|10|10000|1"])
    more = stock(at(22, 12, 10))["101"]
    check((free.price, more.price) == (9999, 10000) and free.units < 3000 and more.units == free.units - 10, "the cheapest is your own: the rest at the same price, less what is up")
    store.import_trades(conn, [f"6|{noon}|P|101|{free.units}|10000|1"])
    full = stock(at(22, 12, 10))["101"]
    check((full.action, full.units, full.why) == ("UP", 0, "enough listed for now, at 1g"), "no more than one seller can sell")
    conn.execute("DELETE FROM trades")
    store.import_trades(conn, [bought, f"5|{noon}|P|101|{free.units}|13000|1"])
    dear = stock(at(22, 12, 10))["101"]
    check((dear.action, dear.units, dear.price) == ("LIST", free.units, 9999), "a listing far over the market does not count")
    conn.execute("UPDATE items SET vendor = 0 WHERE key = '101'")
    conn.execute("DELETE FROM trades")
    store.import_trades(conn, [f"1|{int(at(22, 10, 30).timestamp())}|B|100|{o.units}|{o.units * 10000}|"])
    after = opps.build(conn, at(22, 11, 10))
    check("100" not in {b.key for b in after.buys()} and "Moonberry" not in opps.new_alerts(conn, after) and f"[100] = {{ kind = \"evening\"" in opps.game_file(after).decode(),
          "bought in full: not advised again, neither here nor on the phone; the addon keeps the evening's price")
    store.import_trades(conn, [f"2|{int(at(18, 10).timestamp())}|B|102|5|200000|"])
    check(stock(datetime(2026, 12, 26, 10, tzinfo=TZ))["102"].action == "WAIT", "held, and no price for days: no crash")
    late_buy = int(at(22, 11).timestamp())
    conn.execute("DELETE FROM trades")
    store.import_trades(conn, [f"1|{late_buy}|B|100|5|75000|"])
    check(stock(at(22, 12, 10))["100"].list_from is None, "bought far over the limit: not this opportunity")
    conn.execute("DELETE FROM trades")
    conn.commit()

    store.import_trades(conn, [f"1|{int(at(22, 10).timestamp())}|B|106|50|80000|"])
    faire = opps._bought_for(conn, "106", [], datetime(2027, 1, 3, 12, tzinfo=TZ))
    check(faire and faire[0].sell == 2400 and faire[0].list_from < datetime(2027, 1, 3, 12, tzinfo=TZ).timestamp() < faire[0].list_to
          and not opps._bought_for(conn, "106", [], datetime(2027, 1, 12, 12, tzinfo=TZ)), "on its selling days too, and no longer once it has closed")
    conn.execute("DELETE FROM trades")
    slow = int(at(18, 12).timestamp())
    store.import_trades(conn, [f"1|{slow}|B|101|30|600000|"])
    h = stock(at(22, 12, 10))["101"]
    check(h.slow and "low for days, now worth" in h.why, "its price has not come for days: what it is worth now")
    conn.execute("DELETE FROM trades")
    conn.commit()

    print("text, alerts and hotfixes")
    text = opps.render(board)
    check("BUY NOW" in text and "Moonberry" in text and "WATCH" not in text.split("BUY NOW")[0] and umbral.CREDIT in text, "what to buy comes first, with the credit")
    old = opps.build(conn, at(23, 9, 40))
    check(old.stale and not old.buys() and "too old" in opps.render(old), "prices of last night: no buying")
    first = opps.new_alerts(conn, board)
    check("BUY" in first and "Moonberry at 1g or less" in first and opps.new_alerts(conn, board) == "", "each thing is told once a day")
    share = tmp / "pcs"
    (share / "dist").mkdir(parents=True)
    (share / "status").mkdir()
    def pc(name, user, version, run):
        (share / "status" / f"{name}_{user}.json").write_text(json.dumps({"computer": name, "user": user, "last_run": f"2026-12-{run}:00Z",
                                                                          "addon": [{"version": version, "matches_dist": version == "0.2"}]}))
    out = lambda day: sync.outdated(conn, share, int(datetime(2026, 12, day, 12, tzinfo=timezone.utc).timestamp()))  # noqa: E731
    (share / "dist" / sync.MANIFEST).write_text(json.dumps({"addon": {"version": "0.2"}, "published": "2026-12-20T00:00:00Z"}))
    pc("ONE", "a", "0.1", "20T10:00"), pc("ONE", "b", "0.1", "19T10:00"), pc("TWO", "a", "0.2", "20T10:00")
    check(out(20) == [] and out(21) == [], "a PC that has not run since a new version is not outdated yet")
    late = out(23)
    check([(i, daily) for i, _, daily in late] == [("silent|ONE|0.2", False)] and "ONE has addon 0.1, newest is 0.2" in opps.new_alerts(conn, board, late)
          and opps.new_alerts(conn, board, late) == "", "after two days it is told, once")
    pc("ONE", "b", "0.1", "23T10:00")
    failed = out(23)
    check([(i, daily) for i, _, daily in failed] == [("old|ONE", True)] and "did not install" in failed[0][1], "one that ran and did not update is told every day")
    conn.execute("UPDATE meta SET value = 'junk' WHERE key = 'addon_out'")
    check(out(23) == [] and len(out(26)) == 1, "a damaged note of when the version came out is written again")
    pc("ONE", "b", "0.1, 0.2", "26T11:00")
    check("has addon 0.1," in out(26)[0][1], "of two game folders the old one is named")
    many = [(f"x{n}", "PC " + "y" * 90, True) for n in range(3)]
    texts = [opps.new_alerts(conn, board, many) for _ in range(4)]
    check(all(len(x) <= 200 for x in texts) and [x.count("PC y") for x in texts] == [2, 1, 0, 0], "a message never exceeds what the phone gets; the rest comes with the next check")
    conn.execute("DELETE FROM meta WHERE key LIKE 'plan_alert|%'")
    both = opps.new_alerts(conn, board, many)
    check("Moonberry" in both.split("\n")[1] and both.count("PC y") < 3, "what to buy or list goes first, notices wait")
    conn.execute("DELETE FROM meta WHERE key LIKE 'plan_alert|%'")
    evening, board.at = board.at, at(22, 23, 5)
    check("PC y" not in opps.new_alerts(conn, board, many), "no notices late in the evening")
    board.at = evening
    pc("ONE", "b", "0.2", "26T12:00")
    check(out(26) == [], "updated by one Windows user: the PC is up to date")
    empty = store.connect(tmp / "empty.sqlite")
    none = opps.build(empty, at(22, 12))
    check(not none.opps and none.stale and "Nothing to buy" in opps.render(none), "no data: says so")
    note = json.dumps({"post_stream": {"posts": [{"cooked": "<p><strong>December 21, 2026</strong></p><ul><li>Moonberry now stacks to 40.</li></ul>"}]}})
    hotfixes.fetch(conn, lambda url, headers, timeout: (200, {}, note.encode()), now=int(at(22, 9).timestamp()))
    named = opps.build(conn, at(22, 10, 10))
    check("100" not in {o.key for o in named.opps} | {s.key for s in named.layers}, "an item a hotfix has just named is left alone")
    conn.execute("DELETE FROM hotfixes")
    conn.commit()

    print("the file for the addon")
    lua = opps.game_file(board, [(noon, "100")]).decode()
    check(f'[100] = {{ kind = "evening", limit = 10000, sell = 15000, units = {o.units}, hours = 8, from = ' in lua and f'["{noon}|100"] = true' in lua
          and "layers = {" in lua and "guide = {" in lua, "opportunities, layers, prices and known purchases")
    fresh, board.through = board.through, board.at - timedelta(hours=30)
    old = opps.game_file(board).decode()
    check(f"prices = {int(board.through.timestamp())}," in old and "kind = " not in old and "guide = {\n[" in old,
          "prices 30 h old: the file says so, and offers nothing to buy")
    board.through = fresh
    check(opps._plain('a"b\\c\n') == "abc", "nothing in a text can end the string")

    print("your trades")
    t0 = noon
    tr = store.connect(tmp / "t.sqlite")
    tr.execute("INSERT INTO items(key, item_id, name) VALUES ('11371', 11371, 'Dark Iron Bar')")
    recs = [f"1|{t0 - 32 * 86400}|B|11371|10|240000|", f"2|{t0 - 9000}|B|11371|20|480000|", f"3|{t0 - 8000}|P|11371|20|33400|1",
            f"4|{t0 - 7000}|S|n:Dark Iron Bar|5|165000|8250", f"5|{t0 - 7000}|S|n:Dark Iron Bar|5|165000|8250", "junk", f"6|{t0}|Q|1|1|1|", f"7|{t0}|B|1|0|1|"]
    check(store.import_trades(tr, recs) == 5 and store.import_trades(tr, recs) == 0, "trades import once, bad records are skipped, equal sales stay apart")
    r = ledger.result(tr, "11371", t0)
    check(r.sold == 10 and r.posted == 20 and r.received == 2 * (165000 - 8250), "sales by name land on the item")
    check(r.position.units == 10 and round(r.position.unit_cost) == 24000 and round(r.profit) == 2 * (165000 - 8250) - 10 * 24000,
          "first in first out; purchases over a month old are not held")
    check(round(ledger.deposit(500, 24) * 269) == 80700 and ledger.deposit(500, 8) * 3 == ledger.deposit(500, 24) and ledger.deposit(None, 8) == 0,
          "269 Dark Iron Ore for 24 h cost 8g 7s, as in the game")
    tr.execute("DELETE FROM trades")
    tr.execute("UPDATE items SET vendor = 1500")
    store.import_trades(tr, [f"1|{t0 - 40 * 3600}|B|11371|10|100000|", f"2|{t0 - 39 * 3600}|P|11371|10|14850|2", f"3|{t0 - 20 * 3600}|P|11371|10|14850|2",
                             f"4|{t0 - 9 * 3600}|S|11371|4|59400|2970", f"5|{t0 - 3600}|P|11371|6|14850|2"])
    r = ledger.result(tr, "11371", t0)
    check(r.lost_deposits == (10 + 6) * 300 and r.listed == 6 and round(r.profit) == 59400 - 2970 - 40000 - 16 * 300,
          "what runs out unsold loses its deposit, what sells does not, and the profit counts it")
    tr.execute("DELETE FROM trades")
    store.import_trades(tr, [f"1|{t0 - 9000}|B|11371|10|100000|"])
    with contextlib.redirect_stdout(io.StringIO()):
        cli.cmd_gone(argparse.Namespace(item="iron bar", units=4), tr)
        some = ledger.result(tr, "11371", int(time.time()) + 1)
        cli.cmd_gone(argparse.Namespace(item="11371", units=None), tr)
    check((some.position.units, some.profit, some.sold, some.matched) == (6, -40000, 0, 0)
          and ledger.result(tr, "11371", int(time.time()) + 1).position.units == 0, "given away: off the stock, and its cost is a loss")

    print("dashboard and export")
    data = plan_html.page_data(conn, board)
    check(data["title"].startswith("Buy ") and data["items"][0]["action"] == "BUY" and len(data["items"][0]["t"]) == len(data["items"][0]["p"]), "the title says what to buy, buys come first")
    share = tmp / "share"
    share.mkdir()
    real = sync.load_config
    try:
        sync.load_config = lambda: {}
        cli._export_plan(conn, share)
        off = not (share / "exports").exists()
        sync.load_config = lambda: {"plan_export": True}
        cli._export_plan(conn, share)
    finally:
        sync.load_config = real
    page = (share / "exports" / "plan.html").read_text(encoding="utf-8")
    check(off and page.startswith("<!DOCTYPE html>") and "__DATA__" not in page and umbral.CREDIT in (share / "exports" / "plan.txt").read_text(encoding="utf-8")
          and not list((share / "exports").glob("*.tmp")), "import writes the page and the text only when export is on")
    check("://" not in page.split("<script>")[1].replace("http://www.w3.org/2000/svg", "").replace(umbral.CREDIT, ""), "the page loads nothing from outside")

    print("commands")
    ahs = [sys.executable, str(ROOT / "analyzer" / "ahs.py")]
    conn.commit()
    for name in ("opps", "plan"):
        out = subprocess.run(ahs + [name, "--db", str(tmp / "g.sqlite"), "--at", "2026-12-22 10:10", "--out", str(tmp / "o.txt")], capture_output=True, text=True)
        check(out.returncode == 0 and "Auction house, Tue 2026-12-22 10:10" in out.stdout and (tmp / "o.txt").read_text(encoding="utf-8").strip() == out.stdout.strip(), f"ahs.py {name}")
    out = subprocess.run(ahs + ["opps", "--db", str(tmp / "empty.sqlite")], capture_output=True, text=True)
    check(out.returncode != 0 and "fetch --history" in out.stderr, "no Umbral prices: says how to get them")
    tr.commit()
    tr.close()
    out = subprocess.run(ahs + ["trades", "--db", str(tmp / "t.sqlite")], capture_output=True, text=True)
    check(out.returncode == 0 and "Dark Iron Bar" in out.stdout, "ahs.py trades")

    print(f"\n{'FAILED: ' + str(failures) if failures else 'all passed'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
