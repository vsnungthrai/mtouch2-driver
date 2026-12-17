#!/usr/bin/env python3
"""Open the existing local controller or run it until this terminal closes."""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
URL = 'http://127.0.0.1:8793'


def available():
    try:
        with urllib.request.urlopen(URL + '/status', timeout=1) as response:
            status = json.load(response)
            return 'keyboard' in status and 'config' in status and 'running' in status
    except (urllib.error.URLError, ValueError, TimeoutError):
        return False


def main():
    if sys.platform != 'darwin':
        sys.exit('This launcher requires macOS.')
    if available():
        subprocess.run(['open', URL], check=True)
        print('Opened the existing controller. Its input state was preserved.')
        return
    if not (ROOT / '.build/mtouch2-keyboard').exists():
        subprocess.run(['bash', str(ROOT / 'tools/build-keyboard.sh')], cwd=ROOT, check=True)
    process = subprocess.Popen([sys.executable, '-u', str(ROOT / 'tools/macos_control.py')], cwd=ROOT)
    try:
        for _ in range(25):
            if process.poll() is not None:
                sys.exit(process.returncode)
            if available():
                subprocess.run(['open', URL], check=True)
                print('Press Start in the page. Keep the touchscreen untouched for about 12 seconds.')
                print('Keep this terminal open. Ctrl+C stops the controller and input.')
                break
            time.sleep(.2)
        else:
            raise RuntimeError('The local controller did not become ready.')
        process.wait()
    except KeyboardInterrupt:
        pass
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)


if __name__ == '__main__':
    main()
