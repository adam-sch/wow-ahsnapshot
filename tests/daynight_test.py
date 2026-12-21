"""Day/night test: a falling market with known night effects.

Prices fall 3% a day for every item. On top of that, one item is 20% cheaper at night, one is
25% pricier, one has no night effect, and one has a night effect but is too thin to trust.
Pooling all day and all night snapshots would wrongly call the neutral item cheaper at night
(a night always comes after its day); comparing each night with the days on both sides must not.

Run: python tests/daynight_test.py
"""

from __future__ import annotations

import contextlib
import io
import math
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "analyzer"))
from ahsnap import analysis, cli, daynight, store  # noqa: E402
from ahsnap.analysis import parse_hours  # noqa: E402

UTC = timezone.utc
START = datetime(2026, 11, 2, tzinfo=UTC)    # a Monday
DAYS = 6
TREND = 0.97                                  # 3% cheaper every day
# key -> (base price in copper, night price factor, quantity by day, night quantity factor)
ITEMS = {
    "1": (10000, 0.80, 20, 1.3),   # 20% cheaper at night, 30% more listed
    "2": (5000, 1.25, 20, 1.3),    # 25% pricier at night
    "3": (8000, 1.00, 20, 1.3),    # no night effect
    "4": (9000, 0.50, 1, 1.0),     # thin: 1 listed
}
TIMES = [timedelta(hours=h) for h in (10, 14, 23, 26)]   # 10:00, 14:00, 23:00, 02:00 next day

failures = 0


def check(cond: bool, label: str) -> None:
    global failures
    print(f"  [{'ok' if cond else 'FAIL'}] {label}")
    failures += not cond


