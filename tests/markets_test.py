"""Market separation test: auction houses, realm aliases and upgrading an old database.

Addon versions before 0.4 recorded only the player's faction, so a visit to a goblin
(neutral) auction house was stored as a faction snapshot. This checks that such snapshots
are recognised by their size, that snapshots the addon tagged itself are left alone, that
realm aliases merge realm names, and that a database from an older analyzer is upgraded.

Run: python tests/markets_test.py
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "analyzer"))
from ahsnap import deals, store  # noqa: E402

T0 = 1_790_000_000
HOUR = 3600
failures = 0


def check(cond: bool, label: str) -> None:
    global failures
    print(f"  [{'ok' if cond else 'FAIL'}] {label}")
    failures += not cond


def snap(t: int, auctions: int, realm: str = "Realm", house: str | None = None, price: int = 10000) -> dict:
    s = {"kv": 3, "t": t, "tz": 0, "realm": realm, "faction": "Alliance", "auctions": auctions,
         "noBuyout": 0, "items": {"2589": f"5,{auctions // 1000},{price},{price},{price},{price},{price}"}}
    if house:
        s["house"] = house
    return s


def houses(conn) -> dict[int, tuple[str, str]]:
    return {r["ts"]: (r["house"], r["house_src"]) for r in conn.execute("SELECT ts, house, house_src FROM snapshots")}


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="ahs-markets-"))

    # ------------------------------------------------------------ size-based guess for old snapshots
    conn = store.connect(tmp / "a.sqlite")
    sizes = [240_000, 250_000, 45_000, 245_000, 235_000, 42_000, 260_000]
    for i, n in enumerate(sizes):
        store.import_snapshot(conn, snap(T0 + i * HOUR, n, price=14000 if n < 100_000 else 10000), "test")
    store.import_snapshot(conn, snap(T0 + 7 * HOUR, 50_000, house="Alliance"), "test")   # tagged in game
    store.import_snapshot(conn, snap(T0 + 8 * HOUR, 230_000, house="Neutral"), "test")   # tagged in game
    conn.commit()
    store.infer_houses(conn)
    h = houses(conn)
    check(h[T0 + 2 * HOUR] == ("Neutral", "guess") and h[T0 + 5 * HOUR] == ("Neutral", "guess"),
          "small untagged snapshots judged Neutral")
    check(all(h[T0 + i * HOUR] == ("Alliance", "faction") for i in (0, 1, 3, 4, 6)),
          "full-size untagged snapshots stay with the player's faction")
    check(h[T0 + 7 * HOUR] == ("Alliance", "addon") and h[T0 + 8 * HOUR] == ("Neutral", "addon"),
          "houses the addon recorded are never second-guessed")

    found = deals.find_deals(conn, deals.Settings(min_seen=1, discount=0.0, min_profit=0, max_spread=None))
    markets = {(d.realm, d.faction) for d in found}
    check(all(m[1] in ("Alliance", "Neutral") for m in markets), "deal finder groups by auction house")
    loaded = deals._load(conn, None, None, None)
    check(len(loaded[("Realm", "Neutral")]) == 3 and len(loaded[("Realm", "Alliance")]) == 6,
          "Neutral snapshots form their own market")

    lone = store.connect(tmp / "lone.sqlite")
    store.import_snapshot(lone, snap(T0, 240_000), "test")
    store.import_snapshot(lone, snap(T0 + HOUR, 40_000), "test")
    lone.commit()
    store.infer_houses(lone)
    check(houses(lone)[T0 + HOUR] == ("Alliance", "faction"), "no guess without enough snapshots around it")
    lone.close()

    # ------------------------------------------------------------ realm aliases
    store.import_snapshot(conn, snap(T0 + 30 * HOUR, 240_000, realm=""), "test")
    conn.commit()
    realms = {r[0] for r in conn.execute("SELECT DISTINCT realm FROM snapshots")}
    check(realms == {"Realm", "?"}, "empty realm name recorded as '?'")
    store.set_realm_alias(conn, "?", "Realm")
    realms = {r[0] for r in conn.execute("SELECT DISTINCT realm FROM snapshots")}
    check(realms == {"Realm"}, "alias merges '?' into the named realm")
    store.import_snapshot(conn, snap(T0 + 31 * HOUR, 240_000, realm=""), "test")
    conn.commit()
    check(conn.execute("SELECT realm FROM snapshots WHERE ts = ?", (T0 + 31 * HOUR,)).fetchone()[0] == "Realm",
          "alias applies to snapshots imported later")
    check(conn.execute("SELECT id FROM snapshots WHERE ts = ?", (T0 + 31 * HOUR,)).fetchone()[0]
          == f"?|Alliance|{T0 + 31 * HOUR}", "snapshot ids keep the recorded realm, so dedup still works")
    store.set_realm_alias(conn, "?", None)
    check(conn.execute("SELECT COUNT(*) FROM snapshots WHERE realm = '?'").fetchone()[0] == 2, "alias removed")
    conn.close()

    # ------------------------------------------------------------ upgrade an old database
    old_path = tmp / "old.sqlite"
    old = sqlite3.connect(old_path)
    old.executescript("""
        CREATE TABLE snapshots (id TEXT PRIMARY KEY, ts INTEGER NOT NULL, tz_offset INTEGER, realm TEXT NOT NULL,
            faction TEXT, auctions INTEGER, no_buyout INTEGER, items INTEGER, source TEXT);
        CREATE TABLE items (key TEXT PRIMARY KEY, item_id INTEGER NOT NULL, suffix TEXT, name TEXT, quality INTEGER);
        CREATE TABLE prices (snapshot_id TEXT NOT NULL, key TEXT NOT NULL, auctions INTEGER NOT NULL,
            quantity INTEGER NOT NULL, min INTEGER NOT NULL, p10 INTEGER NOT NULL, p25 INTEGER NOT NULL,
            p50 INTEGER NOT NULL, max INTEGER NOT NULL, PRIMARY KEY (snapshot_id, key));
    """)
    for i, n in enumerate(sizes):
        old.execute("INSERT INTO snapshots VALUES (?, ?, 0, 'Realm', 'Alliance', ?, 0, 1, 'old')",
                    (f"Realm|Alliance|{T0 + i * HOUR}", T0 + i * HOUR, n))
    old.commit()
    old.close()
    up = store.connect(old_path)
    h = houses(up)
    check(h[T0 + 2 * HOUR] == ("Neutral", "guess") and h[T0] == ("Alliance", "faction"),
          "old database upgraded and its snapshots judged")
    check(up.execute("SELECT COUNT(*) FROM snapshots WHERE realm_raw = 'Realm'").fetchone()[0] == len(sizes),
          "old database keeps its realm names")
    up.close()

    if failures:
        raise SystemExit(f"{failures} checks failed")
    print("\nAll checks passed.")


if __name__ == "__main__":
    main()
