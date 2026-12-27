#!/usr/bin/env sh
set -eu

PROJECT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$PROJECT_DIR"

if ! command -v uv >/dev/null 2>&1; then
  printf '%s\n' '[QuantCanvas] uv was not found.' >&2
  printf '%s\n' '[QuantCanvas] Install it with:' >&2
  printf '%s\n' '  curl -LsSf https://astral.sh/uv/install.sh | sh' >&2
  exit 1
fi

if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  printf '%s\n' '[QuantCanvas] Node.js and npm were not found.' >&2
  printf '%s\n' '[QuantCanvas] Install Node.js ^20.19.0 or >=22.12.0, then run this script again.' >&2
  exit 1
fi

if [ ! -x .venv/bin/quantcanvas-dev ]; then
  printf '%s\n' '[QuantCanvas] Preparing Python environment...'
  uv sync
fi

exec uv run quantcanvas-dev "$@"
