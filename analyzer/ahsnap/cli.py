"""Command-line interface: python ahs.py <command> ..."""

from __future__ import annotations

import argparse
import contextlib
import csv
import os
import socket
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import analysis, auctionator, daynight, deals, guide, hotfixes, ledger, market, opps, outcomes, periods, plan_html, rhythm, serve, store, sync, umbral
from .analysis import format_money


def _tz(name: str | None):
    if not name:
        return None
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception as exc:  # ZoneInfoNotFoundError, missing tzdata on Windows
        sys.exit(f"Unknown time zone {name!r} ({exc}). On Windows you may need: pip install tzdata")


def _since(days: float | None) -> int | None:
    return int((datetime.now() - timedelta(days=days)).timestamp()) if days else None


def _table(headers: list[str], rows: list[list], align: str | None = None) -> None:
    cells = [[str(c) for c in row] for row in rows]
    widths = [max([len(h)] + [len(r[i]) for r in cells]) for i, h in enumerate(headers)]
    align = align or "l" + "r" * (len(headers) - 1)

    def fmt(row):
        return "  ".join(c.ljust(w) if a == "l" else c.rjust(w) for c, w, a in zip(row, widths, align))

    print(fmt(headers))
    print("  ".join("-" * w for w in widths))
    for r in cells:
        print(fmt(r))


def _resolve_item(conn, query: str) -> str:
    matches = analysis.find_items(conn, query)
    if not matches:
        sys.exit(f"No item matching {query!r}. Run 'import' first, or check the spelling.")
    if len(matches) > 1 and not query.replace(":", "").isdigit():
        exact = [m for m in matches if (m["name"] or "").lower() == query.lower()]
        if len(exact) != 1:
            print(f"{len(matches)} items match {query!r}; showing the first. Use the key to pick one:")
            for m in matches[:15]:
                print(f"  {m['key']:>12}  {m['name']}")
            print()
        else:
            matches = exact
    return matches[0]["key"]


# --------------------------------------------------------------------------- commands

OUTDATED_NOTE = ("recorded by an older addon version that merged random-suffix gear "
                 "(\"of the Bear\") into one item")


def _game_files(args) -> list[Path]:
    return [Path(p) for p in args.file] if args.file else store.find_saved_variables()


