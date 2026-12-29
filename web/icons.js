import { ICON, ICON_OVERLAY, STRIDE } from './abi.js'

const decoder = new TextDecoder('utf-8', { ignoreBOM: true })

const CAT = {
  media: '#7c5cff',
  photos: '#d946ef',
  download: '#f97316',
  downloads: '#f97316',
  privacy: '#22c55e',
  dns: '#22c55e',
  productivity: '#38bdf8',
  documents: '#f59e0b',
  games: '#ef4444',
  tools: '#94a3b8',
  files: '#94a3b8',
  automation: '#14b8a6',
  network: '#60a5fa',
  system: '#a78bfa',
  cloud: '#67e8f9',
  development: '#818cf8',
  communication: '#fb7185',
  custom: '#e879f9',
  discovered: '#fbbf24',
  nav: '#e8eef8',
}

const APPS = {
  jellyfin: { glyph: 'film', cat: 'media' },
  seerr: { glyph: 'search', cat: 'media' },
  immich: { glyph: 'camera', cat: 'photos' },
  filebrowser: { glyph: 'folder', cat: 'files' },
  qbittorrent: { glyph: 'download', cat: 'download' },
  sabnzbd: { glyph: 'download', cat: 'download' },
  sonarr: { glyph: 'tv', cat: 'download' },
  radarr: { glyph: 'film', cat: 'download' },
  prowlarr: { glyph: 'search', cat: 'download' },
  pihole: { glyph: 'shield', cat: 'dns' },
  'shelbys-garden': { glyph: 'home', cat: 'custom' },
  adguard: { glyph: 'shield', cat: 'privacy' },
  antivirus: { glyph: 'shield', cat: 'tools' },
  audiobookshelf: { glyph: 'headphones', cat: 'media' },
  authelia: { glyph: 'lock', cat: 'privacy' },
  backup: { glyph: 'hard-drive', cat: 'system' },
  bedrock: { glyph: 'gamepad-2', cat: 'games' },
  bentopdf: { glyph: 'file-text', cat: 'documents' },
  bookorbit: { glyph: 'book-open', cat: 'media' },
  bookstack: { glyph: 'book-open', cat: 'productivity' },
  budget: { glyph: 'dollar-sign', cat: 'productivity' },
  changedetection: { glyph: 'search', cat: 'automation' },
  cloud: { glyph: 'cloud', cat: 'productivity' },
  cloudflared: { glyph: 'cloud', cat: 'network' },
  coolercontrol: { glyph: 'activity', cat: 'system' },
  drop: { glyph: 'download', cat: 'cloud' },
  ebooks: { glyph: 'book', cat: 'productivity' },
  emby: { glyph: 'play', cat: 'media' },
  ersatztv: { glyph: 'tv', cat: 'media' },
  factorio: { glyph: 'factory', cat: 'games' },
  files: { glyph: 'folder', cat: 'tools' },
  fileshare: { glyph: 'folder', cat: 'tools' },
  freshrss: { glyph: 'rss', cat: 'tools' },
  frigate: { glyph: 'camera', cat: 'automation' },
  games: { glyph: 'gamepad-2', cat: 'games' },
  ghost: { glyph: 'ghost', cat: 'productivity' },
  gitea: { glyph: 'git-branch', cat: 'development' },
  gotify: { glyph: 'bell', cat: 'communication' },
  hearth: { glyph: 'message-circle', cat: 'communication' },
  homarr: { glyph: 'home', cat: 'system' },
  homeassistant: { glyph: 'home', cat: 'automation' },
  homebox: { glyph: 'box', cat: 'productivity' },
  'immich-kiosk': { glyph: 'image', cat: 'media' },
  jellystat: { glyph: 'bar-chart', cat: 'media' },
  kiwix: { glyph: 'book', cat: 'tools' },
  kometa: { glyph: 'film', cat: 'media' },
  librespeed: { glyph: 'zap', cat: 'network' },
  linkding: { glyph: 'bookmark', cat: 'tools' },
  localai: { glyph: 'cpu', cat: 'tools' },
  maintainerr: { glyph: 'film', cat: 'media' },
  matrix: { glyph: 'message-circle', cat: 'communication' },
  mealie: { glyph: 'book-open', cat: 'productivity' },
  media: { glyph: 'film', cat: 'media' },
  metrics: { glyph: 'bar-chart', cat: 'system' },
  monitoring: { glyph: 'activity', cat: 'system' },
  n8n: { glyph: 'git-branch', cat: 'automation' },
  navidrome: { glyph: 'music', cat: 'media' },
  opengym: { glyph: 'activity', cat: 'productivity' },
  paperless: { glyph: 'file-text', cat: 'documents' },
  photoprism: { glyph: 'image', cat: 'cloud' },
  picard: { glyph: 'music', cat: 'media' },
  pinchflat: { glyph: 'youtube', cat: 'media' },
  plex: { glyph: 'play', cat: 'media' },
  searxng: { glyph: 'globe', cat: 'privacy' },
  securo: { glyph: 'dollar-sign', cat: 'productivity' },
  shelfarr: { glyph: 'book', cat: 'media' },
  speedtest: { glyph: 'zap', cat: 'tools' },
  stablediffusion: { glyph: 'image', cat: 'tools' },
  'stirling-pdf': { glyph: 'file', cat: 'documents' },
  syncthing: { glyph: 'refresh-cw', cat: 'tools' },
  tailscale: { glyph: 'link', cat: 'network' },
  tdarr: { glyph: 'film', cat: 'media' },
  terraria: { glyph: 'gamepad-2', cat: 'games' },
  tinymediamanager: { glyph: 'film', cat: 'media' },
  tunarr: { glyph: 'tv', cat: 'media' },
  unmanic: { glyph: 'film', cat: 'media' },
  unpackerr: { glyph: 'box', cat: 'media' },
  valheim: { glyph: 'gamepad-2', cat: 'games' },
  vaultwarden: { glyph: 'key', cat: 'privacy' },
  vpn: { glyph: 'globe', cat: 'network' },
  wallos: { glyph: 'dollar-sign', cat: 'productivity' },
  watchstate: { glyph: 'play', cat: 'media' },
  webapp: { glyph: 'globe', cat: 'development' },
  wishlist: { glyph: 'bookmark', cat: 'productivity' },
  wizarr: { glyph: 'user-plus', cat: 'media' },
  wordpress: { glyph: 'file-text', cat: 'productivity' },
  zomboid: { glyph: 'gamepad-2', cat: 'games' },
  gluetun: { glyph: 'shield', cat: 'network' },
  deunhealth: { glyph: 'activity', cat: 'system' },
  byparr: { glyph: 'shield', cat: 'download' },
  portainer: { glyph: 'box', cat: 'system' },
  homepage: { glyph: 'home', cat: 'system' },
  npm: { glyph: 'globe', cat: 'network' },
  dashboard: { glyph: 'grid', cat: 'system' },
  caddy: { glyph: 'globe', cat: 'network' },
  'nav-launcher': { glyph: 'grid', cat: 'nav' },
  'nav-apps': { glyph: 'globe', cat: 'nav' },
  'nav-stacks': { glyph: 'layers', cat: 'nav' },
  'nav-catalog': { glyph: 'box', cat: 'nav' },
  'nav-vpn': { glyph: 'shield', cat: 'nav' },
  pulse: { glyph: 'activity', cat: 'nav' },
  'pulse-logo': { glyph: 'pulse-logo', cat: 'logo' },
  postgresql: { glyph: 'hard-drive', cat: 'system' },
  redis: { glyph: 'hard-drive', cat: 'system' },
  docker: { glyph: 'box', cat: 'system' },
  flaresolverr: { glyph: 'shield', cat: 'download' },
}

