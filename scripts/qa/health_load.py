#!/usr/bin/env python3
"""Reproduce Pulse /health latency while Docker, the registry, and the UI are slow."""

from __future__ import annotations

import argparse
import json
import os
import socket
import statistics
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTAINERS = 25
DOCKER_SLEEP_S = 0.30
REGISTRY_SLEEP_S = 0.50
POLL_S = 2.0
HEALTH_BUDGET_MS = 100.0


def container_rows() -> list[dict]:
    rows = []
    for i in range(CONTAINERS):
        name = f"svc{i:02d}"
        rows.append({
            "Id": f"{i:064x}",
            "Names": [f"/{name}"],
            "Image": f"example/{name}:1.0",
            "ImageID": "sha256:" + ("a" * 64),
            "State": "running",
            "Status": "Up 2 minutes",
            "Labels": {
                "pulse.enable": "true",
                "pulse.name": name,
                "com.docker.compose.project": name,
                "com.docker.compose.service": name,
            },
            "Ports": [],
            "NetworkSettings": {"Networks": {"pulse": {"IPAddress": f"172.18.0.{i + 2}"}}},
            "HostConfig": {"NetworkMode": "pulse"},
        })
    return rows


ROWS = container_rows()


class FakeDockerHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        return

    def do_GET(self) -> None:
        time.sleep(DOCKER_SLEEP_S)
        path = self.path.split("?", 1)[0]
        if path == "/containers/json":
            body = json.dumps(ROWS).encode()
        elif path.startswith("/containers/") and path.endswith("/json"):
            cid = path.split("/")[2]
            row = next((r for r in ROWS if r["Id"].startswith(cid) or cid in r["Names"][0]), ROWS[0])
            body = json.dumps(row).encode()
        elif path.startswith("/containers/") and path.endswith("/logs"):
            body = b"log line\n"
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        time.sleep(DOCKER_SLEEP_S)
        self.send_response(204)
        self.end_headers()


class UnixHTTPServer(ThreadingHTTPServer):
    address_family = socket.AF_UNIX

    def server_bind(self) -> None:
        if os.path.exists(self.server_address):
            os.unlink(self.server_address)
        super().server_bind()


class RegistryHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        return

    def do_HEAD(self) -> None:
        self._reply(False)

    def do_GET(self) -> None:
        self._reply(True)

    def _reply(self, body: bool) -> None:
        time.sleep(REGISTRY_SLEEP_S)
        if self.path.startswith("/token"):
            payload = b'{"token":"fake","expires_in":300}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if body:
                self.wfile.write(payload)
            return
        self.send_response(200)
        self.send_header("Docker-Content-Digest", "sha256:" + ("b" * 64))
        self.send_header("Content-Type", "application/vnd.docker.distribution.manifest.v2+json")
        self.send_header("Content-Length", "2")
        self.end_headers()
        if body:
            self.wfile.write(b"{}")


def write_fake_docker(bindir: Path) -> None:
    bindir.mkdir(parents=True, exist_ok=True)
    script = bindir / "docker"
    script.write_text(
        """#!/usr/bin/env python3
import json, sys, time
time.sleep(0.30)
args = sys.argv[1:]
if args[:1] == ["inspect"] or (len(args) >= 2 and args[0] == "image" and args[1] == "inspect"):
    if "-f" in args:
        fmt = args[args.index("-f") + 1]
        if "RepoDigests" in fmt or args[0] == "image":
            print(json.dumps([{"RepoDigests": ["example/svc:1.0@sha256:" + ("b" * 64)]}]))
        elif "Health" in fmt:
            print("healthy")
        elif "State.Status" in fmt or fmt == "{{.State.Status}}":
            print("running")
        elif "Config.Image" in fmt:
            print("ghcr.io/seanmccay/pulse-homelab:main")
        elif ".Image" in fmt:
            print("sha256:" + ("a" * 64))
        else:
            print("172.18.0.2")
    else:
        print(json.dumps([{"RepoDigests": ["example/svc@sha256:" + ("b" * 64)], "Id": "sha256:" + ("a" * 64)}]))
    raise SystemExit(0)
if args[:1] == ["ps"]:
    print("ok")
    raise SystemExit(0)
print("")
""",
        encoding="utf-8",
    )
    script.chmod(0o755)


