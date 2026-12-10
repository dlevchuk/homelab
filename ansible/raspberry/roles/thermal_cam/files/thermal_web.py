#!/usr/bin/env python3
import csv
import os
import zipfile
import re

import time
import json
import math
import shutil
import sqlite3
import threading
import subprocess
from datetime import date, datetime, timedelta
from calendar import monthrange
from pathlib import Path
from string import Template
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from thermal_bme import BME280SpiReader
from thermal_db import ThermalDB
from thermal_media import MEDIA_EXPORTS, MEDIA_MAX_BYTES, summarize_media_export
from thermal_outage import fetch_outage_data, get_kyiv_now

PORT = int(os.environ.get("THERMAL_PORT", "8080"))
BME_ENABLED = os.environ.get("BME_ENABLED", "1") == "1"
BME_ONLY = os.environ.get("THERMAL_BME_ONLY") == "1"
# Pi Zero uses SPI0; Pi 5 uses SPI1 to keep WS2813 traffic on SPI0.
# Read it directly through python3-spidev to avoid a Blinka/CE0 ownership conflict.
BME_SPI_BUS = int(os.environ.get("BME_SPI_BUS", "0"))
BME_SPI_DEVICE = int(os.environ.get("BME_SPI_DEVICE", "0"))
BME_SPI_SPEED_HZ = int(os.environ.get("BME_SPI_SPEED_HZ", "500000"))
BME_READ_INTERVAL = float(os.environ.get("BME_READ_INTERVAL", "2"))

REC_DIR = os.environ.get("THERMAL_REC_DIR", os.path.expanduser("~/thermal_recordings"))
DB_PATH = os.environ.get("THERMAL_DB_PATH", os.path.join(REC_DIR, "thermal.db"))
BME_DB_INTERVAL = max(60, int(os.environ.get("BME_DB_INTERVAL", "300")))
CONFIG_PATH = os.path.join(REC_DIR, "thermal_config.json")

# UN M49 regions, with the Americas split and the existing TW code in Asia.
COUNTRY_REGIONS = {
    "Europe": (
        "AD AL AT AX BA BE BG BY CH CZ DE DK EE ES FI FO FR GB GG GI GR HR HU IE IM IS IT "
        "JE LI LT LU LV MC MD ME MK MT NL NO PL PT RO RS RU SE SI SJ SK SM UA VA"
    ).split(),
    "Asia": (
        "AE AF AM AZ BD BH BN BT CN CY GE HK ID IL IN IQ IR JO JP KG KH KP KR KW KZ LA LB "
        "LK MM MN MO MV MY NP OM PH PK PS QA SA SG SY TH TJ TL TM TR TW UZ VN YE"
    ).split(),
    "Africa": (
        "AO BF BI BJ BW CD CF CG CI CM CV DJ DZ EG EH ER ET GA GH GM GN GQ GW IO KE KM LR "
        "LS LY MA MG ML MR MU MW MZ NA NE NG RE RW SC SD SH SL SN SO SS ST SZ TD TF TG TN "
        "TZ UG YT ZA ZM ZW"
    ).split(),
    "North America": (
        "AG AI AW BB BL BM BQ BS BZ CA CR CU CW DM DO GD GL GP GT HN HT JM KN KY LC MF MQ "
        "MS MX NI PA PM PR SV SX TC TT US VC VG VI"
    ).split(),
    "South America": (
        "AR BO BR BV CL CO EC FK GF GS GY PE PY SR UY VE"
    ).split(),
    "Oceania": (
        "AS AU CC CK CX FJ FM GU HM KI MH MP NC NF NR NU NZ PF PG PN PW SB TK TO TV UM VU "
        "WF WS"
    ).split(),
    "Antarctica": (
        "AQ"
    ).split(),
}
COUNTRY_CODES = {code for codes in COUNTRY_REGIONS.values() for code in codes}

DEFAULT_CONFIG = {
    "weather_lat": float(os.environ.get("THERMAL_WEATHER_LAT", "51.520")),
    "weather_lon": float(os.environ.get("THERMAL_WEATHER_LON", "30.744")),
    "outage_target": os.environ.get("LOCATION_URL", os.environ.get("LOCATION_NAME", "")),
    "service_start": "",   # YYYY-MM-DD
    "birthday": "",
    "visited_countries": [],
}

