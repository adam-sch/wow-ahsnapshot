"""Auctionator import test: hand-built Auctionator.lua files in the game's on-disk format.

Builds the CBOR parts the way Auctionator saves them (Lua strings as CBOR byte strings,
binary inside Lua string literals), plus a realm kept as a plain Lua table, and checks
the decoded daily prices, item keys, merging and the market index.

Run: python tests/auctionator_test.py
"""

from __future__ import annotations

import shutil
import struct
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "analyzer"))
from ahsnap import auctionator, store  # noqa: E402

failures = 0


def check(cond: bool, label: str) -> None:
    global failures
    print(f"  [{'ok' if cond else 'FAIL'}] {label}")
    failures += not cond


# --------------------------------------------------------------------------- building test files

def _head(major: int, n: int) -> bytes:
    if n < 24:
        return bytes([major << 5 | n])
    for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
        if n < 1 << (8 * size):
            return bytes([major << 5 | info]) + n.to_bytes(size, "big")
    raise ValueError(n)


def cbor(v) -> bytes:
    if isinstance(v, bool):
        return b"\xf5" if v else b"\xf4"
    if isinstance(v, int):
        return _head(0, v) if v >= 0 else _head(1, -1 - v)
    if isinstance(v, float):
        return b"\xfb" + struct.pack(">d", v)
    if isinstance(v, str):  # WoW writes Lua strings as byte strings
        raw = v.encode("utf-8")
        return _head(2, len(raw)) + raw
    if isinstance(v, list):
        return _head(4, len(v)) + b"".join(cbor(x) for x in v)
    if isinstance(v, dict):
        return _head(5, len(v)) + b"".join(cbor(k) + cbor(x) for k, x in v.items())
    raise TypeError(v)


def lua_bytes(b: bytes) -> str:
    """A Lua string literal holding these bytes, escaped the way WoW writes SavedVariables."""
    out = []
    for c in b:
        if c == 0x22:
            out.append('\\"')
        elif c == 0x5C:
            out.append("\\\\")
        elif c == 0x0A:
            out.append("\\n")
        elif c == 0x0D:
            out.append("\\r")
        elif c == 0:
            out.append("\\0")
        else:
            out.append(chr(c))
    return '"' + "".join(out) + '"'


def day_no(d: date) -> str:
    return str((d - auctionator.DAY_ZERO).days)


