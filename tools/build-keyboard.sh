#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ "$(uname -s)" != Darwin ]]; then
  echo "The touch keyboard requires macOS." >&2
  exit 1
fi
mkdir -p "$ROOT/.build/module-cache"
xcrun swiftc -parse-as-library -module-cache-path "$ROOT/.build/module-cache" \
  "$ROOT/macos/TouchKeyboard.swift" -o "$ROOT/.build/mtouch2-keyboard" \
  -framework AppKit -framework SwiftUI -framework ApplicationServices
"$ROOT/.build/mtouch2-keyboard" --self-test
echo "Built $ROOT/.build/mtouch2-keyboard"
