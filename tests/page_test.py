"""Opens the dashboard in a real browser and fails on any script error or empty section.

Run: python tests/page_test.py      (skipped where no Chrome or Chromium is found)
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analyzer"))
sys.path.insert(0, str(ROOT / "tests"))
import guide_test  # noqa: E402
import opps_test  # noqa: E402
from ahsnap import market, opps, plan_html, store  # noqa: E402

TZ = market.PLAN_TZ


def browser() -> str | None:
    found = [shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser", "chrome")]
    found += sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome")), reverse=True)
    return next((f for f in [os.environ.get("CHROME")] + found if f), None)


def main() -> int:
    chrome = browser()
    if not chrome:
        print("  [skipped] no Chrome or Chromium on this machine (set CHROME to its path)")
        return 0
    failures = 0
    tmp = Path(tempfile.mkdtemp(prefix="ahs-page-"))
    try:
        guide_test.AT = opps_test.at(22, 23, 40)
        opps.EVENINGS = True                                  # off for the player, but it makes a purchase to draw
        w = guide_test.World(tmp, hours=216)
        conn = w.conn
        w.add("100", opps_test.jump, name="Moonberry", qty=20000, n=200)
        w.add("101", lambda t: 10000, name="Flat Bread", qty=20000, n=200)
        w.add("102", lambda t: 2000, name="Dense Grinding Stone", qty=30000, n=300, days=lambda d: 2400)
        t = int(opps_test.at(22, 10).timestamp())
        store.import_trades(conn, [f"1|{t}|B|101|40|320000|", f"2|{t + 60}|P|101|4|12500|3"])
        extras = {"commands": [{"name": "Send", "how": "how", "text": "run \\\\NAS\\x"}],
                  "pcs": [{"name": "PC", "last": t, "addon": "1", "ok": True}]}
        states = {"something to buy and to list": (conn, opps_test.at(22, 10, 10), extras),
                  "nothing to buy": (conn, opps_test.at(22, 17, 10), extras),
                  "old prices": (conn, opps_test.at(23, 9, 40), {}),
                  "no data at all": (store.connect(tmp / "b.sqlite"), datetime(2026, 12, 20, 12, 10, tzinfo=TZ), {})}
        for name, (db, at, more) in states.items():
            page = tmp / "page.html"
            page.write_text(plan_html.render(db, opps.build(db, at), more), encoding="utf-8")
            r = subprocess.run([chrome, "--headless", "--no-sandbox", "--disable-gpu", "--enable-logging=stderr", "--v=0",
                                "--window-size=900,2000", "--virtual-time-budget=2000", "--dump-dom", page.as_uri()],
                               capture_output=True, text=True, timeout=120)
            errors = [x for x in r.stderr.splitlines() if "CONSOLE" in x and re.search("Uncaught|Error", x)]
            when = re.search(r'<p id="when">(.*?)</p>', r.stdout, re.S)
            ok = not errors and when and len(when.group(1)) > 5 and '<footer>' in r.stdout
            if db is conn:
                shown = re.sub(r"<script>.*?</script>", "", r.stdout, flags=re.S)
                ok = (ok and "<path " in shown and "undefined" not in shown and "NaN" not in shown and 'data-l="Last 7 days"' in shown
                      and 'data-l="Often dips to"' in shown and ("Buy up to" in shown) == name.startswith("something"))
            print(f"  [{'ok' if ok else 'FAIL'}] page runs without errors: {name}" + ("" if ok else f" {errors[:2]}"))
            failures += not ok
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
