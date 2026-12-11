"""Page and control routes respect the configured hardware profile."""
import importlib.util
import json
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
            self.assertIn('Pi 5 · Component side view', page)
            self.assertIn('Odd (1–39): closer to board center', page)
            self.assertIn('Even (2–40): closer to board edge', page)
            self.assertIn('← Board center', page)
            self.assertIn('Board edge →', page)
            self.assertIn('id="oled-marquee-text"', page)
            self.assertIn('Scroll text', page)
            self.assertIn('Outage countdown', page)
            self.assertNotIn('Show test image', page)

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


    def test_host_poll_only_records_each_resource_sample_once(self):
        resources = {"resources": {"updated_at": 101, "cpu_percent": 2, "ram": {"used": 5, "total": 10}}, "stale": False}
        with patch.multiple(DASHBOARD, HISTORY_ENABLED=True, host_resources={}), \
             patch.object(DASHBOARD, "host_request", return_value=resources) as request, \
             patch.object(DASHBOARD.history, "record_resources") as samples, \
             patch.object(DASHBOARD.time, "sleep", side_effect=[None, InterruptedError]):
            with self.assertRaises(InterruptedError):
                DASHBOARD.refresh_host_resources()
            self.assertEqual([call.args for call in request.call_args_list], [("GET", "/resources")] * 2)
            samples.assert_called_once_with(101, 2, 50)

    def test_oled_countdown_default_and_schedule_states(self):
        self.assertEqual(DASHBOARD.oled_mode, "countdown")
        lines = DASHBOARD.oled_countdown_lines
        schedule = ("upcoming", 4661, 10)
        with patch.object(DASHBOARD.time, "localtime", side_effect=[
            (2026, 12, 11, 18, 31, 0, 4, 345, 0),
            (2026, 12, 11, 17, 29, 59, 4, 345, 0),
        ]):
            self.assertEqual(lines(schedule, 1000, 12), ("Початок 18:31", "01:02"))
        with patch.object(DASHBOARD.time, "localtime", side_effect=[
            (2026, 12, 12, 0, 0, 0, 5, 346, 0),
            (2026, 12, 11, 23, 59, 59, 4, 345, 0),
        ]):
            self.assertEqual(lines(schedule, 4660, 12), ("Завтра 00:00", "00:01"))
        self.assertEqual(lines(schedule, 4661, 12), ("Чекаємо на графік", None))
        self.assertEqual(lines(schedule, 1000, 161), ("Графік недоступний", None))
        self.assertEqual(lines(("active", None, 10), 1000, 12), ("Немає в графіку", None))
        self.assertEqual(lines(("none", None, 10), 1000, 12), ("Немає в графіку", None))
        with patch.multiple(DASHBOARD, oled_mode="countdown", oled_ready=False), \
             patch.object(DASHBOARD, "write_oled") as write:
            DASHBOARD.refresh_oled_status()
            write.assert_called_once_with("countdown", initialize=True)

    def test_oled_terminal_digits_fit_between_header_and_footer(self):
        glyphs = set()
        for digit in range(10):
            draw = Mock()
            DASHBOARD.draw_oled_timer_digits(draw, f"{digit}{digit}:{digit}{digit}")
            segments = tuple(tuple(p.args[0]) for p in draw.polygon.call_args_list)
            self.assertTrue(segments)
            self.assertTrue(all(26 <= x <= 102 and 19 <= y <= 45
                                for polygon in segments for x, y in polygon))
            self.assertEqual([p.args[0] for p in draw.rectangle.call_args_list],
                             [(63, 27, 64, 29), (63, 35, 64, 37)])
            glyphs.add(segments)
        self.assertEqual(len(glyphs), 10)

    def test_oled_schedule_updates_do_not_interrupt_manual_modes(self):
        from io import BytesIO
        from email.message import Message

        def post_schedule(payload, ip="127.0.0.1"):
            body = json.dumps(payload).encode()
            req = Mock(path="/api/oled/schedule", client_address=(ip, 1234))
            req.headers = Message()
            req.headers["Content-Type"] = "application/json"
            req.headers["Content-Length"] = str(len(body))
            req.rfile = BytesIO(body)
            DASHBOARD.DashboardHandler.do_POST(req)
            return req._json.call_args

        valid = {"state": "upcoming", "start": 2000}
        with patch.multiple(DASHBOARD, PI5_HARDWARE=True, oled_mode="clear", oled_schedule=None), \
             patch.object(DASHBOARD.time, "time", return_value=1000), \
             patch.object(DASHBOARD.time, "monotonic", return_value=15):
            self.assertEqual(post_schedule(valid, "192.0.2.2").kwargs["status"], 403)
            self.assertEqual(post_schedule({"state": "upcoming", "start": True}).kwargs["status"], 400)
            self.assertIsNone(DASHBOARD.oled_schedule)
            self.assertEqual(post_schedule(valid).args[0], {"ok": True})
            self.assertEqual(DASHBOARD.oled_schedule, ("upcoming", 2000, 15))
            self.assertEqual(DASHBOARD.oled_mode, "clear")

    def test_oled_marquee_validates_text_and_updates_mode(self):
        from io import BytesIO
        from email.message import Message

        def post_oled(body):
            req = Mock(path="/api/oled", command="POST")
            req.headers = Message()
            req.headers["Content-Type"] = "application/json"
            req.headers["Content-Length"] = str(len(body))
            req.rfile = BytesIO(body)
            DASHBOARD.DashboardHandler.do_POST(req)
            return req._json.call_args

        with patch.multiple(DASHBOARD, SENSORS=True, PI5_HARDWARE=True, oled_mode="clear", oled_marquee_text=""):
            empty = post_oled(b'{"mode":"marquee","text":"   "}')
            self.assertEqual(empty.kwargs["status"], 400)
            self.assertIn("Enter text to scroll", empty.args[0]["error"])

            with patch.object(DASHBOARD, "write_oled") as write:
                ok = post_oled(b'{"mode":"marquee","text":"  Hello   Pi 5  "}')
                self.assertEqual(ok.args[0], {"ok": True})
                write.assert_called_once_with("marquee", text="Hello Pi 5")
                self.assertEqual(DASHBOARD.oled_mode, "marquee")
                self.assertEqual(DASHBOARD.oled_marquee_text, "Hello Pi 5")

                text = "Ї" * 200
                encoded = json.dumps({"mode": "marquee", "text": text}).encode()
                self.assertGreater(len(encoded), 1024)
                self.assertEqual(post_oled(encoded).args[0], {"ok": True})
                self.assertEqual(DASHBOARD.oled_marquee_text, text)
                too_long = json.dumps({"mode": "marquee", "text": text + "ї"}).encode()
                self.assertEqual(post_oled(too_long).kwargs["status"], 400)

                cleared = post_oled(b'{"mode":"clear"}')
                self.assertEqual(cleared.args[0], {"ok": True})
                self.assertEqual(DASHBOARD.oled_mode, "clear")
                self.assertEqual(DASHBOARD.oled_marquee_text, "")


