"""Deal finder test: hand-built price history with known deals, price drops and junk.

Part 1 runs the original cases with every restriction off (--loose), which must behave exactly
as the finder did before the restrictions. Part 2 runs them with the default restrictions:
first the original hourly data, then the same cases spread over several days. Part 3 has one
case per restriction (see ahsnap/deals.py). Part 4 covers incomplete ("broken") scans and the
stricter test for a cleared listing.

Run: python tests/deals_test.py
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "analyzer"))
from ahsnap import deals, store  # noqa: E402

G = 10000  # copper per gold
S = 100    # copper per silver
REALM, FACTION = "Test Realm", "Alliance"
T0 = 1_790_000_000
HOUR = 3600
DAY = 86400
DAY0 = 1_790_121_600 + HOUR     # 01:00 UTC, so a 6-hour step gives 4 snapshots per day
HAIRCUT = deals.Settings().thin_resale

failures = 0


def check(cond: bool, label: str) -> None:
    global failures
    print(f"  [{'ok' if cond else 'FAIL'}] {label}")
    failures += not cond


def add_snapshot(conn, ts: int, rows: dict[str, tuple], tz: int | None = 0, auctions: int = 0,
                 no_buyout: int = 0) -> str:
    sid = f"{REALM}|{FACTION}|{ts}"
    conn.execute("INSERT INTO snapshots(id, ts, tz_offset, realm, faction, auctions, no_buyout, items, source)"
                 " VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'test')", (sid, ts, tz, REALM, FACTION, auctions, no_buyout))
    for key, (q, mn, p10, p25, p50) in rows.items():
        mx = p50 if q == 1 else p50 * 2         # one unit: its only listing is also the dearest
        conn.execute("INSERT INTO prices VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (sid, key, q, q, mn, p10, p25, p50, mx))
    return sid


def build(conn, history: dict[str, list[tuple | None]], names: dict[str, str], start: int = T0,
          step: int = HOUR) -> list[str]:
    """history: key -> per snapshot (quantity, min, p10, p25, p50) or None if not listed.
    Each row's auctions equal its quantity."""
    n = max(len(v) for v in history.values())
    sids = [add_snapshot(conn, start + i * step, {k: v[i] for k, v in history.items() if i < len(v) and v[i]})
            for i in range(n)]
    add_items(conn, names)
    conn.commit()
    return sids


def add_items(conn, names: dict[str, str]) -> None:
    for key, name in names.items():
        conn.execute("INSERT INTO items(key, item_id, name) VALUES (?, ?, ?)", (key, int(key.split(":")[0]), name))


def item_columns(conn) -> set[str]:
    return {r[1] for r in conn.execute("PRAGMA table_info(items)")}


def ensure_extras(conn) -> None:
    """The vendor column and listings table (R7, R8), created here so the test doesn't depend on store.py."""
    conn.execute("CREATE TABLE IF NOT EXISTS listings (snapshot_id TEXT NOT NULL, key TEXT NOT NULL,"
                 " price INTEGER NOT NULL, band INTEGER)")
    if "vendor" not in item_columns(conn):
        conn.execute("ALTER TABLE items ADD COLUMN vendor INTEGER")


def drop_extras(conn) -> None:
    """A database without the vendor column and listings table."""
    conn.execute("DROP TABLE IF EXISTS listings")
    if "vendor" in item_columns(conn):
        try:
            conn.execute("ALTER TABLE items DROP COLUMN vendor")
        except sqlite3.OperationalError:     # SQLite before 3.35
            pass
    conn.commit()


def steady(q, price, n=8):
    return [(q, price, price, price, price)] * n


def wobble(q, price, n):
    """Like steady, but the quantity listed changes between scans, as it does for real stackables."""
    return [(q + i % 3, price, price, price, price) for i in range(n)]


def one(price):
    """A single listing."""
    return (1, price, price, price, price)


def same_deal(a: deals.Deal | None, b: deals.Deal | None) -> bool:
    return (a is not None and b is not None and
            (a.usual, a.resale, a.profit, a.units, a.buy_at) == (b.usual, b.resale, b.profit, b.units, b.buy_at))


def check_stackables_unchanged(found: dict, loose: dict, skip=()) -> None:
    stack = [k for k, d in loose.items() if not d.thin and k not in skip]
    check(bool(stack) and all(same_deal(found.get(k), loose[k]) for k in stack),
          f"stackables {sorted(stack)}: same deals as --loose")


