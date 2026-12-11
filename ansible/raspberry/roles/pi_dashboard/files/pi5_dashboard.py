#!/usr/bin/env python3
"""
Raspberry Pi service dashboard with optional Pi 5 hardware controls
Controls:
- 🌀 Active Cooler SC1148 (PWM GPIO 18, TACH GPIO 23)
- 🔔 MH-FMD Buzzer (GPIO 24)
- 💡 WS2813 RGB LEDs (SPI0 MOSI / GPIO 10)
- 👁️ HC-SR505 PIR Motion Sensor (GPIO 25)
- ⚡ YwRobot 545043 Breadboard Power Map
"""

import fcntl
import os
from math import ceil
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from html import escape
from pathlib import Path
import sys
import time
import json
import socket
import sqlite3
import signal
import http.client
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse
from dashboard_config import read_config
from docker_metrics import LIST, STATS, docker_request, usage_stats
from pi5_host_metrics import read_cpu_temp, read_cpu_times, read_host_usage
import pi5_dashboard_history as history
from service_checks import check_targets, configured_targets, stamp_checks

BIND = os.environ.get("DASHBOARD_BIND", "0.0.0.0")
PORT = int(os.environ.get("DASHBOARD_PORT", "8080"))

CONFIG_FILE = os.environ.get("DASHBOARD_CONFIG", Path(__file__).with_name("dashboard.example.json"))
CONFIG, SERVICES, BOOKMARKS = read_config(CONFIG_FILE)
TITLE = CONFIG.get("title", "Raspberry Pi")
PI5_HARDWARE = os.environ.get("DASHBOARD_PI5_HARDWARE", "0") == "1"
HOST_SOCKET = os.environ.get("DASHBOARD_HOST_SOCKET")
METRICS_DIR = os.environ.get("DASHBOARD_METRICS_DIR")
DOCKER_SOCKET = os.environ.get("DASHBOARD_DOCKER_METRICS_SOCKET")
HOST_MONITORING = bool(HOST_SOCKET or METRICS_DIR)
DOCKER_MONITORING = bool(HOST_SOCKET or DOCKER_SOCKET)
SENSORS = CONFIG.get("sensors", False) and PI5_HARDWARE
FAVICON = CONFIG.get("favicon", "raspberry-pi")
DOCKER = CONFIG.get("docker", {})
HISTORY_ENABLED = bool(os.environ.get("DASHBOARD_STATE_DIR"))

BUILTIN_ICONS = {path.stem: path for path in Path(__file__).with_name("service-icons").glob("*.png")}
CUSTOM_ICONS = Path(os.environ.get("DASHBOARD_ICONS_DIR", "/etc/dashboard/icons"))
USER_ICONS = {
    path.stem: path for path in CUSTOM_ICONS.glob("*.png")
    if not path.is_symlink() and path.is_file()
}
SERVICE_ICONS = {**BUILTIN_ICONS, **USER_ICONS}


service_checks = {}
host_resources = {"resources": None, "stale": True}
docker_sample = {"containers": None, "stale": True}


def record_service_sample(results, previous, checked_at):
    checks = stamp_checks(results, previous, int(checked_at))
    if HISTORY_ENABLED:
        try:
            history.record_checks(checks, int(checked_at))
        except sqlite3.Error as error:
            print(f"Service incident history unavailable: {error}", flush=True)
    return checks


def refresh_service_checks(previous):
    global service_checks
    with ThreadPoolExecutor(max_workers=4) as pool:
        while True:
            results = check_targets(SERVICES, pool)
            service_checks = previous = record_service_sample(results, previous, time.time())
            time.sleep(45)


def refresh_host_resources():
    global host_resources
    last_resource = previous_cpu = None
    while True:
        try:
            if METRICS_DIR:
                proc = Path(METRICS_DIR)
                counters = read_cpu_times(proc)
                usage = read_host_usage(previous_cpu or counters, counters, proc, proc / "disk")
                previous_cpu = counters
                host_resources = {"resources": {**usage, "updated_at": int(time.time()), "cpu_temp": read_cpu_temp()}, "stale": False}
            else:
                host_resources = host_request("GET", "/resources")
            sample = host_resources["resources"]
            if HISTORY_ENABLED and sample and not host_resources["stale"] and sample["updated_at"] != last_resource:
                ram = sample["ram"]
                temperature = {"cpu_temp": sample["cpu_temp"]} if "cpu_temp" in sample else {}
                history.record_resources(sample["updated_at"], sample["cpu_percent"],
                                         round(100 * ram["used"] / ram["total"], 1), **temperature)
                last_resource = sample["updated_at"]
        except sqlite3.Error as error:
            print(f"Host sample history unavailable: {error}", flush=True)
        except (OSError, ValueError, KeyError, IndexError, ZeroDivisionError, http.client.HTTPException):
            host_resources = {**host_resources, "stale": True}
        if PI5_HARDWARE:
            refresh_oled_status()
        time.sleep(15 if METRICS_DIR else 5)