class DockerMetrics(unittest.TestCase):
    def test_proxy_accepts_only_list_and_one_shot_stats_paths(self):
        from docker_metrics import LIST, STATS
        from docker_metrics_proxy import allowed_path

        stats = STATS.format(id="a" * 64)
        for path in (LIST, stats):
            self.assertTrue(allowed_path(path))
        for path in ("/containers/a/json", "/info", LIST + "&filter=x", stats + "&stream=true",
                     "/containers/../../stats?stream=false&one-shot=true"):
            self.assertFalse(allowed_path(path))

    def test_cpu_memory_and_network_stats(self):
        from docker_metrics import usage_stats

        usage, counters = usage_stats({
            "cpu_stats": {"cpu_usage": {"total_usage": 150}, "system_cpu_usage": 500, "online_cpus": 4},
            "memory_stats": {"usage": 3 * 1024 ** 2, "stats": {"inactive_file": 1024 ** 2}},
            "networks": {"eth0": {"rx_bytes": 1024 ** 2, "tx_bytes": 2 * 1024 ** 2}},
        }, (100, 300))
        self.assertEqual(counters, (150, 500))
        self.assertEqual(usage, {"cpu": "100.00%", "memory": "2.0 MiB", "rx": "1.00 MiB", "tx": "2.00 MiB"})
