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
--   { made = <epoch>, seen = <epoch of the newest trade it knows>, free = { weekly = <copper>, quick = <copper> },
--     items = { [itemID] = { limit = <copper per unit>, units = N, list = <copper or nil>,
--     hours = <listing time>, pot = "weekly" or "quick", from = <epoch or nil>, to = <epoch or nil> } } }
-- free is the gold left for each kind of purchase; the list never adds up to more.
-- from/to: the item is only worth buying in that window. The addon never buys anything.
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
-- value of GetItemInfo. It belongs to the item ID, so every suffix of an item gets the same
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

local FLOOR_MIN_PROFIT = 5000      -- report items on sale under their vendor price from 50 silver in all
local PACK_CHUNK = 50000           -- characters per string of a packed table, see PACKED above
local MAX_TRADES = 2000            -- own trades kept in the game file

-- Enum.AuctionHouseTimeLeftBand values as stored in a listing; anything else is recorded as unknown.
local BAND_TEXT = { [0] = "0", [1] = "1", [2] = "2", [3] = "3" }

local DEFAULTS = { autoScan = true, repeatScan = true, trackTrades = true, buyList = true, maxSnapshots = 30 }
local PLAN_MAX_AGE = 36 * 3600 -- an older plan gives no advice: its limits follow the last days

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

local function FormatDuration(seconds)
  seconds = max(0, floor(seconds))
  return format("%d:%02d", floor(seconds / 60), seconds % 60)
end

local ShowBuys       -- defined with the UI below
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

-- What buying every unit priced under the vendor's price and selling it to a vendor would bring:
-- { key, units, cost, vendor, dearest, profit } in copper, or nil when it is under FLOOR_MIN_PROFIT.
local function BelowVendor(key, bucket)
  local vendor = VendorPrice(tonumber(key:match("^%d+")))
  if not vendor or vendor <= 0 then return nil end
  local units, cost, dearest = 0, 0, 0
  for i = 1, #bucket, 2 do
    if bucket[i] < vendor then
      units = units + bucket[i + 1]
      cost = cost + bucket[i] * bucket[i + 1]
      dearest = max(dearest, bucket[i])
    end
  end
  local profit = units * vendor - cost
  if profit < FLOOR_MIN_PROFIT then return nil end
  return { key = key, units = units, cost = cost, vendor = vendor, dearest = dearest, profit = profit }
end

---------------------------------------------------------------------------
-- Buy list
---------------------------------------------------------------------------

-- The plan's entry for an item, or nil when there is none or the plan is too old to follow.
local function PlanFor(itemID)
  local data = AHSnapshotPlanData
  if type(data) ~= "table" or type(data.items) ~= "table" then return nil end
  if GetServerTime() - (tonumber(data.made) or 0) > PLAN_MAX_AGE then return nil end
  local plan = data.items[itemID]
  return type(plan) == "table" and plan or nil
end

-- What you bought that the plan does not know of yet: units by item ID, and copper spent in all.
local function UnseenBuys()
  local units, spent = {}, 0
  local seen = max(tonumber(AHSnapshotPlanData.seen) or 0, GetServerTime() - 7 * 86400)
  for i = #db.trades, 1, -1 do
    local t, kind, item, quantity, amount = db.trades[i]:match("^%d+|(%d+)|(%a)|([^|]*)|(%d+)|(%d*)")
    if t and tonumber(t) <= seen then break end
    if kind == "B" then
      units[item] = (units[item] or 0) + tonumber(quantity)
      spent = spent + (tonumber(amount) or 0)
    end
  end
  return units, spent
end

-- What the market offers at or under the plan's limit: { key, units, cheapest, plan }, or nil.
local function PlanOffer(key, bucket)
  local itemID = tonumber(key)            -- plain items only: the plan holds no random suffixes
  local plan = itemID and PlanFor(itemID)
  if not plan or not plan.limit or plan.limit <= 0 then return nil end
  local now = GetServerTime()
  if (plan.from and now < plan.from) or (plan.to and now >= plan.to) then return nil end
  local units, cheapest = 0, nil
  for i = 1, #bucket, 2 do
    if bucket[i] <= plan.limit then
      units = units + bucket[i + 1]
      if not cheapest or bucket[i] < cheapest then cheapest = bucket[i] end
    end
  end
  if units == 0 then return nil end
  return { key = key, units = units, cheapest = cheapest, plan = plan }
