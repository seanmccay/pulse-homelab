import { start } from './host.js'
import { logoState, setIconRedraw } from './icons.js'

const kinds = { health: 0, apps: 1, stacks: 2, catalog: 3, stats: 4, vpn: 5, config: 6, logs: 7, notice: 8, vpnConfig: 9, credentials: 10, actionError: 11, vpnUi: 12, actionBusy: 13, hosted: 14, hostedLogs: 15, appUi: 16, serviceStats: 17, vpnSecrets: 18, updates: 19 }
const VPN_FIELD_LABELS = new Set([
  'Provider',
  'Server Country / Region',
  'Server regions',
  'OpenVPN username',
  'OpenVPN password',
  'OpenVPN password (blank keeps current)',
  'WireGuard private key',
  'WireGuard private key (blank keeps current)',
  'WireGuard addresses',
])
const encoder = new TextEncoder()
const decoder = new TextDecoder()
let lastCredentials = { stack: '', services: [] }
let lastVpnSecrets = { openvpn_password: '', wireguard_private_key: '' }
let lastCompose = ''
let lastEnv = ''
let lastLogs = ''
let lastAppLogs = ''
let lastHosted = { apps: [] }
let lastActionError = ''

function setStatus(text) {
  const el = document.getElementById('status')
  if (el) el.textContent = text
}

function clampPageScroll() {
  const surface = document.getElementById('surface')
  const access = document.getElementById('access')
  if (surface) {
    surface.scrollTop = 0
    surface.scrollLeft = 0
  }
  if (access) {
    access.scrollTop = 0
    access.scrollLeft = 0
  }
  if (window.scrollX || window.scrollY) window.scrollTo(0, 0)
}

function wasmCall(ui, name, ...args) {
  const fn = ui.wasm?.[name]
  if (!fn) throw Error(`missing export ${name}`)
  return fn(ui.wasmHandle, ...args)
}

function syncReaderScroll(ui) {
  if (!ui?.wasm?.pulse_reader_scroll || !ui?.wasm?.pulse_set_reader_scroll) return
  const offset = ui.wasm.pulse_reader_scroll(ui.wasmHandle)
  ui.wasm.pulse_set_reader_scroll(ui.wasmHandle, offset)
  if (ui.wasm.pulse_reader_h && ui.wasm.pulse_set_reader_h) {
    ui.wasm.pulse_set_reader_h(ui.wasmHandle, ui.wasm.pulse_reader_h(ui.wasmHandle))
  }
}

function pulseLayout(ui) {
  const wasm = ui?.wasm
  const handle = ui?.wasmHandle
  if (!wasm || handle == null) return null
  const call = (name) => (typeof wasm[name] === 'function' ? wasm[name](handle) : 0)
  return {
    listBottom: call('pulse_list_bottom'),
    readerBottom: call('pulse_reader_card_bottom'),
    launchBottom: call('pulse_launch_bottom'),
    catalogListBottom: call('pulse_catalog_list_bottom'),
    catalogDockBottom: call('pulse_catalog_dock_bottom'),
    vpnBottom: call('pulse_vpn_bottom'),
    appsListBottom: call('pulse_apps_list_bottom'),
    appsPaneBottom: call('pulse_apps_pane_bottom'),
    appsListScroll: call('pulse_apps_list_scroll'),
    readerScroll: call('pulse_reader_scroll'),
    listScroll: call('pulse_list_scroll'),
    detailsScroll: call('pulse_details_scroll'),
    detailsBottom: call('pulse_details_bottom'),
    reader: {
      x: call('pulse_reader_card_x'),
      y: call('pulse_reader_card_y'),
      w: call('pulse_reader_card_w'),
      h: call('pulse_reader_card_h'),
    },
    inner: window.innerHeight,
  }
}

