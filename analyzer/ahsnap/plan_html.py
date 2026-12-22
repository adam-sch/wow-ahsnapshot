"""The trading dashboard: one self-contained web page with what to do now, the trading week, what you
hold, the weekend basket and the price history of every item in the plan. No outside files.

The page is written by `ahs.py plan --html FILE`, and by every `import` with plan export on."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import hotfixes, ledger, rhythm, umbral
from .plan import (ACTIVE, CUT, DAYS, SPIKE_PEAK_HOURS, TRADES, TRIAL, Line, Plan, _points, break_even, to_list, week,
                   weekend_text)

HOURLY_DAYS = 8                    # a full week of hourly prices, however late in the day it is
DAILY_DAYS = 45
RECENT_TRADES = 12
_ORDER = {"BUY": 0, "LIST": 1, "WAIT": 2, "HOLD": 3, "SKIP": 4}
_HOUSE = "Alliance"


def page_data(conn: sqlite3.Connection, plan: Plan, extras: dict | None = None, guide=()) -> dict:
    """Everything the page shows. Prices are copper; times are unix seconds."""
    at = int(plan.at.timestamp())
    items: dict[str, dict] = {}
    for tp in plan.trades:
        bar_key = tp.trade.items[1].key if tp.trade.kind == "smelt" else None
        for ln in tp.lines:
            if ln.key in items:
                continue
            sells = ln.key == bar_key
            items[ln.key] = _history(conn, ln.key, at) | {
                "key": ln.key, "name": ln.name, "action": ln.action, "now": ln.now_price,
                "limit": None if sells else ln.buy_limit,
                "list": None if tp.trade.kind == "smelt" and not sells else ln.list_price,
                "units": ln.units, "blocked": ln.blocked, "held": ln.held, "listed": ln.listed, "cost": ln.unit_cost, "even": break_even(ln),
                "hours": ln.hours, "deposit": to_list(ln) * ln.deposit, "toList": to_list(ln), "gain": _gain(ln), "reason": ln.reason,
                "kind": tp.trade.kind, "nextList": tp.next_list, "record": ln.record,
                "buySlots": _spans(tp.trade.buy_slots), "listSlots": _spans(tp.trade.list_slots), "note": tp.trade.note if ln.action != "SKIP" else ""}
    held = _holdings(conn, at, items)
    for i in items.values():      # how many of the last 72 hours the cheapest listing was at the list price or above
        lows = [x for x in i.pop("lows") if x]
        i["reached"] = [sum(x >= i["list"] for x in lows), len(lows)] if i["list"] and lows else None
    order = sorted(items.values(), key=lambda i: (_ORDER.get(i["action"], 9), (i["now"] or 1e12) / (i["limit"] or 1)))
    buys = [i["name"] for i in order if i["action"] == "BUY"]
    lists = [i["name"] for i in order if i["action"] == "LIST"]
    title = ("Buy " + _join(buys) + " now" if 0 < len(buys) < 4 else f"{len(buys)} things to buy now" if buys
             else "Time to list " + _join(lists) if 0 < len(lists) < 4 else f"{len(lists)} things to list now" if lists
             else "Nothing to buy or list right now")
    results = [ledger.result(conn, k, at) for k in ledger.traded_keys(conn)]
    return {"title": title, "at": at, "through": int(plan.data_through.timestamp()) if plan.data_through else None,
            "gold": plan.gold, "stock": plan.held_g, "free": max(0.0, plan.gold - plan.held_g), "trial": TRIAL,
            "profit": sum(r.profit for r in results), "fees": sum(r.lost_deposits for r in results),
            "soldUnits": sum(r.matched for r in results),
            "week": week(plan), "times": rhythm.table(conn, [i.key for t in TRADES for i in t.items] + [h["key"] for h in held], plan.at),
            "rush": [SPIKE_PEAK_HOURS[0], SPIKE_PEAK_HOURS[-1] + 1],
            "notesOld": plan.notes_old, "weekendTest": weekend_text(plan.weekend),
            "hotfixes": [{k: n[k] for k in ("day", "line", "named")} for n in sorted(hotfixes.touching(
                conn, [i["name"] for i in order], plan.at.date()), key=lambda n: (n["day"], n["named"]), reverse=True)[:12]],
            "items": order, "holdings": held, "trades": _trades(conn, at), "credit": umbral.CREDIT,
            "guide": [[g.name, g.buy, g.sell, g.week, g.sure, round((g.margin or 0) * 100), g.now, round(g.sold)]
                      for g in sorted(guide, key=lambda g: -(g.margin or 0) * g.buy * min(g.sold, 200) * (g.sure > 1))],
            "commands": [], "pcs": []} | (extras or {})


def _spans(slots: dict | None) -> dict:
    """{weekday: [first hour, hour after the last]}"""
    return {d: [slots[d].start, slots[d].stop] for d in DAYS if d in slots} if slots else {}


def _history(conn: sqlite3.Connection, key: str, at: int) -> dict:
    """The item's market value: by the hour for a week, and by the day for six weeks."""
    hours = [p for p in _points(conn, key, at, HOURLY_DAYS) if p["mkt"]]
    today = datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d")     # daily rows are UTC days; this one isn't over
    days = [d for d in umbral.daily(conn, key, house=_HOUSE, since=at - DAILY_DAYS * 86400) if d["mkt"] and d["day"] < today]
    return {"t": [p["ts"] for p in hours], "p": [p["mkt"] for p in hours],
            "low": hours[-1]["minp"] if hours else None, "lows": [p["minp"] for p in hours if p["ts"] > at - 72 * 3600],
            "d": [d["day"] for d in days], "dp": [d["mkt"] for d in days]}


