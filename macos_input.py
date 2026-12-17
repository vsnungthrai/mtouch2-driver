"""macOS pointer output through public CoreGraphics APIs (stdlib ctypes only).

Uses display bounds in global coordinates, including Retina scaling and displays
to the left/above the main display. No USB or private multitouch APIs here.
"""

import ctypes as ct
import json
import math
import os
import sys
import time
from collections import Counter, deque
from pathlib import Path
from statistics import median


class Point(ct.Structure):
    _fields_ = [("x", ct.c_double), ("y", ct.c_double)]


class Size(ct.Structure):
    _fields_ = [("width", ct.c_double), ("height", ct.c_double)]


class Rect(ct.Structure):
    _fields_ = [("origin", Point), ("size", Size)]


class CoreGraphics:
    def __init__(self):
        if sys.platform != "darwin":
            raise RuntimeError("macOS pointer output requires macOS")
        self.cg = ct.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        self.cf = ct.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        signatures = {
            "CGGetActiveDisplayList": ([ct.c_uint32, ct.POINTER(ct.c_uint32), ct.POINTER(ct.c_uint32)], ct.c_int32),
            "CGMainDisplayID": ([], ct.c_uint32),
            "CGDisplayBounds": ([ct.c_uint32], Rect),
            "CGDisplayIsBuiltin": ([ct.c_uint32], ct.c_uint32),
            "CGPreflightPostEventAccess": ([], ct.c_bool),
            "CGEventCreateMouseEvent": ([ct.c_void_p, ct.c_uint32, Point, ct.c_uint32], ct.c_void_p),
            "CGEventSetIntegerValueField": ([ct.c_void_p, ct.c_uint32, ct.c_int64], None),
            "CGEventPost": ([ct.c_uint32, ct.c_void_p], None),
            "CGEventCreate": ([ct.c_void_p], ct.c_void_p),
            "CGEventGetLocation": ([ct.c_void_p], Point),
            "CGEventCreateScrollWheelEvent2": ([ct.c_void_p, ct.c_uint32, ct.c_uint32,
                                               ct.c_int32, ct.c_int32, ct.c_int32], ct.c_void_p),
        }
        for name, (args, result) in signatures.items():
            fn = getattr(self.cg, name)
            fn.argtypes, fn.restype = args, result
        self.cf.CFRelease.argtypes = [ct.c_void_p]
        self.cf.CFRelease.restype = None

    def displays(self):
        ids, count = (ct.c_uint32 * 32)(), ct.c_uint32()
        if self.cg.CGGetActiveDisplayList(32, ids, ct.byref(count)):
            raise RuntimeError("Unable to list active macOS displays")
        return [dict(id=int(d), bounds=self.cg.CGDisplayBounds(d),
                     builtin=bool(self.cg.CGDisplayIsBuiltin(d)),
                     main=d == self.cg.CGMainDisplayID()) for d in ids[:count.value]]

    def allowed(self):
        return self.cg.CGPreflightPostEventAccess()

    def pointer_position(self):
        event = self.cg.CGEventCreate(None)
        if not event:
            raise RuntimeError("Unable to read macOS pointer position")
        try:
            point = self.cg.CGEventGetLocation(event)
            return point.x, point.y
        finally:
            self.cf.CFRelease(event)

    def scroll(self, dy, dx):
        event = self.cg.CGEventCreateScrollWheelEvent2(None, 0, 2, int(dy), int(dx), 0)
        if not event:
            raise RuntimeError("Unable to create macOS scroll event")
        try:
            self.cg.CGEventSetIntegerValueField(event, 88, 1)  # continuous pixel scroll
            self.cg.CGEventPost(0, event)
        finally:
            self.cf.CFRelease(event)

    def post(self, kind, point, click_count=1):
        event = self.cg.CGEventCreateMouseEvent(None, kind, Point(*point), 0)
        if not event:
            raise RuntimeError("Unable to create macOS pointer event")
        try:
            # kCGMouseEventClickState: a complete down/up pair is one click.
            self.cg.CGEventSetIntegerValueField(event, 1, click_count)
            self.cg.CGEventPost(0, event)  # kCGHIDEventTap
        finally:
            self.cf.CFRelease(event)


