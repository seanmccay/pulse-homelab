#!/usr/bin/env python3
"""Repeatable Pulse browser QA: mock + fixture click-through."""
from __future__ import annotations

import base64
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parents[2]
CHROME = os.environ.get("PULSE_QA_CHROME", "")
QA_TIMEOUT = int(os.environ.get("PULSE_QA_TIMEOUT", "1500"))
CDP_PORT = int(os.environ.get("PULSE_QA_CDP", "9224"))
MOCK_PORT = int(os.environ.get("PULSE_QA_MOCK_PORT", "18090"))
FIXTURE_PORT = int(os.environ.get("PULSE_QA_FIXTURE_PORT", "18091"))
FIXTURE_HOST_NAME = os.environ.get("PULSE_QA_HOST_NAME", "pulse-lab")
STATS_PORTS = {
    "jellyfin": int(os.environ.get("PULSE_QA_JELLYFIN_PORT", "18101")),
    "sonarr": int(os.environ.get("PULSE_QA_SONARR_PORT", "18102")),
    "radarr": int(os.environ.get("PULSE_QA_RADARR_PORT", "18103")),
    "prowlarr": int(os.environ.get("PULSE_QA_PROWLARR_PORT", "18104")),
    "qbittorrent": int(os.environ.get("PULSE_QA_QBIT_PORT", "18105")),
}
STATS_SUMMARIES = {
    "jellyfin": "1 playing · 42 movies · 12 series",
    "sonarr": "12 series · 2 queued · 4 missing",
    "radarr": "42 movies · 1 queued · 3 missing",
    "prowlarr": "2 indexers · 10 grabs",
    "qbittorrent": "2 active · ↓ 2.0 KB/s · ↑ 512 B/s",
}


def _writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".pulse-qa-write"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def resolve_qa_out() -> Path:
    env = os.environ.get("PULSE_QA_OUT")
    if env:
        path = Path(env)
        if not _writable_dir(path):
            raise SystemExit(f"PULSE_QA_OUT is not writable: {path}")
        return path
    for candidate in (Path("/opt/cursor/artifacts"), ROOT / "qa-out", Path("/tmp/pulse-qa-out")):
        if _writable_dir(candidate):
            return candidate
    raise SystemExit("no writable QA output directory")


OUT = resolve_qa_out()


def log(message: str) -> None:
    print(message, flush=True)


def resolve_chrome() -> str:
    candidates = [CHROME] if CHROME else []
    candidates.extend(["google-chrome", "google-chrome-stable", "chromium-browser", "chromium"])
    for name in candidates:
        if not name:
            continue
        path = shutil.which(name)
        if path:
            return path
    raise SystemExit("no Chrome/Chromium binary found for headless QA")


def wait_port(port: int, timeout: float = 20.0, proc: subprocess.Popen | None = None) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc is not None and proc.poll() is not None:
            raise SystemExit(f"process exited with {proc.returncode} before port {port} opened")
        with socket.socket() as sock:
            sock.settimeout(0.3)
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.15)
    raise SystemExit(f"port {port} did not open within {timeout:.0f}s")


def http_json(url: str):
    with urllib.request.urlopen(url, timeout=8) as res:
        return json.loads(res.read().decode())


MUST_ICONS = [
    "jellyfin", "seerr", "overseerr", "gluetun", "qbittorrent", "sabnzbd", "sonarr",
    "radarr", "prowlarr", "immich", "postgresql", "redis", "portainer", "homepage",
    "npm", "filebrowser", "tailscale", "caddy", "pihole", "docker", "byparr", "flaresolverr",
]


def assert_bundled_icons(port: int) -> None:
    icon_dir = ROOT / "web" / "icons"
    files = sorted(icon_dir.glob("*.png"))
    if len(files) < 80:
        raise AssertionError(f"web/icons is too small: {len(files)} pngs")
    missing = [name for name in MUST_ICONS if not (icon_dir / f"{name}.png").exists()]
    if missing:
        raise AssertionError(f"missing bundled logos: {missing}")
    for path in files:
        url = f"http://127.0.0.1:{port}/icons/{path.name}"
        with urllib.request.urlopen(url, timeout=8) as res:
            status = res.status
            ctype = res.headers.get("Content-Type", "")
            cache = res.headers.get("Cache-Control", "")
            data = res.read()
        if status != 200:
            raise AssertionError(f"{url} returned HTTP {status}")
        if "image/png" not in ctype:
            raise AssertionError(f"{url} Content-Type {ctype!r}")
        if "max-age" not in cache:
            raise AssertionError(f"{url} missing cache headers: {cache!r}")
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            raise AssertionError(f"{url} is not a PNG")


def wait_logos(browser: "Browser", slugs: list[str]) -> None:
    deadline = time.time() + 8
    last = []
    while time.time() < deadline:
        last = browser.eval("window.__pulseLogoState ? window.__pulseLogoState() : []") or []
        ready = {row.get("id") for row in last if row.get("state") == "ready"}
        failed = sorted(slug for slug in slugs if any(row.get("id") == slug and row.get("state") == "missing" for row in last))
        if failed:
            raise AssertionError(f"logo images failed to load: {failed}")
        if all(slug in ready for slug in slugs):
            return
        time.sleep(0.2)
    raise AssertionError(f"logos did not become ready: want {slugs}; have {last}")


def assert_error_panel_wrap(path: Path) -> None:
    image = Image.open(path).convert("RGB")
    width, height = image.size
    # Inspector sits right of the stacks list; a wrapped error panel occupies a wide band.
    band = image.crop((360, 140, width - 24, min(height - 24, 520)))
    pixels = list(band.get_flattened_data() if hasattr(band, "get_flattened_data") else band.getdata())
    crimson = 0
    ink = 0
    for r, g, b in pixels:
        if r >= 150 and g <= 50 and b <= 70:
            crimson += 1
        if r >= 180 and g >= 180 and b >= 180:
            ink += 1
    if crimson < 40:
        raise AssertionError(f"stacks error panel missing crimson chrome: {crimson}")
    if ink < 80:
        raise AssertionError(f"stacks error panel missing wrapped detail text: {ink}")


def assert_logo_colors(path: Path, label: str) -> None:
    image = Image.open(path).convert("RGB")
    pixels = list(image.get_flattened_data() if hasattr(image, "get_flattened_data") else image.getdata())
    colorful = 0
    purple_tile = 0
    for r, g, b in pixels:
        if max(r, g, b) - min(r, g, b) >= 40 and max(r, g, b) >= 70:
            colorful += 1
        if abs(r - 124) <= 12 and abs(g - 92) <= 12 and abs(b - 255) <= 18:
            purple_tile += 1
    if colorful < 800:
        raise AssertionError(f"{label} screenshot lacks brand logo color: {colorful} chromatic pixels")
    if purple_tile > 1800:
        raise AssertionError(f"{label} still looks like flat geometric tiles: {purple_tile} purple pixels")


