-- The greeting at login: the auction hall's orc or dwarf comes down from the top of the screen and says something.
-- It shows by itself for some seconds, at a real login only (not after a /reload), never in combat. A click closes it.
-- AHSnapshot.lua calls it, inside pcall. When this file is missing (the game finds new files only after a full
-- restart, and then Welcome.tga is missing too) AHSnapshotWelcome is nil and only the chat line is left.
-- The picture is drawn by tools/welcome/build.py.

AHSnapshotWelcome = {}
local Welcome = AHSnapshotWelcome

local PICTURE = "Interface\\AddOns\\AHSnapshot\\Welcome.tga"
local STAY, IN, OUT = 10, 0.45, 0.7                              -- seconds: shown, sliding in, fading out
-- cells of the picture, 1 to 8, each shown for some seconds; the last two repeat. "bang" shakes the counter.
local ACTS = {
  orc   = { { 1, 0.9 }, { 2, 0.45 }, { 3, 0.7, bang = true }, { 1, 0.6 }, { 4, 0.5 }, { 1, 0.5 } },
  dwarf = { { 5, 0.9 }, { 6, 0.9 }, { 5, 0.5 }, { 7, 0.3 }, { 8, 0.3 } },
}

---------------------------------------------------------------------------
-- What they say
---------------------------------------------------------------------------

-- { who, text, when }. `when` gets { hour, day, month, wday (1 is Sunday), purse in copper, class, days since last time }.
-- `rich` is said once, at the first login with 1,000 gold.
-- Lines with a `when` that fits come up more often than the others.
local function Hours(from, to) return function(c) return c.hour >= from and c.hour < to end end
local function Dates(month, from, to) return function(c) return c.month == month and c.day >= from and c.day <= to end end
local function Purse(from, to) return function(c) return c.purse >= from * 10000 and c.purse < (to or math.huge) * 10000 end end