const DISPLAY = {
  'qbit torrent': 'qbittorrent',
  qbittorrent: 'qbittorrent',
  sabnzbd: 'sabnzbd',
  'nginx proxy manager': 'npm',
  'pi-hole': 'pihole',
  'pi hole': 'pihole',
  pihole: 'pihole',
  filebrowser: 'filebrowser',
  'immich postgres': 'postgresql',
  'immich redis': 'redis',
  'immich ml': 'immich',
  "shelby's garden": 'shelbys-garden',
}

const FILE_ALIAS = {
  overseerr: 'seerr',
  jellyseerr: 'seerr',
  'pi-hole': 'pihole',
  'nginx-proxy-manager': 'npm',
  'home-assistant': 'homeassistant',
  'adguard-home': 'adguard',
  postgres: 'postgresql',
}

const logos = new Map()
const available = new Set()
let manifestReady = false
let redrawIcons = () => {}

export function setIconRedraw(fn) {
  redrawIcons = typeof fn === 'function' ? fn : () => {}
}

fetch('/icons.json').then(res => {
  if (!res.ok) throw Error(`icons.json HTTP ${res.status}`)
  return res.json()
}).then(list => {
  for (const name of list || []) available.add(String(name))
  manifestReady = true
  redrawIcons()
}).catch(() => {
  manifestReady = true
  redrawIcons()
})