@contextlib.contextmanager
def _one_at_a_time(db: str):
    """Imports take turns: the hourly one and one started by an upload."""
    try:
        import fcntl
    except ImportError:                      # Windows: imports there are started by hand
        yield
        return
    with open(f"{db}.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def cmd_import(args, conn):
    with _one_at_a_time(args.db):
        if args.if_new:
            folder = sync.sync_dir(args.from_dir)
            if not folder or sync.folder_problem(folder) or not sync.has_new(conn, folder):
                return
        _import(args, conn)


def cmd_serve(args, conn):
    conn.close()
    folder = sync.sync_dir()
    if not folder:
        sys.exit("No shared folder set. Run: python ahs.py config --sync-dir <folder>")
    exports = folder / "exports"
    exports.mkdir(exist_ok=True)
    print(f"Serving {exports} on port {args.port}; POST /import starts an import", flush=True)
    try:
        serve.make_server(exports, args.port, db=args.db).serve_forever()
    except KeyboardInterrupt:
        pass


def _import(args, conn):
    folder = None if args.local_only else sync.sync_dir(args.from_dir)
    paths = [] if args.sync_only else _game_files(args)
    if not paths and not folder:
        sys.exit("Could not find AHSnapshot.lua. Pass it with --file, set WOW_DIR to your World of Warcraft "
                 "folder, or import from a shared folder (--from, or 'ahs.py config --sync-dir').")
    if folder:
        problem = sync.folder_problem(folder)
        if problem:
            sys.exit(f"Shared folder not reachable: {folder}\n  {problem}")
        raw = sync.split_raw_files(conn, folder)
        if raw.files:
            print(f"{folder / sync.RAW_DIR}\n  {raw.files} game files, {raw.changed} new or changed: "
                  f"{raw.written} new snapshots split out" + (f", {raw.trades} new trades" if raw.trades else ""))
            for err in raw.errors:
                print(f"  could not read {err} (will retry next import)")
        r = sync.import_folder(conn, folder)
        print(f"{folder}\n  {r.files} snapshot files, {r.new_files} new: {r.imported} imported, "
              f"{r.skipped} already in the database ({r.prices:,} price rows added)")
        if r.outdated:
            print(f"  {r.outdated} skipped: {OUTDATED_NOTE}")
        for err in r.errors:
            print(f"  could not read {err} (will retry next import)")
    for path in paths:
        try:
            r = store.import_file(conn, path)
        except (OSError, ValueError) as exc:       # half written: the share and the feed go on
            print(f"Warning: could not read {path} ({exc}); will retry next import.")
            continue
        print(f"{path}\n  {r.snapshots_in_file} snapshots in file: {r.imported} new, "
              f"{r.skipped} already imported ({r.prices:,} price rows added)"
              + (f", {r.trades} new trades" if r.trades else ""))
        if r.outdated:
            print(f"  {r.outdated} skipped: {OUTDATED_NOTE}")
    _import_auctionator(conn, folder, None if args.sync_only else
                        ([Path(f).with_name(auctionator.SAVED_VAR) for f in args.file] if args.file
                         else auctionator.find_local_files()))
    _import_umbral(conn)
    _import_hotfixes(conn)
    if folder:
        _export_plan(conn, folder)
        with contextlib.suppress(OSError, ValueError):
            sync.outdated(conn, folder)            # notes when a new version came out
        try:
            if saved := store.backup(conn, folder / "backup"):
                print(f"Database saved to {saved}")
        except (OSError, sqlite3.Error, ValueError) as exc:
            print(f"Warning: no backup of the database ({exc}); will retry next import.")
    total = conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
    neutral = conn.execute("SELECT COUNT(*) FROM snapshots WHERE house_src = 'guess'").fetchone()[0]
    print(f"Database now holds {total} snapshots: {args.db}")
    if neutral:
        print(f"  {neutral} snapshots from addon versions before 0.4 are much smaller than the faction auction "
              "house around them, so they're treated as the goblin (Neutral) auction house.")


def _import_auctionator(conn, folder, local_files) -> None:
    """Daily price history from Auctionator: the shared folder's copies and this PC's own files."""
    suffixes = auctionator.suffix_names()
    results, errors = auctionator.import_folder(conn, folder, suffixes) if folder else ([], [])
    for path in local_files or []:
        if not path.exists():
            continue
        try:
            r = auctionator.import_if_changed(conn, path, f"local:{path}", suffixes)
        except (OSError, ValueError) as exc:
            errors.append(f"{path}: {exc}")
            continue
        if r:
            results.append(r)
    for r in results:
        print(f"{r.source}\n  Auctionator daily prices: {r.days} days, {r.rows:,} item-days added or widened")
    for err in errors:
        print(f"  could not read Auctionator file {err} (will retry next import)")
    if any(r.unresolved_suffixes for r in results):
        print("  Some random-suffix gear is stored as 'itemID:#<n>': Auctionator's suffix list "
              "(AddOns/Auctionator/Data_Forever/Suffixes.lua) wasn't found on this PC.")


def _import_umbral(conn, client=None) -> None:
    """During import: the latest Umbral Market scans of the configured houses, if any. A failure
    here is only a warning, so it never stops an import of game data."""
    specs = umbral.configured_houses(sync.load_config())
    if not specs:
        return
    try:
        client = client or umbral.Client()
        results = umbral.fetch_latest(conn, client, specs)
        _report_fetch(results)
        for r in results:                          # its daily prices, once a day: yesterday is complete now
            if r.house_id is not None and r.spec.faction == "alliance" and umbral.refresh_daily(conn, client, r.spec.region, r.house_id):
                print("  daily prices brought up to date")
    except Exception as exc:  # network, API or anything else: the game data import goes on
        print(f"Warning: could not fetch Umbral Market prices ({exc}); will retry next import.")


def _import_hotfixes(conn) -> None:
    """During import, where Umbral prices are on: new lines of Blizzard's hotfix notes, every few hours."""
    if not umbral.configured_houses(sync.load_config()):
        return
    try:
        new = hotfixes.fetch(conn)
    except Exception as exc:       # the forum being away must not stop an import
        print(f"Warning: could not read the hotfix notes ({exc}); will retry next import.")
        return
    if new:
        print(f"Hotfix notes\n  {new} new lines")


def _export_plan(conn, folder: Path) -> None:
    """During import, with 'config --plan-export on': write the opportunities to
    <shared folder>/exports/plan.txt and the dashboard to plan.html, so any PC can open them. Never stops the import."""
    if not sync.load_config().get("plan_export") or not umbral.counts(conn).get("ext_scans"):
        return
    target = folder / "exports" / "plan.txt"
    try:
        target.parent.mkdir(exist_ok=True)
        board = opps.build(conn, remember=True)
        for path, text in ((target, opps.render(board) + "\n"), (target.with_suffix(".html"), plan_html.render(conn, board, _page_extras(folder)))):
            tmp = path.with_name(f"{path.name}.{socket.gethostname()}.tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, path)
    except Exception as exc:  # a problem here must not stop the import of game data
        print(f"Warning: trading plan not written to {target} ({exc})")
        return
    print(f"Trading plan written to {target} and {target.with_suffix('.html').name}")
    if not (folder / sync.DIST_DIR / sync.MANIFEST).is_file():      # nothing published yet: push does that first
        return
    try:       # the PCs get the buy list with the addon
        data = opps.game_file(board, conn.execute("SELECT ts, key FROM trades WHERE kind = 'B' AND ts > ?",
                                                  (time.time() - 8 * 86400,)).fetchall(),
                              [ts for (ts,) in conn.execute("SELECT ts FROM snapshots WHERE ts > ? ORDER BY ts", (time.time() - 21 * 86400,))])
    except Exception as exc:
        print(f"Warning: no buy list for the addon ({exc})")
        return
    _publish_dist(folder, data)
    _install_local_addon(data)


def _report_fetch(results) -> None:
    for r in results:
        where = f"{r.spec} (house {r.house_id})" if r.house_id is not None else str(r.spec)
        if r.status == "stored":
            s = r.store
            print(f"Umbral Market {where}\n  new scan: {s.prices:,} prices, {s.new_items:,} new item names, "
                  f"{s.sales:,} sales rows")
        elif r.status == "error":
            print(f"Umbral Market {where}\n  Warning: {r.detail}")
        else:
            print(f"Umbral Market {where}\n  {r.status}" + (f": {r.detail}" if r.detail else ""))


def cmd_fetch(args, conn):
    try:
        specs = umbral.parse_houses(args.houses) if args.houses else umbral.configured_houses(sync.load_config())
    except ValueError as exc:
        sys.exit(f"--houses: {exc}")
    if not specs:
        sys.exit("No auction houses set. Run: python ahs.py config --umbral us:A:alliance,neutral "
                 "(or pass --houses)")
    client = umbral.Client()
    started = time.monotonic()
    try:
        results = umbral.fetch_latest(conn, client, specs)
    except umbral.UmbralError as exc:
        sys.exit(f"Umbral Market: {exc}")
    _report_fetch(results)
    for r in results:
        if r.house_id is None or r.status in ("error", "empty"):
            continue
        if args.history:
            t = time.monotonic()
            updated = umbral.latest_updated(conn, r.spec.region, r.house_id)
            try:
                n = umbral.backfill_daily(conn, client, r.spec.region, r.house_id, updated)
            except umbral.UmbralError as exc:
                print(f"  Warning: daily history failed: {exc}")
            else:
                print("  daily history: " + ("unchanged since the last download" if n is None else
                                             f"{n:,} item-days written ({time.monotonic() - t:.1f} s)"))
        # the dashboard's items (read from the Alliance house) get an hourly history with --history too
        extra = (list(dict.fromkeys([*rhythm.ITEMS, *(k for k in ledger.held_keys(conn, int(time.time())) if k.isdigit())]))
                 if args.history and r.spec.faction == "alliance" else [])
        if args.hourly_items > 0 or extra:
            t = time.monotonic()
            keys = umbral.liquid_items(conn, r.spec.region, r.house_id, args.hourly_items)
            keys += [k for k in extra if k not in keys]
            h = umbral.backfill_hourly(conn, client, r.spec.region, r.house_id, keys)
            print(f"  hourly history of {len(keys)} items (most listed, and the dashboard's): {h.items} downloaded, "
                  f"{h.skipped} recent enough already, {h.points:,} points added ({time.monotonic() - t:.1f} s)")
            for err in h.errors[:5]:
                print(f"  Warning: {err}")
            if len(h.errors) > 5:
                print(f"  ... and {len(h.errors) - 5} more failures")
    c = umbral.counts(conn)
    print(f"{client.requests} requests in {time.monotonic() - started:.1f} s. Stored: {c['ext_scans']:,} scans, "
          f"{c['ext_prices']:,} prices, {c['ext_hourly']:,} hourly points, {c['ext_daily']:,} item-days, "
          f"{c['ext_sales']:,} sales rows")
    print(umbral.CREDIT)


def _publish_dist(folder: Path, plan_data: bytes | None = None) -> None:
    """Keep <folder>/dist (addon + uploader for the gaming PCs) in step with this checkout."""
    try:
        r = sync.publish_dist(folder, plan_data=plan_data, notify=sync.load_config().get("notify_url"))
    except (OSError, ValueError) as exc:   # never let it stop the snapshot push
        print(f"{folder / sync.DIST_DIR}\n  could not update: {exc}")
        return
    if r.skipped:
        print(f"{r.folder}\n  not updated: {r.skipped}")
    elif r.manifest_written and r.written == [sync.PLAN_DATA]:
        print(f"{r.folder}\n  published a new buy list for the addon")
    elif r.manifest_written:
        print(f"{r.folder}\n  published addon {r.version} and uploader from {r.source}"
              f" ({len(r.written)} files changed, {len(r.removed)} removed)")


def _install_local_addon(plan_data: bytes | None = None) -> None:
    """Update the addon in this PC's own game install (the PC running push has no uploader)."""
    try:
        results = sync.install_local_addon(plan_data=plan_data)
    except (OSError, ValueError) as exc:
        print(f"Local addon not updated: {exc}")
        return
    for r in results:
        if r.skipped:
            print(f"{r.folder}\n  not updated: {r.skipped}")
        elif r.written:
            print(f"{r.folder}\n  addon updated {r.installed or '?'} -> {r.version} "
                  f"({len(r.written)} files); /reload in game to load it")


def cmd_push(args, conn):
    folder = sync.sync_dir(args.to)
    if not folder:
        sys.exit(r"No shared folder set. Run: python ahs.py config --sync-dir \\YOUR-NAS\share\AHSnapshot "
                 "(or pass --to)")
    problem = sync.folder_problem(folder)
    if problem:
        sys.exit(f"Shared folder not reachable: {folder}\n  {problem}")
    if not args.no_dist:
        published = folder / sync.DIST_DIR / sync.PLAN_DATA
        data = published.read_bytes() if published.is_file() else None
        _publish_dist(folder)
        _install_local_addon(data)
    if args.from_db:
        r = sync.push_database(conn, folder)
        print(f"{args.db}\n  {r.written} snapshots copied to {folder}, {r.already_there} were already there")
        return
    paths = _game_files(args)
    if not paths:                                  # no error: the hourly import after it must still run
        print("Could not find AHSnapshot.lua on this PC. Log out or /reload once in game, or pass --file.")
    for path in paths:
        try:
            r = sync.push_file(path, folder)
        except (OSError, ValueError) as exc:
            print(f"Warning: could not read {path} ({exc}); will retry next time.")
            continue
        print(f"{path}\n  {r.written} new snapshots copied to {folder}, {r.already_there} were already there")
        if r.outdated:
            print(f"  {r.outdated} not copied: {OUTDATED_NOTE}")
    for copied in auctionator.archive_local(folder, socket.gethostname().upper()):
        print(f"  Auctionator price history copied to {copied}")
    print("The snapshots read from this PC are in the shared folder; in game, '/ahs clear yes' "
          "is safe whenever you want to shrink the game file.")


def _page_extras(folder: Path | None) -> dict:
    """What the dashboard shows besides prices: the upload commands and each PC's last upload."""
    extras: dict = {}
    share = sync.load_config().get("share_windows")
    if share:
        run = f'powershell -ExecutionPolicy Bypass -File "{share}\\dist\\ahs-upload.ps1" -ShareDir "{share}"'
        extras["commands"] = [
            {"name": "Send my scans", "text": run,
             "how": "In game, type /reload. Then paste this in PowerShell (a normal window, not as administrator)."},
            {"name": "First time on this PC", "text": run + " -Install",
             "how": "Once for each Windows user. It uploads every 30 minutes from then on and keeps the addon up to date."},
            {"name": "Reload the game", "text": "/reload", "how": "Paste in the game's chat, so it writes your scans and trades to disk."}]
    if folder and not sync.folder_problem(folder):
        try:
            r = sync.read_pc_status(folder)
        except OSError:
            return extras
        extras["pcs"] = [{"name": f"{p.computer} · {p.user}", "last": int(p.last_run.timestamp()) if p.last_run else None,
                          "addon": p.addon_version, "ok": bool(p.addon_version) and p.addon_version == r.dist_version}
                         for p in sorted(r.pcs, key=lambda p: (p.computer, p.user))]
        extras["pcs"] += [{"name": name, "last": None, "addon": None, "ok": False} for name in r.no_status]
    return extras


def cmd_guide(args, conn):
    rows = guide.build(conn)
    if args.item:
        rows = [g for g in rows if args.item.lower() in g.name.lower() or args.item == g.key]
    print(f"{'':<34}{'buy at':>9}{'sell at':>9}{'7-day high':>12}{'days 10% dearer':>17}  the last 7 days' highs, oldest first")
    for g in sorted(rows, key=lambda g: (-g.sure, g.name)):
        n, known = guide.dearer(g)
        print(f"{g.name[:33]:<34}{market.g(g.buy):>9}{market.g(g.sell):>9}{market.g(g.high or None):>12}{f'{n} of {known}' if known else '-':>17}  "
              f"{' '.join(market.g(x or None) for x in g.week)}  ({guide.WORDS[g.sure]})")
    print(f"{len(rows)} items. {umbral.CREDIT}")


def cmd_opps(args, conn):
    at = None
    if args.at:
        try:
            at = datetime.strptime(args.at, "%Y-%m-%d %H:%M").replace(tzinfo=market.PLAN_TZ)
        except ValueError:
            sys.exit("--at takes a Pacific time as 'YYYY-MM-DD HH:MM'")
    if not umbral.counts(conn).get("ext_scans"):
        sys.exit("No Umbral Market prices in the database. Run: python ahs.py config --umbral us:A:alliance,neutral "
                 "and then python ahs.py fetch --history")
    board = opps.build(conn, at)
    if args.alert:
        folder = sync.sync_dir()
        try:
            pcs = sync.outdated(conn, folder) if folder and not sync.folder_problem(folder) else []
        except (OSError, ValueError):              # the prices are still worth telling
            pcs = []
        text = opps.new_alerts(conn, board, pcs)
        if text:
            print(text)
        return
    text = opps.render(board)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    if args.html:
        Path(args.html).write_text(plan_html.render(conn, board, _page_extras(sync.sync_dir())), encoding="utf-8")


def cmd_hotfixes(args, conn):
    try:
        hotfixes.fetch(conn)
    except Exception as exc:
        print(f"Warning: could not read the hotfix notes ({exc})")
    board = opps.build(conn)
    notes = hotfixes.touching(conn, board.names, datetime.now(market.PLAN_TZ).date(), days=int(args.days or 14))
    for n in notes:
        print(f"{n['day']} {'*' if n['named'] else ' '} {n['line']}")
    when = hotfixes.checked(conn)
    print(("" if notes else "No notes that touch your items or the market. ") + "* names something you hold or could buy. "
          f"Checked {when.astimezone(market.PLAN_TZ):%a %H:%M} Pacific. All notes: {hotfixes.THREAD}" if when else "Never checked.")


def cmd_periods(args, conn):
    today = datetime.now(market.PLAN_TZ).date()
    keys = [i.key for i in guide.build(conn, datetime.now(market.PLAN_TZ))] if umbral.counts(conn).get("ext_scans") else []
    rows = []
    for p in periods.PERIODS:
        found = periods.skew(conn, p, keys, today)
        rows.append([p.name, f"{p.first}", f"{p.last}", f"{p.weight:g}", *((found[0], found[1], f"{found[2] - 1:+.0%}", f"{found[3] - 1:+.0%}") if found else ("-",) * 4),
                     "to come" if p.first >= today else "yes" if found and found[4] else "not yet" if p.last + timedelta(days=periods.AROUND_D) >= today else "no"])
    _table(["period", "first", "last", "weight", "days", "items", "price", "on sale", "both sides"], rows)
    print("\nPrice and amount on sale: against the ordinary days up to two weeks before and after, the median of the price guide's items. "
          "Without days on both sides the market's own trend is in it. Weights: analyzer/ahsnap/periods.py; at 1 a period counts like any other day.")
    for p in periods.PERIODS:
        print(f"  {p.name}: {p.note}")


def cmd_trades(args, conn):
    now = int(time.time())
    keys = ledger.traded_keys(conn, _since(args.days) or 0)
    if not keys:
        print("No trades recorded yet. The addon (0.7.0 and later) records them as you buy, post and take sale "
              "mail; they arrive with the next upload after a /reload.")
        return
    rows, total = [], 0.0
    for key in keys:
        r = ledger.result(conn, key, now)
        total += r.profit
        rows.append([analysis.item_label(conn, key) if not key[:1].isalpha() else key, f"{r.bought:g}",
                     format_money(r.paid), r.posted, r.sold, format_money(r.received), r.gone or "-",
                     format_money(round(r.lost_deposits)) if r.lost_deposits else "-",
                     f"{r.profit / 10000:+.2f}g" if r.matched or r.lost_deposits or r.gone else "-", r.position.units,
                     format_money(r.position.unit_cost) if r.position.unit_cost else "-"])
    _table(["item", "bought", "paid", "posted", "sold", "received", "given away", "fees lost", "profit", "held", "cost each"], rows)
    print(f"\nProfit on sales with a recorded purchase, less deposits lost and what goods given away had cost: {total / 10000:+.2f}g. "
          f"A relisted unit counts as posted again. Purchases older than {ledger.MAX_AGE} days no longer count as held.")


def cmd_outcomes(args, conn):
    now = int(time.time())
    rows = [p for p in outcomes.posts(conn, now) if p.ts >= (_since(args.days) or 0)]
    if not rows:
        print("No posts recorded yet. The addon (0.15.0 and later) records them as you post; they arrive with the next upload after a /reload.")
        return
    _table(["posted", "item", "units", "price", "for", "chance", "result", "units sold"],
           [[f"{datetime.fromtimestamp(p.ts):%m-%d %H:%M}", p.name or p.key, p.units, format_money(p.price), f"{p.hours}h",
             f"{p.chance}%" if p.chance is not None else "-", p.result, "-" if p.sold is None else p.sold] for p in rows[-args.limit:]])
    print()
    _table(["posts for", "chance shown", "posts settled", "sold out", "in part", "ran out", "not known", "foretold"],
           [[f"{hours}h", *row[:-1], f"{row[-1]}%" if row[1] else "-"] for hours in (8, 2) for row in outcomes.by_band(rows, hours)])
    print("\nThe chance shown is for selling within 8 hours, put up again when it runs out: judge it by the posts for 8 hours. "
          "Sales are seen sooner than posts that ran out: with many not known, the share looks too good. Opening the mailbox settles them. "
          "About 60 settled posts tell a rating's share to within 15 points, about 180 to within 10.")


def cmd_gone(args, conn):
    now = int(time.time())
    rows = [k for k in ledger.held_keys(conn, now) if args.item in (k, analysis.item_label(conn, k)) or args.item.lower() in analysis.item_label(conn, k).lower()]
    if len(rows) != 1:
        sys.exit("Not one item you hold by that name" + (": " + ", ".join(analysis.item_label(conn, k) for k in rows) if rows else "."))
    held = ledger.result(conn, rows[0], now).position
    units = args.units or held.units
    if not 0 < units <= held.units:
        sys.exit(f"You hold {held.units} of it.")
    with conn:
        conn.execute("INSERT INTO trades VALUES (?, 0, 'G', ?, ?, NULL, NULL)", (now, rows[0], units))
    print(f"{units} {analysis.item_label(conn, rows[0])} are off your stock; what they cost counts as a loss.")


def cmd_status(args, conn):
    folder = sync.sync_dir(args.from_dir)
    if not folder:
        sys.exit(r"No shared folder set. Run: python ahs.py config --sync-dir \\YOUR-NAS\share\AHSnapshot "
                 "(or pass --from)")
    problem = sync.folder_problem(folder)
    if problem:
        sys.exit(f"Shared folder not reachable: {folder}\n  {problem}")
    r = sync.read_pc_status(folder)
    now = datetime.now().astimezone()
    print(f"Published in {folder / sync.DIST_DIR}: addon {r.dist_version or '(nothing yet; run push)'}\n")
    rows = []
    for pc in sorted(r.pcs, key=lambda p: (p.computer.upper(), p.user.upper())):
        state = "?" if pc.up_to_date is None else "yes" if pc.up_to_date else "no: " + ", ".join(pc.behind)
        error = ""
        if pc.last_error:
            error = pc.last_error if len(pc.last_error) <= 70 else pc.last_error[:67] + "..."
            if pc.last_error_time:
                error = f"({_ago((now - pc.last_error_time).total_seconds())}) {error}"
        rows.append([pc.computer, pc.user, _ago((now - pc.last_run).total_seconds()) if pc.last_run else "?",
                     pc.addon_version or "-", state, error])
    if rows:
        _table(["PC", "user", "last run", "addon", "up to date", "last error"], rows, "llllll")
    else:
        print("No gaming PC has reported a status yet.")
    if r.no_status:
        print(f"\nUploading game files but no status (older uploader; run the setup line there): {', '.join(r.no_status)}")
    for err in r.errors:
        print(f"  could not read status file {err}")


def _on_off(value: str) -> bool:
    v = value.strip().lower()
    if v in ("on", "yes", "true", "1"):
        return True
    if v in ("off", "no", "false", "0", ""):
        return False
    raise argparse.ArgumentTypeError("use on or off")


def cmd_config(args, conn):
    cfg = sync.load_config()

    def keep(name: str, value) -> None:      # an empty value unsets it
        if value:
            cfg[name] = value
        else:
            cfg.pop(name, None)
        sync.save_config(cfg)

    if args.sync_dir is not None:
        keep("sync_dir", args.sync_dir)
    if args.realm_alias:
        raw, sep, name = args.realm_alias.partition("=")
        if not sep:
            sys.exit('--realm-alias takes RECORDED=NAME, e.g. "?=My Realm" (empty NAME removes it)')
        store.set_realm_alias(conn, raw.strip(), name.strip() or None)
    if args.umbral is not None:
        off = args.umbral.strip().lower() in ("", "off", "none")
        try:
            keep("umbral", None if off else [str(h) for h in umbral.parse_houses(args.umbral)])
        except ValueError as exc:
            sys.exit(f"--umbral: {exc}")
    if args.plan_export is not None:
        keep("plan_export", args.plan_export)
    if args.share_windows is not None:
        keep("share_windows", args.share_windows.rstrip("\\"))
    if args.notify_url is not None:
        keep("notify_url", args.notify_url)
    folder = sync.sync_dir()
    print(f"Config file  : {sync.CONFIG_PATH}")
    print(f"Shared folder: {folder or '(not set)'}"
          + ("  [from AHS_SYNC_DIR]" if os.environ.get("AHS_SYNC_DIR") else ""))
    if folder:
        problem = sync.folder_problem(folder)
        print(f"  reachable  : {'yes' if not problem else 'NO - ' + problem}")
    houses = umbral.configured_houses(cfg)
    print(f"Umbral Market: {', '.join(map(str, houses)) if houses else '(off)'}"
          + ("  [fetched by 'import' and 'fetch']" if houses else ""))
    print(f"Plan export  : " + ("on: 'import' writes <shared folder>/exports/plan.txt" if cfg.get("plan_export")
                                   else "(off)"))
    print(f"Upload call  : {cfg.get('notify_url') or '(off: files are read by the next import)'}")
    aliases = store.realm_aliases(conn)
    for raw, name in sorted(aliases.items()):
        print(f"Realm alias  : {raw!r} -> {name!r}  (in {args.db})")


def _scan_notes(r) -> str:
    """Scan-health notes for one snapshots row: incomplete scans, unloaded auctions, early close."""
    notes = []
    share = store.no_buyout_share(r["no_buyout"], r["auctions"])
    if store.is_broken(share):
        notes.append(f"incomplete: {share:.0%} no buyout")
    keys = r.keys()
    pending = r["pending_no_info"] if "pending_no_info" in keys else None
    closed = r["closed_after"] if "closed_after" in keys else None
    if pending:
        notes.append(f"{pending:,} not loaded")
    if closed is not None:
        notes.append(f"AH closed after {closed} s")
    return "; ".join(notes)


def cmd_snapshots(args, conn):
    where, params = analysis._filters(args.realm, args.faction, _since(args.days))
    rows = conn.execute(f"SELECT * FROM snapshots s WHERE 1=1 {where} ORDER BY ts", params).fetchall()
    tz = _tz(args.tz)
    _table(["when (local)", "realm", "auction house", "auctions", "items", "notes"],
           [[analysis.local_dt(r["ts"], tz).strftime("%a %Y-%m-%d %H:%M"), r["realm"],
             (r["house"] or "?") + (" (guessed)" if r["house_src"] == "guess" else ""),
             f"{r['auctions'] or 0:,}", f"{r['items']:,}", _scan_notes(r)] for r in rows], "lllrrl")
    broken = sum(store.is_broken(store.no_buyout_share(r["no_buyout"], r["auctions"])) for r in rows)
    if broken:
        print(f"\n{broken} incomplete scan{'s' if broken != 1 else ''} (over "
              f"{store.MAX_NO_BUYOUT_SHARE:.0%} of auctions without a buyout, so cheap listings are missing): "
              "hourly and daynight leave them out unless given --include-broken.")
    if rows:
        hours = [0] * 24
        for r in rows:
            hours[analysis.local_dt(r["ts"], tz).hour] += 1
        print("\nSnapshots by hour of day (you need both day and night coverage for day/night analysis):")
        print("  " + " ".join(f"{h:>2}" for h in range(24)))
        print("  " + " ".join(f"{c:>2}" if c else " ." for c in hours))


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{x * 100:+.1f}%"


def _short_pct(x: float) -> str:
    return ">+999" if x > 9.99 else f"{x * 100:+.0f}"


def cmd_daynight(args, conn):
    night = analysis.parse_hours(args.night)
    day = analysis.parse_hours(args.day) - night
    cfg = daynight.Settings(
        day_hours=day, night_hours=night, metric=args.metric, min_nights=args.min_nights,
        min_qty=args.min_qty, min_price=int(args.min_price * 10000), agree=args.agree / 100,
        min_effect=args.min_effect / 100, tz=_tz(args.tz), include_broken=args.include_broken)
    rep = daynight.analyze(conn, cfg, realm=args.realm, faction=args.faction, since=_since(args.days))
    listed = rep.listed(cfg)

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["realm", "auction_house", "key", "name", "nights", "night_vs_day_pct", "qty_night_vs_day_pct",
                        "nights_cheaper", "nights_pricier", "sign_test_p", f"day_{args.metric}_copper",
                        f"night_{args.metric}_copper", "day_qty", "night_qty", "nightly_pct", "listed"])
            for r in sorted(rep.items, key=lambda r: r.effect):
                w.writerow([r.realm, r.faction, r.key, r.name, r.nights, round(r.effect * 100, 2),
                            round(r.qty_effect * 100, 2), r.lower, r.higher, round(r.p_value, 4),
                            round(r.day_price), round(r.night_price), r.day_qty, r.night_qty,
                            " ".join(f"{e * 100:+.1f}" for e in r.nightly), r in listed])
        print(f"Wrote {len(rep.items)} items to {args.csv}")

    print(f"Night = hours {sorted(night)}, day = hours {sorted(day)}. Each night is compared with the average of "
          f"the day before and the day after, so a steady price trend cancels out.")
    print(f"Nights with a day on both sides: {len(rep.nights)}"
          + (f" ({', '.join(rep.nights)})" if rep.nights else ""))
    _broken_note(rep.broken_left_out)
    if len(rep.nights) < args.min_nights:
        print(f"\nNot enough yet: an item needs {args.min_nights} such nights (--min-nights). Each one needs a "
              "snapshot in the day window, then the night window, then the next day window. "
              "Check coverage with 'snapshots'.")
        return
    if not rep.items:
        print("\nNo item has enough units listed on enough nights. Try --min-qty 2 or --min-nights 2.")
        return

    print(f"\nWhole market ({len(rep.items):,} items with at least {args.min_qty:g} listed, metric {args.metric}):")
    print(f"  price at night vs day : {_pct(rep.market_price)} typical item "
          f"({rep.share_lower:.0%} of item-nights >2% cheaper, {rep.share_higher:.0%} >2% pricier)")
    print(f"  units listed at night : {_pct(rep.market_qty)}")
    print(f"  price trend           : {_pct(rep.trend_per_day)} per day (day to next day)")

    print(f"\nItems at least {args.min_effect:g}% different at night on a median night, "
          f"with at least {args.agree:g}% of nights agreeing: {len(listed)}")
    if rep.chance_listed is not None:
        print(f"  By chance alone you'd expect about {rep.chance_listed:.0f} items to pass these filters "
              f"(night and day randomly swapped).")
        if len(listed) <= 1.5 * rep.chance_listed:
            print("  That's close to what you have, so most of the items below are probably luck. "
                  "More nights will tell them apart.")
    multi = len({(r.realm, r.faction) for r in listed}) > 1

    def show(title, subset):
        if not subset:
            return
        print(f"\n{title}")
        headers = (["realm"] if multi else []) + [
            "item", "day", "night", "night vs day", "each night", "qty night vs day", "nights", "p"]
        _table(headers, [
            ([f"{r.realm}-{r.faction}"] if multi else []) + [
                r.name[:38], format_money(r.day_price), format_money(r.night_price), _pct(r.effect),
                " ".join(_short_pct(e) for e in r.nightly[-6:]), _pct(r.qty_effect),
                f"{r.agreeing}/{r.nights}", f"{r.p_value:.2f}"]
            for r in subset], ("l" if multi else "") + "lrrrrrrr")

    cheaper = sorted((r for r in listed if r.effect < 0), key=lambda r: r.effect)[:args.top]
    pricier = sorted((r for r in listed if r.effect > 0), key=lambda r: -r.effect)[:args.top]
    show(f"Cheaper at night (buy at night), {len(cheaper)} shown:", cheaper)
    show(f"Pricier at night (sell at night), {len(pricier)} shown:", pricier)
    print("\n  each night: that night's price change in %, oldest first (last 6 shown).")
    print("  nights: how many nights agree out of those measured. p: sign test; with only a few nights it "
          "can't go below ~0.25, so look at agreement and the chance estimate above.")


def _deal_settings(args) -> deals.Settings:
    def on(x):      # 0 (or less) turns a threshold off
        return x if x > 0 else None

    cfg = deals.Settings(
        discount=args.discount / 100, min_seen=args.min_seen, min_profit=int(args.min_profit * 10000),
        min_usual=int(args.min_price * 10000), max_spread=None if args.max_spread < 0 else args.max_spread,
        history_seconds=int(args.history * 86400), include_stale=args.all,
        skip_pooled=not args.keep_pooled, collapse_repeats=not args.no_collapse, per_day=not args.no_per_day,
        min_days=args.min_days, thin_history_seconds=on(int(args.thin_history * 86400)),
        trim_ratio=on(args.trim), thin_qty=args.thin, thin_qty_suffix=args.thin_suffix,
        thin_quantile=on(args.thin_quantile / 100), thin_stale_seconds=on(int(args.thin_stale * 3600)),
        max_no_buyout=on(args.broken / 100), max_clear_gap=on(int(args.clear_gap * 3600)),
        require_cleared=args.require_cleared and not args.unproven, cap_cleared=args.cap_cleared,
        family_ratio=on(args.family), premium_min_items=args.premium_items, vendor=args.vendor and not args.no_vendor,
        listings=not args.no_listings, next_max=not args.no_other_listing, thin_resale=args.thin_resale)
    return deals.loose(cfg) if args.loose else cfg


def _broken_warning(conn, args) -> None:
    """One line per market whose newest snapshot looks incomplete."""
    if args.broken <= 0:
        return
    for realm, house, share in deals.broken_scans(conn, args.broken / 100, realm=args.realm, faction=args.faction):
        print(f"Warning: {share:.0%} of the auctions in the newest {realm}-{house} snapshot have no buyout, so the "
              "scan is probably incomplete (some items are missing from it).")


def _ago(seconds: float) -> str:
    if seconds < 3600:
        return f"{seconds / 60:.0f} min ago"
    if seconds < 86400:
        return f"{seconds / 3600:.1f} h ago"
    return f"{seconds / 86400:.1f} days ago"


def cmd_deals(args, conn):
    cfg = _deal_settings(args)
    tally = None if args.loose else deals.Tally()
    if args.backtest:
        bt = deals.backtest(conn, cfg, realm=args.realm, faction=args.faction, since=_since(args.days),
                            tally=tally)
        if not bt.deals:
            print("No deals to check: need snapshots with another one taken within 3 hours after them.")
            if tally and tally.line():
                print(tally.line())
            return
        pct = lambda n: f"{n / bt.deals:.0%}"  # noqa: E731
        print(f"Replayed {bt.snapshots} snapshots that had a next snapshot within 3 hours"
              + (" (incomplete scans looked past)." if cfg.max_no_buyout else "."))
        print(f"  {bt.deals} deals flagged ({bt.deals / bt.snapshots:.1f} per snapshot)")
        print(f"  gone by the next snapshot : {bt.gone} ({pct(bt.gone)}), "
              f"worth ~{format_money(bt.profit_gone)} estimated profit")
        print(f"  partly gone               : {bt.partly} ({pct(bt.partly)})")
        print(f"  still there               : {bt.still} ({pct(bt.still)})")
        if bt.normal:
            print(f"  for comparison, a normally priced cheapest listing was gone "
                  f"{bt.normal_gone / bt.normal:.0%} of the time")
        if tally and tally.line():
            print(f"  {tally.line()}")
        print("'Gone' means bought, cancelled or expired; a snapshot can't tell which. The further the deal rate "
              "is above the normal rate, the more other players are treating these as real deals.")
        return

    found = deals.find_deals(conn, cfg, realm=args.realm, faction=args.faction, tally=tally)
    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["realm", "auction_house", "key", "name", "price_copper", "usual_copper", "discount_pct",
                        "units", "buy_at_copper", "est_profit_copper", "quantity", "usual_quantity",
                        "seen", "history", "spread", "dip_rate", "cheap_for_snapshots",
                        "observations", "days", "usual_method", "trimmed", "thin", "cleared",
                        "family_ref_copper", "sold_early", "sell_rate", "vendor_copper", "vendor_safe", "evidence"])
            for d in found:
                w.writerow([d.realm, d.faction, d.key, d.name, d.price, round(d.usual), round(d.discount_pct, 1),
                            d.units, d.buy_at, round(d.profit), d.quantity, d.usual_qty, d.seen, d.history,
                            round(d.spread, 3), round(d.dip_rate, 3), d.cheap_for,
                            d.observations, d.days, d.method, d.trimmed, int(d.thin),
                            "" if d.cleared is None else d.cleared,
                            "" if d.family_ref is None else round(d.family_ref), d.sold_early,
                            "" if d.sell_rate is None else round(d.sell_rate, 3),
                            "" if d.vendor is None else d.vendor, int(d.vendor_safe), d.evidence])
        print(f"Wrote {len(found)} deals to {args.csv}")
    if not found:
        _broken_warning(conn, args)
        print("No deals in the newest snapshot with these settings. Try --discount 20 or --min-profit 0.5.")
        if tally and tally.line():
            print(tally.line())
        return

    newest = max(d.ts for d in found)
    print(f"Deals in the snapshot from {analysis.local_dt(newest, None):%a %H:%M} ({_ago(time.time() - newest)}), "
          f"judged against the previous {args.history:g} days."
          + ("" if args.all else " Only listings that are new since the previous snapshot (--all shows every one).")
          + "\n")
    _broken_warning(conn, args)
    multi = len({(d.realm, d.faction) for d in found}) > 1
    headers = (["realm"] if multi else []) + [
        "item", "now", "usual", "off", "buy", "resell at", "est. profit", "qty now/usual", "jumpy",
        "this low before"] + (["cheap for"] if args.all else []) + ["evidence"]
    _table(headers, [
        ([f"{d.realm}-{d.faction}"] if multi else []) + [
            d.name[:38], format_money(d.price), format_money(d.usual), f"-{d.discount_pct:.0f}%",
            f"{d.units} at <= {format_money(d.buy_at)}" if d.units > 1 else "1",
            format_money(d.resale), format_money(d.profit), f"{d.quantity}/{d.usual_qty:g}", f"{d.spread:.2f}",
            f"{d.dip_rate:.0%} of {d.seen}"]
        + (["new" if d.cheap_for == 0 else f"{d.cheap_for} snaps"] if args.all else []) + [d.evidence]
        for d in found[:args.top]], ("l" if multi else "") + "l" + "r" * (len(headers) - 2 - multi) + "l")
    print(f"\n{len(found)} deals, top {min(len(found), args.top)} by estimated profit.")
    if tally and tally.line():
        print(tally.line())
    print("  usual: typical price of the cheapest listings in earlier snapshots.")
    print("  buy: at least this many units are listed at or below that price.")
    print("  resell at: the usual price, or the next listing up if that's cheaper (with 1-2 units listed, the "
          f"other listing); for thin items ({args.thin:g} units listed or fewer, {args.thin_suffix:g} for "
          f"random-suffix gear) {args.thin_resale:.0%} of the usual price, since they sell slowly and often "
          "below the asking price, or the next listing up if that's cheaper. Profit = buying those units and "
          "relisting there, minus the 5% AH cut. Deposits aren't counted.")
    print("  jumpy: how much the usual price swings (0 = steady; 0.5 = the middle half spans 50% of it).")
    print("  this low before: how often earlier snapshots had a price this low. High = it's often this cheap.")
    if args.all:
        print("  cheap for: snapshots in a row it's already been this cheap. A cheap listing nobody buys "
              "for hours is usually a price drop, not a deal.")
    print("  evidence: N obs = earlier snapshots the item was listed in (stackables, and everything with "
          "--loose); Nd = thin item: days with a distinct listing in the last "
          f"{args.thin_history:g} days; -N high = far too high prices left out; low = usual price from the cheaper "
          f"days' cheapest listing; fam = capped at {args.family:g}x the item's other suffixes, allowing for "
          "this suffix's usual premium; N clr = earlier cheapest listings "
          "that sold (gone, or fewer auctions and the price up, and not relisted at that price within 48 h); "
          "sold N (R%) = listings that vanished before they could expire; vendor = a vendor pays at least the "
          "buy price, so it can't lose money.")
    print("These are asking prices, not sales: a snapshot can't see what actually sells. "
          "'deals --backtest' shows how often flagged deals disappear soon after; --loose turns off the "
          "checks against overpriced listings, for comparison.")


