"""Headless backup-dialog selection through a real backup/restore round trip."""
import os
import shutil
import sys
import tempfile
import unittest
import uuid
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QEvent, QSettings
from PySide6.QtWidgets import QApplication


class BackupUiFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from rama import config, state
        self.previous_config_dir = config.DATA_DIR
        self.previous_settings = state.S
        self.previous_notes = state.NOTES
        self.previous_stores = state.STORES
        self.tmp = tempfile.TemporaryDirectory()
        config.DATA_DIR = self.tmp.name
        state.S = QSettings(os.path.join(self.tmp.name, "settings.ini"),
                            QSettings.Format.IniFormat)
        state.S.clear()
        from rama.stores import JsonStore
        state.NOTES = JsonStore("notes.json", [])
        state.NOTES.path = os.path.join(self.tmp.name, "notes.json")
        state.STORES = [state.NOTES]

    def tearDown(self):
        from rama import config, state
        config.DATA_DIR = self.previous_config_dir
        state.S = self.previous_settings
        state.NOTES = self.previous_notes
        state.STORES = self.previous_stores
        self.tmp.cleanup()

    def _dispose_dialog(self, dialog):
        dialog.close()
        dialog.deleteLater()
        self.app.sendPostedEvents(dialog, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_selective_backup_dialog_and_restore_round_trip(self):
        from rama import backup, note_assets, state
        from rama.sync_ui import BackupDialog
        root = self.tmp.name
        asset_dir = os.path.join(root, "notes_assets")
        with mock.patch.object(backup, "DATA_DIR", root), \
                mock.patch.object(note_assets, "DATA_DIR", root), \
                mock.patch.object(note_assets, "ASSET_DIR", asset_dir):
            state.NOTES.data[:] = [{
                "id": "original", "title": "Original",
                "html": "<p>before backup</p>", "time": 1,
                "tags": ["work"],
            }]
            state.NOTES.save()
            dialog = BackupDialog(None, preselect=["notes"])
            self.addCleanup(self._dispose_dialog, dialog)
            selected = dialog.categories()
            self.assertEqual(selected, ["notes"])

            path = os.path.join(root, "roundtrip.ramabackup")
            backup.create_backup(path, selected, "test-passphrase")
            state.NOTES.data[:] = [{
                "id": "local", "title": "Local",
                "html": "<p>replace me</p>", "time": 2,
            }]
            state.NOTES.save()
            backup.restore(path, "test-passphrase", selected, mode="replace")

            restored_note = state.NOTES.data[0]
            self.assertEqual(uuid.UUID(restored_note["id"]).version, 4)
            self.assertEqual(restored_note["title"], "Original")
            self.assertEqual(state.NOTES.data[0]["tags"], ["work"])

    def test_backup_verification_is_bounded_cancellable_and_previews_sizes(self):
        from rama import backup, note_assets, state
        root = self.tmp.name
        asset_dir = os.path.join(root, "notes_assets")
        with mock.patch.object(backup, "DATA_DIR", root), \
                mock.patch.object(note_assets, "DATA_DIR", root), \
                mock.patch.object(note_assets, "ASSET_DIR", asset_dir):
            state.NOTES.data[:] = [{
                "id": "preview", "title": "Preview",
                "html": "<p>kept</p>", "time": 1,
            }]
            state.NOTES.save()
            path = os.path.join(root, "preview.ramabackup")
            backup.create_backup(path, ["notes", "notes"], "test-passphrase")
            header = backup.read_header(path)
            self.assertEqual(header["categories"], ["notes"])

            with self.assertRaises(backup.BackupCancelled):
                backup.decrypt_to_staging(
                    path, "test-passphrase",
                    progress=lambda _stage, _current, _total: False)

            header, staging, payload = backup.decrypt_to_staging(
                path, "test-passphrase")
            self.addCleanup(shutil.rmtree, staging, ignore_errors=True)
            preview = backup.category_preview(payload, header)
            self.assertEqual(preview["notes"]["count"], 1)
            self.assertGreater(preview["notes"]["size"], 0)

    def test_backup_size_limit_fails_without_leaving_partial_file(self):
        from rama import backup, state
        root = self.tmp.name
        path = os.path.join(root, "too-small.ramabackup")
        state.NOTES.data[:] = [{"id": "n", "title": "N", "html": ""}]
        with mock.patch.object(backup, "MAX_BACKUP_BYTES", 100):
            with self.assertRaisesRegex(backup.BackupError, "512 MB"):
                backup.create_backup(path, ["notes"], "test-passphrase")
        self.assertFalse(os.path.exists(path))
        self.assertFalse(any(name.endswith(".part") for name in os.listdir(root)))

    def test_restore_cancellation_rolls_back_applied_category(self):
        from rama import backup, note_assets, state
        root = self.tmp.name
        asset_dir = os.path.join(root, "notes_assets")
        with mock.patch.object(backup, "DATA_DIR", root), \
                mock.patch.object(note_assets, "DATA_DIR", root), \
                mock.patch.object(note_assets, "ASSET_DIR", asset_dir):
            state.NOTES.data[:] = [{
                "id": "source", "title": "From backup", "html": "", "time": 1,
            }]
            state.NOTES.save()
            path = os.path.join(root, "cancel.ramabackup")
            backup.create_backup(path, ["notes"], "test-passphrase")
            state.NOTES.data[:] = [{
                "id": "local", "title": "Keep local", "html": "", "time": 2,
            }]
            state.NOTES.save()
            staged = backup.decrypt_to_staging(path, "test-passphrase")

            def cancel_after_write(stage, _current, _total):
                return stage != "Verifying Notes"

            with self.assertRaises(backup.BackupCancelled):
                backup.restore(path, "", ["notes"], mode="replace",
                               staged=staged, progress=cancel_after_write)
            self.assertEqual(state.NOTES.data[0]["title"], "Keep local")

    def test_recovery_key_must_be_saved_and_reentered(self):
        from rama.sync_ui import RecoveryKeyDialog
        dialog = RecoveryKeyDialog(None, "ABCD-EFGH")
        self.addCleanup(self._dispose_dialog, dialog)
        dialog.show()
        self.app.processEvents()
        dialog.reject()
        self.assertTrue(dialog.isVisible())
        dialog.close()
        self.assertTrue(dialog.isVisible())
        dialog.ack.setChecked(True)
        self.assertFalse(dialog.ok.isEnabled())
        dialog.confirm_key.setText("wrong-key")
        self.assertFalse(dialog.ok.isEnabled())
        dialog.confirm_key.setText("abcd-efgh")
        self.assertTrue(dialog.ok.isEnabled())

    def test_backup_schema_rejects_unknown_header_and_entry_fields(self):
        from rama import backup
        with self.assertRaisesRegex(backup.BackupError, "unknown fields"):
            backup.validate_header({
                "format": 1, "app": "Rama Browser", "app_version": "test",
                "created": 1, "categories": ["notes"], "counts": {"notes": 0},
                "kdf": backup.KDF, "cipher": "aes-256-gcm",
                "payload_nonce": "AAAAAAAAAAAAAAAA", "wraps": {
                    "passphrase": {"salt": "A" * 24, "nonce": "A" * 16,
                                   "wrapped": "A" * 64},
                    "recovery": {"salt": "A" * 24, "nonce": "A" * 16,
                                 "wrapped": "A" * 64},
                },
                "unexpected": True,
            })
        data = [{"id": "n", "html": ""}]
        problems = backup.validate({
            "categories": {
                "notes": {"data": data, "sha256": backup._digest(data),
                          "unexpected": True},
            },
            "vault": None,
        }, {"categories": ["notes"]}, strict=True)
        self.assertTrue(any("unexpected structure" in item for item in problems))

    def test_backup_does_not_export_local_migration_decision(self):
        from rama import backup, state
        state.S.setValue("legacy_migration_decided", True)
        state.S.setValue("legacy_migration_disabled", True)
        state.S.setValue("theme", "dark")
        settings = backup._settings_dump()
        self.assertNotIn("legacy_migration_decided", settings)
        self.assertNotIn("legacy_migration_disabled", settings)
        self.assertEqual(settings["theme"], "dark")


if __name__ == "__main__":
    unittest.main()
