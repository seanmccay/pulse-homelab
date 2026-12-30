#!/usr/bin/env python3
"""Confirm tini rejects a bare helper-update argv and accepts pulse helper-update."""

from __future__ import annotations

import json
import os
import subprocess
import sys

IMAGE = os.environ.get("PULSE_HELPER_IMAGE", "ghcr.io/seanmccay/pulse-homelab:main")
DOCKER = os.environ.get("PULSE_QA_DOCKER", "docker")


def run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, check=False, text=True, capture_output=True)


def docker(args: list[str]) -> subprocess.CompletedProcess[str]:
    cmd = [DOCKER, *args]
    proc = run(cmd)
    if proc.returncode != 0 and "permission denied" in (proc.stderr or "").lower():
        proc = run(["sudo", "-n", DOCKER, *args])
    return proc


def main() -> int:
    inspect = docker(["image", "inspect", IMAGE])
    if inspect.returncode != 0:
        pull = docker(["pull", IMAGE])
        if pull.returncode != 0:
            raise SystemExit(f"cannot inspect or pull {IMAGE}: {pull.stderr.strip()}")

    bare = docker(["run", "--rm", IMAGE, "helper-update"])
    wrapped = docker(["run", "--rm", IMAGE, "pulse", "helper-update"])
    report = {
        "image": IMAGE,
        "bare_exit": bare.returncode,
        "bare_stderr": (bare.stderr or "")[-400:],
        "wrapped_exit": wrapped.returncode,
        "wrapped_stderr": (wrapped.stderr or "")[-400:],
    }
    bare_failed = bare.returncode == 127 or "helper-update" in (bare.stderr or "")
    wrapped_reached_pulse = wrapped.returncode == 2 and "usage: pulse helper-update" in (wrapped.stderr or "")
    report["pass"] = bool(bare_failed and wrapped_reached_pulse)
    print(json.dumps(report), flush=True)
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
