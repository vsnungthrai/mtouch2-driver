# CLAUDE.md

Guidance for working on this repository. Read `README.md` for user-facing setup;
this file covers what you need to change the code safely.

## What this is

### macOS branch additions

`codex/macos-calibration` starts from `add-mtouch2-driver`, not the placeholder
`main`. macOS uses the same USB/detection pipeline, with `macos_input.py` for
mouse/scroll CoreGraphics output via stdlib ctypes. Native system multitouch
is not implemented. See `MACOS.md` and the macOS section of `README.md`.
`--list-displays` lists native display IDs; `--display ID` selects pointer output.
`--debug --seconds N` reads without posting events and bounds timeouts as well
as successful reads. Keep the read-only USB and no-reconnect rules below.

Use `.venv/bin/python -m unittest discover -s tests -v` for regression tests.
`fit_homography` now normalises DLT inputs and rejects degenerate data (three
pairs still use affine fitting). Calibration resets raw tracks, bypasses
smoothing/dead zone, and rejects fits above 4% residual or with a horizon across
the sensor rectangle. Full screen is required by the calibration UI.
`calibrate.sh` supports macOS; the other shell scripts explicitly require Linux.
Do not enable desktop pointer output in automated tests; mock the native API.

Mac input modes: `--mode touchscreen|trackpad|scroll`; relative/scroll speeds
use `--gain` and `--scroll-gain`, and `--invert-scroll` reverses scrolling.
`--responsive` applies runtime overrides for smoothing 0.1, deadzone 0.001,
press confirmation 2, release 3, separation 2 and extra-finger confirmation 3.
These overrides survive live reloads and do not overwrite the main settings.
Physical mouse movement suspends sensor output until all fingers lift. USB read
timeouts call the output's `suspend()` to release any held button; no reconnect
was introduced. `tools/macos_control.py` serves start/stop and mode/speed controls
on loopback port 8793, owns at most one driver child, and stores local preferences
in ignored `settings.macos.json`. It starts with input stopped and terminates
its child gracefully on exit. `macos-control.html` is its browser page.

Touchscreen is the controller's startup default even after temporary trackpad
or scroll use. `keyboard` in its preferences is `auto|always|off` (default auto).
In touchscreen mode it owns an optional `.build/mtouch2-keyboard` child as well
as the USB driver. Stop and pointer-driver exit close the helper. Build it with
`bash tools/build-keyboard.sh` from `macos/TouchKeyboard.swift` using installed
Swift/AppKit/SwiftUI; no third-party packages. The nonactivating panel only
queries focused-element roles and bounds, never text values or keystrokes.
Do not add logging of text, passwords or clipboard data. Its `--self-test`
checks show/hide policy without posting keys; `--check` reports permissions.
The helper publishes PID/timestamp/tap and individual key rectangles (no labels)
in ignored `.build/touch-keyboard.json`. Key geometry is rounded to display points
and uses the window's content layout rectangle (without full-size titlebar
overlap) to avoid titlebar offsets. MacPointerDevice accepts one
keyboard finger at a time, confirming a key with at least three matching fresh
readings and 70% of up to five samples, then clicking its centre on release.
Missed frames reset unconfirmed samples. Secondary blobs, ambiguous/short taps
and contacts beginning within 140 ms of release are ignored. Physical takeover,
suspend and hidden/moved key geometry cancel pending taps. Only the middle header
handle moves the panel. General
touchscreen drags require 24 display points of travel before their first move.
Ordinary macOS touches now also need three consistent fresh positions (within
48 display points of their median) before a release click or drag is allowed.
Tap duration is 40 ms–1.2 s, with a 120 ms release-echo interval. Shutdown and
suspension cancel pending taps. A confirmed deliberate drag can exceed 1.2 s.
Mac startup includes a half-second filter settle and an eight-second quiet
check after baseline calibration (`--idle-check`, default 8; 0 explicitly bypasses).
It fails closed on noise, touches or an inadequate stream. Debug/Linux skip it.
Three-plus fresh blobs or detector frame interference suspend Mac output until
one continuous second without contacts. INPUT_STATS contains counts only, no
text/key labels, every 15 seconds; the controller exposes them in /status.
`Start MTouch2.command` / `tools/launch_macos.py` reuse or launch the controller.
`tools/diagnose_idle.py` reads without posting desktop input; `tools/replay_idle.py`
replays its trace through a fake graphics API. Reports remain in ignored .build/.