local LINES = {
  { "orc", "You again! Good. The last one tried to pay in fish." },
  { "orc", "Going once, going twice, going to need a bigger counter." },
  { "orc", "Buy low. Sell high. Duck when I swing the gavel." },
  { "orc", "I counted every auction in the hall. Then I counted them again. I have no friends." },
  { "orc", "No refunds. No haggling. Biscuits are fine." },
  { "orc", "Yes, I am green. No, I am not for sale. Everything else is." },
  { "orc", "They said an orc has no head for numbers. I kept the head. And the numbers." },
  { "orc", "Someone listed one Linen Cloth for ninety gold. I admire them." },
  { "orc", "Patience is a weapon. So is this gavel. Use patience first." },
  { "orc", "I have seen the prices. Sit down. Breathe." },
  { "orc", "I have a soft voice. That is why I have a gavel." },
  { "dwarf", "Welcome in! I've kept your seat warm and your gold warmer." },
  { "dwarf", "I've balanced the books. On my head. Forty minutes!" },
  { "dwarf", "Every copper counted, every mug emptied. A fine day's work." },
  { "dwarf", "The orc does the shouting. I do the sums. The beer does the rest." },
  { "dwarf", "Never trust a price before breakfast, nor a goblin after." },
  { "dwarf", "Undercut by one copper? In my day we settled that with a song." },
  { "dwarf", "I weighed your purse. Then I weighed mine. We'll not speak of mine." },
  { "dwarf", "I once undercut myself. Twice. Fierce competitor, that fellow." },
  { "dwarf", "The orc says I snore. The orc bid on it." },
  { "dwarf", "If it's shiny, count it. If it's foamy, that one's mine." },
  -- the hour
  { "orc", "The sun is not up. The auctions are. Respect.", Hours(4, 6) },
  { "dwarf", "Morning! Coffee for you, breakfast stout for me.", Hours(5, 11) },
  { "orc", "Morning. The prices slept badly.", Hours(6, 11) },
  { "dwarf", "Lunch! I've listed your sandwich. Bidding's fierce.", Hours(11, 14) },
  { "orc", "Afternoon. Slow hour. I sharpened the gavel.", Hours(13, 16) },
  { "dwarf", "Evening, friend! The hall is filling up and so is my mug.", Hours(17, 22) },
  { "orc", "Evening crowd is here. Big purses. Small patience. Heh.", Hours(17, 23) },
  { "dwarf", "Late one, eh? I'll not tell if you don't.", Hours(23, 24) },
  { "orc", "It is past midnight. Even the murlocs are asleep.", Hours(0, 4) },
  { "dwarf", "Past midnight! The sensible folk are asleep. More for us.", Hours(0, 4) },
  -- the week
  { "orc", "Monday. Hit something. The counter is fine.", function(c) return c.wday == 2 end },
  { "dwarf", "Tuesday! Fresh raids, empty bags, folk in a hurry. Lovely.", function(c) return c.wday == 3 end },
  { "orc", "Friday. Everyone is brave and nobody reads the price.", function(c) return c.wday == 6 end },
  { "dwarf", "Saturday! The whole realm is out, and half of it forgot its potions.", function(c) return c.wday == 7 end },
  { "dwarf", "Sunday. I rest one eye. The other one does the books.", function(c) return c.wday == 1 end },
  -- the calendar
  { "dwarf", "Merry Winter Veil! I got you a ledger. It's the thought that counts, and I counted it twice.", Dates(12, 16, 31) },
  { "orc", "A fat man in red came down the chimney. He bid on nothing. Strange man.", Dates(12, 24, 26) },
  { "orc", "Winter Veil. I wrapped the gavel. Everyone guessed.", Dates(12, 16, 26) },
  { "dwarf", "Last day of the year! Close the books, open the barrel.", Dates(12, 31, 31) },
  { "dwarf", "Happy New Year! The ledger's blank, the mug's full, and I like our odds.", Dates(1, 1, 3) },
  { "orc", "New year. Same gavel.", Dates(1, 1, 6) },
  { "orc", "Fourteenth of February. I got a card. It was an invoice.", Dates(2, 14, 14) },
  { "dwarf", "Every price today is real. Probably. Check the date.", Dates(4, 1, 1) },
  { "orc", "Hallow's End. I went as a gnome. Nobody laughed. Nobody dared.", Dates(10, 18, 31) },
  -- the purse
  { "orc", "Your purse is light. Good. Easier to run.", Purse(0, 50) },
  { "dwarf", "Every hoard began with a single copper and a dwarf who wouldn't let go of it.", Purse(0, 150) },
  { "dwarf", "Your purse is getting a belly on it. Suits you.", Purse(300, 1000) },
  { "orc", "Your bags jingle. I heard you from Kalimdor.", Purse(500) },
  { "orc", "A thousand gold! I will now call you boss. For today.", rich = true },
  -- the class
  { "orc", "A shaman! Ask the spirits what sells on Thursday. They never tell me.", function(c) return c.class == "SHAMAN" end },
  { "dwarf", "Mind the totems by the door, shaman. Someone tripped and invented a dance.", function(c) return c.class == "SHAMAN" end },
  { "orc", "Rogue. I counted the spoons.", function(c) return c.class == "ROGUE" end },
  { "dwarf", "A mage! Be a dear and conjure us a snack.", function(c) return c.class == "MAGE" end },
  -- a while away
  { "dwarf", "There you are! I'd nearly finished your beer. I had finished your beer.", function(c) return c.away >= 2 end },
  { "orc", "You were gone for days. I did not cry. The roof leaks.", function(c) return c.away >= 3 end },
}
Welcome.LINES = LINES