def _holdings(conn: sqlite3.Connection, at: int, items: dict[str, dict]) -> list[dict]:
    """What you hold by your recorded trades, in the plan or not. Adds the history of items outside it."""
    out = []
    for key in ledger.traded_keys(conn, at - ledger.MAX_AGE * 86400):
        r = ledger.result(conn, key, at)
        if not r.position.units:
            continue
        name = conn.execute("SELECT name FROM items WHERE key = ?", (key,)).fetchone()
        if key not in items:
            history = _history(conn, key, at)
            items[key] = history | {
                "key": key, "name": (name and name[0]) or key, "action": "HOLD", "now": history["low"], "limit": None,
                "list": None, "units": 0, "held": r.position.units, "listed": r.listed, "cost": r.position.unit_cost,
                "even": break_even(_as_line(r)), "hours": 24, "deposit": 0, "toList": 0, "gain": None,
                "reason": "not in the plan", "kind": "own", "nextList": "", "note": ""}
        low, cost = items[key]["low"], r.position.unit_cost
        sales = umbral.sales(conn, key)
        sold = sales["sold_per_day"] if sales else None
        out.append({"key": key, "units": r.position.units, "listed": r.listed, "cost": cost,
                    "days": r.position.units / sold if sold else None,
                    "even": break_even(_as_line(r)), "low": low,
                    "value": low * (1 - CUT) * r.position.units if low else None,
                    "gain": (low * (1 - CUT) - cost) * r.position.units - r.lost_on_held if low and cost else None})
    return sorted(out, key=lambda h: -(h["value"] or 0))


def _as_line(r: ledger.ItemResult) -> Line:
    line = Line(r.key, "", "HOLD", held=r.position.units, unit_cost=r.position.unit_cost)
    line.lost = r.lost_on_held / line.held if line.held else 0.0
    return line


def _trades(conn: sqlite3.Connection, at: int) -> list[dict]:
    rows = conn.execute(
        "SELECT t.ts, t.kind, COALESCE(i.name, t.key), t.qty, t.amount, t.extra FROM trades t "
        "LEFT JOIN items i ON i.key = t.key WHERE t.ts <= ? ORDER BY t.ts DESC, t.seq DESC LIMIT ?", (at, RECENT_TRADES))
    return [{"ts": ts, "kind": kind, "name": name, "qty": qty,
             "each": None if amount is None else amount if kind == "P" else (amount - (extra or 0)) / qty,
             "total": None if amount is None else amount * qty if kind == "P" else amount - (extra or 0)}
            for ts, kind, name, qty, amount, extra in rows]


def _gain(ln) -> float | None:
    """Copper gained after the cut if what the line says to buy, or what you hold, sells at the list price.
    The deposit of that listing comes back with the sale; deposits lost before it are counted."""
    if not ln.list_price:
        return None
    if ln.action == "BUY":
        return ln.units * (ln.list_price * (1 - CUT) - ln.now_price)
    return ln.held * (ln.list_price * (1 - CUT) - ln.unit_cost - ln.lost) if ln.held and ln.unit_cost else None


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def held_keys(conn: sqlite3.Connection, at: int) -> list[str]:
    """Plain items you traded lately, so their hourly history can be downloaded too."""
    return [k for k in ledger.traded_keys(conn, at - ledger.MAX_AGE * 86400) if k.isdigit()
            and ledger.result(conn, k, at).position.units]


def render(conn: sqlite3.Connection, plan: Plan, extras: dict | None = None, guide=()) -> str:
    # "<" escaped, so no text in the data can close the script element
    data = json.dumps(page_data(conn, plan, extras, guide), separators=(",", ":")).replace("<", "\\u003c")
    return TEMPLATE_FILE.read_text(encoding="utf-8").replace("__DATA__", data)


TEMPLATE_FILE = Path(__file__).with_name("dashboard.html")
__all__ = ["ACTIVE", "held_keys", "page_data", "render"]
