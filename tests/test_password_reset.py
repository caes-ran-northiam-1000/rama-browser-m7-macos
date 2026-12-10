"""Full-reset credential cleanup is restricted to Rama's password service."""
import types
import tempfile
import unittest
from unittest import mock

from rama import config, security, state


class _Settings:
    def __init__(self):
        self.values = {"pw_index": '[{"origin":"https://example.test","user":"u"}]'}

    def value(self, key, default=None, type=None):
        result = self.values.get(key, default)
        return type(result) if type is not None else result

    def setValue(self, key, value):
        self.values[key] = value

    def sync(self):
        pass


class PasswordResetTests(unittest.TestCase):
    def setUp(self):
        self.previous_settings = state.S
        state.S = _Settings()
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = mock.patch.object(config, "DATA_DIR", self.tmp.name)
        self.data_dir.start()

    def tearDown(self):
        state.S = self.previous_settings
        self.data_dir.stop()
        self.tmp.cleanup()

    def test_macos_reset_deletes_only_generic_passwords_for_exact_rama_service(self):
        framework = types.SimpleNamespace(
            kSecClass="class",
            kSecClassGenericPassword="generic-password",
            kSecAttrService="service",
            errSecSuccess=0,
            errSecItemNotFound=-25300,
            SecItemDelete=mock.Mock(return_value=0),
        )
        store = security.PasswordStore()
        store.keychain_available = True
        store.using_local_vault = False
        with mock.patch("rama.security.MAC", True), \
                mock.patch.dict("sys.modules", {"Security": framework}):
            store.clear()

        framework.SecItemDelete.assert_called_once_with({
            "class": "generic-password",
            "service": "Rama Browser",
        }, None)
        self.assertEqual(state.S.values["pw_index"], "[]")

    def test_failed_keychain_deletion_keeps_the_local_password_index(self):
        framework = types.SimpleNamespace(
            kSecClass="class",
            kSecClassGenericPassword="generic-password",
            kSecAttrService="service",
            errSecSuccess=0,
            errSecItemNotFound=-25300,
            SecItemDelete=mock.Mock(return_value=-25293),
        )
        store = security.PasswordStore()
        store.keychain_available = True
        store.using_local_vault = False
        with mock.patch("rama.security.MAC", True), \
                mock.patch.dict("sys.modules", {"Security": framework}):
            with self.assertRaisesRegex(RuntimeError, "Keychain"):
                store.clear()
        self.assertNotEqual(state.S.values["pw_index"], "[]")

    def test_password_records_are_scoped_by_browser_profile(self):
        class Keyring:
            class errors:
                class PasswordDeleteError(Exception):
                    pass

            def __init__(self):
                self.values = {}

            def set_password(self, service, account, password):
                self.values[(service, account)] = password

            def get_password(self, service, account):
                return self.values.get((service, account))

            def delete_password(self, service, account):
                self.values.pop((service, account), None)

        store = security.PasswordStore()
        store.kr = Keyring()
        store.available = True
        store.keychain_available = True
        store.using_local_vault = False
        self.assertTrue(store.save(
            "https://example.test", "person", "default secret"))
        self.assertTrue(store.save(
            "https://example.test", "person", "work secret", "work-profile"))
        self.assertEqual(
            store.get("https://example.test", "person"), "default secret")
        self.assertEqual(
            store.get("https://example.test", "person", "work-profile"),
            "work secret")
        self.assertEqual(len(store.find("https://example.test", "work-profile")), 1)
        store.remove("https://example.test", "person", "work-profile")
        self.assertEqual(
            store.get("https://example.test", "person", "work-profile"), None)
        self.assertEqual(
            store.get("https://example.test", "person"), "default secret")
        self.assertEqual(store.rows()[0]["profile_id"], "default")


if __name__ == "__main__":
    unittest.main()
