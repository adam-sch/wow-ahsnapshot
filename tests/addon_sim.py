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
import re
import time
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
SIM.faction = "Horde"
function UnitFactionGroup() return SIM.faction end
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
function FrameMT:HookScript(k, fn) local old = self.scripts[k]; self.scripts[k] = function(...) if old then old(...) end; fn(...) end end
function FrameMT:GetName() return self.name end
function FrameMT:SetSize(w, h) self.w, self.h = w, h end
function FrameMT:SetHeight(h) self.h = h end
function FrameMT:SetPoint() end
function FrameMT:SetText(t) self.shown_text = t end
function FrameMT:Show() self.visible = true end
function FrameMT:Hide() self.visible = false end
function FrameMT:IsShown() return self.visible end
for _, name in ipairs({ "SetJustifyH", "SetWordWrap", "SetClampedToScreen", "SetMovable", "EnableMouse", "RegisterForDrag",
                        "ClearAllPoints", "SetTextColor", "SetAllPoints", "SetColorTexture", "StartMoving",
                        "StopMovingOrSizing", "SetTexture", "SetTexCoord" }) do FrameMT[name] = function() end end
function FrameMT:CreateTexture() return setmetatable({ events = {}, scripts = {} }, FrameMT) end
function FrameMT:GetLeft() return 500 end
function FrameMT:GetRight() return 480 end
function FrameMT:GetTop() return 700 end
function FrameMT:CreateFontString() return setmetatable({ events = {}, scripts = {} }, FrameMT) end
function FrameMT:Enable() self.enabled = true end
function FrameMT:Disable() self.enabled = false end
function CreateFrame(kind, name, parent)
  local f = setmetatable({ events = {}, scripts = {} }, FrameMT)
  table.insert(SIM.frames, f)
  f.parent = parent
  if name then _G[name], f.name = f, name end
  return f
end
AuctionHouseFrame = CreateFrame("Frame")
GameTooltip = CreateFrame("Frame", "GameTooltip")
function GameTooltip:NumLines() return #(self.lines or {}) end
for i = 1, 60 do _G["GameTooltipTextLeft" .. i] = CreateFrame("Frame") end
function GameTooltip:SetOwner() end
function GameTooltip:AddLine(text) self.lines = self.lines or {}; table.insert(self.lines, text) end
function GameTooltip:AddDoubleLine(a, b) self:AddLine(a .. " | " .. b) end
Enum = Enum or {}
Enum.TooltipDataType = { Item = 0 }
TooltipDataProcessor = { AddTooltipPostCall = function(_, f) SIM.tooltip = f end }
-- as text: a meter reads [===---], the room for the bars is dropped
function SIM.hover(id)
  GameTooltip.lines = {}
  if GameTooltip.scripts.OnTooltipCleared then GameTooltip.scripts.OnTooltipCleared(GameTooltip) end
  SIM.tooltip(GameTooltip, { id = id })
  local out = {}
  for _, line in ipairs(GameTooltip.lines) do
    if line ~= " " then out[#out + 1] = (line:gsub("|T.-|t", ""):gsub("^  ", "")) end
  end
  return table.concat(out, "\n")
end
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
SIM.baseNames, SIM.vendor, SIM.stack = {}, {}, {}
function C_Item.DoesItemExistByID(id) return id ~= 999999 end
-- Like the real client: the base item's info is cached separately from an auction's
-- item; the first lookup returns nothing and starts loading it.
SIM.baseLoaded, SIM.baseLoading = {}, {}
function C_Item.GetItemInfo(id)
  if SIM.baseLoaded[id] then
    local name = SIM.baseNames[id]
    if name == nil then return end
    -- name, link, quality, itemLevel, minLevel, type, subType, stackCount, equipLoc, texture, sellPrice
    return name, "|Hitem:" .. id .. "|h[" .. name .. "]|h", 2, 60, 55, "Armor", "Plate", SIM.stack[id] or 20, "INVTYPE_FEET",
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
-- bags: { itemID, count, bound }, all in the backpack; the game's own deposit figure when SIM.deposit is set
SIM.bags, SIM.money, SIM.newMail = {}, 5000000, false
C_Container = {
  GetContainerNumSlots = function(bag) return bag == 0 and #SIM.bags or 0 end,
  GetContainerItemInfo = function(bag, slot)
    local b = SIM.bags[slot]
    return b and { itemID = b[1], stackCount = b[2], isBound = b[3] or false } or nil
  end,
}
function GetMoney() return SIM.money end
function HasNewMail() return SIM.newMail end
function C_AuctionHouse.CalculateCommodityDeposit(id, code, units) return SIM.deposit and SIM.deposit(id, code, units) end
-- the overview as text, as it is drawn: "left | right" per line, the card with its bars as numbers
function SIM.overview()
  local panel, out = AHSnapshotOverview, {}
  if not panel or not panel.visible then return nil end
  local function T(text) return text and text.shown_text or "" end
  local function Say(left, right) if left ~= "" or right ~= "" then out[#out + 1] = left .. (right ~= "" and " | " .. right or "") end end
  Say("AH overview", T(panel.when))
  local card = panel.card
  if card.visible then
    Say("[" .. T(card.verb) .. "] " .. T(card.name), T(card.price))
    Say("  " .. T(card.each), "")
    Say("  " .. (T(card.rate) ~= "" and T(card.rate) .. " " or "") .. T(card.chance), card.fill.visible and "meter " .. card.fill.w or "")
    for _, line in ipairs(card.lines) do if T(line) ~= "" then Say("  " .. T(line), "") end end
    if card.chart.visible then
      local bars = {}
      for i, bar in ipairs(card.chart.bars) do bars[i] = T(card.chart.letters[i]) .. (bar.visible and bar.h or "-") end
      Say("  " .. table.concat(bars, " "), T(card.week))
    end
  end
  for _, line in ipairs(panel.lines) do
    if line.visible then
      if T(line.title) ~= "" then Say(T(line.title), T(line.note)) else
        Say("  " .. T(line.left), (T(line.rate) ~= "" and T(line.rate) .. " | " or "") .. T(line.right))
      end
    end
  end
  Say(T(panel.listed), T(panel.sold))
  return (table.concat(out, "\n"):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""))
end
-- what the panel adds to the tooltips of its items, one line each
function SIM.tips()
  local out, panel = {}, AHSnapshotOverview
  for _, line in ipairs({ panel.card, unpack(panel.lines) }) do
    for i = 1, 5 do if line.visible and line.tips and line.tips[i] then out[#out + 1] = line.tips[i] end end
  end
  return table.concat(out, "\n")
end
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
                                 buyout=buyout, link=link, band=rng.randint(1, 4), key=key))
    for item_id, name, quality, sales in THIN_ITEMS:
        for count, buyout in sales:
            auctions.append(dict(itemID=item_id, name=name, quality=quality, count=count, buyout=buyout,
                                 link=f"|cffa335ee|Hitem:{item_id}::::::::60:::::::::|h[{name}]|h|r",
                                 band=rng.randint(1, 4), key=str(item_id)))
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


def addon_source() -> str:
    return ADDON.read_text(encoding="utf-8").replace("local ADDON_NAME = ...", 'local ADDON_NAME = "AHSnapshot"')


def new_runtime():
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(MOCK)
    sim = lua.globals().SIM
    lua.execute(addon_source() + "\nSIM.chance = Chance")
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
                    buyout = math.random(1000) == 1 and 0 or unit * count, band = math.random(1, 4),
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


def clock(t: int) -> str:
    return f"{datetime.fromtimestamp(t).day} {datetime.fromtimestamp(t):%b %H:%M}"


def shows(text: str, count, name: str, price: str) -> bool:
    """Whether the panel has an item, as a row or on its card, with that count and price."""
    return re.search(rf"^(?:  {count} {name}|\[(?:Buy|List) {count}\] {name}) \|(?: [^|]+ \|)? {price}$", text, re.M) is not None


def buying(text: str) -> bool:
    return re.search(r"^(Buy now|\[Buy )", text, re.M) is not None


def listing(text: str) -> bool:
    return re.search(r"^(List now|\[List )", text, re.M) is not None


