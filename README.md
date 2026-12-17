# MTouch2 userspace touchscreen driver

This branch adds **experimental macOS support**: the USB demo and calibration
tool, plus calibrated pointer output, relative trackpad control and scrolling. Linux retains virtual
multi-touch output. macOS pointer output does **not** create native multi-touch
events or system gestures. See [the feasibility assessment](MACOS.md).

## Start here on macOS

Use a regular Terminal window. The repository's `main` branch is only a
placeholder; this work branches from `add-mtouch2-driver`.

```bash
cd mtouch2-driver
brew install libusb
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

1. Connect both the controller's USB cable and the display's video cable. Power
   the screen on. The controller must enumerate as `0547:2001`.
2. Check USB reading without moving the pointer:

   ```bash
   .venv/bin/python mtouch2d.py --debug --seconds 20
   ```

   Keep hands off for the first two seconds, then try firm taps. You should see
   press/release events. `not found` means the USB controller is not visible;
   the display's HDMI cable alone does not connect the touch controller.
3. Check the live demo: `.venv/bin/python demo.py`, then open
   `http://127.0.0.1:8791`. Stop it with Ctrl+C when finished. For the full tuning
   page, use the instructions below. The demo receives USB touches directly;
   macOS/browser native touch support is not required.
4. Calibrate: `./calibrate.sh`. Move the browser onto the touchscreen, click
   Start and allow full screen. For each target, press Space to arm it, tap
   twice with a pause between taps, then press Enter to confirm both taps were
   yours. Backspace discards unwanted samples. Save the final result, then
   press Ctrl+C in the terminal. Stop any pointer driver first;
   on Mac it runs manually and this script does not stop it for you.
5. Enable the terminal/Python process under **System Settings → Privacy &
   Security → Accessibility**. Restart the terminal/command if needed. List
   displays, then open the Mac control panel:

   ```bash
   .venv/bin/python mtouch2d.py --list-displays
   bash tools/build-keyboard.sh           # builds the optional floating touch keyboard
   .venv/bin/python tools/macos_control.py
   ```

   Open `http://127.0.0.1:8793`. Touchscreen is the startup default. Select the
   display and press **Start**. Trackpad/scroll are temporary alternatives;
   restarting the controller returns to touchscreen mode.
   Leave the screen untouched for about **12 seconds**: calibration is followed
   by a quiet-sensor check before input is enabled. A failed check leaves input
   off and explains why; press Start again only after the screen is untouched.
   **Stop input** stops the driver and releases the button. Stop before changing
   speeds/mode or running calibration. Moving your normal mouse pauses sensor
   input until all fingers lift, so you can recover without unplugging USB.
   With several displays, explicit selection is required; verify the ID after
   reconnecting displays. No login service is installed on macOS.

After setup, double-click **Start MTouch2.command** in Finder to open the controls.
It reuses an existing controller or starts one in a terminal. Keep that terminal
open; Ctrl+C stops its controller. Terminal needs Accessibility permission when
it launches the driver, even if Visual Studio Code already has that permission.

### Checking random clicks

The control page shows emitted touch clicks and noise pauses. After Start, leave
the screen untouched and check that clicks remain at zero (counters update about
every 15 seconds). Broad interference or three simultaneous blobs pause input
until there has been one continuous second without contacts. Unsupported palm
or three-finger input is also rejected this way. An idle check cannot guarantee
that noise will not develop later.

For a longer diagnostic, press **Stop input**, then run:

```bash
.venv/bin/python tools/diagnose_idle.py --seconds 600
.venv/bin/python tools/replay_idle.py .build/idle-diagnostic.json
```

Keep the screen untouched throughout the diagnostic. It never sends desktop
input or changes calibration. Reports contain sensor contact coordinates and
stay in ignored `.build/`. USB errors stop the test without reconnecting.

### Mac input modes

| Mode | Behaviour |
|---|---|
| Trackpad | One finger moves the existing cursor relatively; a short tap clicks. Two fingers scroll. Tap, then quickly tap again and hold to drag. Relative movement can cross monitors. |
| Touchscreen | Confirms a stable touch before clicking on lift. A deliberate movement starts a drag; two fingers switch to scrolling. Lift both to start another gesture. |
| Scroll | One finger scrolls the window under the cursor without clicking. Use this if two-finger detection is unreliable. |

