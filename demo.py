#!/usr/bin/env python3
"""Live demo, calibration and configuration-testing UI for the MTouch2 touchscreen.

Runs a background thread that reads frames with mtouch2d.FrameReader, feeds
mtouch2d.TouchDetector and mtouch2d.Tracker, and serves a single web page
(default http://localhost:8791, change with --port) that receives the state as
Server-Sent Events (~20 updates per second).

Endpoints:
    GET  /settings          current settings + limits
    POST /settings          update some settings (applied live, saved to settings.json)
    POST /recalibrate       re-learn the idle baseline (keep the screen untouched)
    POST /measure/idle      5 s hands-off test: noise strength and false touches
    POST /measure/touch     3 s of the user's touches: typical touch strength
    GET  /presets           built-in and saved presets
    POST /presets/save      {"name"}: save current settings as a preset (presets.json)
    POST /presets/load      {"name"}: apply a preset (defaults + preset values)
    POST /presets/delete    {"name"}: delete a saved preset
    POST /stats/reset       restart the touch statistics
    GET  /calibrate         full-screen screen-calibration page
    POST /calibration/start|back|cancel|save|clear
                            9-target screen calibration; save stores the fitted
                            transform in settings.json, clear removes it
Only reads from the device.
"""

import json
import sys
import threading
import time
from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

import mtouch2d

PORT = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8791
HERE = Path(__file__).parent
PAGE = (HERE / "demo.html").read_bytes()
CAL_PAGE = HERE / "calibrate.html"
GEOMETRY_KEYS = ("calibration", "flip_x", "flip_y")
CAL_TARGETS = [[x, y] for y in (0.1, 0.5, 0.9) for x in (0.1, 0.5, 0.9)]
CAL_TAPS = 2  # agreeing taps needed per target
CAL_AGREE = 0.06  # taps further apart than this (fraction of screen) are retaken
CAL_MAX_ERROR = 0.04  # reject fits with a residual above 4% of the screen
CAL_QUIET_SECONDS = 0.4
CAL_ARM_SECONDS = 8.0
CAL_MAX_TAP_SECONDS = 1.5