def build(conn, days: int) -> None:
    for day in range(days):
        for offset in TIMES:
            when = START + timedelta(days=day) + offset
            if when >= START + timedelta(days=days):
                continue
            ts = int(when.timestamp())
            sid = f"Realm|Alliance|{ts}"
            conn.execute("INSERT INTO snapshots(id, ts, tz_offset, realm, faction, auctions, no_buyout, items, source,"
                         " house) VALUES (?, ?, 0, 'Realm', 'Alliance', 0, 0, 0, 'test', 'Alliance')", (sid, ts))
            night = when.hour >= 22 or when.hour < 6
            elapsed = (when - START).total_seconds() / 86400
            for key, (base, night_factor, qty, night_qty) in ITEMS.items():
                price = round(base * TREND ** elapsed * (night_factor if night else 1))
                q = round(qty * (night_qty if night else 1))
                conn.execute("INSERT INTO prices VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                             (sid, key, q, q, price, price, price, price, price))
    for key in ITEMS:
        conn.execute("INSERT INTO items(key, item_id, name) VALUES (?, ?, ?)", (key, int(key), f"Item {key}"))
    conn.commit()


def add_broken(conn, when: datetime, factor: float) -> None:
    """An incomplete scan: 30% of auctions recorded without a buyout, and every price `factor`
    times its normal level because the cheap listings are missing."""
    ts = int(when.timestamp())
    sid = f"Realm|Alliance|{ts}"
    conn.execute("INSERT INTO snapshots(id, ts, tz_offset, realm, faction, auctions, no_buyout, items, source,"
                 " house) VALUES (?, ?, 0, 'Realm', 'Alliance', 1000, 300, 0, 'test', 'Alliance')", (sid, ts))
    elapsed = (when - START).total_seconds() / 86400
    night = when.hour >= 22 or when.hour < 6
    for key, (base, night_factor, qty, night_qty) in ITEMS.items():
        price = round(base * TREND ** elapsed * (night_factor if night else 1) * factor)
        q = round(qty * (night_qty if night else 1))
        conn.execute("INSERT INTO prices VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (sid, key, q, q, price, price, price, price, price))
    conn.commit()


def run_cli(argv: list[str]) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        cli.main(argv)
    return out.getvalue()


def broken_scans() -> None:
    print("Incomplete scans")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = Path(tmp) / "t.sqlite"
        conn = store.connect(db)
        build(conn, DAYS)
        # two incomplete scans on the night after day 1, at 23:30 and 00:30: prices look 2x
        night1 = START + timedelta(days=1)
        add_broken(conn, night1 + timedelta(hours=23, minutes=30), 2.0)
        add_broken(conn, night1 + timedelta(hours=24, minutes=30), 2.0)

        rep = daynight.analyze(conn, settings())
        by = {r.key: r for r in rep.items}
        check(rep.broken_left_out == 2, f"daynight leaves out the 2 incomplete scans (got {rep.broken_left_out})")
        check("3" in by and abs(by["3"].effect) < 0.005 and by["3"].higher == 0,
              "item 3: still no night effect, no night pricier")
        rep = daynight.analyze(conn, settings(include_broken=True))
        by = {r.key: r for r in rep.items}
        check(rep.broken_left_out == 0 and "3" in by and by["3"].higher == 1,
              "with include_broken the inflated night shows up as one pricier night")

        hours = {r.hour: r for r in analysis.hourly_profile(conn, "3", tz=UTC)}
        check(hours[0].n == 0 and hours[23].n == DAYS,
              f"hourly profile leaves them out (00:00 obs {hours[0].n}, 23:00 obs {hours[23].n})")
        hours = {r.hour: r for r in analysis.hourly_profile(conn, "3", tz=UTC, include_broken=True)}
        check(hours[0].n == 1 and hours[23].n == DAYS + 1, "... and uses them with include_broken")
        check(analysis.broken_count(conn, "3") == 2 and analysis.broken_count(conn, "999") == 0,
              "broken_count: 2 incomplete scans list item 3, none list item 999")
        conn.execute("UPDATE snapshots SET pending_no_info = 12, closed_after = 40 WHERE ts = ?",
                     (int((night1 + timedelta(hours=10)).timestamp()),))
        conn.commit()
        conn.close()

        out = run_cli(["daynight", "--db", str(db), "--tz", "UTC"])
        check("Left out 2 incomplete scans" in out, "daynight prints a note naming the 2 left out")
        out = run_cli(["daynight", "--db", str(db), "--tz", "UTC", "--include-broken"])
        check("Left out" not in out, "... and none with --include-broken")
        out = run_cli(["hourly", "3", "--db", str(db), "--tz", "UTC"])
        check("Left out 2 incomplete scans" in out, "hourly prints the same note")

        out = run_cli(["snapshots", "--db", str(db), "--tz", "UTC"])
        lines = out.splitlines()
        marked = [ln for ln in lines if "incomplete: 30% no buyout" in ln]
        check(len(marked) == 2 and all(":30" in ln for ln in marked),
              f"snapshots marks the 2 incomplete scans with their no-buyout share (got {len(marked)})")
        check(any("12 not loaded; AH closed after 40 s" in ln for ln in lines),
              "snapshots shows pending_no_info and closed_after when present")
        check(any(ln.startswith("2 incomplete scans") for ln in lines), "snapshots footer counts them")


def import_fields() -> None:
    print("Scan-health fields on import")
    base = {"kv": 3, "realm": "Realm", "faction": "Alliance", "house": "Alliance", "tz": 0, "auctions": 100,
            "noBuyout": 1, "items": {"3": "1,5,100,100,100,100,100"}}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        conn = store.connect(Path(tmp) / "t.sqlite")
        store.import_snapshot(conn, dict(base, t=1000), "old")
        store.import_snapshot(conn, dict(base, t=2000, pendingNoInfo=7, closedAfter=12), "new")
        store.import_snapshot(conn, dict(base, t=3000, pendingNoInfo=0), "open")
        store.import_snapshot(conn, dict(base, t=4000, pendingNoInfo="x", closedAfter=True), "odd")
        conn.commit()
        got = [tuple(r) for r in conn.execute("SELECT source, pending_no_info, closed_after FROM snapshots ORDER BY ts")]
        check(got == [("old", None, None), ("new", 7, 12), ("open", 0, None), ("odd", None, 0)],
              f"pendingNoInfo/closedAfter stored; absent or invalid -> NULL (got {got})")
        conn.close()

        # a database from before these columns gets them added, empty
        old = Path(tmp) / "old.sqlite"
        raw = sqlite3.connect(old)
        raw.executescript(store.SCHEMA)
        raw.execute("INSERT INTO snapshots(id, ts, realm, auctions, no_buyout, items) VALUES ('a', 1, 'R', 10, 0, 0)")
        raw.commit()
        raw.close()
        conn = store.connect(old)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(snapshots)")}
        row = conn.execute("SELECT pending_no_info, closed_after FROM snapshots").fetchone()
        check({"pending_no_info", "closed_after"} <= cols and tuple(row) == (None, None),
              "connect() adds the columns to an older database")
        conn.close()


def settings(**kw) -> daynight.Settings:
    return daynight.Settings(day_hours=parse_hours("9-18"), night_hours=parse_hours("22-6"), tz=UTC, **kw)


def main() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        conn = store.connect(Path(tmp) / "t.sqlite")
        build(conn, DAYS)
        cfg = settings()
        rep = daynight.analyze(conn, cfg)
        by = {r.key: r for r in rep.items}
        print("Nights:", rep.nights)
        check(len(rep.nights) == DAYS - 1, f"{DAYS - 1} nights have a day on both sides")
        check("1" in by and abs(by["1"].effect + 0.20) < 0.005, f"item 1: -20% at night (got {by['1'].effect:+.3f})")
        check("2" in by and abs(by["2"].effect - 0.25) < 0.005, f"item 2: +25% at night (got {by['2'].effect:+.3f})")
        check("3" in by and abs(by["3"].effect) < 0.005,
              f"item 3: no night effect despite the falling market (got {by['3'].effect:+.3f})")
        check("4" not in by, "thin item (1 listed) skipped")
        check(abs(by["1"].qty_effect - 0.30) < 0.01, f"30% more listed at night (got {by['1'].qty_effect:+.3f})")
        check(rep.trend_per_day is not None and abs(rep.trend_per_day + 0.03) < 0.002,
              f"market trend -3%/day (got {rep.trend_per_day:+.4f})")
        check(by["1"].lower == DAYS - 1 and by["1"].higher == 0, "item 1 cheaper on every night")
        listed = {r.key for r in rep.listed(cfg)}
        check(listed == {"1", "2"}, f"listed: items 1 and 2 only (got {sorted(listed)})")
        check(abs(daynight.sign_test_p(5, 0) - 0.0625) < 1e-9, "sign test p for 5/5 nights = 0.0625")

        # the old pooled comparison would have been fooled: show it still is, so the test means something
        nights = [r for r in conn.execute("SELECT s.ts, p.price FROM (SELECT snapshot_id, p10 AS price FROM prices "
                                          "WHERE key = '3') p JOIN snapshots s ON s.id = p.snapshot_id")]
        night_prices = [p for ts, p in nights if datetime.fromtimestamp(ts, UTC).hour in cfg.night_hours]
        day_prices = [p for ts, p in nights if datetime.fromtimestamp(ts, UTC).hour in cfg.day_hours]
        pooled = math.exp(sum(map(math.log, night_prices)) / len(night_prices)
                          - sum(map(math.log, day_prices)) / len(day_prices)) - 1
        check(pooled < -0.005,f"(pooled comparison would show item 3 at {pooled:+.1%}, the trap this avoids)")
        conn.close()

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        conn = store.connect(Path(tmp) / "t.sqlite")
        build(conn, 2)
        rep = daynight.analyze(conn, settings())
        check(len(rep.nights) == 1 and not rep.items, "with 2 days: 1 night measurable, no item reaches 3 nights")
        conn.close()

    broken_scans()
    import_fields()

    print("\nAll checks passed." if not failures else f"\n{failures} check(s) FAILED.")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
