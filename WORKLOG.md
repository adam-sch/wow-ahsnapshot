# Work log

Newest entry first. Each entry says where the data is, what changed, and what is next, so
work can resume from any machine.

## Task list, in the order of work (2026-12-25, night)

- [x] Phone alert when a PC has an outdated addon
- [x] Mark Christmas and other unusual days, weights at 1
- [x] What a week of prices can tell, in place of the Tuesday and Saturday peaks
- [x] Overview panel and tooltip restyled, with the last seven days as bars
- [x] Opportunities and obvious things we miss (results in the entry below)
- [x] Time left of an auction: read correctly (1 to 4: under 30 min, 2 h, 12 h, longer); the addon keeps 4 from 0.14.0 on
- [x] Phone alert: a message over 200 characters no longer loses its end, the rest comes an hour later
- [x] Remaining audits: dashboard and alerts as the player; dead code and game facts
- [x] More data: record what becomes of the player's own posts (0.15.0, entry below)
- [ ] From about 60 settled posts per chance shown (`ahs.py outcomes`; the low ones come first, high ones take weeks): compare the sell chances with what sold, correct the formula if it is as gloomy as 32 earlier posts suggest
- [ ] Waiting for the player: which outside source of data to add, if any (entry below)
- [x] After 12-26: results of the high buys since 12-22 (entry of 12-26; three-day results of the 24th follow on 12-28)
- [ ] 12-28: the high buys of 12-24 and 12-25 after three days; is a holiday buy slow, or bad? Then New Year's Eve the same way
- [ ] Waiting for the player, in the game: one Darkmoon deck from single cards (buy one Portals set, combine it, read the deposit, list the deck); what Smelt Dark Iron requires; "still up" against the Auctions tab, and the deposit against the Sell view; the date of January's Faire in the calendar; whether they have Cooking; what one artisan Craftsman's Writ pays
- [ ] Waiting for the player: a phone alert that fails to send counts as told; the cure is in the service that sends it
- [ ] Waiting for the player: whether to drop random-suffix and neutral-house rows of the price feed (the database grows by over 100 MB a day; this cannot be undone)
- [ ] When the deck trade is proven: show it in the overview, up to about January 9 (from the last two days of December's Faire to the week after, decks fell 33 to 41%; one Faire only, and hotfixes fell in those days too)
- [ ] Mid-January, after two ordinary weeks: compare the holidays with the days around them, fit the ratings again, repeat the test of the seven days, try the evening trades again

## 2026-12-26 (night): smaller high buys, with a limit on bag slots, 0.15.2

- **The player's choice:** high buys are shown from 10 g of goods (was 30 g), as long as they do not fill the bags the way Blinding Powder did (7,500 units, 375 slots of 20).
- **The limit:** 5 bag slots for each purchase rated high. The number to buy is cut to that, by the stack size the game gives (20 while unknown). What is worth less than 10 g after the cut is not offered. The overview says how many slots a purchase takes.
- **The limit costs nothing in the replay** (12-16 to 12-25, stacks of 20): 42 trades, +163 g, 74% won, against 48 trades, +151 g, 69% without it, and 11 trades, +70 g from 30 g up. The trades it drops are herbs and fish bought by the hundred, which lost a little. If everything came in stacks of 5, it would be 34 trades and +78 g; with 10 slots +165 g. Few trades, so a rule of comfort, not a proven gain.
- **The dashboard** does not know stack sizes and counts 20 to a slot; the addon has the last word.
- **Not limited:** stacks dumped far under the market and goods for an event keep their own sizes (150 g a trade, 3 s a unit at least).

## 2026-12-26 (later): the ratings and the advice checked once more, 0.15.1

A replay of 12-16 to 12-25 with the live code. Nine days, one server, most of them the days the formulas were made from: good enough to reject an idea, not to prove one.

- **The formulas stay.** Sell: 75 to 85% called, 80% sold; 45 to 55% called, 56% sold (until 12-23). A new fit, or adding pace, supply, momentum, the market's mood or the hour, changed nothing (error 0.5733 against 0.5736). Buy: no extra signal beat "high" on days left out of the fit, and its limits sit on a real slope: at the low of 24 hours 63% won, up to 1% over it 56%, 1 to 3% over it 50%.
- **Waiting for the target pays most** of ten ways to sell; selling whatever is left after 48 or 72 hours cost 3 to 6 points of return. For goods under 90% of cost after two or three days, waiting brought about 10% of the cost more than selling (better in 58% of cases). With supply up by half or more it is a toss-up. So the text for such goods now says to sell only when the gold is needed.
- **Size:** half an hour of an item's flow gives the best return, one hour still works, over two hours the gain shrinks. With about 400 g, bigger trades bring no more gold. Which of several buys comes first makes no difference.
- **Fixed, own auctions:** they counted as somebody cheaper. The dashboard now takes what is listed already off the units to list (unless that listing asks 20% or more over the cheapest), says "enough listed for now", and asks the same price when the cheapest is the player's own. The overview's "Others are cheaper than you" and the tooltip's "Sell now" do the same (0.15.1).
- **Known limit:** the analyzer knows the price of the last post only, not which of several posts sold.
- **Fixed:** with an unknown vendor price, so an unknown deposit, the number to list had no upper limit. It is now what surely sells.

## 2026-12-26: Christmas in the numbers

Every hour from 12-16 to 12-25, 09:00 to 23:00, replayed with the live code; trades of 5 g and more, one per item in 12 hours, items named in a hotfix left out.

- **Prices hardly moved:** the median item was 1% down on the 24th's evening and 2% on the 25th's. **Turnover fell:** units leaving the market were 24% and 21% under 12-17 to 12-23. So the usual prices need no correction, and all weights stay at 1.
- **High buys**, sold within a day: 70% won until 12-22 17:00 (142 cases, mostly days the formula was made from), 67% from then to 12-23 (30), **28% on 12-24** (32). Medium 48, 36 and 24%, low 23, 17 and 10%. All fell together and kept their order.
- **Slow rather than wrong, perhaps:** by 23:00 on the 25th 14 of the 34 high buys of the 24th stood at 6% or more over cost, 12 were over 5% under it. On the days before, 56 to 81% stood that high by the next evening.
- **Listings** just under the cheapest, 24th and 25th: high sold 66 and 72% (78% expected), medium 41 and 41% (about 52%), low 22 and 15% (20%).
- **Nothing refitted:** two days of Christmas should not move a formula. A buy on a holiday needs more than a day.
- **Goods that fell stay down:** of 188 high and medium buys more than 5% under cost after two days, 21% were back over cost and cut two days later; their price had risen 6% in the middle case.
- **The player's buys since 12-21** (16 of 4 g and more): 2 were rated high in their hour, 8 medium, 1 low, 5 had no rating.
- **0.15.0 works in the game:** posts, the own list, and both mails were recorded. They proved the 2 hour deposit, its return for the units sold, the duration codes, and the age of a mail (`docs/GAME-FACTS.md`).
- **Fixed:** the price "now" was the average of the scans in the last hour. Sulfuric Acid showed 1g 62s, between a feed price of 2g and the 1g 25s of the player's newer scan. It is the newest scan's now. In 16% of the hours with own scans the average was over 5% off.

## 2026-12-25 (morning): how to get more data, 0.15.0

- **The question:** more data, without leaving the game running (it logs an idle player off).
- **Prices are not what is missing.** They come every hour with the game closed, and the sell formula stops learning from them after about 3 days (error 0.551 after 3, 0.544 after 7). What really sells is missing: of 32 posts for 2 or 8 hours (without Blinding Powder) 24 sold out, where the formula expected about 14.
- **0.15.0 records it** without any effort: `fates` in the game file, table `fates`, `ahs.py outcomes`. Every find of a scan is kept too.
- **Counted a second way**, 40 posts since 12-21 with today's formula put on them: high 9 of 9 sold out (7 expected), medium 9 of 9 (5), low 11 of 22 (3), among them 6 of 12 low posts at or under the cheapest price. So "low" is too gloomy. Not corrected yet: few visits to the auctioneer, mixed durations, and some of these days made the formula.
- **Bargains are short-lived, how short is open:** two counts disagree (1 of 22 dumped stacks still there 15 minutes later, or 19 of 60 by a wider rule; between 0.1 and 2.3 new ones in an hour). Stored scans hold too little to tell; the finds now kept will.
- **Other auction houses** (US 113, 111, EU 110) move alike over a day (rank r 0.61 to 0.65 for the 100 most traded items), tell nothing in advance, and rebound differently, so they do not belong in the fit. They could serve as separate tests of the buy chance.
- **Sources looked at, none added:** Blizzard's own web API (every listing, about hourly, free; needs the player's own login, an authenticator and accepted terms; data to be deleted after 30 days); Touchstone (a free daily file with estimated units sold per item, by one hobbyist); the public files of TradeSkillMaster (mostly what we have).
- **After a review:** a phone message now names buys and listings before notices, and notices (outdated PC, hotfix) stay out of it from 23:00 to 08:00. `ahs.py outcomes` keeps posts for 2 hours apart, as the chance is one for 8. A LIST price below cost cannot come from the last two hours' rule: both prices must reach 97% of a target that is at least 5% over cost.
- **Tests:** `addon_sim.py` and `sync_test.py` do run here, with `lupa` on `PYTHONPATH` (`~/code/personal/wow-shamanhud/tests/.deps`); without it they stop with an import error.
- **Umbral Market's terms contradict each other:** the page for developers invites one request per house and hour, the general terms forbid automated bulk access without written permission. We stay at one house, one request an hour. Before any more: ask them.
- **The seven days hold in older weeks too:** in all six weeks since 11-17 the next day's average was 10% dearer after 5 to 7 dearer days in 38 to 55% of cases, after 0 or 1 in 14 to 18%. Part of that is a low price returning to normal.
- **Raid supplies as a group** were about 10% cheaper from Thursday to Sunday afternoon in all four weeks; hotfixes and the raid opening fall in them. Test again with January's weeks.

