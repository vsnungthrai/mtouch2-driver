"""Hardware-free regression checks: calibration geometry and macOS pointer lifecycle."""

import sys
import json
import os
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import demo
import mtouch2d as driver
from macos_input import KeyboardRegion, MacPointerDevice, Point, Rect, Size


class CalibrationTests(unittest.TestCase):
    def test_known_perspective_and_unseen_points(self):
        h = [0.9, 0.03, 0.06, -0.02, 0.92, 0.05, 0.02, -0.02, 1]
        src = np.array(demo.CAL_TARGETS)
        dst = [driver.apply_homography(h, *p) for p in src]
        fitted = driver.fit_homography(src, dst)
        for point in ((0, 0), (1, 1), (0.3, 0.7)):
            np.testing.assert_allclose(driver.apply_homography(fitted, *point),
                                       driver.apply_homography(h, *point), atol=1e-10)

    def test_four_points_and_affine(self):
        for src in ([[0, 0], [1, 0], [0, 1]], [[0, 0], [1, 0], [0, 1], [1, 1]]):
            dst = np.asarray(src) * 0.8 + 0.1
            fitted = driver.fit_homography(src, dst)
            np.testing.assert_allclose(driver.apply_homography(fitted, 0.5, 0.5), [0.5, 0.5])

    def test_degenerate_and_invalid_points(self):
        cases = [([[0, 0]] * 9, demo.CAL_TARGETS),
                 ([[x, x] for x in range(9)], demo.CAL_TARGETS),
                 ([[0, 0]], [[0, 0]]),
                 ([[np.nan, 0], [1, 0], [0, 1]], [[0, 0], [1, 0], [0, 1]]),
                 (demo.CAL_TARGETS, demo.CAL_TARGETS[:-1])]
        for src, dst in cases:
            with self.subTest(src=src), self.assertRaises(ValueError):
                driver.fit_homography(src, dst)

    def test_calibration_rejects_wrong_targets(self):
        cal = demo.Calibration()
        cal.points = [list(p) for p in demo.CAL_TARGETS]
        cal.points[0], cal.points[4] = cal.points[4], cal.points[0]
        cal.fit()
        self.assertFalse(cal.result['valid'])
        cal.points = [[0.5, 0.5]] * 9
        cal.fit()
        self.assertFalse(cal.result['valid'])

    def test_agreeing_taps_fit_and_disagreement_retries(self):
        cal = demo.Calibration()
        cal.start()
        cal.add_sample([0.1, 0.1])
        cal.add_sample([0.8, 0.8])
        self.assertEqual(cal.idx, 0)
        self.assertEqual(len(cal.samples[0]), 1)
        cal.start()
        for point in demo.CAL_TARGETS:
            cal.add_sample(point)
            cal.add_sample(point)
            self.assertTrue(cal.awaiting_confirmation)
            cal.confirm()
        self.assertTrue(cal.result['valid'])
        self.assertLess(cal.result['max'], 1e-10)

    def test_unarmed_noise_and_unconfirmed_target_cannot_advance(self):
        cal = demo.Calibration()
        cal.start()
        first = touch()
        cal.observe([dict(type='press', id=1, x=.1, y=.1)], [first], now=100)
        cal.observe([dict(type='release', id=1, x=.1, y=.1)], [], now=100.2)
        self.assertEqual(cal.samples[0], [])
        for _ in range(4):
            cal.add_sample([.1, .1])
        self.assertEqual(cal.idx, 0)
        self.assertEqual(len(cal.samples[0]), 2)
        self.assertIsNone(cal.points[0])
        cal.confirm()
        self.assertEqual(cal.idx, 1)
        with self.assertRaises(ValueError):
            cal.confirm()

    def test_arming_requires_quiet_gap(self):
        cal = demo.Calibration()
        cal.start()
        cal.last_activity = 100
        with self.assertRaises(ValueError):
            cal.arm(now=100.1)
        cal.arm(now=100.5)
        self.assertEqual(cal.armed_until, 108.5)

    def test_one_sample_per_episode_and_rejects_overlapping_fingers(self):
        cal = demo.Calibration()
        cal.start()
        cal.last_activity = 99
        cal.arm(now=100)
        def ev(kind, tid=1):
            return dict(type=kind, id=tid, x=.1, y=.1)
        first = touch(x=.1, y=.1)
        second = touch(2, x=.1, y=.1)
        cal.observe([ev('press')], [first], now=100.1)
        cal.observe([ev('press', 2)], [first, second], now=100.2)
        cal.observe([ev('release'), ev('release', 2)], [], now=100.3)
        self.assertEqual(cal.samples[0], [])
        self.assertEqual(cal.rejected, 1)
        cal.observe([ev('press')], [first], now=101)
        cal.observe([ev('release')], [], now=101.2)
        self.assertEqual(len(cal.samples[0]), 1)
        # A bounce too soon after release is not a second tap.
        cal.observe([ev('press')], [first], now=101.3)
        cal.observe([ev('release')], [], now=101.4)
        self.assertEqual(len(cal.samples[0]), 1)
        cal.observe([ev('press')], [first], now=102)
        cal.observe([ev('release')], [], now=102.2)
        self.assertTrue(cal.awaiting_confirmation)
        self.assertEqual(cal.idx, 0)

    def test_expired_window_ignores_touches(self):
        cal = demo.Calibration()
        cal.start()
        cal.last_activity = 99
        cal.arm(now=100)
        cal.observe([dict(type='press', id=1, x=.1, y=.1)], [touch()], now=109)
        cal.observe([dict(type='release', id=1, x=.1, y=.1)], [], now=109.2)
        self.assertEqual(cal.samples[0], [])
        self.assertEqual(cal.armed_until, 0)

    def test_unstable_and_long_touch_are_rejected(self):
        for end_x, duration in ((.3, .2), (.1, 2)):
            cal = demo.Calibration()
            cal.start()
            cal.last_activity = 99
            cal.arm(now=100)
            cal.observe([dict(type='press', id=1, x=.1, y=.1)],
                        [touch(x=.1, y=.1)], now=100.1)
            cal.observe([dict(type='release', id=1, x=end_x, y=.1)],
                        [], now=100.1 + duration)
            self.assertEqual(cal.samples[0], [])
            self.assertEqual(cal.rejected, 1)

    def test_redo_discards_pending_samples_and_disarms(self):
        cal = demo.Calibration()
        cal.start()
        cal.add_sample([.1, .1])
        cal.add_sample([.1, .1])
        cal.back()
        self.assertEqual(cal.idx, 0)
        self.assertEqual(cal.samples[0], [])
        self.assertFalse(cal.awaiting_confirmation)
        self.assertEqual(cal.armed_until, 0)

    def test_raw_tracking_bypasses_smoothing_and_deadzone(self):
        tracker = driver.Tracker(driver.Settings(smoothing=0.95, deadzone=0.05))
        tracker.raw = True
        blob = dict(row=20, col=30)
        tracker.step([blob])
        tracker.step([dict(row=21, col=31)])
        np.testing.assert_allclose([tracker.active[0].x, tracker.active[0].y],
                                   driver.to_screen(21, 31, raw=True))


