-- Lumen: Philips Hue state in the Noctalia bar, through Lumen's `hue` CLI.
-- Click toggles the lights, scrolling changes their brightness.

local HUE = "hue"
local STEP = 10 -- brightness % per scroll detent

local function target()
  local t = noctalia.getConfig("target")
  return (t == nil or t == "") and "all" or t
end

-- Every refresh gets a number; only the newest one may draw, so a slow poll
-- can't paint over the result of a click that came after it.
local seq = 0

local function show(result)
  if result.exitCode ~= 0 then
    barWidget.setGlyph("bulb-off")
    barWidget.setGlyphColor("on_surface_variant")
    barWidget.setText("")
    barWidget.setTooltip("Lumen: " .. (result.stderr ~= "" and result.stderr or "hue failed"))
    return
  end
  local ok, state = pcall(noctalia.json.decode, result.stdout)
  if not ok or type(state) ~= "table" then
    barWidget.setTooltip("Lumen: unexpected output from hue status")
    return
  end
  local on = state.class == "on"
  barWidget.setGlyph(on and "bulb-filled" or "bulb-off")
  barWidget.setGlyphColor(on and "primary" or "on_surface_variant")
  barWidget.setText(on and state.text or "")
  barWidget.setTooltip(state.tooltip)
end

local function refresh()
  seq += 1
  local mine = seq
  noctalia.runAsync({ HUE, "status", "--json", target() }, function(result)
    if mine == seq then
      show(result)
    end
  end)
end

function update()
  refresh()
end

function onClick()
  noctalia.runAsync({ HUE, "toggle", target() }, refresh)
end

-- Fast scrolling sends many detents: add them up while one `hue bri` runs,
-- then send the sum, instead of racing several relative changes.
local pending, sending = 0, false

local function sendBrightness()
  if sending or pending == 0 then
    return
  end
  sending = true
  local delta = pending
  pending = 0
  noctalia.runAsync({ HUE, "bri", target(), (delta > 0 and "+" or "") .. tostring(delta) }, function()
    sending = false
    if pending ~= 0 then
      sendBrightness()
    else
      refresh()
    end
  end)
end

function onScroll(axis, steps)
  if axis ~= "vertical" then
    return
  end
  pending -= steps * STEP -- steps < 0 when scrolling up
  sendBrightness()
end

-- `noctalia msg plugin local/lumen:hue all refresh` (e.g. after a Lumen keybind)
function onIpc(event)
  if event == "refresh" then
    refresh()
  end
end

noctalia.setUpdateInterval(5000)
refresh()
