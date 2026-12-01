"""Persistent host samples and service outages for the Raspberry Pi dashboard."""
import os
import sqlite3
from contextlib import closing
from pathlib import Path

DB_PATH = Path(os.environ.get("DASHBOARD_STATE_DIR") or os.environ.get("STATE_DIRECTORY", "/var/lib/pi5-dashboard-host")) / "monitoring.sqlite3"
RETENTION_SECONDS = 24 * 3600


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
            CREATE UNIQUE INDEX IF NOT EXISTS open_service_incident
                ON service_incidents (href) WHERE ended_at IS NULL;
        """)


def record_resources(sampled_at, cpu_percent, ram_percent):
    with closing(sqlite3.connect(DB_PATH)) as conn, conn:
        conn.execute("INSERT OR REPLACE INTO resource_samples VALUES (?, ?, ?)",
                     (sampled_at, cpu_percent, ram_percent))
        conn.execute("DELETE FROM resource_samples WHERE sampled_at < ?",
                     (sampled_at - RETENTION_SECONDS,))


def recent_resources(now, seconds=3600):
    with closing(sqlite3.connect(DB_PATH)) as conn:
        return conn.execute(
            "SELECT sampled_at, cpu_percent, ram_percent FROM resource_samples "
            "WHERE sampled_at BETWEEN ? AND ? ORDER BY sampled_at",
            (now - seconds, now),
        ).fetchall()


def record_checks(results, checked_at):
    with closing(sqlite3.connect(DB_PATH)) as conn, conn:
        for href, result in results.items():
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
                     (checked_at - RETENTION_SECONDS,))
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
