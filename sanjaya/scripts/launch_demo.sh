#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY_EXE="$ROOT/.venv/bin/python"

if [[ ! -x "$PY_EXE" ]]; then
  echo "Virtual environment Python not found at $PY_EXE" >&2
  echo "Create it with: python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt" >&2
  exit 1
fi

FORWARD_ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --host|--port)
      if [[ $# -lt 2 ]]; then
        echo "Missing value for $1" >&2
        exit 2
      fi
      FORWARD_ARGS+=("$1" "$2")
      shift 2
      ;;
    --host=*|--port=*)
      FORWARD_ARGS+=("$1")
      shift
      ;;
    --open|--skip-check|--check-only|--json-check|-h|--help)
      FORWARD_ARGS+=("$1")
      shift
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

exec "$PY_EXE" "$ROOT/scripts/start_sanjaya.py" "${FORWARD_ARGS[@]+"${FORWARD_ARGS[@]}"}"