def find_checks(seed: int, base_names: dict, gear_price: dict, epoch: int) -> list[tuple[str, bool]]:
    """What a scan finds worth buying: dumped stacks and the analyzer's buys, and nothing that only looks cheap."""
    LEATHER = 8170

    def run(plan: str, offers=((60, 700), (400, 1100), (900, 1300)), setup: str = "", item: int = LEATHER, vendor: int = 0, stack: int = 200):
        lua, sim = new_runtime()
        sim.epoch, sim.faction = epoch, "Alliance"
        sim.baseNames = lua.table_from({**base_names, item: "Rugged Leather"})
        sim.vendor = lua.table_from({**VENDOR, item: vendor})
        sim.stack = lua.table_from({item: stack})
        lua.execute(plan.replace("NOW", str(epoch)))
        lua.execute(setup)
        rows = make_auctions(random.Random(seed), False, gear_price)
        rows += [dict(itemID=item, name="Rugged Leather", quality=1, count=n, buyout=p * n, band=2, key=str(item),
                      link=f"|cffffffff|Hitem:{item}::|h[Rugged Leather]|h|r") for n, p in offers]
        sim.auctions = to_lua(lua, rows)
        sim.loaded = lua.table_from({13926: True, 15216: True, 12359: True})
        sim.fire("AUCTION_HOUSE_SHOW")
        sim.run(60)
        return [x for x in sim.log.values() if "BUY|r" in x], sim.overview(), lua, sim

    # usual price 11 s; 0.95 x 11 s / 1.15 = 9.08 s is the most to pay
    plan = "AHSnapshotPlanData = { made = NOW - 3600, guide = {}, layers = { [8170] = { 1100, 900 } } }"
    dumped = ((300, 700), (8000, 1100), (900, 1300))
    buys, frame, lua, sim = run(plan, dumped)
    gain = 300 * (1100 * 0.95 - 700)
    checks = [("a stack dumped far under a normal market is found, with its cost, price and gain",
               len(sim.errors) == 0 and len(buys) == 1 and "300 Rugged Leather at up to 9s 8c each, about 21g in all" in buys[0]
               and "to sell at once at 11s, 2 h: up to +10g 35s after fees" in buys[0] and gain == 103500),
              ("the overview shows it first", "[Buy 300] Rugged Leather | 9s 8c\n  each, at most\n  dumped cheap\n  about 21g now\n  sell at 11s\n  at once, for 2 h\n  up to +10g" in frame)]
    for label, offers in (("the whole market is down: no bargain", ((300, 700), (8000, 720), (900, 1300))),
                          ("a small stack: not worth the effort", ((60, 700), (8000, 1100))),
                          ("a little under the market: no", ((300, 960), (8000, 1100))),
                          ("a normal market: no", ((8000, 1100),))):
        buys, _, _, sim = run(plan, offers)
        checks.append((label, not buys and len(sim.errors) == 0))
    buys, _, _, _ = run(plan.replace("900 }", "100 }"), dumped)
    checks.append(("no more than one seller gets rid of", not buys))
    buys, _, _, _ = run(plan.replace("{ 1100, 900 }", "{ 110000, 900 }"), ((300, 60000), (14000, 110000)))
    checks.append(("no more than 150 g in one trade", len(buys) == 1 and "25 Rugged Leather" in buys[0]))
    buys, _, _, _ = run(plan, dumped, setup="SIM.money = 140000")
    checks.append(("no more than you can pay, with its share of the gain", len(buys) == 1 and "200 Rugged Leather" in buys[0] and "+6g 90s" in buys[0]))
    buys, _, _, _ = run(plan, dumped, vendor=5000)
    checks.append(("a deposit that eats the gain: no", not buys))
    _, _, lua, sim = run(plan.replace("guide = {}", "guide = { [8170] = { 900, 1150, 0, 2, 1200 } }"), dumped)
    lua.eval("C_AuctionHouse.StartCommoditiesPurchase")(LEATHER, 300)
    sim.fire("COMMODITY_PRICE_UPDATED", 700, 210000)
    lua.eval("C_AuctionHouse.ConfirmCommoditiesPurchase")(LEATHER, 300)
    sim.fire("COMMODITY_PURCHASE_SUCCEEDED")
    sim.bags = to_lua(lua, [[LEATHER, 300, False]])
    sim.fire("BAG_UPDATE_DELAYED")
    sim.run(1)
    text = sim.overview()
    checks.append(("once bought it is not offered again, but to be listed at once at the price it had before",
                   not buying(text) and shows(text, 300, "Rugged Leather", "11s") and "what it cost before" in text))
    buy = ("AHSnapshotPlanData = { made = NOW - 3600, guide = {}, buys = { [8170] = { kind = 'evening', limit = 1100, sell = 1500, units = 400, hours = 8, "
           "from = NOW - 100, to = NOW + 9000, list = NOW + 10000, last = NOW + 15000, why = 'dearer in the evening on 4 of the last 5 days' } } }")
    buys, frame, lua, sim = run(buy, ((2000, 1050), (2000, 1200)))
    checks.append(("an evening item at its price: buy, and list later", len(buys) == 1 and "400 Rugged Leather at up to 11s each, about 42g in all" in buys[0]
                   and "+12g" in buys[0] and "8 h: up to" in buys[0]))
    checks.append(("its tooltip says up to what, and when to sell", lua.eval("SIM.hover")(LEATHER).startswith("Buy | up to 11s\nto sell from ") and "| 15s" in lua.eval("SIM.hover")(LEATHER)))
    buys, _, _, _ = run(buy.replace("guide = {}", "guide = {}, own = { [8170] = { n = 300, cost = 1000, lost = 0, target = 1500 } }"), ((2000, 1050), (2000, 1200)))
    checks.append(("what you hold already comes off", not buys))
    for label, p, offers in (("too dear", buy, ((2000, 1150),)), ("before its hours", buy.replace("NOW - 100", "NOW + 5000"), ((2000, 1050),)),
                             ("after them", buy.replace("to = NOW + 9000", "to = NOW - 10"), ((2000, 1050),)),
                             ("its market has broken", buy, ((2000, 700),)),
                             ("a file over 36 h old", buy.replace("NOW - 3600", "NOW - 140000"), ((2000, 1050),)),
                             ("no file", "AHSnapshotPlanData = nil", dumped),
                             ("a damaged file", "AHSnapshotPlanData = { made = NOW, layers = 5, buys = { [8170] = { limit = 'x' } } }", dumped),
                             ("a damaged entry", "AHSnapshotPlanData = { made = NOW, layers = { [8170] = { 'x' } } }", dumped),
                             ("a file of an older analyzer", "AHSnapshotPlanData = { made = NOW, items = { [8170] = { limit = 2000, units = 50 } } }", dumped)):
        buys, _, _, sim = run(p, offers)
        checks.append((f"no buy: {label}", not buys and len(sim.errors) == 0 and any("Saved snapshot" in x for x in sim.log.values())))
    buys, _, _, _ = run(plan, dumped, setup="SIM.faction = 'Horde'")
    checks.append(("no buy on a Horde character", not buys))
    _, _, lua, _ = run(buy.replace("guide = {}", "guide = { [8170] = { 1000, 1200, 1500, 3, 1300 } }"), ((2000, 700),))
    checks.append(("a broken price is no buy on its tooltip either", "\nBuy | no, the price has just broken\n" in lua.eval("SIM.hover")(LEATHER)))
    _, _, lua, sim = run(plan, dumped)
    lua.eval("SlashCmdList.AHSNAPSHOT")("buys off")
    checks.append(("/ahs buys off", not buying(sim.overview()) and any("are off." in x for x in sim.log.values())))

    guide = ("AHSnapshotPlanData = { made = NOW - 3600, guide = { [8170] = { 1000, 1200, 1500, 3, 900, NOW - 86400, 0, 0, 0, 0, week = { 1300, 1000, 0, 1100, 1200, 1500, 1000 } }, [12359] = { 0, 21000, 0 }, [5530] = 7 }, "
             "own = { [8170] = { n = 5, cost = 900, lost = 0, target = 1200 } } }")
    _, _, lua, sim = run(guide)
    tip = lua.eval("SIM.hover")
    lines = tip(LEATHER).split("\n")
    checks.append(("tooltip: the price now, what yours cost, the usual prices, the trade of a day and the last seven days",
                   re.fullmatch(r"AH at \S+ \| (\S+)", lines[0]) is not None and lines[1:] == ["Yours cost | 9s", "Sell from | 12s", "Usual | 10s to 12s",
                       "Moves a day | about 22,000", "Last 7 days | 2 of 6 days were 10% higher"]))
    parts = ["" if x == " " else x.split(" | ")[0] for x in lua.globals().GameTooltip.lines.values()]
    checks.append(("an empty line before each part, and room for the bars", parts[0] == "" and parts[2:] == ["Yours cost", "", "Sell from", "", "Usual", "Moves a day", "Last 7 days"] + [""] * 5))
    chart = lua.eval("(function() for _, f in ipairs(SIM.frames) do if f.bars and f.parent == GameTooltip then return f end end end)()")
    bars = [(b.h if b.visible else None) for b in chart.bars.values()]
    checks.append(("with a bar for each day, the highest full, a day without prices left out", chart.visible and bars == [23, 17, None, 19, 21, 26, 17]))
    checks.append(("the bars go when another item is shown", tip(12359) != "" and not chart.visible))
    checks.append(("only the prices that are known", tip(12359).split("\n")[1:] == ["Usual | about 2g 10s"]))
    checks.append(("no entry, a damaged one or no item: nothing", tip(1) == "" and tip(5530) == "" and tip(None) == ""))
    lua.eval("SlashCmdList.AHSNAPSHOT")("prices off")
    checks.append(("/ahs prices off hides them", tip(LEATHER) == "Yours cost | 9s\nSell from | 12s"))
    _, _, lua, _ = run(guide.replace("made = NOW - 3600", "made = NOW - 140000"))
    checks.append(("older prices show their age", "Usual (38 h old) | " in lua.eval("SIM.hover")(LEATHER)))
    _, _, lua, _ = run(guide.replace("made = NOW - 3600", "made = NOW - 60, prices = NOW - 140000"))
    checks.append(("a new file with old prices is as old as its prices", "Usual (38 h old) | " in lua.eval("SIM.hover")(LEATHER)))
    _, _, lua, _ = run(guide.replace("made = NOW - 3600", "made = NOW - 300000"))
    checks.append(("over three days old they are not shown", lua.eval("SIM.hover")(LEATHER) == ""))

    # the two confidences: 1,300 units change hands in an hour, so 650 are bought: 7 s and then 11 s each
    rated = ("AHSnapshotPlanData = { made = NOW - 3600, guide = { [8170] = { 1000, 1400, 1500, 3, 1300, 0, 0, 0, 0, 0, 1250, 40, 0.6, "
             "1100, 1150, 1200, 1250, 1300, 0, 1200 } } }")
    _, frame, lua, sim = run(rated, dumped)
    lines = lua.eval("SIM.hover")(LEATHER).split("\n")
    checks.append(("tooltip: how sure a purchase and a listing are", len(sim.errors) == 0 and "Buy | high, up to 11s 25c" in lines
                   and any(re.fullmatch(r"Sell now \| \d+% at 10s 99c", x) for x in lines) and not any("at 14s" in x for x in lines)))
    _, _, lua, sim = run(rated, dumped, setup="AHSnapshotDB.trades = AHSnapshotDB.trades or {}; table.insert(AHSnapshotDB.trades, (GetServerTime() - 600) .. '|' .. (GetServerTime() - 600) .. '|P|8170|5|1100|2')")
    checks.append(("tooltip: your own listing is the cheapest, the next one asks the same", len(sim.errors) == 0
                   and any(re.fullmatch(r"Sell now \| \d+% at 11s", x) for x in lua.eval("SIM.hover")(LEATHER).split("\n"))))
    checks.append(("overview: what is rated high to buy, what it costs and brings", "[Buy 650] Rugged Leather | 11s 25c\n  each, at most\n  high chance of a gain | meter 122\n  about 60g now, 4 slots\n  sell from 14s\n"
                   "  a test: within 3 days" in frame))
    sim.epoch = epoch + 7200
    old = lua.eval("SIM.hover")(LEATHER)
    checks.append(("two hours later only the price to look for", "Buy | good under 11s 25c" in old and "Sell" not in old and "Ratings | need a new scan" in old))
    _, frame, _, _ = run(rated.replace("NOW - 3600", "NOW - 50000"), dumped)
    checks.append(("a file over 12 h old rates no purchase, and says so", not buying(frame) and "Prices 13 h old: no ratings to buy by." in frame))
    _, frame, lua, _ = run(rated.replace("1300, 0, 0, 0, 0, 0, 1250", "200, 0, 0, 0, 0, 0, 1250"), ((300, 900), (8000, 1100)))
    checks.append(("a small trade is no buy, on the tooltip as in the overview", not buying(frame)
                   and re.search(r"Buy \| high, but only a \d+ g trade\n", lua.eval("SIM.hover")(LEATHER)) is not None))
    _, frame, lua, _ = run(rated.replace("1300, 0, 0, 0, 0, 0, 1250", "10, 0, 0, 0, 0, 0, 1250"), dumped)
    checks.append(("one under 5 g gets no row", not buying(frame) and "\nBuy |" not in lua.eval("SIM.hover")(LEATHER)))
    _, frame, _, sim = run(rated.replace("0, 1200 }", "0, 1000 }"), ((400, 900), (250, 1100), (9000, 1100), (900, 1300)))
    checks.append(("only the units at the limit or less are offered, at that limit", "[Buy 400] Rugged Leather | 10s\n  each, at most\n" in frame and "  about 36g now, 2 slots" in frame))
    _, frame, _, sim = run(rated.replace("0, 1200 }", "0, 1000 }"), ((100, 990), (9900, 1050), (900, 1300)))
    checks.append(("too few of them for a trade: only the price to wait for", not buying(frame) and "Buy if it drops to" in frame and "  Rugged Leather | now 10s 41c | 10s" in frame))
    _, _, lua, _ = run(rated.replace("0, 1200 }", "0, 300 }"), dumped)
    checks.append(("one freak listing in the last 24 hours makes no limit", "good under" not in lua.eval("SIM.hover")(LEATHER)))
    _, _, lua, _ = run(rated.replace("guide = {", "own = { [8170] = { n = 5, cost = 'x', target = 1400 } }, guide = { ", 1).replace("3, 1300", "3, 1300"), dumped)
    checks.append(("a damaged number hides its own row only", "Usual | 10s to 14s" in lua.eval("SIM.hover")(LEATHER)))
    lua.execute("AHSnapshotPlanData.own = nil; AHSnapshotDB.trades = { '1|' .. GetServerTime() .. '|B|8170|650|594750|' }; AHSnapshotDB.tradeSeq = 1")
    checks.append(("goods just bought have their cost on the tooltip at once", "Yours cost | 9s 15c" in lua.eval("SIM.hover")(LEATHER)
                   and re.search(r"Or wait for \| \d+% at 14s\n", lua.eval("SIM.hover")(LEATHER)) is not None))
    _, frame, lua, _ = run(rated.replace("1250, 40, 0.6", "2500, 40, 0.6"), dumped)
    checks.append(("nor does a price that has just broken", not buying(frame) and "the price has just broken" in lua.eval("SIM.hover")(LEATHER)))
    _, frame, lua, _ = run(rated.replace("0, 1200 }", "0, 900 }"), ((9000, 1000), (900, 1300)))
    checks.append(("nor one that was cheaper in the last 24 hours, and it says from which price it is good", not buying(frame)
                   and "Buy | coin flip, good under 9s" in lua.eval("SIM.hover")(LEATHER)))
    _, frame, _, _ = run(rated.replace("guide = {", "own = { [8170] = { n = 5, cost = 900, lost = 0, target = 1400 } }, guide = {", 1), dumped)
    checks.append(("what you hold already is not offered again", not buying(frame)))
    # the bags: 5 slots at most, whatever the stack size, and 10 g of goods in them at least
    for stack, price, want in ((20, 1100, "[Buy 100]"), (10, 1100, None), (5, 1100, None), (20, 990, None), (10, 2100, "[Buy 50]")):
        plan = rated if price < 2000 else rated.replace("1000, 1400, 1500", "2000, 2800, 3000").replace("1250, 40", "2500, 40").replace("1100, 1150, 1200, 1250, 1300, 0, 1200", "2200, 2300, 2400, 2500, 2600, 0, 2400")
        _, frame, _, sim = run(plan, ((9000, price), (900, 3000)), stack=stack)
        checks.append((f"stacks of {stack} at {price}c: {want and want + ', 5 slots' or 'too little fits in 5 bag slots'}", len(sim.errors) == 0 and buying(frame) == bool(want)
                       and (not want or want in frame and "g now, 5 slots" in frame)))
    cheap = rated.replace("1000, 1400, 1500, 3, 1300", "200, 400, 400, 3, 13000").replace("1250, 40", "340, 40")
    for price, there in ((290, False), (300, True)):
        _, frame, _, _ = run(cheap, ((90000, price),))
        checks.append((f"goods at {price}c a unit are {'offered' if there else 'too cheap: thousands of them block the mailbox'}", buying(frame) == there))
    return checks


