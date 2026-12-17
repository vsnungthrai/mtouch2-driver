#!/usr/bin/env python3
"""Userspace multi-touch driver for the TouchPlanet MTouch2 USB touchscreen (0547:2001).

The controller streams raw sensor frames on bulk endpoint 0x88 at about 64 frames
per second. Each frame is 65 packets of 64 bytes: a constant header packet, a
status packet, then 63 rows x 64 columns of 8-bit sensor values. A touch shifts
the values of a small cluster of cells by a few units (up or down, depending on
the cell), so touches are found by comparing each frame with a per-cell baseline
normalised by that cell's own noise. Every separate cluster is one finger.

Pipeline: FrameReader (USB) -> TouchDetector (clusters per frame, noise filters)
-> Tracker (stable finger IDs, press/release debouncing) -> Linux uinput
or macOS CoreGraphics single-pointer output.

This was reverse-engineered from captures only; the protocol is not documented.
No commands are ever sent to the device: it is only read from.

Tuning lives in settings.json next to this file; demo.py edits it live.
Settings marked "recalibrate" in Settings only take effect at the next calibration.

Usage:
    mtouch2d.py --debug        print touch events, no input device
    mtouch2d.py                create a uinput multi-touch screen and drive it
Keep fingers off the screen for the first 2 seconds (baseline calibration).
"""

import argparse
import json
import signal
import sys
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import numpy as np
import usb.core
import usb.util

VID, PID = 0x0547, 0x2001
EP_IN = 0x88
PKT = 64
FRAME = 65 * PKT
HEADER_SIG = bytes.fromhex("ce925aabec91ec29")
ROWS, COLS = 63, 64
FPS = 64
ABS_MAX = 4095
MAX_SLOTS = 10
IDENTITY = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
HOLD_RADIUS = 4  # cells around a held finger that use the hysteresis threshold
SETTINGS_FILE = Path(__file__).with_name("settings.json")

POLARITY_BOTH, POLARITY_RISE, POLARITY_DROP = 0, 1, 2


