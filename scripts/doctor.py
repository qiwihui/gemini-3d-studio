"""Environment readiness check for Gemini 3D Studio."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from typing import List, Tuple

CHECKS: Tuple[Tuple[str, bool, str], ...] = (
    ("python3", True, "Install Python 3.9 or newer."),
    ("uv", True, "curl -LsSf https://astral.sh/uv/install.sh | sh"),
    ("colab", True, "uv tool install google-colab-cli"),
    ("ffmpeg", True, "sudo apt-get install -y ffmpeg  # or: brew install ffmpeg"),
    ("ffprobe", True, "Installed with ffmpeg."),
    ("gcloud", False, "Install Google Cloud CLI for headless --auth=adc login."),
    ("node", False, "Optional: needed only for Three.js web scene previews."),
    ("blender", False, "Optional: Colab VM auto-installs Blender 4.5.3 when omitted."),
)


def _version_line(binary: str) -> str:
    flag = "-version" if binary in ("ffmpeg", "ffprobe") else "--version"
    try:
        proc = subprocess.run(
            [binary, flag],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        raw = (proc.stdout or proc.stderr).strip().splitlines()
        return raw[0][:72] if raw else "available"
    except Exception:
        return "available"


def check_tools() -> Tuple[List[Tuple[str, str, str]], bool]:
    rows: List[Tuple[str, str, str]] = []
    required_ok = True
    for name, required, hint in CHECKS:
        path = shutil.which(name)
        if path:
            rows.append((name, "OK", _version_line(path)))
        elif required:
            rows.append((name, "MISSING", hint))
            required_ok = False
        else:
            rows.append((name, "OPTIONAL", hint))
    return rows, required_ok


def check_colab_auth(auth_mode: str) -> Tuple[str, str]:
    colab_bin = shutil.which("colab")
    if not colab_bin:
        return ("SKIP", "colab binary not found")
    try:
        proc = subprocess.run(
            [colab_bin, f"--auth={auth_mode}", "whoami"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode == 0:
            line = (proc.stdout or proc.stderr).strip().splitlines()
            return ("OK", line[0][:96] if line else "authenticated")
        msg = (proc.stderr or proc.stdout).strip().splitlines()
        return ("AUTH_MISSING", msg[0][:96] if msg else f"exit {proc.returncode}")
    except subprocess.TimeoutExpired:
        return ("TIMEOUT", "colab whoami timed out after 15s")
    except Exception as exc:
        return ("ERROR", str(exc))


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check local tools and Colab CLI auth.")
    parser.add_argument("--auth", choices=["adc", "oauth2"], default="adc")
    parser.add_argument("--check-auth", action="store_true")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if required tools are missing.")
    args = parser.parse_args(argv)

    rows, required_ok = check_tools()
    print(f"{'TOOL':<12} {'STATUS':<12} DETAIL")
    for name, status, detail in rows:
        print(f"{name:<12} {status:<12} {detail}")

    auth_ok = True
    if args.check_auth:
        status, detail = check_colab_auth(args.auth)
        print(f"{'colab-auth':<12} {status:<12} {detail}")
        auth_ok = status == "OK"

    if args.strict and (not required_ok or not auth_ok):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