class Calibration:
    """Collects raw touch positions for on-screen targets and fits the screen transform."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.active = False
        self.idx = 0
        self.samples = [[] for _ in CAL_TARGETS]
        self.points = [None] * len(CAL_TARGETS)  # accepted raw position per target
        self.result = None
        self.message = ""
        self.armed_until = 0.0
        self.awaiting_confirmation = False
        self.last_activity = time.monotonic()
        self.episode = None
        self.rejected = 0

    @property
    def collecting(self):
        return self.active and self.idx < len(CAL_TARGETS)

    @property
    def accepting(self):
        return (self.collecting and not self.awaiting_confirmation
                and time.monotonic() < self.armed_until)

    def start(self):
        self.reset()
        self.active = True
        self.message = "Lift your hands, then press Space to arm this target"

    def arm(self, now=None):
        now = time.monotonic() if now is None else now
        if not self.collecting or self.awaiting_confirmation:
            raise ValueError("Confirm this target with Enter or redo it with Backspace")
        if now - self.last_activity < CAL_QUIET_SECONDS:
            raise ValueError("Wait for a quiet gap with all fingers lifted, then press Space")
        self.armed_until = now + CAL_ARM_SECONDS
        self.episode = None
        self.message = "Armed: tap this target twice, lifting fully between taps"

    def observe(self, events, active, now=None):
        """Accept at most one sample per isolated, fresh press-to-release episode.

        Called once per sensor frame, not once per release event. Multiple
        fingers releasing in the same frame can never masquerade as two taps.
        """
        now = time.monotonic() if now is None else now
        quiet_for = now - self.last_activity
        if events or active:
            self.last_activity = now
        if not self.collecting or self.awaiting_confirmation:
            self.episode = None
            return
        if now >= self.armed_until:
            if self.armed_until:
                self.message = "Tap window expired. Lift, then press Space to arm again"
            self.armed_until = 0.0
            self.episode = None
            return
        presses = [e for e in events if e['type'] == 'press']
        if self.episode is None and (presses or active):
            valid = len(presses) == 1 and len(active) == 1 and quiet_for >= CAL_QUIET_SECONDS
            self.episode = {"id": presses[0]['id'] if presses else None,
                            "started": now, "points": [], "invalid": not valid}
        episode = self.episode
        if episode is None:
            return
        for e in events:
            if e['id'] != episode['id']:
                episode['invalid'] = True
            elif e['type'] in ('press', 'release'):
                episode['points'].append([e['x'], e['y']])
        for t in active:
            if t.id != episode['id']:
                episode['invalid'] = True
            else:
                episode['points'].append([t.x, t.y])
        if active:
            return
        self.episode = None
        points = np.asarray(episode['points'])
        valid = (not episode['invalid'] and len(points) > 0
                 and now - episode['started'] <= CAL_MAX_TAP_SECONDS
                 and np.max(np.ptp(points, axis=0)) <= CAL_AGREE)
        if valid:
            self.add_sample(np.median(points, axis=0))
        else:
            self.rejected += 1
            self.message = "Ignored overlapping, unsettled or unstable touch. Lift, then tap again"

    def add_sample(self, xy):
        if not self.collecting or self.awaiting_confirmation:
            return
        s = self.samples[self.idx]
        s.append([float(xy[0]), float(xy[1])])
        if len(s) < CAL_TAPS:
            self.message = f"Good - tap the same target again ({len(s)}/{CAL_TAPS})"
            return
        pts = np.array(s[-CAL_TAPS:])
        if np.max(np.ptp(pts, axis=0)) > CAL_AGREE:
            del s[:-1]  # taps disagree: keep only the newest and ask for another
            self.message = "Those taps didn't agree - tap the target again"
            return
        self.awaiting_confirmation = True
        self.armed_until = 0.0
        self.message = "Two taps recorded. Enter confirms this target; Backspace discards them"

    def confirm(self):
        if not self.collecting or not self.awaiting_confirmation:
            raise ValueError("Two agreeing taps must be recorded before confirming")
        self.points[self.idx] = np.median(self.samples[self.idx][-CAL_TAPS:], axis=0).tolist()
        self.idx += 1
        self.awaiting_confirmation = False
        self.armed_until = 0.0
        self.episode = None
        if self.collecting:
            self.message = "Target confirmed. Lift, then press Space to arm the next target"
        else:
            self.fit()

    def back(self):
        """Redo a target: the current one if it has taps, otherwise the previous one."""
        if not self.active:
            return
        if self.idx >= len(CAL_TARGETS):  # finished: reopen the last target
            self.result = None
            self.idx = len(CAL_TARGETS) - 1
        elif not self.samples[self.idx] and self.idx > 0:
            self.idx -= 1
        self.samples[self.idx] = []
        self.points[self.idx] = None
        self.awaiting_confirmation = False
        self.armed_until = 0.0
        self.episode = None
        self.last_activity = time.monotonic()
        self.message = "Target cleared. Lift, then press Space to arm it"

    def fit(self):
        src, dst = self.points, CAL_TARGETS
        try:
            h = mtouch2d.fit_homography(src, dst)
        except ValueError as exc:
            self.result = {"valid": False, "reason": str(exc)}
            self.message = "Calibration failed - redo targets or start over"
            return
        fitted = [mtouch2d.apply_homography(h, x, y) for x, y in src]
        err = [float(np.hypot(fx - tx, fy - ty)) for (fx, fy), (tx, ty) in zip(fitted, dst)]
        # The denominator is linear: consistent sign at the corners guarantees
        # there is no perspective horizon anywhere inside the sensor rectangle.
        w = [h[6] * x + h[7] * y + h[8] for x, y in ((0, 0), (1, 0), (0, 1), (1, 1))]
        valid = (min(w) > 1e-6 or max(w) < -1e-6) and max(err) <= CAL_MAX_ERROR
        self.result = {"matrix": h, "errors": err, "max": max(err), "mean": float(np.mean(err)),
                       "valid": bool(valid), "reason": "" if valid else "Unreliable fit: redo the targets or start over"}
        self.message = "Done - review and save" if valid else self.result["reason"]

    def as_dict(self):
        return {"active": self.active, "idx": self.idx, "total": len(CAL_TARGETS), "targets": CAL_TARGETS,
                "taps": [len(s) for s in self.samples], "need": CAL_TAPS, "message": self.message,
                "armed": self.accepting, "awaiting_confirmation": self.awaiting_confirmation,
                "can_arm": (self.collecting and not self.awaiting_confirmation
                            and time.monotonic() - self.last_activity >= CAL_QUIET_SECONDS),
                "rejected": self.rejected,
                "result": self.result}
PRESETS_FILE = HERE / "presets.json"
MEASURE_FRAMES = {"idle": 5 * mtouch2d.FPS, "touch": 3 * mtouch2d.FPS}
SHORT_TOUCH = 0.15  # seconds; touches shorter than this are counted as likely false

BUILTIN_PRESETS = {
    "Defaults": {},
    "Strict multi-touch": {
        "threshold": 10, "min_cells": 3, "max_cells": 40, "temporal_frames": 3,
        "frame_reject_cells": 120, "stuck_seconds": 10, "press_frames": 3, "release_frames": 5,
        "hysteresis": 0.7, "max_touches": 5, "min_separation": 6, "max_jump": 0.15,
        "extra_finger_factor": 1.6, "extra_press_frames": 5,
    },
    "Sensitive single touch": {
        "threshold": 6, "min_cells": 2, "press_frames": 2, "release_frames": 6,
        "hysteresis": 0.6, "smoothing": 0.7, "max_touches": 1,
    },
    "Taps only, low noise": {
        "threshold": 12, "min_cells": 4, "temporal_frames": 5, "frame_reject_cells": 100,
        "press_frames": 3, "release_frames": 3, "max_touches": 2,
        "extra_finger_factor": 2.0, "extra_press_frames": 6,
    },
}


def load_user_presets():
    if PRESETS_FILE.exists():
        try:
            return json.loads(PRESETS_FILE.read_text())
        except ValueError:
            return {}
    return {}


class Stats:
    """Touch statistics since the last reset, used to compare configurations."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.since = time.time()
        self.frames = 0
        self.presses = 0
        self.short = 0
        self.durations = []
        self.max_fingers = 0
        self.rejected_frames = 0
        self.dropped = 0
        self.down_since = {}

    def frame(self, det, events, fingers_down):
        self.frames += 1
        self.rejected_frames += det.rejected
        self.dropped += det.dropped
        self.max_fingers = max(self.max_fingers, fingers_down)
        now = time.time()
        for ev in events:
            if ev["type"] == "press":
                self.presses += 1
                self.down_since[ev["id"]] = now
            elif ev["type"] == "release" and ev["id"] in self.down_since:
                d = now - self.down_since.pop(ev["id"])
                self.durations.append(d)
                self.short += d < SHORT_TOUCH

    def as_dict(self):
        minutes = max((time.time() - self.since) / 60, 1e-6)
        return {
            "seconds": round(time.time() - self.since),
            "presses": self.presses,
            "presses_per_min": round(self.presses / minutes, 1),
            "short": self.short,
            "median_duration": round(float(np.median(self.durations)), 2) if self.durations else None,
            "max_fingers": self.max_fingers,
            "rejected_frames": self.rejected_frames,
            "rejected_pct": round(100 * self.rejected_frames / max(self.frames, 1), 1),
            "dropped": self.dropped,
        }


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.settings = mtouch2d.Settings.load()
        self.zmap = np.zeros((mtouch2d.ROWS, mtouch2d.COLS), np.float32)
        self.strength = 0.0
        self.active_cells = 0
        self.touches = []  # fingers currently down: {id, slot, x, y}
        self.candidates = []  # blobs seen this frame (before press confirmation): {x, y}
        self.trails = {}  # finger id -> list of (x, y); kept for recent strokes
        self.hits = []  # press events: {id, finger, t, x, y}
        self.hit_id = 0
        self.stats = Stats()
        self.fps = 0.0
        self.masked = 0
        self.status = "starting"
        self.recal = threading.Event()
        self.needs_recal = False
        self.measure_kind = None
        self.measure_vals = []
        self.measure_presses = 0
        self.measured = {"idle": None, "touch": None}
        self.calibration = Calibration()