def refresh_docker_metrics():
    global docker_sample
    previous_cpu = {}

    def get_usage(container_id):
        try:
            reply = docker_request(DOCKER_SOCKET, STATS.format(id=container_id))
            return container_id, usage_stats(reply, previous_cpu.get(container_id))
        except (OSError, ValueError, TypeError, http.client.HTTPException):
            return container_id, ({}, previous_cpu.get(container_id))

    with ThreadPoolExecutor(max_workers=4) as pool:
        while True:
            try:
                rows = docker_request(DOCKER_SOCKET, LIST)
                readings = dict(pool.map(get_usage, [row["Id"] for row in rows if row["State"] == "running"]))
                previous_cpu = {key: sample[1] for key, sample in readings.items()}
                containers = [
                    {"name": row["Names"][0].lstrip("/"), "state": row["State"], "status": row["Status"],
                     **readings.get(row["Id"], ({}, None))[0]}
                    for row in rows if row["Names"]
                ]
                docker_sample = {"containers": containers, "updated_at": int(time.time()), "stale": False}
            except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
                docker_sample = {**docker_sample, "stale": True}
            time.sleep(15)


def host_request(method, path, payload=None):
    if not HOST_SOCKET:
        raise OSError("Host helper is disabled")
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

spi = None
gpio_req = None
gpiod = None


oled_lock = threading.Lock()
oled_mode = "countdown"
oled_ready = False
oled_schedule = ("unavailable", None, 0)
oled_marquee_text = ""
oled_marquee_offset = 0


def oled_countdown_lines(schedule, now, elapsed):
    state, start, updated = schedule
    if state == "unavailable" or elapsed - updated > 150:
        return "Графік недоступний", None
    if state in ("none", "active"):
        return "Немає в графіку", None
    if start <= now:
        return "Чекаємо на графік", None
    hours, minutes = divmod(ceil((start - now) / 60), 60)
    start_at = time.localtime(start)  # Dashboard container uses Europe/Kyiv.
    label = "Початок" if start_at[:3] == time.localtime(now)[:3] else "Завтра"
    return f"{label} {time.strftime('%H:%M', start_at)}", f"{hours:02d}:{minutes:02d}"


@lru_cache(maxsize=3)
def oled_countdown_font(size):
    from PIL import ImageFont

    return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", size)


# Seven-segment display order: top, upper right, lower right, bottom,
# lower left, upper left, centre.
OLED_DIGIT_SEGMENTS = (
    "abcdef", "bc", "abdeg", "abcdg", "bcfg",
    "acdfg", "acdefg", "abc", "abcdefg", "abcdfg",
)


def draw_oled_timer_digits(draw, countdown):
    segments = (
        ("a", 3, 0, 11, 2), ("b", 12, 3, 14, 11),
        ("c", 12, 15, 14, 23), ("d", 3, 24, 11, 26),
        ("e", 0, 15, 2, 23), ("f", 0, 3, 2, 11),
        ("g", 3, 12, 11, 14),
    )
    for x, digit in zip((26, 45, 69, 88), countdown.replace(":", "")):
        for name, x0, y0, x1, y1 in segments:
            if name not in OLED_DIGIT_SEGMENTS[int(digit)]:
                continue
            # Trim the four corner pixels for the angular terminal look.
            draw.polygon([(x + u, 19 + v) for u, v in (
                (x0 + 1, y0), (x1 - 1, y0), (x1, y0 + 1), (x1, y1 - 1),
                (x1 - 1, y1), (x0 + 1, y1), (x0, y1 - 1), (x0, y0 + 1),
            )], fill=1)
    for y in (27, 35):
        draw.rectangle((63, y, 64, y + 2), fill=1)


