# AHSnapshot

WoW: Forever auction house snapshot addon (`addon/AHSnapshot`, Lua 5.1) plus a Python price analyzer (`analyzer/`, stdlib only). See README.md for usage.

## Git commits and pull requests

- Commits are authored by adam-sch using the normal git identity. Never add a co-author.
- Never add Claude/AI attribution anywhere: no "Co-Authored-By: Claude ..." trailers in commit messages, and no "Generated with Claude Code" (or similar) lines in PR descriptions, PR or issue comments, or release notes.
- Leave git's commit-signing settings as they are (don't add --no-gpg-sign or -S).

## Project notes

- Read `WORKLOG.md` first: where the data is, what changed last, and what is next. Add an entry at the end of each work session.

- Game client: WoW: Forever, installed at `C:\Program Files (x86)\World of Warcraft\_forever_`. TOC interface `16001`; uses the modern `C_AuctionHouse` replicate (full-scan) API.
- The server allows one full scan per account every 15 minutes. AHSnapshot starts the scan itself on AH open. Auctionator is installed too, but its own full scan (autoscan / replicate scan) is off on every PC as of 2026-12; if it is ever turned on, the addon records that scan instead of competing for the cooldown.
- Addon test (no game needed): `python tests/addon_sim.py` runs the real addon under LuaJIT with a mocked WoW API (needs `pip install lupa`).
- Analyzer: `python analyzer/ahs.py -h`.
- Before advice that costs gold goes into the addon, the dashboard or a phone alert, follow the checklist in `docs/GAME-FACTS.md`: prove the game rule (one unit tried in the game), read the hotfix notes (`python analyzer/ahs.py hotfixes`), and test on days with today's rules.