@dataclass
class Settings:
    """User-tunable detection and tracking parameters."""

    # detection
    threshold: float = 6.0  # touch strength (noise units) needed to count as a touch
    min_cells: int = 2  # cells that must exceed the threshold together
    max_cells: int = 60  # larger clusters are rejected (panel flex, interference)
    polarity: int = POLARITY_BOTH  # which direction of change counts as a touch
    # noise filtering
    temporal_frames: int = 3  # median filter length over frames
    baseline_rate: float = 0.02  # how fast the idle baseline follows slow drift
    noise_floor: float = 0.6  # minimum noise level assumed per cell (recalibrate)
    glitch_mask: float = 0.03  # mask cells that spike in more than this share of calibration frames (recalibrate)
    edge_margin: int = 0  # ignore this many cells along every border
    frame_reject_cells: int = 200  # skip frames where more cells than this are active at once
    stuck_seconds: float = 0.0  # absorb cells active this long into the baseline (0 = off)
    # timing
    press_frames: int = 1  # consecutive detections before a touch is reported
    release_frames: int = 16  # consecutive misses before the touch is released
    # tracking
    smoothing: float = 0.85  # 0 = raw position, 0.95 = very smooth/laggy
    deadzone: float = 0.0125  # ignore moves smaller than this fraction of the screen
    hysteresis: float = 1.0  # threshold multiplier near fingers already down (<1 keeps them alive)
    # multi-touch
    max_touches: int = 5  # simultaneous fingers reported
    min_separation: float = 5.0  # clusters closer than this (sensor cells) are one finger
    max_jump: float = 0.2  # furthest a finger may move between frames (fraction of screen)
    extra_finger_factor: float = 1.0  # extra fingers need threshold x this
    extra_press_frames: int = 2  # confirmation frames for a finger added while others are down
    # orientation
    flip_x: bool = False
    flip_y: bool = False
    # screen calibration: 3x3 perspective transform (row-major) from raw sensor
    # position to screen position, fitted by the calibration page. Identity = off.
    calibration: list = field(default_factory=lambda: list(IDENTITY))

    LIMITS = {
        "threshold": (2.0, 40.0),
        "min_cells": (1, 12),
        "max_cells": (4, 300),
        "polarity": (0, 2),
        "temporal_frames": (1, 9),
        "baseline_rate": (0.0, 0.2),
        "noise_floor": (0.2, 3.0),
        "glitch_mask": (0.0, 0.3),
        "edge_margin": (0, 10),
        "frame_reject_cells": (10, 2000),
        "stuck_seconds": (0.0, 60.0),
        "press_frames": (1, 15),
        "release_frames": (1, 30),
        "smoothing": (0.0, 0.95),
        "deadzone": (0.0, 0.05),
        "hysteresis": (0.3, 1.0),
        "max_touches": (1, MAX_SLOTS),
        "min_separation": (1.0, 20.0),
        "max_jump": (0.02, 0.5),
        "extra_finger_factor": (1.0, 4.0),
        "extra_press_frames": (1, 30),
    }
    RECALIBRATE = ("noise_floor", "glitch_mask")

    @classmethod
    def load(cls):
        s = cls()
        if SETTINGS_FILE.exists():
            try:
                s.update(json.loads(SETTINGS_FILE.read_text()))
            except (ValueError, OSError) as exc:
                print(f"Ignoring unreadable {SETTINGS_FILE}: {exc}", file=sys.stderr)
        return s

    def update(self, values):
        """Apply known keys from a dict, coercing types and clamping to LIMITS."""
        for f in fields(self):
            if f.name not in values:
                continue
            v = values[f.name]
            if f.name == "calibration":
                v = [float(x) for x in v]
                if len(v) != 9 or not all(np.isfinite(v)) or abs(np.linalg.det(np.reshape(v, (3, 3)))) < 1e-9:
                    raise ValueError("calibration must be 9 finite numbers forming an invertible matrix")
            elif f.type in (bool, "bool"):
                v = bool(v)
            else:
                lo, hi = self.LIMITS[f.name]
                v = min(max(float(v), lo), hi)
                if f.type in (int, "int"):
                    v = int(round(v))
            setattr(self, f.name, v)

    def save(self):
        SETTINGS_FILE.write_text(json.dumps(asdict(self), indent=2) + "\n")

    def as_dict(self):
        return asdict(self)


class FrameReader:
    """Reads the bulk stream and yields aligned 63x64 sensor frames."""

    def __init__(self):
        try:
            self.dev = usb.core.find(idVendor=VID, idProduct=PID)
        except usb.core.NoBackendError as exc:
            raise RuntimeError("No libusb backend. On macOS install it with: brew install libusb") from exc
        if self.dev is None:
            sys.exit("MTouch2 (0547:2001) not found")
        try:
            if self.dev.is_kernel_driver_active(0):
                self.dev.detach_kernel_driver(0)
        except (NotImplementedError, usb.core.USBError):
            pass
        try:
            # Avoid resetting an already configured controller (notably on macOS).
            try:
                configured = self.dev.get_active_configuration()
            except usb.core.USBError:
                configured = None
            if configured is None:
                self.dev.set_configuration()
            usb.util.claim_interface(self.dev, 0)
        except BaseException:
            usb.util.dispose_resources(self.dev)
            raise
        self.buf = bytearray()

    def close(self):
        usb.util.dispose_resources(self.dev)

    def frames(self, deadline=None, on_timeout=None):
        while True:
            if deadline is not None and time.monotonic() >= deadline:
                return
            try:
                self.buf += bytes(self.dev.read(EP_IN, FRAME * 4, timeout=1000))
            except usb.core.USBTimeoutError:
                if on_timeout is not None:
                    on_timeout()
                continue
            while True:
                i = self.buf.find(HEADER_SIG)
                if i < 0:
                    del self.buf[: max(0, len(self.buf) - len(HEADER_SIG))]
                    break
                if len(self.buf) - i < FRAME:
                    del self.buf[:i]
                    break
                raw = np.frombuffer(bytes(self.buf[i + 2 * PKT : i + FRAME]), np.uint8)
                del self.buf[: i + FRAME]
                yield raw.reshape(ROWS, COLS).astype(np.float32)