class WS:
    def __init__(self, url: str):
        hostport, path = url[5:].split("/", 1)
        host, port = hostport.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("websocket handshake failed")
            buf += chunk
        self.buf = buf.split(b"\r\n\r\n", 1)[1]
        self.next_id = 0
        self.events: list[dict] = []

    def _recv_frame(self):
        def recvn(n: int) -> bytes:
            while len(self.buf) < n:
                chunk = self.sock.recv(max(4096, n - len(self.buf)))
                if not chunk:
                    raise RuntimeError("websocket closed")
                self.buf += chunk
            out, self.buf = self.buf[:n], self.buf[n:]
            return out

        hdr = recvn(2)
        opcode = hdr[0] & 0x0F
        ln = hdr[1] & 0x7F
        if ln == 126:
            ln = struct.unpack("!H", recvn(2))[0]
        elif ln == 127:
            ln = struct.unpack("!Q", recvn(8))[0]
        payload = recvn(ln)
        if opcode == 0x8:
            raise RuntimeError("websocket close")
        if opcode == 0x9:
            self._send_frame(0xA, payload)
            return self._recv_frame()
        return payload

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        header = bytes([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack("!H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack("!Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(header + mask + masked)

    def call(self, method: str, params=None, timeout: float = 15.0):
        self.next_id += 1
        mid = self.next_id
        self._send_frame(0x1, json.dumps({"id": mid, "method": method, "params": params or {}}).encode())
        deadline = time.time() + timeout
        self.sock.settimeout(timeout)
        while time.time() < deadline:
            msg = json.loads(self._recv_frame().decode())
            if "method" in msg:
                self.events.append(msg)
                continue
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})
        raise TimeoutError(method)

    def drain(self, seconds: float = 0.2) -> None:
        deadline = time.time() + seconds
        self.sock.settimeout(0.05)
        while time.time() < deadline:
            try:
                msg = json.loads(self._recv_frame().decode())
            except Exception:
                continue
            if "method" in msg:
                self.events.append(msg)


def page_ws() -> str:
    pages = [p for p in http_json(f"http://127.0.0.1:{CDP_PORT}/json/list") if p.get("type") == "page"]
    if not pages:
        raise SystemExit("no CDP page")
    return pages[0]["webSocketDebuggerUrl"]


class Browser:
    def __init__(self):
        self.ws = WS(page_ws())
        self.ws.call("Page.enable")
        self.ws.call("Runtime.enable")
        self.ws.call("Console.enable")
        self.ws.call("Network.enable")
        self.set_viewport(1440, 900, False)
        self.focus_page()

    def set_viewport(self, width: int, height: int, mobile: bool = False) -> None:
        self.ws.call("Emulation.setDeviceMetricsOverride", {
            "width": width, "height": height, "deviceScaleFactor": 1, "mobile": mobile
        })
        time.sleep(0.7)

    def eval(self, expr: str):
        res = self.ws.call("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
        if res.get("exceptionDetails"):
            raise RuntimeError(res["exceptionDetails"])
        return res.get("result", {}).get("value")

    def goto(self, url: str) -> None:
        self.ws.call("Page.navigate", {"url": url})
        time.sleep(2.8)
        self.wait_ready()

    def wait_ready(self) -> None:
        deadline = time.time() + 12
        while time.time() < deadline:
            names = self.controls()
            if any(c["name"] == "Launcher" for c in names):
                return
            time.sleep(0.25)
        raise AssertionError("Pulse UI did not expose Launcher control")

    def controls(self) -> list[dict]:
        return self.eval(
            """(() => [...document.querySelectorAll('#access button, #access-overlay button, #access input, #access-overlay input')].map(el => {
              const r = el.getBoundingClientRect();
              return {name: (el.getAttribute('aria-label') || el.textContent || el.placeholder || '').trim(),
                      x: r.x, y: r.y, w: r.width, h: r.height, tag: el.tagName};
            }))()"""
        ) or []

    def click_name(self, name: str, nth: int = 0) -> None:
        clicked = self.eval(
            f"""(() => {{
              const nodes = [...document.querySelectorAll('#access button, #access-overlay button, #access input, #access-overlay input')];
              const hits = nodes.filter(el => ((el.getAttribute('aria-label') || el.textContent || el.placeholder || '').trim() === {json.dumps(name)}));
              const el = hits[{nth}];
              if (!el) return false;
              el.click();
              window.scrollTo(0, 0);
              const surface = document.getElementById('surface');
              const access = document.getElementById('access');
              if (surface) {{ surface.scrollTop = 0; surface.scrollLeft = 0; }}
              if (access) {{ access.scrollTop = 0; access.scrollLeft = 0; }}
              return true;
            }})()"""
        )
        if not clicked:
            available = sorted({c["name"] for c in self.controls() if c["name"]})
            raise AssertionError(f"missing control {name!r}; have {available[:50]}")
        time.sleep(0.75)

    def names(self) -> list[str]:
        return [c["name"] for c in self.controls() if c["name"]]

    def access_labels(self) -> list[str]:
        return self.eval(
            """(() => [...document.querySelectorAll('#access [aria-label], #access-overlay [aria-label], #access input, #access-overlay input')].map(el => (el.getAttribute('aria-label') || el.placeholder || el.textContent || '').trim()).filter(Boolean))()"""
        ) or []

    def visible_labels(self) -> list[dict]:
        return self.eval(
            """(() => [...document.querySelectorAll('#access button, #access-overlay button')].map(el => {
              const r = el.getBoundingClientRect();
              return {name: (el.getAttribute('aria-label') || el.textContent || '').trim(),
                      x: r.x, y: r.y, w: r.width, h: r.height};
            }).filter(c => c.name && c.w > 0 && c.h > 0 && c.y >= 0 && c.y < window.innerHeight))()"""
        ) or []

    def copy_control(self) -> dict:
        copy = next((c for c in self.visible_labels() if c["name"] == "Copy"), None)
        if not copy:
            raise AssertionError("reader Copy control is not visible")
        return copy

    def wheel_at(self, x: float, y: float, dy: float) -> None:
        self.ws.call("Input.dispatchMouseEvent", {
            "type": "mouseMoved", "x": x, "y": y,
        })
        self.ws.call("Input.dispatchMouseEvent", {
            "type": "mouseWheel", "x": x, "y": y, "deltaX": 0, "deltaY": dy,
        })
        time.sleep(0.35)

    def assert_no_sha_in_a11y(self) -> None:
        blob = " ".join(self.names()).lower()
        if "sha256:" in blob:
            raise AssertionError("sha256 leaked into launcher accessibility names")

    def type_search(self, placeholder: str, text: str) -> None:
        focused = self.eval(
            f"""(() => {{
              const el = [...document.querySelectorAll('input')].find(i => (i.placeholder || '') === {json.dumps(placeholder)});
              if (!el) return false;
              el.focus();
              el.select();
              return true;
            }})()"""
        )
        if not focused:
            raise AssertionError(f"missing input {placeholder}")
        self.ws.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Backspace", "code": "Backspace", "windowsVirtualKeyCode": 8})
        self.ws.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Backspace", "code": "Backspace", "windowsVirtualKeyCode": 8})
        if text:
            self.ws.call("Input.insertText", {"text": text})
        time.sleep(0.8)

    def shot(self, name: str) -> Path:
        OUT.mkdir(parents=True, exist_ok=True)
        return self.shot_path(OUT / name)

    def shot_path(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = self.ws.call("Page.captureScreenshot", {"format": "png", "fromSurface": True})
        path.write_bytes(base64.b64decode(data["data"]))
        return path

    def focus_page(self) -> None:
        try:
            self.ws.call("Page.bringToFront")
        except Exception:
            pass
        try:
            self.ws.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        except Exception:
            pass

    def grant_clipboard(self, origin: str) -> None:
        self.focus_page()
        try:
            self.ws.call("Browser.grantPermissions", {
                "origin": origin,
                "permissions": ["clipboardReadWrite", "clipboardSanitizedWrite"],
            })
        except Exception:
            pass

    def clipboard_text(self) -> str:
        self.focus_page()
        text = self.eval("navigator.clipboard.readText()")
        if text is None:
            return ""
        return str(text)

    def read_clipboard(self) -> str:
        text = self.clipboard_text()
        if not text.strip():
            raise AssertionError("clipboard read returned empty")
        return text

    def page_errors(self) -> list[str]:
        self.ws.drain(0.3)
        bad = []
        for ev in self.ws.events:
            method = ev.get("method", "")
            params = ev.get("params", {})
            if method == "Runtime.exceptionThrown":
                bad.append(str(params.get("exceptionDetails", params)))
            if method == "Runtime.consoleAPICalled" and params.get("type") in {"error", "assert"}:
                bad.append(str(params.get("args")))
            if method == "Network.loadingFailed":
                bad.append(f"network failed: {params}")
            if method == "Network.responseReceived":
                resp = params.get("response") or {}
                url = str(resp.get("url") or "")
                status = int(resp.get("status") or 0)
                if ("/icons/" in url or url.endswith("/icons.json")) and status != 200:
                    bad.append(f"icon HTTP {status}: {url}")
        err = self.eval("document.getElementById('error') && !document.getElementById('error').hidden ? document.getElementById('error').textContent : ''")
        if err:
            bad.append(err)
        return bad


def pulse_layout(browser: Browser) -> dict:
    layout = browser.eval("window.__pulseLayout ? window.__pulseLayout() : null")
    if not layout:
        raise AssertionError("Pulse layout snapshot is missing")
    return layout


def reader_pane_box(copy: dict, viewport_h: int = 900, card_bottom: float | None = None) -> tuple[int, int, int, int]:
    left = max(300, int(copy["x"] - 720))
    top = int(copy["y"] + copy["h"] + 10)
    right = int(copy["x"] + copy["w"] + 16)
    floor = int(card_bottom) - 8 if card_bottom and card_bottom > top + 80 else int(viewport_h) - 28
    bottom = max(top + 80, min(floor, int(viewport_h) - 8))
    return left, top, right, bottom


def pane_change_ratio(before: Path, after: Path, box: tuple[int, int, int, int]) -> float:
    a = Image.open(before).convert("RGB").crop(box)
    b = Image.open(after).convert("RGB").crop(box)
    diff = ImageChops.difference(a, b)
    total = max(a.size[0] * a.size[1], 1)
    hist = diff.convert("L").histogram()
    changed = sum(hist[13:])
    return changed / total


def assert_apps_clean(port: int, fixture: bool) -> dict:
    payload = http_json(f"http://127.0.0.1:{port}/api/overview")
    apps = payload.get("apps") or []
    if not apps:
        raise AssertionError("launcher API returned no apps")
    for app in apps:
        blob = " ".join(str(app.get(k, "")) for k in ("name", "description", "route"))
        if "sha256:" in blob.lower():
            raise AssertionError(f"sha256 leaked onto launcher app {app.get('id')}: {blob}")
        if "/" in str(app.get("description", "")) and ":" in str(app.get("description", "")):
            raise AssertionError(f"image-like description on launcher: {app}")
        if not app.get("icon"):
            raise AssertionError(f"missing icon for {app.get('id')}")
        desc = str(app.get("description", ""))
        if desc.startswith("Up ") or desc.startswith("Restarting") or desc.startswith("Exited"):
            raise AssertionError(f"uptime leaked into launcher description for {app.get('id')}: {desc}")
        if fixture and app.get("id") in {"pulse", "pulse-test"}:
            if desc != "Homelab control plane and container dashboard":
                raise AssertionError(f"{app.get('id')} description {desc!r} is not the Pulse blurb")
            if not app.get("discovered"):
                raise AssertionError(f"{app.get('id')} should be a discovered live container")
        if fixture and app.get("id") == "sb-dashboard" and desc != "Homelab dashboard":
            raise AssertionError(f"Dashboard description {desc!r}")
        if fixture and app.get("id") == "sb-jellyfin" and desc != "Movies and TV with hardware transcoding":
            raise AssertionError(f"Jellyfin description {desc!r}")
        if fixture and app.get("id") == "sb-gluetun" and desc != "VPN gateway and kill switch":
            raise AssertionError(f"Gluetun description {desc!r}")
        if fixture:
            expected_cats = {
                "sb-jellyfin": "media", "sb-seerr": "media", "sb-gluetun": "network",
                "sb-deunhealth": "system", "sb-qbittorrent": "downloads", "sb-sabnzbd": "downloads",
                "sb-sonarr": "downloads", "sb-radarr": "downloads", "sb-prowlarr": "downloads",
                "sb-byparr": "downloads", "sb-immich-server": "photos", "immich_server": "photos",
                "sb-filebrowser": "files", "sb-dashboard": "system", "pulse-test": "system",
                "pulse": "system", "sb-npm": "network", "sb-portainer": "system",
            }
            want_cat = expected_cats.get(app["id"])
            if want_cat and app.get("category") != want_cat:
                raise AssertionError(f"{app['id']} category {app.get('category')!r} != {want_cat!r}")
        if fixture:
            expected = {
                "sb-jellyfin": "jellyfin", "sb-seerr": "seerr", "sb-gluetun": "gluetun",
                "sb-deunhealth": "deunhealth", "sb-qbittorrent": "qbittorrent", "sb-sabnzbd": "sabnzbd",
                "sb-sonarr": "sonarr", "sb-radarr": "radarr", "sb-prowlarr": "prowlarr", "sb-byparr": "byparr",
                "sb-immich-server": "immich", "immich_server": "immich", "sb-immich-ml": "immich",
                "immich_machine_learning": "immich", "sb-immich-postgres": "postgresql", "immich_postgres": "postgresql",
                "sb-immich-redis": "redis", "immich_redis": "redis", "sb-portainer": "portainer",
                "sb-homepage": "homepage", "sb-npm": "npm", "sb-filebrowser": "filebrowser",
                "sb-dashboard": "dashboard", "pulse-test": "pulse", "pulse": "pulse",
            }
            want = expected.get(app["id"])
            if want and app.get("icon") != want:
                raise AssertionError(f"{app['id']} icon {app.get('icon')} != {want}")
    if fixture and payload.get("catalog", 0) < 80:
        raise AssertionError("catalog count too small")
    return payload


def click_filters(browser: Browser) -> None:
    hit = next((c for c in browser.controls() if c["name"].startswith("Filters") and c["h"] > 0), None)
    if not hit:
        raise AssertionError(f"missing Filters control; have {sorted({c['name'] for c in browser.controls() if c['name']})[:50]}")
    browser.click_name(hit["name"])


def blur_focus(browser: Browser) -> None:
    browser.eval(
        """(() => {
          const el = document.activeElement;
          if (el && typeof el.blur === 'function') el.blur();
          return true;
        })()"""
    )
    time.sleep(0.15)


def close_filters(browser: Browser) -> None:
    blur_focus(browser)
    browser.ws.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
    browser.ws.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
    time.sleep(0.35)


def access_labels(browser: Browser) -> list[str]:
    labels = browser.eval(
        """(() => [...document.querySelectorAll('#access [aria-label], #access-overlay [aria-label]')]
          .map(el => (el.getAttribute('aria-label') || '').trim())
          .filter(Boolean))()"""
    ) or []
    return [str(label) for label in labels]


def launcher_health_name(browser: Browser) -> str:
    for name in access_labels(browser) + browser.names():
        if name == "All healthy" or name.endswith(" unhealthy"):
            return name
    raise AssertionError(f"launcher list header missing health status; have {browser.names()[:40]}")


def launcher_shown_label(browser: Browser) -> str:
    for name in access_labels(browser) + browser.names():
        if name == "1 app" or (name.endswith(" apps") and name[:-5].isdigit()):
            return name
    raise AssertionError(f"launcher list header missing app count; have {access_labels(browser)[:40]}")


def expected_health_label(unhealthy: int) -> str:
    if unhealthy <= 0:
        return "All healthy"
    if unhealthy == 1:
        return "1 unhealthy"
    return f"{unhealthy} unhealthy"


def expected_shown_label(shown: int) -> str:
    if shown == 1:
        return "1 app"
    return f"{shown} apps"


def app_is_healthy(health: str) -> bool:
    raw = (health or "").strip().lower()
    return raw in {"healthy", "running"}


def launcher_overview(port: int) -> dict:
    payload = http_json(f"http://127.0.0.1:{port}/api/overview")
    apps = payload.get("apps") or []
    if not apps:
        raise AssertionError("/api/overview returned no apps")
    counted = sum(1 for app in apps if not app_is_healthy(str(app.get("health", ""))))
    reported = payload.get("unhealthy")
    if reported is None:
        raise AssertionError("/api/overview missing unhealthy count")
    if int(reported) != counted:
        raise AssertionError(f"/api/overview unhealthy {reported} != counted {counted}")
    return payload


def canon_category(cat: str) -> str:
    raw = (cat or "").strip().lower()
    if raw in {"download", "downloads"}:
        return "downloads"
    if raw in {"photo", "photos"}:
        return "photos"
    if raw in {"file", "files"}:
        return "files"
    return raw


def app_matches_filters(app: dict, selected: set[str]) -> bool:
    if not selected:
        return True
    if "vpn" in selected and app.get("vpn"):
        return True
    cat = canon_category(str(app.get("category") or ""))
    return cat in selected


def expected_launcher_apps(apps: list[dict], selected: set[str]) -> list[dict]:
    return [app for app in apps if app_matches_filters(app, selected)]


def assert_launcher_filter_state(browser: Browser, apps: list[dict], selected: set[str], label: str) -> list[dict]:
    shown = expected_launcher_apps(apps, selected)
    want = expected_shown_label(len(shown))
    got = launcher_shown_label(browser)
    if got != want:
        raise AssertionError(f"{label} launcher header {got!r} != {want!r} for filters {sorted(selected)}")
    unhealthy = sum(1 for app in shown if not app_is_healthy(str(app.get("health", ""))))
    health = launcher_health_name(browser)
    expect_health = expected_health_label(unhealthy)
    if health != expect_health:
        raise AssertionError(f"{label} filtered health {health!r} != {expect_health!r}")
    return shown


def clear_launcher_filters(browser: Browser) -> None:
    click_filters(browser)
    time.sleep(0.25)
    browser.click_name("Clear filters")
    time.sleep(0.35)
    cleared = set(browser.names())
    if "Filters ▾" not in cleared:
        raise AssertionError(f"Clear filters did not reset the Filters button; have {sorted(cleared)[:50]}")
    leftover = [name for name in cleared if name.endswith(" ×")]
    if leftover:
        raise AssertionError(f"Clear filters left active filter chips: {leftover}")


def _row_groups(controls: list[dict], tol: float = 8.0) -> list[list[dict]]:
    ordered = sorted(controls, key=lambda c: (c["y"], c["x"]))
    groups: list[list[dict]] = []
    for control in ordered:
        if groups and abs(control["y"] - groups[-1][0]["y"]) <= tol:
            groups[-1].append(control)
        else:
            groups.append([control])
    return groups


def assert_card_grid(browser: Browser, label: str, names: set[str], min_cards: int, mobile: bool) -> None:
    cards = [c for c in browser.controls() if c["name"] in names and c["h"] >= 16 and c["w"] > 0]
    if len(cards) < min_cards:
        raise AssertionError(f"{label} expected at least {min_cards} card actions, found {len(cards)}")
    groups = _row_groups(cards)
    if not groups:
        raise AssertionError(f"{label} card grid has no visible rows")
    widest = max(len(group) for group in groups)
    xs = sorted({int(round(c["x"])) for c in cards})
    if mobile:
        if widest != 1:
            raise AssertionError(f"{label} mobile cards are not a single column: row sizes {[len(g) for g in groups]}")
        if max(xs) - min(xs) > 24:
            raise AssertionError(f"{label} mobile card actions are not aligned in one column: x={xs}")
    else:
        if widest < 3:
            raise AssertionError(f"{label} desktop cards did not pack into multiple columns: row sizes {[len(g) for g in groups]}")
        if len(xs) < 3:
            raise AssertionError(f"{label} desktop card actions share too few columns: x={xs}")
    top = min(c["y"] for c in cards)
    if top > 190:
        raise AssertionError(f"{label} card grid starts too low: y={top}")


def assert_launcher_rows(browser: Browser, mobile: bool = False) -> None:
    raw_opens = [c for c in browser.controls() if c["name"] == "Open" and c["h"] > 0]
    raw_manages = [c for c in browser.controls() if c["name"] == "Manage" and c["h"] > 0]
    need = 2 if mobile else 4
    if len(raw_opens) < need or len(raw_manages) < need:
        raise AssertionError(f"expected launcher Open/Manage actions, found {len(raw_opens)}/{len(raw_manages)}")
    assert_card_grid(browser, "launcher", {"Open"}, need, mobile)


def surface_text(browser: Browser) -> str:
    return str(browser.eval("window.__pulseSurfaceText ? window.__pulseSurfaceText() : ''") or "")


def visible_surface_text(browser: Browser) -> str:
    painted = surface_text(browser)
    descriptions = browser.eval(
        """(() => [...document.querySelectorAll('#access [aria-description], #access-overlay [aria-description]')]
            .map(el => el.getAttribute('aria-description') || '')
            .filter(Boolean))()"""
    ) or []
    visible = painted
    for desc in descriptions:
        visible = visible.replace(str(desc), "")
    return visible


def wait_launcher_stats(browser: Browser, port: int, label: str) -> dict:
    deadline = time.time() + 8
    last = {}
    painted = ""
    while time.time() < deadline:
        last = http_json(f"http://127.0.0.1:{port}/api/service-stats")
        services = {str(row.get("id")): row for row in (last.get("services") or [])}
        painted = surface_text(browser)
        ready = all(
            services.get(sid, {}).get("ok") is True and STATS_SUMMARIES[sid] in painted
            for sid in STATS_SUMMARIES
        )
        if ready:
            leaked = json.dumps(last)
            for secret in ("qa-jellyfin-key", "qa-sonarr-key", "qa-radarr-key", "qa-prowlarr-key", "qa-pass"):
                if secret in leaked or secret in painted:
                    raise AssertionError(f"{label} /api/service-stats leaked a credential")
            return last
        time.sleep(0.2)
    raise AssertionError(
        f"{label} launcher live stats did not render: api={last} painted={painted[:400]!r}"
    )


def assert_no_summary_cards(browser: Browser) -> None:
    names = set(browser.names())
    banned = {"VPN apps", "Host CPU", "VPN only"}
    leaked = sorted(banned & names)
    if leaked:
        raise AssertionError(f"launcher still shows summary or VPN-only controls: {leaked}")
    if any(name in {"All", "Media", "Download", "Downloads", "Photos", "Discovered"} for name in names):
        raise AssertionError(f"launcher still shows category chips: {sorted(names)}")


def assert_pane_bottom_inside(browser: Browser, label: str, key: str, *, floor: float = 56) -> float:
    inner = int(browser.eval("window.innerHeight") or 0)
    layout = pulse_layout(browser)
    bottom = float(layout.get(key) or 0)
    if bottom <= 0:
        raise AssertionError(f"{label} {key} is missing: {layout}")
    if bottom > inner - 8:
        raise AssertionError(f"{label} {key} overflows the viewport: bottom={bottom} inner={inner}")
    if bottom < inner - floor:
        raise AssertionError(f"{label} {key} does not reach the remaining viewport: bottom={bottom} inner={inner}")
    return bottom


def assert_launcher_list_bounds(browser: Browser, label: str) -> None:
    assert_no_page_overflow(browser, f"{label} launcher")
    inner = int(browser.eval("window.innerHeight") or 0)
    rows = [c for c in browser.controls() if c["name"] in {"Open", "Manage", "Refresh"} and c["h"] > 0]
    if not rows:
        raise AssertionError(f"{label} launcher list has no visible actions")
    bottom = max(c["y"] + c["h"] for c in rows)
    if bottom > inner - 8:
        raise AssertionError(f"{label} launcher list overflows the viewport: bottom={bottom} inner={inner}")
    health = next((c for c in browser.controls() if c["name"] == launcher_health_name(browser)), None)
    if not health or health["y"] < 40 or health["y"] > 140:
        raise AssertionError(f"{label} launcher health header is not pinned near the list top: {health}")
    assert_pane_bottom_inside(browser, f"{label} launcher", "launchBottom")


def assert_launcher_list_scroll(browser: Browser, label: str, fixture: bool) -> None:
    assert_launcher_list_bounds(browser, label)
    before = browser.shot_path(Path(f"/tmp/qa_{label}_launcher_before_scroll.png"))
    first = next(c for c in browser.controls() if c["name"] == "Open" and c["h"] > 0)
    browser.wheel_at(first["x"] - 180, first["y"] + 80, 520)
    time.sleep(0.35)
    after = browser.shot_path(Path(f"/tmp/qa_{label}_launcher_after_scroll.png"))
    moved = pane_change_ratio(before, after, (270, 120, 1400, 860))
    if fixture and moved < 0.01:
        raise AssertionError(f"{label} dense launcher list did not scroll: pane change={moved:.4f}")
    assert_launcher_list_bounds(browser, f"{label} after scroll")
    browser.wheel_at(first["x"] - 180, first["y"] + 80, -900)
    time.sleep(0.3)


def assert_no_clipping(browser: Browser) -> None:
    overflow = browser.eval(
        """(() => {
          const vw = window.innerWidth, vh = window.innerHeight;
          const bad = [];
          for (const el of document.querySelectorAll('#access button, #access-overlay button, #access input, #access-overlay input')) {
            const r = el.getBoundingClientRect();
            if (r.width <= 0 || r.height <= 0) continue;
            if (r.right < 0 || r.bottom < 0 || r.left > vw || r.top > vh) continue;
            const style = getComputedStyle(el);
            if (el.scrollWidth - el.clientWidth > 1 && style.overflow !== 'visible' && style.textOverflow !== 'ellipsis') {
              bad.push((el.getAttribute('aria-label') || el.textContent || '').trim());
            }
          }
          return bad;
        })()"""
    ) or []
    if overflow:
        raise AssertionError(f"clipped controls: {overflow[:12]}")


def assert_no_mode_banner(browser: Browser) -> None:
    blob = " ".join(browser.names())
    banned = [
        "Live mode: actions run docker compose.",
        "Fixture mode: fixture containers with simulated actions.",
        "Mock mode: in-memory stacks with simulated actions.",
        "Fixture mode:",
        "Live mode:",
        "Mock mode:",
    ]
    for text in banned:
        if text in blob:
            raise AssertionError(f"stacks still shows leftover mode banner {text!r}")


def assert_details_layout(path: Path, label: str) -> None:
    image = Image.open(path).convert("RGB")
    width, height = image.size
    band = image.crop((360, 220, width - 24, min(height - 24, 620)))
    pixels = list(band.get_flattened_data() if hasattr(band, "get_flattened_data") else band.getdata())
    ink = 0
    for r, g, b in pixels:
        if r >= 180 and g >= 180 and b >= 180:
            ink += 1
    if ink < 120:
        raise AssertionError(f"{label} missing structured detail text: {ink}")


def _is_panel_pixel(pixel: tuple[int, int, int]) -> bool:
    r, g, b = pixel
    return 14 <= r <= 28 and 16 <= g <= 30 and 20 <= b <= 36


def _is_light_text(pixel: tuple[int, int, int]) -> bool:
    r, g, b = pixel
    return r >= 180 and g >= 180 and b >= 180


def _is_page_pixel(pixel: tuple[int, int, int]) -> bool:
    r, g, b = pixel
    return r <= 13 and g <= 14 and b <= 18


def _is_hover_crimson(pixel: tuple[int, int, int]) -> bool:
    r, g, b = pixel
    return r >= 140 and r >= g + 40 and r >= b + 30


def card_hover_stats(path: Path, box: tuple[int, int, int, int]) -> tuple[int, tuple[int, int, int]]:
    image = Image.open(path).convert("RGB")
    left, top, right, bottom = box
    crimson = 0
    samples: list[tuple[int, int, int]] = []
    for y in range(top, min(bottom, image.size[1])):
        for x in (left, left + 1, right - 2, right - 1):
            if 0 <= x < image.size[0]:
                pixel = image.getpixel((x, y))
                if _is_hover_crimson(pixel):
                    crimson += 1
    cx = (left + right) // 2
    cy = (top + bottom) // 2
    for dy in range(-6, 7):
        for dx in range(-6, 7):
            x, y = cx + dx, cy + dy
            if 0 <= x < image.size[0] and 0 <= y < image.size[1]:
                samples.append(image.getpixel((x, y)))
    if not samples:
        raise AssertionError(f"card hover sample was empty for {box}")
    avg = tuple(sum(p[i] for p in samples) // len(samples) for i in range(3))
    return crimson, avg  # type: ignore[return-value]


def assert_card_hover_changed(before: Path, after: Path, box: tuple[int, int, int, int], label: str) -> None:
    rest_crimson, rest_avg = card_hover_stats(before, box)
    hover_crimson, hover_avg = card_hover_stats(after, box)
    if hover_crimson < rest_crimson + 12:
        raise AssertionError(
            f"{label} hover did not paint a crimson card border: rest={rest_crimson} hover={hover_crimson} box={box}"
        )
    delta = sum(abs(hover_avg[i] - rest_avg[i]) for i in range(3))
    if delta < 8:
        raise AssertionError(f"{label} hover did not change the card fill: rest={rest_avg} hover={hover_avg}")


def assert_no_page_overflow(browser: Browser, label: str) -> None:
    info = browser.eval(
        """(() => ({
          inner: window.innerHeight,
          doc: document.documentElement.scrollHeight,
          body: document.body.scrollHeight,
          y: window.scrollY || document.documentElement.scrollTop || 0,
          surface: (document.getElementById('surface') || {}).clientHeight || 0,
          surfaceTop: (document.getElementById('surface') || {}).scrollTop || 0,
          accessTop: (document.getElementById('access') || {}).scrollTop || 0
        }))()"""
    ) or {}
    inner = int(info.get("inner") or 0)
    if inner <= 0:
        raise AssertionError(f"{label} missing viewport height")
    if float(info.get("y") or 0) > 1:
        raise AssertionError(f"{label} scrolled the outer page: y={info.get('y')}")
    if float(info.get("surfaceTop") or 0) > 1 or float(info.get("accessTop") or 0) > 1:
        raise AssertionError(f"{label} scrolled the Stacks surface: {info}")
    if int(info.get("doc") or 0) > inner + 2:
        raise AssertionError(f"{label} document overflow: {info}")
    if int(info.get("body") or 0) > inner + 2:
        raise AssertionError(f"{label} body overflow: {info}")
    surface = int(info.get("surface") or 0)
    if surface <= 0 or abs(surface - inner) > 2:
        raise AssertionError(f"{label} surface does not match the viewport: {info}")


def assert_reader_header_chrome(browser: Browser, label: str) -> None:
    copy = browser.copy_control()
    details = next((c for c in browser.controls() if c["name"] == "Details"), None)
    if details and copy["y"] > details["y"] + 78:
        raise AssertionError(f"{label} Copy is still nested below the reader title: Copy y={copy['y']} Details y={details['y']}")
    if copy["x"] < 1100:
        raise AssertionError(f"{label} Copy is not on the top-right of the reader: x={copy['x']}")


def assert_card_bottom_inside(browser: Browser, label: str, *, reader: bool, listing: bool) -> dict:
    inner = int(browser.eval("window.innerHeight") or 0)
    layout = pulse_layout(browser)
    if listing:
        bottom = float(layout.get("listBottom") or 0)
        if bottom <= 0:
            raise AssertionError(f"{label} Installed list bottom is missing: {layout}")
        if bottom > inner - 8:
            raise AssertionError(f"{label} Installed list overflows the viewport: bottom={bottom} inner={inner}")
        if bottom < inner - 56:
            raise AssertionError(f"{label} Installed list does not reach the remaining viewport: bottom={bottom} inner={inner}")
    if reader:
        bottom = float(layout.get("readerBottom") or 0)
        if bottom <= 0:
            raise AssertionError(f"{label} reader bottom is missing: {layout}")
        if bottom > inner - 8:
            raise AssertionError(f"{label} reader overflows the viewport: bottom={bottom} inner={inner}")
        if bottom < inner - 72:
            raise AssertionError(f"{label} reader does not fill remaining space: bottom={bottom} inner={inner}")
    return layout


def assert_container_bounds(path: Path, label: str, x0: int, x1: int, bottom: float) -> None:
    image = Image.open(path).convert("RGB")
    inner = image.size[1]
    y = int(round(bottom))
    if y <= 40:
        raise AssertionError(f"{label} container bottom is missing: {bottom}")
    if y > inner - 8:
        raise AssertionError(f"{label} container overflows the viewport: bottom={bottom} inner={inner}")
    if y < inner - 72:
        raise AssertionError(f"{label} container does not reach the remaining viewport: bottom={bottom} inner={inner}")
    pix = image.load()
    samples = 0
    painted = 0
    sample_y = min(inner - 4, max(2, y - 6))
    for x in range(max(0, x0), min(image.size[0] - 1, x1), 8):
        r, g, b = pix[x, sample_y]
        samples += 1
        if r + g + b > 12:
            painted += 1
    if samples < 4 or painted < samples * 0.5:
        raise AssertionError(f"{label} container bounds are empty near y={sample_y}: painted={painted}/{samples}")


def assert_reader_fills_height(browser: Browser, path: Path, label: str) -> None:
    copy = browser.copy_control()
    inner = int(browser.eval("window.innerHeight") or 0)
    layout = assert_card_bottom_inside(browser, label, reader=True, listing=True)
    pane = reader_pane_box(copy, inner, float(layout.get("readerBottom") or 0))
    height = pane[3] - pane[1]
    if height < 220:
        raise AssertionError(f"{label} reader is too short to fill remaining space: {height}px")
    image = Image.open(path).convert("RGB")
    pix = image.load()
    dark = 0
    samples = 0
    y = min(image.size[1] - 28, pane[3] - 18)
    for x in range(pane[0] + 24, min(pane[2] - 24, image.size[0] - 8), 10):
        r, g, b = pix[x, y]
        samples += 1
        if r <= 28 and g <= 32 and b <= 40:
            dark += 1
    if samples < 8 or dark < samples * 0.45:
        raise AssertionError(f"{label} reader pane does not fill the lower viewport: dark={dark}/{samples}")
    reader_bottom = float(layout.get("readerBottom") or 0)
    list_bottom = float(layout.get("listBottom") or 0)
    assert_container_bounds(path, f"{label} reader", pane[0], pane[2], reader_bottom)
    assert_container_bounds(path, f"{label} Installed", 268, 548, list_bottom)


def reader_scroll(browser: Browser) -> float:
    return float(pulse_layout(browser).get("readerScroll") or 0)


def wheel_reader_to_end(browser: Browser, x: float, y: float) -> float:
    last = reader_scroll(browser)
    stalled = 0
    for _ in range(90):
        browser.wheel_at(x, y, 320)
        cur = reader_scroll(browser)
        if cur <= last + 0.4:
            stalled += 1
            if stalled >= 3:
                return cur
        else:
            stalled = 0
            last = cur
    return reader_scroll(browser)


def wheel_reader_to_top(browser: Browser, x: float, y: float) -> float:
    last = reader_scroll(browser)
    stalled = 0
    for _ in range(90):
        browser.wheel_at(x, y, -320)
        cur = reader_scroll(browser)
        if cur >= last - 0.4:
            stalled += 1
            if stalled >= 3 or cur <= 1.0:
                return cur
        else:
            stalled = 0
            last = cur
    return reader_scroll(browser)


def assert_no_page_header(browser: Browser, label: str) -> None:
    hits = [n for n in browser.names() if n == label]
    if label == "Catalog":
        if "Catalog" not in browser.names():
            raise AssertionError("Catalog sidebar control missing")
        return
    if len(hits) != 1:
        raise AssertionError(f"expected a single {label!r} nav label, found {hits}")
    first = next((c for c in browser.controls() if c["y"] > 8 and c["x"] > 250 and c["h"] > 0), None)
    if first and first["y"] < 12:
        raise AssertionError(f"{label} content sits too close to the top: y={first['y']}")


def save_launcher_closeup(path: Path, name: str) -> None:
    try:
        from PIL import Image
    except ImportError:
        return
    im = Image.open(path)
    # First launcher rows: icon, title, description, status pills, and actions.
    crop = im.crop((268, 88, 1420, 220))
    OUT.mkdir(parents=True, exist_ok=True)
    crop.save(OUT / name)


def save_filter_checkbox_closeup(path: Path, option: dict, name: str) -> None:
    try:
        from PIL import Image
    except ImportError:
        return
    im = Image.open(path)
    left = max(0, int(option["x"] - 28))
    top = max(0, int(option["y"] - 36))
    right = min(im.size[0], int(option["x"] + 220))
    bottom = min(im.size[1], int(option["y"] + 168))
    OUT.mkdir(parents=True, exist_ok=True)
    im.crop((left, top, right, bottom)).save(OUT / name)


def assert_missing_icon_fallback(path: Path, browser: Browser, name: str) -> None:
    btn = next((c for c in browser.visible_labels() if c["name"] == name or str(c["name"]).startswith(name)), None)
    if not btn:
        raise AssertionError(f"{name} row is not visible for missing-icon fallback QA")
    image = Image.open(path).convert("RGB")
    left = max(0, int(btn["x"] - 36))
    top = max(0, int(btn["y"] - 6))
    right = min(image.size[0] - 1, int(btn["x"] - 4))
    bottom = min(image.size[1] - 1, int(btn["y"] + btn["h"] + 6))
    crop = image.crop((left, top, right, bottom))
    pixels = list(crop.get_flattened_data() if hasattr(crop, "get_flattened_data") else crop.getdata())
    purple = 0
    dark_glyph = 0
    for r, g, b in pixels:
        if r >= 120 and b >= 180 and g <= 160:
            purple += 1
        if r <= 30 and g <= 30 and b <= 40:
            dark_glyph += 1
    if purple < 18:
        raise AssertionError(f"{name} missing-icon fallback did not paint the geometric tile: purple={purple}")
    if dark_glyph < 4:
        raise AssertionError(f"{name} missing-icon fallback did not paint the activity glyph: dark={dark_glyph}")


def stack_by_id(port: int, stack_id: str) -> dict:
    stacks = http_json(f"http://127.0.0.1:{port}/api/stacks").get("stacks") or []
    for stack in stacks:
        if stack.get("id") == stack_id:
            return stack
    raise AssertionError(f"stack {stack_id} missing from /api/stacks")


INSPECT_TABS = ["Details", "compose.yml", ".env (redacted)", "Credentials", "Recent logs"]


def reveal_stack_control(browser: Browser, name: str) -> dict:
    for _ in range(18):
        hit = next((c for c in browser.visible_labels() if c["name"] == name), None)
        if hit:
            return hit
        browser.wheel_at(400, 520, 480)
        time.sleep(0.2)
    available = sorted({c["name"] for c in browser.controls() if c["name"]})
    raise AssertionError(f"Installed list never revealed {name!r}; have {available[:50]}")


def assert_inspect_tabs_near_top(browser: Browser, label: str) -> dict[str, dict]:
    inner = int(browser.eval("window.innerHeight") or 0)
    visible = {c["name"]: c for c in browser.visible_labels()}
    found: dict[str, dict] = {}
    for tab in INSPECT_TABS:
        ctrl = visible.get(tab)
        if not ctrl:
            raise AssertionError(f"{label} missing on-screen tab {tab!r}; have {sorted(visible)[:50]}")
        if ctrl["x"] < 320:
            raise AssertionError(f"{label} tab {tab!r} is not in the right inspector: {ctrl}")
        if ctrl["y"] < 40 or ctrl["y"] > 220:
            raise AssertionError(f"{label} tab {tab!r} is not near the top of the inspector: y={ctrl['y']}")
        if ctrl["y"] + ctrl["h"] > inner - 8:
            raise AssertionError(f"{label} tab {tab!r} overflows the viewport: {ctrl} inner={inner}")
        found[tab] = ctrl
    for action in ("Start", "Stop", "Restart", "Pull"):
        ctrl = visible.get(action)
        if not ctrl:
            raise AssertionError(f"{label} missing on-screen action {action!r}")
        if ctrl["y"] > 180:
            raise AssertionError(f"{label} action {action!r} is not in the compact header: y={ctrl['y']}")
    return found


def service_via_vpn(port: int, stack_id: str, service: str) -> bool:
    stack = stack_by_id(port, stack_id)
    for container in stack.get("containers") or []:
        if container.get("service") == service or container.get("name") == service:
            return bool(container.get("via_vpn"))
    raise AssertionError(f"{stack_id} has no service {service}")


def switch_checked(browser: Browser, name: str) -> str:
    return str(browser.eval(
        f"""(() => {{
          const nodes = [...document.querySelectorAll('#access [role=switch], #access-overlay [role=switch], #access button, #access-overlay button')];
          const el = nodes.find(n => ((n.getAttribute('aria-label') || '').trim() === {json.dumps(name)}));
          return el ? (el.getAttribute('aria-checked') || '') : '';
        }})()"""
    ) or "")


def reveal_named_control(browser: Browser, name: str) -> None:
    for _ in range(12):
        if name in browser.names():
            hit = next((c for c in browser.controls() if c["name"] == name and c["h"] > 0), None)
            if hit and 80 < hit["y"] < 820:
                return
        browser.wheel_at(980, 560, 360)
        time.sleep(0.15)
    raise AssertionError(f"could not reveal {name!r}; have {sorted(set(browser.names()))[:40]}")


def catalog_card_box(browser: Browser, name: str) -> tuple[int, int, int, int]:
    cards = [c for c in browser.controls() if c["name"] == name and c["h"] > 40 and c["w"] > 80]
    if not cards:
        raise AssertionError(f"catalog card {name!r} missing; have {sorted(set(browser.names()))[:40]}")
    card = max(cards, key=lambda c: c["w"] * c["h"])
    return (int(card["x"]), int(card["y"]), int(card["x"] + card["w"]), int(card["y"] + card["h"]))


def count_chip_fill(path: Path, box: tuple[int, int, int, int], fill: tuple[int, int, int], tol: int = 2) -> int:
    image = Image.open(path).convert("RGB")
    left, top, right, bottom = box
    hits = 0
    for y in range(max(0, top), min(bottom, image.size[1])):
        for x in range(max(0, left), min(right, image.size[0])):
            pixel = image.getpixel((x, y))
            if all(abs(pixel[i] - fill[i]) <= tol for i in range(3)):
                hits += 1
    return hits


def assert_catalog_vpn_chip(browser: Browser, shot: Path, name: str, expect_vpn: bool, label: str) -> None:
    box = catalog_card_box(browser, name)
    accent = count_chip_fill(shot, box, (56, 16, 24))
    if expect_vpn and accent < 80:
        raise AssertionError(f"{label} missing VPN chip fill; accent_pixels={accent} box={box}")
    if not expect_vpn and accent > 20:
        raise AssertionError(f"{label} unexpectedly shows a VPN chip; accent_pixels={accent} box={box}")


def assert_gluetun_routed_vpn(browser: Browser, port: int, label: str, fixture: bool) -> None:
    stack_id = "sb-qbittorrent" if fixture else "qbittorrent"
    service = "qbittorrent"
    display = "qBittorrent"
    stack = stack_by_id(port, stack_id)
    routed = next((c for c in (stack.get("containers") or []) if c.get("service") == service or c.get("name") in {service, f"sb-{service}"}), None)
    if not routed:
        raise AssertionError(f"{label} {stack_id} missing qBittorrent container: {stack}")
    if not routed.get("via_vpn"):
        raise AssertionError(f"{label} gluetun-routed qBittorrent via_vpn is false: {routed}")
    if str(routed.get("networks") or "") != "via gluetun":
        raise AssertionError(f"{label} gluetun-routed qBittorrent networks {routed.get('networks')!r} != 'via gluetun'")
    jelly_id = "sb-jellyfin" if fixture else "jellyfin"
    jelly = stack_by_id(port, jelly_id)
    jelly_row = (jelly.get("containers") or [{}])[0]
    if jelly_row.get("via_vpn"):
        raise AssertionError(f"{label} bridge Jellyfin unexpectedly reports via_vpn: {jelly_row}")
    vpn = http_json(f"http://127.0.0.1:{port}/api/vpn/status")
    dependents = [str(name) for name in (vpn.get("dependents") or [])]
    if display not in dependents and not any(display.lower() in name.lower() or "qbittorrent" in name.lower() for name in dependents):
        raise AssertionError(f"{label} VPN dependents missing qBittorrent: {dependents}")
    if any("gluetun" in name.lower() for name in dependents):
        raise AssertionError(f"{label} VPN dependents still include Gluetun: {dependents}")
    if len(dependents) != len(set(dependents)):
        raise AssertionError(f"{label} VPN dependents repeated a container: {dependents}")
    browser.click_name("Stacks")
    time.sleep(0.4)
    reveal_stack_control(browser, display)
    browser.click_name(display)
    time.sleep(0.4)
    browser.click_name("Details")
    time.sleep(0.4)
    toggle = f"Route {display} via VPN"
    reveal_named_control(browser, toggle)
    if switch_checked(browser, toggle) != "true":
        raise AssertionError(f"{label} Stacks VPN switch for {display} is not ON; checked={switch_checked(browser, toggle)!r}")
    browser.shot(f"qa_{label}_stacks_qbittorrent_vpn.png")
    browser.click_name("Catalog")
    time.sleep(0.5)
    browser.type_search("Search catalog", "qbittorrent")
    time.sleep(0.3)
    catalog_shot = browser.shot(f"qa_{label}_catalog_qbittorrent_vpn.png")
    assert_catalog_vpn_chip(browser, catalog_shot, display, True, f"{label} Catalog {display}")
    browser.type_search("Search catalog", "jellyfin")
    time.sleep(0.3)
    jelly_catalog = browser.shot(f"qa_{label}_catalog_jellyfin_direct.png")
    assert_catalog_vpn_chip(browser, jelly_catalog, "Jellyfin", False, f"{label} Catalog Jellyfin")
    browser.type_search("Search catalog", "")
    time.sleep(0.2)
    browser.click_name("Stacks")
    time.sleep(0.4)
    jelly_name = "Jellyfin"
    if jelly_name in browser.names():
        browser.click_name(jelly_name)
        time.sleep(0.4)
        browser.click_name("Details")
        time.sleep(0.3)


def exercise_service_vpn(browser: Browser, port: int, label: str, stack_id: str, service: str, display: str) -> None:
    toggle = f"Route {display} via VPN"
    before = service_via_vpn(port, stack_id, service)
    for _ in range(10):
        if toggle in browser.names():
            break
        browser.wheel_at(980, 560, 360)
        time.sleep(0.15)
    if toggle not in browser.names():
        raise AssertionError(f"{label} stacks details missing {toggle!r}; have {sorted(set(browser.names()))[:40]}")
    if "Route Media Stack via VPN / Kill Switch" in browser.names():
        raise AssertionError("the media-stack VPN toggle leaked onto Stacks")
    checked = browser.eval(
        f"""(() => {{
          const nodes = [...document.querySelectorAll('#access [role=switch], #access-overlay [role=switch], #access button, #access-overlay button')];
          const el = nodes.find(n => ((n.getAttribute('aria-label') || '').trim() === {json.dumps(toggle)}));
          return el ? (el.getAttribute('aria-checked') || '') : '';
        }})()"""
    )
    want = "true" if before else "false"
    if checked != want:
        raise AssertionError(f"{label} {toggle!r} aria-checked={checked!r}, expected {want} from via_vpn={before}")
    browser.shot(f"qa_{label}_stacks_vpn_toggle.png")
    browser.click_name(toggle)
    time.sleep(0.35)
    if "Confirm" not in browser.names() or "Cancel" not in browser.names():
        raise AssertionError(f"{label} VPN toggle did not ask for confirmation; have {sorted(set(browser.names()))[:40]}")
    browser.click_name("Cancel")
    time.sleep(0.3)
    if service_via_vpn(port, stack_id, service) != before:
        raise AssertionError(f"{label} cancelling the VPN toggle changed {service}")
    browser.click_name(toggle)
    time.sleep(0.3)
    browser.click_name("Confirm")
    deadline = time.time() + 6
    while time.time() < deadline:
        if service_via_vpn(port, stack_id, service) != before and "Confirm" not in browser.names():
            break
        time.sleep(0.2)
    else:
        raise AssertionError(f"{label} confirming VPN routing did not update {service}")
    browser.click_name(toggle)
    time.sleep(0.3)
    if "Confirm" not in browser.names() or "Cancel" not in browser.names():
        raise AssertionError(f"{label} restoring VPN routing did not ask for confirmation; have {sorted(set(browser.names()))[:40]}")
    browser.click_name("Confirm")
    deadline = time.time() + 6
    while time.time() < deadline:
        if service_via_vpn(port, stack_id, service) == before and "Confirm" not in browser.names():
            break
        time.sleep(0.2)
    else:
        raise AssertionError(f"{label} restoring VPN routing for {service} failed")


def exercise_multi_container_stack(browser: Browser, port: int, label: str, fixture: bool) -> None:
    stack_id = "media"
    stack = stack_by_id(port, stack_id)
    containers = stack.get("containers") or []
    if len(containers) < 12:
        raise AssertionError(f"{label} Media Stack stack is too small for multi-container QA: {len(containers)}")
    if stack.get("name") != "Media Stack":
        raise AssertionError(f"{label} multi-container stack name {stack.get('name')!r} != 'Media Stack'")
    reveal_stack_control(browser, "Media Stack")
    spark_hits = [c for c in browser.controls() if c["name"] == "Media Stack"]
    if len(spark_hits) != 1:
        raise AssertionError(f"{label} expected one Media Stack stack control, found {len(spark_hits)}")
    browser.click_name("Media Stack")
    time.sleep(0.6)
    browser.click_name("Details")
    time.sleep(0.4)
    selected = stack_by_id(port, stack_id)
    first = (selected.get("containers") or [{}])[0]
    if fixture and first.get("name") != "sbx-jellyfin":
        raise AssertionError(f"{label} Media Stack inspector source is not the multi-container stack: {first}")
    tabs = assert_inspect_tabs_near_top(browser, f"{label} Media Stack Details")
    inner = int(browser.eval("window.innerHeight") or 0)
    layout = pulse_layout(browser)
    details_bottom = float(layout.get("detailsBottom") or 0)
    if details_bottom <= 0:
        raise AssertionError(f"{label} Media Stack Details pane bottom is missing: {layout}")
    if details_bottom > inner - 8:
        raise AssertionError(f"{label} Media Stack Details overflows the viewport: bottom={details_bottom} inner={inner}")
    if details_bottom < inner - 72:
        raise AssertionError(f"{label} Media Stack Details does not fill remaining space: bottom={details_bottom} inner={inner}")
    assert_no_page_overflow(browser, f"{label} Media Stack Details")
    details_shot = browser.shot(f"qa_{label}_stacks_media_details.png")
    assert_details_layout(details_shot, f"{label} Media Stack details")
    details_top = float(tabs["Details"]["y"]) + float(tabs["Details"]["h"]) + 12
    wheel_x = 920.0
    wheel_y = min(inner - 80.0, max(details_top + 80.0, (details_top + details_bottom) / 2.0))
    before_scroll = float(pulse_layout(browser).get("detailsScroll") or 0)
    before_shot = browser.shot_path(Path(f"/tmp/qa_{label}_media_details_before.png"))
    for _ in range(8):
        browser.wheel_at(wheel_x, wheel_y, 360)
    time.sleep(0.3)
    after_scroll = float(pulse_layout(browser).get("detailsScroll") or 0)
    after_shot = browser.shot_path(Path(f"/tmp/qa_{label}_media_details_after.png"))
    pane = (360, int(details_top), 1400, int(details_bottom))
    moved = pane_change_ratio(before_shot, after_shot, pane)
    if after_scroll < before_scroll + 40:
        raise AssertionError(f"{label} Media Stack Details did not scroll inside the pane; {before_scroll:.1f} -> {after_scroll:.1f}")
    if moved < 0.02:
        raise AssertionError(f"{label} Media Stack Details scroll did not change the pane; change={moved:.4f}")
    tabs_after = assert_inspect_tabs_near_top(browser, f"{label} Media Stack Details after scroll")
    if abs(float(tabs_after["Details"]["y"]) - float(tabs["Details"]["y"])) > 2:
        raise AssertionError(f"{label} Media Stack Details scroll moved the tab bar: {tabs['Details']['y']} -> {tabs_after['Details']['y']}")
    assert_no_page_overflow(browser, f"{label} Media Stack Details after scroll")
    browser.shot(f"qa_{label}_stacks_media_details_scrolled.png")

    browser.click_name("compose.yml")
    time.sleep(0.8)
    compose_cfg = http_json(f"http://127.0.0.1:{port}/api/stacks/{stack_id}/config")
    compose_line_count = len(str(compose_cfg.get("compose") or "").splitlines())
    if compose_line_count < 305:
        raise AssertionError(f"{label} Media Stack compose.yml is too short for reader QA: {compose_line_count} lines")
    if "Copy" not in browser.names():
        raise AssertionError(f"{label} Media Stack compose reader missing Copy")
    assert_inspect_tabs_near_top(browser, f"{label} Media Stack compose.yml")
    assert_reader_header_chrome(browser, f"{label} Media Stack compose.yml")
    copy = browser.copy_control()
    layout = assert_card_bottom_inside(browser, f"{label} Media Stack compose.yml", reader=True, listing=True)
    pane = reader_pane_box(copy, inner, float(layout.get("readerBottom") or 0))
    compose_shot = browser.shot(f"qa_{label}_stacks_media_compose.png")
    assert_reader_fills_height(browser, compose_shot, f"{label} Media Stack compose.yml")
    start_scroll = reader_scroll(browser)
    end_scroll = wheel_reader_to_end(browser, (pane[0] + pane[2]) / 2, (pane[1] + pane[3]) / 2)
    if end_scroll < start_scroll + 400:
        raise AssertionError(f"{label} Media Stack compose reader did not advance; scroll {start_scroll:.1f} -> {end_scroll:.1f}")
    assert_inspect_tabs_near_top(browser, f"{label} Media Stack compose.yml after scroll")
    assert_card_bottom_inside(browser, f"{label} Media Stack compose.yml after scroll", reader=True, listing=True)
    assert_no_page_overflow(browser, f"{label} Media Stack compose.yml")
    wheel_reader_to_top(browser, (pane[0] + pane[2]) / 2, (pane[1] + pane[3]) / 2)
    browser.shot(f"qa_{label}_stacks_media_compose.png")

    if "Jellyfin" not in {c["name"] for c in browser.visible_labels()}:
        browser.wheel_at(400, 520, -960)
        time.sleep(0.3)
        if "Jellyfin" not in {c["name"] for c in browser.visible_labels()}:
            reveal_stack_control(browser, "Jellyfin")
    browser.click_name("Jellyfin")
    time.sleep(0.4)
    browser.click_name("Recent logs")
    time.sleep(0.3)


def stack_action_flags(browser: Browser) -> dict[str, dict]:
    rows = browser.eval(
        """(() => [...document.querySelectorAll('#access button, #access-overlay button')].map(el => {
          const r = el.getBoundingClientRect();
          return {name: (el.getAttribute('aria-label') || el.textContent || '').trim(),
                  disabled: !!el.disabled, x: r.x, y: r.y, w: r.width, h: r.height};
        }).filter(c => ['Start', 'Stop', 'Restart', 'Pull'].includes(c.name) && c.w > 0 && c.h > 0))()"""
    ) or []
    return {row["name"]: row for row in rows}


def crop_stack_actions(path: Path, browser: Browser, name: str) -> Path:
    flags = stack_action_flags(browser)
    start = flags.get("Start")
    pull = flags.get("Pull")
    if not start or not pull:
        raise AssertionError(f"cannot crop stack actions; have {sorted(flags)}")
    image = Image.open(path)
    left = max(0, int(start["x"] - 10))
    top = max(0, int(start["y"] - 10))
    right = min(image.width, int(pull["x"] + pull["w"] + 10))
    bottom = min(image.height, int(start["y"] + start["h"] + 10))
    out = OUT / name
    image.crop((left, top, right, bottom)).save(out)
    return out


def button_mean_luma(path: Path, btn: dict) -> float:
    image = Image.open(path).convert("RGB")
    crop = image.crop((int(btn["x"]), int(btn["y"]), int(btn["x"] + btn["w"]), int(btn["y"] + btn["h"])))
    pixels = list(crop.get_flattened_data() if hasattr(crop, "get_flattened_data") else crop.getdata())
    if not pixels:
        return 0.0
    return sum((r + g + b) / 3 for r, g, b in pixels) / len(pixels)


def install_action_spy(browser: Browser) -> None:
    browser.eval(
        """(() => {
          window.__pulseActionLog = [];
          if (!window.__pulseActionSpy) {
            const orig = window.fetch.bind(window);
            window.fetch = async (...args) => {
              const url = String(args[0] || '');
              const init = args[1] || {};
              if (url.includes('/action')) window.__pulseActionLog.push({url, body: String(init.body || '')});
              return orig(...args);
            };
            window.__pulseActionSpy = true;
          }
          return true;
        })()"""
    )


def action_spy_log(browser: Browser) -> list[dict]:
    return browser.eval("window.__pulseActionLog || []") or []


def wait_stack_action_flags(browser: Browser, enabled: set[str], disabled: set[str], label: str, timeout: float = 5.0) -> dict[str, dict]:
    deadline = time.time() + timeout
    last: dict[str, dict] = {}
    last_luma: dict[str, float] = {}
    while time.time() < deadline:
        last = stack_action_flags(browser)
        if enabled | disabled <= set(last):
            shot = browser.shot_path(Path(f"/tmp/qa_stack_actions_{label.replace(' ', '_')}.png"))
            last_luma = {name: button_mean_luma(shot, last[name]) for name in enabled | disabled}
            brightest = max(last_luma[other] for other in enabled)
            muted_ok = all(last_luma[name] + 4 <= brightest for name in disabled)
            if muted_ok:
                return last
        time.sleep(0.15)
    raise AssertionError(
        f"{label} stack actions did not settle to enabled={sorted(enabled)} disabled={sorted(disabled)}; "
        f"have {last} luma={last_luma}"
    )


def assert_stack_action_state(browser: Browser, label: str, enabled: set[str], disabled: set[str], shot_name: str, crop_name: str) -> Path:
    flags = wait_stack_action_flags(browser, enabled, disabled, label)
    browser.ws.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 40, "y": 40})
    time.sleep(0.2)
    shot = browser.shot(shot_name)
    crop_stack_actions(shot, browser, crop_name)
    brightest = max(button_mean_luma(shot, flags[name]) for name in enabled)
    for name in disabled:
        muted_luma = button_mean_luma(shot, flags[name])
        if muted_luma >= brightest - 4:
            raise AssertionError(
                f"{label} {name} is not visibly muted versus enabled actions: muted={muted_luma:.1f} crisp={brightest:.1f}"
            )
    return shot


def dismiss_controls(browser: Browser) -> list[dict]:
    return [c for c in browser.visible_labels() if c["name"] == "Dismiss"]


def toast_dismiss_control(browser: Browser) -> dict | None:
    hits = [c for c in dismiss_controls(browser) if c["y"] >= 700]
    return hits[0] if hits else None


def error_dismiss_control(browser: Browser) -> dict | None:
    hits = [c for c in dismiss_controls(browser) if c["y"] < 700]
    return hits[0] if hits else None


def assert_success_toast(browser: Browser, action: str) -> None:
    names = browser.names()
    if "Show detail" in names:
        raise AssertionError(f"{action} toast still uses the old clipped detail toggle")
    if error_dismiss_control(browser):
        raise AssertionError(f"{action} rendered an inline error panel instead of a Success toast")
    if not toast_dismiss_control(browser):
        raise AssertionError(f"{action} did not render a dismissible Success toast; have {names[:40]}")
    blob = " ".join(names)
    if "ok:" in blob or "err:" in blob:
        raise AssertionError(f"{action} toast still exposes raw notice text; have {names[:40]}")
    toast = toast_dismiss_control(browser)
    if toast and toast["y"] < 700:
        raise AssertionError(f"{action} Success toast is not in the lower-right corner: y={toast['y']}")
    assert_no_clipping(browser)


def dismiss_success_toast(browser: Browser, action: str) -> None:
    assert_success_toast(browser, action)
    browser.click_name("Dismiss")
    time.sleep(0.3)
    if toast_dismiss_control(browser) or "Dismiss" in browser.names():
        raise AssertionError(f"{action} Success toast stayed open after Dismiss")


def vpn_ui_state(browser: Browser) -> dict:
    state = browser.eval("window.__pulseVpnUi ? window.__pulseVpnUi() : {}") or {}
    return state if isinstance(state, dict) else {}


def wait_for_label(browser: Browser, label: str, action: str, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        labels = set(browser.names()) | set(browser.access_labels())
        state = vpn_ui_state(browser)
        if label in labels:
            return
        if label == "✓ Saved" and state.get("save") == "saved":
            return
        if label == "✓ Restarted" and state.get("restart") == "restarted":
            return
        time.sleep(0.15)
    have = sorted(set(browser.names()) | set(browser.access_labels()))
    raise AssertionError(f"{action} did not show {label!r}; ui={vpn_ui_state(browser)} have {have[:50]}")


def wait_vpn_saved(browser: Browser, port: int, label: str, country: str) -> None:
    deadline = time.time() + 5.0
    last_cfg: dict = {}
    while time.time() < deadline:
        last_cfg = http_json(f"http://127.0.0.1:{port}/api/vpn/config")
        state = vpn_ui_state(browser)
        names = set(browser.names())
        if (
            last_cfg.get("server_countries") == country
            and state.get("save") == "saved"
            and state.get("needs_restart")
            and "Restart Gluetun to apply latest settings" in names
        ):
            return
        time.sleep(0.15)
    have = sorted(set(browser.names()) | set(browser.access_labels()))
    raise AssertionError(f"{label} VPN auto-save did not persist {country!r} with ✓ Saved and pending-restart CTA; cfg={last_cfg} ui={vpn_ui_state(browser)} have {have[:50]}")


def wait_vpn_media(browser: Browser, port: int, label: str, expected: bool) -> None:
    deadline = time.time() + 5.0
    last_cfg: dict = {}
    while time.time() < deadline:
        last_cfg = http_json(f"http://127.0.0.1:{port}/api/vpn/config")
        state = vpn_ui_state(browser)
        if bool(last_cfg.get("media_via_vpn")) == expected and state.get("save") == "saved" and state.get("needs_restart"):
            if "Restart Gluetun to apply latest settings" not in set(browser.names()):
                time.sleep(0.15)
                continue
            return
        time.sleep(0.15)
    raise AssertionError(f"{label} VPN kill-switch auto-save did not persist media_via_vpn={expected}; cfg={last_cfg} ui={vpn_ui_state(browser)}")


def wait_vpn_restarted(browser: Browser, label: str) -> None:
    deadline = time.time() + 5.0
    while time.time() < deadline:
        names = set(browser.names()) | set(browser.access_labels())
        state = vpn_ui_state(browser)
        if (
            state.get("restart") == "restarted"
            and not state.get("needs_restart")
            and "Restart Gluetun to apply latest settings" not in names
            and "Restart Gluetun" in names
            and "Confirm" not in names
        ):
            time.sleep(0.25)
            return
        time.sleep(0.15)
    have = sorted(set(browser.names()) | set(browser.access_labels()))
    raise AssertionError(f"{label} VPN restart did not clear the pending-restart CTA; ui={vpn_ui_state(browser)} have {have[:50]}")


def assert_success_toast_auto_dismiss(browser: Browser, action: str) -> None:
    assert_success_toast(browser, action)
    time.sleep(4.2)
    if toast_dismiss_control(browser) or "Dismiss" in browser.names():
        raise AssertionError(f"{action} Success toast did not auto-dismiss")


def assert_error_panel_open(browser: Browser, label: str) -> dict:
    names = browser.names()
    err = error_dismiss_control(browser)
    if not err:
        raise AssertionError(f"{label} inline Stacks error panel is not open; have {names[:40]}")
    if toast_dismiss_control(browser):
        raise AssertionError(f"{label} stack action error appeared as a toast instead of the inspector panel")
    if names.count("Copy") < 1:
        raise AssertionError(f"{label} error panel missing Copy; have {names[:40]}")
    if "Show detail" in names:
        raise AssertionError("stack action errors should stay in the inspector panel, not a toast")
    return err


def assert_stack_action_icons(browser: Browser, label: str) -> None:
    names = browser.names()
    for needed in ("Start", "Stop", "Restart", "Pull"):
        if needed not in names:
            raise AssertionError(f"{label} stacks missing {needed} action; have {names[:40]}")
    controls = {c["name"]: c for c in browser.controls() if c["name"] in {"Start", "Stop", "Restart", "Pull", "Details"}}
    ys = [controls[name]["y"] for name in ("Start", "Stop", "Restart", "Pull")]
    if max(ys) - min(ys) > 2:
        raise AssertionError(f"{label} stack action icons are not on one row: {ys}")
    if controls["Start"]["x"] < 980:
        raise AssertionError(f"{label} stack actions are not right-aligned: Start x={controls['Start']['x']}")
    pull_right = controls["Pull"]["x"] + controls["Pull"]["w"]
    inner_w = int(browser.eval("window.innerWidth") or 0)
    if pull_right < inner_w - 36:
        raise AssertionError(f"{label} stack actions are not pinned to the inspector edge: Pull right={pull_right} inner={inner_w}")
    if "Details" in controls and controls["Start"]["y"] >= controls["Details"]["y"] - 4:
        raise AssertionError(f"{label} stack actions did not move onto the title row")
    for name in ("Start", "Stop", "Restart", "Pull"):
        btn = controls[name]
        if btn["w"] < 34 or btn["h"] < 34:
            raise AssertionError(f"{label} {name} button is smaller than 36px: {btn}")
        if abs(btn["w"] - btn["h"]) > 2:
            raise AssertionError(f"{label} {name} button is not square: {btn}")
    widths = [controls[name]["w"] for name in ("Start", "Stop", "Restart", "Pull")]
    heights = [controls[name]["h"] for name in ("Start", "Stop", "Restart", "Pull")]
    if max(widths) - min(widths) > 1 or max(heights) - min(heights) > 1:
        raise AssertionError(f"{label} stack action buttons are not uniform: {widths} {heights}")
    rest = browser.shot(f"qa_{label}_stacks_actions.png")
    before = {name: dict(controls[name]) for name in ("Start", "Stop", "Restart", "Pull")}
    start = controls["Start"]
    browser.ws.call("Input.dispatchMouseEvent", {
        "type": "mouseMoved",
        "x": start["x"] + start["w"] / 2,
        "y": start["y"] + start["h"] / 2,
    })
    time.sleep(0.55)
    hovered = {c["name"]: c for c in browser.controls() if c["name"] in {"Start", "Stop", "Restart", "Pull"}}
    for name in ("Start", "Stop", "Restart", "Pull"):
        prev = before[name]
        now = hovered.get(name)
        if not now:
            raise AssertionError(f"{label} {name} disappeared while Start was hovered")
        if abs(now["x"] - prev["x"]) > 0.5 or abs(now["y"] - prev["y"]) > 0.5:
            raise AssertionError(
                f"{label} hovering Start shifted {name}: before=({prev['x']:.1f},{prev['y']:.1f}) after=({now['x']:.1f},{now['y']:.1f})"
            )
    hover = browser.shot(f"qa_{label}_stacks_action_hover.png")
    for name in ("Stop", "Restart", "Pull"):
        btn = before[name]
        box = (int(btn["x"]), int(btn["y"]), int(btn["x"] + btn["w"]), int(btn["y"] + btn["h"]))
        moved = pane_change_ratio(rest, hover, box)
        if moved > 0.08:
            raise AssertionError(f"{label} hovering Start changed the {name} button pixels: {moved:.3f}")
    tip_box = (
        max(0, int(start["x"] - 12)),
        int(start["y"] + start["h"] + 2),
        int(before["Pull"]["x"] + before["Pull"]["w"] + 12),
        int(start["y"] + start["h"] + 40),
    )
    tip_change = pane_change_ratio(rest, hover, tip_box)
    if tip_change < 0.02:
        raise AssertionError(f"{label} hovering Start did not show a floating tooltip below the action row: {tip_change:.4f}")
    browser.ws.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 40, "y": 40})
    time.sleep(0.2)


def exercise_stack_actions(browser: Browser, port: int, label: str, fixture: bool) -> None:
    browser.click_name("Stacks")
    jelly = "Jellyfin" if "Jellyfin" in browser.names() else ""
    if not jelly:
        raise AssertionError(f"{label} stacks missing Jellyfin; have {browser.names()[:40]}")
    browser.click_name("Jellyfin")
    time.sleep(0.4)
    stack_id = "sb-jellyfin" if fixture else "jellyfin"
    stopped = {"stopped", "exited"}
    install_action_spy(browser)
    assert_stack_action_icons(browser, label)
    assert_stack_action_state(
        browser, f"{label} running",
        {"Stop", "Restart", "Pull"}, {"Start"},
        f"qa_{label}_stacks_actions_running.png",
        f"qa_{label}_stacks_actions_running_crop.png",
    )
    browser.eval("window.__pulseActionLog = []")
    start_btn = stack_action_flags(browser)["Start"]
    browser.eval(
        f"""(() => {{
          const nodes = [...document.querySelectorAll('#access button, #access-overlay button')];
          const el = nodes.find(n => ((n.getAttribute('aria-label') || '').trim() === 'Start'));
          if (el) el.click();
          return !!el;
        }})()"""
    )
    time.sleep(0.6)
    started = [row for row in action_spy_log(browser) if '"start"' in str(row.get("body") or "")]
    if started:
        raise AssertionError(f"{label} disabled Start still invoked /start: {started} start={start_btn}")
    state = str(stack_by_id(port, stack_id).get("state") or "")
    if state != "running":
        raise AssertionError(f"{label} clicking disabled Start changed Jellyfin state: {state}")

    browser.click_name("Stop")
    time.sleep(0.8)
    browser.shot(f"qa_{label}_toast_stop.png")
    dismiss_success_toast(browser, "Stop")
    state = str(stack_by_id(port, stack_id).get("state") or "")
    if state not in stopped:
        raise AssertionError(f"{label} Stop did not transition Jellyfin to stopped: {state}")
    assert_stack_action_state(
        browser, f"{label} stopped",
        {"Start", "Pull"}, {"Stop", "Restart"},
        f"qa_{label}_stacks_actions_stopped.png",
        f"qa_{label}_stacks_actions_stopped_crop.png",
    )

    browser.click_name("Start")
    time.sleep(0.8)
    dismiss_success_toast(browser, "Start")
    state = str(stack_by_id(port, stack_id).get("state") or "")
    if state != "running":
        raise AssertionError(f"{label} Start did not transition Jellyfin to running: {state}")
    assert_stack_action_state(
        browser, f"{label} restarted-to-running",
        {"Stop", "Restart", "Pull"}, {"Start"},
        f"qa_{label}_stacks_actions_running_again.png",
        f"qa_{label}_stacks_actions_running_again_crop.png",
    )

    browser.click_name("Restart")
    time.sleep(0.8)
    dismiss_success_toast(browser, "Restart")
    state = str(stack_by_id(port, stack_id).get("state") or "")
    if state != "running":
        raise AssertionError(f"{label} Restart did not leave Jellyfin running: {state}")

    browser.click_name("Pull")
    time.sleep(0.8)
    browser.shot(f"qa_{label}_toast.png")
    state = str(stack_by_id(port, stack_id).get("state") or "")
    if state != "running":
        raise AssertionError(f"{label} Pull changed Jellyfin state unexpectedly: {state}")
    assert_success_toast_auto_dismiss(browser, "Pull")
    state = str(stack_by_id(port, stack_id).get("state") or "")
    if state != "running":
        raise AssertionError(f"{label} Pull left Jellyfin in {state} after the Success toast auto-dismissed")


def exercise_stack_action_failure(browser: Browser, port: int, label: str, fixture: bool) -> None:
    browser.click_name("Stacks")
    time.sleep(0.4)
    target = "Deunhealth" if fixture else "FileBrowser"
    stack_id = "sb-deunhealth" if fixture else "filebrowser"
    if target not in browser.names() and not any(n.startswith(target) for n in browser.names()):
        raise AssertionError(f"{label} stacks missing {target}; have {browser.names()[:40]}")
    browser.click_name(target)
    time.sleep(0.4)
    before = str(stack_by_id(port, stack_id).get("state") or "")
    fail_action = "Restart"
    if fixture:
        wait_stack_action_flags(browser, {"Stop", "Pull"}, {"Start", "Restart"}, f"{label} Deunhealth restarting")
        browser.click_name("Stop")
        time.sleep(0.8)
        dismiss_success_toast(browser, "Stop")
        wait_stack_action_flags(browser, {"Start", "Pull"}, {"Stop", "Restart"}, f"{label} Deunhealth stopped")
        fail_action = "Start"
        before = str(stack_by_id(port, stack_id).get("state") or "")
    browser.click_name(fail_action)
    time.sleep(1.0)
    assert_error_panel_open(browser, f"{label} {target} {fail_action}")
    after = str(stack_by_id(port, stack_id).get("state") or "")
    if fixture and after not in {"restarting", before}:
        raise AssertionError(f"{label} failed {fail_action} changed {stack_id} to {after}")
    if not fixture and after != before:
        raise AssertionError(f"{label} failed FileBrowser Restart changed state from {before} to {after}")
    assert_no_clipping(browser)
    err_shot = browser.shot(f"qa_{label}_stacks_error.png")
    assert_error_panel_wrap(err_shot)
    err = error_dismiss_control(browser)
    pane = (
        max(360, int(err["x"] - 520)),
        int(err["y"] + err["h"] + 8),
        int(err["x"] + err["w"] + 16),
        int(err["y"] + err["h"] + 140),
    )
    before_scroll = browser.shot_path(Path(f"/tmp/qa_{label}_error_before.png"))
    browser.wheel_at((pane[0] + pane[2]) / 2, (pane[1] + pane[3]) / 2, 240)
    time.sleep(0.35)
    after_scroll = browser.shot_path(Path(f"/tmp/qa_{label}_error_after.png"))
    moved = pane_change_ratio(before_scroll, after_scroll, pane)
    if moved < 0.02:
        raise AssertionError(f"{label} inline error panel did not scroll; pane change={moved:.4f}")
    time.sleep(4.2)
    assert_error_panel_open(browser, f"{label} {target} {fail_action} after toast timeout")
    err = error_dismiss_control(browser)
    copies = [c for c in browser.visible_labels() if c["name"] == "Copy"]
    if not copies or not err:
        raise AssertionError(f"{label} error panel Copy control missing")
    err_copy = min(copies, key=lambda c: abs(c["y"] - err["y"]))
    browser.grant_clipboard(f"http://127.0.0.1:{port}")
    browser.eval(
        f"""(() => {{
          const nodes = [...document.querySelectorAll('#access button, #access-overlay button')];
          const hits = nodes.filter(el => ((el.getAttribute('aria-label') || el.textContent || '').trim() === 'Copy'));
          const target = hits.find(el => Math.abs(el.getBoundingClientRect().y - {err_copy["y"]}) < 2) || hits[0];
          if (!target) return false;
          target.click();
          return true;
        }})()"""
    )
    time.sleep(1.0)
    copied = browser.read_clipboard()
    needle = "sb-deunhealth" if fixture else "filebrowser"
    if needle not in copied or "already in use" not in copied:
        raise AssertionError(f"{label} error Copy clipboard did not match the action error: {copied[:180]!r}")
    toast = toast_dismiss_control(browser)
    if toast:
        browser.eval(
            f"""(() => {{
              const nodes = [...document.querySelectorAll('#access button, #access-overlay button')];
              const hits = nodes.filter(el => ((el.getAttribute('aria-label') || el.textContent || '').trim() === 'Dismiss'));
              const target = hits.find(el => el.getBoundingClientRect().y >= 700);
              if (!target) return false;
              target.click();
              return true;
            }})()"""
        )
        time.sleep(0.3)
    if toast_dismiss_control(browser):
        raise AssertionError(f"{label} error Copy Success toast stayed open after Dismiss")
    assert_error_panel_open(browser, f"{label} {target} {fail_action} after error Copy")
    assert_card_bottom_inside(browser, f"{label} error panel", reader=True, listing=True)
    err = error_dismiss_control(browser)
    if not err:
        raise AssertionError(f"{label} error panel Dismiss missing after Copy")
    browser.eval(
        f"""(() => {{
          const nodes = [...document.querySelectorAll('#access button, #access-overlay button')];
          const hits = nodes.filter(el => ((el.getAttribute('aria-label') || el.textContent || '').trim() === 'Dismiss'));
          const target = hits.find(el => Math.abs(el.getBoundingClientRect().y - {err["y"]}) < 2) || hits[0];
          if (!target) return false;
          target.click();
          return true;
        }})()"""
    )
    time.sleep(0.4)
    if error_dismiss_control(browser) or "Dismiss" in browser.names():
        raise AssertionError(f"{label} Dismiss did not clear the inline Stacks error panel")


def control_named(browser: Browser, name: str) -> dict | None:
    return next((c for c in browser.controls() if c["name"] == name and c["h"] > 0), None)


def input_value(browser: Browser, placeholder: str) -> str:
    return str(browser.eval(
        f"""(() => {{
          const el = [...document.querySelectorAll('input')].find(i => (i.placeholder || i.getAttribute('aria-label') || '') === {json.dumps(placeholder)});
          return el ? el.value : '';
        }})()"""
    ) or "")


def click_control_mouse(browser: Browser, name: str) -> dict:
    ctrl = control_named(browser, name)
    if not ctrl:
        raise AssertionError(f"cannot click missing control {name!r}")
    x = ctrl["x"] + ctrl["w"] / 2
    y = ctrl["y"] + ctrl["h"] / 2
    browser.ws.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    browser.ws.call("Input.dispatchMouseEvent", {
        "type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1,
    })
    browser.ws.call("Input.dispatchMouseEvent", {
        "type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1,
    })
    time.sleep(0.45)
    return ctrl


def hover_control(browser: Browser, name: str) -> dict:
    ctrl = control_named(browser, name)
    if not ctrl:
        raise AssertionError(f"cannot hover missing control {name!r}")
    browser.ws.call("Input.dispatchMouseEvent", {
        "type": "mouseMoved",
        "x": ctrl["x"] + ctrl["w"] / 2,
        "y": ctrl["y"] + ctrl["h"] / 2,
    })
    time.sleep(0.25)
    return ctrl


def assert_button_room(browser: Browser, name: str, min_w: float) -> dict:
    ctrl = control_named(browser, name)
    if not ctrl:
        raise AssertionError(f"missing button {name!r}")
    if ctrl["w"] + 0.5 < min_w:
        raise AssertionError(f"{name!r} is too narrow for its label and padding: w={ctrl['w']:.1f} min={min_w}")
    return ctrl


def control_inside(browser: Browser, name: str, card: dict) -> dict | None:
    hits = [
        c for c in browser.controls()
        if c["name"] == name and c["h"] > 0
        and c["x"] >= card["x"] - 2
        and c["y"] >= card["y"] - 2
        and c["x"] + c["w"] <= card["x"] + card["w"] + 2
        and c["y"] + c["h"] <= card["y"] + card["h"] + 2
    ]
    return hits[0] if hits else None


def reveal_catalog_card(browser: Browser, name: str) -> dict:
    browser.wheel_at(820, 480, -2400)
    time.sleep(0.2)
    for _ in range(28):
        hit = next((c for c in browser.visible_labels() if c["name"] == name and c["h"] > 40), None)
        if hit:
            return hit
        browser.wheel_at(820, 480, 420)
        time.sleep(0.15)
    available = sorted({c["name"] for c in browser.controls() if c["name"]})
    raise AssertionError(f"catalog never revealed card {name!r}; have {available[:50]}")


def catalog_card_expanded(browser: Browser) -> bool:
    names = set(browser.names())
    return "Collapse" in names and "Homepage" in names and "GitHub" in names


def assert_no_catalog_modal(browser: Browser, label: str) -> None:
    names = set(browser.names())
    if "Close catalog details" in names:
        raise AssertionError(f"{label} catalog still exposes a detail modal control; have {sorted(names)[:50]}")
    overlay = browser.eval("document.querySelectorAll('#access-overlay button').length") or 0
    if int(overlay) > 0 and catalog_card_expanded(browser):
        overlay_names = browser.eval(
            """(() => [...document.querySelectorAll('#access-overlay button')].map(el => (el.getAttribute('aria-label') || el.textContent || '').trim()))()"""
        ) or []
        if any(name in {"Close catalog details", "Close", "Homepage", "GitHub"} for name in overlay_names):
            raise AssertionError(f"{label} catalog detail rendered in an overlay: {overlay_names}")


def exercise_catalog_detail(browser: Browser, port: int, label: str) -> None:
    catalog = http_json(f"http://127.0.0.1:{port}/api/catalog")
    plex = next((app for app in (catalog.get("apps") or []) if app.get("id") == "plex"), None)
    if not plex:
        raise AssertionError(f"{label} /api/catalog missing plex")
    if plex.get("homepage") != "https://www.plex.tv/" or plex.get("github") != "https://github.com/plexinc/pms-docker":
        raise AssertionError(f"{label} plex catalog links are wrong: {plex.get('homepage')} {plex.get('github')}")
    if not plex.get("description") or not plex.get("image"):
        raise AssertionError(f"{label} plex catalog metadata missing description or image")

    browser.type_search("Search catalog", "plex")
    if "Select Plex" not in browser.names() or "Plex" not in browser.names() or "Info" not in browser.names():
        raise AssertionError(f"{label} catalog search did not expose Plex details; have {sorted(set(browser.names()))[:40]}")
    if catalog_card_expanded(browser):
        raise AssertionError(f"{label} catalog card was expanded before the card was clicked")
    assert_no_catalog_modal(browser, f"{label} catalog compact")
    compact_card = max(
        (c for c in browser.controls() if c["name"] == "Plex" and c["h"] > 40),
        key=lambda c: c["h"],
        default=None,
    )
    if not compact_card:
        raise AssertionError(f"{label} compact Plex card control missing")
    compact_shot = browser.shot(f"qa_{label}_catalog_compact.png")
    assert_logo_colors(compact_shot, f"{label} catalog compact")

    browser.click_name("Select Plex")
    time.sleep(0.25)
    if catalog_card_expanded(browser):
        raise AssertionError(f"{label} clicking the Plex install checkbox expanded the card")
    if "Install (1)" not in browser.names():
        raise AssertionError(f"{label} checkbox click did not select Plex; have {sorted(set(browser.names()))[:40]}")
    browser.click_name("Select Plex")
    time.sleep(0.25)
    if "Install (1)" in browser.names():
        raise AssertionError(f"{label} second checkbox click did not clear the Plex selection")

    browser.click_name("Plex")
    time.sleep(0.55)
    if not catalog_card_expanded(browser):
        raise AssertionError(f"{label} clicking the Plex card did not expand it inline; have {sorted(set(browser.names()))[:50]}")
    assert_no_catalog_modal(browser, f"{label} catalog expanded")
    painted = surface_text(browser)
    image = str(plex.get("image") or "")
    image_tag = image.split("@", 1)[0]
    for needle in (
        str(plex.get("description")),
        image_tag,
        "Port",
        "Stack",
    ):
        if needle and needle not in painted:
            raise AssertionError(f"{label} expanded catalog card missing {needle!r}; painted={painted[:500]!r}")
    if "https://www.plex.tv/" in painted or "https://github.com/plexinc/pms-docker" in painted:
        raise AssertionError(f"{label} expanded catalog card still prints raw link URLs; painted={painted[:500]!r}")
    image_at = painted.find("Image")
    image_field = painted[image_at + 5:] if image_at >= 0 else ""
    if image_tag and not image_field.startswith(image_tag):
        raise AssertionError(f"{label} expanded catalog card image line is not the tag {image_tag!r}; painted={painted[:500]!r}")
    if image and image != image_tag and image_field.startswith(image):
        raise AssertionError(f"{label} expanded catalog card still wraps the full image digest; painted={painted[:500]!r}")
    expanded_names = set(browser.names())
    for needed in ("Homepage", "GitHub", "Select", "Install", "Collapse"):
        if needed not in expanded_names:
            raise AssertionError(f"{label} expanded catalog card missing {needed!r}; have {sorted(expanded_names)[:50]}")
    if "sparkbox" in painted.lower() or any("sparkbox" in name.lower() for name in expanded_names):
        raise AssertionError(f"{label} expanded catalog card still shows a SparkBox label")
    for name, min_w in (("Homepage", 112), ("GitHub", 96), ("Collapse", 96), ("Select", 86), ("Install", 92)):
        assert_button_room(browser, name, min_w)
    expanded_card = max(
        (c for c in browser.controls() if c["name"] == "Plex" and c["h"] > 40),
        key=lambda c: c["h"],
        default=None,
    )
    if not expanded_card or expanded_card["h"] < compact_card["h"] + 40:
        raise AssertionError(f"{label} expanded Plex card did not grow: compact={compact_card} expanded={expanded_card}")
    if expanded_card["w"] < compact_card["w"] + 40:
        raise AssertionError(f"{label} expanded Plex card did not span wider than the compact card: compact={compact_card} expanded={expanded_card}")
    if expanded_card["w"] > compact_card["w"] * 2.4:
        raise AssertionError(f"{label} expanded Plex card spanned too wide for a 2-column panel: compact={compact_card} expanded={expanded_card}")
    collapses = [
        c for c in browser.controls()
        if c["name"] == "Collapse" and c["h"] > 0
        and c["x"] >= expanded_card["x"] - 2
        and c["y"] >= expanded_card["y"] - 2
        and c["x"] + c["w"] <= expanded_card["x"] + expanded_card["w"] + 2
        and c["y"] + c["h"] <= expanded_card["y"] + expanded_card["h"] + 2
    ]
    if len(collapses) != 1:
        raise AssertionError(f"{label} expanded catalog card should have one Collapse control, found {len(collapses)}")
    bottoms = []
    for name in ("Homepage", "GitHub", "Select", "Install", "Collapse"):
        ctrl = control_inside(browser, name, expanded_card)
        if not ctrl:
            raise AssertionError(f"{label} {name} is missing or overflowed the expanded card: card={expanded_card}")
        bottoms.append(ctrl["y"] + ctrl["h"])
    trailing = expanded_card["y"] + expanded_card["h"] - max(bottoms)
    if trailing > 24:
        raise AssertionError(f"{label} expanded catalog card leaves {trailing:.1f}px below the action row")
    detail_shot = browser.shot(f"qa_{label}_catalog_detail.png")
    assert_logo_colors(detail_shot, f"{label} catalog detail")
    assert_no_page_overflow(browser, f"{label} catalog detail")
    assert_no_clipping(browser)

    browser.eval(
        """(() => {
          window.__pulseOpened = [];
          window.open = (url, target, features) => {
            window.__pulseOpened.push({url: String(url || ''), target: String(target || ''), features: String(features || '')});
            return { opener: null, closed: false, close() {} };
          };
          return true;
        })()"""
    )
    browser.click_name("Homepage")
    browser.click_name("GitHub")
    opened = browser.eval("window.__pulseOpened || []") or []
    urls = [str(item.get("url")) for item in opened]
    if "https://www.plex.tv/" not in urls or "https://github.com/plexinc/pms-docker" not in urls:
        raise AssertionError(f"{label} expanded catalog links did not open homepage and GitHub: {opened}")
    for item in opened:
        features = str(item.get("features") or "")
        if item.get("target") != "_blank" or "noopener" not in features or "noreferrer" not in features:
            raise AssertionError(f"{label} catalog link was not opened with noopener noreferrer: {item}")

    browser.click_name("Select")
    time.sleep(0.3)
    if "Selected" not in browser.names():
        raise AssertionError(f"{label} expanded Select did not switch to Selected; have {sorted(set(browser.names()))[:40]}")
    browser.click_name("Collapse")
    time.sleep(0.55)
    if catalog_card_expanded(browser):
        raise AssertionError(f"{label} Collapse did not shrink the catalog card")
    if "Install (1)" not in browser.names():
        raise AssertionError(f"{label} expanded Select did not mark Plex for install; have {sorted(set(browser.names()))[:40]}")
    browser.click_name("Plex")
    time.sleep(0.45)
    if "Selected" not in browser.names():
        raise AssertionError(f"{label} re-expanded Plex card did not keep the Selected toggle")
    browser.click_name("Selected")
    time.sleep(0.3)
    browser.click_name("Plex")
    time.sleep(0.45)
    if catalog_card_expanded(browser):
        raise AssertionError(f"{label} clicking the expanded Plex header did not collapse the card")
    if "Install (1)" in browser.names():
        raise AssertionError(f"{label} expanded Selected did not clear the Plex selection")

    browser.click_name("Plex")
    time.sleep(0.45)
    if not catalog_card_expanded(browser):
        raise AssertionError(f"{label} Plex card did not re-expand for Escape")
    blur_focus(browser)
    browser.ws.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
    browser.ws.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
    time.sleep(0.45)
    if catalog_card_expanded(browser):
        raise AssertionError(f"{label} Escape did not collapse the catalog card")

    browser.type_search("Search catalog", "")
    time.sleep(0.35)
    reveal_catalog_card(browser, "Plex")
    browser.click_name("Plex")
    time.sleep(0.45)
    if not catalog_card_expanded(browser):
        raise AssertionError(f"{label} Plex card did not expand before switching cards")
    reveal_catalog_card(browser, "Jellyfin")
    browser.click_name("Jellyfin")
    time.sleep(0.55)
    if not catalog_card_expanded(browser):
        raise AssertionError(f"{label} clicking Jellyfin did not expand that card")
    jelly = surface_text(browser)
    if "Jellyfin" not in jelly or "Collapse" not in browser.names():
        raise AssertionError(f"{label} switching cards did not reveal Jellyfin details")
    if "https://www.plex.tv/" in jelly:
        raise AssertionError(f"{label} switching to Jellyfin left the Plex details expanded")
    browser.click_name("Collapse")
    time.sleep(0.45)
    if catalog_card_expanded(browser):
        raise AssertionError(f"{label} Collapse did not shrink the Jellyfin card")
    browser.shot(f"qa_{label}_catalog_collapsed.png")

    catalog = http_json(f"http://127.0.0.1:{port}/api/catalog")
    long_app = next((app for app in (catalog.get("apps") or []) if app.get("id") == "fileshare"), None)
    if not long_app or len(str(long_app.get("description") or "")) < 60:
        raise AssertionError(f"{label} catalog is missing the long-description Network folder module")
    browser.type_search("Search catalog", "fileshare")
    time.sleep(0.35)
    if "Network folder" not in browser.names():
        raise AssertionError(f"{label} catalog search did not expose Network folder")
    browser.click_name("Network folder")
    time.sleep(0.55)
    if not catalog_card_expanded(browser):
        raise AssertionError(f"{label} Network folder card did not expand")
    long_painted = surface_text(browser)
    if str(long_app.get("description")) not in long_painted:
        raise AssertionError(f"{label} expanded Network folder card clipped its description; painted={long_painted[:500]!r}")
    long_card = max(
        (c for c in browser.controls() if c["name"] == "Network folder" and c["h"] > 40),
        key=lambda c: c["h"],
        default=None,
    )
    if not long_card:
        raise AssertionError(f"{label} expanded Network folder card missing")
    long_bottoms = [
        c["y"] + c["h"]
        for c in browser.controls()
        if c["name"] in {"Homepage", "GitHub", "Select", "Install", "Collapse", "Installed"} and c["h"] > 0
        and c["x"] >= long_card["x"] - 2 and c["y"] >= long_card["y"] - 2
        and c["x"] + c["w"] <= long_card["x"] + long_card["w"] + 2
        and c["y"] + c["h"] <= long_card["y"] + long_card["h"] + 2
    ]
    if not long_bottoms or long_card["y"] + long_card["h"] - max(long_bottoms) > 24:
        raise AssertionError(f"{label} expanded Network folder card does not fit its content: card={long_card} bottoms={long_bottoms}")
    browser.shot(f"qa_{label}_catalog_detail_long.png")
    browser.click_name("Collapse")
    time.sleep(0.45)
    browser.type_search("Search catalog", "")


def catalog_named_card(browser: Browser, name: str) -> dict | None:
    return max(
        (c for c in browser.controls() if c["name"] == name and c["h"] > 40),
        key=lambda c: c["h"],
        default=None,
    )


def exercise_catalog_layout(browser: Browser, port: int, label: str) -> None:
    browser.type_search("Search catalog", "")
    time.sleep(0.3)
    browser.set_viewport(1400, 900, False)
    browser.click_name("Catalog")
    time.sleep(0.6)
    painted = surface_text(browser)
    for needle in (
        "Request manager for the media stack",
        "Web file manager for /mnt/media",
        "The Minecraft your kids play",
    ):
        if needle not in painted:
            raise AssertionError(f"{label} compact catalog cards clipped {needle!r}; painted={painted[:600]!r}")
    for title in ("Minecraft Bedrock Server", "Changedetection.io", "Cloudflare Tunnel"):
        reveal_catalog_card(browser, title)
        titled = surface_text(browser)
        if title not in titled:
            raise AssertionError(f"{label} compact catalog title clipped {title!r}; painted={titled[:600]!r}")
    browser.wheel_at(820, 480, -2400)
    time.sleep(0.2)
    seerr = catalog_named_card(browser, "Seerr")
    if not seerr or seerr["h"] < 84:
        raise AssertionError(f"{label} compact Seerr card is too short for its description: {seerr}")
    install_ys = sorted({round(c["y"]) for c in browser.controls() if c["name"] == "Install" and c["h"] > 0})
    info_ys = sorted({round(c["y"]) for c in browser.controls() if c["name"] == "Info" and c["h"] > 0})
    if len(install_ys) >= 2:
        row_installs = [c for c in browser.controls() if c["name"] == "Install" and c["h"] >= 25]
        by_row: dict[int, list[float]] = {}
        for btn in row_installs:
            key = int(round(btn["y"] / 12.0) * 12)
            by_row.setdefault(key, []).append(btn["y"])
        for key, ys in by_row.items():
            if len(ys) >= 2 and max(ys) - min(ys) > 2:
                raise AssertionError(f"{label} Install buttons in a catalog row are misaligned: {ys}")
    if len(info_ys) >= 2:
        row_infos = [c for c in browser.controls() if c["name"] == "Info" and c["h"] >= 25]
        by_row = {}
        for btn in row_infos:
            key = int(round(btn["y"] / 12.0) * 12)
            by_row.setdefault(key, []).append(btn["y"])
        for key, ys in by_row.items():
            if len(ys) >= 2 and max(ys) - min(ys) > 2:
                raise AssertionError(f"{label} Info buttons in a catalog row are misaligned: {ys}")
    browser.shot(f"qa_{label}_catalog_1400_collapsed.png")

    reveal_catalog_card(browser, "BentoPDF")
    compact_bento = catalog_named_card(browser, "BentoPDF")
    browser.click_name("BentoPDF")
    time.sleep(0.6)
    if not catalog_card_expanded(browser):
        raise AssertionError(f"{label} BentoPDF card did not expand for the wrap screenshot")
    expanded = catalog_named_card(browser, "BentoPDF")
    if not compact_bento or not expanded:
        raise AssertionError(f"{label} BentoPDF card missing during wrap check")
    if expanded["w"] < compact_bento["w"] * 1.6 or expanded["w"] > compact_bento["w"] * 2.4:
        raise AssertionError(f"{label} expanded BentoPDF card is not about two columns wide: compact={compact_bento} expanded={expanded}")
    neighbors = [
        c for c in browser.controls()
        if c["h"] > 40 and c["name"] not in {"BentoPDF", "Collapse", "Homepage", "GitHub", "Select", "Install", "Info", "Installed"}
        and abs(c["y"] - expanded["y"]) <= 16
        and (c["x"] + c["w"] <= expanded["x"] + 8 or c["x"] >= expanded["x"] + expanded["w"] - 8)
    ]
    if len(neighbors) < 1:
        raise AssertionError(f"{label} expanded BentoPDF card has no neighboring cards on its row: expanded={expanded}")
    for neighbor in neighbors:
        if abs(neighbor["h"] - expanded["h"]) > 6:
            raise AssertionError(
                f"{label} neighbor card did not stretch to the expanded row height: neighbor={neighbor} expanded={expanded}"
            )
        if abs((neighbor["y"] + neighbor["h"]) - (expanded["y"] + expanded["h"])) > 6:
            raise AssertionError(
                f"{label} neighbor card bottom does not line up with the expanded card: neighbor={neighbor} expanded={expanded}"
            )
    browser.shot(f"qa_{label}_catalog_1400_expanded.png")
    browser.click_name("Collapse")
    time.sleep(0.45)

    browser.set_viewport(800, 900, False)
    browser.goto(f"http://127.0.0.1:{port}/")
    browser.click_name("Catalog")
    time.sleep(0.6)
    painted_800 = surface_text(browser)
    if "Web file manager for /mnt/media" not in painted_800:
        raise AssertionError(f"{label} narrow catalog cards clipped FileBrowser description; painted={painted_800[:600]!r}")
    browser.shot(f"qa_{label}_catalog_800_collapsed.png")
    reveal_catalog_card(browser, "Pi-hole")
    browser.click_name("Pi-hole")
    time.sleep(0.6)
    if "Collapse" not in browser.names():
        raise AssertionError(f"{label} narrow Pi-hole card did not expand")
    pihole_painted = surface_text(browser)
    if "pihole/pihole:latest" not in pihole_painted:
        raise AssertionError(f"{label} expanded Pi-hole card missing image pihole/pihole:latest; painted={pihole_painted[:600]!r}")
    browser.shot(f"qa_{label}_catalog_800_expanded.png")
    if "Collapse" in browser.names():
        browser.click_name("Collapse")
        time.sleep(0.4)
    browser.set_viewport(1440, 900, False)
    browser.goto(f"http://127.0.0.1:{port}/")
    browser.click_name("Catalog")
    time.sleep(0.5)


def exercise_mobile_grids(browser: Browser, port: int, label: str) -> None:
    browser.set_viewport(390, 844, True)
    browser.goto(f"http://127.0.0.1:{port}/")
    browser.click_name("Launcher")
    time.sleep(0.6)
    assert_launcher_rows(browser, mobile=True)
    assert_no_page_overflow(browser, f"{label} mobile launcher")
    browser.shot(f"qa_{label}_launcher_mobile.png")
    browser.click_name("Catalog")
    time.sleep(0.6)
    assert_card_grid(browser, f"{label} mobile catalog", {"Info"}, 2, True)
    assert_no_page_overflow(browser, f"{label} mobile catalog")
    browser.shot(f"qa_{label}_catalog_mobile.png")
    browser.type_search("Search catalog", "plex")
    if "Plex" not in browser.names():
        raise AssertionError(f"{label} mobile catalog search did not expose Plex details")
    browser.click_name("Plex")
    deadline = time.time() + 2.5
    while time.time() < deadline and not (
        catalog_card_expanded(browser) and "Select" in browser.names() and "Install" in browser.names()
    ):
        time.sleep(0.15)
    if not catalog_card_expanded(browser):
        raise AssertionError(f"{label} mobile catalog card did not expand inline")
    assert_no_catalog_modal(browser, f"{label} mobile catalog expanded")
    mobile_painted = surface_text(browser)
    if "sparkbox" in mobile_painted.lower() or any("sparkbox" in name.lower() for name in browser.names()):
        raise AssertionError(f"{label} mobile expanded catalog card still shows a SparkBox label")
    mobile_card = max(
        (c for c in browser.controls() if c["name"] == "Plex" and c["h"] > 40),
        key=lambda c: c["h"],
        default=None,
    )
    if not mobile_card:
        raise AssertionError(f"{label} mobile expanded Plex card missing")
    needed = ["Homepage", "GitHub", "Collapse"]
    installed = "Installed" in surface_text(browser) and "Select" not in browser.names()
    if not installed:
        needed.extend(["Select", "Install"])
    settle_deadline = time.time() + 2.0
    missing = ""
    while time.time() < settle_deadline:
        missing = next((name for name in needed if not control_inside(browser, name, mobile_card)), "")
        if not missing:
            break
        time.sleep(0.15)
        mobile_card = max(
            (c for c in browser.controls() if c["name"] == "Plex" and c["h"] > 40),
            key=lambda c: c["h"],
            default=mobile_card,
        )
    if missing:
        raise AssertionError(f"{label} mobile expanded catalog card missing {missing} inside the card: {mobile_card}")
    if installed and "Installed" not in surface_text(browser):
        raise AssertionError(f"{label} mobile expanded installed card did not show Installed")
    browser.shot(f"qa_{label}_catalog_detail_mobile.png")
    browser.click_name("Collapse")
    time.sleep(0.45)
    if catalog_card_expanded(browser):
        raise AssertionError(f"{label} mobile catalog card did not collapse")
    browser.set_viewport(1440, 900, False)


def catalog_shown_label(browser: Browser) -> str:
    for name in access_labels(browser) + browser.names():
        if name == "1 module" or (name.endswith(" modules") and name[:-8].isdigit()):
            return name
    raise AssertionError(f"catalog list header missing module count; have {access_labels(browser)[:40]}")


def focused_placeholder(browser: Browser) -> str:
    return str(browser.eval(
        """(() => {
          const el = document.activeElement;
          if (!el) return '';
          return (el.placeholder || el.getAttribute('aria-label') || '').trim();
        })()"""
    ) or "")


def press_escape(browser: Browser) -> None:
    browser.ws.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
    browser.ws.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
    time.sleep(0.45)


def exercise_search_clear(
    browser: Browser,
    label: str,
    page: str,
    nav: str,
    placeholder: str,
    query: str,
    count_of,
    visible_after_clear: str,
    hidden_when_typed: str,
) -> None:
    browser.click_name(nav)
    time.sleep(0.6)
    browser.type_search(placeholder, "")
    time.sleep(0.25)
    if "Clear search" in browser.names():
        raise AssertionError(f"{label} {page} showed Clear search on an empty field")
    before = count_of(browser)
    browser.type_search(placeholder, query)
    time.sleep(0.3)
    typed = count_of(browser)
    if typed == before:
        raise AssertionError(f"{label} {page} search count did not change after typing {query!r}: {before!r}")
    names = set(browser.names())
    if hidden_when_typed in names:
        raise AssertionError(f"{label} {page} search still showed {hidden_when_typed!r} after typing {query!r}")
    if "Clear search" not in names:
        raise AssertionError(f"{label} {page} missing Clear search after typing; have {sorted(names)[:50]}")
    clear = control_named(browser, "Clear search")
    field = control_named(browser, placeholder)
    if not clear or not field:
        raise AssertionError(f"{label} {page} search field or Clear search control missing: field={field} clear={clear}")
    if clear["x"] < field["x"] + field["w"] - 36 or clear["x"] + clear["w"] > field["x"] + field["w"] + 2:
        raise AssertionError(f"{label} {page} Clear search is not on the right edge inside the input: field={field} clear={clear}")
    if abs((clear["y"] + clear["h"] / 2) - (field["y"] + field["h"] / 2)) > 6:
        raise AssertionError(f"{label} {page} Clear search is not vertically inside the input: field={field} clear={clear}")
    pad_right = browser.eval(
        f"""(() => {{
          const el = [...document.querySelectorAll('input')].find(i => (i.placeholder || '') === {json.dumps(placeholder)});
          return el ? getComputedStyle(el).paddingRight : '';
        }})()"""
    )
    if pad_right != "32px":
        raise AssertionError(f"{label} {page} typed search paddingRight is {pad_right!r}, expected 32px")
    browser.shot(f"qa_{label}_{page}_search_typed.png")
    click_control_mouse(browser, "Clear search")
    if input_value(browser, placeholder) != "":
        raise AssertionError(f"{label} {page} Clear search left query {input_value(browser, placeholder)!r}")
    after = count_of(browser)
    if after != before:
        raise AssertionError(f"{label} {page} Clear search did not restore the full list: before={before!r} after={after!r}")
    if visible_after_clear not in set(browser.names()):
        raise AssertionError(f"{label} {page} Clear search did not restore {visible_after_clear!r}")
    if focused_placeholder(browser) != placeholder:
        raise AssertionError(f"{label} {page} Clear search did not return focus to the field; focused={focused_placeholder(browser)!r}")
    if "Clear search" in browser.names():
        raise AssertionError(f"{label} {page} Clear search stayed visible after the field was emptied")
    browser.shot(f"qa_{label}_{page}_search_cleared.png")
    browser.type_search(placeholder, query)
    time.sleep(0.25)
    press_escape(browser)
    if input_value(browser, placeholder) != "":
        raise AssertionError(f"{label} {page} Escape did not clear the search query")
    if count_of(browser) != before:
        raise AssertionError(f"{label} {page} Escape did not restore the full list")
    if focused_placeholder(browser) != placeholder:
        raise AssertionError(f"{label} {page} Escape did not keep focus in the search field")


def exercise_catalog(browser: Browser, port: int, label: str) -> None:
    browser.click_name("Catalog")
    time.sleep(0.6)
    exercise_search_clear(
        browser, label, "catalog", "Catalog", "Search catalog", "plex",
        catalog_shown_label, "Jellyfin", "Jellyfin",
    )
    wait_logos(browser, ["jellyfin", "seerr", "sonarr", "radarr"])
    assert_no_page_header(browser, "Catalog")
    assert_no_clipping(browser)
    assert_no_page_overflow(browser, f"{label} Catalog")
    names = browser.names()
    if "Filter by name, description, or category" in " ".join(names):
        raise AssertionError("catalog still shows the redundant helper text")
    if "Filters ▾" not in names:
        raise AssertionError(f"catalog Filters control missing; have {sorted(set(names))[:40]}")
    if "All categories ▾" in names:
        raise AssertionError("catalog still shows the old All categories dropdown")
    if any(n in names for n in ("Choose", "Selected")):
        raise AssertionError("catalog still exposes the old Choose/Selected card actions")
    search = control_named(browser, "Search catalog")
    dropdown = control_named(browser, "Filters ▾")
    install_btn = next((c for c in browser.controls() if c["name"].startswith("Install (") and c["h"] > 0), None)
    clear_btn = control_named(browser, "Clear")
    if not search or not dropdown or not install_btn or not clear_btn:
        raise AssertionError("catalog pinned search, Filters control, or top-right Install/Clear controls missing")
    if abs(search["y"] - dropdown["y"]) > 10:
        raise AssertionError(f"search and Filters control are not on one compact row: {search} {dropdown}")
    if abs(search["y"] - install_btn["y"]) > 10 or abs(search["y"] - clear_btn["y"]) > 10:
        raise AssertionError(f"Install/Clear are not on the catalog top toolbar row: search={search} install={install_btn} clear={clear_btn}")
    if search["y"] > 90:
        raise AssertionError(f"catalog search bar is not pinned near the top: y={search['y']}")
    if install_btn["y"] > 90:
        raise AssertionError(f"batch install control is not pinned on the top toolbar: y={install_btn['y']}")
    if install_btn["x"] <= dropdown["x"] or clear_btn["x"] <= dropdown["x"]:
        raise AssertionError(f"Install/Clear are not right of Search + Filters: dropdown={dropdown} clear={clear_btn} install={install_btn}")
    if clear_btn["x"] >= install_btn["x"]:
        raise AssertionError(f"Clear should sit left of Install on the top toolbar: clear={clear_btn} install={install_btn}")
    if "Select modules to install" in browser.names():
        raise AssertionError("catalog still shows the bottom batch-install bar")
    catalog_shot = browser.shot(f"qa_{label}_catalog.png")
    assert_logo_colors(catalog_shot, f"{label} catalog")
    hover_control(browser, "Jellyfin")
    browser.shot(f"qa_{label}_catalog_card_hover.png")
    browser.ws.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 8, "y": 8})
    time.sleep(0.15)
    list_bottom = assert_pane_bottom_inside(browser, f"{label} Catalog list", "catalogListBottom", floor=56)
    assert_container_bounds(catalog_shot, f"{label} catalog list", 280, 1400, list_bottom)
    select_names = {c["name"] for c in browser.controls() if c["name"].startswith("Select ") and c["h"] > 0}
    assert_card_grid(browser, f"{label} catalog", select_names, 4, False)

    click_filters(browser)
    time.sleep(0.4)
    open_names = browser.names()
    for needed in ("VPN only", "Media", "Downloads", "Clear filters"):
        if needed not in open_names:
            raise AssertionError(f"open catalog Filters popover missing {needed!r}; have {sorted(set(open_names))[:50]}")
    if "Privacy" not in open_names:
        browser.wheel_at(400, 220, 240)
        time.sleep(0.25)
        open_names = browser.names()
    if "Privacy" not in open_names and "Custom" not in open_names:
        raise AssertionError(f"open catalog Filters popover missing catalog categories; have {sorted(set(open_names))[:50]}")
    catalog_filters_shot = browser.shot(f"qa_{label}_catalog_filters.png")
    media_opt = next((c for c in browser.controls() if c["name"] == "Media" and c["h"] > 0), None)
    if media_opt:
        save_filter_checkbox_closeup(catalog_filters_shot, media_opt, f"qa_{label}_catalog_filters_checkboxes.png")
    browser.click_name("Media")
    time.sleep(0.35)
    browser.click_name("Downloads")
    time.sleep(0.35)
    close_filters(browser)
    media_names = set(browser.names())
    if "Select Pi-hole" in media_names:
        raise AssertionError("Media + Downloads catalog filters still showed Pi-hole")
    if "Filters (2) ▾" not in media_names:
        raise AssertionError(f"catalog Filters button did not show the active count; have {sorted(media_names)[:50]}")
    if "Media ×" not in media_names or "Downloads ×" not in media_names:
        raise AssertionError(f"catalog active filter chips missing; have {sorted(media_names)[:50]}")
    browser.shot(f"qa_{label}_catalog_filters_active.png")
    browser.type_search("Search catalog", "plex")
    if "Select Plex" not in browser.names():
        raise AssertionError("Media + Downloads catalog filters did not keep Plex in the catalog list")
    browser.type_search("Search catalog", "")
    time.sleep(0.3)
    browser.click_name("Downloads ×")
    time.sleep(0.35)
    after_chip = set(browser.names())
    if "Downloads ×" in after_chip:
        raise AssertionError("removing the Downloads chip left it on the catalog")
    if "Media ×" not in after_chip:
        raise AssertionError(f"removing Downloads also cleared Media; have {sorted(after_chip)[:50]}")
    if "Select Pi-hole" in after_chip:
        raise AssertionError("Media catalog filter still showed Pi-hole")
    click_filters(browser)
    time.sleep(0.25)
    browser.click_name("Clear filters")
    time.sleep(0.4)
    if "Filters ▾" not in browser.names():
        raise AssertionError("clearing catalog filters did not reset the Filters button")

    exercise_catalog_detail(browser, port, label)

    browser.type_search("Search catalog", "plex")
    if "Select Plex" not in browser.names():
        raise AssertionError("catalog search did not expose Plex for selection")
    browser.click_name("Select Plex")
    browser.type_search("Search catalog", "navidrome")
    if "Select Navidrome" not in browser.names():
        raise AssertionError("catalog search did not expose Navidrome for selection")
    browser.click_name("Select Navidrome")
    browser.type_search("Search catalog", "")
    time.sleep(0.4)
    batch_names = browser.names()
    if "Install (2)" not in batch_names:
        raise AssertionError(f"top toolbar did not show Install (2); have {sorted(set(batch_names))[:40]}")
    if "Clear" not in batch_names:
        raise AssertionError("top toolbar missing Clear")
    if "2 selected" not in batch_names and "2 selected" not in browser.access_labels():
        raise AssertionError(f"top toolbar missing compact selected count; have {sorted(set(batch_names))[:40]}")
    selected_shot = browser.shot(f"qa_{label}_catalog_selected.png")
    assert_logo_colors(selected_shot, f"{label} catalog selected")
    before_search = control_named(browser, "Search catalog")
    before_install = next((c for c in browser.controls() if c["name"] == "Install (2)"), None)
    before_rows = [c for c in browser.controls() if c["name"].startswith("Select ") and c["h"] > 0]
    if not before_search or not before_install or len(before_rows) < 3:
        raise AssertionError("catalog list rows were not ready for the independent scroll check")
    browser.wheel_at(820, 480, 720)
    time.sleep(0.35)
    assert_no_page_overflow(browser, f"{label} Catalog scroll")
    after_search = control_named(browser, "Search catalog")
    after_install = next((c for c in browser.controls() if c["name"] == "Install (2)"), None)
    after_rows = [c for c in browser.controls() if c["name"].startswith("Select ") and c["h"] > 0]
    if not after_search or abs(after_search["y"] - before_search["y"]) > 2:
        raise AssertionError("catalog search bar moved while the module list scrolled")
    if not after_install or abs(after_install["y"] - before_install["y"]) > 2:
        raise AssertionError("catalog top-right Install control moved while the module list scrolled")
    moved = False
    before_map = {c["name"]: c["y"] for c in before_rows}
    for row in after_rows:
        prev = before_map.get(row["name"])
        if prev is not None and abs(row["y"] - prev) > 8:
            moved = True
            break
    if not moved and after_rows and before_rows and after_rows[0]["name"] == before_rows[0]["name"]:
        # The first visible Select control should change or shift after scrolling a long catalog.
        if abs(after_rows[0]["y"] - before_rows[0]["y"]) <= 8 and after_rows[0]["name"] == before_rows[0]["name"]:
            raise AssertionError("catalog module list did not scroll independently of the pinned top toolbar")
    browser.shot(f"qa_{label}_catalog_scrolled.png")

    browser.click_name("Install (2)")
    deadline = time.time() + 8
    stacks = {}
    while time.time() < deadline:
        stacks = http_json(f"http://127.0.0.1:{port}/api/stacks")
        ids = {str(row.get("id", "")) for row in stacks.get("stacks") or []}
        if "plex" in ids and "navidrome" in ids:
            break
        time.sleep(0.3)
    ids = {str(row.get("id", "")) for row in stacks.get("stacks") or []}
    if "plex" not in ids or "navidrome" not in ids:
        raise AssertionError(f"batch install did not add plex and navidrome; stacks={sorted(ids)}")
    deadline = time.time() + 8
    installed_ui = False
    while time.time() < deadline:
        browser.type_search("Search catalog", "plex")
        plex_names = set(browser.names())
        browser.type_search("Search catalog", "navidrome")
        navi_names = set(browser.names())
        if (
            "Installed" in plex_names
            and "Select Plex" not in plex_names
            and "Installed" in navi_names
            and "Select Navidrome" not in navi_names
        ):
            installed_ui = True
            break
        time.sleep(0.4)
    if not installed_ui:
        raise AssertionError(
            "catalog UI did not show Installed for Plex and Navidrome after batch install; "
            f"plex={sorted(set(browser.names()))[:40]}"
        )
    browser.type_search("Search catalog", "plex")
    if "Installed" not in browser.names() or "Select Plex" in browser.names():
        raise AssertionError("catalog UI did not keep Plex in the Installed state")
    browser.type_search("Search catalog", "")
    time.sleep(0.4)
    browser.shot(f"qa_{label}_catalog_installed.png")
    exercise_catalog_layout(browser, port, label)