def overview_checks(epoch: int, seed: int, base_names: dict, gear_price: dict) -> list[tuple[str, bool]]:
    """The panel beside the auction house: what to list, buy and wait for, in every state."""
    FIRE, RUM, ORE, POWDER, FISH = 12820, 21151, 11370, 5530, 13934
    names = {FIRE: "Winterfall Firewater", RUM: "Rumsey Rum", ORE: "Dark Iron Ore", POWDER: "Blinding Powder", FISH: "Mightfish Steak"}
    base = ("AHSnapshotPlanData = { made = NOW - 3600, "
            "buys = { [12820] = { kind = 'evening', limit = 13800, sell = 18000, units = 50, hours = 8, from = NOW - 100, to = NOW + 9000, "
            "list = NOW + 5400, last = NOW + 12000, why = 'dearer in the evening' } }, "
            "guide = { [12820] = { 13700, 15900, 15900, 2, 100 }, [21151] = { 3800, 4400, 5400, 1, 300 }, "
            "[11370] = { 3500, 3700, 4600, 1, 900 }, [5530] = { 98, 110, 146, 3, 200 }, [13934] = { 1500, 2000, 0, 1, 190 } }, "
            "own = { [21151] = { n = 70, cost = 3724, lost = 0, target = 4430 }, [11370] = { n = 268, cost = 3533, lost = 100, target = 4015 }, "
            "[5530] = { n = 7000, cost = 79, lost = 0, target = 110 } } }")
    market = {FIRE: [(30, 13000), (99, 13801)], RUM: [(1, 3000), (90, 5000), (900, 5100)], ORE: [(4000, 3100)],
              POWDER: [(6000, 111)], FISH: [(3000, 1374)]}
    bags = [[RUM, 50, False], [RUM, 20, False], [ORE, 268, False], [POWDER, 7000, False], [FISH, 100, False], [RUM, 9, True], [777, 3, False]]

    def start(plan: str = base, bags=bags, setup: str = "", wait: float = 60, scale: float = 1.0):
        lua, sim = new_runtime()
        sim.epoch, sim.faction = epoch, "Alliance"
        sim.baseNames = lua.table_from({**base_names, **names})
        sim.vendor = lua.table_from({**VENDOR, FIRE: 0, RUM: 50, ORE: 500, POWDER: 125, FISH: 18})
        sim.bags = to_lua(lua, bags)
        lua.execute(plan.replace("NOW", str(epoch)))
        lua.execute(setup)
        rows = make_auctions(random.Random(seed), False, gear_price)
        rows += [dict(itemID=k, name=names[k], quality=1, count=n, buyout=int(p * scale) * n, band=2, key=str(k),
                      link=f"|cffffffff|Hitem:{k}::|h[{names[k]}]|h|r") for k, offers in market.items() for n, p in offers]
        sim.auctions = to_lua(lua, rows)
        sim.loaded = lua.table_from({13926: True, 15216: True, 12359: True})
        sim.fire("AUCTION_HOUSE_SHOW")
        sim.run(1)
        early = sim.overview()
        sim.run(wait)
        return early, sim.overview(), lua, sim

    early, text, lua, sim = start()
    rows = text.split("\n")
    checks = [("the overview opens with the auction house, before any scan",
               early.startswith("AH overview | no scan yet, scan allowed now") and "Wait" not in early and not listing(early)),
              ("no error in it", len(sim.errors) == 0 and not any("overview has a problem" in x for x in sim.log.values()))]
    rum = 70 * (4999 * 0.95 - 3724)
    tips = sim.tips()
    checks.append(("what you hold at its price: list it 1 copper under the going price, for 2 hours",
                   "List now | +1 more, for 2 h" in rows and shows(text, 70, "Rumsey Rum", "49s 99c") and "List 70 for 2 h: up to +7g 18s after the cut" in tips
                   and abs(rum - 71750) < 60))
    checks.append(("a listing worth less than 5 g gets no row of its own", "Blinding Powder" not in text))
    checks.append(("under its price: wait, and for how much", "Wait for a better price\n  268 Dark Iron Ore | now 31s | 40s 15c" in text and "List it at 40s 15c or more" in tips))
    checks.append(("an item without a purchase on record is only advised on when its price is sure", "Mightfish" not in text and "777" not in text))
    checks.append(("what to buy comes first: how much, to what price, what it costs and brings, and when to list it",
                   rows[1:6] == ["[Buy 30] Winterfall Firewater | 1g 38s", "  each, at most", "  for its evening", "  about 39g now", "  sell at 1g 70s"]
                   and rows[6].endswith(", for 8 h") and rows[7] == "  up to +9g 32s"))
    checks.append(("it is no taller than the auction house", lua.globals().AHSnapshotOverview.h <= 538))

    sim.bags = to_lua(lua, [[ORE, 268, False]])
    for _ in range(20):
        sim.fire("BAG_UPDATE_DELAYED")
    sim.run(1)
    checks.append(("posting an item takes it off the list at once", "Not in your bags | a good price now\n  70 Rumsey Rum | mail?" in sim.overview() and not listing(sim.overview())))
    sim.bags = to_lua(lua, bags)
    lua.eval("C_AuctionHouse.PostCommodity")(lua.table_from({"itemID": RUM}), 2, 40, 5000)
    sim.fire("AUCTION_HOUSE_AUCTION_CREATED", 1)
    sim.fire("BAG_UPDATE_DELAYED")
    sim.run(1)
    checks.append(("your own listing is the cheapest: match it, don't undercut it", shows(sim.overview(), 70, "Rumsey Rum", "50s")
                   and "1 listed, first ends " in sim.overview()))
    lua.globals().SlashCmdList.AHSNAPSHOT("overview off")
    hidden = sim.overview() is None
    lua.globals().SlashCmdList.AHSNAPSHOT("overview on")
    checks.append(("/ahs overview off and on", hidden and listing(sim.overview())))
    sim.run(2 * 3600)
    lua.globals().AHSnapshotDB.settings.repeatScan = False
    checks.append(("repeat scans keep it live", listing(sim.overview())))

    sim.fire("AUCTION_HOUSE_CLOSED")
    sim.fire("AUCTION_HOUSE_SHOW")
    checks.append(("closed and opened again soon: the last scan's buys are still there", shows(sim.overview(), 30, "Winterfall Firewater", "1g 38s")))
    lua.eval("C_AuctionHouse.StartCommoditiesPurchase")(FIRE, 25)
    lua.eval("C_AuctionHouse.ConfirmCommoditiesPurchase")(FIRE, 25)
    sim.fire("COMMODITY_PURCHASE_SUCCEEDED")
    sim.fire("BAG_UPDATE_DELAYED")
    sim.run(1)
    checks.append(("what you just bought comes off the buys", shows(sim.overview(), 5, "Winterfall Firewater", "1g 38s") or not buying(sim.overview())))
    # /reload: the game writes the saved table, loads the addon again and reads it back
    saved = "AHSnapshotDB = " + serialize(lua.globals().AHSnapshotDB)
    lua2, sim2 = lupa.LuaRuntime(unpack_returned_tuples=True), None
    lua2.execute(MOCK)
    lua2.execute(saved)
    sim2 = lua2.globals().SIM
    sim2.epoch, sim2.clock, sim2.faction = sim.epoch, sim.clock + 20, "Alliance"
    sim2.baseNames, sim2.vendor, sim2.bags = lua2.table_from({**base_names, **names}), lua2.table_from({RUM: 50}), to_lua(lua2, bags)
    lua2.execute(base.replace("NOW", str(epoch)).replace(f"made = {epoch} - 3600", f"made = {epoch} + 7000"))
    lua2.execute(addon_source())
    sim2.fire("ADDON_LOADED", "AHSnapshot")
    sim2.fire("AUCTION_HOUSE_SHOW")
    checks.append(("after a /reload the overview still knows the last scan, its buys and your purchases",
                   listing(sim2.overview()) and sim2.overview().count("Firewater") == sim.overview().count("Firewater") and len(sim2.errors) == 0))
    # a new visit two hours later: no prices to list at until the scan is in
    sim.fire("AUCTION_HOUSE_CLOSED")
    sim.run(2 * 3600)
    sim.replicateDelay = 20
    sim.fire("AUCTION_HOUSE_SHOW")
    sim.run(4)
    late = sim.overview()
    checks.append(("old prices only remind, without a price to list at", "List after a new scan" in late and "was 50s" in late and "49s" not in late
                   and not buying(late) and "waiting for the scan" in late))

    _, text, _, sim = start(setup="SIM.deposit = function(id, code, units) return id == 21151 and 9999999 or 1 end")
    checks.append(("the game's own deposit is used: too dear, so wait", not listing(text) and "Rumsey Rum" in text and "the deposit eats the profit" in sim.tips()))
    _, text, _, _ = start(setup="SIM.money = 350000")
    checks.append(("never more than you can pay for", shows(text, 26, "Winterfall Firewater", "1g 38s")))
    _, text, _, sim = start(plan=base.replace("made = NOW - 3600", "made = NOW - 150000"))
    checks.append(("an old file: no advice, and what to do about it", "No advice: the prices are 41 h old." in text and not listing(text) and not buying(text)))
    _, text, _, sim = start(plan="AHSnapshotPlanData = nil")
    checks.append(("no file", "No advice: no prices on this PC yet." in text and len(sim.errors) == 0))
    _, text, _, sim = start(plan="AHSnapshotPlanData = { made = NOW, items = 3, guide = { [21151] = 'x', [11370] = { 'a' } }, own = { [21151] = { target = {} } }, sched = { 1, {} } }")
    checks.append(("a damaged file breaks neither the scan nor the window", len(sim.errors) == 0 and any("Saved snapshot" in x for x in sim.log.values())))
    _, text, _, _ = start(plan=base.replace("limit = 13800", "limit = 12000"))
    checks.append(("too dear in its buying hours: nothing is said of it", "Firewater" not in text and "No good trade of 10 g or more right now." in text))
    _, text, _, _ = start(bags=[], plan=base.replace("limit = 13800", "limit = 100"))
    checks.append(("nothing to do says so", "No good trade of 10 g or more right now." in text))
    _, text, lua, sim = start(setup="SIM.map, SIM.zone, SIM.subzone = 1446, 'Tanaris', 'Gadgetzan'")
    checks.append(("the neutral house: these are not its prices, in the panel, in chat or on tooltips", "for the Alliance house" in text and not listing(text)
                   and not any("BUY|r" in x for x in sim.log.values()) and "AH at" not in lua.eval("SIM.hover")(FIRE)))
    _, text, lua, _ = start(setup="SIM.faction = 'Horde'")
    checks.append(("a Horde character: no Alliance prices, in the panel or on tooltips", "for the Alliance house" in text and not listing(text)
                   and lua.eval("SIM.hover")(RUM) == ""))
    _, _, lua, _ = start(plan=base.replace("[13934] = { 1500, 2000, 0, 1, 190 }", "[13934] = { 4000, 5000, 0, 3, 190, 0 }"), setup="SIM.vendor[13934] = 9000")
    tip = lua.eval("SIM.hover")(FISH)
    checks.append(("the tooltip says when the price has moved, and never promises a vendor's price", "far from usual" in tip and "vendor" not in tip.lower()))
    # ways to lose gold that a careless panel would invite
    buy = lambda item, units, copper, ago=60: (f"AHSnapshotDB.trades = {{ '1|{epoch - ago}|B|{item}|{units}|{copper}|' }}; AHSnapshotDB.tradeSeq = 1")   # noqa: E731
    market[ORE] = [(4000, 4200)]
    _, text, _, _ = start(bags=[[ORE, 768, False]], setup=buy(ORE, 500, 500 * 5000))
    market[ORE] = [(4000, 3100)]
    checks.append(("bought dear since the plan was made: it waits for what that really cost", not listing(text) and shows(text, 768, "Dark Iron Ore", "50s 66c")))
    _, text, _, _ = start(setup=buy(FIRE, 30, 30 * 13000, 4000), bags=bags + [[FIRE, 30, False]])
    checks.append(("a buy of an hour ago is not advised again, and waits for its evening", not buying(text) and re.search(r"30 Winterfall Firewater \| now 1g 30s \| (\w+ )?\d\d:\d\d", text)))
    _, text, _, _ = start(bags=bags + [[FIRE, 50, False]])
    checks.append(("nor one made on another PC, once it is in the bags", not buying(text)))
    later = base.replace("buys = {", "buys = { [13934] = { kind = 'event', limit = 1500, sell = 2600, units = 900, hours = 8, from = NOW - 100, to = NOW + 900000, "
                         "list = NOW + 950000, last = NOW + 999000, why = 'for the Faire' },")
    _, text, _, sim = start(plan=later, setup="SIM.money = 3000000")
    rows = text.split("\n")
    checks.append(("what sells today first, then what waits for weeks, with a date and at most a quarter of your gold",
                   rows[1].startswith("[Buy 30] Winterfall Firewater") and "Buy now, sell later" in rows and shows(text, 545, "Mightfish Steak", "15s")
                   and re.search(r"Hold it until \d+ \w+, for the Faire", sim.tips()) is not None))
    falling = base.replace("target = 4015", "target = 4015, slow = true")
    _, text, _, sim = start(plan=falling)
    checks.append(("stock whose price has not come for days: what selling now brings", "low for days: selling now gets 79g" in sim.tips()))
    known = base.replace("own = {", f"known = {{ ['{epoch - 60}|{RUM}'] = true }}, own = {{")
    _, text, _, _ = start(plan=known, setup=buy(RUM, 10, 10 * 90000))
    checks.append(("a purchase the plan counts is not counted twice", shows(text, 70, "Rumsey Rum", "49s 99c")))
    _, text, _, _ = start(plan=base.replace("own = {", "known = {}, own = {"), setup=buy(RUM, 30, 30 * 9000))
    checks.append(("a purchase never uploaded still counts, whatever another PC sent later", not listing(text) and "Rumsey Rum" in text))
    market[RUM] = [(3, 9000), (2, 5000000)]
    _, text, _, sim = start()
    checks.append(("a few absurd listings don't set the price", shows(text, 70, "Rumsey Rum", "57s 20c") and "usually sells at 44s" in sim.tips()))
    market.pop(RUM)
    _, text, _, sim = start()
    checks.append(("none on sale: the best time to list", shows(text, 70, "Rumsey Rum", "57s 20c") and "none on sale now" in sim.tips()))
    market[RUM] = [(1, 3000), (90, 5000), (900, 5100)]
    _, text, _, _ = start(bags=[[ORE, 268, False]])
    checks.append(("what is at a good price in the bank or the mail", "Not in your bags | a good price now" in text and "  70 Rumsey Rum | mail? | 49s 99c" in text))
    slot = lambda price: base.replace("target = 4430", f"target = {price}, from = NOW - 60, to = NOW + 3600")   # noqa: E731
    _, text, _, sim = start(plan=slot(6000))
    checks.append(("in its listing hours at the plan's price, with where the market is", shows(text, 70, "Rumsey Rum", "60s") and "List now | +1 more, for 8 h" in text and "in time for its event" in sim.tips()))
    _, text, _, _ = start(plan=slot(9000))
    checks.append(("the market has crashed: not even in its listing hours", not listing(text) and shows(text, 70, "Rumsey Rum", "90s")))
    _, text, lua, sim = start()
    lua.eval("C_AuctionHouse.PostCommodity")(lua.table_from({"itemID": ORE}), 3, 40, 5000)
    sim.fire("AUCTION_HOUSE_AUCTION_CREATED", 1)
    sim.fire("BAG_UPDATE_DELAYED")
    sim.run(1)
    checks.append(("your listing is undercut", "Others are cheaper than you\n  40 Dark Iron Ore | yours 50s | 31s" in sim.overview()))
    _, text, lua, _ = start(plan=base.replace("[13934] = { 1500, 2000, 0, 1, 190 }", "[13934] = { 1000, 1300, 0, 3, 190 }"), setup="SIM.vendor[13934] = 1500")
    checks.append(("a vendor pays more than the market: not advised", "Mightfish" not in text))
    _, text, _, _ = start(plan=base.replace("target = 4430", "target = 4430, from = NOW + 900000, to = NOW + 990000"))
    checks.append(("kept for its day: not listed before", not listing(text) and re.search(r"70 Rumsey Rum \| now 50s \| \d+ \w+$", text, re.M)))
    _, text, _, sim = start(setup=buy(FISH, 100, 100 * 1000) + f"; AHSnapshotDB.quick = {{ [13934] = {{ t = {epoch + 100}, sell = 1370 }} }}", bags=[[FISH, 900, False]])
    checks.append(("a dumped stack goes back up at once, at the price it had before", listing(text) and re.search(r"Mightfish Steak \| 13s 70c", text) and "what it cost before" in sim.tips()))
    # just posted: no longer to be found in the bank or the mail
    away = [[FISH, 100, False]]
    posted = "AHSnapshotDB.trades[1] = '1|" + str(epoch - 60) + "|P|21151|70|4999|1'"
    checks.append(("what you just posted is not looked for in the bank", "Rumsey Rum | mail?" in start(bags=away)[1]
                   and "mail?" not in start(bags=away, setup=posted)[1]))
    # how much to list: 0.25 x 40 an hour is 10 for sure; with a deposit of 2.5c on a profit of 10.3s a unit the rest goes too
    slow = base.replace("[21151] = { 3800, 4400, 5400, 1, 300 }", "[21151] = { 3800, 4400, 5400, 1, 40 }")
    _, text, _, _ = start(plan=slow)
    checks.append(("a cheap deposit: list all of it, not only what surely sells", shows(text, 70, "Rumsey Rum", "49s 99c")))
    _, text, _, _ = start(plan=slow, setup="function C_AuctionHouse.CalculateCommodityDeposit(id, code, units) return 25 * units end")
    checks.append(("a dearer deposit: as many as 10% of the sure profit pays for", shows(text, "41 of 70", "Rumsey Rum", "49s 99c")))

    # the auctions as the game lists them
    owned = """
      SIM.owned, SIM.asked = {}, 0
      function C_AuctionHouse.QueryOwnedAuctions(sorts) SIM.asked = SIM.asked + #sorts; C_Timer.After(0.2, function() SIM.fire("OWNED_AUCTIONS_UPDATED") end) end
      function C_AuctionHouse.GetNumOwnedAuctions() return #SIM.owned end
      function C_AuctionHouse.GetOwnedAuctionInfo(i) return SIM.owned[i] end
      function C_AuctionHouse.HasFullOwnedAuctionResults() return not SIM.partial end
      local function A(id, n, price, status, left) SIM.owned[#SIM.owned + 1] = { auctionID = #SIM.owned, itemKey = { itemID = id }, quantity = n, buyoutAmount = price,
        status = status, timeLeftSeconds = left } end
      A(21151, 20, 5000, 0, 3000) A(21151, 5, 4000, 1) A(11370, 4, 6000, 0, 40000) A(11370, 200, 5000, 0, 40000)
      """
    recorded = "AHSnapshotDB.trades[1] = '1|" + str(epoch - 9000) + "|P|21151|45|5000|2'; AHSnapshotDB.trades[2] = '2|" + str(epoch - 9000) + "|P|999|1|100|2'"
    _, text, lua, sim = start(setup=owned + recorded)
    checks.append(("your auctions come from the game: what sold is not still up, the first end is the real one",
                   "3 listed, first ends " in text and " | 1g 90s comes by mail" in text and sim.asked == 2 and len(sim.errors) == 0))
    checks.append(("before that, from your own posts", "2 listed, " in start(setup=recorded)[1]))
    checks.append(("a list the game has not sent whole: no count, it could include what sold", " listed, " not in start(setup=owned + recorded + "; SIM.partial = true")[1]))
    checks.append(("a cheaper auction of your own is not somebody else's", "Others are cheaper" in text and "Others are cheaper" not in
                   start(setup=owned + recorded + "; A(11370, 4, 3100, 0, 40000)")[1]))
    checks.append(("a price for the whole stack is read as one", "Rumsey Rum | yours" not in text and "Rumsey Rum | yours" not in
                   start(setup=owned + recorded + "; SIM.owned[1].buyoutAmount = 100000")[1]))
    ore = "AHSnapshotDB.trades[1] = '1|" + str(epoch - 9000) + "|P|11370|200|5000|3'; AHSnapshotDB.trades[2] = '2|" + str(epoch - 9000) + "|P|11370|9|30|3'"
    near = base.replace("3500, 3700, 4600, 1, 900", "2800, 3100, 4600, 1, 900")
    checks.append(("a listing far over a market at its usual price is named, one a little over only as undercut",
                   "It hardly sells" in start(plan=near, setup=owned + ore)[3].tips() and "It hardly sells" not in sim.tips() and "200 Dark Iron Ore | yours 50s | 31s" in text
                   and "It hardly sells" not in start(plan=near, setup=owned + "SIM.owned[4].timeLeftSeconds = 7000")[3].tips()))
    sim.fire("AUCTION_HOUSE_CLOSED")
    sim.fire("AUCTION_HOUSE_SHOW")
    checks.append(("after closing, the old list is not shown as current", "by mail" not in sim.overview()))
    sim.run(5)
    sim.fire("AUCTION_HOUSE_CLOSED")
    lua.execute("AuctionHouseFrame.AuctionsFrame = CreateFrame('Frame'); AuctionHouseFrame.AuctionsFrame:Show()")
    sim.fire("AUCTION_HOUSE_SHOW")
    sim.run(5)
    checks.append(("never asked for while the Auctions tab is open", sim.asked == 4))

    # what the game's Sell and Buy views show
    views = """
      local ah = AuctionHouseFrame
      ah.CommoditiesSellFrame, ah.ItemSellFrame, ah.CommoditiesBuyFrame = CreateFrame("Frame"), CreateFrame("Frame"), CreateFrame("Frame")
      SIM.sell = { id = 21151, n = 40, price = 4999, code = 1 }
      SIM.offers = { { unitPrice = 3000, quantity = 1, numOwnerItems = 0 }, { unitPrice = 4800, quantity = 899, numOwnerItems = 300 }, { unitPrice = 5000, quantity = 90, numOwnerItems = 0 } }
      for _, f in ipairs({ ah.CommoditiesSellFrame, ah.ItemSellFrame }) do
        function f:GetItem() return { itemID = SIM.sell.id, IsValid = function() return true end } end
        function f:GetQuantity() return SIM.sell.n end
        function f:GetDuration() return SIM.sell.code end
        f.PriceInput = { GetAmount = function() return SIM.sell.price end }
      end
      function ah.CommoditiesBuyFrame:GetItemID() return SIM.sell.id end
      ah.CommoditiesBuyFrame.BuyDisplay = { GetQuantitySelected = function() return SIM.sell.n end }
      function C_AuctionHouse.GetNumCommoditySearchResults() return #SIM.offers end
      function C_AuctionHouse.GetCommoditySearchResultInfo(_, i) return SIM.offers[i] end
      function C_AuctionHouse.HasFullCommoditySearchResults() return true end
      function C_AuctionHouse.CalculateItemDeposit() return 700 end
      function SIM.look() AHSnapshotOverview.scripts.OnUpdate(AHSnapshotOverview, 1); return SIM.overview() end
      """
    _, text, lua, sim = start(setup=views)
    look, ah = lua.eval("SIM.look"), lua.globals().AuctionHouseFrame
    checks.append(("no Sell or Buy view open: no such rows", "[Selling" not in look() and "[Buying" not in look()))
    ah.CommoditiesSellFrame.Show(ah.CommoditiesSellFrame)
    def desk(n):
        return [x for x in look().split("\n")[1:2 + n] if "chance of" not in x and "rating" not in x][:n]
    checks.append(("the Sell view, right under the scan: who is cheaper without your own, the deposit and what you make",
                   desk(3) == ["[Selling 40] Rumsey Rum | 49s 99c", "  600 cheaper than yours", "  you make up to 4g 10s"]))
    checks.append(("an item on the card is not listed below it as well", look().count("Rumsey Rum") == 1))
    sim.sell.price = 3700
    checks.append(("as soon as another price is typed: a loss", "A LOSS of 84s" in look() and "  1 cheaper than yours" in look()))
    sim.sell.price = 0
    checks.append(("no price yet: nothing", "[Selling" not in look()))
    sim.sell.price = 2990
    checks.append(("cheapest of all: what the next one asks", "  cheapest; the next asks 30s" in look()))
    sim.sell.price, sim.sell.id, sim.sell.n = 4000, ORE, 228
    lua.execute("SIM.offers = { { unitPrice = 4001, quantity = 9000, numOwnerItems = 0 } }")
    sim.vendor[ORE] = 2000
    text = look()
    checks.append(("more than 'List now' would say, and a deposit that eats the profit: both said",
                   "[Selling 228] Dark Iron Ore" in text and ("too dear" in text or " is enough for 2 h" in text)))
    sim.sell.id, sim.sell.n = RUM, 40
    lua.execute("SIM.offers = { { unitPrice = 3000, quantity = 1, numOwnerItems = 0 }, { unitPrice = 4800, quantity = 899, numOwnerItems = 300 }, { unitPrice = 5000, quantity = 90, numOwnerItems = 0 } }")
    ah.CommoditiesSellFrame.Hide(ah.CommoditiesSellFrame)
    ah.CommoditiesBuyFrame.Show(ah.CommoditiesBuyFrame)
    checks.append(("the Buy view: a price it often dips to is no reason to buy; what yours would cost, and when that pays",
                   desk(4) == ["[Buying 40] Rumsey Rum | 47s 55c", "  each, 19g in all", "  no good price known", "  no loss above 50s 8c"]))
    sim.sell.n = 700
    checks.append(("more than was offered: no cost made up", "in all" not in "".join(desk(4)) and "no loss" not in look()))
    lua.execute("SIM.offers[2].quantity = 9000")
    sim.sell.n = 1500
    checks.append(("more than the market takes: said before you confirm", "  too many: " in look() and "too many to rate" in look()))
    sim.sell.id, sim.sell.n = FIRE, 10
    lua.execute("SIM.offers = { { unitPrice = 13000, quantity = 90, numOwnerItems = 0 } }")
    checks.append(("one of tonight's buys, in its hours: its limit and how many are enough", "[Buying 10] Winterfall Firewater | 1g 30s\n  each, 13g in all\n  one of today's buys\n  worth up to 1g 38s\n  90 there, 30 is enough\n  no loss above 1g 37s" in look()))
    lua.execute("SIM.offers[1].unitPrice = 14000")
    sim.fire("COMMODITY_SEARCH_RESULTS_UPDATED", FIRE)
    sim.run(1)
    checks.append(("the cheap ones are gone: said at once", "  worth up to 1g 38s\n  none at that price now" in sim.overview()))
    sim.epoch += 9100
    sim.fire("BAG_UPDATE_DELAYED")
    sim.run(1)
    checks.append(("after its hours its limit no longer counts", "[Buying" in sim.overview() and "worth up to" not in sim.overview()))
    lua.execute("AuctionHouseFrame.CommoditiesBuyFrame.BuyDisplay = nil")
    checks.append(("a changed game window costs only these rows", "[Buying" not in look() and "scanned" in look() and len(sim.errors) == 0))

    _, text, _, sim = start(setup="C_Container = nil; GetMoney = nil; HasNewMail = nil; C_AuctionHouse.CalculateCommodityDeposit = nil")
    checks.append(("a client without these functions still shows the rest", text is not None and buying(text) and len(sim.errors) == 0))
    return checks