def cmd_daily(args, conn):
    if args.item:
        key = _resolve_item(conn, args.item)
        rows = auctionator.item_days(conn, key, realm=args.realm, faction=args.faction)
        print(f"{analysis.item_label(conn, key)} [{key}] - cheapest listing per day, from Auctionator\n")
        if not rows:
            print("No Auctionator data for this item. Run 'import' with Auctionator files available.")
            return
        multi = len({(r["realm"], r["faction"]) for r in rows}) > 1
        _table((["realm"] if multi else []) + ["day", "low", "high", "most listed"],
               [([f"{r['realm']}-{r['faction']}"] if multi else []) + [
                   datetime.fromisoformat(r["day"]).strftime("%a %Y-%m-%d"), format_money(r["low"]),
                   format_money(r["high"]), r["available"] if r["available"] is not None else "-"]
                for r in rows], ("l" if multi else "") + "lrrr")
        print("\n  low / high: lowest and highest cheapest-listing price seen that day. Days come from "
              "Auctionator's scans and searches; a high can include a goblin auction house visit.")
        return
    days = auctionator.market_index(conn, realm=args.realm, faction=args.faction)
    if not days:
        print("No Auctionator data yet. Put Auctionator.lua files in <shared folder>/auctionator "
              "or run 'import' on a PC that has Auctionator.")
        return
    print("Whole market by day, from Auctionator's daily prices. Each day is compared with an earlier day "
          "on the items listed on both (median change of their cheapest listing); index chains those "
          "changes, first measured day = 1.00.\n")
    _table(["day", "items seen", "vs", "shared", "change", "index"],
           [[datetime.fromisoformat(d.day).strftime("%a %Y-%m-%d"), f"{d.items:,}",
             datetime.fromisoformat(d.compared_with).strftime("%m-%d") if d.compared_with else "-",
             f"{d.shared:,}" if d.shared else "-", _pct(d.change), f"{d.index:.3f}" if d.index else "-"]
            for d in days], "lrrrrr")
    print("\n  Days with few items are partial: Auctionator keeps three weeks of history and drops an "
          "item's older days whenever it sees that item again.")