def app_ui_state(browser: Browser) -> dict:
    state = browser.eval("window.__pulseAppUi ? window.__pulseAppUi() : {}") or {}
    return state if isinstance(state, dict) else {}


def press_enter(browser: Browser) -> None:
    browser.ws.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
    browser.ws.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
    time.sleep(0.4)


def ui_labels(browser: Browser) -> set[str]:
    return set(browser.names()) | set(browser.access_labels())


def input_placeholders(browser: Browser) -> set[str]:
    values = browser.eval(
        """(() => [...document.querySelectorAll('#access input, #access-overlay input')].map(el => (el.getAttribute('aria-label') || el.placeholder || '').trim()).filter(Boolean))()"""
    ) or []
    return {str(v) for v in values}


def hosted_apps(port: int) -> list[dict]:
    payload = http_json(f"http://127.0.0.1:{port}/api/apps")
    apps = payload.get("apps") or []
    if not apps:
        raise AssertionError("/api/apps returned no hosted apps")
    return apps


def assert_apps_bounds(browser: Browser, label: str) -> None:
    assert_no_clipping(browser)
    assert_no_page_overflow(browser, label)
    assert_pane_bottom_inside(browser, label, "appsListBottom")
    assert_pane_bottom_inside(browser, label, "appsPaneBottom")


