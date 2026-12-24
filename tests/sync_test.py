"""End-to-end test of multi-PC syncing: two simulated gaming PCs push to a shared
folder, and the analysis PC imports from it.

    python tests/sync_test.py      (needs `pip install lupa` for the addon simulation)
"""

from __future__ import annotations

import gzip
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analyzer"))
from ahsnap import store, sync  # noqa: E402


def make_pc(tmp: Path, name: str, seed: int) -> Path:
    """Run the addon simulation as one PC; returns its SavedVariables file."""
    sv = tmp / name / "WTF" / "Account" / "ACCT" / "SavedVariables" / "AHSnapshot.lua"
    subprocess.run([sys.executable, str(ROOT / "tests" / "addon_sim.py"), "--lua", "lua51",
                    "--seed", str(seed), "--days", "2", "--out", str(sv)],
                   check=True, capture_output=True)
    return sv


def table(conn: sqlite3.Connection, sql: str):
    return sorted(tuple(r) for r in conn.execute(sql))


# listings in stored order (cheapest first within a key), and every known vendor price
LISTINGS = "SELECT snapshot_id, key, group_concat(price || ':' || IFNULL(band, ''), ',') FROM " \
           "(SELECT * FROM listings ORDER BY rowid) GROUP BY snapshot_id, key"
VENDOR = "SELECT key, vendor FROM items WHERE vendor IS NOT NULL"


