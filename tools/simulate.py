#!/usr/bin/env python3
"""Run the demo against a simulated touchscreen, for testing the UI without hardware.

Usage: tools/simulate.py [fingers|calibration] [--port N]

  fingers      1-3 fingers moving in circles plus random weak phantom spikes
               (tests detection, multi-touch tracking and the noise filters)
  calibration  taps the currently armed target through a known distortion.
               Open /calibrate, Start, then Space to arm and Enter to confirm
               each target. The saved transform should match DISTORTION.

The demo runs from a temporary copy with its own settings.json and presets.json,
so the real settings are never touched. Default port: 8792.
"""

import math
import runpy
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import mtouch2d  # noqa: E402

DISTORTION = np.array([[0.9, 0.03, 0.06], [-0.02, 0.92, 0.05], [0.02, -0.02, 1.0]])  # raw -> screen
TARGETS = [(x, y) for y in (0.1, 0.5, 0.9) for x in (0.1, 0.5, 0.9)]


def fingers_frames():
    rng = np.random.default_rng(0)
    base = rng.integers(20, 230, (63, 64)).astype(np.float32)
    yy, xx = np.mgrid[0:63, 0:64]
    t = 0
    while True:
        f = base + rng.normal(0, 0.4, (63, 64))
        t += 1
        if t > 200 and (t // 150) % 2 == 0:
            for k in range(1 + (t // 300) % 3):
                r = 31 + 20 * math.sin(t / 40 + 2.1 * k)
                c = 32 + 25 * math.cos(t / 40 + 2.1 * k)
                f += 12 * np.exp(-((yy - r) ** 2 + (xx - c) ** 2) / 3)
        if t > 200 and rng.random() < 0.08:  # phantom: short weak blob
            r, c = rng.integers(3, 60), rng.integers(3, 61)
            f[r - 1:r + 2, c - 1:c + 2] += rng.choice([-1, 1]) * rng.uniform(4, 9)
        time.sleep(1 / 64)
        yield f.astype(np.float32)


def calibration_frames(calibration):
    inv = np.linalg.inv(DISTORTION)
    inv = (inv / inv[2, 2]).ravel()
    rng = np.random.default_rng(0)
    base = rng.integers(20, 230, (63, 64)).astype(np.float32)
    yy, xx = np.mgrid[0:63, 0:64]
    tick = 0
    while True:
        f = base + rng.normal(0, 0.4, (63, 64))
        if calibration.accepting:
            # Leave a quiet gap before the first tap and between subsequent
            # taps, including the tracker's delayed release.
            if 32 <= tick % 72 < 52:
                rx, ry = mtouch2d.apply_homography(inv, *TARGETS[calibration.idx])
                f += 14 * np.exp(-((yy - ry * 62) ** 2 + (xx - (63 - rx * 63)) ** 2) / 2.5)
            tick += 1
        else:
            tick = 0
        time.sleep(1 / 64)
        yield f.astype(np.float32)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else "fingers"
    port = sys.argv[sys.argv.index("--port") + 1] if "--port" in sys.argv else "8792"
    source = {"fingers": fingers_frames, "calibration": calibration_frames}.get(mode)
    if source is None:
        sys.exit(__doc__)

    class FakeReader:
        def frames(self):
            return source()

        def close(self):
            pass

    app = Path(tempfile.mkdtemp(prefix="mtouch2-sim-"))
    for name in ("demo.py", "demo.html", "demo-full.html", "calibrate.html"):
        if (ROOT / name).exists():
            shutil.copy(ROOT / name, app / name)
    mtouch2d.FrameReader = FakeReader
    mtouch2d.SETTINGS_FILE = app / "settings.json"
    sys.path.insert(0, str(app))
    sys.argv = ["demo.py", "--port", port]
    print(f"Simulated touchscreen ({mode}); settings in {app}")
    runtime = runpy.run_path(str(app / "demo.py"), run_name="mtouch2_sim")
    if mode == "calibration":
        source = lambda: calibration_frames(runtime["state"].calibration)
    runtime["main"]()


if __name__ == "__main__":
    main()
