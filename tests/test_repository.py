"""Persistence location, schema migration, and tombstone behavior."""
import json
import os
import tempfile
import unittest
import uuid
from unittest import mock

from PySide6.QtWidgets import QApplication

from rama import config, state
from rama.repository import Repository, normalize_record
from rama.stores import JsonStore


class RepositoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_normalize_record_uses_uuid4_and_utc_timestamps(self):
        record = normalize_record({"id": "legacy123", "time": 1})
        self.assertEqual(uuid.UUID(record["id"]).version, 4)
        self.assertEqual(record["created_at"], "1970-01-01T00:00:01.000000+00:00")
        self.assertEqual(record["updated_at"], record["created_at"])
        self.assertFalse(record["is_deleted"])

    def test_legacy_copy_does_not_overwrite_newer_files(self):
        with tempfile.TemporaryDirectory() as root:
            old = os.path.join(root, "legacy")
            new = os.path.join(root, "app-data")
            os.makedirs(old)
            os.makedirs(new)
            with open(os.path.join(old, "old.json"), "w", encoding="utf-8") as f:
                f.write('{"old": true}')
            with open(os.path.join(old, "newer.json"), "w", encoding="utf-8") as f:
                f.write("old")
            with open(os.path.join(new, "newer.json"), "w", encoding="utf-8") as f:
                f.write("new")

            Repository.copy_tree_missing(old, new)

            self.assertTrue(os.path.isfile(os.path.join(old, "old.json")))
            self.assertEqual(Repository.read_text(os.path.join(new, "old.json")),
                             '{"old": true}')
            self.assertEqual(Repository.read_text(os.path.join(new, "newer.json")),
                             "new")

    def test_json_store_persists_schema_and_retained_tombstones(self):
        with tempfile.TemporaryDirectory() as root:
            original_dir = config.DATA_DIR
            original_stores = state.STORES
            config.DATA_DIR = root
            state.STORES = []
            try:
                store = JsonStore("records.json", [])
                store.data.append({"id": "legacy123", "title": "Keep"})
                store.save()
                store.flush()
                active = store.data[0]
                self.assertEqual(uuid.UUID(active["id"]).version, 4)
                self.assertTrue(active["created_at"].endswith("+00:00"))
                self.assertIn("updated_at", active)
                self.assertFalse(active["is_deleted"])

                store.data.clear()
                store.save()
                store.flush()
                self.assertEqual(store.data, [])
                self.assertTrue(store.all_records[0]["is_deleted"])
                with open(store.path, "r", encoding="utf-8") as f:
                    self.assertTrue(json.load(f)[0]["is_deleted"])

                reopened = JsonStore("records.json", [])
                self.assertEqual(reopened.data, [])
                self.assertTrue(reopened.all_records[0]["is_deleted"])
                reopened.purge_records([active["id"]])
                reopened.flush()
                self.assertEqual(reopened.all_records, [])
            finally:
                config.DATA_DIR = original_dir
                state.STORES = original_stores

    def test_legacy_note_id_migrates_attachment_directory_and_links(self):
        from rama import note_assets
        with tempfile.TemporaryDirectory() as root:
            original_dir = config.DATA_DIR
            original_assets = note_assets.ASSET_DIR
            original_stores = state.STORES
            config.DATA_DIR = root
            note_assets.ASSET_DIR = os.path.join(root, "notes_assets")
            state.STORES = []
            try:
                old_assets = os.path.join(note_assets.ASSET_DIR, "legacy-note")
                os.makedirs(old_assets)
                with open(os.path.join(old_assets, "image.png"), "wb") as stream:
                    stream.write(b"note image")
                with open(os.path.join(root, "notes.json"), "w", encoding="utf-8") as stream:
                    json.dump([{
                        "id": "legacy-note",
                        "html": '<a href="rama-note://legacy-note">Link</a>',
                        "attachments": [{"path": "notes_assets/legacy-note/image.png"}],
                    }], stream)

                store = JsonStore("notes.json", [])
                migrated = store.data[0]
                self.assertEqual(uuid.UUID(migrated["id"]).version, 4)
                self.assertIn(f"rama-note://{migrated['id']}", migrated["html"])
                self.assertIn(migrated["id"], migrated["attachments"][0]["path"])
                self.assertTrue(os.path.isfile(os.path.join(
                    note_assets.ASSET_DIR, migrated["id"], "image.png")))
            finally:
                config.DATA_DIR = original_dir
                note_assets.ASSET_DIR = original_assets
                state.STORES = original_stores

    def test_unreadable_encrypted_store_is_preserved(self):
        from rama import vault
        with tempfile.TemporaryDirectory() as root:
            original_dir = config.DATA_DIR
            original_stores = state.STORES
            config.DATA_DIR = root
            state.STORES = []
            path = os.path.join(root, "clipboard.json")
            original = b"encrypted history"
            with open(path, "wb") as stream:
                stream.write(original)
            try:
                with mock.patch.object(vault, "is_encrypted", return_value=True), \
                        mock.patch.object(vault, "decrypt_text",
                                          side_effect=ValueError("wrong key")):
                    store = JsonStore("clipboard.json", [], encrypted=True)
                    self.assertIsNotNone(store._load_error)
                    with self.assertLogs(level="ERROR") as logs:
                        self.assertFalse(store.flush())
                    self.assertIn("ValueError", logs.output[0])
                with open(path, "rb") as stream:
                    self.assertEqual(stream.read(), original)
                self.assertTrue(os.path.isfile(path + ".undecryptable"))
            finally:
                config.DATA_DIR = original_dir
                state.STORES = original_stores

    def test_wrong_clipboard_key_does_not_abort_store_startup(self):
        from cryptography.fernet import Fernet
        from rama import vault
        with tempfile.TemporaryDirectory() as root:
            original_dir = config.DATA_DIR
            original_stores = state.STORES
            config.DATA_DIR = root
            state.STORES = []
            path = os.path.join(root, "clipboard.json")
            original = vault.MAGIC + Fernet(Fernet.generate_key()).encrypt(
                b"[]").decode("ascii")
            with open(path, "w", encoding="utf-8") as stream:
                stream.write(original)
            try:
                with mock.patch.object(
                        vault, "cipher",
                        return_value=Fernet(Fernet.generate_key())):
                    store = JsonStore("clipboard.json", [], encrypted=True)
                    self.assertIsNotNone(store._load_error)
                    self.assertFalse(store.flush())
                with open(path, encoding="utf-8") as stream:
                    self.assertEqual(stream.read(), original)
                with open(path + ".undecryptable", encoding="utf-8") as stream:
                    self.assertEqual(stream.read(), original)
            finally:
                config.DATA_DIR = original_dir
                state.STORES = original_stores

    def test_sync_treats_model_tombstones_as_deletions(self):
        from rama.syncing import SyncEngine
        record_id = str(uuid.uuid4())
        deleted = {
            "id": record_id, "created_at": "2024-01-01T00:00:00+00:00",
            "updated_at": "2024-02-01T00:00:00+00:00", "is_deleted": True,
            "title": "Removed",
        }
        with tempfile.TemporaryDirectory() as root:
            engine = SyncEngine(
                os.path.join(root, "sync-state.json"), "device",
                accessors={"notes": (lambda: [deleted], lambda _: None)})
            snapshot = engine.snapshot(["notes"])["notes"][record_id]
            self.assertTrue(snapshot["d"])
            self.assertIsNone(snapshot["rec"])

    def test_sync_conflict_copy_has_uuid4_record_id(self):
        from rama.syncing import SyncEngine
        original = {"rec": {"id": str(uuid.uuid4()), "title": "Older"}, "m": 1}
        copy = SyncEngine._conflict_copy("notes", "note-key", original)
        self.assertEqual(uuid.UUID(copy["id"]).version, 4)
        self.assertEqual(
            copy["id"],
            SyncEngine._conflict_copy("notes", "note-key", original)["id"])

    def test_history_and_clipboard_clear_since_only_remove_recent_records(self):
        from rama.stores import ClipboardHistory, HistoryStore

        with tempfile.TemporaryDirectory() as root:
            original_dir = config.DATA_DIR
            original_stores = state.STORES
            config.DATA_DIR = root
            state.STORES = []
            try:
                history = HistoryStore()
                history.store.data[:] = [
                    {"url": "https://old.test", "time": 10},
                    {"url": "https://recent.test", "time": 99},
                ]
                history.store.save()
                history.store.flush()
                history.clear_since(50)
                self.assertEqual([r["url"] for r in history.items()],
                                 ["https://old.test"])
                self.assertEqual(
                    [r["url"] for r in history.store.all_records if r.get("is_deleted")],
                    ["https://recent.test"])

                clipboard = ClipboardHistory.__new__(ClipboardHistory)
                clipboard.store = JsonStore("clipboard.json", [])
                clipboard._drop_file = lambda _record: None
                clipboard.store.data[:] = [
                    {"id": str(uuid.uuid4()), "type": "text", "text": "old",
                     "time": 10, "hash": "old"},
                    {"id": str(uuid.uuid4()), "type": "text", "text": "recent",
                     "time": 99, "hash": "recent"},
                ]
                clipboard.store.save()
                clipboard.store.flush()
                clipboard.clear_since(50)
                self.assertEqual([r["text"] for r in clipboard.store.data], ["old"])
            finally:
                config.DATA_DIR = original_dir
                state.STORES = original_stores

    def test_history_remove_many_persists_tombstones_in_one_batch(self):
        from rama.stores import HistoryStore

        with tempfile.TemporaryDirectory() as root:
            original_dir = config.DATA_DIR
            original_stores = state.STORES
            config.DATA_DIR = root
            state.STORES = []
            try:
                history = HistoryStore()
                history.store.data[:] = [
                    {"url": "https://one.test/a", "title": "A", "time": 1},
                    {"url": "https://two.test/", "title": "B", "time": 2},
                    {"url": "https://one.test/b", "title": "C", "time": 3},
                ]
                history.store.save()
                history.store.flush()
                history.remove_many({"https://one.test/a", "https://one.test/b"})
                history.store.flush()

                self.assertEqual(
                    [record["url"] for record in history.items()],
                    ["https://two.test/"])
                self.assertEqual(
                    {record["url"] for record in history.store.all_records
                     if record.get("is_deleted")},
                    {"https://one.test/a", "https://one.test/b"})
            finally:
                config.DATA_DIR = original_dir
                state.STORES = original_stores

    def test_browsing_data_range_does_not_claim_to_time_filter_cookies_or_cache(self):
        from rama.settings_panel import SettingsPanel
        history = mock.Mock()
        clips = mock.Mock()
        clear_cookies = mock.Mock()
        clear_cache = mock.Mock()
        panel = type("PanelStub", (), {
            "_clear_cookies": staticmethod(clear_cookies),
            "_clear_cache": staticmethod(clear_cache),
        })()
        with mock.patch("rama.settings_panel.state.HISTORY", history), \
                mock.patch("rama.settings_panel.state.CLIPS", clips), \
                mock.patch.object(SettingsPanel, "_clear_cookies", clear_cookies), \
                mock.patch.object(SettingsPanel, "_clear_cache", clear_cache):
            SettingsPanel._clear_data_for_range(
                panel, 1234, {"history", "cookies", "cache"})
            history.clear_since.assert_called_once_with(1234)
            clear_cookies.assert_not_called()
            clear_cache.assert_not_called()

            SettingsPanel._clear_data_for_range(
                panel, None, {"history", "cookies", "cache"})
            history.clear_since.assert_called_with(None)
            clear_cookies.assert_called_once()
            clear_cache.assert_called_once()


if __name__ == "__main__":
    unittest.main()