def fate_checks(lua, sim, potion, mails) -> list[tuple[str, bool]]:
    """What becomes of the player's auctions: posts, the game's list, cancellations and mails."""
    g = lua.globals()
    checks = []
    fates = lambda: [t.split("|")[2:] for t in g.AHSnapshotDB.fates.values()]  # noqa: E731
    checks.append(("a post's fate starts with the auction's number", fates()[0][:6] == ["P", "5", "12820", "70", "17000", "1"] and len(fates()) == 2))
    lua.execute("""
      SIM.offers = { { unitPrice = 900, quantity = 30 }, { unitPrice = 1000, quantity = 12 }, { unitPrice = 1100, quantity = 99 } }
      function C_AuctionHouse.GetNumCommoditySearchResults() return #SIM.offers end
      function C_AuctionHouse.GetCommoditySearchResultInfo(_, i) return SIM.offers[i] end
      function C_AuctionHouse.GetNumOwnedAuctions() return #SIM.owned end
      function C_AuctionHouse.GetOwnedAuctionInfo(i) return SIM.owned[i] end
      function C_AuctionHouse.HasFullOwnedAuctionResults() return not SIM.partial end
      function UnitGUID() return SIM.who end
      SIM.who = "Player-1"
      function SIM.A(id, n, price, status) return { auctionID = id, itemKey = { itemID = 12820 }, quantity = n, buyoutAmount = price, status = status, timeLeftSeconds = 100 } end
      AUCTION_EXPIRED_MAIL_SUBJECT, AUCTION_REMOVED_MAIL_SUBJECT = "Auction expired: %s", "Auction cancelled: %s"
      """)
    g.C_AuctionHouse.PostCommodity(potion, 1, 10, 1000)
    sim.fire("AUCTION_HOUSE_AUCTION_CREATED", 9)
    checks.append(("with a post: the cheapest on sale, and the units that stand before it", fates()[-1][7:9] == ["900", "42"]))

    def own(rows, n):
        before = len(fates())
        lua.execute(f"SIM.owned = {{ {rows} }}")
        sim.fire("OWNED_AUCTIONS_UPDATED")
        return len(fates()) == before + n and [f[:2] + f[3:4] + f[5:6] for f in fates()[before:]]

    checks.append(("your list: new auctions once", own("SIM.A(9, 10, 1000, 0), SIM.A(8, 5, 1000, 0)", 2) and own("SIM.A(9, 10, 1000, 0), SIM.A(8, 5, 1000, 0)", 0) == []))
    checks.append(("some sold, one sold out: both changes", own("SIM.A(9, 4, 1000, 0), SIM.A(8, 5, 1000, 1)", 2) == [["A", "9", "4", "0"], ["A", "8", "5", "1"]]))
    lua.execute("SIM.who = 'Player-2'")
    checks.append(("another character's list does not end these", own("", 0) == []))
    lua.execute("SIM.who = 'Player-1'; SIM.partial = true")
    checks.append(("nor does a list that is not whole", own("", 0) == []))
    lua.execute("SIM.partial = false")
    checks.append(("gone from the list", own("SIM.A(9, 4, 1000, 0)", 1) == [["G", "8"]]))

    old = dict(subject="Auction expired: Dark Rune (6)", money=0)
    sold = dict(kind="seller", name="Dark Rune", gross=30000, deposit=0, cut=1500, count=1, money=28500, subject="Auction successful: Dark Rune")
    n = len(fates())
    mails(old, sold, old, dict(subject="Hello", money=5))
    checks.append(("mails of auctions, equal ones too, each once", [f[:5] for f in fates()[n:]] == [["M", "E", "n:Dark Rune", "6", "0"], ["M", "S", "n:Dark Rune", "1", "28500"], ["M", "E", "n:Dark Rune", "6", "0"]]
                   and fates()[-1][5] == str(int(29.9 * 86400))))
    sim.epoch += 300                 # the game's figure for a mail is not renewed at every look
    mails(old, old)
    checks.append(("looked at again, one taken: nothing new", len(fates()) == n + 3))
    sim.epoch += 7200
    mails(old)
    checks.append(("an equal one hours later is new", len(fates()) == n + 4))
    sim.epoch -= 7500
    mails()
    lua.execute("""SIM.kept = {}
      for i, fate in ipairs(AHSnapshotDB.fates) do SIM.kept[i] = fate end
      for i = 1, 3100 do table.insert(AHSnapshotDB.fates, 1, i .. "|1|F|layer|1|1|1|1") end""")
    n = len(fates()) - 3100
    lua.execute("SIM.owned = { SIM.A(9, 3, 1000, 0) }")
    sim.fire("OWNED_AUCTIONS_UPDATED")
    checks.append(("a full list drops old finds, not your posts", len(fates()) == 3000 and sum(f[0] != "F" for f in fates()) == n + 1))
    lua.execute("table.remove(AHSnapshotDB.trades); AHSnapshotDB.tradeSeq = AHSnapshotDB.tradeSeq - 1")      # the post made here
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
    checks += fate_checks(lua, sim, potion, mails)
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
    mails(won)
    before = len(trades())
    mails(other, sale)
    g.TakeInboxMoney(1)
    g.TakeInboxMoney(2)
    mails(sale)                    # only the first is gone: the second moved up and is asked for again
    g.TakeInboxMoney(1)
    checks.append(("a sale whose mail moved up while its money was on the way counts once", len(trades()) == before + 2))
    mails(sale, sale)              # an equal one arrived; both are there, one of them paid for already
    g.TakeInboxMoney(1)
    g.TakeInboxMoney(2)
    checks.append(("of equal mails no more count than there are", len(trades()) == before + 3))
    checks.append(("sequence numbers never repeat", len({t[0] for t in trades()}) == len(trades())))

    slash = g.SlashCmdList.AHSNAPSHOT
    slash("trades")
    checks.append(("/ahs trades shows the count and the latest trades",
                   any("12 of your trades recorded" in line for line in sim.log.values())
                   and any("sold Winterfall Firewater x10, 17.00g" in line for line in sim.log.values())))
    slash("clear yes")
    slash("trades off")
    n = len(trades())
    ah.StartCommoditiesPurchase(12820, 5)
    ah.ConfirmCommoditiesPurchase(12820, 5)
    sim.fire("COMMODITY_PURCHASE_SUCCEEDED")
    checks.append(("trades off records nothing, and clearing snapshots keeps the trades", n == 12 and len(trades()) == 12))
    slash("trades on")
    lua.execute("for i = 1, 2100 do C_AuctionHouse.StartCommoditiesPurchase(1, 1); "
                "C_AuctionHouse.ConfirmCommoditiesPurchase(1, 1); SIM.fire('COMMODITY_PURCHASE_SUCCEEDED') end")
    checks.append(("only the newest 2000 trades are kept; an unreported price stays empty",
                   len(trades()) == 2000 and trades()[-1] == ["2112", str(epoch), "B", "1", "1", "", ""]))
    g.AHSnapshotDB.trades = lua.table()
    for label, first, second in (("from the bottom up", 3, 2), ("from the top down", 2, 3)):
        mails()
        mails(sale, sale, sale)
        before = len(trades())
        g.TakeInboxMoney(first)
        g.TakeInboxMoney(second)
        mails(sale, sale)          # one of the two is gone, the other still on its way
        g.TakeInboxMoney(2)
        asked = len(trades())
        g.TakeInboxMoney(1)
        checks.append((f"three equal mails, two taken {label}: asked again it is no new sale, the untouched one is", asked == before + 2 and len(trades()) == before + 3))
    lua.execute("function GetInboxInvoiceInfo() error('boom') end")
    sim.fire("MAIL_INBOX_UPDATE")
    sim.fire("MAIL_INBOX_UPDATE")
    checks.append(("a failure while tracking is reported once and breaks nothing",
                   len(sim.errors) == 0 and sum("Could not record a trade" in x for x in sim.log.values()) == 1))
    return checks


