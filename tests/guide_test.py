"""Price guide test: the prices and peaks, how sure they are, what is left out, and the file the addon reads.
Synthetic prices, no network.

Run: python tests/guide_test.py
"""

from __future__ import annotations

import json
import random
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analyzer"))
from ahsnap import guide, market, store, umbral  # noqa: E402

TZ = market.PLAN_TZ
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

    print("buy at and sell at")
    wave = lambda t: 8000 if t.hour in (10, 11, 12, 2, 3, 4, 5) else 13500 if t.hour == 18 else 13000 if t.hour in range(16, 24) else 10000   # noqa: E731
    w.add("100", wave)
    g = guide.prices(conn, "100", AT)
    check(g.buy == 8000 and g.sell == 13000, "buy at the dip it makes every day, sell at the price it reaches every evening")
    w.add("101", lambda t: 10000)
    flat = guide.prices(conn, "101", AT)
    check(flat.buy == flat.sell == flat.high == 10000, "a flat price: the same in all of them")
    w.add("106", lambda t: 9999 if t.day == 20 else 12345)
    check(guide._floor3(12345) == 12300 and guide._floor3(98.7) == 98 and guide._floor3(5) == 5 and guide._floor3(0.4) == 0,
          "rounded down to three digits")
    check(guide.prices(conn, "106", datetime(2026, 12, 14, 12, 0, tzinfo=TZ)) is None, "less than a day of prices: none")
    early = guide.prices(conn, "106", datetime(2026, 12, 19, 21, 40, tzinfo=TZ))
    check(early.buy == early.sell == 12300, "nothing later than the time asked for is used")

    end = w.hours[-1]
    w.add("990", lambda t: 10000)
    for n, (late, price) in enumerate(((600, 14000), (2400, 20000))):
        conn.execute("INSERT INTO snapshots(id, ts, realm, house, auctions, no_buyout) VALUES (?, ?, 'R', 'Alliance', 1000, 0)", (f"s{n}", end + late))
        conn.execute("INSERT INTO prices(snapshot_id, key, auctions, quantity, min, p10, p25, p50, max) VALUES (?, '990', 9, 90, ?, ?, ?, ?, ?)", (f"s{n}", *[price] * 5))
    check(guide.points(conn, "990", end + 1200, 5)[-1].minp == 14000 and guide.points(conn, "990", end + 3000, 5)[-1].minp == 20000,
          "the price now is the newest scan's, not an average of the hour")
    conn.execute("DELETE FROM prices"), conn.execute("DELETE FROM snapshots"), conn.execute("DELETE FROM ext_prices WHERE key = '990'")
    for table in ("items", "ext_daily", "ext_sales"):
        conn.execute(f"DELETE FROM {table} WHERE key = '990'")
    conn.commit()

    print("the high and the last seven days")
    lag = guide.FEED_LAG_S
    ts = lambda d, h: int(datetime(2026, 12, d, h, tzinfo=TZ).timestamp())      # noqa: E731
    odd = {(14, 9): 30000, (14, 10): 30000, (14, 11): 31000, (15, 12): 25000, (15, 13): 24000, (15, 14): 24000, (16, 20): 45000,
           (15, 18): 18000, (15, 19): 17000, (15, 20): 17000, (19, 21): 15000, (19, 22): 16000, (19, 23): 16000, (17, 3): 90000,
           (17, 4): 90000, (17, 5): 90000}
    w.add("107", lambda t: odd.get((t.day, t.hour), 10000))
    g7 = guide.prices(conn, "107", AT)
    check((g7.high, g7.high_at) == (30000, ts(14, 9) + lag), "the highest price of the last 7 days, and when; no freak price")
    check(g7.week == [10000, 30000, 24000, 10000, 10000, 10000, 15000] and guide.day_letters(AT) == "SMTWTFS",
          "the high of each finished day, 09:00 to midnight: not one high scan, nothing of the night, nothing of today")
    check(guide.dearer(g7) == (3, 7), "three of them at least 10% over the price now")
    late = guide.prices(conn, "107", AT + timedelta(days=1))
    check(late.high == 24000 and late.week[:2] == [30000, 24000] and len(late.week) == 7, "a day later the high is gone, and the days move on by one")
    seen = [(0, 100), (900, 95), (3600, 90), (7200, 90), (3600 * 5, 500), (3600 * 5 + 900, 500), (3600 * 6, 80), (3600 * 7, 80)]
    check(guide.peak(seen) == (90, 0) and guide.peak([(0, 100), (3600 * 3, 100)]) == (0, 0) and guide.peak([]) == (0, 0),
          "two scans 15 minutes apart, or with a gap between them, do not count")
    conn.execute("UPDATE ext_prices SET qty = 10 WHERE key = '107' AND minp IN (30000, 31000, 25000, 24000)")
    check(guide.prices(conn, "107", AT).high == 17000, "nor does one with hardly any on sale")
    w.add("112", lambda t: 10000, present=lambda s: datetime.fromtimestamp(s, TZ).weekday() != 5)
    check(guide.prices(conn, "112", AT).week[-1] == 0, "no scan on a day: a gap")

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
    check(named.sure == guide.LOW, "named in a recent hotfix: low")
    conn.execute("DELETE FROM hotfixes")

    print("no coming and going")
    guide.build(conn, AT, remember=True)
    row = lambda: json.loads(conn.execute("SELECT value FROM meta WHERE key = 'guide_levels'").fetchone()[0])["levels"]["101"]   # noqa: E731
    check(row() == [guide.HIGH, 0], "the level shown is remembered")
    conn.execute("UPDATE ext_sales SET sold_per_day = 4 WHERE key = '101'")
    seen = []
    for n in range(1, 8):
        seen.append({g.key: g.sure for g in guide.build(conn, AT + timedelta(hours=n), remember=True)}.get("101"))
    check(seen == [guide.HIGH] * 5 + [guide.LOW] * 2, "a change shows after six hourly runs in a row")
    conn.execute("UPDATE ext_sales SET sold_per_day = 200 WHERE key = '101'")
    conn.commit()

    print("how much changes hands")
    one = lambda ts, low, mkt, med: guide.Point(ts, low, mkt, 1000, 100, med)      # noqa: E731
    p = one(0, 100, 110, 200)
    check(guide.under(p, 100) == 0 and abs(guide.under(p, 110) - 100) < 1e-9 and abs(guide.under(p, 155) - 300) < 1e-9 and guide.under(p, 999) == 500,
          "units under a price, read off the cheapest, the cheapest 15% and the median, never over half")
    steady = [one(h * 3600, 100 if h % 2 else 110, 110, 200) for h in range(1, 41)]
    check(abs(guide.flow(steady, 41 * 3600) - 50) < 1.5 and guide.flow(steady[:8], 41 * 3600) == 0, "what is gone by the next hour, averaged; too few hours: unknown")
    check(guide.own_units(200, 2) == 50 and guide.own_units(200, 8) == 100, "one seller gets a part of it")
    check(guide.list_hours(100, 10000, 5000) == 8 and guide.list_hours(100, 10000, 5000, longest=2) == 2 and guide.list_hours(50000, 10000, 9000) == 0,
          "8 hours or 2, and none when the deposit is too dear")

    print(f"\n{'FAILED: ' + str(failures) if failures else 'all passed'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