-- One line for now, but none of the texts in `recent`: { who, text }.
function Welcome.Pick(context, recent)
  local special, plain, said = {}, {}, {}
  for _, text in ipairs(recent) do said[text] = true end
  for _, line in ipairs(LINES) do
    if context.rich and line.rich then return line end
    if not said[line[2]] and not line.rich then
      if not line[3] then plain[#plain + 1] = line
      elseif line[3](context) then special[#special + 1] = line end
    end
  end
  local from = #special > 0 and math.random() < 0.4 and special or plain
  return from[math.random(#from)]
end

function Welcome.Title(name, context)
  local hour = context.hour
  local part = hour >= 5 and hour < 12 and "Good morning" or hour >= 12 and hour < 17 and "Good afternoon"
    or hour >= 17 and hour < 23 and "Good evening" or "Still up"
  if math.random() < 0.4 then part = "Welcome back" end
  return part .. ", " .. name .. (part == "Still up" and "?" or "!")
end

---------------------------------------------------------------------------
-- The window
---------------------------------------------------------------------------

local window

local function Cell(texture, n)
  local column, row = (n - 1) % 4, n > 4 and 1 or 0
  texture:SetTexCoord(column / 4, (column + 1) / 4, row / 2, (row + 1) / 2)
end

local function Box(parent, layer, r, g, b)
  local t = parent:CreateTexture(nil, layer)
  t:SetColorTexture(r, g, b, 1)
  return t
end

local function Text(parent, size, r, g, b)
  local s = parent:CreateFontString(nil, "OVERLAY", "GameFontNormal")
  s:SetFont(STANDARD_TEXT_FONT or "Fonts\\FRIZQT__.TTF", size, "")
  s:SetShadowOffset(0, 0)
  s:SetTextColor(r, g, b)
  s:SetJustifyH("LEFT")
  return s
end

-- One unit of this window is one pixel of the screen, so the drawing stays sharp; p is the size of one drawn pixel.
local function Create()
  local _, screen = GetPhysicalScreenSize()
  screen = screen and screen > 0 and screen or 1080
  local p = math.max(1, math.floor(screen / 720 + 0.5))
  local size, wide, plank = 128 * p, 176 * p, 9 * p              -- the character, the bubble, the counter

  local f = CreateFrame("Frame", "AHSnapshotWelcomeWindow", UIParent)
  f:SetIgnoreParentScale(true)
  f:SetScale(768 / screen)
  f:SetFrameStrata("HIGH")
  f:SetSize(size + wide + 16 * p, size + plank)
  f:EnableMouse(true)
  f.p, f.rest = p, -math.floor(screen * 0.12)

  f.who = f:CreateTexture(nil, "ARTWORK")
  f.who:SetTexture(PICTURE, "CLAMP", "CLAMP", "NEAREST")
  f.who:SetSize(size, size)

  -- the counter, over the character's lower edge
  local edge = Box(f, "BORDER", 0.10, 0.06, 0.04)
  edge:SetPoint("BOTTOMLEFT", 0, 0)
  edge:SetPoint("BOTTOMRIGHT", 0, 0)
  edge:SetHeight(plank)
  local wood = Box(f, "ARTWORK", 0.43, 0.25, 0.12)
  wood:SetPoint("BOTTOMLEFT", p, p)
  wood:SetPoint("BOTTOMRIGHT", -p, p)
  wood:SetHeight(plank - 2 * p)
  local shine = Box(f, "OVERLAY", 0.68, 0.43, 0.22)
  shine:SetPoint("TOPLEFT", wood, "TOPLEFT", 0, 0)
  shine:SetPoint("TOPRIGHT", wood, "TOPRIGHT", 0, 0)
  shine:SetHeight(p)

  -- the bubble: a parchment with stepped corners and a tail
  local bubble = CreateFrame("Frame", nil, f)
  bubble:SetPoint("BOTTOMLEFT", f, "BOTTOMLEFT", size + 8 * p, plank + 14 * p)
  bubble:SetWidth(wide)
  f.bubble = bubble
  local ink, paper = { 0.13, 0.08, 0.05 }, { 0.93, 0.85, 0.67 }
  for _, part in ipairs({ { ink, "BACKGROUND", 0, 2 }, { ink, "BACKGROUND", 2, 0 }, { ink, "BACKGROUND", 1, 1 },
                          { paper, "BORDER", 1, 3 }, { paper, "BORDER", 3, 1 }, { paper, "BORDER", 2, 2 } }) do
    local t = Box(bubble, part[2], unpack(part[1]))
    t:SetPoint("TOPLEFT", part[3] * p, -part[4] * p)
    t:SetPoint("BOTTOMRIGHT", -part[3] * p, part[4] * p)
  end
  for i = 1, 5 do                                                -- the tail, pointing at the speaker
    local dark, light = Box(bubble, "BORDER", unpack(ink)), Box(bubble, "ARTWORK", unpack(paper))
    dark:SetSize(p, (12 - 2 * i) * p)
    dark:SetPoint("LEFT", bubble, "LEFT", -(i - 1) * p, 0)
    light:SetSize(p, math.max(0.01, (10 - 2 * i) * p))
    light:SetPoint("LEFT", bubble, "LEFT", -(i - 1) * p, 0)
  end

  f.title = Text(bubble, 8 * p, 0.55, 0.20, 0.06)
  f.title:SetPoint("TOPLEFT", 8 * p, -7 * p)
  f.title:SetWidth(wide - 16 * p)
  f.line = Text(bubble, 9 * p, 0.13, 0.08, 0.05)
  f.line:SetPoint("TOPLEFT", f.title, "BOTTOMLEFT", 0, -4 * p)
  f.line:SetWidth(wide - 16 * p)
  f.small = Text(bubble, 7 * p, 0.42, 0.31, 0.20)
  f.small:SetPoint("TOPLEFT", f.line, "BOTTOMLEFT", 0, -5 * p)
  f.small:SetWidth(wide - 16 * p)

  f:SetScript("OnMouseUp", function() f:Hide() end)
  f:SetScript("OnUpdate", function(_, passed) if not pcall(Welcome.Step, passed) then f:Hide() end end)
  return f
end

local function Place(y, shake)
  window:ClearAllPoints()
  window:SetPoint("TOP", UIParent, "TOP", 0, y)
  window.who:ClearAllPoints()
  window.who:SetPoint("BOTTOMLEFT", window, "BOTTOMLEFT", 0, 7 * window.p + (shake and window.p or 0))
end

local function Sound(name, id)
  pcall(PlaySound, SOUNDKIT and SOUNDKIT[name] or id)
end

-- Called on every drawn frame while it is shown.
function Welcome.Step(passed)
  local f = window
  f.age = f.age + passed
  local act = f.act[f.step]
  f.left = f.left - passed
  if f.left <= 0 then
    f.step = f.step < #f.act and f.step + 1 or #f.act - 1
    act = f.act[f.step]
    f.left = act[2]
    Cell(f.who, act[1])
    if act.bang then Sound("AUCTION_WINDOW_OPEN", 5274) end
  end
  if f.age < IN then
    local still = 1 - f.age / IN
    Place(math.floor(f.rest + (f:GetHeight() - f.rest) * still * still))
  else
    Place(f.rest, act.bang and act[2] - f.left < 0.08)
  end
  if f:IsMouseOver() then f.age = math.min(f.age, STAY) end      -- as long as the mouse is on it
  if f.age > STAY + OUT then f:Hide()
  elseif f.age > STAY then f:SetAlpha(1 - (f.age - STAY) / OUT) end
end

-- line = { who, text } from Pick.
function Welcome.Show(line, title, small)
  window = window or Create()
  local f = window
  f.act, f.step, f.age = ACTS[line[1]], 1, 0
  f.left = f.act[1][2]
  f.title:SetText(title)
  f.line:SetText(line[2])
  f.small:SetText(small)
  f.bubble:SetHeight(math.ceil(f.title:GetStringHeight() + f.line:GetStringHeight() + f.small:GetStringHeight()) + 23 * f.p)
  Cell(f.who, f.act[1][1])
  f:SetAlpha(1)
  Place(f:GetHeight())
  f:Show()
end

function Welcome.Hide()
  if window then window:Hide() end
end
