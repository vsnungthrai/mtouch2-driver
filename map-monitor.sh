#!/usr/bin/env bash
# Map the MTouch2 touchscreen to a monitor in GNOME (Wayland or X11).
#
# GNOME keeps a per-device setting keyed by the input device's USB ID; its
# "output" value names the monitor by EDID vendor / product / serial.
#
# Usage: ./map-monitor.sh            map to the first external monitor
#        ./map-monitor.sh DP-1       map to a specific connector
#        ./map-monitor.sh --list     show monitors
#        ./map-monitor.sh --clear    remove the mapping (GNOME then guesses)
set -euo pipefail

if [[ "$(uname -s)" != "Linux" ]]; then
  echo "This script is for Linux. See README.md for macOS setup and --list-displays." >&2
  exit 1
fi

SCHEMA="org.gnome.desktop.peripherals.touchscreen:/org/gnome/desktop/peripherals/touchscreens/0547:2001/"

monitors() {
  gdbus call --session --dest org.gnome.Mutter.DisplayConfig \
    --object-path /org/gnome/Mutter/DisplayConfig \
    --method org.gnome.Mutter.DisplayConfig.GetCurrentState |
    python3 -c "
import re, sys
for m in re.finditer(r\"\(\('([^']*)', '([^']*)', '([^']*)', '([^']*)'\)\", sys.stdin.read()):
    print('\t'.join(m.groups()))
"
}

case "${1:-}" in
  --list)
    monitors | awk -F'\t' '{printf "%-8s %s %s (serial %s)\n", $1, $2, $3, $4}'
    exit 0 ;;
  --clear)
    gsettings reset "$SCHEMA" output
    echo "Touchscreen mapping cleared."
    exit 0 ;;
esac

if [[ -n "${1:-}" ]]; then
  line="$(monitors | awk -F'\t' -v c="$1" '$1 == c')"
else
  line="$(monitors | awk -F'\t' '$1 !~ /^eDP/ && $1 !~ /^LVDS/' | head -1)"
fi
if [[ -z "$line" ]]; then
  echo "No matching monitor found. Connected monitors:" >&2
  monitors | cut -f1,3 >&2
  exit 1
fi

IFS=$'\t' read -r connector vendor product serial <<<"$line"
gsettings set "$SCHEMA" output "['$vendor', '$product', '$serial']"
echo "Touchscreen 0547:2001 mapped to $connector ($vendor $product)."
