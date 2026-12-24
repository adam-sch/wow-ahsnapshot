"""Umbral Market importer test: schema, storing, idempotency, item keys and names, histories,
config parsing, the HTTP client's retries, and the import hook. No network: a fake client
answers from the small recorded answers in tests/fixtures/umbral/.

Run: python tests/umbral_test.py
"""

from __future__ import annotations

import contextlib
import gzip
import io
import json
import sqlite3
import sys
import tempfile
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "analyzer"))
from ahsnap import cli, store, sync, umbral  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "umbral"
UPDATED = 1797847200          # publish time of the recorded /items answer
failures = 0


def check(cond: bool, label: str) -> None:
    global failures
    print(f"  [{'ok' if cond else 'FAIL'}] {label}")
    failures += not cond


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeClient:
    """Answers like umbral.Client.get from the fixtures; `updated` moves the publish time."""

    def __init__(self, updated: int = UPDATED):
        self.updated = updated
        self.calls: list[tuple[str, dict]] = []
        self.requests = 0

    def get(self, path: str, **params) -> dict:
        self.calls.append((path, params))
        self.requests += 1
        if path == "/houses":
            d = fixture("houses_us.json")
            for s in d["sets"]:
                s["updated"] = self.updated
            return d
        if path == "/items":
            d = fixture("items_us_A_alliance.json")
            d["ts"] = self.updated
            return d
        if path == "/history":
            return fixture("history_us_110.json")
        if path == "/history/2589":
            return fixture("history_2589_us_110_7d.json")
        raise umbral.UmbralError(f"HTTP 404 for {path}")

    def paths(self, path: str) -> int:
        return sum(1 for p, _ in self.calls if p == path)


def fresh_db(tmp: Path, name: str = "t.sqlite") -> sqlite3.Connection:
    return store.connect(tmp / name)


def test_schema(tmp: Path) -> None:
    print("schema")
    old = tmp / "old.sqlite"
    raw = sqlite3.connect(old)
    raw.executescript(store.SCHEMA)
    raw.execute("INSERT INTO items(key, item_id, name) VALUES ('2589', 2589, 'Linen Cloth')")
    raw.commit()
    raw.close()
    conn = store.connect(old)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    check({"ext_scans", "ext_prices", "ext_hourly", "ext_daily", "ext_sales"} <= tables,
          "an older database gains the ext_* tables")
    indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    check("ext_prices_by_key" in indexes, "ext_prices has its (key, scan_id) index")
    conn.close()
    conn = store.connect(old)   # second connect is a no-op
    check(conn.execute("SELECT name FROM items WHERE key = '2589'").fetchone()[0] == "Linen Cloth",
          "existing rows are kept")
    conn.close()


