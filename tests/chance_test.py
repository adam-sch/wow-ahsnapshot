"""Tests the two confidences: the chance that a purchase makes gold and that a listing sells, and that the addon
works out the same numbers as the analyzer. Synthetic prices, no network. The last part needs `pip install lupa`.

Run: python tests/chance_test.py
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analyzer"))
sys.path.insert(0, str(ROOT / "tests"))
from ahsnap import chance, guide  # noqa: E402

failures = 0


def check(cond: bool, label: str) -> None:
    global failures
    print(f"  [{'ok' if cond else 'FAIL'}] {label}")
    failures += not cond


def series(price, hours: int = 90, qty: float = 1000) -> list[guide.Point]:
    return [guide.Point(h * 3600, p := price(h), p * 1.02, qty, 50, p * 1.3) for h in range(hours)]


def main() -> int:
    print("what the last days say")
    flat, saw = series(lambda h: 1000), series(lambda h: 1000 + 40 * (h % 12))
    won, peaks = chance.record(saw, 100, guide.under)
    check(peaks == sorted(peaks) and 1240 <= peaks[0] and peaks[-1] == 1440, "the peaks a listing can wait for")
    check(chance.record(flat, 100, guide.under)[0] == 0 and won > 0.5, "sold only where the price moved past it")
    check(chance.record(saw[-60:], 100, guide.under) is None and chance.record([], 100, guide.under) is None, "less than three days: no rating")
    usual, start = chance.steady(saw, 100, guide.price_at)
    check(1200 < usual < 1280 and chance.steady(saw, 0.5, guide.price_at) is None, "the last day's usual price; hardly traded: no rating")
    check(chance.steady(series(lambda h: 1000, qty=50000), 100, guide.price_at)[1] < chance.steady(flat, 100, guide.price_at)[1],
          "weeks of stock make a purchase less likely to pay")
    p = saw[-1]
    check(guide.average_cost(p, 1) == p.minp < guide.average_cost(p, 100) < guide.price_at(p, 100) <= guide.average_cost(p, 100) * 1.1
          and guide.price_at(p, 5000) == p.med, "the more units, the dearer; the average stays under the last one")

    print("the chances")
    ask = lambda price, **kw: chance.sell(price, **{**dict(first=True, market=1000, units=2000, flow=100, usual=1100, won=0.5, peaks=peaks, hour=12), **kw})  # noqa: E731
    check(ask(900) > ask(1000) > ask(1200) > ask(1500), "a lower price sells more surely")
    check(ask(1000, units=20000) < ask(1000) and ask(1000, first=False) < ask(1000) and ask(1000, won=0.1) < ask(1000)
          and ask(1000, hour=18) < ask(1000), "more stock, cheaper listings, a poor record or the evening rush make it less sure")
    under = [chance.buy(x, 1000, 20) for x in (700, 850, 1000, 1200)]
    check(under == sorted(under, reverse=True) and chance.buy(600, 1000, 20) is None, "a price under the last day's is a better buy, a broken one is not rated")
    check(chance.buy(850, 1000, 60) >= 0.65 and chance.buy_word(chance.buy(850, 1000, 60, True)) == "low" and chance.buy(1200, 1000, -60, True) < 0.4,
          "twice the usual amount on sale: low at any price")
    more = series(lambda h: 1000)
    more[-1].qty = 9000
    check(chance.stock(more) == 1000 and chance.stock(more[-15:]) == 0, "the usual amount, without the latest scan; too few prices: not known")
    check(chance.buy(850, 1000, 60, at_low=False) == 0.6 and chance.lowest(saw) == 1000 and chance.high_under(1000, 60, 700) == 700,
          "dearer than the lowest price of the last 24 hours: medium at most")
    for start in (-60, 10, 40, 80):
        x = chance.high_under(1000, start)
        check(x == 0 and chance.buy(800, 1000, start) < 0.65 or chance.buy(x, 1000, start) >= 0.65 - 1e-9 and x <= 900 and chance.buy(x + 3, 1000, start) < 0.65,
              f"high up to {x}, and not above it")
    check([chance.shown(x) for x in (0.01, 0.449, 0.45, 0.99)] == [10, 40, 50, 90] and [chance.buy_shown(x) for x in (0.05, 0.649, 0.65, 0.99)] == [20, 60, 65, 75],
          "shown in steps")

    print("the addon gives the same numbers")
    try:
        import addon_sim
    except ImportError:
        print("  skipped: pip install lupa")
        return report()
    lua, sim = addon_sim.new_runtime()
    sim.faction = "Alliance"
    rng, worst = random.Random(4), 0
    for _ in range(400):
        peaks = sorted(rng.sample(range(500, 2000), 5))
        flow, usual, day, start, won = rng.uniform(2, 300), rng.randint(500, 2000), rng.randint(500, 2000), rng.randint(-100, 90), round(rng.random(), 2)
        going, market, units, cost, stock = rng.randint(600, 2000), rng.randint(600, 2000), rng.randint(5, 20000), rng.randint(600, 2000), rng.randint(0, 9000)
        cheapest, low = rng.randint(500, cost), rng.randint(500, 2000)
        price = rng.randint(500, 2200)
        lua.execute(f"AHSnapshotPlanData = {{ made = GetServerTime(), guide = {{ [7] = {{ 1, {usual}, 0, 3, {flow}, 0, 0, 0, 0, 0, {day}, {start}, {won}, {', '.join(map(str, peaks))}, {stock}, {low} }} }} }} "
                    f"AHSnapshotDB.live = {{ t = GetServerTime(), house = 'Alliance', going = {{ [7] = {going} }}, book = {{ [7] = {{ {market}, {units}, {cost}, 1000, {cheapest} }} }} }}")
        hour = lua.eval("tonumber(date('%H', GetServerTime()))")
        want = chance.sell(price, first=price <= going, market=market, units=units, flow=flow, usual=usual, won=won, peaks=peaks, hour=hour)
        got = lua.eval("SIM.chance.Sell")(7, price)
        good, bought = chance.buy(cost, day, start, 0 < 2 * stock < units, cheapest <= low), lua.eval("SIM.chance.Buy")(7)
        worst += got[0] != chance.shown(want) or got[1] != chance.word(chance.shown(want))
        worst += bought[0] is not None if good is None else (bought[0], bought[1]) != (chance.buy_shown(good), chance.buy_word(good))
        worst += (lua.eval("SIM.chance.HighUnder")(7) or 0) != (chance.high_under(day, start, low) if day * flow / 2 >= chance.BUY_MIN and not 0 < 2 * stock < units else 0)
    check(worst == 0, "400 random items")
    return report()


def report() -> int:
    print(f"\n{failures} checks failed" if failures else "\nall passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