function bindReaderScrollbarDrag(ui, host) {
  const surface = document.getElementById('surface')
  if (!surface) return
  let drag = null
  const onBar = (ev, layout) => {
    const r = layout?.reader
    if (!r || !(r.w > 40) || !(r.h > 40)) return false
    return ev.clientX >= r.x + r.w - 22 && ev.clientX <= r.x + r.w + 2 && ev.clientY >= r.y && ev.clientY <= r.y + r.h
  }
  surface.addEventListener('pointerdown', ev => {
    const layout = pulseLayout(ui)
    if (!onBar(ev, layout)) return
    drag = { id: ev.pointerId, y: ev.clientY }
    try { surface.setPointerCapture(ev.pointerId) } catch { /* capture is optional for drag-to-scroll */ }
  })
  surface.addEventListener('pointermove', ev => {
    if (!drag || ev.pointerId !== drag.id) return
    const dy = ev.clientY - drag.y
    if (Math.abs(dy) < 1) return
    drag.y = ev.clientY
    surface.dispatchEvent(new WheelEvent('wheel', {
      deltaY: dy * 3.2,
      clientX: ev.clientX,
      clientY: ev.clientY,
      bubbles: true,
      cancelable: true,
    }))
    try { syncReaderScroll(ui) } catch { /* thumb tracks the last known offset */ }
    if (typeof host?.redraw === 'function') host.redraw()
  })
  const endDrag = ev => {
    if (drag && ev.pointerId === drag.id) drag = null
  }
  surface.addEventListener('pointerup', endDrag)
  surface.addEventListener('pointercancel', endDrag)
}

function setJson(ui, kind, text) {
  const bytes = encoder.encode(text)
  const cap = Math.max(bytes.length, 1)
  const ptr = ui.wasm.blood_alloc(cap, 16) >>> 0
  new Uint8Array(ui.wasm.memory.buffer, ptr, bytes.length).set(bytes)
  wasmCall(ui, 'pulse_set_json', kind, ptr, bytes.length)
  ui.wasm.blood_free(ptr, cap)
}

function readExport(ui, name) {
  const cap = 16384
  const ptr = ui.wasm.blood_alloc(cap, 16) >>> 0
  const n = wasmCall(ui, name, ptr, cap) >>> 0
  const text = decoder.decode(new Uint8Array(ui.wasm.memory.buffer, ptr, n))
  ui.wasm.blood_free(ptr, cap)
  return text
}

async function getJson(path) {
  const res = await fetch(path)
  const text = await res.text()
  return { ok: res.ok, status: res.status, text }
}

function rememberCredentials(text) {
  try {
    lastCredentials = JSON.parse(text)
  } catch {
    lastCredentials = { stack: '', services: [] }
  }
}

function flattenCredValues(payload) {
  const out = []
  for (const svc of payload?.services || []) {
    for (const field of svc.fields || []) out.push(String(field.value ?? ''))
  }
  return out
}

async function refresh(ui, host) {
  const [health, apps, stacks, catalog, stats, vpn, vpnConfig, hosted, updates] = await Promise.all([
    getJson('/health'),
    getJson('/api/overview'),
    getJson('/api/stacks'),
    getJson('/api/catalog'),
    getJson('/api/system/stats'),
    getJson('/api/vpn/status'),
    getJson('/api/vpn/config'),
    getJson('/api/apps'),
    getJson('/api/updates'),
  ])
  setJson(ui, kinds.health, health.text)
  setJson(ui, kinds.apps, apps.text)
  setJson(ui, kinds.hosted, hosted.text)
  try { lastHosted = JSON.parse(hosted.ok ? hosted.text : '{"apps":[]}') } catch { lastHosted = { apps: [] } }
  setJson(ui, kinds.stacks, stacks.text)
  setJson(ui, kinds.catalog, catalog.text)
  setJson(ui, kinds.stats, stats.text)
  setJson(ui, kinds.vpn, vpn.text)
  setJson(ui, kinds.vpnConfig, vpnConfig.text)
  setJson(ui, kinds.updates, updates.ok ? updates.text : '{"targets":[],"history":[]}')
  const selected = readExport(ui, 'pulse_selected')
  if (selected) {
    const cfg = await getJson(`/api/stacks/${encodeURIComponent(selected)}/config`)
    const logs = await getJson(`/api/containers/${encodeURIComponent(selected)}/logs`)
    const creds = await getJson(`/api/stacks/${encodeURIComponent(selected)}/credentials`)
    setJson(ui, kinds.config, cfg.text)
    setJson(ui, kinds.logs, logs.text)
    try {
      const parsed = JSON.parse(cfg.ok ? cfg.text : '{}')
      lastCompose = String(parsed.compose || '')
      lastEnv = String(parsed.env || '')
    } catch {
      lastCompose = ''
      lastEnv = ''
    }
    try {
      lastLogs = String(JSON.parse(logs.ok ? logs.text : '{}').logs || '')
    } catch {
      lastLogs = ''
    }
    rememberCredentials(creds.ok ? creds.text : '{"stack":"","services":[]}')
    setJson(ui, kinds.credentials, creds.ok ? creds.text : '{"stack":"","services":[]}')
  }
  const selectedApp = readExport(ui, 'pulse_selected_app')
  window.__pulseSelectedApp = selectedApp
  if (selectedApp) {
    const kind = readExport(ui, 'pulse_app_log_kind') || 'runtime'
    const appLogs = await getJson(`/api/apps/${encodeURIComponent(selectedApp)}/logs?kind=${encodeURIComponent(kind)}`)
    setJson(ui, kinds.hostedLogs, appLogs.ok ? appLogs.text : '{"slug":"","kind":"runtime","logs":""}')
    try { lastAppLogs = String(JSON.parse(appLogs.ok ? appLogs.text : '{}').logs || '') } catch { lastAppLogs = '' }
  }
  try {
    const h = JSON.parse(health.text)
    setStatus(`Pulse · ${h.mode}${h.readonly ? ' · read-only' : ''}`)
  } catch {
    setStatus('Pulse')
  }
  syncReaderScroll(ui)
  if (typeof host?.redraw === 'function') host.redraw()
}

