#!/usr/bin/env python3
"""Split a raw capture into aligned frames and report per-packet noise.

Usage: tools/frames.py CAPTURE.bin[.gz] [OUTPUT.npy]

A frame is 65 packets of 64 bytes starting with the constant header packet
(`ce 92 5a ab ec 91 ec 29 ...`). Packet 1 is a status packet; packets 2..64
are the 63 x 64 sensor grid. The optional .npy output holds every frame as a
(frames, 4160) uint8 array for further analysis.
"""

import gzip
import sys

import numpy as np

HEADER_SIG = bytes.fromhex("ce925aabec91ec29")
FRAME = 65 * 64


def load_frames(path):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rb") as f:
        data = f.read()
    starts, i = [], data.find(HEADER_SIG)
    while i != -1:
        starts.append(i)
        i = data.find(HEADER_SIG, i + 1)
    frames = [np.frombuffer(data[s:s + FRAME], np.uint8) for s in starts if s + FRAME <= len(data)]
    return np.array(frames), np.diff(starts)


def main():
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    frames, gaps = load_frames(sys.argv[1])
    print(f"{len(frames)} frames; spacing between headers: {sorted(set(gaps.tolist()))[:5]}")
    noise = frames.astype(float).std(0).reshape(65, 64).mean(1)
    print("mean temporal std per packet:", np.round(noise, 1).tolist())
    if len(sys.argv) == 3:
        np.save(sys.argv[2], frames)
        print(f"saved {frames.shape} -> {sys.argv[2]}")


if __name__ == "__main__":
    main()
