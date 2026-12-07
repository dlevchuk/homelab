import contextlib
import io
import unittest
from unittest.mock import Mock, patch

import requests

from scripts.light_outage import power


class PowerAlertsTests(unittest.TestCase):
    def setUp(self):
        for patcher in (
            patch.object(power, "LOCATION_NAME", "Test"),
            patch.object(power, "BOT_TOKEN", "fake-token"),
            patch.object(power, "CHAT_ID", "test-chat"),
            patch.object(power, "DISCORD_WEBHOOK_URL", None),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.enterContext(patcher)

    @patch.object(power, "send_telegram", return_value=True)
    @patch.object(power, "fetch_outages", return_value=[])
    def test_empty_schedule_is_success(self, _fetch, send):
        self.assertEqual(power.main(require_telegram=True), 0)
        self.assertIn("Відключень немає", send.call_args.args[0])

    @patch.object(power, "send_telegram", return_value=True)
    @patch.object(power, "fetch_outages", side_effect=requests.Timeout)
    def test_unavailable_schedule_notifies_but_fails(self, _fetch, send):
        self.assertEqual(power.main(require_telegram=True), 1)
        self.assertIn("Не вдалося отримати графік", send.call_args.args[0])

    @patch.object(power, "fetch_outages", return_value=[])
    @patch.object(power.requests, "post")
    def test_telegram_must_confirm_delivery(self, post, _fetch):
        for payload in ({"ok": False}, [], {}):
            with self.subTest(payload=payload):
                post.return_value.json.return_value = payload
                self.assertEqual(power.main(require_telegram=True), 1)
        post.return_value.json.return_value = {"ok": True}
        self.assertEqual(power.main(require_telegram=True), 0)

    @patch.object(power, "fetch_outages", return_value=[])
    @patch.object(power, "BOT_TOKEN", None)
    @patch.object(power, "CHAT_ID", None)
    def test_ci_requires_telegram_but_local_preview_does_not(self, _fetch):
        self.assertEqual(power.main(require_telegram=True), 1)
        self.assertEqual(power.main(), 0)

    @patch.object(power, "fetch_outages", return_value=[])
    @patch.object(power, "DISCORD_WEBHOOK_URL", "https://example.invalid/fake-webhook")
    @patch.object(power.requests, "post")
    def test_discord_failure_is_optional(self, post, _fetch):
        telegram = Mock()
        telegram.json.return_value = {"ok": True}
        post.side_effect = [telegram, requests.Timeout("fake-webhook")]
        self.assertEqual(power.main(require_telegram=True), 0)