function noticeText(ok, text, fallback) {
  if (ok) return fallback
  try {
    const parsed = JSON.parse(text)
    return parsed.message || text
  } catch {
    return text
  }
}

async function writeClipboard(value) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value)
      return true
    } catch {
      // Fall through to the textarea path used by some headless browsers.
    }
  }
  const area = document.createElement('textarea')
  area.value = value
  area.setAttribute('readonly', '')
  area.style.position = 'fixed'
  area.style.left = '-9999px'
  document.body.appendChild(area)
  area.select()
  const ok = document.execCommand('copy')
  area.remove()
  return ok
}

async function copyFile(ui, pending) {
  const kind = pending.slice('copyfile:'.length)
  const text = kind === 'logs' ? lastLogs : kind === 'app-logs' ? lastAppLogs : kind === 'env' ? lastEnv : kind === 'error' ? lastActionError : lastCompose
  const label = kind === 'logs' || kind === 'app-logs' ? 'logs' : kind === 'env' ? '.env' : kind === 'error' ? 'error' : 'compose.yml'
  if (!text) {
    setJson(ui, kinds.notice, 'err:Nothing to copy')
    return
  }
  const copied = await writeClipboard(text)
  if (copied) {
    setJson(ui, kinds.notice, `ok:Copied ${label}`)
    scheduleNoticeClear(ui)
  } else {
    setJson(ui, kinds.notice, 'err:Clipboard copy failed')
  }
}

async function copyCredential(ui, pending) {
  const ix = Number(pending.slice('copycred:'.length))
  const values = flattenCredValues(lastCredentials)
  const value = Number.isInteger(ix) && ix >= 0 && ix < values.length ? values[ix] : ''
  if (!value) {
    setJson(ui, kinds.notice, 'err:Nothing to copy')
    return
  }
  const copied = await writeClipboard(value)
  if (copied) {
    setJson(ui, kinds.notice, 'ok:Copied credential')
    scheduleNoticeClear(ui)
  } else {
    setJson(ui, kinds.notice, 'err:Clipboard copy failed')
  }
}

let vpnSaveFade = 0
let vpnRestartFade = 0
const VPN_FADE_MS = 3000

function vpnUiStatus(ui, payload) {
  setJson(ui, kinds.vpnUi, JSON.stringify(payload))
  if (payload?.kind === 'save' && payload.status === 'saved') {
    if (vpnSaveFade) clearTimeout(vpnSaveFade)
    vpnSaveFade = setTimeout(() => {
      vpnSaveFade = 0
      vpnUiStatus(ui, { kind: 'save', status: 'fade', gen: payload.gen })
    }, VPN_FADE_MS)
  }
  if (payload?.kind === 'restart' && payload.status === 'restarted') {
    if (vpnRestartFade) clearTimeout(vpnRestartFade)
    vpnRestartFade = setTimeout(() => {
      vpnRestartFade = 0
      vpnUiStatus(ui, { kind: 'restart', status: 'fade' })
    }, VPN_FADE_MS)
  }
}