def _components(mask):
    """8-connected components of a sparse boolean mask, as lists of (row, col)."""
    todo = set(zip(*np.nonzero(mask)))
    comps = []
    while todo:
        stack = [todo.pop()]
        comp = []
        while stack:
            r, c = stack.pop()
            comp.append((r, c))
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    n = (r + dr, c + dc)
                    if n in todo:
                        todo.remove(n)
                        stack.append(n)
        comps.append(comp)
    return comps


class TouchDetector:
    """Baseline-relative cluster detector: one blob per finger per frame.

    Diagnostics updated every frame: `zmap` (signed deviation), `strength`
    (pressure-meter value comparable with the threshold), `active_cells`,
    `rejected` (frame skipped as interference) and `dropped` (clusters rejected
    by size or the extra-finger rule).
    """

    def __init__(self, settings):
        self.settings = settings
        self.history = []
        self.base = None
        self.zmap = np.zeros((ROWS, COLS), np.float32)
        self.strength = 0.0
        self.active_cells = 0
        self.rejected = False
        self.dropped = 0
        self.streak = np.zeros((ROWS, COLS), np.int32)
        yy, xx = np.mgrid[0:ROWS, 0:COLS]
        self._grid = (yy, xx)

    def calibrate(self, frames):
        s = self.settings
        c = np.stack(frames)
        self.base = np.median(c, 0)
        dev = np.abs(c - self.base)
        self.sd = np.maximum(np.median(dev, 0) * 1.4826, s.noise_floor)
        self.glitch = (dev > 8 * self.sd).mean(0) > s.glitch_mask
        self.history = []
        self.streak[:] = 0
        return int(self.glitch.sum())

    def update(self, frame, hold=()):
        """Return a list of blobs {row, col, cells, strength, weight}, strongest first.

        `hold` = grid positions (row, col) of fingers already down; cells near
        them use threshold x hysteresis, and blobs near them skip the
        extra-finger rule.
        """
        s = self.settings
        self.history.append(frame)
        del self.history[: -s.temporal_frames]
        m = np.median(np.stack(self.history), 0) if len(self.history) > 1 else frame
        signed = (m - self.base) / self.sd
        signed[self.glitch] = 0
        if s.edge_margin:
            e = s.edge_margin
            signed[:e, :] = signed[-e:, :] = 0
            signed[:, :e] = signed[:, -e:] = 0
        self.zmap = signed
        if s.polarity == POLARITY_RISE:
            z = np.maximum(signed, 0)
        elif s.polarity == POLARITY_DROP:
            z = np.maximum(-signed, 0)
        else:
            z = np.abs(signed)

        k = min(max(s.min_cells, 1), 9)
        p = np.pad(z, 1)
        neigh = np.sort(np.stack([p[i : i + ROWS, j : j + COLS] for i in range(3) for j in range(3)]), 0)
        self.strength = float(neigh[9 - k].max())

        thr = np.full((ROWS, COLS), s.threshold, np.float32)
        near_hold = np.zeros((ROWS, COLS), bool)
        yy, xx = self._grid
        for r, c in hold:
            near_hold |= (yy - r) ** 2 + (xx - c) ** 2 <= HOLD_RADIUS**2
        thr[near_hold] *= s.hysteresis

        active = z > thr
        self.active_cells = int(active.sum())
        self._update_stuck(active, m)
        self.rejected = self.active_cells > s.frame_reject_cells
        self.dropped = 0
        if self.rejected:
            return []  # interference: no touches, and don't learn this frame into the baseline

        blobs = []
        if self.active_cells:
            for comp in _components(active):
                if len(comp) < k or len(comp) > s.max_cells:
                    self.dropped += len(comp) >= k
                    continue
                rr = np.array([c[0] for c in comp])
                cc = np.array([c[1] for c in comp])
                w = z[rr, cc]
                blobs.append({
                    "row": float((w * rr).sum() / w.sum()),
                    "col": float((w * cc).sum() / w.sum()),
                    "cells": len(comp),
                    "strength": float(np.sort(w)[-k]),
                    "weight": float(w.sum()),
                    "held": bool(near_hold[rr, cc].any()),
                })
        blobs = self._merge_close(blobs)
        blobs.sort(key=lambda b: (not b["held"], -b["strength"]))
        kept = []
        for b in blobs:
            # A new finger next to existing ones must be clearly stronger than noise.
            if not b["held"] and (kept or hold) and b["strength"] < s.threshold * s.extra_finger_factor:
                self.dropped += 1
                continue
            kept.append(b)
        kept = kept[: s.max_touches]
        if s.baseline_rate:
            # A held finger must not freeze drift tracking across the entire
            # panel. Protect accepted touch regions, not isolated rejected
            # spikes (those must still be learned as noise, as before).
            occupied = np.zeros((ROWS, COLS), bool)
            for b in kept:
                occupied |= ((np.abs(yy - b['row']) <= HOLD_RADIUS) &
                             (np.abs(xx - b['col']) <= HOLD_RADIUS))
            quiet = ~occupied
            self.base[quiet] += s.baseline_rate * (m[quiet] - self.base[quiet])
        return kept

    def _update_stuck(self, active, m):
        """Cells active for longer than stuck_seconds are absorbed into the baseline."""
        s = self.settings
        self.streak = np.where(active, self.streak + 1, 0)
        if s.stuck_seconds <= 0:
            return
        stuck = self.streak > s.stuck_seconds * FPS
        if stuck.any():
            self.base[stuck] = m[stuck]
            self.streak[stuck] = 0

    def _merge_close(self, blobs):
        """Merge blobs closer than min_separation cells (one finger split by masked cells)."""
        sep = self.settings.min_separation
        merged = True
        while merged and len(blobs) > 1:
            merged = False
            for i in range(len(blobs)):
                for j in range(i + 1, len(blobs)):
                    a, b = blobs[i], blobs[j]
                    if np.hypot(a["row"] - b["row"], a["col"] - b["col"]) < sep:
                        w = a["weight"] + b["weight"]
                        blobs[i] = {
                            "row": (a["row"] * a["weight"] + b["row"] * b["weight"]) / w,
                            "col": (a["col"] * a["weight"] + b["col"] * b["weight"]) / w,
                            "cells": a["cells"] + b["cells"],
                            "strength": max(a["strength"], b["strength"]),
                            "weight": w,
                            "held": a["held"] or b["held"],
                        }
                        del blobs[j]
                        merged = True
                        break
                if merged:
                    break
        return blobs


