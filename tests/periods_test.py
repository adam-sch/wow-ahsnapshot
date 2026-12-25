"""Unusual periods: which days they mark, that a weight of 1 changes nothing and another one does, and how far prices in one stood
from the days around it. Synthetic prices, no network.

Run: python tests/periods_test.py
"""

from __future__ import annotations

import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analyzer"))
from ahsnap import guide, market, periods, rhythm, store  # noqa: E402

failures = 0


def check(cond: bool, label: str) -> None:
    global failures
    print(f"  [{'ok' if cond else 'FAIL'}] {label}")
    failures += not cond


def main() -> int:
    P = periods.Period
    print("the list")
    def refused(**bad) -> bool:
        try:
            P(**{"name": "x", "first": date(2026, 1, 1), "last": date(2026, 1, 2), **bad})
        except ValueError as exc:
            return "x" in str(exc)
        return False
    check(refused(last=date(2025, 1, 1)) and refused(weight=0) and refused(weight=1.5) and not refused(), "a period that ends before it begins, or a weight of 0 or over 1, is refused")
    check(all(p.weight == 1 for p in periods.PERIODS), "all weights are 1: change this check together with the first weight that is tested")
    check([p.name for p in periods.on(date(2026, 12, 25))] == ["Winter Veil", "Christmas week"] and not periods.on(date(2026, 12, 5)), "Christmas is marked, December 5 is not")
    late = datetime(2026, 12, 27, 23, 30, tzinfo=market.PLAN_TZ).timestamp()
    kept = periods.PERIODS
    try:
        week = P("week", date(2026, 12, 21), date(2026, 12, 27), weight=0.25)
        periods.PERIODS = (week, P("month", date(2026, 12, 1), date(2026, 12, 31), weight=0.5))
        check(periods.weight_at(late) == 0.25 and periods.weight_at(late + 3600) == 0.5 and periods.weight(date(2027, 1, 1)) == 1, "days change at midnight on the player's clock; the least weight counts")

        first = datetime(2026, 12, 21, tzinfo=market.PLAN_TZ).timestamp()
        check(periods.weight_at(first) == 0.25 and periods.weight_at(first - 60) == 0.5, "its first day begins at midnight too")

        print("what a weight does")
        last = date(2026, 12, 30)
        check(rhythm._weight(date(2026, 12, 23), last) == 0.5 * 0.25, "it goes on top of the half-life")
        now = datetime(2026, 12, 25, 12, tzinfo=market.PLAN_TZ)
        pts = [guide.Point(int(now.timestamp()) - h * 3600, 2000 if h < 80 else 1000, 2000 if h < 80 else 1000, 500, 50, 3000) for h in range(167, -1, -1)]
        check(periods.weight_at(pts[0].ts) == 0.5, "the prices before the week count more")

        def sell(*list_) -> int:
            periods.PERIODS = list_
            with tempfile.TemporaryDirectory() as tmp:
                conn = store.connect(Path(tmp) / "a.sqlite")
                g = guide.prices(conn, "1", now, all_pts=pts, days={})
                conn.close()
            return g.buy
        plain = sell()
        old = [(p.mkt, 0.5 ** ((now.timestamp() - p.ts) / 3600 / guide.HALF_LIFE_H)) for p in pts]      # as it was before there were periods
        check(plain == guide._floor3(guide.quantile(old, guide.BUY_Q)) and kept and all(p.weight == 1 for p in kept), "with every weight at 1 the prices are those of the plain half-life")
        check(sell(P("week", week.first, week.last, weight=1.0)) == plain == 2000 and sell(P("week", week.first, week.last, weight=0.01)) == 1000, "1 changes nothing; a small weight lets the days before it speak")
        check(sell(P("all", date(2026, 1, 1), date(2027, 1, 1), weight=0.1)) == plain, "a look-back wholly inside a period gives the same as without")

        print("how far prices stood from the days around")
        with tempfile.TemporaryDirectory() as tmp:
            conn = store.connect(Path(tmp) / "b.sqlite")
            from ahsnap import umbral
            conn.execute("INSERT INTO ext_scans(id, source, region, house_id, house, updated, fetched) VALUES ('x', ?, 'us', 110, ?, 1, 1)", (umbral.SOURCE, market.HOUSE))
            for n in range(-20, 30):
                day = date(2026, 12, 21) + timedelta(days=n)
                inside, raid = 0 <= n <= 6, -5 <= n <= -1
                conn.execute("INSERT INTO ext_daily(source, region, house_id, key, day, minp, mkt, med, qty) VALUES (?, 'us', 110, '7', ?, 1, ?, 1, ?)",
                             (umbral.SOURCE, f"{day}", 800 if inside else 5000 if raid else 1000, 300 if inside else 200))
            conn.commit()
            periods.PERIODS = (week, P("raid", date(2026, 12, 16), date(2026, 12, 20)), P("month", date(2026, 12, 1), date(2026, 12, 31)))
            found = periods.skew(conn, week, ["7", "8"], date(2027, 1, 20))
            check(found == (7, 1, 0.8, 1.5, True), f"a fifth cheaper, half as much again on sale, and the raid week is left out ({found})")
            check(not periods.skew(conn, week, ["7"], date(2026, 12, 29))[4], "without days after it the comparison is not called fair")
            check(periods.skew(conn, week, ["7"], date(2026, 12, 21)) is None, "nothing to say before its first day is over")
            conn.close()
    finally:
        periods.PERIODS = kept
    print(f"\n{failures} checks failed" if failures else "\nall passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