def wait_health(port: int, proc: subprocess.Popen, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"pulse exited early: {proc.returncode}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.1)
    raise SystemExit("pulse did not listen")


def poll_ui(port: int, stop: threading.Event) -> None:
    paths = [
        "/api/overview",
        "/api/stacks",
        "/api/catalog",
        "/api/system/stats",
        "/api/vpn/status",
        "/api/vpn/config",
        "/api/apps",
        "/api/updates",
        "/api/service-stats",
        "/api/events",
    ]
    while not stop.is_set():
        for path in paths:
            if stop.is_set():
                return
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=8) as sock:
                    sock.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode())
                    while sock.recv(65536):
                        pass
            except OSError:
                pass
        stop.wait(POLL_S)


def sample_health(port: int, duration: float) -> list[float]:
    samples: list[float] = []
    deadline = time.time() + duration
    while time.time() < deadline:
        start = time.perf_counter()
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=30) as sock:
                sock.sendall(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
                data = b""
                while True:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    data += chunk
            if b" 200 " not in data.split(b"\r\n", 1)[0]:
                samples.append(30000.0)
            else:
                samples.append((time.perf_counter() - start) * 1000.0)
        except OSError:
            samples.append(30000.0)
        time.sleep(0.2)
    return samples


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pulse", default=str(ROOT / "pulse"))
    parser.add_argument("--duration", type=float, default=180.0)
    parser.add_argument("--port", type=int, default=18150)
    parser.add_argument("--label", default="run")
    args = parser.parse_args()

    work = Path("/tmp/pulse-health-load")
    work.mkdir(parents=True, exist_ok=True)
    sock_path = work / "docker.sock"
    bindir = work / "bin"
    write_fake_docker(bindir)

    docker = UnixHTTPServer(str(sock_path), FakeDockerHandler)
    registry = ThreadingHTTPServer(("127.0.0.1", 18151), RegistryHandler)
    threading.Thread(target=docker.serve_forever, daemon=True).start()
    threading.Thread(target=registry.serve_forever, daemon=True).start()

    env = os.environ.copy()
    env.update({
        "PATH": f"{bindir}:{env.get('PATH', '')}",
        "PULSE_MODE": "live",
        "PULSE_PORT": str(args.port),
        "PULSE_DOCKER_SOCK": str(sock_path),
        "PULSE_STACKS_DIR": str(work / "stacks"),
        "PULSE_APPS_DIR": str(work / "apps"),
        "PULSE_WEB_DIR": str(ROOT / "web"),
        "PULSE_CATALOG_DIR": str(ROOT / "catalog"),
        "PULSE_UPDATE_INTERVAL": "30s",
        "PULSE_REGISTRY_BASE": "http://127.0.0.1:18151",
        "PULSE_READONLY": "true",
    })
    (work / "stacks").mkdir(exist_ok=True)
    (work / "apps").mkdir(exist_ok=True)
    log = open(work / f"{args.label}.log", "w", encoding="utf-8")
    proc = subprocess.Popen([args.pulse], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    stop = threading.Event()
    try:
        wait_health(args.port, proc)
        poller = threading.Thread(target=poll_ui, args=(args.port, stop), daemon=True)
        poller.start()
        samples = sample_health(args.port, args.duration)
    finally:
        stop.set()
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        docker.shutdown()
        registry.shutdown()
        log.close()

    p50 = percentile(samples, 50)
    p99 = percentile(samples, 99)
    report = {
        "label": args.label,
        "samples": len(samples),
        "p50_ms": round(p50, 1),
        "p99_ms": round(p99, 1),
        "max_ms": round(max(samples) if samples else 0.0, 1),
        "slow_ms": [round(v, 1) for v in samples if v >= 100.0][:12],
        "mean_ms": round(statistics.fmean(samples) if samples else 0.0, 1),
        "budget_ms": HEALTH_BUDGET_MS,
        "pass": p99 < HEALTH_BUDGET_MS,
    }
    print(json.dumps(report), flush=True)
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