_INCLUDE_BROKEN_HELP = (f"also use incomplete scans (over {store.MAX_NO_BUYOUT_SHARE * 100:g}%% of auctions "
                        "without a buyout); left out by default because they miss cheap listings")


def _broken_note(n: int) -> None:
    """One line naming how many incomplete scans an analysis left out."""
    if n:
        print(f"Left out {n} incomplete scan{'s' if n != 1 else ''} (over {store.MAX_NO_BUYOUT_SHARE:.0%} "
              "of auctions without a buyout, so cheap listings are missing); --include-broken uses them.")


def cmd_hourly(args, conn):
    key = _resolve_item(conn, args.item)
    tz = _tz(args.tz)
    since = _since(args.days)
    if args.source == "umbral":
        field = "minp" if args.metric == "min" else "mkt"
        rows = umbral.hourly_profile(conn, key, field=field, tz=tz, house=args.faction, since=since)
        print(f"{analysis.item_label(conn, key)} [{key}] - Umbral Market "
              f"{'lowest buyout' if field == 'minp' else 'market value'} by local hour\n")
    else:
        rows = analysis.hourly_profile(conn, key, metric=args.metric, tz=tz, realm=args.realm,
                                       faction=args.faction, since=since, include_broken=args.include_broken)
        print(f"{analysis.item_label(conn, key)} [{key}] - {args.metric} unit buyout by local hour\n")
        if not args.include_broken:
            _broken_note(analysis.broken_count(conn, key, realm=args.realm, faction=args.faction, since=since))
    prices = [r.med_price for r in rows if r.med_price is not None]
    if not prices:
        print("No data for this item." + (" Run 'fetch' first." if args.source == "umbral" else ""))
        return
    lo, hi = min(prices), max(prices)
    width = 30
    table = []
    for r in rows:
        if r.med_price is None:
            table.append([f"{r.hour:02d}:00", 0, "-", "-", "-", ""])
            continue
        bar = "#" * (1 + round((r.med_price - lo) / (hi - lo) * (width - 1))) if hi > lo else "#"
        table.append([f"{r.hour:02d}:00", r.n, format_money(r.med_price),
                      f"{format_money(r.lo_price)} - {format_money(r.hi_price)}", f"{r.med_qty:g}", bar])
    _table(["hour", "obs", "median", "middle 50%", "qty", ""], table, "lrrrrl")
    if args.source == "umbral":
        print(f"\n{umbral.CREDIT}")