## 2026-12-25 (early morning): dashboard and alerts read as the player

- **LIST alerts** need the target price in the last two hourly prices and use the lower one: the Illusion Dust alert of 12-24 would have said 38s 69c, not 45s. They need 5 g of goods and, when the cost is known, 2 g of profit.
- **Prices** are written as in the game ("2g 44s 80c"). "Up" lines give the asked price next to the cheapest one now.
- **Guide columns** are now "Often dips to" and "Usually sells at". "Best times" and the usual week are hidden until the January test.
- **Ideas not built:** an alert when a listing ran out; a second LIST alert on the same day when the price is 20% higher; folding Watch, PCs, commands and hotfixes on a phone.

## 2026-12-25 (later that night): 0.14.1

- The player has 0.14.0 running: tooltip and bars look right in the real client. They asked for more room, so an empty line now stands before each part of the item tooltip, around the bars and before the overview's own advice at the end.

## 2026-12-25 (night): the last seven days, a calmer overview, 0.14.0

- **Tuesday and Saturday are gone.** Those nights were no dearer than others: 3 to 5% of 710 items had their high of the week there, where an even spread gives 4.2%. No weekday and no hour held for a single item (12-14 to 12-24).
- **What does tell something:** on how many of the last seven days the item was 10% dearer than now. After 5 to 7 such days the price rose 10% within a day in 62% of cases, after 2 to 4 in 38%, after 0 or 1 in 18% (6,828 cases, the same order at each of ten starting times). One pre-Christmas week, so it is shown as what happened, not as a forecast, and the ratings do not use it. Panel, tooltip, dashboard and `ahs.py guide` show the seven days as bars. (`guide.daily_highs`, `guide.dearer`, `Guide.week`)
- **Overview and tooltip** redrawn in the style of the game's own tooltips: one card on top, one line per item, the rest when the mouse is on it. It drops lines rather than growing off the screen.
- **Evening trades are off** (`opps.EVENINGS`): ten replayed, four won, 40 g lost. The code stays for a test in January.
- **"Medium" buys are called a coin flip:** 44% of 199 won, 0.3 g lost on average. High ones: 72% of 32, 7.7 g won.
- **The player's own trades, 12-21 to 12-25:** 21 g ahead, 75 g without the Blinding Powder; farmed goods 89 g; 352 g in stock, which would bring 35 g less than it cost if all sold now.
- **Sales counted twice:** a sale mail that moved up in the mailbox was recorded again. Fixed in the addon; three old doubles, perhaps a fourth (Dense Stone), about 3 to 4 g in all, are left in the database.
- **Trades found:** Darkmoon decks from single cards (Portals: about 23 g of cards, a deck at 33 g, 5 to 8 g after the cut in each of the last 8 scans, before deposits; Beasts: 141 g against 160 g, between 12 g lost and 31 g won). By our rates a deck costs 50 s, 2 g or 6 g to list for 2, 8 or 24 hours, and in the regional figures only about one listing in five sells: at that rate the lost deposits of 8-hour listings eat the whole gain of a Portals deck, so only a deck that sells at once pays. Dark Iron bars, about 6 g a batch of 8 ore (8 of 9 won). Neither is in the overview: both rest on game facts nobody has tried yet (`docs/GAME-FACTS.md`).
- **Looked at and dropped:** a phone alert for high buys (they are gone within an hour), gear outside the guide, underpriced greens, the neutral house in either direction, smelting Thorium, raid goods for January, holding cards for the Faire.

## 2026-12-25 (01:00): Christmas is marked, and outdated PCs are named

- **Unusual days** (`periods.py`, `ahs.py periods`): launch, Thanksgiving, first raids, Winter Veil, Christmas week, New Year week, the Hardcore launch of February 4. Marked by date, so all recorded prices are covered. Every weight is 1: the file for the addon and the page came out identical on a fixed moment. So far Christmas week stands 1% over the days before it (4 days, 949 items, no days after it yet).
- **To do from mid-January:** run `ahs.py periods` again; then test weights on days they were not chosen on. Weekdays (45 days back) feel Christmas until mid-February, best hours until the end of January, buy and sell prices only for days. The ratings in `chance.py` were fitted on 12-15 to 12-23, Winter Veil throughout: no weight cures that, fit them again on January. A February Darkmoon Faire entry taking January's prices would inherit the holidays.
- **No gaps to mistake for Christmas:** the server had no outage over two minutes since 12-15.
- **Phone alert:** `plan --alert` names a PC whose addon is outdated: daily when its update failed, once when it has not run for two days after a new version. The hourly check and its hours are unchanged. On 12-25 both PCs run 0.13.1, also by what the game itself saved.

## 2026-12-23 (night): the data is safe, 0.13.1

- **Backup:** the first import of each day saves the whole database, checked and compressed, as `backup/ahsnapshot-<weekday>.sqlite.gz` on the share (`store.backup`): seven copies. To restore: stop `ahs-import.timer`, `ahs-plan-push.timer` and `ah-dashboard.service`, unpack one over `analyzer/ahsnapshot.sqlite`, start them again. It does not help when the whole PC is lost.
- **Old prices no longer look new:** `PlanData.lua` was dated by when it was written, every hour, also while the price feed was down. It now has `prices` too, the time of the newest price; the addon goes by that, and nothing to buy is sent with prices over two and a half hours old.
- **A half-written game file** stopped `push` and `import`, and with them prices for every PC. Now it is a warning, and it is read next time.
- **Daily prices** were only fetched by hand (`fetch --history`) and had stopped on 12-22. The import fetches them once a day.
- **Faster:** three indexes; the plan and the page take about half the time in a measurement on a copy, with the same result.
- **Open:** the database grows by about 230 MB in 19 hours, mostly price-feed rows. Random-suffix gear is 72% of the feed and nothing but `history --source umbral` reads it; the neutral house is little used. Dropping either cannot be undone, so it is the player's decision. The phone alert marks an item as told before it is sent, and cuts texts at 200 characters.

## 2026-12-23 (evening): stricter ratings, a tooltip to read at a glance, 0.13.0

- **Ratings checked on hours they had not seen** (12-22 17:00 to 12-23 18:00) and on the player's own posts:
  - Buy: "high" now also needs the lowest price of the last 24 hours. Such buys, sold within a day, won 68, 62 and 59% in the three periods, the other high ones 56, 46 and 49%. Reproduced from the same hourly prices; the cut was picked with all periods in view, and the last has 22 cases. The others read "medium". The percentage did not hold on the new hours, so only the word is shown.
  - Sell: it held, 3 to 6 points too high; its start went from -0.67 to -0.92. Own posts sold out: high 7 of 11 (all misses Blinding Powder), medium 5 of 7, low 5 of 10.
  - Dropped, none better than the present formula: a new fit, more weight on recent days, trends over 24 and 72 h, days of stock, upside.
  - After a high buy, waiting for the usual selling price earned as much as or a little more than selling from +10%, so the overview says that price from the start and does not change its mind after the purchase.
