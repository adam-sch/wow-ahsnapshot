"""Run the real addon Lua under LuaJIT with a mocked WoW API, simulating AH visits.

Requires `pip install lupa` (only for this test; the analyzer has no dependencies).

    python tests/addon_sim.py --out sim/AHSnapshot.lua

Simulates several days of AH visits with known price patterns, then writes the
addon's SavedVariables in WoW's on-disk format so the analyzer can import it.
"""

from __future__ import annotations

import argparse
import importlib
import random
from datetime import datetime, timedelta
from pathlib import Path

import lupa.luajit21 as lupa

ROOT = Path(__file__).resolve().parent.parent
ADDON = ROOT / "addon" / "AHSnapshot" / "AHSnapshot.lua"

MOCK = r"""
SIM = { clock = 0, epoch = 0, timers = {}, frames = {}, auctions = {}, loaded = {}, log = {},
        replicateCalls = 0, replicateDelay = 3, replicateTimes = {} }

function GetTime() return SIM.clock end
function time(t) if t then return os.time(t) end return SIM.epoch + math.floor(SIM.clock) end
function GetServerTime() return SIM.epoch + math.floor(SIM.clock) end
date = os.date
difftime = os.difftime
function print(msg) table.insert(SIM.log, msg) end
function GetRealmName() return SIM.realmName or "Testrealm" end
function GetNormalizedRealmName() return "Testrealm" end
function GetRealmID() return 4 end
function UnitFactionGroup() return "Horde" end
SIM.zone, SIM.subzone, SIM.map, SIM.npc = "Orgrimmar", "The Valley of Strength", 1454, 8673
function GetRealZoneText() return SIM.zone end
function GetSubZoneText() return SIM.subzone end
C_Map = { GetBestMapForUnit = function() return SIM.map end }
function UnitGUID(unit) if unit == "npc" then return "Creature-0-4372-0-13-" .. SIM.npc .. "-00004F2B1A" end end

C_Timer = {}
function C_Timer.After(delay, fn) table.insert(SIM.timers, { at = SIM.clock + delay, fn = fn }) end

local FrameMT = {}
FrameMT.__index = FrameMT
function FrameMT:RegisterEvent(e) self.events[e] = true end
function FrameMT:UnregisterEvent(e) self.events[e] = nil end
function FrameMT:SetScript(k, fn) self.scripts[k] = fn end
function FrameMT:SetSize() end
function FrameMT:SetPoint() end
function FrameMT:SetText(t) self.shown_text = t end
function FrameMT:Show() self.visible = true end
function FrameMT:Hide() self.visible = false end
function FrameMT:SetJustifyH() end
function FrameMT:CreateFontString() return setmetatable({ events = {}, scripts = {} }, FrameMT) end
function FrameMT:Enable() self.enabled = true end
function FrameMT:Disable() self.enabled = false end
function CreateFrame(kind, name, parent)
  local f = setmetatable({ events = {}, scripts = {} }, FrameMT)
  table.insert(SIM.frames, f)
  if name then _G[name] = f end
  return f
end
AuctionHouseFrame = CreateFrame("Frame")
GameTooltip = CreateFrame("Frame")
function GameTooltip:SetOwner() end
function GameTooltip:AddLine() end
function GameTooltip:Show() end
SlashCmdList = {}

-- Every callback runs like WoW runs it: errors abort only that callback (and are
-- collected in SIM.errors). We track the most Lua time spent in any one frame,
-- since that's what the player feels as a hitch.
SIM.errors, SIM.maxCallback, SIM.cpu = {}, 0, 0
local frameCPU = 0
local function Invoke(fn, ...)
  local c = os.clock()
  local ok, err = pcall(fn, ...)
  local d = os.clock() - c
  SIM.cpu = SIM.cpu + d
  frameCPU = frameCPU + d
  if not ok then table.insert(SIM.errors, tostring(err)) end
end

function SIM.fire(event, ...)
  for _, f in ipairs(SIM.frames) do
    if f.events[event] and f.scripts.OnEvent then Invoke(f.scripts.OnEvent, f, event, ...) end
  end
end

-- Frame-by-frame: each frame runs every timer that is due; a timer created during
-- a frame (even with 0 delay) runs on a later frame.
local FRAME = 1 / 60
function SIM.run(maxSeconds)
  local limit = SIM.clock + maxSeconds
  while true do
    local due, later = {}, {}
    for _, t in ipairs(SIM.timers) do
      if t.at <= SIM.clock then due[#due + 1] = t else later[#later + 1] = t end
    end
    SIM.timers = later
    table.sort(due, function(a, b) return a.at < b.at end)
    frameCPU = 0
    for _, t in ipairs(due) do Invoke(t.fn) end
    if frameCPU > SIM.maxCallback then SIM.maxCallback = frameCPU end

    if #SIM.timers == 0 then break end
    local nextAt = math.huge
    for _, t in ipairs(SIM.timers) do if t.at < nextAt then nextAt = t.at end end
    local nextClock = math.max(SIM.clock + FRAME, nextAt)
    if nextClock > limit then break end
    SIM.clock = nextClock
  end
  SIM.clock = math.max(SIM.clock, limit)
end

C_Item = {}
SIM.baseNames, SIM.vendor = {}, {}
function C_Item.DoesItemExistByID(id) return id ~= 999999 end
-- Like the real client: the base item's info is cached separately from an auction's
-- item; the first lookup returns nothing and starts loading it.
SIM.baseLoaded, SIM.baseLoading = {}, {}
function C_Item.GetItemInfo(id)
  if SIM.baseLoaded[id] then
    local name = SIM.baseNames[id]
    if name == nil then return end
    -- name, link, quality, itemLevel, minLevel, type, subType, stackCount, equipLoc, texture, sellPrice
    return name, "|Hitem:" .. id .. "|h[" .. name .. "]|h", 2, 60, 55, "Armor", "Plate", 20, "INVTYPE_FEET",
           134400, SIM.vendor[id]
  end
  if not SIM.baseLoading[id] then
    SIM.baseLoading[id] = true
    C_Timer.After(0.3, function() SIM.baseLoaded[id] = true end)
  end
end
function C_Item.RequestLoadItemDataByID(id)
  C_Timer.After(0.3, function() SIM.loaded[id] = true end)
end

C_AuctionHouse = {}
function C_AuctionHouse.ReplicateItems()
  SIM.replicateCalls = SIM.replicateCalls + 1
  table.insert(SIM.replicateTimes, SIM.clock)
  C_Timer.After(SIM.replicateDelay, function() SIM.fire("REPLICATE_ITEM_LIST_UPDATE") end)
end
function C_AuctionHouse.GetNumReplicateItems() return #SIM.auctions end
function C_AuctionHouse.GetReplicateItemInfo(i)
  local a = SIM.auctions[i + 1]
  if not a then return end
  local ok = SIM.loaded[a.itemID] or false
  return ok and a.name or nil, 134400, a.count, a.quality, true, 1, 0, a.buyout, 1, a.buyout,
         0, false, nil, nil, nil, 0, a.itemID, ok
end
function C_AuctionHouse.GetReplicateItemLink(i)
  local a = SIM.auctions[i + 1]
  if not a or not SIM.loaded[a.itemID] then return nil end
  return a.link
end
-- Buying, posting and mail, as the player (or another addon) uses them. Each call only starts the
-- action; SIM.fire delivers the server's answer.
function hooksecurefunc(tbl, name, hook)
  if type(tbl) == "string" then tbl, name, hook = _G, tbl, name end
  local original = tbl[name]
  tbl[name] = function(...)
    local result = original(...)
    hook(...)
    return result
  end
end
for _, name in ipairs({ "StartCommoditiesPurchase", "ConfirmCommoditiesPurchase", "PlaceBid", "PostItem",
                        "PostCommodity", "ConfirmPostItem", "ConfirmPostCommodity" }) do
  C_AuctionHouse[name] = function() end
end
SIM.auctionInfo = {}
function C_AuctionHouse.GetAuctionInfoByID(id) return SIM.auctionInfo[id] end
function C_Item.GetItemID(location) return location.itemID end
function C_Item.GetItemLink(location) return location.link end
SIM.mail = {}
AUCTION_SOLD_MAIL_SUBJECT = "Auction successful: %s"
function GetInboxNumItems() return #SIM.mail end
function GetInboxHeaderInfo(i) local m = SIM.mail[i]; return nil, nil, "Auction House", m.subject, m.money, 0, 29.9, nil end
function GetInboxInvoiceInfo(i)
  local m = SIM.mail[i]
  if m.kind then return m.kind, m.name, "Buyer", m.gross, m.gross, m.deposit, m.cut, 0, 0, 0, m.count, true end
end
function TakeInboxMoney() end
function AutoLootMailItem() end
SIM.timeLeftCalls = 0
function C_AuctionHouse.GetReplicateItemTimeLeft(i)
  SIM.timeLeftCalls = SIM.timeLeftCalls + 1
  local a = SIM.auctions[i + 1]
  return a and a.band
end
"""

