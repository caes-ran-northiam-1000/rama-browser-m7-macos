"""Tests for the isolated password-vault fallback."""
import json
import os
import stat
import tempfile
import unittest

from rama import config, security, state


class _Settings:
    def __init__(self, values=None):
        self.values = values or {}

    def value(self, key, default=None, type=None):
        result = self.values.get(key, default)
        return type(result) if type is not None else result

    def setValue(self, key, value):
        self.values[key] = value

    def sync(self):
        pass


class LocalPasswordVaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_data_dir = config.DATA_DIR
        self.old_settings = state.S
        config.DATA_DIR = self.tmp.name
        state.S = _Settings({
            "pw_index": json.dumps([{
                "origin": "https://old.example.test",
                "user": "old-user",
                "profile_id": "default",
            }]),
        })
        self.addCleanup(self._restore)

    def _restore(self):
        config.DATA_DIR = self.old_data_dir
        state.S = self.old_settings
        self.tmp.cleanup()

    def test_missing_keychain_starts_empty_vault_without_touching_old_index(self):
        store = security.PasswordStore(keychain_available=False)

        self.assertTrue(store.available)
        self.assertTrue(store.using_local_vault)
        self.assertEqual(store.rows(), [])
        self.assertEqual(len(json.loads(state.S.values["pw_index"])), 1)
        self.assertEqual(json.loads(state.S.values["pw_index_local"]), [])
        self.assertTrue(os.path.isfile(store.local_vault.path))
        mode = stat.S_IMODE(os.stat(store.local_vault.key_path).st_mode)
        self.assertEqual(mode, 0o600)

    def test_fresh_logins_are_encrypted_persisted_and_profile_scoped(self):
        store = security.PasswordStore(keychain_available=False)
        secret = "local-vault-password"
        self.assertTrue(store.save(
            "https://example.test", "person", secret, "work-profile"))
        with open(store.local_vault.path, "rb") as stream:
            self.assertNotIn(secret.encode(), stream.read())

        reopened = security.PasswordStore(keychain_available=False)
        self.assertEqual(
            reopened.get(
                "https://example.test", "person", "work-profile"),
            secret,
        )
        self.assertEqual(
            reopened.rows("work-profile")[0]["user"], "person")
        self.assertEqual(len(reopened.rows()), 1)

    def test_keychain_recovery_restores_old_and_local_login_visibility(self):
        store = security.PasswordStore(keychain_available=False)
        self.assertTrue(store.save(
            "https://new.example.test", "new-user", "new-password"))

        class Keyring:
            values = {
                ("Rama Browser", "https://old.example.test|old-user"):
                    "old-password",
            }

            def get_password(self, service, account):
                return self.values.get((service, account))

            def set_password(self, service, account, password):
                self.values[(service, account)] = password

            def delete_password(self, service, account):
                self.values.pop((service, account), None)

        recovered = security.PasswordStore(keychain_available=True)
        recovered.kr = Keyring()
        recovered.keychain_available = True
        recovered.using_local_vault = False
        recovered.available = True

        self.assertEqual(len(recovered.rows()), 2)
        self.assertEqual(
            recovered.get("https://old.example.test", "old-user"),
            "old-password",
        )
        self.assertEqual(
            recovered.get("https://new.example.test", "new-user"),
            "new-password",
        )

    def test_encrypted_backup_reads_local_vault_logins(self):
        store = security.PasswordStore(keychain_available=False)
        self.assertTrue(store.save(
            "https://example.test", "person", "backup-password"))
        previous = state.PASSWORDS
        state.PASSWORDS = store
        self.addCleanup(setattr, state, "PASSWORDS", previous)

        from rama.backup import collect_passwords

        self.assertEqual(collect_passwords(), [{
            "origin": "https://example.test",
            "user": "person",
            "profile_id": "default",
            "password": "backup-password",
        }])

    def test_missing_local_key_preserves_vault_and_does_not_replace_key(self):
        store = security.PasswordStore(keychain_available=False)
        self.assertTrue(store.save(
            "https://example.test", "person", "secret"))
        os.remove(store.local_vault.key_path)

        reopened = security.PasswordStore(keychain_available=False)

        self.assertFalse(reopened.available)
        self.assertTrue(os.path.isfile(reopened.local_vault.path))
        self.assertFalse(os.path.exists(reopened.local_vault.key_path))

    def test_clear_refuses_to_hide_old_keychain_logins(self):
        store = security.PasswordStore(keychain_available=False)
        self.assertTrue(store.save(
            "https://new.example.test", "new-user", "new-password"))

        with self.assertRaisesRegex(RuntimeError, "old Keychain is unavailable"):
            store.clear()

        self.assertEqual(len(json.loads(state.S.values["pw_index"])), 1)
        self.assertEqual(
            store.get("https://new.example.test", "new-user"), "new-password")

    def test_removing_fallback_override_keeps_old_keychain_login_hidden(self):
        store = security.PasswordStore(keychain_available=False)
        self.assertTrue(store.save(
            "https://old.example.test", "old-user", "new-password"))
        store.remove("https://old.example.test", "old-user")
        self.assertIsNone(store.get("https://old.example.test", "old-user"))

        class Keyring:
            def get_password(self, service, account):
                if account == "https://old.example.test|old-user":
                    return "old-password"
                return None

        recovered = security.PasswordStore(keychain_available=True)
        recovered.kr = Keyring()
        recovered.keychain_available = True
        recovered.using_local_vault = False
        recovered.available = True
        self.assertNotIn(
            "https://old.example.test",
            [row["origin"] for row in recovered.rows()],
        )
        self.assertIsNone(
            recovered.get("https://old.example.test", "old-user"))


if __name__ == "__main__":
    unittest.main()