def cmd_history(args, conn):
    key = _resolve_item(conn, args.item)
    tz = _tz(args.tz)
    if args.source != "game":
        _history_umbral(args, conn, key, tz)
        return
    rows = analysis.history(conn, key, realm=args.realm, faction=args.faction, since=_since(args.days))
    print(f"{analysis.item_label(conn, key)} [{key}]\n")
    _table(["when (local)", "auctions", "qty", "min", "p10", "p25", "p50"],
           [[analysis.local_dt(r["ts"], tz).strftime("%a %m-%d %H:%M"), r["auctions"], r["quantity"],
             format_money(r["min"]), format_money(r["p10"]), format_money(r["p25"]), format_money(r["p50"])]
            for r in rows], "lrrrrrr")
    if conn.execute("SELECT 1 FROM ext_prices WHERE key = ? UNION ALL SELECT 1 FROM ext_hourly WHERE key = ? "
                    "LIMIT 1", (key, key)).fetchone():
        print("\nUmbral Market has hourly prices for this item too: add --source umbral "
              "(or --source umbral-daily for daily ones).")


def _history_umbral(args, conn, key, tz) -> None:
    """history --source umbral / umbral-daily: prices downloaded with 'fetch'."""
    since = _since(args.days)
    label = f"{analysis.item_label(conn, key)} [{key}]"
    if args.source == "umbral-daily":
        rows = umbral.daily(conn, key, house=args.faction, since=since)
        print(f"{label} - Umbral Market daily prices (UTC days)\n")
        if not rows:
            print("No daily prices for this item. Run 'fetch --history' (plain items only).")
            return
        multi = len({(r["region"], r["house_id"]) for r in rows}) > 1
        _table((["house"] if multi else []) + ["day", "lowest", "market", "median", "qty"],
               [([r["house"] or f"house {r['house_id']}"] if multi else []) + [
                   datetime.fromisoformat(r["day"]).strftime("%a %Y-%m-%d"), format_money(r["minp"]),
                   format_money(r["mkt"]), format_money(r["med"]), "-" if r["qty"] is None else f"{r['qty']:,.0f}"]
                for r in rows], ("l" if multi else "") + "lrrrr")
        print("\n  lowest: the day's lowest buyout; market, median and qty: averages of the day's hourly scans.")
    else:
        rows = umbral.series(conn, key, house=args.faction, since=since)
        print(f"{label} - Umbral Market hourly prices\n")
        if not rows:
            print("No Umbral Market prices for this item. Run 'fetch' first.")
            return
        multi = len({(r["region"], r["house_id"]) for r in rows}) > 1
        _table((["house"] if multi else []) + ["when (local)", "auctions", "qty", "lowest", "market", "median"],
               [([r["house"] or f"house {r['house_id']}"] if multi else []) + [
                   analysis.local_dt(r["ts"], tz).strftime("%a %m-%d %H:%M"), "-" if r["n"] is None else r["n"],
                   "-" if r["qty"] is None else r["qty"], format_money(r["minp"]), format_money(r["mkt"]),
                   format_money(r["med"])]
                for r in rows], ("l" if multi else "") + "lrrrrr")
        print("\n  market: average of the cheapest 15% of units. Rows without auctions come from the item's "
              "hourly history ('fetch --hourly-items').")
    s = umbral.sales(conn, key)
    if s:
        parts = ([f"{s['sold_per_day']:g} sold per day"] if s["sold_per_day"] is not None else []) + (
            [f"sale rate {s['sale_rate']:.0%}"] if s["sale_rate"] is not None else []) + (
            [f"average sale {format_money(s['avg_sale'])}"] if s["avg_sale"] is not None else [])
        print(f"  TSM sales ({s['day']}, region-wide): {', '.join(parts)}")
    print(f"\n{umbral.CREDIT}")