# itemID, name, quality, base unit price (copper), night price factor, stack sizes, suffix names
ITEMS = [
    (13468, "Black Lotus", 2, 45_0000, 0.80, [1], None),                 # 20% cheaper at night
    (12359, "Thorium Bar", 1, 1_5000, 1.00, [1, 5, 10, 20], None),       # flat
    (14047, "Runecloth", 1, 2500, 1.18, [1, 10, 20], None),              # 18% pricier at night
    (13926, "Golden Pearl", 2, 8_0000, 1.00, [1], None),                 # flat
    (15216, "Ornate Mithril Boots", 2, 30_0000, 1.00, [1], {1017: "of the Bear", 1205: "of the Monkey"}),
]

# Thin items for the per-listing record: itemID, name, quality, (stack size, buyout) of each auction.
# Listings are kept for items whose auctions with a buyout all hold 1 unit, number at most 6, and
# include at least one at 50 silver (5000 copper) or more.
THIN_ITEMS = [
    (13965, "Blackhand's Breadth", 3, [(1, 125_0000), (1, 118_0000), (1, 0), (1, 140_0000)]),  # one bid-only
    (12793, "Mixologist's Tunic", 3, [(1, 15_0000 + i * 1000) for i in range(6)]),             # exactly 6
    (13340, "Cape of the Black Baron", 3, [(1, 40_0000 + i * 1000) for i in range(7)]),        # 7: too many
    (14344, "Large Brilliant Shard", 3, [(1, 3_0000), (2, 6_0000), (1, 3_1000)]),               # one stack of 2
    (7909, "Aquamarine", 2, [(1, 4999), (1, 6000)]),                                            # a deal under the floor
    (12361, "Blue Sapphire", 2, [(1, 4999), (1, 2500)]),                                        # all under the floor
    (7910, "Star Ruby", 2, [(1, 5000), (1, 5000)]),                                             # at the floor
]
LISTING_MAX_AUCTIONS, LISTING_MIN_BUYOUT = 6, 5000

# Vendor sell prices (GetItemInfo's 11th value). Golden Pearl returns none; the shard sells for 0.
VENDOR = {13468: 1000, 12359: 600, 14047: 400, 15216: 1_2345, 13965: 2_5000, 12793: 9000, 13340: 1_3000,
          14344: 0, 7909: 1000, 7910: 1500, 12361: 1500}


def make_auctions(rng: random.Random, night: bool, gear_suffix_price: dict[int, float]) -> list[dict]:
    auctions = []
    for item_id, name, quality, base, night_factor, stacks, suffixes in ITEMS:
        factor = night_factor if night else 1.0
        for _ in range(rng.randint(6, 20)):
            count = rng.choice(stacks)
            unit = base * factor * rng.uniform(0.95, 1.30)
            suffix = 0
            full_name = name
            if suffixes:
                suffix = rng.choice(list(suffixes))
                full_name = f"{name} {suffixes[suffix]}"
                unit *= gear_suffix_price[suffix]
            link = (f"|cff1eff00|Hitem:{item_id}::::::{suffix}:0:60:::::::::|h[{full_name}]|h|r")
            buyout = round(unit * count)
            if rng.random() < 0.01:
                buyout = 0  # bid-only auction (rare: live scans have a few dozen in 270,000)
            key = f"{item_id}:{suffixes[suffix]}" if suffixes else str(item_id)
            auctions.append(dict(itemID=item_id, name=name, quality=quality, count=count,
                                 buyout=buyout, link=link, band=rng.randint(0, 3), key=key))
    for item_id, name, quality, sales in THIN_ITEMS:
        for count, buyout in sales:
            auctions.append(dict(itemID=item_id, name=name, quality=quality, count=count, buyout=buyout,
                                 link=f"|cffa335ee|Hitem:{item_id}::::::::60:::::::::|h[{name}]|h|r",
                                 band=rng.randint(0, 3), key=str(item_id)))
    # Blizzard glitch: an entry for an item that doesn't exist
    auctions.append(dict(itemID=999999, name="Ghost", quality=0, count=1, buyout=100, link=None,
                         band=3, key="999999"))
    rng.shuffle(auctions)
    return auctions


def expected_listings(auctions: list[dict], unknown_band: bool = False) -> dict[str, str]:
    """The listings the addon should record, computed independently from the auctions."""
    by_key: dict[str, list[dict]] = {}
    for a in auctions:
        if a["itemID"] != 999999 and a["buyout"] > 0 and a["count"] > 0:
            by_key.setdefault(a["key"], []).append(a)
    out = {}
    for key, group in by_key.items():
        if (len(group) <= LISTING_MAX_AUCTIONS and all(a["count"] == 1 for a in group)
                and max(a["buyout"] for a in group) >= LISTING_MIN_BUYOUT):
            pairs = sorted((a["buyout"], "" if unknown_band else str(a["band"])) for a in group)
            out[key] = ",".join(f"{price}:{band}" for price, band in pairs)
    return out


