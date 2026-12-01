"""Page and control routes respect the configured hardware profile."""
import importlib.util
from pathlib import Path
import unittest
import sys
import socket
import ssl
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[1] / "ansible/raspberry/roles/pi_dashboard/files/pi5_dashboard.py"
sys.path.insert(0, str(SCRIPT.parent))
from dashboard_config import read_groups
from service_checks import check_service, check_targets, stamp_checks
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
        pool.map.return_value = [("https://example.net/", {"available": False, "failure_threshold": 1})]
        checks = check_targets(groups, pool)
        self.assertEqual(dict(pool.map.call_args.args[1]), {
            "https://example.com/": ("https://example.com/", {}),
            "https://example.net/": ("http://localhost:8081/health", {}),
        })
        result = stamp_checks(checks, {"https://example.net/": {"unavailable_since": 10}}, 20)
        self.assertEqual(result["https://example.net/"]["unavailable_since"], 10)

    def test_http_error_kinds_and_expected_status(self):
        href = "https://example.com/"
        with patch("service_checks.HTTPSConnection") as connection:
            request = connection.return_value.request
            for error, failure in [(socket.gaierror(), "dns"), (TimeoutError(), "timeout"), (ssl.SSLError(), "tls")]:
                request.side_effect = error
                _, check = check_service((href, (href, {"timeoutSeconds": 2})))
                self.assertEqual(check["failure"], failure)
                self.assertFalse(check["available"])
                connection.assert_called_with("example.com", None, timeout=2)
            request.side_effect = None
            connection.return_value.getresponse.return_value.status = 403
            self.assertTrue(check_service((href, (href, {})))[1]["available"])
            self.assertEqual(check_service((href, (href, {"expectedStatuses": [200]})))[1]["failure"], "http")

    def test_outage_waits_for_threshold_and_recovers_on_success(self):
        result = {"available": False, "failure_threshold": 2}
        first = stamp_checks({"site": result}, {}, 10)
        self.assertTrue(first["site"]["available"])
        self.assertIsNone(first["site"]["unavailable_since"])
        second = stamp_checks({"site": result}, first, 55)
        self.assertFalse(second["site"]["available"])
        self.assertEqual(second["site"]["unavailable_since"], 10)
        recovery = stamp_checks({"site": {**result, "available": True}}, second, 100)
        self.assertTrue(recovery["site"]["available"])
        self.assertEqual(recovery["site"]["failures"], 0)

    def test_invalid_monitor_reports_group_card_and_field(self):
        with self.assertRaisesRegex(ValueError, r"services.*Tools.*Example.*siteMonitor.failureThreshold"):
            read_groups({"Tools": [{"name": "Example", "url": "https://example.com/", "siteMonitor": {"failureThreshold": True}}]})


    def test_host_poll_does_not_count_same_http_sample_twice(self):
        payload = {"checks": {"site": {"available": False, "failure_threshold": 2}}, "sampled_at": 100.5}
        resources = {"resources": {"updated_at": 101, "cpu_percent": 2, "ram": {"used": 5, "total": 10}}, "stale": False}

        def request(method, path):
            return payload if path == "/checks" else resources

        with patch.multiple(DASHBOARD, HISTORY_ENABLED=True, service_checks={}, host_resources={}), \
             patch.object(DASHBOARD, "host_request", side_effect=request), \
             patch.object(DASHBOARD.history, "record_checks") as incidents, \
             patch.object(DASHBOARD.history, "record_resources") as samples, \
             patch.object(DASHBOARD.time, "sleep", side_effect=[None, InterruptedError]):
            with self.assertRaises(InterruptedError):
                DASHBOARD.refresh_host_monitoring({})
            self.assertTrue(DASHBOARD.service_checks["site"]["available"])
            self.assertEqual(DASHBOARD.service_checks["site"]["failures"], 1)
            incidents.assert_called_once()
            samples.assert_called_once_with(101, 2, 50)
