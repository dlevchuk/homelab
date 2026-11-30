#!/usr/bin/env python3
"""
Raspberry Pi 5 Hardware Sensors & Pinout Web Dashboard
Controls:
- 🌀 Active Cooler SC1148 (PWM GPIO 18, TACH GPIO 23)
- 🔔 MH-FMD Buzzer (GPIO 24)
- 💡 WS2813 RGB LEDs (SPI0 MOSI / GPIO 10)
- 👁️ HC-SR505 PIR Motion Sensor (GPIO 25)
- ⚡ YwRobot 545043 Breadboard Power Map
"""

import os
from pathlib import Path
import sys
import time
import json
import sqlite3
import socket
import signal
import http.client
from contextlib import closing
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

PORT = int(os.environ.get("DASHBOARD_PORT", "8080"))

SERVICE_ICONS = {path.stem: path for path in Path(__file__).with_name("service-icons").glob("*.png")}

HOST_SOCKET = os.environ.get("DASHBOARD_HOST_SOCKET", "/run/pi5-dashboard-host/api.sock")


def host_request(method, path, payload=None):
    connection = http.client.HTTPConnection("localhost", timeout=4)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(4)
    try:
        sock.connect(HOST_SOCKET)
        connection.sock = sock
        body = json.dumps(payload).encode() if payload is not None else None
        connection.request(method, path, body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        result = json.loads(response.read())
        if response.status != 200:
            raise OSError(result.get("error", "Host helper error"))
        return result
    finally:
        connection.close()
        sock.close()


# Hardware locks and state
hw_lock = threading.Lock()
pir_count = 0
pir_last_time = "Never"
pir_current_state = False
auto_alarm_enabled = False
led_current_mode = "off"  # "off", "color", "rainbow"
led_color = [0, 0, 0]

led_brightness = 100
led_error = None
led_generation = 0
led_lock = threading.RLock()
motion_alert_lock = threading.Lock()
gpio_error = None

HISTORY_DB = Path(os.environ.get("PIR_HISTORY_DB", "/data/motion.sqlite3"))


def motion_history(timestamp=None):
    """Keep the last 1000 rising edges, return the latest 20 for the dashboard."""
    HISTORY_DB.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(HISTORY_DB)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS motion (id INTEGER PRIMARY KEY, ts REAL NOT NULL)")
        if timestamp is not None:
            db.execute("INSERT INTO motion(ts) VALUES (?)", (timestamp,))
            db.execute("DELETE FROM motion WHERE id NOT IN (SELECT id FROM motion ORDER BY id DESC LIMIT 1000)")
        return [row[0] for row in db.execute("SELECT ts FROM motion ORDER BY id DESC LIMIT 20")]


def motion_report(period, now=None):
    now = time.time() if now is None else now
    if period == "hour":
        start, bucket_seconds, bucket_count = now - 3600, 300, 12
    elif period == "today":
        local = time.localtime(now)
        start = time.mktime(local[:3] + (0, 0, 0) + local[6:])
        bucket_seconds, bucket_count = 3600, 25
    else:
        raise ValueError("Invalid history period")
    motion_history()  # Initialize the database on first use.
    with closing(sqlite3.connect(HISTORY_DB)) as db, db:
        timestamps = [row[0] for row in db.execute(
            "SELECT ts FROM motion WHERE ts >= ? AND ts <= ? ORDER BY id DESC", (start, now))]
    buckets = [0] * bucket_count
    for timestamp in timestamps:
        index = min(bucket_count - 1, int((timestamp - start) / bucket_seconds))
        buckets[index] += 1
    return {"events": timestamps[:20], "count": len(timestamps), "buckets": buckets,
            "start": start, "bucket_seconds": bucket_seconds}


spi = None
gpio_req = None
gpiod = None


def init_hardware():
    global spi, gpio_req, gpiod
    # Try loading spidev
    try:
        import spidev
        spi = spidev.SpiDev()
        spi.open(0, 0)
        spi.max_speed_hz = 6400000
    except Exception as e:
        spi = None
        print(f"[SPI] Warning: could not open spidev (0,0): {e}")

    # Try loading gpiod
    try:
        import gpiod
        for chip_path in Path("/dev").glob("gpiochip*"):
            with gpiod.Chip(str(chip_path)) as chip:
                if chip.get_info().label == "pinctrl-rp1":
                    break
        else:
            raise RuntimeError("RP1 GPIO controller not found")
        gpio_req = gpiod.request_lines(
            str(chip_path),
            consumer='pi5_dashboard',
            config={
                25: gpiod.LineSettings(direction=gpiod.line.Direction.INPUT, bias=gpiod.line.Bias.PULL_DOWN),
                24: gpiod.LineSettings(direction=gpiod.line.Direction.OUTPUT)
            }
        )
    except Exception as e:
        gpio_req = None
        print(f"[GPIO] Warning: could not initialize gpiod: {e}")


# WS2813 bit encoding at 6.4 MHz
BIT_0 = 0xC0
BIT_1 = 0xFC

def send_ws2813_pixels(pixels, brightness=None):
    """pixels: list of (r, g, b) tuples"""
    global led_error
    if not spi:
        led_error = "SPI unavailable"
        raise OSError(led_error)
    brightness = led_brightness if brightness is None else brightness
    buf = bytearray()
    for (r, g, b) in pixels:
        for byte_val in (g, r, b):
            byte_val = byte_val * brightness // 100
            for bit_pos in range(7, -1, -1):
                buf.append(BIT_1 if (byte_val >> bit_pos) & 1 else BIT_0)
    buf.extend(bytearray([0x00] * 300))
    with hw_lock:
        try:
            spi.xfer2(list(buf))
            led_error = None
        except Exception as e:
            led_error = "SPI transfer failed"
            print(f"[SPI] xfer error: {e}", flush=True)
            raise OSError(led_error) from e

def play_tone(freq=2200, duration=0.15):
    """Generate audio frequency square wave for passive buzzer"""
    if not gpio_req:
        return
    half_period = 1.0 / freq / 2.0
    end_time = time.perf_counter() + duration
    while time.perf_counter() < end_time:
        gpio_req.set_value(24, gpiod.line.Value.ACTIVE)
        t = time.perf_counter()
        while time.perf_counter() - t < half_period: pass
        gpio_req.set_value(24, gpiod.line.Value.INACTIVE)
        t = time.perf_counter()
        while time.perf_counter() - t < half_period: pass

def play_buzzer_beep(times=1, freq=2200, duration=0.18, interval=0.08):
    if not gpio_req:
        return
    def _worker():
        with hw_lock:
            try:
                for _ in range(times):
                    play_tone(freq=freq, duration=duration)
                    time.sleep(interval)
            except Exception as e:
                print(f"[Buzzer] error: {e}")
    threading.Thread(target=_worker, daemon=True).start()

def play_buzzer_alarm():
    if not gpio_req:
        return
    def _worker():
        with hw_lock:
            try:
                for freq in [1600, 2200, 2600, 2200, 1600, 2400]:
                    play_tone(freq=freq, duration=0.12)
                    time.sleep(0.02)
            except Exception as e:
                print(f"[Buzzer] alarm error: {e}")
    threading.Thread(target=_worker, daemon=True).start()

def rainbow_pixels(step):
    def wheel(pos):
        pos = 255 - (pos & 255)
        if pos < 85:
            return (255 - pos * 3, 0, pos * 3)
        if pos < 170:
            pos -= 85
            return (0, pos * 3, 255 - pos * 3)
        pos -= 170
        return (pos * 3, 255 - pos * 3, 0)
    return [wheel(step), wheel(step + 128)]


def rainbow_loop(generation):
    step = 4
    while True:
        with led_lock:
            if generation != led_generation or led_current_mode != "rainbow":
                return
            try:
                send_ws2813_pixels(rainbow_pixels(step))
            except OSError:
                return
        step = (step + 4) % 256
        time.sleep(0.04)


def start_rainbow():
    global led_current_mode, led_generation
    with led_lock:
        send_ws2813_pixels(rainbow_pixels(0))
        led_current_mode = "rainbow"
        led_generation += 1
        threading.Thread(target=rainbow_loop, args=(led_generation,), daemon=True).start()


def set_led_solid_color(r, g, b):
    global led_current_mode, led_color, led_generation
    with led_lock:
        send_ws2813_pixels([(r, g, b), (r, g, b)])
        led_generation += 1
        led_current_mode = "color"
        led_color = [r, g, b]


def turn_leds_off():
    global led_current_mode, led_generation
    with led_lock:
        send_ws2813_pixels([(0, 0, 0), (0, 0, 0)])
        led_generation += 1
        led_current_mode = "off"


def set_led_brightness(value):
    global led_brightness, led_generation
    with led_lock:
        pixels = (rainbow_pixels(0) if led_current_mode == "rainbow" else
                  [tuple(led_color)] * 2 if led_current_mode == "color" else [(0, 0, 0)] * 2)
        send_ws2813_pixels(pixels, brightness=value)
        led_brightness = value
        led_generation += 1
        if led_current_mode == "rainbow":
            threading.Thread(target=rainbow_loop, args=(led_generation,), daemon=True).start()


def motion_alert():
    if not motion_alert_lock.acquire(blocking=False):
        return

    def flash():
        global led_generation
        try:
            with led_lock:
                led_generation += 1
                generation = led_generation
            try:
                for index in range(10):
                    with led_lock:
                        if generation != led_generation:
                            break
                        color = (255, 0, 0) if index % 2 == 0 else (0, 0, 0)
                        send_ws2813_pixels([color, color], brightness=100)
                    time.sleep(0.5)
            finally:
                with led_lock:
                    if generation == led_generation:
                        if led_current_mode == "rainbow":
                            start_rainbow()
                        elif led_current_mode == "color":
                            send_ws2813_pixels([tuple(led_color)] * 2)
                        else:
                            send_ws2813_pixels([(0, 0, 0)] * 2)
        except OSError as error:
            print(f"[Motion alert] {error}", flush=True)
        finally:
            motion_alert_lock.release()

    play_buzzer_beep(times=2, duration=0.1, interval=0.1)
    threading.Thread(target=flash, daemon=True).start()


# Background worker for HC-SR505 motion tracking
def pir_monitor_thread():
    global pir_count, pir_last_time, pir_current_state, gpio_error
    last_val = False
    while True:
        try:
            if gpio_req:
                try:
                    val = (gpio_req.get_value(25) == gpiod.line.Value.ACTIVE)
                except Exception:
                    gpio_error = "GPIO read failed"
                    time.sleep(0.1)
                    continue
                gpio_error = None
                pir_current_state = val
                if val and not last_val:
                    pir_count += 1
                    pir_last_time = time.strftime('%H:%M:%S')
                    try:
                        motion_history(time.time())
                    except (OSError, sqlite3.Error) as error:
                        print(f"[PIR history] {error}", flush=True)
                    if auto_alarm_enabled:
                        motion_alert()
                last_val = val
        except Exception as e:
            print(f"[PIR monitor] {e}", flush=True)
        time.sleep(0.1)

def get_system_status():
    host_error = None
    try:
        metrics = host_request("GET", "/status")
    except (OSError, ValueError, http.client.HTTPException):
        metrics = {"gpio": {}, "cpu_temp": None, "fan_state": None,
                   "fan_pwm": None, "fan_rpm": None, "uptime": "-", "throttled": None}
        host_error = "Host helper unavailable"
    fan_rpm = metrics["fan_rpm"]
    return {
        **metrics,
        "hardware": {
            "pir": "GPIO unavailable" if gpio_req is None else gpio_error,
            "buzzer": "GPIO unavailable" if gpio_req is None else None,
            "spi": "SPI unavailable" if spi is None else led_error,
            "tachometer": host_error or ("Tachometer unavailable" if fan_rpm is None else None),
        },
        "led_brightness": led_brightness,
        "led_error": led_error,
        "pir_state": pir_current_state,
        "pir_count": pir_count,
        "pir_history": motion_history(),
        "pir_last": pir_last_time,
        "auto_alarm": auto_alarm_enabled,
        "led_mode": led_current_mode,
        "led_color": led_color,

    }


STATIC_DIR = Path(__file__).with_name("static")
STATIC_TYPES = {
    "/static/app.js": "text/javascript",
    "/static/style.css": "text/css",
    "/static/pinout.js": "text/javascript",
    "/static/pinout.css": "text/css",
}
HTML_TEMPLATE = (STATIC_DIR / "index.html").read_text(encoding="utf-8")


class DashboardHandler(BaseHTTPRequestHandler):
    timeout = 5

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html", "/sensors", "/sensors/"):
            sensors = parsed.path.startswith("/sensors")
            current = 'aria-current="page"'
            page = (HTML_TEMPLATE
                    .replace("__SERVICES_HIDDEN__", "hidden" if sensors else "")
                    .replace("__HARDWARE_HIDDEN__", "" if sensors else "hidden")
                    .replace("__SERVICES_CURRENT__", "" if sensors else current)
                    .replace("__HARDWARE_CURRENT__", current if sensors else ""))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(page.encode("utf-8"))
        elif parsed.path in STATIC_TYPES:
            asset = parsed.path.rsplit("/", 1)[1]
            source = STATIC_DIR / asset
            if not source.is_file() and asset.startswith("pinout."):
                source = STATIC_DIR.parent / "../../../files/dashboard-pinout" / asset
            try:
                body = source.read_bytes()
            except FileNotFoundError:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", STATIC_TYPES[parsed.path] + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        elif parsed.path.startswith("/icons/") or parsed.path in ("/favicon-pi5-v2.png", "/favicon-pi5-v3.ico", "/favicon.ico"):
            if parsed.path.startswith("/icons/"):
                icon = SERVICE_ICONS.get(parsed.path.removeprefix("/icons/").removesuffix(".png"))
            else:
                icon = Path(__file__).with_name("favicon-pi5-v3.ico" if parsed.path.endswith(".ico") else "favicon-pi5-v2.png")
            if icon is None:
                self.send_error(404)
                return
            content = icon.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/x-icon" if icon.suffix == ".ico" else "image/png")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-cache" if parsed.path == "/favicon.ico" else "public, max-age=86400")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(content)
        elif parsed.path == "/api/services":
            groups = json.loads(Path(__file__).with_name("services.json").read_text())
            try:
                container_sample = host_request("GET", "/containers")
            except (OSError, ValueError, http.client.HTTPException):
                container_sample = {"containers": None}
            try:
                availability = host_request("GET", "/checks")
            except (OSError, ValueError, http.client.HTTPException):
                availability = {"checks": None, "incidents": None}
            bookmarks = json.loads(Path(__file__).with_name("bookmarks.json").read_text())
            self._json({"groups": groups, "containers": container_sample.pop("containers"),
                        "container_sample": container_sample, **availability,
                        "bookmarks": bookmarks, "icons": sorted(SERVICE_ICONS)})
        elif parsed.path == "/api/resources":
            try:
                self._json(host_request("GET", "/resources"))
            except (OSError, ValueError, http.client.HTTPException):
                self._json({"resources": None}, 503)
        elif parsed.path == "/api/motion":
            period = parse_qs(parsed.query).get("period", ["hour"])[0]
            try:
                self._json(motion_report(period))
            except ValueError:
                self._json({"error": "Invalid period"}, status=400)
        elif parsed.path == "/api/leds/state":
            with led_lock:
                self._json({
                    "led_mode": led_current_mode,
                    "led_color": led_color,
                    "led_brightness": led_brightness,
                    "led_error": led_error if spi else "SPI unavailable",
                    "buzzer_available": gpio_req is not None,
                    "pir_count": pir_count if gpio_req is not None and gpio_error is None else None,
                })
        elif parsed.path == "/api/status":
            status = get_system_status()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(json.dumps(status).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        global auto_alarm_enabled
        parsed = urlparse(self.path)
        if (parsed.path.startswith("/api/buzzer/") or parsed.path == "/api/alarm_mode") and gpio_req is None:
            self._json({"ok": False, "error": "GPIO unavailable"}, status=503)
            return
        if parsed.path.startswith("/api/leds/") and spi is None:
            self._json({"ok": False, "error": "SPI unavailable"}, status=503)
            return

        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 <= length <= 1024:
                raise ValueError("Invalid body length")
            payload = json.loads(self.rfile.read(length)) if length else {}
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object")
        except (ValueError, UnicodeError):
            self._json({"ok": False, "error": "Invalid request"}, status=400)
            return

        if parsed.path == "/api/fan":
            enabled = payload.get("enabled")
            automatic = payload == {"mode": "auto"}
            if self.headers.get_content_type() != "application/json" or not (automatic or isinstance(enabled, bool)):
                self._json({"ok": False, "error": "Invalid fan mode"}, status=400)
                return
            mode = "auto" if automatic else "on" if enabled else "off"
            try:
                host_request("POST", "/fan", {"mode": mode})
            except (OSError, ValueError, http.client.HTTPException):
                self._json({"ok": False, "error": "Fan control unavailable"}, status=503)
            else:
                self._json({"ok": True})
        elif parsed.path == "/api/motion-alert":
            if self.headers.get_content_type() != "application/json" or payload:
                self._json({"ok": False, "error": "Expected empty JSON object"}, status=400)
            elif not gpio_req or not spi:
                self._json({"ok": False, "error": "Motion alert hardware unavailable"}, status=503)
            else:
                if not auto_alarm_enabled:
                    motion_alert()
                self._json({"ok": True})
        elif parsed.path == "/api/buzzer/beep":
            play_buzzer_beep(times=1, duration=0.1)
            self._json({"ok": True})
        elif parsed.path == "/api/buzzer/alarm":
            play_buzzer_alarm()
            self._json({"ok": True})
        elif parsed.path.startswith("/api/leds/"):
            try:
                self._handle_led(parsed.path, payload)
            except OSError as error:
                self._json({"ok": False, "error": str(error)}, status=503)
        elif parsed.path == "/api/alarm_mode":
            enabled = payload.get("enabled")
            if not isinstance(enabled, bool):
                self._json({"ok": False, "error": "Invalid alarm state"}, status=400)
                return
            auto_alarm_enabled = enabled
            self._json({"ok": True, "auto_alarm": auto_alarm_enabled})
        else:
            self.send_response(404)
            self.end_headers()

    def _handle_led(self, path, payload):
        if path == "/api/leds/brightness":
            value = payload.get("value")
            if type(value) is not int or not 0 <= value <= 100:
                self._json({"ok": False, "error": "Brightness must be between 0 and 100"}, status=400)
                return
            set_led_brightness(value)
            self._json({"ok": True})
        elif path == "/api/leds/rainbow":
            start_rainbow()
            self._json({"ok": True})
        elif path == "/api/leds/off":
            turn_leds_off()
            self._json({"ok": True})
        elif path == "/api/leds/color":
            color = [payload.get(channel) for channel in ("r", "g", "b")]
            if any(type(value) is not int or not 0 <= value <= 255 for value in color):
                self._json({"ok": False, "error": "RGB values must be integers between 0 and 255"}, status=400)
                return
            set_led_solid_color(*color)
            self._json({"ok": True})
        else:
            self._json({"ok": False, "error": "Unknown LED command"}, status=404)

    def _json(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode("utf-8"))

    def log_message(self, format, *args):
        pass

def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    server = ThreadingHTTPServer(("0.0.0.0", PORT), DashboardHandler)
    print(f"[Dashboard] Starting Pi 5 Sensor & Pinout Dashboard on http://0.0.0.0:{PORT}")
    try:
        init_hardware()
        try:
            turn_leds_off()
        except OSError:
            pass
        threading.Thread(target=pir_monitor_thread, daemon=True).start()
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        try:
            turn_leds_off()
        except OSError:
            pass

if __name__ == "__main__":
    main()
