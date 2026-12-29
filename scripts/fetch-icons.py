#!/usr/bin/env python3
"""Download official dashboard-icons PNGs into web/icons for offline Pulse rendering."""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from io import BytesIO
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "web" / "icons"
CDN = "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/{slug}.png"
MAX_EDGE = 128

# Pulse lookup id -> dashboard-icons slug. Missing slugs keep the geometric fallback.
SLUGS = {
    "adguard": "adguard-home",
    "antivirus": "clam-av",
    "audiobookshelf": "audiobookshelf",
    "authelia": "authelia",
    "backup": "duplicati",
    "bedrock": "minecraft",
    "bentopdf": "bentopdf",
    "bookorbit": "bookorbit",
    "bookstack": "bookstack",
    "budget": "actual-budget",
    "byparr": "byparr",
    "caddy": "caddy",
    "changedetection": "changedetection",
    "cloud": "nextcloud",
    "cloudflared": "cloudflared",
    "coolercontrol": "cooler-control",
    "docker": "docker",
    "drop": "drop",
    "ebooks": "calibre-web",
    "emby": "emby",
    "ersatztv": "ersatztv",
    "factorio": "factorio",
    "filebrowser": "filebrowser",
    "files": "filebrowser",
    "fileshare": "pingvin-share",
    "flaresolverr": "flaresolverr",
    "freshrss": "freshrss",
    "frigate": "frigate",
    "games": "crafty-controller",
    "ghost": "ghost",
    "gitea": "gitea",
    "gluetun": "gluetun",
    "gotify": "gotify",
    "homarr": "homarr",
    "homeassistant": "home-assistant",
    "homebox": "homebox",
    "homepage": "homepage",
    "immich": "immich",
    "immich-kiosk": "immich-kiosk",
    "jellyfin": "jellyfin",
    "jellyseerr": "jellyseerr",
    "jellystat": "jellystat",
    "kiwix": "kiwix",
    "kometa": "kometa",
    "librespeed": "librespeed",
    "linkding": "linkding",
    "localai": "localai",
    "maintainerr": "maintainerr",
    "matrix": "matrix",
    "mealie": "mealie",
    "media": "jellyfin",
    "monitoring": "uptime-kuma",
    "n8n": "n8n",
    "navidrome": "navidrome",
    "npm": "nginx-proxy-manager",
    "opengym": "opengym",
    "overseerr": "overseerr",
    "paperless": "paperless-ngx",
    "photoprism": "photoprism",
    "picard": "musicbrainz-picard",
    "pihole": "pi-hole",
    "pinchflat": "pinchflat",
    "plex": "plex",
    "portainer": "portainer",
    "postgresql": "postgresql",
    "prowlarr": "prowlarr",
    "qbittorrent": "qbittorrent",
    "radarr": "radarr",
    "redis": "redis",
    "sabnzbd": "sabnzbd",
    "searxng": "searxng",
    "seerr": "seerr",
    "sonarr": "sonarr",
    "speedtest": "speedtest-tracker",
    "stirling-pdf": "stirling-pdf",
    "syncthing": "syncthing",
    "tailscale": "tailscale",
    "tdarr": "tdarr",
    "terraria": "terraria",
    "tinymediamanager": "tiny-media-manager",
    "tunarr": "tunarr",
    "unmanic": "unmanic",
    "unpackerr": "unpackerr",
    "valheim": "valheim",
    "vaultwarden": "vaultwarden",
    "vpn": "wireguard",
    "wallos": "wallos",
    "webapp": "nginx",
    "wishlist": "wishlist",
    "wizarr": "wizarr",
    "wordpress": "wordpress",
    "zomboid": "project-zomboid",
}

# Extra official slug filenames so /icons/<dashboard-slug>.png also resolves.
ALIASES = {
    "adguard-home": "adguard",
    "home-assistant": "homeassistant",
    "nginx-proxy-manager": "npm",
    "pi-hole": "pihole",
}


def catalog_ids() -> list[str]:
    ids: list[str] = []
    spark = json.loads((ROOT / "catalog" / "modules.json").read_text())
    ids.extend(app["id"] for app in spark)
    for manifest in sorted((ROOT / "catalog").glob("*/manifest.yml")):
        ids.append(manifest.parent.name)
    return ids


def fetch(slug: str) -> bytes:
    req = urllib.request.Request(CDN.format(slug=slug), headers={"User-Agent": "pulse-icon-fetch"})
    with urllib.request.urlopen(req, timeout=30) as res:
        if res.status != 200:
            raise RuntimeError(f"{slug}: HTTP {res.status}")
        return res.read()


def optimize(raw: bytes) -> bytes:
    image = Image.open(BytesIO(raw)).convert("RGBA")
    if max(image.size) > MAX_EDGE:
        image.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
    out = BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    wanted = dict(SLUGS)
    for app_id in catalog_ids():
        wanted.setdefault(app_id, app_id)
    saved: dict[str, str] = {}
    missing: list[str] = []
    for app_id, slug in sorted(wanted.items()):
        try:
            raw = fetch(slug)
        except (urllib.error.URLError, urllib.error.HTTPError, RuntimeError, TimeoutError):
            if slug != app_id:
                try:
                    raw = fetch(app_id)
                    slug = app_id
                except (urllib.error.URLError, urllib.error.HTTPError, RuntimeError, TimeoutError):
                    missing.append(app_id)
                    continue
            else:
                missing.append(app_id)
                continue
        data = optimize(raw)
        (OUT / f"{app_id}.png").write_bytes(data)
        saved[app_id] = slug
        if slug != app_id:
            (OUT / f"{slug}.png").write_bytes(data)
    for alias, app_id in ALIASES.items():
        src = OUT / f"{app_id}.png"
        if src.exists():
            (OUT / f"{alias}.png").write_bytes(src.read_bytes())
    names = sorted(p.stem for p in OUT.glob("*.png"))
    (ROOT / "web" / "icons.json").write_text(json.dumps(names, indent=2) + "\n")
    print(f"saved {len(saved)} logos into {OUT}")
    if missing:
        print("no official logo:", ", ".join(missing))
    must = [
        "jellyfin", "seerr", "overseerr", "gluetun", "qbittorrent", "sabnzbd", "sonarr",
        "radarr", "prowlarr", "immich", "postgresql", "redis", "portainer", "homepage",
        "npm", "filebrowser", "tailscale", "caddy", "pihole", "docker", "byparr", "flaresolverr",
    ]
    absent = [name for name in must if not (OUT / f"{name}.png").exists()]
    if absent:
        print("missing must-have logos:", ", ".join(absent), file=sys.stderr)
        return 1
    total = sum(p.stat().st_size for p in OUT.glob("*.png"))
    print(f"web/icons size {total / 1024:.1f} KiB across {len(list(OUT.glob('*.png')))} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
