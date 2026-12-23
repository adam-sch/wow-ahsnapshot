"""Puts the dashboard's parts into one file: analyzer/ahsnap/dashboard.html.

page.html is the page (layout, data, behaviour); rooms.js paints the rooms and frames, characters.js holds
the orc, the dwarf, the peons and the guests, sprites.js and goods.js the coins and the item icons. All of it
is drawn for this page. Run after changing any of them, then tests/page_test.py.

Run: python tools/dashboard/build.py
"""

from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent.parent / "analyzer" / "ahsnap" / "dashboard.html"


def build() -> str:
    page = (HERE / "page.html").read_text(encoding="utf-8")
    for mark, name in (("/*SPRITES*/", "sprites.js"), ("/*GOODS*/", "goods.js"), ("/*ROOMS*/", "rooms.js"),
                       ("/*CHARACTERS*/", "characters.js")):
        part = (HERE / name).read_text(encoding="utf-8")
        if page.count(mark) != 1 or "</script" in part:
            raise SystemExit(f"{name}: its mark is missing from page.html, or it would end the script")
        page = page.replace(mark, part)
    if page.count("__DATA__") != 1:
        raise SystemExit("page.html must hold __DATA__ once")
    return page


if __name__ == "__main__":
    OUT.write_text(build(), encoding="utf-8")
    print(f"{OUT}: {OUT.stat().st_size // 1024} KB")