class USBTests(unittest.TestCase):
    def test_already_configured_device_is_not_reset(self):
        dev = Mock()
        dev.is_kernel_driver_active.return_value = False
        with patch.object(driver.usb.core, 'find', return_value=dev), \
                patch.object(driver.usb.util, 'claim_interface') as claim, \
                patch.object(driver.usb.util, 'dispose_resources') as dispose:
            reader = driver.FrameReader()
            dev.set_configuration.assert_not_called()
            claim.assert_called_once_with(dev, 0)
            reader.close()
            dispose.assert_called_once_with(dev)

    def test_failed_claim_releases_resources(self):
        dev = Mock()
        dev.is_kernel_driver_active.return_value = False
        with patch.object(driver.usb.core, 'find', return_value=dev), \
                patch.object(driver.usb.util, 'claim_interface', side_effect=driver.usb.core.USBError('busy')), \
                patch.object(driver.usb.util, 'dispose_resources') as dispose:
            with self.assertRaises(driver.usb.core.USBError):
                driver.FrameReader()
            dispose.assert_called_once_with(dev)

    def test_deadline_expires_even_when_stream_times_out(self):
        reader = object.__new__(driver.FrameReader)
        reader.dev = Mock()
        reader.dev.read.side_effect = driver.usb.core.USBTimeoutError('timeout')
        reader.buf = bytearray()
        with patch.object(driver.time, 'monotonic', side_effect=[0, 2]):
            self.assertEqual(list(reader.frames(deadline=1)), [])
        reader.dev.read.assert_called_once_with(driver.EP_IN, driver.FRAME * 4, timeout=1000)

    def test_stream_timeout_notifies_output_before_waiting_again(self):
        reader = object.__new__(driver.FrameReader)
        reader.dev = Mock()
        reader.dev.read.side_effect = driver.usb.core.USBTimeoutError('timeout')
        reader.buf = bytearray()
        suspended = Mock()
        with patch.object(driver.time, 'monotonic', side_effect=[0, 2]):
            self.assertEqual(list(reader.frames(deadline=1, on_timeout=suspended)), [])
        suspended.assert_called_once_with()