A userspace Linux driver for the **TouchPlanet MTouch2** USB touch frame
(`0547:2001`, vendor-specific interface class 255, no kernel driver). The
protocol was reverse-engineered from captures; nothing is documented by the
vendor. Plain Python 3 scripts, no package, no build step.

Runtime dependencies (Debian/Ubuntu packages): `python3-numpy`, `python3-usb`
(PyUSB 1.2), `python3-evdev`. Nothing else; do not add dependencies without
asking.

## Hard rules

- **Never write to the device.** The code only reads bulk endpoint `0x88` and
  calls `set_configuration()` / `claim_interface(0)`. Do not send bulk OUT data
  (endpoints `0x02`, `0x04`) or vendor control requests: the chip is an Anchor
  EZ-USB derivative and unknown commands could rewrite its firmware/EEPROM.
  (A read-only vendor request `0xC0/0xA0` was tried once; it returns cycling
  status words `03 30` / `01 fd` / `12 00`, not memory.)
- **Only one process may read the touchscreen.** The driver service, the demo
  and `tools/capture.py` are mutually exclusive (`USBError: Resource busy`).
  Stop the service before running anything else:
  `systemctl --user stop mtouch2`.
- **Do not reintroduce automatic USB reconnect** in `FrameReader`. It was
  implemented and then deliberately reverted by the owner. Current behaviour on
  a disconnect: the driver raises, exits, and systemd restarts it after 3 s; the
  demo's worker thread dies and the demo must be restarted.
- **Do not commit local state**: `settings.json`, `settings.*.json`,
  `presets.json`, `*.npy`, `__pycache__/` are in `.gitignore`. The screen
  calibration in `settings.json` is specific to one installation.
- Keep `demo.py` serving on `127.0.0.1` only.

## Files

| File | Role |
|---|---|
| `mtouch2d.py` | Driver and shared library: `Settings`, `FrameReader`, `TouchDetector`, `Tracker`, `MultiTouchDevice`, `to_screen`, `fit_homography`, `apply_homography`, `main()` |
| `demo.py` | HTTP server (stdlib `ThreadingHTTPServer`) + worker thread; imports `mtouch2d` |
| `demo.html` | Page served at `/`: simple single-touch view (meter, measurements, 6 sliders, flips) |
| `demo-full.html` | Full tuning page (grouped settings, presets, stats, multi-touch). **Not served by any route**; users swap it in as `demo.html` |
| `calibrate.html` | Page served at `/calibrate`: 9-target screen calibration |
| `calibrate.sh` | Stops the service, runs the demo, opens `/calibrate`, restarts the service on exit only if it is enabled |
| `install.sh` / `uninstall.sh` | udev rule (sudo), systemd user unit, GNOME mapping |
| `map-monitor.sh` | Sets/clears the GNOME touchscreen→monitor mapping |
| `tools/` | `capture.py`, `frames.py`, `tapmap.py`, `simulate.py` (see below) |
| `captures/*.bin.gz` | Raw endpoint-0x88 recordings used for the reverse engineering |

## Protocol facts (verified on hardware)

- Stream: bulk IN `0x88`, ~267 kB/s, **64 frames/s**. Endpoint `0x86` sends nothing.
- Frame: **65 packets × 64 bytes = 4160 bytes**. Packet 0 is a constant header
  starting `ce 92 5a ab ec 91 ec 29` (`HEADER_SIG`); packet 1 is status (mostly
  zeros); packets 2–64 are a **63 rows × 64 columns** grid of uint8 readings.
- Orientation: **row 0 = top edge, column 63 = left edge** (columns are
  mirrored). Found with `tools/tapmap.py` on `captures/tap.bin.gz` (centre →
  row ~29, col 32) and `captures/tap_tl.bin.gz` (top-left → rows 2–6, cols 60–62).