state = State()


def finish_measurement():
    v = np.array(state.measure_vals)
    kind = state.measure_kind
    if kind == "idle":
        seconds = len(v) / mtouch2d.FPS
        result = {"max": float(v.max()), "p99": float(np.percentile(v, 99)),
                  "false_touches": state.measure_presses,
                  "false_per_min": round(state.measure_presses * 60 / seconds, 1)}
    else:
        # strength while actually touching: upper part of the distribution
        result = {"max": float(v.max()), "p75": float(np.percentile(v, 75)), "p90": float(np.percentile(v, 90))}
    state.measured[kind] = result
    state.measure_kind = None
    state.measure_vals = []
    state.status = "live"


def worker(reader):
    try:
        run_worker(reader)
    except Exception as exc:
        with state.lock:
            state.status = f"Touchscreen stopped: {exc}. Restart the demo."
            state.touches, state.candidates = [], []
        print(state.status, file=sys.stderr, flush=True)
    finally:
        reader.close()


def run_worker(reader):
    frames = reader.frames()
    det = mtouch2d.TouchDetector(state.settings)
    while True:
        state.status = "calibrating - don't touch"
        with state.lock:
            state.touches, state.candidates, state.trails = [], [], {}
        state.masked = det.calibrate([next(frames) for _ in range(128)])
        state.needs_recal = False
        state.status = "live" if not state.measure_kind else f"measuring {state.measure_kind}"
        state.recal.clear()
        tracker = mtouch2d.Tracker(state.settings)
        n, t_fps = 0, time.time()
        while not state.recal.is_set():
            blobs = det.update(next(frames), tracker.hold_points())
            collecting = state.calibration.collecting
            if tracker.raw != collecting:
                # Old calibrated/smoothed tracks must never enter a raw fit.
                tracking_settings = (replace(state.settings,
                    press_frames=max(3, state.settings.press_frames),
                    extra_press_frames=max(3, state.settings.extra_press_frames))
                    if collecting else state.settings)
                tracker = mtouch2d.Tracker(tracking_settings)
                tracker.raw = collecting
            events = tracker.step(blobs)
            n += 1
            if time.time() - t_fps >= 1:
                state.fps, n, t_fps = n / (time.time() - t_fps), 0, time.time()
            if state.measure_kind:
                state.measure_vals.append(det.strength)
                state.measure_presses += sum(ev["type"] == "press" for ev in events)
                if len(state.measure_vals) >= MEASURE_FRAMES[state.measure_kind]:
                    finish_measurement()
            with state.lock:
                state.zmap = det.zmap.copy()
                state.strength = det.strength
                state.active_cells = det.active_cells
                state.stats.frame(det, events, len(tracker.active))
                for ev in events:
                    tid, pt = ev["id"], (ev["x"], ev["y"])
                    if ev["type"] == "press":
                        state.trails[tid] = [pt]
                        state.hit_id += 1
                        state.hits = (state.hits + [{"id": state.hit_id, "finger": tid, "t": time.time(),
                                                     "x": pt[0], "y": pt[1]}])[-40:]
                    elif ev["type"] == "move" and tid in state.trails:
                        state.trails[tid] = (state.trails[tid] + [pt])[-300:]
                state.calibration.observe(events, tracker.active)
                # Keep active fingers even when many newer candidates failed
                # confirmation; otherwise a long-lived stroke disappears.
                active_ids = {t.id for t in tracker.active}
                recent = sorted(tid for tid in state.trails if tid not in active_ids)[-10:]
                for old in set(state.trails) - active_ids - set(recent):
                    del state.trails[old]
                state.touches = [{"id": t.id, "slot": t.slot, "x": t.x, "y": t.y} for t in tracker.active]
                state.candidates = [dict(zip("xy", mtouch2d.to_screen(b["row"], b["col"], state.settings)))
                                    for b in blobs]