class DetectionTests(unittest.TestCase):
    def test_held_finger_does_not_freeze_unrelated_baseline(self):
        s = driver.Settings(temporal_frames=1, baseline_rate=0.1)
        det = driver.TouchDetector(s)
        base = np.full((63, 64), 100, dtype=np.float32)
        det.calibrate([base] * 8)
        frame = base + 1
        frame[29:32, 29:32] = 112
        for _ in range(20):
            self.assertTrue(det.update(frame))
        self.assertGreater(det.base[10, 10], 100.8)
        self.assertEqual(det.base[30, 30], 100)
        self.assertEqual(det.base[28, 28], 100)

    def test_rejected_isolated_spike_still_updates_baseline(self):
        s = driver.Settings(temporal_frames=1, baseline_rate=0.1)
        det = driver.TouchDetector(s)
        base = np.full((63, 64), 100, dtype=np.float32)
        det.calibrate([base] * 8)
        frame = base.copy()
        frame[29:32, 29:32] = 112
        frame[10, 10] = 110  # smaller than min_cells, not a touch
        det.update(frame)
        self.assertEqual(det.base[30, 30], 100)
        self.assertEqual(det.base[10, 10], 101)

    def test_single_cell_pulse_can_be_debounced_without_adjacent_cells(self):
        s = driver.Settings(temporal_frames=1, min_cells=1, press_frames=2)
        det = driver.TouchDetector(s)
        base = np.full((63, 64), 100, dtype=np.float32)
        det.calibrate([base] * 8)
        frame = base.copy()
        frame[30, 32] += 10
        tracker = driver.Tracker(s)
        self.assertEqual(tracker.step(det.update(frame)), [])
        events = tracker.step(det.update(frame))
        self.assertEqual([ev['type'] for ev in events], ['press'])


class IdleSafetyTests(unittest.TestCase):
    def setUp(self):
        self.detector = Mock(rejected=False)
        self.detector.update.return_value = []
        self.tracker = Mock()
        self.tracker.active = []
        self.tracker.step.return_value = []

    def check(self, frames=100, rate=40):
        ticks = iter(i / rate for i in range(frames + 2))
        return driver.require_idle(iter([None] * frames), self.detector,
                                   self.tracker, seconds=1, clock=lambda: next(ticks),
                                   settle_seconds=0)

    def test_clean_stream_must_complete_quiet_interval(self):
        self.assertEqual(self.check(), 40)

    def test_detected_contact_prevents_enabling_input(self):
        self.tracker.step.side_effect = [[], [], [event('press')]]
        with self.assertRaisesRegex(RuntimeError, 'Idle safety check failed'):
            self.check()

    def test_rejected_interference_prevents_enabling_input(self):
        self.detector.rejected = True
        with self.assertRaisesRegex(RuntimeError, 'Idle safety check failed'):
            self.check()

    def test_contact_already_held_cannot_pass_check(self):
        self.tracker.active = [touch()]
        with self.assertRaisesRegex(RuntimeError, 'Idle safety check failed'):
            self.check()

    def test_insufficient_frame_rate_cannot_pass_check(self):
        with self.assertRaisesRegex(RuntimeError, 'too few sensor frames'):
            self.check(rate=5)

    def test_stream_ending_early_cannot_pass_check(self):
        with self.assertRaisesRegex(RuntimeError, 'before it could finish'):
            self.check(frames=10)


