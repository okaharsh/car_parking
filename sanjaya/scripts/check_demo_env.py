"""Preflight environment and asset check for SANJAYA live demonstration."""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
REQUIRED_MODULES = ("sgp4", "numpy", "scipy", "requests", "pytest")
REQUIRED_FILES = (
    PROJECT_ROOT / "data" / "omm_catalogue.json",
    PROJECT_ROOT / "data" / "conjunction_events.json",
    PROJECT_ROOT / "data" / "retasking_reference_pair.json",
    PROJECT_ROOT / "frontend" / "index.html",
    PROJECT_ROOT / "frontend" / "assets" / "earth" / "earth.glb",
    PROJECT_ROOT / "frontend" / "vendor" / "three" / "build" / "three.module.js",
    PROJECT_ROOT / "frontend" / "vendor" / "satellite.js" / "dist" / "satellite.es.js",
    PROJECT_ROOT / "frontend" / "vendor" / "fonts" / "fonts.css",
    PROJECT_ROOT / "backend" / "main.py",
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Preflight environment and asset check for SANJAYA live demonstration."
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print a JSON summary instead of plain text.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    missing_mods = []
    for mod in REQUIRED_MODULES:
        try:
            importlib.import_module(mod)
        except Exception as exc:
            missing_mods.append(f"{mod}: {exc}")

    missing_files = [str(p) for p in REQUIRED_FILES if not p.is_file()]
    python_version = sys.version.split()[0]
    ok = not missing_mods and not missing_files

    if args.json:
        summary = {
            "status": "ok" if ok else "error",
            "python_version": python_version,
            "root": str(PROJECT_ROOT),
            "missing_modules": missing_mods,
            "missing_files": missing_files,
        }
        print(json.dumps(summary))
        return 0 if ok else 1

    if not ok:
        if missing_mods:
            print("Missing Python modules:", "; ".join(missing_mods), file=sys.stderr)
        if missing_files:
            print("Missing project files:", "; ".join(missing_files), file=sys.stderr)
        return 1

    print(
        f"SANJAYA preflight OK | Python {python_version} | "
        f"root={PROJECT_ROOT} | modules={','.join(REQUIRED_MODULES)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