def list_displays():
    displays = CoreGraphics().displays()
    if not displays:
        raise RuntimeError("No active displays visible. Run from a regular terminal in your desktop session.")
    for d in displays:
        r = d["bounds"]
        print(f"{d['id']}: {r.size.width:g} x {r.size.height:g} "
              f"at ({r.origin.x:g}, {r.origin.y:g})"
              f"{' built-in' if d['builtin'] else ' external'}{' main' if d['main'] else ''}")


class KeyboardRegion:
    """Read the helper's visible tap regions; never inspect key labels or text."""

    def __init__(self, path=None):
        self.path = Path(path) if path is not None else Path(__file__).parent / '.build/touch-keyboard.json'

    def contains(self, point):
        return self._rect_at(point, 'tap_regions') is not None

    def key_at(self, point):
        return self._rect_at(point, 'key_regions')

    def _rect_at(self, point, field):
        try:
            data = json.loads(self.path.read_text())
            pid = data['pid']
            if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
                return None
            age = time.time() - float(data['timestamp'])
            if not 0 <= age <= 3:
                return None
            os.kill(pid, 0)  # process existence only
            for rect in data[field]:
                x, y, width, height = map(float, rect)
                if not all(math.isfinite(v) for v in (x, y, width, height)) or width <= 0 or height <= 0:
                    continue
                if x <= point[0] <= x + width and y <= point[1] <= y + height:
                    return x, y, width, height
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return None