export function logoState() {
  return [...logos.entries()].map(([id, rec]) => ({ id, state: rec.state }))
}

const GLYPHS = {
  film: { d: 'M4 6h16v12H4z M8 6v12 M16 6v12 M4 10h4 M4 14h4 M16 10h4 M16 14h4' },
  play: { fill: 'M5 3.2v17.6L20.4 12 5 3.2z' },
  square: { fill: 'M3.2 3.2h17.6v17.6H3.2z' },
  camera: { d: 'M4 8h3l1.5-2h7L17 8h3v11H4z M12 16.5a3 3 0 1 0 0-6 3 3 0 0 0 0 6z' },
  folder: { d: 'M3 7h6l2 2h10v10H3z' },
  download: { d: 'M12 2.4v13.2 M6.2 10.4 12 16.2 17.8 10.4 M3.4 20.6h17.2' },
  upload: { d: 'M12 16.8V3.6 M6.2 8.8 12 3 17.8 8.8 M3.4 20.6h17.2' },
  rocket: { d: 'M12 15l-3-3a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.4 22.4 0 0 1-4 2z M9 12H4s.55-3.03 2-4c1.62-1.08 5 0 5 0 M12 15v5s3.03-.55 4-2c1.08-1.62 0-5 0-5 M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09z' },
  'trash-2': { d: 'M5 7h14 M9 7V5h6v2 M8 7v12h8V7 M10.5 10.5v6 M13.5 10.5v6' },
  tv: { d: 'M4 7h16v11H4z M9 21h6 M12 7l-3-3 M12 7l3-3' },
  search: { d: 'M11 18a6 6 0 1 0 0-12 6 6 0 0 0 0 12z M16 16l4 4' },
  shield: { d: 'M12 3l8 3v6c0 5-3.4 8.4-8 9.5C7.4 20.4 4 17 4 12V6z' },
  home: { d: 'M4 11l8-7 8 7v9H4z M10 20v-6h4v6' },
  headphones: { d: 'M5 13a7 7 0 0 1 14 0v5h-3v-5 M5 18h3v-5' },
  lock: { d: 'M7 11h10v9H7z M9 11V8a3 3 0 0 1 6 0v3' },
  'hard-drive': { d: 'M4 8h16v10H4z M4 14h16 M8 17h.01 M12 17h.01' },
  'gamepad-2': { d: 'M7 10h10a4 4 0 0 1 0 8H7a4 4 0 0 1 0-8z M9 14h.01 M15 13v2 M14 14h2' },
  'file-text': { d: 'M7 3h7l5 5v13H7z M14 3v5h5 M9 13h6 M9 17h6' },
  'book-open': { d: 'M4 6c3-1 6-1 8 1 2-2 5-2 8-1v13c-3-1-6-1-8 1-2-2-5-2-8-1z M12 7v13' },
  book: { d: 'M6 4h12v16H6z M6 4c0 2 2 3 4 3h8' },
  'dollar-sign': { d: 'M12 4v16 M16 8c0-1.5-1.8-2.5-4-2.5S8 6.5 8 8s1.8 2.2 4 2.8 4 1.3 4 2.9-1.8 2.8-4 2.8-4-1.2-4-2.8' },
  cloud: { d: 'M7 17h10a4 4 0 0 0 .4-8 5.5 5.5 0 0 0-10.6 1.6A3.5 3.5 0 0 0 7 17z' },
  activity: { d: 'M3 12h4l2.5-6 4 12 2.5-6H21' },
  factory: { d: 'M3 20V10l6 4V10l6 4V8h6v12z' },
  rss: { d: 'M5 19h.01 M5 13a6 6 0 0 1 6 6 M5 7a12 12 0 0 1 12 12' },
  ghost: { d: 'M12 4a6 6 0 0 1 6 6v9l-2-1.5L14 19l-2-1.5L10 19l-2-1.5L6 19v-9a6 6 0 0 1 6-6z M10 11h.01 M14 11h.01' },
  'git-branch': { d: 'M7 6v12 M7 10h6a4 4 0 0 0 4-4 M17 6a2 2 0 1 0 0-4 2 2 0 0 0 0 4z M7 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4z M7 8a2 2 0 1 0 0-4 2 2 0 0 0 0 4z' },
  bell: { d: 'M6 16h12l-1.2-2.2V10a4.8 4.8 0 0 0-9.6 0v3.8z M10 18a2 2 0 0 0 4 0' },
  'message-circle': { d: 'M5 18l1.2-3.2A7.5 7.5 0 1 1 12 19.5 8 8 0 0 1 8 18.4z' },
  box: { d: 'M4 8l8-4 8 4-8 4z M4 8v8l8 4 8-4V8' },
  image: { d: 'M4 6h16v12H4z M8 14l2.5-3 2 2.2L16 10l4 4' },
  'bar-chart': { d: 'M5 19V10 M12 19V5 M19 19v-7' },
  zap: { d: 'M13 3L5 13h6l-1 8 9-12h-6z' },
  bookmark: { d: 'M7 4h10v16l-5-3-5 3z' },
  cpu: { d: 'M8 8h8v8H8z M12 4v4 M12 16v4 M4 12h4 M16 12h4' },
  music: { d: 'M9 18a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z M11.5 15.5V6l8-2v9.5 M19.5 15.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z' },
  youtube: { d: 'M4 8h16v8H4z M10 10.5v3l4-1.5z' },
  globe: { d: 'M12 20a8 8 0 1 0 0-16 8 8 0 0 0 0 16z M4 12h16 M12 4c2.5 2.4 2.5 13.6 0 16 M12 4c-2.5 2.4-2.5 13.6 0 16' },
  'chevron-up': { d: 'M6 14.5l6-6 6 6' },
  file: { d: 'M7 3h7l5 5v13H7z M14 3v5h5' },
  'refresh-cw': { d: 'M20.6 12a8.6 8.6 0 1 1-2.4-6 M20.6 3.6v5.2h-5.2' },
  'external-link': { d: 'M14 5h5v5 M19 5l-9 9 M10 6H6v12h12v-4' },
  github: { d: 'M9 19c-4 1.2-4-2-5.5-2.5 M15 21v-3.2c0-1 .1-1.4-.5-2 2.8-.3 5.5-1.4 5.5-6A4.6 4.6 0 0 0 18.7 6 4.3 4.3 0 0 0 18.6 3S17.7 2.7 15 4.5a13.4 13.4 0 0 0-6 0C6.3 2.7 5.4 3 5.4 3A4.3 4.3 0 0 0 5.3 6 4.6 4.6 0 0 0 4 9.8c0 4.6 2.7 5.7 5.5 6-.6.6-.6 1.2-.5 2V21' },
  xmark: { d: 'M6 6l12 12 M18 6L6 18' },
  checkmark: { d: 'M5 12l5 5 9-10' },
  plus: { d: 'M12 5v14 M5 12h14' },
  eye: { d: 'M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12z M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z' },
  'eye-off': { d: 'M3 3l18 18 M10.5 10.7A3 3 0 0 0 13.3 13.5 M7.2 7.5C4.7 9 3 12 3 12s3.5 6 9 6c1.5 0 2.8-.4 4-.9 M9.9 6.2C10.6 6.1 11.3 6 12 6c5.5 0 9 6 9 6a16 16 0 0 1-2.2 2.8' },
  copy: { d: 'M8 8h11v13H8z M5 16H4V3h11v1' },
  link: { d: 'M9 12a4 4 0 0 1 0-5.5l2-2a4 4 0 0 1 5.5 5.5l-1 1 M15 12a4 4 0 0 1 0 5.5l-2 2A4 4 0 0 1 7.5 14l1-1' },
  key: { d: 'M8 14a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M11.5 12.5L20 21 M16 17l2 2' },
  'user-plus': { d: 'M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z M3.5 19a5.5 5.5 0 0 1 11 0 M17 8v6 M14 11h6' },
  grid: { d: 'M4 4h6v6H4z M14 4h6v6h-6z M4 14h6v6H4z M14 14h6v6h-6z' },
  layers: { d: 'M12 4l8 4-8 4-8-4z M4 12l8 4 8-4 M4 16l8 4 8-4' },
}