def cmd_export(args, conn):
    tz = _tz(args.tz)
    where, params = analysis._filters(args.realm, args.faction, _since(args.days))
    rows = conn.execute(f"""
        SELECT s.ts, s.realm, s.faction, s.house, p.key, i.item_id, i.suffix, i.name, i.quality,
               p.auctions, p.quantity, p.min, p.p10, p.p25, p.p50, p.max
        FROM prices p JOIN snapshots s ON s.id = p.snapshot_id LEFT JOIN items i ON i.key = p.key
        WHERE 1=1 {where} ORDER BY s.ts, p.key""", params)
    n = 0
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["timestamp_utc", "local_time", "local_hour", "weekday", "realm", "faction", "house", "key", "item_id",
                    "suffix", "name", "quality", "auctions", "quantity",
                    "min_copper", "p10_copper", "p25_copper", "p50_copper", "max_copper"])
        for r in rows:
            dt = analysis.local_dt(r["ts"], tz)
            w.writerow([r["ts"], dt.strftime("%Y-%m-%d %H:%M"), dt.hour, dt.strftime("%a"), r["realm"],
                        r["faction"], r["house"], r["key"], r["item_id"], r["suffix"], r["name"], r["quality"],
                        r["auctions"], r["quantity"], r["min"], r["p10"], r["p25"], r["p50"], r["max"]])
            n += 1
    print(f"Wrote {n:,} rows to {args.out}")