- **Overview:** the rating stands in its colour before each item; what to buy is ordered by how far the whole purchase is under its last day's price (a small lead in a replay, ten orders compared); new list "Almost worth buying"; stock that waits shows its chance to sell at the price waited for; it says why there is nothing to buy.
- **Tooltip:** one row for each question. Peaks have their date back. A purchase shows its cost at once, a buy whose price has broken is not called a buy, and a damaged number hides its own row only.
- **`ahs.py gone ITEM [units]`** takes goods you gave away off your stock; their cost counts as a loss. Used for the Blinding Powder.
- **Uploader:** two Windows users of one PC updating the addon at the same moment no longer get "being used by another process".
- **Seen in the game's files:** the greeting of 0.12.0 runs on HAMBOX and HAMPOST. `GetReplicateItemTimeLeft` gives 1 to 4, not 0 to 3: the stored bands are one too high and unknown stands for the longest; only `deals.py` uses them. To do: subtract 1 in the addon and convert old rows.
- **Next:** from 12-26 the 3-day results of the high buys since 12-22; record price rank and units ahead with each post, because low is too gloomy at the front; the 30 g minimum (10 g made more in a replay, with 75 small trades instead of 12). Still open: the overview's "still up" and deposits against the game once, a backup of the database (about 750 MB).

## 2026-12-23 (00:16): a greeting, and checks while you type, 0.12.0

