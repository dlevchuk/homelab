#!/usr/bin/env python3
import csv
import io
import os
import zipfile
from collections import Counter
import re
import struct

# Systemd services often run with HOME=/ or invalid home, breaking lgpio pipe creation (//.lgd-nfy0).
# Ensure a writable directory is set for lgpio / gpiozero so it doesn't fall back to NativePinFactory.
if not os.environ.get("HOME") or os.environ.get("HOME") == "/":
    os.environ["HOME"] = "/tmp"
os.environ.setdefault("LG_WD", "/tmp")

import time
import json
import math
import shutil
import threading
import subprocess
from datetime import date, datetime, timedelta
from calendar import monthrange
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.request
import urllib.parse
from urllib.parse import urlparse, parse_qs
import sqlite3
from contextlib import contextmanager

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
    """True if the clock is NTP-synced. Pi has no RTC, so right after boot the time is fake.
    If timedatectl is unavailable we assume the time is fine (same logic as heartbeat.sh)."""
    try:
        r = subprocess.run(
            ["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
            capture_output=True, text=True, timeout=5,
        )
        return r.returncode != 0 or r.stdout.strip() == "yes"
    except (OSError, subprocess.SubprocessError):
        return True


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


def _u16(data, offset):
    return struct.unpack_from("<H", bytes(data), offset)[0]


def _s16(data, offset):
    return struct.unpack_from("<h", bytes(data), offset)[0]


def _s12(value):
    return value - 4096 if value & 0x800 else value


class BME280SpiReader:
    """Small, dependency-free BME280 reader using the configured SPI bus and chip select."""

    def __init__(self, bus=BME_SPI_BUS, device=BME_SPI_DEVICE, speed_hz=BME_SPI_SPEED_HZ):
        import spidev

        self.spi = spidev.SpiDev()
        self.spi.open(bus, device)
        self.spi.max_speed_hz = speed_hz
        self.spi.mode = 0
        self._load_calibration()
        # Humidity oversampling must be configured before ctrl_meas.
        self._write(0xF2, 0x01)
        self._write(0xF4, 0x27)  # temperature/pressure x1, normal mode
        self._write(0xF5, 0xB0)  # 1000 ms standby, IIR filter x16
        time.sleep(0.2)

    def close(self):
        self.spi.close()

    def _read(self, register, length):
        return self.spi.xfer2([register | 0x80] + [0] * length)[1:]

    def _write(self, register, value):
        self.spi.xfer2([register & 0x7F, value])

    def _load_calibration(self):
        chip_id = self._read(0xD0, 1)[0]
        if chip_id != 0x60:
            raise RuntimeError(f"BME280 chip ID mismatch: 0x{chip_id:02X}")

        cal1 = self._read(0x88, 26)
        cal2 = self._read(0xE1, 7)
        self.t1, self.t2, self.t3 = _u16(cal1, 0), _s16(cal1, 2), _s16(cal1, 4)
        self.p1 = _u16(cal1, 6)
        self.p2, self.p3, self.p4 = _s16(cal1, 8), _s16(cal1, 10), _s16(cal1, 12)
        self.p5, self.p6, self.p7 = _s16(cal1, 14), _s16(cal1, 16), _s16(cal1, 18)
        self.p8, self.p9 = _s16(cal1, 20), _s16(cal1, 22)
        self.h1 = cal1[25]
        self.h2, self.h3 = _s16(cal2, 0), cal2[2]
        self.h4 = _s12((cal2[3] << 4) | (cal2[4] & 0x0F))
        self.h5 = _s12((cal2[5] << 4) | (cal2[4] >> 4))
        self.h6 = cal2[6] - 256 if cal2[6] > 127 else cal2[6]

    def read(self):
        data = self._read(0xF7, 8)
        raw_pressure = (data[0] << 12) | (data[1] << 4) | (data[2] >> 4)
        raw_temperature = (data[3] << 12) | (data[4] << 4) | (data[5] >> 4)
        raw_humidity = (data[6] << 8) | data[7]

        var1 = (raw_temperature / 16384.0 - self.t1 / 1024.0) * self.t2
        var2 = ((raw_temperature / 131072.0 - self.t1 / 8192.0) ** 2) * self.t3
        t_fine = var1 + var2
        temperature = t_fine / 5120.0

        var1 = t_fine / 2.0 - 64000.0
        var2 = var1 * var1 * self.p6 / 32768.0
        var2 = var2 + var1 * self.p5 * 2.0
        var2 = var2 / 4.0 + self.p4 * 65536.0
        var1 = (self.p3 * var1 * var1 / 524288.0 + self.p2 * var1) / 524288.0
        var1 = (1.0 + var1 / 32768.0) * self.p1
        if var1 == 0:
            raise RuntimeError("BME280 pressure calibration is invalid")
        pressure = (1048576.0 - raw_pressure - var2 / 4096.0) * 6250.0 / var1
        var1 = self.p9 * pressure * pressure / 2147483648.0
        var2 = pressure * self.p8 / 32768.0
        pressure = (pressure + (var1 + var2 + self.p7) / 16.0) / 100.0

        humidity = t_fine - 76800.0
        humidity = (
            (raw_humidity - (self.h4 * 64.0 + self.h5 / 16384.0 * humidity))
            * (self.h2 / 65536.0 * (1.0 + self.h6 / 67108864.0 * humidity
               * (1.0 + self.h3 / 67108864.0 * humidity)))
        )
        humidity *= 1.0 - self.h1 * humidity / 524288.0

        return {
            "available": True,
            "temperature": round(temperature, 1),
            "humidity": round(max(0.0, min(100.0, humidity)), 1),
            "pressure": round(pressure, 1),
            "error": None,
        }


bme_lock = threading.Lock()
bme_reader = None
bme_last_read = 0.0
bme_last_result = {"available": False, "temperature": None, "humidity": None, "pressure": None,
                   "error": "BME280 has not been read yet"}


def get_bme280_reading():
    """Return a cached BME280 reading, retrying sensor setup after an error."""
    global bme_reader, bme_last_read, bme_last_result
    if not BME_ENABLED:
        return dict(bme_last_result, error="Sensor moved to Raspberry Pi 5")
    with bme_lock:
        now = time.monotonic()
        if now - bme_last_read < BME_READ_INTERVAL:
            return dict(bme_last_result)
        try:
            if bme_reader is None:
                bme_reader = BME280SpiReader()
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


MEDIA_EXPORTS = {
    "books": ("library.csv", {"Book Id", "Title", "Exclusive Shelf", "Date Read", "My Rating"}),
    "films": ("ratings.csv", {"Const", "Title", "Title Type", "Date Rated", "Your Rating", "Genres"}),
}
MEDIA_MAX_BYTES = 8 * 1024 * 1024


def summarize_media_export(kind, payload):
    filename, required = MEDIA_EXPORTS[kind]
    if payload.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            matches = [entry for entry in archive.infolist()
                       if not entry.is_dir() and entry.filename.rsplit("/", 1)[-1].lower() == filename]
            if len(matches) != 1 or matches[0].file_size > MEDIA_MAX_BYTES:
                raise ValueError(f"The archive must contain one {filename} file up to 8 MB.")
            payload = archive.read(matches[0])
    reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig")), strict=True)
    if not required.issubset(reader.fieldnames or ()):
        raise ValueError(f"Choose the {filename} export.")
    books = kind == "books"
    id_key = "Book Id" if books else "Const"
    rows = {}
    for row in reader:
        if None in row or any(row[field] is None for field in required) or not row[id_key].strip():
            raise ValueError("The CSV contains an incomplete row.")
        rows[row[id_key]] = row
    if not rows:
        raise ValueError("The export contains no records.")

    categories = Counter()
    selected = []
    for row in rows.values():
        category = row["Exclusive Shelf" if books else "Title Type"].strip()
        categories[category] += 1
        if category in (("read",) if books else ("Movie", "TV Movie")):
            selected.append(row)

    years = Counter()
    genres = Counter()
    recent = []
    ratings = []
    for row in selected:
        raw_date = row["Date Read" if books else "Date Rated"].strip().replace("/", "-")
        try:
            stamp = date.fromisoformat(raw_date)
        except ValueError:
            pass
        else:
            years[stamp.year] += 1
            recent.append((stamp.isoformat(), row["Title"][:180]))
        try:
            rating = float(row["My Rating" if books else "Your Rating"])
        except ValueError:
            pass
        else:
            if 0 < rating <= (5 if books else 10):
                ratings.append(rating)
        if not books:
            genres.update(dict.fromkeys(genre.strip() for genre in row["Genres"].split(",") if genre.strip()).keys())

    return {
        "count": len(selected), "total": len(rows),
        "average": round(sum(ratings) / len(ratings), 1) if ratings else None,
        "queue": categories["to-read"] if books else categories["TV Series"] + categories["TV Mini Series"],
        "years": dict(years), "dated": sum(years.values()),
        "genres": genres.most_common(5),
        "recent": sorted(recent, reverse=True)[:3],
    }


class ThermalDB:
    """Thread-safe SQLite wrapper для збереження даних BME280 та відключень."""

    def __init__(self, path):
        self._path = path
        self._lock = threading.Lock()
        self._init_db()

    @contextmanager
    def _connect(self):
        os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
        conn = sqlite3.connect(self._path, timeout=10, check_same_thread=False)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self):
        with self._lock:
            with self._connect() as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS bme280_readings (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts INTEGER NOT NULL,
                        temperature REAL,
                        humidity REAL,
                        pressure REAL
                    )
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_bme_ts ON bme280_readings(ts)")
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS outage_daily (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        date TEXT NOT NULL,
                        location TEXT NOT NULL,
                        outage_minutes INTEGER NOT NULL,
                        power_minutes INTEGER NOT NULL,
                        periods_count INTEGER NOT NULL,
                        fetched_ts INTEGER NOT NULL,
                        UNIQUE(date, location)
                    )
                """)
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS media_exports (kind TEXT PRIMARY KEY, imported INTEGER NOT NULL, summary TEXT NOT NULL)"
                )
                conn.commit()

    def media_summaries(self):
        with self._lock, self._connect() as conn:
            return {kind: {"imported": imported, **json.loads(summary)}
                    for kind, imported, summary in conn.execute("SELECT kind, imported, summary FROM media_exports")}

    def save_media_summary(self, kind, summary):
        encoded = json.dumps(summary)
        with self._lock, self._connect() as conn:
            previous = conn.execute("SELECT summary FROM media_exports WHERE kind=?", (kind,)).fetchone()
            if previous and json.loads(previous[0]) == json.loads(encoded):
                return False
            conn.execute(
                "INSERT INTO media_exports (kind, imported, summary) VALUES (?, ?, ?) "
                "ON CONFLICT(kind) DO UPDATE SET imported=excluded.imported, summary=excluded.summary",
                (kind, int(time.time()), encoded),
            )
            return True

    def insert_bme280(self, temperature, humidity, pressure):
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO bme280_readings (ts, temperature, humidity, pressure) VALUES (?,?,?,?)",
                    (int(time.time()), temperature, humidity, pressure)
                )
                conn.commit()

    def upsert_outage_daily(self, date, location, outage_minutes, periods_count):
        power_minutes = max(0, 1440 - outage_minutes)
        with self._lock:
            with self._connect() as conn:
                conn.execute("""
                    INSERT INTO outage_daily (date, location, outage_minutes, power_minutes, periods_count, fetched_ts)
                    VALUES (?,?,?,?,?,?)
                    ON CONFLICT(date, location) DO UPDATE SET
                        outage_minutes=excluded.outage_minutes,
                        power_minutes=excluded.power_minutes,
                        periods_count=excluded.periods_count,
                        fetched_ts=excluded.fetched_ts
                """, (date, location, outage_minutes, power_minutes, periods_count, int(time.time())))
                conn.commit()

    def query_bme280(self, since_ts=None, limit=1000):
        """Повертає список dict з полями ts, temperature, humidity, pressure."""
        with self._lock:
            with self._connect() as conn:
                if since_ts:
                    cur = conn.execute(
                        "SELECT ts, temperature, humidity, pressure FROM bme280_readings WHERE ts >= ? ORDER BY ts ASC LIMIT ?",
                        (since_ts, limit)
                    )
                else:
                    cur = conn.execute(
                        "SELECT ts, temperature, humidity, pressure FROM bme280_readings ORDER BY ts DESC LIMIT ?",
                        (limit,)
                    )
                cols = [d[0] for d in cur.description]
                return [dict(zip(cols, row)) for row in cur.fetchall()]

    def query_bme280_agg(self, since_ts, bucket_sec, limit=2000):
        """Усереднення по часових відрізках (bucket_sec). ts = початок відрізка."""
        bucket_sec = max(1, int(bucket_sec))
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    "SELECT (ts / ?) * ? AS ts, "
                    "ROUND(AVG(temperature), 2) AS temperature, "
                    "ROUND(AVG(humidity), 2) AS humidity, "
                    "ROUND(AVG(pressure), 2) AS pressure "
                    "FROM bme280_readings WHERE ts >= ? "
                    "GROUP BY ts / ? ORDER BY ts ASC LIMIT ?",
                    (bucket_sec, bucket_sec, since_ts, bucket_sec, limit)
                )
                cols = [d[0] for d in cur.description]
                return [dict(zip(cols, row)) for row in cur.fetchall()]

    def query_outage_daily(self, days=30):
        """Повертає список dict за останні N днів, відсортованих за датою ASC."""
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    "SELECT date, location, outage_minutes, power_minutes, periods_count FROM ("
                    "SELECT date, location, outage_minutes, power_minutes, periods_count "
                    "FROM outage_daily ORDER BY date DESC LIMIT ?"
                    ") ORDER BY date ASC",
                    (days,)
                )
                cols = [d[0] for d in cur.description]
                return [dict(zip(cols, row)) for row in cur.fetchall()]

    def query_outage_days(self, days):
        today = get_kyiv_now().date()
        return self.query_outage_dates(today - timedelta(days=days - 1), today)

    def query_outage_dates(self, first_day, last_day):
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    "SELECT date, MAX(outage_minutes) AS outage_minutes FROM outage_daily "
                    "WHERE date BETWEEN ? AND ? GROUP BY date ORDER BY date",
                    (first_day.isoformat(), last_day.isoformat()),
                )
                return [{"date": day, "outage_minutes": minutes} for day, minutes in cur.fetchall()]

    def query_outage_monthly(self, months=12, first_month=""):
        """Години без світла по місяцях (останні N місяців, ASC). Дубль дати по різних локаціях -> MAX."""
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    "WITH daily AS ("
                    "SELECT date, substr(date, 1, 7) AS month, MAX(outage_minutes) AS minutes "
                    "FROM outage_daily WHERE date >= ? GROUP BY date"
                    "), ranked AS ("
                    "SELECT *, ROW_NUMBER() OVER (PARTITION BY month ORDER BY minutes, date) AS day_rank "
                    "FROM daily"
                    ") SELECT * FROM ("
                    "SELECT month, SUM(minutes) AS outage_minutes, COUNT(*) AS days, "
                    "MAX(CASE WHEN day_rank = 1 THEN date END) AS best_date, "
                    "MIN(minutes) AS best_minutes "
                    "FROM ranked GROUP BY month ORDER BY month DESC LIMIT ?"
                    ") ORDER BY month ASC",
                    (first_month, months)
                )
                cols = [d[0] for d in cur.description]
                return [dict(zip(cols, row)) for row in cur.fetchall()]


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


OUTAGE_CACHE = {
    "timestamp": 0,
    "key": "",
    "date": "",
    "failed": False,
    "data": None,
}
OUTAGE_CACHE_LOCK = threading.Lock()
# Serializes real fetches so two tabs/requests can't both hit the paid proxies.
OUTAGE_FETCH_LOCK = threading.Lock()
OUTAGE_CACHE_PATH = os.path.join(REC_DIR, "outage_cache.json")
OUTAGE_FAIL_RETRY_SEC = int(os.environ.get("THERMAL_OUTAGE_FAIL_RETRY", "900"))
GEOCODE_CACHE = {}
GEOCODE_CACHE_LOCK = threading.Lock()


def load_outage_cache():
    try:
        with open(OUTAGE_CACHE_PATH, "r") as f:
            d = json.load(f)
        if isinstance(d, dict) and d.get("data"):
            with OUTAGE_CACHE_LOCK:
                for k in OUTAGE_CACHE:
                    if k in d:
                        OUTAGE_CACHE[k] = d[k]
            print(f"[Outage] Loaded cache from disk (date={d.get('date')})")
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"[Outage] Failed to load cache: {e}")


def save_outage_cache():
    try:
        os.makedirs(REC_DIR, exist_ok=True)
        with OUTAGE_CACHE_LOCK:
            snap = dict(OUTAGE_CACHE)
        tmp_path = f"{OUTAGE_CACHE_PATH}.tmp.{os.getpid()}.{threading.get_ident()}"
        try:
            with open(tmp_path, "w") as f:
                json.dump(snap, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, OUTAGE_CACHE_PATH)
        finally:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
    except Exception as e:
        print(f"[Outage] Failed to save cache: {e}")


load_outage_cache()


def get_kyiv_now():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Kyiv"))
    except Exception:
        try:
            import pytz
            return datetime.now(pytz.timezone("Europe/Kyiv"))
        except Exception:
            from datetime import timezone, timedelta
            return datetime.now(timezone(timedelta(hours=3)))


def reverse_geocode_location(lat, lon):
    key = (round(lat, 3), round(lon, 3))
    with GEOCODE_CACHE_LOCK:
        if key in GEOCODE_CACHE:
            return GEOCODE_CACHE[key]

    loc_name = ""
    display_name = ""
    state_name = ""
    road_name = ""
    house_num = ""
    try:
        geo_url = f"https://nominatim.openstreetmap.org/reverse?lat={lat}&lon={lon}&format=json&accept-language=uk"
        req = urllib.request.Request(geo_url, headers={"User-Agent": "RaspberryPi-ThermalDashboard/1.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            addr = data.get("address", {})
            loc_name = (
                addr.get("village")
                or addr.get("town")
                or addr.get("city")
                or addr.get("hamlet")
                or addr.get("municipality")
                or ""
            )
            state_name = addr.get("state", "")
            road_name = addr.get("road", "")
            house_num = addr.get("house_number", "")
            display_name = data.get("display_name", "")
    except Exception as e:
        print(f"[Outage] Geocode error for {lat},{lon}: {e}")

    result = {
        "loc_name": loc_name or "Чернігів",
        "state_name": state_name,
        "road_name": road_name,
        "house_num": house_num,
        "display_name": display_name or f"{lat:.3f}, {lon:.3f}"
    }
    with GEOCODE_CACHE_LOCK:
        GEOCODE_CACHE[key] = result
    return result


def determine_outage_url(lat, lon, custom_target=""):
    if custom_target:
        ct = custom_target.strip()
        if ct.startswith("http://") or ct.startswith("https://"):
            return ct, ct
        sub = "chernigiv"
        if "/" in ct and ct.split("/")[0].lower() in ("chernigiv", "kyiv", "dnipro", "lviv", "sumy", "zhytomyr", "kharkiv"):
            parts = ct.split("/", 1)
            sub = parts[0]
            ct = parts[1]
        url = f"https://{sub}.energy-ua.info/grafik/" + urllib.parse.quote(ct)
        return url, ct

    geo = reverse_geocode_location(lat, lon)
    loc_name = geo["loc_name"]
    state = geo["state_name"]

    region = "chernigiv"
    if "Київ" in state and loc_name != "Славутич":
        region = "kyiv"
    elif "Дніпр" in state:
        region = "dnipro"
    elif "Львів" in state:
        region = "lviv"
    elif "Сум" in state:
        region = "sumy"
    elif "Житомир" in state:
        region = "zhytomyr"
    elif "Харків" in state:
        region = "kharkiv"

    url_path = urllib.parse.quote(loc_name)
    if geo.get("road_name") and geo.get("house_num"):
        url_path += "/" + urllib.parse.quote(geo["road_name"]) + "/" + urllib.parse.quote(geo["house_num"])

    url = f"https://{region}.energy-ua.info/grafik/{url_path}"
    return url, loc_name


def fetch_energy_html(url):
    scraper_key = os.environ.get("SCRAPER_API_KEY", "")
    zenrows_key = os.environ.get("ZENROWS_API_KEY", "")

    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "uk,en;q=0.9",
    }
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
            if "periods_items" in html or "графік" in html.lower() or "відключ" in html.lower():
                return html
    except Exception as e:
        print(f"[Outage] Direct fetch failed for {url}: {e}")

    if scraper_key:
        try:
            proxy_url = f"http://api.scraperapi.com?api_key={scraper_key}&url={urllib.parse.quote(url)}&country_code=ua"
            req = urllib.request.Request(proxy_url, headers=headers)
            with urllib.request.urlopen(req, timeout=35) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except Exception as e:
            print(f"[Outage] ScraperAPI error: {e}")

    if zenrows_key:
        try:
            proxy_url = f"https://api.zenrows.com/v1/?apikey={zenrows_key}&url={urllib.parse.quote(url)}&js_render=true&wait_for=.periods_items"
            req = urllib.request.Request(proxy_url, headers=headers)
            with urllib.request.urlopen(req, timeout=45) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except Exception as e:
            print(f"[Outage] ZenRows error: {e}")

    return ""


CHERNIHIV_SCHEDULE_URL = (
    "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA"
    "/main/data/Chernihivoblenergo.json"
)
CHERNIHIV_OUTAGE_GROUP = os.environ.get("THERMAL_CHERNIHIV_OUTAGE_GROUP", "").strip()


def fetch_chernihiv_periods(now, group):
    day_key = str(int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()))
    with urllib.request.urlopen(CHERNIHIV_SCHEDULE_URL, timeout=15) as response:
        slots = json.load(response)["fact"]["data"][day_key][f"GPV{group}"]
    if not isinstance(slots, dict) or set(slots) != {str(hour) for hour in range(1, 25)}:
        raise ValueError("Expected a complete 24-hour schedule")

    halves = {"yes": (False, False), "no": (True, True), "first": (True, False),
              "second": (False, True), "maybe": (True, True), "mfirst": (True, False),
              "msecond": (False, True)}
    timeline = [off for hour in range(1, 25) for off in halves[slots[str(hour)]]]
    midnight = datetime.combine(now.date(), datetime.min.time())
    periods = []
    start = None
    for index, off in enumerate([*timeline, False]):
        boundary = midnight + timedelta(minutes=30 * index)
        if off and start is None:
            start = boundary
        elif not off and start is not None:
            periods.append((start.strftime("%H:%M"), boundary.strftime("%H:%M")))
            start = None
    return periods


def _outage_cache_valid(cache_key, today, now_ts):
    """Caller must hold OUTAGE_CACHE_LOCK."""
    if not OUTAGE_CACHE["data"] or OUTAGE_CACHE["key"] != cache_key:
        return False
    if OUTAGE_CACHE.get("date") != today:
        return False
    needs_refresh = OUTAGE_CACHE.get("failed") or OUTAGE_CACHE["data"].get("url") == CHERNIHIV_SCHEDULE_URL
    if needs_refresh and now_ts - OUTAGE_CACHE["timestamp"] >= OUTAGE_FAIL_RETRY_SEC:
        return False
    return True


def _recompute_outage_status(cached, now):
    """Re-derive active/upcoming/passed from cached periods. No network."""
    data = dict(cached)
    now_naive = now.replace(tzinfo=None)
    periods = []
    for p in data["periods"]:
        start_naive = datetime.combine(now.date(), datetime.strptime(p["start_time"], "%H:%M").time())
        end_naive = datetime.combine(now.date(), datetime.strptime(p["end_time"], "%H:%M").time())
        if end_naive <= start_naive:
            end_naive += timedelta(days=1)
        status = "upcoming"
        delta_min = round((start_naive - now_naive).total_seconds() / 60)
        if start_naive <= now_naive <= end_naive:
            status = "active"
            delta_min = round((end_naive - now_naive).total_seconds() / 60)
        elif end_naive < now_naive:
            status = "passed"
            delta_min = 0

        p_copy = dict(p)
        p_copy["status"] = status
        p_copy["delta_min"] = max(0, delta_min)
        periods.append(p_copy)

    data["periods"] = periods
    data["is_outage_now"] = any(p["status"] == "active" for p in periods)
    data["active_period"] = next((p for p in periods if p["status"] == "active"), None)
    data["next_outage"] = next((p for p in periods if p["status"] == "upcoming"), None)
    data["now_time"] = now.strftime("%H:%M")
    data["now_hour_fraction"] = round(now.hour + now.minute / 60.0 + now.second / 3600.0, 2)
    return data


def fetch_outage_data(lat, lon, custom_target="", force_refresh=False):
    cache_key = f"v3_{CHERNIHIV_OUTAGE_GROUP}_{round(lat,3)}_{round(lon,3)}_{custom_target}"
    now_ts = time.time()
    now = get_kyiv_now()
    today = now.date().isoformat()

    # Fast path: no fetch lock needed for a cache hit.
    with OUTAGE_CACHE_LOCK:
        if (not force_refresh) and _outage_cache_valid(cache_key, today, now_ts):
            return _recompute_outage_status(OUTAGE_CACHE["data"], now)

    with OUTAGE_FETCH_LOCK:
        # Re-check: another request may have just fetched while we waited.
        with OUTAGE_CACHE_LOCK:
            if (not force_refresh) and _outage_cache_valid(cache_key, today, now_ts):
                return _recompute_outage_status(OUTAGE_CACHE["data"], now)
            # Last good result for the same key/day, to fall back to if the fetch fails.
            prev_good = None
            if (OUTAGE_CACHE["data"] and OUTAGE_CACHE["key"] == cache_key
                    and OUTAGE_CACHE.get("date") == today and not OUTAGE_CACHE.get("failed")):
                prev_good = OUTAGE_CACHE["data"]

        url, loc_name = determine_outage_url(lat, lon, custom_target)
        geo = reverse_geocode_location(lat, lon)
        display_name = geo.get("display_name", "")

        if CHERNIHIV_OUTAGE_GROUP and urllib.parse.urlsplit(url).hostname == "chernigiv.energy-ua.info":
            url = CHERNIHIV_SCHEDULE_URL
            try:
                span_matches = fetch_chernihiv_periods(now, CHERNIHIV_OUTAGE_GROUP)
                fetch_ok = True
            except (OSError, KeyError, TypeError, ValueError) as exc:
                print(f"[Outage] Chernihiv JSON unavailable: {exc}", file=sys.stderr)
                span_matches = []
                fetch_ok = False
        else:
            html = fetch_energy_html(url)
            parts = url.split("/grafik/")
            if not html and len(parts) == 2 and "/" in parts[1]:
                simple_url = parts[0] + "/grafik/" + parts[1].split("/")[0]
                html = fetch_energy_html(simple_url)
                if html:
                    url = simple_url
            fetch_ok = bool(html)
            span_matches = re.findall(r"<span>\s*(?:<i></i>)?\s*З\s*<b>(\d{1,2}:\d{2})</b>\s*до\s*<b>(\d{1,2}:\d{2})</b>", html)

        if not fetch_ok and prev_good:
            # Forced refresh failed: keep today's good data, don't overwrite with empty.
            with OUTAGE_CACHE_LOCK:
                OUTAGE_CACHE["timestamp"] = now_ts
            save_outage_cache()
            print("[Outage] Fetch failed, keeping previous good cache")
            return _recompute_outage_status(prev_good, now)

        outages = []

        slots = [False] * 48
        total_minutes = 0

        for start_time, end_time in span_matches:
            start_naive = datetime.combine(now.date(), datetime.strptime(start_time, "%H:%M").time())
            end_naive = datetime.combine(now.date(), datetime.strptime(end_time, "%H:%M").time())
            if end_naive <= start_naive:
                end_naive += timedelta(days=1)

            dur_min = int((end_naive - start_naive).total_seconds() / 60)
            total_minutes += dur_min

            s_h, s_m = int(start_time.split(":")[0]), int(start_time.split(":")[1])
            e_h, e_m = int(end_time.split(":")[0]), int(end_time.split(":")[1])
            s_idx = s_h * 2 + (1 if s_m >= 30 else 0)
            e_idx = e_h * 2 + (1 if e_m >= 30 else 0)
            if e_idx <= s_idx:
                e_idx = 48
            for i in range(s_idx, min(e_idx, 48)):
                slots[i] = True

            outages.append({
                "start_time": start_time,
                "end_time": end_time,
                "duration_min": dur_min,
            })

        base_data = {
            "ok": fetch_ok,
            "location": loc_name,
            "display_name": display_name,
            "coords": {"lat": lat, "lon": lon},
            "url": url,
            "periods": outages,
            "slots": slots,
            "total_outage_minutes": total_minutes,
            "updated_at": now.strftime("%H:%M:%S")
        }
        result = _recompute_outage_status(base_data, now)

        with OUTAGE_CACHE_LOCK:
            OUTAGE_CACHE.update(
                timestamp=now_ts,
                key=cache_key,
                date=today,
                failed=not fetch_ok,
                data=result,
            )
        save_outage_cache()

        # A failed fetch must not overwrite a good daily summary with zero outages.
        if not fetch_ok:
            return result

        # Persist daily outage summary to SQLite
        try:
            thermal_db.upsert_outage_daily(
                date=today,
                location=loc_name,
                outage_minutes=total_minutes,
                periods_count=len(outages),
            )
        except Exception as _e:
            print(f"[Outage DB] Error: {_e}")

        return result



PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Raspberry Pi Zero</title>
<style>
  body{margin:0;background:#0d0d0d;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;color:#ccc;padding:16px}
  .grid{display:grid;grid-template-columns:1fr;gap:16px;max-width:1400px;margin:0 auto}
  @media(min-width:900px){.grid{grid-template-columns:1fr 1fr}}
  .col{display:flex;flex-direction:column;gap:16px}
  .card{background:#1a1a1a;border:1px solid #282828;border-radius:10px;padding:14px;box-shadow:0 4px 12px rgba(0,0,0,0.3)}
  .card h3{margin:0 0 10px 0;font-size:13px;color:#888;text-transform:uppercase;letter-spacing:.05em}
  .card-header{display:flex;justify-content:space-between;align-items:center;margin-bottom:12px}
  .card-header h3{margin:0}

  button,.btn{padding:8px 16px;font-size:13px;font-weight:500;cursor:pointer;border-radius:6px;border:1px solid #333;background:#222;color:#ccc;transition:all .15s;text-decoration:none;display:inline-flex;align-items:center;gap:4px}
  button:hover,.btn:hover{background:#2a2a2a;border-color:#444}
  button.active{outline:2px solid #4caf50;background:#2a3a2b;color:#fff}
  .btn-sm{padding:4px 8px;font-size:11px}

  /* Status badges */
  .status-badge{font-size:12px;font-weight:600;padding:4px 10px;border-radius:12px;display:inline-flex;align-items:center;gap:5px;letter-spacing:.03em}
  .status-badge.ok{background:rgba(76,175,80,.15);color:#4caf50;border:1px solid rgba(76,175,80,.3)}
  .status-badge.bad{background:rgba(244,67,54,.15);color:#f44336;border:1px solid rgba(244,67,54,.3)}
  .status-badge.warn{background:rgba(255,179,0,.15);color:#ffb300;border:1px solid rgba(255,179,0,.3)}

  .stats-grid{display:grid;grid-template-columns:repeat(auto-fit, minmax(120px, 1fr));gap:10px}
  .stat-box{background:#222;border:1px solid #2e2e2e;border-radius:8px;padding:10px;display:flex;flex-direction:column;gap:3px}
  .stat-label{font-size:11px;color:#888;text-transform:uppercase;letter-spacing:.05em}
  .stat-val{font-size:14px;font-weight:600;color:#eee;font-family:ui-monospace,SFMono-Regular,Consolas,monospace}
  .stat-sub{font-size:11px;color:#aaa}

  .progress-bar-bg{background:#333;height:5px;border-radius:3px;overflow:hidden;margin-top:5px}
  .progress-bar-fill{height:100%;background:#4caf50;transition:width .3s}

  /* Outage widget styles */
  .outage-hero{display:flex;align-items:center;gap:14px;padding:14px 18px;border-radius:8px;margin-bottom:14px;transition:all .3s ease;border:1px solid transparent}
  .outage-hero.ok{background:rgba(46,125,50,0.18);border-color:#2e7d32}
  .outage-hero.warn{background:rgba(211,47,47,0.18);border-color:#d32f2f;animation:outagePulse 2.5s infinite}
  @keyframes outagePulse{0%,100%{box-shadow:0 0 6px rgba(211,47,47,0.3)}50%{box-shadow:0 0 16px rgba(211,47,47,0.6)}}
  .outage-hero-icon{font-size:28px;line-height:1}
  .outage-hero-title{font-size:15px;font-weight:700;letter-spacing:0.04em}
  .outage-hero.ok .outage-hero-title{color:#81c784}
  .outage-hero.warn .outage-hero-title{color:#ff5252}
  .outage-hero-desc{font-size:12px;color:#ccc;margin-top:2px}
  .outage-metrics{display:grid;grid-template-columns:repeat(auto-fit, minmax(180px, 1fr));gap:10px;margin-bottom:16px}
  .outage-metric-card{background:#161616;border:1px solid #282828;border-radius:6px;padding:10px 12px;display:flex;flex-direction:column;gap:3px}
  .outage-timeline-section{background:#161616;border:1px solid #282828;border-radius:8px;padding:12px 14px;margin-bottom:14px}
  .outage-timeline-header{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px}
  .outage-legend{display:flex;align-items:center;gap:12px;font-size:11px;color:#aaa}
  .outage-legend-item{display:inline-flex;align-items:center;gap:5px}
  .legend-dot{width:8px;height:8px;border-radius:50%}
  .legend-dot.on{background:#2e7d32}
  .legend-dot.off{background:#d32f2f}
  .legend-dot.now{background:#ffeb3b;box-shadow:0 0 4px #ffeb3b}
  .timeline-container{position:relative;width:100%;height:28px;background:#1a1a1a;border-radius:4px;overflow:visible;margin-bottom:4px}
  .timeline-bar{display:flex;width:100%;height:100%;border-radius:4px;overflow:hidden}
  .timeline-slot{flex:1;height:100%;transition:background .2s}
  .timeline-slot.on{background:#2e7d32;border-right:1px solid rgba(0,0,0,0.2)}
  .timeline-slot.off{background:#d32f2f;border-right:1px solid rgba(0,0,0,0.2)}
  .timeline-slot:hover{filter:brightness(1.3);cursor:help}
  .timeline-needle{position:absolute;top:-4px;bottom:-4px;width:2px;background:#ffeb3b;z-index:2;box-shadow:0 0 6px #ffeb3b;pointer-events:none}
  .needle-tip{position:absolute;top:-5px;left:-4px;width:10px;height:6px;background:#ffeb3b;clip-path:polygon(0 0, 100% 0, 50% 100%)}
  .timeline-ticks{display:flex;justify-content:space-between;font-size:9.5px;color:#666;font-family:monospace;margin-top:6px}
  .outage-badge{display:inline-block;padding:2px 8px;border-radius:4px;font-size:10.5px;font-weight:600}
  .outage-badge.active{background:rgba(211,47,47,0.3);color:#ff5252;border:1px solid rgba(211,47,47,0.6)}
  .outage-badge.upcoming{background:rgba(255,152,0,0.2);color:#ffa726;border:1px solid rgba(255,152,0,0.4)}
  .outage-badge.passed{background:rgba(120,120,120,0.2);color:#888;border:1px solid rgba(120,120,120,0.3)}

  /* Form & Table styles */
  .settings-trigger{margin-left:auto;white-space:nowrap}
  .settings-panel{box-sizing:border-box;width:min(620px,calc(100% - 24px));max-height:calc(100dvh - 24px);padding:0;color:#ddd;background:#1a1a1a;border:1px solid #383838;border-radius:12px;box-shadow:0 16px 52px #000a}
  .settings-panel::backdrop{background:#0009}
  .settings-panel form{padding:0 16px}
  .settings-panel input{min-width:0}
  .settings-header,.settings-actions{display:flex;align-items:center;gap:8px;background:#1a1a1a;padding:12px 0}
  .settings-header{position:sticky;top:0;z-index:1;justify-content:space-between;margin-bottom:10px;border-bottom:1px solid #333}
  .settings-header h2{margin:0;font-size:16px}
  .settings-actions{position:sticky;bottom:0;justify-content:flex-end;margin-top:12px;border-top:1px solid #333}
  .settings-actions button[type="submit"]{background:#285c44;border-color:#40775b}
  #settings-status{margin-right:auto}
  .form-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}
  .form-group{display:flex;flex-direction:column;gap:4px}
  .form-group label{font-size:11px;color:#aaa;text-transform:uppercase}
  .form-group input{background:#222;border:1px solid #333;border-radius:6px;padding:6px 10px;color:#fff;font-size:13px;outline:none}
  .form-group input:focus{border-color:#4caf50}

  .table-wrap{max-height:240px;overflow-y:auto}
  table.rec-table{width:100%;border-collapse:collapse;font-size:12px;text-align:left}
  table.rec-table th, table.rec-table td{padding:8px;border-bottom:1px solid #2a2a2a}
  table.rec-table th{color:#888;font-weight:600;text-transform:uppercase;font-size:10px;position:sticky;top:0;background:#1a1a1a}
  /* Tabs navigation */
  .nav-tabs{display:flex;gap:8px;max-width:1400px;margin:0 auto 16px auto;border-bottom:1px solid #282828;padding-bottom:10px}
  .nav-tab-btn{padding:10px 18px;font-size:14px;font-weight:600;background:#1a1a1a;border:1px solid #333;color:#aaa;border-radius:8px;cursor:pointer;display:inline-flex;align-items:center;gap:8px;transition:all .2s}
  .nav-tab-btn:hover{background:#262626;color:#fff;border-color:#444}
  .nav-tab-btn.active{background:#2e7d32;border-color:#4caf50;color:#fff;box-shadow:0 0 12px rgba(76,175,80,0.3)}
  .tab-page{display:none}
  .tab-page.active{display:block}
  .weather-grid{display:flex;flex-direction:column;gap:16px;max-width:1400px;margin:0 auto}

  /* Useful links grid */
  .links-grid{display:grid;grid-template-columns:repeat(auto-fit, minmax(240px, 1fr));gap:12px;margin-top:4px}
  .service-link-card{display:flex;align-items:flex-start;gap:12px;padding:12px;background:#1a1a1a;border:1px solid #2e2e2e;border-radius:8px;text-decoration:none;color:#e0e0e0;transition:all .2s ease}
  .service-link-card:hover{background:#252525;border-color:#4caf50;transform:translateY(-2px);box-shadow:0 4px 12px rgba(0,0,0,0.4)}
  .service-icon{width:36px;height:36px;border-radius:8px;display:flex;align-items:center;justify-content:center;font-size:18px;flex-shrink:0}
  .service-info{flex:1;min-width:0}
  .service-title-row{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:4px}
  .service-title{font-weight:600;font-size:13.5px;color:#fff}
  .service-badge{font-size:9.5px;padding:1px 6px;border-radius:4px;font-weight:600;background:#333;color:#bbb;text-transform:uppercase}
  .service-badge.warn{background:#c62828;color:#fff}
  .service-badge.ok{background:#2e7d32;color:#fff}
  .service-badge.info{background:#0277bd;color:#fff}
  .service-desc{font-size:11.5px;color:#999;line-height:1.35;margin-bottom:6px}
  .service-url{font-size:10.5px;color:#64b5f6;font-family:monospace}

  /* Pinout Widget Styles */
  .pinout-container{background:#4d6a45;border-radius:8px;padding:12px;margin-top:14px;color:#fff;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;box-shadow:inset 0 0 10px rgba(0,0,0,0.5)}
  .pinout-header{display:flex;align-items:center;gap:10px;margin-bottom:12px;padding-bottom:8px;border-bottom:1px solid rgba(255,255,255,0.2)}
  .pinout-logo{display:grid;grid-template-columns:repeat(3, 7px);gap:2px}
  .pinout-logo span{width:7px;height:7px;border-radius:1px}
  .pinout-title{font-size:15px;font-weight:700;line-height:1.2;color:#fff}
  .pinout-subtitle{font-size:10px;color:rgba(255,255,255,0.7);font-weight:400}
  .pinout-board{display:flex;flex-direction:column;gap:3px}
  .pin-row{display:grid;grid-template-columns:1fr 24px 24px 1fr;gap:4px;align-items:center}
  .pin-label{font-size:11px;font-weight:500;padding:2px 6px;border-radius:4px;display:flex;align-items:center;gap:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;transition:background .2s}
  .pin-label.left{justify-content:flex-end;text-align:right}
  .pin-label.right{justify-content:flex-start;text-align:left}
  .pin-sub{font-size:9.5px;opacity:0.8;font-weight:normal}
  .pin-circle{width:20px;height:20px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:9px;font-weight:bold;color:#fff;cursor:pointer;position:relative;border:1.5px solid rgba(0,0,0,0.4);transition:transform 0.15s, box-shadow 0.15s}
  .pin-circle:hover{transform:scale(1.3);z-index:10;box-shadow:0 0 8px #fff}
  .pin-circle .pin-dot{width:6px;height:6px;border-radius:50%;background:#fff}
  .pin-circle.rect{border-radius:3px}
  /* Pin Color Categories */
  .p-pwr5{background:#e53935}
  .p-pwr3{background:#fb8c00}
  .p-gnd{background:#212121;border-color:#111}
  .p-gpio{background:#7cb342}
  .p-i2c{background:#039be5}
  .p-uart{background:#5e35b1}
  .p-spi{background:#d81b60}
  .p-pcm{background:#00897b}
  .pin-tag{font-size:8px;padding:1px 4px;border-radius:3px;background:rgba(0,0,0,0.4);margin-left:4px;font-weight:600;letter-spacing:0.02em}
  .pin-tag.hi{background:#4caf50;color:#fff}
  .pin-tag.lo{background:#37474f;color:#b0bec5}
  .pin-tag.active-dev{background:#ffeb3b;color:#000;font-weight:bold;box-shadow:0 0 6px #ffeb3b}
  #pin-info-bar{margin-top:10px;background:rgba(0,0,0,0.4);border-radius:6px;padding:8px 10px;font-size:11.5px;min-height:22px;display:flex;align-items:center;justify-content:space-between;color:#e0e0e0}

  .boot-history{margin-top:16px}
  .boot-history summary{cursor:pointer}
  .boot-history ul{padding:0;list-style:none;margin:8px 0}
  .boot-history li{padding:6px 0;border-bottom:1px solid #333;display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap}
  .outage-calendar{margin-top:16px}
  .calendar-toolbar{display:flex;align-items:center;justify-content:space-between;gap:8px;margin:12px 0}
  .calendar-grid{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:4px;text-align:center}
  .calendar-day{display:flex;flex-direction:column;justify-content:center;gap:3px;min-height:46px;border-radius:5px;font-size:12px;color:#f3f3f3}
  .calendar-day small{font-size:10px}
  .calendar-missing{background:#303943;color:#d4dae0}
  .calendar-zero{background:#23463a}
  .calendar-outage{background:rgba(183,70,55,var(--strength))}
  .infographic-overview{display:grid;align-items:stretch;gap:12px;margin:0 0 14px}
  .infographic-overview .infographic-section{min-width:0;margin:0}
  @media(min-width:1150px){.infographic-overview{grid-template-columns:minmax(0,3fr) minmax(0,2fr)}}
  .media-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,350px),1fr));gap:12px}
  .media-card{--media:#9ecac0;min-width:0;border-top:2px solid var(--media)}
  .media-card.films{--media:#e7ad74}
  .media-card .card-header{gap:8px;flex-wrap:wrap}
  .media-card .card-header h3{font-size:15px;text-transform:none}
  .media-stats{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin:10px 0}
  .media-stat strong{display:block;color:var(--media);font-size:22px;font-variant-numeric:tabular-nums}
  .media-chart{display:flex;gap:5px;margin:8px 0 12px}
  .media-year{display:grid;grid-template-rows:15px clamp(58px,7vw,108px) 15px;justify-items:center;align-items:end;flex:1;min-width:0;font-size:10px;color:#bababa}
  .media-year i{width:72%;min-width:3px;background:var(--media);border-radius:3px 3px 0 0}
  .media-genres{display:flex;flex-wrap:wrap;gap:5px;margin:6px 0 12px}
  .media-genres span{background:#292929;border-radius:5px;padding:3px 6px;font-size:11px}
  .media-recent{list-style:none;padding:0;margin:4px 0 0}
  .media-recent li{padding:4px 0;display:flex;justify-content:space-between;gap:8px;border-top:1px solid #333;overflow-wrap:anywhere}
  .media-recent time{white-space:nowrap;color:#aaa;font-size:11px}
  .countries-panel{padding:14px}
  .travel-summary{display:flex;gap:14px;flex-wrap:wrap;margin:10px 0}
  .travel-summary strong{color:#93d9c5;font-size:20px;font-variant-numeric:tabular-nums}
  .travel-regions{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,230px),1fr));align-items:start;gap:8px;margin-top:12px}
  .travel-region{border:1px solid #383838;border-radius:8px;padding:8px 10px;background:#202020}
  .travel-region summary{cursor:pointer;color:#eee;font-size:13px}
  .travel-region summary strong{float:right;font-variant-numeric:tabular-nums}
  .travel-progress{display:block;width:100%;height:6px;margin-top:7px;accent-color:#78c7ae}
  .travel-region .country-list,.travel-region .stat-sub{margin-top:9px}
  .travel-region .country-list li{font-size:12px}

  .countries-panel header,.country-picker{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
  .countries-panel header{justify-content:space-between;margin-bottom:8px}
  .countries-panel header h2{margin:0}
  .country-list{display:flex;flex-wrap:wrap;gap:6px;list-style:none;margin:0;padding:0}
  .country-list li{display:flex;align-items:center;gap:6px;padding:4px 8px;background:#242424;border:1px solid #383838;border-radius:7px;font-size:13px}
  .country-list button{padding:1px 5px}
  .country-picker input,.country-picker select{flex:1;min-width:min(100%,145px)}
  .country-picker select{background:#222;color:#eee;border:1px solid #444;border-radius:6px;padding:6px}
  .infographic-section{min-width:0;margin:0 0 18px}
  .infographic-section h2{font-size:15px;margin:0 0 9px;color:#eee}
  .info-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,200px),1fr));gap:10px}
  .infographic-overview .card{box-sizing:border-box;display:flex;flex-direction:column}
  .info-card{min-width:0;padding:6px 10px;border-left:2px solid var(--accent)}
  .birthday-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,160px),1fr));gap:8px 16px;flex:1}
  .military-panel .info-grid{flex:1;grid-template-columns:repeat(auto-fit,minmax(min(100%,175px),1fr))}
  .birthday-panel{--accent:#ce93d8}
  .info-card.invasion{--accent:#64b5f6}
  .info-card.war{--accent:#ffd600}
  .info-card.srv{--accent:#81c784}
  .info-card h3{margin:0 0 6px;color:#eee;font-size:13px;line-height:1.35}
  .counter-total{display:flex;align-items:baseline;gap:6px;color:#aeaeae;font-size:12px}
  .counter-total strong{font-size:clamp(24px,4vw,32px);font-variant-numeric:tabular-nums;color:var(--accent);line-height:1.1}
  .ymd{display:flex;flex-wrap:wrap;gap:4px 10px;margin-top:6px;color:#aeaeae;font-size:12px}
  .ymd b{margin-right:3px;color:#eee;font-variant-numeric:tabular-nums}
  .info-sub{margin:5px 0 0;font-size:12px;color:#aaa}
  @media(max-width:600px){.nav-tabs{overflow-x:auto}.nav-tab-btn{white-space:nowrap;padding:9px 12px}}

  body.bme-only .nav-tabs,
  body.bme-only #tab-weather,
  body.bme-only #tab-days,
  body.bme-only .settings-panel,
  body.bme-only .host-column{display:none}
  body.bme-only #tab-main .grid{grid-template-columns:minmax(0,1fr);max-width:1000px;margin:auto}
  body:not(.bme-moved) .bme-moved-note,
  body.bme-moved .bme-column{display:none}
  body.bme-moved #tab-main .grid{grid-template-columns:minmax(0,1fr)}
  /* BME280 charts (inside card) */
  .chart-toolbar{display:flex;flex-wrap:wrap;gap:6px;align-items:center;justify-content:space-between}
  .chart-ranges{display:flex;flex-wrap:wrap;gap:6px}
  .bme-chart{margin-top:12px}
  .bme-chart-head{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:5px;font-size:12px;font-weight:600;color:#bbb;flex-wrap:wrap}
  .bme-chart canvas{width:100%;height:150px;display:block;background:#161616;border:1px solid #282828;border-radius:6px}
  .chart-stats{font-size:10.5px;color:#aaa;font-weight:400;font-family:ui-monospace,Consolas,monospace}
  #chart-tip{position:fixed;display:none;pointer-events:none;z-index:50;background:rgba(0,0,0,.85);border:1px solid #444;border-radius:6px;padding:5px 8px;font-size:11.5px;color:#fff;font-family:ui-monospace,Consolas,monospace;white-space:nowrap}

  /* Outage monthly infographic */
  .om-bars{display:flex;align-items:flex-end;gap:6px;height:220px;padding-top:6px;overflow-x:auto}
  .om-col{flex:1;min-width:36px;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%;cursor:help}
  .om-val{font-size:10.5px;color:#ddd;font-family:ui-monospace,Consolas,monospace;margin-bottom:3px}
  .om-bar{width:100%;max-width:48px;border-radius:4px 4px 0 0;background:linear-gradient(180deg,#ef5350,#b71c1c);transition:height .4s}
  .om-bar.partial{background:repeating-linear-gradient(45deg,#c62828,#c62828 6px,#8e1b1b 6px,#8e1b1b 12px);opacity:.85}
  .om-bar.worst{box-shadow:0 0 10px rgba(255,82,82,.6)}
  .om-col:hover .om-bar{filter:brightness(1.25)}
  .om-label{font-size:10px;color:#888;margin-top:5px;font-family:ui-monospace,Consolas,monospace;white-space:nowrap}

</style></head>
<body>
  <!-- Tab Navigation Bar -->
  <div class="nav-tabs">
    <button id="tab-btn-main" class="nav-tab-btn active" onclick="switchTab('main')">
      Overview
    </button>
    <button id="tab-btn-weather" class="nav-tab-btn" onclick="switchTab('weather')">
      ⚡ Power Outages & Services
    </button>
    <button id="tab-btn-days" class="nav-tab-btn" onclick="switchTab('days')">
      📊 Infographics
    </button>
    <button type="button" class="settings-trigger" aria-haspopup="dialog" onclick="openSettings()">
      Settings
    </button>
  </div>

  <!-- Tab 1: Overview -->
  <div id="tab-main" class="tab-page active">
    <div class="grid">
      <div class="col bme-column">
        <div class="card" id="bme-card">
          <div class="card-header">
            <h3>BME280 • Environmental Sensor</h3>
            <span id="bme-status" class="status-badge warn">⌛ Waiting for sensor</span>
          </div>
          <div class="stats-grid">
            <div class="stat-box">
              <span class="stat-label">Temperature</span>
              <span id="bme-temperature" class="stat-val">-</span>
            </div>
            <div class="stat-box">
              <span class="stat-label">Humidity</span>
              <span id="bme-humidity" class="stat-val">-</span>
            </div>
            <div class="stat-box">
              <span class="stat-label">Pressure</span>
              <span id="bme-pressure" class="stat-val">-</span>
            </div>
          </div>
          <div id="bme-summary" class="stat-sub" style="margin-top:10px">Temperature: - °C | Humidity: - % | Pressure: - hPa</div>

          <div class="chart-toolbar" style="margin-top:14px">
            <div class="chart-ranges" id="chart-ranges">
              <button class="btn-sm" data-h="6" onclick="setChartRange(6)">6 h</button>
              <button class="btn-sm active" data-h="24" onclick="setChartRange(24)">24 h</button>
              <button class="btn-sm" data-h="168" onclick="setChartRange(168)">7 days</button>
              <button class="btn-sm" data-h="720" onclick="setChartRange(720)">30 days</button>
              <button class="btn-sm" data-h="8760" onclick="setChartRange(8760)">1 year</button>
            </div>
            <span id="chart-updated" class="stat-sub">-</span>
          </div>
          <div class="bme-chart">
            <div class="bme-chart-head"><span>🌡 Temperature</span><span id="stats-temp" class="chart-stats">-</span></div>
            <canvas id="chart-temp"></canvas>
          </div>
          <div class="bme-chart">
            <div class="bme-chart-head"><span>💧 Humidity</span><span id="stats-hum" class="chart-stats">-</span></div>
            <canvas id="chart-hum"></canvas>
          </div>
          <div class="bme-chart">
            <div class="bme-chart-head"><span>🔽 Pressure</span><span id="stats-pres" class="chart-stats">-</span></div>
            <canvas id="chart-pres"></canvas>
          </div>
        </div>

      </div>
      <div class="col host-column">
        <div class="card">
          <div class="card-header">
            <h3>Host System</h3>
            <span id="sys-uptime-badge" style="font-size:12px;color:#888;font-family:monospace">up: -</span>
          </div>
          <div class="stats-grid">
            <div class="stat-box">
              <span class="stat-label">CPU Temp</span>
              <span id="sys-cpu-temp" class="stat-val">-</span>
            </div>
            <div class="stat-box">
              <span class="stat-label">Load Avg</span>
              <span id="sys-load" class="stat-val" style="font-size:12px">-</span>
            </div>
            <div class="stat-box">
              <span class="stat-label">Time</span>
              <span id="clock" class="stat-val" style="font-size:12px">-</span>
            </div>
            <div class="stat-box" style="grid-column: span 2">
              <div style="display:flex;justify-content:space-between">
                <span class="stat-label">RAM</span>
                <span id="sys-ram-pct" class="stat-sub">-</span>
              </div>
              <span id="sys-ram" class="stat-val" style="font-size:13px">-</span>
              <div class="progress-bar-bg"><div id="sys-ram-bar" class="progress-bar-fill" style="width:0%"></div></div>
            </div>
            <div class="stat-box" style="grid-column: span 2">
              <div style="display:flex;justify-content:space-between">
                <span class="stat-label">Disk (/)</span>
                <span id="sys-disk-pct" class="stat-sub">-</span>
              </div>
              <span id="sys-disk" class="stat-val" style="font-size:13px">-</span>
              <div class="progress-bar-bg"><div id="sys-disk-bar" class="progress-bar-fill" style="width:0%"></div></div>
            </div>
            <div class="stat-box" style="grid-column: span 3" title="vcgencmd get_throttled">
              <div style="display:flex;justify-content:space-between;align-items:center">
                <span class="stat-label">Throttled</span>
                <span id="sys-throttled-raw" class="stat-sub" style="font-family:monospace">-</span>
              </div>
              <span id="sys-throttled-val" class="stat-val" style="font-size:12px">-</span>
            </div>
          </div>

          <details class="boot-history" id="boot-history" ontoggle="loadBootHistory()">
            <summary>Pi Zero Boot History</summary>
            <p class="stat-sub" id="boot-history-status" role="status"></p>
            <ul id="boot-history-rows"></ul>
          </details>

          <!-- 40-pin Interactive Pinout -->
          <div class="pinout-container">
            <div class="pinout-header">
              <div class="pinout-logo">
                <span style="background:#00e676"></span><span style="background:#00e676"></span><span style="background:#00e676"></span>
                <span style="background:#d50000"></span><span style="background:#d50000"></span><span style="background:#d50000"></span>
                <span style="background:#d50000"></span><span style="background:#d50000"></span><span style="background:#d50000"></span>
              </div>
              <div>
                <div class="pinout-title">Raspberry Pi Pinout</div>
                <div class="pinout-subtitle">40-Pin GPIO Real-Time Status & Devices</div>
              </div>
            </div>

            <p class="bme-moved-note stat-sub">BME280 was moved to the Raspberry Pi 5 breadboard (SPI1).</p>
            <div class="pinout-board" id="pinout-board">
              <!-- Rendered by JavaScript -->
            </div>

            <div id="pin-info-bar">
              <span id="pin-info-text">💡 Hover over a pin to see details</span>
              <span id="pin-legend" style="font-size:10px;opacity:0.8;display:flex;gap:6px">
                <span style="color:#ff8a80">● 5V</span>
                <span style="color:#ffb74d">● 3.3V</span>
                <span style="color:#81c784">● GPIO</span>
                <span style="color:#90caf9">● I2C/UART/PCM</span>
              </span>
            </div>
          </div>

          <div style="margin-top:12px;display:flex;gap:8px;justify-content:flex-end;flex-wrap:wrap">
            <button class="btn-sm" onclick="sysReboot()">🔄 Restart</button>
            <button class="btn-sm btn-danger" onclick="sysShutdown()">⚡ Shut Down Pi</button>
          </div>
        </div>
      </div>

    </div>
  </div>

  <!-- Tab 2: Power Outages & Services -->
  <div id="tab-weather" class="tab-page">
    <div class="weather-grid">
      <!-- Power outage widget -->
      <div class="card" id="outage-card">
        <div class="card-header">
          <div style="display:flex;align-items:center;gap:10px">
            <span style="font-size:18px">⚡</span>
            <div>
              <h3 style="margin:0;font-size:15px">Power Outage Schedule</h3>
              <div id="outage-location-sub" style="font-size:11px;color:#888;margin-top:2px">Resolving location...</div>
            </div>
          </div>
          <div style="display:flex;align-items:center;gap:8px">
            <span id="outage-updated-badge" style="font-size:11px;color:#777">Loading...</span>
            <button class="btn-sm" onclick="loadOutage(true)" id="btn-refresh-outage">🔄 Refresh</button>
          </div>
        </div>

        <div id="outage-content" style="margin-top:10px">
          <!-- Hero Status Banner -->
          <div id="outage-hero-banner" class="outage-hero ok">
            <div class="outage-hero-icon" id="outage-hero-icon">🟢</div>
            <div class="outage-hero-text">
              <div class="outage-hero-title" id="outage-hero-title">POWER ON</div>
              <div class="outage-hero-desc" id="outage-hero-desc">Power is on according to the schedule</div>
            </div>
          </div>

          <!-- Quick Metrics Grid -->
          <div class="outage-metrics">
            <div class="outage-metric-card">
              <span class="stat-label">Next outage</span>
              <span class="stat-val" id="outage-metric-next" style="font-size:13px;color:#ffa726">-</span>
              <span class="stat-sub" id="outage-metric-next-sub">-</span>
            </div>
            <div class="outage-metric-card">
              <span class="stat-label">Total outage time today</span>
              <span class="stat-val" id="outage-metric-total" style="font-size:13px;color:#4fc3f7">-</span>
              <span class="stat-sub" id="outage-metric-total-sub">-</span>
            </div>
            <div class="outage-metric-card">
              <span class="stat-label">Data source</span>
              <span class="stat-val" id="outage-metric-source" style="font-size:13px"><a id="outage-source-link" href="#" target="_blank" rel="noopener noreferrer" style="color:#81c784;text-decoration:none">energy-ua.info ↗</a></span>
              <span class="stat-sub" id="outage-metric-coords" style="font-size:10.5px;color:#888">-</span>
            </div>
          </div>

          <!-- Visual 24-Hour Timeline Bar -->
          <div class="outage-timeline-section">
            <div class="outage-timeline-header">
              <span style="font-size:12px;font-weight:600;color:#bbb">24-hour timeline</span>
              <div class="outage-legend">
                <span class="outage-legend-item"><span class="legend-dot on"></span> Power on</span>
                <span class="outage-legend-item"><span class="legend-dot off"></span> Power outage</span>
                <span class="outage-legend-item"><span class="legend-dot now"></span> Now (<span id="outage-now-time">--:--</span>)</span>
              </div>
            </div>
            <div class="timeline-container">
              <div class="timeline-bar" id="outage-timeline-bar">
                <!-- 48 30-min segments generated via JS -->
              </div>
              <div class="timeline-needle" id="outage-timeline-needle" style="left: 0%">
                <span class="needle-tip"></span>
              </div>
            </div>
            <div class="timeline-ticks">
              <span>00:00</span>
              <span>03:00</span>
              <span>06:00</span>
              <span>09:00</span>
              <span>12:00</span>
              <span>15:00</span>
              <span>18:00</span>
              <span>21:00</span>
              <span>24:00</span>
            </div>
          </div>

          <!-- Monthly infographic: hours without power -->
          <div class="outage-timeline-section">
            <div class="outage-timeline-header">
              <span style="font-size:12px;font-weight:600;color:#bbb">📊 Hours Without Power</span>
              <div class="chart-ranges" id="om-ranges">
                <button class="btn-sm" data-m="7d" onclick="setOmMonths('7d')">7 days</button>
                <button class="btn-sm" data-m="30d" onclick="setOmMonths('30d')">1 month</button>
                <button class="btn-sm" data-m="3" onclick="setOmMonths(3)">3 months</button>
                <button class="btn-sm" data-m="6" onclick="setOmMonths(6)">6 mo</button>
                <button class="btn-sm active" data-m="12" onclick="setOmMonths(12)">12 mo</button>
                <button class="btn-sm" data-m="24" onclick="setOmMonths(24)">24 mo</button>
              </div>
            </div>
            <div id="om-summary" class="outage-metrics"></div>
            <div id="om-bars" class="om-bars"></div>
            <div id="om-note" class="stat-sub" style="margin-top:8px">Loading...</div>
          </div>

          <section class="outage-timeline-section outage-calendar">
            <h3>Outage Calendar</h3>
            <div class="calendar-toolbar">
              <button type="button" class="btn-sm" aria-label="Previous month" onclick="loadOutageCalendar(-1)">‹</button>
              <strong id="calendar-month"></strong>
              <button type="button" class="btn-sm" aria-label="Next month" onclick="loadOutageCalendar(1)">›</button>
            </div>
            <div class="calendar-grid">
              <span>Mon</span><span>Tue</span><span>Wed</span><span>Thu</span><span>Fri</span><span>Sat</span><span>Sun</span>
            </div>
            <div class="calendar-grid" id="calendar-days"></div>
            <p class="stat-sub" id="calendar-status" role="status"></p>
          </section>

          <!-- Detailed Periods Table -->
          <div style="margin-top:16px">
            <div style="font-size:12px;font-weight:600;color:#bbb;margin-bottom:8px">Scheduled outages</div>
            <div class="table-wrap">
              <table class="rec-table" id="outage-table">
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Duration</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody id="outageTableBody">
                  <tr><td colspan="3" style="text-align:center;color:#666">Loading schedule...</td></tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>

      <!-- Links and monitoring -->
      <div class="card" id="useful-links-card">
        <div class="card-header">
          <div style="display:flex;align-items:center;gap:8px">
            <h3>🔗 Useful Services & Live Monitoring</h3>
          </div>
          <span style="font-size:11px;color:#aaa">Quick links</span>
        </div>
        <div class="links-grid">
          <a href="https://map.war-monitor.org/" target="_blank" rel="noopener noreferrer" class="service-link-card">
            <div class="service-icon" style="background:rgba(229,57,53,0.15);color:#ef5350">🎯</div>
            <div class="service-info">
              <div class="service-title-row">
                <span class="service-title">War Monitor</span>
                <span class="service-badge warn">Live threats</span>
              </div>
              <div class="service-desc">Live map of drone, cruise missile, and ballistic missile activity</div>
              <div class="service-url">map.war-monitor.org ↗</div>
            </div>
          </a>

          <a href="https://alerts.in.ua/" target="_blank" rel="noopener noreferrer" class="service-link-card">
            <div class="service-icon" style="background:rgba(255,152,0,0.15);color:#ffa726">🚨</div>
            <div class="service-info">
              <div class="service-title-row">
                <span class="service-title">alerts.in.ua</span>
                <span class="service-badge">Air alerts</span>
              </div>
              <div class="service-desc">Official air raid alert map for Ukraine’s regions and districts</div>
              <div class="service-url">alerts.in.ua ↗</div>
            </div>
          </a>

          <a href="https://deepstatemap.live/" target="_blank" rel="noopener noreferrer" class="service-link-card">
            <div class="service-icon" style="background:rgba(76,175,80,0.15);color:#66bb6a">🗺️</div>
            <div class="service-info">
              <div class="service-title-row">
                <span class="service-title">DeepStateMap</span>
                <span class="service-badge ok">Front line</span>
              </div>
              <div class="service-desc">Interactive map of hostilities, front lines, and units</div>
              <div class="service-url">deepstatemap.live ↗</div>
            </div>
          </a>

          <a href="https://www.windy.com/" target="_blank" rel="noopener noreferrer" class="service-link-card">
            <div class="service-icon" style="background:rgba(3,169,244,0.15);color:#29b6f6">🌦️</div>
            <div class="service-info">
              <div class="service-title-row">
                <span class="service-title">Windy</span>
                <span class="service-badge info">Weather</span>
              </div>
              <div class="service-desc">Forecasts and maps for wind, cloud height, precipitation, and pressure</div>
              <div class="service-url">windy.com ↗</div>
            </div>
          </a>

          <a href="https://chernigiv.energy-ua.info/" target="_blank" rel="noopener noreferrer" class="service-link-card">
            <div class="service-icon" style="background:rgba(255,235,59,0.15);color:#ffee58">💡</div>
            <div class="service-info">
              <div class="service-title-row">
                <span class="service-title">energy-ua Chernihiv</span>
                <span class="service-badge warn">Power</span>
              </div>
              <div class="service-desc">Power outage schedules for Chernihiv Oblast</div>
              <div class="service-url">chernigiv.energy-ua.info ↗</div>
            </div>
          </a>
        </div>
      </div>
    </div>
  </div>

  <div id="chart-tip"></div>

  <div id="tab-days" class="tab-page">
    <div class="infographic-overview">
      <section class="infographic-section card military-panel" aria-labelledby="military-title">
        <h2 id="military-title">Military</h2>
        <div class="info-grid">
          <div class="info-card invasion">
            <h3>🇺🇦 Start of the Russo-Ukrainian War</h3>
            <div class="counter-total"><strong id="invasion-days">—</strong><span>days</span></div>
            <div class="ymd">
              <div><b id="invasion-y">-</b><span>yr</span></div>
              <div><b id="invasion-m">-</b><span>mo</span></div>
              <div><b id="invasion-d">-</b><span>days</span></div>
            </div>
            <div class="info-sub" id="invasion-sub">-</div>
          </div>

          <div class="info-card war">
            <h3>🇺🇦 Full-Scale Invasion</h3>
            <div class="counter-total"><strong id="war-days">—</strong><span>days</span></div>
            <div class="ymd">
              <div><b id="war-y">-</b><span>yr</span></div>
              <div><b id="war-m">-</b><span>mo</span></div>
              <div><b id="war-d">-</b><span>days</span></div>
            </div>
            <div class="info-sub" id="war-sub">-</div>
          </div>

          <div class="info-card srv">
            <h3>🪖 My Service</h3>
            <div class="counter-total"><strong id="srv-days">—</strong><span>days</span></div>
            <div class="ymd">
              <div><b id="srv-y">-</b><span>yr</span></div>
              <div><b id="srv-m">-</b><span>mo</span></div>
              <div><b id="srv-d">-</b><span>days</span></div>
            </div>
            <div class="info-sub" id="srv-sub">-</div>
          </div>
        </div>
      </section>
      <section class="infographic-section card birthday-panel" aria-labelledby="birthday-title">
        <h2 id="birthday-title">Birthday</h2>
        <div class="birthday-grid">
          <div class="info-card">
            <h3>Age</h3>
            <div class="counter-total"><strong id="birthday-days">—</strong><span>days</span></div>
            <div class="ymd">
              <div><b id="birthday-y">-</b><span>yr</span></div>
              <div><b id="birthday-m">-</b><span>mo</span></div>
              <div><b id="birthday-d">-</b><span>days</span></div>
            </div>
            <div class="info-sub" id="birthday-sub">-</div>
          </div>
          <div class="info-card">
            <h3>Until Next Birthday</h3>
            <div class="counter-total"><strong id="birthday-until">—</strong><span>days</span></div>
            <p class="info-sub" id="birthday-next-date"></p>
          </div>
        </div>
      </section>
    </div>
    <section class="infographic-section card countries-panel" aria-labelledby="countries-title">
      <header>
        <h2 id="countries-title">Travel</h2>
        <button type="button" class="btn-sm" aria-haspopup="dialog" onclick="openSettings('country-search')">Edit List</button>
      </header>
      <div class="travel-summary">
        <span><strong id="countries-count">—</strong> countries and territories</span>
        <span><strong id="travel-region-count">—</strong> regions</span>
        <span><strong id="travel-world-share">—</strong> of the world list</span>
      </div>
      <progress class="travel-progress" id="travel-world-progress" aria-label="Share of visited countries and territories"></progress>
      <div class="travel-regions" id="travel-regions"></div>
    </section>
    <section class="infographic-section" aria-labelledby="media-title">
      <h2 id="media-title">Books & Films</h2>
      <div class="media-grid">
        <article class="card media-card books">
          <div class="card-header"><h3>Books <span class="stat-sub">· Goodreads</span></h3>
            <button type="button" class="btn-sm" id="media-books-button" onclick="document.getElementById('media-books-file').click()">Import File</button>
          </div>
          <input id="media-books-file" type="file" accept=".csv,.zip" hidden onchange="importMedia('books', this)">
          <div id="media-books-content"></div>
          <p class="stat-sub" id="media-books-status" role="status"></p>
        </article>
        <article class="card media-card films">
          <div class="card-header"><h3>Films <span class="stat-sub">· IMDb</span></h3>
            <button type="button" class="btn-sm" id="media-films-button" onclick="document.getElementById('media-films-file').click()">Import File</button>
          </div>
          <input id="media-films-file" type="file" accept=".csv,.zip" hidden onchange="importMedia('films', this)">
          <div id="media-films-content"></div>
          <p class="stat-sub" id="media-films-status" role="status"></p>
        </article>
      </div>
    </section>
  </div>

  <dialog id="settings-dialog" class="settings-panel" aria-labelledby="settings-title">
    <form id="settingsForm" onsubmit="event.preventDefault(); saveSettings();">
      <header class="settings-header">
        <h2 id="settings-title">Settings</h2>
        <button type="button" class="btn-sm" aria-label="Close settings" onclick="this.closest('dialog').close()">×</button>
      </header>
      <div class="form-grid">
        <div class="form-group">
          <label for="cfg-weather-lat">Latitude</label>
          <input type="number" step="any" id="cfg-weather-lat" placeholder="51.520">
        </div>
        <div class="form-group">
          <label for="cfg-weather-lon">Longitude</label>
          <input type="number" step="any" id="cfg-weather-lon" placeholder="30.744">
        </div>
        <div class="form-group" style="grid-column: span 2">
          <label for="cfg-outage-target">Outage address or URL (optional)</label>
          <input type="text" id="cfg-outage-target" placeholder="Use coordinates automatically or enter an address">
        </div>
        <div class="form-group" style="grid-column: span 2">
          <label for="cfg-service-start">Service start date</label>
          <input type="date" id="cfg-service-start">
        </div>
        <div class="form-group" style="grid-column: span 2">
          <label for="cfg-birthday">Birth date</label>
          <input type="date" id="cfg-birthday">
        </div>
        <div class="form-group" style="grid-column: span 2">
          <label for="country-search">Visited countries</label>
          <div class="country-picker">
            <input type="search" id="country-search" placeholder="Search countries" oninput="updateCountryPicker()" onkeydown="if(event.key === 'Enter'){event.preventDefault(); addVisitedCountry()}">
            <select id="country-choice" aria-label="Country"></select>
            <button type="button" class="btn-sm" id="country-add" onclick="addVisitedCountry()">Add</button>
          </div>
          <ul class="country-list" id="countries-draft"></ul>
          <p class="stat-sub">Click Save to apply your changes.</p>
        </div>
      </div>
      <footer class="settings-actions">
        <span class="stat-sub" id="settings-status" role="status"></span>
        <button class="btn-sm" type="button" onclick="this.closest('dialog').close()">Cancel</button>
        <button class="btn-sm" id="settings-save" type="submit" disabled>Save</button>
      </footer>
    </form>
  </dialog>

<script>
let healthRequestInFlight = false;
let savedSettings = null;
let settingsLoading = false;

function switchTab(tabName){
  if(tabName === 'outage') tabName = 'weather';
  if(!document.getElementById('tab-' + tabName)) tabName = 'main';
  document.querySelectorAll('.tab-page, .nav-tab-btn').forEach(el => {
    el.classList.toggle('active', el.id === 'tab-' + tabName || el.id === 'tab-btn-' + tabName);
  });
  if(tabName === 'weather'){
    loadOutage();
    loadOutageMonthly();
    loadOutageCalendar();
  } else if(tabName === 'days'){
    updateDayCounters();
    loadMedia();
  } else if(tabName === 'main'){
    loadCharts();
  }
}

const kyivDateTime = new Intl.DateTimeFormat('en-GB', {dateStyle:'short', timeStyle:'short', timeZone:'Europe/Kyiv'});

async function loadBootHistory(){
  if(!document.getElementById('boot-history').open) return;
  const status = document.getElementById('boot-history-status');
  const list = document.getElementById('boot-history-rows');
  status.textContent = 'Loading…';
  try{
    const response = await fetch('/api/boots');
    if(!response.ok) throw new Error();
    const data = await response.json();
    list.replaceChildren(...data.rows.map(boot => {
      const row = document.createElement('li');
      const started = document.createElement('time');
      const when = new Date(boot.started * 1000);
      started.dateTime = when.toISOString();
      started.textContent = kyivDateTime.format(when);
      const duration = document.createElement('span');
      duration.textContent = (boot.current ? 'Current · ' : '') + boot.duration;
      row.append(started, duration);
      return row;
    }));
    status.textContent = data.journal_available
      ? 'Previous durations span the first and last journal entries for each boot.'
      : 'Previous boot records are unavailable.';
  }catch{
    list.replaceChildren();
    status.textContent = 'Could not load boot history.';
  }
}

let outageCalendarMonth;
let outageCalendarRequest = 0;

async function loadOutageCalendar(offset=0){
  if(!outageCalendarMonth){
    const parts = new Intl.DateTimeFormat('en', {year:'numeric', month:'numeric', timeZone:'Europe/Kyiv'})
      .formatToParts(new Date());
    const year = Number(parts.find(part => part.type === 'year').value);
    const month = Number(parts.find(part => part.type === 'month').value);
    outageCalendarMonth = new Date(Date.UTC(year, month - 1, 1));
  }
  const month = outageCalendarMonth;
  month.setUTCMonth(month.getUTCMonth() + offset);
  const key = month.toISOString().slice(0, 7);
  const request = ++outageCalendarRequest;
  const grid = document.getElementById('calendar-days');
  const status = document.getElementById('calendar-status');
  document.getElementById('calendar-month').textContent =
    month.toLocaleDateString('en-GB', {year:'numeric', month:'long', timeZone:'UTC'});
  grid.replaceChildren();
  status.textContent = 'Loading…';
  try{
    const response = await fetch('/api/db/outage_calendar?month=' + encodeURIComponent(key));
    if(!response.ok) throw new Error();
    const data = await response.json();
    if(request !== outageCalendarRequest) return;
    const recorded = new Map(data.rows.map(row => [Number(row.date.slice(-2)), row.outage_minutes]));
    const days = new Date(Date.UTC(month.getUTCFullYear(), month.getUTCMonth() + 1, 0)).getUTCDate();
    const startColumn = (month.getUTCDay() + 6) % 7 + 1;
    for(let day = 1; day <= days; day++){
      const cell = document.createElement('div');
      const label = document.createElement('span');
      const value = document.createElement('small');
      const minutes = recorded.get(day);
      label.textContent = day;
      value.textContent = minutes === undefined ? '—'
        : minutes % 60 ? Math.floor(minutes / 60) + 'h ' + minutes % 60 + 'm' : minutes / 60 + ' h';
      cell.className = 'calendar-day ' + (minutes === undefined ? 'calendar-missing' : minutes === 0 ? 'calendar-zero' : 'calendar-outage');
      if(minutes > 0) cell.style.setProperty('--strength', Math.min(.9, .25 + minutes / 2160));
      if(day === 1) cell.style.gridColumnStart = startColumn;
      cell.title = minutes === undefined ? 'No data' : minutes + ' min of scheduled outages';
      cell.append(label, value);
      grid.append(cell);
    }
    status.textContent = 'Scheduled outages · Green: 0 h · Grey: no data';
  }catch{
    if(request === outageCalendarRequest) status.textContent = 'Could not load the calendar.';
  }
}

function calendarDuration(start, end){
  let months = (end.getUTCFullYear() - start.getUTCFullYear()) * 12 + end.getUTCMonth() - start.getUTCMonth();
  const anniversary = offset => {
    const year = start.getUTCFullYear();
    const month = start.getUTCMonth() + offset;
    const days = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
    return new Date(Date.UTC(year, month, Math.min(start.getUTCDate(), days)));
  };
  if(anniversary(months) > end) months--;
  return {years: Math.floor(months / 12), months: months % 12, days: (end - anniversary(months)) / 86400000};
}

function updateDayWidget(prefix, startDate, today, emptyHint=''){
  const start = new Date(`${startDate}T00:00:00Z`);
  if(!startDate || Number.isNaN(start.getTime()) || start > today){
    document.getElementById(`${prefix}-days`).textContent = '—';
    document.getElementById(`${prefix}-y`).textContent = '—';
    document.getElementById(`${prefix}-m`).textContent = '—';
    document.getElementById(`${prefix}-d`).textContent = '—';
    document.getElementById(`${prefix}-sub`).textContent = startDate ? 'The date is in the future' : emptyHint;
    return;
  }
  const days = Math.floor((today - start) / 86400000);
  const duration = calendarDuration(start, today);
  document.getElementById(`${prefix}-days`).textContent = days.toLocaleString('en-GB');
  document.getElementById(`${prefix}-y`).textContent = duration.years;
  document.getElementById(`${prefix}-m`).textContent = duration.months;
  document.getElementById(`${prefix}-d`).textContent = duration.days;
  document.getElementById(`${prefix}-sub`).textContent = `Since ${start.toLocaleDateString('en-GB', {timeZone:'UTC'})}`;
}

function nextBirthday(birthday, today){
  const birth = new Date(`${birthday}T00:00:00Z`);
  if(!Number.isFinite(birth.getTime()) || birth > today) return null;
  const month = birth.getUTCMonth();
  const anniversary = year => {
    const lastDay = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
    return new Date(Date.UTC(year, month, Math.min(birth.getUTCDate(), lastDay)));
  };
  const year = today.getUTCFullYear();
  const thisYear = anniversary(year);
  return thisYear >= today ? thisYear : anniversary(year + 1);
}

function updateDayCounters(){
  const parts = new Intl.DateTimeFormat('en', {year:'numeric', month:'numeric', day:'numeric', timeZone:'Europe/Kyiv'})
    .formatToParts(new Date());
  const part = type => Number(parts.find(item => item.type === type).value);
  const today = new Date(Date.UTC(part('year'), part('month') - 1, part('day')));
  const birthday = savedSettings?.birthday || '';
  updateDayWidget('invasion', '2014-02-19', today);
  updateDayWidget('war', '2022-02-24', today);
  updateDayWidget('srv', savedSettings?.service_start || '', today, 'Set your service start date in Settings');
  updateDayWidget('birthday', birthday, today, 'Set your birth date in Settings');
  const next = nextBirthday(birthday, today);
  const daysUntil = next === null ? null : (next - today) / 86400000;
  document.getElementById('birthday-until').textContent = daysUntil === null ? '—' : daysUntil.toLocaleString('en-GB');
  document.getElementById('birthday-next-date').textContent = daysUntil === 0 ? 'Today!'
    : next === null ? '' : next.toLocaleDateString('en-GB', {dateStyle:'long', timeZone:'UTC'});
}

function pad(n){return n.toString().padStart(2,'0');}
function tickClock(){
  const d = new Date();
  const s = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  const el = document.getElementById('clock');
  if(el) el.textContent = s;
}
setInterval(tickClock, 1000);
tickClock();

let outageLoading = false;

function formatDelta(minutes){
  if (minutes < 60) return `${Math.round(minutes)} min`;
  const h = (minutes / 60).toFixed(1);
  return `${h} h`;
}

async function loadOutage(force=false){
  if(outageLoading) return;
  outageLoading = true;
  const btn = document.getElementById('btn-refresh-outage');
  if(btn) btn.disabled = true;
  const badge = document.getElementById('outage-updated-badge');
  if(badge && force) badge.textContent = 'Refreshing...';

  try{
    const res = await fetch(`/outage${force ? '?force=1' : ''}`);
    const data = await res.json();
    if(!data.ok){
      const locSub = document.getElementById('outage-location-sub');
      if(locSub) locSub.textContent = data.error || 'Could not fetch data';
      return;
    }

    const locSub = document.getElementById('outage-location-sub');
    if(locSub){
      locSub.innerHTML = `📍 <b>${data.location}</b> (${data.display_name || 'based on coordinates'})`;
    }
    if(badge){
      badge.textContent = `Updated: ${data.updated_at || data.now_time}`;
    }
    const nowTimeEl = document.getElementById('outage-now-time');
    if(nowTimeEl) nowTimeEl.textContent = data.now_time;

    const heroBanner = document.getElementById('outage-hero-banner');
    const heroIcon = document.getElementById('outage-hero-icon');
    const heroTitle = document.getElementById('outage-hero-title');
    const heroDesc = document.getElementById('outage-hero-desc');

    if(data.is_outage_now){
      heroBanner.className = 'outage-hero warn';
      heroIcon.textContent = '🔴';
      heroTitle.textContent = 'POWER OUTAGE IN PROGRESS';
      const act = data.active_period;
      heroDesc.textContent = act ? `From ${act.start_time} to ${act.end_time} (${formatDelta(act.duration_min)})` : 'A scheduled outage is in progress';
    } else {
      heroBanner.className = 'outage-hero ok';
      heroIcon.textContent = '🟢';
      heroTitle.textContent = 'POWER ON';
      if(data.next_outage){
        heroDesc.textContent = `Next outage expected at ${data.next_outage.start_time} (in ${formatDelta(data.next_outage.delta_min)})`;
      } else {
        heroDesc.textContent = 'No upcoming outages scheduled';
      }
    }

    const metricNext = document.getElementById('outage-metric-next');
    const metricNextSub = document.getElementById('outage-metric-next-sub');
    if(data.next_outage){
      metricNext.textContent = `in ${formatDelta(data.next_outage.delta_min)}`;
      metricNextSub.textContent = `${data.next_outage.start_time} – ${data.next_outage.end_time}`;
    } else {
      metricNext.textContent = 'None';
      metricNextSub.textContent = 'No more outages today';
    }

    const metricTotal = document.getElementById('outage-metric-total');
    const metricTotalSub = document.getElementById('outage-metric-total-sub');
    metricTotal.textContent = `${(data.total_outage_minutes / 60).toFixed(1)} h`;
    metricTotalSub.textContent = `${data.periods.length} periods today`;

    const sourceLink = document.getElementById('outage-source-link');
    if(sourceLink && data.url){
      sourceLink.href = data.url;
      sourceLink.textContent = `${data.location} ↗`;
    }
    const metricCoords = document.getElementById('outage-metric-coords');
    if(metricCoords && data.coords){
      metricCoords.textContent = `${data.coords.lat}, ${data.coords.lon}`;
    }

    const timelineBar = document.getElementById('outage-timeline-bar');
    if(timelineBar && data.slots){
      timelineBar.innerHTML = data.slots.map((isOff, idx) => {
        const hour = Math.floor(idx / 2);
        const mins = (idx % 2) * 30;
        const timeStr = `${String(hour).padStart(2,'0')}:${String(mins).padStart(2,'0')}`;
        const title = `${timeStr}: ${isOff ? 'Power outage' : 'Power on'}`;
        return `<div class="timeline-slot ${isOff ? 'off' : 'on'}" title="${title}"></div>`;
      }).join('');
    }

    const needle = document.getElementById('outage-timeline-needle');
    if(needle && data.now_hour_fraction !== undefined){
      const pct = Math.max(0, Math.min(100, (data.now_hour_fraction / 24) * 100));
      needle.style.left = `${pct}%`;
    }

    const tbody = document.getElementById('outageTableBody');
    if(tbody){
      if(!data.periods || data.periods.length === 0){
        tbody.innerHTML = '<tr><td colspan="3" style="text-align:center;color:#4caf50;padding:16px">✅ No power outages scheduled</td></tr>';
      } else {
        tbody.innerHTML = data.periods.map(p => {
          let badgeHtml = '';
          if(p.status === 'active'){
            badgeHtml = '<span class="outage-badge active">🔴 Now</span>';
          } else if(p.status === 'upcoming'){
            badgeHtml = `<span class="outage-badge upcoming">⏳ In ${formatDelta(p.delta_min)}</span>`;
          } else {
            badgeHtml = '<span class="outage-badge passed">✓ Ended</span>';
          }
          return `
            <tr>
              <td style="font-family:monospace;font-weight:600;font-size:13px">${p.start_time} – ${p.end_time}</td>
              <td style="color:#aaa">${formatDelta(p.duration_min)}</td>
              <td>${badgeHtml}</td>
            </tr>
          `;
        }).join('');
      }
    }
  }catch(e){
    console.error('Outage load error:', e);
  }finally{
    outageLoading = false;
    if(btn) btn.disabled = false;
  }
}

/* ---------- BME280 charts (vanilla canvas, no external libs: works offline) ---------- */
let chartRangeH = 24;
let chartsLoading = false;
const chartState = {};
const CHART_IDS = ['chart-temp', 'chart-hum', 'chart-pres'];

function setChartRange(h){
  chartRangeH = h;
  document.querySelectorAll('#chart-ranges button').forEach(b=>{
    b.classList.toggle('active', Number(b.dataset.h) === h);
  });
  loadCharts();
}

function fmtChartX(ts, longRange){
  const d = new Date(ts * 1000);
  return longRange ? `${pad(d.getDate())}.${pad(d.getMonth()+1)}` : `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function fmtChartFull(ts){
  const d = new Date(ts * 1000);
  return `${pad(d.getDate())}.${pad(d.getMonth()+1)} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function drawChart(id, pts, opt, hover){
  const cv = document.getElementById(id);
  if(!cv) return;
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth, H = cv.clientHeight;
  if(!W || !H) return;
  cv.width = Math.round(W * dpr);
  cv.height = Math.round(H * dpr);
  const ctx = cv.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  chartState[id] = {pts, opt, W, H};

  ctx.font = '10px monospace';
  if(!pts.length){
    ctx.fillStyle = '#666';
    ctx.textAlign = 'center';
    ctx.fillText('No data', W / 2, H / 2);
    return;
  }

  const L = 42, R = 8, T = 8, B = 20;
  const pw = W - L - R, ph = H - T - B;
  let vmin = Math.min(...pts.map(p => p.v));
  let vmax = Math.max(...pts.map(p => p.v));
  if(vmax === vmin){
    vmax += 1; vmin -= 1;
  } else {
    const m = (vmax - vmin) * 0.1;
    vmin -= m; vmax += m;
  }
  const yOf = v => T + ph - (v - vmin) / (vmax - vmin) * ph;
  const t0 = pts[0].t;
  let t1 = pts[pts.length - 1].t;
  if(t1 === t0) t1 = t0 + 1;
  const n = pts.length;
  const xOf = p => L + (p.t - t0) / (t1 - t0) * pw;

  ctx.strokeStyle = '#262626';
  ctx.fillStyle = '#777';
  ctx.lineWidth = 1;
  ctx.textAlign = 'right';
  for(let i = 0; i <= 3; i++){
    const v = vmin + (vmax - vmin) * i / 3;
    const y = yOf(v);
    ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(W - R, y); ctx.stroke();
    ctx.fillText(v.toFixed(opt.dec), L - 4, y + 3);
  }

  ctx.textAlign = 'center';
  const xTicks = Math.max(2, Math.min(5, Math.floor(pw / 80)));
  for(let i = 0; i <= xTicks; i++){
    const idx = Math.round((n - 1) * i / xTicks);
    const p = pts[idx];
    ctx.fillText(fmtChartX(p.t, opt.longRange), Math.max(L + 12, Math.min(W - R - 12, xOf(p))), H - 6);
  }

  // Split into segments: a time gap bigger than opt.gap (e.g. Pi was off) breaks the line.
  const gap = opt.gap || Infinity;
  const segs = [];
  let cur = [pts[0]];
  for(let i = 1; i < n; i++){
    if(pts[i].t - pts[i - 1].t > gap){
      segs.push(cur);
      cur = [];
    }
    cur.push(pts[i]);
  }
  segs.push(cur);

  segs.forEach(seg => {
    if(seg.length === 1){
      // single point: draw a dot, otherwise the segment would be invisible
      ctx.beginPath();
      ctx.arc(xOf(seg[0]), yOf(seg[0].v), 2.5, 0, Math.PI * 2);
      ctx.fillStyle = opt.color;
      ctx.fill();
      return;
    }
    ctx.beginPath();
    seg.forEach((p, i) => {
      const x = xOf(p), y = yOf(p.v);
      if(i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = opt.color;
    ctx.lineWidth = 1.6;
    ctx.stroke();
    ctx.lineTo(xOf(seg[seg.length - 1]), T + ph);
    ctx.lineTo(xOf(seg[0]), T + ph);
    ctx.closePath();
    ctx.globalAlpha = 0.12;
    ctx.fillStyle = opt.color;
    ctx.fill();
    ctx.globalAlpha = 1;
  });

  if(hover != null && pts[hover]){
    const p = pts[hover];
    const x = xOf(p), y = yOf(p.v);
    ctx.strokeStyle = '#888';
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, T + ph); ctx.stroke();
    ctx.beginPath();
    ctx.arc(x, y, 4, 0, Math.PI * 2);
    ctx.fillStyle = opt.color;
    ctx.fill();
    ctx.strokeStyle = '#fff';
    ctx.stroke();
  }
}

function chartNearestIdx(id, clientX){
  const st = chartState[id];
  const cv = document.getElementById(id);
  if(!st || !st.pts.length) return null;
  const rect = cv.getBoundingClientRect();
  const x = clientX - rect.left;
  const L = 42, R = 8, pw = st.W - L - R;
  const n = st.pts.length;
  const t0 = st.pts[0].t;
  const t1 = st.pts[n - 1].t;
  if(t1 === t0) return 0;
  const t = t0 + (x - L) / pw * (t1 - t0);
  let best = 0, bd = Infinity;
  for(let i = 0; i < n; i++){
    const d = Math.abs(st.pts[i].t - t);
    if(d < bd){ bd = d; best = i; }
  }
  return best;
}

function initChartHover(){
  const tip = document.getElementById('chart-tip');
  CHART_IDS.forEach(id => {
    const cv = document.getElementById(id);
    if(!cv) return;
    const show = (clientX, clientY) => {
      const st = chartState[id];
      if(!st) return;
      const i = chartNearestIdx(id, clientX);
      if(i == null) return;
      drawChart(id, st.pts, st.opt, i);
      const p = st.pts[i];
      tip.textContent = `${fmtChartFull(p.t)}: ${p.v.toFixed(st.opt.dec)} ${st.opt.unit}`;
      tip.style.display = 'block';
      tip.style.left = Math.max(4, Math.min(window.innerWidth - tip.offsetWidth - 8, clientX + 12)) + 'px';
      tip.style.top = (clientY - 34) + 'px';
    };
    const hide = () => {
      const st = chartState[id];
      tip.style.display = 'none';
      if(st) drawChart(id, st.pts, st.opt, null);
    };
    cv.addEventListener('mousemove', e => show(e.clientX, e.clientY));
    cv.addEventListener('mouseleave', hide);
    cv.addEventListener('touchstart', e => { const t = e.touches[0]; show(t.clientX, t.clientY); }, {passive: true});
    cv.addEventListener('touchmove', e => { const t = e.touches[0]; show(t.clientX, t.clientY); }, {passive: true});
    cv.addEventListener('touchend', hide);
  });
}

function chartStats(pts, unit, dec){
  if(!pts.length) return 'no data';
  const vals = pts.map(p => p.v);
  const min = Math.min(...vals), max = Math.max(...vals);
  const avg = vals.reduce((a, b) => a + b, 0) / vals.length;
  const last = vals[vals.length - 1];
  return `now ${last.toFixed(dec)} • min ${min.toFixed(dec)} • avg ${avg.toFixed(dec)} • max ${max.toFixed(dec)} ${unit}`;
}

function redrawCharts(){
  Object.keys(chartState).forEach(id => {
    const st = chartState[id];
    drawChart(id, st.pts, st.opt, null);
  });
}

async function loadCharts(){
  if(document.body.classList.contains('bme-moved')) return;
  if(chartsLoading) return;
  chartsLoading = true;
  try{
    const bme = await fetch(`/api/db/bme280?hours=${chartRangeH}`).then(r => r.json());
    const longRange = chartRangeH > 48;
    const rows = (bme && bme.rows) || [];
    // a hole bigger than 3 sampling steps is drawn as a line break
    const gap = bme && bme.step_sec ? bme.step_sec * 3 : 0;
    const series = key => rows.filter(r => r[key] != null).map(r => ({t: r.ts, v: r[key]}));

    const temp = series('temperature'), hum = series('humidity'), pres = series('pressure');
    drawChart('chart-temp', temp, {color: '#ff7043', unit: '°C', dec: 1, longRange, gap});
    drawChart('chart-hum', hum, {color: '#29b6f6', unit: '%', dec: 1, longRange, gap});
    drawChart('chart-pres', pres, {color: '#ab47bc', unit: 'hPa', dec: 1, longRange, gap});
    document.getElementById('stats-temp').textContent = chartStats(temp, '°C', 1);
    document.getElementById('stats-hum').textContent = chartStats(hum, '%', 1);
    document.getElementById('stats-pres').textContent = chartStats(pres, 'hPa', 1);

    const upd = document.getElementById('chart-updated');
    if(upd){
      const b = bme && bme.bucket_sec ? ` • avg/${bme.bucket_sec >= 86400 ? '1d' : '1h'}` : '';
      upd.textContent = `${rows.length} points${b} • ${new Date().toLocaleTimeString('en-GB')}`;
    }
  }catch(e){
    console.error('Charts load error:', e);
  }finally{
    chartsLoading = false;
  }
}

/* ---------- Outage monthly infographic ---------- */
let omMonths = 12;
let omRequest = 0;
const MONTH_NAMES = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];

function setOmMonths(m){
  omMonths = m;
  document.querySelectorAll('#om-ranges button').forEach(b=>{
    b.classList.toggle('active', b.dataset.m === String(m));
    b.setAttribute('aria-pressed', String(b.dataset.m === String(m)));
  });
  loadOutageMonthly();
}

async function loadOutageMonthly(){
  const barsEl = document.getElementById('om-bars');
  const sumEl = document.getElementById('om-summary');
  const noteEl = document.getElementById('om-note');
  if(!barsEl) return;
  const request = ++omRequest;
  const daily = typeof omMonths === 'string';
  const url = daily
    ? `/api/db/outage?days=${parseInt(omMonths, 10)}&by_date=1`
    : `/api/db/outage_monthly?months=${omMonths}${omMonths === 3 ? '&calendar=1' : ''}`;
  try{
    const response = await fetch(url);
    if(!response.ok) throw new Error(`HTTP ${response.status}`);
    const j = await response.json();
    if(request !== omRequest) return;
    const rows = (j && j.rows) || [];
    if(!rows.length){
      barsEl.innerHTML = '';
      sumEl.innerHTML = '';
      noteEl.textContent = 'No outage history has been recorded yet.';
      return;
    }
    const items = rows.map(r => {
      const hours = r.outage_minutes / 60;
      if(daily){
        const [y, m, d] = r.date.split('-');
        return {label: `${d}.${m}`, full: `${d}.${m}.${y}`, hours, days: 1, dim: 1,
                partial: false, pct: hours / 24 * 100, perDay: hours};
      }
      const [y, m] = r.month.split('-').map(Number);
      const dim = new Date(y, m, 0).getDate();
      return {
        label: `${MONTH_NAMES[m - 1]} ${String(y).slice(2)}`,
        full: `${MONTH_NAMES[m - 1]} ${y}`,
        hours, days: r.days, dim,
        partial: r.days < dim,
        pct: r.days ? r.outage_minutes / (r.days * 1440) * 100 : 0,
        perDay: r.days ? hours / r.days : 0,
      };
    });
    const maxH = Math.max(...items.map(i => i.hours), 1);
    const worst = items.reduce((a, b) => (b.hours > a.hours ? b : a), items[0]);
    const best = items.reduce((a, b) => (b.hours < a.hours ? b : a), items[0]);
    const bestMinutes = Math.round(best.hours * 60);
    const bestDuration = `${Math.floor(bestMinutes / 60)} h ${bestMinutes % 60} min`;
    const totalH = items.reduce((a, i) => a + i.hours, 0);
    const totalD = items.reduce((a, i) => a + i.days, 0);
    const totalMin = totalH * 60;
    const pctAll = totalD ? totalMin / (totalD * 1440) * 100 : 0;

    sumEl.innerHTML = `
      <div class="outage-metric-card">
        <span class="stat-label">Total time without power</span>
        <span class="stat-val" style="font-size:15px;color:#ff5252">${totalH.toFixed(0)} h</span>
        <span class="stat-sub">${(totalH / 24).toFixed(1)} days across ${totalD} days of data</span>
      </div>
      <div class="outage-metric-card">
        <span class="stat-label">Daily average</span>
        <span class="stat-val" style="font-size:15px;color:#4fc3f7">${totalD ? (totalH / totalD).toFixed(1) : '0.0'} h</span>
        <span class="stat-sub">${pctAll.toFixed(1)}% of time without power</span>
      </div>
      <div class="outage-metric-card">
        <span class="stat-label">${daily ? 'Worst day' : 'Worst month'}</span>
        <span class="stat-val" style="font-size:15px;color:#ffa726">${worst.full}</span>
        <span class="stat-sub">${worst.hours.toFixed(0)} h${worst.partial ? ' (partial)' : ''}</span>
      </div>
      <div class="outage-metric-card">
        <span class="stat-label">${daily ? 'Best day' : 'Best month'}</span>
        <span class="stat-val" style="font-size:15px;color:#81c784">${best.full}</span>
        <span class="stat-sub">${bestDuration} without power${best.partial ? ' (partial)' : ''}</span>
      </div>`;

    barsEl.innerHTML = items.map(i => {
      const h = Math.max(3, Math.round(i.hours / maxH * 150));
      const cls = 'om-bar' + (i.partial ? ' partial' : '') + (i === worst ? ' worst' : '');
      const title = `${i.full}: ${i.hours.toFixed(1)} h without power • ${i.perDay.toFixed(1)} h/day • ${i.pct.toFixed(1)}% of time • data for ${i.days} of ${i.dim} days`;
      return `<div class="om-col" title="${title}">
        <span class="om-val">${daily ? Number(i.hours.toFixed(2)) : i.hours.toFixed(0)}</span>
        <div class="${cls}" style="height:${h}px"></div>
        <span class="om-label">${i.label}</span>
      </div>`;
    }).join('');

    const anyPartial = items.some(i => i.partial);
    noteEl.textContent = daily
      ? 'Scheduled outages for days with available data.'
      : anyPartial
      ? 'Striped bars mark months with incomplete data or months still in progress. Values represent scheduled outages.'
      : 'Values represent scheduled outages.';
  }catch(e){
    if(request !== omRequest) return;
    console.error('Monthly outage load error:', e);
    noteEl.textContent = 'Could not load statistics';
  }
}

const countryNames = new Intl.DisplayNames(['en-GB'], {type:'region'});
const countryNamesUk = new Intl.DisplayNames(['uk'], {type:'region'});
const countryRegions = __COUNTRY_REGIONS__;
const countryCodes = Object.values(countryRegions).flat();
const countryChoices = countryCodes.map(code => ({code, name:countryNames.of(code), ukrainian:countryNamesUk.of(code)}))
  .sort((a,b) => a.name.localeCompare(b.name,'en-GB'));
let visitedCountries = [];
let draftCountries = [];

function renderCountries(list, codes, editable){
  list.replaceChildren();
  for(const {code,name} of countryChoices.filter(country => codes.includes(country.code))){
    const item = document.createElement('li');
    const flag = String.fromCodePoint(...Array.from(code, letter => letter.charCodeAt(0) + 127397));
    item.textContent = flag + ' ' + name;
    if(editable){
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.textContent = '×';
      remove.setAttribute('aria-label', 'Remove ' + name);
      remove.onclick = () => {
        draftCountries = draftCountries.filter(country => country !== code);
        updateCountryPicker();
        document.getElementById('country-search').focus();
      };
      item.append(remove);
    }
    list.append(item);
  }
}

function updateCountryPicker(){
  const search = document.getElementById('country-search').value.trim().toLowerCase();
  const choice = document.getElementById('country-choice');
  choice.replaceChildren();
  for(const {code,name,ukrainian} of countryChoices){
    if(draftCountries.includes(code)) continue;
    if(![code,name,ukrainian].some(text => text.toLowerCase().includes(search))) continue;
    choice.add(new Option(name, code));
  }
  if(!choice.options.length) choice.add(new Option('No matches', ''));
  document.getElementById('country-add').disabled = !choice.value;
  renderCountries(document.getElementById('countries-draft'), draftCountries, true);
}

function addVisitedCountry(){
  const code = document.getElementById('country-choice').value;
  if(!code || draftCountries.includes(code)) return;
  draftCountries.push(code);
  const search = document.getElementById('country-search');
  search.value = '';
  updateCountryPicker();
  search.focus();
}

function showVisitedCountries(){
  const visited = new Set(visitedCountries);
  const regions = Object.entries(countryRegions).map(([name, codes]) => ({
    name, total: codes.length, visited: codes.filter(code => visited.has(code))
  }));
  const count = regions.reduce((total, region) => total + region.visited.length, 0);
  const regionCount = regions.filter(region => region.visited.length).length;
  document.getElementById('countries-count').textContent = count + ' of ' + countryCodes.length;
  document.getElementById('travel-region-count').textContent = regionCount + ' of ' + regions.length;
  document.getElementById('travel-world-share').textContent = (count / countryCodes.length).toLocaleString('en-GB', {
    style:'percent', maximumFractionDigits:1
  });
  const world = document.getElementById('travel-world-progress');
  world.max = countryCodes.length;
  world.value = count;

  const grid = document.getElementById('travel-regions');
  const openRegions = new Set(Array.from(grid.querySelectorAll('details[open]'), region => region.dataset.region));
  const firstRender = !grid.childElementCount;
  const mostVisited = regions.reduce((best, region) => region.visited.length > best.visited.length ? region : best, regions[0]);
  grid.replaceChildren(...regions.map(region => {
    const card = document.createElement('details');
    card.className = 'travel-region';
    card.dataset.region = region.name;
    card.open = openRegions.has(region.name) || (firstRender && region === mostVisited && region.visited.length > 0);
    const heading = document.createElement('summary');
    const stats = document.createElement('strong');
    stats.textContent = region.visited.length + ' of ' + region.total;
    heading.append(region.name + ' ', stats);
    const progress = document.createElement('progress');
    progress.className = 'travel-progress';
    progress.max = region.total;
    progress.value = region.visited.length;
    progress.setAttribute('aria-label', region.name + ': visited');
    heading.append(progress);
    card.append(heading);
    if(region.visited.length){
      const list = document.createElement('ul');
      list.className = 'country-list';
      renderCountries(list, region.visited, false);
      card.append(list);
    }else{
      const empty = document.createElement('p');
      empty.className = 'stat-sub';
      empty.textContent = 'No visited countries or territories yet.';
      card.append(empty);
    }
    return card;
  }));
}

const mediaLabels = {
  books: {file:'library.csv', total:'Read', queue:'Want to read', scale:5,
          years:'Books read by year', recent:'Recently read'},
  films: {file:'ratings.csv', total:'Films rated', queue:'Series rated', scale:10,
          years:'Film ratings by year', recent:'Recently rated films'}
};

function mediaElement(tag, text, className){
  const element = document.createElement(tag);
  element.textContent = text;
  if(className) element.className = className;
  return element;
}

function renderMedia(kind, summary){
  const el = document.getElementById('media-' + kind + '-content');
  const labels = mediaLabels[kind];
  el.replaceChildren();
  if(!summary){
    el.append(mediaElement('p', 'Upload ' + labels.file + ' or a ZIP export.', 'stat-sub'));
    return;
  }
  const stats = mediaElement('div', '', 'media-stats');
  for(const [value, label] of [
    [summary.count, labels.total], [summary.queue, labels.queue],
    [summary.average === null ? '—' : summary.average.toLocaleString('en-GB') + '/' + labels.scale, 'My average rating']
  ]){
    const stat = mediaElement('div', '', 'stat-box media-stat');
    stat.append(mediaElement('strong', value.toLocaleString('en-GB')), mediaElement('span', label, 'stat-sub'));
    stats.append(stat);
  }
  el.append(stats);
  const years = Object.keys(summary.years).map(Number).sort((a,b) => a-b);
  if(years.length){
    const last = years.at(-1);
    const first = Math.max(years[0], last - 6);
    const values = Array.from({length:last-first+1}, (_,i) => summary.years[first+i] || 0);
    const max = Math.max(...values);
    const chart = mediaElement('div', '', 'media-chart');
    values.forEach((count,index) => {
      const year = first + index;
      const bar = mediaElement('div', '', 'media-year');
      bar.title = year + ': ' + count;
      const fill = mediaElement('i', '');
      fill.style.height = (count / max * 100) + '%';
      bar.append(mediaElement('span', count), fill, mediaElement('span', year));
      chart.append(bar);
    });
    el.append(mediaElement('h4', labels.years, 'stat-sub'), chart);
  }
  if(summary.dated < summary.count){
    el.append(mediaElement('p', 'Undated: ' + (summary.count - summary.dated), 'stat-sub'));
  }
  if(summary.genres.length){
    const genres = mediaElement('div', '', 'media-genres');
    for(const [genre,count] of summary.genres) genres.append(mediaElement('span', genre + ' · ' + count));
    el.append(mediaElement('h4', 'Most-rated genres', 'stat-sub'), genres);
  }
  if(summary.recent.length){
    const recent = mediaElement('ul', '', 'media-recent');
    for(const [stamp,title] of summary.recent){
      const row = mediaElement('li', '');
      const time = mediaElement('time', stamp.split('-').reverse().join('.'));
      time.dateTime = stamp;
      row.append(mediaElement('span', title), time);
      recent.append(row);
    }
    el.append(mediaElement('h4', labels.recent, 'stat-sub'), recent);
  }
  const date = kyivDateTime.format(new Date(summary.imported*1000));
  el.append(mediaElement('p', 'Imported ' + date + ' · records in file: ' + summary.total, 'stat-sub'));
}

let mediaChange = 0;

async function loadMedia(){
  const version = mediaChange;
  try{
    const response = await fetch('/api/media');
    if(!response.ok) throw new Error();
    const data = await response.json();
    if(version !== mediaChange) return;
    for(const kind of Object.keys(mediaLabels)) renderMedia(kind, data[kind]);
  }catch{
    for(const kind of Object.keys(mediaLabels)){
      document.getElementById('media-' + kind + '-status').textContent = 'Could not load data.';
    }
  }
}

async function importMedia(kind, input){
  const file = input.files[0];
  input.value = '';
  if(!file) return;
  const status = document.getElementById('media-' + kind + '-status');
  const button = document.getElementById('media-' + kind + '-button');
  button.disabled = true;
  status.textContent = 'Importing…';
  try{
    const response = await fetch('/api/media/' + kind, {
      method:'POST', headers:{'Content-Type':'application/octet-stream'}, body:file
    });
    const data = await response.json();
    if(!response.ok) throw new Error(data.error);
    mediaChange++;
    renderMedia(kind, data);
    status.textContent = 'Updated.';
  }catch(error){
    status.textContent = error.message || 'Import failed.';
  }finally{
    button.disabled = false;
  }
}

function fillSettingsForm(c){
  document.getElementById('cfg-weather-lat').value = c.weather_lat ?? 51.520;
  document.getElementById('cfg-weather-lon').value = c.weather_lon ?? 30.744;
  document.getElementById('cfg-outage-target').value = c.outage_target ?? '';
  document.getElementById('cfg-service-start').value = c.service_start ?? '';
  document.getElementById('cfg-birthday').value = c.birthday ?? '';
  document.getElementById('country-search').value = '';
  draftCountries = [...(c.visited_countries || [])];
  updateCountryPicker();
}

function applySavedSettings(c){
  savedSettings = c;
  visitedCountries = c.visited_countries || [];
  fillSettingsForm(c);
  showVisitedCountries();
  updateDayCounters();
}

function openSettings(focusId='cfg-weather-lat'){
  const dialog = document.getElementById('settings-dialog');
  const status = document.getElementById('settings-status');
  status.textContent = savedSettings ? '' : 'Loading…';
  if(savedSettings) fillSettingsForm(savedSettings);
  else loadSettings();
  dialog.showModal();
  document.getElementById(focusId).focus();
}

async function loadSettings(){
  if(settingsLoading) return;
  settingsLoading = true;
  const status = document.getElementById('settings-status');
  try{
    const response = await fetch('/settings', {cache:'no-store'});
    if(!response.ok) throw new Error();
    applySavedSettings(await response.json());
    document.getElementById('settings-save').disabled = false;
    status.textContent = '';
  }catch{
    status.textContent = 'Could not load settings. Reopen this panel to retry.';
  }finally{
    settingsLoading = false;
  }
}

async function saveSettings(){
  const save = document.getElementById('settings-save');
  if(save.disabled) return;
  save.disabled = true;
  const status = document.getElementById('settings-status');
  status.textContent = 'Saving…';
  const params = new URLSearchParams({
    weather_lat: document.getElementById('cfg-weather-lat').value,
    weather_lon: document.getElementById('cfg-weather-lon').value,
    outage_target: document.getElementById('cfg-outage-target').value,
    service_start: document.getElementById('cfg-service-start').value,
    birthday: document.getElementById('cfg-birthday').value,
    visited_countries: draftCountries.join(',')
  });
  try{
    const response = await fetch('/settings/update?' + params);
    const result = await response.json();
    if(!response.ok || !result.ok){
      status.textContent = result.error || 'Could not save settings.';
      return;
    }
    applySavedSettings(result.config);
    document.getElementById('settings-dialog').close();
    loadOutage(true);
  }catch{
    status.textContent = 'Could not save settings.';
  }finally{
    save.disabled = false;
  }
}

async function sysReboot(){
  if(!confirm("Restart Raspberry Pi?")) return;
  try{
    await fetch('/sys/reboot');
    alert("Raspberry Pi is restarting...");
  }catch(e){}
}
async function sysShutdown(){
  if(!confirm("Shut down Raspberry Pi?\\n\\nTo start it again, reconnect power manually.")) return;
  try{
    await fetch('/sys/shutdown');
    alert("Raspberry Pi is shutting down...");
  }catch(e){}
}

async function pollHealth(){
  if(healthRequestInFlight) return;
  healthRequestInFlight = true;
  try{
    const r = await fetch('/health');
    if(!r.ok) throw new Error('HTTP ' + r.status);
    const h = await r.json();
    const bme = h.bme280 || {};
    const bmeStatus = document.getElementById('bme-status');
    const bmeTemp = document.getElementById('bme-temperature');
    const bmeHumidity = document.getElementById('bme-humidity');
    const bmePressure = document.getElementById('bme-pressure');
    const bmeSummary = document.getElementById('bme-summary');
    if(bme.available){
      if(bmeStatus){ bmeStatus.className = 'status-badge ok'; bmeStatus.textContent = '● Connected'; }
      if(bmeTemp) bmeTemp.textContent = `${bme.temperature} °C`;
      if(bmeHumidity) bmeHumidity.textContent = `${bme.humidity} %`;
      if(bmePressure) bmePressure.textContent = `${bme.pressure} hPa`;
      if(bmeSummary) bmeSummary.textContent = `Temperature: ${bme.temperature} °C | Humidity: ${bme.humidity} % | Pressure: ${bme.pressure} hPa`;
    }else{
      if(bmeStatus){ bmeStatus.className = 'status-badge bad'; bmeStatus.textContent = '⚠ Unavailable'; }
      if(bmeTemp) bmeTemp.textContent = '-';
      if(bmeHumidity) bmeHumidity.textContent = '-';
      if(bmePressure) bmePressure.textContent = '-';
      if(bmeSummary) bmeSummary.textContent = bme.error ? `BME280 error: ${bme.error}` : 'BME280 unavailable';
    }

    if (h.sys_stats) {
      const s = h.sys_stats;
      const cpuEl = document.getElementById('sys-cpu-temp');
      if(cpuEl){
        if(s.cpu_temp != null){
          cpuEl.textContent = `${s.cpu_temp} °C`;
          cpuEl.style.color = s.cpu_temp > 70 ? '#f44336' : (s.cpu_temp > 60 ? '#ffb300' : '#4caf50');
        } else {
          cpuEl.textContent = 'N/A';
        }
      }

      if(document.getElementById('sys-load')) document.getElementById('sys-load').textContent = s.load ? s.load.join(', ') : 'N/A';

      if(s.memory){
        if(document.getElementById('sys-ram')) document.getElementById('sys-ram').textContent = `${s.memory.used_mb} / ${s.memory.total_mb} MB`;
        if(document.getElementById('sys-ram-pct')) document.getElementById('sys-ram-pct').textContent = `${s.memory.percent}%`;
        const ramBar = document.getElementById('sys-ram-bar');
        if(ramBar){
          ramBar.style.width = `${s.memory.percent}%`;
          ramBar.style.background = s.memory.percent > 85 ? '#f44336' : '#4caf50';
        }
      }

      if(s.disk){
        if(document.getElementById('sys-disk')) document.getElementById('sys-disk').textContent = `${s.disk.used_gb} / ${s.disk.total_gb} GB`;
        if(document.getElementById('sys-disk-pct')) document.getElementById('sys-disk-pct').textContent = `${s.disk.percent}%`;
        const diskBar = document.getElementById('sys-disk-bar');
        if(diskBar){
          diskBar.style.width = `${s.disk.percent}%`;
          diskBar.style.background = s.disk.percent > 85 ? '#f44336' : '#4caf50';
        }
      }

      if(document.getElementById('sys-uptime-badge')) document.getElementById('sys-uptime-badge').textContent = `up: ${s.uptime || '-'}`;

      if(s.throttled){
        const tRaw = document.getElementById('sys-throttled-raw');
        const tVal = document.getElementById('sys-throttled-val');
        if(tRaw) tRaw.textContent = s.throttled.available ? (s.throttled.raw || '-') : 'N/A';
        if(tVal && s.throttled.available){
          if(s.throttled.ok){
            tVal.textContent = '✅ OK';
            tVal.style.color = '#4caf50';
          } else {
            const f = s.throttled.flags || {};
            const active = [];
            if(f.undervoltage_now)      active.push('⚡ undervoltage');
            if(f.throttled_now)         active.push('🔥 throttled');
            if(f.freq_capped_now)       active.push('📉 freq-capped');
            if(f.soft_temp_limit_now)   active.push('🌡 soft-temp-limit');
            if(f.undervoltage_occurred) active.push('⚡ uv-occurred');
            if(f.throttled_occurred)    active.push('🔥 thr-occurred');
            if(f.freq_capped_occurred)  active.push('📉 fc-occurred');
            if(f.soft_temp_limit_occurred) active.push('🌡 stl-occurred');
            tVal.textContent = active.length ? active.join(' · ') : s.throttled.raw;
            const hasNow = f.undervoltage_now || f.throttled_now || f.freq_capped_now || f.soft_temp_limit_now;
            tVal.style.color = hasNow ? '#f44336' : '#ffb300';
          }
        } else if(tVal && !s.throttled.available){
          tVal.textContent = s.throttled.error || 'N/A';
          tVal.style.color = '#888';
        }
      }

      if(s.gpio){
        updatePinoutState(s.gpio);
      }
    }
  }catch(e){
    const badge = document.getElementById('status-badge');
    if(badge){
      badge.className = 'status-badge bad';
      badge.textContent = 'NO CONNECTION';
    }
  } finally {
    healthRequestInFlight = false;
  }
}

/* 40-Pin Interactive Raspberry Pi Pinout Definition */
const PINOUT_DEFS = [
  // Pair 1: Pin 1 & Pin 2
  { pin: 1, name: "3v3 Power", sub: "3.3V DC", type: "pwr3", isPwr: true },
  { pin: 2, name: "5v Power", sub: "5V DC", type: "pwr5", isPwr: true },
  // Pair 2: Pin 3 & Pin 4
  { pin: 3, name: "GPIO 2", sub: "SDA / I2C1", type: "i2c", gpio: 2 },
  { pin: 4, name: "5v Power", sub: "5V DC", type: "pwr5", isPwr: true },
  // Pair 3: Pin 5 & Pin 6
  { pin: 5, name: "GPIO 3", sub: "SCL / I2C1", type: "i2c", gpio: 3 },
  { pin: 6, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  // Pair 4: Pin 7 & Pin 8
  { pin: 7, name: "GPIO 4", sub: "GPCLK0", type: "gpio", gpio: 4 },
  { pin: 8, name: "GPIO 14", sub: "TXD / UART", type: "uart", gpio: 14 },
  // Pair 5: Pin 9 & Pin 10
  { pin: 9, name: "Ground", sub: "0V GND • BME280 GND", type: "gnd", isGnd: true, device: "🌡️ BME280 GND" },
  { pin: 10, name: "GPIO 15", sub: "RXD / UART", type: "uart", gpio: 15 },
  // Pair 6: Pin 11 & Pin 12
  { pin: 11, name: "GPIO 17", sub: "General IO", type: "gpio", gpio: 17 },
  { pin: 12, name: "GPIO 18", sub: "PCM CLK / PWM0", type: "pcm", gpio: 18 },
  // Pair 7: Pin 13 & Pin 14
  { pin: 13, name: "GPIO 27", sub: "General IO", type: "gpio", gpio: 27 },
  { pin: 14, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  // Pair 8: Pin 15 & Pin 16
  { pin: 15, name: "GPIO 22", sub: "General IO", type: "gpio", gpio: 22 },
  { pin: 16, name: "GPIO 23", sub: "General IO", type: "gpio", gpio: 23 },
  // Pair 9: Pin 17 & Pin 18
  { pin: 17, name: "3v3 Power", sub: "3.3V DC • BME280 VCC", type: "pwr3", isPwr: true, device: "🌡️ BME280 VCC" },
  { pin: 18, name: "GPIO 24", sub: "General IO", type: "gpio", gpio: 24 },
  // Pair 10: Pin 19 & Pin 20
  { pin: 19, name: "GPIO 10", sub: "MOSI / SPI0 • BME280 SDA", type: "spi", gpio: 10, device: "🌡️ BME280 SDA" },
  { pin: 20, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  // Pair 11: Pin 21 & Pin 22
  { pin: 21, name: "GPIO 9", sub: "MISO / SPI0 • BME280 SDO", type: "spi", gpio: 9, device: "🌡️ BME280 SDO" },
  { pin: 22, name: "GPIO 25", sub: "General IO", type: "gpio", gpio: 25 },
  // Pair 12: Pin 23 & Pin 24
  { pin: 23, name: "GPIO 11", sub: "SCLK / SPI0 • BME280 SCL", type: "spi", gpio: 11, device: "🌡️ BME280 SCL" },
  { pin: 24, name: "GPIO 8", sub: "CE0 / SPI0 • BME280 CSB", type: "spi", gpio: 8, device: "🌡️ BME280 CSB" },
  // Pair 13: Pin 25 & Pin 26
  { pin: 25, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  { pin: 26, name: "GPIO 7", sub: "CE1 / SPI0", type: "spi", gpio: 7 },
  // Pair 14: Pin 27 & Pin 28
  { pin: 27, name: "GPIO 0", sub: "ID_SD (EEPROM)", type: "i2c", gpio: 0 },
  { pin: 28, name: "GPIO 1", sub: "ID_SC (EEPROM)", type: "i2c", gpio: 1 },
  // Pair 15: Pin 29 & Pin 30
  { pin: 29, name: "GPIO 5", sub: "General IO", type: "gpio", gpio: 5 },
  { pin: 30, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  // Pair 16: Pin 31 & Pin 32
  { pin: 31, name: "GPIO 6", sub: "General IO", type: "gpio", gpio: 6 },
  { pin: 32, name: "GPIO 12", sub: "PWM0", type: "pcm", gpio: 12 },
  // Pair 17: Pin 33 & Pin 34
  { pin: 33, name: "GPIO 13", sub: "PWM1", type: "pcm", gpio: 13 },
  { pin: 34, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  // Pair 18: Pin 35 & Pin 36
  { pin: 35, name: "GPIO 19", sub: "PCM FS / MISO", type: "pcm", gpio: 19 },
  { pin: 36, name: "GPIO 16", sub: "General IO", type: "gpio", gpio: 16 },
  // Pair 19: Pin 37 & Pin 38
  { pin: 37, name: "GPIO 26", sub: "General IO", type: "gpio", gpio: 26 },
  { pin: 38, name: "GPIO 20", sub: "PCM DIN / MOSI", type: "pcm", gpio: 20 },
  // Pair 20: Pin 39 & Pin 40
  { pin: 39, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  { pin: 40, name: "GPIO 21", sub: "PCM DOUT / SCLK", type: "pcm", gpio: 21 }
];

function renderPinoutUI(){
  const board = document.getElementById('pinout-board');
  if(!board) return;
  let html = '';
  for(let i = 0; i < PINOUT_DEFS.length; i += 2){
    const left = PINOUT_DEFS[i];
    const right = PINOUT_DEFS[i+1];
    const leftShape = left.pin === 1 ? 'rect' : '';

    html += `
      <div class="pin-row">
        <div class="pin-label left" id="pin-label-${left.pin}">
          <span class="pin-name">${left.name}</span>
          <span class="pin-sub">(${left.sub})</span>
          <span id="pin-tag-${left.pin}"></span>
        </div>
        <div class="pin-circle p-${left.type} ${leftShape}" id="pin-c-${left.pin}" onmouseover="showPinInfo(${left.pin})" onclick="showPinInfo(${left.pin})">
          <div class="pin-dot"></div>
        </div>
        <div class="pin-circle p-${right.type}" id="pin-c-${right.pin}" onmouseover="showPinInfo(${right.pin})" onclick="showPinInfo(${right.pin})">
          <div class="pin-dot"></div>
        </div>
        <div class="pin-label right" id="pin-label-${right.pin}">
          <span id="pin-tag-${right.pin}"></span>
          <span class="pin-name">${right.name}</span>
          <span class="pin-sub">(${right.sub})</span>
        </div>
      </div>
    `;
  }
  board.innerHTML = html;
}

function showPinInfo(pinNum){
  const def = PINOUT_DEFS.find(p => p.pin === pinNum);
  const infoEl = document.getElementById('pin-info-text');
  if(!def || !infoEl) return;
  let txt = `<b>Pin ${def.pin}</b>: ${def.name} (${def.sub})`;
  if(def.device) txt += ` • <span style="color:#ffeb3b">Connected: ${def.device}</span>`;
  if(def.gpio !== undefined && window.lastGpioState && window.lastGpioState[def.gpio]){
    const g = window.lastGpioState[def.gpio];
    txt += ` • Mode: <b>${g.mode.toUpperCase()}</b> • Level: <b>${g.level === 1 ? 'HIGH (1)' : 'LOW (0)'}</b>`;
  } else if(def.isPwr) {
    txt += ` • Power supply`;
  } else if(def.isGnd) {
    txt += ` • Ground (GND)`;
  }
  infoEl.innerHTML = txt;
}

if (document.body.classList.contains('bme-moved')) {
  PINOUT_DEFS.forEach(pin => {
    if (pin.device && pin.device.includes('BME280')) {
      delete pin.device;
      pin.sub = pin.sub.split(' • ')[0];
    }
  });
}

function updatePinoutState(gpioMap){
  window.lastGpioState = gpioMap;
  PINOUT_DEFS.forEach(def => {
    const tagEl = document.getElementById(`pin-tag-${def.pin}`);
    if(!tagEl) return;

    if(def.device){
      tagEl.className = 'pin-tag active-dev';
      tagEl.textContent = def.device;
      return;
    }

    if(def.gpio !== undefined && gpioMap[def.gpio]){
      const g = gpioMap[def.gpio];
      const lvl = g.level === 1 ? 'HI' : 'LO';
      tagEl.className = `pin-tag ${lvl.toLowerCase()}`;
      tagEl.textContent = `${g.mode.toUpperCase()}:${lvl}`;
    }
  });
}

renderPinoutUI();
initChartHover();
window.addEventListener('resize', redrawCharts);
setInterval(pollHealth, 1000);
pollHealth();
if (!document.body.classList.contains('bme-only')) {
  loadSettings();
  loadOutage();
  setInterval(loadOutage, 60000);
  setInterval(updateDayCounters, 60000);
}
loadCharts();
setInterval(() => {
  const tm = document.getElementById('tab-main');
  if(tm && tm.classList.contains('active')) loadCharts();
}, 60000);
</script>
</body></html>"""