# --------------------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=str(store.DEFAULT_DB), help="SQLite database (default: %(default)s)")
    common.add_argument("--realm", help="only this realm")
    common.add_argument("--faction", "--house", dest="faction",
                        help="only this auction house: Alliance, Horde or Neutral (goblin)")
    common.add_argument("--days", type=float, help="only snapshots from the last N days")
    common.add_argument("--tz", help="IANA time zone for hours of day, e.g. America/New_York "
                                     "(default: this computer's local time)")

    p = argparse.ArgumentParser(prog="ahs", description="Analyze AHSnapshot auction house data.")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("import", parents=[common],
                       help="import snapshots from this PC's game files and the shared folder")
    s.add_argument("--file", action="append", help="path to AHSnapshot.lua (default: auto-detect)")
    s.add_argument("--from", dest="from_dir", help="shared folder to read (default: configured one)")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--local-only", action="store_true", help="only this PC's game files")
    s.add_argument("--if-new", action="store_true",
                   help="do nothing unless a PC has sent something new; what 'serve' runs after an upload")
    g.add_argument("--sync-only", action="store_true", help="only the shared folder")
    s.set_defaults(func=cmd_import)

    s = sub.add_parser("fetch", parents=[common],
                       help="download the latest Umbral Market prices of the configured auction houses")
    s.add_argument("--houses", metavar="SPEC",
                   help="auction houses instead of the configured ones, e.g. us:A:alliance,neutral")
    s.add_argument("--history", action="store_true",
                   help="also download up to 90 days of daily prices of every plain item")
    s.add_argument("--hourly-items", type=int, default=0, metavar="N",
                   help="also download 7 days of hourly prices for the N stackable items with the most "
                        "auctions, one request each (default: %(default)s)")
    s.set_defaults(func=cmd_fetch)

    s = sub.add_parser("serve", parents=[common],
                       help="serve the exported dashboard, and start an import when a gaming PC has sent a file")
    s.add_argument("--port", type=int, default=3600)
    s.set_defaults(func=cmd_serve)

    s = sub.add_parser("push", parents=[common], help="copy this PC's new snapshots to the shared folder")
    s.add_argument("--file", action="append", help="path to AHSnapshot.lua (default: auto-detect)")
    s.add_argument("--to", help="shared folder (default: configured one)")
    s.add_argument("--from-db", action="store_true",
                   help="copy every snapshot in the database (--db) instead of the game files")
    s.add_argument("--no-dist", action="store_true",
                   help="don't publish the addon and uploader to <shared folder>/dist, and don't update "
                        "the addon in this PC's own game install (both done by default; gaming PCs "
                        "running the uploader install them from dist)")
    s.set_defaults(func=cmd_push)

    s = sub.add_parser("opps", aliases=["plan"], parents=[common],
                       help="opportunities: what to buy now to sell for more, and what to do with your stock (Umbral prices)")
    s.add_argument("--at", help="for this Pacific time instead of now, as 'YYYY-MM-DD HH:MM'")
    s.add_argument("--out", help="also write it to this file")
    s.add_argument("--html", help="write the dashboard to this file")
    s.add_argument("--alert", action="store_true",
                   help="print only what became worth doing since the last check today (for a phone notice)")
    s.set_defaults(func=cmd_opps)

    s = sub.add_parser("guide", parents=[common],
                       help="the prices the addon shows on tooltips: buy at, sell at, and the highest price of each of the last 7 days")
    s.add_argument("item", nargs="?", help="part of an item's name, or its ID (default: all of them)")
    s.set_defaults(func=cmd_guide)

    s = sub.add_parser("hotfixes", parents=[common],
                       help="Blizzard's hotfix notes of the last days that touch the plan's items or the market")
    s.set_defaults(func=cmd_hotfixes)

    s = sub.add_parser("periods", parents=[common], help="holidays and events that may have moved prices, by how much, and their weights")
    s.set_defaults(func=cmd_periods)

    s = sub.add_parser("trades", parents=[common],
                       help="your own auction house trades: bought, posted, sold, profit and what you hold")
    s.set_defaults(func=cmd_trades)

    s = sub.add_parser("outcomes", parents=[common], help="what became of your auctions, against the chance the addon showed")
    s.add_argument("--limit", type=int, default=30, help="posts to list (default 30)")
    s.set_defaults(func=cmd_outcomes)

    s = sub.add_parser("gone", parents=[common], help="take what you gave away or used up off your stock")
    s.add_argument("item", help="its name, or a part of it")
    s.add_argument("units", nargs="?", type=int, help="how many (default: all you hold)")
    s.set_defaults(func=cmd_gone)

    s = sub.add_parser("status", parents=[common],
                       help="each gaming PC's uploader: last run, addon version, up to date with dist, last error")
    s.add_argument("--from", dest="from_dir", help="shared folder (default: configured one)")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("config", parents=[common], help="show or set this PC's settings")
    s.add_argument("--sync-dir", help=r"shared folder for push/import, e.g. \\nas\share\AHSnapshot "
                                      "('' to unset)")
    s.add_argument("--realm-alias", metavar="RECORDED=NAME",
                   help='analyze snapshots recorded under realm RECORDED as realm NAME, e.g. "?=My Realm" '
                        "(the addon records '?' when the game gives no realm name; empty NAME removes it). "
                        "Stored in the database.")
    s.add_argument("--umbral", metavar="SPEC",
                   help="auction houses to download Umbral Market prices for, as REGION:SET:FACTION[,FACTION], "
                        "e.g. us:A:alliance,neutral (us set A = PvP); 'import' and 'fetch' then download "
                        "them ('' or off to turn it off)")
    s.add_argument("--plan-export", type=_on_off, metavar="on|off",
                   help="'import' also writes the trading plan to <shared folder>/exports/plan.txt")
    s.add_argument("--share-windows", metavar="PATH",
                   help=r"the shared folder as Windows PCs see it, e.g. \\nas\share\AHSnapshot: the dashboard "
                        "then shows the upload commands to copy ('' to unset)")
    s.add_argument("--notify-url", metavar="URL",
                   help="address of 'serve' on this PC, e.g. http://hub:3600/import: the gaming PCs' uploaders call it "
                        "after sending a game file, and the import starts at once ('' to unset)")
    s.set_defaults(func=cmd_config)

    s = sub.add_parser("snapshots", parents=[common], help="list imported snapshots and hour-of-day coverage")
    s.set_defaults(func=cmd_snapshots)

    s = sub.add_parser("daynight", parents=[common],
                       help="items whose price differs at night, each night compared with the days around it")
    s.add_argument("--night", default="22-6", help="night hours, end exclusive (default: %(default)s)")
    s.add_argument("--day", default="9-18", help="day hours, end exclusive (default: %(default)s)")
    s.add_argument("--metric", choices=store.METRICS, default="p10",
                   help="price per snapshot: min, or quantity-weighted p10/p25/p50 (default: %(default)s)")
    s.add_argument("--min-nights", type=int, default=3,
                   help="nights (with a day before and after) an item must be measured on (default: %(default)s)")
    s.add_argument("--min-qty", type=float, default=5,
                   help="median units listed in each window, to skip thin items (default: %(default)s)")
    s.add_argument("--min-price", type=float, default=0, help="ignore items cheaper than this many gold "
                                                                 "(default: %(default)s)")
    s.add_argument("--min-effect", type=float, default=5,
                   help="list items whose median nightly change is at least this %% (default: %(default)s)")
    s.add_argument("--agree", type=float, default=80,
                   help="%% of nights that must point the same way (default: %(default)s)")
    s.add_argument("--top", type=int, default=20, help="rows per list (default: %(default)s)")
    s.add_argument("--csv", help="also write every measured item to this CSV")
    s.add_argument("--include-broken", action="store_true", help=_INCLUDE_BROKEN_HELP)
    s.set_defaults(func=cmd_daynight)

    s = sub.add_parser("deals", parents=[common],
                       help="listings in the newest snapshot well below the item's usual price")
    s.add_argument("--discount", type=float, default=30,
                   help="flag listings at least this %% below the usual price (default: %(default)s)")
    s.add_argument("--min-profit", type=float, default=1,
                   help="minimum estimated profit in gold (default: %(default)s)")
    s.add_argument("--min-price", type=float, default=0,
                   help="ignore items usually cheaper than this many gold (default: %(default)s)")
    s.add_argument("--min-seen", type=int, default=6,
                   help="earlier snapshots the item must appear in, identical ones in a row counted once "
                        "(default: %(default)s)")
    s.add_argument("--max-spread", type=float, default=0.5,
                   help="skip items whose usual price is jumpier than this; -1 = no limit (default: %(default)s)")
    s.add_argument("--history", type=float, default=14,
                   help="days of earlier snapshots that set the usual price (default: %(default)s)")
    s.add_argument("--all", action="store_true",
                   help="also show listings that were already this cheap in the previous snapshot "
                        "(thin items: in the last --thin-stale hours)")
    s.add_argument("--top", type=int, default=30, help="rows to show (default: %(default)s)")
    s.add_argument("--csv", help="also write all deals to this CSV")
    s.add_argument("--backtest", action="store_true",
                   help="replay past snapshots: how many flagged deals were gone by the next snapshot?")
    r = s.add_argument_group("checks against overpriced listings (on by default unless noted; stackables keep "
                             "the plain usual price)")
    r.add_argument("--loose", action="store_true",
                   help="turn every check below off: the original deal finder, for comparison")
    r.add_argument("--keep-pooled", action="store_true",
                   help="keep plain item IDs of random-suffix items (they pool suffixes whose names hadn't loaded)")
    r.add_argument("--broken", type=float, default=store.MAX_NO_BUYOUT_SHARE * 100,
                   help="a scan with more than this %% of auctions without a buyout is incomplete and never "
                        "used as the next scan; 0 = off (default: %(default)s)")
    r.add_argument("--thin", type=float, default=3,
                   help="plain items with a median of this many units listed or fewer are thin, and get the "
                        "checks below (default: %(default)s)")
    r.add_argument("--thin-suffix", type=float, default=6,
                   help="the same for random-suffix gear (\"of the Bear\"); 6 matches the most auctions the "
                        "addon records listings for (default: %(default)s)")
    r.add_argument("--thin-history", type=float, default=30,
                   help="days of earlier snapshots thin items take their usual price from; 0 = --history "
                        "(default: %(default)s)")
    r.add_argument("--no-collapse", action="store_true",
                   help="count an unchanged listing again in every scan it sits in")
    r.add_argument("--no-per-day", action="store_true",
                   help="usual price from every earlier scan, not a median of per-day values")
    r.add_argument("--min-days", type=int, default=2,
                   help="local days a thin item must have been seen on (default: %(default)s)")
    r.add_argument("--trim", type=float, default=3,
                   help="leave out earlier prices above this times the median; 0 = off (default: %(default)s)")
    r.add_argument("--thin-quantile", type=float, default=25,
                   help="usual price = this percentile of each day's cheapest price; "
                        "0 = median p10 (default: %(default)s)")
    r.add_argument("--clear-gap", type=float, default=12,
                   help="an earlier cheapest listing counts as sold if the next good scan within this many "
                        "hours shows it gone (shown as N clr); 0 = off (default: %(default)s)")
    r.add_argument("--require-cleared", action="store_true",
                   help="off by default: skip thin items with no earlier listing sold near the resale price")
    r.add_argument("--unproven", action="store_true", help="undo --require-cleared")
    r.add_argument("--cap-cleared", action="store_true",
                   help="off by default: cap the resale price at the median price of earlier listings that sold")
    r.add_argument("--family", type=float, default=1.5,
                   help="random-suffix items: unless sales back it, cap the usual price at this times the other "
                        "suffixes' cheapest price, adjusted for how much dearer this suffix usually is; 0 = off "
                        "(default: %(default)s)")
    r.add_argument("--premium-items", type=int, default=5,
                   help="a suffix needs to be seen on this many items to get its own premium for --family; "
                        "otherwise 1 (default: %(default)s)")
    r.add_argument("--thin-stale", type=float, default=48,
                   help="thin items: no deal if the price was this cheap in a complete scan within this many "
                        "hours; 0 = off, as does --all (default: %(default)s)")
    r.add_argument("--no-other-listing", action="store_true",
                   help="with 1-2 units listed, don't cap the resale price at the other listing")
    r.add_argument("--thin-resale", type=float, default=0.85,
                   help="relist thin items at this share of the usual price, or at the next listing up if "
                        "that's lower; 1 = off (default: %(default)s)")
    r.add_argument("--vendor", action="store_true",
                   help="mark deals at or under the vendor price in the item's data; some of those items can't be "
                        "sold to a vendor at all, so check in the game first")
    r.add_argument("--no-vendor", action="store_true", help=argparse.SUPPRESS)
    r.add_argument("--no-listings", action="store_true",
                   help="ignore recorded individual listings (sell-through of thin items)")
    s.set_defaults(func=cmd_deals)

    s = sub.add_parser("daily", parents=[common],
                       help="daily prices from Auctionator: one item, or the whole market's price level")
    s.add_argument("item", nargs="?", help="item name, ID or key (omit for the whole market)")
    s.set_defaults(func=cmd_daily)

    s = sub.add_parser("hourly", parents=[common], help="one item's price profile by hour of day")
    s.add_argument("item", help="item name (or part of it), item ID, or key like 12345:678")
    s.add_argument("--metric", choices=store.METRICS, default="p10")
    s.add_argument("--include-broken", action="store_true", help=_INCLUDE_BROKEN_HELP)
    s.add_argument("--source", choices=("game", "umbral"), default="game",
                   help="game snapshots, or Umbral Market prices from 'fetch' (--metric min = lowest buyout, "
                        "otherwise market value) (default: %(default)s)")
    s.set_defaults(func=cmd_hourly)

    s = sub.add_parser("history", parents=[common], help="one item's prices in every snapshot")
    s.add_argument("item")
    s.add_argument("--source", choices=("game", "umbral", "umbral-daily"), default="game",
                   help="game snapshots, or Umbral Market hourly or daily prices from 'fetch' "
                        "(default: %(default)s)")
    s.set_defaults(func=cmd_history)

    s = sub.add_parser("export", parents=[common], help="export everything to a CSV (for Excel/pandas)")
    s.add_argument("out", help="output CSV path")
    s.set_defaults(func=cmd_export)
    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    conn = store.connect(args.db)
    try:
        args.func(args, conn)
    finally:
        conn.close()
