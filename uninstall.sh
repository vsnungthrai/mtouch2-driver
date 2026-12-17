#!/usr/bin/env bash
# Remove the MTouch2 service, monitor mapping and udev rule installed by install.sh.
# The driver files in this folder and settings.json are left in place.
set -euo pipefail

if [[ "$(uname -s)" != "Linux" ]]; then
  echo "This script is for Linux. See README.md for macOS setup and --list-displays." >&2
  exit 1
fi
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

systemctl --user disable --now mtouch2.service 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/mtouch2.service"
systemctl --user daemon-reload
"$DIR/map-monitor.sh" --clear || true
if [[ -f /etc/udev/rules.d/70-mtouch2.rules || -f /etc/udev/rules.d/99-mtouch2.rules ]]; then
  sudo rm -f /etc/udev/rules.d/70-mtouch2.rules /etc/udev/rules.d/99-mtouch2.rules
  sudo udevadm control --reload
fi
echo "MTouch2 driver service, mapping and udev rule removed."
