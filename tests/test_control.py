import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('macos_control', ROOT / 'tools/macos_control.py')
control = importlib.util.module_from_spec(spec)
spec.loader.exec_module(control)


class ControlTests(unittest.TestCase):
    def test_default_is_direct_touch_with_automatic_keyboard(self):
        config = control.validate_config({})
        self.assertEqual(config['mode'], 'touchscreen')
        self.assertEqual(config['keyboard'], 'auto')

    def test_invalid_settings_do_not_launch_a_process(self):
        for values in ({'mode': 'shell'}, {'gain': float('nan')}, {'scroll_gain': 0},
                       {'display': -1}, {'display': True}, {'responsive': 'true'}, {'keyboard': 'unknown'}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                control.validate_config(values)

    def test_only_one_child_and_stop_uses_graceful_termination(self):
        with tempfile.TemporaryDirectory() as folder:
            runner = control.Driver(Path(folder) / 'settings.macos.json')
            child = Mock()
            child.poll.return_value = None
            with patch.object(control.subprocess, 'Popen', return_value=child) as launch, \
                    patch.object(control.threading, 'Thread'):
                runner.start({'mode': 'trackpad', 'display': 2, 'gain': 1.25})
                command = launch.call_args.args[0]
                self.assertIn('trackpad', command)
                self.assertIn('--responsive', command)
                self.assertIn('1.25', command)
                with self.assertRaises(ValueError):
                    runner.start({'mode': 'scroll'})
                self.assertEqual(launch.call_count, 1)
                self.assertTrue(runner.status()['running'])
                child.wait.side_effect = lambda timeout: setattr(child.poll, 'return_value', 0)
                runner.stop()
                child.terminate.assert_called_once_with()
                child.wait.assert_called_once_with(timeout=5)
                self.assertFalse(runner.status()['running'])
                self.assertFalse(runner.status()['ready'])
            reloaded = control.Driver(Path(folder) / 'settings.macos.json')
            self.assertEqual(reloaded.config['mode'], 'touchscreen')
            self.assertEqual(reloaded.config['gain'], 1.25)

    def test_touchscreen_starts_keyboard_and_stop_closes_both(self):
        with tempfile.TemporaryDirectory() as folder:
            runner = control.Driver(Path(folder) / 'settings.macos.json')
            runner.keyboard = Mock()
            child = Mock()
            child.poll.return_value = None
            with patch.object(control.subprocess, 'Popen', return_value=child), \
                    patch.object(control.threading, 'Thread'):
                runner.start({'mode': 'touchscreen', 'display': 2})
                runner.keyboard.start.assert_called_once_with('auto', 2)
                child.wait.side_effect = lambda timeout: setattr(child.poll, 'return_value', 0)
                runner.stop()
                runner.keyboard.stop.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
