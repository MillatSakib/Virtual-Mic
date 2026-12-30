#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -d ".venv" ]; then
  echo "Virtual environment not found. Running scripts/setup_venv.sh..."
  bash scripts/setup_venv.sh
fi

exec .venv/bin/python main.py "$@"