function isVpnField(el) {
  if (!el || el.tagName !== 'INPUT') return false
  const label = (el.getAttribute('aria-label') || el.placeholder || '').trim()
  return VPN_FIELD_LABELS.has(label)
}

const APP_FIELD_LABELS = new Set([
  'Source directory path',
  'Container port',
  'Host port',
  'Health check path',
  'Persistent data mount',
  'Image reference',
  'Local build path',
  'Local domain',
  'e.g. garden.home.arpa',
  'Value for PORT',
  'Value for GARDEN_DB_PATH',
  'Value for GARDEN_SEED_DIR',
  'Value for GARDEN_ADMIN_TOKEN',
  'Value for STATUS_TOKEN',
])

function isAppValueField(el) {
  if (!el || el.tagName !== 'INPUT') return false
  const label = (el.getAttribute('aria-label') || el.placeholder || '').trim()
  return label.startsWith('Value for ')
}

function isAppField(el) {
  if (!el || el.tagName !== 'INPUT') return false
  const label = (el.getAttribute('aria-label') || el.placeholder || '').trim()
  return APP_FIELD_LABELS.has(label) || isAppValueField(el)
}

let appSaveFade = 0

function appUiStatus(ui, payload) {
  setJson(ui, kinds.appUi, JSON.stringify(payload))
  if (payload?.status === 'saved') {
    if (appSaveFade) clearTimeout(appSaveFade)
    appSaveFade = setTimeout(() => {
      appSaveFade = 0
      appUiStatus(ui, { status: 'fade', gen: payload.gen })
    }, 3000)
  }
}

function bindAppFlush(ui) {
  const flush = () => {
    try { wasmCall(ui, 'pulse_apps_flush') } catch { /* surface may still be opening */ }
  }
  document.addEventListener('focusout', ev => {
    if (isAppField(ev.target)) flush()
  })
  document.addEventListener('keydown', ev => {
    if (ev.key === 'Enter' && isAppField(ev.target)) {
      ev.preventDefault()
      flush()
    }
  }, true)
}

function hostedApp(slug) {
  return (lastHosted.apps || []).find(app => app.slug === slug) || null
}

async function copyAppText(ui, pending) {
  const kind = pending.slice('copytext:'.length)
  const slug = ''
  const apps = lastHosted.apps || []
  const selected = apps.find(app => app.slug === (window.__pulseSelectedApp || '')) || apps[0]
  let text = ''
  let label = kind
  if (kind === 'webhook') {
    text = selected ? `POST ${selected.webhook_url}` : ''
    label = 'webhook URL'
  } else if (kind === 'token') {
    text = selected ? String(selected.token || '') : ''
    label = 'deploy token'
  } else if (kind === 'snippet') {
    text = selected ? String(selected.ci_snippet || '') : ''
    label = 'CI snippet'
  } else if (kind === 'hosts') {
    const domain = selected ? String(selected.domain || '').trim() : ''
    text = domain ? `127.0.0.1 ${domain}` : ''
    label = '/etc/hosts snippet'
  }
  if (!text) {
    setJson(ui, kinds.notice, 'err:Nothing to copy')
    return
  }
  const copied = await writeClipboard(text)
  if (copied) {
    setJson(ui, kinds.notice, `ok:Copied ${label}`)
    scheduleNoticeClear(ui)
  } else {
    setJson(ui, kinds.notice, 'err:Clipboard copy failed')
  }
}