- **Greeting:** at login the hall's orc or dwarf drops in for ten seconds (`Welcome.lua`, picture from `tools/welcome/build.py`). Never after a `/reload` or in combat. The game finds new files only at a full start. `/ahs welcome` shows one, `off` stops them.
- **Ideas tested before building** (three searches, then retested with the addon's own rules). Kept:
  - The Sell view is checked as you type: chance, who is cheaper, deposit, profit or loss. The Buy view: the price worth paying, how many are left at it, break-even, and a warning from 5 hours of trade in one purchase (the Blinding Powder was 7.6).
  - Your listings come from the game (`QueryOwnedAuctions`), sold ones apart, so no more guessing from recorded posts. A listing 20% or more over a market at its usual price, with 7.5 hours or more to go, is called unlikely to sell.
  - More is listed at once: everything, while the deposits stay under 10% of the profit on what surely sells. Replay: 27% of a stock sold in three days against 11%, gold about equal. The phone alert uses the same amounts.
  - A purchase is rated low when over twice the usual (median of 72 h) amount is on sale: those won 41% and lost 8% on average, the others 66% and +9%, on 913 cases from 12-15 to 12-21, one week.
- **Tested and dropped:** listing over a few stray cheap units (fires in 1% of listings, unproven for 5 g and more), 1% instead of 1 copper under, relisting dead stock for profit (about zero), leading and following items, best hour to list, overnight listings above the market, "price spike, sell" and "price falling, don't buy" alerts.
- A trial as the player with real prices found that the Buy view called a usual dip worth buying, that goods just posted were looked for in the bank and that dead listings were misread; fixed.
- The version said at login is now in the Lua file: after a `/reload` the game may still hold the old .toc.
- **Next:** in the game, compare "still up" with the Auctions tab once (is a buyout per unit?) and the deposits with the Sell view. As before: after 50 posts and 10 settled high buys, check the ratings.

## 2026-12-22 (23:20): nothing under 3 s a unit, 0.11.2

- Items under 3 silver a unit are no longer suggested as buys (opportunities, dumped stacks, high buy confidence, "Best to buy now"): 50 g of them is thousands of units, which block the bags and the mailbox. Their prices and ratings stay on tooltips.
- The Blinding Powder was given away. Gifts leave no record, so the trade records count it as held until its purchases are 30 days old.

## 2026-12-22 (23:05): the addon says its version, 0.11.1

- At login and after each `/reload` it prints "version 0.11.1 loaded." in chat, so you can see whether an update has arrived.

## 2026-12-22 (22:30): buy and sell confidence, recent peaks, addon 0.11.0

- **Tooltips and price guide:** "ideal weekly sell" is gone. In its place: the highest price of the last 7 days and the peaks of the last two weeks' Tuesday and Saturday nights (17:00 to midnight), with their times. A price counts when it held for about two hours, on a scan with enough on sale, at no more than five times the usual. Before 12-15 there are no hourly prices, so there is one Saturday so far.
- **Two confidences** (`chance.py`, the same formulas in the addon, compared by `tests/chance_test.py`). Buy: does buying now make gold within three days. Sell: does a listing sell within 8 hours if put up again when it runs out. The addon works them out from its own scan.
- **How far to trust them:** one week before Christmas. High buys won 66 to 76% in two replays written independently, for 8 to 16% on average, or nothing if listings sell slowly. Most of that is the price being 10% under the last day's, so high now asks for that. The sell rating is right on unseen days (81, 53 and 20% sold), but on 19 of our own posts it was no better than chance: too few to tell.
- **Overview:** "High buy confidence (a test)" lists up to three such buys of 30 g and more, for at most half the purse. With 600 g over seven days it made 50 to 147 g in the replay, on 23 buys only.
- **Smaller game file:** at login the addon drops the scans the analysis PC has imported, but for the last two (`scans` in PlanData.lua). `/reload` and uploads get faster.
- A trial as the player found the hall's best-to-sell list ranking bottom prices, sell ratings shown at a loss and limits that contradicted each other; fixed. Then a clean-up of the whole code: about 200 lines fewer, same output.
- The PC restarted at 20:56; services, timers and the database came back by themselves.
- **Next:** after about 50 posts and 10 settled high buys, compare both ratings with what really happened; drop the overview section if those ten lose gold. Set the formulas again with two more weeks of hours. Still open: the time-left band of a listing is probably 1 to 4, not 0 to 3.

## 2026-12-22 (20:30): the dashboard is a pixel-art auction hall

- Rethought from scratch: an orc auctioneer calls out the one thing to do now, a dwarf keeps count, items to watch hang as WANTED posters, the stock lies in a vault whose heap of gold grows with the profit. All art is drawn for it, in code; nothing is loaded from outside.
- The parts are in `tools/dashboard/`; `build.py` puts them into `analyzer/ahsnap/dashboard.html`. Edit the parts, not the built file.
- After a usability check: on a phone what to buy comes before the rooms, prices over 3 hours old give no orders, each buy shows its deadline and how often such trades fell short, the page reloads only when it has changed.
- About 5% of one core at rest on a desktop, 2 to 2.5% at phone size, nothing when the tab is hidden (measured in headless Chromium, not on a phone).

## 2026-12-22 (evening): opportunities instead of the plan, addon 0.10.0

- **Direction:** no fixed plan or routine any more. Quick and long opportunities worth real gold, listings of 2 to 8 hours, nothing for 1 or 2 g.
- **Four studies** (scripts not kept): what sells, quick trades, long trades, conversions. What survived is in `opps.py`: dumped stacks (found by the addon in its own scan), evening jumps, Darkmoon Faire goods. What failed is listed there too, so nobody repeats it. `plan.py` and its trades are gone.
- **How much sells:** `guide.flow` measures it on this house, about five times the regional figure. Four 2-hour listings, repriced, beat one 8-hour listing for the same deposit.
- **Replay** of 12-19 to 12-22 with the real code and 600 g: +33 to +110 g in all, depending on how fast listings sell; worst day -6 g; the 5-95% range of the evening trades alone includes a loss. These days were also in the data the rules came from. Half the evening listings never reached their price.
- **A trial as the player** found 11 ways to lose gold or time, all fixed and tested: the same buy advised again after buying it, Faire goods losing their price on the first selling day, "Saturday" for a date in January, a crash that looked like the best buy.
- Ideas outside the addon: artisan Craftsman's Writs (about 55 g expected in all, once each; prove the payout with one), steel and bronze bars (about 7 g a go).
- Work on a new version happens in a separate worktree: the hourly import and the upload call run from this checkout.
- **Next:** score the first ten settled trades of each kind and stop a kind whose total is negative. Set the rules again once there are two more weeks of hours. Look at the Faire's dates in the game before buying for it.

## 2026-12-22 (10:50): the chain is live

- The service on port 3600 runs `ahs.py serve`, and `config --notify-url` is set, so an upload starts its import. Both HAMBOX users have changed over by themselves (seen in `ahs.py status`); a save at 10:34 went out on Windows' signal. HAMPOST still needs the setup line once.
- With both HAMBOX users signed in, both sent the same save at once and one logged an error (it recovered within a minute). The slower one now steps aside; tested with two watchers on one game folder.

## 2026-12-21 (23:40): a saved scan starts the whole chain, addon 0.9.5

- On `/reload` or logout the game writes its file; Windows wakes the uploader (no polling), which sends the file and calls the analysis PC. That imports it (about 20 seconds), and the uploader fetches the new prices. Tested end to end with Windows PowerShell and a stand-in game folder: 3 seconds from the save to the call.
- `ahs.py serve` answers that call and serves the dashboard; `config --notify-url` sets the address the uploaders use. The service on port 3600 has to run it in place of the plain file server.
- The game lets an addon ask for the save only on a click or key press, so `/reload` stays with the player.
- Old scheduled tasks change themselves after the script has updated itself. That step can only be seen on the PCs: `ahs.py status`, last update "scheduled task now sends ...".
- Imports take turns. The overview keeps its buys across a `/reload`.
- **Next:** see that HAMBOX (both users) and HAMPOST have changed over. HAMPOST still needs the setup line once.

## 2026-12-21 (23:30): usual prices on tooltips, overview beside the auction house, addon 0.9.4

- **Usual prices** (`guide.py`): buy at, sell at and ideal weekly sell for about 780 items, each with a confidence rating, worked out at every import from the feed's hours and our own scans. Three studies set the formulas, each judged on later days than it was set on; a fourth tested the finished code. All of it rests on one week of hourly prices.
- **Overview** beside the auction house, in place of the small buy list. What it offers was chosen on data: listing on time earns most, buying whatever looks cheap loses money. "Cheap now" rows are a labelled test with strict conditions; stop them if the first 10 settled purchases lose money overall.
- **Fixed on the way:** the plan told us to list the Dark Iron Ore at 50s with the market at 32s. Everything held now follows one rule: list once the market is at the item's usual selling price, else wait for a named price. Purchases count as held for 14 days, not 7.
- **What a trial as the player found, all fixed and tested:** one absurd listing set the price; stock bought dear after the last import showed as profit; a purchase made on another PC could be advised twice; short listings were sized for a whole day's sales.
- Waiting for the usual price beat listing at once by 8 to 27 points for medium and low items, and hardly for high ones. In 1 case of 6 the price never came back and waiting lost about 30%.
- **Found, not fixed:** the time-left band of a listing is never 0 in 278,000 listings and a fifth are unknown, so the game probably counts 1 to 4, not 0 to 3. The deal finder's rule on expired listings then reads them one step off.
- **Next:** check in the game: the panel's place with the bags open, a click on a row, the deposit it shows against the Sell tab. After 12-28, score the prices shown since 12-22 and choose the settings again on two weeks. Consider a way out for stock that stays under its price for days.

## 2026-12-21 (20:30): best times and days, plan rebuilt around four timed tests, addon 0.9.3

- **Question:** when is each raid item cheapest and dearest, by hour and by day? Answered for the PvP Alliance house with three separate studies (hours, days, and when buyers empty the market), and now worked out afresh every hour for the dashboard's "Best times" table (`rhythm.py`).
- **Hours:** raid supplies are bought up about 15:30-17:30 on all seven days and are dearest 16:30-19:30. For most items the gap is smaller than the fees. In a strict test only Rumsey Rum, Scroll of Cat Familiar and Winterfall Firewater held; Dark Rune is marginal. The table's own test passes those four and Heart of Fire out of 57 items; of 165 other traded items it passes 2, so an item in it may be luck. (A first version of the test let the scored day influence the hours for next-day sales; a review caught it.)
- **Days:** nothing solid. Friday 16:00 to Saturday 16:00 was the cheapest day for most items, but they move together over a few weeks that include the raid opening and two hotfixes, and trading elixirs, herbs or food by weekday lost 6 to 8% in forward tests.
- **Plan:** only the four timed trades are active, each with its own record from 12-22 and a rule that drops it. The weekly basket, swings and spikes are parked. An independent replay reproduced the old plan's sums but found no edge in them.
- **Dashboard:** seven-day plan at the top, best times table, chart shading for each trade's own hours, days of sales beside large holdings.
- **Data sources looked at and not used:** Blizzard's own API (data must be deleted after 30 days, and a listing that disappears is not proof of a sale), TSM's site (refuses automated tools), Undermine Exchange (needs a login). Umbral keeps hourly prices for 7 days only, so every hour is stored here from 12-21 on.
- **First results:** 30 Rumsey Rum sold for 14.5 g after the cut (cost 11.2 g).
- `config --plan-gold` raised from 200 to 300: stock already takes 230.
- **Next:** read the four records each evening from 12-22; look at Sunday 12-27, 17:00-19:00, for the jump seen on 12-20; judge last weekend's basket on Thursday 12-24, 16:00; choose the hours again once there are two weeks of prices.

## 2026-12-21 (19:00): the weekly trade was not what it looked like; checks before buying

- **Hotfix notes read for the first time.** Raids opened about 12-09. On 12-11 stat elixirs went from 30 minutes to 1 hour and most raid consumables got cheaper recipes; on 12-17 herb nodes began to give twice as much. The 19 weekend items stood at 0.52 of their 12-08 price on 11-28, 1.13 on 12-10, 0.71 on 12-12 and 0.44 on 12-19.
- **So "31 of 32" baskets does not show a weekly rhythm:** three weekends lie in the climb to the raid opening, one in the rebound after a hotfix. The trade is on trial, and the plan buys only after a weekend that would have paid (3% or more after fees). First verdict: Thursday 12-24, 16:00, on the basket of 12-18/19.
- **Sunday evening jump (one week, to be watched):** on Sunday 12-20 around 17:00-19:00 local time, 17 to 19 of 20 raid consumables rose 25% or more over their last day on all four PvP houses (typical item +29% to +65%). No other day of 12-15 to 12-21 did that; Tuesday and Saturday were flat for potions. It also followed the crash of 12-17/18, so it may be a rebound. Look again on Sunday 12-27.
- **New checks:** no buying under 70% of the 3-day median, nor within a week of a hotfix that names the item; `ahs.py hotfixes`, read during `import`, on the dashboard and as a phone alert. The addon is 0.9.2.
- A review found that a crash after the last import could still show as a BUY in the game: the addon now compares each offer with the 3-day price itself and prints CHECK FIRST. An edit had also broken the dashboard's script unnoticed, so `tests/page_test.py` now opens it in a real browser.
- **`docs/GAME-FACTS.md`** lists what the plan assumes about the game and how each fact is known. Proven: the 5% cut (7 sales), the 24 hour deposit (one item), the PvP price feed. Still to be read in the game: the 8 hour deposit, a deposit without vendor price (Firewater), what Smelt Dark Iron requires, when a recorded listing really ends.

## 2026-12-21 (18:30): vendor-price alert withdrawn, addon 0.9.1

- **The alert was wrong and cost about 20 g.** It called Blinding Powder a sure profit because its item data has a vendor price of 1s 25c, but no vendor buys it. The value from `GetItemInfo` is not proof that an item can be sold to a vendor.
- Removed from the addon (0.9.1). The deal finder's vendor rule, which let such deals skip other checks, is off unless `--vendor` is given.
- The vendor price is still used for auction deposits, where it matched the game on Dark Iron Ore (5s). Blinding Powder's own deposit should be read off the Sell tab before listing.
- Rule from now on: nothing is called risk-free until one unit has been tried in the game.

## 2026-12-21 (late): dashboard, in-game buy list, addon 0.9.0

- **Dashboard** (`analyzer/ahsnap/dashboard.html` and `plan_html.py`): upload commands to copy, the trading week, what to do now, holdings, price history of every plan item (8 days by the hour, 6 weeks by the day, usual week), the weekend basket, latest trades and each PC's last upload. Prices are written as in the game (10s 66c), limits rounded down.
  - Three reviews (numbers, design, breakage) are worked in. Notable: a Dark Rune bought at night is no longer "list straight away"; an old copy says so in its title; holdings outside the plan count as gold in use.
  - `config --share-windows` sets the path for the commands.
  - The hub serves the hourly copy at http://hamhub:3600/plan.html (`ah-dashboard.service`).
- **Buy list in the game:** each `import` writes `PlanData.lua` (limits, amounts, buying window) and publishes it with the addon. The uploader needed no change. After a scan the addon compares every auction with the limits: chat lines, a panel beside the window, tooltips. Tested in the simulator only; check the panel and the click-to-search in game.
- `ahs.py status` allows a PC 2 hours before it calls it behind, since the buy list is published every hour.

## 2026-12-21 (night): weekly raid consumables, vendor-price alert, addon 0.8.0

- **Weekly pattern** (daily prices of 8 houses, 11-10 to 12-21, after the 5% cut and one lost deposit per item; days are UTC, so "Saturday" is Friday 16:00 to Saturday 16:00 Pacific):
  - All 920 liquid items: weekends are cheapest, Tuesday and Wednesday dearest. Buying on Tuesday to sell at the weekend lost 17-19%.
  - 45 elixirs, flasks and potions, none left out for its results, bought Saturday and sold Tuesday/Wednesday: median +19% here, +18% on three other PvP houses, +14% on PvE. By week: -2%, +29%, +28%, +9%. Herbs and Waylaid Crates also gained. Ore, cloth and leather lost.
  - A basket of the 20 most traded, bought only under the 3-day price and with at most 6 days of stock, sold Wednesday/Thursday: up in 31 of 32 house-weeks (here +11%, +83%, +50%, +4%). The plan leaves Firewater out of the basket, since the afternoon trade has it.
  - Buying on Monday for Wednesday is close to a coin flip (+3%), on Tuesday it loses.
  - Doubts: four weekends that share patches and a young economy; the weekdays were found in the same data; Christmas weekend is next.
  - Hotfix check: the 12-17 hotfix halved consumable prices (-48% on 12-21 against 12-01 to 12-14). The weekday pattern is there without that week too (this house, before 12-17: Sat -13%, Tue +4%, Wed +7%). The four basket weekends were bought before it. Two of them (11-28, 12-05) fell in a price boom; the calmer two gave about 0-20% on most houses, so expect that.
  - Recent weeks count more: the economy was new in November and is settling. The latest full weekend (12-12) made +6% to +21% over the 8 houses when sold on Tuesday or Wednesday, +13% and +6% on this one. Weight later studies by recency, for example a half-life of one week.
  - The quick trades were tested only on 12-17 to 12-21, right after the hotfix: one more reason to keep them on trial.
  - Bear Bruscitti differs: lowest Saturday and Sunday on average, dearest Sunday 16:00 to Monday 16:00, with spikes of a few hours on weekend evenings.
- **Search with fees** (a separate study of 646 items): 33 new swing items chosen on US houses made about +21% a trade on EU houses, random ones -6%, all in the same week. Two of its rules are in the plan now: 15% margin, and nothing with more than 6 days of stock. The new items are not added until they are tested on a new week.
- **Under vendor price (wrong, see 18:30 above: vendors don't buy it):** Blinding Powder (vendor 1s 25c) was on sale for less in 21 of 54 of our scans, worth 2-16 g each time since 12-19. Addon 0.8.0 reports such items right after a scan.
- **Phone alerts:** the hub's `ahs-plan-push.timer` now runs `fetch` and `plan --alert` at 09:35 and hourly from 10:05 to 23:05 Pacific, in place of the 09:05 notice. Don't run `plan --alert` by hand: it marks that day's items as announced.
- **PvP check:** in the newest scan, 78% of 20,266 items have exactly the feed's cheapest price for house 110; the three other US houses match 0-2%.
- **Next:** the first real test of the weekly trade is last Saturday's list (`plan --at "2026-12-19 11:10" --gold 300`) against the prices of 12-22 to 12-24. Then the basket of 12-25/26.

## 2026-12-21 (evening): deposits counted, plan cut down

- **Mistake fixed:** the entry below left the auction house deposit out of the tests and the plan. Its returns and its replay table are too high; use the figures here.
- **Deposit:** 60% of the vendor sell price for 24 hours (269 Dark Iron Ore at 5s cost 8g 7s). Forever's durations are 2, 8 and 24 hours, not 12, 24 and 48, at 5%, 20% and 60% (https://umbralmarket.com/forever/auction-houses). The minimum is 1 copper per listing, not per unit. It comes back in proportion to the units sold and is lost on expiry and on cancelling (https://wowfah.com/guides/wow-forever-auction-house-cut-and-deposit). Blackwater charges five times as much.
- **Where it counts now:** buy limits, listing time, whether to buy at all, gold tied up, break-even prices, the profit in `ahs.py trades`, and the replay.
- **Dropped for the deposit:** Righteous Orb, Ironweb Spider Silk, Felcloth, Iron Ore, Truesilver Ore, Heavy Leather, Heavy Thorium Ore, Fel Leather and others. Azerothian Diamond costs about 25% of its price every 12 hours.
- **Check on houses that had no part in the choice** (PvP and PvE, both factions, EU): 20 items, 152 buys, 69% sold within 36 hours, mean +15.5% after fees. That is per buy, with unlimited gold and attention.
- **Replay of the real plan** with 600 g over 3.9 days, deposits paid, slow sales, stock valued at 95% of the cheapest price. This is after dropping the items that lost in the first replay, so it still flatters the list:

  | | Our house | US, three others | EU, four |
  |---|---|---|---|
  | 4 visits a day | +115 g | +74, +75, +43 g | +43, +21, +22, +52 g |
  | 2 visits a day | +87 g | +59, +66, +25 g | +42, +24, +26, +50 g |

- **Plan now:** Firewater, Dark Rune (back to the first amounts) and 9 swing items. Dark Iron Ore and Bear Bruscitti are only priced while some are held. The weekend and Turtle Stew trades are removed.
- **Independent check** (a second backtest written without reading this code): it reproduces the totals (429 g against 437 g over eight houses), so the arithmetic holds. The edge is not proven, though:
  - After fees, the swing rule loses about 5 g per item on other liquid items. The chosen nine were picked on the week they were tested on.
  - Black Diamond and Firewater make 55% of the profit. Stopping the test 48 hours earlier cuts the total from 399 g to 76 g.
  - Listing Firewater and Dark Rune around 14:00 for 8 hours beat 09:00 in 7 of 8 houses.
- **Trial mode:** the plan says it is on trial, and `config --plan-gold 200` limits it to 200 g on the hub, stock included. Hours are now 09:30 to midnight. Firewater and Dark Rune are listed between 11:00 and 15:00. LIST lines appear only for what is held.
- **Next:** keep the items and settings fixed and score the plan on new weeks before raising the limit; after a week, compare real sales and lost deposits (`ahs.py trades`) with the plan; choose items again on a new week.

## 2026-12-21 (later): swing trades over the whole market, smelting parked

**The figures in this entry leave out deposits and are too high; see the entry above. Its 48 hour listings do not exist in Forever either.**

- **Why:** smelting Dark Iron needs a group for the dungeon. The recipe has no other station on record: a wiki page names only the Black Forge. Whether the craftable Molten Foundry can do it is unknown; the Mining window's "Requires" line would show it.
- **Market sweep:** 7 days of hourly prices (12-14 to 12-21) for the 516 liquid items on the Alliance PvP house, one request each.
  - Rule: buy at or under the median night and morning price, list at 99% of the middle daily high, dump what is unsold after 48 h at 95% of the cheapest price. Only earlier prices are used.
  - All items: 607 buys, 69% sold, median return +14%. The same buys sold blindly 48 h later: median -1.8%.
  - 70 items were picked on this house and tested on PvP Horde, PvE Alliance and PvE Horde: mean +14%, median item +15%. By day of the buy (Tue to Sat) the median was +14% to +18%. Sunday and Monday buys are untested.
  - Food mostly fails that test: Smoked Desert Dumplings -5%, Savory Turtle Stew -13%, Briny Seafood Stew -11%. Bear Bruscitti holds (+11%) but is small. Greater Mageblood Elixir, Black Lotus, Dreamfoil, Gromsblood and Major Mana Potion lose.
- **Plan:** 21 swing items, plus Firewater and Dark Rune as before. Purchases share the gold that is not in stock. Smelting is parked.
- **Replay of the real plan code** with 600 g over 3.9 days, stock valued at 95% of the cheapest price:

  | | Our house | Three others |
  |---|---|---|
  | Buying every hour | +287 g | +164 to +174 g |
  | 4 visits a day | +248 g | +138 to +170 g |
  | 4 visits a day, slow sales | +204 g | +106 to +121 g |
  | 2 visits a day, slow sales | +159 g | +83 to +95 g |

  Deposits and competition are not in it, and all four houses had the same week.
- **Trade tracking works in game:** 7 trades from HAMBOX, including 269 Dark Iron Ore for 95.03 g and six sales.
- **Next:** compare `ahs.py trades` with the plan after a week; repeat the sweep on a new week and replace items that stopped working.

## 2026-12-21 (afternoon): lost scans explained, addon 0.7.0, plan reworked

- **Why scans disappeared:** the game's Lua 5.1 can't load a file with more than 262,144 different values ("constant table overflow", confirmed at 262,143 loads / 262,145 fails). The game then starts with an empty table and overwrites the file. Plain snapshots add 10,000-20,000 values each.
  - HAMBOX's file came up empty on 12-21 at 13:27, after 20 MB that morning. All its scans up to 10:17 were already imported; one newer scan is lost (the game had already overwritten its `.bak` too). The HAMBOX scans lost between 11-19 and 12-15 probably went the same way.
  - The hub's own file was at 248,617 values.
- **Addon 0.7.0:**
  - Scans are stored as a few long strings and older scans are repacked at login. On the hub's real file: 13 identical scans, 248,617 values down to 93,703, 0.11 s. The first 0.7.0 scan from HAMBOX imported correctly (12-21 13:47).
  - It records your own purchases, posts and sales (`/ahs trades`). Untested in game; the simulator covers it. Sales come from the mail: its invoice, or its subject and money when the invoice is not loaded.
- **Plan review:**
  - The afternoon rush was checked on houses that were not used to pick the trades (12-15 to 12-20, best cheapest price 15:00-18:00 less the cut, against 09:00). PvP Horde and both PvE houses: Firewater gained on 18 of 18 days, Dark Rune on 16 of 18. The RP houses mostly don't show it for Firewater (2 of 11 days).
  - Buying is no longer tied to 01:00 and 09:00. Weekend dips and the stew are parked (7-9 g in the replay). Firewater and Dark Rune amounts are 1.5 times what they were.
  - The bars' break-even price used the most the plan would pay for ore instead of the real cost; fixed.
  - Replay of 12-16 to 12-21 with 600 g, unsold stock valued: +129 to +139 g before, +201 to +240 g now (slow and fast sales). It is the same rising week the rules were tuned on.
  - `plan --html FILE` writes the plan as a page with price charts; with plan export on, `import` refreshes `<share>/exports/plan.html` every hour.
  - `plan --alert` prints each item at most once per trading day, for an hourly phone notice. `ahs.py trades` reports profit and holdings.
- **Next:**
  - In game: check `/ahs trades` after buying, posting and taking a sale's mail.
  - After a week: compare `ahs.py trades` with the plan. If the listings sell, go to 2 times the original Firewater and Dark Rune amounts.
  - HAMPOST (user ham) still needs the setup line, and so 0.7.0.

## 2026-12-21: hourly prices from Umbral Market, automatic updates, daily trading plan

- **Umbral Market import** (`analyzer/ahsnap/umbral.py`; credit "Data by Umbral Market"):
  - The hub is configured with `config --umbral us:A:alliance,neutral`: Alliance house 110 and neutral Blackwater 116. House 110 matches our own scans (64% identical cheapest prices, against 4% for the PvE house).
  - The hourly `import` timer stores each new scan. `fetch --history` loaded daily prices back to 11-10 and 7 days of hourly prices for the 200 most-listed items and the plan's items.
- **Updates without running commands on every PC:**
  - `push` publishes the addon and the uploader to `<share>/dist` with a SHA-256 manifest. Each uploader installs new files on its next run (every 30 minutes) and updates itself; `/reload` loads the new addon.
  - `push` also updates the addon in the hub PC's own game folder; it went from 0.4.0 to 0.6.0 on 12-21.
  - `ahs.py status` lists each PC and Windows user, with its version and last error.
- **Addon 0.6.0:** it scans again every 15 minutes while the AH stays open (`/ahs repeat on|off`).
- **Gold study** (scripts outside the repo; Umbral hourly prices for 12-14 to 12-21, daily prices for 6 weeks):
  - Raid consumables and herbs sell out every day around 17:00 Pacific. The cheapest price jumps and listed units drop 50-85%, then refill by 19:00-22:00.
    - Winterfall Firewater, bought at 12:00 and sold at 17:00, gained on 7 of 7 days (median +19.7%).
    - Dark Rune, bought at 11:00 and sold at 17:00, gained on 7 of 7 days (median +16.3%).
  - Across all items, prices barely move by hour. Weekday patterns in the daily data are not above chance overall (496 pairs against 453 when shuffled). Saturday to Monday still gained in 6 of 6 weeks for Greater Mageblood Elixir, Arthas' Tears and Sungrass.
  - Dark Iron smelting (8 ore a bar) paid in 87% of hours (median +0.21 g a bar); Heavy Thorium (1:1) in 93% (+0.05 g).
  - Buying at Blackwater to sell at Alliance never paid on 5 or more of 7 days. One guide gives Blackwater a 15% cut.
  - Raid food from Monday to the weekend gained in only 2 of 5 weeks: speculative.
  - Backtest with 600 g over the week: +136 g realised when a sale counts only once the cheapest price rises above the listing, but +80 g after valuing the unsold stock. It was a rising week, so treat it as an upper bound.
- **`ahs.py plan`** (`analyzer/ahsnap/plan.py`, `tests/plan_test.py`) turns the study into today's actions, with limits worked out again on every run and the Pacific routine (09:00, 19:00, 01:00). Replaying its spike signals over 12-16 to 12-21: 8 buys, 5 sold within 12 hours. The in-sample choice of 1.25 times the limit, capped at the daily peak, beat lower markups.
- **Plan delivery:** with `config --plan-export on` (set on the hub), every hourly `import` writes `<share>/exports/plan.txt`. `plan --brief` gives the few lines to act on, for a daily phone notice: the hub's `ahs-plan-push.timer` runs `fetch` and then `plan --brief` at 09:05 Pacific (enabled 12-21; logs: `journalctl --user -u ahs-plan-push`).
- **Uploader rollout (12-21):** HAMBOX users Adam and Work run the new uploader; addon 0.6.0 is installed there (one game folder serves both users). The Work user had to sign in to `\\HAMHUB` once after the rename. The 0.5.0 vendor-price and replicate time-left checks passed in game.
- **Next:**
  - Run the setup line once on HAMPOST (user ham).
  - In-game checks for 0.5.0 and 0.6.0 (see the entry below).
  - After a week of plan use, compare its signals with what sold. Re-check that the 17:00 spike survives the next patch.

## 2026-12-20 (night): deal-finder checks against overpriced listings, addon 0.5.0, incomplete scans

- **Addon 0.5.0** (pushed; no PC runs it yet):
  - It stores each item's vendor sell price (`items[key].v`).
  - `snapshot.listings` holds every auction (`buyout:band`) of thin single-unit items: up to 6 auctions, with at least one at 50s or more. The band is the time left from
    `C_AuctionHouse.GetReplicateItemTimeLeft`, empty if the client lacks it.
  - The game file grows about 0.5 MB per snapshot, to about 1.5 MB each.
- **Incomplete scans:**
  - Cause: after the 30 s wait for item info, the final pass saved auctions whose data had not loaded as bid-only.
  - Affected: 12-15 21:02, 12-19 18:18 and 12-20 22:12, with 23-30% of auctions unpriced.
  - 0.5.0 counts unloaded auctions as unreadable. It discards a scan with more than 5% unreadable or more than 5% bid-only, and records `pendingNoInfo` and `closedAfter`.
  - These scans push up the cheapest price of thin keys: on average by +6% for keys with 3-10 auctions, and up to 2x.
  - **Correction to the entries below:** the 12-20 22:12 "Sunday evening" figures are not reliable (Bruscitti 23.4s, Dark Iron Ore 48.7s, Turtle Stew 24.9s, Dumplings 55s). The clean 12-19 17:51 scan still shows the Saturday rise: Bruscitti 25s, Turtle Stew 26s, Mightfish 29s, Dark Iron Ore 44s.
- **Analyzer:**
  - New schema: `items.vendor`, the `listings` table, and `snapshots.pending_no_info` and `closed_after`. `push_database` carries them all.
  - `store.is_broken()` flags a scan when more than 5% of auctions have no buyout. `snapshots` marks such scans, `daynight` and `hourly` leave them out (`--include-broken` keeps them), and `deals` never uses one as the next scan.
- **Deal finder:**
  - Stackables keep the old rule.
  - Thin items get the new checks: random-suffix keys with 6 or fewer units, plain IDs with 3 or fewer.
    - An unchanged repeat counts once, and the item must have 2 days of sightings.
    - Usual price = the lower quartile of each day's cheapest price over 30 days, after trimming prices above 3x.
    - Suffix family cap at 1.5x the other suffixes times a suffix premium (learned from 30 days; e.g. Healing ~2x, Fire Protection ~0.75x).
    - 48 h stale check.
    - Resale = min(0.85 x usual, next listing up).
  - Pooled plain IDs of suffix items are skipped.
  - Cleared listings are counted as evidence only, not counting relists at the same price within 48 h.
  - Listing-level "sold early" evidence comes from 0.5.0 data. This is untested on real data until that data arrives.
  - `--loose` gives the old finder; its output is identical to the old code.
- **Scores on the 46 Alliance scans (gear):**

  | Measure | Old | New |
  |---|---|---|
  | Deals per scan | 76.7 | 6.8 |
  | Precision against Auctionator lows, independent days | 61% | 73% |
  | Later cleared at >= 90% of resale | 41% | 74% |
  | Gone by the next scan (normal listings: 19%) | 36% | 46% |

  - Stackables are unchanged (63-64%).
  - A hand audit of three clean scans put the real share of kept gear deals at 32% before and 44% after.
  - The scorer and audit scripts live outside the repo. Method: label a deal real if its price is <= 0.7 x the median Auctionator daily low on earlier days.
- Auctionator's own full scan (autoscan / replicate scan) is off on every PC; CLAUDE.md and the README are fixed.
- **Next:**
  - Install 0.5.0 on hamhub, hambox and HAMPOST.
  - In-game checks:
    - `/dump C_AuctionHouse.GetReplicateItemTimeLeft` should show a function.
    - `/dump select(11, C_Item.GetItemInfo(2589))` should show a copper value.
    - Close the AH right after "Recording…": the scan should be discarded with the reason given.
  - After a week of listings data, re-score the sold-early evidence.
  - Idea: feed Auctionator daily lows into thin usual prices.

## 2026-12-20 (late): repeatable price swings, and the 12-17 herb hotfix

- Data: 46 Alliance scans from 11-16 to 12-20 (the newest is hambox at 22:12). Auctionator's `daily_prices`
  is too sparse for swing screening: only 7 days have full coverage, and most items have 5-11 days.
  Use snapshot `p10` instead. Scratch scripts were not committed; the method is below.
- Method: for each stackable item (median quantity >= 40), compare `p10` in weekend-evening scans
  (Fri-Sun, 17:00-03:00) with normal scans less than 60 h away. Only 4 weekend-evening scans in December
  have such neighbours (12-06 21h, 12-19 17h and 18h, 12-20 22h), so treat the results as leads.
- Leads: Dark Iron Ore costs 34-37s in the daytime and 49-51s on Saturday and Sunday evenings (12-19, 12-20; 12-06 also
  above the following Tuesday). Bear Bruscitti costs 14.5-17s, and 23-25s on some weekend evenings (11-23, 12-19,
  12-20, but not 12-06). Lobster Stew costs 8-9s on weekdays and 12-14s on weekend evenings, while trending up.
- Not swings: on 12-18, herbs and alchemy products fell by about half and herb supply rose 2-3x (Black Lotus
  15g -> 7.1-7.5g, Mountain Silversage 15s -> 5s, Major Mana Potion 1.86g -> ~1.1g, Flask of the Titans
  30g -> 16-19g). This matches the WoW: Forever hotfix of 2026-12-17, which doubled normal herbs per node and
  added a Black Lotus chance to high-level herb nodes. Do not read 12-17 against 12-18 as a dip.
  Rising trends: Heavy Thorium Ore 23s -> 37s and Fel Leather 9s -> 32-38s over two weeks.
- Raid stat foods (+20 primary stat, Cooking 275): on weekend evenings the cheap tier sells out (quantity drops,
  `min` jumps), which shows real buying. Bear Bruscitti spiked on 3 of 5 weekends (11-23, 12-19, 12-20),
  Savory Turtle Stew (13.7s -> 25-30s) and Mightfish Steak (14s -> 29-30s on Saturday 12-19) on 2 of 5, and
  Lobster Stew on 4 of 5 (small, +3s). No weekend pattern: Steaming Stag Steak (16-19s), Flank au Poivre
  (13.5-19s), Swiftstrike Steak (28-41s, rising), Wicked Smoothie (13-15.5s). Smoked Desert Dumplings and
  Bat Hachee are erratic. On weekdays most foods sell below the auction cost of their ingredients, so buying
  beats cooking. Never listed in 46 scans: Soaring Pamplona and the Holy Salts recipes (Prowler Steak,
  Filet o' Flank, Sunrise Omelette).
- Gear "deals" measure against asking prices, which some sellers inflate. Possible fixes: record each item's vendor
  sell price in the addon (a guaranteed floor), and estimate sell-through from listings that disappear before
  they expire. Neither is built yet.
- Mount Hyjal route page: claude.ai artifact "Mount Hyjal farming loop" (owner-only). It shows short circuits A
  (Summit and the Dae'gun hillside, about 2.8 min a lap), B (Tainted Foothills, about 1.6 min) and C (Mourning's
  Rest, about 1.4 min), layer-hop timing, and an empty gold-per-hour calculator for test laps.
- Next: weekend-evening scans (Saturday about 18:00, Sunday about 21:00) to confirm or drop these leads, and
  the vendor-price idea if wanted.

## 2026-12-20: share renamed to HAMHUB, third PC (HAMPOST) uploading

- PLEXBOX was renamed to HAMHUB. The share is now `\\HAMHUB\#storage\#data\wow-ah-tracker`
  (still `/mnt/g/#storage/#data/wow-ah-tracker` from WSL). The uploader's examples are updated.
  The hub's own pushes now write `HAMHUB_*` files; the older `PLEXBOX_*` files are the same PC.
- New PC `HAMPOST`, Windows user `ham`: addon updated, upload task `AHSnapshot upload (ham)` installed
  against `\\HAMHUB`. First copy brought 1 snapshot (2026-12-20 14:19) and 8 Auctionator days.
  The hub DB now holds 46 snapshots.
- hambox's task `AHSnapshot upload (Adam)` was reinstalled against `\\HAMHUB` the same evening, and
  hambox's addon was updated from 0.3.0 to 0.4.0 (it had never taken). hambox's game file had not
  changed since 2026-12-19 16:21, so nothing new came across yet.
- A manual upload still needs `-ShareDir`; only the scheduled task remembers it.
- The hub PC's addon is now 0.4.0 (checked on disk).
- Known issue: 0.4.0 on HAMPOST still recorded no realm name (`realm` missing, `realmID` 0); older
  hub snapshots sometimes have `realm = ""` too. The realm alias `?` covers it in analysis. Possible
  fix: remember the last non-empty realm name in the saved variables and fall back to it, or to
  the realm part of `UnitFullName("player")`. Not changed yet, because the cause has not been reproduced.
- Handoff to other chats: the hub can read `<share>/exports/` (tested with `handoff-test.txt`).
  If exports are ever committed, put them in the repo's `exports/` with no account, character or user names.
- Farming analysis for a level 60 Mining and Skinning character used snapshots from 12-18 to 12-20. The best
  options are Mount Hyjal (Heavy Thorium Ore 29-33s, Fel Crystal 17-20g, Fel Leather 35-38s and
  rising with supply, Fel Hide ~1.5g and falling), then Burning Steppes (Dark Iron Ore 35-37s) and
  Un'Goro Devilsaurs (84-91s). Essences of Air, Earth and Fire collapsed after November, but Essence of Water held (~4.3g).
- Later the same day (scan 16:15): Heavy Thorium Bar 43s against ore 32s, so buying ore, smelting and
  selling bars made about +8s per ore after the cut (+26%; 4-6s on earlier days). The only other
  flip was Azerothium Bar, at about +3s. Stackable goods showed no worthwhile dips. `deals --backtest`: flagged
  deals are gone by the next scan 34% of the time, against 17% for normal listings.
- Bear Bruscitti (Forever cooking item 250070) usually costs 14.5-19s and spikes to 23-28s for a few hours
  about once a week (11-17, 11-23, 12-19 evening, 12-20). Recipe: 3 Big Bear Meat + 3 Soothing Spices
  (beta data), about 21s from auction ingredients.

## 2026-12-19 (later): Auctionator daily prices imported

- New: `analyzer/ahsnap/auctionator.py`. It decodes Auctionator's saved price database (CBOR parts in
  Lua strings, read with a stdlib CBOR decoder) into a `daily_prices` table: lowest and highest
  cheapest-listing price and most units per item per day. `import` reads `<share>/auctionator/*.lua`
  and the local `Auctionator.lua`. `push` and `ahs-upload.ps1` keep one dated copy per PC per day
  there, because Auctionator forgets days older than 21. New command `daily [item]`.
- Suffix names come from the user's own Auctionator install (`Data_Forever/Suffixes.lua`). Auctionator
  is "All Rights Reserved", so none of its code or tables are in this repo.
- Archived in the share: `auctionator/HAMBOX_PDXBAGEL_2026-12-19.lua` (+ `-bak`) and
  `PLEXBOX_PDXBAGEL_2026-12-19.lua`. Do not delete these: they are the only record of 11-20 to 12-14.
- Hub DB: 106k item-days over 37 days (11-13 to 12-19). Full-coverage days: 12-03, 12-06, 12-07
  (25k-30k items); 11-17, 11-19 and 11-21 have about 4.5k items each; the rest are partial. Realm alias
  `PvP` -> `CAMWOW US1 Realm 4 PvP`. Market index (chained): about -5% from 11-17 to 12-18.
- Checked against our snapshots: Auctionator's daily low / our daily min has median 1.00, for plain
  items and suffix gear alike.
- hambox needs the new `ahs-upload.ps1` (download it again, run with `-Install`) to send Auctionator copies daily.
- `daily` is not used by `deals` or `daynight` yet. Possible next step: let `deals` fall back to
  Auctionator's daily lows for its usual price when there are too few snapshots.

## 2026-12-19: hambox uploading automatically

- Upload task `AHSnapshot upload (Adam)` installed on hambox for Windows user `Adam`, pointed at
  `\\PLEXBOX\#storage\#data\wow-ah-tracker`. Its first copy (`raw/HAMBOX_PDXBAGEL.lua`) brought 8 new
  snapshots (2026-12-15 to 2026-12-19); the hub database now holds 43.
- hambox's game file starts at 2026-12-15, so its history from 2026-11-19 to 2026-12-15 exists only in the
  database in user `Work`'s clone. Still to do as `Work`: `git pull`, then `python analyzer/ahs.py push --from-db`.
  Install the upload task for `Work` too (the task runs only while its user is logged in).
- No database exists on hambox (searched every drive). The game file was emptied around 2026-12-15
  (cause unknown: `/ahs clear` or the game dropping a ~50 MB file), and `AHSnapshot.lua.bak` holds
  nothing older. So hambox's snapshots from 2026-11-19 to 2026-12-15 are lost unless Windows
  Previous Versions has a copy.
- Partial salvage: hambox's `Auctionator.lua` is in `<share>/auctionator/`. It keeps a daily high and low
  per item, with large scans on 11-21, 12-03 and 12-07 among others. That gives daily prices only,
  no hour of day. It is LibSerialize-encoded and needs an importer, which is not written yet (Adam to decide).
- hambox still runs addon 0.3 (snapshots carry no `house`). Install 0.4.0 on both PCs.
- Day/night (Alliance): 4 nights with a day on both sides; 416 items pass against ~253 by chance. Still mostly noise.

## 2026-12-15: review, data inventory, goblin AH fix, easier syncing (v0.4.0)

Merged to `main` on 2026-12-15 (commit 69fdea9).

### Where the data is

| Place | What | Notes |
|---|---|---|
| Shared folder `G:\#storage\#data\wow-ah-tracker` on HAMHUB, then named PLEXBOX (`/mnt/g/#storage/#data/wow-ah-tracker` from WSL) | 34 per-snapshot files, 2026-11-16 to 2026-12-15 | 24 pushed by `hambox` up to 2026-11-19, 10 by `plexbox`. From other PCs: `\\HAMHUB\#storage\#data\wow-ah-tracker` (Windows share `#storage` = `G:\#storage`). |
| hambox, Windows user `Work` | Most snapshots: game file (newest 30) and the analysis database (`analyzer/ahsnapshot.sqlite`) | Nothing pushed from hambox since 2026-11-19. Not reachable from PLEXBOX. |
| PLEXBOX game file | `_forever_\WTF\Account\PDXBAGEL\SavedVariables\AHSnapshot.lua`, 10 snapshots | All pushed to the share on 2026-12-15. |
| PLEXBOX analysis database | `~/code/personal/wow-ahsnapshot/analyzer/ahsnapshot.sqlite` (WSL) | Built 2026-12-15 from the share; realm alias `?` -> `CAMWOW US1 Realm 4 PvP`. Gitignored, rebuildable from the share. |

Both PCs play the same WoW account (`PDXBAGEL`), so they share the 15-minute scan cooldown.
The databases are gitignored, so earlier analysis results were never in git.

### Findings

- **Goblin AH scans were mixed into the Alliance market.** Two snapshots (2026-11-30 01:29,
  2026-12-08 23:47) have ~43k auctions against ~270k, prices ~40% higher and a fifth of the
  quantity: Booty Bay/Gadgetzan/Everlook visits recorded as `Alliance`. Both fell in the night
  window, so they biased day/night towards "pricier at night".
- **Realm name went blank.** Snapshots up to 2026-11-19 say `CAMWOW US1 Realm 4 PvP`; from
  2026-11-23 the game returns an empty `GetRealmName()`, stored as `?`. That split one market in two.
  Same account and prices continue, so it is treated as the same realm via an alias.
- **Day/night (Alliance, 34 snapshots):** only 3 nights with a day on both sides (11-16 to 11-18).
  597 items pass the filters against ~390 expected by chance, so most are noise. Market: -1.0% at
  night, +26% units listed at night, trend -2.0%/day. Needs 2-3 more weeks of day + night + next-day visits.
- **Deals backtest:** 1466 flagged deals over 18 snapshot pairs; 33% gone by the next snapshot
  against 15% for normal cheapest listings, so flagged deals do get bought faster.
  `deals` on the newest snapshot finds nothing because there are too few recent snapshots (`--min-seen 6`).

### Changes on the branch

- Addon 0.4.0: each snapshot records `house` (Alliance/Horde/Neutral from the zone and map),
  `zone`, `subzone`, `map`, `npc` (auctioneer ID) and `realmID`; realm falls back to
  `GetNormalizedRealmName()` when `GetRealmName()` is empty. Not yet tested in the live client.
- Analyzer: snapshots get `house`, `house_src` and `realm_raw` (older databases upgrade on open).
  Old snapshots are judged Neutral by size. All analyses group by realm and auction house;
  `--house` selects one. `config --realm-alias`, `push --from-db`.
- Syncing without Python: `tools/windows/ahs-upload.ps1` copies the game file to
  `<share>\raw\<PC>_<account>.lua` on a per-user scheduled task (every 30 min, no window, no admin).
  `import` splits raw files into per-snapshot files. Copy mode tested on PLEXBOX; `-Install` not yet
  run on any PC (the task definition was built and checked without registering it).
- Tests: `tests/markets_test.py` (new); sync and addon simulation tests extended. All pass.

### Next steps

1. Install addon 0.4.0 on each gaming PC
   (`addon/AHSnapshot` into `_forever_\Interface\AddOns`).
2. On hambox as `Work`: `git pull`, then `python analyzer/ahs.py push` and
   `python analyzer/ahs.py push --from-db` to get all of hambox's history into the share.
3. On each PC and Windows user that plays: `tools\windows\ahs-upload.ps1 -ShareDir "\\HAMHUB\#storage\#data\wow-ah-tracker" -Install`.
4. On HAMHUB (then PLEXBOX) nothing is manual: the user units `ahs-import.service` and `ahs-import.timer`
   (in `~/.config/systemd/user/`, added 2026-12-15) run `push` and then `import` hourly in this
   working copy, so keep whatever branch is checked out runnable. Logs:
   `journalctl --user -u ahs-import -n 30`; run now: `systemctl --user start ahs-import.service`.
5. First live check of 0.4.0: open a goblin AH, then `/reload`; `snapshots` should show `Neutral`
   without `(guessed)`, and the realm should not be `?`.
6. Collect day + night + next-day visits for 2-3 weeks, then rerun `daynight`.

### Running the tests on PLEXBOX

lupa is not installed system-wide; use the copy from the wow-shamanhud repo:
`PYTHONPATH=~/code/personal/wow-shamanhud/tests/.deps python3 tests/addon_sim.py` (same for `sync_test.py`).
`daynight_test.py`, `deals_test.py` and `markets_test.py` need nothing extra.