buzzer_lock = threading.Lock()


def _play_buzzer_tone():
    try:
        from gpiozero import PWMOutputDevice, Device
        factory_name = type(Device.pin_factory).__name__ if Device.pin_factory else "None"
        print(f"[Buzzer] Pin factory: {factory_name}, UID: {os.getuid()}, frequency=2000")
        buzzer = PWMOutputDevice(18, frequency=2000, initial_value=0)
        try:
            for _ in range(4):
                buzzer.value = 0.5
                time.sleep(0.2)
                buzzer.value = 0
                time.sleep(0.15)
        finally:
            buzzer.close()
    except Exception as e:
        print(f"[Buzzer] Error playing tone: {e}")


def trigger_beep():
    def _worker():
        if not buzzer_lock.acquire(blocking=False):
            print("[Buzzer] Already playing, skipping duplicate trigger")
            return
        try:
            print("[Buzzer] Playing tone...")
            _play_buzzer_tone()
            print("[Buzzer] Tone finished")
        finally:
            buzzer_lock.release()

    threading.Thread(target=_worker, daemon=True).start()


FAVICON_FILES = {
    "/favicon-pi0-v3.ico": "favicon-pi0-v3.ico",
    "/favicon.ico": "favicon-pi0-v3.ico",
    "/favicon-pi0-v2.png": "favicon-pi0-v2.png",
    "/favicon.png": "favicon-pi0-v2.png",
}


