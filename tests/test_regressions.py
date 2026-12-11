"""Offline regression checks: python3 -m unittest discover -s tests -v."""
import importlib
from io import BytesIO
from email.message import Message
import os
import sqlite3
import sys
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
WIFI = ROOT / 'ansible/raspberry/roles/wifi/templates/wifi-fallback.sh.j2'
BACKUP = ROOT / 'ansible/raspberry/roles/docker_apps/templates/docker-backup.sh.j2'
THERMAL = ROOT / 'ansible/raspberry/roles/thermal_cam/files/thermal_web.py'


def shell_function(source, name):
    start = source.index(name + '() {')
    return source[start:source.index('\n}', start) + 2]


class WifiTests(unittest.TestCase):
    def test_connected_client_is_recognized(self):
        source = WIFI.read_text()
        script = '''
NMCLI=mock_nmcli
WLAN_IF=wlan0
AP_CON_NAME=hotspot-ap
IW=/nonexistent
mock_nmcli() {
  case "$*" in
    '-g GENERAL.STATE dev show wlan0') echo '100 (connected)';;
    '--escape no -g GENERAL.CONNECTION dev show wlan0') echo 'netplan-wlan0-home';;
    *) return 1;;
  esac
}
'''
        script += shell_function(source, 'is_ap_active') + '\n'
        script += shell_function(source, 'is_wifi_client_connected') + '\n'
        script += 'is_wifi_client_connected\n'
        subprocess.run(['bash'], input=script, text=True, check=True)

    def test_zero_hotspot_clients_is_single_integer(self):
        with tempfile.TemporaryDirectory() as directory:
            iw = Path(directory) / 'iw'
            iw.write_text('#!/bin/sh\nexit 0\n')
            iw.chmod(0o755)
            script = f'IW={shlex.quote(str(iw))}\nWLAN_IF=wlan0\n'
            script += shell_function(WIFI.read_text(), 'get_ap_client_count')
            script += '\nget_ap_client_count\n'
            result = subprocess.run(['bash'], input=script, text=True, capture_output=True, check=True)
            self.assertEqual(result.stdout, '0\n')

    def test_hotspot_is_not_mistaken_for_client_wifi(self):
        source = WIFI.read_text()
        script = """
NMCLI=mock_nmcli
WLAN_IF=wlan0
AP_CON_NAME=hotspot-ap
IW=/nonexistent
mock_nmcli() {
  case "$*" in
    '-g GENERAL.STATE dev show wlan0') echo '100 (connected)';;
    '--escape no -g GENERAL.CONNECTION dev show wlan0') echo 'hotspot-ap';;
    *) return 1;;
  esac
}
"""
        script += shell_function(source, 'is_ap_active') + '\n'
        script += shell_function(source, 'is_wifi_client_connected') + '\n'
        script += 'is_wifi_client_connected\n'
        result = subprocess.run(['bash'], input=script, text=True)
        self.assertNotEqual(result.returncode, 0)


