import { reactive } from 'vue'
import { sampleRoomGroups, sampleZoneGroups, sampleSceneSections } from '../data/sample.js'
import { buildViewModel } from '../lib/snapshot.js'
import { xyToHex, mirekToHex } from '../lib/huecolor.js'
import { throttled } from '../lib/throttle.js'

export const store = reactive({
  roomGroups: sampleRoomGroups,
  zoneGroups: sampleZoneGroups,
  sceneSections: sampleSceneSections,
  bridgeOk: true,
  configured: true,
  toast: null, // last error: raw bridge text or an error code ('unreachable'), auto-cleared

  sync: {
    initialized: false,
    running: false,
    fps: 30,
    output: '',
    saturation: 1.6,
    smoothing: 0.1, // seconds
    configId: null,
    configs: [], // [{ id, name, channels }] - Entertainment areas
    channels: [], // [{ channel_id, name }]
    outputs: [],
  },
})

function api() {
  return window.pywebview?.api ?? null
}

let toastTimer = null
function showError(msg) {
  store.toast = msg
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => (store.toast = null), 5000)
}

function report(res) {
  if (res?.error) showError(res.error)
  return res
}

export function apiReady() {
  return new Promise((resolve) => {
    const ready = () => window.pywebview?.api?.get_snapshot
    if (ready()) {
      resolve()
      return
    }
    const timer = setInterval(() => {
      if (ready()) {
        clearInterval(timer)
        resolve()
      }
    }, 100)
  })
}

let showingSample = true
let loadSeq = 0

export async function loadSnapshot() {
  const a = api()
  if (!a?.get_snapshot) return // dev-in-a-plain-browser: keep sample data
  if (showingSample) {
    // Real shell: the sample rooms must never pass for real ones, not even
    // while a dead bridge is still timing out (up to 10s), nor after.
    showingSample = false
    Object.assign(store, { roomGroups: [], zoneGroups: [], sceneSections: [] })
  }

  const seq = ++loadSeq
  const result = await a.get_snapshot()
  // A slow load (say, timing out on the bridge's old address) must not
  // overwrite a newer one that already succeeded.
  if (seq !== loadSeq) return
  if (result.error === 'not_configured') {
    store.bridgeOk = false
    store.configured = false
    return
  }
  if (result.error) {
    store.bridgeOk = false
    showError(result.error)
    return
  }

  const vm = buildViewModel(result.data)
  store.roomGroups = vm.roomGroups
  store.zoneGroups = vm.zoneGroups
  store.sceneSections = vm.sceneSections
  store.bridgeOk = true
  store.configured = true
}

export function initSnapshot() {
  apiReady().then(loadSnapshot)
}

function findLamp(id) {
  for (const group of [...store.roomGroups, ...store.zoneGroups]) {
    const lamp = group.lamps.find((l) => l.id === id)
    if (lamp) return lamp
  }
  return null
}

let reloadTimer = null
function scheduleReload() {
  clearTimeout(reloadTimer)
  reloadTimer = setTimeout(loadSnapshot, 700)
}

// The bridge echoes each write back over SSE a moment later; while the user
// is still dragging, applying those echoes would yank the slider/wheel back
// to an older value. Lamps written locally ignore SSE for this long.
const ECHO_MS = 1500
const heldUntil = new Map() // lamp id -> timestamp

function hold(ids) {
  const until = Date.now() + ECHO_MS
  for (const id of ids) heldUntil.set(id, until)
}

function patchLampFromSSE(fragment) {
  const lamp = findLamp(fragment.id)
  if (!lamp || (heldUntil.get(lamp.id) ?? 0) > Date.now()) return
  if (fragment.on) lamp.on = !!fragment.on.on
  if (fragment.dimming) lamp.bri = Math.round(fragment.dimming.brightness)
  if (fragment.color?.xy) lamp.color = xyToHex(fragment.color.xy.x, fragment.color.xy.y, 100)
  else if (fragment.color_temperature?.mirek) lamp.color = mirekToHex(fragment.color_temperature.mirek, 100)
  if (fragment.effects?.status) lamp.effect = fragment.effects.status
}