class Handler(BaseHTTPRequestHandler):
    def do_HEAD(self):
        if urlparse(self.path).path in FAVICON_FILES and not BME_ONLY:
            self.do_GET()
        else:
            self.send_error(501)

    def log_message(self, *a):
        pass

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
        self._json(thermal_db.media_summaries()[kind])

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if BME_ONLY:
            if path == "/health":
                self._json({"bme280": get_bme280_reading()})
                return
            if path not in ("/", "/api/db/bme280"):
                self.send_error(404)
                return

        if path == "/api/media":
            self._json(thermal_db.media_summaries())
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

        if path == "/buzzer/beep":
            trigger_beep()
            self._json({"ok": True})
            return

        if path == "/":
            page = PAGE
            if BME_ONLY:
                page = page.replace("<body>", '<body class="bme-only">')
                page = page.replace("<title>Raspberry Pi Zero</title>", "<title>BME280 · Raspberry Pi 5</title>")
            elif not BME_ENABLED:
                page = page.replace("<body>", '<body class="bme-moved">')
            if not BME_ONLY:
                page = page.replace("</title>", '</title><link rel="icon" type="image/x-icon" sizes="16x16 32x32 48x48" href="/favicon-pi0-v3.ico"><link rel="apple-touch-icon" href="/favicon-pi0-v2.png">', 1)
            body = page.replace("__COUNTRY_REGIONS__", json.dumps(COUNTRY_REGIONS)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/settings":
            with config_lock:
                settings = config.copy()
            self._json(settings)
            return

        if path == "/settings/update":
            fields = parse_qs(parsed.query, keep_blank_values=True)
            birthday = fields.get("birthday", [None])[0]
            countries_raw = fields.get("visited_countries", [None])[0]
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
                if "weather_lat" in qs:
                    try:
                        value = float(qs["weather_lat"][0])
                        if math.isfinite(value) and -90.0 <= value <= 90.0:
                            config["weather_lat"] = value
                    except ValueError:
                        pass
                if "weather_lon" in qs:
                    try:
                        value = float(qs["weather_lon"][0])
                        if math.isfinite(value) and -180.0 <= value <= 180.0:
                            config["weather_lon"] = value
                    except ValueError:
                        pass
                if "outage_target" in fields:
                    config["outage_target"] = fields["outage_target"][0].strip()
                if "service_start" in fields:
                    raw = fields["service_start"][0].strip()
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
            return

        if path == "/outage":
            with config_lock:
                lat = config.get("weather_lat", 51.520)
                lon = config.get("weather_lon", 30.744)
                target = config.get("outage_target", "")
            force = qs.get("force", ["0"])[0] in ("1", "true")
            data = fetch_outage_data(lat, lon, target, force_refresh=force)
            self._json(data)
            return

        if path == "/sys/reboot":
            self._json({"ok": True, "message": "Rebooting Raspberry Pi..."})
            def _do_reboot():
                time.sleep(1)
                subprocess.run(["sudo", "shutdown", "-r", "now"])
            threading.Thread(target=_do_reboot, daemon=True).start()
            return

        if path == "/sys/shutdown":
            self._json({"ok": True, "message": "Shutting down Raspberry Pi..."})
            def _do_shutdown():
                time.sleep(1)
                subprocess.run(["sudo", "shutdown", "-h", "now"])
            threading.Thread(target=_do_shutdown, daemon=True).start()
            return

        if path == "/health":
            uptime = get_system_uptime()
            body = {"bme280": get_bme280_reading(), "uptime": uptime}
            body["sys_stats"] = {
                "cpu_temp": get_cpu_temp(),
                "memory": get_mem_usage(),
                "disk": get_disk_usage("/"),
                "load": get_load_avg(),
                "uptime": uptime,
                "throttled": get_throttled_status(),
                "gpio": get_gpio_status(),
            }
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
            rows = (thermal_db.query_outage_days(days) if qs.get("by_date") == ["1"]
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
    print(f"http://0.0.0.0:{PORT}/")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