def welcome_checks() -> list[tuple[str, bool]]:
    """The greeting: at a login only, never twice the same, always something to say, and nothing when it can't be shown."""
    source = (ADDON.parent / "Welcome.lua").read_text(encoding="utf-8")

    def start(before: str = "", with_file: bool = True):
        lua, sim = new_runtime()
        lua.execute(WELCOME_MOCK + before + ("\n" + source if with_file else ""))
        return lua, sim

    def window(lua):
        return lua.globals().AHSnapshotWelcomeWindow

    checks = []
    lua, sim = start()
    sim.fire("PLAYER_ENTERING_WORLD", False, True)
    sim.run(20)
    checks.append(("a /reload is not greeted", window(lua) is None))
    lua, sim = start()
    sim.fire("PLAYER_ENTERING_WORLD", True, False)
    sim.fire("PLAYER_ENTERING_WORLD", True, False)              # a zone change later on
    sim.run(20)
    w = window(lua)
    step = w.scripts["OnUpdate"]
    shown = [w.visible, w.line.shown_text, w.title.shown_text, w.small.shown_text]
    lasted = 0
    while w.visible and lasted < 60:
        step(w, 0.05)
        lasted += 0.05
    checks.append(("a login is greeted by name for about ten seconds, with the version and one bang of the gavel at most",
                   shown[0] and len(shown[1]) > 10 and "Hambone" in shown[2] and "AHSnapshot " in shown[3]
                   and 10 < lasted < 12 and (sim.sounds or 0) <= 1 and not len(sim.errors)))
    slash, texts = lua.globals().SlashCmdList.AHSNAPSHOT, []
    for _ in range(300):
        slash("welcome")
        texts.append(w.line.shown_text)
    checks.append(("300 greetings: none of the last twelve again",
                   all(len(set(texts[i:i + 12])) == 12 for i in range(289)) and len(set(texts)) > 20))
    w.scripts["OnMouseUp"](w)
    checks.append(("a click closes it", not w.visible))
    slash("welcome")
    up = w.visible
    sim.fire("AUCTION_HOUSE_SHOW")
    checks.append(("it makes way for the auction house", up and not w.visible))
    pick = lua.eval("""function(hour, day, month, wday, purse, away)
      local line = AHSnapshotWelcome.Pick({ hour = hour, day = day, month = month, wday = wday, purse = purse, class = "SHAMAN", away = away }, {})
      return line[1], line[2] end""")
    every = [pick(h, d, m, 1 + (d + h) % 7, p, a) for h in range(24) for m, d in ((1, 1), (4, 1), (12, 24), (12, 31), (7, 9))
             for p in (0, 6_000_000, 90_000_000) for a in (0, 9)]
    checks.append(("somebody has a line at any hour, date and purse", all(who in ("orc", "dwarf") and text for who, text in every)))
    slash("welcome off")
    checks.append(("/ahs welcome off is kept", lua.globals().AHSnapshotDB.settings.welcome is False))
    for name, args in (("switched off", dict(before="AHSnapshotDB.settings.welcome = false")),
                       ("in combat", dict(before="function InCombatLockdown() return true end")),
                       ("before the restart that finds its file", dict(with_file=False)),
                       ("when the client lacks a function it needs", dict(before="GetPhysicalScreenSize = nil"))):
        lua, sim = start(**args)
        sim.fire("PLAYER_ENTERING_WORLD", True, False)
        sim.run(20)
        w = window(lua)
        checks.append((f"no greeting and no error {name}", (w is None or not w.visible) and not len(sim.errors)))
    return checks


