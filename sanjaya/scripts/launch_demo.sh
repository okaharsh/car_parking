#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY_EXE="$ROOT/.venv/bin/python"

if [[ ! -x "$PY_EXE" ]]; then
  echo "Virtual environment Python not found at $PY_EXE" >&2
  echo "Create it with: python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt" >&2
  exit 1
fi

"$PY_EXE" "$ROOT/scripts/check_demo_env.py"

export SANJAYA_HOST="${SANJAYA_HOST:-127.0.0.1}"
export SANJAYA_PORT="${SANJAYA_PORT:-8765}"

echo "Starting SANJAYA Mission Control on http://${SANJAYA_HOST}:${SANJAYA_PORT}/frontend/"
exec "$PY_EXE" -m backend.main
