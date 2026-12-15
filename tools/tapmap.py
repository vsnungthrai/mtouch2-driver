#!/usr/bin/env python3
"""Find the sensor cells that respond to rhythmic taps.

Usage: tools/tapmap.py CAPTURE.bin[.gz]

Record ~20 s of firm taps at about one per second on one spot (tools/capture.py),
then run this. Cells whose readings carry a strong 0.5-2.5 Hz rhythm relative to
their high-frequency noise are listed as (row, column, score). This is how the
grid orientation was found: row 0 = top edge, column 63 = left edge.
"""

import sys

import numpy as np

from frames import load_frames


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    frames, _ = load_frames(sys.argv[1])
    x = frames.reshape(-1, 65, 64)[:, 2:, :].astype(float)
    x -= x.mean(0)
    spectrum = np.abs(np.fft.rfft(x * np.hanning(len(x))[:, None, None], axis=0))
    freq = np.fft.rfftfreq(len(x), 1 / 64)
    tap_band = (freq > 0.5) & (freq < 2.5)
    noise_band = (freq > 5) & (freq < 30)
    score = spectrum[tap_band].max(0) / (spectrum[noise_band].mean(0) + 1e-9)
    best = np.argsort(-score.ravel())[:12]
    print("top tap-rhythm cells (row, col, score):",
          [(int(j // 64), int(j % 64), round(float(score.ravel()[j]), 1)) for j in best])


if __name__ == "__main__":
    main()