- Each column has its own fixed offset (neighbouring columns differ by ~80);
  values are smooth down a column. Not scrambled (XOR with the header makes it worse).
- At idle most cells are perfectly constant; about a third flicker between a
  few discrete levels and are masked at calibration (~1500 of 4032 cells).
- A firm tap moves a small cluster by roughly ±4–12 units, **up or down
  depending on the cell**. A finger held still produces **no measurable change**
  (`captures/hold.bin.gz`). The likely cause is that sensing needs a start
  command from the vendor's Windows driver; this is the main open problem.
- The baseline drifts over minutes: always compare against a baseline taken in
  the same session, never against an old recording.
- The touchscreen sits behind a USB-C hub on the development machine and has
  dropped off the bus during hub resets (`Errno 5 Input/Output Error`).

## Pipeline (`mtouch2d.py`)

1. `FrameReader.frames()` aligns on `HEADER_SIG` and yields `float32` 63×64 frames.
2. `TouchDetector.calibrate(frames)` (128 frames = 2 s, hands off): per-cell
   median baseline, noise `sd = max(1.4826·MAD, noise_floor)`, glitch mask =
   cells exceeding 8·sd in more than `glitch_mask` of the frames.
3. `TouchDetector.update(frame, hold)`: temporal median over `temporal_frames`
   → `(m − base)/sd` with glitch cells and the edge band zeroed → polarity →
   threshold (× `hysteresis` within `HOLD_RADIUS` of fingers in `hold`) →
   reject the frame if `active_cells > frame_reject_cells` → 8-connected
   components with `k ≤ size ≤ max_cells`, where `k = min(min_cells, 9)` →
   merge blobs closer than
   `min_separation` → extra-finger rule (`extra_finger_factor`) → keep
   `max_touches`. Baseline moves by `baseline_rate` outside accepted touch
   regions (a square of radius `HOLD_RADIUS` around each blob); rejected isolated
   spikes still adapt. A held touch no longer freezes the entire panel's
   baseline. Cells active longer than `stuck_seconds` are absorbed into it.
   `self.strength` (meter value) is the highest level reached by `min_cells`
   cells within one 3×3 neighbourhood, comparable with `threshold`.
4. `Tracker.step(blobs)`: greedy nearest-neighbour matching within `max_jump`;
   press after `press_frames` hits (`extra_press_frames` if another finger is
   down); release after `release_frames` misses; slots 0..`max_touches`−1.
   `tracker.raw = True` reports uncalibrated positions (used while calibrating).
5. `to_screen(row, col, settings, raw)`: grid → 0..1, flips, then the
   `calibration` homography unless `raw`; clamped.
6. `MultiTouchDevice.report(events, active)`: uinput, MT protocol B
   (`ABS_MT_SLOT`, `ABS_MT_TRACKING_ID`, `ABS_MT_POSITION_X/Y`, range 0..4095)
   plus `BTN_TOUCH` and `ABS_X/Y` of the lowest slot. `INPUT_PROP_DIRECT`, no
   `BTN_TOOL_*` (those make libinput treat it as a touchpad).

`main()` reloads `settings.json` when its mtime changes (checked once per second).

## Settings

- Single source of truth: `Settings` dataclass in `mtouch2d.py` (defaults,
  `LIMITS` for clamping, `RECALIBRATE = ("noise_floor", "glitch_mask")`, which
  only take effect at the next `calibrate()`).
- `Settings.update()` ignores unknown keys, clamps numbers to `LIMITS`, and
  validates `calibration` (9 finite numbers, invertible). Any new numeric field
  **must** get a `LIMITS` entry or `update()` raises `KeyError`.
- Current defaults (chosen by the owner): `threshold 6.0`, `min_cells 2`,
  `press_frames 1`, `release_frames 16`, `smoothing 0.85`, `deadzone 0.0125`.
  `demo.html` duplicates these six values in its JS `DEFAULTS`; keep both in
  sync. `demo-full.html` reads defaults from `GET /settings`.