config_lock = threading.Lock()
# Serializes disk writes only.  Do not use this lock to protect `config`.
config_file_lock = threading.Lock()
config = DEFAULT_CONFIG.copy()

def load_config():
    if not os.path.exists(CONFIG_PATH):
        return
    try:
        with open(CONFIG_PATH, "r") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("configuration is not an object")
        with config_lock:
            for k, v in data.items():
                if k in config:
                    config[k] = v
    except Exception as e:
        print(f"[Config] Failed to load config: {e}")


def save_config():
    """Save a consistent snapshot without holding config_lock during I/O."""
    try:
        os.makedirs(REC_DIR, exist_ok=True)
        # Serialize saves first, then copy: a slower earlier request cannot overwrite a
        # newer configuration snapshot.  config_lock is released before all disk I/O.
        with config_file_lock:
            with config_lock:
                data = config.copy()
            tmp_path = f"{CONFIG_PATH}.tmp.{os.getpid()}.{threading.get_ident()}"
            try:
                with open(tmp_path, "w") as f:
                    json.dump(data, f, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp_path, CONFIG_PATH)
            finally:
                try:
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)
                except OSError:
                    pass
        print(f"[Config] Saved config to {CONFIG_PATH}")
        return True
    except Exception as e:
        print(f"[Config] Failed to save config: {e}")
        return False


load_config()

START_TIME = time.time()
def format_uptime(seconds):
    sec = int(seconds)
    days, sec = divmod(sec, 86400)
    hours, sec = divmod(sec, 3600)
    minutes, sec = divmod(sec, 60)
    parts = []
    if days > 0:
        parts.append(f"{days}d")
    if hours > 0 or days > 0:
        parts.append(f"{hours}h")
    if minutes > 0 or hours > 0 or days > 0:
        parts.append(f"{minutes}m")
    parts.append(f"{sec}s")
    return " ".join(parts)


def get_system_uptime():
    try:
        if os.path.exists("/proc/uptime"):
            with open("/proc/uptime", "r") as f:
                uptime_sec = float(f.readline().split()[0])
                return format_uptime(uptime_sec)
    except Exception:
        pass
    try:
        out = subprocess.check_output(["uptime", "-p"], text=True, timeout=1).strip()
        if out.startswith("up "):
            return out[3:]
        return out
    except Exception:
        return format_uptime(time.time() - START_TIME)


MEDIA_FRESHNESS_PATH = Path("/var/lib/thermal-media-sync/freshness.json")


def media_freshness():
    try:
        data = json.loads(MEDIA_FRESHNESS_PATH.read_text())
        if isinstance(data, dict) and type(data.get("checked")) is int and isinstance(data.get("sources"), dict):
            return {
                "checked": data["checked"],
                "sources": {k: v for k, v in data["sources"].items()
                            if k in {"imdb", "goodreads", "feedly"} and type(v) is int and v > 0},
            }
    except (OSError, ValueError):
        pass
    return {"checked": None, "sources": {}}


def next_media_import():
    try:
        raw = subprocess.check_output(
            ["busctl", "get-property", "org.freedesktop.systemd1",
             "/org/freedesktop/systemd1/unit/thermal_2dmedia_2dsync_2etimer",
             "org.freedesktop.systemd1.Timer", "NextElapseUSecRealtime"],
            text=True, timeout=1, stderr=subprocess.DEVNULL,
        )
        microseconds = int(raw.split()[1])
        if 0 < microseconds < 2**64 - 1:
            return microseconds // 1_000_000
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        pass
    return None


def get_boot_history():
    with open("/proc/uptime", encoding="ascii") as uptime_file:
        uptime = float(uptime_file.read().split()[0])
    current = {"started": int(time.time() - uptime), "duration": format_uptime(uptime), "current": True}
    try:
        raw = subprocess.check_output(
            ["journalctl", "--list-boots", "--output=json", "--no-pager", "--quiet"],
            text=True, timeout=5, stderr=subprocess.DEVNULL,
        )
        boots = json.loads(raw)
        previous = [
            {"started": boot["first_entry"] // 1_000_000,
             "duration": format_uptime(max(0, (boot["last_entry"] - boot["first_entry"]) / 1_000_000)),
             "current": False}
            for boot in reversed(boots) if boot["index"] < 0
        ][:9]
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
        return {"rows": [current], "journal_available": False}
    return {"rows": [current, *previous], "journal_available": True}


