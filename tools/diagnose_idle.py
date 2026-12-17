#!/usr/bin/env python3
"""Observe sensor contacts without sending desktop input or changing settings.

Stop the driver/demo first. Leave the touchscreen untouched during this test.
The local report contains sensor contact coordinates, never text or keystrokes.
USB disconnects stop the test; it never reconnects or writes vendor commands.
"""

import argparse
import json
import signal
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mtouch2d import FrameReader, Settings, TouchDetector, Tracker


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=float, default=600)
    parser.add_argument('--output', type=Path, default=ROOT / '.build/idle-diagnostic.json')
    args = parser.parse_args()
    if not 3 <= args.seconds <= 3600:
        parser.error('--seconds must be between 3 and 3600')
    try:
        with urllib.request.urlopen('http://127.0.0.1:8793/status', timeout=2) as response:
            if json.load(response)['running']:
                parser.error('Stop input in the macOS controller before the diagnostic')
    except (urllib.error.URLError, TimeoutError):
        pass

    def stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    settings = Settings.load()
    settings.update({'smoothing': 0.1, 'deadzone': 0.001, 'press_frames': 2,
                     'release_frames': 3, 'min_separation': 2.0, 'extra_press_frames': 3})
    detector, tracker = TouchDetector(settings), Tracker(settings)
    started = time.monotonic()
    report = {'requested_seconds': args.seconds, 'desktop_output': False,
              'settings': settings.as_dict(), 'frames': 0, 'baseline_frames': 0,
              'presses': 0, 'releases': 0, 'max_strength': 0.0,
              'peak_active_cells': 0, 'rejected_frames': 0, 'timeouts': 0,
              'trace': [], 'error': None, 'complete': False}
    reader = None
    try:
        reader = FrameReader()
        def timeout():
            report['timeouts'] += 1
        stream = reader.frames(deadline=started + args.seconds, on_timeout=timeout)
        print('Learning baseline: leave touchscreen untouched. Desktop input is OFF.', flush=True)
        baseline = []
        for frame in stream:
            baseline.append(frame)
            if len(baseline) == 128:
                break
        report['baseline_frames'] = len(baseline)
        if len(baseline) != 128:
            raise RuntimeError('Not enough sensor frames to learn a baseline')
        report['masked_cells'] = detector.calibrate(baseline)
        next_update = time.monotonic()
        print(f"Baseline ready; {report['masked_cells']} noisy cells masked. Observing...", flush=True)
        for frame in stream:
            now = time.monotonic()
            events = tracker.step(detector.update(frame, tracker.hold_points()))
            report['frames'] += 1
            report['max_strength'] = max(report['max_strength'], float(detector.strength))
            report['peak_active_cells'] = max(report['peak_active_cells'], detector.active_cells)
            report['rejected_frames'] += int(detector.rejected)
            report['presses'] += sum(e['type'] == 'press' for e in events)
            report['releases'] += sum(e['type'] == 'release' for e in events)
            if events or tracker.active:
                report['trace'].append([round(now - started, 6), events,
                    [{'id': t.id, 'slot': t.slot, 'x': t.x, 'y': t.y, 'misses': t.misses}
                     for t in tracker.active]])
            if now >= next_update:
                print(f"{now-started:.0f}s: {report['frames']} frames, "
                      f"{report['presses']} contacts, {report['timeouts']} USB timeouts", flush=True)
                next_update = now + 30
        report['complete'] = True
    except KeyboardInterrupt:
        report['error'] = 'Interrupted before the requested duration'
    except (Exception, SystemExit) as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
    finally:
        if reader is not None:
            try:
                reader.close()
            except Exception as exc:
                report['error'] = report['error'] or f'USB cleanup: {exc}'
                report['complete'] = False
        report['elapsed_seconds'] = round(time.monotonic() - started, 3)
        report['active_at_end'] = len(tracker.active)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + '\n')
        print(json.dumps({k: v for k, v in report.items() if k not in ('trace', 'settings')}), flush=True)
        print(f'Report: {args.output}', flush=True)
    return 0 if report['complete'] else 1


if __name__ == '__main__':
    sys.exit(main())
