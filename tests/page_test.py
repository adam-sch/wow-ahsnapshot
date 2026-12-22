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
import plan_test as world  # noqa: E402
from ahsnap import plan, plan_html, store  # noqa: E402

TZ = plan.PLAN_TZ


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
        start = datetime(2026, 12, 14, 4, 0, tzinfo=TZ)
        conn = world.build(tmp / "a.sqlite", start, 7, world.spike_world, {"12820": 100})
        conn.execute("UPDATE items SET name = 'Item ' || key")
        t = int(datetime(2026, 12, 20, 10, 0, tzinfo=TZ).timestamp())
        store.import_trades(conn, [f"1|{t}|B|12820|10|90000|", f"2|{t + 60}|P|12820|4|12500|3"])
        extras = {"commands": [{"name": "Send", "how": "how", "text": "run \\\\\\\\NAS\\\\x"}],
                  "pcs": [{"name": "PC", "last": t, "addon": "1", "ok": True}]}
        states = {"midday Sunday, with stock": (conn, datetime(2026, 12, 20, 12, 10, tzinfo=TZ), extras),
                  "weekend buying": (conn, datetime(2026, 12, 19, 12, 10, tzinfo=TZ), extras),
                  "midweek": (conn, datetime(2026, 12, 16, 17, 10, tzinfo=TZ), {}),
                  "no data at all": (store.connect(tmp / "b.sqlite"), datetime(2026, 12, 20, 12, 10, tzinfo=TZ), {})}
        for name, (db, at, more) in states.items():
            page = tmp / "page.html"
            page.write_text(plan_html.render(db, plan.make_plan(db, at=at), more), encoding="utf-8")
            r = subprocess.run([chrome, "--headless", "--no-sandbox", "--disable-gpu", "--enable-logging=stderr", "--v=0",
                                "--window-size=900,2000", "--virtual-time-budget=2000", "--dump-dom", page.as_uri()],
                               capture_output=True, text=True, timeout=120)
            errors = [x for x in r.stderr.splitlines() if "CONSOLE" in x and re.search("Uncaught|Error", x)]
            when = re.search(r'<p id="when">(.*?)</p>', r.stdout, re.S)
            ok = not errors and when and len(when.group(1)) > 5 and '<footer>' in r.stdout
            if db is conn:
                timed = re.search(r'<div id="week">(.*?)</header>', r.stdout, re.S)
                ok = ok and timed and timed.group(1).count("<b>") == 7 and "14:30 List" in timed.group(1)
                enough = name != "midweek"          # its prices start two days before: too few for best times
                ok = ok and "<path " in r.stdout and bool(re.search(r'<table class="stack rest">.*?<td data-l="Buy at">', r.stdout, re.S)) == enough and "undefined" not in re.sub(r"<script>.*?</script>", "", r.stdout, flags=re.S)
            print(f"  [{'ok' if ok else 'FAIL'}] page runs without errors: {name}" + ("" if ok else f" {errors[:2]}"))
            failures += not ok
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
