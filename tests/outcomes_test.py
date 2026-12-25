"""Test of what became of your auctions (analyzer/ahsnap/outcomes.py): hand-made addon records, each fate once.

Run: python tests/outcomes_test.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "analyzer"))
from ahsnap import outcomes, store  # noqa: E402

T, HOUR, LIFE = 1_790_000_000, 3600, 30 * 86400
failures = 0


def check(cond: bool, label: str) -> None:
    global failures
    print(f"  [{'ok' if cond else 'FAIL'}] {label}")
    failures += not cond


def post(at, ref, units, price, code, chance):
    return (at, "P", ref, "10", f"{units}|{price}|{code}|{chance}|100|5|100|50")


def result(rows, now=T + 100 * HOUR):
    """The posts after importing these records, twice."""
    with tempfile.TemporaryDirectory() as folder:
        conn = store.connect(Path(folder) / "t.sqlite")
        conn.execute("INSERT INTO items(key, item_id, name) VALUES ('10', 10, 'Dark Rune')")
        lines = [f"{i}|{ts}|{kind}|{ref}|{key}|{info}" for i, (ts, kind, ref, key, info) in enumerate(rows, 1)]
        new = store.import_fates(conn, lines + ["nonsense", "1|x|P|1|10|", "9|5|Z|1|10|"])
        again = store.import_fates(conn, lines)
        out = outcomes.posts(conn, now)
        conn.close()
    assert (new, again) == (len(rows), 0), "records are stored once, others are left out"
    return out


def main() -> int:
    end = T + 2 * HOUR
    seen = (T + 60, "A", "7", "10", f"20|500|0|{end}")
    mail = lambda kind, at, units, seen_at: (seen_at, "M", kind, "n:Dark Rune", f"{units}|0|{at + LIFE - seen_at}")  # noqa: E731

    p = result([post(T, "7", 20, 500, 1, 70), seen, (T + HOUR, "G", "7", "", "")])[0]
    check((p.result, p.sold, p.by, p.chance, p.cheapest) == ("sold", 20, T + HOUR, 70, 100), "gone before its time: sold")
    p = result([post(T, "7", 20, 500, 1, 70), seen, (T + HOUR, "A", "7", "10", "20|500|1|")])[0]
    check(p.result == "sold", "shown as sold in the list")
    p = result([post(T, "7", 20, 500, 1, 70), seen, (T + HOUR, "C", "7", "", ""), (T + HOUR, "G", "7", "", "")])[0]
    check((p.result, p.sold) == ("cancelled", 0), "cancelled is not sold")
    p = result([post(T, "7", 20, 500, 1, 70), seen, (T + HOUR, "G", "7", "", ""), (T + HOUR + 9, "A", "7", "10", "20|500|0|")])[0]
    check(p.result == "not known", "gone from a list that was not whole, and back: not sold")
    check(result([post(T, "7", 20, 500, 1, 70), seen], T + HOUR)[0].result == "up", "still up")
    p = result([post(T, "7", 20, 500, 1, 70), mail("E", end, 20, T + 9 * HOUR)])[0]
    check((p.result, p.sold) == ("expired", 0), "its mail says it ran out")
    p = result([post(T, "7", 20, 500, 1, 70), mail("E", end, 12, T + 9 * HOUR)])[0]
    check((p.result, p.sold) == ("part", 8), "fewer came back than were posted: sold in part")
    p = result([post(T, "7", 20, 500, 1, 70), mail("S", T + HOUR, 20, T + 9 * HOUR)])[0]
    check((p.result, p.by) == ("sold", T + HOUR), "sold unseen: the mail's age gives the time")
    check(result([post(T, "7", 20, 500, 1, 70), mail("E", end + 9 * HOUR, 20, T + 20 * HOUR)])[0].result == "not known", "a mail of another time settles nothing")
    p = result([post(T, "", 20, 500, 1, 70), seen, (T + HOUR, "G", "7", "", "")])[0]
    check((p.auction, p.result) == ("7", "sold"), "a post without a number is found in the list")
    two = result([post(T, "7", 20, 500, 1, 70), post(T + 5, "8", 20, 600, 1, 30), mail("E", end, 20, T + 9 * HOUR)])
    check(sorted(p.result for p in two) == ["expired", "not known"], "one mail settles one post")

    two = result([post(T, "7", 1, 500, 1, 70), (T + 60, "A", "7", "10", f"1|500|0|{end}"), post(T + 5, "8", 1, 600, 1, 30), (T + HOUR, "G", "7", "", ""),
                  mail("S", T + HOUR, 1, T + 9 * HOUR)])
    check([p.result for p in two] == ["sold", "not known"], "the mail of a sale seen in the list settles no other post")
    two = result([post(T, "7", 20, 500, 1, 70), post(T + HOUR, "8", 5, 600, 1, 30), mail("E", end + HOUR, 5, T + 9 * HOUR)])
    check([p.result for p in two] == ["not known", "expired"], "a mail goes to the post it fits best, not to the first")

    rows = result([post(T, "7", 20, 500, 1, 80), seen, (T + HOUR, "G", "7", "", ""), post(T, "8", 5, 900, 1, 20), mail("E", end, 5, T + 9 * HOUR),
                   post(T, "9", 3, 900, 1, "")])
    two_hours = outcomes.by_band(rows, 2)
    check(two_hours == [("high", 1, 1, 0, 0, 0, 80), ("medium", 0, 0, 0, 0, 0, 0), ("low", 1, 0, 0, 1, 0, 20)], "counted by the chance shown; unrated posts are not")
    check(all(row[1] == 0 for row in outcomes.by_band(rows)), "posts for 2 hours are kept apart from those for 8")
    print("FAILED" if failures else "All passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