async function saveHostedApp(ui, pending) {
  const rest = pending.slice('app-save:'.length)
  const first = rest.indexOf(':')
  const second = rest.indexOf(':', first + 1)
  const slug = first >= 0 ? rest.slice(0, first) : ''
  const gen = second >= 0 ? Number(rest.slice(first + 1, second)) : 0
  let body
  try {
    body = JSON.parse(second >= 0 ? rest.slice(second + 1) : '{}')
  } catch {
    appUiStatus(ui, { status: 'err', error: 'App settings were not valid JSON', gen })
    return
  }
  const domain = Object.prototype.hasOwnProperty.call(body, 'domain') ? String(body.domain ?? '') : null
  const patch = { ...body }
  delete patch.domain
  const res = await fetch(`/api/apps/${encodeURIComponent(slug)}`, {
    method: 'PATCH',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(patch),
  })
  const text = await res.text()
  if (!res.ok) {
    appUiStatus(ui, { status: 'err', error: noticeText(false, text, 'Could not save app'), gen })
    return
  }
  if (domain !== null) {
    const domainRes = await fetch(`/api/apps/${encodeURIComponent(slug)}/domain`, {
      method: 'PUT',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ domain }),
    })
    const domainText = await domainRes.text()
    if (!domainRes.ok) {
      appUiStatus(ui, { status: 'err', error: noticeText(false, domainText, 'Could not save local domain'), gen })
      return
    }
  }
  try {
    const hosted = await getJson('/api/apps')
    setJson(ui, kinds.hosted, hosted.text)
    try { lastHosted = JSON.parse(hosted.ok ? hosted.text : '{"apps":[]}') } catch { lastHosted = { apps: [] } }
    const apps = await getJson('/api/overview')
    setJson(ui, kinds.apps, apps.text)
  } catch { /* the 0.8s poll will refresh Open URLs */ }
  appUiStatus(ui, { status: 'saved', error: '', gen })
}

function bindVpnFlush(ui) {
  const flush = () => {
    try { wasmCall(ui, 'pulse_vpn_flush') } catch { /* surface may still be opening */ }
  }
  document.addEventListener('focusout', ev => {
    if (isVpnField(ev.target)) flush()
  })
  document.addEventListener('keydown', ev => {
    if (ev.key === 'Enter' && isVpnField(ev.target)) {
      ev.preventDefault()
      flush()
    }
  }, true)
}

async function saveVpn(ui, pending) {
  const rest = pending.slice('vpn-save:'.length)
  const split = rest.indexOf(':')
  const gen = split >= 0 ? Number(rest.slice(0, split)) : 0
  let body
  try {
    body = JSON.parse(split >= 0 ? rest.slice(split + 1) : rest)
  } catch {
    vpnUiStatus(ui, { kind: 'save', status: 'err', error: 'VPN settings were not valid JSON', gen })
    return
  }
  body.restart = false
  const res = await fetch('/api/vpn/config', {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  })
  const text = await res.text()
  if (res.ok) {
    vpnUiStatus(ui, { kind: 'save', status: 'saved', error: '', gen })
  } else {
    vpnUiStatus(ui, { kind: 'save', status: 'err', error: noticeText(false, text, 'Could not save VPN settings'), gen })
  }
}

async function loadVpnSecrets(ui) {
  const secrets = await getJson('/api/vpn/secrets')
  if (!secrets.ok) return null
  try { lastVpnSecrets = JSON.parse(secrets.text) } catch { lastVpnSecrets = { openvpn_password: '', wireguard_private_key: '' } }
  setJson(ui, kinds.vpnSecrets, secrets.text)
  return lastVpnSecrets
}

async function copyVpnSecret(ui, pending) {
  const which = pending.slice('copyvpn:'.length)
  const secrets = await loadVpnSecrets(ui)
  const value = which === 'wg' ? secrets?.wireguard_private_key : secrets?.openvpn_password
  if (!value) {
    setJson(ui, kinds.notice, 'err:Nothing to copy')
    return
  }
  const copied = await writeClipboard(value)
  if (copied) {
    setJson(ui, kinds.notice, 'ok:Copied VPN secret')
    scheduleNoticeClear(ui)
  } else {
    setJson(ui, kinds.notice, 'err:Clipboard copy failed')
  }
}

async function setServiceVpn(ui, pending) {
  const parts = pending.slice('stack-vpn:'.length).split(':')
  const stack = parts[0] || ''
  const service = parts[1] || ''
  const viaVpn = parts[2] === '1'
  const res = await fetch(`/api/stacks/${encodeURIComponent(stack)}/service-vpn`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ service, via_vpn: viaVpn, confirm: true }),
  })
  const text = await res.text()
  const body = noticeText(res.ok, text, viaVpn ? `routing ${service} through Gluetun` : `removed ${service} from the VPN`)
  setJson(ui, kinds.notice, `${res.ok ? 'ok' : 'err'}:${body}`)
  if (res.ok) scheduleNoticeClear(ui)
  const stacks = await getJson('/api/stacks')
  if (stacks.ok) setJson(ui, kinds.stacks, stacks.text)
}

