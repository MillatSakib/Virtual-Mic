#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install "python-socketio[client]>=5.11.0" "websocket-client>=1.7.0"
echo "Setup complete. Launch with: ./scripts/run_ubuntu.sh"