def original_cases(n: int) -> dict[str, list]:
    """The original cases with n earlier snapshots. n = 8 is the original data."""
    return {
        # 1. real deal: 20 listed at ~100g; now 25-50% of them at 40g, the rest still 100g
        "1": steady(20, 100 * G, n) + [(20, 40 * G, 40 * G, 40 * G, 100 * G)],
        # 2. single item, usually 50g, one listed at 10g
        "2": steady(1, 50 * G, n) + [one(10 * G)],
        # 3. market drop: everything listed is now cheap (more than half the units)
        "3": steady(30, 20 * G, n) + [(30, 8 * G, 8 * G, 8 * G, 8 * G)],
        # 4. jumpy item (troll listings): usual price meaningless
        "4": [one(p * G) for p in (5, 900, 4, 1000, 6, 800, 5, 950, 5, 900, 4, 1000)[:n]] + [one(1 * G)],
        # 5. stale: already cheap in the previous snapshot
        "5": steady(1, 60 * G, n - 1) + [one(20 * G)] * 2,
        # 6. too little history
        "6": [None] * (n - 3) + steady(1, 70 * G, 3) + [one(5 * G)],
        # 7. deal, but the next listing up is 85g, under the usual 100g: resale capped there
        "7": steady(10, 100 * G, n) + [(10, 60 * G, 60 * G, 85 * G, 85 * G)],
        # 8. tiny profit (under 1g)
        "8": steady(1, 1 * G, n) + [one(2000)],
    }


def part1_and_2a(tmp: Path) -> None:
    print("Part 1: original cases with the restrictions off (--loose)")
    conn = store.connect(tmp / "original.sqlite")
    drop_extras(conn)                       # also checks the finder copes without R7/R8 data
    history = original_cases(8)
    names = {k: f"Item {k}" for k in history}
    build(conn, history, names)
    check(deals._vendor(conn) == {} and not deals._listings(conn, ["x"]),
          "no vendor column or listings table: nothing to load")

    cfg = deals.loose()
    found = {d.key: d for d in deals.find_deals(conn, cfg)}
    print("  Deals:", sorted(found))
    check("1" in found, "partial undercut on a stacked item is flagged")
    d = found.get("1")
    if d:
        check(d.units == 5 and d.buy_at == 40 * G, f"at least 5 units (25%) at <= 40g (got {d.units} at {d.buy_at})")
        check(abs(d.profit - 5 * (95 * G - 40 * G)) < 1, "profit lower bound = 5 x (100g - 5% - 40g)")
        check(d.method == "median" and d.evidence == "8 obs", f"loose evidence is the plain count (got {d.evidence!r})")
    check("2" in found and abs(found["2"].profit - (47.5 * G - 10 * G)) < 1, "single cheap item flagged")
    check("3" not in found, "whole-market price drop is not a deal")
    check("4" not in found, "jumpy item skipped")
    check("5" not in found, "stale cheap listing hidden by default")
    check("6" not in found, "item with too little history skipped")
    d7 = found.get("7")
    check(d7 is not None and d7.resale == 85 * G, "resale capped at the next listing up (85g, not 100g)")
    check("8" not in found, "profit under 1g skipped")

    found_all = {d.key: d for d in deals.find_deals(conn, deals.loose(deals.Settings(include_stale=True)))}
    check("5" in found_all and found_all["5"].cheap_for == 1, "--all shows the stale listing, cheap for 1")

    print("Part 2a: the same hourly data with the default restrictions")
    # Changed on purpose: the single listing of 2 is one unchanged row repeated, so R1 counts it as
    # one observation. Stackables (1, 3, 7) keep the original rule, so 1 and 7 are still flagged.
    tally = deals.Tally()
    defaults = {d.key: d for d in deals.find_deals(conn, deals.Settings(), tally=tally)}
    check(sorted(defaults) == ["1", "7"], f"stacked deals 1 and 7 flagged (got {sorted(defaults)})")
    check_stackables_unchanged(defaults, found)
    check(tally.cast == {"repeats-only": 1} and tally.kept == 2,
          f"deal 2 cast out as repeats-only (got {dict(tally.cast)})")
    check(tally.line().startswith("Cast out 1 of the 3 deals --loose finds: 1 repeats-only"),
          f"tally line: {tally.line()!r}")

    # Thin by key type: random-suffix keys are thin at a median of 6 units listed or fewer (the
    # most auctions the addon records listings for), plain item IDs at 3. With 5 units listed,
    # the suffix key is thin (its unchanged row counts once) and the plain ID a stackable deal.
    five = store.connect(tmp / "five.sqlite")
    history5 = {k: steady(5, 100 * G, 8) + [(5, 40 * G, 40 * G, 40 * G, 100 * G)] for k in ("9", "8:of the Bear")}
    build(five, history5, {k: f"Item {k}" for k in history5})
    check((deals.Settings().thin_qty, deals.Settings().thin_qty_suffix) == (3, 6), "thin at 3 (plain) and 6 (suffix)")
    tally5 = deals.Tally()
    got5 = {d.key: d for d in deals.find_deals(five, deals.Settings(), tally=tally5)}
    check(sorted(got5) == ["9"] and not got5["9"].thin and got5["9"].method == "median",
          f"5 units listed: the plain ID is a stackable deal (got {sorted(got5)})")
    check(tally5.cast == {"repeats-only": 1}, f"... the suffix key is thin, cast out as repeats-only (got {dict(tally5.cast)})")
    got5 = {d.key: d for d in deals.find_deals(five, deals.Settings(thin_qty=6))}
    check(sorted(got5) == [], "with --thin 6 the plain ID is thin too")
    got5 = {d.key: d for d in deals.find_deals(five, deals.Settings(thin_qty_suffix=3))}
    check(sorted(got5) == ["8:of the Bear", "9"], "with --thin-suffix 3 both are stackable deals")
    five.close()

    # backtest: add a follow-up snapshot where deal 1 was bought and deal 2 is still there
    add_snapshot(conn, T0 + len(history["1"]) * HOUR, {
        "1": (14, 100 * G, 100 * G, 100 * G, 100 * G), "2": one(10 * G),
        "7": (10, 100 * G, 100 * G, 100 * G, 100 * G)})
    conn.commit()
    bt = deals.backtest(conn, deals.loose())
    print(f"  Backtest (loose): {bt}")
    check(bt.deals >= 3, "backtest replays the deal snapshot")
    check(bt.gone >= 2, "deals 1 and 7 counted as gone")
    check(bt.still >= 1, "deal 2 counted as still there")
    conn.close()


