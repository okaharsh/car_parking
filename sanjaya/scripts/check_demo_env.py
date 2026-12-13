"""Preflight environment and asset check for SANJAYA live demonstration."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
REQUIRED_MODULES = ("sgp4", "numpy", "scipy", "requests", "pytest")
REQUIRED_FILES = (
    PROJECT_ROOT / "data" / "omm_catalogue.json",
    PROJECT_ROOT / "data" / "conjunction_events.json",
    PROJECT_ROOT / "frontend" / "index.html",
    PROJECT_ROOT / "frontend" / "assets" / "earth" / "earth.glb",
    PROJECT_ROOT / "backend" / "main.py",
)


def main() -> int:
    missing_mods = []
    for mod in REQUIRED_MODULES:
        try:
            importlib.import_module(mod)
        except Exception as exc:
            missing_mods.append(f"{mod}: {exc}")

    missing_files = [str(p) for p in REQUIRED_FILES if not p.is_file()]
    if missing_mods or missing_files:
        if missing_mods:
            print("Missing Python modules:", "; ".join(missing_mods), file=sys.stderr)
        if missing_files:
            print("Missing project files:", "; ".join(missing_files), file=sys.stderr)
        return 1

    print(
        f"SANJAYA preflight OK | Python {sys.version.split()[0]} | "
        f"root={PROJECT_ROOT} | modules={','.join(REQUIRED_MODULES)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