def test_store_items(tmp: Path) -> None:
    print("storing /items")
    conn = fresh_db(tmp, "items.sqlite")
    conn.execute("INSERT INTO items(key, item_id, name, quality) VALUES ('2589', 2589, 'Linen Cloth (game)', 1)")
    conn.execute("INSERT INTO items(key, item_id) VALUES ('4306', 4306)")   # known key, no name yet
    conn.commit()
    data = fixture("items_us_A_alliance.json")
    r = umbral.store_items(conn, data, "us", "pvp", fetched=UPDATED + 1900)
    check(r.added and r.prices == 5, f"one scan with 5 price rows stored ({r.prices})")
    check(r.scan_id == f"umbral|us|110|{UPDATED}", f"scan id {r.scan_id}")
    scan = conn.execute("SELECT * FROM ext_scans").fetchone()
    check((scan["house"], scan["ruleset"], scan["updated"], scan["items"]) == ("Alliance", "pvp", UPDATED, 5),
          "scan row has house, ruleset, publish time and item count")
    keys = {row[0] for row in conn.execute("SELECT key FROM ext_prices")}
    check(keys == {"2589", "4306", "14047", "727:of the Eagle", "727:of the Bear"},
          f"plain and suffix keys match the game's keys ({sorted(keys)})")
    linen = conn.execute("SELECT minp, mkt, med, qty, n FROM ext_prices WHERE key = '2589'").fetchone()
    check(tuple(linen) == (17, 18, 27, 11186, 345), "Linen Cloth prices stored as given")
    names = dict(conn.execute("SELECT key, name FROM items").fetchall())
    check(names["2589"] == "Linen Cloth (game)", "a name recorded in game is not overwritten")
    check(names["4306"] == "Silk Cloth", "a missing name is filled in")
    check(names["727:of the Bear"] == "Notched Shortsword of the Bear", "suffix items are named like the game")
    row = conn.execute("SELECT item_id, suffix, quality FROM items WHERE key = '727:of the Eagle'").fetchone()
    check(tuple(row) == (727, "of the Eagle", 2), "suffix item row has item ID, suffix and quality")
    check(r.sales == 4, f"one TSM sales row per item ID ({r.sales})")
    s = umbral.sales(conn, "727:of the Bear")
    check(s is not None and s["sold_per_day"] == 22.3 and s["sale_rate"] == 0.433 and s["avg_sale"] == 353,
          "sales() finds a suffix item's values under its item ID")
    check(umbral.sales(conn, "999999") is None, "sales() is None for an unknown item")

    again = umbral.store_items(conn, data, "us", "pvp")
    count = conn.execute("SELECT COUNT(*) FROM ext_prices").fetchone()[0]
    check(not again.added and count == 5, "the same publish time is not stored twice")
    check(conn.execute("SELECT COUNT(*) FROM ext_sales").fetchone()[0] == 4, "no duplicate sales rows")
    check(umbral.liquid_items(conn, "us", 110, 10) == ["14047", "2589", "4306"],
          f"liquid_items: plain stackables by auctions ({umbral.liquid_items(conn, 'us', 110, 10)})")
    conn.close()


def test_fetch_latest(tmp: Path) -> None:
    print("fetch_latest: one /items per house and publish time")
    conn = fresh_db(tmp, "fetch.sqlite")
    specs = umbral.parse_houses("us:A:alliance")
    fake = FakeClient()
    r = umbral.fetch_latest(conn, fake, specs, now=UPDATED + 1900)
    check(r[0].status == "stored" and r[0].house_id == 110, f"first run stores the scan ({r[0].status})")
    check(fake.paths("/houses") == 1 and fake.paths("/items") == 1, "one /houses and one /items request")
    r = umbral.fetch_latest(conn, fake, specs, now=UPDATED + 5500)
    check(r[0].status == "unchanged" and fake.paths("/items") == 1,
          "same publish time: no /items request")
    fake.updated = UPDATED + 3600
    r = umbral.fetch_latest(conn, fake, specs, now=UPDATED + 1900 + 1200)
    check(r[0].status == "too soon" and fake.paths("/items") == 1,
          "newer publish time but asked 20 min ago: waits")
    r = umbral.fetch_latest(conn, fake, specs, now=UPDATED + 1900 + 3600)
    check(r[0].status == "stored" and conn.execute("SELECT COUNT(*) FROM ext_scans").fetchone()[0] == 2,
          "newer publish time an hour later: second scan stored")
    check(len(umbral.series(conn, "2589")) == 2, "series() has one point per stored scan")
    r = umbral.fetch_latest(conn, FakeClient(), umbral.parse_houses("us:C:neutral"), now=UPDATED + 9000)
    check(r[0].status == "empty", "a realm type without auctions is reported, not requested")
    conn.close()


