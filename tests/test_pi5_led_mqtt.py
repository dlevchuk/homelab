import importlib.util
from pathlib import Path
import unittest
from unittest.mock import call, patch

SCRIPT = Path(__file__).resolve().parents[1] / "ansible/raspberry/roles/pi5_dashboard/files/pi5_led_mqtt.py"
spec = importlib.util.spec_from_file_location("pi5_led_mqtt", SCRIPT)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class Pi5LedMqttTests(unittest.TestCase):
    def setUp(self):
        self.current = {"led_mode": "off", "led_color": [0, 0, 0],
                        "led_brightness": 100, "led_error": None}

    def test_state_comes_from_dashboard(self):
        self.assertEqual(bridge.led_state(self.current)["state"], "OFF")
        self.current["led_mode"] = "rainbow"
        self.assertEqual(bridge.led_state(self.current)["effect"], "Rainbow")
        self.current["led_error"] = "SPI unavailable"
        self.assertIsNone(bridge.led_state(self.current))

    def test_rgb_command_and_default_on(self):
        with patch.object(bridge, "dashboard") as dashboard:
            bridge.apply_command({"state": "ON"}, self.current)
            dashboard.assert_called_once_with("/api/leds/color", {"r": 255, "g": 255, "b": 255})
            dashboard.reset_mock()
            color = {"r": 5, "g": 120, "b": 30}
            bridge.apply_command({"state": "ON", "brightness": 25, "color": color}, self.current)
            self.assertEqual(dashboard.call_args_list, [
                call("/api/leds/brightness", {"value": 25}), call("/api/leds/color", color),
            ])

    def test_bad_commands_do_not_change_leds(self):
        with patch.object(bridge, "dashboard") as dashboard:
            for command in ({"brightness": True}, {"color": {"r": 256}}, {"effect": []}):
                with self.assertRaises(ValueError):
                    bridge.apply_command(command, self.current)
            dashboard.assert_not_called()
