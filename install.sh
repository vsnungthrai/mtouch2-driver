#!/usr/bin/env bash
# Install the MTouch2 userspace driver as a desktop-wide touchscreen.
#
#  1. udev rule (needs sudo): lets the logged-in user read the touchscreen and
#     create the virtual input device (/dev/uinput, granted via the seat's uaccess tag).
#  2. systemd user service "mtouch2": starts the driver at login, restarts it
#     if it stops (e.g. the touchscreen is unplugged).
#  3. GNOME mapping: ties the touchscreen to one monitor (default: the first
#     external one), so touches land on that display.
#
# Usage: ./install.sh [--monitor CONNECTOR]     e.g. --monitor DP-1
# Run as your normal user, not with sudo.
set -euo pipefail

if [[ "$(uname -s)" != "Linux" ]]; then
  echo "This script is for Linux. See README.md for macOS setup and --list-displays." >&2
  exit 1
fi

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UNIT_DIR="$HOME/.config/systemd/user"
# Must sort before 73-seat-late.rules, which turns the "uaccess" tag into a user ACL.
RULES=/etc/udev/rules.d/70-mtouch2.rules
OLD_RULES=/etc/udev/rules.d/99-mtouch2.rules  # earlier name, too late for uaccess
MONITOR=""
[[ "${1:-}" == "--monitor" ]] && MONITOR="${2:-}"

if [[ $EUID -eq 0 ]]; then
  echo "Run this as your normal user (it calls sudo itself for the one system file)." >&2
  exit 1
fi

echo "== Checking Python packages"
python3 -c "import numpy, usb, evdev" 2>/dev/null || {
  echo "Missing packages. Install them with:"
  echo "  sudo apt install python3-numpy python3-usb python3-evdev"
  exit 1
}

if pgrep -f "mtouch2-driver/demo.py" >/dev/null; then
  echo "The demo is running and holds the touchscreen. Stop it with Ctrl+C first, then rerun this." >&2
  exit 1
fi

echo "== Installing udev rule ($RULES, needs sudo)"
[[ -f "$OLD_RULES" ]] && sudo rm -f "$OLD_RULES"
sudo tee "$RULES" >/dev/null <<'EOF'
# TouchPlanet MTouch2 touchscreen: readable by the userspace driver
SUBSYSTEM=="usb", ATTR{idVendor}=="0547", ATTR{idProduct}=="2001", MODE="0666"
# Virtual input devices: allowed for the user at the active seat (the logged-in desktop user)
KERNEL=="uinput", SUBSYSTEM=="misc", TAG+="uaccess", OPTIONS+="static_node=uinput"
EOF
sudo modprobe uinput 2>/dev/null || true
sudo udevadm control --reload
sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=0547
sudo udevadm trigger --subsystem-match=misc --sysname-match=uinput
sleep 1
if [[ -w /dev/uinput ]]; then
  echo "   /dev/uinput is writable for $USER"
else
  echo "   /dev/uinput is not writable yet - log out and back in, then run this script again." >&2
fi

echo "== Installing systemd user service"
mkdir -p "$UNIT_DIR"
cat >"$UNIT_DIR/mtouch2.service" <<EOF
[Unit]
Description=TouchPlanet MTouch2 userspace touchscreen driver
After=graphical-session.target

[Service]
ExecStart=/usr/bin/python3 -u $DIR/mtouch2d.py
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now mtouch2.service
sleep 4
systemctl --user --no-pager --lines=6 status mtouch2.service || true

echo "== Mapping the touchscreen to a monitor (GNOME)"
"$DIR/map-monitor.sh" ${MONITOR:+"$MONITOR"}

cat <<EOF

Done. Keep hands off the screen for ~2 s after each start while it calibrates.
  Status / logs:   systemctl --user status mtouch2   |   journalctl --user -u mtouch2 -f
  Tune settings:   systemctl --user stop mtouch2 && python3 $DIR/demo.py
                   (Ctrl+C when done, then: systemctl --user start mtouch2)
  Remove:          $DIR/uninstall.sh
EOF