def test_histories(tmp: Path) -> None:
    print("daily and hourly history")
    conn = fresh_db(tmp, "hist.sqlite")
    fake = FakeClient()
    n = umbral.backfill_daily(conn, fake, "us", 110, UPDATED)
    check(n == 5, f"5 item-days stored, the day without listings left out ({n})")
    check(umbral.backfill_daily(conn, fake, "us", 110, UPDATED) is None and fake.paths("/history") == 1,
          "unchanged publish time: daily history not downloaded again")
    other, noon = FakeClient(), 1797847200 // 86400 * 86400 + 12 * 3600
    done = [umbral.refresh_daily(conn, other, "us", 110, noon + h * 3600) for h in (0, 5, 13, 15)]
    check(done == [True, False, False, True] and other.paths("/history") == 2, "the import asks for it once a day, from 02:00 UTC on")
    fake.updated = UPDATED + 3600
    n = umbral.backfill_daily(conn, fake, "us", 110, UPDATED + 3600)
    check(n == 5 and conn.execute("SELECT COUNT(*) FROM ext_daily").fetchone()[0] == 5,
          "a new download replaces days instead of duplicating them")
    rows = umbral.daily(conn, "14047")
    check([r["day"] for r in rows] == ["2026-12-19", "2026-12-20", "2026-12-21"],
          f"days are UTC dates ({[r['day'] for r in rows]})")
    check(rows[1]["mkt"] == 1460 and rows[1]["qty"] == 2990.25, "averaged values are kept (market rounded)")

    umbral.store_items(conn, fixture("items_us_A_alliance.json"), "us", "pvp")
    h = umbral.backfill_hourly(conn, FakeClient(), "us", 110, ["2589"], now=UPDATED + 1900)
    check(h.items == 1 and h.points == 3, f"hourly points stored, except the hour a real scan covers ({h.points})")
    h = umbral.backfill_hourly(conn, FakeClient(), "us", 110, ["2589"], now=UPDATED + 1900)
    check(h.skipped == 1 and h.points == 0, "a recent item history is not downloaded again")
    pts = umbral.series(conn, "2589")
    check([p["origin"] for p in pts] == ["history"] * 3 + ["scan"] and pts[-1]["n"] == 345,
          "series() merges history and scans, oldest first")
    check(all(p["house"] == "Alliance" for p in pts), "history points get the house name")
    prof = umbral.hourly_profile(conn, "2589", field="minp", tz=None)
    check(sum(r.n for r in prof) == 4, "hourly_profile counts every point")
    conn.close()


def test_config(tmp: Path) -> None:
    print("config")
    specs = umbral.parse_houses("us:A:alliance,neutral")
    check([str(s) for s in specs] == ["us:A:alliance", "us:A:neutral"], "a bare faction reuses region and set")
    check(len(umbral.parse_houses("us:A:alliance, eu:b:Horde")) == 2, "several houses, any case")
    for bad in ("us:A", "xx:A:alliance", "us:Z:alliance", "us:A:goblin", "neutral"):
        try:
            umbral.parse_houses(bad)
            check(False, f"{bad!r} is rejected")
        except ValueError:
            check(True, f"{bad!r} is rejected")
    check(umbral.configured_houses({}) == [] and umbral.configured_houses({"umbral": ["nonsense"]}) == [],
          "no or unreadable setting = off")

    saved = sync.CONFIG_PATH
    sync.CONFIG_PATH = tmp / "cfg.json"
    try:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            cli.main(["config", "--db", str(tmp / "cfg.sqlite"), "--umbral", "us:A:alliance,neutral"])
        cfg = json.loads(sync.CONFIG_PATH.read_text())
        check(cfg.get("umbral") == ["us:A:alliance", "us:A:neutral"], "config --umbral stores the houses")
        check("us:A:alliance, us:A:neutral" in out.getvalue(), "config shows them")
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["config", "--db", str(tmp / "cfg.sqlite"), "--umbral", ""])
        check("umbral" not in json.loads(sync.CONFIG_PATH.read_text()), "config --umbral '' turns it off")
    finally:
        sync.CONFIG_PATH = saved


