"""Reminder date, snooze, timezone, and notification-guidance tests."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication


class ReminderDeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from rama import state
        self.tasks = SimpleNamespace(data=[], save=mock.Mock())
        self.previous_tasks = state.TASKS
        state.TASKS = self.tasks

    def tearDown(self):
        from rama import state
        state.TASKS = self.previous_tasks

    def test_timezone_aware_future_snooze_does_not_notify(self):
        from rama.reminders import ReminderScheduler
        with mock.patch("rama.reminders.notify") as notify:
            scheduler = ReminderScheduler(interval_ms=3_600_000)
            self.tasks.data[:] = [{
                "id": "future", "text": "Later", "due": "2026-01-01",
                "done": False, "snoozed_until": "2026-01-01T04:00:00-08:00",
            }]
            scheduler.check(datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc))
            scheduler.timer.stop()
        notify.assert_not_called()
        self.assertIn("snoozed_until", self.tasks.data[0])

    def test_expired_snooze_notifies_once_and_clears(self):
        from rama.reminders import ReminderScheduler
        with mock.patch("rama.reminders.notify") as notify:
            scheduler = ReminderScheduler(interval_ms=3_600_000)
            self.tasks.data[:] = [{
                "id": "expired", "text": "Now", "due": "2026-01-01",
                "done": False, "snoozed_until": "2026-01-01T09:00:00+00:00",
            }]
            scheduler.check(datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc))
            scheduler.check(datetime(2026, 1, 1, 10, 1, tzinfo=timezone.utc))
            scheduler.timer.stop()
        self.assertEqual(notify.call_count, 1)
        self.assertNotIn("snoozed_until", self.tasks.data[0])

    def test_recurrence_moves_past_due_dates_forward(self):
        from rama.reminders import next_due
        today = datetime(2026, 1, 8).date()
        self.assertEqual(next_due("2026-01-08", "daily", today), "2026-01-09")
        self.assertEqual(next_due("2026-01-01", "weekly", today), "2026-01-15")

    def test_notification_guidance_names_platform_permission_settings(self):
        from rama.notify import notification_guidance
        with mock.patch("rama.notify.MAC", True):
            self.assertIn("System Settings", notification_guidance())
        with mock.patch("rama.notify.MAC", False), \
                mock.patch("rama.notify.sys.platform", "win32"):
            self.assertIn("Windows Settings", notification_guidance())


if __name__ == "__main__":
    unittest.main()
