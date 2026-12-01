"""LED commands commit only after SPI succeeds; brightness preserves source RGB."""
import importlib.util
from pathlib import Path
import unittest
import sys
from unittest.mock import Mock, call

SCRIPT = Path(__file__).resolve().parents[1] / 'ansible/raspberry/roles/pi_dashboard/files/pi5_dashboard.py'
sys.path.insert(0, str(SCRIPT.parent))


class LedCommands(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('pi5_dashboard', SCRIPT)
        dashboard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(dashboard)
        self.assertIsNone(dashboard.spi)
        self.assertIsNone(dashboard.gpio_req)
        dashboard.spi = Mock()
        dashboard.threading = Mock()
        self.ns = vars(dashboard)

    def test_failed_transfer_keeps_previous_mode_and_color(self):
        self.ns['set_led_solid_color'](10, 20, 30)
        self.ns['spi'].xfer2.side_effect = OSError('transfer failed')
        with self.assertRaises(OSError):
            self.ns['turn_leds_off']()
        self.assertEqual(self.ns['led_current_mode'], 'color')
        self.assertEqual(self.ns['led_color'], [10, 20, 30])
        self.assertIsNotNone(self.ns['led_error'])
        self.ns['spi'].xfer2.side_effect = None
        self.ns['turn_leds_off']()
        self.assertIsNone(self.ns['led_error'])

    def test_brightness_scales_wire_bytes_and_keeps_rgb(self):
        self.ns['set_led_solid_color'](255, 0, 0)
        self.ns['set_led_brightness'](50)
        frame = self.ns['spi'].xfer2.call_args.args[0]
        self.assertEqual(frame[8:16], [0xC0] + [0xFC] * 7)  # R=127 in GRB order
        self.assertEqual(self.ns['led_color'], [255, 0, 0])
        self.ns['spi'].xfer2.side_effect = OSError('failed')
        with self.assertRaises(OSError):
            self.ns['set_led_brightness'](10)
        self.assertEqual(self.ns['led_brightness'], 50)

    def test_old_rainbow_worker_cannot_overwrite_new_command(self):
        self.ns['led_generation'] = 2
        self.ns['led_current_mode'] = 'rainbow'
        self.ns['rainbow_loop'](1)
        self.ns['spi'].xfer2.assert_not_called()

    def test_no_spi_is_an_error(self):
        self.ns['spi'] = None
        with self.assertRaises(OSError):
            self.ns['set_led_solid_color'](255, 0, 0)
        self.assertEqual(self.ns['led_current_mode'], 'off')

    def test_motion_alert_flashes_for_five_seconds_and_restores_color(self):
        self.ns['led_current_mode'] = 'color'
        self.ns['led_color'] = [0, 30, 60]
        self.ns['send_ws2813_pixels'] = Mock()
        self.ns['play_buzzer_beep'] = Mock()
        self.ns['time'] = Mock()

        self.ns['motion_alert']()
        self.ns['play_buzzer_beep'].assert_called_once_with(times=2, duration=0.1, interval=0.1)
        self.ns['threading'].Thread.call_args.kwargs['target']()
        frames = self.ns['send_ws2813_pixels'].call_args_list
        self.assertEqual(frames[:-1], [
            call([(255, 0, 0)] * 2, brightness=100),
            call([(0, 0, 0)] * 2, brightness=100),
        ] * 5)
        self.assertEqual(frames[-1], call([(0, 30, 60)] * 2))
        self.assertEqual(self.ns['time'].sleep.call_args_list, [call(0.5)] * 10)