def test_client() -> None:
    print("HTTP client")
    slept: list[float] = []
    clock = [1000.0]

    def sleep(s):
        slept.append(s)
        clock[0] += s

    sent: list[dict] = []
    answers: list = []

    def transport(url, headers, timeout):
        sent.append(dict(headers, url=url))
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    def http_error(code, headers=None):
        return urllib.error.HTTPError("u", code, "x", headers or {}, io.BytesIO(b"nope"))

    c = umbral.Client(transport=transport, sleep=sleep, clock=lambda: clock[0], pause=0.1)
    body = gzip.compress(json.dumps({"ok": 1}).encode())
    answers[:] = [http_error(429, {"Retry-After": "7"}), (200, {"content-encoding": "gzip"}, body)]
    check(c.get("/houses", region="us") == {"ok": 1}, "429 then success: answer decoded from gzip")
    check(7 in slept, f"waited Retry-After seconds ({slept})")
    h = sent[0]
    check(h["User-Agent"].startswith("wow-ahsnapshot") and "@" not in h["User-Agent"],
          "User-Agent names the tool, no e-mail")
    check(h["Accept-Encoding"] == "gzip" and h["url"].endswith("/houses?region=us"), "gzip asked for, URL built")
    slept.clear()
    answers[:] = [(200, {}, b'{"a": 1}'), (200, {}, b'{"b": 2}')]
    c.get("/x")
    c.get("/y")
    check(slept and min(slept) >= 0.4 - 1e-9, f"at least 0.4 s between requests ({slept})")
    answers[:] = [http_error(404)]
    try:
        c.get("/missing")
        check(False, "HTTP 404 raises UmbralError")
    except umbral.UmbralError as exc:
        check("404" in str(exc), "HTTP 404 raises UmbralError")
    answers[:] = [urllib.error.URLError("down")] * 4
    try:
        c.get("/down")
        check(False, "network failure gives up with UmbralError")
    except umbral.UmbralError as exc:
        check("gave up after 4 tries" in str(exc), "network failure retried 4 times, then UmbralError")
    answers[:] = [http_error(429, {"Retry-After": "3600"})]
    try:
        c.get("/slow")
        check(False, "a very long Retry-After is not waited out")
    except umbral.UmbralError:
        check(True, "a very long Retry-After is not waited out")


def test_import_hook(tmp: Path) -> None:
    print("import hook")
    game = tmp / "AHSnapshot.lua"
    game.write_text('AHSnapshotDB = {\n["version"] = 3,\n["snapshots"] = {},\n}\n', encoding="utf-8")
    saved_cfg, saved_client = sync.CONFIG_PATH, umbral.Client
    sync.CONFIG_PATH = tmp / "cfg_import.json"
    sync.CONFIG_PATH.write_text(json.dumps({"umbral": ["us:A:alliance"]}))

    def down(url, headers, timeout):
        raise urllib.error.URLError("network unreachable")

    db = tmp / "import.sqlite"
    try:
        umbral.Client = lambda: saved_client(transport=down, sleep=lambda s: None)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            cli.main(["import", "--db", str(db), "--local-only", "--file", str(game)])
        text = out.getvalue()
        check("Warning: could not fetch Umbral Market prices" in text and "Database now holds" in text,
              "a network failure only warns; the import finishes")

        half = tmp / "half" / "AHSnapshot.lua"
        half.parent.mkdir()
        half.write_text('AHSnapshotDB = {\n["version"] = 3,\n["snapsh', encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            cli.main(["import", "--db", str(db), "--local-only", "--file", str(half)])
        check("Warning: could not read" in out.getvalue() and "Database now holds" in out.getvalue(), "nor does a half-written game file stop it")

        umbral.Client = FakeClient
        with contextlib.redirect_stdout(io.StringIO()) as out:
            cli.main(["import", "--db", str(db), "--local-only", "--file", str(game)])
        conn = store.connect(db)
        check(conn.execute("SELECT COUNT(*) FROM ext_scans").fetchone()[0] == 1, "import fetches the latest scan")
        conn.close()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            cli.main(["history", "--db", str(db), "2589", "--source", "umbral"])
        text = out.getvalue()
        check(umbral.CREDIT in text and "Linen Cloth" in text, "history --source umbral shows prices with the credit")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            cli.main(["history", "--db", str(db), "2589"])
        check("--source umbral" in out.getvalue(), "history points to the source's prices when present")
    finally:
        sync.CONFIG_PATH, umbral.Client = saved_cfg, saved_client


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        test_schema(tmp)
        test_store_items(tmp)
        test_fetch_latest(tmp)
        test_histories(tmp)
        test_config(tmp)
        test_client()
        test_import_hook(tmp)
    print(f"\n{'All checks passed.' if not failures else f'{failures} check(s) FAILED.'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
