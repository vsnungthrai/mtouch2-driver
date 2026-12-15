#!/usr/bin/env bash
# Calibrate where touches land on the screen.
#
# Pauses the mtouch2 driver service (so calibration taps don't click things),
# runs the demo server, opens the calibration page in your browser, and
# restarts the driver when you press Ctrl+C. The saved calibration is picked
# up by the driver from settings.json.
set -uo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT=8791
URL="http://localhost:$PORT/calibrate"

restart_driver() {
  echo
  if systemctl --user is-enabled --quiet mtouch2 2>/dev/null; then
    echo "Restarting the touchscreen driver..."
    systemctl --user start mtouch2
    echo "Driver running again. Keep hands off the screen for ~2 s while it calibrates."
  fi
}

if systemctl --user is-active --quiet mtouch2; then
  echo "Pausing the touchscreen driver for calibration..."
  systemctl --user stop mtouch2
fi
trap restart_driver EXIT

python3 "$DIR/demo.py" --port "$PORT" &
DEMO=$!
trap 'kill $DEMO 2>/dev/null; wait $DEMO 2>/dev/null' INT TERM
sleep 3
if ! kill -0 "$DEMO" 2>/dev/null; then
  echo "The demo server did not start (see the message above)." >&2
  exit 1
fi

cat <<EOF

Calibration page: $URL
 1. Drag the browser window onto the big touchscreen, then click Start.
 2. Tap each of the 9 targets firmly, twice.
 3. Press Enter on the result screen to save.
 4. Come back here and press Ctrl+C to finish
    (this restarts desktop touch only if the mtouch2 service is enabled).

EOF
xdg-open "$URL" >/dev/null 2>&1 || echo "Open $URL in your browser."
wait "$DEMO"
