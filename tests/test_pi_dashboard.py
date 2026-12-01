"""Page and control routes respect the configured hardware profile."""
import importlib.util
from pathlib import Path
import unittest
import sys
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[1] / "ansible/raspberry/roles/pi_dashboard/files/pi5_dashboard.py"
sys.path.insert(0, str(SCRIPT.parent))
from dashboard_config import read_groups
from service_checks import check_targets, stamp_checks
SPEC = importlib.util.spec_from_file_location("pi_dashboard", SCRIPT)
DASHBOARD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DASHBOARD)


class DashboardProfiles(unittest.TestCase):
    def test_services_only_hides_tab_and_rejects_hardware_routes(self):
        with patch.multiple(DASHBOARD, SENSORS=False, PI5_HARDWARE=False, TITLE="Pi <4>"):
            home = Mock(path="/", command="GET")
            DASHBOARD.DashboardHandler.do_GET(home)
            page = home.wfile.write.call_args.args[0].decode()
            self.assertIn("<title>Pi &lt;4&gt;</title>", page)
            self.assertNotIn('href="/sensors"', page)
            sensors = Mock(path="/sensors")
            DASHBOARD.DashboardHandler.do_GET(sensors)
            sensors.send_error.assert_called_once_with(404)
            fan = Mock(path="/api/fan")
            DASHBOARD.DashboardHandler.do_POST(fan)
            self.assertEqual(fan._json.call_args.kwargs["status"], 404)

    def test_hardware_profile_shows_sensors_tab(self):
        with patch.multiple(DASHBOARD, SENSORS=True, PI5_HARDWARE=True):
            sensors = Mock(path="/sensors", command="GET")
            DASHBOARD.DashboardHandler.do_GET(sensors)
            page = sensors.wfile.write.call_args.args[0].decode()
            self.assertIn('<a href="/sensors" aria-current="page">Sensors & Pins</a>', page)

    def test_standalone_services_and_health_work_without_helper(self):
        with patch.object(DASHBOARD, "HOST_SOCKET", None):
            request = Mock(path="/api/health")
            DASHBOARD.DashboardHandler.do_GET(request)
            request._json.assert_called_once_with({"ok": True})
            request = Mock(path="/api/services")
            DASHBOARD.DashboardHandler.do_GET(request)
            payload = request._json.call_args.args[0]
            self.assertFalse(payload["host_monitoring"])
            self.assertFalse(payload["discover_containers"])
            self.assertTrue(payload["groups"])
            self.assertTrue(payload["bookmarks"])

    def test_config_rejects_non_web_urls(self):
        with self.assertRaisesRegex(ValueError, "absolute HTTP"):
            read_groups(
                {"Tools": [{"name": "Example", "url": "file:///tmp/example"}]}
            )


    def test_http_probes_use_overrides_and_skip_disabled_cards(self):
        groups = read_groups({"Tools": [
            {"name": "Default", "url": "https://example.com/"},
            {"name": "Override", "url": "https://example.net/", "siteMonitor": "http://localhost:8081/health"},
            {"name": "Disabled", "url": "https://example.org/", "siteMonitor": False},
        ]})
        pool = Mock()
        pool.map.return_value = [("https://example.net/", {"available": False})]
        checks = check_targets(groups, pool)
        self.assertEqual(dict(pool.map.call_args.args[1]), {
            "https://example.com/": "https://example.com/",
            "https://example.net/": "http://localhost:8081/health",
        })
        self.assertEqual(stamp_checks(checks, {"https://example.net/": 10}, 20)["https://example.net/"], {
            "available": False, "updated_at": 20, "unavailable_since": 10,
        })