def part2b(tmp: Path) -> None:
    print("Part 2b: the original cases over 3 days (4 snapshots a day), default restrictions")
    conn = store.connect(tmp / "spread.sqlite")
    drop_extras(conn)
    n = 12
    history = original_cases(n)
    # Stackables' quantities change between scans in real data
    history["1"] = wobble(20, 100 * G, n) + [(20, 40 * G, 40 * G, 40 * G, 100 * G)]
    history["3"] = wobble(30, 20 * G, n) + [(30, 8 * G, 8 * G, 8 * G, 8 * G)]
    history["5"] = wobble(10, 60 * G, n - 1) + [(10, 20 * G, 20 * G, 20 * G, 60 * G), (11, 20 * G, 20 * G, 20 * G, 60 * G)]
    history["7"] = wobble(10, 100 * G, n) + [(10, 60 * G, 60 * G, 85 * G, 85 * G)]
    names = {k: f"Item {k}" for k in history}
    build(conn, history, names, start=DAY0, step=6 * HOUR)

    cfg = deals.Settings()
    found = {d.key: d for d in deals.find_deals(conn, cfg)}
    loose = {d.key: d for d in deals.find_deals(conn, deals.loose())}
    print("  Deals:", sorted(found))
    d = found.get("1")
    check(d is not None and d.units == 5 and d.buy_at == 40 * G and abs(d.profit - 5 * (95 * G - 40 * G)) < 1,
          "stacked item: partial undercut flagged, same units and profit as before")
    check(d is not None and d.method == "median" and d.evidence == "12 obs",
          f"stacked item: original usual price from every earlier scan (got {d and d.evidence!r})")
    check_stackables_unchanged(found, loose)
    # changed: one unchanged 50g listing in every scan is a single observation (R1)
    check("2" not in found, "single listing repeated unchanged is not a deal any more (R1)")
    check("3" not in found, "whole-market price drop is not a deal")
    # changed: R4 takes the lower quartile of each day's cheapest price (4g), steady from day to day,
    # so 1g is a deal; thin items relist at 85% of that (haircut)
    d4 = found.get("4")
    check(d4 is not None and d4.method == "low" and d4.usual == 4 * G and d4.resale == 4 * G * HAIRCUT,
          f"jumpy thin item: flagged at the conservative 4g usual price (R4), resale 3.40g (got {d4 and d4.resale})")
    check(d4 is not None and d4.cleared == 0,
          "a single listing replaced by a dearer one isn't a sale: auctions didn't fall (R5)")
    check("5" not in found, "stale cheap listing hidden by default")
    check("6" not in found, "item with too little history skipped")
    d7 = found.get("7")
    check(d7 is not None and d7.resale == 85 * G, "resale capped at the next listing up (85g, not 100g)")
    check("8" not in found, "profit under 1g skipped")
    found_all = {d.key: d for d in deals.find_deals(conn, deals.Settings(include_stale=True))}
    check("5" in found_all and found_all["5"].cheap_for == 1, "--all shows the stale listing, cheap for 1")

    add_snapshot(conn, DAY0 + n * 6 * HOUR + HOUR, {
        "1": (14, 100 * G, 100 * G, 100 * G, 100 * G), "2": one(10 * G),
        "7": (10, 100 * G, 100 * G, 100 * G, 100 * G)})
    conn.commit()
    bt = deals.backtest(conn, cfg)
    print(f"  Backtest: {bt}")
    # changed: deal 2 is no longer flagged, so nothing is "still there"; 4 is delisted (gone)
    check(bt.deals == 3 and bt.gone == 3 and bt.delisted == 1, "deals 1, 4 and 7 replayed and all gone")
    conn.close()


