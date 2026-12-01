"""Persistent host samples and service outages for the Raspberry Pi dashboard."""
import os
import sqlite3
from contextlib import closing
from pathlib import Path

DB_PATH = Path(os.environ.get("DASHBOARD_STATE_DIR") or os.environ.get("STATE_DIRECTORY", "/var/lib/pi5-dashboard-host")) / "monitoring.sqlite3"
RETENTION_SECONDS = 24 * 3600
SERVICE_RETENTION_SECONDS = 30 * RETENTION_SECONDS


def initialize():
    with closing(sqlite3.connect(DB_PATH)) as conn, conn:
        conn.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS resource_samples (
                sampled_at INTEGER PRIMARY KEY,
                cpu_percent REAL,
                ram_percent REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS service_incidents (
                id INTEGER PRIMARY KEY,
                href TEXT NOT NULL,
                started_at INTEGER NOT NULL,
                ended_at INTEGER
            );
            CREATE TABLE IF NOT EXISTS service_hours (
                hour INTEGER NOT NULL,
                href TEXT NOT NULL,
                checks INTEGER NOT NULL,
                available INTEGER NOT NULL,
                latency_sum INTEGER NOT NULL,
                latency_count INTEGER NOT NULL,
                sampled_at INTEGER NOT NULL,
                PRIMARY KEY (hour, href)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS open_service_incident
                ON service_incidents (href) WHERE ended_at IS NULL;
        """)
        if "cpu_temp" not in {row[1] for row in conn.execute("PRAGMA table_info(resource_samples)")}:
            conn.execute("ALTER TABLE resource_samples ADD COLUMN cpu_temp REAL")


def record_resources(sampled_at, cpu_percent, ram_percent, *, cpu_temp=None):
    with closing(sqlite3.connect(DB_PATH)) as conn, conn:
        conn.execute("INSERT OR REPLACE INTO resource_samples (sampled_at, cpu_percent, ram_percent, cpu_temp) VALUES (?, ?, ?, ?)",
                     (sampled_at, cpu_percent, ram_percent, cpu_temp))
        conn.execute("DELETE FROM resource_samples WHERE sampled_at < ?",
                     (sampled_at - RETENTION_SECONDS,))


def recent_resources(now, seconds=3600, *, include_temperature=False):
    temperature = ", cpu_temp" if include_temperature else ""
    with closing(sqlite3.connect(DB_PATH)) as conn:
        return conn.execute(
            f"SELECT sampled_at, cpu_percent, ram_percent{temperature} FROM resource_samples "
            "WHERE sampled_at BETWEEN ? AND ? ORDER BY sampled_at",
            (now - seconds, now),
        ).fetchall()


def record_checks(results, checked_at):
    with closing(sqlite3.connect(DB_PATH)) as conn, conn:
        for href, result in results.items():
            latency = result.get("latency_ms")
            conn.execute("""
                INSERT INTO service_hours VALUES (?, ?, 1, ?, ?, ?, ?)
                ON CONFLICT (hour, href) DO UPDATE SET
                    checks = checks + 1,
                    available = available + excluded.available,
                    latency_sum = latency_sum + excluded.latency_sum,
                    latency_count = latency_count + excluded.latency_count,
                    sampled_at = excluded.sampled_at
                WHERE excluded.sampled_at > service_hours.sampled_at
                """, (checked_at // 3600, href, int(result["available"]),
                      latency or 0, int(latency is not None), checked_at))
            if result["available"]:
                conn.execute(
                    "UPDATE service_incidents SET ended_at = ? "
                    "WHERE href = ? AND ended_at IS NULL AND started_at <= ?",
                    (checked_at, href, checked_at),
                )
            else:
                conn.execute("INSERT OR IGNORE INTO service_incidents (href, started_at) VALUES (?, ?)",
                             (href, result.get("unavailable_since") or checked_at))
        conn.execute("DELETE FROM service_incidents WHERE ended_at < ?",
                     (checked_at - SERVICE_RETENTION_SECONDS,))
        conn.execute("DELETE FROM service_hours WHERE hour < ?",
                     ((checked_at - SERVICE_RETENTION_SECONDS) // 3600,))
        return dict(conn.execute("SELECT href, started_at FROM service_incidents WHERE ended_at IS NULL"))


def open_checks():
    with closing(sqlite3.connect(DB_PATH)) as conn:
        return {
            href: {"unavailable_since": started}
            for href, started in conn.execute("SELECT href, started_at FROM service_incidents WHERE ended_at IS NULL")
        }


def recent_incidents(now):
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT href, started_at, ended_at FROM service_incidents "
            "WHERE started_at <= ? AND (ended_at IS NULL OR ended_at >= ?) "
            "ORDER BY ended_at IS NULL DESC, COALESCE(ended_at, started_at) DESC LIMIT 20",
            (now, now - RETENTION_SECONDS),
        ).fetchall()
        return [dict(row) for row in rows]


def service_history(now, days):
    # Use the same UTC-hour boundaries for the rollups and incident counts.
    first_hour = now // 3600 - days * 24 + 1
    start = first_hour * 3600
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute("BEGIN")
        hours = conn.execute("""
            SELECT href, hour, checks, available, latency_sum, latency_count
            FROM service_hours WHERE hour BETWEEN ? AND ? ORDER BY hour
            """, (first_hour, now // 3600)).fetchall()
        incidents = conn.execute("""
            SELECT href, COUNT(*), SUM(MIN(COALESCE(ended_at, ?), ?) - MAX(started_at, ?))
            FROM service_incidents WHERE started_at <= ? AND (ended_at IS NULL OR ended_at > ?)
            GROUP BY href
            """, (now, now, start, now, start)).fetchall()
    return {"start": start, "end": now, "hours": hours, "incidents": incidents}


def writable():
    with closing(sqlite3.connect(DB_PATH, timeout=1)) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(f"PRAGMA user_version = {version}")
        conn.rollback()