class BackupTests(unittest.TestCase):
    def test_restart_failure_preserves_recovery_file(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / 'stopped'
            state.write_text('abc def\n')
            script = 'STOPPED="abc def"\nSTOPPED_FILE=' + shlex.quote(str(state)) + '\n'
            script += 'docker() { return 1; }\n'
            script += shell_function(BACKUP.read_text(), 'start_containers')
            script += '\nstart_containers\n'
            result = subprocess.run(['bash'], input=script, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(state.read_text(), 'abc def\n')

    def test_successful_restart_clears_recovery_file(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / 'stopped'
            state.write_text('abc\n')
            script = 'STOPPED=abc\nSTOPPED_FILE=' + shlex.quote(str(state)) + '\n'
            script += 'docker() { return 0; }\n'
            script += shell_function(BACKUP.read_text(), 'start_containers')
            script += '\nstart_containers\n'
            subprocess.run(['bash'], input=script, text=True, check=True)
            self.assertFalse(state.exists())


class ThermalTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)
        self.addCleanup(sys.path.remove, str(THERMAL.parent))
        sys.path.insert(0, str(THERMAL.parent))
        with patch.dict(os.environ, {
            'THERMAL_REC_DIR': directory.name,
            'THERMAL_DB_PATH': str(self.state / 'thermal.db'),
            'THERMAL_BME_ONLY': '0',
        }):
            self.addCleanup(sys.modules.pop, 'thermal_web', None)
            self.addCleanup(sys.modules.pop, 'thermal_outage', None)
            self.web = importlib.import_module('thermal_web')
            self.outage = importlib.import_module('thermal_outage')

    def test_bmp280_resets_and_rejects_invalid_or_frozen_adc(self):
        import struct
        import thermal_bme

        spi = Mock()
        calibration = list(struct.pack("<HhhHhhhhhhhh", 27504, 26435, -1000,
                                       36477, -10685, 3024, 2855, 140, -7,
                                       15500, -14600, 6000))
        adc = [0x65, 0x5A, 0xC0, 0x7E, 0xED, 0x00]
        spi.xfer2.side_effect = lambda data: [0] + {
            0xD0: [0x58], 0xF3: [0], 0x88: calibration, 0xF7: adc,
        }.get(data[0], [])
        with patch.dict(sys.modules, {"spidev": Mock(SpiDev=Mock(return_value=spi))}), \
                patch.object(thermal_bme.time, "sleep"):
            reader = thermal_bme.BME280SpiReader(0, 0, 500000)
        writes = [call.args[0] for call in spi.xfer2.call_args_list if call.args[0][0] < 0x80]
        self.assertEqual(writes, [[0x60, 0xB6], [0x75, 0xB0], [0x74, 0x27]])
        with patch.object(thermal_bme.time, "monotonic", side_effect=[10, 909, 910]):
            self.assertTrue(reader.read()["available"])
            self.assertTrue(reader.read()["available"])
            with self.assertRaisesRegex(RuntimeError, "unchanged"):
                reader.read()
        adc[:3] = [0x80, 0, 0]
        with self.assertRaisesRegex(RuntimeError, "skipped measurement"):
            reader.read()

    def test_host_history_survives_reopening_and_expires_after_an_hour(self):
        path = str(self.state / "thermal.db")
        db = self.web.thermal_db
        db.record_host_sample(100, 12.5, 40, 52)
        db.record_host_sample(101, None, 41, 53)
        db.record_host_sample(100, None, 99, 99)

        reopened = self.web.ThermalDB(path)
        self.assertEqual(reopened.host_history(101), [(100, 12.5, 40, 52), (101, None, 41, 53)])
        self.assertEqual(reopened.host_history(160), [(101, None, 41, 53)])

        reopened.record_host_sample(161, 10, 42, 54)
        self.assertEqual(reopened.host_history(161), [(161, 10, 42, 54)])
        self.assertEqual(reopened.host_history(101), [])

    def test_database_connections_close_after_success_and_failure(self):
        db = self.web.ThermalDB(str(self.state / 'test.db'))
        with db._connect() as connection:
            connection.execute('SELECT 1')
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute('SELECT 1')
        with self.assertRaises(RuntimeError):
            with db._connect() as failed_connection:
                raise RuntimeError('simulated request failure')
        with self.assertRaises(sqlite3.ProgrammingError):
            failed_connection.execute('SELECT 1')

    def test_chernihiv_failure_returns_unavailable_and_preserves_history(self):
        db = Mock()
        with patch.multiple(
            self.outage, CHERNIHIV_OUTAGE_GROUP='1.1',
            determine_outage_url=Mock(return_value=('https://chernigiv.energy-ua.info/grafik/sample', 'sample')),
            reverse_geocode_location=Mock(return_value={}),
            fetch_chernihiv_periods=Mock(side_effect=OSError('source offline')),
        ):
            result = self.outage.fetch_outage_data(50, 30, record_daily=db.upsert_outage_daily)
        self.assertFalse(result['ok'])
        db.upsert_outage_daily.assert_not_called()

    def test_shutdown_schedule_covers_midnight_and_marks_failed_refresh(self):
        now = self.outage.get_kyiv_now().replace(hour=23, minute=55, second=0, microsecond=0)
        tomorrow = (now + self.outage.timedelta(days=1)).replace(hour=0, minute=0)
        target = "https://chernigiv.energy-ua.info/grafik/sample"
        with patch.multiple(
            self.outage, CHERNIHIV_OUTAGE_GROUP="1.1",
            get_kyiv_now=Mock(return_value=now),
            determine_outage_url=Mock(return_value=(target, "sample")),
            reverse_geocode_location=Mock(return_value={}),
            fetch_chernihiv_periods=Mock(side_effect=[([], tomorrow.isoformat()), OSError("offline")]),
        ):
            fresh = self.outage.fetch_outage_data(50, 30, force_refresh=True)
            fallback = self.outage.fetch_outage_data(50, 30, force_refresh=True)
        self.assertEqual(fresh["next_shutdown_at"], tomorrow.isoformat())
        self.assertFalse(fresh["refresh_failed"])
        self.assertTrue(fallback["refresh_failed"])
        self.assertEqual(fallback["next_shutdown_at"], fresh["next_shutdown_at"])

    def test_home_assistant_direct_mirror_handles_midnight_and_continuations(self):
        script = THERMAL.parents[2] / "docker_apps/files/home_assistant/homelab_outage_schedule.py"
        spec = importlib.util.spec_from_file_location("homelab_outage_schedule", script)
        mirror = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mirror)
        now = self.outage.get_kyiv_now().replace(hour=23, minute=55, second=0, microsecond=0)
        midnight = now.replace(hour=0, minute=0)
        tomorrow = midnight + self.outage.timedelta(days=1)
        today = {str(i): "yes" for i in range(1, 25)}
        next_day = {**today, "1": "first"}
        days = {str(int(midnight.timestamp())): {"GPV5.1": today},
                str(int(tomorrow.timestamp())): {"GPV5.1": next_day}}
        result = mirror.summarize(days, "5.1", now)
        self.assertEqual(result["next_shutdown_at"], tomorrow.isoformat())
        self.assertEqual(result["next_outage"]["delta_min"], 5)
        today["24"] = "second"
        result = mirror.summarize(days, "5.1", now)
        self.assertTrue(result["is_outage_now"])
        self.assertIsNone(result["next_shutdown_at"])
        self.assertIsNone(result["next_oled_outage_at"])
        next_day["9"] = "no"
        result = mirror.summarize(days, "5.1", now)
        self.assertEqual(result["next_oled_outage_at"],
                         (tomorrow + self.outage.timedelta(hours=8)).isoformat())
        self.assertIsNone(result["next_shutdown_at"])
        today["24"] = "yes"
        next_day["1"] = "yes"
        result = mirror.summarize(days, "5.1", now)
        self.assertEqual(result["next_oled_outage_at"],
                         (tomorrow + self.outage.timedelta(hours=8)).isoformat())
        self.assertIsNone(result["next_shutdown_at"])

    def test_time_sync_requires_successful_yes(self):
        for status, stdout, expected in [(0, 'yes\n', True), (1, 'yes\n', False), (0, 'no\n', False)]:
            with self.subTest(status=status, stdout=stdout):
                with patch.object(self.web.subprocess, 'run', return_value=Mock(returncode=status, stdout=stdout)):
                    self.assertEqual(self.web.time_synced(), expected)
        with patch.object(self.web.subprocess, 'run', side_effect=OSError):
            self.assertFalse(self.web.time_synced())

    def test_mutation_routes_require_post_with_json(self):
        handler = self.web.Handler.__new__(self.web.Handler)
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler._json = Mock()
        handler._update_settings = Mock()
        handler.connection = Mock()
        handler.headers = Message()
        handler.headers['Content-Type'] = 'text/plain'
        with patch.object(self.web.threading, 'Thread') as worker:
            for path in sorted(self.web.JSON_WRITE_PATHS):
                with self.subTest(path=path):
                    handler.path = path
                    handler.do_GET()
                    handler.send_response.assert_called_with(405)
                    handler.do_POST()
                    handler._json.assert_called_with({'error': 'Content-Type must be application/json.'}, 415)
            worker.assert_not_called()
        handler._update_settings.assert_not_called()

        payload = b'{"birthday":"","visited_countries":"UA"}'
        handler.path = '/settings/update'
        handler.headers.replace_header('Content-Type', 'application/json; charset=utf-8')
        handler.headers['Content-Length'] = str(len(payload))
        handler.rfile = BytesIO(payload)
        handler._update_settings = self.web.Handler._update_settings.__get__(handler)
        handler.do_POST()
        handler._json.assert_called_with({'ok': True, 'saved': True, 'config': self.web.config}, 200)
        self.assertEqual(self.web.config['visited_countries'], ['UA'])
        self.assertTrue(Path(self.web.CONFIG_PATH).is_file())

    def test_removed_buzzer_route_is_unavailable(self):
        handler = self.web.Handler.__new__(self.web.Handler)
        handler.path = '/buzzer/beep'
        handler.send_response = Mock()
        handler.end_headers = Mock()
        handler._json = Mock()
        handler.do_GET()
        handler.send_response.assert_called_once_with(404)
        handler.do_POST()
        handler._json.assert_called_once_with({'error': 'Endpoint not found.'}, 404)

    def test_media_refresh_controls_are_inside_both_cards(self):
        handler = self.web.Handler.__new__(self.web.Handler)
        handler.path = '/'
        handler.command = 'GET'
        sent = {}
        handler._asset = lambda data, mime: sent.update({'body': data.decode(), 'mime': mime})
        handler.do_GET()

        page = sent['body']
        self.assertEqual(page.count('data-media-refresh='), 2)
        for kind in ('books', 'films'):
            card = page.split(f'<article class="card media-card {kind}">', 1)[1].split('</article>', 1)[0]
            self.assertIn(f'data-media-refresh="{kind}"', card)
            self.assertIn(f'id="media-{kind}-refresh-status" role="status"', card)
        self.assertNotIn('id="media-refresh-button"', page)

    def test_pinout_supports_collapse_toggle_and_zero_orientation_guide(self):
        handler = self.web.Handler.__new__(self.web.Handler)
        handler.path = '/'
        handler.command = 'GET'
        sent = {}
        handler._asset = lambda data, mime: sent.update({'body': data.decode(), 'mime': mime})
        handler.do_GET()
        self.assertEqual(sent['mime'], 'text/html')
        page = sent['body']
        self.assertIn('id="show-all-pins"', page)
        self.assertIn('Show all 40 pins', page)
        self.assertIn('Component side view', page)
        self.assertIn('Odd (1–39): closer to board center', page)
        self.assertIn('Even (2–40): closer to board edge', page)

        app_js = (THERMAL.parent / 'thermal-static/app.js').read_text()
        self.assertIn('left.device || right.device', app_js)
        self.assertIn('updatePinoutState(window.lastGpioState || {})', app_js)


if __name__ == '__main__':
    unittest.main()