def to_lua(lua, value):
    if isinstance(value, dict):
        return lua.table_from({k: to_lua(lua, v) for k, v in value.items() if v is not None})
    if isinstance(value, list):
        return lua.table_from([to_lua(lua, v) for v in value])
    return value


def serialize(value, indent: int = 0) -> str:
    """Write a Lua value the way WoW writes SavedVariables."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(int(value)) if float(value).is_integer() else repr(value)
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    if lupa.lua_type(value) == "table":
        keys = list(value.keys())
        n = len(value)
        out = ["{"]
        for i in range(1, n + 1):
            out.append(f"{serialize(value[i], indent + 1)}, -- [{i}]")
        for k in keys:
            if isinstance(k, int) and 1 <= k <= n:
                continue
            key = f"[{k}]" if isinstance(k, (int, float)) else f'["{k}"]'
            out.append(f"{key} = {serialize(value[k], indent + 1)},")
        out.append("}")
        return "\n".join(out)
    raise TypeError(type(value))


def unpacked(snap, field: str) -> dict[str, str]:
    """A snapshot's items or listings, which the addon stores as "key=value;..." strings."""
    parts = list(snap[field].values())
    assert all(isinstance(p, str) for p in parts), f"{field} not packed"
    return dict(e.split("=", 1) for p in parts for e in p.split(";"))


def new_runtime():
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(MOCK)
    sim = lua.globals().SIM
    lua.execute(ADDON.read_text(encoding="utf-8").replace("local ADDON_NAME = ...", 'local ADDON_NAME = "AHSnapshot"'))
    sim.fire("ADDON_LOADED", "AHSnapshot")
    return lua, sim


STRESS_MOCK = r"""
-- Item data arrives gradually, like a real server answering thousands of requests.
local queue = 0
function C_Item.RequestLoadItemDataByID(id)
  queue = queue + 1
  C_Timer.After(0.3 + queue * SIM.loadSpacing, function() SIM.loaded[id] = true end)
end

function SIM.buildAuctions(n, distinct, cachedFraction, seed)
  math.randomseed(seed)
  local auctions, loaded = {}, {}
  for i = 1, n do
    local id = 1000 + math.random(distinct)
    local count = math.random(5) == 1 and math.random(20) or 1
    local unit = math.floor(10 ^ (2 + math.random() * 4))           -- 1c .. 100g, log-uniform
    if math.random(2000) == 1 then unit = 99999990000 end            -- 9,999,999g troll listing
    local suffix = (id % 7 == 0) and (1000 + math.random(30)) or 0
    auctions[i] = { itemID = id, name = "Item " .. id, quality = 2, count = count,
                    buyout = math.random(1000) == 1 and 0 or unit * count, band = math.random(0, 3),
                    link = "|cff1eff00|Hitem:" .. id .. "::::::" .. suffix .. ":0:60:::::::::|h[Item " .. id .. "]|h|r" }
    loaded[id] = (id % 100) < cachedFraction * 100
    SIM.baseNames[id] = "Item " .. id
  end
  SIM.auctions, SIM.loaded = auctions, loaded
end
"""


def stress(n: int, distinct: int, cached: float, spacing: float) -> None:
    lua, sim = new_runtime()
    lua.execute(STRESS_MOCK)
    sim.loadSpacing = spacing
    sim.epoch = int(datetime.now().timestamp())
    sim.buildAuctions(n, distinct, cached, 1)
    sim.fire("AUCTION_HOUSE_SHOW")
    started = None
    t = 0.0
    while t < 600:
        sim.run(1)
        t += 1
        if started is None and sim.replicateCalls > 0:
            started = t
        if len(lua.globals().AHSnapshotDB.snapshots) > 0 or len(sim.errors) > 0:
            break
    log = [l.replace("|cff33ff99", "").replace("|r", "") for l in sim.log.values()]
    print("\n".join("  " + l for l in log))
    print(f"\n{n:,} auctions, {distinct:,} distinct items, {cached:.0%} cached")
    print(f"  game time to finish : ~{t:.0f}s")
    print(f"  total Lua CPU       : {sim.cpu:.2f}s")
    print(f"  busiest frame (Lua) : {sim.maxCallback * 1000:.0f} ms")
    for e in list(sim.errors.values())[:5]:
        print(f"  ERROR: {e}")
    snaps = lua.globals().AHSnapshotDB.snapshots
    if len(snaps):
        items = unpacked(snaps[1], "items")
        bad = [v for v in items.values() if "-" in v]
        print(f"  items saved         : {len(list(items.keys())):,}  (negative values: {len(bad)})")
        listings = unpacked(snaps[1], "listings")
        keys = len(listings)
        count = sum(v.count(",") + 1 for v in listings.values())
        size, total = len(serialize(snaps[1]["listings"])), len(serialize(snaps[1]))
        print(f"  listings saved      : {count:,} on {keys:,} items, {size / 1024:.0f} KB of {total / 1024:.0f} KB "
              f"({(size - keys * 14) / max(count, 1):.1f} B per listing + 14 B + key per item)")


ITEM_ID_ONLY_MOCK = r"""
-- Like the live client: an entry whose item data has not arrived reports only its item ID, and so
-- does every entry once the replicate data has gone stale (SIM.stale). SIM.neverLoads lists items
-- the server never sends data for.
SIM.neverLoads = {}
local fullInfo = C_AuctionHouse.GetReplicateItemInfo
function C_AuctionHouse.GetReplicateItemInfo(i)
  local a = SIM.auctions[i + 1]
  if a and (SIM.stale or not SIM.loaded[a.itemID]) then
    return nil, nil, nil, nil, nil, nil, nil, nil, nil, nil, nil, nil, nil, nil, nil, nil, a.itemID, false
  end
  return fullInfo(i)
end
local request = C_Item.RequestLoadItemDataByID
function C_Item.RequestLoadItemDataByID(id)
  if not SIM.neverLoads[id] then request(id) end
end
"""


