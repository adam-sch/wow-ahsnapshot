"""Price guide test: the three prices, how sure they are, what is left out, and the file the addon reads.
Synthetic prices, no network.

Run: python tests/guide_test.py
"""

from __future__ import annotations

import math
import random
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analyzer"))
from ahsnap import guide, plan, store, umbral  # noqa: E402

TZ = plan.PLAN_TZ
HOUSE = 110
AT = datetime(2026, 12, 20, 21, 40, tzinfo=TZ)
failures = 0


def check(cond: bool, label: str) -> None:
    global failures
    print(f"  [{'ok' if cond else 'FAIL'}] {label}")
    failures += not cond


class World:
    """One house, the last `hours` hours in stored scans, and daily rows for five weeks before."""

    def __init__(self, folder: Path, hours: int = 168):
        self.conn = store.connect(folder / "g.sqlite")
        end = int(AT.timestamp()) // 3600 * 3600
        self.hours = [end - 3600 * n for n in range(hours)][::-1]
        self.conn.executemany("INSERT INTO ext_scans VALUES (?, 'umbral', 'us', ?, 'Alliance', 'pvp', ?, ?, 0)",
                              [(self.scan(ts), HOUSE, ts, ts) for ts in self.hours])

    @staticmethod
    def scan(ts: int) -> str:
        return umbral.scan_id("us", HOUSE, ts)

    def add(self, key: str, price, *, name: str | None = None, quality: int = 1, vendor: int | None = 0, sold: float = 200,
            rate: float = 0.6, avg: int = 10000, qty: int = 400, n: int = 40, days=None, present=lambda ts: True) -> None:
        item_id, _, suffix = key.partition(":")
        self.conn.execute("INSERT INTO items(key, item_id, suffix, name, quality, vendor) VALUES (?, ?, ?, ?, ?, ?)",
                          (key, int(item_id), suffix or None, name or f"Item {key}", quality, vendor))
        rows = []
        for ts in self.hours:
            if present(ts):
                p = int(price(datetime.fromtimestamp(ts, TZ)))
                rows.append((self.scan(ts), key, p, p, p, qty, n))
        self.conn.executemany("INSERT INTO ext_prices(scan_id, key, minp, mkt, med, qty, n) VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        if not suffix:
            today = AT.astimezone(timezone.utc).date()
            for back in range(1, 36):
                d = today - timedelta(days=back)
                p = int((days or (lambda _: 10000))(d))
                self.conn.execute("INSERT INTO ext_daily VALUES ('umbral','us',?,?,?,?,?,?,100)", (HOUSE, key, str(d), p, p, p))
            self.conn.execute("INSERT INTO ext_sales VALUES ('us', ?, '2026-12-20', ?, ?, ?)", (key, sold, rate, avg))
        self.conn.commit()


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ahs-guide-"))
    w = World(tmp)
    conn = w.conn

    print("the three prices")
    wave = lambda t: 8000 if t.hour in (10, 11, 12, 2, 3, 4, 5) else 13500 if t.hour == 18 else 13000 if t.hour in range(16, 24) else 10000   # noqa: E731
    w.add("100", wave)
    g = guide.prices(conn, "100", AT)
    check(g.buy == 8000 and g.sell == 13000, "buy at the dip it makes every day, sell at the price it reaches every evening")
    check(g.margin is not None and abs(g.margin - (13000 * 0.95 - 8000) / 8000) < 1e-9, "what is left after the cut, as a share of the purchase")
    w.add("101", lambda t: 10000)
    flat = guide.prices(conn, "101", AT)
    check(flat.buy == flat.sell == 10000 and flat.margin is None and flat.week == 0, "a flat price: no margin and no weekly peak")
    w.add("102", wave, vendor=20000)
    check(guide.prices(conn, "102", AT).margin is None, "a deposit that eats the profit: reselling does not pay")
    w.add("103", wave, vendor=None)
    w.add("104", wave, qty=5000)
    w.add("105", lambda t: 13000 if t.day == 15 and t.hour >= 16 else 8000)
    check(all(guide.prices(conn, k, AT).margin is None for k in ("103", "104", "105")),
          "no vendor price, weeks of stock, or a peak only once: no margin either")
    w.add("106", lambda t: 9999 if t.day == 20 else 12345)
    check(guide._floor3(12345) == 12300 and guide._floor3(98.7) == 98 and guide._floor3(5) == 5 and guide._floor3(0.4) == 0,
          "rounded down to three digits")
    check(guide.prices(conn, "106", datetime(2026, 12, 14, 12, 0, tzinfo=TZ)) is None, "less than a day of prices: none")
    early = guide.prices(conn, "106", datetime(2026, 12, 19, 21, 40, tzinfo=TZ))
    check(early.buy == early.sell == 12300, "nothing later than the time asked for is used")

    print("the weekly price")
    today = date(2026, 12, 21)
    days = {today - timedelta(days=n): 10000 for n in range(1, 30)}
    for n in (4, 11, 18, 25):
        days[today - timedelta(days=n)] = 14000
    mid, week = guide.weekly(days, {}, set(), today)
    check(mid == 10000 and abs(week - 10000 * math.sqrt(1.4 ** guide.DAILY_BRIDGE)) < 1, "a peak a week: half of that rise, on a log scale")
    falling = {d: v * 0.97 ** ((d - today).days) for d, v in days.items()}
    m2, w2 = guide.weekly(falling, {}, set(), today)
    check(w2 / m2 < 1.45 and w2 < max(falling.values()), "a falling market: aims from today's price, not at old peaks")
    check(guide.weekly({d: v for d, v in days.items() if (today - d).days > 3}, {}, set(), today) is None, "days missing: no weekly price")
    covered = {today - timedelta(days=n) for n in range(1, 8)}
    _, hourly = guide.weekly(days, {d: 14000 for d in covered}, covered, today)
    check(10000 < hourly < week, "weeks with hours use what listings really held")
    w.add("107", wave, days=lambda d: 14000 if d.weekday() == 2 else 10000)
    g7 = guide.prices(conn, "107", AT)
    check((g7.week == 0 or g7.week > g7.sell) and g7.sell > g7.buy, "above the ordinary selling price, or not shown")

    print("how sure")
    good = dict(name="Moonberry", quality=1, sold=300, rate=0.6, avg_sale=10000)
    f = guide.Facts(10000, 0.05, 10, 0.02, 1.0, 60, 900, True, None)
    lv = lambda f=f, shown=0, **kw: guide.level(f, *{**good, **kw}.values(), shown)   # noqa: E731
    vary = lambda **kw: guide.Facts(**{**f.__dict__, **kw})                          # noqa: E731
    check(lv() == guide.HIGH and lv(vary(track=0.15)) == guide.MEDIUM and lv(vary(track=0.30)) == guide.LOW and lv(vary(track=0.9)) == 0,
          "the better the last ten days were foreseen, the surer")
    check(lv(vary(drift=0.5)) == 0 and lv(vary(scored=3)) == 0 and lv(vary(present=0.5)) == 0 and lv(sold=1) == 0,
          "a jump today, little history, often not on sale or hardly sold: left out")
    gear = vary(stacks=False, units=40, auctions=40)
    check(lv(gear, quality=2) == guide.HIGH and lv(vary(stacks=False, auctions=12), quality=2) == 0
          and lv(vary(stacks=False, auctions=40, track=0.3), quality=3) == 0, "greens and blues only when they trade a lot and steadily")
    check(lv(vary(stacks=False, auctions=25), name="Recipe: Soup", quality=2) == guide.HIGH, "a recipe is not gear")
    check(lv(vary(gap=0.3)) == guide.LOW, "the player's own scans disagree with the feed: low at most")
    check(lv(vary(track=0.12), shown=guide.HIGH) == guide.HIGH and lv(vary(track=0.12)) == guide.MEDIUM, "a shown level is kept until it is clearly wrong")

    print("the whole guide")
    noise = random.Random(3)
    w.add("108", lambda t: noise.choice((2000, 9000, 30000)), days=lambda d: noise.choice((2000, 9000, 30000)))
    w.add("109", lambda t: 10000, quality=0)
    w.add("110:of the Bear", lambda t: 10000, quality=2)
    w.add("110", lambda t: 10000, quality=2)
    w.add("111", lambda t: 10000, present=lambda ts: ts % 7200 == 0)
    made = {g.key: g for g in guide.build(conn, AT)}
    check("101" in made and made["101"].sure == guide.HIGH, "a steady trade good is in it, high")
    check(not {"108", "109", "110", "110:of the Bear", "111"} & set(made), "wild prices, greys, random-suffix gear and rarely sold items are not")
    also = {g.key: g for g in guide.build(conn, AT, also=["108"])}
    check(also["108"].sure == guide.LOW and also["108"].name == "Item 108", "what you hold is always in it, marked low")
    conn.execute("CREATE TABLE IF NOT EXISTS hotfixes (day TEXT, line TEXT, first_seen INTEGER, PRIMARY KEY (day, line))")
    conn.execute("INSERT INTO hotfixes(day, line, first_seen) VALUES ('2026-12-19', 'Item 101 now stacks to 40.', 0)")
    named = {g.key: g for g in guide.build(conn, AT)}["101"]
    check(named.sure == guide.LOW and named.week == 0, "named in a recent hotfix: low, and no weekly price")
    conn.execute("DELETE FROM hotfixes")

    print("no coming and going")
    guide.build(conn, AT, remember=True)
    row = lambda: __import__("json").loads(conn.execute("SELECT value FROM meta WHERE key = 'guide_levels'").fetchone()[0])["levels"]["101"]   # noqa: E731
    check(row() == [guide.HIGH, 0], "the level shown is remembered")
    conn.execute("UPDATE ext_sales SET sold_per_day = 4 WHERE key = '101'")
    seen = []
    for n in range(1, 8):
        seen.append({g.key: g.sure for g in guide.build(conn, AT + timedelta(hours=n), remember=True)}.get("101"))
    check(seen == [guide.HIGH] * 5 + [guide.LOW] * 2, "a change shows after six hourly runs in a row")
    conn.execute("UPDATE ext_sales SET sold_per_day = 200 WHERE key = '101'")
    conn.commit()

    print("the file for the addon")
    p = plan.make_plan(conn, at=AT)
    text = plan.game_file(p, 5, guide.build(conn, AT)).decode()
    check("[100] = { 8000, 13000, " in text and ", 54 }," in text.split("[100] = ")[1].split("\n")[0], "prices, confidence, sales and return of each item")
    ts = int(AT.timestamp())
    store.import_trades(conn, [f"1|{ts - 7200}|B|101|10|90000|", f"2|{ts - 7200}|B|100|10|125000|"])
    p = plan.make_plan(conn, at=AT)
    text = plan.game_file(p, 5, []).decode()
    at_price = next(ln for tp in p.trades for ln in tp.lines if ln.key == "101")
    dear = next(ln for tp in p.trades for ln in tp.lines if ln.key == "100")
    check(at_price.action == "LIST" and at_price.list_price == 9999 and "[101] = { n = 10, cost = 9000, lost = 0, target = 10000" in text,
          "held and at its usual selling price: list it")
    check(dear.action == "HOLD" and dear.target == math.ceil(12500 * 1.05 / 0.95) and "wait until" in dear.reason, "bought too dear: wait for a price that pays")
    check(plan._plain('a"b\\c\n') == "abc" and "sched = {" in text, "nothing in a name can end the string")

    print(f"\n{'FAILED: ' + str(failures) if failures else 'all passed'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
