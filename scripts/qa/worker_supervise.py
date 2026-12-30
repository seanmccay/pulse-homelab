#!/usr/bin/env python3
"""Kill the Pulse worker and confirm respawn plus /health stale recovery."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PORT = int(os.environ.get("PULSE_WORKER_QA_PORT", "18170"))
STALE_AFTER = int(os.environ.get("PULSE_STALE_AFTER", "3"))
APPS = Path("/tmp/pulse-worker-supervise")


def health() -> tuple[int, str]:
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/health")
    try:
        with urllib.request.urlopen(req, timeout=2) as res:
            return res.status, res.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, ""


def worker_pid() -> int:
    path = APPS / "worker.heartbeat"
    if not path.exists():
        return 0
    parts = path.read_text(encoding="utf-8").strip().split()
    if len(parts) < 2:
        return 0
    try:
        pid = int(parts[1])
    except ValueError:
        return 0
    cmdline = Path(f"/proc/{pid}/cmdline")
    if not cmdline.exists():
        return 0
    text = cmdline.read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace")
    return pid if "worker" in text else 0


def wait_until(pred, timeout: float, label: str, proc: subprocess.Popen | None = None):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        if proc is not None and proc.poll() is not None:
            raise SystemExit(f"pulse exited with {proc.returncode} while waiting for {label}")
        last = pred()
        if last:
            return last
        time.sleep(0.1)
    raise SystemExit(f"{label} timed out after {timeout:.1f}s; last={last!r}")


def kill_worker() -> int:
    pid = worker_pid()
    if pid <= 0:
        raise SystemExit("worker pid missing")
    os.kill(pid, signal.SIGKILL)
    return pid


def main() -> int:
    pulse = ROOT / "pulse"
    if not pulse.exists():
        raise SystemExit("pulse binary missing; run ./scripts/build.sh first")
    if APPS.exists():
        for child in APPS.iterdir():
            if child.is_file():
                child.unlink()
    APPS.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({
        "PULSE_MODE": "mock",
        "PULSE_PORT": str(PORT),
        "PULSE_APPS_DIR": str(APPS),
        "PULSE_WEB_DIR": str(ROOT / "web"),
        "PULSE_CATALOG_DIR": str(ROOT / "catalog"),
        "PULSE_STACKS_DIR": str(ROOT / "stacks"),
        "PULSE_STALE_AFTER": str(STALE_AFTER),
        "PULSE_UPDATE_INTERVAL": "30s",
    })
    log = open("/tmp/pulse-worker-supervise.log", "w", encoding="utf-8")
    proc = subprocess.Popen([str(pulse)], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    report: dict = {"stale_after": STALE_AFTER}
    try:
        wait_until(lambda: health()[0] == 200, 8, "initial /health", proc)
        first = wait_until(worker_pid, 5, "initial worker pid", proc)
        report["first_pid"] = first
        killed = kill_worker()
        report["killed_pid"] = killed
        started = time.time()
        revived = wait_until(lambda: (pid := worker_pid()) and pid != killed and pid, 6, "worker respawn")
        report["respawn_pid"] = revived
        report["respawn_s"] = round(time.time() - started, 2)
        if report["respawn_s"] > 5:
            raise SystemExit(f"worker respawn took {report['respawn_s']}s")
        wait_until(lambda: health()[0] == 200, 5, "/health after respawn", proc)

        hold_until = time.time() + STALE_AFTER + 1.5
        while time.time() < hold_until:
            pid = worker_pid()
            if pid:
                os.kill(pid, signal.SIGKILL)
            (APPS / "worker.heartbeat").write_text(f"{int(time.time()) - STALE_AFTER - 5} 1\n", encoding="utf-8")
            time.sleep(0.05)
        stale_status, stale_body = health()
        report["stale_status"] = stale_status
        report["stale_body"] = stale_body
        if stale_status != 503:
            raise SystemExit(f"/health stayed {stale_status} while worker was held down: {stale_body}")

        recovered_at = time.time()
        wait_until(lambda: worker_pid(), 6, "worker recovery", proc)
        wait_until(lambda: health()[0] == 200, 6, "/health recovery", proc)
        report["recover_s"] = round(time.time() - recovered_at, 2)
        report["final_status"] = health()[0]
        report["pass"] = True
        print(json.dumps(report), flush=True)
        return 0
    except SystemExit:
        log.flush()
        detail = Path("/tmp/pulse-worker-supervise.log").read_text(encoding="utf-8", errors="replace")[-2000:]
        if detail.strip():
            print(detail, file=sys.stderr, flush=True)
        raise
    finally:
        pid = worker_pid()
        if pid:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        proc.send_signal(signal.SIGKILL)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


if __name__ == "__main__":
    sys.exit(main())