def unreadable_checks(seed: int, base_names: dict, gear_price: dict, epoch: int) -> list[tuple[str, bool]]:
    """Auctions whose data never arrives must not be counted as bid-only (broken evening scans of
    2026-12-15, 12-19 and 12-20 recorded 23-30% of all auctions as bid-only)."""
    def run(setup, never_loads=(), close_after=None):
        lua, sim = new_runtime()
        lua.execute(ITEM_ID_ONLY_MOCK)
        sim.epoch = epoch
        sim.baseNames = lua.table_from(base_names)
        sim.vendor = lua.table_from(VENDOR)
        auctions = make_auctions(random.Random(seed), False, gear_price)
        setup(auctions)
        sim.auctions = to_lua(lua, auctions)
        sim.loaded = lua.table_from({13926: True, 15216: True, 12359: True})
        sim.neverLoads = lua.table_from({i: True for i in never_loads})
        sim.fire("AUCTION_HOUSE_SHOW")
        if close_after is not None:
            # The window closes while the addon waits for item info; what was not read yet goes stale.
            sim.run(2 + sim.replicateDelay + close_after)
            sim.stale = True
            sim.fire("AUCTION_HOUSE_CLOSED")
        sim.run(60)
        snaps = lua.globals().AHSnapshotDB.snapshots
        log = [line.replace("|cff33ff99", "").replace("|r", "").replace("|cffff5555", "")
               for line in sim.log.values()]
        return (snaps[1] if len(snaps) else None), log, auctions, len(sim.errors)

    def discarded(log, *words):
        return any("Discarded this snapshot" in line and all(w in line for w in words) for line in log)

    checks = []
    # Black Lotus and Runecloth (about a quarter of the auctions) never get their data.
    snap, log, auctions, errors = run(lambda a: None, never_loads=(13468, 14047))
    checks.append(("auctions that never get their data are not counted as bid-only; the snapshot is discarded",
                   snap is None and errors == 0 and discarded(log, "had no data after 30s", "server may be busy")))

    # The window closes right after the scan starts, before the item info has arrived.
    snap, log, auctions, errors = run(lambda a: None, close_after=0.1)
    checks.append(("auction house closed mid-scan: unreadable auctions discard the snapshot and say why",
                   snap is None and errors == 0 and discarded(log, "auction house was closed 0s into the scan")))

    # One thin item (2 auctions, about 2%) never loads: the snapshot is kept, those auctions are
    # counted as pendingNoInfo, and noBuyout holds only the real bid-only auctions.
    snap, log, auctions, errors = run(lambda a: None, never_loads=(7910,))
    readable = [a for a in auctions if a["itemID"] not in (999999, 7910)]
    checks.append(("a few unreadable auctions are counted as pendingNoInfo, not as bid-only",
                   snap is not None and errors == 0 and snap["pendingNoInfo"] == 2
                   and snap["noBuyout"] == sum(a["buyout"] == 0 for a in readable)
                   and snap["auctions"] == len(readable) and "7910" not in unpacked(snap, "items")
                   and snap["closedAfter"] is None))

    # The client reports a third of the auctions as bid-only: too many to be real.
    def strip_buyouts(auctions):
        for i, a in enumerate(auctions):
            if i % 3 == 0:
                a["buyout"] = 0
    snap, log, auctions, errors = run(strip_buyouts)
    checks.append(("a snapshot with implausibly many bid-only auctions is discarded",
                   snap is None and errors == 0 and discarded(log, "without a buyout price")))
    return checks


def repeat_checks(seed: int, base_names: dict, gear_price: dict, epoch: int) -> list[tuple[str, bool]]:
    """While the AH stays open, the addon scans again each time the 15-minute cooldown runs out."""
    cooldown = 15 * 60

    def runtime(*commands):
        lua, sim = new_runtime()
        sim.epoch = epoch
        sim.baseNames = lua.table_from(base_names)
        sim.vendor = lua.table_from(VENDOR)
        sim.auctions = to_lua(lua, make_auctions(random.Random(seed), False, gear_price))
        sim.loaded = lua.table_from({13926: True, 15216: True, 12359: True})
        for cmd in commands:
            lua.globals().SlashCmdList.AHSNAPSHOT(cmd)
        return lua, sim

    def result(lua, sim):
        times = list(sim.replicateTimes.values())
        log = [line.replace("|cff33ff99", "").replace("|r", "") for line in sim.log.values()]
        spaced = all(b - a >= cooldown for a, b in zip(times, times[1:]))
        return times, len(lua.globals().AHSnapshotDB.snapshots), log, spaced and len(sim.errors) == 0

    checks = []
    # AH open for 40 minutes: scans at 0, ~15 and ~30 minutes.
    lua, sim = runtime()
    sim.fire("AUCTION_HOUSE_SHOW")
    sim.run(40 * 60)
    times, snaps, log, ok = result(lua, sim)
    checks.append(("AH open 40 minutes: 3 scans, at 0, ~15 and ~30 minutes",
                   ok and snaps == 3 and len(times) == 3 and times[0] < 10
                   and all(cooldown <= b - a <= cooldown + 15 for a, b in zip(times, times[1:]))))
    first_saved = next(i for i, line in enumerate(log) if line.startswith("AHSnapshot: Saved snapshot"))
    later = log[first_saved + 1:]
    checks.append(("each repeat scan prints one line",
                   len(later) == 2 and all(line.startswith("AHSnapshot: Saved snapshot") for line in later)))
    lua.globals().SlashCmdList.AHSNAPSHOT("status")
    checks.append(("status shows the repeat setting and the next repeat scan",
                   any("repeat scans while the AH is open are on" in line for line in sim.log.values())
                   and any("Next repeat scan in" in line for line in sim.log.values())))

    # Closing the AH stops further scans; reopening within the cooldown adds no extra scan.
    lua, sim = runtime()
    sim.fire("AUCTION_HOUSE_SHOW")
    sim.run(20 * 60)
    sim.fire("AUCTION_HOUSE_CLOSED")
    sim.run(40 * 60)
    times, snaps, log, ok = result(lua, sim)
    checks.append(("closing the AH stops repeat scans", ok and len(times) == 2 and snaps == 2))
    lua, sim = runtime()
    sim.fire("AUCTION_HOUSE_SHOW")
    sim.run(5 * 60)
    sim.fire("AUCTION_HOUSE_CLOSED")
    sim.run(60)
    sim.fire("AUCTION_HOUSE_SHOW")
    sim.run(34 * 60)
    times, snaps, log, ok = result(lua, sim)
    checks.append(("reopening the AH within the cooldown keeps one scan per 15 minutes",
                   ok and len(times) == 3 and snaps == 3))

    # Repeat scans off: only the scan on AH open.
    lua, sim = runtime("repeat off")
    sim.fire("AUCTION_HOUSE_SHOW")
    sim.run(40 * 60)
    times, snaps, log, ok = result(lua, sim)
    checks.append(("repeat off: one scan in 40 minutes",
                   ok and len(times) == 1 and snaps == 1 and lua.globals().AHSnapshotDB.settings.repeatScan is False))
    lua, sim = runtime("auto off")
    sim.fire("AUCTION_HOUSE_SHOW")
    sim.run(40 * 60)
    times, snaps, log, ok = result(lua, sim)
    checks.append(("auto-scan off: no repeat scans either", ok and len(times) == 0 and snaps == 0))

    # Another addon starts a full scan just before our timer: the next scan waits a full cooldown from it.
    lua, sim = runtime()
    sim.fire("AUCTION_HOUSE_SHOW")
    sim.run(903)
    lua.globals().C_AuctionHouse.ReplicateItems()  # the other addon's call
    sim.run(40 * 60 - 903)
    times, snaps, log, ok = result(lua, sim)
    checks.append(("a full scan by another addon pushes the next repeat scan out",
                   ok and len(times) == 3 and snaps == 3 and abs(times[1] - 903) < 1
                   and cooldown <= times[2] - times[1] <= cooldown + 15))

    # The player asks for a scan just before the timer fires and the data is slow to come:
    # the timer leaves the request alone, and the next scan waits a full cooldown from it.
    lua, sim = runtime()
    sim.fire("AUCTION_HOUSE_SHOW")
    sim.run(903)
    sim.replicateDelay = 60
    lua.globals().SlashCmdList.AHSNAPSHOT("scan")
    sim.run(200)
    pending_ok = len(list(sim.replicateTimes.values())) == 2
    sim.replicateDelay = 3
    sim.run(40 * 60 - 1103)
    times, snaps, log, ok = result(lua, sim)
    checks.append(("no repeat scan while the player's own request is pending",
                   ok and pending_ok and len(times) == 3 and snaps == 3 and abs(times[1] - 903) < 1
                   and cooldown <= times[2] - times[1] <= cooldown + 15))
    return checks


