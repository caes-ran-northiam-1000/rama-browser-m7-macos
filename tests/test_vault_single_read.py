"""The vault must not hit the macOS Keychain more than once per launch."""
import os
import tempfile
import unittest
from unittest import mock

from cryptography.fernet import Fernet

from rama import config, state, vault


class VaultSingleReadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_vault_dir = vault.DATA_DIR
        self.old_config_dir = config.DATA_DIR
        self.old_settings = state.S
        self.old_fernet, self.old_tried = vault._fernet, vault._tried
        self.old_status = vault._last_status
        vault.DATA_DIR = config.DATA_DIR = self.tmp.name
        vault._fernet, vault._tried, vault._last_status = None, False, None
        self.key = Fernet.generate_key()
        path = os.path.join(self.tmp.name, ".datakey")
        with open(path, "wb") as stream:
            stream.write(self.key)
        os.chmod(path, 0o600)
        self.addCleanup(self._restore)

    def _restore(self):
        vault.DATA_DIR = self.old_vault_dir
        config.DATA_DIR = self.old_config_dir
        state.S = self.old_settings
        vault._fernet, vault._tried = self.old_fernet, self.old_tried
        vault._last_status = self.old_status
        self.tmp.cleanup()

    def test_cipher_and_status_share_one_keychain_read(self):
        with mock.patch("keyring.get_password", return_value=self.key.decode("ascii")) as get, \
                mock.patch("keyring.set_password") as set_password:
            self.assertIsNotNone(vault.cipher())
            status = vault.cipher_status()

        self.assertEqual(get.call_count, 1)
        set_password.assert_not_called()
        self.assertEqual(status["state"], "available")
        self.assertEqual(status["source"], "file")

    def test_cipher_status_falls_back_when_no_key_was_loaded(self):
        with mock.patch("keyring.get_password", return_value=None):
            status = vault.cipher_status()
        self.assertEqual(status["state"], "available")


if __name__ == "__main__":
    unittest.main()
