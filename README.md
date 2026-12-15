# MTouch2 userspace touchscreen driver

A Linux driver, live demo and calibration tool for the **TouchPlanet MTouch2** USB
touch frame (USB ID `0547:2001`, shown by `lsusb` as *Anchor Chips, Inc. MTouch2*).

Linux has no driver for this device. It uses a vendor-specific USB interface, so
the standard touch drivers (`usbhid`, `hid-multitouch`, `usbtouchscreen`) ignore
it. This package reads the raw sensor data from user space, detects touches, and
creates a virtual multi-touch screen that the whole desktop can use.

> **Status: experimental.** The protocol was reverse-engineered from USB
> captures and is not documented by the vendor. Firm taps are detected
> reliably; a finger resting still on the glass gives little or no signal, so
> long presses and slow drags may break up. See [Limitations](#limitations).

## Contents

| File | Purpose |
|---|---|
| `mtouch2d.py` | The driver: reads the touchscreen, detects touches, creates the virtual touchscreen |
| `demo.py`, `demo.html` | Live demo server and its page: strength meter, measuring steps, the main sliders, sensor heatmap, touch drawing |
| `demo-full.html` | The full tuning page (all settings in groups, presets, results panel, multi-touch view); see [Tuning with the demo](#tuning-with-the-demo) |
| `calibrate.html`, `calibrate.sh` | Screen calibration: tap 9 targets so touches land under your finger |
| `install.sh` | Installs the permission rule, the background service and the display mapping |
| `uninstall.sh` | Removes what `install.sh` installed |
| `map-monitor.sh` | Maps the touchscreen to a monitor in GNOME |
| `tools/` | Research tools: raw capture, frame splitting, tap mapping, hardware-free simulator |
| `captures/` | Raw USB recordings from the reverse engineering (gzip) |
| `settings.json` | Your settings and screen calibration (created by the demo; local, not in git) |
| `presets.json` | Your saved presets (created by the full page; local, not in git) |

## Requirements

- Linux with systemd. Tested on Ubuntu with GNOME 50 on Wayland.
- Python 3 with NumPy, PyUSB and python-evdev:

  ```bash
  sudo apt install python3-numpy python3-usb python3-evdev
  ```

- The touchscreen connected by USB. The display mapping uses GNOME; on other
  desktops the driver still works but you have to map the touchscreen yourself.

## Installation

```bash
tar -xzf mtouch2-driver.tar.gz -C ~        # if you received the archive
~/mtouch2-driver/install.sh                 # run as your normal user, not with sudo
```

The installer:

1. **Installs a udev rule** (`/etc/udev/rules.d/70-mtouch2.rules`, asks for your
   `sudo` password). It lets your user read the touchscreen and lets the
   logged-in desktop user create virtual input devices (`/dev/uinput`). The file
   must sort before `73-seat-late.rules`, which is why it is numbered 70.
2. **Installs and starts the user service `mtouch2`**
   (`~/.config/systemd/user/mtouch2.service`). It starts at login and restarts
   3 seconds after it stops.
3. **Maps the touchscreen to the first external monitor**, or to the one you
   name: `./install.sh --monitor DP-1`.

Keep your hands off the touchscreen for about 2 seconds whenever the driver
starts: it learns the idle level of every sensor cell.

## Everyday use

| Task | Command |
|---|---|
| Check the driver | `systemctl --user status mtouch2` |
| Follow its log | `journalctl --user -u mtouch2 -f` |
| Pause / resume it | `systemctl --user stop mtouch2` / `systemctl --user start mtouch2` |
| Restart it (e.g. after updating the files) | `systemctl --user restart mtouch2` |
| Turn desktop touch off (touch only in the demo pages) | `systemctl --user disable --now mtouch2` |
| Turn desktop touch back on | `systemctl --user enable --now mtouch2` |
| List monitors | `~/mtouch2-driver/map-monitor.sh --list` |
| Map to another monitor | `~/mtouch2-driver/map-monitor.sh DP-1` |
| Remove the mapping | `~/mtouch2-driver/map-monitor.sh --clear` |
| Uninstall | `~/mtouch2-driver/uninstall.sh` |

Only one program can read the touchscreen at a time. While the driver service
runs, the demo cannot open the screen (and vice versa); the demo tells you so.

## Screen calibration

If touches land away from your finger, calibrate:

```bash
~/mtouch2-driver/calibrate.sh
```

1. The script pauses the driver (so your taps don't click anything), starts the
   demo server and opens `http://localhost:8791/calibrate` in your browser.
2. Drag the browser window onto the touchscreen and click **Start**. Press F11
   if the page doesn't go full screen.
3. Tap the centre of each of the 9 targets **firmly, twice**. If the two taps
   disagree, the page asks for another.
4. Review the result: each target shows its remaining error. Press **Enter** to
   save, **Backspace** to redo a target, **R** to start over, **Esc** to cancel.
5. Go back to the terminal and press **Ctrl+C**; the driver restarts with the
   calibration.

The calibration is a perspective correction (offset, scale, rotation and skew),
stored as `calibration` in `settings.json`. Presets and *Reset to defaults*
keep it. Changing a flip setting clears it, because it was fitted for the old
orientation; calibrate again afterwards.

Expect accuracy of roughly one sensor cell. The sensor grid is 63 × 64 cells, so
on a 55" screen one cell is about 2 cm.

## Tuning with the demo

```bash
systemctl --user stop mtouch2
python3 ~/mtouch2-driver/demo.py            # open http://localhost:8791
# ... tune, then Ctrl+C
systemctl --user start mtouch2
```

Use **Ctrl+C** to stop the demo, not Ctrl+Z: Ctrl+Z only pauses it, and a
paused demo keeps holding the touchscreen and port 8791. Use `--port N` to pick
another port.

The default page (`demo.html`) is the simple single-touch view: strength meter,
idle and touch measurements with a suggested threshold, sliders for threshold,
touch size, press confirmation, release delay, smoothing and dead zone, flip
options, the sensor heatmap and a drawing of the current stroke. Its *Reset to
defaults* returns to threshold 6, 2 cells, 1-frame press, 16-frame release,
85 % smoothing and 1.25 % dead zone, and keeps the screen calibration.

The full page (`demo-full.html`) has every setting. To use it, swap it in and
restart the demo:

```bash
cd ~/mtouch2-driver && cp demo.html demo-simple.html && cp demo-full.html demo.html
```

The full page shows:

- **Touch strength meter** with the detection threshold marked, so you can see
  how firmly you need to press.
- **Idle test (5 s, hands off)**: measures noise and counts false touches with
  the current settings. This is the main number for comparing configurations.
- **Measure your touches (3 s)**: records typical touch strength; with the idle
  test it suggests a threshold.
- **Presets**: *Defaults*, *Strict multi-touch*, *Sensitive single touch*,
  *Taps only, low noise*, plus your own saved presets. Loading one resets the
  results panel.
- **Results**: touches per minute, very short touches (< 150 ms, usually
  noise), median touch length, most fingers at once, frames rejected as
  interference, clusters filtered out.
- **Sensor grid** heatmap and a **touch drawing** with one colour per finger.

Settings apply immediately and are saved to `settings.json`. The running driver
reloads that file automatically within a second.

### Settings

| Group | Setting | Effect |
|---|---|---|
| Detection | Touch threshold | Strength needed to count as a touch |
| | Minimum / maximum touch size | Clusters smaller or larger than this are ignored |
| | Signal direction | Count rises, drops, or both |
| Noise filtering | Temporal filter | Median over N frames; removes flicker, adds lag |
| | Interference rejection | Skip frames where too many cells light up at once |
| | Edge dead band | Ignore cells along the borders |
| | Stuck-spot removal | Learn a spot that stays on for N seconds as the new idle level |
| | Drift tracking speed | How fast the idle level follows slow drift |
| | Noise floor\*, Glitchy-cell masking\* | How noisy cells are handled |
| Timing | Press confirmation | How long a touch must last before it counts |
| | Release delay | How long the signal may drop out before the touch ends |
| Tracking | Smoothing, dead zone | Steadier positions vs. lag; ignore tiny moves |
| | Hold sensitivity | A finger already down only needs this share of the threshold |
| Multi-touch | Maximum fingers | Simultaneous touches reported (1–10) |
| | Extra finger strength / confirmation | Extra fingers must be stronger and last longer (fights phantom fingers) |
| | Minimum finger spacing | Closer touches are merged into one finger |
| | Finger tracking range | How far a finger may move between frames and keep its identity |
| Orientation | Flip left/right, flip top/bottom | Fix a mirrored touchscreen |

\* Applies after **Recalibrate baseline**.

If you get phantom touches, start from **Strict multi-touch**, run the idle
test, and raise *Touch threshold* or *Extra finger strength* until it reports
0 false touches.

## How it works

- **USB data.** The controller streams on bulk endpoint `0x88` at about 64
  frames per second (~267 KB/s). Each frame is 65 packets of 64 bytes: a
  constant header packet (starting `ce 92 5a ab ec 91 ec 29`), a status packet,
  then 63 rows × 64 columns of 8-bit sensor values. Row 0 is the top edge;
  column 63 is the left edge. The driver only reads; it never sends commands to
  the device.
- **Detection.** At startup the driver learns each cell's idle level and noise
  (2 s calibration). Each frame is median-filtered over a few frames and
  compared with that baseline, normalised by each cell's own noise. A touch
  moves a small cluster of cells up or down; every separate cluster is one
  finger, positioned at its weighted centre. About a third of the cells flicker
  and are masked out.
- **Tracking.** Fingers are matched frame to frame by nearest position, with
  per-finger press confirmation and release delay, so a one-frame glitch never
  becomes a touch and lifting one finger doesn't end the others.
- **Output.** The driver creates a virtual touchscreen through `/dev/uinput`
  using the Linux multi-touch protocol (slots and tracking IDs), plus a
  single-touch position for older applications. GNOME maps it to a monitor
  through the setting
  `org.gnome.desktop.peripherals.touchscreen:/org/gnome/desktop/peripherals/touchscreens/0547:2001/ output`.

## Research tools and captures

The protocol was worked out from raw recordings. The tools here let you repeat
or extend that work (they need the touchscreen free, i.e. driver and demo stopped):

| Tool | Use |
|---|---|
| `tools/capture.py SECONDS OUT.bin` | Record the raw stream from endpoint 0x88 |
| `tools/frames.py CAPTURE.bin[.gz] [OUT.npy]` | Align frames on the header and report per-packet noise |
| `tools/tapmap.py CAPTURE.bin[.gz]` | Find the cells that respond to ~1 Hz taps (how the grid orientation was found) |
| `tools/simulate.py [fingers\|calibration]` | Run the demo on a simulated touchscreen (port 8792), with its own temporary settings |

Recordings in `captures/` (each ~64 frames/s):

| File | What was happening |
|---|---|
| `idle.bin.gz`, `idle2.bin.gz` | Nothing touching (5 s each, a few minutes apart: shows baseline drift) |
| `tl.bin.gz` | Finger held on the top-left corner (10 s) |
| `top.bin.gz` | Finger dragged slowly along the top edge (12 s) |
| `hold.bin.gz` | 3 s idle, then a finger held still on the top-left (12 s): no measurable change |
| `tap.bin.gz` | Firm taps at ~1 Hz in the centre (18 s): response at row ~29, column 32 |
| `tap_tl.bin.gz` | Firm taps at ~1 Hz top-left (18 s): response at rows 2–6, columns 60–62 |

## Hardware notes

The touch frame appears to be the one on the multi-touch table described in M. R. Hossain,
*Extending Domain-Specific Modeling Editors with Multi-Touch Interactions*
(Université de Montréal, 2021), section 4.2: a 55" Philips BDL5530QI screen
with polycarbonate glass and touch foil, driven by an HP Z230 running Windows 10.
That work used the touch screen through Windows and Chrome touch events
(Hammer.js); it does not describe the driver. A Windows machine with the
vendor's driver is the most direct way to learn the missing start command (see
below).

## Limitations

- **Weak signal for resting fingers.** Taps produce a clear signal; a finger
  held still produces little or none. The sensing hardware probably needs a
  start command from the vendor's Windows driver to run at full strength. With
  the Windows driver files or a USB capture of them (Wireshark + USBPcap), that
  command could be added.
- **Coarse resolution.** 63 × 64 sensor cells across the whole screen.
- **No automatic reconnect.** If the touchscreen disconnects (for example a USB
  hub reset), the demo stops working and must be restarted. The driver service
  exits and systemd restarts it after 3 seconds.
- **GNOME only for display mapping.** On X11 desktops use
  `xinput map-to-output "TouchPlanet MTouch2" <output>` instead of
  `map-monitor.sh`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Resource busy` | Another program has the touchscreen: the driver service, a demo, or a demo paused with Ctrl+Z (`pgrep -af mtouch2`; resume a paused one with `fg`, then Ctrl+C) |
| `Address already in use` | Port 8791 is taken; stop the other demo or use `--port` |
| `/dev/uinput cannot be opened for writing` | Rerun `install.sh`; check the rule is `70-mtouch2.rules`, not `99-…` |
| Nothing happens on the desktop | `systemctl --user status mtouch2` must be *active*; if a `calibrate.sh` is still waiting, press Ctrl+C in it |
| Touches land on the laptop screen | `~/mtouch2-driver/map-monitor.sh DP-1` (use `--list` for names) |
| Touches mirrored | Flip settings in the demo, then calibrate again |
| Touches offset | `~/mtouch2-driver/calibrate.sh` |
| Phantom touches | Strict multi-touch preset, idle test, raise threshold |
| Real taps missed | Lower *Touch threshold* a little; check the strength meter while tapping |
