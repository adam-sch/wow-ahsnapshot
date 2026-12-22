# AHSnapshot

Two parts:

| Part | What it does |
|---|---|
| `addon/AHSnapshot/` | WoW: Forever addon. Every time you're at the auction house it records a price snapshot of the **entire** AH (one full scan). |
| `analyzer/` | Python tool (no dependencies, Python 3.10+). Imports those snapshots into a SQLite database and analyzes them, e.g. which items are cheaper or pricier at night than during the day. |

## 1. Install the addon

Copy the `addon/AHSnapshot` folder to:

```
C:\Program Files (x86)\World of Warcraft\_forever_\Interface\AddOns\AHSnapshot
```

It targets the Forever client (`## Interface: 16001`, modern `C_AuctionHouse` API, same approach Auctionator uses).

## 2. Collect data in game

- **Open the auction house.** After about 2 seconds the addon requests a full scan and records it. Chat shows `Saved snapshot #N: … auctions, … items`.
- **The server allows one full scan per account every 15 minutes.** If you reopen the AH sooner, the addon tells you when the next one is allowed.
- **Staying at the AH?** While the window stays open, the addon scans again each time the cooldown runs out, so a long trading session gives a snapshot every 15 minutes. It never does anything else on its own; closing the AH stops it. Turn it off with `/ahs repeat off`.
- **Auctionator compatibility.** If Auctionator's own full scan on AH open is turned on, AHSnapshot sees that scan and records it too, instead of competing for the cooldown. You get a snapshot either way.
- **The "Snapshot" button** below the AH window starts a scan manually. Hover over it for status.
- **Keep the AH open** for a few seconds until the "Saved snapshot" message appears. If more than 5% of the auctions can't be read (item data never loaded, or the AH was closed mid-scan), the addon discards the snapshot and says why, rather than saving one with prices missing.
- **Data is written to disk only when you log out or `/reload`.**

| Command | |
|---|---|
| `/ahs` or `/ahs status` | scan progress, snapshot count, last snapshot, cooldown |
| `/ahs scan` | scan now (if the cooldown allows) |
| `/ahs cancel` | abandon the snapshot being recorded |
| `/ahs auto on\|off` | toggle the automatic scan on AH open |
| `/ahs repeat on\|off` | while the AH stays open, scan again each time the 15-minute cooldown runs out (default on; needs auto-scan on; one chat line per scan) |
| `/ahs buys on\|off` | after a scan, show what is on sale at or under your plan's limits (default on); also says how old the list is |
| `/ahs overview on\|off\|reset` | the panel beside the auction house (default on); `reset` moves it back to its place |
| `/ahs prices on\|off` | usual prices on item tooltips (default on); also says how old they are |
| `/ahs trades on\|off` | record your own auction house trades (default on); `/ahs trades` shows the latest five |
| `/ahs max <n>` | how many snapshots to keep in the game file (default 30, oldest dropped first; each is ~1.5 MB there, so move them out with `import`/`push`) |
| `/ahs clear yes` | delete stored snapshots (import them first!) |

**Your own trades** (0.7.0 and later): the addon notes what you buy and post at the auction house, and each sale when you take its money from the mail. It only watches: it never buys, posts or takes mail. `ahs.py trades` and `ahs.py plan` use the records. They are kept when you clear snapshots.

**Update to 0.7.0 before collecting many scans.** The game can't load an addon file with more than 262,144 different values. It then starts with an empty file and overwrites the full one. Versions before 0.7.0 reached that after about 13 to 15 scans. 0.7.0 stores each scan as a few long strings and repacks older scans at login.

