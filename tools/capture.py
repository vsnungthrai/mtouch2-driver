#!/usr/bin/env python3
"""Record the raw MTouch2 USB stream (bulk endpoint 0x88) to a file.

Usage: tools/capture.py SECONDS OUTPUT.bin

Only reads from the device. The touchscreen must not be in use by the driver
or the demo (stop them first: `systemctl --user stop mtouch2`).
"""

import sys
import time

import usb.core
import usb.util

VID, PID, EP_IN, FRAME = 0x0547, 0x2001, 0x88, 65 * 64


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    seconds, out_path = float(sys.argv[1]), sys.argv[2]
    dev = usb.core.find(idVendor=VID, idProduct=PID)
    if dev is None:
        sys.exit("MTouch2 (0547:2001) not found")
    dev.set_configuration()
    usb.util.claim_interface(dev, 0)
    total, start = 0, time.time()
    with open(out_path, "wb") as out:
        while time.time() - start < seconds:
            try:
                data = bytes(dev.read(EP_IN, FRAME, timeout=500))
            except usb.core.USBTimeoutError:
                continue
            out.write(data)
            total += len(data)
    elapsed = time.time() - start
    print(f"{total} bytes in {elapsed:.1f} s ({total / elapsed / 1000:.0f} kB/s) -> {out_path}")


if __name__ == "__main__":
    main()