def buy_list_checks(seed: int, base_names: dict, gear_price: dict, epoch: int) -> list[tuple[str, bool]]:
    """What is on sale at or under the plan's limits is shown after a scan, and never when it should not be."""
    def run(plan: str, bought: int = 0, setup: str = ""):
        lua, sim = new_runtime()
        sim.epoch = epoch
        sim.baseNames = lua.table_from({**base_names, 12820: "Winterfall Firewater"})
        sim.vendor = lua.table_from(VENDOR)
        lua.execute(plan.replace("NOW", str(epoch)))
        lua.execute(setup)
        if bought:
            lua.globals().C_AuctionHouse.StartCommoditiesPurchase(12820, bought)
            lua.globals().C_AuctionHouse.ConfirmCommoditiesPurchase(12820, bought)
            sim.fire("COMMODITY_PURCHASE_SUCCEEDED")
        rows = make_auctions(random.Random(seed), False, gear_price)
        rows += [dict(itemID=12820, name="Winterfall Firewater", quality=1, count=n, buyout=p * n, band=2, key="12820",
                      link="|cffffffff|Hitem:12820::|h[Winterfall Firewater]|h|r") for n, p in ((30, 13000), (40, 13800), (99, 13801))]
        sim.auctions = to_lua(lua, rows)
        sim.loaded = lua.table_from({13926: True, 15216: True, 12359: True})
        sim.fire("AUCTION_HOUSE_SHOW")
        sim.run(60)
        frame = lua.globals().AHSnapshotBuyList
        return ([x for x in sim.log.values() if "BUY|r" in x], frame if frame and frame.visible else None, lua, sim)

    plan = ("AHSnapshotPlanData = { made = NOW - 3600, seen = NOW - 90000, free = { all = 3000000, weekly = 2000000, quick = 1000000 }, "
            'items = { [12820] = { limit = 13800, units = 50, pot = "quick", list = 16500, hours = 24%s } } }')
    buys, frame, lua, sim = run(plan % "")
    checks = [("units at or under the limit are reported, up to the plan's number, with what to list at",
               len(sim.errors) == 0 and len(buys) == 1 and "Winterfall Firewater: up to 50 at 1g 38s 0c or less (cheapest 1g 30s 0c), "
               "then list at 1g 65s 0c for 24 h." in buys[0]),
              ("the panel beside the auction house shows it", frame is not None and "buy 50 at" in frame.rows[1].text.shown_text
               and frame.rows[2].name is None)]
    buys, _, _, _ = run(plan % "", bought=35)
    checks.append(("what you bought since the plan was made comes off the number", len(buys) == 1 and "up to 15 at" in buys[0]))
    buys, _, _, _ = run((plan % "").replace("quick = 1000000", "quick = 300000"))
    checks.append(("never more than the plan's free gold", len(buys) == 1 and "up to 21 at" in buys[0]))
    two = (plan % "").replace("items = {", 'items = { [12359] = { limit = 20000, units = 5, pot = "weekly" },')
    buys, _, _, _ = run(two)
    checks.append(("the gold is shared: the better buy first, and the quick trades have a pot of their own",
                   len(buys) == 2 and "Thorium Bar" in buys[0] and "up to 0" not in "".join(buys)))
    _, _, _, sim = run("AHSnapshotPlanData = nil", setup="SIM.vendor[12820] = 99999")
    checks.append(("a price under the vendor price in the item's data is never offered as a deal",
                   not any("vendor" in x.lower() for x in sim.log.values())))
    fell = (plan % "").replace("limit = 13800,", "limit = 13800, usual = 20000,")
    buys, frame, lua, sim = run(fell)
    checks.append(("most of the offer far under its usual price: no BUY, but a warning to find out why",
                   not buys and frame is None and any("CHECK FIRST" in x and "Winterfall Firewater fell to 1g 30s 0c (usual 2g 0s 0c)"
                                                      in x for x in sim.log.values())))
    buys, _, _, sim = run((plan % "").replace("limit = 13800,", "limit = 13800, usual = 19000,"))
    checks.append(("a few units far under it are still a buy", len(buys) == 1 and not any("CHECK FIRST" in x for x in sim.log.values())))
    timed = (plan % ', when = "Tue 14:30"').replace('pot = "quick"', 'pot = "timed"')
    buys, _, _, _ = run(timed.replace("quick = 1000000", "quick = 0, timed = 300000"))
    checks.append(("a timed trade has its own pot, and says when to list",
                   len(buys) == 1 and "up to 21 at" in buys[0] and "for 24 h from Tue 14:30." in buys[0]))
    buys, _, _, _ = run(timed)
    checks.append(("without gold for the timed trades none is offered", len(buys) == 0))
    buys, _, _, _ = run((plan % "").replace("weekly = 2000000", "weekly = 0"))
    checks.append(("an empty weekend pot does not stop quick buys", len(buys) == 1))
    for label, p in (("a plan over 36 h old gives no advice", (plan % "").replace("NOW - 3600", "NOW - 140000")),
                     ("before its buying window an item is not shown", plan % ", from = NOW + 5000, to = NOW + 9000"),
                     ("after its buying window neither", plan % ", from = NOW - 9000, to = NOW - 5000"),
                     ("nothing under the limit: no line", (plan % "").replace("13800", "12999")),
                     ("no plan file: no line", "AHSnapshotPlanData = nil"),
                     ("a damaged plan file breaks nothing", "AHSnapshotPlanData = { items = 5 }"),
                     ("a damaged entry breaks nothing", "AHSnapshotPlanData = { made = NOW, items = { [12820] = 'x', [12359] = { limit = 'y' } } }")):
        buys, frame, _, sim = run(p)
        checks.append((label, not buys and frame is None and len(sim.errors) == 0
                       and not any("Error while" in x for x in sim.log.values())))
    _, _, lua, sim = run(plan % "")
    lua.globals().SlashCmdList.AHSNAPSHOT("buys off")
    checks.append(("/ahs buys off hides the panel and says how old the list is", not lua.globals().AHSnapshotBuyList.visible
                   and any("Buy list is off: 1 items, 6" in x for x in sim.log.values())))
    return checks