/** Call once on app start, alongside initSnapshot(). */
export function initSSE() {
  window.__lumenSSE = (payload) => {
    if (payload.type === 'update') {
      for (const light of payload.lights) patchLampFromSSE(light)
    } else if (payload.type === 'change') {
      scheduleReload()
    } else if (payload.type === 'status') {
      if (!payload.ok) showError(payload.error ?? 'unreachable')
      else scheduleReload() // connected, back after an outage, or at a new address: catch up
      store.bridgeOk = payload.ok
    }
  }
}

// Bridge rate guidance: ~10 commands/s for a light, ~1/s for a group. Past
// that it answers 429, which would now surface as an error toast mid-drag.
const LIGHT_MS = 100
const GROUP_MS = 1000

function putLight(id, payload) {
  hold([id])
  throttled(`light:${id}`, LIGHT_MS, (p) => api()?.put_light(id, p)?.then(report), payload)
}

export function writeLampOn(id, on) {
  const lamp = findLamp(id)
  if (lamp) lamp.on = on
  putLight(id, { on: { on } })
}

export function writeLampBri(id, bri) {
  const lamp = findLamp(id)
  if (lamp) {
    lamp.bri = bri
    lamp.on = bri > 0
  }
  putLight(id, bri > 0 ? { on: { on: true }, dimming: { brightness: bri } } : { on: { on: false } })
}

export function writeLampColor(id, hex, xy) {
  const lamp = findLamp(id)
  if (lamp) {
    lamp.color = hex
    lamp.on = true
  }
  putLight(id, { on: { on: true }, color: { xy: { x: xy[0], y: xy[1] } } })
}

export function writeLampMirek(id, mirek) {
  const lamp = findLamp(id)
  if (lamp) {
    lamp.color = mirekToHex(mirek, 100)
    lamp.on = true
  }
  putLight(id, { on: { on: true }, color_temperature: { mirek } })
}

export function writeLampEffect(id, effect) {
  const lamp = findLamp(id)
  if (lamp) {
    lamp.effect = effect
    if (effect !== 'no_effect') lamp.on = true
  }
  putLight(id, effect === 'no_effect' ? { effects: { effect } } : { on: { on: true }, effects: { effect } })
}

function writeToGroupOrLamps(group, payload) {
  const glId = group.groupedLightId
  if (glId) {
    hold(group.lamps.map((l) => l.id))
    throttled(`group:${glId}`, GROUP_MS, (p) => api()?.put_grouped_light(glId, p)?.then(report), payload)
  } else {
    for (const l of group.lamps) putLight(l.id, payload)
  }
}

export function writeGroupOn(group, on) {
  for (const l of group.lamps) l.on = on
  writeToGroupOrLamps(group, { on: { on } })
}

export function writeGroupBri(group, pct) {
  for (const l of group.lamps) {
    l.bri = pct
    l.on = pct > 0
  }
  writeToGroupOrLamps(group, pct > 0 ? { on: { on: true }, dimming: { brightness: pct } } : { on: { on: false } })
}

export async function recallScene(sceneId, dynamic = false) {
  report(await api()?.recall_scene(sceneId, dynamic))
  setTimeout(loadSnapshot, 600)
}

export async function discoverBridge() {
  return (await api()?.discover_bridge()) ?? { error: 'no_api' }
}

export async function startPairing(ip) {
  return (await api()?.start_pairing(ip)) ?? { error: 'no_api' }
}

export async function pairStatus() {
  return (await api()?.pair_status()) ?? { status: 'idle' }
}

export async function loadConfig() {
  return (await api()?.get_config()) ?? {}
}

export async function saveSettings(patch) {
  await api()?.save_settings(patch)
}

export async function setBridgeIp(ip) {
  await api()?.set_bridge_ip(ip)
  await loadSnapshot()
}

export async function disconnectBridge() {
  await api()?.disconnect()
  store.configured = false
  store.bridgeOk = false
}

export async function saveGroup(kind, groupId, name, lightIds) {
  const res = report((await api()?.save_group(kind, groupId, name, lightIds)) ?? { error: 'no_api' })
  if (!res.error) await loadSnapshot()
  return res
}

export async function deleteGroup(kind, groupId) {
  const res = report((await api()?.delete_group(kind, groupId)) ?? { error: 'no_api' })
  if (!res.error) await loadSnapshot()
  return res
}