def to_screen(row, col, settings=None, raw=False):
    """Grid -> normalised screen coordinates (0..1). Column 63 is the left edge, row 0 the top.

    Applies the flips, then the screen calibration unless raw=True (the
    calibration page needs uncalibrated positions to fit a new transform).
    """
    x = (COLS - 1 - col) / (COLS - 1)
    y = row / (ROWS - 1)
    if settings and settings.flip_x:
        x = 1 - x
    if settings and settings.flip_y:
        y = 1 - y
    if settings and not raw and settings.calibration != IDENTITY:
        x, y = apply_homography(settings.calibration, x, y)
    return min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)


def apply_homography(h, x, y):
    a, b, c, d, e, f, g, i, j = h
    w = g * x + i * y + j
    if abs(w) < 1e-9:
        return x, y
    return (a * x + b * y + c) / w, (d * x + e * y + f) / w


def fit_homography(src, dst):
    """Least-squares perspective transform mapping src points to dst points (>= 4 pairs).

    Exactly 3 pairs use an affine fit. Degenerate or non-finite data is rejected.
    Normalised DLT keeps the perspective fit numerically stable.
    """
    src, dst = np.asarray(src, float), np.asarray(dst, float)
    if src.shape != dst.shape or src.ndim != 2 or src.shape[1] != 2 or len(src) < 3:
        raise ValueError("Calibration needs at least 3 matching pairs of 2D points")
    if not np.isfinite(src).all() or not np.isfinite(dst).all():
        raise ValueError("Calibration points must be finite")
    if any(np.linalg.matrix_rank(np.column_stack([p, np.ones(len(p))])) < 3 for p in (src, dst)):
        raise ValueError("Calibration points must cover the screen, not a line or one spot")
    if len(src) >= 4:
        def normalise(points):
            centre = points.mean(axis=0)
            scale = np.sqrt(2) / np.sqrt(np.mean(np.sum((points - centre) ** 2, axis=1)))
            t = np.array([[scale, 0, -scale * centre[0]],
                          [0, scale, -scale * centre[1]], [0, 0, 1]])
            return (points - centre) * scale, t

        ns, ts = normalise(src)
        nd, td = normalise(dst)
        rows = []
        for (x, y), (u, v) in zip(ns, nd):
            rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y, -u])
            rows.append([0, 0, 0, x, y, 1, -v * x, -v * y, -v])
        a = np.array(rows)
        if np.linalg.matrix_rank(a) < 8:
            raise ValueError("Calibration points cannot determine a perspective transform")
        h = np.linalg.inv(td) @ np.linalg.svd(a)[2][-1].reshape(3, 3) @ ts
        h = h.ravel()
        if abs(h[8]) > 1e-9:
            h = h / h[8]
            if abs(np.linalg.det(h.reshape(3, 3))) > 1e-9:
                return [float(v) for v in h]
        raise ValueError("Calibration produced a singular perspective transform")
    # affine fit: [u v] = [x y 1] @ M
    a = np.column_stack([src, np.ones(len(src))])
    m, *_ = np.linalg.lstsq(a, dst, rcond=None)
    return [float(m[0, 0]), float(m[1, 0]), float(m[2, 0]),
            float(m[0, 1]), float(m[1, 1]), float(m[2, 1]), 0.0, 0.0, 1.0]


