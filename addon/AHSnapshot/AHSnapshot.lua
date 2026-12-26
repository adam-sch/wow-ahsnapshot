-- AHSnapshot
-- Records a compact price snapshot of the whole auction house every time a
-- full ("replicate") scan happens while you're at the AH. It starts the scan
-- itself when the 15-minute server cooldown allows, and it also records scans
-- started by other addons (e.g. Auctionator's autoscan), since every addon
-- reads the same replicate data. While the auction house window stays open, it
-- scans again each time the cooldown runs out (repeatScan), so a long trading
-- session yields a snapshot every 15 minutes.
--
-- Settings (db.settings), changed with /ahs:
--   autoScan     (default on)  scan when the auction house is opened        /ahs auto on|off
--   repeatScan   (default on)  scan again every 15 minutes while it stays   /ahs repeat on|off
--                              open; needs autoScan on. Prints one line per scan.
--   buyList      (default on)  after a scan, show what is worth buying     /ahs buys on|off
--   overview     (default on)  the panel beside the auction house          /ahs overview on|off|reset
--   prices       (default on)  usual buy and sell prices on item tooltips  /ahs prices on|off
--   trackTrades  (default on)  record your own auction house trades        /ahs trades on|off
--   welcome      (default on)  the greeting at login                      /ahs welcome on|off (alone: show it)
--   maxSnapshots (default 30)  snapshots kept in the game file             /ahs max <n>
--
-- Data lives in the SavedVariable AHSnapshotDB, which WoW writes to
--   WTF\Account\<ACCOUNT>\SavedVariables\AHSnapshot.lua
-- on logout or /reload. The analyzer imports that file.
--
-- AHSnapshotDB = {
--   version   = 3,
--   settings  = { autoScan = true, ..., maxSnapshots = 30 },               -- as above
--   lastReplicate = <epoch of our last ReplicateItems() call, or of a full scan another addon started>,
--   items     = { [itemKey] = { n = "Name", q = quality, v = <vendor sell price> } },
--   snapshots = {
--     { t = <server epoch>, tz = <local UTC offset secs>, realm = "...", realmID = N,
--       faction = <player faction>, house = "Alliance" | "Horde" | "Neutral" (which auction house),
--       zone = "...", subzone = "...", map = <uiMapID>, npc = <auctioneer NPC ID>,
--       auctions = N, noBuyout = N, seconds = <processing time>,
--       pendingNoInfo = N, closedAfter = <seconds>,                       -- since 0.5.0
--       items = PACKED { [itemKey] = "auctions,quantity,min,p10,p25,p50,max" },  -- copper per unit
--       listings = PACKED { [itemKey] = "price:band,price:band,..." } },        -- since 0.5.0
--   },
--   tradeSeq  = N,                                                         -- since 0.7.0
--   trades    = { "seq|epoch|kind|item|quantity|amount|extra", ... },      -- since 0.7.0, oldest first
--   fates     = { "seq|epoch|kind|id|item|units|price|a|b|c|d|e", ... },  -- since 0.15.0, oldest first
--   fateSeq   = N,
--   mine      = { [character GUID] = { [auction ID] = "units/status" } },  -- your auctions as last seen
--   mails     = { { subject and money, epoch it runs out }, ... },         -- the auction house's mails already in fates
--   live      = { t, house, going, thin, book, finds },   -- the last Alliance scan, by itemID: see Going, Chance.Book, Find
--   quick     = { [itemID] = { t, sell } },               -- dumped stacks bought, to be sold the same day
--   panel     = { x, y },                                 -- where the overview was dragged to
--   greeted   = { t, lines, rich },                       -- the last greetings, not to be repeated; 1,000 gold was seen
--   seenVersion = "0.15.2",                               -- its news was said
-- }
-- PACKED (since 0.7.0): the table is stored as a few long strings, { "key=value;key=value;...", ... },
-- because the game's Lua cannot load a file with more than 262,144 different values. It then starts
-- with an empty table and overwrites the file on the next save, so every scan in it is lost. Stored
-- as plain tables, 13 to 15 scans were enough. InitDB packs the scans older versions saved.
--
-- AHSnapshotPlanData (PlanData.lua) is written by the analyzer, not by the game. Copper per unit, times as epochs:
--   { made = <epoch>,
--     days   = "FSSMTWT": the letters of the days in `week`
--     guide  = { [itemID] = { up to 20 numbers, 0 = not known, week = { 7 numbers } } }:
--              1, 2: what the item often dips to ("buy at"), what a listing usually gets ("sell at")
--              3, 6: its highest price of the last 7 days, and when
--              4: how far 1 and 2 can be trusted (3 high, 2 medium, 1 low)
--              5: the units that change hands in an hour
--              7 to 10: not used since 0.14.0
--              11, 12: for Chance.Buy: the last day's usual price (0 = do not rate a buy) and the formula's start
--              13 to 18: for Chance.Sell, only when listings can be rated: how often one just under the cheapest sold
--              within 2 hours, and how high the price gets in 8 hours (10, 30, 50, 70 and 90% points)
--              19: the units usually on sale; 20: the cheapest price of the last 24 hours
--              week = the highest price of each of the last seven finished days, oldest first
--     layers = { [itemID] = { usual, units } }: a stack far under its usual price, in an otherwise normal market, is
--              worth buying, at most so many.
--     buys   = { [itemID] = { kind, limit, sell, units, hours, from, to, list, last, why } }: worth buying up to the
--              limit between from and to, to list between list and last. kind is "evening" or "event".
--     own    = { [itemID] = { n, cost, lost, target, from, to } }: held when it was made: units not listed, what they
--              cost, deposits lost, the price to wait for and, when that has its time, from when to when.
--     known  = { ["<epoch>|<itemID>"] = true }: the purchases it counts; the others in db.trades were made since.
--     scans  = { [epoch] = true }: the scans already imported; InitDB drops them, but for the last two. }
-- The addon never buys, posts or cancels anything.
--
-- itemKey is "itemID", or "itemID:<suffix>" for random-suffix gear, e.g. "15216:of the Bear".
--
-- auctions counts the auctions read, with or without a buyout; noBuyout counts the bid-only
-- ones among them. pendingNoInfo (since 0.5.0) counts auctions whose data (stack size and
-- prices) still had not arrived when the wait for item info ran out; they are in neither count.
-- closedAfter (since 0.5.0) is how many seconds into processing the auction house window was
-- closed; absent when it stayed open. A snapshot is discarded instead of saved when more than
-- Scanning.MAX_MISSING_RATIO of the auctions are unreadable or more than Scanning.MAX_NO_BUYOUT_RATIO are bid-only.
--
-- items[key].v (since 0.5.0) is the vendor sell price of one unit in copper, from the 11th
-- value of GetItemInfo. It is only a number in the item's data: some items have one although no
-- vendor buys them (Blinding Powder does), so never treat it as money you can get. It belongs to
-- the item ID, so every suffix of an item gets the same value. 0 means vendors pay nothing for it; the field is absent while it is unknown.
--
-- snapshot.listings (since 0.5.0) holds every auction of a thin single-unit item: an item key
-- whose auctions with a buyout all have quantity 1, number at most LISTING_MAX_AUCTIONS (6),
-- and include at least one at LISTING_MIN_BUYOUT (50 silver) or more, so a key stays listed
-- when a cheap auction appears next to dearer ones. Each auction is "buyout:band", buyout
-- in copper, cheapest first. band is the auction's time left as GetReplicateItemTimeLeft gives it:
-- 1 under 30 min, 2 30 min-2 h, 3 2-12 h, 4 over 12 h (empty before 0.14.0); empty when the client did not report
-- it. Bid-only auctions are left out, so a key's listing count equals the auctions field of
-- its items entry. Example: listings = { ["13965"] = "1180000:2,1250000:3,1400000:" }
--
-- trades (since 0.7.0) lists your own auction house trades, amounts in copper:
--   B  bought:  amount = total paid; empty when the client did not report it
--   P  posted:  amount = buyout per unit, extra = duration (the client's 1, 2 or 3)
--   S  sold:    amount = sale price before the cut, extra = the cut. Recorded when you take the
--               money from the auction house's mail. When the client has not loaded the mail's
--               invoice, amount is the money in the mail (after the cut) and extra is empty.
-- item is an itemKey, or "n:Name" where the game gives only a name (sale mails). seq counts up, so
-- two equal trades in the same second stay apart. The newest MAX_TRADES are kept.
--
-- fates (since 0.15.0) tells what becomes of your auctions, so that the chances shown can be checked against what
-- really sold. Copper per unit; empty where not known. The newest Fate.MAX are kept.
--   P  a post:      id, item, units, price, duration, the chance shown (percent), cheapest on sale, units on sale for
--                   that price or less, market value and units on sale in the last scan
--   A  an auction in your list, when it is first seen there and when it changed: id, item, units, price, status
--                   (the client's 0 = active, 1 = sold), epoch it ends
--   G  an auction that is no longer in your list: id
--   C  you cancelled: id
--   M  a mail of the auction house, once: id = "S" sold, "E" expired or "R" cancelled, item "n:Name", units, money in
--                   the mail (in all), seconds until the mail runs out
--   F  a find of a scan: id = its kind, item, units, limit, the price to sell at

local ADDON_NAME = ...

-- Said at login. The .toc has it too, but the game may still hold the .toc from before the update after a /reload.
local VERSION = "0.15.2"
local NEWS = "smaller buys rated high are shown too, from 10 gold, none for more than 5 bag slots."   -- said once

local DB_VERSION         = 3
local REPLICATE_COOLDOWN = 15 * 60 -- server allows one full scan per account per 15 minutes
local AUTO_SCAN_DELAY    = 2       -- seconds after opening the AH (lets other addons go first)
local REPEAT_MARGIN      = 5       -- seconds past the cooldown before a repeat scan, for clock skew
local Scanning = {                  -- a table: the game's Lua allows a file 200 locals, and this one is close
  BATCH_SIZE = 500,                 -- auctions read per frame
  SUMMARY_BATCH = 300,              -- items summarized per frame
  RETRY_INTERVAL = 0.5,             -- seconds between retries for items whose data isn't cached yet
  ITEM_WAIT = 30,                   -- seconds to wait for item info, then record the rest by item ID only
                                    -- (auctions that still have no price by then are counted as pendingNoInfo)
  REREQUEST_EVERY = 4,              -- re-ask the server for item data every N retries
  REQUEST_TIMEOUT = 90,
  SCAN_TIMEOUT = 180,               -- give up on a snapshot that hasn't finished in this many seconds
  DUPLICATE_WINDOW = 10 * 60,       -- ignore repeated replicate events for the same scan
  MAX_MISSING_RATIO = 0.05,         -- discard the snapshot if more than 5% of auctions were unreadable
  MAX_NO_BUYOUT_RATIO = 0.05,       -- or bid-only (normal scans have a few dozen in 270,000 auctions)
}
-- Individual listings are recorded for item keys whose auctions all hold one unit, number at most
-- LISTING_MAX_AUCTIONS, and have a most expensive buyout of at least LISTING_MIN_BUYOUT copper.
local LISTING_MAX_AUCTIONS = 6
local LISTING_MIN_BUYOUT   = 5000  -- 50 silver

local PACK_CHUNK = 50000           -- characters per string of a packed table, see PACKED above
local MAX_TRADES = 2000            -- own trades kept in the game file
local Fate = { MAX = 3000, SAME_MAIL = 900 }    -- what becomes of your auctions, see db.fates; seconds two sights of one mail may differ
local KEEP_IMPORTED = 2            -- scans kept in the game file although the analyzer has them

-- What GetReplicateItemTimeLeft gives, 1 to 4, as stored in a listing; anything else is recorded as unknown.
local BAND_TEXT = { [0] = "0", [1] = "1", [2] = "2", [3] = "3", [4] = "4" }

local DEFAULTS = { autoScan = true, repeatScan = true, trackTrades = true, buyList = true, prices = true, overview = true, welcome = true, maxSnapshots = 30 }
local CRASH = 0.70               -- a market this far under a buy limit has broken: not called a buy
local TRADE_MAX = 1500000        -- copper in one trade
local LAYER_UNDER, LAYER_NORMAL = 0.85, 0.90   -- the cheapest against the market, the market against the usual price
local LAYER_RETURN = 1.15        -- least return on a dumped stack
local LAYER_GAIN, BUY_GAIN = 50000, 80000      -- least gain worth the effort, after fees: evenings bring less than hoped
local SALE_CUT = 0.95            -- what is left of a sale
local EVENING_FLOOR = 0.85       -- of its limit: an evening item cheaper than that is falling, not cheap
local LATER_SHARE = 0.25         -- of your gold, at most, in goods to be sold weeks from now
local PLAN_MAX_AGE = 36 * 3600   -- an older plan gives no advice: its limits follow the last days
local GUIDE_MAX_AGE = 72 * 3600  -- usual prices move slowly: shown longer, with their age

local db
local ahOpen = false
local ahLocation          -- where the AH was opened (zone, map, auctioneer, which house)
local scan                -- state of the snapshot being processed, or nil
local requestedAt         -- GetTime() of our pending ReplicateItems() call
local requestQuiet        -- the pending call is a repeat scan: report only the result
local repeatAt            -- GetTime() when the pending repeat-scan timer fires, or nil
local lastProcessedAt     -- GetTime() when we last started processing replicate data
local button

local floor, ceil, max, min, format = math.floor, math.ceil, math.max, math.min, string.format

local function Print(msg)
  print("|cff33ff99AHSnapshot|r: " .. msg)
end

local function Round(x)
  return floor(x + 0.5)
end

local Coin
function Coin(copper)     -- short: "1g 38s", "48s 98c", "7c"
  copper = floor(copper + 0.5)
  if copper < 0 then return "-" .. Coin(-copper) end
  local g, s, c = floor(copper / 10000), floor(copper % 10000 / 100), copper % 100
  if g >= 100 then return g .. "g" end
  if g > 0 then return g .. "g" .. (s > 0 and " " .. s .. "s" or "") .. (c > 0 and g < 10 and " " .. c .. "c" or "") end
  if s > 0 then return s .. "s" .. (c > 0 and " " .. c .. "c" or "") end
  return c .. "c"
end

local function When(t)           -- on the player's own clock; a date once "Saturday" could be the wrong one
  if t - GetServerTime() > 5 * 86400 then return tonumber(date("%d", t)) .. " " .. date("%b", t) end
  return date(date("%x", t) == date("%x", GetServerTime()) and "%H:%M" or "%a %H:%M", t)
end

local function FormatDuration(seconds)
  seconds = max(0, floor(seconds))
  return format("%d:%02d", floor(seconds / 60), seconds % 60)
end

local ShowFinds      -- defined with the UI below
local Overview = {}  -- the panel beside the auction house, defined with the UI below
local UpdateButton   -- defined with the UI below
local ScheduleRepeat -- defined after RequestScan

-- Every scan step runs through Run(): if anything errors, the scan is abandoned
-- and the error is printed in chat (WoW hides Lua errors by default), instead of
-- leaving the scan stuck forever.
local function AbortScan(reason)
  scan = nil
  requestedAt = nil
  Print("|cffff5555" .. reason .. "|r")
  UpdateButton()
  ScheduleRepeat()
end

local function Run(fn)
  local ok, err = xpcall(fn, function(e) return tostring(e) end)
  if not ok then
    AbortScan("Error while recording; snapshot abandoned. Please report: " .. err)
  end
end

local function After(delay, fn)
  C_Timer.After(delay, function() Run(fn) end)
end

---------------------------------------------------------------------------
-- Saved data
---------------------------------------------------------------------------

-- { [key] = "value" } as a list of long "key=value;key=value" strings (keys and values hold no = or ;).
local function Pack(map)
  local parts, buffer, size = {}, {}, 0
  for key, value in pairs(map) do
    local entry = key .. "=" .. value
    buffer[#buffer + 1] = entry
    size = size + #entry + 1
    if size >= PACK_CHUNK then
      parts[#parts + 1] = table.concat(buffer, ";")
      buffer, size = {}, 0
    end
  end
  if #buffer > 0 then parts[#parts + 1] = table.concat(buffer, ";") end
  return parts
end

local function InitDB()
  AHSnapshotDB = AHSnapshotDB or {}
  db = AHSnapshotDB
  db.version = db.version or DB_VERSION
  if db.version < 2 then
    -- v1 keyed suffix gear by a link field Forever doesn't fill, so every suffix
    -- of an item was merged under its itemID. The name cache was keyed the same
    -- way; rebuild it. (Old snapshots stay; the analyzer skips them.)
    db.items = {}
    db.version = 2
  end
  db.settings = db.settings or {}
  if db.version < 3 then
    -- A full snapshot is ~1 MB in this file, so the old default of 150 meant a
    -- ~150 MB SavedVariables file (slow logins). Snapshots are meant to be moved
    -- out with the analyzer's `import`/`push`, so keep only a buffer here.
    if db.settings.maxSnapshots == 150 then db.settings.maxSnapshots = DEFAULTS.maxSnapshots end
    db.version = 3
  end
  for k, v in pairs(DEFAULTS) do
    if db.settings[k] == nil then db.settings[k] = v end
  end
  db.items = db.items or {}
  db.snapshots = db.snapshots or {}
  -- What the analyzer already has only makes the file, and with it every /reload and upload, slower.
  local imported = type(AHSnapshotPlanData) == "table" and AHSnapshotPlanData.scans
  if type(imported) == "table" then
    for i = #db.snapshots - KEEP_IMPORTED, 1, -1 do
      if imported[db.snapshots[i].t] then table.remove(db.snapshots, i) end
    end
  end
  for _, snapshot in ipairs(db.snapshots) do
    for _, field in ipairs({ "items", "listings" }) do
      local map = snapshot[field]
      if type(map) == "table" and next(map) ~= nil and map[1] == nil then snapshot[field] = Pack(map) end
    end
  end
  db.trades = db.trades or {}
  db.tradeSeq = db.tradeSeq or 0
  for _, name in ipairs({ "fates", "mine", "mails" }) do db[name] = type(db[name]) == "table" and db[name] or {} end
  db.fateSeq = db.fateSeq or 0
end

-- The cooldown is per account and shared by every addon, so also honour
-- Auctionator's record of its own last full scan if it's installed.
local function LastReplicateTime()
  local last = db.lastReplicate or 0
  local other = Auctionator and Auctionator.SavedState and Auctionator.SavedState.TimeOfLastReplicateScan
  if type(other) == "number" and other > last then last = other end
  return last
end

local function SecondsUntilReady()
  return max(0, LastReplicateTime() + REPLICATE_COOLDOWN - time())
end

local function LocalUTCOffset(t)
  local loc = date("*t", t)
  local utc = date("!*t", t)
  utc.isdst = loc.isdst
  return floor(difftime(time(loc), time(utc)))
end

---------------------------------------------------------------------------
-- Item keys
---------------------------------------------------------------------------

-- Random-suffix gear ("Raider's Cloak of the Bear") shares one itemID across all
-- suffixes, and Forever links don't carry the old numeric suffix ID. So the
-- suffix is taken from the name: if the auction's full name extends the item's
-- base name, the extra words are the suffix and become part of the key.
local baseNames = {}

-- Goblin auction houses (Booty Bay, Gadgetzan, Everlook) share one neutral market that is
-- separate from the faction auction houses. uiMapIDs are the classic zone maps.
local NEUTRAL_MAPS  = { [1434] = true, [1446] = true, [1452] = true }
local NEUTRAL_ZONES = {
  ["Stranglethorn Vale"] = true, ["Tanaris"] = true, ["Winterspring"] = true,
  ["Booty Bay"] = true, ["Gadgetzan"] = true, ["Everlook"] = true,
}

local function NonEmpty(text)
  if type(text) == "string" and text ~= "" then return text end
end

-- Where the player is standing and who they are talking to, taken when the AH opens.
local function AuctionHouseLocation()
  local loc = {
    zone    = NonEmpty(GetRealZoneText and GetRealZoneText()),
    subzone = NonEmpty(GetSubZoneText and GetSubZoneText()),
    map     = C_Map and C_Map.GetBestMapForUnit and C_Map.GetBestMapForUnit("player") or nil,
  }
  local guid = UnitGUID and UnitGUID("npc")
  if guid then
    loc.npc = tonumber(guid:match("^Creature%-%d+%-%d+%-%d+%-%d+%-(%d+)"))
  end
  local neutral = (loc.map and NEUTRAL_MAPS[loc.map])
    or (loc.zone and NEUTRAL_ZONES[loc.zone]) or (loc.subzone and NEUTRAL_ZONES[loc.subzone])
  loc.house = neutral and "Neutral" or UnitFactionGroup("player")
  return loc
end

local function RealmName()
  return NonEmpty(GetRealmName and GetRealmName())
    or NonEmpty(GetNormalizedRealmName and GetNormalizedRealmName())
end

local vendorPrices = {}
Scanning.stacks = {}                -- [itemID] = how many fit in a bag slot

local function BaseName(itemID)
  local base = baseNames[itemID]
  if base == nil then
    local stack, sellPrice, _
    -- the stack size is GetItemInfo's 8th value, the vendor sell price its 11th
    if C_Item and C_Item.GetItemInfo then
      base, _, _, _, _, _, _, stack, _, _, sellPrice = C_Item.GetItemInfo(itemID)
    elseif GetItemInfo then
      base, _, _, _, _, _, _, stack, _, _, sellPrice = GetItemInfo(itemID)
    end
    if base then
      baseNames[itemID] = base
      if type(sellPrice) == "number" and sellPrice >= 0 then vendorPrices[itemID] = sellPrice end
      if type(stack) == "number" and stack >= 1 then Scanning.stacks[itemID] = stack end
    end
  end
  return base
end

-- Vendor sell price of one unit in copper (0 = vendors pay nothing), or nil while unknown.
local function VendorPrice(itemID)
  BaseName(itemID)
  return vendorPrices[itemID]
end

local function ItemKey(itemID, fullName)
  if fullName then
    local base = BaseName(itemID)
    if base and #fullName > #base + 1 and fullName:sub(1, #base + 1) == base .. " " then
      return itemID .. ":" .. fullName:sub(#base + 2)
    end
  end
  return tostring(itemID)
end

---------------------------------------------------------------------------
-- Snapshot processing
---------------------------------------------------------------------------

-- Time-left band of one replicate auction as stored in a listing ("" when unknown).
-- The function may not exist on every client; if it errors, it is not called again this scan.
local function TimeLeftBand(state, index)
  local fn = state.timeLeft
  if not fn then return "" end
  local ok, band = pcall(fn, index)
  if not ok then
    state.timeLeft = nil
    return ""
  end
  return BAND_TEXT[band] or ""
end

local function Record(info, link, index)
  local name, count, quality, buyout, itemID = info[1], info[3], info[4], info[10], info[17]
  if not count or count <= 0 then
    -- every auction holds at least one unit: this entry's data never arrived
    scan.noInfo = scan.noInfo + 1
    return
  end
  local fullName = (link and link:match("|h%[(.-)%]|h")) or name
  if fullName == "" then fullName = nil end
  local key = ItemKey(itemID, fullName)

  -- Only name a plain itemID key once we know the name *is* the base name, so a
  -- suffixed name never ends up labelling the base item.
  local entry = db.items[key]
  if not (entry and entry.n) and fullName and (key ~= tostring(itemID) or fullName == BaseName(itemID)) then
    entry = entry or {}
    entry.n, entry.q = fullName, quality
    db.items[key] = entry
  end
  if not (entry and entry.v) then
    local vendor = VendorPrice(itemID)
    if vendor then
      entry = entry or {}
      entry.v = vendor
      db.items[key] = entry
    end
  end

  scan.auctions = scan.auctions + 1
  if not buyout or buyout <= 0 then
    scan.noBuyout = scan.noBuyout + 1 -- bid-only auction: no buyout price to record
    return
  end

  local bucket = scan.buckets[key]
  if not bucket then
    bucket = {}
    scan.buckets[key] = bucket
    scan.keys[#scan.keys + 1] = key
  end
  -- flat pairs: unit price, quantity
  bucket[#bucket + 1] = buyout / count
  bucket[#bucket + 1] = count

  -- Time-left bands, kept only while the key can still qualify for a listings record
  -- (false once it can't, which also frees the list).
  local bands = scan.bands[key]
  if bands ~= false then
    if count ~= 1 or #bucket > 2 * LISTING_MAX_AUCTIONS then
      scan.bands[key] = false
    else
      if not bands then
        bands = {}
        scan.bands[key] = bands
      end
      bands[#bands + 1] = TimeLeftBand(scan, index)
    end
  end
end

local PERCENTILES = { 0.10, 0.25, 0.50 }

-- Quantity-weighted stats for one item, encoded as
-- "auctions,quantity,min,p10,p25,p50,max" (copper per unit).
local function Summarize(bucket)
  local n = #bucket / 2
  local order = {}
  local totalQty = 0
  for i = 1, n do
    order[i] = i
    totalQty = totalQty + bucket[2 * i]
  end
  table.sort(order, function(a, b) return bucket[2 * a - 1] < bucket[2 * b - 1] end)

  local result = {}
  local cumulative, t = 0, 1
  local needed = max(1, ceil(PERCENTILES[t] * totalQty))
  for _, i in ipairs(order) do
    cumulative = cumulative + bucket[2 * i]
    while t <= #PERCENTILES and cumulative >= needed do
      result[t] = bucket[2 * i - 1]
      t = t + 1
      if t <= #PERCENTILES then needed = max(1, ceil(PERCENTILES[t] * totalQty)) end
    end
  end

  -- %.0f, not %d: unit prices can exceed 2^31 copper (troll listings up to ~10M gold),
  -- which overflows %d.
  return format("%d,%d,%.0f,%.0f,%.0f,%.0f,%.0f",
    n, totalQty,
    Round(bucket[2 * order[1] - 1]),
    Round(result[1]), Round(result[2]), Round(result[3]),
    Round(bucket[2 * order[n] - 1]))
end

---------------------------------------------------------------------------
-- Prices and opportunities
---------------------------------------------------------------------------

-- The plan and the usual prices come from the Alliance's auction house: on a Horde character they are not shown.
local function OwnPrices()
  return not UnitFactionGroup or UnitFactionGroup("player") == "Alliance"
end

-- Part of the analyzer's data, such as "buys", or an empty table when it is missing, too old or for another house.
-- The age of the prices in the file, which can be older than the file itself; nil without a file.
local function PriceAge()
  local data = AHSnapshotPlanData
  local t = type(data) == "table" and (tonumber(data.prices) or tonumber(data.made) or 0)
  return t and GetServerTime() - t
end

local function PlanPart(name)
  local data = AHSnapshotPlanData
  local fresh = type(data) == "table" and PriceAge() <= PLAN_MAX_AGE and OwnPrices()
  local part = fresh and data[name]
  return type(part) == "table" and part or {}
end

-- The usual prices of an item and their age in seconds, or nil when unknown or too old.
local function GuideFor(itemID)
  local data = AHSnapshotPlanData
  if type(data) ~= "table" or type(data.guide) ~= "table" then return nil end
  local age = PriceAge()
  local guide = data.guide[itemID]
  if age > GUIDE_MAX_AGE or not OwnPrices() or type(guide) ~= "table" then return nil end
  for i = 1, 3 do
    if type(guide[i]) ~= "number" then return nil end
  end
  return guide, age
end

-- What you bought that the plan does not know of yet: units and copper by item ID.
local function UnseenBuys()
  local units, paid = {}, {}
  local data = type(AHSnapshotPlanData) == "table" and AHSnapshotPlanData or {}
  local known = type(data.known) == "table" and data.known
  local since = GetServerTime() - 7 * 86400
  for i = #db.trades, 1, -1 do
    local t, kind, item, quantity, amount = db.trades[i]:match("^%d+|(%d+)|(%a)|([^|]*)|(%d+)|(%d*)")
    if t and tonumber(t) <= since then break end
    if kind == "B" and not (known and known[t .. "|" .. item]) then
      units[item] = (units[item] or 0) + tonumber(quantity)
      paid[item] = (paid[item] or 0) + (tonumber(amount) or 0)
    end
  end
  return units, paid
end

-- The offers of an item as { unit price, units }, cheapest first, and the units in all.
local function Offers(bucket)
  local offers, total = {}, 0
  for i = 1, #bucket, 2 do
    offers[#offers + 1] = { bucket[i], bucket[i + 1] }
    total = total + bucket[i + 1]
  end
  table.sort(offers, function(a, b) return a[1] < b[1] end)
  return offers, total
end

-- The price a listing has to beat: where the units on sale add up to a quarter of an hour's flow. The single
-- cheapest listing misleads, one unit often stands far below the rest.
local function Going(bucket, flow)
  local offers, need, run = Offers(bucket), max(1, (tonumber(flow) or 0) * 0.25), 0
  for _, offer in ipairs(offers) do
    run = run + offer[2]
    if run >= need then return offer[1] end
  end
  return offers[#offers] and offers[#offers][1], true      -- hardly any on sale: the dearest of a few may be absurd
end

local LISTED_H = { 2, 8, 24 }                 -- by the duration code of a post
local DEPOSIT_RATE = { 0.05, 0.20, 0.60 }     -- of the vendor price, when the game does not tell

-- The deposit for `units` of an item: the game's own figure where it gives one, else worked out.
local function Deposit(itemID, code, units)
  local ok, fee = pcall(function() return C_AuctionHouse.CalculateCommodityDeposit(itemID, code, units) end)
  if ok and type(fee) == "number" and fee > 0 then return fee end
  return (VendorPrice(itemID) or 0) * DEPOSIT_RATE[code] * units
end

-- The offers of an item, its market value (the average price of the cheapest 15% of the units) and the units in all.
local function Book(bucket)
  local offers, total = Offers(bucket)
  local need, left, sum = max(1, total * 0.15), 0, 0
  for _, offer in ipairs(offers) do
    local take = min(offer[2], need - left)
    left, sum = left + take, sum + take * offer[1]
    if left >= need then break end
  end
  return offers, left > 0 and sum / left or 0, total
end

-- How likely a purchase makes gold within three days, and a listing sells within 8 hours when it is put up again
-- whenever it runs out. Measured on one week; see analyzer/ahsnap/chance.py, which has the same formulas.
local Chance = { FILE_AGE = 12 * 3600, SCAN_AGE = 3600, BUY_MIN = 50000, BUY_BOOK = 0.3, DIP = 0.90, STAKE = 100000, SLOTS = 5, SHARE = 0.5, GAIN = 1.10, UNIT = 300, GLUT = 2.0, GLUT_CHANCE = 0.40 }
do
  local ln = math.log
  local function Logit(x)
    x = max(0.03, min(0.97, x))
    return ln(x / (1 - x))
  end

  -- The guide entry of an item, or an empty one when it is missing or its file is too old to rate with.
  local function Known(itemID)
    local guide, age = GuideFor(itemID)
    return guide and age <= Chance.FILE_AGE and guide or {}
  end

  -- The scan's numbers for an item, while they are young enough: going price, market value, units on sale, and
  -- the average cost of the units one would buy, with how many those are.
  local function Seen(itemID)
    local live = type(db.live) == "table" and db.live or {}
    local book = type(live.book) == "table" and live.book[itemID]
    if type(book) ~= "table" or GetServerTime() - (tonumber(live.t) or 0) > Chance.SCAN_AGE then return nil end
    return live.going[itemID], book[1], book[2], book[3], book[4], book[5]
  end

  -- Whether far more than usual is on sale: more is coming than goes.
  function Chance.Glut(itemID)
    local live = type(db.live) == "table" and db.live or {}      -- a scan of today still tells
    local book = GetServerTime() - (tonumber(live.t) or 0) < 86400 and type(live.book) == "table" and live.book[itemID]
    local units, usual = type(book) == "table" and tonumber(book[2]), tonumber(Known(itemID)[19]) or 0
    return units and usual > 0 and units > Chance.GLUT * usual
  end

  -- Chance and word, or nil and why there is none. Then the cost of the purchase in all, its units and unit price.
  -- `at` = the average price of the units somebody is about to buy, when it is not the usual amount.
  function Chance.Buy(itemID, at)
    local guide = Known(itemID)
    local usual, start = tonumber(guide[11]) or 0, tonumber(guide[12]) or 0
    if usual <= 0 then return nil end
    local _, _, _, price, units, cheapest = Seen(itemID)
    if not price then return nil end
    if price * units < Chance.BUY_MIN then return nil, "trade under 5 g" end
    price = at or price
    if price < 0.65 * usual then return nil, "none, the price has just broken" end
    local d = ln(price / usual)
    local p = 1 / (1 + math.exp(-(start / 100 - (d < 0 and 3.0 * max(d, -0.2) or 6.8 * min(d, 0.25)))))
    if Chance.Glut(itemID) then p = min(Chance.GLUT_CHANCE, p) elseif price > Chance.DIP * usual or (cheapest or price) > (tonumber(guide[20]) or 0) then p = min(0.60, p) end
    return max(20, min(75, 5 * floor(p * 20 + 1e-9))), p >= 0.65 and "high" or p >= 0.60 and "medium" or "low", price * units, units, price
  end

  -- Up to this price a purchase is rated high, or nil. A lowest price that far under the usual one was one freak listing.
  function Chance.Limit(itemID)
    local guide = Known(itemID)
    local usual = tonumber(guide[11]) or 0
    if usual <= 0 or usual * (tonumber(guide[5]) or 0) * 0.5 < Chance.BUY_MIN then return nil end
    local gap = Logit(0.65) - (tonumber(guide[12]) or 0) / 100
    if gap > 0.6 then return nil end
    local low = tonumber(guide[20]) or 0                      -- of the last 24 hours
    local limit = low > 0 and floor(min(low, usual * min(Chance.DIP, math.exp(-gap / 3.0)))) or 0
    return limit >= 0.65 * usual and limit or nil
  end

  function Chance.HighUnder(itemID)
    return not Chance.Glut(itemID) and Chance.Limit(itemID) or nil
  end

  function Chance.Sell(itemID, price)
    local guide, going, market, units = Known(itemID), Seen(itemID)
    local usual, flow = tonumber(guide[2]) or 0, tonumber(guide[5]) or 0
    if not going or not price or price < 10 or usual <= 0 or not tonumber(guide[18]) then return nil end
    local level = 0.05
    if price < guide[14] then
      level = 0.95
    else
      for i = 1, 4 do
        local low, high = guide[13 + i], guide[14 + i]
        if price >= low and price < high then level = 1 - (0.2 * i - 0.1 + 0.2 * (price - low) / (high - low)) end
      end
    end
    local hour = tonumber(date("%H", GetServerTime()))
    local z = -0.92 + 0.54 * Logit(level) - 6.00 * max(ln(price / market), ln(0.85)) - 1.80 * min(1, max(0, ln(price / usual)))
      - 0.54 * max(ln((units + 1) / (24 * flow + 1)), ln(1 / 3)) + (price <= going and 0.50 or 0) + 0.44 * Logit(guide[13])
      - (hour >= 17 and hour <= 20 and 0.30 or 0)
    local shown = min(90, max(10, 10 * floor(1 / (1 + math.exp(-z)) * 10 + 0.5)))
    return shown, shown >= 70 and "high" or shown >= 40 and "medium" or "low"
  end
end

-- The cheapest units at or under a price: how many, at most `most` and for TRADE_MAX copper, and what they cost.
local function Take(offers, price, most)
  local units, cost = 0, 0
  for _, offer in ipairs(offers) do
    local room = min(most - units, floor((TRADE_MAX - cost) / offer[1]))
    if offer[1] > price or room <= 0 then break end
    local take = min(offer[2], room)
    units, cost = units + take, cost + take * offer[1]
  end
  return units, cost
end

-- What the chances need to know of an item's offers: { market value, units, average cost of the units to buy, how many, cheapest,
-- how many of those are there for `limit` or less, and what they cost }.
-- Those are what changes hands in half an hour, at most Chance.BUY_BOOK of what is on sale, TRADE_MAX copper and what fits in
-- Chance.SLOTS bag slots: goods bought by the hundred fill the bags and the mailbox, and in the replay of 2026-12-26 earned nothing extra.
function Chance.Book(bucket, flow, limit, stack)
  local offers, market, total = Book(bucket)
  local units, cost = Take(offers, math.huge, max(1, floor(min((tonumber(flow) or 0) * 0.5, total * Chance.BUY_BOOK, Chance.SLOTS * (stack or 20)))))
  local good, sum = Take(offers, limit or 0, units)
  return { market, total, units > 0 and cost / units or 0, units, offers[1] and offers[1][1], good, sum }
end

-- What is worth buying of one item right now, or nil: { kind, units, cost, limit, sell, gain, hours, list }.
-- Two kinds. "layer": somebody dumped a stack at LAYER_UNDER or less of an otherwise normal market. When the
-- whole market is lower it is no bargain: such buys lost gold in the test. Or an entry of the analyzer's buys.
local function Find(itemID, bucket, now)
  local spot, buy = PlanPart("layers")[itemID], PlanPart("buys")[itemID]
  if type(spot) ~= "table" and type(buy) ~= "table" then return nil end
  local offers, market = Book(bucket)
  if #offers == 0 then return nil end
  if type(spot) == "table" and offers[1][1] <= LAYER_UNDER * market and market >= LAYER_NORMAL * spot[1] then
    local fee = Deposit(itemID, 1, 1)
    local limit = floor((spot[1] * SALE_CUT - fee) / LAYER_RETURN)
    local units, cost = Take(offers, limit, spot[2])
    local gain = units * (spot[1] * SALE_CUT - fee) - cost
    if gain >= LAYER_GAIN then
      return { kind = "layer", units = units, cost = cost, limit = limit, sell = spot[1], gain = gain, hours = 2 }
    end
  end
  if type(buy) == "table" and now >= buy.from and now < buy.to and market <= buy.limit
    and market >= (buy.kind == "evening" and EVENING_FLOOR or CRASH) * buy.limit then
    local units, cost = Take(offers, buy.limit, buy.units)
    -- the evening's rise starts from today's price, not from the one the file was made with
    local sell = buy.kind == "evening" and min(buy.sell, floor(market * buy.sell / buy.limit)) or buy.sell
    local gain = units * (sell * SALE_CUT - Deposit(itemID, buy.hours == 8 and 2 or 1, 1)) - cost
    if gain >= BUY_GAIN then
      return { kind = buy.kind, units = units, cost = cost, limit = buy.limit, sell = sell, gain = gain, hours = buy.hours, list = buy.list }
    end
  end
end

-- Every auction of a thin single-unit item as "buyout:band,..." (cheapest first), or nil if the
-- key doesn't qualify. bucket holds (unit price, 1) pairs in the same order as bands.
-- The price floor applies to the most expensive auction, so a cheap deal never hides the key.
local function EncodeListings(bucket, bands)
  if not bands then return nil end
  local n = #bands
  local order, highest = {}, 0
  for i = 1, n do
    if bucket[2 * i - 1] > highest then highest = bucket[2 * i - 1] end
    order[i] = i
  end
  if highest < LISTING_MIN_BUYOUT then return nil end
  table.sort(order, function(a, b)
    local pa, pb = bucket[2 * a - 1], bucket[2 * b - 1]
    if pa ~= pb then return pa < pb end
    return bands[a] < bands[b]
  end)
  local parts = {}
  for j, i in ipairs(order) do
    parts[j] = format("%.0f:%s", bucket[2 * i - 1], bands[i])
  end
  return table.concat(parts, ",")
end

local function ScanProgressText(state)
  if state.phase == "reading" then
    return format("reading auctions %d%%", floor(state.nextIndex / state.total * 100))
  elseif state.phase == "loading" then
    return format("waiting for item info on %d auctions", #state.pending)
  end
  return "saving"
end

function UpdateButton()
  if Overview.Later then Overview.Later() end
  if not button then return end
  if scan then
    if scan.phase == "reading" then
      button:SetText(format("Recording %d%%", floor(scan.nextIndex / scan.total * 100)))
    elseif scan.phase == "loading" then
      button:SetText("Loading items...")
    else
      button:SetText("Saving...")
    end
    button:Disable()
  elseif requestedAt then
    button:SetText("Waiting...")
    button:Disable()
  else
    button:SetText("Snapshot")
    button:Enable()
  end
end

local function Finish(snapshot, message)
  scan = nil
  if snapshot then
    table.insert(db.snapshots, snapshot)
    local limit = tonumber(db.settings.maxSnapshots) or DEFAULTS.maxSnapshots
    local dropped = 0
    while #db.snapshots > limit do
      table.remove(db.snapshots, 1)
      dropped = dropped + 1
    end
    if dropped > 0 then
      message = message .. format(" (dropped %d oldest; limit %d, change with /ahs max <n>)", dropped, limit)
    end
  end
  Print(message)
  UpdateButton()
  ScheduleRepeat()
  C_Timer.After(1, function() Overview.AskOwn() end)
end

-- Why a snapshot came back incomplete, for the discard message.
local function IncompleteReason(state)
  if state.closedAt then
    return format("The auction house was closed %ds into the scan; keep it open until the snapshot is saved.",
      Round(state.closedAt - state.startedAt))
  end
  return "The server may be busy; try again in 15 minutes."
end

local function Finalize(state)
  if scan ~= state then return end

  local unreadable = state.missing + state.noInfo
  if unreadable > state.total * Scanning.MAX_MISSING_RATIO then
    Finish(nil, format("Discarded this snapshot: %d of %d auctions could not be read (%d had no data after %ds). %s",
      unreadable, state.total, state.noInfo, Scanning.ITEM_WAIT, IncompleteReason(state)))
    return
  end
  if state.noBuyout > state.total * Scanning.MAX_NO_BUYOUT_RATIO then
    Finish(nil, format("Discarded this snapshot: %d of %d auctions came without a buyout price. %s",
      state.noBuyout, state.total, IncompleteReason(state)))
    return
  end

  state.phase = "saving"
  UpdateButton()
  local out, listings, count, index = {}, {}, 0, 1
  local finds, going, thin, book = {}, {}, {}, {}
  local function Step()
    if scan ~= state then return end
    local last = min(index + Scanning.SUMMARY_BATCH - 1, #state.keys)
    for i = index, last do
      local key = state.keys[i]
      local bucket = state.buckets[key]
      out[key] = Summarize(bucket)
      listings[key] = EncodeListings(bucket, state.bands[key])
      local alliance = state.location.house == "Alliance"      -- the only house the prices are for
      local itemID = alliance and tonumber(key)
      local guide = itemID and GuideFor(itemID)
      if guide then
        going[itemID], thin[itemID] = Going(bucket, guide[5])
        local fine, one = pcall(Chance.Book, bucket, guide[5], Chance.Limit(itemID), BaseName(itemID) and Scanning.stacks[itemID])
        if fine then book[itemID] = one end
      end
      if itemID then
        local fine, find = pcall(Find, itemID, bucket, state.serverTime)      -- a damaged file must not cost the scan
        if fine then finds[itemID] = find end
      end
      count = count + 1
    end
    index = last + 1
    if index <= #state.keys then
      After(0, Step)
      return
    end

    local loc = state.location
    local snapshot = {
      -- item-key scheme: 2 = suffix taken from the item name; 3 = also waits for the
      -- base name to load, so no suffix auctions fall back to the plain itemID key
      kv       = 3,
      t        = state.serverTime,
      tz       = LocalUTCOffset(state.serverTime),
      realm    = RealmName(),
      realmID  = GetRealmID and GetRealmID() or nil,
      faction  = UnitFactionGroup("player"),
      house    = loc.house,
      zone     = loc.zone,
      subzone  = loc.subzone,
      map      = loc.map,
      npc      = loc.npc,
      auctions = state.auctions,
      noBuyout = state.noBuyout,
      pendingNoInfo = state.noInfo,
      closedAfter = state.closedAt and Round(state.closedAt - state.startedAt) or nil,
      seconds  = Round(GetTime() - state.startedAt),
      items    = Pack(out),
      listings = Pack(listings),
    }
    Finish(snapshot, format("Saved snapshot #%d: %d auctions, %d items. Stored on logout or /reload.",
      #db.snapshots + 1, state.auctions, count))
    if loc.house == "Alliance" then
      db.live = { t = state.serverTime, house = loc.house, going = going, thin = thin, book = book, finds = finds }
    end
    pcall(Fate.Finds, finds)
    local shown, problem = pcall(ShowFinds)   -- the scan is saved already; never undo that
    if not shown then Print("Could not show the opportunities: " .. tostring(problem)) end
  end
  Step()
end

-- Re-check auctions whose item data wasn't cached yet, a batch per frame.
-- After Scanning.ITEM_WAIT seconds, record whatever is left that has a price using just the
-- item ID (prices are still right; only the name and random suffix may be missing).
-- An auction that still has neither its data nor a buyout by then is unreadable, not
-- bid-only: it is counted in noInfo and kept out of the auction and price counts.
local function RetryPending(state, attempt)
  if scan ~= state then return end
  local final = GetTime() - state.loadingSince >= Scanning.ITEM_WAIT
  local rerequest = attempt % Scanning.REREQUEST_EVERY == 0
  local pending, stillPending, requested = state.pending, {}, {}
  local i = 1

  local function Step()
    if scan ~= state then return end
    local last = min(i + Scanning.BATCH_SIZE - 1, #pending)
    for j = i, last do
      local index = pending[j]
      local info = { C_AuctionHouse.GetReplicateItemInfo(index) }
      local itemID = info[17]
      if not itemID then
        state.missing = state.missing + 1
      elseif info[18] and BaseName(itemID) then
        Record(info, C_AuctionHouse.GetReplicateItemLink(index), index)
      elseif final then
        if info[18] or (info[10] or 0) > 0 then
          Record(info, C_AuctionHouse.GetReplicateItemLink(index), index)
        else
          state.noInfo = state.noInfo + 1
        end
      else
        stillPending[#stillPending + 1] = index
        if rerequest and not requested[itemID] then
          requested[itemID] = true
          C_Item.RequestLoadItemDataByID(itemID)
        end
      end
    end
    i = last + 1
    if i <= #pending then
      After(0, Step)
      return
    end

    state.pending = stillPending
    UpdateButton()
    if #stillPending == 0 then
      Finalize(state)
    else
      After(Scanning.RETRY_INTERVAL, function() RetryPending(state, attempt + 1) end)
    end
  end
  Step()
end

local function ProcessBatch(state)
  if scan ~= state then return end
  local last = min(state.nextIndex + Scanning.BATCH_SIZE, state.total) - 1
  for index = state.nextIndex, last do
    local info = { C_AuctionHouse.GetReplicateItemInfo(index) }
    local itemID = info[17]
    if not itemID then
      state.missing = state.missing + 1
    elseif not C_Item.DoesItemExistByID(itemID) then
      -- Known Blizzard glitch: occasionally returns entries for items that don't exist.
    elseif info[18] and BaseName(itemID) then
      -- hasAllInfo, and the base item's name is cached too (needed to split off
      -- the random suffix; the first lookup of an item often isn't)
      Record(info, C_AuctionHouse.GetReplicateItemLink(index), index)
    else
      state.pending[#state.pending + 1] = index
      if not state.requested[itemID] then
        state.requested[itemID] = true
        C_Item.RequestLoadItemDataByID(itemID)
      end
    end
  end
  state.nextIndex = last + 1
  UpdateButton()

  if state.nextIndex < state.total then
    After(0, function() ProcessBatch(state) end)
  elseif #state.pending > 0 then
    state.phase = "loading"
    state.loadingSince = GetTime()
    UpdateButton()
    if not state.quiet then
      Print(format("Waiting for the server to send item info for %d auctions (items not seen before)...",
        #state.pending))
    end
    After(Scanning.RETRY_INTERVAL, function() RetryPending(state, 1) end)
  else
    Finalize(state)
  end
end

local function OnReplicateData()
  if scan then return end
  if lastProcessedAt and GetTime() - lastProcessedAt < Scanning.DUPLICATE_WINDOW then return end

  local total = C_AuctionHouse.GetNumReplicateItems() or 0
  local ours, quiet = requestedAt ~= nil, requestQuiet
  requestedAt, requestQuiet = nil, nil
  if not ours then
    -- Another addon started this scan, which used up the account's cooldown too.
    db.lastReplicate = max(db.lastReplicate or 0, time())
  end
  if total == 0 then
    Print("The full scan returned no auctions; nothing recorded.")
    ScheduleRepeat()
    return
  end

  lastProcessedAt = GetTime()
  scan = {
    total      = total,
    nextIndex  = 0, -- replicate indices are 0-based
    buckets    = {},
    keys       = {},
    bands      = {},  -- key -> time-left bands of its auctions, or false once it can't be a listings record
    timeLeft   = C_AuctionHouse.GetReplicateItemTimeLeft,
    pending    = {},
    requested  = {},
    auctions   = 0,
    noBuyout   = 0,
    missing    = 0,   -- entries without even an item ID
    noInfo     = 0,   -- entries whose data never arrived (no stack size, or no buyout after Scanning.ITEM_WAIT)
    closedAt   = nil, -- GetTime() when the auction house window was closed mid-scan
    startedAt  = GetTime(),
    serverTime = GetServerTime(),
    location   = ahLocation or AuctionHouseLocation(),
    phase      = "reading",
    quiet      = quiet, -- a repeat scan: only the result is printed
  }
  local state = scan
  UpdateButton()
  if not quiet then Print(format("Recording %d auctions...", total)) end
  After(Scanning.SCAN_TIMEOUT, function()
    if scan == state then
      AbortScan(format("Snapshot timed out after %d seconds while %s; abandoned.",
        Scanning.SCAN_TIMEOUT, ScanProgressText(state)))
    end
  end)
  ProcessBatch(state)
end

-- manual: started by the player (explains why nothing happens). quiet: a repeat scan,
-- which prints only its result.
local function RequestScan(manual, quiet)
  if not ahOpen then
    if manual then Print("Open the auction house first.") end
    return
  end
  if scan then
    if manual then Print("Already recording a snapshot.") end
    return
  end
  if requestedAt then
    if manual then Print("Waiting for the server to send scan data...") end
    return
  end

  local wait = SecondsUntilReady()
  if wait > 0 then
    local sinceLast = time() - LastReplicateTime()
    if sinceLast < 60 then
      Print("Another addon just started a full scan; its results will be recorded.")
    else
      Print(format("Next full scan allowed in %s (server limit: one per 15 minutes).", FormatDuration(wait)))
    end
    return
  end

  db.lastReplicate = time()
  requestedAt = GetTime()
  requestQuiet = quiet or nil
  local thisRequest = requestedAt
  UpdateButton()
  if not quiet then Print("Requesting a full auction house scan...") end
  C_AuctionHouse.ReplicateItems()

  C_Timer.After(Scanning.REQUEST_TIMEOUT, function()
    if requestedAt == thisRequest and not scan then
      requestedAt, requestQuiet = nil, nil
      UpdateButton()
      Print("No scan data arrived. The server may be throttling scans; try again in 15 minutes.")
      ScheduleRepeat()
    end
  end)
end

-- Repeat scans: while the auction house stays open, scan again when the cooldown runs out.
-- One timer at most: it is set when the AH opens and whenever a scan or request ends, and
-- only if none is pending. When it fires it checks everything again, so closing the AH or
-- turning the setting off simply lets it lapse.
local function RepeatScanAllowed()
  return ahOpen and db.settings.autoScan and db.settings.repeatScan
end

local RepeatTick

function ScheduleRepeat()
  if repeatAt or scan or requestedAt or not RepeatScanAllowed() then return end
  local delay = SecondsUntilReady() + REPEAT_MARGIN
  repeatAt = GetTime() + delay
  After(delay, RepeatTick)
end

function RepeatTick()
  repeatAt = nil
  -- A scan or request in progress schedules the next timer when it ends; a closed AH or a
  -- setting turned off ends the repeats until the AH is opened again.
  if scan or requestedAt or not RepeatScanAllowed() then return end
  if SecondsUntilReady() > 0 then
    ScheduleRepeat() -- another addon scanned meanwhile: wait for its cooldown
    return
  end
  RequestScan(false, true)
end

---------------------------------------------------------------------------
-- Own trades
---------------------------------------------------------------------------
-- Only watches: post-hooks on the functions that buy, post and take mail (whichever addon calls
-- them), and the events that confirm them. It never buys, posts or takes anything itself.

local commodityQuote        -- the total the server last quoted for the purchase in progress
local pendingCommodity      -- { item, quantity, total } confirmed, waiting for the result
local pendingBids = {}      -- auctionID -> { item, quantity, total } of buyouts waiting for the result
local pendingPost           -- { item, quantity, price, duration } waiting for the auction to appear
local inbox = {}            -- mail index -> sale { item, quantity, gross, cut, sig } still holding its money
local taken = {}            -- by a sale's sig: { n = recorded but still in the mail, equal = such mails then, [index] = true }

local function AddTrade(kind, item, quantity, amount, extra)
  db.tradeSeq = db.tradeSeq + 1
  db.trades[#db.trades + 1] = format("%d|%d|%s|%s|%d|%s|%s", db.tradeSeq, GetServerTime(), kind, item,
    quantity, amount and format("%.0f", amount) or "", extra and format("%.0f", extra) or "")
  while #db.trades > MAX_TRADES do table.remove(db.trades, 1) end
  local find = kind == "B" and type(db.live) == "table" and type(db.live.finds) == "table" and db.live.finds[tonumber(item) or 0]
  if find and find.kind == "layer" then           -- a dumped stack: to be sold today at the price it had before
    db.quick = db.quick or {}
    db.quick[tonumber(item)] = { t = GetServerTime(), sell = find.sell }
  end
end

function Fate.Log(kind, id, ...)
  local parts = { ... }
  for i = 1, select("#", ...) do
    local x = parts[i]
    parts[i] = type(x) == "number" and format("%.0f", x) or type(x) == "string" and x:gsub("|", "") or ""
  end
  db.fateSeq = db.fateSeq + 1
  db.fates[#db.fates + 1] = format("%d|%d|%s|%s|%s", db.fateSeq, GetServerTime(), kind,
    type(id) == "number" and format("%.0f", id) or id or "", table.concat(parts, "|"))
  while #db.fates > Fate.MAX do                                  -- finds go first: the rest settles your posts
    local oldest = 1
    for i, fate in ipairs(db.fates) do
      if fate:match("^%d+|%d+|F|") then oldest = i break end
    end
    table.remove(db.fates, oldest)
  end
end

function Fate.Finds(finds)
  if not db.settings.trackTrades then return end
  for itemID, find in pairs(finds) do Fate.Log("F", find.kind, itemID, find.units, find.limit, find.sell) end
end

-- What was shown and on sale at the moment of a post. Read before the auction appears among the offers.
function Fate.Moment(itemID, price)
  local cheapest, ahead
  if C_AuctionHouse.GetNumCommoditySearchResults then
    for i = 1, C_AuctionHouse.GetNumCommoditySearchResults(itemID) or 0 do
      local offer = C_AuctionHouse.GetCommoditySearchResultInfo(itemID, i)
      if offer and offer.unitPrice then
        cheapest, ahead = min(cheapest or offer.unitPrice, offer.unitPrice), ahead or 0
        if offer.unitPrice <= price then ahead = ahead + (offer.quantity or 0) end
      end
    end
  end
  local live = type(db.live) == "table" and db.live or {}
  local book = GetServerTime() - (tonumber(live.t) or 0) <= Chance.SCAN_AGE and type(live.book) == "table" and live.book[itemID] or {}
  return { (Chance.Sell(itemID, price)), cheapest, ahead, book[1], book[2] }
end

-- Your list as the game has just sent it, whole: what is new in it, what changed, and what is gone.
function Fate.List(auctions)
  local who = UnitGUID and UnitGUID("player") or "?"
  local before, now = type(db.mine[who]) == "table" and db.mine[who] or {}, {}
  for _, a in ipairs(auctions) do
    now[a.id] = format("%d/%d", a.units, a.status)
    if before[a.id] ~= now[a.id] then Fate.Log("A", a.id, a.key, a.units, a.price, a.status, a.ends) end
  end
  for id in pairs(before) do
    if not now[id] then Fate.Log("G", id) end
  end
  db.mine[who] = now
end

-- The mails of auctions that sold, ran out or were cancelled, each once. A mail has no number: it is known by its subject,
-- its money and the moment it runs out, which is worked out anew at each look and may come out a little later.
function Fate.Mail()
  local now, known, left = GetServerTime(), {}, {}
  for _, mail in ipairs(db.mails) do
    if mail[2] > now then known[#known + 1] = mail end
  end
  for i = 1, #known do left[i] = known[i] end
  local kinds = { S = AUCTION_SOLD_MAIL_SUBJECT, E = AUCTION_EXPIRED_MAIL_SUBJECT, R = AUCTION_REMOVED_MAIL_SUBJECT }
  for index = 1, GetInboxNumItems and GetInboxNumItems() or 0 do
    local _, _, _, subject, money, _, days = GetInboxHeaderInfo(index)
    for kind, text in pairs(type(subject) == "string" and type(days) == "number" and kinds or {}) do
      local prefix = type(text) == "string" and text:match("^(.-)%%s$")
      if prefix and prefix ~= "" and subject:sub(1, #prefix) == prefix and (kind ~= "S" or (money or 0) > 0) then
        local sig, ends, old = subject .. "/" .. format("%.0f", kind == "S" and money or 0), now + floor(days * 86400), nil
        for i, mail in ipairs(left) do
          if mail[1] == sig and math.abs(mail[2] - ends) <= Fate.SAME_MAIL then old = i break end
        end
        if old then
          local mail = table.remove(left, old)
          mail[2] = min(mail[2], ends)
        else
          known[#known + 1] = { sig, ends }
          local name = subject:sub(#prefix + 1)
          local plain, stack = name:match("^(.-)%s*%((%d+)%)$")
          local units = tonumber(stack) or kind == "S" and inbox[index] and inbox[index].quantity
          if not units and GetInboxItem then units = select(4, GetInboxItem(index, 1)) end
          Fate.Log("M", kind, "n:" .. (plain or name), tonumber(units) or 1, money, ends - now)
        end
        break
      end
    end
  end
  db.mails = known
end

-- A problem here must never reach the game's own buying, posting or mail code, or stop a scan.
local tradeErrorShown
local function Guard(fn)
  return function(...)
    if not db or not db.settings.trackTrades then return end
    local ok, err = pcall(fn, ...)
    if not ok and not tradeErrorShown then
      tradeErrorShown = true
      Print("Could not record a trade (shown once per session): " .. tostring(err))
    end
  end
end

local function LinkKey(itemID, link)
  return ItemKey(itemID, link and link:match("|h%[(.-)%]|h"))
end

local function OnPost(location, duration, quantity, price)
  local itemID = location and C_Item.GetItemID(location)
  if not itemID or not price or price <= 0 then return end
  local link = C_Item.GetItemLink and C_Item.GetItemLink(location)
  local told, moment = pcall(Fate.Moment, itemID, price)
  pendingPost = { item = LinkKey(itemID, link), quantity = quantity or 1, price = price, duration = duration, moment = told and moment or {} }
end

local function EqualSales(sig, upTo)                            -- how many, and with an index which of them that one is
  local n = 0
  for index, sale in pairs(inbox) do
    if sale.sig == sig and index <= (upTo or index) then n = n + 1 end
  end
  return n
end

-- The sales whose money is still in the mail. Rebuilt on every inbox update, so a hook that runs
-- after the take still sees the mail as it was.
local function ReadInbox()
  inbox = {}
  if not (GetInboxNumItems and GetInboxInvoiceInfo and GetInboxHeaderInfo) then return end
  -- the subject of a sale mail in the client's language, e.g. "Auction successful: %s"
  local prefix = type(AUCTION_SOLD_MAIL_SUBJECT) == "string" and AUCTION_SOLD_MAIL_SUBJECT:match("^(.-)%%s$")
  for index = 1, GetInboxNumItems() or 0 do
    local _, _, _, subject, money = GetInboxHeaderInfo(index)
    if subject and money and money > 0 then
      local kind, name, _, gross, _, _, cut, _, _, _, count = GetInboxInvoiceInfo(index)
      if not kind and prefix and prefix ~= "" and subject:sub(1, #prefix) == prefix then
        -- the invoice of an unopened mail may not be loaded; opening it for you would mark it read
        kind, name, gross, cut = "seller", subject:sub(#prefix + 1), money, nil
      end
      if kind == "seller" and name and name ~= "" and gross and gross > 0 then
        local plain, stack = name:match("^(.-)%s*%((%d+)%)$")
        count = (type(count) == "number" and count > 0) and count or tonumber(stack) or 1
        inbox[index] = { item = "n:" .. (plain or name):gsub("|", ""), quantity = count, gross = gross, cut = cut,
                         sig = format("%s/%.0f", subject, money) }
      end
    end
  end
  for sig, take in pairs(taken) do                              -- those that are gone need no watching any more
    local equal = EqualSales(sig)
    local gone = take.equal - equal
    if gone > 0 then
      local left, kept = take.n > gone and { n = take.n - gone, equal = equal } or nil, 0
      for place = 1, left and take.equal or 0 do               -- of mails taken one after another, whichever went: the rest moved up
        if take[place] and kept < left.n then left[place], kept = true, kept + 1 end
      end
      taken[sig] = left
    end
  end
end

-- Taking a mail's money: record the sale once. While the server is busy a take is asked for again, and the mail may have
-- moved up by then, because one above it went: of equal mails, no more takes count than there are mails.
local function OnTakeMoney(index)
  local sale = inbox[index]
  if not sale then return end
  local equal = EqualSales(sale.sig)
  local take, place = taken[sale.sig] or { n = 0 }, EqualSales(sale.sig, index)
  if take[place] or take.n >= equal then return end
  take.n, take.equal, take[place] = take.n + 1, equal, true
  taken[sale.sig] = take
  AddTrade("S", sale.item, sale.quantity, sale.gross, sale.cut)
end

local function HookTrades()
  if not hooksecurefunc then return end
  local function Hook(name, fn)
    if C_AuctionHouse[name] then hooksecurefunc(C_AuctionHouse, name, Guard(fn)) end
  end
  Hook("StartCommoditiesPurchase", function() commodityQuote = nil end)
  Hook("ConfirmCommoditiesPurchase", function(itemID, quantity)
    pendingCommodity = { item = tostring(itemID), quantity = quantity, total = commodityQuote }
  end)
  Hook("PlaceBid", function(auctionID, amount)
    local info = C_AuctionHouse.GetAuctionInfoByID and C_AuctionHouse.GetAuctionInfoByID(auctionID)
    local itemID = info and info.itemKey and info.itemKey.itemID
    if itemID then
      pendingBids[auctionID] = { item = LinkKey(itemID, info.itemLink), quantity = info.quantity or 1, total = amount }
    end
  end)
  Hook("CancelAuction", function(auctionID) Fate.Log("C", auctionID) end)
  Hook("PostCommodity", OnPost)
  Hook("ConfirmPostCommodity", OnPost)
  local function OnPostItem(location, duration, quantity, _, buyout) OnPost(location, duration, quantity, buyout) end
  Hook("PostItem", OnPostItem)
  Hook("ConfirmPostItem", OnPostItem)
  for _, name in ipairs({ "TakeInboxMoney", "AutoLootMailItem" }) do
    if _G[name] then hooksecurefunc(name, Guard(OnTakeMoney)) end
  end
end

local TradeEvents = {
  COMMODITY_PRICE_UPDATED = function(_, total) commodityQuote = total end,
  COMMODITY_PURCHASE_SUCCEEDED = function()
    local p = pendingCommodity
    pendingCommodity, commodityQuote = nil, nil
    if p and p.quantity then AddTrade("B", p.item, p.quantity, p.total) end
  end,
  COMMODITY_PURCHASE_FAILED = function() pendingCommodity, commodityQuote = nil, nil end,
  AUCTION_HOUSE_PURCHASE_COMPLETED = function(auctionID)
    local p = pendingBids[auctionID]
    pendingBids[auctionID] = nil
    if p then AddTrade("B", p.item, p.quantity, p.total) end
  end,
  AUCTION_HOUSE_AUCTION_CREATED = function(auctionID)
    local p = pendingPost
    pendingPost = nil
    if not p then return end
    AddTrade("P", p.item, p.quantity, p.price, p.duration)
    Fate.Log("P", tonumber(auctionID), p.item, p.quantity, p.price, p.duration, unpack(p.moment, 1, 5))
  end,
  MAIL_INBOX_UPDATE = function()
    ReadInbox()
    Fate.Mail()
  end,
}
for event, fn in pairs(TradeEvents) do TradeEvents[event] = Guard(fn) end

---------------------------------------------------------------------------
-- UI
---------------------------------------------------------------------------

local function ShowTooltip(owner)
  GameTooltip:SetOwner(owner, "ANCHOR_RIGHT")
  GameTooltip:AddLine("AHSnapshot")
  GameTooltip:AddLine(format("%d snapshots stored", #db.snapshots), 1, 1, 1)
  local latest = db.snapshots[#db.snapshots]
  if latest then
    GameTooltip:AddLine(format("Last snapshot: %s ago", FormatDuration(GetServerTime() - latest.t)), 1, 1, 1)
  end
  local wait = SecondsUntilReady()
  if wait > 0 then
    GameTooltip:AddLine(format("Next scan allowed in %s", FormatDuration(wait)), 1, 0.8, 0.2)
  else
    GameTooltip:AddLine("Click to scan now", 0.2, 1, 0.2)
  end
  GameTooltip:Show()
end

local function EnsureButton()
  if button or not AuctionHouseFrame then return end
  button = CreateFrame("Button", "AHSnapshotButton", AuctionHouseFrame, "UIPanelButtonTemplate")
  button:SetSize(110, 22)
  button:SetPoint("TOPRIGHT", AuctionHouseFrame, "BOTTOMRIGHT", 0, -2)
  button:SetScript("OnClick", function() RequestScan(true) end)
  button:SetScript("OnEnter", ShowTooltip)
  button:SetScript("OnLeave", function() GameTooltip:Hide() end)
  UpdateButton()
end

-- Search the auction house as if you had typed the name yourself; the layout can differ between clients.
local function SearchFor(name)
  pcall(function()
    AuctionHouseFrame:SetDisplayMode(AuctionHouseFrameDisplayMode.Buy)
    AuctionHouseFrame.SearchBar:SetSearchText(name)
    AuctionHouseFrame.SearchBar:StartSearch()
  end)
end

local function ItemName(key)        -- of an item ID or an itemKey
  local entry = db.items[tostring(key)]
  return entry and entry.n or tonumber(key) and BaseName(tonumber(key)) or ("item " .. key)
end

-- Tell in chat what the scan found, and show it in the overview.
function ShowFinds()
  for i, row in ipairs(Overview.Opportunities()) do
    if i > 3 then break end
    Print(format("|cff66dd66BUY|r %d %s at up to %s each, about %s in all, to %s: up to +%s after fees.",
      row.units, ItemName(row.id), Coin(row.find.limit), Coin(row.cost), Overview.SellText(row.find), Coin(row.gain)))
  end
  Overview.Refresh()
end

-- What tooltips and the overview draw with.
local Look = { STEP = { low = 1 / 3, medium = 2 / 3, high = 1 },       -- of a meter, for a rating told as a word
  low = { 1, 0.5, 0.25 }, medium = { 1, 0.82, 0 }, high = { 0.4, 0.87, 0.4 }, charts = {} }

-- A small meter as text, for tooltips: `share` of it filled in the color of the rating.
function Look.Meter(word, share)
  local c, wide = Look[word], 44
  local full = max(2, min(wide, Round(wide * share)))
  local function Part(w, r, g, b)
    return w > 0 and format("|TInterface\\Buttons\\WHITE8X8:8:%d:0:0:8:8:0:8:0:8:%d:%d:%d|t", w, r, g, b) or ""
  end
  return Part(full, floor(c[1] * 255), floor(c[2] * 255), floor(c[3] * 255)) .. Part(wide - full, 56, 58, 66) .. "  "
end

-- The highest price of each of the last seven days, oldest first (0 = not known), on how many of them it was at least 10%
-- over `now`, and how many are known. Nil without them.
function Look.Week(guide, now)
  local week = type(guide) == "table" and guide.week
  if type(week) ~= "table" then return nil end
  local over, known = 0, 0
  for i = 1, 7 do
    if type(week[i]) ~= "number" then return nil end
    if week[i] > 0 then known = known + 1 end
    if now and week[i] >= 1.1 * now then over = over + 1 end
  end
  if known < 3 then return nil end
  return week, over, known
end

function Look.WeekText(over, known)
  return format("%d of %d days were 10%% higher", over, known)
end

-- A price per unit: from a gold on without the copper. Rounded down, as a limit or a price to ask; `up` for what you pay.
function Look.Each(copper, up)
  if copper < 10000 then return Coin(copper) end
  return Coin((up and ceil or floor)(copper / 100) * 100)
end

-- A round number of units: 1,200.
function Look.Count(n)
  local step = n < 20 and 1 or 10 ^ (floor(math.log10(n)) - 1)
  local text, commas = tostring(Round(n / step) * step), nil
  repeat text, commas = text:gsub("^(%d+)(%d%d%d)", "%1,%2") until commas == 0
  return text
end

-- Seven bars, one for each of the last days, from zero up, with their letters below and a line at the price now. The bars
-- 10% and more over it are bright. One freak day must not flatten the others: nothing is drawn over twice the price now.
function Look.NewChart(parent, wide, gap, high)
  local chart = CreateFrame("Frame", nil, parent)
  chart:SetSize(7 * wide + 6 * gap, high + 14)
  chart.bars, chart.letters = {}, {}
  for i = 1, 7 do
    local bar = chart:CreateTexture(nil, "ARTWORK")
    bar:SetPoint("BOTTOMLEFT", chart, "BOTTOMLEFT", (i - 1) * (wide + gap), 14)
    local letter = chart:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    letter:SetPoint("BOTTOM", chart, "BOTTOMLEFT", (i - 1) * (wide + gap) + wide / 2, 0)
    letter:SetTextColor(0.65, 0.65, 0.65)
    chart.bars[i], chart.letters[i] = bar, letter
  end
  chart.line = chart:CreateTexture(nil, "OVERLAY")
  chart.line:SetColorTexture(1, 0.82, 0)
  chart.line:SetSize(7 * wide + 6 * gap + 6, 1)
  function chart:Draw(week, now)
    local top, days = now or 0, type(AHSnapshotPlanData.days) == "string" and AHSnapshotPlanData.days or ""
    for i = 1, 7 do top = max(top, week[i]) end
    if now then top = min(top, 2 * now) end
    for i, bar in ipairs(self.bars) do
      local over = now and week[i] >= 1.1 * now
      if over then bar:SetColorTexture(0.86, 0.87, 0.90) else bar:SetColorTexture(0.40, 0.42, 0.46) end
      bar:SetSize(wide, max(1, Round(high * min(week[i], top) / top)))
      if week[i] > 0 then bar:Show() else bar:Hide() end
      self.letters[i]:SetText(days:sub(i, i))
    end
    self.line:ClearAllPoints()
    self.line:SetPoint("BOTTOMLEFT", self, "BOTTOMLEFT", -3, 14 + Round(high * (now or 0) / top))
    if now then self.line:Show() else self.line:Hide() end
    self:Show()
  end
  return chart
end

-- The bars in an item tooltip: room for them is five empty lines, over the middle of which they are laid.
function Look.TooltipChart(tooltip, week, now)
  local name = tooltip.GetName and tooltip:GetName()
  if not (name and tooltip.NumLines) then return end
  local chart = Look.charts[tooltip]
  if not chart then
    chart = Look.NewChart(tooltip, 18, 5, 26)
    Look.charts[tooltip] = chart
    local function Hide() chart:Hide() end
    tooltip:HookScript("OnTooltipCleared", Hide)
    tooltip:HookScript("OnHide", Hide)
  end
  chart:Hide()
  tooltip:AddLine(" ")
  local first = _G[name .. "TextLeft" .. tooltip:NumLines()]
  if not first then return end
  for _ = 1, 4 do tooltip:AddLine(" ") end
  chart:ClearAllPoints()
  chart:SetPoint("TOPLEFT", first, "TOPLEFT", 4, -14)
  chart:Draw(week, now)
end

-- Item tooltips: one row for each question, with a meter before a rating: green for high, yellow for medium, orange for low.
-- Grey is background.
local function AddLines(tooltip, itemID)
  if not (db and itemID and tooltip.AddDoubleLine) then return end
  local now, guide, age = GetServerTime(), GuideFor(itemID)
  local held, own = pcall(Overview.Held, itemID)
  local buy = PlanPart("buys")[itemID]
  own = held and type(own) == "table" and tonumber(own.target) and own
  buy = db.settings.buyList and type(buy) == "table" and now < (tonumber(buy.to) or 0) and buy
  guide = db.settings.prices and guide and guide[2] > 0 and guide
  local live = type(db.live) == "table" and type(db.live.going) == "table" and now - (tonumber(db.live.t) or 0) < 24 * 3600 and db.live
  local seen = live and OwnPrices() and live.going[itemID]
  local GREY = { 0.65, 0.65, 0.65 }
  local gap = true                                               -- an empty line before the next row, if one comes
  local function Space()
    if gap then tooltip:AddLine(" ") end
    gap = false
  end
  local function Row(left, right, color)
    local c = color or { 1, 1, 1 }
    Space()
    tooltip:AddDoubleLine(left, right, 0.8, 0.8, 0.8, c[1], c[2], c[3])
  end
  local function Rate(left, right, word, share, color)
    Row(Look.Meter(word, share) .. left, right, color or Look[word])
  end

  local function Now()
    local moved = seen and (seen > guide[2] * 1.5 or guide[1] > 0 and seen < guide[1] * 0.67)
    Space()
    tooltip:AddDoubleLine(live and "AH at " .. When(live.t) or "AH", seen and Coin(seen) .. (moved and ", far from usual" or "") or live and "none on sale" or "no scan today",
      1, 0.82, 0, 1, moved and 0.5 or 1, moved and 0.25 or 1)
  end

  local function Buy()
    if buy then                                                  -- one of today's buys: its own limit, by another test
      local book = seen and type(live.book) == "table" and live.book[itemID]
      if type(book) == "table" and book[1] < (buy.kind == "evening" and EVENING_FLOOR or CRASH) * buy.limit then
        return Row("Buy", "no, the price has just broken", GREY)
      end
      local dear = now < buy.from or seen and seen > buy.limit
      Row("Buy" .. (now < buy.from and " from " .. When(buy.from) or ""), (dear and "wait for " or "up to ") .. Look.Each(buy.limit), dear and GREY or Look.high)
      Row("  to sell from " .. When(buy.list), Look.Each(buy.sell), dear and GREY or Look.high)
    elseif guide then
      local percent, word, cost = Chance.Buy(itemID)
      local limit = Chance.HighUnder(itemID)
      if word == "high" and cost < Chance.STAKE then
        Rate("Buy", format("high, but only a %d g trade", floor(cost / 10000)), word, 1, GREY)
      elseif percent then
        Rate("Buy", (word == "medium" and "coin flip" or word == "low" and limit and "not now" or word) .. (word == "high" and own and own.n and own.n > 0 and ", but you hold some" or Chance.Glut(itemID) and ", twice the usual on sale" or limit and (word == "high" and ", up to " or ", good under ") .. Look.Each(limit) or ""), word, Look.STEP[word])
      elseif word and word ~= "trade under 5 g" then
        Row("Buy", word, GREY)
      elseif limit and not (word and seen and seen <= limit) then      -- too small a trade is no buy at any price
        Row("Buy", "good under " .. Look.Each(limit), GREY)
      end
    end
  end

  local function Paid()
    if own and tonumber(own.cost) then Row("Yours cost", Look.Each(own.cost, true)) end
  end

  local function Sell()
    local paid = own and tonumber(own.cost)
    local mine = seen and Overview.Asks and Overview.Asks(itemID, seen)            -- don't undercut yourself
    local ask, later = seen and (mine and seen or max(1, ceil(seen) - 1)), own and tonumber(own.from) and now < own.from
    local percent, word = nil, nil
    if guide then percent, word = Chance.Sell(itemID, ask) end
    if percent then
      local loss = paid and ask * SALE_CUT < paid + (tonumber(own.lost) or 0)
      Rate("Sell now", format("%d%% at %s", percent, Look.Each(ask)) .. (loss and ", a loss" or ""), word, percent / 100, (loss or later) and GREY)
    end
    local aim = own and own.target
    if own and percent and not later and aim > ask * 1.02 then
      percent, word = Chance.Sell(itemID, aim)
      Rate("Or wait for", format("%d%% at %s", percent, Look.Each(aim)), word, percent / 100)
    elseif own and (later or not percent) then
      Row(later and "Sell from " .. When(own.from) or "Sell from", Look.Each(aim), Look.high)
    end
    if guide and not percent and ((tonumber(guide[11]) or 0) > 0 or guide[18]) and (seen or not live) then
      Row("Ratings", age > Chance.FILE_AGE and format("off, the prices are %d h old", floor(age / 3600)) or
        (not live or now - live.t > Chance.SCAN_AGE) and "need a new scan" or "too few sales to tell", GREY)
    end
  end

  local function Usual()
    local low = guide[1] > 0 and guide[1] < guide[2] and guide[1]
    Row("Usual" .. (age > 12 * 3600 and format(" (%d h old)", floor(age / 3600)) or ""),
      (low and Look.Each(low) .. " to " or "about ") .. Look.Each(guide[2]) .. (guide[4] == 1 and ", uncertain" or ""))
  end

  local function Days()
    local week, over, known = Look.Week(guide, seen)
    if week then
      Row("Last 7 days", seen and Look.WeekText(over, known) or "", GREY)
      Look.TooltipChart(tooltip, week, seen or nil)
    end
  end

  local function Moves()
    local day = (tonumber(guide[5]) or 0) * 24
    if day >= 1 then Row("Moves a day", "about " .. Look.Count(day), GREY) end
  end

  if guide then pcall(Now) end                                   -- each on its own: one damaged number must not hide the rest
  pcall(Paid)
  gap = true
  pcall(Buy)
  pcall(Sell)
  gap = true
  if guide then
    pcall(Usual)
    pcall(Moves)
    pcall(Days)
  end
end

local function HookTooltips()
  if TooltipDataProcessor and TooltipDataProcessor.AddTooltipPostCall and Enum and Enum.TooltipDataType then
    TooltipDataProcessor.AddTooltipPostCall(Enum.TooltipDataType.Item, function(tooltip, data)
      pcall(AddLines, tooltip, data and data.id)
    end)
  end
end

---------------------------------------------------------------------------
-- Overview: what to list, buy and wait for, beside the auction house
---------------------------------------------------------------------------
-- Shows information only. Everything in it can be missing (an old client, no plan file, no scan yet), so
-- a problem here is reported once and never reaches the scan or the game's own window.
do
  local WIDTH = 340
  local LIVE = 30 * 60            -- a scan this young gives list prices; an older one only reminds
  local DEPOSIT_SHARE = 0.25      -- of the profit, at most, for the deposit
  local SMALL = 50000             -- 5 g: stock or a listing worth less gets no row of its own
  local LISTING = 20000           -- 2 g: a listing that brings less is not worth posting
  local TOP = 1.3                 -- times the usual selling price: above it, listings were rarely sold in the test
  local SLOT_CRASH = 0.6          -- the market under this share of the evening price: don't list, no jump reaches it
  local SHARE = { 0.25, 0.5 }     -- of an hour's flow: what one seller surely gets rid of in 2 and in 8 hours
  local MORE = 0.10               -- list more than that while all deposits stay under this share of the profit on it
  local DEAD, DEAD_LEFT = 1.2, 7.5 * 3600        -- a listing so far over the market, with so long to go, hardly sells
  local ALMOST = 0.95             -- of today's price: so little cheaper, and a purchase would be rated high
  local NEAR = 0.97               -- of the price to wait for: close enough
  local NIGHT = 22                -- from this hour on, a listing should last the night
  local panel, waiting, complained

  -- A sum at a glance: gold and silver under 10 g, gold alone above, and copper only under a silver.
  local function Rough(copper)
    local size = math.abs(copper)
    local step = size >= 100000 and 10000 or size >= 100 and 100 or 1
    return Coin(floor(copper / step + 0.5) * step)
  end

  local Each = Look.Each

  -- Units in the bags that can be sold, by item ID. Plain items only: random-suffix gear has no usual price.
  local function Bags()
    local count = {}
    if not (C_Container and C_Container.GetContainerNumSlots and C_Container.GetContainerItemInfo) then return count end
    for bag = 0, 5 do
      for slot = 1, C_Container.GetContainerNumSlots(bag) or 0 do
        local info = C_Container.GetContainerItemInfo(bag, slot)
        if type(info) == "table" and info.itemID and not info.isBound then
          count[info.itemID] = (count[info.itemID] or 0) + (info.stackCount or 1)
        end
      end
    end
    return count
  end

  -- Units in the bank, as far as the game knows without a visit: 0 does not mean there are none.
  local function InBank(itemID)
    local ok, all, bags = pcall(function() return C_Item.GetItemCount(itemID, true), C_Item.GetItemCount(itemID) end)
    return ok and max(0, (tonumber(all) or 0) - (tonumber(bags) or 0)) or 0
  end

  -- Your auctions as the game lists them: { t, up = { { id, units, price, ends } }, sold, sales }. Asked for when no scan
  -- needs the line, never while the Auctions tab is open: the answer clears what is selected there.
  local mine

  function Overview.AskOwn()
    local tab = AuctionHouseFrame and AuctionHouseFrame.AuctionsFrame
    if not (ahOpen and db.settings.overview and C_AuctionHouse.QueryOwnedAuctions) or scan or requestedAt or tab and tab:IsShown() then return end
    if C_AuctionHouse.IsThrottledMessageSystemReady and not C_AuctionHouse.IsThrottledMessageSystemReady() then return end
    pcall(C_AuctionHouse.QueryOwnedAuctions, { { sortOrder = 1, reverseSort = false }, { sortOrder = 0, reverseSort = false } })
  end

  -- Which of the two a buyout is, for one unit or for the whole stack, is not documented: the one nearer to a price that
  -- was posted, or else to the market.
  local function UnitPrice(key, buyout, units)
    if units <= 1 then return buyout end
    local near
    for i = #db.trades, 1, -1 do
      local kind, item, _, amount = db.trades[i]:match("^%d+|%d+|(%a)|([^|]*)|(%d+)|(%d*)")
      amount = kind == "P" and item == key and tonumber(amount)
      if amount == buyout then return buyout end
      if amount and math.abs(amount - buyout / units) < 1 then return amount end
      near = near or amount
    end
    near = near or type(db.live) == "table" and type(db.live.going) == "table" and db.live.going[tonumber(key)]
    if not near or near <= 0 then return nil end                 -- better no sum than one that is 20 times too high
    local function Off(price) return math.abs(math.log(max(price, 1) / near)) end
    return Off(buyout / units) < Off(buyout) and buyout / units or buyout
  end

  -- With the window closed auctions end and mail is taken unseen: the list is asked for anew.
  function Overview.Forget() mine = nil end

  function Overview.ReadOwn()
    if not (C_AuctionHouse.GetNumOwnedAuctions and C_AuctionHouse.GetOwnedAuctionInfo) then return end
    if C_AuctionHouse.HasFullOwnedAuctionResults and not C_AuctionHouse.HasFullOwnedAuctionResults() then return end
    local now, seen, list = GetServerTime(), { up = {}, sold = 0, sales = 0 }, {}
    seen.t = now
    for i = 1, C_AuctionHouse.GetNumOwnedAuctions() do
      local info = C_AuctionHouse.GetOwnedAuctionInfo(i)
      local buyout, units = info and tonumber(info.buyoutAmount), info and tonumber(info.quantity) or 0
      if info and info.itemKey and units > 0 then
        local key = LinkKey(info.itemKey.itemID, info.itemLink)
        local price = buyout and UnitPrice(key, buyout, units)
        if info.auctionID then
          list[#list + 1] = { id = info.auctionID, key = key, units = units, price = price, status = tonumber(info.status) or 0,
                              ends = info.timeLeftSeconds and now + info.timeLeftSeconds }
        end
        if info.status == 1 then
          seen.sold, seen.sales = seen.sold + 1, seen.sales + (price or 0) * units * SALE_CUT
        else
          seen.up[#seen.up + 1] = { id = tonumber(key), units = units, price = price, ends = info.timeLeftSeconds and now + info.timeLeftSeconds }
        end
      end
    end
    mine = seen
    Overview.Later()
    Guard(Fate.List)(list)
  end

  -- Your auctions that still run: units and prices by item ID, the auctions, how many, the first to end. From the game's
  -- list, and the recorded posts made since; without the list from the recorded posts alone, sold or not.
  local function Posts(now)
    local units, prices, count, first, all = {}, {}, 0, nil, {}
    local function Up(itemID, n, price, ends)
      count, first = count + 1, ends and min(first or ends, ends) or first
      if itemID then
        units[itemID] = (units[itemID] or 0) + n
        prices[itemID] = prices[itemID] or {}
        prices[itemID][price or 0] = true
        all[#all + 1] = { id = itemID, units = n, price = price or 0, ends = ends }
      end
    end
    for _, auction in ipairs(mine and mine.up or {}) do
      if not auction.ends or auction.ends > now then Up(auction.id, auction.units, auction.price, auction.ends) end
    end
    local today, midnight = 0, now - (tonumber(date("%H", now)) * 3600 + tonumber(date("%M", now)) * 60)
    for i = #db.trades, 1, -1 do
      local t, kind, item, quantity, amount, extra = db.trades[i]:match("^%d+|(%d+)|(%a)|([^|]*)|(%d+)|(%d*)|(%d*)")
      t = tonumber(t)
      if t and t < now - 86400 then break end
      if t and kind == "P" then
        local ends = t + (LISTED_H[tonumber(extra)] or 24) * 3600
        if ends > now and not (mine and t <= mine.t) then Up(tonumber(item), tonumber(quantity), tonumber(amount), ends) end
      elseif t and kind == "S" and t >= midnight then
        today = today + (tonumber(amount) or 0) - (tonumber(extra) or 0)
      end
    end
    return { units = units, prices = prices, all = all, count = count, first = first, today = today }
  end

  -- Whether one of your own auctions asks this price.
  function Overview.Asks(itemID, price)
    local ok, posts = pcall(Posts, GetServerTime())
    return ok and posts.prices[itemID] and posts.prices[itemID][price] or false
  end

  -- The opportunities of the last scan, what sells today first: less what you hold already, and no more than you can pay.
  function Overview.Opportunities(bags, posts)
    local live, out = type(db.live) == "table" and db.live or {}, {}
    if not db.settings.buyList or type(live.finds) ~= "table" then return out end
    bags, posts = bags or Bags(), posts or Posts(GetServerTime())
    local bought, since, own = UnseenBuys(), {}, PlanPart("own")
    for i = #db.trades, 1, -1 do
      local t, kind, item, quantity = db.trades[i]:match("^%d+|(%d+)|(%a)|([^|]*)|(%d+)")
      if t and tonumber(t) < live.t then break end
      if kind == "B" then since[tonumber(item) or 0] = (since[tonumber(item) or 0] or 0) + tonumber(quantity) end
    end
    for itemID, find in pairs(live.finds) do
      local have = since[itemID] or 0
      local held = type(own[itemID]) == "table" and tonumber(own[itemID].n) or 0      -- wherever and whenever it was bought
      have = max(have, held + (bought[tostring(itemID)] or 0), bags[itemID] or 0) + (posts.units[itemID] or 0)
      local units = find.units - have
      if units > 0 then
        local share = units / find.units
        out[#out + 1] = { id = itemID, find = find, units = units, cost = find.cost * share, gain = find.gain * share }
      end
    end
    table.sort(out, function(a, b)
      if (a.find.kind == "event") ~= (b.find.kind == "event") then return b.find.kind == "event" end
      return a.gain > b.gain
    end)
    local purse, fits = GetMoney and GetMoney() or math.huge, {}
    local later = purse * LATER_SHARE
    for _, row in ipairs(out) do
      local most = row.find.kind == "event" and min(purse, later) or purse
      if row.cost > most then
        local units = floor(row.units * most / row.cost)
        row.gain, row.cost, row.units = row.gain * units / row.units, row.cost * units / row.units, units
      end
      if row.units > 0 and row.gain >= (row.find.kind == "layer" and LAYER_GAIN or BUY_GAIN) then
        purse = purse - row.cost
        if row.find.kind == "event" then later = later - row.cost end
        fits[#fits + 1] = row
      end
    end
    return fits
  end

  -- Items rated high to buy, the furthest under their last day's price in all first: { id, units, cost, sell, gain }. None you hold already, none that
  -- is among the opportunities or too small to bring a few gold, none whose usual selling price is no gain, none under 3 s a unit
  -- (thousands of them block the bags and the mailbox); and for
  -- at most Chance.SHARE of your gold in all. Then those that would be, a little cheaper: { id, now, under }.
  function Overview.Sure(bags, posts, finds)
    local out, near, own, bought, taken, purse = {}, {}, PlanPart("own"), UnseenBuys(), {}, GetMoney and GetMoney() or math.huge
    if not db.settings.buyList then return out, near end
    for _, row in ipairs(finds) do taken[row.id], purse = true, purse - row.cost end
    purse = purse * Chance.SHARE
    for itemID in pairs(type(db.live.book) == "table" and db.live.book or {}) do
      local percent, word, cost, _, price = Chance.Buy(itemID)
      if percent and cost >= Chance.STAKE and price >= Chance.UNIT and not taken[itemID] and not own[itemID] and not bought[tostring(itemID)]
        and not bags[itemID] and not posts.units[itemID] then
        local under, guide, book = Chance.HighUnder(itemID), GuideFor(itemID), db.live.book[itemID]
        if under and guide[2] * SALE_CUT > under then
          local good, sum = tonumber(book[6]) or 0, tonumber(book[7]) or 0      -- those at the limit or less
          local function Pays(price) return guide[2] >= ceil(price * Chance.GAIN / SALE_CUT) end
          if word == "high" and sum >= Chance.STAKE and Pays(sum / good) then
            out[#out + 1] = { id = itemID, cost = sum, units = good, limit = under, sell = guide[2],
              gain = good * (tonumber(guide[11]) or 0) - sum }
          elseif under >= price * ALMOST and under < price and Pays(under) then
            near[#near + 1] = { id = itemID, now = price, under = under, gap = under / price }
          end
        end
      end
    end
    table.sort(out, function(a, b)
      if a.gain ~= b.gain then return a.gain > b.gain end
      return a.id < b.id
    end)
    table.sort(near, function(a, b)
      if a.gap ~= b.gap then return a.gap > b.gap end
      return a.id < b.id
    end)
    local fits = {}
    for _, row in ipairs(out) do
      if row.cost <= purse then
        purse = purse - row.cost
        fits[#fits + 1] = row
      end
    end
    return fits, near
  end

  function Overview.SellText(find)
    local now = GetServerTime()
    return format("sell %s at %s, %d h", not (find.list and find.list > now) and "at once" or find.list - now > 5 * 86400 and "from " .. When(find.list)
      or When(find.list), Rough(find.sell), find.hours or 2)
  end

  -- What to do with `count` units you can list: a row for LIST or WAIT, or nil. `going` is nil when none is on sale.
  local function Advise(itemID, count, going, now, own, guide, posts)
    local usual = guide and tonumber(guide[2]) or 0
    local target = own and tonumber(own.target) or usual
    local quick = type(db.quick) == "table" and db.quick[itemID]
    local cost = own and tonumber(own.cost)
    local paid = cost and cost + (tonumber(own.lost) or 0) or 0
    if quick and own and now - quick.t < 86400 then           -- a dumped stack: sold today, near its usual price
      if quick.t >= db.live.t then going, quick = nil, "new" end                        -- the last scan still shows the stack you bought
      local before = db.quick[itemID].sell
      target = max(ceil(paid * 1.10 / SALE_CUT), min(target, floor(before * 0.9)))
      if not going then usual = before / TOP end
    end
    if own and own.to and now >= own.to and usual > 0 then     -- its evening is over: the usual price, or what it cost
      target = max(usual, ceil(paid * 1.05 / SALE_CUT))
    end
    if target <= 0 or not going and (not own or usual <= 0) then return nil end
    local slot = own and own.from and own.to and now >= own.from and now < own.to
    local row = { id = itemID, count = count, target = target, now = going, stake = count * max(paid, going or 0),
      known = cost ~= nil, quick = quick == "new", slow = own and own.slow, evening = slot }
    if own and own.from and now < own.from and now > own.from - 30 * 86400 then
      row.kind, row.from = "wait", own.from
      return row
    end
    -- a price a little short of the target is good enough, as long as it pays
    local near = going and going >= target * NEAR and going * SALE_CUT > paid
    if going and (not slot and not near or slot and going < target * SLOT_CRASH) then
      row.kind = "wait"
      return own and row or nil
    end
    local top = max(target, usual > 0 and floor(usual * TOP) or 0)            -- one absurd listing must not set the price
    local mine = going and posts.prices[itemID] and posts.prices[itemID][going]      -- don't undercut yourself
    row.price = going and max(slot and target or 0, mine and going or ceil(going) - 1) or top
    local few = not going or type(db.live.thin) == "table" and db.live.thin[itemID]
    if top > 0 and row.price > top and few then row.price, row.capped = top, usual end
    if not own and row.price * SALE_CUT <= (VendorPrice(itemID) or 0) then return nil end
    row.high = guide and guide[3] > 0 and row.price >= guide[3]
    local flow, up = guide and tonumber(guide[5]) or 0, 0
    for _, auction in ipairs(posts.all) do                    -- those far over the market are in nobody's way
      if auction.id == itemID and not (going and auction.price >= DEAD * going) then up = up + auction.units end
    end
    for code = (slot or tonumber(date("%H", now)) >= NIGHT) and 2 or 1, 1, -1 do
      local units, each = count, row.price * SALE_CUT - paid
      if flow > 0 then
        local sells, fee = max(1, floor(flow * SHARE[code])), Deposit(itemID, code, 1)
        local most = fee > 0 and floor(MORE * sells * each / fee) or count + up
        units = min(count, max(0, max(sells, most) - up))
      end
      if units > 0 then
        local profit, fee = units * each, Deposit(itemID, code, units)
        if fee <= DEPOSIT_SHARE * profit then
          row.kind, row.hours, row.units, row.profit, row.why = "list", LISTED_H[code], units, profit, nil
          break
        end
      else
        row.why = "enough listed for now"
      end
    end
    if row.kind then return row end
    row.kind = "wait"
    if row.why ~= "enough listed for now" then                -- the price at which the deposit is a small enough share
      row.target, row.why = ceil((paid + Deposit(itemID, 1, 1) / DEPOSIT_SHARE) / SALE_CUT), "now " .. Coin(going or row.price) .. "; the deposit eats the profit"
    end
    return own and row or nil
  end

  -- What you hold of an item, with the purchases the plan file does not know of yet.
  local function Holding(own, units, paid, guide, buy)
    own = own or {}
    local old = own.cost and max(0, tonumber(own.n) or 0) or 0
    local out = { n = (tonumber(own.n) or 0) + units, lost = own.lost, from = own.from, to = own.to }
    if paid and paid > 0 then out.cost = (old * (own.cost or 0) + paid) / (old + units) end
    local even = out.cost and ceil((out.cost * 1.05 + (tonumber(out.lost) or 0)) / SALE_CUT) or 0
    out.target = max(tonumber(own.target) or 0, even, guide and tonumber(guide[2]) or 0)
    if type(buy) == "table" and not own.from and paid and paid / units <= buy.limit * 1.05 then      -- bought for its evening or its event
      out.from, out.to, out.target = buy.list, buy.last, max(buy.sell, even)
    end
    return out
  end

  -- What you hold, by item ID: the analyzer's list and the purchases since.
  local function Held()
    local held, bought, paid = {}, UnseenBuys()
    for itemID, own in pairs(PlanPart("own")) do
      if type(own) == "table" then held[itemID] = own end
    end
    for item, units in pairs(bought) do
      local itemID = tonumber(item)
      if itemID then held[itemID] = Holding(held[itemID], units, paid[item], GuideFor(itemID), PlanPart("buys")[itemID]) end
    end
    return held
  end

  function Overview.Held(itemID)
    return Held()[itemID]
  end

  local GOLD, GREEN, GREY, WHITE = { 1, 0.82, 0 }, { 0.4, 0.87, 0.4 }, { 0.65, 0.65, 0.65 }, { 1, 1, 1 }
  local ORANGE, RED = { 1, 0.5, 0.25 }, { 1, 0.35, 0.30 }

  ---- What the panel says: { head, notices, card, sections, foot }, without a word on how it looks ----
  -- A section is { title, note, rows }. A row is { id, count, price, word, rate, tips, keep }: `word` colors its strip and
  -- `rate`, the text before the price; `tips` are lines for its tooltip; `keep` it when the card shows the item too.
  -- The card is one item in full: { id, verb, price, each, word, share, rate, chance, lines = { { text, color }, ... } }.

  local function Trades(row)                    -- "79 of 228"
    return row.units < row.count and row.units .. " of " .. row.count or tostring(row.count)
  end

  local function Lines(...)                     -- of a card, without those there is nothing to say on
    local out = {}
    for i = 1, select("#", ...) do
      local line = select(i, ...)
      if line then out[#out + 1] = line end
    end
    return out
  end

  local function FindRow(row)
    local find, plan = row.find, PlanPart("buys")[row.id]
    local later, hours = find.list and find.list > GetServerTime() and When(find.list), find.hours or 2
    local why = find.kind == "event" and type(plan) == "table" and type(plan.why) == "string" and "Hold it until " .. When(find.list) .. ", " .. plan.why
    return { id = row.id, count = tostring(row.units), price = Each(find.limit), word = "high", rate = "+" .. Rough(row.gain),
      tips = { "Up to " .. Each(find.limit) .. " each, about " .. Rough(row.cost) .. " now", why or "Then " .. Overview.SellText(find), "Up to +" .. Rough(row.gain) .. " after fees (a test)" },
      card = { verb = "Buy " .. row.units, price = Each(find.limit), each = "each, at most", word = "high",
        chance = find.kind == "layer" and "dumped cheap" or find.kind == "event" and later and "hold until " .. later or find.kind == "event" and "for its event" or "for its evening",
        lines = { { "about " .. Rough(row.cost) .. " now" }, { "sell at " .. Rough(find.sell) }, { (later and "from " .. later or "at once") .. ", for " .. hours .. " h", GREY },
          { "up to +" .. Rough(row.gain), GREEN } } } }
  end

  local function SureRow(row)
    local slots = ceil(row.units / (BaseName(row.id) and Scanning.stacks[row.id] or 20))
    slots = slots == 1 and "1 slot" or slots .. " slots"
    return { id = row.id, count = tostring(row.units), price = Each(row.limit), word = "high", rate = "high",
      tips = { "Up to " .. Each(row.limit) .. " each, about " .. Rough(row.cost) .. " now, " .. slots .. " in your bags", "Sell from " .. Each(row.sell) .. ", within 3 days", "High: made gold about 2 times in 3 (a test)" },
      card = { verb = "Buy " .. row.units, price = Each(row.limit), each = "each, at most", word = "high", share = 1, rate = "high", chance = "chance of a gain",
        lines = { { "about " .. Rough(row.cost) .. " now, " .. slots }, { "sell from " .. Each(row.sell) }, { "a test: within 3 days", GREY } } } }
  end

  local function ListRow(row, fresh)
    if not fresh then return { id = row.id, count = tostring(row.count), price = "was " .. Each(row.now) } end
    local percent, word = Chance.Sell(row.id, row.price)
    local note = row.quick and "what it cost before" or not row.now and "none on sale now"
      or row.capped and "usually sells at " .. Each(row.capped)
      or row.evening and row.now < row.price and "in time for its event" or row.high and "its 7-day high" or nil
    local profit = (row.known and (row.profit >= 0 and "+" or "") or "get ") .. Rough(row.profit)
    return { id = row.id, count = Trades(row), price = Each(row.price), word = word, rate = percent and percent .. "%", hours = row.hours,
      tips = { format("List %d for %d h: up to %s after the cut", row.units, row.hours, profit), percent and percent .. "% to sell in 8 h, listed again when it runs out" or "No rating: too few sales to tell", note },
      card = { verb = "List " .. Trades(row), price = Each(row.price), each = format("%sfor %d h", row.units > 1 and "each, " or "", row.hours), word = word, share = percent and percent / 100,
        rate = percent and percent .. "%", chance = percent and (row.hours < 8 and "to sell in 8 h, relisted" or "to sell in 8 h") or "too few sales to rate",
        lines = Lines({ (row.known and "you make up to " or "you get up to ") .. Rough(row.profit) }, row.units < row.count and { "the rest may not sell", GREY }, note and { note, GREY }) } }
  end

  -- No card for these: a big price reads like something to do.
  local function WaitRow(row, fresh)
    local aim = row.why == "enough listed for now" and row.price or row.target
    local percent = fresh and not row.from and Chance.Sell(row.id, aim)
    local now = row.now and (fresh and "now " or "was ") .. Each(row.now)
    local why = row.why and row.why:gsub("^now [^;]+; ", "") or row.slow and "low for days: selling now gets " .. Rough(row.count * (row.now or 0) * SALE_CUT)
    return { id = row.id, count = tostring(row.count), price = row.from and When(row.from) or Each(aim), rate = now or "none on sale",
      tips = { row.from and "List it from " .. When(row.from) .. ", its day" or "List it at " .. Each(aim) .. " or more", percent and format("%d%% to sell at that price in 8 h", percent) or why, percent and why } }
  end

  -- What to buy, as sections, and whether anything is.
  local function BuySections(bags, posts)
    local today, later, almost = { title = "Buy now", rows = {} }, { title = "Buy now, sell later", rows = {} }, { key = "almost", title = "Buy if it drops to", rows = {}, first = 1, least = 0 }
    local finds = Overview.Opportunities(bags, posts)
    for i = 1, min(#finds, 4) do
      local rows = finds[i].find.kind == "event" and later.rows or today.rows
      rows[#rows + 1] = FindRow(finds[i])
    end
    local sure, near = Overview.Sure(bags, posts, finds)
    for i = 1, min(#sure, 3) do today.rows[#today.rows + 1] = SureRow(sure[i]) end
    for i = 1, min(#near, 3) do
      almost.rows[i] = { id = near[i].id, price = Each(near[i].under), rate = "now " .. Each(near[i].now, true),
        tips = { "A good buy at " .. Each(near[i].under) .. " or less; too few are there for that now" } }
    end
    return today, later, almost, #finds + #sure > 0
  end

  -- What you hold: to list, to wait with, and what is not in your bags.
  local function OwnSections(live, fresh, bags, posts, data)
    local now, list, hold, away, small = GetServerTime(), {}, {}, {}, 0
    local held, posted = Held(), {}                            -- posted since the file was made: no longer in the bank or the mail
    for i = #db.trades, 1, -1 do
      local t, kind, item, quantity = db.trades[i]:match("^%d+|(%d+)|(%a)|([^|]*)|(%d+)")
      if t and tonumber(t) <= (tonumber(data.made) or 0) then break end
      if kind == "P" and tonumber(item) then posted[tonumber(item)] = (posted[tonumber(item)] or 0) + tonumber(quantity) end
    end
    for itemID, own in pairs(held) do
      local left = (tonumber(own.n) or 0) - (posted[itemID] or 0)
      if not bags[itemID] and left > 0 then                    -- in the bank or the mail, or sold already
        local row = fresh and Advise(itemID, left, live.going[itemID], now, own, GuideFor(itemID), posts)
        if row and row.kind == "list" and row.units * row.price >= SMALL then away[#away + 1] = row end
      end
    end
    for itemID, count in pairs(bags) do
      local own, guide = held[itemID], GuideFor(itemID)
      local going = live and live.going[itemID]
      if (own or guide and guide[4] == 3) and (going or fresh) then       -- without a purchase on record, only the surest prices
        local row = Advise(itemID, count, going, now, own, guide, posts)
        if row and row.kind == "list" then
          if row.stake >= SMALL and (not fresh or row.units * row.price >= LISTING) then list[#list + 1] = row else small = small + 1 end
        elseif row and row.stake >= SMALL then
          hold[#hold + 1] = row
        end
      end
    end
    table.sort(list, function(a, b)
      if a.known ~= b.known then return a.known end
      return a.units * a.price > b.units * b.price
    end)
    table.sort(hold, function(a, b) return a.stake > b.stake end)
    local selling = { key = "list", title = fresh and "List now" or "List after a new scan", rows = {}, first = 3, least = 1, more = small }
    for i, row in ipairs(list) do selling.rows[i] = ListRow(row, fresh) end
    local hours = list[1] and list[1].hours
    selling.note = fresh and hours and format("for %d h", hours)
    for _, row in ipairs(selling.rows) do
      if row.hours and row.hours ~= hours then row.count = row.count .. format(" (%d h)", row.hours) end
    end
    local gone = { title = "Not in your bags", note = "a good price now", rows = {} }
    for i = 1, min(#away, 2) do
      local bank = InBank(away[i].id)
      gone.rows[i] = { id = away[i].id, count = tostring(bank > 0 and bank or away[i].count), price = Each(away[i].price), rate = bank > 0 and "bank" or "mail?",
        tips = { bank > 0 and bank .. " in the bank" or "In the bank or the mail?", "To list at " .. Each(away[i].price) .. " each" } }
    end
    local waiting = { key = "wait", title = "Wait for a better price", rows = {}, first = 2, least = 0 }
    for i, row in ipairs(hold) do waiting.rows[i] = WaitRow(row, fresh) end
    return selling, gone, waiting
  end

  -- Your listings that others undercut: those far over the market, which will hardly sell, and the rest.
  local function Trouble(live, posts, now)
    local under, dead = {}, {}
    for _, auction in ipairs(posts.all) do
      local itemID, price = auction.id, auction.price
      local going, own, buy, guide = live.going[itemID], PlanPart("own")[itemID], PlanPart("buys")[itemID], GuideFor(itemID)
      if going and going < price and not posts.prices[itemID][going] then      -- the cheaper one can be yours too
        if price >= DEAD * going and going >= NEAR * (guide and guide[2] or math.huge) and auction.units * going >= SMALL
          and (auction.ends or now) - now >= DEAD_LEFT then
          dead[#dead + 1] = auction
        elseif going < 0.98 * price and not buy and not (type(own) == "table" and own.from) and not under[itemID .. ":" .. price] then
          under[itemID .. ":" .. price] = true
          under[#under + 1] = auction
        end
      end
    end
    table.sort(dead, function(a, b) return a.units * a.price > b.units * b.price end)
    table.sort(under, function(a, b) return a.price > b.price end)
    local section = { key = "mine", title = "Others are cheaper than you", rows = {}, first = 2, least = 1 }
    local function Add(auction, word, tip)
      section.rows[#section.rows + 1] = { id = auction.id, count = tostring(auction.units), price = Each(live.going[auction.id]), rate = "yours " .. Each(auction.price), word = word, keep = true, tips = { tip } }
    end
    for i = 1, min(#dead, 2) do Add(dead[i], "low", "It hardly sells at your price; list it again for less") end
    for i = 1, min(#under, 2) do Add(under[i], nil, "Somebody asks less than you") end
    return section
  end

  function Overview.Model()
    local now = GetServerTime()
    local live = type(db.live) == "table" and type(db.live.going) == "table" and db.live or nil
    local age, wait = live and now - live.t, SecondsUntilReady()
    local model = { notices = {}, sections = {}, foot = {}, live = live and live.going or {} }
    local function Say(text, color) model.notices[#model.notices + 1] = { text, color or GREY } end
    model.head = (live and (age < 86400 and "scanned " .. When(live.t) or "last scan over a day old") or "no scan yet") .. ", "
      .. (scan and "scanning now" or requestedAt and "waiting for the scan" or wait > 0 and "next " .. When(now + wait) or "scan allowed now")
    if ahLocation and ahLocation.house ~= "Alliance" then
      Say("These prices are for the Alliance house.", GOLD)
      return model
    end
    if HasNewMail and HasNewMail() then Say("Mail is waiting: collect sales before you list", GOLD) end

    local data, bags, posts = AHSnapshotPlanData, Bags(), Posts(now)
    local old = type(data) ~= "table" or type(data.guide) ~= "table" or PriceAge() > PLAN_MAX_AGE
    local here = live and age <= LIVE and ahLocation and live.house == ahLocation.house
    if old then
      Say("No advice: " .. (type(data) == "table" and data.made and format("the prices are %d h old.", floor(PriceAge() / 3600))
        or "no prices on this PC yet."), GOLD)
      Say("Run the uploader, then type /reload.", WHITE)
    else
      if live and not here then
        local old = age < 7200 and format("%d min", floor(age / 60)) or format("%d h", floor(age / 3600))
        Say("Prices are " .. old .. " old: " .. ((scan or requestedAt) and "new ones are coming" or wait > 0 and "scan again at " .. When(now + wait) or "scan again"), GOLD)
      end
      local selling, gone, waiting = OwnSections(live, here, bags, posts, data)
      if here then
        local today, later, almost, any = BuySections(bags, posts)
        if not any then
          local h = PriceAge() / 3600
          Say(not db.settings.buyList and "Buy advice is off: /ahs buys on" or h * 3600 > Chance.FILE_AGE and format("Prices %d h old: no ratings to buy by.", floor(h))
            or format("No good trade of %d g or more right now.", Chance.STAKE / 10000))
        end
        model.sections = { today, later, almost, selling, gone, waiting }
      else
        model.sections = { selling, gone, waiting }
        if not live then Say("Prices to act on come with the scan.", GREEN) end
      end
    end
    if here then model.sections[#model.sections + 1] = Trouble(live, posts, now) end
    if posts.count > 0 and (mine or not C_AuctionHouse.QueryOwnedAuctions) then
      model.foot[1] = format("%d listed, first ends %s", posts.count, When(posts.first))
    end
    local sold = {}
    if mine and mine.sold > 0 then sold[1] = Rough(mine.sales) .. " comes by mail" end
    if posts.today > 0 then sold[#sold + 1] = "sold today " .. Rough(posts.today) end
    model.foot[2] = table.concat(sold, ", ")
    return model
  end

  ---- What the game's own Sell or Buy view shows right now ----

  -- { mode, id, units, price, code } of the view that is open, or nil.
  local function View()
    local ah = AuctionHouseFrame
    for _, name in ipairs({ "CommoditiesSellFrame", "ItemSellFrame" }) do
      local f = ah[name]
      if f and f.GetItem and f:IsShown() then
        local item = f:GetItem()
        if item and item:IsValid() then
          return { mode = "sell", id = C_Item.GetItemID(item), item = name == "ItemSellFrame" and item, units = f:GetQuantity() or 0,
            price = f.PriceInput and f.PriceInput:GetAmount() or 0, code = f:GetDuration() }
        end
      end
    end
    local buy = ah.CommoditiesBuyFrame
    if buy and buy.GetItemID and buy:IsShown() and buy:GetItemID() then
      return { mode = "buy", id = buy:GetItemID(), units = buy.BuyDisplay:GetQuantitySelected() or 0 }
    end
  end

  -- What others offer of the item that is open, as a bucket, cheapest first, and whether the game has sent all of it.
  local function Offered(itemID)
    local bucket = {}
    for i = 1, C_AuctionHouse.GetNumCommoditySearchResults(itemID) or 0 do
      local offer = C_AuctionHouse.GetCommoditySearchResultInfo(itemID, i)
      local units = offer and offer.quantity - (offer.numOwnerItems or 0) or 0
      if units > 0 then bucket[#bucket + 1], bucket[#bucket + 2] = offer.unitPrice, units end
    end
    return bucket, C_AuctionHouse.HasFullCommoditySearchResults(itemID)
  end

  local function SellDesk(view, bucket, full, flow)
    if view.price <= 0 or view.units <= 0 then return end
    local own, now = Held()[view.id], GetServerTime()
    local paid = own and own.cost and own.cost + (tonumber(own.lost) or 0)
    local ahead = 0
    for i = 1, #bucket, 2 do
      if bucket[i] < view.price then ahead = ahead + bucket[i + 1] end
    end
    local percent, word = Chance.Sell(view.id, view.price)
    local card = { id = view.id, verb = "Selling " .. view.units, price = Coin(view.price), word = word, share = percent and percent / 100, rate = percent and percent .. "%",
      chance = percent and (view.code == 1 and "to sell in 8 h, relisted" or "to sell in 8 h") or "no rating", each = view.units > 1 and "each" or "", lines = {}, now = view.price, partial = view.item and true }
    if ahead > 0 then
      card.each = format("%s%d cheaper than yours", full and "" or "at least ", ahead)
    elseif #bucket > 0 then
      card.each, card.eachColor = "cheapest; the next asks " .. Each(bucket[1]), view.price < 0.95 * bucket[1] and GOLD or GREY
    end
    local fee
    if view.item then
      local ok, sum = pcall(C_AuctionHouse.CalculateItemDeposit, view.item, view.code, view.units)
      fee = ok and tonumber(sum) or 0
    else
      fee = Deposit(view.id, view.code, view.units)
    end
    local net = view.units * view.price * SALE_CUT
    local gain = paid and net - view.units * paid
    local dear = gain and gain >= 0 and fee > DEPOSIT_SHARE * gain
    local row = #bucket > 0 and not view.item and Advise(view.id, view.units, Going(bucket, flow), now, own, GuideFor(view.id), Posts(now))
    local kind = row and row.kind                               -- what "List now" and "Wait" would say
    local advice = kind == "list" and row.price < view.price and percent and percent <= 20 and { "too high: list at " .. Each(row.price), GOLD }
      or kind == "wait" and row.from and { "better wait for " .. When(row.from), GOLD }
      or kind == "wait" and not (row.why or row.slow) and row.target > view.price and { "better wait for " .. Each(row.target), GOLD }
    if gain and gain < 0 then card.word, card.dull = nil, true end                 -- likely to sell is no good news then
    card.lines = Lines(
      gain and gain < 0 and { "A LOSS of " .. Rough(-gain), RED }
        or not (kind == "list" and advice) and { (gain and "you make up to " or "you get up to ") .. Rough(gain or net) },
      advice,
      (dear or fee >= 0.01 * net) and { "deposit " .. Rough(fee) .. (dear and ", too dear" or ""), dear and GOLD or GREY },
      kind == "list" and row.units < view.units and { format("%d is enough for %d h", row.units, row.hours), GOLD })
    return card
  end

  -- The limit is the one of the opportunities and of "high" buy confidence: what an item often dips to is no reason to buy.
  local function BuyDesk(view, bucket, full, flow)
    local offers, now = Offers(bucket), GetServerTime()
    if #offers == 0 then return end
    local live, plan, guide = type(db.live) == "table" and db.live or {}, PlanPart("buys")[view.id], GuideFor(view.id)
    local find = db.settings.buyList and now - (tonumber(live.t) or 0) <= LIVE and type(live.finds) == "table" and live.finds[view.id]
    local timed = type(plan) == "table" and now >= plan.from and now < plan.to and plan
    local limit = find and find.limit or timed and timed.limit or Chance.HighUnder(view.id)
    local left, cost, there = view.units, 0, 0
    for _, offer in ipairs(offers) do
      local take = min(left, offer[2])
      left, cost = left - take, cost + take * offer[1]
      if offer[1] <= (limit or 0) then there = there + offer[2] end
    end
    local each = view.units > 0 and left <= 0 and cost / view.units                -- of the units chosen
    local book = type(live.book) == "table" and live.book[view.id]
    local enough = floor(find and find.units or timed and timed.units or type(book) == "table" and tonumber(book[4]) or flow * 0.5)
    local much = enough >= 1 and view.units > 1.5 * enough      -- the rating is one for the usual amount
    local percent, word = Chance.Buy(view.id, each or nil)
    local card = { id = view.id, verb = view.units > 0 and "Buying " .. view.units or "Buying", price = Each(each or offers[1][1], true), each = not each and "the cheapest" or view.units > 1 and "each, " .. Rough(cost) .. " in all" or "",
      word = percent and word, share = percent and Look.STEP[word], rate = percent and (word == "medium" and "coin flip" or word), chance = percent and "chance of a gain" or word or "no rating", now = each or offers[1][1] }
    if find or timed then
      local kind = find and find.kind or timed.kind
      local list = find and find.list or timed and timed.list
      card.word, card.share, card.rate, card.chance = "high", nil, nil, kind == "event" and list and list > now and "hold until " .. When(list) or "one of today's buys"
      if each and each > limit then card.chance = "not at this price" end
    end
    if much then card.word, card.share, card.rate, card.chance = nil, nil, nil, "too many to rate" end
    local even = each and ceil((each + Deposit(view.id, 1, 1)) / SALE_CUT)
    card.lines = Lines(
      much and { format("too many: %d is enough", enough), ORANGE },
      each and GetMoney and cost > GetMoney() and { "more than you have", ORANGE },
      limit and { "worth up to " .. Each(limit), each and each > limit and ORANGE or WHITE } or { "no good price known", GREY },
      limit and (there == 0 and { "none at that price now", GOLD } or { format("%d there", there) .. (not much and enough >= 1 and there > enough and format(", %d is enough", enough) or ""), GREY }),
      even and { "no loss above " .. Each(even, true), guide and guide[2] > 0 and even > guide[2] and GOLD or GREY })
    return card
  end

  -- The card of the item in the game's own Sell or Buy view.
  function Overview.Desk()
    local view = View()
    if not view then return nil end
    local bucket, full = {}, false
    if not view.item then bucket, full = Offered(view.id) end
    local guide = GuideFor(view.id)
    return (view.mode == "sell" and SellDesk or BuyDesk)(view, bucket, full, guide and tonumber(guide[5]) or 0)
  end

  -- Redraw when the view, the amount or the price changes. Looking is cheap, and nothing in the game's window is hooked.
  local shown, since = "", 0
  local function Watch(_, passed)
    since = since + passed
    if since < 0.2 then return end
    since = 0
    local ok, view = pcall(View)
    local now = ok and view and table.concat({ view.mode, view.id, view.units, view.price or 0, view.code or 0 }, "|") or ""
    if now ~= shown then
      shown = now
      Overview.Refresh()
    end
  end

  ---- How it looks ----

  local PAD, INNER = 14, WIDTH - 28
  local HEAD_H, CARD_H, TITLE_H, ROW_H, GAP, FOOT_H, MOST_H = 30, 156, 19, 20, 9, 30, 538

  -- The units of a price are quieter than its numbers.
  local function Quiet(text)
    return (text:gsub("(%d)([gsc])%f[%A]", "%1|cffa6a6a6%2|r"))
  end

  local function Icon(itemID)
    local ok, icon = pcall(function() return C_Item.GetItemIconByID(itemID) end)
    return ok and icon or 134400                               -- the game's question mark
  end

  -- The item of the card: what is open in the game's own window, or else the first thing to do.
  local function Spotlight(model)
    local ok, desk = pcall(Overview.Desk)                      -- the game's own window may change with a patch: the rest stays
    if ok and desk then
      model.card = desk
      for _, section in ipairs(model.sections) do              -- said once
        for i = #section.rows, 1, -1 do
          local row = section.rows[i]
          if row.id == desk.id and not row.keep and not desk.partial then
            desk.tips = desk.tips or row.tips
            table.remove(section.rows, i)
          end
        end
      end
      return
    end
    for _, section in ipairs(model.sections) do
      local row = section.rows[1]
      if row and row.card then
        model.card = row.card
        model.card.id, model.card.now, model.card.tips = row.id, model.live[row.id], row.tips
        table.remove(section.rows, 1)
        return
      end
    end
  end

  -- The rows that have room: first as many as each list starts with, then fewer, from the least useful list up.
  local function Fit(model)
    local function Height()
      local h = HEAD_H + (model.card and CARD_H + 6 or 0) + #model.notices * ROW_H + ((model.foot[1] or model.foot[2] ~= "") and FOOT_H or 8)
      for _, section in ipairs(model.sections) do
        if #section.rows > 0 then h = h + GAP + TITLE_H + #section.rows * ROW_H end
      end
      return h
    end
    local function Cut(section)
      table.remove(section.rows)
      section.more = (section.more or 0) + 1
    end
    for _, section in ipairs(model.sections) do
      while #section.rows > 4 do Cut(section) end
    end
    for _, spare in ipairs({ "first", "least" }) do
      for _, key in ipairs({ "almost", "wait", "list", "mine" }) do
        for _, section in ipairs(model.sections) do
          while section.key == key and #section.rows > section[spare] and Height() > MOST_H do Cut(section) end
        end
      end
    end
    return Height()
  end

  local function Text(parent, font, justify)
    local ok, text = pcall(parent.CreateFontString, parent, nil, "OVERLAY", font)
    if not ok then text = parent:CreateFontString(nil, "OVERLAY", "GameFontHighlight") end
    text:SetJustifyH(justify or "LEFT")
    text:SetWordWrap(false)
    return text
  end

  local function Put(text, value, color)
    text:SetText(value or "")
    color = color or WHITE
    text:SetTextColor(color[1], color[2], color[3])
  end

  local function ItemTip(self)
    if not self.itemID then return end
    GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
    if not pcall(GameTooltip.SetItemByID, GameTooltip, self.itemID) then return end
    if self.tips and next(self.tips) then GameTooltip:AddLine(" ") end
    for i = 1, 5 do
      if self.tips and self.tips[i] then GameTooltip:AddLine(self.tips[i], 1, 0.82, 0) end
    end
    GameTooltip:Show()
  end

  local function Clickable(frame)
    frame:SetScript("OnClick", function(self) if self.itemID then SearchFor(ItemName(self.itemID)) end end)
    frame:SetScript("OnEnter", ItemTip)
    frame:SetScript("OnLeave", function() GameTooltip:Hide() end)
    local shine = frame:CreateTexture(nil, "HIGHLIGHT")
    shine:SetAllPoints()
    shine:SetColorTexture(1, 1, 1, 0.06)
  end

  local function NewLine()
    local line = CreateFrame("Button", nil, panel)
    line:SetSize(INNER, ROW_H)
    line.strip = line:CreateTexture(nil, "ARTWORK")
    line.strip:SetSize(3, 16)
    line.strip:SetPoint("LEFT", line, "LEFT", 0, 0)
    line.icon = line:CreateTexture(nil, "ARTWORK")
    line.icon:SetSize(16, 16)
    line.icon:SetPoint("LEFT", line, "LEFT", 7, 0)
    line.icon:SetTexCoord(0.08, 0.92, 0.08, 0.92)
    line.right = Text(line, "GameFontHighlight", "RIGHT")
    line.right:SetPoint("RIGHT", line, "RIGHT", 0, 0)
    line.rate = Text(line, "GameFontHighlightSmall", "RIGHT")
    line.rate:SetPoint("RIGHT", line, "RIGHT", -70, 0)
    line.title = Text(line, "GameFontNormal")
    line.title:SetPoint("LEFT", line, "LEFT", 0, 0)
    line.note = Text(line, "GameFontHighlightSmall", "RIGHT")
    line.note:SetPoint("RIGHT", line, "RIGHT", 0, 0)
    line.left = Text(line, "GameFontHighlight")
    Clickable(line)
    return line
  end

  local function NewCard()
    local card = CreateFrame("Button", nil, panel)
    card:SetSize(WIDTH - 12, CARD_H)
    local back = card:CreateTexture(nil, "BACKGROUND")
    back:SetAllPoints()
    back:SetColorTexture(1, 1, 1, 0.05)
    card.icon = card:CreateTexture(nil, "ARTWORK")
    card.icon:SetSize(36, 36)
    card.icon:SetPoint("TOPLEFT", card, "TOPLEFT", 8, -9)
    card.icon:SetTexCoord(0.08, 0.92, 0.08, 0.92)
    local function At(font, justify, x, y)
      local text = Text(card, font, justify)
      text:SetPoint("TOP" .. justify, card, "TOP" .. justify, x, y)
      return text
    end
    card.price = At("GameFontHighlightLarge", "RIGHT", -8, -8)
    card.each = At("GameFontHighlightSmall", "RIGHT", -8, -30)
    card.verb = At("GameFontNormal", "LEFT", 52, -10)
    card.name = At("GameFontHighlightMedium", "LEFT", 52, -27)
    card.name:SetPoint("RIGHT", card.each, "LEFT", -6, 0)      -- a long name is cut, never the numbers
    card.track = card:CreateTexture(nil, "ARTWORK")
    card.track:SetPoint("TOPLEFT", card, "TOPLEFT", 8, -58)
    card.track:SetSize(122, 8)
    card.track:SetColorTexture(0.17, 0.18, 0.20)
    card.fill = card:CreateTexture(nil, "OVERLAY")
    card.fill:SetPoint("TOPLEFT", card.track, "TOPLEFT", 0, 0)
    card.rate = At("GameFontHighlight", "LEFT", 138, -56)
    card.chance = At("GameFontHighlightSmall", "RIGHT", -8, -57)
    card.lines = {}
    for i = 1, 4 do card.lines[i] = At("GameFontHighlight", "RIGHT", -8, -60 - 16 * i) end
    card.chart = Look.NewChart(card, 14, 4, 38)
    card.chart:SetPoint("TOPLEFT", card, "TOPLEFT", 8, -76)
    card.week = At("GameFontHighlightSmall", "LEFT", 8, -134)
    Clickable(card)
    return card
  end

  local function DrawCard(card, item)
    if not item then return card:Hide() end
    card.itemID, card.tips = item.id, item.tips
    card.icon:SetTexture(Icon(item.id))
    Put(card.verb, item.verb, GOLD)
    Put(card.name, ItemName(item.id))
    Put(card.price, Quiet(item.price))
    Put(card.each, item.each, item.eachColor or GREY)
    local c = item.word and Look[item.word]
    Put(card.rate, item.rate, c)
    Put(card.chance, item.chance, GREY)
    if item.share then
      if item.dull then c = GREY end
      card.fill:SetSize(max(2, Round(122 * item.share)), 8)
      card.fill:SetColorTexture(c[1], c[2], c[3])
      card.fill:Show()
      card.track:Show()
    else
      card.fill:Hide()
      card.track:Hide()
    end
    for i, text in ipairs(card.lines) do
      local line = item.lines[i]
      Put(text, line and (line[2] and line[1] or Quiet(line[1])), line and line[2])
    end
    local week, over, known = Look.Week(GuideFor(item.id), item.now)
    if week then card.chart:Draw(week, item.now) else card.chart:Hide() end
    Put(card.week, week and item.now and Look.WeekText(over, known), GREY)
    card:Show()
  end

  local function Draw()
    local model = Overview.Model()
    Spotlight(model)
    local height, y, used = Fit(model), -HEAD_H, 0
    panel.model = model
    Put(panel.when, model.head, GREY)
    DrawCard(panel.card, model.card)
    local function Line(h)
      used = used + 1
      local line = panel.lines[used] or NewLine()
      panel.lines[used] = line
      line:ClearAllPoints()
      line:SetPoint("TOPLEFT", panel, "TOPLEFT", PAD, y)
      y = y - h
      for _, part in ipairs({ "strip", "icon" }) do line[part]:Hide() end
      for _, part in ipairs({ "left", "right", "rate", "title", "note" }) do line[part]:SetText("") end
      line.itemID, line.tips = nil, nil
      line:Show()
      return line
    end
    for _, notice in ipairs(model.notices) do Put(Line(ROW_H).title, notice[1], notice[2]) end      -- first of all
    if model.card then
      panel.card:ClearAllPoints()
      panel.card:SetPoint("TOPLEFT", panel, "TOPLEFT", 6, y)
      y = y - CARD_H - 6
    end
    for _, section in ipairs(model.sections) do
      if #section.rows > 0 then
        y = y - GAP
        local line = Line(TITLE_H)
        Put(line.title, section.title, GOLD)
        local more = (section.more or 0) > 0 and format("+%d more", section.more)
        Put(line.note, more and section.note and more .. ", " .. section.note or more or section.note, GREY)
        for _, row in ipairs(section.rows) do
          line = Line(ROW_H)
          line.itemID, line.tips = row.id, row.tips
          local c = row.word and Look[row.word]
          if c then line.strip:SetColorTexture(c[1], c[2], c[3]) else line.strip:SetColorTexture(0.17, 0.18, 0.20) end
          line.strip:Show()
          line.icon:SetTexture(Icon(row.id))
          line.icon:Show()
          Put(line.right, Quiet(row.price))
          Put(line.rate, row.rate, c or GREY)
          line.left:ClearAllPoints()                           -- a long name is cut, never the numbers
          line.left:SetPoint("LEFT", line, "LEFT", 29, 0)
          line.left:SetPoint("RIGHT", line.rate, "LEFT", -6, 0)
          Put(line.left, (row.count and "|cffa6a6a6" .. row.count .. "|r " or "") .. ItemName(row.id))
        end
      end
    end
    for i = used + 1, #panel.lines do panel.lines[i]:Hide() end
    Put(panel.listed, model.foot[1], GREY)
    Put(panel.sold, model.foot[2], GREY)
    if model.foot[1] or model.foot[2] and model.foot[2] ~= "" then panel.rule:Show() else panel.rule:Hide() end
    panel:SetHeight(height)
  end

  local function Safely(fn)
    local ok, err = pcall(fn)
    if not ok and not complained then
      complained = true
      Print("The overview has a problem (shown once per session): " .. tostring(err))
    end
  end

  function Overview.Place()
    if not panel then return end
    local at = type(db.panel) == "table" and db.panel or {}
    panel:ClearAllPoints()
    panel:SetPoint("TOPLEFT", AuctionHouseFrame, "TOPRIGHT", tonumber(at.x) or 8, tonumber(at.y) or 0)
  end

  local function Create()
    local ok, f = pcall(CreateFrame, "Frame", "AHSnapshotOverview", AuctionHouseFrame, "TooltipBackdropTemplate")
    if not ok then                                             -- the look of the game's own tooltips, or as near as this client has it
      f = CreateFrame("Frame", "AHSnapshotOverview", AuctionHouseFrame)
      local back = f:CreateTexture(nil, "BACKGROUND")
      back:SetAllPoints()
      back:SetColorTexture(0.04, 0.04, 0.07, 0.94)
    end
    panel = f
    f:SetScript("OnUpdate", Watch)
    f:SetSize(WIDTH, 200)
    f:SetClampedToScreen(true)
    f:SetMovable(true)
    f:EnableMouse(true)
    f:RegisterForDrag("LeftButton")
    f:SetScript("OnDragStart", function() f:StartMoving() end)
    f:SetScript("OnDragStop", function()
      f:StopMovingOrSizing()
      db.panel = { x = f:GetLeft() - AuctionHouseFrame:GetRight(), y = f:GetTop() - AuctionHouseFrame:GetTop() }
      Overview.Place()
    end)
    f.heading = Text(f, "GameFontNormal")
    f.heading:SetPoint("TOPLEFT", f, "TOPLEFT", PAD, -10)
    f.heading:SetText("AH overview")
    f.when = Text(f, "GameFontHighlightSmall", "RIGHT")
    f.when:SetPoint("TOPRIGHT", f, "TOPRIGHT", -30, -11)
    local close = CreateFrame("Button", nil, f)
    close:SetSize(18, 18)
    close:SetPoint("TOPRIGHT", f, "TOPRIGHT", -7, -7)
    close.text = Text(close, "GameFontHighlight", "CENTER")
    close.text:SetPoint("CENTER", close, "CENTER", 0, 0)
    Put(close.text, "x", GREY)
    close:SetScript("OnClick", function() f:Hide() end)
    close:SetScript("OnEnter", function() Put(close.text, "x") end)
    close:SetScript("OnLeave", function() Put(close.text, "x", GREY) end)
    f.rule = f:CreateTexture(nil, "ARTWORK")
    f.rule:SetPoint("BOTTOMLEFT", f, "BOTTOMLEFT", PAD, 24)
    f.rule:SetSize(INNER, 1)
    f.rule:SetColorTexture(1, 1, 1, 0.1)
    f.listed = Text(f, "GameFontHighlightSmall")
    f.listed:SetPoint("BOTTOMLEFT", f, "BOTTOMLEFT", PAD, 9)
    f.sold = Text(f, "GameFontHighlightSmall", "RIGHT")
    f.sold:SetPoint("BOTTOMRIGHT", f, "BOTTOMRIGHT", -PAD, 9)
    f.card, f.lines = NewCard(), {}
    Overview.Place()
  end

  function Overview.Refresh()
    if panel and ahOpen and db.settings.overview and panel:IsShown() then Safely(Draw) end
  end

  -- Many bag changes come at once: one redraw for all of them.
  function Overview.Later()
    if waiting or not ahOpen or not panel then return end
    waiting = true
    C_Timer.After(0.5, function()
      waiting = false
      Overview.Refresh()
    end)
  end

  local ticking
  local function Tick()
    ticking = false
    if not ahOpen then return end
    Overview.Refresh()
    ticking = true
    C_Timer.After(30, Tick)
  end

  function Overview.Open()
    if not AuctionHouseFrame then return end
    if not db.settings.overview then
      if panel then panel:Hide() end
      return
    end
    Safely(function()
      if not panel then Create() end
      panel:Show()
      Draw()
    end)
    if not ticking then
      ticking = true
      C_Timer.After(30, Tick)
    end
  end
end

---------------------------------------------------------------------------
-- The greeting at login (Welcome.lua)
---------------------------------------------------------------------------

local WELCOME_DELAY = 3          -- seconds after the loading screen

-- asked = by /ahs welcome. Returns false when there is nothing to show it with.
local function Greet(asked)
  local now = GetServerTime()
  local last = type(db.greeted) == "table" and db.greeted or {}
  local lines = type(last.lines) == "table" and last.lines or {}
  db.greeted = { t = now, lines = lines, rich = last.rich }
  if not AHSnapshotWelcome or not asked and InCombatLockdown and InCombatLockdown() then return false end
  local today = date("*t", now)
  local _, class = UnitClass("player")
  local rich = GetMoney() >= 10000000
  local context = { rich = rich and not last.rich, hour = today.hour, day = today.day, month = today.month, wday = today.wday, class = class,
    purse = GetMoney(), away = last.t and (now - last.t) / 86400 or 0 }
  local line = AHSnapshotWelcome.Pick(context, lines)
  table.insert(lines, line[2])
  while #lines > 12 do table.remove(lines, 1) end
  db.greeted.rich = last.rich or rich or nil
  local age = PriceAge()
  local hours = age and floor(age / 3600)
  AHSnapshotWelcome.Show(line, AHSnapshotWelcome.Title(UnitName("player"), context),
    "AHSnapshot " .. VERSION .. (hours and format(", prices %s", hours < 1 and "under an hour old" or hours .. " h old") or ""))
  return true
end

---------------------------------------------------------------------------
-- Events
---------------------------------------------------------------------------

local frame = CreateFrame("Frame")
frame:RegisterEvent("ADDON_LOADED")
frame:RegisterEvent("PLAYER_LOGIN")
frame:RegisterEvent("PLAYER_ENTERING_WORLD")
frame:RegisterEvent("AUCTION_HOUSE_SHOW")
frame:RegisterEvent("AUCTION_HOUSE_CLOSED")
frame:RegisterEvent("REPLICATE_ITEM_LIST_UPDATE")
for _, event in ipairs({ "BAG_UPDATE_DELAYED", "COMMODITY_SEARCH_RESULTS_UPDATED", "OWNED_AUCTIONS_UPDATED" }) do
  pcall(frame.RegisterEvent, frame, event)
end
-- registering an event this client does not have raises an error: that one is then not tracked
for event in pairs(TradeEvents) do pcall(frame.RegisterEvent, frame, event) end

frame:SetScript("OnEvent", function(_, event, arg1, ...)
  if event == "ADDON_LOADED" then
    if arg1 == ADDON_NAME then
      InitDB()
      HookTrades()
      pcall(HookTooltips)
      frame:UnregisterEvent("ADDON_LOADED")
    end
  elseif not db then
    return
  elseif event == "PLAYER_LOGIN" then       -- also after a /reload; the chat window is ready by now
    Print(format("version %s loaded.", VERSION))
    if db.seenVersion ~= VERSION then
      db.seenVersion = VERSION
      Print("New: " .. NEWS .. (AHSnapshotWelcome and "" or " Restart the game once to meet the auctioneer."))
    end
  elseif event == "PLAYER_ENTERING_WORLD" then
    frame:UnregisterEvent("PLAYER_ENTERING_WORLD")
    if arg1 and db.settings.welcome then C_Timer.After(WELCOME_DELAY, function() pcall(Greet) end) end      -- a login, not a /reload
  elseif event == "AUCTION_HOUSE_SHOW" then
    ahOpen = true
    if AHSnapshotWelcome then pcall(AHSnapshotWelcome.Hide) end          -- it could lie over the window and take a click
    ahLocation = AuctionHouseLocation()
    EnsureButton()
    Overview.Open()
    C_Timer.After(1, function() if SecondsUntilReady() > 0 or not db.settings.autoScan then Overview.AskOwn() end end)
    if db.settings.autoScan then
      C_Timer.After(AUTO_SCAN_DELAY, function()
        if ahOpen then
          RequestScan(false)
          Run(ScheduleRepeat) -- for when the cooldown runs out, unless a scan just started
        end
      end)
    end
  elseif event == "BAG_UPDATE_DELAYED" or event == "COMMODITY_SEARCH_RESULTS_UPDATED" then
    Overview.Later()
  elseif event == "OWNED_AUCTIONS_UPDATED" then
    pcall(Overview.ReadOwn)
  elseif event == "AUCTION_HOUSE_CLOSED" then
    ahOpen = false
    Overview.Forget()
    if scan then
      scan.closedAt = scan.closedAt or GetTime()
      Print("Auction house closed while recording; finishing with what is still readable.")
    end
  elseif event == "REPLICATE_ITEM_LIST_UPDATE" then
    Run(OnReplicateData)
  elseif TradeEvents[event] then
    TradeEvents[event](arg1, ...)
  end
end)

---------------------------------------------------------------------------
-- Slash commands
---------------------------------------------------------------------------

local function ShowStatus()
  if scan then
    Print(format("Recording now: %s (%d auctions, %ds so far).",
      ScanProgressText(scan), scan.total, floor(GetTime() - scan.startedAt)))
  elseif requestedAt then
    Print(format("Waiting for the server to send scan data (%ds so far).", floor(GetTime() - requestedAt)))
  end
  Print(format("%d snapshots stored (limit %d). Auto-scan is %s; repeat scans while the AH is open are %s.",
    #db.snapshots, db.settings.maxSnapshots, db.settings.autoScan and "on" or "off",
    db.settings.repeatScan and "on" or "off"))
  if repeatAt and ahOpen then
    Print(format("Next repeat scan in %s.", FormatDuration(repeatAt - GetTime())))
  end
  local latest = db.snapshots[#db.snapshots]
  if latest then
    Print(format("Last snapshot %s ago: %d auctions on %s.",
      FormatDuration(GetServerTime() - latest.t), latest.auctions or 0, latest.realm or "?"))
  end
  local wait = SecondsUntilReady()
  Print(wait > 0 and format("Next full scan allowed in %s.", FormatDuration(wait)) or "A full scan is allowed now.")
end

local TRADE_WORDS = { B = "bought", P = "posted", S = "sold" }

local function Gold(copper)
  return copper and format("%.2fg", copper / 10000) or "?"
end

local function ShowTrades()
  Print(format("%d of your trades recorded; tracking is %s.", #db.trades, db.settings.trackTrades and "on" or "off"))
  for i = max(1, #db.trades - 4), #db.trades do
    local kind, item, quantity, amount = db.trades[i]:match("^%d+|%d+|(%a)|([^|]*)|(%d+)|(%d*)")
    if kind then
      local entry = db.items[item]
      Print(format("  %s %s x%s, %s%s", TRADE_WORDS[kind] or kind, (entry and entry.n) or item:gsub("^n:", ""),
        quantity, Gold(tonumber(amount)), kind == "P" and " each" or ""))
    end
  end
end

-- "on" or "off" changes a setting, any other word flips it when `flip` is given. Returns what it is now.
local function Switch(name, word, flip)
  if word == "on" then db.settings[name] = true
  elseif word == "off" then db.settings[name] = false
  elseif flip then db.settings[name] = not db.settings[name] end
  return db.settings[name] and "on" or "off"
end

SLASH_AHSNAPSHOT1 = "/ahs"
SLASH_AHSNAPSHOT2 = "/ahsnapshot"
SlashCmdList.AHSNAPSHOT = function(input)
  if not db then return end
  local cmd, rest = (input or ""):lower():match("^%s*(%S*)%s*(.-)%s*$")
  if cmd == "scan" then
    RequestScan(true)
  elseif cmd == "status" or cmd == "" then
    ShowStatus()
  elseif cmd == "auto" then
    Print("Auto-scan on AH open is " .. Switch("autoScan", rest, true) .. ".")
    ScheduleRepeat()
  elseif cmd == "repeat" then
    Print("Repeat scans every 15 minutes while the AH is open are " .. Switch("repeatScan", rest, true)
      .. ((db.settings.repeatScan and not db.settings.autoScan) and " (they need auto-scan on: /ahs auto on)." or "."))
    ScheduleRepeat()
  elseif cmd == "buys" then
    Print("Opportunities after a scan, in chat and in the overview, are " .. Switch("buyList", rest) .. ".")
    Overview.Refresh()
  elseif cmd == "overview" then
    local state = Switch("overview", rest)
    if rest == "reset" then db.panel = nil end
    Overview.Place()
    if ahOpen then Overview.Open() end
    Print("The overview beside the auction house is " .. state .. ".")
  elseif cmd == "welcome" then
    if rest == "on" or rest == "off" then
      Print("The greeting at login is " .. Switch("welcome", rest) .. ".")
    else
      local ok, shown = pcall(Greet, true)
      if not (ok and shown) then Print("Restart the game once: it finds the new pictures only then.") end
    end
  elseif cmd == "prices" then
    local state = Switch("prices", rest)
    local data = AHSnapshotPlanData
    local count = 0
    for _ in pairs(type(data) == "table" and type(data.guide) == "table" and data.guide or {}) do count = count + 1 end
    local age = count > 0 and PriceAge() or 0
    Print(count == 0 and "No usual prices on this PC yet. They arrive with the uploader; type /reload after that."
      or format("Usual prices on tooltips are %s: %d items, %d h old%s.", state, count, floor(age / 3600),
        age > GUIDE_MAX_AGE and " (too old to show: let the uploader run, then /reload)" or ""))
  elseif cmd == "trades" then
    Switch("trackTrades", rest)
    ShowTrades()
  elseif cmd == "max" then
    local n = tonumber(rest)
    if n and n >= 1 then
      db.settings.maxSnapshots = floor(n)
      Print(format("Will keep at most %d snapshots (oldest are dropped first).", db.settings.maxSnapshots))
    else
      Print("Usage: /ahs max <number>")
    end
  elseif cmd == "cancel" then
    if scan or requestedAt then
      AbortScan("Snapshot cancelled.")
    else
      Print("Nothing to cancel.")
    end
  elseif cmd == "clear" then
    if rest == "yes" then
      local n = #db.snapshots
      db.snapshots = {}
      Print(format("Deleted %d stored snapshots. Import them with the analyzer first!", n))
    else
      Print(format("This deletes all %d stored snapshots. Type /ahs clear yes to confirm.", #db.snapshots))
    end
  else
    Print("Commands: /ahs status | scan | cancel | auto [on|off] | repeat [on|off] | trades [on|off] | buys [on|off] | prices [on|off] | overview [on|off|reset] | welcome [on|off] | max <n> | clear")
  end
end
