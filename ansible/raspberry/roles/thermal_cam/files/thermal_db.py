from contextlib import contextmanager
from datetime import timedelta
import json
import os
import sqlite3
import threading
import time

class ThermalDB:
    """Thread-safe SQLite wrapper для збереження даних телеметрії та відключень."""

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
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS host_samples (
                        minute INTEGER PRIMARY KEY,
                        cpu REAL,
                        ram REAL,
                        temperature REAL
                    )
                """)
                conn.commit()

    def record_host_sample(self, minute, cpu, ram, temperature):
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO host_samples VALUES (?, ?, ?, ?)",
                (minute, cpu, ram, temperature),
            )
            conn.execute("DELETE FROM host_samples WHERE minute < ?", (minute - 59,))

    def host_history(self, minute):
        with self._lock, self._connect() as conn:
            return conn.execute(
                "SELECT minute, cpu, ram, temperature FROM host_samples "
                "WHERE minute BETWEEN ? AND ? ORDER BY minute",
                (minute - 59, minute),
            ).fetchall()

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

    def query_outage_days(self, days, today):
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