def trade_checks(epoch: int) -> list[tuple[str, bool]]:
    """The addon records what the player buys, posts and sells, once each, from hooks and events."""
    lua, sim = new_runtime()
    sim.epoch = epoch
    sim.baseNames = lua.table_from({15216: "Ornate Mithril Boots"})
    sim.baseLoaded = lua.table_from({15216: True})
    g = lua.globals()
    ah = g.C_AuctionHouse

    def trades():
        return [t.split("|") for t in g.AHSnapshotDB.trades.values()]

    def last():
        return trades()[-1][2:]

    checks = []
    ah.StartCommoditiesPurchase(12820, 70)
    sim.fire("COMMODITY_PRICE_UPDATED", 13600, 952000)
    checks.append(("a quote alone records nothing", trades() == []))
    ah.ConfirmCommoditiesPurchase(12820, 70)
    sim.fire("COMMODITY_PURCHASE_FAILED")
    sim.fire("COMMODITY_PURCHASE_SUCCEEDED")
    checks.append(("a failed purchase records nothing", trades() == []))
    ah.StartCommoditiesPurchase(12820, 70)
    sim.fire("COMMODITY_PRICE_UPDATED", 13600, 952000)
    ah.ConfirmCommoditiesPurchase(12820, 70)
    sim.fire("COMMODITY_PURCHASE_SUCCEEDED")
    checks.append(("commodity purchase recorded with the total paid",
                   len(trades()) == 1 and last() == ["B", "12820", "70", "952000", ""]
                   and trades()[0][:2] == ["1", str(epoch)]))

    boots = "|cff1eff00|Hitem:15216::::::1017:0:60:::::::::|h[Ornate Mithril Boots of the Bear]|h|r"
    sim.auctionInfo = lua.table_from({77: lua.table_from({"itemKey": lua.table_from({"itemID": 15216}),
                                                          "itemLink": boots, "quantity": 1})})
    ah.PlaceBid(77, 300000)
    n = len(trades())
    sim.fire("AUCTION_HOUSE_PURCHASE_COMPLETED", 77)
    checks.append(("item buyout recorded once it completes, keyed by its suffix",
                   n == 1 and last() == ["B", "15216:of the Bear", "1", "300000", ""]))

    potion = lua.table_from({"itemID": 12820, "link": "|cffffffff|Hitem:12820::|h[Winterfall Firewater]|h|r"})
    ah.PostCommodity(potion, 1, 70, 17000)
    sim.fire("AUCTION_HOUSE_AUCTION_CREATED", 5)
    sim.fire("AUCTION_HOUSE_AUCTION_CREATED", 6)
    checks.append(("a post is recorded once, with the price per unit and the duration",
                   len(trades()) == 3 and last() == ["P", "12820", "70", "17000", "1"]))
    ah.PostItem(lua.table_from({"itemID": 15216, "link": boots}), 2, 1, 100, 400000)
    sim.fire("AUCTION_HOUSE_AUCTION_CREATED", 7)
    checks.append(("an item post uses its buyout, not its bid", last() == ["P", "15216:of the Bear", "1", "400000", "2"]))

    def mails(*rows):
        sim.mail = lua.table_from([lua.table_from(r) for r in rows])
        sim.fire("MAIL_INBOX_UPDATE")

    sale = dict(kind="seller", name="Winterfall Firewater", gross=170000, deposit=100, cut=8500, count=10, money=161600)
    other = dict(kind="seller", name="Dark Rune", gross=29000, deposit=100, cut=1450, count=1, money=27650)
    won = dict(kind="buyer", name="Dark Rune", gross=24000, deposit=0, cut=0, count=1, money=0)
    for m, stack in ((sale, " (10)"), (other, "")):
        m["subject"] = f"Auction successful: {m['name']}{stack}"
    won["subject"] = "Auction won: Dark Rune"
    n = len(trades())
    mails(sale, sale, won, other)
    g.TakeInboxMoney(1)
    g.TakeInboxMoney(1)            # asked again before the server answered
    mails(sale, sale, won, other)  # an update that changed nothing
    g.TakeInboxMoney(1)
    checks.append(("a sale is recorded from the mail with its cut, once however often it is asked for",
                   len(trades()) == n + 1 and last() == ["S", "n:Winterfall Firewater", "10", "170000", "8500"]))
    mails(sale, won, other)        # the first is gone; the next equal one moved up
    g.TakeInboxMoney(1)
    checks.append(("an equal sale in the next mail counts as its own", len(trades()) == n + 2))
    mails(won, other)
    g.AutoLootMailItem(1)
    g.AutoLootMailItem(2)
    checks.append(("a won auction's mail is not a sale; auto-loot records the sale after it",
                   len(trades()) == n + 3 and last() == ["S", "n:Dark Rune", "1", "29000", "1450"]))
    mails(won)
    mails(sale)
    g.TakeInboxMoney(1)
    checks.append(("an equal sale that arrives later is recorded", len(trades()) == n + 4))
    mails(won)                     # the server answered: that sale is gone
    gift = dict(subject="Here is your gold", money=5000)
    mails({k: sale[k] for k in ("subject", "money")}, gift, dict(subject="Auction expired: Dark Rune", money=0))
    for i in (1, 2, 3):
        g.AutoLootMailItem(i)
    checks.append(("a sale mail whose invoice is not loaded is recorded from its subject and money; other mail is not",
                   len(trades()) == n + 5 and last() == ["S", "n:Winterfall Firewater", "10", "161600", ""]))
    checks.append(("sequence numbers never repeat", len({t[0] for t in trades()}) == len(trades())))

    slash = g.SlashCmdList.AHSNAPSHOT
    slash("trades")
    checks.append(("/ahs trades shows the count and the latest trades",
                   any("9 of your trades recorded" in line for line in sim.log.values())
                   and any("sold Winterfall Firewater x10, 17.00g" in line for line in sim.log.values())))
    slash("clear yes")
    slash("trades off")
    n = len(trades())
    ah.StartCommoditiesPurchase(12820, 5)
    ah.ConfirmCommoditiesPurchase(12820, 5)
    sim.fire("COMMODITY_PURCHASE_SUCCEEDED")
    checks.append(("trades off records nothing, and clearing snapshots keeps the trades", n == 9 and len(trades()) == 9))
    slash("trades on")
    lua.execute("for i = 1, 2100 do C_AuctionHouse.StartCommoditiesPurchase(1, 1); "
                "C_AuctionHouse.ConfirmCommoditiesPurchase(1, 1); SIM.fire('COMMODITY_PURCHASE_SUCCEEDED') end")
    checks.append(("only the newest 2000 trades are kept; an unreported price stays empty",
                   len(trades()) == 2000 and trades()[-1] == ["2109", str(epoch), "B", "1", "1", "", ""]))
    lua.execute("function GetInboxInvoiceInfo() error('boom') end")
    sim.fire("MAIL_INBOX_UPDATE")
    sim.fire("MAIL_INBOX_UPDATE")
    checks.append(("a failure while tracking is reported once and breaks nothing",
                   len(sim.errors) == 0 and sum("Could not record a trade" in x for x in sim.log.values()) == 1))
    return checks