end

-- Share the plan's free gold over the offers, the furthest under their limits first. Returns the ones
-- worth buying, each with `wanted` units; together they cost no more than the gold the plan has free.
local function ShareGold(offers)
  local list = {}
  for _, offer in pairs(offers) do list[#list + 1] = offer end
  if #list == 0 then return list end
  local bought, spent = UnseenBuys()
  local free = type(AHSnapshotPlanData.free) == "table" and AHSnapshotPlanData.free or {}
  local all = (tonumber(free.weekly) or 0) - spent
  local quick = (tonumber(free.quick) or 0) - spent
  table.sort(list, function(a, b)
    local ra, rb = a.cheapest / a.plan.limit, b.cheapest / b.plan.limit
    if ra ~= rb then return ra < rb end
    return a.key < b.key
  end)
  local out = {}
  for _, offer in ipairs(list) do
    local plan = offer.plan
    local purse = plan.pot == "weekly" and all or math.min(all, quick)
    offer.wanted = math.min(offer.units, (plan.units or 0) - (bought[offer.key] or 0), floor(purse / plan.limit))
    if offer.wanted > 0 then
      all = all - offer.wanted * plan.limit
      if plan.pot ~= "weekly" then quick = quick - offer.wanted * plan.limit end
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
  local floors = {}
  local offers = {}
  local function Step()
    if scan ~= state then return end
    local last = math.min(index + SUMMARY_BATCH - 1, #state.keys)
    for i = index, last do
      local key = state.keys[i]
      local bucket = state.buckets[key]
      out[key] = Summarize(bucket)
      listings[key] = EncodeListings(bucket, state.bands[key])
      floors[#floors + 1] = BelowVendor(key, bucket)
      local fine, offer = pcall(PlanOffer, key, bucket)      -- a damaged plan file must not cost the scan
      if fine then offers[key] = offer end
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
    table.sort(floors, function(a, b) return a.profit > b.profit end)
    local shown, problem = pcall(ShowBuys, offers, floors)   -- the scan is saved already; never undo that
    if not shown then Print("Could not show the buy list: " .. tostring(problem)) end
    for i = 1, math.min(3, #floors) do
      local f = floors[i]
      local entry = db.items[f.key]
      Print(format("|cffffd100Under vendor price:|r %s, %d units up to %s each (vendors pay %s): %.2fg profit for %.2fg.",
        entry and entry.n or ("item " .. f.key), f.units, Silver(f.dearest), Silver(f.vendor),
        f.profit / 10000, f.cost / 10000))
    end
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
local BUY_ROWS = 12
local buyFrame

local function SearchFor(name)
  -- as if you had typed the name yourself; the layout can differ between clients
  pcall(function()
    AuctionHouseFrame:SetDisplayMode(AuctionHouseFrameDisplayMode.Buy)
    AuctionHouseFrame.SearchBar:SetSearchText(name)
    AuctionHouseFrame.SearchBar:StartSearch()
  end)
end

local function EnsureBuyFrame()
  if buyFrame or not AuctionHouseFrame then return buyFrame end
  buyFrame = CreateFrame("Frame", "AHSnapshotBuyList", AuctionHouseFrame, "BasicFrameTemplateWithInset")
  buyFrame:SetSize(330, 60 + BUY_ROWS * 34)
  buyFrame:SetPoint("TOPLEFT", AuctionHouseFrame, "TOPRIGHT", 8, 0)
  buyFrame.heading = buyFrame:CreateFontString(nil, "OVERLAY", "GameFontNormal")
  buyFrame.heading:SetPoint("TOP", buyFrame, "TOP", 0, -5)
  buyFrame.rows = {}
  for i = 1, BUY_ROWS do
    local row = CreateFrame("Button", nil, buyFrame)
    row:SetSize(302, 32)
    row:SetPoint("TOPLEFT", buyFrame, "TOPLEFT", 14, -30 - (i - 1) * 34)
    row.text = row:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    row.text:SetPoint("LEFT", row, "LEFT", 0, 0)
    row.text:SetJustifyH("LEFT")
    row:SetScript("OnClick", function(self) if self.name then SearchFor(self.name) end end)
    buyFrame.rows[i] = row
  end
  return buyFrame
end

local function ItemName(key)
  local entry = db.items[key]
  return entry and entry.n or ("item " .. key)
end

-- Report what is worth buying after a scan: in chat, and in the panel while the window is open.
function ShowBuys(offers, floors)
  if not db.settings.buyList then
    if buyFrame then buyFrame:Hide() end
    return
  end
  local list = ShareGold(offers)
  local lines = {}
  for i, offer in ipairs(list) do
    local plan = offer.plan
    local tail = plan.list and format("list at %s for %d h", Silver(plan.list), plan.hours or 24) or "keep for Tuesday 16:00"
    if i <= 5 then
      Print(format("|cff66dd66BUY|r %s: up to %d at %s or less (cheapest %s), then %s.",
        ItemName(offer.key), offer.wanted, Silver(plan.limit), Silver(offer.cheapest), tail))
    end
    lines[#lines + 1] = { name = ItemName(offer.key), text = format("|cff66dd66%s|r\nbuy %d at %s or less, %s",
      ItemName(offer.key), offer.wanted, Silver(plan.limit), tail) }
  end
  if #list > 5 then Print(format("...and %d more on the list next to the auction house.", #list - 5)) end
  for i = 1, math.min(3, #floors) do
    local f = floors[i]
    lines[#lines + 1] = { name = ItemName(f.key), text = format("|cffffd100%s|r\nunder vendor price: %d at %s or less, %.2fg profit",
      ItemName(f.key), f.units, Silver(f.dearest), f.profit / 10000) }
  end
  if not ahOpen or not EnsureBuyFrame() then return end
  if #lines == 0 then
    buyFrame:Hide()
    return
  end
  buyFrame.heading:SetText("Worth buying now")
  for i, row in ipairs(buyFrame.rows) do
    row.name = lines[i] and lines[i].name
    row.text:SetText(lines[i] and lines[i].text or "")
    if lines[i] then row:Show() else row:Hide() end
  end
  buyFrame:Show()
end

-- One line on item tooltips: the plan's limit and list price.
local function AddTooltipLine(tooltip, itemID)
  local plan = db and db.settings.buyList and itemID and PlanFor(itemID)
  if not plan or not tooltip.AddLine then return end
  local parts = {}
  if plan.limit then parts[#parts + 1] = "buy at " .. Silver(plan.limit) .. " or less" end
  if plan.list then parts[#parts + 1] = "list at " .. Silver(plan.list) end
  if #parts > 0 then tooltip:AddLine("AH plan: " .. table.concat(parts, ", "), 0.4, 0.87, 0.4) end
end

local function HookTooltips()
  if TooltipDataProcessor and TooltipDataProcessor.AddTooltipPostCall and Enum and Enum.TooltipDataType then
    TooltipDataProcessor.AddTooltipPostCall(Enum.TooltipDataType.Item, function(tooltip, data)
      pcall(AddTooltipLine, tooltip, data and data.id)
    end)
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
    if db.settings.autoScan then
      C_Timer.After(AUTO_SCAN_DELAY, function()
        if ahOpen then
          RequestScan(false)
          Run(ScheduleRepeat) -- for when the cooldown runs out, unless a scan just started
        end
      end)
    end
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
      if buyFrame then buyFrame:Hide() end
    end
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
    Print("Commands: /ahs status | scan | cancel | auto [on|off] | repeat [on|off] | trades [on|off] | buys [on|off] | max <n> | clear")
  end
end