def apply_settings(values, replace=False):
    """Update (or with replace=True, reset to defaults then update) the live settings.

    Screen geometry (calibration and flips) belongs to the installation, not
    to a tuning preset, so a replace keeps it unless the values set it.
    """
    before = {k: getattr(state.settings, k) for k in mtouch2d.Settings.RECALIBRATE}
    flips = (state.settings.flip_x, state.settings.flip_y)
    if replace:
        keep = {k: getattr(state.settings, k) for k in GEOMETRY_KEYS}
        state.settings.update(asdict(mtouch2d.Settings()))
        state.settings.update(keep)
        values = {k: v for k, v in values.items() if k not in GEOMETRY_KEYS}
    state.settings.update(values)
    if (state.settings.flip_x, state.settings.flip_y) != flips and "calibration" not in values:
        # the screen calibration was fitted for the old orientation
        state.settings.calibration = list(mtouch2d.IDENTITY)
    state.settings.save()
    if any(getattr(state.settings, k) != v for k, v in before.items()):
        state.needs_recal = True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(length) or b"{}")

    def presets_payload(self):
        return {"builtin": BUILTIN_PRESETS, "saved": load_user_presets()}

    def do_GET(self):
        if self.path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(PAGE)
        elif self.path == "/settings":
            self.send_json({"settings": state.settings.as_dict(), "limits": mtouch2d.Settings.LIMITS,
                            "defaults": asdict(mtouch2d.Settings())})
        elif self.path == "/calibrate":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(CAL_PAGE.read_bytes())
        elif self.path == "/presets":
            self.send_json(self.presets_payload())
        elif self.path == "/stream":
            self.stream()
        else:
            self.send_error(404)

    def stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            while True:
                with state.lock:
                    z = np.clip(np.round(state.zmap), -60, 60).astype(int)
                    now = time.time()
                    kind = state.measure_kind
                    msg = {
                        "z": z.ravel().tolist(),
                        "strength": round(state.strength, 1),
                        "active_cells": state.active_cells,
                        "touches": state.touches,
                        "candidates": state.candidates,
                        "trails": {str(k): [[round(x, 4), round(y, 4)] for x, y in v]
                                   for k, v in state.trails.items()},
                        "hits": [{"id": h["id"], "finger": h["finger"], "age": now - h["t"],
                                  "x": h["x"], "y": h["y"]} for h in state.hits],
                        "stats": state.stats.as_dict(),
                        "fps": round(state.fps, 1),
                        "masked": state.masked,
                        "status": state.status,
                        "needs_recal": state.needs_recal,
                        "measuring": kind,
                        "measure_progress": len(state.measure_vals) / MEASURE_FRAMES[kind] if kind else 0,
                        "measured": state.measured,
                        "calibration": state.calibration.as_dict(),
                        "calibrated": state.settings.calibration != mtouch2d.IDENTITY,
                    }
                self.wfile.write(b"data: " + json.dumps(msg).encode() + b"\n\n")
                self.wfile.flush()
                time.sleep(0.05)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        try:
            body = self.read_json()
        except ValueError as exc:
            self.send_json({"error": str(exc)}, 400)
            return
        if self.path == "/recalibrate":
            state.recal.set()
            self.send_json({})
        elif self.path == "/settings":
            try:
                apply_settings(body)
            except (ValueError, TypeError) as exc:
                self.send_json({"error": str(exc)}, 400)
                return
            self.send_json({"settings": state.settings.as_dict()})
        elif self.path in ("/measure/idle", "/measure/touch"):
            if state.status != "live":
                self.send_json({"error": "busy"}, 409)
                return
            state.measure_vals, state.measure_presses = [], 0
            state.measure_kind = self.path.rsplit("/", 1)[1]
            state.status = f"measuring {state.measure_kind}"
            self.send_json({})
        elif self.path.startswith("/calibration/"):
            self.calibration_action(self.path.rsplit("/", 1)[1])
        elif self.path == "/stats/reset":
            with state.lock:
                state.stats.reset()
            self.send_json({})
        elif self.path.startswith("/presets/"):
            self.preset_action(self.path.rsplit("/", 1)[1], str(body.get("name", "")).strip())
        else:
            self.send_error(404)

    def calibration_action(self, action):
        cal = state.calibration
        with state.lock:
            if action == "start":
                if state.status != "live":
                    self.send_json({"error": "Wait until the sensor is live before calibrating"}, 409)
                    return
                cal.start()
            elif action in ("arm", "confirm"):
                if state.status != "live":
                    self.send_json({"error": "Sensor is not live; restart the demo if disconnected"}, 409)
                    return
                try:
                    getattr(cal, action)()
                except ValueError as exc:
                    cal.message = str(exc)
                    self.send_json({"error": str(exc)}, 409)
                    return
            elif action == "back":
                cal.back()
            elif action == "cancel":
                cal.reset()
            elif action == "save":
                if not cal.result or not cal.result.get("valid"):
                    self.send_json({"error": "calibration unfinished or unreliable; redo targets"}, 409)
                    return
                apply_settings({"calibration": cal.result["matrix"]})
                cal.reset()
            elif action == "clear":
                apply_settings({"calibration": mtouch2d.IDENTITY})
            else:
                self.send_error(404)
                return
        self.send_json({"calibration": cal.as_dict(), "calibrated": state.settings.calibration != mtouch2d.IDENTITY})

    def preset_action(self, action, name):
        saved = load_user_presets()
        if not name:
            self.send_json({"error": "name required"}, 400)
            return
        if action == "save":
            if name in BUILTIN_PRESETS:
                self.send_json({"error": "that name is a built-in preset"}, 400)
                return
            saved[name] = state.settings.as_dict()
            PRESETS_FILE.write_text(json.dumps(saved, indent=2) + "\n")
        elif action == "delete":
            saved.pop(name, None)
            PRESETS_FILE.write_text(json.dumps(saved, indent=2) + "\n")
        elif action == "load":
            values = saved.get(name, BUILTIN_PRESETS.get(name))
            if values is None:
                self.send_json({"error": "unknown preset"}, 404)
                return
            apply_settings(values, replace=True)
            with state.lock:
                state.stats.reset()
        else:
            self.send_error(404)
            return
        self.send_json({**self.presets_payload(), "settings": state.settings.as_dict()})