class FakeGraphics:
    def __init__(self):
        self.events = []
        self.screens = [dict(id=2, bounds=Rect(Point(-1920, -1080), Size(1920, 1080)))]
        self.permission = True
        self.position = (-1000, -500)
        self.scrolls = []
        self.click_counts = []

    def displays(self):
        return self.screens

    def allowed(self):
        return self.permission

    def pointer_position(self):
        return self.position

    def scroll(self, dy, dx):
        self.scrolls.append((dy, dx))

    def post(self, kind, point, click_count=1):
        self.events.append((kind, point))
        self.position = point
        self.click_counts.append(click_count)


def touch(tid=1, x=0.5, y=0.5):
    return SimpleNamespace(id=tid, slot=tid - 1, x=x, y=y)


def event(kind, tid=1):
    return dict(type=kind, id=tid)


class PointerTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeGraphics()
        self.now = 0.0
        self.dev = MacPointerDevice(api=self.api, clock=lambda: self.now,
                                    keyboard_hit_test=lambda point: False)

    def send(self, events, active, elapsed=.02):
        self.now += elapsed
        self.dev.report(events, active)

    def settle(self, tid=1, x=.5, y=.5):
        self.send([event('press', tid)], [touch(tid, x=x, y=y)])
        for _ in range(2):
            self.send([event('move', tid)], [touch(tid, x=x, y=y)])

    def drag(self):
        self.settle()
        self.send([event('move')], [touch(x=.53)])

    def test_confirmed_tap_only_clicks_on_release_at_negative_display_origin(self):
        self.settle(x=0, y=0)
        self.assertEqual(self.api.events, [])
        self.send([event('release')], [])
        self.assertEqual(self.api.events, [(1, (-1920, -1080)), (2, (-1920, -1080))])

    def test_short_sensor_pulse_cannot_click(self):
        self.send([event('press')], [touch()])
        self.send([event('move')], [touch()])
        self.send([event('release')], [])
        self.assertEqual(self.api.events, [])

    def test_missing_frames_cannot_confirm_idle_noise(self):
        self.send([event('press')], [touch()])
        missing = touch(); missing.misses = 1
        for _ in range(4):
            self.send([], [missing])
            self.send([event('move')], [touch()])
        self.send([event('release')], [])
        self.assertEqual(self.api.events, [])

    def test_unstable_sensor_positions_cannot_click_or_drag(self):
        self.send([event('press')], [touch(x=.3)])
        for x in (.45, .6, .3, .45, .6):
            self.send([event('move')], [touch(x=x)])
        self.send([event('release')], [])
        self.assertEqual(self.api.events, [])

    def test_stuck_contact_cannot_click_when_it_eventually_releases(self):
        self.settle()
        self.send([event('move')], [touch()], elapsed=1.3)
        self.send([event('release')], [])
        self.assertEqual(self.api.events, [])

    def test_deliberate_drag_can_return_inside_the_initial_tap_radius(self):
        self.drag()
        self.send([event('move')], [touch(x=.501)])
        self.send([event('release')], [])
        self.assertEqual([kind for kind, _ in self.api.events], [1, 6, 6, 2])

    def test_drag_is_not_limited_to_the_tap_timeout(self):
        self.drag()
        self.send([event('move')], [touch(x=.55)], elapsed=2)
        self.send([event('release')], [])
        self.assertEqual([kind for kind, _ in self.api.events], [1, 6, 6, 2])

    def test_second_finger_switches_pending_tap_to_scroll_without_click(self):
        self.settle()
        self.send([event('press', 2)], [touch(), touch(2)])
        self.send([event('move'), event('move', 2)], [touch(y=.55), touch(2, y=.55)])
        self.send([event('release')], [touch(2)])
        self.send([event('move', 2)], [touch(2)])
        self.send([event('release', 2)], [])
        self.assertEqual(self.api.events, [])
        self.assertTrue(self.api.scrolls)
        self.settle(tid=3)
        self.send([event('release', 3)], [])
        self.assertEqual([kind for kind, _ in self.api.events], [1, 2])

    def test_second_finger_releases_an_active_drag(self):
        self.drag()
        self.send([event('press', 2)], [touch(x=.53), touch(2)])
        self.assertEqual([kind for kind, _ in self.api.events], [1, 6, 2])

    def test_release_echo_is_rejected_and_next_deliberate_tap_works(self):
        self.settle()
        self.send([event('release')], [])
        self.settle(tid=2)
        self.send([event('release', 2)], [])
        self.assertEqual([kind for kind, _ in self.api.events], [1, 2])
        self.send([], [], elapsed=.2)
        self.settle(tid=3)
        self.send([event('release', 3)], [])
        self.assertEqual([kind for kind, _ in self.api.events], [1, 2, 1, 2])

    def test_pending_tap_is_cancelled_by_shutdown_without_clicking(self):
        self.settle()
        self.dev.close()
        self.dev.close()
        self.assertEqual(self.api.events, [])

    def test_close_releases_drag_once(self):
        self.drag()
        self.dev.close()
        self.dev.close()
        self.assertEqual([kind for kind, _ in self.api.events], [1, 6, 2])

    def test_display_disconnect_releases_before_error(self):
        self.drag()
        self.api.screens = []
        with self.assertRaisesRegex(RuntimeError, 'disconnected'):
            self.dev.report([], [touch()])
        self.assertEqual(self.api.events[-1][0], 2)

    def test_requires_permission_and_explicit_display_with_multiple_monitors(self):
        self.api.permission = False
        with self.assertRaisesRegex(RuntimeError, 'Accessibility'):
            MacPointerDevice(api=self.api)
        self.api.permission = True
        self.api.screens *= 2
        with self.assertRaisesRegex(RuntimeError, 'Select'):
            MacPointerDevice(api=self.api)
        with self.assertRaisesRegex(RuntimeError, 'not active'):
            MacPointerDevice(display_id=999, api=self.api)

    def test_physical_mouse_cancels_pending_tap_without_warping(self):
        self.settle()
        self.api.position = (-300, -200)
        self.send([event('move')], [touch(x=.52)])
        self.send([event('release')], [])
        self.assertEqual(self.api.events, [])
        self.assertTrue(self.dev.wait_for_lift)
        self.assertEqual(self.api.position, (-300, -200))

    def test_physical_mouse_takes_over_active_drag_without_warping(self):
        self.drag()
        self.api.position = (-300, -200)
        self.send([event('move')], [touch(x=.54)])
        self.assertEqual(self.api.events[-1], (2, (-300, -200)))
        self.assertTrue(self.dev.wait_for_lift)

    def test_usb_timeout_releases_drag_and_requires_new_gesture(self):
        self.drag()
        self.dev.suspend()
        self.send([event('move')], [touch(x=.54)])
        self.assertEqual([kind for kind, _ in self.api.events], [1, 6, 2])
        self.assertTrue(self.dev.wait_for_lift)

    def test_tap_jitter_does_not_drag_or_follow_last_jitter_position(self):
        self.settle()
        point = self.dev.anchor
        self.send([event('move')], [touch(x=.505, y=.506)])
        self.send([event('release')], [])
        self.assertEqual(self.api.events, [(1, point), (2, point)])

    def test_three_blobs_pause_input_instead_of_scrolling(self):
        self.send([event('press', i) for i in (1, 2, 3)], [touch(i) for i in (1, 2, 3)])
        self.assertTrue(self.dev.noise_paused)
        self.assertEqual(self.api.events, [])
        self.assertEqual(self.api.scrolls, [])

    def test_noise_during_drag_releases_button(self):
        self.drag()
        self.send([event('press', 2), event('press', 3)],
                  [touch(x=.53), touch(2), touch(3)])
        self.assertEqual(self.api.events[-1][0], 2)
        self.assertFalse(self.dev.button_down)
        self.assertTrue(self.dev.noise_paused)

    def test_noise_pause_requires_continuous_quiet(self):
        self.dev.reject_noise()
        self.send([], [touch()], elapsed=2)
        self.send([], [], elapsed=.8)
        self.assertTrue(self.dev.wait_for_lift)
        self.send([], [], elapsed=.3)
        self.assertFalse(self.dev.wait_for_lift)
        self.assertFalse(self.dev.noise_paused)
        self.settle()
        self.send([event('release')], [])
        self.assertEqual([kind for kind, _ in self.api.events], [1, 2])

    def test_frame_interference_cancels_pending_tap(self):
        self.settle()
        self.dev.reject_noise()
        self.send([event('release')], [])
        self.assertEqual(self.api.events, [])


class KeyboardTapTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeGraphics()
        self.now = 0.0
        self.a = (-1100, -650, 200, 200)
        self.b = (-850, -650, 200, 200)
        self.dev = MacPointerDevice(api=self.api, clock=lambda: self.now,
                                    keyboard_hit_test=lambda point: True,
                                    keyboard_target=self.key_at)

    def key_at(self, point):
        for x, y, w, h in (self.a, self.b):
            if x <= point[0] <= x+w and y <= point[1] <= y+h:
                return x, y, w, h

    def send(self, events, active, elapsed=.02):
        self.now += elapsed
        self.dev.report(events, active)

    def settle(self, tid=1, x=.5):
        self.send([event('press', tid)], [touch(tid, x=x)])
        for _ in range(2):
            self.send([event('move', tid)], [touch(tid, x=x)])

    def clicks(self):
        return [pt for kind, pt in self.api.events if kind == 1]

    def test_no_button_is_held_while_finger_touches_a_key(self):
        self.settle()
        self.assertEqual(self.api.events, [])
        self.assertFalse(self.dev.button_down)

    def test_stable_key_clicks_its_center_despite_later_large_jitter(self):
        self.settle()
        self.send([event('move')], [touch(x=.6, y=.6)])
        self.send([event('move')], [touch(x=.42, y=.48)])
        self.send([event('release')], [])
        self.assertEqual(self.api.events, [(1, (-1000, -550)), (2, (-1000, -550))])
        self.assertEqual(self.api.scrolls, [])

    def test_extra_blob_cannot_type_a_second_key(self):
        self.settle()
        self.send([event('press', 2)], [touch(), touch(2, x=.6)])
        for _ in range(3):
            self.send([event('move', 2)], [touch(), touch(2, x=.6)])
        self.send([event('release')], [touch(2, x=.6)])
        self.send([event('release', 2)], [])
        self.assertEqual(self.clicks(), [(-1000, -550)])
        self.assertEqual(self.api.scrolls, [])

    def test_simultaneous_blobs_only_use_first_contact(self):
        self.send([event('press'), event('press', 2)], [touch(), touch(2, x=.6)])
        for _ in range(2):
            self.send([], [touch(), touch(2, x=.6)])
        self.send([event('release'), event('release', 2)], [])
        self.assertEqual(len(self.clicks()), 1)

    def test_short_contact_does_not_type(self):
        self.send([event('press')], [touch()])
        self.send([event('move')], [touch()])
        self.send([event('release')], [])
        self.assertEqual(self.clicks(), [])

    def test_missing_frames_do_not_confirm_key(self):
        self.send([event('press')], [touch()])
        t = touch(); t.misses = 1
        for _ in range(3):
            self.send([], [t])
        self.send([event('release')], [])
        self.assertEqual(self.clicks(), [])

    def test_first_position_outlier_does_not_choose_wrong_key(self):
        self.send([event('press')], [touch(x=.6)])
        for _ in range(3):
            self.send([event('move')], [touch()])
        self.send([event('release')], [])
        self.assertEqual(self.clicks(), [(-1000, -550)])

    def test_intermittent_noise_cannot_accumulate_confirmation(self):
        self.send([event('press')], [touch()])
        missing = touch(); missing.misses = 1
        for _ in range(4):
            self.send([], [missing])
            self.send([event('move')], [touch()])
        self.send([event('release')], [])
        self.assertEqual(self.clicks(), [])

    def test_unstable_contact_between_keys_is_rejected(self):
        self.send([event('press')], [touch()])
        for x in (.6, .5, .6, .5):
            self.send([event('move')], [touch(x=x)])
        self.send([event('release')], [])
        self.assertEqual(self.clicks(), [])

    def test_release_echo_is_rejected_but_deliberate_double_letter_is_allowed(self):
        self.settle()
        self.send([event('release')], [])
        self.settle(tid=2)
        self.send([event('release', 2)], [])
        self.assertEqual(len(self.clicks()), 1)
        self.send([], [], elapsed=.2)
        self.settle(tid=3)
        self.send([event('release', 3)], [])
        self.assertEqual(self.clicks(), [(-1000, -550)] * 2)

    def test_holding_key_never_repeats(self):
        self.settle()
        for _ in range(30):
            self.send([event('move')], [touch()])
        self.assertEqual(self.clicks(), [])
        self.send([event('release')], [])
        self.assertEqual(len(self.clicks()), 1)

    def test_normal_mouse_cancels_pending_key(self):
        self.settle()
        self.api.position = (-100, -100)
        self.send([event('move')], [touch()])
        self.send([event('release')], [])
        self.assertEqual(self.api.events, [])
        self.assertEqual(self.dev.keyboard_contacts, {})

    def test_shutdown_cancels_pending_key(self):
        self.settle()
        self.dev.close()
        self.assertEqual(self.api.events, [])
        self.assertEqual(self.dev.keyboard_contacts, {})

    def test_hidden_or_moved_keyboard_cancels_confirmed_key(self):
        self.settle()
        self.dev.keyboard_target = lambda point: None
        self.send([event('release')], [])
        self.assertEqual(self.clicks(), [])


