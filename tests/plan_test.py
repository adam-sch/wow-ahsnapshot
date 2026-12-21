"""Trading plan test: limits worked out from synthetic hourly and daily prices, buy and list
windows, trading days, sales caps, smelting arithmetic and the CLI. No network.

Run: python tests/plan_test.py
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analyzer"))
from ahsnap import cli, plan, store, sync, umbral  # noqa: E402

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
    Dark Iron Bar 3.80g in the evening; Heavy Thorium ore 0.30g, bar 0.33g; Mageblood 0.70g at weekends, else 1g; others 1g."""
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


def line(p: plan.Plan, key: str) -> plan.Line:
    return next(ln for tp in p.trades for ln in tp.lines if ln.key == key)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ahs-plan-"))
    start = datetime(2026, 12, 14, 4, 0, tzinfo=TZ)          # a Monday, 04:00
    weekend = {"250341": [1.0] * 4 + [0.8, 0.8, 0.8]}           # Mon-Thu 1.00g, then 0.80g
    conn = build(tmp / "a.sqlite", start, 7, spike_world,
                 {"12820": 100, "11370": 900, "11371": 40}, daily=weekend)

    print("trading days")
    check(plan.day_name(datetime(2026, 12, 21, 1, 0, tzinfo=TZ)) == "Sun", "01:00 Monday belongs to Sunday")
    check(plan.day_name(datetime(2026, 12, 21, 4, 0, tzinfo=TZ)) == "Mon", "04:00 Monday starts Monday")

    print("spike trades")
    at = datetime(2026, 12, 20, 9, 10, tzinfo=TZ)              # Sunday 09:10, inside the buy and list hour
    p = plan.make_plan(conn, at=at)
    fw = line(p, "12820")
    check(fw.buy_limit == 10000, "buy limit is the median night and morning price (1.00g)")
    check(fw.list_price == 12500, "list price is 1.25 x the limit when the daily peak is higher (1.25g < 1.60g)")
    check(fw.action == "BUY" and "also list" in fw.reason, "09:00 is both a buy and a list checkpoint")
    check(fw.units == 30, "units capped at 30% of the 100 sold a day")
    dr = line(p, "20520")
    check(dr.action == "SKIP" and "no margin" in dr.reason, "no afternoon spike: no trade")
    p2 = plan.make_plan(conn, at=datetime(2026, 12, 20, 14, 0, tzinfo=TZ))
    check(line(p2, "12820").action == "HOLD", "outside the checkpoint hours: hold")
    check(p2.trades[0].next_buy == "Mon 01:00", "next buy checkpoint is 01:00, shown with its calendar day")

    print("smelting")
    ore, bar = line(p, "11370"), line(p, "11371")
    limit = (0.95 * 38000 - 3000) / 8
    check(ore.buy_limit == int(limit), "ore limit = (0.95 x evening bar price - 0.30g) / 8")
    check(ore.action == "BUY" and ore.units == min(248, 270, 12 * 8),
          "ore bought up to 30% of the bars sold a day, in whole bars of 8 ore")
    check(bar.list_price == int(max(30000 - 1, limit * 8 / 0.95 * 1.02)),
          "bars listed at the cheapest listing less 1c, never under cost after the cut")
    ht = line(p, "248815")
    check(ht.action == "WAIT", "Heavy Thorium ore above its limit (bar 0.33g does not cover 0.30g ore)")

    print("weekend dip")
    mb = line(p, "250341")
    check(mb.buy_limit == int(0.90 * 8000), "limit follows the last 3 days when they are lower than the week")
    check(mb.action == "BUY", "Sunday is a buy day for the weekend dip")
    p3 = plan.make_plan(conn, at=datetime(2026, 12, 17, 9, 10, tzinfo=TZ))
    check(line(p3, "250341").action == "HOLD", "Thursday is not a weekend buy or list day")

    stale = plan.make_plan(conn, at=datetime(2026, 12, 21, 9, 10, tzinfo=TZ))   # newest price is 03:00, 6 h before
    check(line(stale, "12820").action == "WAIT" and "h old" in line(stale, "12820").reason,
          "old prices never give a BUY")

    print("gold and missing data")
    half = plan.make_plan(conn, at=at, gold=60)
    check(line(half, "12820").units == 10, "budgets scale with the bankroll (10 g for Firewater at 60 g)")
    empty = store.connect(tmp / "b.sqlite")
    pe = plan.make_plan(empty, at=at)
    check(all(ln.action == "SKIP" for tp in pe.trades for ln in tp.lines) and len(pe.missing) == len(plan.keys()),
          "no prices: every line is skipped and listed as missing")
    text = plan.render(p)
    check(umbral.CREDIT in text and "Routine" in text and "[speculative]" in text,
          "rendered plan carries the credit line, the routine and the speculative flag")

    print("brief and export")
    brief = plan.render_brief(p)
    check(brief.startswith("AH plan Sun 09:10") and "BUY Winterfall Firewater now 1.00g (max 1.00g) x30" in brief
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
        written = (share / "exports" / "plan.txt").read_text(encoding="utf-8")
        cli._export_plan(empty, tmp / "share2")
    finally:
        sync.load_config = real_load
    check(off and umbral.CREDIT in written and "Routine" in written and not (tmp / "share2").exists()
          and not list((share / "exports").glob("*.tmp")),
          "import writes exports/plan.txt only when plan export is on and there are prices")

    print("cli")
    out = subprocess.run([sys.executable, str(ROOT / "analyzer" / "ahs.py"), "plan", "--db", str(tmp / "a.sqlite"),
                          "--at", "2026-12-20 09:10", "--out", str(tmp / "plan.txt")],
                         capture_output=True, text=True)
    check(out.returncode == 0 and "BUY  Winterfall Firewater" in out.stdout
          and (tmp / "plan.txt").read_text(encoding="utf-8").strip() == out.stdout.strip(),
          "ahs.py plan --at prints the plan and writes --out")
    out = subprocess.run([sys.executable, str(ROOT / "analyzer" / "ahs.py"), "plan", "--db", str(tmp / "b.sqlite")],
                         capture_output=True, text=True)
    check(out.returncode != 0 and "fetch --history" in out.stderr, "no Umbral prices: says how to get them")

    print(f"\n{'FAILED: ' + str(failures) if failures else 'all passed'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
