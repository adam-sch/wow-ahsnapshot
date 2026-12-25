"""The dashboard: one self-contained web page with the opportunities, what you hold, the best times, price
histories and the price guide. No outside files.

The page is written by `ahs.py opps --html FILE`, and by every `import` with plan export on."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import chance, guide, hotfixes, ledger, periods, rhythm, umbral
from .market import CUT, HOUSE
from .opps import MIN_GAIN, Board, Holding, Opp

HOURLY_DAYS = 8                    # a full week of hourly prices, however late in the day it is
DAILY_DAYS = 45
RECENT_TRADES = 12
NOTE = ("Every opportunity is a test, from one or two weeks of prices. Gains are the most it can bring: in a replay of four days, evening "
        "trades brought about a third of that, and half never reached their price.")


def page_data(conn: sqlite3.Connection, board: Board, extras: dict | None = None) -> dict:
    """Everything the page shows. Prices are copper; times are unix seconds."""
    at = int(board.at.timestamp())
    items: dict[str, dict] = {}
    buys = board.buys()
    for o in sorted(board.opps, key=lambda o: o not in buys):
        if o.key not in items and o.brings >= MIN_GAIN:
            items[o.key] = _history(conn, o.key, at) | _blank(o.key, o.name) | _opp(o, o in buys)
    for h in board.stock:
        old = items.get(h.key)
        items[h.key] = (old or _history(conn, h.key, at) | _blank(h.key, h.name)) | _stock(h, bool(old and old["action"] == "BUY"))
    order = sorted(items.values(), key=lambda i: ({"BUY": 0, "LIST": 1, "WATCH": 2}.get(i["action"], 3),
                                                    (i["now"] or 0) / i["limit"] if i["action"] == "WATCH" else -(i["gain"] or 0)))
    title = ([i["name"] for i in order if i["action"] == "BUY"], [i["name"] for i in order if i["action"] == "LIST"])
    results = [ledger.result(conn, k, at) for k in ledger.traded_keys(conn)]
    stock = sum(h.held * (h.cost or 0) for h in board.stock)
    return {"title": _title(*title), "at": at, "through": int(board.through.timestamp()) if board.through else None,
            "stock": stock, "trial": NOTE,
            "profit": sum(r.profit for r in results), "fees": sum(r.lost_deposits for r in results),
            "soldUnits": sum(r.matched for r in results),
            "times": rhythm.table(conn, [h.key for h in board.stock] + [o.key for o in board.opps], board.at),
            "notesOld": board.notes_old,
            "periods": [[p.name, f"{p.first}", f"{p.last}", p.weight] for p in periods.PERIODS],
            "hotfixes": [{k: n[k] for k in ("day", "line", "named")} for n in sorted(hotfixes.touching(
                conn, [i["name"] for i in order], board.at.date()), key=lambda n: (n["day"], n["named"]), reverse=True)[:12]],
            "guideDays": guide.day_letters(board.at),
            "guide": [[g.name, g.buy if g.buy < g.sell else 0, g.sell, g.high, g.sure, g.now, round(g.flow), g.high_at, g.week, *_rated(g)]
                      for g in sorted(board.guide, key=lambda g: -g.flow * g.sell)],
            "items": order, "holdings": _holdings(board), "trades": _trades(conn, at), "credit": umbral.CREDIT,
            "commands": [], "pcs": []} | (extras or {})


def _blank(key: str, name: str) -> dict:
    return {"key": key, "name": name, "action": "HOLD", "now": None, "limit": None, "list": None, "units": 0, "held": 0, "listed": 0,
            "cost": None, "even": None, "hours": 2, "deposit": 0, "gain": None, "reason": "", "kind": "own",
            "buyFrom": None, "buyTo": None, "listFrom": None}


def _opp(o: Opp, good: bool) -> dict:
    return {"action": "BUY" if good else "WATCH", "now": o.now, "limit": o.limit, "list": o.sell, "units": o.want, "gain": o.brings,
            "hours": o.hours, "reason": o.why, "kind": o.kind, "buyFrom": o.buy_from, "buyTo": o.buy_to, "listFrom": o.list_from}


def _stock(h: Holding, buying: bool) -> dict:
    own = {"held": h.held, "listed": h.listed, "cost": h.cost, "even": h.even}
    if buying:
        return own
    small = h.action == "LIST" and h.units * h.price < MIN_GAIN          # not worth a card of its own
    lists = h.action == "LIST" and not small
    gain = h.units * (h.price * (1 - CUT) - h.cost - h.lost) if lists and h.cost else None
    return own | {"action": "LIST" if lists else "HOLD", "now": h.now, "limit": None, "list": h.price if lists else h.target,
                  "units": h.units, "hours": h.hours, "deposit": h.deposit, "gain": gain, "reason": h.why, "kind": "own", "listFrom": h.list_from}


def _rated(g: guide.Guide) -> list:
    """[buy percent, its word, high at or under, sell percent now, its word, percent at "sell at", its word]; 0 = not rated."""
    def sell(p: float | None) -> list:
        return [chance.shown(p), chance.LEVELS[chance.word(chance.shown(p))]] if p is not None else [0, 0]
    buy = [chance.buy_shown(g.good), chance.LEVELS[chance.buy_word(g.good)]] if g.good is not None else [0, 0]
    return buy + [chance.high_under(g.day, g.start, g.low) if g.good is not None and not g.glut else 0] + sell(g.sells) + sell(g.sells_at)


def _title(buys: list[str], lists: list[str]) -> str:
    return ("Buy " + _join(buys) + " now" if 0 < len(buys) < 4 else f"{len(buys)} things to buy now" if buys
            else "Time to list " + _join(lists) if 0 < len(lists) < 4 else f"{len(lists)} things to list now" if lists
            else "Nothing worth buying or listing right now")


def _history(conn: sqlite3.Connection, key: str, at: int) -> dict:
    """The item's market value: by the hour for a week, and by the day for six weeks."""
    hours = guide.points(conn, key, at, HOURLY_DAYS * 24)
    today = datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d")     # daily rows are UTC days; this one isn't over
    days = [d for d in umbral.daily(conn, key, house=HOUSE, since=at - DAILY_DAYS * 86400) if d["mkt"] and d["day"] < today]
    return {"t": [p.ts for p in hours], "p": [int(p.mkt) for p in hours],
            "low": int(hours[-1].minp) if hours else None,
            "d": [d["day"] for d in days], "dp": [d["mkt"] for d in days]}


