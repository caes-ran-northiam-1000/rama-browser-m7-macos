"""Persistence, backup/sync, and activation behavior for saved Workspaces."""
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication


class _ProfileBook:
    def __init__(self):
        self.records = [
            {"id": "profile-default", "name": "Me", "color": "#123456"},
            {"id": "profile-work", "name": "Work", "color": "#654321"},
        ]

    def items(self):
        return self.records


class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from rama import config, state
        from rama.stores import JsonStore
        self.old_dir = config.DATA_DIR
        self.old_workspaces = state.WORKSPACES
        self.old_profile_book = state.PROFILE_BOOK
        self.old_stores = state.STORES
        self.root = tempfile.TemporaryDirectory()
        config.DATA_DIR = self.root.name
        state.STORES = []
        state.WORKSPACES = JsonStore("workspaces.json", [])
        self.addCleanup(self._restore_state)

    def _restore_state(self):
        from rama import config, state
        config.DATA_DIR = self.old_dir
        state.WORKSPACES = self.old_workspaces
        state.PROFILE_BOOK = self.old_profile_book
        state.STORES = self.old_stores
        self.root.cleanup()

    @staticmethod
    def _window(profile_name="Me", profile_id="default"):
        return SimpleNamespace(
            private=False,
            workspace_id=None,
            profile_id=profile_id,
            views={1: object()},
            current_profile_info=lambda: {
                "id": profile_id, "name": profile_name, "color": "#123456"},
            snapshot=lambda: {
                "tabs": [{"id": "tab-1", "url": "https://example.test",
                          "title": "Example", "pinned": True, "group": "Research"}],
                "active": 0,
                "groups": {"Research": {"color": "#123456", "collapsed": False}},
            },
        )

    def test_create_update_rename_and_delete_workspace(self):
        from rama import state, workspaces
        window = self._window()
        record = workspaces.create(window, "Research")
        workspace_id = record["id"]
        self.assertEqual(window.workspace_id, workspace_id)
        self.assertEqual(record["tabs"][0]["url"], "https://example.test")
        self.assertEqual([item["name"] for item in workspaces.items("Me")],
                         ["Research"])
        self.assertEqual(workspaces.items("Work"), [])

        original_updated = record["updated_at"]
        with mock.patch("rama.workspaces.utc_now", return_value="later"):
            workspaces.update_active(window)
        self.assertEqual(record["updated_at"], original_updated)

        window.snapshot = lambda: {
            "tabs": [{"id": "tab-2", "url": "https://updated.test"}],
            "active": 0,
            "groups": {},
        }
        with mock.patch("rama.workspaces.utc_now", return_value="later"):
            workspaces.update_active(window)
        self.assertEqual(
            workspaces.find(workspace_id)["tabs"][0]["url"],
            "https://updated.test")
        workspaces.rename(workspace_id, "Reading")
        self.assertEqual(workspaces.find(workspace_id)["name"], "Reading")
        self.assertTrue(workspaces.delete(workspace_id))
        self.assertEqual(workspaces.items(), [])
        self.assertTrue(state.WORKSPACES.flush())

    def test_private_windows_and_duplicate_names_are_rejected(self):
        from rama import workspaces
        window = self._window()
        workspaces.create(window, "Research")
        with self.assertRaisesRegex(ValueError, "already exists"):
            workspaces.create(self._window(), "research")
        private = self._window()
        private.private = True
        with self.assertRaisesRegex(ValueError, "Incognito"):
            workspaces.create(private, "Private")

    def test_profile_rename_updates_portable_workspace_reference(self):
        from rama import state, workspaces
        state.PROFILE_BOOK = _ProfileBook()
        window = self._window()
        record = workspaces.create(window, "Research")
        with mock.patch("rama.workspaces.utc_now",
                        return_value="2099-01-01T00:00:00+00:00"):
            workspaces.profile_renamed("profile-default", "Personal")
        updated = workspaces.find(record["id"])
        self.assertEqual(updated["profile_name"], "Personal")
        self.assertEqual(
            updated["updated_at"], "2099-01-01T00:00:00.000000+00:00")

    def test_workspace_backup_category_validates_and_merges_newer_snapshot(self):
        from rama import backup
        newer = {
            "id": "workspace-1", "name": "Research", "profile_name": "Me",
            "tabs": [{"url": "https://new.example"}], "groups": {},
            "updated_at": "2026-02-01T00:00:00+00:00",
        }
        older = dict(newer, tabs=[{"url": "https://old.example"}],
                     updated_at="2025-02-01T00:00:00+00:00")
        merged, added, updated = backup.merge_list(
            "workspaces", [older], [newer])
        self.assertEqual((added, updated), (0, 1))
        self.assertEqual(merged[0]["tabs"][0]["url"], "https://new.example")

        payload = {"categories": {"workspaces": {
            "data": [newer], "sha256": backup._digest([newer])}}}
        self.assertEqual(backup.validate(payload, {}), [])
        self.assertIn("workspaces", backup.SUPPORTED)
        self.assertIn("workspaces", backup.DEFAULT_ON)

    def test_workspace_backup_restore_replaces_saved_setups(self):
        from rama import backup, state
        incoming = {
            "id": "workspace-restore", "name": "Restored",
            "profile_name": "Me", "profile_id": "default",
            "tabs": [{"url": "https://restored.example"}], "groups": {},
            "active": 0, "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00", "is_deleted": False,
        }
        stats = {}
        backup._apply_category("workspaces", [incoming], "replace", stats)
        self.assertEqual(stats["workspaces"], 1)
        self.assertEqual(state.WORKSPACES.data[0]["name"], "Restored")
        self.assertTrue(backup._verify("workspaces"))

    def test_sync_includes_workspace_records_and_category(self):
        from rama import state, syncing
        record = {
            "id": "workspace-1", "name": "Research", "profile_name": "Me",
            "tabs": [{"url": "https://example.test"}], "groups": {},
        }
        state.WORKSPACES.replace_records([record])
        getter, setter = syncing.default_accessors()["workspaces"]
        self.assertEqual(getter()[0]["name"], "Research")
        setter([dict(record, name="Updated")])
        self.assertEqual(state.WORKSPACES.data[0]["name"], "Updated")
        self.assertIn("workspaces", syncing.DEFAULT_CATS)

    def test_activation_switches_profile_and_replaces_tabs_without_closing_history(self):
        from rama.browser import BrowserWindow
        from rama import profiles

        fake = SimpleNamespace(
            private=False, workspace_id=None, profile_id="default", views={1: object()},
            tab_groups={}, tabbar=SimpleNamespace(
                blockSignals=mock.Mock()),
            current_profile_info=lambda: {"name": "Me"},
            close_tab=mock.Mock(),
            refresh_profile_button=mock.Mock(),
            setWindowTitle=mock.Mock(),
            restore=mock.Mock(),
            flash=mock.Mock(),
        )
        book = _ProfileBook()
        record = {
            "id": "workspace-2", "name": "Work setup", "profile_name": "Work",
            "tabs": [{"id": "tab-2", "url": "https://work.example",
                      "title": "Work", "pinned": False, "group": ""}],
            "active": 0, "groups": {},
        }
        with mock.patch.object(profiles, "book", return_value=book), \
                mock.patch.object(profiles, "get_profile", return_value="work-profile"), \
                mock.patch("rama.workspaces.update_active"), \
                mock.patch("rama.browser.schedule_session_save"):
            self.assertTrue(BrowserWindow.activate_workspace(fake, record))

        self.assertEqual(fake.close_tab.call_args_list[0].args, (1,))
        self.assertEqual(fake.close_tab.call_args_list[0].kwargs,
                         {"remember": False, "ensure_tab": False})
        self.assertEqual(fake.profile_id, "profile-work")
        self.assertEqual(fake.profile, "work-profile")
        self.assertEqual(fake.workspace_id, "workspace-2")
        fake.restore.assert_called_once_with({
            "tabs": record["tabs"], "groups": {}, "active": 0,
        })


if __name__ == "__main__":
    unittest.main()