**What's stored per snapshot:** time, realm, your faction, which auction house it was (Alliance, Horde, or Neutral for the goblin houses in Booty Bay, Gadgetzan and Everlook), the zone and auctioneer, and for each item: number of auctions, total quantity, and unit buyout prices (min, 10th/25th/50th percentile weighted by quantity, max).
- Random-suffix gear ("of the Bear" / "of the Monkey") is tracked separately, keyed as `itemID:<suffix>` (e.g. `15216:of the Bear`). The suffix comes from the item's name, because Forever item links don't carry a suffix ID.
- Snapshots recorded by addon version 0.1 merged all suffixes of an item together; the analyzer skips them on import.
- **Goblin auction houses are a separate market.** Versions before 0.4 recorded only your faction, so a Booty Bay scan was stored as an Alliance or Horde one. The analyzer spots those by size: a snapshot with under 40% of the auctions of the faction snapshots around it (within a week) is treated as Neutral. `snapshots` marks them `(guessed)`. Every analysis keeps each realm and auction house apart; `--house Neutral` (or `--faction`) picks one.
- Since 0.5.0, also stored:
  - each item's **vendor sell price** (once per item, not per snapshot);
  - **individual listings** of thin single-unit items (gear): every auction's buyout and time left, for items with at most 6 auctions where at least one is 50 silver or more. Comparing two scans then shows which listings went before they could have expired, i.e. sold or were cancelled, rather than sat unsold;
  - per snapshot, how many auctions never loaded and whether the AH was closed mid-scan.
- A snapshot takes roughly 1.5 MB in the game file, about a third of it individual listings.
- The analyzer's database keeps the long-term history. Import regularly and you can keep the in-game file small.

## 3. Analyze

From the `analyzer` folder (or pass the full path to `ahs.py`):

```bash
python ahs.py import
```

This auto-finds `…\_forever_\WTF\Account\*\SavedVariables\AHSnapshot.lua` and is safe to run repeatedly, because already-imported snapshots are skipped. Data goes into `analyzer/ahsnapshot.sqlite`.

```bash
python ahs.py snapshots
```

Lists snapshots and shows how many you have at each hour of the day. Day/night comparisons need visits at both times. Incomplete scans are marked, with the share of auctions recorded without a buyout: older addon versions saved some scans with up to 30% of the prices missing. Those scans are left out of `daynight` and `hourly` (`--include-broken` uses them), and `deals` never uses one to judge what sold.

```bash
python ahs.py daynight
```

Shows the whole market at night versus day, then which items are cheaper at night (buy then) and which are pricier (sell then).

**How it compares:** each night is compared with the average of the day before and the day after it. Prices on this server drift (they fell about 2% a day in the first week). Lumping all night snapshots against all day snapshots would make every night look cheaper than the morning before it. Comparing with both neighbouring days cancels a steady trend. So a night only counts if you have a snapshot in the day window, then the night window, then the next day's day window.

