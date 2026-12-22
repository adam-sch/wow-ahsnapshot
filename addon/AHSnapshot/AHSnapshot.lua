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
--   buyList      (default on)  after a scan, show what is at or under     /ahs buys on|off
--                              your plan's buy limits (see AHSnapshotPlanData below)
--   overview     (default on)  the panel beside the auction house            /ahs overview on|off|reset
--   prices       (default on)  usual buy and sell prices on item tooltips  /ahs prices on|off
--   trackTrades  (default on)  record your own auction house trades        /ahs trades on|off
--   maxSnapshots (default 30)  snapshots kept in the game file             /ahs max <n>
--
-- Data lives in the SavedVariable AHSnapshotDB, which WoW writes to
--   WTF\Account\<ACCOUNT>\SavedVariables\AHSnapshot.lua
-- on logout or /reload. The analyzer imports that file.
--
-- AHSnapshotDB = {
--   version   = 3,
--   settings  = { autoScan = true, repeatScan = true, trackTrades = true, maxSnapshots = 30 },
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
-- }
-- PACKED (since 0.7.0): the table is stored as a few long strings, { "key=value;key=value;...", ... },
-- because the game's Lua cannot load a file with more than 262,144 different values. It then starts
-- with an empty table and overwrites the file on the next save, so every scan in it is lost. Stored
-- as plain tables, 13 to 15 scans were enough. InitDB packs the scans older versions saved.
--
-- AHSnapshotPlanData (PlanData.lua, since 0.9.0) is written by the analyzer, not by the game:
--   { made = <epoch>, seen = <epoch of the newest trade it knows>, free = { all, weekly, quick, timed = <copper> },
--     items = { [itemID] = { limit = <copper per unit>, units = N, list = <copper or nil>,
--     usual = <3-day price>, hours = <listing time>, when = <epoch to list from, or nil>, pot = "timed", "weekly" or "quick", from = <epoch or nil>, to = <epoch or nil> } } }
-- free is the gold left for each kind of purchase; the list never adds up to more.
-- from/to: the item is only worth buying in that window. The addon never buys anything.
-- Since 0.9.4 also: guide = { [itemID] = { buy, sell, week, sure, sold, gain } }, copper per unit, for items whose price
-- can be trusted: what it often dips to, what a listing usually gets, and what it reaches about once a week
-- (0 = not known). sure is how far the prices can be trusted: 3 high, 2 medium, 1 low. sold = units an
-- auction house sells in a day. gain = % left after fees when bought and sold at them, 0 when that is not worth it or not known. own = { [itemID] = { n, cost, lost, target, hours, from, to } } is what the player held
-- when the plan was made: units not listed, copper paid and deposits lost per unit, the price to wait for, and for a plan item its next
-- listing time. sched = { { from, to, "Buy" or "List", "names" } } is what to be back for. known = { ["<epoch>|<itemID>"] = true }
-- lists the purchases the plan counts. cheap = { [itemID] = { buy, sell, usual, units } } are the items that may
-- be called cheap; the others in db.trades were made since, or never uploaded.
--
-- itemKey is "itemID", or "itemID:<suffix>" for random-suffix gear, e.g. "15216:of the Bear".
--
-- auctions counts the auctions read, with or without a buyout; noBuyout counts the bid-only
-- ones among them. pendingNoInfo (since 0.5.0) counts auctions whose data (stack size and
-- prices) still had not arrived when the wait for item info ran out; they are in neither count.
-- closedAfter (since 0.5.0) is how many seconds into processing the auction house window was
-- closed; absent when it stayed open. A snapshot is discarded instead of saved when more than
-- MAX_MISSING_RATIO of the auctions are unreadable or more than MAX_NO_BUYOUT_RATIO are bid-only.
--
-- items[key].v (since 0.5.0) is the vendor sell price of one unit in copper, from the 11th
-- value of GetItemInfo. It is only a number in the item's data: some items have one although no
-- vendor buys them (Blinding Powder does), so never treat it as money you can get. It belongs to the item ID, so every suffix of an item gets the same
-- value. 0 means vendors pay nothing for it; the field is absent while it is unknown.
--
-- snapshot.listings (since 0.5.0) holds every auction of a thin single-unit item: an item key
-- whose auctions with a buyout all have quantity 1, number at most LISTING_MAX_AUCTIONS (6),
-- and include at least one at LISTING_MIN_BUYOUT (50 silver) or more, so a key stays listed
-- when a cheap auction appears next to dearer ones. Each auction is "buyout:band", buyout
-- in copper, cheapest first. band is the auction's time left (Enum.AuctionHouseTimeLeftBand):
-- 0 under 30 min, 1 30 min-2 h, 2 2-12 h, 3 over 12 h; empty when the client did not report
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

local ADDON_NAME = ...

local DB_VERSION         = 3
local REPLICATE_COOLDOWN = 15 * 60 -- server allows one full scan per account per 15 minutes
local AUTO_SCAN_DELAY    = 2       -- seconds after opening the AH (lets other addons go first)
local REPEAT_MARGIN      = 5       -- seconds past the cooldown before a repeat scan, for clock skew
local BATCH_SIZE         = 500     -- auctions read per frame
local SUMMARY_BATCH      = 300     -- items summarized per frame
local RETRY_INTERVAL     = 0.5     -- seconds between retries for items whose data isn't cached yet
local ITEM_WAIT          = 30      -- seconds to wait for item info, then record the rest by item ID only
                                   -- (auctions that still have no price by then are counted as pendingNoInfo)
local REREQUEST_EVERY    = 4       -- re-ask the server for item data every N retries
local REQUEST_TIMEOUT    = 90
local SCAN_TIMEOUT       = 180     -- give up on a snapshot that hasn't finished in this many seconds
local DUPLICATE_WINDOW   = 10 * 60 -- ignore repeated replicate events for the same scan
local MAX_MISSING_RATIO  = 0.05    -- discard the snapshot if more than 5% of auctions were unreadable
local MAX_NO_BUYOUT_RATIO = 0.05   -- or bid-only (normal scans have a few dozen in 270,000 auctions)
-- Individual listings are recorded for item keys whose auctions all hold one unit, number at most
-- LISTING_MAX_AUCTIONS, and have a most expensive buyout of at least LISTING_MIN_BUYOUT copper.
local LISTING_MAX_AUCTIONS = 6
local LISTING_MIN_BUYOUT   = 5000  -- 50 silver

local PACK_CHUNK = 50000           -- characters per string of a packed table, see PACKED above
local MAX_TRADES = 2000            -- own trades kept in the game file

