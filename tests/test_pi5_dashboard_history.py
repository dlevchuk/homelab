"""Dashboard history is retained across connections and pruned by age."""
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

SCRIPT = (Path(__file__).resolve().parents[1]
          / "ansible/raspberry/roles/pi5_dashboard/files/pi5_dashboard_history.py")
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