async function restartVpn(ui) {
  const res = await fetch('/api/vpn/restart', { method: 'POST' })
  const text = await res.text()
  if (res.ok) {
    vpnUiStatus(ui, { kind: 'restart', status: 'restarted', error: '' })
  } else {
    vpnUiStatus(ui, { kind: 'restart', status: 'err', error: noticeText(false, text, 'Could not restart Gluetun') })
  }
}

async function runAction(ui, pending) {
  if (!pending || pending === 'refresh') return
  if (pending.startsWith('inspect:')) return
  if (pending.startsWith('copycred:')) {
    await copyCredential(ui, pending)
    return
  }
  if (pending.startsWith('copyvpn:')) {
    await copyVpnSecret(ui, pending)
    return
  }
  if (pending === 'vpn-secrets') {
    await loadVpnSecrets(ui)
    return
  }
  if (pending.startsWith('stack-vpn:')) {
    await setServiceVpn(ui, pending)
    return
  }
  if (pending.startsWith('copyfile:')) {
    await copyFile(ui, pending)
    return
  }
  if (pending.startsWith('copytext:')) {
    await copyAppText(ui, pending)
    return
  }
  if (pending.startsWith('app-save:')) {
    await saveHostedApp(ui, pending)
    return
  }
  if (pending.startsWith('app-create:')) {
    const body = pending.slice('app-create:'.length)
    const res = await fetch('/api/apps', { method: 'POST', headers: { 'content-type': 'application/json' }, body })
    const text = await res.text()
    if (res.ok) {
      let slug = ''
      try { slug = String(JSON.parse(text).slug || '') } catch { slug = '' }
      appUiStatus(ui, { status: 'created', slug })
      setJson(ui, kinds.notice, `ok:Created ${slug || 'app'}`)
      scheduleNoticeClear(ui)
    } else {
      setJson(ui, kinds.notice, `err:${noticeText(false, text, 'Could not create app')}`)
    }
    return
  }
  if (pending.startsWith('app-deploy:')) {
    const slug = pending.slice('app-deploy:'.length)
    const res = await fetch(`/api/apps/${encodeURIComponent(slug)}/deploy`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}' })
    const text = await res.text()
    setJson(ui, kinds.notice, `${res.ok ? 'ok' : 'err'}:${noticeText(res.ok, text, `deployed ${slug}`)}`)
    if (res.ok) scheduleNoticeClear(ui)
    return
  }
  if (pending.startsWith('app-rollback:')) {
    const parts = pending.split(':')
    const slug = parts[1]
    const release = parts[2]
    const res = await fetch(`/api/apps/${encodeURIComponent(slug)}/rollback`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ release_id: release }),
    })
    const text = await res.text()
    setJson(ui, kinds.notice, `${res.ok ? 'ok' : 'err'}:${noticeText(res.ok, text, `rolled back ${slug}`)}`)
    if (res.ok) scheduleNoticeClear(ui)
    return
  }
  if (pending.startsWith('app-action:')) {
    const [, slug, action] = pending.split(':')
    const res = await fetch(`/api/apps/${encodeURIComponent(slug)}/action`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ action }),
    })
    const text = await res.text()
    setJson(ui, kinds.notice, `${res.ok ? 'ok' : 'err'}:${noticeText(res.ok, text, `${action} ${slug}`)}`)
    if (res.ok) scheduleNoticeClear(ui)
    return
  }
  if (pending.startsWith('app-delete:')) {
    const slug = pending.slice('app-delete:'.length)
    const res = await fetch(`/api/apps/${encodeURIComponent(slug)}`, { method: 'DELETE' })
    const text = await res.text()
    setJson(ui, kinds.notice, `${res.ok ? 'ok' : 'err'}:${noticeText(res.ok, text, `deleted ${slug}`)}`)
    if (res.ok) scheduleNoticeClear(ui)
    return
  }
  if (pending.startsWith('app-rotate:')) {
    const slug = pending.slice('app-rotate:'.length)
    const res = await fetch(`/api/apps/${encodeURIComponent(slug)}/rotate-token`, { method: 'POST' })
    const text = await res.text()
    setJson(ui, kinds.notice, `${res.ok ? 'ok' : 'err'}:${noticeText(res.ok, text, `rotated token for ${slug}`)}`)
    if (res.ok) scheduleNoticeClear(ui)
    return
  }
  if (pending.startsWith('inspect-app:') || pending.startsWith('app-logs:')) return
  if (pending.startsWith('vpn-save:')) {
    await saveVpn(ui, pending)
    return
  }
  if (pending === 'vpn-restart') {
    await restartVpn(ui)
    return
  }
  if (pending === 'update-check') {
    const res = await fetch('/api/updates/check', { method: 'POST' })
    const text = await res.text()
    setJson(ui, kinds.notice, `${res.ok ? 'ok' : 'err'}:${noticeText(res.ok, text, 'checked for updates')}`)
    if (res.ok) {
      setJson(ui, kinds.updates, text)
      scheduleNoticeClear(ui)
    }
    return
  }
  if (pending.startsWith('update-now:')) {
    const id = pending.slice('update-now:'.length)
    const res = await fetch(`/api/updates/${encodeURIComponent(id)}/apply`, { method: 'POST' })
    const text = await res.text()
    setJson(ui, kinds.notice, `${res.ok ? 'ok' : 'err'}:${noticeText(res.ok, text, `updated ${id}`)}`)
    const updates = await getJson('/api/updates')
    setJson(ui, kinds.updates, updates.ok ? updates.text : '{"targets":[],"history":[]}')
    if (res.ok) scheduleNoticeClear(ui)
    return
  }
  if (pending.startsWith('update-toggle:') || pending.startsWith('update-ref:')) {
    const current = await getJson('/api/updates')
    let payload = { targets: [] }
    try { payload = JSON.parse(current.ok ? current.text : '{"targets":[]}') } catch { payload = { targets: [] } }
    let id = ''
    let auto = false
    let imageRef = ''
    if (pending.startsWith('update-toggle:')) {
      id = pending.slice('update-toggle:'.length)
      const row = (payload.targets || []).find(t => t.id === id) || {}
      auto = !row.auto_update
      imageRef = row.image_ref || ''
    } else {
      const rest = pending.slice('update-ref:'.length)
      const cut = rest.indexOf(':')
      id = cut >= 0 ? rest.slice(0, cut) : rest
      imageRef = cut >= 0 ? rest.slice(cut + 1) : ''
      const row = (payload.targets || []).find(t => t.id === id) || {}
      auto = !!row.auto_update
    }
    const res = await fetch(`/api/updates/${encodeURIComponent(id)}`, {
      method: 'PUT',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ auto_update: auto, image_ref: imageRef }),
    })
    const text = await res.text()
    if (res.ok) setJson(ui, kinds.updates, text)
    else setJson(ui, kinds.notice, `err:${noticeText(false, text, 'could not save update settings')}`)
    return
  }
  if (pending.startsWith('action:')) {
    const [, id, action] = pending.split(':')
    try {
      const res = await fetch(`/api/stacks/${encodeURIComponent(id)}/action`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ action }),
      })
      const text = await res.text()
      const body = noticeText(res.ok, text, `${action} ${id}`)
      if (res.ok) {
        lastActionError = ''
        setJson(ui, kinds.actionError, '')
        setJson(ui, kinds.notice, `ok:${body}`)
        scheduleNoticeClear(ui)
      } else {
        lastActionError = body
        setJson(ui, kinds.notice, '')
        setJson(ui, kinds.actionError, JSON.stringify({
          stack: id,
          summary: `${action} ${id} failed`,
          detail: body,
        }))
      }
    } finally {
      setJson(ui, kinds.actionBusy, '')
    }
    return
  }
  if (pending.startsWith('install-batch:')) {
    const ids = pending.slice('install-batch:'.length).split(',').map(id => id.trim()).filter(Boolean)
    if (!ids.length) {
      setJson(ui, kinds.notice, 'err:No catalog modules selected')
      return
    }
    const installed = []
    const failed = []
    for (let i = 0; i < ids.length; i++) {
      const id = ids[i]
      setJson(ui, kinds.notice, `warn:Installing ${i + 1}/${ids.length}: ${id}`)
      const res = await fetch(`/api/catalog/${encodeURIComponent(id)}/install`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ subdomain: id, vpn: false }),
      })
      const text = await res.text()
      if (res.ok) installed.push(id)
      else failed.push(`${id}: ${noticeText(false, text, 'install failed')}`)
    }
    if (failed.length) {
      const summary = installed.length
        ? `Installed ${installed.join(', ')}; failed ${failed.join('; ')}`
        : failed.join('; ')
      setJson(ui, kinds.notice, `err:${summary}`)
    } else {
      setJson(ui, kinds.notice, `ok:installed ${installed.join(', ')}`)
      scheduleNoticeClear(ui)
    }
    return
  }
  if (pending.startsWith('install:')) {
    const parts = pending.split(':')
    const id = parts[1]
    const subdomain = parts[2] || id
    const vpn = parts[3] === 'true'
    const res = await fetch(`/api/catalog/${encodeURIComponent(id)}/install`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ subdomain, vpn }),
    })
    const text = await res.text()
    const body = noticeText(res.ok, text, `installed ${id}`)
    setJson(ui, kinds.notice, `${res.ok ? 'ok' : 'err'}:${body}`)
    if (res.ok) scheduleNoticeClear(ui)
    return
  }
  if (pending.startsWith('open:')) {
    const url = pending.slice(5)
    if (url.startsWith('http://') || url.startsWith('https://')) {
      const opened = window.open(url, '_blank', 'noopener,noreferrer')
      if (opened) opened.opener = null
    }
    else setJson(ui, kinds.notice, `warn:No public URL for ${url || 'this app'}`)
  }
}