class Track:
    """One finger candidate followed across frames."""

    def __init__(self, tid, blob, x, y):
        self.id = tid
        self.x, self.y = x, y
        self.row, self.col = blob["row"], blob["col"]
        self.hits, self.misses = 1, 0
        self.down = False
        self.slot = None
        self.needed = 1  # press frames required, fixed when the track starts


class Tracker:
    """Matches blobs to fingers across frames and emits press / move / release events.

    Each event is a dict {type, id, slot, x, y}. `slot` (0..MAX_SLOTS-1) is
    assigned on press and freed on release, as the Linux MT protocol B expects.
    """

    def __init__(self, settings):
        self.settings = settings
        self.tracks = []
        self.next_id = 1
        self.raw = False  # report uncalibrated positions (used while calibrating)

    @property
    def active(self):
        return [t for t in self.tracks if t.down]

    def hold_points(self):
        """Grid positions of fingers currently down (fed back to the detector)."""
        return [(t.row, t.col) for t in self.tracks if t.down]

    def _press_if_ready(self, t, tracks, events):
        if not t.down and t.hits >= t.needed:
            slot = self._free_slot(tracks)
            if slot is not None:
                t.down, t.slot = True, slot
                events.append(self._event("press", t))
                return True
        return False

    def step(self, blobs):
        s = self.settings
        points = [to_screen(b["row"], b["col"], s, raw=self.raw) for b in blobs]
        # Greedy nearest-neighbour matching, closest pairs first.
        pairs = sorted(
            (np.hypot(t.x - px, t.y - py), ti, pi)
            for ti, t in enumerate(self.tracks)
            for pi, (px, py) in enumerate(points)
        )
        used_t, used_p, events = set(), set(), []
        for dist, ti, pi in pairs:
            if dist > s.max_jump or ti in used_t or pi in used_p:
                continue
            used_t.add(ti)
            used_p.add(pi)
            t, (nx, ny) = self.tracks[ti], points[pi]
            t.row, t.col = blobs[pi]["row"], blobs[pi]["col"]
            t.hits, t.misses = t.hits + 1, 0
            if self.raw or max(abs(nx - t.x), abs(ny - t.y)) >= s.deadzone:
                a = 0 if self.raw else s.smoothing
                t.x, t.y = a * t.x + (1 - a) * nx, a * t.y + (1 - a) * ny
            if not self._press_if_ready(t, self.tracks, events) and t.down:
                events.append(self._event("move", t))

        keep = []
        for ti, t in enumerate(self.tracks):
            if ti in used_t:
                keep.append(t)
                continue
            t.misses += 1
            if t.down:
                if t.misses >= s.release_frames:
                    events.append(self._event("release", t))
                    t.down = False
                else:
                    keep.append(t)
            # an unconfirmed candidate that disappears is dropped (debounces glitches)

        others_down = any(t.down for t in keep)
        for pi, (px, py) in enumerate(points):
            if pi in used_p:
                continue
            t = Track(self.next_id, blobs[pi], px, py)
            self.next_id += 1
            t.needed = max(s.press_frames, s.extra_press_frames) if others_down else s.press_frames
            keep.append(t)
            self._press_if_ready(t, keep, events)
        self.tracks = keep
        return events

    def _free_slot(self, tracks):
        taken = {t.slot for t in tracks if t.down}
        for slot in range(self.settings.max_touches):
            if slot not in taken:
                return slot
        return None

    @staticmethod
    def _event(kind, t):
        return {"type": kind, "id": t.id, "slot": t.slot, "x": t.x, "y": t.y}


