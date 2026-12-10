"""Headless UI-level flows for settings search and per-site privacy controls."""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton


class SettingsUiFlows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from rama import config, state
        cls._config = config
        cls._state = state
        cls._original_data_dir = config.DATA_DIR
        cls._original_state = {
            key: getattr(state, key) for key in
            ("S", "NOTES", "TASKS", "CLIPS", "DOWNLOADS", "THEME",
             "PASSWORDS", "SYNC", "BLOCKER")
        }
        cls._tmp = tempfile.TemporaryDirectory()
        config.DATA_DIR = cls._tmp.name
        from rama.downloads import DownloadManager
        from rama.stores import ClipboardHistory, JsonStore
        state.S = QSettings(os.path.join(config.DATA_DIR, "ui-test.ini"),
                            QSettings.Format.IniFormat)
        state.NOTES = JsonStore("notes.json", [])
        state.TASKS = JsonStore("tasks.json", [])
        state.CLIPS = ClipboardHistory()
        state.DOWNLOADS = DownloadManager()
        state.THEME.update({"name": "light", "accent": "#0a84ff", "danger": "#ff453a"})
        from rama.themes import PALETTES
        state.THEME.update(PALETTES["light"])
        state.PASSWORDS = mock.Mock(available=False)
        state.PASSWORDS.rows.return_value = []
        state.SYNC = mock.Mock()
        state.SYNC.providers = []
        state.SYNC.engine = SimpleNamespace(t={"last_sync": 0}, log=[])
        state.SYNC.status = "Idle"
        state.SYNC.problem = ""
        state.SYNC.enabled.return_value = False
        state.SYNC.categories.return_value = []

    @classmethod
    def tearDownClass(cls):
        cls._config.DATA_DIR = cls._original_data_dir
        for key, value in cls._original_state.items():
            setattr(cls._state, key, value)
        cls._tmp.cleanup()

    def setUp(self):
        from rama import state
        state.S.clear()
        state.S.sync()

    def _panel(self):
        from rama.settings_panel import SettingsPanel
        panel = SettingsPanel(mock.MagicMock())
        panel.resize(1000, 700)
        panel.show()
        self.app.processEvents()
        self.addCleanup(panel.close)
        return panel

    def test_settings_search_jumps_to_matching_control(self):
        panel = self._panel()
        panel.search.setText("fingerprinting")
        self.assertEqual(panel.search_results.count(), 1)
        panel._jump_to_setting(panel.search_results.item(0))
        self.assertEqual(panel.tabs.tabText(panel.tabs.currentIndex()), "Privacy")

    def test_per_site_tracker_toggle_changes_saved_setting_from_ui(self):
        from rama import profiles, state
        state.S.setValue("site_privacy", json.dumps({"example.test": {}}))
        with mock.patch.object(profiles, "apply_runtime_settings"):
            panel = self._panel()
            panel.site_privacy_table.setCurrentCell(0, 0)
            toggle = next(
                button for button in panel.findChildren(QPushButton)
                if button.text() == "Toggle tracker blocking")
            toggle.click()
        rules = json.loads(state.S.value("site_privacy"))
        self.assertFalse(rules["example.test"]["block_trackers"])
        self.assertEqual(panel.site_privacy_table.item(0, 1).text(), "Off")

    def test_privacy_settings_inspects_recent_blocked_request_metadata(self):
        from rama import state
        previous_blocker = state.BLOCKER
        state.BLOCKER = mock.Mock()
        state.BLOCKER.recent_blocked.return_value = [{
            "time": 0, "first_party_host": "news.example",
            "request_host": "ads.example", "resource_type": "ResourceTypeScript",
        }]
        state.BLOCKER.recent_blocked_summary.return_value = [{
            "first_party_host": "news.example", "request_host": "ads.example",
            "count": 1,
        }]
        self.addCleanup(setattr, state, "BLOCKER", previous_blocker)
        panel = self._panel()
        with mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok), \
                mock.patch.object(QMessageBox, "setDetailedText") as details:
            panel._show_blocked_requests()
        self.assertIn("news.example", details.call_args.args[0])
        self.assertIn("ads.example", details.call_args.args[0])

    def test_site_permission_and_privacy_overrides_share_site_controls_tab(self):
        panel = self._panel()
        names = [panel.tabs.tabText(i) for i in range(panel.tabs.count())]
        self.assertIn("Site controls", names)
        self.assertNotIn("Site permissions", names)
        self.assertIsNotNone(panel.perm_table)
        self.assertIsNotNone(panel.site_privacy_table)


if __name__ == "__main__":
    unittest.main()
