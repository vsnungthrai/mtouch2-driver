#!/usr/bin/env python3
"""Local start/stop and mode controls for the macOS MTouch2 driver (port 8793)."""

import argparse
import json
import math
import secrets
import signal
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
CONFIG_FILE = ROOT / "settings.macos.json"
MODES = ("touchscreen", "trackpad", "scroll")


def validate_config(values):
    config = {"mode": values.get("mode", "touchscreen"), "gain": float(values.get("gain", 1)),
              "scroll_gain": float(values.get("scroll_gain", 1)),
              "invert_scroll": values.get("invert_scroll", False),
              "responsive": values.get("responsive", True), "display": values.get("display"),
              "keyboard": values.get("keyboard", "auto")}
    if config["mode"] not in MODES:
        raise ValueError("Choose touchscreen, trackpad or scroll mode")
    if config["keyboard"] not in ("auto", "always", "off"):
        raise ValueError("Choose automatic, always visible or off for the keyboard")
    if not all(math.isfinite(config[k]) and 0.1 <= config[k] <= 5 for k in ("gain", "scroll_gain")):
        raise ValueError("Speeds must be between 0.1 and 5")
    if not all(isinstance(config[k], bool) for k in ("invert_scroll", "responsive")):
        raise ValueError("Options must be true or false")
    if config["display"] is not None:
        if isinstance(config["display"], bool) or not isinstance(config["display"], int) or config["display"] <= 0:
            raise ValueError("Select a valid display ID")
    return config


class TouchKeyboard:
    def __init__(self):
        self.lock = threading.RLock()
        self.process = None
        self.message = "Keyboard off."
        self.visible = False

    def status(self):
        with self.lock:
            return {"running": self.process is not None and self.process.poll() is None,
                    "message": self.message, "visible": self.visible}

    def start(self, mode, display):
        self.stop()
        if mode == "off":
            return
        binary = ROOT / ".build/mtouch2-keyboard"
        if not binary.exists():
            self.message = "Touch keyboard unavailable. Build it with: bash tools/build-keyboard.sh"
            return
        cmd = [str(binary)]
        if mode == "always":
            cmd.append("--always")
        if display is not None:
            cmd += ["--display", str(display)]
        with self.lock:
            try:
                process = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, text=True)
            except OSError as exc:
                self.message = f"Touch keyboard unavailable: {exc}"
                return
            self.process = process
            self.message = "Starting touch keyboard…"
            threading.Thread(target=self._read, args=(process,), daemon=True).start()

    def _read(self, process):
        last_error = ""
        for line in process.stdout:
            line = line.strip()
            with self.lock:
                if self.process is not process:
                    continue
                if line.startswith("KEYBOARD_READY"):
                    self.message = "Touch keyboard ready. Tap a text field."
                elif line == "KEYBOARD_VISIBLE":
                    self.visible = True
                    self.message = "Touch keyboard visible."
                elif line == "KEYBOARD_HIDDEN":
                    self.visible = False
                    self.message = "Touch keyboard hidden. Tap a text field to show it."
                elif line.startswith("KEYBOARD_ERROR"):
                    self.message = last_error = line.replace("KEYBOARD_ERROR ", "", 1)
            if line.startswith("KEYBOARD_"):
                print(line, flush=True)
        code = process.wait()
        with self.lock:
            if self.process is process:
                self.visible = False
                self.message = "Keyboard off." if code == 0 else (last_error or "Touch keyboard exited unexpectedly.")

    def stop(self):
        with self.lock:
            process = self.process
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired as exc:
                    raise RuntimeError("Waiting for the touch keyboard to close") from exc
            self.visible = False
            self.message = "Keyboard off."
            self.process = None