def write_file(path: Path, serialized: dict[str, dict], plain_lua: str = "") -> None:
    parts = []
    for realm, items in serialized.items():
        # Auctionator splits a realm into parts of ~10000 items; use two parts here
        keys = list(items)
        half = {k: items[k] for k in keys[: len(keys) // 2]}, {k: items[k] for k in keys[len(keys) // 2:]}
        parts.append(f'["{realm}"] = {{\n{lua_bytes(cbor(half[0]))}, -- [1]\n'
                     f'{lua_bytes(cbor(half[1]))}, -- [2]\n["serialized"] = true,\n}},')
    text = "\nAUCTIONATOR_PRICE_DATABASE = {\n[\"__dbversion\"] = 8,\n" + "\n".join(parts) + plain_lua + "\n}\n"
    path.write_bytes(text.encode("latin-1"))


D1, D2, D3 = date(2026, 12, 3), date(2026, 12, 4), date(2026, 12, 5)


def record(prices: dict[date, tuple[int, int | None, int | None]]) -> dict:
    """{day: (high, low or None, available or None)} -> Auctionator's price record."""
    h = {day_no(d): hi for d, (hi, lo, av) in prices.items()}
    lo = {day_no(d): lo for d, (hi, lo, av) in prices.items() if lo is not None}
    av = {day_no(d): av for d, (hi, lo, av) in prices.items() if av is not None}
    return {"m": max(h.values()), "h": h, "l": lo or [], "a": av or []}


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="ahs-auctionator-"))
    try:
        suffix_lua = tmp / "Suffixes.lua"
        suffix_lua.write_text("Auctionator.Utilities.SuffixBonusIDs = {\n[12722] = 7, --of the Bear\n"
                              "[12721] = 51, --of the Monkey\n}\n", encoding="utf-8")
        suffixes = auctionator.suffix_names([suffix_lua])
        check(suffixes == {7: "of the Bear", 51: "of the Monkey"}, "suffix names read from Auctionator's table")

        # 40 ordinary items at 100s..., all 10% cheaper on D2; one with a quote, a newline and a NUL in its CBOR
        items = {str(1000 + i): record({D1: (10000 + i * 100, None, 5), D2: (9000 + i * 90, 8800 + i * 90, 7)})
                 for i in range(40)}
        items["10"] = record({D1: (0x0A22, 0x5C00, 0x0D)})            # bytes that need escaping
        items["15216"] = record({D1: (99999, None, 3)})                # merged plain key of suffix gear
        items["gr:15216:7"] = record({D1: (50000, 45000, 2)})
        items["gr:15216:51"] = record({D1: (80000, None, 1)})
        items["gr:15216:99"] = record({D1: (70000, None, 1)})           # suffix missing from the table
        items["p:39"] = record({D1: (123, None, 1)})                    # battle pet: no equivalent key
        plain = ('\n["PvP Horde"] = {\n["2589"] = {\n["m"] = 50,\n["h"] = {\n["%s"] = 60,\n},\n'
                 '["l"] = {\n["%s"] = 40,\n},\n["a"] = {\n},\n},\n},' % (day_no(D1), day_no(D1)))
        path = tmp / "Auctionator.lua"
        write_file(path, {"PvP Alliance": items}, plain)

        data = auctionator.read_file(path)
        check(set(data) == {"PvP Alliance", "PvP Horde"}, "serialized and plain realms both read")
        check(len(data["PvP Alliance"]) == len(items), "both CBOR parts decoded")
        check(data["PvP Alliance"]["10"]["h"][day_no(D1)] == 0x0A22, "escaped bytes survive")

        conn = store.connect(tmp / "db.sqlite")
        r = auctionator.import_file(conn, path, suffixes)
        rows = {(x["faction"], x["key"], x["day"]): tuple(x)[4:] for x in conn.execute("SELECT * FROM daily_prices")}
        check(rows[("Alliance", "1000", D1.isoformat())] == (10000, 10000, 5), "low defaults to high when absent")
        check(rows[("Alliance", "1000", D2.isoformat())] == (8800, 9000, 7), "low, high and units read")
        check(rows[("Alliance", "15216:of the Bear", D1.isoformat())] == (45000, 50000, 2), "suffix gear keyed by name")
        check(("Alliance", "15216:#99", D1.isoformat()) in rows and r.unresolved_suffixes == 1,
              "unknown suffix kept with its number and reported")
        check(("Alliance", "15216", D1.isoformat()) not in rows, "merged plain key of suffix gear dropped")
        check(not any(k[1].startswith("p:") for k in rows), "battle pets skipped")
        check(rows[("Horde", "2589", D1.isoformat())] == (40, 60, None), "plain-table realm imported")
        check(conn.execute("SELECT suffix FROM items WHERE key = '15216:of the Bear'").fetchone()[0] == "of the Bear",
              "new item keys registered")

        n = conn.execute("SELECT COUNT(*) FROM daily_prices").fetchone()[0]
        r = auctionator.import_file(conn, path, suffixes)
        check(r.rows == 0 and conn.execute("SELECT COUNT(*) FROM daily_prices").fetchone()[0] == n,
              "importing the same file again adds nothing")

        # A second PC saw a lower low and a higher high on D1, and a new day D3
        other = {"1000": record({D1: (12000, 9500, 9), D3: (8000, None, 4)})}
        path2 = tmp / "other.lua"
        write_file(path2, {"PvP Alliance": other})
        auctionator.import_file(conn, path2, suffixes)
        got = conn.execute("SELECT low, high, available FROM daily_prices WHERE key = '1000' AND day = ?",
                           (D1.isoformat(),)).fetchone()
        check(tuple(got) == (9500, 12000, 9), "files from several PCs merge: lowest low, highest high")
        check(conn.execute("SELECT COUNT(*) FROM daily_prices WHERE key = '1000'").fetchone()[0] == 3,
              "new day from the other PC added")

        # Realm alias: Auctionator's "PvP" label analyzed as the named realm
        store.set_realm_alias(conn, "PvP", "Realm")
        days = auctionator.item_days(conn, "1000", realm="Realm", faction="Alliance")
        check([d["day"] for d in days] == [D1.isoformat(), D2.isoformat(), D3.isoformat()],
              "realm alias applies to daily prices")

        idx = {d.day: d for d in auctionator.market_index(conn, faction="Alliance", min_items=20)}
        check(idx[D1.isoformat()].index == 1.0 and abs(idx[D2.isoformat()].change - (8800 / 10000 - 1)) < 0.01,
              "market index measures the day-to-day change")
        check(idx[D3.isoformat()].index is None, "day with too few shared items left unmeasured")

        # Shared folder: imports each file once, again when it changes
        share = tmp / "share"
        (share / auctionator.SOURCE_DIR).mkdir(parents=True)
        shutil.copy(path, share / auctionator.SOURCE_DIR / "PC-A_ACCT_2026-12-05.lua")
        (share / auctionator.SOURCE_DIR / "PC-B_ACCT_2026-12-05.lua").write_bytes(b"AUCTIONATOR_PRICE_DATABASE = {")
        fresh = store.connect(tmp / "fresh.sqlite")
        results, errors = auctionator.import_folder(fresh, share, suffixes)
        check(len(results) == 1 and len(errors) == 1, "folder import reads good files, reports broken ones")
        results, errors = auctionator.import_folder(fresh, share, suffixes)
        check(not results and len(errors) == 1, "unchanged file not read again, broken one retried")
        conn.close()
        fresh.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if failures:
        raise SystemExit(f"{failures} checks failed")
    print("\nAll checks passed.")


if __name__ == "__main__":
    main()