function canonToken(raw) {
  return String(raw || '').trim().replace(/^\//, '').toLowerCase().replace(/_/g, '-')
}

function stripAffixes(raw) {
  let s = canonToken(raw)
  if (s === 'pulse' || s === 'pulse-test' || s === 'pulse-ui') return 'pulse'
  if (s.startsWith('sb-')) s = s.slice(3)
  if (s.startsWith('sparkbox-')) s = s.slice(9)
  if (s !== 'pulse' && s !== 'pulse-test' && s.startsWith('pulse-')) s = s.slice(6)
  for (const suffix of ['-1', '-server', '-app', '-web', '-machine-learning', '-ml']) {
    if (s.endsWith(suffix) && s.length > suffix.length) s = s.slice(0, -suffix.length)
  }
  if (s === 'jellyseerr' || s === 'overseerr') return 'seerr'
  if (s === 'nginx-proxy-manager' || s === 'nginxproxymanager') return 'npm'
  if (s === 'file-browser' || s === 'files') return 'filebrowser'
  if (s === 'portainer-ce') return 'portainer'
  if (s === 'sparkbox') return 'dashboard'
  if (s === 'pi-hole') return 'pihole'
  if (s.includes('postgres')) return 'postgresql'
  if (s.includes('redis')) return 'redis'
  if (s.startsWith('immich')) return 'immich'
  return s
}

function imageRepo(image) {
  let s = String(image || '').trim()
  if (!s || s.startsWith('sha256:')) return ''
  const digest = s.indexOf('@')
  if (digest >= 0) s = s.slice(0, digest)
  const slash = s.lastIndexOf('/')
  const colon = s.lastIndexOf(':')
  if (colon > slash) s = s.slice(0, colon)
  const last = s.lastIndexOf('/')
  return canonToken(last >= 0 ? s.slice(last + 1) : s)
}

function prettyKey(raw) {
  const spaced = canonToken(raw).replace(/[_-]+/g, ' ').replace(/\s+/g, ' ').trim()
  if (DISPLAY[spaced]) return DISPLAY[spaced]
  return ''
}

const ACTION_GLYPHS = {
  play: 'play',
  square: 'square',
  stop: 'square',
  'refresh-cw': 'refresh-cw',
  download: 'download',
  upload: 'upload',
  rocket: 'rocket',
  'trash-2': 'trash-2',
  trash: 'trash-2',
  lock: 'lock',
  'external-link': 'external-link',
  'square.and.arrow.up': 'external-link',
  globe: 'globe',
  github: 'github',
  'chevron-up': 'chevron-up',
  'chevron.up': 'chevron-up',
  xmark: 'xmark',
  close: 'xmark',
  checkmark: 'checkmark',
  check: 'checkmark',
  plus: 'plus',
  eye: 'eye',
  'eye-off': 'eye-off',
  copy: 'copy',
}

function resolve(id) {
  const raw = String(id || '')
  const pretty = prettyKey(raw)
  const key = pretty || canonToken(raw)
  if (ACTION_GLYPHS[key]) return { id: key, glyph: ACTION_GLYPHS[key], cat: 'action' }
  if (key === 'pulse' || key === 'pulse-test' || key === 'pulse-logo') {
    return { id: 'pulse-logo', glyph: 'pulse-logo', cat: 'logo' }
  }
  if (APPS[key]) return { id: key, ...APPS[key] }
  const stripped = pretty || stripAffixes(raw)
  if (stripped === 'pulse') return { id: 'pulse-logo', glyph: 'pulse-logo', cat: 'logo' }
  if (APPS[stripped]) return { id: stripped, ...APPS[stripped] }
  const repo = stripAffixes(imageRepo(raw))
  if (repo === 'pulse') return { id: 'pulse-logo', glyph: 'pulse-logo', cat: 'logo' }
  if (APPS[repo]) return { id: repo, ...APPS[repo] }
  for (const name of Object.keys(APPS)) {
    if (name.length >= 4 && (key.includes(name) || stripped.includes(name))) return { id: name, ...APPS[name] }
  }
  return { id: stripped || key, glyph: '', cat: 'tools' }
}

function logoFile(id) {
  return FILE_ALIAS[id] || id
}

function logoFor(id) {
  const slug = logoFile(id)
  if (!slug || slug === 'pulse' || slug === 'pulse-logo' || slug.startsWith('nav-')) return { state: 'skip' }
  if (!manifestReady) return { state: 'loading' }
  if (!available.has(slug) && !available.has(id)) {
    logos.set(slug || id, { state: 'missing' })
    return { state: 'missing' }
  }
  let rec = logos.get(slug)
  if (rec) return rec
  rec = { state: 'loading', img: new Image() }
  rec.img.decoding = 'async'
  rec.img.onload = () => {
    rec.state = rec.img.naturalWidth > 0 ? 'ready' : 'missing'
    redrawIcons()
  }
  rec.img.onerror = () => {
    rec.state = 'missing'
    redrawIcons()
  }
  rec.img.src = `/icons/${slug}.png`
  logos.set(slug, rec)
  return rec
}

function paintGlassTile(ink, ic) {
  roundRect(ink, ic.x, ic.y, ic.w, ic.h, Math.min(10, ic.w * 0.28))
  ink.fillStyle = 'rgba(12, 16, 24, 0.92)'
  ink.fill()
  ink.strokeStyle = 'rgba(255, 255, 255, 0.10)'
  ink.lineWidth = 1
  ink.stroke()
}

function paintLogo(ink, ic, img) {
  const pad = Math.max(2, Math.min(ic.w, ic.h) * 0.16)
  const boxW = Math.max(1, ic.w - pad * 2)
  const boxH = Math.max(1, ic.h - pad * 2)
  const scale = Math.min(boxW / img.naturalWidth, boxH / img.naturalHeight)
  const dw = img.naturalWidth * scale
  const dh = img.naturalHeight * scale
  const dx = ic.x + (ic.w - dw) / 2
  const dy = ic.y + (ic.h - dh) / 2
  ink.save()
  roundRect(ink, ic.x, ic.y, ic.w, ic.h, Math.min(10, ic.w * 0.28))
  ink.clip()
  ink.imageSmoothingEnabled = true
  ink.imageSmoothingQuality = 'high'
  ink.drawImage(img, dx, dy, dw, dh)
  ink.restore()
}

function roundRect(ctx, x, y, w, h, r) {
  const rr = Math.min(r, w / 2, h / 2)
  ctx.beginPath()
  ctx.moveTo(x + rr, y)
  ctx.arcTo(x + w, y, x + w, y + h, rr)
  ctx.arcTo(x + w, y + h, x, y + h, rr)
  ctx.arcTo(x, y + h, x, y, rr)
  ctx.arcTo(x, y, x + w, y, rr)
  ctx.closePath()
}

function paintGlyph(ctx, glyph, x, y, size, color) {
  const spec = GLYPHS[glyph]
  ctx.save()
  ctx.translate(x, y)
  ctx.scale(size / 24, size / 24)
  ctx.lineWidth = 1.85
  ctx.lineCap = 'round'
  ctx.lineJoin = 'round'
  ctx.strokeStyle = color
  ctx.fillStyle = color
  if (spec?.fill) ctx.fill(new Path2D(spec.fill))
  if (spec?.d) ctx.stroke(new Path2D(spec.d))
  ctx.restore()
}

function paintMonogram(ctx, id, x, y, size, color) {
  const letter = (id.replace(/[^a-z0-9]/gi, '').charAt(0) || '?').toUpperCase()
  ctx.save()
  ctx.fillStyle = color
  ctx.font = `700 ${Math.max(10, size * 0.52)}px system-ui,sans-serif`
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  ctx.fillText(letter, x + size / 2, y + size / 2 + 0.5)
  ctx.restore()
}

function paintPulseLogo(ink, ic) {
  const x = ic.x
  const y = ic.y
  const s = Math.min(ic.w, ic.h)
  ink.save()
  ink.translate(x, y)
  ink.scale(s / 64, s / 64)
  roundRect(ink, 0, 0, 64, 64, 12)
  ink.fillStyle = '#1a0508'
  ink.fill()
  ink.strokeStyle = '#5c111b'
  ink.lineWidth = 1.5
  ink.stroke()
  const heart = new Path2D('M32 54 L10 33.5 L10 20.5 L20 12 L32 21.5 L44 12 L54 20.5 L54 33.5 Z')
  ink.fillStyle = '#3a0a12'
  ink.fill(heart)
  ink.strokeStyle = '#ff2a3d'
  ink.lineWidth = 2.4
  ink.lineJoin = 'miter'
  ink.stroke(heart)
  const ekg = new Path2D('M8 33 H20 L24 33 L28 16 L33 50 L38 26 L42 33 H56')
  ink.shadowColor = '#ff2a3d'
  ink.shadowBlur = 8
  ink.strokeStyle = '#ff4d5e'
  ink.lineWidth = 3.2
  ink.lineCap = 'square'
  ink.stroke(ekg)
  ink.shadowBlur = 0
  ink.strokeStyle = '#ffe8ea'
  ink.lineWidth = 1.2
  ink.stroke(ekg)
  ink.restore()
}

function paintOne(ink, ic) {
  const resolved = resolve(ic.name)
  if (String(ic.name || '').toLowerCase() === 'pulse-logo' || resolved.id === 'pulse-logo') {
    ink.save()
    try {
      const unbounded = ic.clip[0] === 0 && ic.clip[1] === 0 && ic.clip[2] === 0 && ic.clip[3] === 0
      if (!unbounded && ic.clip[2] > 0 && ic.clip[3] > 0) {
        ink.beginPath()
        ink.rect(ic.clip[0], ic.clip[1], ic.clip[2], ic.clip[3])
        ink.clip()
      }
      paintPulseLogo(ink, ic)
    } finally {
      ink.restore()
    }
    return
  }
  const meta = resolve(ic.name)
  const color = CAT[meta.cat] || CAT.tools
  const pad = Math.max(1, ic.w * 0.08)
  ink.save()
  try {
    const unbounded = ic.clip[0] === 0 && ic.clip[1] === 0 && ic.clip[2] === 0 && ic.clip[3] === 0
    if (!unbounded && ic.clip[2] > 0 && ic.clip[3] > 0) {
      ink.beginPath()
      ink.rect(ic.clip[0], ic.clip[1], ic.clip[2], ic.clip[3])
      ink.clip()
    }
    if (meta.cat === 'action') {
      const gs = Math.max(12, Math.min(ic.w, ic.h))
      const gx = ic.x + (ic.w - gs) / 2
      const gy = ic.y + (ic.h - gs) / 2
      const tint = ic.rgba && ic.rgba[3] > 0
        ? `rgba(${ic.rgba[0]},${ic.rgba[1]},${ic.rgba[2]},${ic.rgba[3] / 255})`
        : '#f4f6fa'
      paintGlyph(ink, meta.glyph, gx, gy, gs, tint)
      return
    }
    if (meta.cat !== 'nav') {
      const logo = logoFor(meta.id)
      if (logo.state === 'ready') {
        paintGlassTile(ink, ic)
        paintLogo(ink, ic, logo.img)
        return
      }
      if (logo.state === 'loading') {
        paintGlassTile(ink, ic)
        return
      }
    }
    roundRect(ink, ic.x, ic.y, ic.w, ic.h, Math.min(10, ic.w * 0.28))
    ink.fillStyle = color
    ink.globalAlpha = meta.cat === 'nav' ? 0.16 : 0.92
    ink.fill()
    ink.globalAlpha = 1
    const gx = ic.x + pad
    const gy = ic.y + pad
    const gs = Math.max(8, ic.w - pad * 2)
    const inkColor = meta.cat === 'nav' ? '#e8eef8' : '#0b0e13'
    if (meta.glyph) paintGlyph(ink, meta.glyph, gx, gy, gs, inkColor)
    else paintMonogram(ink, meta.id || ic.name, ic.x, ic.y, ic.w, inkColor)
  } finally {
    ink.restore()
  }
}

export function readIcons(frame) {
  const count = Number(frame?.iconCount) || 0
  if (!count || !frame.icons || !frame.text) return []
  const data = new DataView(frame.icons.buffer, frame.icons.byteOffset, count * STRIDE.icon)
  const text = frame.text
  const out = []
  for (let i = 0; i < count; i++) {
    const p = i * STRIDE.icon
    const byteOff = data.getUint32(p + ICON.byteOff, true)
    const byteLen = data.getUint32(p + ICON.byteLen, true)
    if (byteOff + byteLen > text.byteLength) continue
    const kind = data.getUint8(p + ICON.kind)
    if ((kind & 3) === 3) continue
    const [x, y, w, h] = new Float32Array(frame.icons.buffer, frame.icons.byteOffset + p + ICON.rect, 4)
    const clip = new Float32Array(frame.icons.buffer, frame.icons.byteOffset + p + ICON.clip, 4)
    if (!(w > 0 && h > 0)) continue
    out.push({
      name: decoder.decode(new Uint8Array(text.buffer, text.byteOffset + byteOff, byteLen)),
      x, y, w, h,
      clip: [clip[0], clip[1], clip[2], clip[3]],
      overlay: (kind & ICON_OVERLAY) !== 0,
      rgba: [
        data.getUint8(p + ICON.rgba),
        data.getUint8(p + ICON.rgba + 1),
        data.getUint8(p + ICON.rgba + 2),
        data.getUint8(p + ICON.rgba + 3),
      ],
    })
  }
  return out
}

export function paintIcons(ink, frame, scale, layer = 'all') {
  if (!ink) return
  const icons = readIcons(frame)
  if (!icons.length) return
  ink.save()
  try {
    ink.setTransform(scale, 0, 0, scale, 0, 0)
    for (const ic of icons) {
      if (layer === 'base' && ic.overlay) continue
      if (layer === 'overlay' && !ic.overlay) continue
      paintOne(ink, ic)
    }
  } finally {
    ink.restore()
  }
}