-- Enum.AuctionHouseTimeLeftBand values as stored in a listing; anything else is recorded as unknown.
local BAND_TEXT = { [0] = "0", [1] = "1", [2] = "2", [3] = "3" }

local DEFAULTS = { autoScan = true, repeatScan = true, trackTrades = true, buyList = true, prices = true, overview = true, maxSnapshots = 30 }
local CRASH = 0.70               -- under this share of its 3-day price, an item is not called a buy
local PLAN_MAX_AGE = 36 * 3600 -- an older plan gives no advice: its limits follow the last days
local GUIDE_MAX_AGE = 72 * 3600         -- usual prices move slowly: shown longer, with their age

local db
local ahOpen = false
local ahLocation          -- where the AH was opened (zone, map, auctioneer, which house)
local scan                -- state of the snapshot being processed, or nil
local requestedAt         -- GetTime() of our pending ReplicateItems() call
local requestQuiet        -- the pending call is a repeat scan: report only the result
local repeatAt            -- GetTime() when the pending repeat-scan timer fires, or nil
local lastProcessedAt     -- GetTime() when we last started processing replicate data
local button

local floor, ceil, max, format = math.floor, math.ceil, math.max, string.format

local function Print(msg)
  print("|cff33ff99AHSnapshot|r: " .. msg)
end

local function Round(x)
  return floor(x + 0.5)
end

local function Silver(copper)
  copper = floor(copper)
  local g, s, c = floor(copper / 10000), floor(copper % 10000 / 100), copper % 100
  return (g > 0 and g .. "g " or "") .. s .. "s " .. c .. "c"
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

local function When(t)           -- on the player's own clock
  return date(date("%x", t) == date("%x", GetServerTime()) and "%H:%M" or "%a %H:%M", t)
end

local function FormatDuration(seconds)
  seconds = max(0, floor(seconds))
  return format("%d:%02d", floor(seconds / 60), seconds % 60)
end

local ShowBuys       -- defined with the UI below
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
  for _, snapshot in ipairs(db.snapshots) do
    for _, field in ipairs({ "items", "listings" }) do
      local map = snapshot[field]
      if type(map) == "table" and next(map) ~= nil and map[1] == nil then snapshot[field] = Pack(map) end
    end
  end
  db.trades = db.trades or {}
  db.tradeSeq = db.tradeSeq or 0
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

local function BaseName(itemID)
  local base = baseNames[itemID]
  if base == nil then
    local sellPrice, _
    -- the vendor sell price is GetItemInfo's 11th value
    if C_Item and C_Item.GetItemInfo then
      base, _, _, _, _, _, _, _, _, _, sellPrice = C_Item.GetItemInfo(itemID)
    elseif GetItemInfo then
      base, _, _, _, _, _, _, _, _, _, sellPrice = GetItemInfo(itemID)
    end
    if base then
      baseNames[itemID] = base
      if type(sellPrice) == "number" and sellPrice >= 0 then vendorPrices[itemID] = sellPrice end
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
-- Buy list
---------------------------------------------------------------------------

-- The plan and the usual prices come from the Alliance's auction house: on a Horde character they are not shown.
local function OwnPrices()
  return not UnitFactionGroup or UnitFactionGroup("player") == "Alliance"
end

local function PlanFresh()
  local data = AHSnapshotPlanData
  return type(data) == "table" and GetServerTime() - (tonumber(data.made) or 0) <= PLAN_MAX_AGE and OwnPrices()
end

-- The plan's entry for an item, or nil when there is none or the plan is too old to follow.
local function PlanFor(itemID)
  local data = AHSnapshotPlanData
  if not PlanFresh() or type(data.items) ~= "table" then return nil end
  local plan = data.items[itemID]
  return type(plan) == "table" and plan or nil
end

-- The usual prices of an item and their age in seconds, or nil when unknown or too old.
local function GuideFor(itemID)
  local data = AHSnapshotPlanData
  if type(data) ~= "table" or type(data.guide) ~= "table" then return nil end
  local age = GetServerTime() - (tonumber(data.made) or 0)
  local guide = data.guide[itemID]
  if age > GUIDE_MAX_AGE or not OwnPrices() or type(guide) ~= "table" then return nil end
  return guide, age
end

-- What you bought that the plan does not know of yet: units and copper by item ID, and copper spent in all.
local function UnseenBuys()
  local units, spent, paid = {}, 0, {}
  local data = type(AHSnapshotPlanData) == "table" and AHSnapshotPlanData or {}
  local known = type(data.known) == "table" and data.known
  local since = GetServerTime() - 7 * 86400
  if not known then since = max(tonumber(data.seen) or 0, since) end       -- a file of an older analyzer
  for i = #db.trades, 1, -1 do
    local t, kind, item, quantity, amount = db.trades[i]:match("^%d+|(%d+)|(%a)|([^|]*)|(%d+)|(%d*)")
    if t and tonumber(t) <= since then break end
    if kind == "B" and not (known and known[t .. "|" .. item]) then
      units[item] = (units[item] or 0) + tonumber(quantity)
      paid[item] = (paid[item] or 0) + (tonumber(amount) or 0)
      spent = spent + (tonumber(amount) or 0)
    end
  end
  return units, spent, paid
end