BUSY_HINT = ("Another copy of the demo or driver is probably still running "
             "(check `pgrep -af mtouch2`; a copy suspended with Ctrl+Z also counts - resume it with `fg` and press Ctrl+C).")


def driver_service_active():
    if sys.platform != "linux":
        return False
    import subprocess

    try:
        return subprocess.run(["systemctl", "--user", "is-active", "--quiet", "mtouch2"], timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def main():
    # Open the port and the touchscreen before starting anything, so a busy
    # resource stops the program with one clear message.
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError as exc:
        sys.exit(f"Port {PORT} is in use ({exc.strerror}). {BUSY_HINT} Or pick another with --port.")
    try:
        reader = mtouch2d.FrameReader()
    except (mtouch2d.usb.core.USBError, RuntimeError, SystemExit) as exc:
        server.server_close()
        if driver_service_active():
            sys.exit("The touchscreen driver service (mtouch2) is using the touchscreen.\n"
                     f"  To calibrate:  {HERE / 'calibrate.sh'}   (pauses and restarts it for you)\n"
                     "  To use the demo:  systemctl --user stop mtouch2   then run the demo again;\n"
                     "                    afterwards: systemctl --user start mtouch2")
        sys.exit(f"Can't open the touchscreen ({exc}). {BUSY_HINT}")
    threading.Thread(target=worker, args=(reader,), daemon=True).start()
    print(f"Demo on http://localhost:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