let noticeTimer = 0
function scheduleNoticeClear(ui) {
  if (noticeTimer) clearTimeout(noticeTimer)
  noticeTimer = setTimeout(() => {
    setJson(ui, kinds.notice, '')
    noticeTimer = 0
  }, 3600)
}

async function refreshServiceStats(ui, host) {
  try {
    const stats = await getJson('/api/service-stats')
    if (stats.ok) {
      setJson(ui, kinds.serviceStats, stats.text)
      host.redraw()
    }
  } catch {
    /* Launcher stays usable when live stats are unavailable. */
  }
}

async function boot() {
  const host = await start()
  const ui = host.ui
  if (!ui?.wasm?.pulse_set_json) throw Error('Pulse Wasm bridge exports missing')
  setIconRedraw(() => host.redraw())
  window.__pulseLogoState = logoState
  window.__pulseLayout = () => pulseLayout(ui)
  window.__pulseSurfaceText = () => {
    try { return readExport(ui, 'read_surface_text') } catch { return '' }
  }
  window.__pulseVpnUi = () => {
    try { return JSON.parse(readExport(ui, 'pulse_vpn_ui') || '{}') } catch { return {} }
  }
  window.__pulseAppUi = () => {
    try { return JSON.parse(readExport(ui, 'pulse_app_ui') || '{}') } catch { return {} }
  }
  window.__pulseSelectedApp = ''
  bindReaderScrollbarDrag(ui, host)
  bindVpnFlush(ui)
  bindAppFlush(ui)
  clampPageScroll()
  window.addEventListener('scroll', clampPageScroll, true)
  document.getElementById('surface')?.addEventListener('scroll', clampPageScroll)
  document.getElementById('access')?.addEventListener('scroll', clampPageScroll)
  await refresh(ui, host)
  refreshServiceStats(ui, host)
  setInterval(() => { refreshServiceStats(ui, host) }, 20000)
  setInterval(() => {
    try { syncReaderScroll(ui) } catch { /* reader thumb tracks the last known offset */ }
    clampPageScroll()
  }, 50)
  let pendingBusy = false
  setInterval(async () => {
    if (pendingBusy) return
    pendingBusy = true
    try {
      const pending = readExport(ui, 'pulse_take_action')
      if (pending) await runAction(ui, pending)
    } catch (err) {
      setStatus(String(err?.message ?? err))
    } finally {
      pendingBusy = false
    }
  }, 120)
  setInterval(async () => {
    try {
      await refresh(ui, host)
    } catch (err) {
      setStatus(String(err?.message ?? err))
    }
  }, 800)
}

boot().catch(err => {
  const el = document.getElementById('error')
  if (el) {
    el.hidden = false
    el.textContent = err?.message ?? String(err)
  }
  setStatus('Pulse unavailable')
})