def require_idle(frames, detector, tracker, seconds=8, clock=None, settle_seconds=0.5):
    """Check a hands-off baseline before allowing macOS desktop input."""
    clock = clock or time.monotonic
    started, count = clock() + settle_seconds, 0
    for frame in frames:
        events = tracker.step(detector.update(frame, tracker.hold_points()))
        now = clock()
        if now < started:
            continue  # fill the temporal filter after baseline calibration
        count += 1
        if detector.rejected or tracker.active or any(event['type'] == 'press' for event in events):
            raise RuntimeError('Idle safety check failed: sensor noise or a touch was detected. '
                               'Desktop input remains off. Keep hands off and press Start to retry.')
        if now - started >= seconds:
            if count < seconds * 20:
                raise RuntimeError('Idle safety check failed: too few sensor frames. Desktop input remains off.')
            return count
    raise RuntimeError('Idle safety check ended before it could finish. Desktop input remains off.')


class MultiTouchDevice:
    """uinput touchscreen speaking Linux multi-touch protocol B."""

    def __init__(self):
        from evdev import AbsInfo, UInput
        from evdev import ecodes as e

        self.e = e
        # BTN_TOUCH + INPUT_PROP_DIRECT + MT axes = touchscreen for libinput.
        # (BTN_TOOL_* finger-count keys are touchpad semantics, so they are left out.)
        caps = {
            e.EV_KEY: [e.BTN_TOUCH],
            e.EV_ABS: [
                (e.ABS_X, AbsInfo(0, 0, ABS_MAX, 0, 0, 0)),
                (e.ABS_Y, AbsInfo(0, 0, ABS_MAX, 0, 0, 0)),
                (e.ABS_MT_SLOT, AbsInfo(0, 0, MAX_SLOTS - 1, 0, 0, 0)),
                (e.ABS_MT_TRACKING_ID, AbsInfo(0, 0, 65535, 0, 0, 0)),
                (e.ABS_MT_POSITION_X, AbsInfo(0, 0, ABS_MAX, 0, 0, 0)),
                (e.ABS_MT_POSITION_Y, AbsInfo(0, 0, ABS_MAX, 0, 0, 0)),
            ],
        }
        self.ui = UInput(caps, name="TouchPlanet MTouch2", vendor=VID, product=PID,
                         input_props=[e.INPUT_PROP_DIRECT])

    def report(self, events, active):
        """Write one frame of events. `active` = tracks currently down after this frame."""
        if not events:
            return
        e, ui = self.e, self.ui
        for ev in events:
            ui.write(e.EV_ABS, e.ABS_MT_SLOT, ev["slot"])
            if ev["type"] == "release":
                ui.write(e.EV_ABS, e.ABS_MT_TRACKING_ID, -1)
                continue
            if ev["type"] == "press":
                ui.write(e.EV_ABS, e.ABS_MT_TRACKING_ID, ev["id"] & 0xFFFF)
            ui.write(e.EV_ABS, e.ABS_MT_POSITION_X, int(ev["x"] * ABS_MAX))
            ui.write(e.EV_ABS, e.ABS_MT_POSITION_Y, int(ev["y"] * ABS_MAX))
        # Single-touch emulation follows the lowest slot, for apps without MT support.
        n = len(active)
        ui.write(e.EV_KEY, e.BTN_TOUCH, 1 if n else 0)
        if n:
            first = min(active, key=lambda t: t.slot)
            ui.write(e.EV_ABS, e.ABS_X, int(first.x * ABS_MAX))
            ui.write(e.EV_ABS, e.ABS_Y, int(first.y * ABS_MAX))
        ui.syn()

    def close(self):
        self.ui.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--debug", action="store_true", help="print events without desktop input")
    ap.add_argument("--seconds", type=float, default=0, help="stop after N seconds, including baseline (0 = forever)")
    ap.add_argument("--display", type=int, help="macOS display ID for pointer output")
    ap.add_argument("--list-displays", action="store_true", help="list macOS display IDs without opening USB")
    ap.add_argument("--mode", choices=("touchscreen", "trackpad", "scroll"), default="touchscreen",
                    help="macOS: absolute touchscreen, relative trackpad, or one-finger scrolling")
    ap.add_argument("--gain", type=float, default=1.0, help="macOS trackpad movement multiplier (0.1–5)")
    ap.add_argument("--scroll-gain", type=float, default=1.0, help="macOS scroll speed multiplier (0.1–5)")
    ap.add_argument("--invert-scroll", action="store_true", help="reverse the default natural scroll direction")
    ap.add_argument("--responsive", action="store_true", help="macOS: less smoothing, faster releases, firmer press confirmation")
    ap.add_argument("--idle-check", type=float, default=None,
                    help="macOS: quiet check before enabling input (default 8 seconds; 0 disables)")
    args = ap.parse_args()
    if args.list_displays:
        from macos_input import list_displays
        try:
            list_displays()
        except (RuntimeError, OSError) as exc:
            sys.exit(str(exc))
        return
    if args.display is not None and sys.platform != "darwin":
        ap.error("--display is supported on macOS; use map-monitor.sh on Linux")
    if sys.platform != "darwin" and (args.mode != "touchscreen" or args.responsive
                                    or args.gain != 1 or args.scroll_gain != 1 or args.invert_scroll):
        ap.error("Input modes and pointer gain options require macOS")
    if not all(np.isfinite(v) and 0.1 <= v <= 5 for v in (args.gain, args.scroll_gain)):
        ap.error("--gain and --scroll-gain must be finite and between 0.1 and 5")
    if not np.isfinite(args.seconds) or args.seconds < 0:
        ap.error("--seconds must be finite and non-negative")
    if args.idle_check is not None and (not np.isfinite(args.idle_check) or not 0 <= args.idle_check <= 60):
        ap.error("--idle-check must be between 0 and 60 seconds")
    if args.idle_check is not None and sys.platform != 'darwin':
        ap.error("--idle-check requires macOS")

    # SIGTERM follows the same cleanup path as Ctrl+C, including mouse-up.
    def stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    settings = Settings.load()
    responsive = {"smoothing": 0.1, "deadzone": 0.001, "press_frames": 2,
                  "release_frames": 3, "min_separation": 2.0, "extra_press_frames": 3}
    if args.responsive:
        settings.update(responsive)
    print(f"Settings: {settings.as_dict()}", flush=True)
    reader, dev = None, None
    try:
        # Fail on permissions/display selection before claiming the USB controller.
        if not args.debug:
            if sys.platform == "darwin":
                from macos_input import MacPointerDevice
                dev = MacPointerDevice(args.display, mode=args.mode, gain=args.gain,
                                       scroll_gain=args.scroll_gain, natural_scroll=not args.invert_scroll)
            elif sys.platform == "linux":
                dev = MultiTouchDevice()
            else:
                raise RuntimeError("Desktop output supports Linux and macOS; use --debug here")
        reader = FrameReader()
        det = TouchDetector(settings)
        tracker = Tracker(settings)
        deadline = time.monotonic() + args.seconds if args.seconds else None
        frames = reader.frames(deadline=deadline,
            on_timeout=dev.suspend if sys.platform == "darwin" and dev is not None else None)
        print("Calibrating - keep the screen untouched for 2 seconds...", flush=True)
        baseline = []
        for _ in range(128):
            frame = next(frames, None)
            if frame is None:
                return
            baseline.append(frame)
        masked = det.calibrate(baseline)
        print(f"Calibrated ({masked} noisy cells ignored).", flush=True)
        if dev is not None and sys.platform == 'darwin':
            idle_seconds = 8 if args.idle_check is None else args.idle_check
            if idle_seconds:
                print(f'Checking idle sensor for {idle_seconds:g} seconds; keep hands off. Input is still off.', flush=True)
                require_idle(frames, det, tracker, seconds=idle_seconds)
                print('Idle safety check passed.', flush=True)
        print(f"Desktop {args.mode} output ready." if sys.platform == "darwin" and dev else
              "Touchscreen input device created." if dev else "Debug mode: printing events only.", flush=True)
        t0 = time.monotonic()
        next_stats = t0 + 15
        settings_mtime = SETTINGS_FILE.stat().st_mtime if SETTINGS_FILE.exists() else None
        for n, frame in enumerate(frames):
            if n % FPS == 0 and SETTINGS_FILE.exists():
                mtime = SETTINGS_FILE.stat().st_mtime
                if mtime != settings_mtime:
                    settings_mtime = mtime
                    settings.update(Settings.load().as_dict())
                    if args.responsive:
                        settings.update(responsive)
                    print("Reloaded settings.json", flush=True)
            events = tracker.step(det.update(frame, tracker.hold_points()))
            if args.debug:
                for ev in events:
                    if ev["type"] != "move":
                        print(f"{time.monotonic() - t0:6.2f}s {ev['type']:7s} finger {ev['id']} slot {ev['slot']} "
                              f"x={ev['x']:.3f} y={ev['y']:.3f}", flush=True)
            else:
                if sys.platform == 'darwin' and det.rejected:
                    dev.reject_noise()
                dev.report(events, tracker.active)
                if sys.platform == 'darwin' and time.monotonic() >= next_stats:
                    print('INPUT_STATS ' + json.dumps(dict(dev.statistics, noise_paused=dev.noise_paused)), flush=True)
                    next_stats = time.monotonic() + 15
    except KeyboardInterrupt:
        print("\nStopped.")
    except (usb.core.USBError, RuntimeError, OSError) as exc:
        sys.exit(f"Driver stopped: {exc}")
    finally:
        try:
            if dev is not None:
                dev.close()
        finally:
            if reader is not None:
                reader.close()


if __name__ == "__main__":
    main()