def get_cpu_times():
    try:
        fields = Path("/proc/stat").read_text().splitlines()[0].split()
        times = [int(value) for value in fields[1:9]]
        return sum(times), times[3] + times[4]
    except (OSError, ValueError, IndexError):
        return None


def get_cpu_temp():
    try:
        if os.path.exists("/sys/class/thermal/thermal_zone0/temp"):
            with open("/sys/class/thermal/thermal_zone0/temp", "r") as f:
                return round(float(f.read().strip()) / 1000.0, 1)
    except Exception:
        pass
    try:
        out = subprocess.check_output(["vcgencmd", "measure_temp"], text=True, timeout=1)
        m = re.search(r"temp=([\d.]+)", out)
        if m:
            return float(m.group(1))
    except Exception:
        pass
    return None


def get_mem_usage():
    try:
        mem = {}
        with open("/proc/meminfo", "r") as f:
            for line in f:
                parts = line.split(":")
                if len(parts) == 2:
                    key = parts[0].strip()
                    val = parts[1].strip().split()[0]
                    mem[key] = int(val)
        total = mem.get("MemTotal", 0)
        free = mem.get("MemAvailable", mem.get("MemFree", 0))
        used = total - free
        if total > 0:
            pct = round((used / total) * 100, 1)
            return {
                "used_mb": round(used / 1024, 1),
                "total_mb": round(total / 1024, 1),
                "percent": pct
            }
    except Exception:
        pass
    return None


def get_disk_usage(path="/"):
    try:
        target = path if os.path.exists(path) else "/"
        usage = shutil.disk_usage(target)
        total_gb = round(usage.total / (1024**3), 1)
        used_gb = round(usage.used / (1024**3), 1)
        pct = round((usage.used / usage.total) * 100, 1)
        return {
            "used_gb": used_gb,
            "total_gb": total_gb,
            "percent": pct
        }
    except Exception:
        pass
    return None


def get_load_avg():
    try:
        load = os.getloadavg()
        return [round(l, 2) for l in load]
    except Exception:
        return None


THROTTLE_FLAGS = {
    0: "undervoltage_now",
    1: "freq_capped_now",
    2: "throttled_now",
    3: "soft_temp_limit_now",
    16: "undervoltage_occurred",
    17: "freq_capped_occurred",
    18: "throttled_occurred",
    19: "soft_temp_limit_occurred",
}


def get_throttled_status():
    """Returns vcgencmd get_throttled result: raw hex value and decoded flags."""
    try:
        out = subprocess.check_output(
            ["vcgencmd", "get_throttled"], text=True, timeout=1, stderr=subprocess.DEVNULL
        ).strip()
        m = re.search(r"throttled=(0x[0-9a-fA-F]+)", out)
        if not m:
            return {"available": False, "error": f"unexpected output: {out!r}"}
        raw = int(m.group(1), 16)
        flags = {name: bool(raw & (1 << bit)) for bit, name in THROTTLE_FLAGS.items()}
        return {
            "available": True,
            "raw": hex(raw),
            "flags": flags,
            "ok": raw == 0,
        }
    except FileNotFoundError:
        return {"available": False, "error": "vcgencmd not found"}
    except Exception as e:
        return {"available": False, "error": str(e)}


