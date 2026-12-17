#!/usr/bin/env python3
"""Replay a diagnostic through a fake desktop backend; never post native input."""

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from macos_input import Point, Rect, Size


class RecordingGraphics:
    def __init__(self):
        self.position = (960, 540)
        self.events = []
        self.scrolls = []

    def allowed(self):
        return True

    def displays(self):
        return [dict(id=2, bounds=Rect(Point(0, 0), Size(1920, 1080)))]

    def pointer_position(self):
        return self.position

    def post(self, kind, point, click_count=1):
        self.position = point
        self.events.append((kind, point))

    def scroll(self, dy, dx):
        self.scrolls.append((dy, dx))


def replay(report, backend):
    spec = importlib.util.spec_from_file_location('replayed_input', backend)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    graphics, clock = RecordingGraphics(), [0.0]
    device = module.MacPointerDevice(api=graphics, clock=lambda: clock[0],
                                    keyboard_hit_test=lambda point: False)
    was_empty = True
    for now, events, active in report['trace']:
        if was_empty and now - clock[0] > .03:
            clock[0] = now - .000001
            device.report([], [])  # restore omitted quiet frames before a new episode
        clock[0] = now
        device.report(events, [SimpleNamespace(**t) for t in active])
        was_empty = not active
    device.close()
    return {'presses': sum(kind == 1 for kind, _ in graphics.events),
            'releases': sum(kind == 2 for kind, _ in graphics.events),
            'drag_updates': sum(kind == 6 for kind, _ in graphics.events),
            'scroll_updates': len(graphics.scrolls)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path)
    parser.add_argument('--backend', type=Path, default=ROOT / 'macos_input.py')
    args = parser.parse_args()
    report = json.loads(args.report.read_text())
    summary = replay(report, args.backend)
    print(json.dumps({'elapsed_seconds': report['elapsed_seconds'],
                      'complete_recording': report['complete'],
                      'detected_contacts': report['presses'],
                      'simulated_desktop': summary,
                      'actual_desktop_events': 0}, indent=2))


if __name__ == '__main__':
    main()