WELCOME_MOCK = r"""
UIParent = CreateFrame("Frame")
function GetPhysicalScreenSize() return 1920, 1080 end
function UnitName() return "Hambone" end
function UnitClass() return "Shaman", "SHAMAN" end
function PlaySound() SIM.sounds = (SIM.sounds or 0) + 1 end
local M = getmetatable(UIParent).__index
for _, name in ipairs({ "SetIgnoreParentScale", "SetScale", "SetFrameStrata", "SetTexture", "SetTexCoord", "SetFont", "SetShadowOffset",
                        "SetWidth", "SetAlpha" }) do M[name] = function() end end
function M:GetHeight() return 274 end
function M:GetStringHeight() return 18 end
function M:IsMouseOver() return false end
"""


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
    old.execute(addon_source())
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
    old.execute(addon_source())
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

    # The version is said in chat at every login and /reload, the news once; it is the version of the .toc.
    toc = re.search(r"^## Version: (\S+)", (ADDON.parent / "AHSnapshot.toc").read_text(encoding="utf-8"), re.MULTILINE).group(1)
    lua, sim = new_runtime()
    said = []
    for _ in range(2):
        before = len(sim.log)
        sim.fire("PLAYER_LOGIN")
        said.append(list(sim.log.values())[before:])
    version_ok = (said[0][0].endswith(f": version {toc} loaded.") and "New: " in said[0][1] and len(said[0]) == 2
                  and said[1] == said[0][:1] and not len(sim.errors))

    # Scans the analyzer has are dropped at login, but for the last two; the others stay.
    def kept(plan: str) -> list[int]:
        old = lupa.LuaRuntime(unpack_returned_tuples=True)
        old.execute(MOCK)
        old.execute("AHSnapshotDB = { version = 3, settings = {}, items = {}, snapshots = {} } "
                    "for s = 1, 6 do AHSnapshotDB.snapshots[s] = { kv = 3, t = s, items = {} } end " + plan)
        old.execute(addon_source())
        old.globals().SIM.fire("ADDON_LOADED", "AHSnapshot")
        return [x["t"] for x in old.globals().AHSnapshotDB.snapshots.values()]

    tidy_ok = (kept("AHSnapshotPlanData = { scans = { [1] = true, [2] = true, [4] = true, [5] = true, [6] = true } }") == [3, 5, 6]
               and kept("") == kept("AHSnapshotPlanData = { scans = 7 }") == kept("AHSnapshotPlanData = 7") == [1, 2, 3, 4, 5, 6])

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
              ("scans saved by older versions are packed at login; 300,000 different prices still load", pack_ok),
              ("the version (the one of the .toc) is said at login, its news once", version_ok),
              ("scans already imported are dropped at login, but for the last two", tidy_ok)]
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
                   and all(p.split(":")[1] in "1234" and p.split(":")[1] for p in listings.get("13965", ":").split(","))))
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
    noon = int(start.replace(hour=12).timestamp())      # advice follows the hour: the tests must not
    checks.extend(find_checks(args.seed, base_names, gear_price, noon))
    checks.extend(overview_checks(noon, args.seed, base_names, gear_price))
    checks.extend(welcome_checks())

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
