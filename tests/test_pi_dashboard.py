"""Page and control routes respect the configured hardware profile."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[1] / "ansible/raspberry/roles/pi_dashboard/files/pi5_dashboard.py"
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