class KeyboardRegionTests(unittest.TestCase):
    def test_only_actual_keys_have_targets_within_broad_keyboard_surface(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'keyboard.json'
            path.write_text(json.dumps({'pid': os.getpid(), 'timestamp': time.time(),
                                         'tap_regions': [[100, 200, 300, 150]],
                                         'key_regions': [[110, 210, 80, 70]]}))
            region = KeyboardRegion(path)
            self.assertEqual(region.key_at((120, 220)), (110, 210, 80, 70))
            self.assertTrue(region.contains((300, 250)))
            self.assertIsNone(region.key_at((300, 250)))

    def test_live_fresh_geometry_only_protects_its_tap_regions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'keyboard.json'
            path.write_text(json.dumps({'pid': os.getpid(), 'timestamp': time.time(),
                                         'tap_regions': [[100, 200, 300, 150]]}))
            region = KeyboardRegion(path)
            self.assertTrue(region.contains((200, 250)))
            self.assertFalse(region.contains((200, 150)))
            path.unlink()
            self.assertFalse(region.contains((200, 250)))

    def test_stale_or_dead_keyboard_geometry_is_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'keyboard.json'
            data = {'pid': os.getpid(), 'timestamp': time.time() - 10,
                    'tap_regions': [[0, 0, 100, 100]]}
            path.write_text(json.dumps(data))
            region = KeyboardRegion(path)
            self.assertFalse(region.contains((20, 20)))
            data['timestamp'] = time.time()
            path.write_text(json.dumps(data))
            with patch('macos_input.os.kill', side_effect=ProcessLookupError):
                self.assertFalse(region.contains((20, 20)))


class TrackpadTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeGraphics()
        self.now = 0.0
        self.dev = MacPointerDevice(api=self.api, mode='trackpad', clock=lambda: self.now)

    def send(self, now, events, fingers):
        self.now = now
        self.dev.report(events, fingers)

    def test_contact_does_not_jump_or_hold_button_and_movement_is_relative(self):
        self.send(0, [event('press')], [touch(x=.1, y=.1)])
        self.assertEqual(self.api.events, [])
        self.send(.1, [event('move')], [touch(x=.12, y=.1)])
        self.assertEqual(self.api.events[0][0], 5)
        np.testing.assert_allclose(self.api.events[0][1], (-961.6, -500))
        self.send(.2, [event('release')], [])
        self.assertEqual([k for k, _ in self.api.events], [5])

    def test_short_stationary_tap_clicks_at_existing_cursor(self):
        self.send(0, [event('press')], [touch(x=.9, y=.9)])
        self.send(.2, [event('release')], [])
        self.assertEqual(self.api.events, [(1, (-1000, -500)), (2, (-1000, -500))])

    def test_long_static_detection_does_not_hold_button_or_click(self):
        self.send(0, [event('press')], [touch()])
        self.send(5, [], [touch()])
        self.send(6, [event('release')], [])
        self.assertEqual(self.api.events, [])

    def test_double_tap_then_hold_drags_and_uses_double_click_state(self):
        self.send(0, [event('press')], [touch()])
        self.send(.1, [event('release')], [])
        self.send(.25, [event('press', 2)], [touch(2)])
        self.send(.3, [event('move', 2)], [touch(2, x=.53)])
        self.send(.4, [event('release', 2)], [])
        self.assertEqual([k for k, _ in self.api.events], [1, 2, 1, 6, 2])
        self.assertEqual(self.api.click_counts, [1, 1, 2, 2, 2])

    def test_two_fingers_scroll_without_clicks_or_cursor_motion(self):
        self.send(0, [event('press')], [touch()])
        self.send(.1, [event('press', 2)], [touch(), touch(2, x=.6)])
        self.send(.2, [event('move'), event('move', 2)],
                  [touch(y=.55), touch(2, x=.6, y=.55)])
        self.assertEqual(self.api.scrolls, [(54, 0)])
        self.assertEqual(self.api.events, [])
        self.send(.3, [event('release', 2)], [touch(y=.55)])
        self.send(.4, [event('move')], [touch(x=.52, y=.55)])
        self.send(.5, [event('release')], [])
        self.assertEqual(self.api.events, [])

    def test_scroll_tolerates_one_temporarily_missing_signal(self):
        fingers = [touch(), touch(2, x=.6)]
        self.send(0, [event('press'), event('press', 2)], fingers)
        fingers[1].misses = 1
        self.send(.1, [], fingers)
        self.assertEqual(self.dev.gesture, 'scroll')
        self.send(.2, [event('move'), event('move', 2)],
                  [touch(y=.52), touch(2, x=.6, y=.52)])
        self.assertTrue(self.api.scrolls)

    def test_one_finger_scroll_mode_and_inverted_direction(self):
        self.dev = MacPointerDevice(api=self.api, mode='scroll', natural_scroll=False,
                                    clock=lambda: self.now)
        self.send(0, [event('press')], [touch()])
        self.send(.1, [event('move')], [touch(y=.55)])
        self.send(.2, [event('release')], [])
        self.assertEqual(self.api.scrolls, [(-54, 0)])
        self.assertEqual(self.api.events, [])

    def test_sensor_position_jump_is_reanchored_without_cursor_jump(self):
        self.send(0, [event('press')], [touch()])
        self.send(.1, [event('move')], [touch(x=.9)])
        self.send(.2, [event('release')], [])
        self.assertEqual(self.api.events, [])

    def test_physical_mouse_can_override_relative_movement(self):
        self.send(0, [event('press')], [touch()])
        self.send(.1, [event('move')], [touch(x=.52)])
        self.api.position = (-100, -100)
        self.send(.2, [event('move')], [touch(x=.54)])
        self.assertTrue(self.dev.wait_for_lift)
        self.assertEqual(self.api.position, (-100, -100))
        self.assertEqual(len(self.api.events), 1)

    def test_relative_pointer_can_cross_to_another_display(self):
        self.api.screens.append(dict(id=3, bounds=Rect(Point(0, -1080), Size(1920, 1080))))
        self.api.position = (-10, -500)
        self.send(0, [event('press')], [touch()])
        self.send(.1, [event('move')], [touch(x=.52)])
        self.assertGreater(self.api.position[0], 0)

    def test_closing_a_double_tap_drag_releases_the_button(self):
        self.send(0, [event('press')], [touch()])
        self.send(.1, [event('release')], [])
        self.send(.2, [event('press', 2)], [touch(2)])
        self.dev.close()
        self.assertFalse(self.dev.button_down)
        self.assertEqual([k for k, _ in self.api.events], [1, 2, 1, 2])


if __name__ == '__main__':
    unittest.main()
