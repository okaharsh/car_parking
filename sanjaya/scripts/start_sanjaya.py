"""Cross-platform launcher for the SANJAYA Mission-Control backend and frontend."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _resolve_python() -> str:
    """Prefer the repository .venv Python when launched from a system interpreter."""
    if sys.prefix != sys.base_prefix:
        return sys.executable
    candidates = (
        PROJECT_ROOT / ".venv" / "Scripts" / "python.exe",
        PROJECT_ROOT / ".venv" / "bin" / "python",
    )
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Start the SANJAYA Mission-Control server.")
    parser.add_argument("--host", default=os.environ.get("SANJAYA_HOST", "127.0.0.1"), help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("SANJAYA_PORT", "8765")), help="Bind port (default: 8765)")
    parser.add_argument("--open", action="store_true", help="Open the dashboard URL in your default web browser after startup")
    parser.add_argument("--skip-check", action="store_true", help="Skip scripts/check_demo_env.py preflight check")
    parser.add_argument("--check-only", action="store_true", help="Run preflight check and exit without starting the server")
    return parser.parse_args(argv)


def _open_browser_when_ready(url: str) -> None:
    time.sleep(1.5)
    webbrowser.open(url)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    py_exe = _resolve_python()
    env = os.environ.copy()
    env["SANJAYA_HOST"] = args.host
    env["SANJAYA_PORT"] = str(args.port)

    if not args.skip_check:
        check = subprocess.run(
            [py_exe, str(PROJECT_ROOT / "scripts" / "check_demo_env.py")],
            cwd=str(PROJECT_ROOT),
            env=env,
        )
        if check.returncode != 0:
            return check.returncode

    if args.check_only:
        return 0

    dashboard_url = f"http://{args.host}:{args.port}/frontend/"
    print(f"Starting SANJAYA backend & Mission Control at {dashboard_url}")
    print(f"Python interpreter: {py_exe}")
    print("Press Ctrl+C to stop.")

    if args.open:
        threading.Thread(target=_open_browser_when_ready, args=(dashboard_url,), daemon=True).start()

    try:
        proc = subprocess.run([py_exe, "-m", "backend.main"], cwd=str(PROJECT_ROOT), env=env)
        return proc.returncode
    except KeyboardInterrupt:
        print("\nSANJAYA server stopped.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
