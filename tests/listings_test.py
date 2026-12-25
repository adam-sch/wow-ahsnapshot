"""Importer test for vendor sell prices and individual listings (addon 0.5.0 fields).

Builds SavedVariables files by hand, imports them into a temporary database, and checks the
items.vendor column, the listings table, re-import idempotency, and that files and databases
from older versions import as before.

Run: python tests/listings_test.py
"""

from __future__ import annotations

import copy
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "analyzer"))
from ahsnap import store  # noqa: E402

REALM, FACTION = "Test Realm", "Horde"
T0 = 1_790_000_000
HOUR = 3600

failures = 0


def check(cond: bool, label: str) -> None:
    global failures
    print(f"  [{'ok' if cond else 'FAIL'}] {label}")
    failures += not cond


def lua(value) -> str:
    """Write a Python value as a Lua table constructor, the way WoW writes SavedVariables."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(value, list):
        return "{\n" + "".join(f"{lua(v)}, -- [{i}]\n" for i, v in enumerate(value, 1)) + "}"
    return "{\n" + "".join(f'["{k}"] = {lua(v)},\n' for k, v in value.items()) + "}"


def write_file(path: Path, data: dict) -> Path:
    path.write_text("\nAHSnapshotDB = " + lua(data) + "\n", encoding="utf-8")
    return path


def snapshot(t: int, items: dict, listings: dict | None = None) -> dict:
    snap = {"kv": 3, "t": t, "tz": 3600, "realm": REALM, "faction": FACTION, "house": FACTION,
            "auctions": 100, "noBuyout": 2, "seconds": 3, "items": items}
    if listings is not None:
        snap["listings"] = listings
    return snap


def new_format() -> dict:
    """A 0.5.0 game file: vendor prices in items, listings in each snapshot."""
    return {
        "version": 3,
        "settings": {"autoScan": True, "maxSnapshots": 30},
        "items": {
            "13965": {"n": "Blackhand's Breadth", "q": 3, "v": 25000},
            "14344": {"n": "Large Brilliant Shard", "q": 3, "v": 0},       # vendors pay nothing
            "13926": {"n": "Golden Pearl", "q": 2},                         # vendor price unknown
            "15216:of the Bear": {"n": "Ornate Mithril Boots of the Bear", "q": 2, "v": 12345},
            "7910": {"n": "Star Ruby", "q": 2, "v": 1500},
            "4500": {"v": 700},                                             # vendor price, no name yet
        },
        "snapshots": [
            snapshot(T0, {
                "13965": "3,3,1180000,1180000,1180000,1250000,1400000",
                "7910": "2,2,5000,5000,5000,5000,5000",
                "14344": "3,4,30000,30000,30000,30000,31000",
                "13926": "8,8,80000,80000,82000,85000,99000",
                "15216:of the Bear": "1,1,300000,300000,300000,300000,300000",
            }, {
                "13965": "1180000:2,1250000:3,1400000:0",
                "7910": "5000:,5000:",                  # time left unknown
                "15216:of the Bear": "300000:1",
                "424242": "9000:1",                     # no price row in this snapshot: skipped
                "13926": "80000:1,oops:2",              # malformed: skipped as a whole
            }),
            snapshot(T0 + HOUR, {
                "13965": "2,2,1250000,1250000,1250000,1250000,1400000",
            }, {
                "13965": "1250000:2,1400000:3",
            }),
            snapshot(T0 + 2 * HOUR, {"7910": "1,1,5000,5000,5000,5000,5000"}, {}),  # empty listings table
        ],
    }


def strip_new_fields(data: dict) -> dict:
    """The same file as addon 0.4.0 would have written it."""
    old = copy.deepcopy(data)
    for info in old["items"].values():
        info.pop("v", None)
    old["items"] = {k: v for k, v in old["items"].items() if v}
    for snap in old["snapshots"]:
        snap.pop("listings", None)
    return old


def rows(conn: sqlite3.Connection, sql: str, *args) -> list[tuple]:
    return sorted(tuple(r) for r in conn.execute(sql, args))


def sid(t: int) -> str:
    return f"{REALM}|{FACTION}|{t}"


def main() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        data = new_format()
        new_file = write_file(tmp / "new.lua", data)
        old_file = write_file(tmp / "old.lua", strip_new_fields(data))

        print("New-format file:")
        conn = store.connect(tmp / "new.sqlite")
        r = store.import_file(conn, new_file)
        check(r.imported == 3 and r.prices == 7, f"3 snapshots and 7 price rows imported (got {r.imported}, {r.prices})")
        vendor = dict(conn.execute("SELECT key, vendor FROM items").fetchall())
        check(vendor.get("13965") == 25000 and vendor.get("15216:of the Bear") == 12345, "vendor price stored per key")
        check(vendor.get("14344") == 0, "vendor price 0 stored as 0, not NULL")
        check("13926" in vendor and vendor["13926"] is None, "unknown vendor price stored as NULL")
        check(tuple(conn.execute("SELECT name, vendor FROM items WHERE key = '4500'").fetchone()) == (None, 700),
              "vendor price imported for an item with no name yet")

        got = rows(conn, "SELECT key, price, band FROM listings WHERE snapshot_id = ?", sid(T0))
        check(got == [("13965", 1180000, 2), ("13965", 1250000, 3), ("13965", 1400000, 0),
                      ("15216:of the Bear", 300000, 1), ("7910", 5000, None), ("7910", 5000, None)],
              "listings stored one row per auction, empty band as NULL")
        check(not rows(conn, "SELECT * FROM listings WHERE key IN ('424242', '13926')"),
              "listings without a price row, or malformed, are skipped")
        check(rows(conn, "SELECT key, price, band FROM listings WHERE snapshot_id = ?", sid(T0 + HOUR))
              == [("13965", 1250000, 2), ("13965", 1400000, 3)], "second snapshot's listings stored under its id")
        check(not rows(conn, "SELECT * FROM listings WHERE snapshot_id = ?", sid(T0 + 2 * HOUR)),
              "empty listings table imports nothing")
        check(conn.execute("SELECT items FROM snapshots WHERE id = ?", (sid(T0),)).fetchone()[0] == 5,
              "snapshot item count still counts price rows")
        listed = conn.execute("SELECT l.key, COUNT(*), p.auctions FROM listings l JOIN prices p"
                              " ON p.snapshot_id = l.snapshot_id AND p.key = l.key GROUP BY l.snapshot_id, l.key")
        check(all(n == auctions for _, n, auctions in listed), "listing count matches the summary's auction count")

        print("Re-import:")
        before = {t: rows(conn, f"SELECT * FROM {t}") for t in ("snapshots", "items", "prices", "listings")}
        r = store.import_file(conn, new_file)
        check(r.imported == 0 and r.skipped == 3 and r.prices == 0, "re-import skips every snapshot")
        check(all(rows(conn, f"SELECT * FROM {t}") == v for t, v in before.items()),
              "re-import changes no table (no duplicate listings)")
        r = store.import_file(conn, old_file)
        check(r.skipped == 3 and dict(conn.execute("SELECT key, vendor FROM items").fetchall()) == vendor,
              "a file without vendor prices keeps the stored ones")
        conn.close()

        print("Old-format file:")
        old = store.connect(tmp / "old.sqlite")
        r = store.import_file(old, old_file)
        check(r.imported == 3 and r.prices == 7, "0.4.0 file imports every snapshot and price row")
        check(not rows(old, "SELECT * FROM listings"), "no listings from a file without them")
        check(all(v is None for _, v in rows(old, "SELECT key, vendor FROM items")), "vendor is NULL for every item")
        conn = sqlite3.connect(tmp / "new.sqlite")
        check(rows(old, "SELECT * FROM prices") == rows(conn, "SELECT * FROM prices"),
              "prices identical with and without the new fields")
        cols = "id, ts, tz_offset, realm, faction, auctions, no_buyout, items, realm_raw, house, house_src"
        check(rows(old, f"SELECT {cols} FROM snapshots") == rows(conn, f"SELECT {cols} FROM snapshots"),
              "snapshots identical with and without the new fields")
        check(rows(old, "SELECT key, item_id, suffix, name, quality FROM items")
              == rows(conn, "SELECT key, item_id, suffix, name, quality FROM items WHERE key != '4500'"),
              "item names identical with and without the new fields")
        conn.close()
        old.close()

        print("Database from an older analyzer:")
        path = tmp / "older.sqlite"
        raw = sqlite3.connect(path)
        raw.executescript("""
            CREATE TABLE items (key TEXT PRIMARY KEY, item_id INTEGER NOT NULL, suffix TEXT, name TEXT, quality INTEGER);
            INSERT INTO items VALUES ('13965', 13965, NULL, 'Blackhand''s Breadth', 3);
        """)
        raw.commit()
        raw.close()
        conn = store.connect(path)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(items)")]
        check("vendor" in cols, "connect adds items.vendor to an older database")
        check(tuple(conn.execute("SELECT key, name, vendor FROM items").fetchone())
              == ("13965", "Blackhand's Breadth", None), "existing item kept, vendor NULL")
        r = store.import_file(conn, new_file)
        check(r.imported == 3 and conn.execute("SELECT vendor FROM items WHERE key = '13965'").fetchone()[0] == 25000
              and conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0] == 8,
              "upgraded database imports vendor prices and listings")
        conn.close()
        conn = store.connect(path)
        check([r[1] for r in conn.execute("PRAGMA table_info(items)")].count("vendor") == 1,
              "connecting again adds nothing")
        conn.close()

        print("Listing strings:")
        check(store.parse_listings("5000:,6000:3") == [(5000, None), (6000, 3)], "parses prices and bands")
        bad = ["", "5000", "5000:5", "-1:2", "0:1", "abc:1", "5000:1,", "5000:1:2", "²:1", None, 5000]
        check(all(store.parse_listings(x) is None for x in bad), "rejects malformed text")

    print("\nAll checks passed." if not failures else f"\n{failures} check(s) FAILED.")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
