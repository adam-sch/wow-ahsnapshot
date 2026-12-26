# Game facts the trading advice relies on

Every rule of the game that the analyzer, the addon or the dashboard uses, and how we know it. A fact is
**proven** when it was seen in the game or measured in our own trades. Advice that costs gold rests on
proven facts only; for anything else, try one unit first.

| Fact | Status | How we know | Checked |
|---|---|---|---|
| The auction house takes 5% of a sale | Proven | 54 of our own sales; all 38 over 1 g were 4.99% to 5.00% | 2026-12-25 |
| A 24 hour deposit is 60% of the vendor price in the item's data | Proven for one item | 269 Dark Iron Ore (5s each) showed 8g 7s | 2026-12-21 |
| Listing times are 2, 8 and 24 hours, for 5%, 20% and 60% | 2 and 24 hours proven, 8 reported | 2 hours: 475 Plaguebloom (vendor price 2s 50c) gave back 12.5 copper each, exactly 5%; 24 hours: 269 Dark Iron Ore; 8 hours: [Umbral Market's table](https://umbralmarket.com/forever/auction-houses). To do: read the 8 hour deposit in the Sell tab | 2026-12-25 |
| The deposit comes back with a sale, unit by unit, and is lost on expiry or cancelling | Proven for a sale and an expiry | 475 of 692 Plaguebloom sold: the mail held the sale, less 5%, and the deposit of those 475 | 2026-12-25 |
| The addon's duration codes 1, 2, 3 mean 2, 8, 24 hours | Proven for 1 and 2 | the game gave the ends of two of our auctions: 7,200 and 28,798 seconds after the post | 2026-12-25 |
| Items without a vendor price cost next to nothing to list | Reported | same sources. To do: read it for Firewater in the Sell tab | 2026-12-21 |
| **A vendor price in the item's data means a vendor buys it** | **False** | Blinding Powder has 1s 25c in its data and [no vendor takes it](https://us.forums.blizzard.com/en/wow/t/blinding-powder-has-sellprice-but-unable-to-sell-it-to-a-vendor/2427463) | 2026-12-21 |
| 8 Dark Iron Ore make 1 bar, at the Black Forge | Reported | recipe data; the forge from a wiki. To do: read "Requires" in the Mining window | 2026-12-21 |
| The price feed is our realm type (US PvP, Alliance, house 110) | Proven | 78% of 20,266 items have the same cheapest price as our own scan; other houses 0-2% | 2026-12-21 |
| Raid supplies are cheap at weekends and dear in midweek | **Not shown** | raids opened about 12-09, so three of the four test weekends came before them. Prices rose until then and fell after the hotfixes of 12-11 and 12-17 | 2026-12-21 |
| Raid supplies are dearest from about 16:30 to 19:30, every day | One week of prices | 12-15 to 12-21, all seven days, +5% to +9% for the typical item. That is less than the fees and the spread for most of them | 2026-12-21 |
| A price in the feed labelled 14:00 was taken between about 14:15 and 14:35 | Measured | compared with our own scans of the same hours | 2026-12-22 |
| The time left of an auction in a full scan is 1 to 4: under 30 min, to 2 h, to 12 h, longer | Measured | 3 million listings followed through 40 scans: of those marked 3, 85% are still there after 1 to 2 h and 16% after 8 to 12 h; of those not marked (4, not kept before 0.14.0), 52% | 2026-12-25 |
| The addon can ask the game for the deposit of a listing (`CalculateCommodityDeposit`) | Documented, not seen yet | [API page](https://warcraft.wiki.gg/wiki/API_C_AuctionHouse.CalculateCommodityDeposit). The overview uses it when it answers, else our own rates. To do: compare the overview's deposit with the Sell tab once | 2026-12-21 |
| About five times as many units change hands here in a day as TradeSkillMaster's regional figure says; one seller gets about a tenth of it | Measured, roughly | falls of the cheapest offers between hourly scans over a week, against 15-minute scans and 13 posts of our own. It includes resellers and cancellations, so it is not sales | 2026-12-22 |
| The addon can read your own auctions, and what the Sell and Buy views show | Proven for running auctions; sold ones and the views not seen yet | three auctions were read with units, price and end. To do: the deposit in the overview against the Sell view | 2026-12-25 |
| A listing's price in that list is for one unit | Assumed | the code does not say; the addon takes whichever fits the posted price. To do: the same look at the Auctions tab | 2026-12-23 |
| The Darkmoon Faire runs from 4 to 11 January 2027 in Elwynn | Reported | [a calendar read from the game files](https://kami-labs.fr/en/wow-forever/calendrier-wow-forever-janvier/), not from Blizzard. To do: look at the calendar in the game | 2026-12-22 |
| A Darkmoon deck can be listed, and costs 50 s, 2 g or 6 g for 2, 8 or 24 hours | Listing proven, deposit worked out | decks are on sale in our own scans; vendor price 10 g and our rates. To do: read the deposit in the Sell tab | 2026-12-25 |
| Ace to Eight of one suit combine into the deck by using one of them, without a profession | Reported | [a guide of 2026-12-09](https://wow.gg/guides/wow-forever-darkmoon-decks). To do: buy one Portals set and combine it | 2026-12-25 |
| Combining decks has no cooldown | Unknown | the guide does not say. To do: read the card's tooltip after the first deck | |
| One full scan per account every 15 minutes | Proven | the addon's own scans since November | 2026-12-25 |
| Prices work to the copper, so 1 copper under the cheapest is cheaper | Proven | our posts at 3999, 1655, 5876 and 2326 copper sold at exactly that | 2026-12-25 |
| A listing of trade goods can sell in parts | Proven | 144 of 200 Bear Bruscitti sold | 2026-12-25 |
| Standing still for 5 minutes marks you away, and 30 minutes log you off | Reported | the game's wiki. Tools that press keys or move the character break Blizzard's terms, so the addon has none | 2026-12-25 |
| A mail with goods that ran out lasts 30 days from the end of the auction, so its days left tell when that was | Proven once | 217 Plaguebloom: the mail's time and the auction's end agree to 5 seconds. The sale mail of the same auction still had its full 30 days when first seen, an hour after the end, so it does not tell when the goods sold | 2026-12-25 |
| Units sold from one auction are paid together after it ends, not one by one | Seen once | one mail for 475 of 692 Plaguebloom, about an hour after the end | 2026-12-25 |
| The goblin auction houses are a market of their own | Proven | 0 to 2% of prices the same as ours, see the row on the price feed | 2026-12-21 |
| An artisan Craftsman's Writ pays up to 6 g, once each | Reported | the hotfix note of 2026-12-08; no amount seen yet. To do: hand in one | 2026-12-22 |

## Hotfixes that moved our items

From [Blizzard's hotfix thread](https://us.forums.blizzard.com/en/wow/t/2403040); `ahs.py hotfixes` lists them.

- **2026-12-11** ([post](https://us.forums.blizzard.com/en/wow/t/adjustments-to-consumables-are-now-live-december-11/2447585)):
  elixirs that raise stats last 1 hour instead of 30 minutes, both Firewaters 30 minutes instead of 20, and most
  raid elixirs, flasks and potions need fewer reagents.
- **2026-12-17:** twice as many herbs from each node; mobs drop mana potions twice as often.

The 19 weekend items cost 0.71 of their 12-08 price on 12-12, and 0.44 on 12-19.

## Before new advice reaches the addon, the dashboard or the phone

1. List the game facts it needs and look them up here. Add what is missing.
2. Search the hotfix thread and the bug forum for the item names.
3. For anything not proven: say so, and have one unit tried in the game first.
4. Check that the days a test covers have the same rules as today: no hotfix, raid opening or holiday in between.
5. Test on days that had no part in choosing the idea. Count the cut, lost deposits and unsold stock.