def main() -> None:
    global lupa
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "sim" / "AHSnapshot.lua"))
    ap.add_argument("--days", type=int, default=4)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--lua", default="luajit21", choices=["luajit21", "lua51"],
                    help="Lua runtime; lua51 is closest to WoW's interpreter speed")
    ap.add_argument("--stress", type=int, metavar="N", help="instead: one scan of N auctions, timed")
    ap.add_argument("--distinct", type=int, default=9000)
    ap.add_argument("--cached", type=float, default=0.2, help="fraction of items already in the item cache")
    ap.add_argument("--load-spacing", type=float, default=0.002, help="seconds between item-data answers")
    args = ap.parse_args()

    lupa = importlib.import_module(f"lupa.{args.lua}")
    if args.stress:
        stress(args.stress, args.distinct, args.cached, args.load_spacing)
        return

    rng = random.Random(args.seed)

    # Upgrade path: a 0.2.x file with the old 150-snapshot default drops to 30.
    old = lupa.LuaRuntime(unpack_returned_tuples=True)
    old.execute(MOCK)
    old.execute('AHSnapshotDB = { version = 2, settings = { autoScan = true, maxSnapshots = 150 }, '
                'items = {}, snapshots = {} }')
    old.execute(ADDON.read_text(encoding="utf-8").replace("local ADDON_NAME = ...", 'local ADDON_NAME = "AHSnapshot"'))
    old.globals().SIM.fire("ADDON_LOADED", "AHSnapshot")
    upgraded = old.globals().AHSnapshotDB
    upgrade_ok = upgraded.settings.maxSnapshots == 30 and upgraded.version == 3

    # Scans that versions before 0.7.0 saved as plain tables are packed at login, so the file stays
    # far below the 262,144 different values the game's Lua can load.
    old = lupa.LuaRuntime(unpack_returned_tuples=True)
    old.execute(MOCK)
    old.execute("""
      AHSnapshotDB = { version = 3, settings = {}, items = {}, snapshots = {} }
      for s = 1, 20 do
        local items = {}
        for i = 1, 15000 do items[tostring(i)] = "1,1," .. (s * 100000 + i) end
        AHSnapshotDB.snapshots[s] = { kv = 3, t = s, items = items, listings = { ["7"] = "500:1,600:" } }
      end
      AHSnapshotDB.snapshots[21] = { kv = 3, t = 21, items = {} }""")
    old.execute(ADDON.read_text(encoding="utf-8").replace("local ADDON_NAME = ...", 'local ADDON_NAME = "AHSnapshot"'))
    old.globals().SIM.fire("ADDON_LOADED", "AHSnapshot")
    packed = old.globals().AHSnapshotDB.snapshots
    text = serialize(old.globals().AHSnapshotDB)
    reload = importlib.import_module("lupa.lua51").LuaRuntime()
    reload.execute("AHSnapshotDB = " + text)
    pack_ok = (len(old.globals().SIM.errors) == 0 and len(packed) == 21
               and unpacked(packed[20], "items") == {str(i): f"1,1,{2000000 + i}" for i in range(1, 15001)}
               and unpacked(packed[20], "listings") == {"7": "500:1,600:"} and len(packed[21]["items"]) == 0
               and max(len(x) for x in packed[20]["items"].values()) < 51000
               and len(reload.globals().AHSnapshotDB.snapshots) == 21)

    lua, sim = new_runtime()
    lua.globals().SlashCmdList.AHSNAPSHOT("max 500")  # keep every simulated visit

    gear_price = {1017: 1.0, 1205: 1.6}  # "of the Monkey" sells for more
    base_names = {item_id: name for item_id, name, *_ in ITEMS + THIN_ITEMS}
    sim.baseNames = lua.table_from(base_names)
    sim.vendor = lua.table_from(VENDOR)
    # an item saved by addon 0.4 (no vendor price yet)
    lua.execute('AHSnapshotDB.items["12359"] = { n = "Thorium Bar", q = 1 }')
    start = datetime.now().replace(minute=0, second=0, microsecond=0) - timedelta(days=args.days)
    visits = []
    t = start
    while t < start + timedelta(days=args.days):
        visits.append(t)
        t += timedelta(hours=rng.choice([2, 3, 4]), minutes=rng.randint(0, 50))

    checks = [("old 150-snapshot limit upgraded to 30", upgrade_ok),
              ("scans saved by older versions are packed at login; 300,000 different prices still load", pack_ok)]
    for i, when in enumerate(visits):
        sim.epoch = int(when.timestamp()) - int(sim.clock)
        night = when.hour >= 22 or when.hour < 6
        sim.auctions = to_lua(lua, make_auctions(rng, night, gear_price))
        sim.loaded = lua.table_from({13926: True, 15216: True, 12359: True})  # others need loading
        before = len(lua.globals().AHSnapshotDB.snapshots)

        if i == 2:
            # Auctionator started the scan itself: we must not call ReplicateItems, but still record it.
            lua.execute("Auctionator = { SavedState = { TimeOfLastReplicateScan = time() } }")
            calls = sim.replicateCalls
            sim.fire("AUCTION_HOUSE_SHOW")
            sim.run(1)
            lua.globals().C_AuctionHouse.ReplicateItems()  # Auctionator's call
            sim.run(60)
            checks.append(("auctionator-triggered scan recorded",
                           len(lua.globals().AHSnapshotDB.snapshots) == before + 1
                           and sim.replicateCalls == calls + 1))
            lua.execute("Auctionator = nil")
        elif i == 1:
            # A goblin auction house (Booty Bay) is its own market; GetRealmName() is empty there.
            sim.zone, sim.subzone, sim.map, sim.npc, sim.realmName = "Stranglethorn Vale", "Booty Bay", 1434, 2622, ""
            sim.fire("AUCTION_HOUSE_SHOW")
            sim.zone, sim.subzone, sim.map, sim.npc = "Orgrimmar", "The Valley of Strength", 1454, 8673
            sim.run(60)
            snap = lua.globals().AHSnapshotDB.snapshots[before + 1]
            checks.append(("goblin AH snapshot tagged Neutral", snap is not None and snap["house"] == "Neutral"
                           and snap["faction"] == "Horde" and snap["map"] == 1434 and snap["npc"] == 2622
                           and snap["subzone"] == "Booty Bay"))
            checks.append(("empty realm name falls back to the normalized name",
                           snap is not None and snap["realm"] == "Testrealm" and snap["realmID"] == 4))
            sim.realmName = None
        else:
            sim.fire("AUCTION_HOUSE_SHOW")
            sim.run(60)
            checks.append((f"visit {i} recorded", len(lua.globals().AHSnapshotDB.snapshots) == before + 1))

        if i == 0:
            # Re-open within 15 minutes: must not call ReplicateItems again.
            sim.fire("AUCTION_HOUSE_CLOSED")
            calls = sim.replicateCalls
            sim.run(120)
            sim.fire("AUCTION_HOUSE_SHOW")
            sim.run(30)
            checks.append(("cooldown respected", sim.replicateCalls == calls))
        sim.fire("AUCTION_HOUSE_CLOSED")
        sim.run(16 * 60)

    # Slash commands shouldn't error.
    for cmd in ["status", "auto", "auto on", "repeat", "repeat on", "max 500", "clear", "help"]:
        lua.globals().SlashCmdList.AHSNAPSHOT(cmd)

    # Cross-check one snapshot's stats against an independent Python computation.
    db = lua.globals().AHSnapshotDB
    last = db.snapshots[len(db.snapshots)]
    auctions = [dict(a) for a in sim.auctions.values()]
    bear = [a for a in auctions if a["itemID"] == 15216 and ":1017:" in a["link"] and a["buyout"] > 0]
    units = sorted(a["buyout"] / a["count"] for a in bear)
    last_items = unpacked(last, "items")
    encoded = last_items["15216:of the Bear"].split(",")
    checks.append(("suffix item keyed separately", "15216:of the Monkey" in last_items
                   and "15216" not in last_items))
    checks.append(("snapshot tagged with key scheme 3", last["kv"] == 3 and db["version"] == 3))
    checks.append(("faction auction house tagged with its faction and location",
                   last["house"] == "Horde" and last["zone"] == "Orgrimmar" and last["npc"] == 8673))
    first = unpacked(db.snapshots[1], "items")
    checks.append(("no merged plain key for suffix item, even on first scan", "15216" not in list(first.keys())))
    checks.append(("single-auction items named", all(k in list(db["items"].keys()) for k in first.keys())))
    checks.append(("min matches", int(encoded[2]) == round(units[0])))
    checks.append(("p50 matches", int(encoded[5]) == round(units[(len(units) + 1) // 2 - 1])))
    checks.append(("names captured", db["items"]["15216:of the Monkey"]["n"] == "Ornate Mithril Boots of the Monkey"
                   and db["items"]["13468"]["n"] == "Black Lotus"))
    checks.append(("late-loading items recorded", "13468" in last_items))
    checks.append(("ghost item skipped", "999999" not in last_items))

    # Vendor sell prices (GetItemInfo's 11th value), stored per item key.
    items = db["items"]
    checks.append(("vendor price recorded from GetItemInfo's 11th value",
                   items["13468"]["v"] == 1000 and items["14047"]["v"] == 400))
    checks.append(("every suffix of an item gets the item's vendor price",
                   items["15216:of the Bear"]["v"] == 1_2345 and items["15216:of the Monkey"]["v"] == 1_2345))
    checks.append(("vendor price 0 kept as 0", items["14344"]["v"] == 0))
    checks.append(("unknown vendor price left out", items["13926"]["v"] is None and items["13926"]["n"] == "Golden Pearl"))
    checks.append(("vendor price added to an item saved by an older version",
                   items["12359"]["v"] == 600 and items["12359"]["n"] == "Thorium Bar"))

    # Individual listings of thin single-unit items.
    listings = unpacked(last, "listings")
    expected = expected_listings(auctions)
    checks.append(("listings match an independent computation", listings == expected))
    checks.append(("thin item listed with each buyout and time-left band, bid-only left out",
                   listings.get("13965", "").count(",") == 2
                   and [p.split(":")[0] for p in listings.get("13965", "").split(",")] == ["1180000", "1250000", "1400000"]
                   and all(p.split(":")[1] in "0123" and p.split(":")[1] for p in listings.get("13965", ":").split(","))))
    checks.append(("item with exactly 6 auctions listed", listings.get("12793", "").count(",") == 5))
    checks.append(("item over the 6-auction limit not listed", "13340" not in listings))
    checks.append(("item with a stack among its auctions not listed", "14344" not in listings))
    checks.append(("item with every auction under the 50 silver floor not listed", "12361" not in listings))
    checks.append(("cheap deal under the floor keeps its item listed, cheapest first",
                   [p.split(":")[0] for p in listings.get("7909", "").split(",")] == ["4999", "6000"]))
    checks.append(("item at the 50 silver floor listed", listings.get("7910", "").startswith("5000:")))
    checks.append(("summary format unchanged for listed items",
                   last_items["13965"] == "3,3,1180000,1180000,1180000,1250000,1400000"
                   and all(len(v.split(",")) == 7 for v in last_items.values())))
    checks.append(("every snapshot carries listings", all(s["listings"] is not None for s in db.snapshots.values())))

    # Clients without GetReplicateItemTimeLeft, or where it fails: bands recorded as unknown.
    for label, setup in [("missing", "C_AuctionHouse.GetReplicateItemTimeLeft = nil"),
                         ("failing", "function C_AuctionHouse.GetReplicateItemTimeLeft() "
                                     "SIM.timeLeftCalls = SIM.timeLeftCalls + 1; error('not available') end")]:
        alt, alt_sim = new_runtime()
        alt.execute(setup)
        alt_sim.epoch = int(start.timestamp())
        alt_sim.baseNames = alt.table_from(base_names)
        alt_sim.vendor = alt.table_from(VENDOR)
        alt_auctions = make_auctions(random.Random(args.seed), False, gear_price)
        alt_sim.auctions = to_lua(alt, alt_auctions)
        alt_sim.loaded = alt.table_from({13926: True, 15216: True, 12359: True})
        alt_sim.fire("AUCTION_HOUSE_SHOW")
        alt_sim.run(60)
        snaps = alt.globals().AHSnapshotDB.snapshots
        got = unpacked(snaps[1], "listings") if len(snaps) else None
        checks.append((f"time left recorded as unknown when GetReplicateItemTimeLeft is {label}",
                       len(alt_sim.errors) == 0 and got == expected_listings(alt_auctions, unknown_band=True)
                       and got.get("13965", "").endswith(":")))
        if label == "failing":
            checks.append(("a failing GetReplicateItemTimeLeft is called only once per scan",
                           alt_sim.timeLeftCalls == 1))

    checks.append(("normal snapshots have no unreadable auctions and no close time",
                   all(s["pendingNoInfo"] == 0 and s["closedAfter"] is None for s in db.snapshots.values())))
    checks.extend(unreadable_checks(args.seed, base_names, gear_price, int(start.timestamp())))
    checks.extend(repeat_checks(args.seed, base_names, gear_price, int(start.timestamp())))
    checks.extend(trade_checks(int(start.timestamp())))
    checks.extend(buy_list_checks(args.seed, base_names, gear_price, int(start.timestamp())))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\nAHSnapshotDB = " + serialize(db) + "\n", encoding="utf-8")

    log = list(sim.log.values())
    print("Addon chat output (first 12 lines):")
    for line in log[:12]:
        print("  ", line.replace("|cff33ff99", "").replace("|r", ""))
    print(f"\n{len(visits)} visits simulated, {len(db.snapshots)} snapshots saved -> {out}")
    listing_bytes = len(serialize(last["listings"]))
    print(f"Last snapshot: {len(serialize(last)):,} bytes, of which listings {listing_bytes:,} "
          f"({sum(v.count(',') + 1 for v in listings.values())} listings on {len(listings)} items)")
    failed = [name for name, ok in checks if not ok]
    for name, ok in checks:
        print(f"  [{'ok' if ok else 'FAIL'}] {name}")
    if failed:
        raise SystemExit(f"{len(failed)} checks failed")


if __name__ == "__main__":
    main()