def wait_app_saved(browser: Browser, label: str, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        labels = ui_labels(browser)
        if "✓ Saved" in labels or app_ui_state(browser).get("save") == "saved":
            return
        time.sleep(0.2)
    raise AssertionError(f"{label} ✓ Saved did not appear: {app_ui_state(browser)} names={sorted(set(browser.names()))[:40]}")


def exercise_apps(browser: Browser, port: int, label: str) -> None:
    hosted = hosted_apps(port)
    slugs = {str(app.get("slug")) for app in hosted}
    if "shelbys-garden" not in slugs or "homelab-status" not in slugs:
        raise AssertionError(f"{label} fixture hosted apps missing: {sorted(slugs)}")
    garden = next(app for app in hosted if app.get("slug") == "shelbys-garden")
    status = next(app for app in hosted if app.get("slug") == "homelab-status")
    if garden.get("mode") != "local" or status.get("mode") != "ci":
        raise AssertionError(f"{label} hosted app modes are wrong: garden={garden.get('mode')} status={status.get('mode')}")
    secret = next((row for row in garden.get("env") or [] if row.get("key") == "GARDEN_ADMIN_TOKEN"), None)
    if not secret or secret.get("value") or not secret.get("sensitive"):
        raise AssertionError(f"{label} sensitive env was not redacted: {secret}")
    if "Bearer" not in str(status.get("ci_snippet") or "") or "/api/apps/homelab-status/deploy" not in str(status.get("webhook_url") or ""):
        raise AssertionError(f"{label} CI webhook/snippet missing: {status}")

    browser.click_name("Apps")
    time.sleep(0.8)
    exercise_search_clear(
        browser, label, "apps", "Apps", "Search hosted apps", "garden",
        lambda b: tuple(sorted(name for name in b.names() if name in {"Shelby's Garden", "Homelab Status API"})),
        "Homelab Status API",
        "Homelab Status API",
    )
    names = ui_labels(browser)
    for needed in ("Apps", "+ New App", "Shelby's Garden", "Homelab Status API", "Config", "Deployments", "Env & Secrets", "Logs"):
        if needed not in names:
            raise AssertionError(f"{label} Apps tab missing {needed!r}; have {sorted(names)[:60]}")
    if garden.get("state") != "Running" or status.get("state") != "Running":
        raise AssertionError(f"{label} fixture hosted apps are not Running: garden={garden.get('state')} status={status.get('state')}")
    browser.type_search("Search hosted apps", "garden")
    time.sleep(0.3)
    if "Shelby's Garden" not in set(browser.names()) or "Homelab Status API" in set(browser.names()):
        raise AssertionError(f"{label} Apps search did not isolate Shelby's Garden; have {sorted(set(browser.names()))[:50]}")
    browser.type_search("Search hosted apps", "")
    time.sleep(0.3)
    browser.click_name("Shelby's Garden")
    time.sleep(0.5)
    browser.click_name("Config")
    time.sleep(0.4)
    local_names = ui_labels(browser)
    local_fields = input_placeholders(browser)
    for needed in ("Bundled / Local Path", "Deploy"):
        if needed not in local_names:
            raise AssertionError(f"{label} local Config missing {needed!r}; have {sorted(local_names)[:60]}")
    if "Deploy Now" in local_names:
        raise AssertionError(f"{label} local Config still shows duplicate Deploy Now")
    for needed in ("Source directory path", "Container port", "Host port", "Health check path", "Persistent data mount"):
        if needed not in local_fields:
            raise AssertionError(f"{label} local Config missing field {needed!r}; have {sorted(local_fields)}")
    assert_apps_bounds(browser, f"{label} Apps Config local")
    local_shot = browser.shot(f"qa_{label}_apps_config_local.png")
    if label == "fixture":
        browser.shot_path(OUT / "apps_config_local.png")
        _ = local_shot

    browser.type_search("Health check path", "/healthz")
    press_enter(browser)
    wait_app_saved(browser, f"{label} local config")
    saved_api = next(app for app in hosted_apps(port) if app.get("slug") == "shelbys-garden")
    if saved_api.get("health_path") != "/healthz":
        raise AssertionError(f"{label} save-on-edit did not persist health path: {saved_api}")
    if not saved_api.get("pending_redeploy"):
        raise AssertionError(f"{label} running app did not mark pending redeploy after config save")
    time.sleep(3.4)
    if app_ui_state(browser).get("save") == "saved":
        raise AssertionError(f"{label} ✓ Saved stayed visible after 3s: {app_ui_state(browser)}")
    pending_api = next(app for app in hosted_apps(port) if app.get("slug") == "shelbys-garden")
    if not pending_api.get("pending_redeploy"):
        raise AssertionError(f"{label} pending-redeploy flag disappeared after ✓ Saved faded: {pending_api}")
    browser.type_search("Health check path", "/health")
    press_enter(browser)
    wait_app_saved(browser, f"{label} local config restore")

    browser.click_name("Deployments")
    time.sleep(0.4)
    deploy_names = ui_labels(browser)
    if "Rollback" not in deploy_names:
        raise AssertionError(f"{label} Deployments missing Rollback; have {sorted(deploy_names)[:60]}")
    garden_now = next(app for app in hosted_apps(port) if app.get("slug") == "shelbys-garden")
    release_ids = {str(rel.get("id")) for rel in garden_now.get("releases") or []}
    if not {"r-001", "r-002", "r-003"} <= release_ids:
        raise AssertionError(f"{label} garden releases missing: {sorted(release_ids)}")
    if not any(rel.get("current") for rel in garden_now.get("releases") or []):
        raise AssertionError(f"{label} garden has no current release")
    if not any(rel.get("rolled_back") for rel in garden_now.get("releases") or []):
        raise AssertionError(f"{label} garden has no rolled-back release")
    assert_apps_bounds(browser, f"{label} Apps Deployments")
    browser.shot(f"qa_{label}_apps_deployments.png")
    if label == "fixture":
        browser.shot_path(OUT / "apps_deployments.png")

    browser.click_name("Env & Secrets")
    time.sleep(0.4)
    env_names = ui_labels(browser)
    env_fields = input_placeholders(browser)
    for needed in ("+ Add variable", "Sensitive"):
        if needed not in env_names:
            raise AssertionError(f"{label} Env & Secrets missing {needed!r}; have {sorted(env_names)[:60]}")
    for needed in ("Value for PORT", "Value for GARDEN_DB_PATH", "Value for GARDEN_SEED_DIR", "Value for GARDEN_ADMIN_TOKEN", "Variable name", "New variable value"):
        if needed not in env_fields:
            raise AssertionError(f"{label} Env & Secrets missing field {needed!r}; have {sorted(env_fields)}")
    assert_apps_bounds(browser, f"{label} Apps Env")
    browser.shot(f"qa_{label}_apps_env.png")
    if label == "fixture":
        browser.shot_path(OUT / "apps_env.png")
    browser.type_search("Variable name", "QA_TMP")
    browser.type_search("New variable value", "qa-secret")
    browser.click_name("+ Add variable")
    wait_app_saved(browser, f"{label} env add")
    added = next(app for app in hosted_apps(port) if app.get("slug") == "shelbys-garden")
    if not any(row.get("key") == "QA_TMP" for row in added.get("env") or []):
        raise AssertionError(f"{label} adding env var did not persist: {added.get('env')}")
    if "Value for QA_TMP" not in input_placeholders(browser):
        raise AssertionError(f"{label} Env list did not show QA_TMP; have {sorted(input_placeholders(browser))}")
    deletes = [c for c in browser.controls() if c["name"] == "Delete" and c["h"] > 0]
    if not deletes:
        raise AssertionError(f"{label} Env delete buttons missing")
    browser.click_name("Delete", nth=len(deletes) - 1)
    time.sleep(0.3)
    confirm_names = ui_labels(browser)
    if "Confirm" not in confirm_names or "Cancel" not in confirm_names:
        raise AssertionError(f"{label} env delete did not open in-place Confirm/Cancel; have {sorted(confirm_names)[:50]}")
    if browser.eval("!!document.querySelector('#access-overlay[aria-modal=\"true\"], [role=\"dialog\"]')"):
        raise AssertionError("env delete opened a modal dialog instead of in-place confirmation")
    browser.click_name("Confirm")
    wait_app_saved(browser, f"{label} env delete")
    removed = next(app for app in hosted_apps(port) if app.get("slug") == "shelbys-garden")
    if any(row.get("key") == "QA_TMP" for row in removed.get("env") or []):
        raise AssertionError(f"{label} env delete did not persist: {removed.get('env')}")

    browser.click_name("Logs")
    time.sleep(0.5)
    log_names = set(browser.names())
    if "Runtime logs" not in log_names or "Last build log" not in log_names or "Copy" not in log_names:
        raise AssertionError(f"{label} Logs tab missing switcher/Copy; have {sorted(log_names)[:50]}")
    runtime = http_json(f"http://127.0.0.1:{port}/api/apps/shelbys-garden/logs?kind=runtime")
    if "garden listening" not in str(runtime.get("logs") or ""):
        raise AssertionError(f"{label} runtime logs missing garden fixture text: {runtime}")
    assert_apps_bounds(browser, f"{label} Apps Logs")
    browser.shot(f"qa_{label}_apps_logs.png")
    if label == "fixture":
        browser.shot_path(OUT / "apps_logs.png")
    browser.click_name("Last build log")
    time.sleep(0.5)
    build = http_json(f"http://127.0.0.1:{port}/api/apps/shelbys-garden/logs?kind=build")
    if "FROM ubuntu:24.04" not in str(build.get("logs") or ""):
        raise AssertionError(f"{label} build logs missing garden fixture text: {build}")
    assert_apps_bounds(browser, f"{label} Apps Logs build")

    before_releases = len(next(app for app in hosted_apps(port) if app.get("slug") == "shelbys-garden").get("releases") or [])
    browser.click_name("Config")
    time.sleep(0.3)
    browser.click_name("Deploy")
    deadline = time.time() + 6
    deployed = None
    while time.time() < deadline:
        deployed = next(app for app in hosted_apps(port) if app.get("slug") == "shelbys-garden")
        if len(deployed.get("releases") or []) > before_releases:
            break
        time.sleep(0.3)
    if not deployed or len(deployed.get("releases") or []) <= before_releases:
        raise AssertionError(f"{label} Deploy did not create a release: {deployed}")
    current = next((rel for rel in deployed.get("releases") or [] if rel.get("current")), None)
    if not current:
        raise AssertionError(f"{label} deploy did not mark a current release: {deployed.get('releases')}")
    browser.click_name("Deployments")
    time.sleep(0.4)
    browser.click_name("Rollback")
    time.sleep(0.3)
    rollback_names = ui_labels(browser)
    if "Confirm" not in rollback_names or "Cancel" not in rollback_names:
        raise AssertionError(f"{label} Rollback did not open in-place confirmation; have {sorted(rollback_names)[:50]}")
    if browser.eval("!!document.querySelector('#access-overlay[aria-modal=\"true\"], [role=\"dialog\"]')"):
        raise AssertionError("Rollback opened a modal dialog instead of in-place confirmation")
    browser.click_name("Confirm")
    deadline = time.time() + 6
    rolled = None
    while time.time() < deadline:
        rolled = next(app for app in hosted_apps(port) if app.get("slug") == "shelbys-garden")
        current_rel = next((rel for rel in rolled.get("releases") or [] if rel.get("current")), None)
        if current_rel and current_rel.get("id") != current.get("id"):
            break
        time.sleep(0.3)
    current_after = next((rel for rel in (rolled or {}).get("releases") or [] if rel.get("current")), None)
    if not current_after or current_after.get("id") == current.get("id"):
        raise AssertionError(f"{label} rollback did not change the current release: {rolled}")

    browser.click_name("Homelab Status API")
    time.sleep(0.5)
    browser.click_name("Config")
    time.sleep(0.4)
    ci_names = ui_labels(browser)
    ci_fields = input_placeholders(browser)
    for needed in ("CI Push Deploy", "Rotate", "Copy"):
        if needed not in ci_names:
            raise AssertionError(f"{label} CI Config missing {needed!r}; have {sorted(ci_names)[:60]}")
    for needed in ("Image reference", "Local build path"):
        if needed not in ci_fields:
            raise AssertionError(f"{label} CI Config missing field {needed!r}; have {sorted(ci_fields)}")
    status_now = next(app for app in hosted_apps(port) if app.get("slug") == "homelab-status")
    if status_now.get("token_masked") != "••••••••":
        raise AssertionError(f"{label} CI token is not masked: {status_now.get('token_masked')}")
    snippet = str(status_now.get("ci_snippet") or "")
    if "Authorization: Bearer" not in snippet:
        raise AssertionError(f"{label} CI snippet missing bearer auth: {snippet}")
    first = snippet.splitlines()[0] if snippet.splitlines() else ""
    if first != first.lstrip() or not first.startswith("curl "):
        raise AssertionError(f"{label} CI snippet first line is not flush-left: {first!r}")
    if toast_dismiss_control(browser):
        browser.click_name("Dismiss")
        time.sleep(0.3)
    assert_apps_bounds(browser, f"{label} Apps Config CI")
    browser.shot(f"qa_{label}_apps_config_ci.png")
    if label == "fixture":
        browser.shot_path(OUT / "apps_config_ci.png")
    for tab in ("Deployments", "Env & Secrets", "Logs"):
        browser.click_name(tab)
        time.sleep(0.4)
        assert_apps_bounds(browser, f"{label} CI {tab}")
    browser.click_name("Config")
    time.sleep(0.3)
    token_before = next(app for app in hosted_apps(port) if app.get("slug") == "homelab-status").get("token")
    browser.click_name("Rotate")
    time.sleep(0.3)
    rotate_names = ui_labels(browser)
    if "Confirm" not in rotate_names or "Cancel" not in rotate_names:
        raise AssertionError(f"{label} Rotate did not open in-place confirmation; have {sorted(rotate_names)[:50]}")
    browser.click_name("Confirm")
    deadline = time.time() + 5
    token_after = token_before
    while time.time() < deadline:
        token_after = next(app for app in hosted_apps(port) if app.get("slug") == "homelab-status").get("token")
        if token_after and token_after != token_before:
            break
        time.sleep(0.25)
    if not token_after or token_after == token_before:
        raise AssertionError(f"{label} rotate token did not change the deploy token")

    browser.click_name("+ New App")
    time.sleep(0.4)
    new_names = ui_labels(browser)
    new_fields = input_placeholders(browser)
    for needed in ("Create app", "Cancel"):
        if needed not in new_names:
            raise AssertionError(f"{label} New App form missing {needed!r}; have {sorted(new_names)[:50]}")
    if "App name" not in new_fields:
        raise AssertionError(f"{label} New App form missing App name field; have {sorted(new_fields)}")
    browser.type_search("App name", "QA Scratch App")
    browser.type_search("Source directory path", "/tmp/pulse-qa-scratch")
    browser.click_name("Create app")
    deadline = time.time() + 6
    created = None
    while time.time() < deadline:
        created = next((app for app in hosted_apps(port) if app.get("slug") == "qa-scratch-app"), None)
        if created:
            break
        time.sleep(0.3)
    if not created:
        raise AssertionError(f"{label} + New App did not create qa-scratch-app: {[app.get('slug') for app in hosted_apps(port)]}")
    time.sleep(0.8)
    if "QA Scratch App" not in ui_labels(browser) and "qa-scratch-app" not in str(app_ui_state(browser)):
        raise AssertionError(f"{label} New App did not appear in the Apps inspector; have {sorted(ui_labels(browser))[:50]}")
    browser.click_name("Delete")
    time.sleep(0.3)
    if "Confirm" not in ui_labels(browser) or "Cancel" not in ui_labels(browser):
        raise AssertionError(f"{label} Delete app did not open in-place confirmation; have {sorted(ui_labels(browser))[:50]}")
    browser.click_name("Cancel")
    time.sleep(0.3)
    if "Confirm" in ui_labels(browser) and "Cancel" in ui_labels(browser) and "Delete" not in ui_labels(browser):
        raise AssertionError(f"{label} Cancel did not dismiss Delete app confirmation")
    browser.click_name("Shelby's Garden")
    time.sleep(0.4)
    assert_apps_bounds(browser, f"{label} Apps after create")


def exercise_updates(browser: "Browser", port: int, label: str) -> None:
    payload = http_json(f"http://127.0.0.1:{port}/api/updates")
    targets = payload.get("targets") or []
    if not targets:
        raise AssertionError(f"{label} /api/updates returned no targets")
    jelly = next((row for row in targets if "jellyfin" in str(row.get("id", "")).lower() or row.get("name") == "Jellyfin"), None)
    if not jelly:
        raise AssertionError(f"{label} updates missing Jellyfin target: {targets}")
    if any(str(row.get("id", "")).startswith("pulse-app-") for row in targets):
        raise AssertionError(f"{label} updates still lists a pulse-app stack target: {targets}")
    garden = next((row for row in targets if row.get("id") == "shelbys-garden"), None)
    if garden and str(garden.get("image_ref") or "") in {"", "shelbys-garden"} and garden.get("kind") == "app":
        # local fixture Garden has no registry image; CI apps must keep the configured ref
        if garden.get("image_ref") == "shelbys-garden":
            raise AssertionError(f"{label} Garden image_ref fell back to the slug: {garden}")
    status = next((row for row in targets if row.get("id") == "homelab-status"), None)
    if status and "homelab-status" not in str(status.get("image_ref") or ""):
        raise AssertionError(f"{label} CI app image_ref is not the configured image: {status}")
    if not jelly.get("current_digest"):
        raise AssertionError(f"{label} Jellyfin update row missing current digest: {jelly}")
    browser.click_name("Updates")
    time.sleep(0.6)
    names = set(browser.names())
    for needed in ("Check now", "Update now", "Updates"):
        if needed not in names:
            raise AssertionError(f"{label} Updates UI missing {needed!r}; have {sorted(names)[:40]}")
    painted = visible_surface_text(browser)
    if "Jellyfin" not in painted:
        raise AssertionError(f"{label} Updates UI missing Jellyfin row: {painted[:240]!r}")
    browser.shot(f"qa_{label}_updates.png")
    browser.click_name("Check now")
    time.sleep(0.8)
    checked = http_json(f"http://127.0.0.1:{port}/api/updates")
    jelly_after = next((row for row in (checked.get("targets") or []) if row.get("id") == jelly.get("id")), None)
    if not jelly_after or not jelly_after.get("remote_digest"):
        raise AssertionError(f"{label} Check now did not fill remote digest: {jelly_after}")
    browser.shot(f"qa_{label}_updates_checked.png")
    browser.click_name("Update now")
    time.sleep(0.8)
    applied = http_json(f"http://127.0.0.1:{port}/api/updates")
    history = applied.get("history") or []
    if not history:
        raise AssertionError(f"{label} Update now did not record history: {applied}")
    browser.shot(f"qa_{label}_updates_history.png")
    browser.click_name("Launcher")
    time.sleep(0.3)


def run_mode(browser: Browser, port: int, label: str, fixture: bool) -> None:
    assert_bundled_icons(port)
    assert_apps_clean(port, fixture)
    stacks = http_json(f"http://127.0.0.1:{port}/api/stacks").get("stacks") or []
    if not stacks:
        raise AssertionError("no stacks")
    for stack in stacks:
        if not stack.get("icon"):
            raise AssertionError(f"stack {stack.get('id')} missing icon")
        for container in stack.get("containers") or []:
            if not container.get("icon"):
                raise AssertionError(f"container {container.get('name')} missing icon")
            if not container.get("name"):
                raise AssertionError(f"container missing docker name: {container}")
            if not container.get("id"):
                raise AssertionError(f"container missing id: {container}")
            if not container.get("image"):
                raise AssertionError(f"container missing image: {container}")
            if not container.get("status"):
                raise AssertionError(f"container missing status: {container}")
            if not container.get("digest"):
                raise AssertionError(f"container missing digest: {container}")
            if not container.get("networks"):
                raise AssertionError(f"container missing networks: {container}")
            if fixture and "sha256:" not in str(container.get("image", "")):
                raise AssertionError(f"fixture container missing digest: {container}")
            if fixture and str(container.get("name", "")).startswith("sb-") and container.get("project") != "media":
                raise AssertionError(f"fixture Media Stack container missing compose project: {container}")

    stats = http_json(f"http://127.0.0.1:{port}/api/system/stats")
    host = str(stats.get("host") or "").strip()
    if not host:
        raise AssertionError(f"{label} /api/system/stats missing runtime hostname")
    if fixture and host != FIXTURE_HOST_NAME:
        raise AssertionError(f"{label} hostname {host!r} != fixture {FIXTURE_HOST_NAME!r}")
    if int(stats.get("mem_total") or 0) <= 0:
        raise AssertionError(f"{label} /api/system/stats missing memory totals")

    browser.goto(f"http://127.0.0.1:{port}/")
    browser.click_name("Launcher")
    time.sleep(0.6)
    if fixture:
        browser.shot("qa_fixture_hostname.png")
    wait_logos(browser, ["jellyfin", "seerr", "qbittorrent"])
    assert_no_page_header(browser, "Launcher")
    assert_no_summary_cards(browser)
    assert_launcher_rows(browser)
    wait_launcher_stats(browser, port, label)
    assert_launcher_rows(browser)
    assert_launcher_list_bounds(browser, label)
    exercise_search_clear(
        browser, label, "launcher", "Launcher", "Search apps", "jelly",
        launcher_shown_label, "qBittorrent", "qBittorrent",
    )
    assert_no_page_overflow(browser, f"{label} launcher live stats")
    assert_no_clipping(browser)
    browser.assert_no_sha_in_a11y()
    names = set(browser.names())
    if "Open" not in names or "Manage" not in names:
        raise AssertionError("launcher rows missing Open/Manage actions")
    if "Inspect" in names:
        raise AssertionError("launcher still shows the old Inspect button")
    overview = launcher_overview(port)
    apps = overview.get("apps") or []
    unhealthy = int(overview.get("unhealthy") or 0)
    health = launcher_health_name(browser)
    expect_health = expected_health_label(unhealthy)
    if health != expect_health:
        raise AssertionError(f"{label} launcher health {health!r} != /api/overview {expect_health!r} (unhealthy={unhealthy})")
    shown = launcher_shown_label(browser)
    expect_shown = expected_shown_label(len(apps))
    if shown != expect_shown:
        raise AssertionError(f"{label} launcher header {shown!r} != {expect_shown!r}")
    if fixture and unhealthy < 1:
        raise AssertionError("fixture /api/overview should report at least one unhealthy app")
    if not fixture and unhealthy != 0:
        raise AssertionError(f"mock /api/overview should be fully healthy, found unhealthy={unhealthy}")
    launcher_shot = browser.shot(f"qa_{label}_launcher.png")
    assert_button_room(browser, "Open", 78)
    assert_button_room(browser, "Manage", 74)
    launcher_card = control_named(browser, "Jellyfin")
    if not launcher_card or launcher_card["w"] < 160 or launcher_card["h"] < 60:
        raise AssertionError(f"{label} launcher card hover target missing: {launcher_card}")
    sibling_before = [(c["name"], round(c["x"], 1), round(c["y"], 1), round(c["w"], 1), round(c["h"], 1)) for c in browser.controls() if c["name"] in {"Open", "Manage"} and c["h"] > 0]
    browser.ws.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 8, "y": 8})
    time.sleep(0.2)
    rest_shot = browser.shot_path(Path(f"/tmp/qa_{label}_launcher_card_rest.png"))
    browser.ws.call("Input.dispatchMouseEvent", {
        "type": "mouseMoved",
        "x": launcher_card["x"] + 28,
        "y": launcher_card["y"] + launcher_card["h"] * 0.55,
    })
    time.sleep(0.3)
    hover_shot = browser.shot(f"qa_{label}_launcher_card_hover.png")
    card_box = (
        int(launcher_card["x"]),
        int(launcher_card["y"]),
        int(launcher_card["x"] + launcher_card["w"]),
        int(launcher_card["y"] + launcher_card["h"]),
    )
    assert_card_hover_changed(rest_shot, hover_shot, card_box, f"{label} launcher card")
    sibling_after = [(c["name"], round(c["x"], 1), round(c["y"], 1), round(c["w"], 1), round(c["h"], 1)) for c in browser.controls() if c["name"] in {"Open", "Manage"} and c["h"] > 0]
    if sibling_before != sibling_after:
        raise AssertionError(f"{label} launcher card hover shifted sibling controls: before={sibling_before[:6]} after={sibling_after[:6]}")
    launcher_painted = surface_text(browser)
    if "sparkbox" in launcher_painted.lower() or any("sparkbox" in name.lower() for name in browser.names()):
        raise AssertionError(f"{label} launcher still shows a SparkBox label")
    browser.type_search("Search apps", "Shelby's Garden")
    time.sleep(0.35)
    if "Shelby's Garden" not in browser.names():
        raise AssertionError(f"{label} launcher search did not expose Shelby's Garden")
    garden_painted = visible_surface_text(browser)
    if "Shelby's Garden" not in garden_painted and "…" not in garden_painted:
        raise AssertionError(f"{label} long launcher name was clipped without an ellipsis; painted={garden_painted[:400]!r}")
    if "Shelby's Gard" in garden_painted and "Shelby's Garden" not in garden_painted and "…" not in garden_painted:
        raise AssertionError(f"{label} long launcher name was hard-truncated; painted={garden_painted[:400]!r}")
    browser.shot(f"qa_{label}_launcher_long_name.png")
    browser.type_search("Search apps", "")
    time.sleep(0.3)
    hover_control(browser, "Open")
    browser.shot(f"qa_{label}_launcher_open_hover.png")
    hover_control(browser, "Manage")
    browser.shot(f"qa_{label}_launcher_manage_hover.png")
    browser.ws.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 8, "y": 8})
    time.sleep(0.15)
    assert_logo_colors(launcher_shot, f"{label} launcher")
    save_launcher_closeup(launcher_shot, f"qa_{label}_launcher_chips.png")
    launch_bottom = float(pulse_layout(browser).get("launchBottom") or 0)
    assert_container_bounds(launcher_shot, f"{label} launcher list", 280, 1400, launch_bottom)

    before_filter = len([c for c in browser.controls() if c["name"] == "Open"])
    trigger = next((c for c in browser.controls() if c["name"].startswith("Filters") and c["h"] > 0), None)
    if not trigger:
        raise AssertionError("launcher Filters trigger missing before open")
    click_filters(browser)
    time.sleep(0.3)
    menu = set(browser.names())
    needed_filters = ["VPN only", "Media", "Downloads", "Photos", "Files", "Clear filters"]
    if fixture:
        needed_filters.extend(["Network", "System"])
    for needed in needed_filters:
        if needed not in menu:
            raise AssertionError(f"launcher Filters dropdown missing {needed!r}; have {sorted(menu)[:50]}")
    present_cats = {canon_category(str(app.get("category") or "")) for app in apps}
    for cat in present_cats:
        label_name = {"media": "Media", "downloads": "Downloads", "photos": "Photos", "files": "Files", "network": "Network", "system": "System", "discovered": "Discovered", "custom-app": "Custom app", "custom": "Custom", "dns": "DNS", "privacy": "Privacy", "tools": "Tools", "productivity": "Productivity", "games": "Games", "automation": "Automation", "documents": "Documents", "cloud": "Cloud", "development": "Development", "communication": "Communication"}.get(cat, cat)
        if label_name and label_name not in menu and cat:
            raise AssertionError(f"launcher Filters dropdown omitted present category {label_name!r}; have {sorted(menu)[:50]}")
    filters_shot = browser.shot(f"qa_{label}_launcher_filters.png")
    vpn_opt = next((c for c in browser.controls() if c["name"] == "VPN only" and c["h"] > 0), None)
    if not vpn_opt:
        raise AssertionError("launcher VPN only option missing after open")
    if vpn_opt["y"] < trigger["y"] + trigger["h"] + 4:
        raise AssertionError(f"Filters popover is not below the trigger: trigger={trigger} option={vpn_opt}")
    if vpn_opt["y"] < 52:
        raise AssertionError(f"Filters popover overlaps the top of the viewport: y={vpn_opt['y']}")
    save_filter_checkbox_closeup(filters_shot, vpn_opt, f"qa_{label}_launcher_filters_checkboxes.png")
    browser.click_name("VPN only")
    time.sleep(0.25)
    browser.click_name("Downloads")
    time.sleep(0.35)
    close_filters(browser)
    active = set(browser.names())
    if "Filters (2) ▾" not in active:
        raise AssertionError(f"launcher Filters button did not show the active count; have {sorted(active)[:50]}")
    if "VPN only ×" not in active or "Downloads ×" not in active:
        raise AssertionError(f"launcher active filter chips missing; have {sorted(active)[:50]}")
    vpn_download = [c for c in browser.controls() if c["name"] == "Open"]
    if not vpn_download:
        raise AssertionError("VPN only + Downloads hid every launcher row")
    vpn_download_shown = assert_launcher_filter_state(browser, apps, {"vpn", "downloads"}, label)
    download_only = expected_launcher_apps(apps, {"downloads"})
    vpn_only = expected_launcher_apps(apps, {"vpn"})
    if len(vpn_download_shown) < max(len(download_only), len(vpn_only)):
        raise AssertionError("VPN only + Downloads did not union both filters")
    browser.shot(f"qa_{label}_launcher_filters_active.png")

    browser.click_name("Downloads ×")
    time.sleep(0.35)
    after_chip = set(browser.names())
    if "Downloads ×" in after_chip:
        raise AssertionError("removing the Downloads chip left it on the launcher")
    if "VPN only ×" not in after_chip:
        raise AssertionError(f"removing Downloads also cleared VPN only; have {sorted(after_chip)[:50]}")
    if "Filters (1) ▾" not in after_chip:
        raise AssertionError(f"chip removal did not leave Filters (1); have {sorted(after_chip)[:50]}")
    vpn_only_shown = assert_launcher_filter_state(browser, apps, {"vpn"}, label)
    if len(vpn_only_shown) > len(vpn_download_shown):
        raise AssertionError("VPN only after chip removal should not be wider than the VPN only + Downloads union")

    clear_launcher_filters(browser)
    if len([c for c in browser.controls() if c["name"] == "Open"]) < before_filter:
        raise AssertionError("Clear filters did not restore the full launcher list")
    assert_launcher_filter_state(browser, apps, set(), label)

    click_filters(browser)
    time.sleep(0.25)
    browser.click_name("Media")
    time.sleep(0.2)
    browser.click_name("Downloads")
    time.sleep(0.3)
    close_filters(browser)
    union_names = set(browser.names())
    if "Media ×" not in union_names or "Downloads ×" not in union_names:
        raise AssertionError(f"category union chips missing; have {sorted(union_names)[:50]}")
    if "Filters (2) ▾" not in union_names:
        raise AssertionError(f"Media + Downloads did not show Filters (2); have {sorted(union_names)[:50]}")
    media_only = expected_launcher_apps(apps, {"media"})
    download_only = expected_launcher_apps(apps, {"downloads"})
    union_shown = assert_launcher_filter_state(browser, apps, {"media", "downloads"}, label)
    if len(union_shown) != len(media_only) + len(download_only):
        raise AssertionError(
            f"Media + Downloads union count {len(union_shown)} != {len(media_only)} + {len(download_only)}"
        )
    if len(union_shown) <= len(media_only) or len(union_shown) <= len(download_only):
        raise AssertionError("Media + Downloads did not union both categories")

    click_filters(browser)
    time.sleep(0.25)
    browser.click_name("VPN only")
    time.sleep(0.3)
    close_filters(browser)
    union_vpn_names = set(browser.names())
    if "VPN only ×" not in union_vpn_names or "Media ×" not in union_vpn_names or "Downloads ×" not in union_vpn_names:
        raise AssertionError(f"VPN only + category chips missing; have {sorted(union_vpn_names)[:50]}")
    union_vpn_shown = assert_launcher_filter_state(browser, apps, {"media", "downloads", "vpn"}, label)
    if len(union_vpn_shown) < len(union_shown):
        raise AssertionError("adding VPN only narrowed the Media + Downloads union instead of adding matches")
    browser.shot(f"qa_{label}_launcher_filters_union.png")

    clear_launcher_filters(browser)
    click_filters(browser)
    time.sleep(0.25)
    browser.click_name("Photos")
    time.sleep(0.2)
    browser.click_name("VPN only")
    time.sleep(0.3)
    close_filters(browser)
    photos_vpn = expected_launcher_apps(apps, {"photos", "vpn"})
    if not photos_vpn:
        raise AssertionError(f"{label} Photos + VPN only should union to a non-empty list")
    photos_vpn_shown = assert_launcher_filter_state(browser, apps, {"photos", "vpn"}, label)
    if len(photos_vpn_shown) < len(expected_launcher_apps(apps, {"photos"})):
        raise AssertionError("Photos + VPN only dropped photo apps")
    browser.shot(f"qa_{label}_launcher_filters_photos_vpn.png")
    clear_launcher_filters(browser)
    assert_launcher_filter_state(browser, apps, set(), label)
    browser.type_search("Search apps", "zzzz-no-match")
    empty_labels = set(access_labels(browser) + browser.names())
    if "No apps match the current filters." not in empty_labels:
        raise AssertionError(f"{label} empty filter state missing; have {sorted(empty_labels)[:50]}")
    browser.shot(f"qa_{label}_launcher_filters_empty.png")
    browser.type_search("Search apps", "")
    time.sleep(0.3)

    assert_launcher_list_scroll(browser, label, fixture)

    before_open = len([c for c in browser.controls() if c["name"] == "Open"])
    browser.click_name("Open")
    time.sleep(0.4)
    browser.type_search("Search apps", "jelly")
    filtered = [c for c in browser.controls() if c["name"] == "Open"]
    if not filtered or len(filtered) >= before_open:
        raise AssertionError(f"launcher search did not filter rows: {len(filtered)} of {before_open} Open actions remain")
    browser.shot(f"qa_{label}_launcher_search.png")
    if fixture:
        browser.type_search("Search apps", "pulse")
        pulse_manages = [c for c in browser.controls() if c["name"] == "Manage"]
        if len(pulse_manages) < 1:
            raise AssertionError("pulse search did not find Pulse rows")
        pulse_shot = browser.shot(f"qa_{label}_launcher_pulse.png")
        save_launcher_closeup(pulse_shot, f"qa_{label}_launcher_pulse_chips.png")
        browser.type_search("Search apps", "")
    browser.type_search("Search apps", "garden")
    garden_names = set(browser.names())
    if "Open" not in garden_names or "Manage" not in garden_names:
        raise AssertionError(f"{label} launcher search did not find Shelby's Garden Open/Manage; have {sorted(garden_names)[:50]}")
    browser.click_name("Manage")
    time.sleep(0.8)
    manage_names = set(browser.names())
    if "Config" not in manage_names or "Deployments" not in manage_names or "+ New App" not in manage_names:
        raise AssertionError(f"{label} launcher Manage for Shelby's Garden did not open Apps; have {sorted(manage_names)[:50]}")
    browser.click_name("Launcher")
    time.sleep(0.5)
    browser.type_search("Search apps", "")
    browser.click_name("Manage")
    time.sleep(0.8)
    assert_no_page_header(browser, "Stacks")
    assert_no_mode_banner(browser)
    assert_no_clipping(browser)
    browser.shot(f"qa_{label}_stacks.png")
    assert_card_bottom_inside(browser, f"{label} stacks", reader=False, listing=True)
    if fixture:
        stacks_api = http_json(f"http://127.0.0.1:{port}/api/stacks").get("stacks") or []
        if len(stacks_api) < 20:
            raise AssertionError(f"fixture Installed list is too short for scroll QA: {len(stacks_api)}")
        pulse_btn = next((c for c in browser.controls() if c["name"] in {"Pulse", "pulse"} or str(c["name"]).startswith("Pulse")), None)
        list_before = float(pulse_layout(browser).get("listScroll") or 0)
        browser.wheel_at(400, 520, 720)
        time.sleep(0.4)
        list_after = float(pulse_layout(browser).get("listScroll") or 0)
        if list_after < list_before + 40:
            raise AssertionError(f"Installed stacks list did not scroll; {list_before:.1f} -> {list_after:.1f}")
        pulse_after = next((c for c in browser.visible_labels() if str(c["name"]).startswith("Pulse")), None)
        if pulse_btn and pulse_btn["y"] > 860 and not pulse_after:
            raise AssertionError("Installed stacks list scroll did not reveal later stacks")
        browser.wheel_at(400, 520, -960)
        time.sleep(0.4)
        assert_card_bottom_inside(browser, f"{label} stacks after list scroll", reader=False, listing=True)
        assert_no_page_overflow(browser, f"{label} stacks list")

    browser.click_name("Details")
    time.sleep(0.4)
    if fixture and "Jellyfin" in browser.names():
        browser.click_name("Jellyfin")
        time.sleep(0.4)
        browser.click_name("Details")
        time.sleep(0.3)
    selected_id = "sb-jellyfin" if fixture else "jellyfin"
    selected = stack_by_id(port, selected_id)
    selected_container = (selected.get("containers") or [{}])[0]
    expected_name = "sb-jellyfin" if fixture else "jellyfin"
    if selected_container.get("name") != expected_name:
        raise AssertionError(f"stacks inspector source missing container name {expected_name}: {selected_container}")
    if not selected_container.get("id") or not selected_container.get("digest") or not selected_container.get("networks"):
        raise AssertionError(f"stacks details source missing structured fields: {selected_container}")
    if fixture and selected_container.get("project") != "media":
        raise AssertionError(f"fixture jellyfin missing compose project: {selected_container}")
    wait_logos(browser, ["jellyfin"])
    stacks_shot = browser.shot(f"qa_{label}_stacks_details.png")
    assert_logo_colors(stacks_shot, f"{label} stacks")
    exercise_service_vpn(browser, port, label, selected_id, "jellyfin", "Jellyfin")
    assert_details_layout(stacks_shot, f"{label} stacks details")
    assert_gluetun_routed_vpn(browser, port, label, fixture)
    if fixture:
        if "Jellyfin" in browser.names():
            browser.click_name("Jellyfin")
            time.sleep(0.5)
        selected_id = "sb-jellyfin"
    else:
        selected_id = stacks[0]["id"]
    browser.click_name("compose.yml")
    time.sleep(0.8)
    compose_cfg = http_json(f"http://127.0.0.1:{port}/api/stacks/{selected_id}/config")
    compose_line_count = len(str(compose_cfg.get("compose") or "").splitlines())
    compose_lines = [ln for ln in str(compose_cfg.get("compose") or "").splitlines() if ln.strip()]
    if compose_line_count < 305:
        raise AssertionError(f"{label} compose.yml is too short for reader QA: {compose_line_count} lines")
    if "Copy" not in browser.names():
        raise AssertionError("compose reader missing Copy")
    assert_reader_header_chrome(browser, f"{label} compose.yml")
    eof = next((ln.strip() for ln in str(compose_cfg.get("compose") or "").splitlines() if "pulse-compose-eof" in ln), "")
    if not eof:
        raise AssertionError(f"{label} compose.yml missing EOF marker")
    copy = browser.copy_control()
    inner_h = int(browser.eval("window.innerHeight") or 900)
    layout = assert_card_bottom_inside(browser, f"{label} compose.yml", reader=True, listing=True)
    pane = reader_pane_box(copy, inner_h, float(layout.get("readerBottom") or 0))
    wheel_x = (pane[0] + pane[2]) / 2
    wheel_y = (pane[1] + pane[3]) / 2
    top_shot = browser.shot(f"qa_{label}_stacks_compose_top.png")
    assert_reader_fills_height(browser, top_shot, f"{label} compose.yml top")
    before_shot = browser.shot_path(Path(f"/tmp/qa_{label}_compose_before.png"))
    start_scroll = reader_scroll(browser)
    end_scroll = wheel_reader_to_end(browser, wheel_x, wheel_y)
    time.sleep(0.4)
    after_shot = browser.shot_path(Path(f"/tmp/qa_{label}_compose_after.png"))
    moved = pane_change_ratio(before_shot, after_shot, pane)
    lower = (pane[0], pane[1] + max(180, (pane[3] - pane[1]) // 2), pane[2], pane[3])
    lower_moved = pane_change_ratio(before_shot, after_shot, lower)
    if end_scroll < start_scroll + 400:
        raise AssertionError(f"compose reader did not advance to the last lines; scroll {start_scroll:.1f} -> {end_scroll:.1f}")
    if moved < 0.02:
        raise AssertionError(f"compose reader did not scroll; pane change={moved:.4f}")
    if lower_moved < 0.02:
        raise AssertionError(f"compose reader scroll did not reveal lower lines; lower change={lower_moved:.4f}")
    bottom_shot = browser.shot(f"qa_{label}_stacks_compose_bottom.png")
    assert_reader_fills_height(browser, bottom_shot, f"{label} compose.yml bottom")
    assert_no_page_overflow(browser, f"{label} compose.yml")
    back_scroll = wheel_reader_to_top(browser, wheel_x, wheel_y)
    if back_scroll > 8:
        raise AssertionError(f"compose reader did not scroll back to the first lines; scroll={back_scroll:.1f}")
    browser.grant_clipboard(f"http://127.0.0.1:{port}")
    browser.click_name("Copy")
    time.sleep(1.0)
    dismiss_success_toast(browser, "compose Copy")
    copied = browser.read_clipboard()
    expected = str(compose_cfg.get("compose") or "")
    if copied.strip() != expected.strip():
        raise AssertionError("clipboard did not receive compose.yml contents")
    compose_shot = browser.shot(f"qa_{label}_stacks_compose.png")
    assert_reader_fills_height(browser, compose_shot, f"{label} compose.yml")
    assert_no_page_overflow(browser, f"{label} compose.yml")
    browser.click_name(".env (redacted)")
    time.sleep(0.6)
    if "Copy" not in browser.names():
        raise AssertionError(".env reader missing Copy")
    assert_reader_header_chrome(browser, f"{label} .env")
    browser.shot(f"qa_{label}_stacks_env.png")
    browser.click_name("Recent logs")
    time.sleep(0.6)
    if "Copy" not in browser.names():
        raise AssertionError("logs reader missing Copy")
    assert_reader_header_chrome(browser, f"{label} Recent logs")
    browser.click_name("Credentials")
    time.sleep(0.8)
    cred_names = browser.names()
    if "Reveal" not in cred_names:
        raise AssertionError(f"credentials tab missing Reveal; have {cred_names[:40]}")
    if "Copy" not in cred_names:
        raise AssertionError("credentials tab missing Copy")
    creds_all = http_json(f"http://127.0.0.1:{port}/api/credentials")
    secret_values = []
    field_values = []
    for stack in creds_all.get("stacks") or []:
        for svc in stack.get("services") or []:
            for field in svc.get("fields") or []:
                value = str(field.get("value") or "")
                if value:
                    field_values.append(value)
                if field.get("secret") and value:
                    secret_values.append(value)
    if not secret_values:
        raise AssertionError("credentials API returned no secret fields")
    if fixture:
        blob = json.dumps(creds_all)
        if "fixture-demo-pass-01" not in blob or "demo-admin" not in blob:
            raise AssertionError("fixture credentials missing fake placeholders")
    a11y = " ".join(cred_names)
    for secret in secret_values:
        if secret and secret in a11y:
            raise AssertionError("secret value leaked into credentials accessibility names before Reveal")
    browser.shot(f"qa_{label}_stacks_credentials.png")
    browser.click_name("Reveal")
    time.sleep(0.5)
    if "Hide" not in browser.names():
        raise AssertionError("Reveal did not switch the credential row to Hide")
    browser.grant_clipboard(f"http://127.0.0.1:{port}")
    browser.click_name("Copy")
    time.sleep(1.0)
    copy_names = browser.names()
    if "Clipboard copy failed" in " ".join(copy_names) or "Nothing to copy" in " ".join(copy_names):
        raise AssertionError("Copy did not succeed")
    dismiss_success_toast(browser, "credential Copy")
    copied = browser.read_clipboard()
    if copied not in field_values:
        raise AssertionError("clipboard value did not match a credential field")
    browser.click_name("Hide")
    time.sleep(0.4)
    if "Reveal" not in browser.names():
        raise AssertionError("Hide did not restore the masked credential row")
    browser.click_name("Recent logs")
    time.sleep(0.6)
    logs_payload = http_json(f"http://127.0.0.1:{port}/api/containers/{selected_id}/logs")
    logs_line_count = len(str(logs_payload.get("logs") or "").splitlines())
    if logs_line_count < 80:
        raise AssertionError(f"{label} Recent logs are too short for reader QA: {logs_line_count} lines")
    logs_top = browser.shot(f"qa_{label}_stacks_logs_top.png")
    assert_reader_fills_height(browser, logs_top, f"{label} Recent logs top")
    copy = browser.copy_control()
    inner_h = int(browser.eval("window.innerHeight") or 900)
    layout = pulse_layout(browser)
    pane = reader_pane_box(copy, inner_h, float(layout.get("readerBottom") or 0))
    logs_start = reader_scroll(browser)
    logs_end = wheel_reader_to_end(browser, (pane[0] + pane[2]) / 2, (pane[1] + pane[3]) / 2)
    if logs_end < logs_start + 200:
        raise AssertionError(f"{label} Recent logs did not advance to the last lines; scroll {logs_start:.1f} -> {logs_end:.1f}")
    logs_shot = browser.shot(f"qa_{label}_stacks_logs.png")
    assert_reader_fills_height(browser, logs_shot, f"{label} Recent logs")
    logs_back = wheel_reader_to_top(browser, (pane[0] + pane[2]) / 2, (pane[1] + pane[3]) / 2)
    if logs_back > 8:
        raise AssertionError(f"{label} Recent logs did not scroll back to the first lines; scroll={logs_back:.1f}")
    assert_no_page_overflow(browser, f"{label} Recent logs")

    exercise_multi_container_stack(browser, port, label, fixture)

    if fixture:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/icons/deunhealth.png", timeout=8)
            raise AssertionError("deunhealth.png should be absent so the geometric fallback can render")
        except urllib.error.HTTPError as err:
            if err.code != 404:
                raise AssertionError(f"deunhealth icon HTTP {err.code}")
        except urllib.error.URLError as err:
            raise AssertionError(f"deunhealth icon request failed: {err}") from err
        if "Deunhealth" not in browser.names() and not any(n.startswith("Deunhealth") for n in browser.names()):
            browser.wheel_at(400, 520, -960)
            time.sleep(0.3)
        browser.click_name("Deunhealth")
        time.sleep(0.6)
        logos = browser.eval("window.__pulseLogoState ? window.__pulseLogoState() : []") or []
        missing = [row for row in logos if row.get("id") == "deunhealth" and row.get("state") == "missing"]
        if not missing:
            raise AssertionError(f"deunhealth missing-icon fallback was not recorded: {logos}")
        fallback_shot = browser.shot(f"qa_{label}_stacks_deunhealth.png")
        assert_missing_icon_fallback(fallback_shot, browser, "Deunhealth")
        browser.click_name("Jellyfin")
        time.sleep(0.4)

    exercise_stack_actions(browser, port, label, fixture)
    exercise_stack_action_failure(browser, port, label, fixture)
    if fixture:
        npm = next((n for n in browser.names() if n.startswith("Nginx Proxy")), "")
        if npm:
            browser.click_name(npm)
            time.sleep(0.4)

    exercise_catalog(browser, port, label)

    browser.click_name("VPN & Network")
    time.sleep(0.8)
    browser.ws.call("Input.dispatchMouseEvent", {
        "type": "mouseWheel", "x": 820, "y": 480, "deltaX": 0, "deltaY": -1200,
    })
    time.sleep(0.3)
    assert_no_page_header(browser, "VPN & Network")
    assert_no_page_overflow(browser, f"{label} VPN")
    assert_pane_bottom_inside(browser, f"{label} VPN", "vpnBottom")
    vpn = http_json(f"http://127.0.0.1:{port}/api/vpn/status")
    if not vpn.get("gluetun_ok"):
        raise AssertionError("VPN Gluetun status is down")
    if not vpn.get("public_ip"):
        raise AssertionError("VPN status missing public IP")
    if not vpn.get("location"):
        raise AssertionError("VPN status missing parsed location")
    if str(vpn.get("public_ip", "")).strip().startswith("{") or str(vpn.get("detail", "")).strip().startswith("{") or str(vpn.get("location", "")).strip().startswith("{"):
        raise AssertionError(f"VPN status still exposes raw JSON: {vpn}")
    dependents = [str(name) for name in (vpn.get("dependents") or [])]
    if fixture and not dependents:
        raise AssertionError("fixture VPN dependents empty")
    if any("gluetun" in name.lower() for name in dependents):
        raise AssertionError(f"VPN dependents still include Gluetun: {dependents}")
    if len(dependents) != len(set(dependents)):
        raise AssertionError(f"VPN dependents repeated a container: {dependents}")
    if str(vpn.get("detail", "")).strip().startswith("{") or '{"status"' in str(vpn.get("detail", "")):
        raise AssertionError(f"VPN status still exposes raw JSON detail: {vpn}")
    vpn_names = set(browser.names()) | set(browser.access_labels())
    for banned in ("Save", "Save & Restart Gluetun"):
        if banned in vpn_names:
            raise AssertionError(f"VPN page still shows manual {banned!r}; have {sorted(vpn_names)[:50]}")
    page_blob = " ".join(sorted(vpn_names))
    if "Kill switch:" in page_blob or "Provider:" in page_blob:
        raise AssertionError(f"Gluetun card still repeats provider or kill-switch text; have {sorted(vpn_names)[:50]}")
    if '{"status":"running"}' in page_blob or "{" in page_blob and ("public_ip" in page_blob or '"status"' in page_blob):
        raise AssertionError(f"Gluetun status still shows raw JSON; have {sorted(vpn_names)[:50]}")
    glu = next((c for c in browser.controls() if c["name"] in {"Tunnel Up", "Unreachable"} and c["h"] > 0), None)
    settings = next((c for c in browser.controls() if c["name"] == "Provider" and c["h"] > 0), None)
    if not glu:
        raise AssertionError(f"Gluetun Tunnel Up control missing; have {sorted(vpn_names)[:50]}")
    if settings and glu["x"] <= settings["x"] + 80:
        raise AssertionError(f"Gluetun status is not in the right Health & Status column: glu={glu} settings={settings}")
    if glu["x"] < 900:
        raise AssertionError(f"Gluetun status is not on the right side of VPN & Network: x={glu['x']}")
    dep_names = [n for n in browser.names() if n.lower() == "gluetun" or n.lower().startswith("gluetun")]
    # The Gluetun heading/icon can remain; the dependents list itself must not repeat the gateway.
    dep_header = next((c for c in browser.visible_labels() if c["name"] == "Dependent containers"), None)
    if dep_header:
        below = [
            c for c in browser.visible_labels()
            if c["y"] > dep_header["y"] and c["y"] < dep_header["y"] + 160 and "gluetun" in str(c["name"]).lower()
        ]
        if below:
            raise AssertionError(f"Dependent containers still lists Gluetun: {below}")
    if "Tunnel Up" not in page_blob and "Tunnel connected" not in page_blob:
        raise AssertionError(f"Gluetun card missing live tunnel status; have {sorted(vpn_names)[:50]}")
    if str(vpn.get("public_ip")) not in page_blob:
        raise AssertionError(f"Gluetun card missing parsed public IP {vpn.get('public_ip')!r}; have {sorted(vpn_names)[:50]}")
    if "Dependent containers" not in page_blob:
        raise AssertionError(f"Gluetun card missing dependent containers; have {sorted(vpn_names)[:50]}")
    if "Route Media Stack via VPN / Kill Switch" in vpn_names:
        raise AssertionError("VPN settings still shows the hardcoded media-stack kill switch")
    if "planned Phase 4" in page_blob or "Pi-hole" in vpn_names and not vpn.get("pihole"):
        raise AssertionError(f"VPN health still shows a placeholder service; status={vpn} names={sorted(vpn_names)[:40]}")
    if not vpn.get("caddy") and "Caddy" in vpn_names:
        raise AssertionError("VPN health shows Caddy even though it is not running")
    if not vpn.get("tailscale") and "Tailscale" in vpn_names:
        raise AssertionError("VPN health shows Tailscale even though it is not running")
    if vpn.get("npm") and "Nginx Proxy Manager" not in vpn_names:
        raise AssertionError("VPN health hid a running Nginx Proxy Manager")
    if "Route individual services through Gluetun from the Stacks page." not in surface_text(browser):
        raise AssertionError("VPN settings missing the Stacks routing hint")
    glu_shot = browser.shot(f"qa_{label}_vpn_gluetun.png")
    assert_logo_colors(glu_shot, f"{label} vpn gluetun")
    for needed in ("Restart Gluetun", "openvpn", "wireguard"):
        if needed not in set(browser.names()):
            raise AssertionError(f"VPN page missing {needed!r}; have {sorted(browser.names())[:50]}")
    if "Restart Gluetun to apply latest settings" in vpn_names:
        raise AssertionError("VPN page showed the pending-restart CTA before any settings changed")
    cfg_before = http_json(f"http://127.0.0.1:{port}/api/vpn/config")
    if cfg_before.get("server_countries") != "USA" or cfg_before.get("openvpn_user") != "demo-admin":
        raise AssertionError(f"VPN settings did not load saved .env values: {cfg_before}")
    if cfg_before.get("provider") != "expressvpn" or cfg_before.get("wireguard_addresses") != "10.2.0.2/32":
        raise AssertionError(f"VPN settings missed provider or WireGuard address: {cfg_before}")
    if input_value(browser, "Server Country / Region") != "USA":
        raise AssertionError(f"country field is blank: {input_value(browser, 'Server Country / Region')!r}")
    if input_value(browser, "Server regions") != "North America":
        raise AssertionError(f"server regions field is blank: {input_value(browser, 'Server regions')!r}")
    if input_value(browser, "OpenVPN username") != "demo-admin":
        raise AssertionError(f"OpenVPN username field is blank: {input_value(browser, 'OpenVPN username')!r}")
    if input_value(browser, "OpenVPN password") != "••••••••":
        raise AssertionError(f"OpenVPN password was not masked: {input_value(browser, 'OpenVPN password')!r}")
    if "fixture-demo-pass-01" in " ".join(vpn_names):
        raise AssertionError("OpenVPN password leaked into VPN accessibility names")
    assert_button_room(browser, "Reveal", 86)
    assert_button_room(browser, "Copy", 72)
    if cfg_before.get("openvpn_password_set") is not True and cfg_before.get("vpn_type") == "openvpn":
        raise AssertionError("VPN config should report the OpenVPN password as set")
    if "OPENVPN_PASSWORD" in json.dumps(cfg_before) or "fixture-demo-pass-01" in json.dumps(cfg_before):
        raise AssertionError("VPN config API echoed a secret")
    secrets = http_json(f"http://127.0.0.1:{port}/api/vpn/secrets")
    if secrets.get("openvpn_password") != "fixture-demo-pass-01":
        raise AssertionError(f"VPN secrets endpoint did not return the saved password: {secrets}")
    browser.click_name("Reveal")
    deadline = time.time() + 4
    while time.time() < deadline and input_value(browser, "OpenVPN password") != "fixture-demo-pass-01":
        time.sleep(0.15)
    if input_value(browser, "OpenVPN password") != "fixture-demo-pass-01":
        raise AssertionError(f"Reveal did not show the saved OpenVPN password: {input_value(browser, 'OpenVPN password')!r}")
    if "Hide" not in browser.names() or "Copy" not in browser.names():
        raise AssertionError(f"VPN secret row missing Hide/Copy; have {sorted(set(browser.names()))[:40]}")
    assert_button_room(browser, "Hide", 78)
    browser.shot(f"qa_{label}_vpn_secret_revealed.png")
    browser.grant_clipboard(f"http://127.0.0.1:{port}")
    browser.click_name("Copy")
    time.sleep(0.8)
    if browser.read_clipboard() != "fixture-demo-pass-01":
        raise AssertionError(f"Copy did not put the OpenVPN password on the clipboard: {browser.read_clipboard()!r}")
    dismiss_success_toast(browser, "VPN secret Copy")
    browser.click_name("Hide")
    time.sleep(0.3)
    if input_value(browser, "OpenVPN password") != "••••••••":
        raise AssertionError("Hide did not mask the OpenVPN password again")
    browser.click_name("wireguard")
    deadline = time.time() + 4
    while time.time() < deadline and input_value(browser, "WireGuard addresses") != "10.2.0.2/32":
        time.sleep(0.15)
    if input_value(browser, "WireGuard addresses") != "10.2.0.2/32":
        raise AssertionError(f"WireGuard addresses field is blank: {input_value(browser, 'WireGuard addresses')!r}")
    if input_value(browser, "WireGuard private key") != "••••••••":
        raise AssertionError(f"WireGuard private key was not masked: {input_value(browser, 'WireGuard private key')!r}")
    browser.click_name("Reveal")
    deadline = time.time() + 4
    while time.time() < deadline and input_value(browser, "WireGuard private key") != "fixture-demo-wg-key-01":
        time.sleep(0.15)
    if input_value(browser, "WireGuard private key") != "fixture-demo-wg-key-01":
        raise AssertionError(f"Reveal did not show the saved WireGuard private key: {input_value(browser, 'WireGuard private key')!r}")
    browser.shot(f"qa_{label}_vpn_wireguard_revealed.png")
    browser.click_name("Hide")
    time.sleep(0.3)
    if input_value(browser, "WireGuard private key") != "••••••••":
        raise AssertionError("Hide did not mask the WireGuard private key again")
    browser.click_name("openvpn")
    deadline = time.time() + 4
    while time.time() < deadline and input_value(browser, "OpenVPN username") != "demo-admin":
        time.sleep(0.15)
    if input_value(browser, "OpenVPN username") != "demo-admin":
        raise AssertionError("switching back to OpenVPN did not restore the saved username")
    browser.type_search("Server Country / Region", "Canada")
    wait_vpn_saved(browser, port, label, "Canada")
    cfg_after = http_json(f"http://127.0.0.1:{port}/api/vpn/config")
    if cfg_after.get("server_countries") != "Canada":
        raise AssertionError(f"VPN country did not persist: {cfg_after}")
    if cfg_after.get("openvpn_password_set") is not True and cfg_after.get("vpn_type") == "openvpn":
        raise AssertionError("blank OpenVPN password field did not preserve the stored secret")
    vpn_after = http_json(f"http://127.0.0.1:{port}/api/vpn/status")
    if "Canada" not in str(vpn_after.get("detail", "")) and cfg_after.get("server_countries") != "Canada":
        raise AssertionError("VPN status did not reflect the saved country")
    if toast_dismiss_control(browser):
        raise AssertionError(f"{label} VPN auto-save fired a global Success toast")
    saved_shot = browser.shot(f"qa_{label}_vpn_saved.png")
    assert_logo_colors(saved_shot, f"{label} vpn saved")
    if vpn_ui_state(browser).get("save") != "saved":
        raise AssertionError(f"{label} ✓ Saved did not appear after the country edit: {vpn_ui_state(browser)}")
    time.sleep(4.0)
    faded = vpn_ui_state(browser)
    if faded.get("save") == "saved":
        raise AssertionError(f"{label} ✓ Saved stayed visible after 4s: {faded}")
    faded_shot = browser.shot(f"qa_{label}_vpn_saved_faded.png")
    assert_logo_colors(faded_shot, f"{label} vpn saved faded")
    if "Restart Gluetun to apply latest settings" not in set(browser.names()):
        raise AssertionError(f"{label} pending-restart CTA disappeared when ✓ Saved faded")
    browser.click_name("Restart Gluetun to apply latest settings")
    time.sleep(0.4)
    confirm_names = set(browser.names())
    if "Confirm" not in confirm_names or "Cancel" not in confirm_names:
        raise AssertionError(f"Restart Gluetun did not open in-place Confirm/Cancel; have {sorted(confirm_names)[:50]}")
    if browser.eval("!!document.querySelector('#access-overlay[aria-modal=\"true\"], [role=\"dialog\"]')"):
        raise AssertionError("Restart Gluetun opened a modal dialog instead of in-place confirmation")
    confirm_shot = browser.shot(f"qa_{label}_vpn_restart_confirm.png")
    assert_logo_colors(confirm_shot, f"{label} vpn restart confirm")
    browser.click_name("Cancel")
    time.sleep(0.4)
    after_cancel = set(browser.names())
    if "Confirm" in after_cancel or "Cancel" in after_cancel:
        raise AssertionError(f"Cancel did not dismiss the in-place restart confirmation; have {sorted(after_cancel)[:50]}")
    if "Restart Gluetun to apply latest settings" not in after_cancel:
        raise AssertionError("pending-restart CTA disappeared after Cancel")
    browser.click_name("Restart Gluetun to apply latest settings")
    time.sleep(0.3)
    browser.click_name("Confirm")
    wait_vpn_restarted(browser, label)
    restarted_shot = browser.shot(f"qa_{label}_vpn_restarted.png")
    assert_logo_colors(restarted_shot, f"{label} vpn restarted")
    if toast_dismiss_control(browser):
        raise AssertionError(f"{label} VPN restart fired a global Success toast")
    browser.ws.call("Input.dispatchMouseEvent", {
        "type": "mouseWheel", "x": 820, "y": 480, "deltaX": 0, "deltaY": -900,
    })
    time.sleep(0.3)
    browser.ws.call("Input.dispatchMouseEvent", {
        "type": "mouseWheel", "x": 820, "y": 480, "deltaX": 0, "deltaY": 420,
    })
    time.sleep(0.3)
    logos = ["gluetun"]
    if vpn.get("tailscale"):
        logos.append("tailscale")
    if vpn.get("caddy"):
        logos.append("caddy")
    if vpn.get("pihole"):
        logos.append("pihole")
    if vpn.get("npm"):
        logos.append("npm")
    wait_logos(browser, logos)
    assert_no_clipping(browser)
    vpn_shot = browser.shot(f"qa_{label}_vpn.png")
    assert_logo_colors(vpn_shot, f"{label} vpn")

    exercise_updates(browser, port, label)
    exercise_apps(browser, port, label)
    exercise_mobile_grids(browser, port, label)

    errors = browser.page_errors()
    if errors:
        raise AssertionError(f"{label} page errors: {errors}")


class _StatsHandler(BaseHTTPRequestHandler):
    service = ""

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return

    def _send(self, status: int, body: bytes, content_type: str = "application/json", cookie: str = "") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if self.service == "jellyfin" and path in {"/Sessions", "/Items/Counts"}:
            auth = self.headers.get("Authorization") or ""
            if auth != 'MediaBrowser Token="qa-jellyfin-key"':
                self._send(401, b'{"error":"unauthorized"}')
                return
            if path == "/Sessions":
                self._send(200, b'[{"NowPlayingItem":{"Name":"Dune"}},{"NowPlayingItem":null}]')
                return
            self._send(200, b'{"MovieCount":42,"SeriesCount":12,"EpisodeCount":180}')
            return
        if self.service == "sonarr" and path == "/api/v3/series":
            self._send(200, b'[{},{},{},{},{},{},{},{},{},{},{},{}]')
            return
        if self.service == "radarr" and path == "/api/v3/movie":
            movies = b"[" + b",".join([b"{}"] * 42) + b"]"
            self._send(200, movies)
            return
        if self.service in {"sonarr", "radarr"} and path == "/api/v3/queue/status":
            queued = 2 if self.service == "sonarr" else 1
            self._send(200, json.dumps({"totalCount": queued}).encode())
            return
        if self.service in {"sonarr", "radarr"} and path == "/api/v3/wanted/missing":
            missing = 4 if self.service == "sonarr" else 3
            self._send(200, json.dumps({"totalRecords": missing, "records": []}).encode())
            return
        if self.service == "prowlarr" and path == "/api/v1/indexer":
            self._send(200, b'[{"enable":true},{"enable":false},{"enable":true}]')
            return
        if self.service == "prowlarr" and path == "/api/v1/indexerstats":
            self._send(200, b'{"indexers":[{"numberOfGrabs":4},{"numberOfGrabs":6}]}')
            return
        if self.service == "qbittorrent" and path in {"/api/v2/transfer/info", "/api/v2/torrents/info"}:
            cookie = self.headers.get("Cookie") or ""
            if "QBT_SID_8080=qa-sid" not in cookie and "SID=qa-sid" not in cookie:
                self._send(403, b"Forbidden", "text/plain")
                return
            if path == "/api/v2/transfer/info":
                self._send(200, b'{"dl_info_speed":2048,"up_info_speed":512}')
                return
            self._send(200, b'[{"name":"a"},{"name":"b"}]')
            return
        self._send(404, b'{"error":"not found"}')

    def do_POST(self) -> None:  # noqa: N802
        if self.service == "qbittorrent" and self.path.split("?", 1)[0] == "/api/v2/auth/login":
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            self._send(204, b"", "text/plain", "QBT_SID_8080=qa-sid; HttpOnly; path=/")
            return
        self._send(404, b"missing")


def start_stats_stubs() -> list[ThreadingHTTPServer]:
    servers: list[ThreadingHTTPServer] = []
    for service, port in STATS_PORTS.items():
        handler = type(f"{service.title()}StatsHandler", (_StatsHandler,), {"service": service})
        server = ThreadingHTTPServer(("127.0.0.1", port), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        wait_port(port)
        servers.append(server)
    return servers


def start_pulse(mode: str, port: int) -> subprocess.Popen:
    apps_dir = Path(f"/tmp/pulse-qa-apps-{mode}-{port}")
    if apps_dir.exists():
        shutil.rmtree(apps_dir)
    apps_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({
        "PULSE_MODE": mode,
        "PULSE_PORT": str(port),
        "PULSE_CATALOG_DIR": str(ROOT / "catalog"),
        "PULSE_WEB_DIR": str(ROOT / "web"),
        "PULSE_STACKS_DIR": str(ROOT / "stacks"),
        "PULSE_APPS_DIR": str(apps_dir),
        "PULSE_JELLYFIN_URL": f"http://127.0.0.1:{STATS_PORTS['jellyfin']}",
        "PULSE_JELLYFIN_API_KEY": "qa-jellyfin-key",
        "PULSE_SONARR_URL": f"http://127.0.0.1:{STATS_PORTS['sonarr']}",
        "PULSE_SONARR_API_KEY": "qa-sonarr-key",
        "PULSE_RADARR_URL": f"http://127.0.0.1:{STATS_PORTS['radarr']}",
        "PULSE_RADARR_API_KEY": "qa-radarr-key",
        "PULSE_PROWLARR_URL": f"http://127.0.0.1:{STATS_PORTS['prowlarr']}",
        "PULSE_PROWLARR_API_KEY": "qa-prowlarr-key",
        "PULSE_QBITTORRENT_URL": f"http://127.0.0.1:{STATS_PORTS['qbittorrent']}",
        "PULSE_QBITTORRENT_USERNAME": "qa-user",
        "PULSE_QBITTORRENT_PASSWORD": "qa-pass",
        "PULSE_TAILSCALE_DOMAIN": "lab.example.ts.net",
        "PULSE_IMAGE_NAMESPACE": "ghcr.io/example",
    })
    if mode == "fixture":
        env["PULSE_HOST_NAME"] = FIXTURE_HOST_NAME
    else:
        env.pop("PULSE_HOST_NAME", None)
    pulse_log = open(f"/tmp/pulse-qa-{mode}.log", "w")
    proc = subprocess.Popen([str(ROOT / "pulse")], cwd=ROOT, env=env, stdout=pulse_log, stderr=subprocess.STDOUT)
    wait_port(port, proc=proc)
    log(f"started Pulse {mode} on {port}")
    return proc


def start_chrome() -> subprocess.Popen:
    user_dir = f"/tmp/pulse-qa-chrome-{CDP_PORT}"
    chrome = resolve_chrome()
    chrome_log = open("/tmp/pulse-qa-chrome.log", "w")
    proc = subprocess.Popen([
        chrome, "--headless=new", "--disable-gpu", "--no-sandbox",
        "--disable-dev-shm-usage", "--disable-software-rasterizer",
        "--enable-features=ClipboardCustomFormats",
        "--remote-debugging-address=127.0.0.1",
        f"--remote-debugging-port={CDP_PORT}", f"--user-data-dir={user_dir}",
        "--window-size=1440,900", "about:blank",
    ], stdout=chrome_log, stderr=subprocess.STDOUT)
    try:
        wait_port(CDP_PORT, proc=proc)
    except SystemExit:
        chrome_log.flush()
        try:
            detail = Path("/tmp/pulse-qa-chrome.log").read_text(encoding="utf-8", errors="replace")[-2000:]
        except OSError:
            detail = ""
        raise SystemExit(f"Chrome CDP port {CDP_PORT} did not open\n{detail}")
    log(f"started Chrome CDP on {CDP_PORT} using {chrome}")
    return proc


def _stop_procs(procs: list[subprocess.Popen], stats_servers: list[ThreadingHTTPServer]) -> None:
    for proc in procs:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
    time.sleep(0.3)
    for proc in procs:
        if proc.poll() is None:
            proc.kill()
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
    for server in stats_servers:
        server.shutdown()


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    procs: list[subprocess.Popen] = []
    stats_servers: list[ThreadingHTTPServer] = []

    def _timeout(_signum, _frame) -> None:
        log(f"QA timed out after {QA_TIMEOUT}s")
        _stop_procs(procs, stats_servers)
        raise SystemExit(f"QA timed out after {QA_TIMEOUT}s")

    signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(QA_TIMEOUT)
    try:
        log("QA starting mock + fixture headless suite")
        stats_servers = start_stats_stubs()
        procs.append(start_pulse("mock", MOCK_PORT))
        procs.append(start_pulse("fixture", FIXTURE_PORT))
        procs.append(start_chrome())
        browser = Browser()
        log("running mock QA")
        run_mode(browser, MOCK_PORT, "mock", False)
        log("mock QA passed")
        log("running fixture QA")
        run_mode(browser, FIXTURE_PORT, "fixture", True)
        log("fixture QA passed")
        print("QA passed", flush=True)
        print(f"screenshots in {OUT}", flush=True)
        return 0
    except Exception as exc:
        log(f"QA failed: {exc}")
        raise
    finally:
        signal.alarm(0)
        _stop_procs(procs, stats_servers)


if __name__ == "__main__":
    sys.exit(main())