-- The price a listing has to beat: where the units on sale add up to a twentieth of a day's sales. The single
-- cheapest listing misleads, one unit often stands far below the rest.
local function Going(bucket, sold)
  local offers, need, run = {}, max(1, (tonumber(sold) or 0) * 0.05), 0
  for i = 1, #bucket, 2 do offers[#offers + 1] = { bucket[i], bucket[i + 1] } end
  table.sort(offers, function(a, b) return a[1] < b[1] end)
  for _, offer in ipairs(offers) do
    run = run + offer[2]
    if run >= need then return offer[1] end
  end
  return offers[#offers] and offers[#offers][1]
end

-- An item of the guide's test list that is cheap enough now: { limit, sell, units at or under the limit }, or nil.
-- The average of the cheapest 15% has to be under the limit, not one odd listing, and nothing may be so cheap
-- that the price itself has broken.
local function CheapOffer(itemID, bucket)
  local cheap = type(AHSnapshotPlanData) == "table" and type(AHSnapshotPlanData.cheap) == "table" and AHSnapshotPlanData.cheap[itemID]
  if type(cheap) ~= "table" or not PlanFresh() then return nil end
  local offers, total, units = {}, 0, 0
  for i = 1, #bucket, 2 do
    offers[#offers + 1] = { bucket[i], bucket[i + 1] }
    total = total + bucket[i + 1]
    if bucket[i] <= cheap[1] then units = units + bucket[i + 1] end
  end
  table.sort(offers, function(a, b) return a[1] < b[1] end)
  if units == 0 or offers[1][1] < cheap[3] * CRASH then return nil end
  local need, left, sum = max(1, total * 0.15), 0, 0
  for _, offer in ipairs(offers) do
    local take = math.min(offer[2], need - left)
    left, sum = left + take, sum + take * offer[1]
    if left >= need then break end
  end
  if sum / left > cheap[1] then return nil end
  return { limit = cheap[1], sell = cheap[2], units = math.min(units, cheap[4]) }
end

-- What the market offers at or under the plan's limit: { key, units, cheapest, plan }, or nil.
local function PlanOffer(key, bucket)
  local itemID = tonumber(key)            -- plain items only: the plan holds no random suffixes
  local plan = itemID and PlanFor(itemID)
  if not plan or not plan.limit or plan.limit <= 0 then return nil end
  local now = GetServerTime()
  if (plan.from and now < plan.from) or (plan.to and now >= plan.to) then return nil end
  local units, broken, cheapest = 0, 0, nil
  local floorPrice = (tonumber(plan.usual) or 0) * CRASH
  for i = 1, #bucket, 2 do
    if bucket[i] <= plan.limit then
      units = units + bucket[i + 1]
      if bucket[i] < floorPrice then broken = broken + bucket[i + 1] end
      if not cheapest or bucket[i] < cheapest then cheapest = bucket[i] end
    end
  end
  if units == 0 then return nil end
  -- a few odd listings are a bargain; when most of the offer is that cheap, the price itself has broken
  return { key = key, units = units, cheapest = cheapest, plan = plan, broken = broken * 2 > units }
end

-- Share the plan's free gold over the offers, the furthest under their limits first. Returns the ones
-- worth buying, each with `wanted` units; together they cost no more than the gold the plan has free.
local function ShareGold(offers)
  local list = {}
  for _, offer in pairs(offers) do
    if not offer.broken then list[#list + 1] = offer end
  end
  if #list == 0 then return list end
  local bought, spent = UnseenBuys()
  local free = type(AHSnapshotPlanData.free) == "table" and AHSnapshotPlanData.free or {}
  local all = math.min((tonumber(free.all) or 0) - spent, GetMoney and GetMoney() or math.huge)
  local weekly = (tonumber(free.weekly) or 0) - spent
  local pots = { quick = (tonumber(free.quick) or 0) - spent, weekly = weekly, timed = (tonumber(free.timed) or 0) - spent }
  table.sort(list, function(a, b)
    local ra, rb = a.cheapest / a.plan.limit, b.cheapest / b.plan.limit
    if ra ~= rb then return ra < rb end
    return a.key < b.key
  end)
  local out = {}
  for _, offer in ipairs(list) do
    local plan = offer.plan
    local pot = pots[plan.pot] and plan.pot or "quick"
    local purse = math.min(all, pots[pot])
    offer.wanted = math.min(offer.units, (plan.units or 0) - (bought[offer.key] or 0), floor(purse / plan.limit))
    if offer.wanted > 0 then
      all = all - offer.wanted * plan.limit
      pots[pot] = pots[pot] - offer.wanted * plan.limit
      out[#out + 1] = offer
    end
  end
  return out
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
  if unreadable > state.total * MAX_MISSING_RATIO then
    Finish(nil, format("Discarded this snapshot: %d of %d auctions could not be read (%d had no data after %ds). %s",
      unreadable, state.total, state.noInfo, ITEM_WAIT, IncompleteReason(state)))
    return
  end
  if state.noBuyout > state.total * MAX_NO_BUYOUT_RATIO then
    Finish(nil, format("Discarded this snapshot: %d of %d auctions came without a buyout price. %s",
      state.noBuyout, state.total, IncompleteReason(state)))
    return
  end

  state.phase = "saving"
  UpdateButton()
  local out, listings, count, index = {}, {}, 0, 1
  local offers, going, cheap = {}, {}, {}
  local function Step()
    if scan ~= state then return end
    local last = math.min(index + SUMMARY_BATCH - 1, #state.keys)
    for i = index, last do
      local key = state.keys[i]
      local bucket = state.buckets[key]
      out[key] = Summarize(bucket)
      listings[key] = EncodeListings(bucket, state.bands[key])
      local alliance = state.location.house == "Alliance"      -- the only house the limits and usual prices are for
      local fine, offer = pcall(PlanOffer, key, bucket)      -- a damaged plan file must not cost the scan
      if fine and alliance then offers[key] = offer end
      local itemID = alliance and tonumber(key)
      local guide = itemID and GuideFor(itemID)
      if guide then
        going[itemID] = Going(bucket, guide[5])
        local okay, offer = pcall(CheapOffer, itemID, bucket)
        if okay then cheap[itemID] = offer end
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
    local buys = {}          -- kept for after a /reload, when the next scan may be a quarter of an hour away
    for itemKey, offer in pairs(offers) do buys[itemKey] = { offer.units, offer.cheapest, offer.broken } end
    if loc.house == "Alliance" then db.live = { buys = buys, t = state.serverTime, house = loc.house, going = going, cheap = cheap } end
    local shown, problem = pcall(ShowBuys, offers)   -- the scan is saved already; never undo that
    if not shown then Print("Could not show the buy list: " .. tostring(problem)) end
  end
  Step()
end

-- Re-check auctions whose item data wasn't cached yet, a batch per frame.
-- After ITEM_WAIT seconds, record whatever is left that has a price using just the
-- item ID (prices are still right; only the name and random suffix may be missing).
-- An auction that still has neither its data nor a buyout by then is unreadable, not
-- bid-only: it is counted in noInfo and kept out of the auction and price counts.
local function RetryPending(state, attempt)
  if scan ~= state then return end
  local final = GetTime() - state.loadingSince >= ITEM_WAIT
  local rerequest = attempt % REREQUEST_EVERY == 0
  local pending, stillPending, requested = state.pending, {}, {}
  local i = 1

  local function Step()
    if scan ~= state then return end
    local last = math.min(i + BATCH_SIZE - 1, #pending)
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
      After(RETRY_INTERVAL, function() RetryPending(state, attempt + 1) end)
    end
  end
  Step()
end

local function ProcessBatch(state)
  if scan ~= state then return end
  local last = math.min(state.nextIndex + BATCH_SIZE, state.total) - 1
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
    After(RETRY_INTERVAL, function() RetryPending(state, 1) end)
  else
    Finalize(state)
  end
end

local function OnReplicateData()
  if scan then return end
  if lastProcessedAt and GetTime() - lastProcessedAt < DUPLICATE_WINDOW then return end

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
    noInfo     = 0,   -- entries whose data never arrived (no stack size, or no buyout after ITEM_WAIT)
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
  After(SCAN_TIMEOUT, function()
    if scan == state then
      AbortScan(format("Snapshot timed out after %d seconds while %s; abandoned.",
        SCAN_TIMEOUT, ScanProgressText(state)))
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

  C_Timer.After(REQUEST_TIMEOUT, function()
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

local commodityQuote        -- { unit, total } the server last quoted for the purchase in progress
local pendingCommodity      -- { item, quantity, total } confirmed, waiting for the result
local pendingBids = {}      -- auctionID -> { item, quantity, total } of buyouts waiting for the result
local pendingPost           -- { item, quantity, price, duration } waiting for the auction to appear
local inbox = {}            -- mail index -> sale { item, quantity, gross, cut, sig } still holding its money
local lastTake              -- the last sale recorded from the mail, to skip a repeated take

local function AddTrade(kind, item, quantity, amount, extra)
  db.tradeSeq = db.tradeSeq + 1
  db.trades[#db.trades + 1] = format("%d|%d|%s|%s|%d|%s|%s", db.tradeSeq, GetServerTime(), kind, item,
    quantity, amount and format("%.0f", amount) or "", extra and format("%.0f", extra) or "")
  while #db.trades > MAX_TRADES do table.remove(db.trades, 1) end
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
  pendingPost = { item = LinkKey(itemID, link), quantity = quantity or 1, price = price, duration = duration }
end

local function EqualSales(sig)
  local n = 0
  for _, sale in pairs(inbox) do
    if sale.sig == sig then n = n + 1 end
  end
  return n
end

local function SameTake(index)
  local sale = inbox[index]
  return sale and lastTake and lastTake.index == index and lastTake.sig == sale.sig
    and lastTake.equal == EqualSales(sale.sig)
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
  -- the last sale taken is gone from its place, so an equal mail there later is a new sale
  if lastTake and not SameTake(lastTake.index) then lastTake = nil end
end

-- Taking a mail's money: record the sale once. A take can be asked for twice while the server is
-- busy; it is the same sale if neither the mail's place nor the number of equal mails changed.
local function OnTakeMoney(index)
  local sale = inbox[index]
  if not sale or SameTake(index) then return end
  lastTake = { index = index, sig = sale.sig, equal = EqualSales(sale.sig) }
  AddTrade("S", sale.item, sale.quantity, sale.gross, sale.cut)
end

local function HookTrades()
  if not hooksecurefunc then return end
  local function Hook(name, fn)
    if C_AuctionHouse[name] then hooksecurefunc(C_AuctionHouse, name, Guard(fn)) end
  end
  Hook("StartCommoditiesPurchase", function() commodityQuote = nil end)
  Hook("ConfirmCommoditiesPurchase", function(itemID, quantity)
    pendingCommodity = { item = tostring(itemID), quantity = quantity, total = commodityQuote and commodityQuote.total }
  end)
  Hook("PlaceBid", function(auctionID, amount)
    local info = C_AuctionHouse.GetAuctionInfoByID and C_AuctionHouse.GetAuctionInfoByID(auctionID)
    local itemID = info and info.itemKey and info.itemKey.itemID
    if itemID then
      pendingBids[auctionID] = { item = LinkKey(itemID, info.itemLink), quantity = info.quantity or 1, total = amount }
    end
  end)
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
  COMMODITY_PRICE_UPDATED = function(unit, total) commodityQuote = { unit = unit, total = total } end,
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
  AUCTION_HOUSE_AUCTION_CREATED = function()
    local p = pendingPost
    pendingPost = nil
    if p then AddTrade("P", p.item, p.quantity, p.price, p.duration) end
  end,
  MAIL_INBOX_UPDATE = ReadInbox,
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

-- Buy list panel, to the right of the auction house window.
local function SearchFor(name)
  -- as if you had typed the name yourself; the layout can differ between clients
  pcall(function()
    AuctionHouseFrame:SetDisplayMode(AuctionHouseFrameDisplayMode.Buy)
    AuctionHouseFrame.SearchBar:SetSearchText(name)
    AuctionHouseFrame.SearchBar:StartSearch()
  end)
end

local function ItemName(key)
  local entry = db.items[key]
  return entry and entry.n or tonumber(key) and BaseName(tonumber(key)) or ("item " .. key)
end

-- Report what is worth buying after a scan in chat, and hand it to the overview.
function ShowBuys(offers)
  Overview.offers = offers
  if db.settings.buyList then
    local list = ShareGold(offers)
    for i, offer in ipairs(list) do
      local plan = offer.plan
      local tail = plan.list and format("list at %s for %d h%s", Silver(plan.list), plan.hours or 24,
        type(plan.when) == "number" and " from " .. When(plan.when) or "") or "keep it for now"
      if i <= 5 then
        Print(format("|cff66dd66BUY|r %s: up to %d at %s or less (cheapest %s), then %s.",
          ItemName(offer.key), offer.wanted, Silver(plan.limit), Silver(offer.cheapest), tail))
      end
    end
    for _, offer in pairs(offers) do
      if offer.broken then
        Print(format("|cffffd100CHECK FIRST|r %s fell to %s (usual %s). Find out why before buying: a hotfix, a bug?",
          ItemName(offer.key), Silver(offer.cheapest), Silver(offer.plan.usual)))
      end
    end
    if #list > 5 then Print(format("...and %d more in the overview.", #list - 5)) end
  end
  Overview.Refresh()
end

local SURE = { { "low", 1, 0.5, 0.25 }, { "medium", 1, 0.82, 0 }, { "high", 0.4, 0.87, 0.4 } }

-- The usual prices of an item, one line each, and how far they can be trusted.
local function AddGuideLines(tooltip, itemID)
  if not (db and db.settings.prices and itemID and tooltip.AddDoubleLine) then return end
  local guide, age = GuideFor(itemID)
  if not guide then return end
  local rows = { { "Buy at", guide[1] }, { "Sell at", guide[2] }, { "Ideal weekly sell", guide[3] } }
  local sure = SURE[guide[4]] or SURE[1]
  local head = false
  for _, row in ipairs(rows) do
    local price = tonumber(row[2]) or 0
    if price > 0 then
      if not head then
        head = true
        tooltip:AddDoubleLine("AH prices" .. (age > 12 * 3600 and format(" (%d h old)", floor(age / 3600)) or ""),
          "confidence: " .. sure[1], 0.4, 0.87, 0.4, sure[2], sure[3], sure[4])
      end
      tooltip:AddDoubleLine("  " .. row[1], Coin(price), 0.8, 0.8, 0.8, 1, 1, 1)
    end
  end
  local seen = type(db.live) == "table" and type(db.live.going) == "table" and db.live.going[itemID]
  if head and seen and GetServerTime() - db.live.t < 24 * 3600 then
    tooltip:AddDoubleLine("  On sale at " .. When(db.live.t), Coin(seen), 0.65, 0.65, 0.65, 0.65, 0.65, 0.65)
  end
  if head and seen and GetServerTime() - db.live.t < 24 * 3600
    and (guide[2] > 0 and seen > guide[2] * 1.5 or guide[1] > 0 and seen < guide[1] * 0.67) then
    tooltip:AddLine("  The price has moved: these may no longer hold", 1, 0.5, 0.25)
  end
  local gain = tonumber(guide[6])
  if head and gain then
    tooltip:AddLine(gain > 0 and format("  Reselling: about +%d%% after fees", gain) or "  No resale profit to count on", 0.65, 0.65, 0.65)
  end
end

-- One line on item tooltips: the plan's limit and list price.
local function AddTooltipLine(tooltip, itemID)
  local plan = db and db.settings.buyList and itemID and PlanFor(itemID)
  if not plan or not tooltip.AddLine then return end
  local parts, now = {}, GetServerTime()
  if plan.limit and not (plan.to and now >= plan.to) then
    parts[#parts + 1] = "buy at " .. Coin(plan.limit) .. " or less" .. (plan.from and now < plan.from and " from " .. When(plan.from) or "")
  end
  local own = type(AHSnapshotPlanData.own) == "table" and AHSnapshotPlanData.own[itemID]
  if type(own) == "table" and own.target then
    parts[#parts + 1] = (own.cost and "yours cost " .. Coin(own.cost) .. ", " or "") .. "sell at " .. Coin(own.target) .. " or more"
  elseif plan.list then
    parts[#parts + 1] = "list at " .. Coin(plan.list)
  end
  if #parts > 0 then tooltip:AddLine("AH plan: " .. table.concat(parts, ", "), 0.4, 0.87, 0.4) end
end

local function HookTooltips()
  if TooltipDataProcessor and TooltipDataProcessor.AddTooltipPostCall and Enum and Enum.TooltipDataType then
    TooltipDataProcessor.AddTooltipPostCall(Enum.TooltipDataType.Item, function(tooltip, data)
      pcall(AddTooltipLine, tooltip, data and data.id)
      pcall(AddGuideLines, tooltip, data and data.id)
    end)
  end
end

---------------------------------------------------------------------------
-- Overview: what to list, buy and wait for, beside the auction house
---------------------------------------------------------------------------
-- Shows information only. Everything in it can be missing (an old client, no plan file, no scan yet), so
-- a problem here is reported once and never reaches the scan or the game's own window.
do
  local ROWS, ROW_H, WIDTH = 26, 15, 340
  local LIVE = 30 * 60            -- a scan this young gives list prices; an older one only reminds
  local HOURS = { 2, 8, 24 }      -- by the duration code of a post
  local RATE = { 0.05, 0.20, 0.60 }   -- deposit as a share of the vendor price, when the game does not tell
  local CUT = 0.95                -- what is left of a sale
  local DEPOSIT_SHARE = 0.25      -- of the profit, at most, for the deposit
  local MIN_PROFIT = 5000         -- a listing that makes less is not worth a row
  local TOP = 1.3                 -- times the usual selling price: above it, listings were rarely sold in the test
  local CHEAP_MAX, CHEAP_GAIN = 200000, 10000     -- at most 20 g on one, and at least 1 g to gain
  local SLOT_CRASH = 0.6          -- the market under this share of the plan's price: don't list, its jump won't reach it
  local panel, waiting, complained

  -- Sums: to the silver, once there is any.
  local function Sum(copper)
    return Coin(math.abs(copper) >= 100 and floor(copper / 100 + 0.5) * 100 or copper)
  end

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

  -- Your posts that still run, by the recorded trades: units and prices by item ID, how many, the first to end.
  -- Sales show up here only when you take their mail.
  local function Posts(now)
    local units, prices, count, first = {}, {}, 0, nil
    local today, midnight = 0, now - (tonumber(date("%H", now)) * 3600 + tonumber(date("%M", now)) * 60)
    for i = #db.trades, 1, -1 do
      local t, kind, item, quantity, amount, extra = db.trades[i]:match("^%d+|(%d+)|(%a)|([^|]*)|(%d+)|(%d*)|(%d*)")
      t = tonumber(t)
      if t and t < now - 86400 then break end
      if t and kind == "P" then
        local ends, itemID = t + (HOURS[tonumber(extra)] or 24) * 3600, tonumber(item)
        if ends > now then
          count, first = count + 1, math.min(first or ends, ends)
          if itemID then
            units[itemID] = (units[itemID] or 0) + tonumber(quantity)
            prices[itemID] = prices[itemID] or {}
            prices[itemID][tonumber(amount) or 0] = true
          end
        end
      elseif t and kind == "S" and t >= midnight then
        today = today + (tonumber(amount) or 0) - (tonumber(extra) or 0)
      end
    end
    return { units = units, prices = prices, count = count, first = first, today = today }
  end

  -- The deposit for `units` of an item: the game's own figure where it gives one, else worked out.
  local function Deposit(itemID, code, units)
    local ok, fee = pcall(function() return C_AuctionHouse.CalculateCommodityDeposit(itemID, code, units) end)
    if ok and type(fee) == "number" and fee > 0 then return fee end
    return ceil((VendorPrice(itemID) or 0) * RATE[code] * units)
  end

  -- What to do with `count` units you can list: a row for LIST or WAIT, or nil. `going` is nil when none is on sale.
  local function Advise(itemID, count, going, now, own, guide, posts)
    local usual = guide and tonumber(guide[2]) or 0
    local target = own and tonumber(own.target) or usual
    if target <= 0 or not going and (not own or usual <= 0) then return nil end
    local cost = own and tonumber(own.cost)
    local paid = cost and cost + (tonumber(own.lost) or 0) or 0
    local slot = own and own.from and own.to and now >= own.from and now < own.to
    local row = { id = itemID, count = count, target = target, now = going, stake = count * max(paid, going or 0), own = own ~= nil,
      known = cost ~= nil, sure = guide and SURE[guide[4]] and SURE[guide[4]][1] }
    if going and (not slot and going < target or slot and going < target * SLOT_CRASH) then
      row.kind = "wait"
      return own and row or nil
    end
    local top = max(target, usual > 0 and floor(usual * TOP) or 0)            -- one absurd listing must not set the price
    local mine = going and posts.prices[itemID] and posts.prices[itemID][going]      -- don't undercut yourself
    row.price = going and max(slot and target or 0, mine and going or ceil(going) - 1) or top
    if top > 0 and row.price > top then row.price, row.capped = top, usual end
    if not own and row.price * CUT <= (VendorPrice(itemID) or 0) then return nil end
    local sold, up = guide and tonumber(guide[5]) or 0, posts.units[itemID] or 0
    row.why = "the deposit is too dear for this price"
    for code = 3, 1, -1 do
      if not slot or HOURS[code] == own.hours then
        -- no more than sell while it is up: the rest only costs deposits
        local units = sold > 0 and math.min(count, max(0, floor(max(1, sold * HOURS[code] / 24)) - up)) or count
        if units > 0 then
          local profit, fee = units * (row.price * CUT - paid), Deposit(itemID, code, units)
          if fee <= DEPOSIT_SHARE * profit then
            row.kind, row.hours, row.fee, row.units, row.profit, row.why = "list", HOURS[code], fee, units, profit, nil
            break
          end
        elseif up > 0 then
          row.why = "your listings cover what sells: wait for them"
        end
      end
    end
    if row.kind and row.profit >= MIN_PROFIT then return row end
    if row.kind then row.why = format("sells slowly: list %d at a time for %d h", row.units, row.hours) end
    row.kind = "wait"
    return own and row or nil
  end

  -- What you hold of an item, with the purchases the plan file does not know of yet.
  local function Holding(own, units, paid, guide)
    if not units then return own end
    own = own or {}
    local old = own.cost and max(0, tonumber(own.n) or 0) or 0
    local out = { n = (tonumber(own.n) or 0) + units, lost = own.lost, hours = own.hours, from = own.from, to = own.to }
    if paid and paid > 0 then out.cost = (old * (own.cost or 0) + paid) / (old + units) end
    local even = out.cost and ceil((out.cost * 1.05 + (tonumber(out.lost) or 0)) / CUT) or 0
    out.target = max(tonumber(own.target) or 0, even, guide and tonumber(guide[2]) or 0)
    return out
  end

  local GOLD, GREEN, GREY = { 1, 0.82, 0 }, { 0.4, 0.87, 0.4 }, { 0.65, 0.65, 0.65 }

  function Overview.Rows()
    local rows, now = {}, GetServerTime()
    local function Add(left, right, color, itemID) rows[#rows + 1] = { left = left, right = right or "", color = color, id = itemID } end
    local live = type(db.live) == "table" and type(db.live.going) == "table" and db.live or nil
    local age = live and now - live.t
    local wait = SecondsUntilReady()
    Add(live and (age < 86400 and "Scanned " .. When(live.t) or "Last scan over a day old") or "No scan yet",
      scan and "scanning now" or requestedAt and "waiting for the scan" or wait > 0 and "next " .. When(now + wait) or "scan allowed now", GREY)
    if ahLocation and ahLocation.house ~= "Alliance" then
      Add("These prices are for the Alliance house.", nil, GOLD)
      return rows
    end
    if HasNewMail and HasNewMail() then Add("MAIL is waiting: collect sales before you list", nil, GOLD) end

    local data, bags, posts = AHSnapshotPlanData, Bags(), Posts(now)
    local old = type(data) ~= "table" or type(data.guide) ~= "table" or now - (tonumber(data.made) or 0) > PLAN_MAX_AGE
    if old then
      Add("NO ADVICE: " .. (type(data) == "table" and data.made and format("the prices are %d h old.", floor((now - data.made) / 3600))
        or "no prices on this PC yet."), nil, GOLD)
      Add("Run the uploader, then type /reload.")
    else
      local list, hold, away, worth = {}, {}, {}, 0
      local fresh = live and age <= LIVE and live.house == ahLocation.house
      local bought, _, paid = UnseenBuys()
      local held = {}
      for itemID, own in pairs(type(data.own) == "table" and data.own or {}) do
        if type(own) == "table" then held[itemID] = own end
      end
      for item, units in pairs(bought) do
        local itemID = tonumber(item)
        if itemID then held[itemID] = Holding(held[itemID], units, paid[item], GuideFor(itemID)) end
      end
      for itemID, own in pairs(held) do
        if not bags[itemID] and (tonumber(own.n) or 0) > 0 then                  -- in the bank or the mail, or sold already
          local row = fresh and Advise(itemID, own.n, live.going[itemID], now, own, GuideFor(itemID), posts)
          if row and row.kind == "list" then away[#away + 1] = row end
        end
      end
      for itemID, count in pairs(bags) do
        local own, guide = held[itemID], GuideFor(itemID)
        if own or (guide and guide[4] == 3) then            -- without a purchase on record, only the surest prices
          local going = live and live.going[itemID]
          if going or fresh then
            local row = Advise(itemID, count, going, now, own, guide, posts)
            if row then table.insert(row.kind == "list" and list or hold, row) end
          end
        end
      end
      table.sort(list, function(a, b)
        if a.known ~= b.known then return a.known end
        return a.profit > b.profit
      end)
      table.sort(hold, function(a, b) return a.stake > b.stake end)
      if #list > 0 then
        for _, row in ipairs(list) do worth = worth + (row.known and row.profit or 0) end
        Add(fresh and "LIST NOW" or "LIST AFTER A NEW SCAN", fresh and worth > 0 and "up to +" .. Sum(worth) or nil, GREEN)
        for i = 1, math.min(#list, 3) do
          local row = list[i]
          Add(format("  %d %s", fresh and row.units or row.count, ItemName(tostring(row.id))),
            fresh and Coin(row.price) .. " each" or "was " .. Coin(row.now), nil, row.id)
          if fresh then
            Add(format("      %d h, %s after fees, deposit %s", row.hours, (row.known and "+" or "get ") .. Sum(row.profit), Sum(row.fee)), nil, GREY, row.id)
            if not row.now then Add("      none on sale now", nil, GREY, row.id)
            elseif row.capped then Add("      others ask more, but it usually sells at " .. Coin(row.capped), nil, GREY, row.id)
            elseif row.now < row.price then Add("      the market is at " .. Coin(row.now) .. " before its evening jump", nil, GREY, row.id) end
          end
        end
        if #list > 3 then Add(format("      and %d smaller ones", #list - 3), nil, GREY) end
      end
      if #away > 0 then
        Add("GOOD PRICE, BUT NOT IN YOUR BAGS", nil, GREEN)
        for i = 1, math.min(#away, 2) do
          Add("  " .. ItemName(tostring(away[i].id)) .. ": bank or mail?", Coin(away[i].price) .. " each", nil, away[i].id)
        end
      end

      if not Overview.offers and fresh and type(live.buys) == "table" then      -- after a /reload, against the new limits
        Overview.offers = {}
        for key, buy in pairs(live.buys) do
          local plan = PlanFor(tonumber(key))
          if plan and tonumber(plan.limit) and buy[2] <= plan.limit and not (plan.from and now < plan.from) and not (plan.to and now >= plan.to) then
            Overview.offers[key] = { key = key, units = buy[1], cheapest = buy[2], broken = buy[3], plan = plan }
          end
        end
      end
      -- shared out again each time, so what you just bought comes off
      local known = not db.settings.buyList or Overview.offers ~= nil
      local offers = fresh and db.settings.buyList and Overview.offers and ShareGold(Overview.offers) or {}
      if #offers > 0 then
        Add("BUY UP TO (a test)", "plan of " .. When(data.made), GREEN)
        for i = 1, math.min(#offers, 4) do
          local offer = offers[i]
          local plan = offer.plan
          Add(format("  %d %s", offer.wanted, ItemName(offer.key)), Coin(plan.limit) .. " each or less", nil, tonumber(offer.key))
          if plan.list then
            Add(format("      list at %s for %d h%s", Coin(plan.list), plan.hours or 24, type(plan.when) == "number" and ", " .. When(plan.when) or ""), nil, GREY, tonumber(offer.key))
          end
        end
      end

      -- a test of its own: things outside the plan that are at a price they usually bounce back from
      local recent = {}
      for i = #db.trades, 1, -1 do
        local t, kind, item = db.trades[i]:match("^%d+|(%d+)|(%a)|([^|]*)")
        if t and tonumber(t) < now - 48 * 3600 then break end
        if kind == "B" then recent[tonumber(item) or 0] = true end
      end
      local _, spent = UnseenBuys()
      local purse = math.min((type(data.free) == "table" and tonumber(data.free.all) or 0) - spent, GetMoney and GetMoney() or math.huge)
      for _, offer in ipairs(offers) do purse = purse - offer.wanted * offer.plan.limit end
      local cheap = {}
      for itemID, offer in pairs(fresh and db.settings.buyList and type(live.cheap) == "table" and live.cheap or {}) do
        local planned = type(data.items) == "table" and data.items[itemID]
        local units = math.min(offer.units, floor(CHEAP_MAX / offer.limit))
        local gain = units * (offer.sell * CUT - offer.limit) - Deposit(itemID, 3, math.max(units, 1))
        if not recent[itemID] and not (type(planned) == "table" and planned.limit) and gain >= CHEAP_GAIN then
          cheap[#cheap + 1] = { id = itemID, units = units, gain = gain, offer = offer }
        end
      end
      table.sort(cheap, function(a, b) return a.gain > b.gain end)
      local headed
      for i = 1, math.min(#cheap, 3) do
        local row = cheap[i]
        if row.units * row.offer.limit <= purse then
          if not headed then Add("CHEAP NOW (a test: about 1 in 4 lost)", nil, GREEN) end
          headed = true
          purse = purse - row.units * row.offer.limit
          Add(format("  %d %s", row.units, ItemName(tostring(row.id))), Coin(row.offer.limit) .. " each or less", nil, row.id)
          Add(format("      list at %s for 24 h, up to +%s", Coin(row.offer.sell), Sum(row.gain)), nil, GREY, row.id)
        end
      end

      -- plan items in their buying hours that are still too dear: what to watch for
      local dear = {}
      for itemID, plan in pairs(fresh and db.settings.buyList and type(data.items) == "table" and data.items or {}) do
        local price = live.going[itemID]
        if type(plan) == "table" and plan.limit and plan.from and plan.to and now >= plan.from and now < plan.to
          and price and price > plan.limit then
          dear[#dear + 1] = { id = itemID, limit = plan.limit, now = price }
        end
      end
      table.sort(dear, function(a, b) return a.now / a.limit < b.now / b.limit end)
      if #dear > 0 then
        Add("BUY ONLY IF IT DROPS", nil, GREEN)
        for i = 1, math.min(#dear, 3) do
          Add("  " .. ItemName(tostring(dear[i].id)), format("to %s, now %s", Coin(dear[i].limit), Coin(dear[i].now)), nil, dear[i].id)
        end
      end

      if #hold > 0 then
        local stake = 0
        for _, row in ipairs(hold) do stake = stake + row.stake end
        Add("WAIT FOR A BETTER PRICE", Sum(stake) .. " tied up", GOLD)
        for i = 1, math.min(#hold, 3) do
          local row = hold[i]
          Add(format("  %d %s", row.count, ItemName(tostring(row.id))), (row.why and "at " .. Coin(row.price) or "until " .. Coin(row.target)), nil, row.id)
          Add("      " .. (row.why or (fresh and "now " or "was ") .. Coin(row.now or 0) .. (row.sure and ", confidence " .. row.sure or "")), nil, GREY, row.id)
        end
      end
      if #hold > 3 then Add(format("      and %d more", #hold - 3), nil, GREY) end
      if #list == 0 and #offers == 0 and not headed then
        Add(fresh and (known and "Nothing to list or buy right now." or "Nothing to list. Buys show after the next scan.") or live and "Scan first: the prices here are too old." or "Prices to act on come with the scan.", nil, GREEN)
      end
      local shown = 0
      for _, event in ipairs(type(data.sched) == "table" and data.sched or {}) do
        if type(event) == "table" and event[1] > now and shown < 2 then
          shown = shown + 1
          local names, n = tostring(event[4]), select(2, tostring(event[4]):gsub(", ", ""))
          Add(format("%s  %s", When(event[1]), event[3]), n >= 2 and format("%d items", n + 1) or names, GREY)
        end
      end
    end
    local under = {}
    for itemID, prices in pairs(live and age <= LIVE and live.house == (ahLocation and ahLocation.house) and posts.prices or {}) do
      for price in pairs(prices) do
        if live.going[itemID] and live.going[itemID] < price then under[#under + 1] = { id = itemID, price = price, now = live.going[itemID] } end
      end
    end
    table.sort(under, function(a, b) return a.price > b.price end)
    for i = 1, math.min(#under, 2) do
      Add("Undercut: your " .. ItemName(tostring(under[i].id)), format("%s, now %s", Coin(under[i].price), Coin(under[i].now)), GREY, under[i].id)
    end
    if posts.count > 0 then Add(format("Your listings: %d still up", posts.count), "first ends " .. When(posts.first), GREY) end
    if posts.today > 0 then Add("Sold today, after the cut", Sum(posts.today), GREY) end
    return rows
  end

  local function Draw()
    local rows = Overview.Rows()
    for i, line in ipairs(panel.lines) do
      local row = rows[i]
      line.itemID = row and row.id
      line.left:SetText(row and row.left or "")
      line.right:SetText(row and row.right or "")
      if row then
        local c = row.color or { 1, 1, 1 }
        line.left:SetTextColor(c[1], c[2], c[3])
        line.right:SetTextColor(c[1], c[2], c[3])
        line:Show()
      else
        line:Hide()
      end
    end
    panel:SetHeight(42 + math.min(#rows, ROWS) * ROW_H)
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
    local ok, f = pcall(CreateFrame, "Frame", "AHSnapshotOverview", AuctionHouseFrame, "BasicFrameTemplateWithInset")
    if not ok then
      f = CreateFrame("Frame", "AHSnapshotOverview", AuctionHouseFrame)
      local back = f:CreateTexture(nil, "BACKGROUND")
      back:SetAllPoints()
      back:SetColorTexture(0, 0, 0, 0.85)
    end
    panel = f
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
    f.heading = f:CreateFontString(nil, "OVERLAY", "GameFontNormal")
    f.heading:SetPoint("TOP", f, "TOP", 0, -5)
    f.heading:SetText("AH overview")
    f.lines = {}
    for i = 1, ROWS do
      local line = CreateFrame("Button", nil, f)
      line:SetSize(WIDTH - 26, ROW_H)
      line:SetPoint("TOPLEFT", f, "TOPLEFT", 13, -30 - (i - 1) * ROW_H)
      line.right = line:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
      line.right:SetPoint("RIGHT", line, "RIGHT", 0, 0)
      line.right:SetJustifyH("RIGHT")
      line.left = line:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
      line.left:SetPoint("LEFT", line, "LEFT", 0, 0)
      line.left:SetPoint("RIGHT", line.right, "LEFT", -6, 0)       -- a long name is cut, never the price
      line.left:SetJustifyH("LEFT")
      line.left:SetWordWrap(false)
      line:SetScript("OnClick", function(self) if self.itemID then SearchFor(ItemName(tostring(self.itemID))) end end)
      line:SetScript("OnEnter", function(self)
        if not self.itemID then return end
        GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
        if pcall(GameTooltip.SetItemByID, GameTooltip, self.itemID) then GameTooltip:Show() end
      end)
      line:SetScript("OnLeave", function() GameTooltip:Hide() end)
      f.lines[i] = line
    end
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
-- Events
---------------------------------------------------------------------------

local frame = CreateFrame("Frame")
frame:RegisterEvent("ADDON_LOADED")
frame:RegisterEvent("AUCTION_HOUSE_SHOW")
frame:RegisterEvent("AUCTION_HOUSE_CLOSED")
frame:RegisterEvent("REPLICATE_ITEM_LIST_UPDATE")
pcall(frame.RegisterEvent, frame, "BAG_UPDATE_DELAYED")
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
  elseif event == "AUCTION_HOUSE_SHOW" then
    ahOpen = true
    ahLocation = AuctionHouseLocation()
    EnsureButton()
    Overview.Open()
    if db.settings.autoScan then
      C_Timer.After(AUTO_SCAN_DELAY, function()
        if ahOpen then
          RequestScan(false)
          Run(ScheduleRepeat) -- for when the cooldown runs out, unless a scan just started
        end
      end)
    end
  elseif event == "BAG_UPDATE_DELAYED" then
    Overview.Later()
  elseif event == "AUCTION_HOUSE_CLOSED" then
    ahOpen = false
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
    if rest == "on" then db.settings.autoScan = true
    elseif rest == "off" then db.settings.autoScan = false
    else db.settings.autoScan = not db.settings.autoScan end
    Print("Auto-scan on AH open is " .. (db.settings.autoScan and "on." or "off."))
    ScheduleRepeat()
  elseif cmd == "repeat" then
    if rest == "on" then db.settings.repeatScan = true
    elseif rest == "off" then db.settings.repeatScan = false
    else db.settings.repeatScan = not db.settings.repeatScan end
    Print("Repeat scans every 15 minutes while the AH is open are " .. (db.settings.repeatScan and "on" or "off")
      .. ((db.settings.repeatScan and not db.settings.autoScan) and " (they need auto-scan on: /ahs auto on)." or "."))
    ScheduleRepeat()
  elseif cmd == "buys" then
    if rest == "on" then db.settings.buyList = true
    elseif rest == "off" then
      db.settings.buyList = false
    end
    Overview.Refresh()
    local data = AHSnapshotPlanData
    local count = 0
    for _ in pairs(type(data) == "table" and data.items or {}) do count = count + 1 end
    if count == 0 then
      Print("No buy list on this PC yet. It arrives with the uploader; type /reload after that.")
    else
      local age = GetServerTime() - (tonumber(data.made) or 0)
      Print(format("Buy list is %s: %d items, %s old%s.", db.settings.buyList and "on" or "off", count,
        age < 7200 and format("%d min", floor(age / 60)) or format("%d h", floor(age / 3600)),
        age > PLAN_MAX_AGE and " (too old to use: let the uploader run, then /reload)" or ""))
    end
  elseif cmd == "overview" then
    if rest == "on" then db.settings.overview = true
    elseif rest == "off" then db.settings.overview = false
    elseif rest == "reset" then db.panel = nil end
    Overview.Place()
    if ahOpen then Overview.Open() end
    Print("The overview beside the auction house is " .. (db.settings.overview and "on." or "off."))
  elseif cmd == "prices" then
    if rest == "on" then db.settings.prices = true
    elseif rest == "off" then db.settings.prices = false end
    local data = AHSnapshotPlanData
    local count = 0
    for _ in pairs(type(data) == "table" and type(data.guide) == "table" and data.guide or {}) do count = count + 1 end
    local age = count > 0 and GetServerTime() - (tonumber(data.made) or 0) or 0
    Print(count == 0 and "No usual prices on this PC yet. They arrive with the uploader; type /reload after that."
      or format("Usual prices on tooltips are %s: %d items, %d h old%s.", db.settings.prices and "on" or "off", count, floor(age / 3600),
        age > GUIDE_MAX_AGE and " (too old to show: let the uploader run, then /reload)" or ""))
  elseif cmd == "trades" then
    if rest == "on" then db.settings.trackTrades = true
    elseif rest == "off" then db.settings.trackTrades = false end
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
    Print("Commands: /ahs status | scan | cancel | auto [on|off] | repeat [on|off] | trades [on|off] | buys [on|off] | prices [on|off] | overview [on|off|reset] | max <n> | clear")
  end
end