class MacPointerDevice:
    """Touchscreen, relative trackpad, or single-finger scroll output.

    Physical mouse movement cancels the current gesture. A fresh contact after
    all fingers lift is required before the sensor can control the cursor again.
    """

    def __init__(self, display_id=None, api=None, mode="touchscreen", gain=1.0,
                 scroll_gain=1.0, natural_scroll=True, clock=None, keyboard_hit_test=None,
                 keyboard_target=None):
        if mode not in ("touchscreen", "trackpad", "scroll"):
            raise ValueError("Unknown macOS input mode")
        if not all(math.isfinite(v) and 0.1 <= v <= 5 for v in (gain, scroll_gain)):
            raise ValueError("Pointer and scroll gains must be between 0.1 and 5")
        self.api = api or CoreGraphics()
        displays = self.api.displays()
        if not displays:
            raise RuntimeError("No active displays visible. Run from a regular terminal in your desktop session.")
        if display_id is None:
            if len(displays) != 1:
                raise RuntimeError("Select the touchscreen display with --display ID; see --list-displays")
            display_id = displays[0]["id"]
        if not any(d["id"] == display_id for d in displays):
            raise RuntimeError(f"Display {display_id} is not active; see --list-displays")
        if not self.api.allowed():
            raise RuntimeError("Allow the app running Python (e.g. Visual Studio Code/Terminal) in "
                               "System Settings > Privacy & Security > Accessibility, then restart.")
        self.display_id, self.mode = display_id, mode
        self.gain, self.scroll_gain = gain, scroll_gain
        self.natural_scroll = natural_scroll
        self.clock = clock or time.monotonic
        self.owner = None
        self.button_down = False
        self.click_count = 1
        self.wait_for_lift = False
        self.noise_paused = False
        self.pause_until = 0.0
        self.position = self.api.pointer_position()
        self.sent_positions = deque(maxlen=16)
        self.gesture = None
        self.anchor = None
        self.started = 0.0
        self.start_xy = None
        self.travel = 0.0
        self.last_tap = None
        self.scroll_ids = None
        self.scroll_rest = (0.0, 0.0)
        self.keyboard_contacts = {}
        region = KeyboardRegion()
        self.keyboard_hit_test = keyboard_hit_test or region.contains
        self.keyboard_target = keyboard_target or region.key_at
        self.keyboard_blocked_until = 0.0
        self.drag_slop = 24.0  # display points: incidental tap jitter is not a drag
        self.pointer_samples = deque(maxlen=3)
        self.pointer_confirmed = False
        self.pointer_blocked_until = 0.0
        self.statistics = {'mouse_down': 0, 'mouse_up': 0, 'drag_updates': 0,
                           'scroll_updates': 0, 'noise_pauses': 0}

    def _mouse(self, kind, position, now=None):
        if not all(math.isfinite(v) for v in position):
            raise RuntimeError("Non-finite pointer coordinates")
        self.api.post(kind, position, click_count=self.click_count)
        field = {1: 'mouse_down', 2: 'mouse_up', 6: 'drag_updates'}.get(kind)
        if field:
            self.statistics[field] += 1
        self.position = position
        self.sent_positions.append((self.clock() if now is None else now, position))
        if kind == 1:
            self.button_down = True
        elif kind == 2:
            self.button_down = False

    def _release(self):
        if self.button_down:
            # Release where the real cursor is now, so cleanup never warps it
            # back to the last touchscreen position.
            self._mouse(2, self.api.pointer_position())

    def _reset_gesture(self):
        self.owner = None
        self.gesture = None
        self.anchor = None
        self.start_xy = None
        self.travel = 0.0
        self.scroll_ids = None
        self.scroll_rest = (0.0, 0.0)
        self.keyboard_contacts.clear()
        self.pointer_samples.clear()
        self.pointer_confirmed = False

    def suspend(self, noise=False):
        self._release()
        self._reset_gesture()
        self.last_tap = None
        self.wait_for_lift = True
        self.noise_paused = self.noise_paused or noise
        self.pause_until = self.clock() + (1.0 if self.noise_paused else 0.75)
        self.sent_positions.clear()

    def reject_noise(self):
        if not self.noise_paused:
            self.statistics['noise_pauses'] += 1
            print('Touch input paused for sensor interference; keep the screen untouched.', flush=True)
        self.suspend(noise=True)

    def _physical_takeover(self, now):
        if not self.sent_positions:
            return False
        current = self.api.pointer_position()
        recent = [p for t, p in self.sent_positions if now - t < 0.2]
        expected = recent or [self.sent_positions[-1][1]]
        if min(math.dist(current, p) for p in expected) > 18:
            self.suspend()
            self.position = current
            print("Touch input paused for the normal mouse; lift all fingers to resume.", flush=True)
            return True
        return False

    @staticmethod
    def _screen_point(touch, bounds):
        if not all(math.isfinite(v) for v in (touch.x, touch.y)):
            raise RuntimeError("Non-finite touch coordinates")
        x, y = min(max(touch.x, 0), 1), min(max(touch.y, 0), 1)
        return (bounds.origin.x + x * max(0, bounds.size.width - 1),
                bounds.origin.y + y * max(0, bounds.size.height - 1))

    @staticmethod
    def _clamp_pointer(point, displays):
        # Relative movement may cross to other monitors, unlike absolute touch.
        choices = []
        for d in displays:
            r = d['bounds']
            choices.append((min(max(point[0], r.origin.x), r.origin.x + r.size.width - 1),
                            min(max(point[1], r.origin.y), r.origin.y + r.size.height - 1)))
        return min(choices, key=lambda p: math.dist(p, point))

    def report(self, events, active):
        now = self.clock()
        displays = self.api.displays()
        display = next((d for d in displays if d['id'] == self.display_id), None)
        if display is None:
            self.close()
            raise RuntimeError("Selected display disconnected; restart with --display ID")
        if self._physical_takeover(now):
            return
        fresh = [t for t in active if getattr(t, 'misses', 0) == 0]
        if any(not all(math.isfinite(v) for v in (t.x, t.y)) for t in fresh):
            raise RuntimeError("Non-finite touch coordinates")
        # This backend supports one pointer or two-finger scrolling. Three or
        # more simultaneous blobs are ambiguous noise/palm input, never scroll.
        if len(fresh) > 2 and not self.noise_paused:
            self.reject_noise()
        if self.wait_for_lift:
            if self.noise_paused and active:
                self.pause_until = now + 1.0
            if not active and now >= self.pause_until:
                self.wait_for_lift = False
                self.noise_paused = False
                print("Touch input resumed.", flush=True)
            return
        if self.mode == 'touchscreen':
            presses = {e['id'] for e in events if e['type'] == 'press'}
            keys = {t.id: self._screen_point(t, display['bounds']) for t in fresh
                    if t.id in presses and self.keyboard_hit_test(self._screen_point(t, display['bounds']))}
            if self.keyboard_contacts or keys:
                self._keyboard(events, active, keys, display['bounds'], now)
                return
        if not active:
            self._finish(now)
            return
        if self.mode == 'scroll' or len(fresh) >= 2:
            self._scroll(fresh, display['bounds'])
            return
        if self.gesture in ('scroll', 'blocked'):
            if self.gesture == 'scroll' and len(active) >= 2:
                return  # tolerate a short signal dropout without ending scrolling
            # Lifting one of two scrolling fingers cannot become a click/move.
            self.gesture = 'blocked'
            return
        if self.mode == 'trackpad':
            self._trackpad(events, active, fresh, display['bounds'], displays, now)
        else:
            self._touchscreen(events, active, display['bounds'], now)

    def _touchscreen(self, events, active, bounds, now):
        if self.owner is not None:
            touch = next((t for t in active if t.id == self.owner), None)
            if touch is None:
                self._release()
                self._reset_gesture()
                self.wait_for_lift = True
            elif getattr(touch, 'misses', 0) != 0:
                if not self.pointer_confirmed:
                    self.pointer_samples.clear()
            elif any(e['id'] == self.owner and e['type'] == 'move' for e in events):
                point = self._screen_point(touch, bounds)
                if self.gesture == 'pending' and now - self.started > 1.2:
                    self._reset_gesture()
                    self.wait_for_lift = True
                    return
                if not self.pointer_confirmed:
                    self.pointer_samples.append(point)
                    if len(self.pointer_samples) < 3 or now - self.started < 0.025:
                        return
                    anchor = tuple(median(p[i] for p in self.pointer_samples) for i in (0, 1))
                    if max(math.dist(p, anchor) for p in self.pointer_samples) > 48:
                        return
                    self.anchor = anchor
                    self.pointer_confirmed = True
                if self.gesture != 'drag':
                    if math.dist(point, self.anchor) < self.drag_slop:
                        return
                    self.click_count = 1
                    self._mouse(1, self.anchor, now)
                    self.gesture = 'drag'
                self._mouse(6, point, now)
        else:
            presses = {e['id'] for e in events if e['type'] == 'press'}
            touch = next((t for t in sorted(active, key=lambda t: t.slot) if t.id in presses), None)
            if touch is not None:
                if now < self.pointer_blocked_until:
                    self.wait_for_lift = True
                    return
                self.owner, self.gesture = touch.id, 'pending'
                self.started = now
                self.anchor = self._screen_point(touch, bounds)
                self.pointer_samples.append(self.anchor)
                self.sent_positions.append((now, self.api.pointer_position()))

    def _keyboard(self, events, active, keys, bounds, now):
        if keys and not self.keyboard_contacts:
            self._release()
            self._reset_gesture()
            if now < self.keyboard_blocked_until:
                self.wait_for_lift = bool(active)
                return
            self.gesture = 'keytap'
            self.sent_positions.append((now, self.api.pointer_position()))
            # Extra blobs during a finger's landing/lift are not additional keys.
            owner = min((t for t in active if t.id in keys), key=lambda t: t.slot)
            self.keyboard_contacts[owner.id] = {'samples': [], 'target': None}
        for touch in active:
            contact = self.keyboard_contacts.get(touch.id)
            if contact is None:
                continue
            if getattr(touch, 'misses', 0) != 0:
                if contact['target'] is None:
                    contact['samples'].clear()
                continue
            if contact['target'] is None and len(contact['samples']) < 5:
                point = self._screen_point(touch, bounds)
                contact['samples'].append(self.keyboard_target(point))
                counts = Counter(target for target in contact['samples'] if target is not None)
                if counts:
                    target, votes = counts.most_common(1)[0]
                    if votes >= 3 and votes / len(contact['samples']) >= 0.7:
                        contact['target'] = target
        released = {e['id'] for e in events if e['type'] == 'release'}
        for tid in list(self.keyboard_contacts):
            if tid in released:
                target = self.keyboard_contacts.pop(tid)['target']
                if target is not None:
                    x, y, width, height = target
                    point = x + width / 2, y + height / 2
                    if self.keyboard_target(point) == target:
                        self.click_count = 1
                        self._mouse(1, point, now)
                        self._mouse(2, point, now)
                self.keyboard_blocked_until = now + 0.14
        # Require lift before another key; reject short release echoes as well.
        if not self.keyboard_contacts:
            self._reset_gesture()
            self.wait_for_lift = bool(active)

    def _trackpad(self, events, active, fresh, bounds, displays, now):
        if self.owner is None:
            presses = {e['id'] for e in events if e['type'] == 'press'}
            touch = next((t for t in fresh if t.id in presses), None)
            if touch is None:
                return
            self.owner, self.gesture = touch.id, 'pointer'
            self.anchor = self.start_xy = (touch.x, touch.y)
            self.started, self.travel = now, 0.0
            self.sent_positions.append((now, self.api.pointer_position()))
            if (self.last_tap is not None and now - self.last_tap[0] <= 0.35
                    and math.dist(self.start_xy, self.last_tap[1]) <= 0.035):
                self.click_count = 2
                self._mouse(1, self.api.pointer_position(), now)
            self.last_tap = None
            return
        touch = next((t for t in active if t.id == self.owner), None)
        if touch is None:
            self._finish(now, allow_tap=False)
            self.wait_for_lift = True
            return
        if touch not in fresh or not any(e['id'] == self.owner and e['type'] == 'move' for e in events):
            return
        xy = (touch.x, touch.y)
        dx, dy = xy[0] - self.anchor[0], xy[1] - self.anchor[1]
        self.anchor = xy
        self.travel = max(self.travel, math.dist(xy, self.start_xy))
        if math.hypot(dx, dy) > 0.075:
            self.travel = float('inf')
            return  # ignore a sensor jump, re-anchor instead of throwing the cursor
        if dx or dy:
            px, py = self.api.pointer_position()
            position = (px + dx * bounds.size.width * self.gain,
                        py + dy * bounds.size.height * self.gain)
            self._mouse(6 if self.button_down else 5, self._clamp_pointer(position, displays), now)

    def _scroll(self, fresh, bounds):
        needed = 1 if self.mode == 'scroll' else 2
        if len(fresh) < needed:
            return
        fingers = sorted(fresh, key=lambda t: t.id)[:needed]
        ids = tuple(t.id for t in fingers)
        xy = (sum(t.x for t in fingers) / needed, sum(t.y for t in fingers) / needed)
        if self.gesture != 'scroll' or ids != self.scroll_ids:
            self._release()
            self.owner = None
            self.gesture, self.scroll_ids, self.anchor = 'scroll', ids, xy
            self.last_tap = None
            self.scroll_rest = (0.0, 0.0)
            self.sent_positions.append((self.clock(), self.api.pointer_position()))
            return
        dx, dy = xy[0] - self.anchor[0], xy[1] - self.anchor[1]
        self.anchor = xy
        if math.hypot(dx, dy) > 0.075:
            return
        sign = 1 if self.natural_scroll else -1
        rx, ry = self.scroll_rest
        rx += sign * dx * bounds.size.width * self.scroll_gain
        ry += sign * dy * bounds.size.height * self.scroll_gain
        ix, iy = int(rx), int(ry)
        self.scroll_rest = rx - ix, ry - iy
        if ix or iy:
            self.api.scroll(iy, ix)
            self.statistics['scroll_updates'] += 1

    def _finish(self, now, allow_tap=True):
        if self.button_down:
            self._release()
            self.last_tap = None
            if self.mode == 'touchscreen':
                self.pointer_blocked_until = now + 0.12
        elif (allow_tap and self.mode == 'touchscreen' and self.gesture == 'pending'
              and self.pointer_confirmed and 0.04 <= now - self.started <= 1.2):
            self.click_count = 1
            self._mouse(1, self.anchor, now)
            self._mouse(2, self.anchor, now)
            self.pointer_blocked_until = now + 0.12
        elif (allow_tap and self.mode == 'trackpad' and self.gesture == 'pointer'
              and 0.04 <= now - self.started <= 0.4 and self.travel <= 0.015):
            self.click_count = 1
            point = self.api.pointer_position()
            self._mouse(1, point, now)
            self._mouse(2, point, now)
            self.last_tap = now, self.start_xy
        elif self.gesture is not None:
            self.last_tap = None
        self._reset_gesture()

    def close(self):
        self._release()
        self._reset_gesture()
        self.sent_positions.clear()