def part3(tmp: Path) -> None:
    print("Part 3: one case per restriction (16 earlier snapshots over 4 days)")
    conn = store.connect(tmp / "restrictions.sqlite")
    ensure_extras(conn)
    n = 16

    def alternate(prices):
        """A single listing every other scan, gone by the next one: it cleared."""
        out = []
        for p in prices:
            out += [one(p), None]
        return out

    gear = alternate([50 * G, 52 * G, 48 * G, 55 * G, 51 * G, 53 * G, 49 * G, 54 * G])
    sibling = alternate([int(x * G) for x in (10, 10.4, 9.6, 11, 10.2, 10.6, 9.8, 10.8)])
    owl = [30 * G, None] + [p * G for p in range(100, 86, -1)]
    cheap = [50 * G - i * 5 * S for i in range(n)]       # R8 item: cheapest listing, about to expire
    dear = [60 * G + i * S for i in range(n)]            # ... and a dearer one with >12 h left
    troll = [int(x * G) if x else None for x in (10, 0, 10.4, 0, 100, 0, 0, 0, 10.2, 0, 10.6, 0, 9.8, 0, 10.8, 0)]
    history = {
        # R1: one 200g listing that sits unsold in every scan; a normal 30g listing now
        "101": steady(1, 200 * G, n) + [one(30 * G)],
        # R1/R2: the inflated gear pattern from the real data: two ~20g listings that went quickly,
        # then 280g and 250g asks sitting for days; a normal 24g listing now
        "102": [one(20 * G), None, None, None, one(22 * G), None] + steady(1, 280 * G, 5) + [one(250 * G)]
               + [(2, 250 * G, 250 * G, 250 * G, 280 * G)] * 2 + [one(242 * G), one(197 * G), one(24 * G)],
        # R4/R5: real gear deal: 48-55g listings that cleared every time; 15g now
        "103": gear + [one(15 * G)],
        # R5: a seller lowering one listing scan after scan: nothing ever cleared
        "104": [one((60 - i) * G) for i in range(n)] + [one(15 * G)],
        # stackable at 10g with one troll day (only a 100g listing); 6g now
        "105": [(10 + i % 3, 10 * G, 10 * G, 11 * G, 12 * G) if not 4 <= i < 8 else
                (one(100 * G) if i == 4 else None) for i in range(n)] + [(12, 6 * G, 6 * G, 6 * G, 10 * G)],
        # R7: stackable at 1g; 40s now, and a vendor pays 50s
        "106": wobble(20, 1 * G, n) + [(20, 40 * S, 40 * S, 40 * S, 1 * G)],
        # R8: two listings per scan; the 60g one (>12 h left) vanishes within 6 h every time,
        # the ~50g cheapest one (<30 min left) may simply have expired
        "107": [(2, c, c, c, d) for c, d in zip(cheap, dear)] + [one(20 * G)],
        # R4: thin item whose cheapest price differs from day to day (30g, 50g, 52g, 54g); 34g now
        "109": alternate([30 * G, 31 * G, 50 * G, 51 * G, 52 * G, 53 * G, 54 * G, 55 * G]) + [one(34 * G)],
        # R9: only 81-91g asks in the last 14 days, but 20g and 25g listings 3 weeks ago (added below); 50g now
        "110": [one((81 + i * 7 % 11) * G) for i in range(n)] + [one(50 * G)],
        # R3: thin item at ~10g with one troll day (a single 100g listing); 3g now
        "111": [None if p is None else one(p) for p in troll] + [one(3 * G)],
        # R6: three suffixes of item 9000 usually ~10g (not listed now), and the Owl one at 87-100g
        # with one 30g listing that cleared; the Owl one at 25g now
        "9000:of the Bear": sibling, "9000:of the Eagle": sibling, "9000:of the Monkey": sibling,
        "9000:of the Owl": [None if p is None else one(p) for p in owl] + [one(25 * G)],
        # R0: plain IDs of random-suffix items pool suffixes whose names hadn't loaded: 9000 has
        # suffixes in the scans, 9100 only in the items table; both look like a stackable deal now
        "9000": wobble(10, 5 * G, n) + [(10, 2 * G, 2 * G, 2 * G, 5 * G)],
        "9100": wobble(10, 5 * G, n) + [(10, 2 * G, 2 * G, 2 * G, 5 * G)],
    }
    names = {k: f"Item {k}" for k in history}
    sids = build(conn, history, names, start=DAY0, step=6 * HOUR)
    add_items(conn, {"9100:of the Fox": "Item 9100 of the Fox"})
    for days_before, price in ((20, 20 * G), (18, 25 * G)):            # R9: the older 110 listings
        add_snapshot(conn, DAY0 - days_before * DAY, {"110": one(price)})
    conn.execute("UPDATE items SET vendor = 50 * 100 WHERE key = '106'")
    conn.execute("UPDATE items SET vendor = 1 * 10000 WHERE key = '103'")
    rows = [(sids[i], "107", c, 1) for i, c in enumerate(cheap)] + [(sids[i], "107", d, 4) for i, d in enumerate(dear)]
    rows.append((sids[n], "107", 20 * G, 4))
    conn.executemany("INSERT INTO listings(snapshot_id, key, price, band) VALUES (?, ?, ?, ?)", rows)
    conn.commit()

    cfg = deals.Settings()
    tally = deals.Tally()
    found = {d.key: d for d in deals.find_deals(conn, cfg, tally=tally)}
    loose = {d.key: d for d in deals.find_deals(conn, deals.loose())}
    print("  Deals:", sorted(found), "| loose:", sorted(loose))
    print("  " + tally.line())

    check("9000" in loose and "9000" not in found and "9100" in loose and "9100" not in found
          and tally.cast["pooled key"] == 2, "R0: plain IDs of random-suffix items are skipped (pooled key)")
    check_stackables_unchanged(found, loose, skip=("9000", "9100"))

    check("101" in loose and "101" not in found and tally.cast["repeats-only"] >= 1,
          "R1: an inflated listing repeated across scans is cast out (repeats-only)")
    check("102" in loose and "102" not in found, "R1/R2: the inflated gear pattern from the real data is cast out")

    d = found.get("103")
    check(d is not None and d.method == "low" and d.cleared == 8 and d.thin,
          f"R4/R5: real gear deal with cleared listings is kept (got {d and d.evidence!r})")
    if d:
        check(d.usual == 48.75 * G, "R4: usual = lower quartile of the per-day cheapest prices (48, 49, 50, 51g -> 48.75g)")
        check(d.resale == 48.75 * G * HAIRCUT and abs(d.profit - (48.75 * G * HAIRCUT * 0.95 - 15 * G)) < 1,
              "haircut: thin items relist at 85% of the usual price, and profit follows")
    marked = {d.key: d for d in deals.find_deals(conn, deals.Settings(vendor=True))}
    check(marked["103"].vendor == 1 * G and not marked["103"].vendor_safe,
          "R7: vendor price below the buy price is not vendor-safe")
    full = {d.key: d for d in deals.find_deals(conn, deals.Settings(thin_resale=1.0))}
    check(full.get("103") is not None and full["103"].resale == 48.75 * G, "--thin-resale 1 turns the haircut off")

    d = found.get("104")
    check(d is not None and d.cleared == 0, "R5: a thin item with no cleared listing is kept by default, 0 clr")
    strict_tally = deals.Tally()
    strict = {d.key for d in deals.find_deals(conn, deals.Settings(require_cleared=True), tally=strict_tally)}
    check("104" not in strict and strict_tally.cast["unproven resale"] >= 1,
          "R5: --require-cleared casts it out (unproven resale)")

    d = found.get("111")
    check(d is not None and d.trimmed == 1 and "-1 high" in d.evidence and abs(d.usual - 9.9 * G) < 1,
          f"R3: the troll day is left out and the thin item stays a deal (got {d and d.evidence!r})")
    untrimmed = {d.key for d in deals.find_deals(conn, deals.Settings(trim_ratio=None))}
    check("111" not in untrimmed, "R3: without trimming, the one troll day makes it look jumpy")

    check("110" in loose and "110" not in found and tally.cast["30-day usual"] >= 1,
          "R9: the 30-day look-back shows the 20-25g sales, so 50g is no deal (30-day usual)")
    short = {d.key: d for d in deals.find_deals(conn, deals.Settings(thin_history_seconds=None))}
    check("110" in short and short["110"].usual == 81 * G, "R9: with 14 days only, the 81g asks set the usual price")

    d = marked.get("106")
    check(d is not None and d.vendor == 50 * S and d.vendor_safe and d.evidence.endswith("vendor"),
          f"R7: deal at or below the vendor price is vendor-safe (got {d and d.evidence!r})")
    check(all(d.vendor is None and "vendor" not in d.evidence for d in found.values()),
          "R7: off by default, since a vendor price in the data does not mean a vendor buys the item")

    d = found.get("107")
    check(d is not None and d.method == "sold" and d.sold_early == 16 and d.sell_rate == 0.5,
          f"R8: 16 listings sold early, the 16 near expiry not counted (got {d and d.evidence!r})")
    if d:
        check(abs(d.usual - (60 * G + 7.5 * S)) < 1 and d.resale == d.usual * HAIRCUT,
              "R8: usual = median sold-early price (60g 07s 50c), relisted at 85%")
    no_listings = {d.key for d in deals.find_deals(conn, deals.Settings(listings=False, require_cleared=True))}
    check("107" not in no_listings, "R8 overrides R5: without listings the same item is unproven")

    check("109" in loose and "109" not in found and tally.cast["thin-item usual"] >= 1,
          "R4: thin item only a deal against the median is cast out (thin-item usual)")

    owl = "9000:of the Owl"
    check(owl in loose and owl not in found and tally.cast["suffix family"] >= 1,
          "R6: suffix far above its family with no cleared support is cast out (suffix family)")
    no_family = {d.key: d for d in deals.find_deals(conn, deals.Settings(family_ratio=None))}
    check(owl in no_family and no_family[owl].resale == 72.75 * G * HAIRCUT and no_family[owl].cleared == 1,
          "R6: without it, the Owl suffix is a deal at its own 72.75g usual price, 1 clr")
    capped = {d.key for d in deals.find_deals(conn, deals.Settings(family_ratio=None, cap_cleared=True))}
    check(owl not in capped, "R5: --cap-cleared caps its resale at the 30g cleared price: no profit left")
    check(not any(k.startswith("9000:of the") and k != owl for k in found), "siblings not listed now: no deals")

    # deals_at still works on its own, without a prepared Market (no vendor or listing data then)
    snaps = next(iter(deals._load(conn, None, None, None).values()))
    rws = deals._rows(conn, [s["id"] for s in snaps])
    alone = {d.key for d in deals.deals_at(len(snaps) - 1, snaps, rws, names, cfg)}
    check("103" in alone and "9100" in alone and "9000" not in alone,
          "deals_at without a Market: same rules, without the database's extra data")

    # local days use the snapshot's UTC offset (R2)
    m = deals.Market([{"id": "a", "ts": DAY0, "tz_offset": -8 * HOUR}, {"id": "b", "ts": DAY0, "tz_offset": None}],
                     {"a": {}, "b": {}})
    check(m.day == [(DAY0 - 8 * HOUR) // 86400, DAY0 // 86400], "local day = ts + tz_offset (or ts if unknown)")

    # R8 matching: two listings at one price and one left: the one nearer expiry is taken as gone
    m = deals.Market([{"id": "a", "ts": DAY0}, {"id": "b", "ts": DAY0 + 6 * HOUR}],
                     {"a": {"k": (2, 5, 5, 5, 5)}, "b": {"k": (1, 5, 5, 5, 5)}},
                     listings={"k": {"a": [(5, 3), (5, 1)], "b": [(5, 3)]}})
    check(m.listing_pairs("k", cfg.expiry_gaps, cfg.max_no_buyout) == [(0, 1, [], 1, 2)],
          "R8: same-price listings matched as a multiset")

    # backtest with the restrictions: add a follow-up 1 h later
    add_snapshot(conn, DAY0 + n * 6 * HOUR + HOUR, {"103": one(15 * G), "106": (20, 1 * G, 1 * G, 1 * G, 1 * G)})
    conn.commit()
    bt_tally = deals.Tally()
    bt = deals.backtest(conn, cfg, tally=bt_tally)
    print(f"  Backtest: {bt}")
    check(bt.deals == len(found) and bt.still == 1 and bt.gone == len(found) - 1,
          "backtest: 103 still there, the other deals gone")
    check(bt_tally.cast == tally.cast, "backtest tally matches the deal finder's for the same snapshot")
    conn.close()


def part4(tmp: Path) -> None:
    print("Part 4: broken scans and cleared listings")
    # A cleared listing needs the item gone, or fewer auctions and a cheapest price over 2% higher
    snaps = [{"id": c, "ts": DAY0 + i * 6 * HOUR} for i, c in enumerate("abc")]
    rows = {"a": {"tick": (2, 482999, 482999, 482999, 482999, 2), "rise": (2, 100000, 100000, 100000, 100000, 2),
                  "repriced": (1, 100000, 100000, 100000, 100000, 1)},
            "b": {"tick": (1, 483000, 483000, 483000, 483000, 1), "rise": (1, 103000, 103000, 103000, 103000, 1),
                  "repriced": (1, 110000, 110000, 110000, 110000, 1)},
            "c": {}}
    m = deals.Market(snaps, rows)
    cfg = deals.Settings()
    check(not m.clears("tick", cfg)[0][0], "price up by one copper is not a sale (48.2999g -> 48.3000g)")
    check(m.clears("rise", cfg)[0][0], "fewer auctions and the price up 3%: the cheapest listing sold")
    check(not m.clears("repriced", cfg)[0][0], "same auctions at a higher price: repriced, not sold")

    conn = store.connect(tmp / "broken.sqlite")
    n = 12
    # 201: a thin item whose single listing is lowered by 1g every scan; it never sold
    # 202: a 30g listing that vanishes and is relisted at the same price over and over
    history = {"201": [one((40 - i) * G) for i in range(n)] + [one(10 * G)],
               "202": [one(30 * G) if i % 2 == 0 else None for i in range(n)] + [one(10 * G)]}
    build(conn, history, {"201": "Item 201", "202": "Item 202"}, start=DAY0, step=6 * HOUR)
    # an incomplete scan 3 h after the 6th one: 80% of auctions without a buyout, and 201 missing
    add_snapshot(conn, DAY0 + 5 * 6 * HOUR + 3 * HOUR, {}, auctions=1000, no_buyout=800)
    conn.commit()

    found = {d.key: d for d in deals.find_deals(conn, cfg)}
    print("  Deals:", {k: d.evidence for k, d in found.items()})
    d = found.get("201")
    check(d is not None and d.cleared == 0, "a broken next scan missing the item is looked past: not a sale")
    d = {d.key: d for d in deals.find_deals(conn, deals.Settings(max_no_buyout=None))}.get("201")
    check(d is not None and d.cleared == 1, "... while with --broken 0 it counts as one")
    d = found.get("202")
    check(d is not None and d.cleared == 1,
          f"a listing relisted at the same price within 48 h didn't sell: only the last counts (got {d and d.cleared})")
    d = {d.key: d for d in deals.find_deals(conn, deals.Settings(relist_seconds=None))}.get("202")
    check(d is not None and d.cleared == 6, "... without the relist check all 6 count")

    check(deals.broken_scans(conn, 0.05) == [], "newest scan complete: no warning")
    target = DAY0 + n * 6 * HOUR
    add_snapshot(conn, target + 20 * 60, {}, auctions=1000, no_buyout=800)      # broken, everything missing
    conn.commit()
    check(deals.broken_scans(conn, 0.05) == [(REALM, "", 0.8)], "broken newest scan: warning with 80% no buyout")
    add_snapshot(conn, target + HOUR, {"201": one(10 * G)})                    # 201 still there, 202 bought
    conn.commit()
    bt = deals.backtest(conn, cfg)
    print(f"  Backtest: {bt}")
    check(bt.deals == 2 and bt.still == 1 and bt.gone == 1, "backtest looks past the broken scan: 201 still there")
    bt = deals.backtest(conn, deals.loose())
    check(bt.deals == 2 and bt.still == 0 and bt.gone == 2, "--loose takes the broken scan as next: both gone")
    conn.close()


def part5(tmp: Path) -> None:
    print("Part 5: recent cheap sightings (R10), the other listing (R11) and suffix premiums (R6)")
    conn = store.connect(tmp / "part5.sqlite")
    n = 16

    def alternate(prices):
        out = []
        for p in prices:
            out += [one(p), None]
        return out

    gear = alternate([50 * G, 52 * G, 48 * G, 55 * G, 51 * G, 53 * G, 49 * G, 54 * G])
    recent, older = list(gear), list(gear)
    recent[13] = one(15 * G)        # a 15g listing 18 h ago, gone by the next scan
    older[5] = one(15 * G)          # ... and one 66 h ago
    history = {"301": recent + [one(15 * G)], "302": older + [one(15 * G)],
               "303": gear + [(2, 15 * G, 15 * G, 15 * G, 15 * G)]}
    # R6: six items with six suffixes each; "of Healing" lists at twice the others' 10g, so its
    # premium is 2. 7001's Healing suffix asks ~60g and sells for 18g now.
    suffixes = ("of Healing", "of the Bear", "of the Eagle", "of the Monkey", "of the Owl", "of the Tiger")
    for base in range(7001, 7007):
        for sfx in suffixes:
            if (base, sfx) != (7001, "of Healing"):
                price = 20 * G if sfx == "of Healing" else 10 * G
                history[f"{base}:{sfx}"] = [one(price) if i % 4 == 0 else None for i in range(n)]
    history["7001:of Healing"] = [one((58 + i % 5) * G) for i in range(n)] + [one(18 * G)]
    names = {k: f"Item {k}" for k in history}
    sids = build(conn, history, names, start=DAY0, step=6 * HOUR)
    # 303 now: two units, the dearer one at 40g (above the 34.1g buy-below price)
    conn.execute("UPDATE prices SET max = ? WHERE snapshot_id = ? AND key = '303'", (40 * G, sids[n]))
    conn.commit()

    tally = deals.Tally()
    found = {d.key: d for d in deals.find_deals(conn, deals.Settings(), tally=tally)}
    loose = {d.key: d for d in deals.find_deals(conn, deals.loose())}
    print("  Deals:", sorted(found), "| loose:", sorted(loose))
    print("  " + tally.line())

    check("301" in loose and "301" not in found and tally.cast["cheap in last 48 h"] == 1,
          "R10: as cheap 18 h ago (a scan in between was not): cast out (cheap in last 48 h)")
    check("302" in found, "R10: as cheap 66 h ago only: still a deal")
    off = {d.key for d in deals.find_deals(conn, deals.Settings(thin_stale_seconds=None))}
    check("301" in off, "R10: --thin-stale 0 keeps it")
    every = {d.key for d in deals.find_deals(conn, deals.Settings(include_stale=True))}
    check("301" in every, "R10: --all keeps it too")

    d = found.get("303")
    check(d is not None and d.resale == 40 * G,
          f"R11: two units listed: relist at the other one (40g), under 85% of the usual 48.75g, with no "
          f"further haircut (got {d and d.resale / G:.2f}g)")
    d = {d.key: d for d in deals.find_deals(conn, deals.Settings(next_max=False))}.get("303")
    check(d is not None and d.resale == 48.75 * G * HAIRCUT, "R11 off: resale at the usual 48.75g")
    check(loose.get("303") is not None and loose["303"].resale == loose["303"].usual, "--loose: the usual price")
    conn.execute("UPDATE prices SET max = ? WHERE snapshot_id = ? AND key = '303'", (45 * G, sids[n]))
    conn.commit()
    d = {d.key: d for d in deals.find_deals(conn, deals.Settings())}.get("303")
    check(d is not None and d.resale == 48.75 * G * HAIRCUT, "R11: the other one at 45g is above 85% of usual: haircut")

    healing = "7001:of Healing"
    d = found.get(healing)
    check(d is not None and d.method == "family" and d.family_ref == 20 * G and d.usual == 30 * G,
          f"R6: capped at 1.5 x 10g x premium 2 = 30g, and 18g is a deal (got {d and d.evidence!r})")
    flat = {d.key for d in deals.find_deals(conn, deals.Settings(premium_min_items=7))}
    check(healing not in flat, "R6: with no premium (too few items) the cap is 15g and 18g is no deal")
    refs, premium = deals._Window(deals.Market(*_market_parts(conn)), n, deals.Settings(), names).suffix_refs(
        deals.Settings())
    check(premium.get("of Healing") == 2.0 and premium.get("of the Bear") == 1.0 and len(refs) == 6,
          f"R6: premiums from the history: Healing 2.0, Bear 1.0 (got {premium})")
    conn.close()


def _market_parts(conn) -> tuple:
    snaps = next(iter(deals._load(conn, None, None, None).values()))
    return snaps, deals._rows(conn, [s["id"] for s in snaps])


def main() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        part1_and_2a(Path(tmp))
        part2b(Path(tmp))
        part3(Path(tmp))
        part4(Path(tmp))
        part5(Path(tmp))
    print("\nAll checks passed." if not failures else f"\n{failures} check(s) FAILED.")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
