"""Focused tests for local clipboard key states and image migration."""
import base64
import os
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from cryptography.fernet import Fernet
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from rama import config, state, vault


class KeyLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_data_dir = vault.DATA_DIR
        self.old_config_dir = config.DATA_DIR
        self.old_fernet, self.old_tried = vault._fernet, vault._tried
        self.old_stores = state.STORES
        self.old_clips = state.CLIPS
        self.old_settings = state.S
        vault.DATA_DIR = self.tmp.name
        config.DATA_DIR = self.tmp.name
        vault._fernet, vault._tried = None, False
        state.STORES = []
        state.S = QSettings(os.path.join(self.tmp.name, "settings.ini"),
                            QSettings.Format.IniFormat)
        state.S.clear()
        self.keyring_get = mock.patch("keyring.get_password", return_value=None)
        self.keyring_set = mock.patch("keyring.set_password", return_value=None)
        self.keyring_get.start()
        self.keyring_set_mock = self.keyring_set.start()
        self.addCleanup(self.keyring_get.stop)
        self.addCleanup(self.keyring_set.stop)

    def tearDown(self):
        vault.DATA_DIR = self.old_data_dir
        config.DATA_DIR = self.old_config_dir
        vault._fernet, vault._tried = self.old_fernet, self.old_tried
        state.STORES = self.old_stores
        state.CLIPS = self.old_clips
        state.S = self.old_settings
        self.tmp.cleanup()

    def test_keychain_failure_uses_restricted_local_fallback_with_warning(self):
        with mock.patch("keyring.set_password", side_effect=RuntimeError("unavailable")):
            self.assertIsNotNone(vault.cipher())
        key_path = os.path.join(self.tmp.name, ".datakey")
        self.assertTrue(os.path.isfile(key_path))
        self.assertEqual(stat.S_IMODE(os.stat(key_path).st_mode), 0o600)
        status = vault.key_status()
        self.assertEqual(status["state"], "available")
        self.assertEqual(status["source"], "file")
        self.assertIn("weaker", status["message"])

    def test_unreadable_keychain_on_fresh_install_still_uses_fallback(self):
        with mock.patch("keyring.get_password", side_effect=RuntimeError("locked")), \
                mock.patch("keyring.set_password", side_effect=RuntimeError("locked")):
            self.assertIsNotNone(vault.cipher())
        self.assertTrue(os.path.isfile(os.path.join(self.tmp.name, ".datakey")))

    def test_benchmark_key_provisioning_skip_never_writes_keychain(self):
        with mock.patch.dict(os.environ, {
                "RAMA_BENCHMARK_TRACE_STARTUP": "1",
                "RAMA_BENCHMARK_SKIP_CLIPBOARD_KEY_PROVISION": "1"}):
            key = vault._load_key()

        self.assertIsNotNone(key)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp.name, ".datakey")))
        self.keyring_set_mock.assert_not_called()

    def test_benchmark_read_only_policy_blocks_indirect_keyring_write(self):
        with mock.patch.dict(os.environ, {
                "RAMA_BENCHMARK_TRACE_STARTUP": "1",
                "RAMA_BENCHMARK_READ_ONLY_CREDENTIALS": "1"}), \
                mock.patch("rama.credential_store.trace") as trace:
            key = vault._load_key()

        self.assertIsNotNone(key)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp.name, ".datakey")))
        self.keyring_set_mock.assert_not_called()
        self.assertTrue(any(
            call.args[0] == "credential_store.write.rejected"
            and call.kwargs.get("operation") == "clipboard_key.provision"
            for call in trace.call_args_list))

    def test_benchmark_mode_does_not_monitor_system_clipboard(self):
        from rama.stores import ClipboardHistory

        clipboard = mock.Mock()
        with mock.patch.dict(
                os.environ, {"RAMA_BENCHMARK_DISABLE_CLIPBOARD_CAPTURE": "1"}), \
                mock.patch.object(
                    QApplication, "clipboard", return_value=clipboard):
            ClipboardHistory()

        clipboard.dataChanged.connect.assert_not_called()

    def test_encrypted_store_with_missing_key_does_not_provision_replacement(self):
        key = Fernet.generate_key()
        token = Fernet(key).encrypt(b"[]").decode("ascii")
        with open(os.path.join(self.tmp.name, "clipboard.json"), "w",
                  encoding="utf-8") as stream:
            stream.write(vault.MAGIC + token)
        status = vault.key_status()
        self.assertEqual(status["state"], "missing")
        with self.assertRaises(vault.MissingDataKeyError):
            vault.decrypt_text(vault.MAGIC + token)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, ".datakey")))

    def test_wrong_key_and_malformed_ciphertext_have_distinct_errors(self):
        first, second = Fernet.generate_key(), Fernet.generate_key()
        vault.set_key(first)
        encrypted = vault.encrypt_text("clipboard")
        vault.set_key(second)
        with self.assertRaisesRegex(
                vault.DataAuthenticationError, "key does not match.*damaged"):
            vault.decrypt_text(encrypted)
        self.assertEqual(vault.current_key(), second)
        with self.assertRaises(vault.CorruptProtectedDataError):
            vault.decrypt_text(vault.MAGIC + "not-a-token")

    def test_legacy_image_migration_is_atomic_and_round_trips(self):
        from rama.stores import ClipboardHistory, JsonStore

        vault.set_key(Fernet.generate_key())
        image_dir = os.path.join(self.tmp.name, "clips")
        os.makedirs(image_dir)
        image_path = os.path.join(image_dir, "legacy.png")
        original = b"legacy-png-data"
        with open(image_path, "wb") as stream:
            stream.write(original)
        store = JsonStore("clipboard.json", [], encrypted=True)
        store.data.append({
            "id": "clip-1", "type": "image", "path": image_path,
            "hash": "image-hash", "time": 1,
        })
        store.save()
        self.assertTrue(store.flush())

        clips = ClipboardHistory()
        self.assertEqual(clips.image_migration_errors, [])
        with open(image_path, "rb") as stream:
            encrypted = stream.read()
        self.assertTrue(vault.is_image_encrypted(encrypted))
        self.assertEqual(vault.decrypt_image_bytes(encrypted), original)

    def test_failed_image_replace_preserves_plaintext_original(self):
        from rama.stores import ClipboardHistory

        vault.set_key(Fernet.generate_key())
        image_path = os.path.join(self.tmp.name, "legacy.png")
        original = b"original-image-bytes"
        with open(image_path, "wb") as stream:
            stream.write(original)
        with mock.patch("rama.stores.os.replace", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                ClipboardHistory._replace_with_encrypted_image(image_path, original)
        with open(image_path, "rb") as stream:
            self.assertEqual(stream.read(), original)
        self.assertEqual(os.listdir(self.tmp.name), [".datakey", "legacy.png"])

    def test_backup_clipboard_image_reencrypts_with_backup_string_key(self):
        from rama import backup

        class ClipboardStore:
            all_records = []

            def replace_records(self, records):
                self.all_records = records

        local_key, backup_key = Fernet.generate_key(), Fernet.generate_key()
        vault.set_key(local_key)
        clips = SimpleNamespace(
            store=ClipboardStore(),
            img_dir=os.path.join(self.tmp.name, "clips"),
        )
        state.CLIPS = clips
        image = vault.IMAGE_MAGIC + Fernet(backup_key).encrypt(b"backup-image")
        incoming = {
            "key": backup_key.decode("ascii"),
            "items": [{
                "id": "clip-1", "type": "image", "hash": "image-hash",
                "_content_b64": base64.b64encode(image).decode("ascii"),
            }],
        }

        backup._apply_category("clipboard", incoming, "merge", {})

        restored = clips.store.all_records[0]["path"]
        with open(restored, "rb") as stream:
            self.assertEqual(vault.decrypt_image_bytes(stream.read()), b"backup-image")
        self.assertEqual(vault.current_key(), local_key)


if __name__ == "__main__":
    unittest.main()
