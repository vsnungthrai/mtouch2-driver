#!/bin/bash
set -euo pipefail
MT_ROOT="$(cd "$(dirname "$0")" && pwd)"
if [[ ! -x "$MT_ROOT/.venv/bin/python" ]]; then
  echo "Set up the Python environment using the macOS instructions in README.md first."
  exit 1
fi
cd "$MT_ROOT"
exec "$MT_ROOT/.venv/bin/python" -u tools/launch_macos.py
