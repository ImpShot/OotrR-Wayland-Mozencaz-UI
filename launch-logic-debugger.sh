#!/usr/bin/env bash
# Launches the OoTR Live Logic & Memory Debugger GUI from source on Linux.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
for PY in "$HOME/.cache/oot-randomizer/venv-linux/bin/python" "$ROOT/.venv/bin/python" python3; do
    if command -v "$PY" >/dev/null 2>&1 || [[ -x "$PY" ]]; then
        exec "$PY" -m oot_rando.debugger "$@"
    fi
done
echo "Error: python3 not found." >&2
exit 1