def oled_countdown_frame():
    from PIL import Image, ImageDraw

    image = Image.new("1", (128, 64))
    draw = ImageDraw.Draw(image)
    caption, countdown = oled_countdown_lines(oled_schedule, time.time(), time.monotonic())
    # The yellow band of the two-tone panel is the top 16 rows.
    draw.line((8, 10, 11, 4), fill=1)
    draw.line((12, 10, 15, 4), fill=1)
    draw.text((70, 3), "ДО ВІДКЛЮЧЕННЯ", font=oled_countdown_font(9), fill=1, anchor="mt")
    for x, dx in ((7, 1), (120, -1)):
        for y, dy in ((18, 1), (47, -1)):
            draw.line(((x, y + 5 * dy), (x, y), (x + 7 * dx, y)), fill=1)
    if countdown:
        draw_oled_timer_digits(draw, countdown)
    draw.text((64, 52 if countdown else 34), caption,
              font=oled_countdown_font(10), fill=1, anchor="mt")
    return oled_framebuffer(image)


def oled_status_frame():
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("1", (128, 64))
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=13)
    draw.text((0, 0), "PI 5  SYSTEM", font=font, fill=1)
    draw.line((0, 16, 127, 16), fill=1)
    sample = host_resources
    resources = sample["resources"]
    if sample["stale"] or not resources:
        lines = ["Metrics unavailable"]
    else:
        temperature = resources.get("cpu_temp")
        temp = f"{temperature:.1f} C" if temperature is not None else "--"
        ram = resources["ram"]
        ram_pct = 100 * ram["used"] / ram["total"]
        lines = [f"CPU temp   {temp}", f"CPU load   {resources['cpu_percent']:.0f}%",
                 f"RAM used   {ram_pct:.0f}%"]
    for y, line in enumerate(lines, start=0):
        draw.text((0, 17 + y * 15), line, font=font, fill=1)
    return oled_framebuffer(image)


def oled_framebuffer(image):
    pixels = image.load()
    return bytes(
        sum(bool(pixels[x, page * 8 + bit]) << bit for bit in range(8))
        for page in range(8) for x in range(128)
    )