Useful options:
- `--night 22-6` and `--day 9-18` (defaults) set the windows, in local hours with the end hour excluded.
- `--min-nights 3`: how many such nights an item must be measured on.
- `--min-qty 5`: skip items with fewer units listed than this. Thin items swing wildly when one seller lists or buys.
- `--min-effect 5` and `--agree 80` decide which items get listed: at least a 5% difference on a typical night, with at least 80% of nights agreeing.
- `--metric min|p10|p25|p50`: which price to compare. The default is `p10`, which is less noisy than the single cheapest auction.
- `--min-price`, `--csv out.csv` (every measured item, with each night's change), `--realm`, `--faction`, `--days 14`, `--tz America/New_York`.

```bash
python ahs.py deals
```

Deal finder: listings in your newest snapshot that are well below the item's usual price, ranked by estimated profit.
- **Usual price** is the typical price of the cheapest listings in the last 14 days (`--history`).
- **Buy** says how many units are provably that cheap. A snapshot keeps a summary per item, not every listing, so "5 at <= 40g" is a minimum.
- **Resell at** is the usual price, or the next listing up if that's cheaper. **Est. profit** is buying those units and relisting there, minus the 5% AH cut. Deposits aren't counted.
- By default it shows only listings that are new since the previous snapshot. A cheap listing that has sat there for hours is usually a price drop nobody is buying, not a deal (`--all` shows them anyway).
- It skips items with a jumpy usual price (`--max-spread`, default 0.5), items seen in fewer than 6 earlier snapshots (`--min-seen`), cases where the whole market just got cheaper, and profits under 1 gold (`--min-profit`).
- `--discount 30` (default) sets how far under the usual price counts as a deal. `--csv deals.csv` writes every deal.
- These are asking prices, not sales. A snapshot can't see what actually sells.

**Checks against overpriced listings.** For gear, the "usual price" is often only what one seller asks: a listing that never sells sits in scan after scan and makes a normal price look 80% off. So *thin* items get stricter treatment: random-suffix gear with a median of 6 units listed or fewer (`--thin-suffix`), and other items with 3 or fewer (`--thin`). Stackables keep the plain usual price.
- An unchanged listing counts once, not once per scan it sits in, and the item must have been seen on at least 2 days (`--min-days`).
- The usual price is the lower quartile of each day's cheapest price over 30 days (`--thin-quantile`, `--thin-history`), after leaving out prices over 3 times the median (`--trim`).
- Random-suffix gear is capped at 1.5 times the item's other suffixes, allowing for suffixes that are usually worth more or less (`--family`).
- A deal is dropped if the item was already that cheap in any scan in the last 48 hours (`--thin-stale`).
- Resale is 85% of the usual price (`--thin-resale`), or just under the next listing up if that's lower.
- Plain item IDs of random-suffix items are skipped: they pool listings whose suffix hadn't loaded yet (`--keep-pooled` keeps them).

The **evidence** column says what backs each deal: days seen, cheapest listings that went by the next scan without reappearing at the same price (`N clr`), listings that went before they could have expired (`sold N`, from addon 0.5.0 data), and, with `--vendor`, `vendor` when the vendor price in the item's data is at least the buy price (some such items can't be sold to a vendor at all, so check first). A line under the table counts what each check cast out. `--loose` turns every check off, which gives the original deal finder for comparison.

```bash
python ahs.py deals --backtest
```

Replays every past snapshot that has another one within 3 hours after it (incomplete scans are skipped as the next scan). It shows how many flagged deals were gone by then, next to how often an ordinary, normally priced cheapest listing disappears. "Gone" can mean bought, cancelled or expired. The further the deal rate is above the normal rate, the more other players are treating them as real deals. Use it to check whether settings like `--discount` or `--all` pick better deals.

```bash
python ahs.py daily
python ahs.py daily "Runecloth"
```

Daily prices from **Auctionator**, if it's installed. Auctionator keeps, per item, the lowest and highest cheapest-listing price it saw on each day and the most units listed, but only for three weeks. `import` copies those days into the database for good. It reads them from this PC's `Auctionator.lua` and from `<shared folder>/auctionator/*.lua`, and `push` (and `ahs-upload.ps1`) put one dated copy per day there.
- With an item, `daily` lists that item's days. Without one, it shows the whole market's price level by day. Each day is compared with an earlier day on the items listed on both, and the changes are chained.
- It's one price per day with no time of day, so it fills in trends and history, not the day/night comparison. Auctionator files every visit under your realm and faction, so a day's high can include a goblin auction house visit.
- Random-suffix gear is matched by suffix name using the suffix list in your Auctionator install (`Data_Forever/Suffixes.lua`); without it those items keep keys like `15216:#7`.
- Auctionator names the realm after its ruleset (`PvP`). `config --realm-alias "PvP=Realm Name"` analyzes it with the snapshots.

```bash
python ahs.py hourly "Black Lotus"
```

One item's price and supply at each hour of the day.

```bash
python ahs.py history "Runecloth"
```

One item's prices in every snapshot.

```bash
python ahs.py export all.csv
```

Everything as one CSV (with local hour and weekday columns) for Excel or pandas.