def _holdings(board: Board) -> list[dict]:
    """What you hold by your recorded trades, dearest first."""
    out = []
    flows = {g.key: g.flow for g in board.guide}
    for h in board.stock:
        out.append({"key": h.key, "units": h.held, "listed": h.listed, "cost": h.cost, "even": h.even, "low": h.now,
                    "days": h.held / (guide.OWN_SHARE[72] * flows[h.key] / 3) if flows.get(h.key) else None,
                    "gain": (h.now * (1 - CUT) - h.cost - h.lost) * h.held if h.now and h.cost else None})
    return out


def _trades(conn: sqlite3.Connection, at: int) -> list[dict]:
    rows = conn.execute(
        "SELECT t.ts, t.kind, COALESCE(i.name, t.key), t.qty, t.amount, t.extra FROM trades t "
        "LEFT JOIN items i ON i.key = t.key WHERE t.ts <= ? ORDER BY t.ts DESC, t.seq DESC LIMIT ?", (at, RECENT_TRADES))
    return [{"ts": ts, "kind": kind, "name": name, "qty": qty,
             "each": None if amount is None else amount if kind == "P" else (amount - (extra or 0)) / qty,
             "total": None if amount is None else amount * qty if kind == "P" else amount - (extra or 0)}
            for ts, kind, name, qty, amount, extra in rows]


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def render(conn: sqlite3.Connection, board: Board, extras: dict | None = None) -> str:
    # "<" escaped, so no text in the data can close the script element
    data = json.dumps(page_data(conn, board, extras), separators=(",", ":")).replace("<", "\\u003c")
    return TEMPLATE_FILE.read_text(encoding="utf-8").replace("__DATA__", data)


TEMPLATE_FILE = Path(__file__).with_name("dashboard.html")
