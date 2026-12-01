"""Dashboard history is retained across connections and pruned by age."""
import importlib.util
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

SCRIPT = (Path(__file__).resolve().parents[1]
          / "ansible/raspberry/roles/pi_dashboard/files/pi5_dashboard_history.py")
spec = importlib.util.spec_from_file_location("pi5_dashboard_history", SCRIPT)
history = importlib.util.module_from_spec(spec)
spec.loader.exec_module(history)


class DashboardHistoryTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        previous = history.DB_PATH
        self.addCleanup(setattr, history, "DB_PATH", previous)
        history.DB_PATH = Path(directory.name) / "monitoring.sqlite3"
        history.initialize()

    def test_samples_survive_initialization_and_expire_after_one_day(self):
        now = 100_000
        history.record_resources(now - history.RETENTION_SECONDS - 1, 10, 15)
        history.record_resources(now - 60, 18, 23)
        history.record_resources(now, 42, 25)
        history.initialize()
        self.assertEqual(history.recent_resources(now, history.RETENTION_SECONDS + 1),
                         [(now - 60, 18.0, 23.0), (now, 42.0, 25.0)])

    def test_outage_keeps_first_failure_and_records_recovery(self):
        service = "http://service.local"
        down = {service: {"available": False}}
        up = {service: {"available": True}}
        first_failure = 1000
        self.assertEqual(history.record_checks(down, first_failure), {service: first_failure})
        history.initialize()
        next_check = first_failure + history.RETENTION_SECONDS + 1
        self.assertEqual(history.record_checks(down, next_check), {service: first_failure})
        self.assertEqual(history.record_checks(up, next_check + 60), {})
        self.assertEqual(history.recent_incidents(next_check + 60), [{
            "href": service, "started_at": first_failure, "ended_at": next_check + 60,
        }])
        history.record_checks(up, next_check + 61 + history.RETENTION_SECONDS)
        self.assertEqual(history.recent_incidents(next_check + 61 + history.RETENTION_SECONDS), [])

    def test_hourly_history_aggregates_checks_and_retains_incidents_for_thirty_days(self):
        href = "http://service.local"
        now = 40 * history.RETENTION_SECONDS
        history.record_checks({href: {"available": False}}, now - 50)
        history.record_checks({href: {"available": True, "latency_ms": 12}}, now - 25)
        history.record_checks({href: {"available": True, "latency_ms": 12}}, now - 25)
        history.record_checks({href: {"available": True, "latency_ms": 20}}, now - 10)
        history.initialize()
        self.assertEqual(history.service_history(now, 7)["hours"],
                         [(href, now // 3600 - 1, 3, 2, 32, 2)])
        self.assertEqual(history.service_history(now, 7)["incidents"], [(href, 1, 25)])
        self.assertEqual(history.service_history(now + 8 * history.RETENTION_SECONDS, 7)["hours"], [])
        self.assertEqual(history.service_history(now + 8 * history.RETENTION_SECONDS, 30)["incidents"],
                         [(href, 1, 25)])
        expiry = now + history.SERVICE_RETENTION_SECONDS + history.RETENTION_SECONDS
        history.record_checks({}, expiry)
        self.assertEqual(history.service_history(expiry, 30)["incidents"], [])
        history.writable()

    def test_temperature_migrates_a_database_without_losing_old_samples(self):
        with closing(sqlite3.connect(history.DB_PATH)) as db, db:
            db.execute("ALTER TABLE resource_samples DROP COLUMN cpu_temp")
            db.execute("INSERT INTO resource_samples VALUES (100, 20, 30)")
        history.initialize()
        history.initialize()
        history.record_resources(110, 40, 50, cpu_temp=55.6)
        self.assertEqual(history.recent_resources(120, include_temperature=True),
                         [(100, 20.0, 30.0, None), (110, 40.0, 50.0, 55.6)])