class Driver:
    def __init__(self, config_file=CONFIG_FILE):
        self.lock = threading.RLock()
        self.process = None
        self.ready = False
        self.input_stats = {}
        self.message = "Stopped. Choose a mode and press Start."
        self.config_file = config_file
        self.keyboard = TouchKeyboard()
        try:
            self.config = validate_config(json.loads(config_file.read_text()))
            # Trackpad/scroll are temporary choices; direct touch is the user's
            # requested startup default. Keep speeds and keyboard preference.
            self.config["mode"] = "touchscreen"
        except (OSError, ValueError, TypeError, AttributeError):
            self.config = validate_config({})

    def status(self):
        with self.lock:
            running = self.process is not None and self.process.poll() is None
            return {"running": running, "ready": running and self.ready,
                    "message": self.message, "config": dict(self.config),
                    "input_stats": dict(self.input_stats),
                    "keyboard": self.keyboard.status()}

    def start(self, values):
        config = validate_config(values)
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                raise ValueError("Press Stop before changing mode or speed")
            cmd = [sys.executable, "-u", str(ROOT / "mtouch2d.py"), "--mode", config["mode"],
                   "--gain", str(config["gain"]), "--scroll-gain", str(config["scroll_gain"])]
            if config["display"] is not None:
                cmd += ["--display", str(config["display"])]
            if config["responsive"]:
                cmd.append("--responsive")
            if config["invert_scroll"]:
                cmd.append("--invert-scroll")
            self.config_file.write_text(json.dumps(config, indent=2) + "\n")
            self.config = config
            self.input_stats = {}
            self.message, self.ready = "Starting. Keep hands off for about twelve seconds.", False
            process = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, text=True)
            self.process = process
            self.keyboard.start(config["keyboard"] if config["mode"] == "touchscreen" else "off",
                                config["display"])
            threading.Thread(target=self._read, args=(process,), daemon=True).start()

    def _read(self, process):
        last_line = ""
        for line in process.stdout:
            line = line.strip()
            if line.startswith('INPUT_STATS '):
                try:
                    stats = json.loads(line.removeprefix('INPUT_STATS '))
                except ValueError:
                    continue
                with self.lock:
                    if self.process is process:
                        self.input_stats = stats
                continue
            if not line or line.startswith("Settings:"):
                continue
            last_line = line
            with self.lock:
                if self.process is not process:
                    continue
                if "output ready." in line or line == "Touch input resumed.":
                    self.ready = True
                    self.message = f"Running in {self.config['mode']} mode."
                elif "paused for the normal mouse" in line:
                    self.message = "Paused for your normal mouse. Lift all fingers to resume."
                elif "paused for sensor interference" in line:
                    self.message = "Paused for sensor noise. Keep hands off; input resumes after a quiet interval."
                elif line.startswith("Calibrating"):
                    self.message = "Learning the baseline. Keep hands off for about twelve seconds."
                elif line.startswith('Checking idle sensor'):
                    self.message = "Checking sensor noise. Keep hands off; desktop input is still off."
                elif "not found" in line or line.startswith("Driver stopped:"):
                    self.message = line
            print(line, flush=True)
        code = process.wait()
        with self.lock:
            if self.process is process:
                self.keyboard.stop()
                self.ready = False
                self.message = "Stopped." if code == 0 else (last_line or "Driver exited. Press Start to retry.")

    def stop(self):
        with self.lock:
            process = self.process
            if process is not None and process.poll() is None:
                process.terminate()  # SIGTERM reaches mouse-up cleanup in mtouch2d.main
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired as exc:
                    raise RuntimeError("Stop requested; waiting for the driver to release USB") from exc
            self.keyboard.stop()
            if self.process is process:
                self.ready = False
                self.message = "Stopped. Your normal mouse has control."
                self.process = None


def main():
    if sys.platform != "darwin":
        sys.exit("This controller requires macOS")
    from macos_input import CoreGraphics
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8793)
    args = ap.parse_args()
    driver, token = Driver(), secrets.token_urlsafe(24)
    page = (ROOT / "macos-control.html").read_text().replace("__TOKEN__", token).encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_json(self, data, code=200):
            body = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)
            elif self.path == "/status":
                status = driver.status()
                try:
                    status["displays"] = [{"id": d["id"], "builtin": d["builtin"],
                        "width": d["bounds"].size.width, "height": d["bounds"].size.height}
                        for d in CoreGraphics().displays()]
                except (RuntimeError, OSError):
                    status["displays"] = []
                self.send_json(status)
            else:
                self.send_error(404)

        def do_POST(self):
            if self.headers.get("X-MTouch2-Token") != token:
                self.send_json({"error": "Reload the controller page before using its controls"}, 403)
                return
            if self.path not in ("/start", "/stop", "/keyboard/show", "/keyboard/hide"):
                self.send_error(404)
                return
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 <= length <= 4096:
                    raise ValueError("Invalid request size")
                values = json.loads(self.rfile.read(length) or b"{}")
                if self.path == "/start":
                    driver.start(values)
                elif self.path == "/stop":
                    driver.stop()
                else:
                    with driver.lock:
                        if self.path == "/keyboard/show":
                            driver.keyboard.start("always", driver.config["display"])
                        else:
                            driver.keyboard.stop()
            except (ValueError, TypeError, AttributeError, OSError, RuntimeError) as exc:
                self.send_json({"error": str(exc)}, 409)
                return
            self.send_json(driver.status())

    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError as exc:
        sys.exit(f"Can't open controller port {args.port}: {exc}")

    def stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    print(f"Mac controls on http://127.0.0.1:{args.port} (input stopped until Start)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            driver.stop()
        finally:
            server.server_close()


if __name__ == "__main__":
    main()
