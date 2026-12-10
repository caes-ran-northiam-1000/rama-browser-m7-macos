"""Tests for local profile password access."""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


class ProfileAccessTests(unittest.TestCase):
    def setUp(self):
        self.profile = {"id": "work", "name": "Work"}
        self.book = SimpleNamespace(
            get=lambda _profile_id: self.profile,
            store=SimpleNamespace(save=mock.Mock()),
        )
        self.book_patcher = mock.patch(
            "rama.profiles.book", return_value=self.book)
        self.book_patcher.start()
        self.addCleanup(self.book_patcher.stop)

    def test_password_is_salted_and_never_stored_in_plaintext(self):
        from rama import profile_access

        profile_access.set_password("work", "a sufficiently long password")
        verifier = self.profile["password_access"]
        self.assertNotIn("password", str(verifier))
        self.assertNotIn("a sufficiently long password", str(verifier))
        self.assertTrue(profile_access.verify_password(
            self.profile, "a sufficiently long password"))
        self.assertFalse(profile_access.verify_password(
            self.profile, "incorrect password"))
        self.assertTrue(profile_access.has_password(self.profile))

    def test_password_update_and_removal_require_current_password(self):
        from rama import profile_access

        profile_access.set_password("work", "first secure password")
        first_salt = self.profile["password_access"]["salt"]
        with self.assertRaisesRegex(ValueError, "current profile password"):
            profile_access.set_password(
                "work", "second secure password", "wrong password")
        profile_access.set_password(
            "work", "second secure password", "first secure password")
        self.assertNotEqual(first_salt, self.profile["password_access"]["salt"])
        self.assertTrue(profile_access.verify_password(
            self.profile, "second secure password"))
        with self.assertRaisesRegex(ValueError, "current profile password"):
            profile_access.clear_password("work", "wrong password")
        profile_access.clear_password("work", "second secure password")
        self.assertFalse(profile_access.has_password(self.profile))

    def test_password_requires_minimum_length(self):
        from rama import profile_access

        with self.assertRaisesRegex(ValueError, "at least 8 characters"):
            profile_access.set_password("work", "short")

    def test_profile_unlock_can_be_cancelled_or_verified(self):
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        from rama import profile_access

        profile_access.set_password("work", "a sufficiently long password")
        with mock.patch.object(
                QInputDialog, "getText",
                return_value=("wrong password", True)), \
                mock.patch.object(QMessageBox, "warning"):
            self.assertFalse(profile_access.request_unlock(self.profile))
        with mock.patch.object(
                QInputDialog, "getText",
                return_value=("a sufficiently long password", True)):
            self.assertTrue(profile_access.request_unlock(self.profile))
        with mock.patch.object(
                QInputDialog, "getText", return_value=("", False)):
            self.assertFalse(profile_access.request_unlock(self.profile))


if __name__ == "__main__":
    unittest.main()