export async function saveScene(sceneId, name, groupId, groupKind) {
  const res = report((await api()?.save_scene(sceneId, name, groupId, groupKind)) ?? { error: 'no_api' })
  if (!res.error) await loadSnapshot()
  return res
}

export async function deleteScene(sceneId) {
  const res = report((await api()?.delete_scene(sceneId)) ?? { error: 'no_api' })
  if (!res.error) await loadSnapshot()
  return res
}

async function listEntertainmentConfigs() {
  return (await api()?.list_entertainment_configs()) ?? { error: 'no_api' }
}

async function getChannelNames(configId) {
  const result = await api()?.get_channel_names(configId)
  return result?.data ?? []
}

async function listOutputs() {
  const result = await api()?.list_outputs()
  return result?.data ?? []
}

async function syncStatus() {
  return (await api()?.sync_status()) ?? { running: false, error: null }
}

export async function syncPreview() {
  const result = await api()?.sync_preview()
  return result?.colors ?? []
}


export async function initSync() {
  if (store.sync.initialized) return
  store.sync.initialized = true

  const cfg = await loadConfig()
  await loadAreas(cfg.sync_config_id)
  store.sync.outputs = await listOutputs()

  store.sync.output = cfg.sync_output || ''
  store.sync.saturation = cfg.sync_saturation ?? 1.6
  store.sync.smoothing = cfg.sync_smoothing ?? 0.1
  store.sync.fps = cfg.sync_fps ?? 30

  const status = await syncStatus()
  store.sync.running = status.running
  if (status.running) store.sync.fps = status.fps
}

// Keeps `preferId` selected when it still exists, else falls back to the first area.
async function loadAreas(preferId) {
  store.sync.configs = (await listEntertainmentConfigs()).data ?? []
  const area = store.sync.configs.find((c) => c.id === preferId) ?? store.sync.configs[0]
  store.sync.configId = area?.id ?? null
  store.sync.channels = area ? await getChannelNames(area.id) : []
}

export async function selectSyncArea(id) {
  saveSettings({ sync_config_id: id })
  await loadAreas(id)
}

export async function entertainmentLayout(configId) {
  const res = report((await api()?.entertainment_layout(configId)) ?? { error: 'no_api' })
  return res.data ?? []
}

export async function saveEntertainment(configId, name, members) {
  const res = report((await api()?.save_entertainment(configId, name, members)) ?? { error: 'no_api' })
  if (!res.error) await selectSyncArea(res.id)
  return res
}

export async function identifyLamp(deviceId) {
  report(await api()?.identify_lamp(deviceId))
}

export async function deleteEntertainment(configId) {
  const res = report((await api()?.delete_entertainment(configId)) ?? { error: 'no_api' })
  if (!res.error) await loadAreas(null)
  return res
}

export async function startSync() {
  const { output, saturation, fps, configId, smoothing } = store.sync
  const res = (await api()?.start_sync(output, saturation, fps, configId, smoothing)) ?? { error: 'no_api' }
  if (!res.error) store.sync.running = true
  return res
}

export async function stopSync() {
  const res = (await api()?.stop_sync()) ?? { error: 'no_api' }
  store.sync.running = false
  return res
}

export function setSyncOutput(output) {
  store.sync.output = output
  saveSettings({ sync_output: output })
  if (store.sync.running) api()?.set_sync_output(output)
}

export function setSyncSaturation(saturation) {
  store.sync.saturation = saturation
  saveSettings({ sync_saturation: saturation })
  if (store.sync.running) api()?.set_sync_saturation(saturation)
}

export function setSyncSmoothing(smoothing) {
  store.sync.smoothing = smoothing
  saveSettings({ sync_smoothing: smoothing })
  if (store.sync.running) api()?.set_sync_smoothing(smoothing)
}

export async function setSyncFps(fps) {
  store.sync.fps = fps
  saveSettings({ sync_fps: fps })
  if (store.sync.running) {
    // "Changing fps requires stop/start" - redesign/README.md
    await stopSync()
    const res = await startSync()
    if (res.error) return res
  }
  return { ok: true }
}