def main() -> None:
    checks = []
    tmp = Path(tempfile.mkdtemp(prefix="ahs-sync-"))
    try:
        share = tmp / "share"
        share.mkdir()
        pc_a, pc_b = make_pc(tmp, "pc-a", 11), make_pc(tmp, "pc-b", 12)
        ids_a = {store.snapshot_id(x) for x in store.read_game_file(pc_a).snapshots}
        ids_b = {store.snapshot_id(x) for x in store.read_game_file(pc_b).snapshots}
        n_a, n_b = len(ids_a), len(ids_b)
        overlap = len(ids_a & ids_b)  # same realm, faction and second = the same snapshot
        total = len(ids_a | ids_b)

        r = sync.push_file(pc_a, share, machine="PC-A")
        checks.append(("PC-A pushes all its snapshots", r.written == n_a))
        r = sync.push_file(pc_a, share, machine="PC-A")
        checks.append(("pushing again copies nothing", r.written == 0 and r.already_there == n_a))
        r = sync.push_file(pc_b, share, machine="PC-B")
        checks.append(("PC-B pushes its snapshots alongside", r.written == n_b - overlap))
        checks.append((f"identical snapshots from both PCs stored once ({overlap} here)",
                       r.already_there == overlap and overlap > 0))
        files = list(share.glob("*" + sync.SUFFIX))
        checks.append(("one file per snapshot, no leftovers", len(files) == total
                       and not list(share.glob("*.tmp"))))

        # a half-copied temp file from another PC must be ignored; a corrupt file reported and retried
        (share / "Testrealm_Horde_1.json.gz.PC-C.tmp").write_bytes(b"partial")
        bad = share / "Testrealm_Horde_2.json.gz"
        bad.write_bytes(b"not gzip")

        conn = store.connect(tmp / "analysis.sqlite")
        r = sync.import_folder(conn, share)
        checks.append(("analysis PC imports both PCs' snapshots", r.imported == total))
        checks.append(("corrupt file reported, not recorded", len(r.errors) == 1))
        saved = store.backup(conn, tmp / "backup")
        again = store.backup(conn, tmp / "backup")
        with gzip.open(saved) as f:
            (tmp / "restored.sqlite").write_bytes(f.read())
        back = store.connect(tmp / "restored.sqlite")
        checks.append(("one backup a day, and it can be restored", again is None and [p.name for p in (tmp / "backup").iterdir()] == [saved.name]
                       and back.execute("SELECT COUNT(*) FROM prices").fetchone()[0] == conn.execute("SELECT COUNT(*) FROM prices").fetchone()[0]
                       and not list(tmp.glob("*.copy"))))
        r = sync.import_folder(conn, share)
        checks.append(("re-import adds nothing, retries the corrupt file",
                       r.imported == 0 and r.new_files == 1 and len(r.errors) == 1))
        bad.unlink()

        r = store.import_file(conn, pc_a)
        checks.append(("importing PC-A's game file too creates no duplicates", r.imported == 0 and r.skipped == n_a))

        # Folder import must give exactly the same data as importing the game files directly.
        direct = store.connect(tmp / "direct.sqlite")
        store.import_file(direct, pc_a)
        store.import_file(direct, pc_b)
        same_prices = table(conn, "SELECT * FROM prices") == table(direct, "SELECT * FROM prices")
        same_items = table(conn, "SELECT key, item_id, suffix, name, quality FROM items") == \
            table(direct, "SELECT key, item_id, suffix, name, quality FROM items")
        checks.append(("folder import == direct import (prices)", same_prices))
        checks.append(("folder import == direct import (item names)", same_items))
        n_listings = conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0]
        n_vendor = conn.execute("SELECT COUNT(*) FROM items WHERE vendor IS NOT NULL").fetchone()[0]
        checks.append((f"folder import == direct import (listings: {n_listings}, vendor prices: {n_vendor})",
                       n_listings > 0 and n_vendor > 0
                       and table(conn, LISTINGS) == table(direct, LISTINGS)
                       and table(conn, VENDOR) == table(direct, VENDOR)))
        checks.append(("source records which PC sent it",
                       conn.execute("SELECT COUNT(*) FROM snapshots WHERE source LIKE 'PC-B:%'").fetchone()[0]
                       == n_b - overlap))
        # A PC without Python drops its whole game file into raw/; import splits it out.
        share2 = tmp / "share2"
        (share2 / sync.RAW_DIR).mkdir(parents=True)
        game = pc_a.read_text(encoding="utf-8")
        i = game.index('["trades"] = {')
        j = game.index("}", i)
        trades = ('["trades"] = {\n"1|1797800000|B|12359|10|150000|", -- [1]\n'
                  '"2|1797810000|S|n:Black Lotus|1|450000|22500", -- [2]\n')
        (share2 / sync.RAW_DIR / "PC-A_ACCT.lua").write_text(game[:i] + trades + game[j:], encoding="utf-8")
        (share2 / sync.RAW_DIR / "PC-C_ACCT.lua").write_text("AHSnapshotDB = { snapshots = { {", encoding="utf-8")
        raw_db = store.connect(tmp / "raw.sqlite")
        r = sync.split_raw_files(raw_db, share2)
        checks.append(("raw game file split into one file per snapshot",
                       r.files == 2 and r.written == n_a and len(list(share2.glob("*" + sync.SUFFIX))) == n_a))
        checks.append(("truncated raw file reported, not recorded", len(r.errors) == 1))
        r = sync.split_raw_files(raw_db, share2)
        checks.append(("unchanged raw file not read again", r.changed == 1 and r.written == 0))
        checks.append(("just split out: snapshots to import are something new", sync.has_new(raw_db, share2)))
        sync.import_folder(raw_db, share2)
        checks.append(("all read, one file unreadable: nothing new, so the check every minute stays idle", not sync.has_new(raw_db, share2)))
        first = next(p for p in sorted((share2 / "raw").glob("*.lua")) if raw_db.execute(
            "SELECT status FROM synced_files WHERE name = ?", (f"raw/{p.name}",)).fetchone()[0][0].isdigit())
        os.utime(first, (1, 1))
        checks.append(("a game file sent again is new", sync.has_new(raw_db, share2)))
        sync.split_raw_files(raw_db, share2)
        store.import_trades(raw_db, ["3|1797820000|B|12359|1|15000|"])
        checks.append(("trades in a raw game file reach the database; a sale's item name becomes its key",
                       table(raw_db, "SELECT kind, key, qty, amount, extra FROM trades WHERE ts < 1797815000")
                       == [("B", "12359", 10, 150000, None), ("S", "13468", 1, 450000, 22500)]))
        machines = {row[0].split(":")[0] for row in raw_db.execute("SELECT source FROM snapshots")}
        only_a = store.connect(tmp / "only_a.sqlite")
        store.import_file(only_a, pc_a)
        checks.append(("raw drop imports like a push, named after the PC", machines == {"PC-A"}
                       and table(raw_db, "SELECT * FROM prices") == table(only_a, "SELECT * FROM prices")))
        only_a.close()

        # A database's whole history can be pushed back out and re-imported unchanged.
        share3 = tmp / "share3"
        share3.mkdir()
        conn.execute("UPDATE snapshots SET pending_no_info = 3, closed_after = 12"
                     " WHERE id = (SELECT id FROM snapshots ORDER BY ts LIMIT 1)")
        conn.commit()
        r = sync.push_database(conn, share3, machine="OLD-PC")
        checks.append(("database push writes every snapshot", r.written == total))
        rebuilt = store.connect(tmp / "rebuilt.sqlite")
        sync.import_folder(rebuilt, share3)
        checks.append(("database push round-trips prices", table(rebuilt, "SELECT * FROM prices")
                       == table(conn, "SELECT * FROM prices")))
        checks.append(("database push round-trips listings and vendor prices",
                       table(rebuilt, LISTINGS) == table(conn, LISTINGS)
                       and table(rebuilt, VENDOR) == table(conn, VENDOR)))
        health = "SELECT id, pending_no_info, closed_after FROM snapshots ORDER BY id"
        checks.append(("database push round-trips scan-health fields (not loaded, AH closed)",
                       table(rebuilt, health) == table(conn, health)
                       and conn.execute("SELECT COUNT(*) FROM snapshots WHERE closed_after = 12").fetchone()[0] == 1))
        checks.append(("database push round-trips snapshot ids and names",
                       table(rebuilt, "SELECT id FROM snapshots") == table(conn, "SELECT id FROM snapshots")
                       and table(rebuilt, "SELECT key, name FROM items WHERE name IS NOT NULL")
                       == table(conn, "SELECT key, name FROM items WHERE name IS NOT NULL")))
        r = sync.push_database(conn, share)
        checks.append(("database push skips snapshots already in the folder", r.written == 0
                       and r.already_there == total))
        raw_db.close()
        rebuilt.close()

        size = max(f.stat().st_size for f in files)
        print(f"PC-A {n_a} snapshots, PC-B {n_b}, {overlap} identical; largest shared file {size / 1024:.1f} KB")
        conn.close()
        direct.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    for name, ok in checks:
        print(f"  [{'ok' if ok else 'FAIL'}] {name}")
    if not all(ok for _, ok in checks):
        raise SystemExit("sync test failed")


if __name__ == "__main__":
    main()
