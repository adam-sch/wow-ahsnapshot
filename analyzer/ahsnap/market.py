"""What every module agrees on about the market and the player: time zone, fees and hours."""

from __future__ import annotations

from zoneinfo import ZoneInfo

HOUSE = "Alliance"
PLAN_TZ = ZoneInfo("America/Los_Angeles")      # the player's clock, whatever --tz says
DAY_START_HOUR = 4                 # a playing day runs 04:00-03:59
CUT = 0.05                         # the faction auction house's cut of a sale
PLAYER_HOURS = range(9, 24)        # labels of the feed's scans between 09:30 and midnight
STALE_AFTER = 3 * 3600             # seconds; older prices give no advice


def g(copper) -> str:
    """Gold, with a third decimal under 1 g and a fourth under 10 s, so a rounded limit is never a silver too high."""
    if copper is None:
        return "-"
    return f"{copper / 10000:.{4 if 0 < abs(copper) < 995 else 3 if 0 < abs(copper) < 9995 else 2}f}g"



def coin(copper) -> str:
    """As the game says it: "9s 93c", "2g 44s 80c", "12g 34s", "150g". Rounded down, so a limit is never too high."""
    if copper is None:
        return "-"
    c = int(abs(copper))
    parts = [(c // 10000, "g"), (c // 100 % 100, "s"), (c % 100, "c")][:1 if c >= 1000000 else 2 if c >= 100000 else 3]
    return ("-" if copper < 0 and c else "") + (" ".join(f"{n}{u}" for n, u in parts if n) or "0c")