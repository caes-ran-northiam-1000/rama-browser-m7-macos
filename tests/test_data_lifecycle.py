"""Tests for read-only inventory and verified backup coverage."""
import json
import os
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace

from PySide6.QtCore import QSettings

from rama import backup, config, data_lifecycle, state, vault


class DataLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_data_dir, self.old_cache_dir = config.DATA_DIR, config.CACHE_DIR
        self.old_backup_dir, self.old_vault_dir = backup.DATA_DIR, vault.DATA_DIR
        self.old_settings = state.S
        self.old_stores = state.STORES
        self.old_bookmarks = state.BOOKMARKS
        self.old_passwords = state.PASSWORDS
        self.old_downloads = state.DOWNLOADS
        self.old_sync = state.SYNC
        config.DATA_DIR = self.tmp.name
        config.CACHE_DIR = os.path.join(self.tmp.name, "cache")
        backup.DATA_DIR = self.tmp.name
        vault.DATA_DIR = self.tmp.name
        os.makedirs(config.CACHE_DIR)
        state.S = QSettings(os.path.join(self.tmp.name, "settings.ini"),
                            QSettings.Format.IniFormat)
        state.S.clear()
        state.STORES = []
        state.BOOKMARKS = None
        state.PASSWORDS = None
        state.DOWNLOADS = None
        state.SYNC = None
        self.keyring_get = mock.patch("keyring.get_password", return_value=None)
        self.keyring_get.start()
        self.addCleanup(self.keyring_get.stop)

    def tearDown(self):
        config.DATA_DIR, config.CACHE_DIR = self.old_data_dir, self.old_cache_dir
        backup.DATA_DIR, vault.DATA_DIR = self.old_backup_dir, self.old_vault_dir
        state.S = self.old_settings
        state.STORES = self.old_stores
        state.BOOKMARKS = self.old_bookmarks
        state.PASSWORDS = self.old_passwords
        state.DOWNLOADS = self.old_downloads
        state.SYNC = self.old_sync
        self.tmp.cleanup()

    def test_inventory_measures_local_files_without_claiming_unverified_backup(self):
        bookmark_path = os.path.join(self.tmp.name, "bookmarks.json")
        contents = '[{"url":"https://example.test"}]'
        with open(bookmark_path, "w", encoding="utf-8") as stream:
            stream.write(contents)
        state.S.setValue("last_backup_ts", 1234.0)
        rows = {row["label"]: row for row in data_lifecycle.inventory_entries()}
        self.assertEqual(rows["Bookmarks"]["size"], len(contents.encode("utf-8")))
        self.assertEqual(
            data_lifecycle.backup_category_status("bookmarks", None),
            "Not verified")
        self.assertIn("Plaintext", rows["Bookmarks"]["protection"])

    def test_unlocked_backup_reports_coverage_and_actual_freshness(self):
        bookmark_path = os.path.join(self.tmp.name, "bookmarks.json")
        initial = [{"url": "https://example.test", "title": "Saved"}]
        with open(bookmark_path, "w", encoding="utf-8") as stream:
            json.dump(initial, stream)
        path = os.path.join(self.tmp.name, "verified.ramabackup")
        backup.create_backup(path, ["bookmarks"], "safe test passphrase")
        verified = data_lifecycle.verify_backup(path, "safe test passphrase")
        self.assertEqual(
            data_lifecycle.backup_category_status("bookmarks", verified),
            "Matches current data")
        self.assertEqual(
            data_lifecycle.backup_category_status("history", verified),
            "Not included")
        with open(bookmark_path, "w", encoding="utf-8") as stream:
            json.dump([{"url": "https://changed.test"}], stream)
        self.assertEqual(
            data_lifecycle.backup_category_status("bookmarks", verified),
            "Changed since backup")

    def test_changed_backup_file_loses_verified_status(self):
        path = os.path.join(self.tmp.name, "verified.ramabackup")
        with open(os.path.join(self.tmp.name, "bookmarks.json"), "w",
                  encoding="utf-8") as stream:
            json.dump([], stream)
        backup.create_backup(path, ["bookmarks"], "safe test passphrase")
        verified = data_lifecycle.verify_backup(path, "safe test passphrase")
        with open(path, "ab") as stream:
            stream.write(b"changed")
        self.assertEqual(
            data_lifecycle.backup_category_status("bookmarks", verified),
            "Backup changed since verification")

    def test_cancelled_standalone_verification_does_not_change_backup(self):
        path = os.path.join(self.tmp.name, "verified.ramabackup")
        with open(os.path.join(self.tmp.name, "bookmarks.json"), "w",
                  encoding="utf-8") as stream:
            json.dump([], stream)
        backup.create_backup(path, ["bookmarks"], "safe test passphrase")
        with open(path, "rb") as stream:
            original = stream.read()
        with self.assertRaises(backup.BackupCancelled):
            data_lifecycle.verify_backup(
                path, "safe test passphrase",
                progress=lambda _stage, _current, _total: False)
        with open(path, "rb") as stream:
            self.assertEqual(stream.read(), original)

    def test_cookie_and_cache_actions_queue_separate_all_profile_wipes(self):
        from rama.settings_panel import SettingsPanel

        first, named = mock.Mock(), mock.Mock()
        with mock.patch("rama.settings_panel.profiles.profiles",
                        return_value=[first, named]), \
                mock.patch("rama.settings_panel.QMessageBox.information"):
            SettingsPanel._clear_cookies(object())
        first.cookieStore.return_value.deleteAllCookies.assert_called_once()
        named.cookieStore.return_value.deleteAllCookies.assert_called_once()
        self.assertTrue(state.S.value("wipe_site_data_on_start", False, type=bool))
        self.assertFalse(state.S.value("wipe_cache_on_start", False, type=bool))

        state.S.setValue("wipe_site_data_on_start", False)
        panel = SimpleNamespace(_refresh_cache_label=mock.Mock())
        with mock.patch("rama.settings_panel.profiles.profiles",
                        return_value=[first, named]):
            SettingsPanel._clear_cache(panel)
        first.clearHttpCache.assert_called_once()
        named.clearHttpCache.assert_called_once()
        self.assertTrue(state.S.value("wipe_cache_on_start", False, type=bool))
        self.assertFalse(state.S.value("wipe_site_data_on_start", False, type=bool))


if __name__ == "__main__":
    unittest.main()