@lru_cache(maxsize=8)
def oled_dance_frame(phase):
    from PIL import Image, ImageDraw

    lean = (0, 2, 4, 2, 0, -2, -4, -2)[phase]
    lift = (0, 1, 2, 1, 0, 1, 2, 1)[phase]
    x, y = 64 + lean, 19 - lift
    image = Image.new("1", (128, 64))
    draw = ImageDraw.Draw(image)
    draw.ellipse((x - 13, y - 12, x + 13, y + 14), fill=1)
    for side in (-1, 1):
        hair = x + side * 15
        draw.ellipse((hair - 4, y - 9, hair + 4, y + 5 + side * lean), fill=1)
    draw.rounded_rectangle((x - 9, y - 4, x + 9, y + 12), radius=4, fill=0)
    draw.polygon([(x - 10, y - 5), (x + 9, y - 6), (x + 6, y + 1),
                  (x, y - 2), (x - 3, y + 2)], fill=1)
    for eye in (x - 5, x + 5):
        draw.rectangle((eye - 1, y + 3, eye + 1, y + 6), fill=1)
    draw.arc((x - 3, y + 5, x + 3, y + 10), 0, 180, fill=1)
    draw.rectangle((x - 4, y + 13, x + 4, y + 21), fill=1)
    draw.polygon([(x - 4, y + 20), (x + 4, y + 20),
                  (x + 11, y + 29), (x - 11, y + 29)], fill=1)
    for side in (-1, 1):
        bend = 12 if side * lean >= 0 else -4
        draw.line([(x + side * 4, y + 15), (x + side * 11, y + 14 - bend // 2),
                   (x + side * 16, y + 14 - bend)], fill=1, width=3)
        foot = x + side * 7 + lean
        draw.line([(x + side * 4, y + 29), (foot, y + 36),
                   (foot + side * 3, y + 38)], fill=1, width=3)
        star_x, star_y = x + side * (24 + phase % 3 * 3), y + 5 + side * lean
        draw.line((star_x - 3, star_y, star_x + 3, star_y), fill=1)
        draw.line((star_x, star_y - 3, star_x, star_y + 3), fill=1)
    return oled_framebuffer(image)


@lru_cache(maxsize=4)
def oled_marquee_strip(text):
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", size=24)
    probe = ImageDraw.Draw(Image.new("1", (1, 1)))
    left, top, right, bottom = probe.textbbox((0, 0), text, font=font)
    text_w = max(1, right - left)
    text_h = max(1, bottom - top)
    strip_w = text_w + 40
    strip = Image.new("1", (strip_w, 64))
    draw = ImageDraw.Draw(strip)
    y = (64 - text_h) // 2 - top
    draw.text((-left, y), text, font=font, fill=1)
    return strip


def oled_marquee_frame(text, offset):
    from PIL import Image

    strip = oled_marquee_strip(text)
    strip_w = strip.width
    frame = Image.new("1", (128, 64))
    pos = offset % strip_w
    x = 0
    while x < 128:
        chunk = min(strip_w - pos, 128 - x)
        frame.paste(strip.crop((pos, 0, pos + chunk, 64)), (x, 0))
        x += chunk
        pos = 0
    return oled_framebuffer(frame)


def animate_oled():
    global oled_marquee_offset
    phase = 0
    while True:
        with oled_lock:
            if oled_mode == "dance":
                try:
                    write_oled("dance", initialize=False, phase=phase)
                except OSError:
                    pass  # Retry the next frame if the display is disconnected.
                phase = (phase + 1) % 8
                oled_marquee_offset = 0
            elif oled_mode == "marquee" and oled_marquee_text:
                try:
                    write_oled("marquee", initialize=False, phase=oled_marquee_offset, text=oled_marquee_text)
                except OSError:
                    pass  # Retry the next frame if the display is disconnected.
                oled_marquee_offset += 4
                phase = 0
            else:
                phase = 0
                oled_marquee_offset = 0
        time.sleep(0.12)


def refresh_oled_status():
    global oled_ready
    with oled_lock:
        if oled_mode in ("status", "countdown"):
            try:
                write_oled(oled_mode, initialize=not oled_ready)
            except OSError:
                oled_ready = False  # Reinitialize on the next metrics refresh.


def write_oled(mode, initialize=True, phase=0, text=""):
    global oled_ready
    frame = bytearray(128 * 8)
    if mode == "countdown":
        frame = oled_countdown_frame()
    elif mode == "status":
        frame = oled_status_frame()
    elif mode == "dance":
        frame = oled_dance_frame(phase)
    elif mode == "marquee":
        frame = oled_marquee_frame(text, phase)
    elif mode == "test":
        # Draw outlined raspberry berries and two leaves.
        berries = [(53, 27), (64, 24), (75, 27), (49, 38), (59, 36),
                   (69, 36), (79, 38), (54, 48), (64, 46), (74, 48), (64, 56)]
        for y in range(64):
            for x in range(128):
                berry = any(15 <= (x - cx)**2 + (y - cy)**2 <= 32 for cx, cy in berries)
                leaf_x = abs(x - 64) - 8
                leaf = 0.5 <= ((leaf_x + 12 - y) / 12)**2 + ((leaf_x - 12 + y) / 5)**2 <= 1
                if berry or leaf:
                    frame[128 * (y // 8) + x] |= 1 << (y % 8)

    with open("/dev/i2c-1", "wb", buffering=0) as bus:
        fcntl.ioctl(bus.fileno(), 0x0703, 0x3C)  # I2C_SLAVE
        # Initialize SSD1306 with horizontal addressing and the full frame bounds.
        if initialize:
            bus.write(bytes.fromhex(
                "00 AE D5 80 A8 3F D3 00 40 8D 14 20 00 A1 C8 DA 12 81 60 "
                "D9 F1 DB 40 A4 A6 2E"
            ))
        bus.write(bytes.fromhex("00 21 00 7F 22 00 07"))
        for start in range(0, len(frame), 16):
            bus.write(b"\x40" + frame[start:start + 16])
        bus.write(b"\x00\xaf")
    oled_ready = True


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
        if not SENSORS and parsed.path in ("/sensors", "/sensors/"):
            self.send_error(404)
            return
        if parsed.path == "/diagnostics":
            self.send_response(302)
            self.send_header("Location", "/")
            self.end_headers()
            return
        if parsed.path in ("/", "/index.html", "/sensors", "/sensors/"):
            sensors = parsed.path.startswith("/sensors")
            current = 'aria-current="page"'
            page = (HTML_TEMPLATE
                    .replace("__DASHBOARD_TITLE__", escape(TITLE))
                    .replace("__PINOUT_CSS__", '<link rel="stylesheet" href="/static/pinout.css">' if SENSORS else "")
                    .replace("__PINOUT_JS__", '<script src="/static/pinout.js"></script>' if SENSORS else "")
                    .replace("__HOST_WIDGETS_HIDDEN__", "" if HOST_MONITORING else "hidden")
                    .replace("__INCIDENTS_HIDDEN__", "" if HISTORY_ENABLED else "hidden")
                    .replace("__HOST_MONITORING__", "1" if HOST_MONITORING else "0")
                    .replace("__SENSORS_NAV__", '<a href="/sensors" __HARDWARE_CURRENT__>Sensors & Pins</a>' if SENSORS else "")
                    .replace("__SERVICES_HIDDEN__", "hidden" if sensors else "")
                    .replace("__HARDWARE_HIDDEN__", "" if sensors else "hidden")
                    .replace("__SERVICES_CURRENT__", "" if sensors else current)
                    .replace("__HARDWARE_CURRENT__", current if sensors else ""))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if self.command != "HEAD":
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
        elif parsed.path.startswith("/icons/") or parsed.path in ("/favicon-pi5-v2.png", "/favicon-pi5-v3.ico", "/favicon.ico", "/favicon.png"):
            if parsed.path.startswith("/icons/"):
                icon = SERVICE_ICONS.get(unquote(parsed.path.removeprefix("/icons/")).removesuffix(".png"))
            elif parsed.path.startswith("/favicon-pi5-"):
                icon = Path(__file__).with_name(parsed.path[1:])
            else:
                name = "favicon-pi5-v2" if FAVICON == "favicon-pi5-v3" and parsed.path.endswith(".png") else FAVICON
                icon = Path(__file__).with_name(Path(name).name + Path(parsed.path).suffix)
                if not icon.is_file():
                    icon = SERVICE_ICONS.get(FAVICON) or SERVICE_ICONS["raspberry-pi"]
            if icon is None:
                self.send_error(404)
                return
            try:
                content = icon.read_bytes()
            except OSError:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/x-icon" if icon.suffix == ".ico" else "image/png")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-cache" if parsed.path.startswith("/favicon.") else "public, max-age=86400")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(content)
        elif parsed.path == "/api/health":
            try:
                if HOST_SOCKET:
                    host_request("GET", "/status")
            except (OSError, ValueError, http.client.HTTPException):
                self._json({"ok": False}, 503)
            else:
                self._json({"ok": True})
        elif parsed.path in ("/api/history/7", "/api/history/30"):
            if not HISTORY_ENABLED:
                self._json({"enabled": False})
                return
            try:
                data = history.service_history(int(time.time()), int(parsed.path.rsplit("/", 1)[1]))
            except sqlite3.Error:
                self._json({"error": "History unavailable"}, 503)
            else:
                self._json({"enabled": True, **data})
        elif parsed.path == "/api/diagnostics":
            storage = "Disabled"
            if HISTORY_ENABLED:
                try:
                    history.writable()
                    storage = "Writable"
                except sqlite3.Error:
                    storage = "Write check failed"
            docker = "Disabled"
            if DOCKER_MONITORING:
                try:
                    if DOCKER_SOCKET:
                        docker_request(DOCKER_SOCKET, LIST)
                    elif host_request("GET", "/containers").get("containers") is None:
                        raise ValueError("Container data unavailable")
                    docker = "Connected"
                except (OSError, ValueError, http.client.HTTPException):
                    docker = "Unavailable"
            now = int(time.time())
            checks = service_checks
            self._json({
                "configuration": "Loaded",
                "storage": storage,
                "docker": docker,
                "probes": {href: {
                    "status": checks.get(href, {}).get("status"),
                    "failure": checks.get(href, {}).get("failure"),
                    "stale": href in checks and now - checks[href]["updated_at"] > 120,
                } for href in configured_targets(SERVICES)},
                "custom_icons": len(USER_ICONS),
            })
        elif parsed.path == "/api/services":
            if DOCKER_SOCKET:
                container_sample = dict(docker_sample)
            else:
                try:
                    container_sample = host_request("GET", "/containers")
                except (OSError, ValueError, http.client.HTTPException):
                    container_sample = {"containers": None}
            try:
                incidents = history.recent_incidents(int(time.time())) if HISTORY_ENABLED else None
            except sqlite3.Error:
                incidents = None
            availability = {"checks": service_checks, "incidents": incidents}
            self._json({"groups": SERVICES, "containers": container_sample.pop("containers"),
                        "container_sample": container_sample, **availability,
                        "bookmarks": BOOKMARKS, "icons": sorted(SERVICE_ICONS),
                        "discover_containers": DOCKER_MONITORING and DOCKER.get("discover", True),
                        "hidden_containers": DOCKER.get("hiddenContainers", []),
                        "host_monitoring": HOST_MONITORING, "docker_monitoring": DOCKER_MONITORING})
        elif parsed.path == "/api/resources":
            if HOST_MONITORING:
                try:
                    samples = history.recent_resources(int(time.time()), include_temperature=True) if HISTORY_ENABLED else None
                except sqlite3.Error:
                    samples = None
                self._json({**host_resources, "history": samples})
            else:
                self._json({"resources": None}, 503)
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
        global auto_alarm_enabled, oled_mode, oled_marquee_text, oled_marquee_offset, oled_schedule
        parsed = urlparse(self.path)
        if not PI5_HARDWARE:
            self._json({"ok": False, "error": "Hardware controls disabled"}, status=404)
            return
        if (parsed.path.startswith("/api/buzzer/") or parsed.path == "/api/alarm_mode") and gpio_req is None:
            self._json({"ok": False, "error": "GPIO unavailable"}, status=503)
            return
        if parsed.path.startswith("/api/leds/") and spi is None:
            self._json({"ok": False, "error": "SPI unavailable"}, status=503)
            return

        try:
            length = int(self.headers.get("Content-Length", 0))
            # Unicode may occupy up to 12 bytes per character in escaped JSON.
            max_length = 4096 if parsed.path == "/api/oled" else 1024
            if not 0 <= length <= max_length:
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
        elif parsed.path == "/api/oled/schedule":
            if self.client_address[0] != "127.0.0.1":
                self._json({"ok": False, "error": "Local schedule source required"}, status=403)
                return
            state, start = payload.get("state"), payload.get("start")
            now = time.time()
            if (self.headers.get_content_type() != "application/json"
                    or state not in ("unavailable", "active", "none", "upcoming")
                    or (state == "upcoming" and (type(start) is not int or not now - 120 <= start <= now + 172800))
                    or (state != "upcoming" and start is not None)):
                self._json({"ok": False, "error": "Invalid outage schedule"}, status=400)
                return
            with oled_lock:
                oled_schedule = (state, start, time.monotonic())
            self._json({"ok": True})
        elif parsed.path == "/api/oled":
            mode = payload.get("mode")
            if self.headers.get_content_type() != "application/json" or mode not in ("test", "clear", "status", "dance", "marquee", "countdown"):
                self._json({"ok": False, "error": "Invalid OLED mode"}, status=400)
                return
            text = ""
            if mode == "marquee":
                raw_text = payload.get("text")
                text = " ".join(raw_text.split()) if isinstance(raw_text, str) else ""
                if not text or len(text) > 200:
                    self._json({"ok": False, "error": "Enter text to scroll (1-200 chars)"}, status=400)
                    return
            try:
                with oled_lock:
                    write_oled(mode, text=text)
                    oled_mode = mode
                    oled_marquee_text = text if mode == "marquee" else ""
                    oled_marquee_offset = 4 if mode == "marquee" else 0
            except OSError:
                self._json({"ok": False, "error": "OLED unavailable on I²C-1"}, status=503)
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
    previous = {}
    if HISTORY_ENABLED:
        try:
            history.initialize()
            previous = history.open_checks()
        except sqlite3.Error as error:
            raise SystemExit(f"Cannot open dashboard history at {history.DB_PATH}: {error}") from error
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    server = ThreadingHTTPServer((BIND, PORT), DashboardHandler)
    print(f"[Dashboard] Starting {TITLE} Dashboard on http://{BIND}:{PORT}")
    try:
        threading.Thread(target=refresh_service_checks, args=(previous,), daemon=True, name="service-checks").start()
        if HOST_MONITORING:
            threading.Thread(target=refresh_host_resources, daemon=True, name="host-resources").start()
        if DOCKER_SOCKET:
            threading.Thread(target=refresh_docker_metrics, daemon=True, name="docker-metrics").start()
        if PI5_HARDWARE:
            init_hardware()
            refresh_oled_status()
            try:
                turn_leds_off()
            except OSError:
                pass
            threading.Thread(target=pir_monitor_thread, daemon=True).start()
            threading.Thread(target=animate_oled, daemon=True, name="oled-animation").start()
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
