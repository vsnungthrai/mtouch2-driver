#!/usr/bin/env bash
# Calibrate where touches land on the screen.
#
# Pauses the mtouch2 driver service (so calibration taps don't click things),
# runs the demo server, opens the calibration page in your browser, and
# restarts the driver when you press Ctrl+C. The saved calibration is picked
# up by the driver from settings.json.
set -uo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-$DIR/.venv/bin/python}"
[[ -x "$PYTHON" ]] || PYTHON=python3
PORT=8791
IS_LINUX=false
[[ "$(uname -s)" == "Linux" ]] && IS_LINUX=true
URL="http://localhost:$PORT/calibrate"

restart_driver() {
  echo
  if $IS_LINUX && systemctl --user is-enabled --quiet mtouch2 2>/dev/null; then
    echo "Restarting the touchscreen driver..."
    systemctl --user start mtouch2
    echo "Driver running again. Keep hands off the screen for ~2 s while it calibrates."
  fi
}

if $IS_LINUX && systemctl --user is-active --quiet mtouch2; then
  echo "Pausing the touchscreen driver for calibration..."
  systemctl --user stop mtouch2
fi
trap restart_driver EXIT

"$PYTHON" "$DIR/demo.py" --port "$PORT" &
DEMO=$!
trap 'kill $DEMO 2>/dev/null; wait $DEMO 2>/dev/null' INT TERM
sleep 3
if ! kill -0 "$DEMO" 2>/dev/null; then
  echo "The demo server did not start (see the message above)." >&2
  exit 1
fi

cat <<EOF

Calibration page: $URL
 Stop any manually running pointer driver before calibrating.
 On macOS, restart it manually after finishing.
 1. Drag the browser window onto the big touchscreen, then click Start.
 2. For each target: lift, press Space to arm, tap firmly twice with a pause,
    then press Enter only if both counted taps were yours. Backspace retries.
 3. Press Enter on the final result screen to save.
 4. Come back here and press Ctrl+C to finish
    (this restarts desktop touch only if the mtouch2 service is enabled).

EOF
if [[ "$(uname -s)" == "Darwin" ]]; then
  open "$URL" || echo "Open $URL in your browser."
else
  xdg-open "$URL" >/dev/null 2>&1 || echo "Open $URL in your browser."
fi
wait "$DEMO"