def time_synced():
    """Require a successful NTP check before recording timestamps."""
    try:
        r = subprocess.run(
            ["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
            capture_output=True, text=True, timeout=5,
        )
        return r.returncode == 0 and r.stdout.strip() == "yes"
    except (OSError, subprocess.SubprocessError):
        return False


def get_gpio_status():
    """Reads hardware GPIO states using pinctrl or raspi-gpio."""
    pins = {}
    raw_lines = []
    try:
        out = subprocess.check_output(["pinctrl", "get"], text=True, timeout=1, stderr=subprocess.DEVNULL)
        raw_lines = out.strip().splitlines()
    except Exception:
        try:
            out = subprocess.check_output(["raspi-gpio", "get"], text=True, timeout=1, stderr=subprocess.DEVNULL)
            raw_lines = out.strip().splitlines()
        except Exception:
            pass

    for line in raw_lines:
        line = line.strip()
        m = re.match(r"^(\d+):\s*([a-zA-Z0-9_-]+)\s+.*\|\s*([a-zA-Z0-9]+)", line)
        if m:
            gpio_num = int(m.group(1))
            mode_code = m.group(2).lower()
            lvl_code = m.group(3).lower()
            pins[gpio_num] = {
                "mode": mode_code,
                "level": 1 if "hi" in lvl_code or "1" in lvl_code else 0,
                "raw": line
            }
    return pins


bme_lock = threading.Lock()
bme_reader = None
bme_last_read = 0.0
bme_last_result = {"available": False, "temperature": None, "humidity": None, "pressure": None,
                   "error": "BME280 has not been read yet"}


def get_bme280_reading():
    """Return a cached BME280 reading, retrying sensor setup after an error."""
    global bme_reader, bme_last_read, bme_last_result
    if not BME_ENABLED:
        return dict(bme_last_result, error="BME280 is disabled")
    with bme_lock:
        now = time.monotonic()
        if now - bme_last_read < BME_READ_INTERVAL:
            return dict(bme_last_result)
        try:
            if bme_reader is None:
                bme_reader = BME280SpiReader(BME_SPI_BUS, BME_SPI_DEVICE, BME_SPI_SPEED_HZ)
            bme_last_result = bme_reader.read()
        except Exception as e:
            if bme_reader is not None:
                try:
                    bme_reader.close()
                except Exception:
                    pass
            bme_reader = None
            bme_last_result = {
                "available": False,
                "temperature": None,
                "humidity": None,
                "pressure": None,
                "error": str(e),
            }
            print(f"[BME280] Read failed: {e}")
        bme_last_read = now
        return dict(bme_last_result)


thermal_db = ThermalDB(DB_PATH)


_bme_db_last_write = 0.0


def bme_history(hours):
    since_ts = int(time.time()) - hours * 3600
    # Aggregate longer ranges so the row limit cannot cut off recent readings.
    if hours <= 48:
        bucket_sec = 0
        rows = thermal_db.query_bme280(since_ts=since_ts, limit=2000)
    else:
        bucket_sec = 3600 if hours <= 720 else 86400
        rows = thermal_db.query_bme280_agg(since_ts=since_ts, bucket_sec=bucket_sec, limit=2000)
    return {"ok": True, "hours": hours, "bucket_sec": bucket_sec, "step_sec": bucket_sec or BME_DB_INTERVAL,
            "count": len(rows), "rows": rows}


def host_history_loop():
    previous = None
    while True:
        minute = int(time.time()) // 60
        counters = get_cpu_times()
        cpu = None
        if counters is not None and previous is not None:
            total = counters[0] - previous[0]
            idle = counters[1] - previous[1]
            if total > 0 and 0 <= idle <= total:
                cpu = round(100 * (total - idle) / total, 1)
        previous = counters
        memory = get_mem_usage()
        try:
            thermal_db.record_host_sample(minute, cpu, memory["percent"] if memory else None, get_cpu_temp())
        except (OSError, sqlite3.Error) as error:
            print(f"Host history sample unavailable: {error}", flush=True)
        time.sleep(60 - time.time() % 60)


def bme_db_loop():
    global _bme_db_last_write
    skip_logged = False
    while True:
        try:
            now = time.time()
            if now - _bme_db_last_write >= BME_DB_INTERVAL:
                # No RTC: until NTP syncs, time.time() is fake (fake-hwclock) and a row with a
                # wrong ts would land inside the outage gap and break the Supabase sync cursor.
                if not time_synced():
                    if not skip_logged:
                        print("[BME DB] Time is not NTP-synced yet, skipping DB writes")
                        skip_logged = True
                else:
                    skip_logged = False
                    r = get_bme280_reading()
                    if r.get("available"):
                        thermal_db.insert_bme280(r["temperature"], r["humidity"], r["pressure"])
                        _bme_db_last_write = now
                        print(f"[BME DB] Saved: T={r['temperature']} H={r['humidity']} P={r['pressure']}")
        except Exception as e:
            print(f"[BME DB] Error: {e}")
        time.sleep(30)


FAVICON_FILES = {
    "/favicon-pi0-v3.ico": "favicon-pi0-v3.ico",
    "/favicon.ico": "favicon-pi0-v3.ico",
    "/favicon-pi0-v2.png": "favicon-pi0-v2.png",
    "/favicon.png": "favicon-pi0-v2.png",
}


STATIC_DIR = Path(__file__).with_name("thermal-static")
STATIC_TYPES = {
    "app.js": "text/javascript",
    "style.css": "text/css",
    "pinout.js": "text/javascript",
    "pinout.css": "text/css",
}
DASHBOARD_PAGE = Template((STATIC_DIR / "index.html").read_text(encoding="utf-8"))
DASHBOARD_ICONS = (
    '<link rel="icon" type="image/x-icon" sizes="16x16 32x32 48x48" href="/favicon-pi0-v3.ico">'
    '<link rel="apple-touch-icon" href="/favicon-pi0-v2.png">'
)

MEDIA_REFRESH_PATH = "/api/media/refresh"
MEDIA_REFRESH_LOCK = threading.Lock()
JSON_WRITE_PATHS = {"/settings/update", "/sys/reboot", "/sys/shutdown", MEDIA_REFRESH_PATH}


class Handler(BaseHTTPRequestHandler):
    def do_HEAD(self):
        if urlparse(self.path).path in FAVICON_FILES and not BME_ONLY:
            self.do_GET()
        else:
            self.send_error(501)

    def log_message(self, *a):
        pass

    def _asset(self, body, content_type):
        self.send_response(200)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        path = urlparse(self.path).path
        if path == MEDIA_REFRESH_PATH and not BME_ONLY:
            self._refresh_media()
            return
        if path in JSON_WRITE_PATHS and not BME_ONLY:
            self._handle_json_write(path)
            return
        kind = path.removeprefix("/api/media/")
        if BME_ONLY or path != f"/api/media/{kind}" or kind not in MEDIA_EXPORTS:
            self._json({"error": "Endpoint not found."}, 404)
            return
        if self.headers.get_content_type() != "application/octet-stream":
            self._json({"error": "A CSV or ZIP file is required."}, 415)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = 0
        if not 0 < size <= MEDIA_MAX_BYTES:
            self._json({"error": "Choose a non-empty file up to 8 MB."}, 413)
            return
        try:
            self.connection.settimeout(15)
            payload = self.rfile.read(size)
            if len(payload) != size:
                raise ValueError("The file upload was incomplete.")
            summary = summarize_media_export(kind, payload)
        except (ValueError, csv.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError) as error:
            message = str(error) if isinstance(error, ValueError) and not isinstance(error, UnicodeError) else "Could not read the export."
            self._json({"error": message}, 400)
            return
        thermal_db.save_media_summary(kind, summary)
        self._json({**thermal_db.media_summaries()[kind], "next_import": next_media_import()})

    def _refresh_media(self):
        # Require a same-origin browser request; no CORS support is provided.
        origin = self.headers.get("Origin")
        if self.headers.get("Sec-Fetch-Site") not in (None, "same-origin") or (
            origin and urlparse(origin).netloc != self.headers.get("Host")
        ):
            self._json({"error": "Cross-origin refresh is not allowed."}, 403)
            return
        if self.headers.get_content_type() != "application/json":
            self._json({"error": "Content-Type must be application/json."}, 415)
            return
        if self.headers.get("Content-Length", "0") != "0" or self.headers.get("Transfer-Encoding"):
            self._json({"error": "Refresh does not accept a body."}, 400)
            return
        if not MEDIA_REFRESH_LOCK.acquire(blocking=False):
            self._json({"error": "Refresh already in progress."}, 409)
            return
        try:
            before = thermal_db.media_summaries()
            subprocess.run(
                ["/usr/bin/sudo", "-n", "/usr/bin/systemctl", "start", "thermal-media-sync.service"],
                check=True, timeout=310, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            after = thermal_db.media_summaries()
        except (OSError, subprocess.SubprocessError, sqlite3.Error):
            self._json({"error": "Refresh failed. Reload to see the last available data."}, 503)
            return
        finally:
            MEDIA_REFRESH_LOCK.release()
        self._json({**after, "changed": before != after, "next_import": next_media_import(),
                    "freshness": media_freshness()})

    def _handle_json_write(self, path):
        if self.headers.get_content_type() != "application/json":
            self._json({"error": "Content-Type must be application/json."}, 415)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 16_384:
                raise ValueError
            self.connection.settimeout(5)
            payload = self.rfile.read(size)
            if len(payload) != size:
                raise ValueError
            data = json.loads(payload)
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, OSError, RecursionError):
            self._json({"error": "Expected a JSON object up to 16 KB."}, 400)
            return

        if path == "/settings/update":
            if any(not isinstance(value, str) for value in data.values()):
                self._json({"error": "Settings values must be strings."}, 400)
                return
            self._update_settings(data)
        else:
            flag = "-r" if path == "/sys/reboot" else "-h"
            self._json({"ok": True})

            def power_off():
                time.sleep(1)
                subprocess.run(["sudo", "shutdown", flag, "now"])

            threading.Thread(target=power_off, daemon=True).start()

    def _update_settings(self, fields):
        birthday = fields.get("birthday")
        countries_raw = fields.get("visited_countries")
        if countries_raw is not None:
            countries = list(dict.fromkeys(countries_raw.split(","))) if countries_raw else []
            if any(code not in COUNTRY_CODES for code in countries):
                self._json({"ok": False, "error": "The list contains an unknown country code."}, 400)
                return
        if birthday:
            try:
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", birthday) or date.fromisoformat(birthday) > get_kyiv_now().date():
                    raise ValueError
            except ValueError:
                self._json({"ok": False, "error": "Enter a valid birth date that is not in the future."}, 400)
                return
        with config_lock:
            if countries_raw is not None:
                config["visited_countries"] = countries
            if birthday is not None:
                config["birthday"] = birthday
            if "weather_lat" in fields:
                try:
                    value = float(fields["weather_lat"])
                    if math.isfinite(value) and -90.0 <= value <= 90.0:
                        config["weather_lat"] = value
                except ValueError:
                    pass
            if "weather_lon" in fields:
                try:
                    value = float(fields["weather_lon"])
                    if math.isfinite(value) and -180.0 <= value <= 180.0:
                        config["weather_lon"] = value
                except ValueError:
                    pass
            if "outage_target" in fields:
                config["outage_target"] = fields["outage_target"].strip()
            if "service_start" in fields:
                raw = fields["service_start"].strip()
                if raw == "":
                    config["service_start"] = ""
                else:
                    try:
                        datetime.strptime(raw, "%Y-%m-%d")
                        config["service_start"] = raw
                    except ValueError:
                        pass
            settings = config.copy()
        # NOTE: outage cache is NOT invalidated here on purpose. Its key already
        # includes lat/lon/target, so it only misses if those actually changed.
        # Important: save_config snapshots under its own lock; never call it while held.
        saved = save_config()
        self._json({"ok": saved, "config": settings, "saved": saved}, 200 if saved else 500)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path in JSON_WRITE_PATHS and not BME_ONLY:
            self.send_response(405)
            self.send_header("Allow", "POST")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if path == "/static/country-regions.js":
            body = ("const countryRegions = " + json.dumps(COUNTRY_REGIONS) + ";").encode()
            self._asset(body, "text/javascript")
            return

        asset = path.removeprefix("/static/")
        if path == f"/static/{asset}" and asset in STATIC_TYPES:
            source = STATIC_DIR / asset
            if not source.is_file() and asset.startswith("pinout."):
                source = STATIC_DIR.parent / "../../../files/dashboard-pinout" / asset
            try:
                self._asset(source.read_bytes(), STATIC_TYPES[asset])
            except FileNotFoundError:
                self.send_error(404)
            return

        if BME_ONLY:
            if path == "/health":
                self._json({"bme280": get_bme280_reading()})
                return
            if path not in ("/", "/api/db/bme280"):
                self.send_error(404)
                return

        if path == "/api/media":
            self._json({**thermal_db.media_summaries(), "next_import": next_media_import(),
                        "freshness": media_freshness()})
            return

        if path in FAVICON_FILES:
            filename = FAVICON_FILES[path]
            try:
                icon = Path(__file__).with_name(filename).read_bytes()
            except FileNotFoundError:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/x-icon" if filename.endswith(".ico") else "image/png")
            self.send_header("Content-Length", str(len(icon)))
            self.send_header("Cache-Control", "public, max-age=86400" if path == "/" + filename else "no-cache")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(icon)
            return

        if path == "/":
            body = DASHBOARD_PAGE.substitute(
                title="BME280 · Raspberry Pi 5" if BME_ONLY else "Raspberry Pi Zero",
                body_class="bme-only" if BME_ONLY else "" if BME_ENABLED else "bme-moved",
                icons="" if BME_ONLY else DASHBOARD_ICONS,
            ).encode()
            self._asset(body, "text/html")
            return

        if path == "/settings":
            with config_lock:
                settings = config.copy()
            self._json(settings)
            return

        if path == "/outage":
            with config_lock:
                lat = config.get("weather_lat", 51.520)
                lon = config.get("weather_lon", 30.744)
                target = config.get("outage_target", "")
            force = qs.get("force", ["0"])[0] in ("1", "true")
            data = fetch_outage_data(
                lat, lon, target, force_refresh=force, record_daily=thermal_db.upsert_outage_daily
            )
            self._json(data)
            return

        if path == "/health":
            uptime = get_system_uptime()
            body = {"bme280": get_bme280_reading(), "uptime": uptime}
            body["sys_stats"] = {
                "cpu_temp": get_cpu_temp(),
                "cpu_times": get_cpu_times(),
                "memory": get_mem_usage(),
                "disk": get_disk_usage("/"),
                "load": get_load_avg(),
                "uptime": uptime,
                "throttled": get_throttled_status(),
                "gpio": get_gpio_status(),
            }
            minute = int(time.time()) // 60
            try:
                body["sys_stats"]["history"] = {"minute": minute, "rows": thermal_db.host_history(minute)}
            except (OSError, sqlite3.Error):
                body["sys_stats"]["history"] = None
            self._json(body)
            return

        if path == "/api/db/bme280" and BME_ENABLED:
            try:
                hours = int(qs.get("hours", ["24"])[0])
                hours = max(1, min(hours, 8760))
            except (ValueError, IndexError):
                hours = 24
            self._json(bme_history(hours))
            return

        if path == "/api/boots":
            self._json(get_boot_history())
            return

        if path == "/api/db/outage_calendar":
            month = qs.get("month", [""])[0]
            try:
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
                    raise ValueError
                first = date.fromisoformat(month + "-01")
                last = first.replace(day=monthrange(first.year, first.month)[1])
            except ValueError:
                self._json({"error": "Invalid month"}, 400)
                return
            self._json({"rows": thermal_db.query_outage_dates(first, last)})
            return

        if path == "/api/db/outage":
            try:
                days = int(qs.get("days", ["30"])[0])
                days = max(1, min(days, 365))
            except (ValueError, IndexError):
                days = 30
            rows = (thermal_db.query_outage_days(days, get_kyiv_now().date()) if qs.get("by_date") == ["1"]
                    else thermal_db.query_outage_daily(days=days))
            self._json({"ok": True, "days": days, "count": len(rows), "rows": rows})
            return

        if path == "/api/db/outage_monthly":
            try:
                months = int(qs.get("months", ["12"])[0])
                months = max(1, min(months, 60))
            except (ValueError, IndexError):
                months = 12
            first_month = ""
            if months == 3 and qs.get("calendar") == ["1"]:
                today = get_kyiv_now().date()
                previous_month_end = today.replace(day=1) - timedelta(days=1)
                first_month = ((previous_month_end.replace(day=1) - timedelta(days=1))
                               .replace(day=1).isoformat())
            rows = thermal_db.query_outage_monthly(months=months, first_month=first_month)
            self._json({"ok": True, "months": months, "count": len(rows), "rows": rows})
            return

        self.send_response(404)
        self.end_headers()


class ThermalHTTPServer(ThreadingHTTPServer):
    # A stalled client must not keep the process alive at shutdown.
    daemon_threads = True


if __name__ == "__main__":
    if BME_ENABLED:
        threading.Thread(target=bme_db_loop, daemon=True, name="bme-db").start()

    srv = ThermalHTTPServer(("0.0.0.0", PORT), Handler)
    if not BME_ONLY:
        threading.Thread(target=host_history_loop, daemon=True, name="host-history").start()
    print(f"http://0.0.0.0:{PORT}/")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