The control panel has pointer/scroll speeds, reverse scrolling, and a faster
response option. The latter lowers smoothing and release delay while requiring
firmer press confirmation; it preserves calibration and the main settings file.
Speeds and keyboard preferences are stored in local `settings.macos.json`. These are mouse and
scroll-wheel gestures, not native pinch/rotate or system multi-finger gestures.
The sensor's weak held-finger signal can still interrupt a long drag.

### Automatic on-screen keyboard

In touchscreen mode, **Automatic** shows the floating keyboard when an app
exposes a focused text field through macOS Accessibility. It hides after focus
moves to a non-text control. **Always visible** is a fallback for custom editors;
**Off** disables the helper. Press Stop input before changing this option.
The control page includes a text box for trying it.
Its **Show keyboard** and **Hide keyboard** buttons work without stopping
touchscreen input. These are manual overrides; Automatic resumes on the next
Start. They are useful when an app does not expose its text fields properly.

The keyboard is a native AppKit/SwiftUI panel that sends keys to the app
you were editing without becoming its keyboard focus. It has a basic English
QWERTY layout, numbers, punctuation, Shift/Caps, Delete, Return, arrows and
modifier keys. Keys are enlarged for the sensor grid. Touch typing accepts one
finger at a time: it confirms a stable key from several readings and clicks that
key's centre when you lift your finger. Extra contacts and short release echoes
are ignored; movement never becomes a drag or scroll. Separate taps still allow
double letters. Move the panel using **Drag here to move** in its header,
or resize it as needed. The panel moves away
from small text fields when it opens, then keeps its position while you type.
The whole visible key rectangle accepts taps. Automatic hiding waits for stable
non-text focus and pauses while the pointer is over the keyboard, so brief
focus changes do not dismiss it. Hide dismisses it until
focus changes (or until restart in Always visible mode).

The optional build uses the Mac's Swift compiler/Xcode command-line tools,
with no extra Python packages. Run `bash tools/build-keyboard.sh` after changing
`macos/TouchKeyboard.swift`; the binary and compiler cache stay in ignored
`.build/`. Accessibility permission must cover the app launching the helper.
It reads focused-element roles and bounds; it does not read field contents,
passwords, the clipboard or physical keyboard input.

Mac apps retain their desktop interfaces. This adds direct mouse-based touch,
scrolling and a popup keyboard; it does not supply iPadOS, predictive typing,
system touch events, or universal support for apps that omit accessibility
metadata. The standard macOS Accessibility Keyboard remains a separate option.

For direct command-line use (Ctrl+C stops input):

```bash
.venv/bin/python mtouch2d.py --display 2 --mode trackpad --responsive
.venv/bin/python mtouch2d.py --display 2 --mode touchscreen --responsive
.venv/bin/python mtouch2d.py --display 2 --mode scroll --scroll-gain 1.5
```

Replace display 2 with the current ID. `--gain` controls relative cursor speed;
`--invert-scroll` reverses the default natural scroll direction. USB read
timeouts suspend output and release a held button until a fresh gesture starts.

Only one reader (driver, demo, calibration or capture) may run at once. No
kernel extension, sudo, or firmware commands are needed for this implementation.
The Linux install/uninstall/monitor scripts reject macOS; use the commands above.

To exercise the UI without a controller:
`.venv/bin/python tools/simulate.py fingers`, then open `http://127.0.0.1:8792`.
To run hardware-free checks: `.venv/bin/python -m unittest discover -s tests -v`.

The original Linux instructions follow.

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
3. For each target, lift your hands, wait half a second and press **Space** to
   arm an 8-second tap window. Tap its centre **firmly, twice**, lifting and
   pausing between taps. Press **Enter** only if both counted taps were yours;
   **Backspace** discards the target's samples. Each target requires explicit
   confirmation before advancing. If the two taps disagree, try again.
4. Review the final result: each target shows its remaining error. Press **Enter** to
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