**How to read the day/night output:**
- `each night` lists every night's change for the item.
- `nights` shows how many of them agree, e.g. `3/3`.
- `p` is a sign test over those nights. It can't get small with few nights: 3 out of 3 is still `p = 0.25`, and you need about 6 out of 6 to get under 0.05.
- The report also estimates how many items would pass the filters by chance alone. It does this by randomly swapping night and day.
- While the real count is close to that estimate, most listed items are luck. Two or three weeks of visits that cover day, night, and the next day will separate the real patterns from luck.

### Hourly prices without scanning (Umbral Market)

[Umbral Market](https://umbralmarket.com/forever) publishes every WoW: Forever auction house about once an hour through a free API. The analyzer can download it, so you get hourly prices without opening the auction house in game. It is off by default.

```bash
python ahs.py config --umbral us:A:alliance,neutral
python ahs.py fetch --history --hourly-items 150
```

- `--umbral REGION:SET:FACTION[,FACTION]` picks the houses. The set is the realm type (in `us`, `A` is PvP and `B` is PvE); a faction is `alliance`, `horde` or `neutral`. `config --umbral ""` turns it off.
- `fetch` stores each house's latest scan when a newer one has been published (at most one download per house an hour). `import` does the same for the configured houses, and only warns if the download fails.
- `--history` adds up to 90 days of daily prices for every plain item; `--hourly-items N` adds 7 days of hourly prices for the N stackable items with the most auctions.
- `history "Runecloth" --source umbral` (or `umbral-daily`) and `hourly "Runecloth" --source umbral` show these prices. They are kept in their own tables and are never mixed into the game snapshots.
- Prices are lowest buyout, market value (average of the cheapest 15% of units) and median. Sales figures come from TradeSkillMaster via the same API.
- The data stays in your local database. Don't republish it as a price feed, and credit it wherever you show it: [Data by Umbral Market](https://umbralmarket.com/forever).

### Daily trading plan

```bash
python ahs.py plan              # what to buy and list now
python ahs.py plan --gold 300   # budgets scale with the gold you trade with (default 600)
python ahs.py config --plan-gold 200   # a lasting limit, what you hold included
python ahs.py plan --at "2026-12-20 09:00" --out plan.txt
python ahs.py plan --html plan.html   # the dashboard: what to do now, holdings, a week and six weeks of prices
python ahs.py plan --brief      # only the BUY and LIST lines, short enough for a phone notice
python ahs.py plan --alert      # for an hourly check: only what became worth doing, once per item and day
python ahs.py plan --all        # also the parked trades
python ahs.py trades            # what you bought, posted and sold, the profit, and what you hold
python ahs.py config --plan-export on   # every 'import' also writes <shared folder>/exports/plan.txt and plan.html
```

`plan` reads the Umbral Market prices of the Alliance house and gives, for each trade, the action at this hour (`BUY`, `LIST`, `WAIT`, `HOLD` or `SKIP`), the buy limit, the list price and how many to buy. The trades come from a study of the US PvP Forever realms in December 2026:

- **Timed trades** (Scroll of Cat Familiar, Rumsey Rum Black Label, Winterfall Firewater, Dark Rune), **all tests**: raid supplies jump on most evenings between 16:30 and 19:30. Buy from 09:30 to 12:30 at or under the median price of the last 3 days, and list at 14:30 for 8 hours at 1.2 times it (or a little over your break-even price if that is higher). When the cheapest listing is already over that price, what you hold is listed at once, 1 copper under it. Firewater and Dark Rune are also bought from Friday 16:00 to Saturday 16:00, when they looked cheap, and listed from Sunday and Monday. From 2026-12-22 every evening on which a trade lists is scored, whether you traded or not, and a trade is dropped when it misses its price too often (Cat Familiar after 1 of its last 4 evenings, Dark Rune after 3, the others after 2). At most half of the gold goes into them.

The rest is **parked** (`--all` shows it), because none did better than chance on days that had no part in choosing it:

- **Weekly trade** (19 raid consumables: flasks, elixirs, potions): buy a mixed basket from Friday 16:00 to Saturday midnight, each at or under its median price of the last 3 days and only with at most 6 days of sales on the market. Keep it, and list it from Tuesday 16:00 to Thursday 16:00 at 1 copper under the cheapest, never under break even. The plan buys only when the weekend before would have made 3% or more after fees, and never puts more than half its gold in.
- **Swing items** (Pristine Black Diamond, Rumsey Rum Black Label, Heart of Fire and others): their price drops and jumps every day or two. Buy at or under the median night and morning price of the last 3 days, skip it when more than 6 days of sales are on the market, and list straight away, 1% under the middle one of the last three daily highs. Buy at most 15% of a day's sales and of the units on sale.
- **Afternoon spike** (Winterfall Firewater, Dark Rune): buyers clear these before the evening raids, and the cheapest price rises around 15:00-18:00 Pacific. Buy at any hour from 09:30 to midnight at or under the median night and morning price of the last 3 days. List between 11:00 and 15:00 at 1.25 times that price, or at the usual daily peak if that is lower.
- **Smelting**: Dark Iron needs the Black Forge inside a dungeon.

**Deposits count everywhere.** The auction house keeps the deposit of what does not sell or is cancelled, and returns it unit by unit with a sale. Forever offers 2, 8 and 24 hours, for 5%, 20% and 60% of the vendor sell price. The 24 hour rate was read off the game; the others come from [Umbral Market's fee table](https://umbralmarket.com/forever/auction-houses). So:

- The buy limit of a swing item leaves 15% (5% for the afternoon spike) after the 5% cut and one failed listing.
- Items are listed for 24 hours when that deposit is at most 2% of the price, otherwise for 8 hours. Swing items that cost more than 2% even for 8 hours are not bought.
- The plan shows the deposit of each listing and keeps gold back for it.
- Break-even prices and the profit in `ahs.py trades` include deposits lost on listings that ran out unsold. These are worked out from your recorded posts and sales.

None of these trades is proven. The timed trades were found in one week of prices. The weekly trade looked good on four weekends (11-21 to 12-12), but raids opened only about 12-09 and a hotfix followed on 12-11, so those weekends show a climb and a rebound, not a weekly rhythm. The swing and spike items were chosen and tested on the same single week, right after another hotfix; they get at most 40% of the gold. Other people may be using the same ideas.

**Checks before buying:** the plan does not buy an item that costs less than 70% of its 3-day median (find out why first), nor one that a hotfix note of the last week names. `import` reads [Blizzard's hotfix thread](https://us.forums.blizzard.com/en/wow/t/2403040) every few hours; `ahs.py hotfixes` lists the notes that matter, the dashboard shows them, and `plan --alert` reports new ones. [docs/GAME-FACTS.md](docs/GAME-FACTS.md) lists the rules of the game the plan relies on and how each is known.

Purchases are cut to the gold that is left after what you hold, best return first.

**Best times:** the dashboard shows for about 55 raid items, herbs and foods the hour they were cheapest and the later hour they sold best, the cheapest and dearest day of the week, and what trading on it would have made after fees (`analyzer/ahsnap/rhythm.py`). Each day is scored with hours chosen from the other days, and sales are counted at the cheapest listing. Most items fail this test. Days of the week rest on a few weeks only; weeks with a hotfix crash are left out.

**Dashboard:** `plan.html` is one self-contained page, with a plan for each of the next seven days. `config --share-windows "\\YOUR-NAS\share\AHSnapshot"` puts the upload commands for the gaming PCs at its top, ready to copy.

**In the game:** with plan export on, every `import` also publishes `PlanData.lua` with the addon (once `push` has published the addon itself): the plan's buy limits, the usual prices, what you hold and when to be back. The uploader brings it to each PC and `/reload` loads it. Data older than 36 hours gives no advice; usual prices are shown for 72 hours, with their age. On a Horde character or in a neutral auction house nothing is advised, because the prices are the Alliance's. The addon never buys, posts or cancels anything.

- **Tooltips** (0.9.4) show three prices for about 780 items, with how sure they are, the price at the last scan, and what reselling leaves after fees:
  - *Buy at*: a dip that comes back often (within 2 days for about 8 items in 10).
  - *Sell at*: what a listing usually gets (within 2 days for about 7 in 10).
  - *Ideal weekly sell*: reached within 7 days for about 2 in 3. Hold the stock and list it when the price is near; relisting every day costs more in deposits than it gains.
  - *Confidence* comes from how well the last ten days' prices were foreseen by the days before them. High: within 10% of the next two days' price in about 3 cases of 4. Medium: within 20%, and low: within 35%, in about 7 of 10. Greens and blues that hardly trade, random-suffix gear and items with wild prices are left out. `ahs.py guide [item]` prints the same list, and the dashboard has it too.
- **The overview** (0.9.4) opens beside the auction house. Drag it anywhere; click an item to search for it; `/ahs overview off` hides it, `reset` puts it back. It shows:
  - *List now*: what is in your bags at or over its price, with the price, the time and the profit after the cut, using the game's own deposit figure where it gives one. Never more than sells while the listing is up, and never over 1.3 times the usual selling price, however dear the others are.
  - *Buy up to*: the plan's purchases, and *Buy only if it drops* while their buying hours last.
  - *Cheap now*: up to three other items at a price they usually bounce back from, a labelled test (in the backtest about 1 in 4 lost).
  - *Wait for a better price*: the rest of your stock and the price to wait for.
  - What comes next, listings of yours that are undercut, and what you sold today.

When the addon has recorded your trades, the plan takes what you already hold off the amount to buy, and works out your break-even price from what you paid. Purchases older than 14 days no longer count as held, because units you use yourself leave no record. Trades arrive with the uploads after a `/reload`, so the plan can lag behind what you just did.

Limits are worked out again on every run from the last days of prices. Amounts are capped at 30% of what sells in a day (TradeSkillMaster's figure) and at a gold budget per trade. Hours are Pacific, and a trading day runs from 04:00 to 03:59. `fetch --history` also downloads the hourly history of the plan's items. These are patterns from a few weeks of one realm's prices, not a guarantee: a patch or a hotfix can change them overnight.

## 4. Several gaming PCs

WoW keeps addon data on each PC; nothing syncs it. So each gaming PC copies its snapshots to a shared folder (a network share or NAS), and the PC that runs the analysis imports from there.

- **Shared folder:** each snapshot becomes its own compressed file (about 350 KB), named by realm, faction and time. PCs never overwrite each other.
- **Repeats are safe:** pushing or importing again never duplicates anything.
- **The SQLite database stays local** on the analysis PC. Don't put it on the network share.

**Set up each gaming PC (once):**
1. Install Python 3.10+ and clone this repo.
2. Copy `addon/AHSnapshot` into that PC's `_forever_\Interface\AddOns`.
3. Point it at the shared folder:

```bash
python analyzer/ahs.py config --sync-dir "\\YOUR-NAS\share\AHSnapshot"
```

Run that from PowerShell or Command Prompt. Git Bash strips one of the two leading backslashes; if you use Git Bash, write the path with forward slashes instead: `//YOUR-NAS/share/AHSnapshot`. Run `python analyzer/ahs.py config` afterwards to check that it says `reachable: yes`.

**After playing on a gaming PC:** `/reload` or log out, then:

```bash
python analyzer/ahs.py push
```

Once pushed, `/ahs clear yes` in game is safe if you want to shrink the game file. The addon keeps the newest 30 snapshots by default.

**On the analysis PC:** set the same `--sync-dir` once. After that, `import` reads the shared folder and this PC's own game files:

```bash
python analyzer/ahs.py import
```

**Gaming PCs without Python:** `tools/windows/ahs-upload.ps1` copies the game file itself to `<shared folder>\raw\<PC>_<account>.lua` whenever it changes, and keeps the addon and itself up to date (see below). Set it up once per Windows user that plays, by pasting this line into PowerShell (no administrator rights needed):

```powershell
powershell -ExecutionPolicy Bypass -File "\\YOUR-NAS\share\AHSnapshot\dist\ahs-upload.ps1" -ShareDir "\\YOUR-NAS\share\AHSnapshot" -Install
```

That runs the copy the analysis PC publishes in `dist` (below). Before the first publish, use the repo's copy instead: `-File tools\windows\ahs-upload.ps1`. `-Install` copies the script to `$HOME\ahs-upload.ps1` and adds a scheduled task for that Windows user that keeps it running without a window; running it again just refreshes the task, and `-Uninstall` removes it.

**Nothing to run by hand after that.** The game writes its file only on `/reload` or logout. Windows then wakes the uploader, which sends the file within seconds and calls the analysis PC. That PC imports the file at once and answers when it is done, and the uploader fetches the new prices and limits, so the next `/reload` shows them. Nothing polls in between; the uploader does one full run every 30 minutes for prices and versions published meanwhile.

For the call, run `python analyzer/ahs.py serve` on the analysis PC (it serves the dashboard on port 3600 as well) and set its address once: `python analyzer/ahs.py config --notify-url http://YOUR-PC:3600/import`. The address reaches the uploaders with the next `push`. Without it, files wait for the next `import`. The call carries no data and can only start `import --if-new`, which does nothing unless a file has arrived. Use it on your own network only.

A task set up by an older version changes itself to this within an hour or so.

The script also copies Auctionator's `Auctionator.lua`, if there is one, to `<shared folder>\auctionator\<PC>_<account>_<date>.lua`. On the analysis PC, `import` splits each new or changed `raw` file into the usual per-snapshot files, then imports them. Only the script file is needed on the gaming PC, not the whole repo or Python.

**Automatic updates:** `push` also publishes the addon and the uploader script to `<shared folder>\dist`, with a `manifest.json` that lists each file's SHA-256 hash and the addon version. In a git checkout it publishes the last commit, not uncommitted edits, and it never replaces a newer published version with an older one (`--no-dist` turns publishing off for that run). If the analysis PC has the game installed too, `push` also brings the addon in its own game folder up to the same commit, where the addon is already installed and never to an older version (`WOW_DIR`, when set, names the one game folder to update; `--no-dist` skips this as well). Running `push` hourly on the analysis PC keeps `dist` current. On every run, each gaming PC's uploader compares `dist` with what is installed:

- **Addon:** changed files are copied into `Interface\AddOns\AHSnapshot` (into `_forever_\Interface\AddOns` if the addon isn't installed yet). Other addons are never touched. This is safe while the game runs; the game loads the new version on `/reload` or the next start.
- **Uploader:** if the published script differs, it replaces `$HOME\ahs-upload.ps1` for the next run, but only after the new script parses and passes its own `-SelfTest` in a separate PowerShell (it loads, checks its parameters and exits without copying anything). The previous copy is kept as `ahs-upload.ps1.bak`.
- A missing or unreadable manifest, a file whose hash doesn't match it, or an addon folder this user can't write to changes nothing; the data upload runs either way. `-NoUpdate` turns updating off.
- **Status:** each run writes `<shared folder>\status\<PC>_<user>.json` with the script's hash, the installed addon version and whether it matches `dist`, how many files it copied, the last update, the last error and the PowerShell version. Failing to write it never stops the run.

On the analysis PC, `python analyzer/ahs.py status` lists each PC and Windows user: when its uploader last ran, its addon version, whether it is up to date with `dist`, and its last error. PCs that upload game files but report no status are still on an older uploader and need the setup line once.

So after the one-time setup line, a committed change reaches every gaming PC that is on within about 30 minutes of the next `push`, or at the next save, and takes effect in game on `/reload`. The WoW folder, and so the addon, is shared by all Windows users on a PC, so one user's task is enough to update it; each user still needs their own task to upload their own game data.

**Moving an old database's history:** the addon keeps only its newest snapshots, so history that has rolled off a PC's game file lives only in that PC's database. `python analyzer/ahs.py push --from-db` copies every snapshot in the database to the shared folder (snapshots already there are skipped).

**Realm names:** the game sometimes reports no realm name; those snapshots are stored under realm `?`. If they belong to a named realm, `python analyzer/ahs.py config --realm-alias "?=Realm Name"` analyzes them together (stored in the database; empty name removes it).

Use `--sync-only` or `--local-only` to limit it to one source, and `--from <folder>` / `--to <folder>` to use a folder other than the configured one. `python analyzer/ahs.py config` shows the current setting and whether the folder is reachable. The setting is stored in `analyzer/ahs_config.json` (not committed); the `AHS_SYNC_DIR` environment variable overrides it.

## Tests

`tests/addon_sim.py` runs the real addon Lua under LuaJIT with a mocked WoW API (`pip install lupa`). It checks:
- Simulated AH visits over several days are recorded.
- The 15-minute cooldown is respected.
- Scans that Auctionator starts are still recorded.
- Items load late, bid-only auctions, nonexistent items, and suffix gear are handled.
- Percentiles match an independent calculation.
- Purchases, posts and sales are recorded once each, also when the server is slow or a mail is taken twice.
- Items on sale at or under the plan's limits are reported.
- The overview and the tooltips are checked in every state: no scan yet, an old or damaged file, stock bought dear, absurd listings, a crash, nothing on sale, a client without some functions.
- Scans saved by older versions are repacked at login into a file the game can load.

`tests/sync_test.py` simulates two gaming PCs pushing to a shared folder and checks that the analysis PC's import has no duplicates, handles corrupt or half-copied files, and matches a direct import exactly. It also checks raw game-file drops and `push --from-db`.

`tests/dist_test.py` checks what `push` publishes to `dist` (manifest contents and hashes, writes only on change, temporary names then rename, no downgrades, committed files only), the `status` reader and the update of a local game folder. Where Windows PowerShell or `pwsh` is available (also from WSL), it runs the uploader against a temporary game folder and share: addon install and self-update, refusal of corrupt manifests, mismatched files and scripts that fail to parse or fail `-SelfTest`, and the status file.

`tests/auctionator_test.py` builds Auctionator files in the game's format (CBOR parts inside Lua strings) and checks decoding, item keys, merging files from several PCs, realm aliases and the market index.

`tests/markets_test.py` checks that old goblin auction house snapshots are recognised by size, that houses the addon recorded are kept, realm aliases, and the upgrade of a database from an older analyzer.

`tests/daynight_test.py` builds a market whose prices fall 3% a day, with items planted 20% cheaper and 25% pricier at night, one with no night effect, and one too thin to trust. It checks that each effect is recovered and that the falling market doesn't make the neutral item look cheaper at night.

`tests/plan_test.py` builds hourly and daily prices with a known afternoon spike, evening jump, weekend dip and smelting spread, and checks the timed trades and their record, the best-times test (also on random prices, which must not look like a pattern), the swing rule, deposits, the plan's limits, list prices, trading hours and days, sales caps, holdings and break-even prices from recorded trades, alerts, and the `plan` and `trades` commands.

`tests/guide_test.py` checks the three usual prices, the weekly price in a falling market, how confidence is set and kept, what is left out, and the file the addon reads.

`tests/page_test.py` opens the dashboard in Chrome or Chromium, in four states, and fails on any script error (skipped where there is no browser).

`tests/deals_test.py` builds a small price history with known deals, price drops, jumpy items and stale listings, and checks which ones the deal finder flags, its profit estimates, and the backtest counts.

The addon simulation also writes a SavedVariables file with planted day/night price patterns:

```bash
python tests/addon_sim.py --out sim/AHSnapshot.lua
```

```bash
python analyzer/ahs.py import --file sim/AHSnapshot.lua --db sim/test.sqlite
```

```bash
python analyzer/ahs.py daynight --db sim/test.sqlite
```

The simulation is not the live client. The first in-game run is the real test, and the button position is a guess.
