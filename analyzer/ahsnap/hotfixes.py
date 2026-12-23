"""Blizzard's hotfix notes for WoW: Forever, so the advice knows when a change moved a price.

One forum thread holds every note, newest first, under a heading for each day. fetch() reads it (at
most once every CHECK_EVERY), and stores each line with the day it belongs to and when it was first
seen. A line touches an item when it names it; other lines can matter to the whole market (the
auction house, vendors, herbs, consumables). Player reports of bugs are not in the notes.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser

from . import umbral

THREAD = "https://us.forums.blizzard.com/en/wow/t/2403040"
CHECK_EVERY = 3 * 3600
RETRY = 1800                       # after a failure
RECENT_DAYS = 7                    # a price is suspect for this long after a hotfix names the item
MARKET = re.compile(r"auction|deposit|vendor|sell (?:price|value)|\bherbs?\b|consumable|elixirs|flasks|potions"
                    r"|bind-on-pickup|soulbound|craftsman's writ", re.I)
SCHEMA = """
CREATE TABLE IF NOT EXISTS hotfixes (
    day        TEXT NOT NULL,       -- YYYY-MM-DD, the note's heading
    line       TEXT NOT NULL,
    first_seen INTEGER NOT NULL,    -- unix seconds; 0 for lines that were there at the first check
    PRIMARY KEY (day, line)
);
"""
_DAY = re.compile(r"^(January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}, 20\d\d$")


class _Lines(HTMLParser):
    """The text of each heading, paragraph and list item, without that of lists inside it."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self.stack: list[list[str]] = []

    def handle_starttag(self, tag, attrs):
        if tag in ("li", "p", "h1", "h2", "h3"):
            self.stack.append([])

    def handle_endtag(self, tag):
        if tag in ("li", "p", "h1", "h2", "h3") and self.stack:
            text = " ".join("".join(self.stack.pop()).split())
            if text:
                self.lines.append(text)

    def handle_data(self, data):
        if self.stack:
            self.stack[-1].append(data)


def parse(cooked: str) -> list[tuple[str, str]]:
    """[(day, line)] from the thread's first post."""
    p = _Lines()
    p.feed(cooked)
    out, day = [], None
    for line in p.lines:
        if _DAY.match(line):
            day = datetime.strptime(line, "%B %d, %Y").strftime("%Y-%m-%d")
        elif day and len(line) > 15:       # shorter ones are section names
            out.append((day, line))
    return out


def fetch(conn: sqlite3.Connection, transport=None, now: float | None = None) -> int | None:
    """Store new lines; returns how many, or None when it is too soon to look again."""
    now = time.time() if now is None else now
    conn.executescript(SCHEMA)
    last = dict(conn.execute("SELECT key, value FROM meta WHERE key IN ('hotfixes_checked', 'hotfixes_tried')").fetchall())
    if now - float(last.get("hotfixes_checked", "-inf")) < CHECK_EVERY or now - float(last.get("hotfixes_tried", "-inf")) < RETRY:
        return None
    with conn:
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('hotfixes_tried', ?)", (str(int(now)),))
    _, _, body = (transport or umbral._urlopen)(THREAD + ".json", {"User-Agent": "wow-ahsnapshot"}, 30)
    lines = parse(json.loads(body)["post_stream"]["posts"][0]["cooked"])
    if not lines:
        raise ValueError("no dated notes found in the hotfix thread")
    first = conn.execute("SELECT COUNT(*) FROM hotfixes").fetchone()[0] == 0
    with conn:
        new = conn.executemany("INSERT OR IGNORE INTO hotfixes VALUES (?, ?, ?)",
                               [(d, x, 0 if first else int(now)) for d, x in lines]).rowcount
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('hotfixes_checked', ?)", (str(int(now)),))
    return new


def _rows(conn, since_day: str, until_day: str):
    try:
        return conn.execute("SELECT day, line, first_seen FROM hotfixes WHERE day >= ? AND day <= ? ORDER BY day DESC, rowid",
                            (since_day, until_day)).fetchall()
    except sqlite3.OperationalError:       # never fetched
        return []


def _names(names: list[str]) -> re.Pattern:
    """Matches any of the names, in the plural too, whichever apostrophe the note uses."""
    return re.compile(r"\b(?:" + "|".join(re.escape(n).replace("'", "['\u2019]") for n in names) + r")(?:e?s)?\b", re.I)


def naming(conn: sqlite3.Connection, name: str, at: date, days: int = RECENT_DAYS) -> tuple[str, str] | None:
    """(day, line) of the newest note in the last `days` that names an item."""
    pattern = _names([name])
    for day, line, _ in _rows(conn, str(at - timedelta(days=days)), str(at)):
        if pattern.search(line):
            return day, line
    return None


def touching(conn: sqlite3.Connection, names: list[str], at: date, days: int = 14) -> list[dict]:
    """Notes of the last `days` that name one of the items or can move the whole market, newest first."""
    pattern = _names(names) if names else None
    return [{"day": day, "line": line, "named": bool(pattern and pattern.search(line)), "first_seen": seen}
            for day, line, seen in _rows(conn, str(at - timedelta(days=days)), str(at))
            if (pattern and pattern.search(line)) or MARKET.search(line)]


def checked(conn: sqlite3.Connection) -> datetime | None:
    row = conn.execute("SELECT value FROM meta WHERE key = 'hotfixes_checked'").fetchone()
    return datetime.fromtimestamp(float(row[0]), timezone.utc) if row else None