- Screen geometry (`calibration`, `flip_x`, `flip_y`, `GEOMETRY_KEYS` in
  `demo.py`) survives preset loads and "Reset to defaults". Changing a flip
  without passing `calibration` resets the calibration to identity
  (`apply_settings` in `demo.py`).
- Built-in presets live in `demo.py` (`BUILTIN_PRESETS`); a preset = defaults +
  its values. User presets go to `presets.json`.

## demo.py HTTP API (port 8791, `--port N`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | `demo.html` (read once at startup: **restart the demo after editing it**) |
| GET | `/calibrate` | `calibrate.html` (read on each request) |
| GET | `/settings` | `{settings, limits, defaults}` |
| POST | `/settings` | partial update, saved to `settings.json` |
| GET | `/stream` | Server-Sent Events, ~20/s: `z` (63×64 signed deviation, clipped ±60), `strength`, `active_cells`, `touches`, `candidates`, `trails`, `hits`, `stats`, `fps`, `masked`, `status`, `needs_recal`, `measuring`, `measure_progress`, `measured`, `calibration`, `calibrated` |
| POST | `/recalibrate` | re-learn the baseline |
| POST | `/measure/idle`, `/measure/touch` | 5 s hands-off test (also counts false touches) / 3 s touch strength |
| POST | `/calibration/start\|arm\|confirm\|back\|cancel\|save\|clear` | 9-target calibration; arm each target, confirm its two taps explicitly |
| GET / POST | `/presets`, `/presets/save\|load\|delete` | presets |
| POST | `/stats/reset` | reset the results panel |

`main()` binds the port and opens the touchscreen **before** starting the
worker, and exits with a clear message if either is busy (it detects the
`mtouch2` service via `systemctl --user is-active`).

## Installation details that matter

- udev rule file **must be numbered below 73** (`70-mtouch2.rules`):
  `73-seat-late.rules` turns the `uaccess` tag into the user ACL on
  `/dev/uinput`. A `99-` rule tags the node but never grants access.
- Service: `~/.config/systemd/user/mtouch2.service`, `Restart=always`,
  `RestartSec=3`, `WantedBy=default.target`. Desktop-wide touch is on only when
  the service is enabled and running.
- GNOME (Wayland) mapping key:
  `org.gnome.desktop.peripherals.touchscreen:/org/gnome/desktop/peripherals/touchscreens/0547:2001/ output`
  = `[vendor, product, serial]` from Mutter's `DisplayConfig.GetCurrentState`.

## Verifying changes

The macOS branch adds regression tests (`.venv/bin/python -m unittest discover
-s tests -v`). Also use these, from the repo root:

```bash
python3 -c "import ast; [ast.parse(open(f).read()) for f in ('mtouch2d.py', 'demo.py')]"
for f in install.sh uninstall.sh map-monitor.sh calibrate.sh; do bash -n "$f" || echo "$f"; done
python3 tools/tapmap.py captures/tap.bin.gz        # expect (29, 32) first
python3 tools/tapmap.py captures/tap_tl.bin.gz     # expect (4, 62) first
python3 tools/simulate.py fingers                  # UI without hardware, port 8792
python3 tools/simulate.py calibration              # open :8792/calibrate; Start, then Space/Enter per target
```

`tools/simulate.py` runs a copy of the demo in a temporary directory with its
own `settings.json`, so the real settings are never touched. In
`calibration` mode the saved matrix should match `DISTORTION` in that file.

For hardware tests: `python3 mtouch2d.py --debug --seconds 20` prints
press/release events without creating an input device (service stopped first).
Keep hands off the screen for the first 2 s of every start.

## Open problems

1. **Start command.** Holding a finger still is not sensed. Capturing the
   vendor's Windows driver traffic (Wireshark + USBPcap) or its `.inf/.sys`
   files is the way forward; the hardware appears to match the multi-touch
   table in Hossain (Université de Montréal, 2021), which ran Windows 10.
2. **Resolution** is limited to the 63 × 64 grid (~2 cm per cell on 55").
3. **Noise:** some cells give strong false readings (idle peaks up to ~70 seen);
   the current permissive defaults produce false touches.
