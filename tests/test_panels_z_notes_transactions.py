"""Transactional restore and attachment management regressions."""
import base64
import json
import os
import shutil
import unittest
import uuid
from unittest import mock

from rama import backup, note_assets, state


class _Changed:
    def connect(self, _callback):
        pass

    def emit(self, _origin):
        pass


class _NotesStore:
    def __init__(self, path, data):
        self.path = path
        self.data = data
        self.changed = _Changed()

    def save(self, origin=None):
        pass

    def flush(self):
        with open(self.path, "w", encoding="utf-8") as stream:
            json.dump(self.data, stream)


class NotesTransactionTests(unittest.TestCase):
    def setUp(self):
        self.root = os.path.join(
            os.getcwd(), "tests", ".notes-transaction-" + uuid.uuid4().hex)
        os.makedirs(self.root)
        self.assets = os.path.join(self.root, "notes_assets")
        self.previous_notes = state.NOTES

    def tearDown(self):
        state.NOTES = self.previous_notes
        shutil.rmtree(self.root, ignore_errors=True)

    def test_import_failure_restores_overwritten_files_and_removes_new_files(self):
        with mock.patch.object(note_assets, "ASSET_DIR", self.assets):
            note_assets.save_asset("note-a", "existing.png", b"before")
            portable = [{
                "id": "note-a", "html": "",
                "attachments": [
                    {"path": "notes_assets/note-a/existing.png",
                     "_content_b64": base64.b64encode(b"after").decode()},
                    {"path": "notes_assets/note-a/new.png",
                     "_content_b64": base64.b64encode(b"new").decode()},
                ],
            }]
            save_asset = note_assets.save_asset
            calls = 0

            def failing_save(note_id, filename, data):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise OSError("injected write failure")
                return save_asset(note_id, filename, data)

            with mock.patch.object(note_assets, "save_asset",
                                   side_effect=failing_save):
                with self.assertRaises(OSError):
                    note_assets.import_notes(portable)
            with open(note_assets.asset_path("note-a", "existing.png"), "rb") as stream:
                self.assertEqual(stream.read(), b"before")
            self.assertFalse(os.path.exists(
                note_assets.asset_path("note-a", "new.png")))

    def test_losing_merge_does_not_replace_attachment_bytes(self):
        original = {"id": "note-a", "html": "local", "time": 20,
                    "attachments": [{"path": "notes_assets/note-a/file.bin"}]}
        store = _NotesStore(os.path.join(self.root, "notes.json"), [original])
        state.NOTES = store
        with mock.patch.object(note_assets, "ASSET_DIR", self.assets), \
                mock.patch.object(backup, "_verify", return_value=True):
            note_assets.save_asset("note-a", "file.bin", b"local")
            data = [{"id": "note-a", "html": "older", "time": 10,
                     "attachments": [{
                         "path": "notes_assets/note-a/file.bin",
                         "_content_b64": base64.b64encode(b"remote").decode(),
                     }]}]
            backup._apply_notes_category(data, "merge", {}, store)
            with open(note_assets.asset_path("note-a", "file.bin"), "rb") as stream:
                self.assertEqual(stream.read(), b"local")
            self.assertEqual(store.data[0]["html"], "local")

    def test_later_restore_failure_rolls_back_notes_and_asset_tree(self):
        old_note = {"id": "note-a", "html": "before", "time": 1,
                    "attachments": [{"path": "notes_assets/note-a/file.bin"}]}
        store = _NotesStore(os.path.join(self.root, "notes.json"), [old_note])
        state.NOTES = store
        with mock.patch.object(note_assets, "ASSET_DIR", self.assets):
            note_assets.save_asset("note-a", "file.bin", b"before")
            store.flush()
            incoming = [{"id": "note-b", "html": "after", "time": 2,
                         "attachments": [{
                             "path": "notes_assets/note-b/new.bin",
                             "_content_b64": base64.b64encode(b"after").decode(),
                         }]}]
            categories = {
                "notes": {"data": incoming, "sha256": backup._digest(incoming)},
                "tasks": {"data": {"tasks": [], "lists": []},
                          "sha256": backup._digest({"tasks": [], "lists": []})},
            }
            payload = {"categories": categories}
            staging = os.path.join(self.root, "staging")
            os.makedirs(staging)
            for category, entry in categories.items():
                with open(os.path.join(staging, category + ".json"), "w",
                          encoding="utf-8") as stream:
                    json.dump(entry["data"], stream)
            original_apply = backup._apply_category

            def fail_after_notes(category, data, mode, stats):
                if category == "tasks":
                    raise OSError("injected later-category failure")
                return original_apply(category, data, mode, stats)

            with mock.patch.object(backup, "snapshot_current", return_value="unused"), \
                    mock.patch.object(backup, "rollback"), \
                    mock.patch.object(backup, "_verify", return_value=True), \
                    mock.patch.object(backup, "_apply_category",
                                      side_effect=fail_after_notes):
                with self.assertRaisesRegex(backup.RestoreError, "rolled back"):
                    backup.restore("unused", "secret", ["notes", "tasks"],
                                   mode="replace",
                                   staged=({}, staging, payload))
            self.assertEqual(store.data, [old_note])
            self.assertTrue(os.path.isfile(
                note_assets.asset_path("note-a", "file.bin")))
            self.assertFalse(os.path.exists(
                note_assets.asset_path("note-b", "new.bin")))
            with open(note_assets.asset_path("note-a", "file.bin"), "rb") as stream:
                self.assertEqual(stream.read(), b"before")
            with open(store.path, "r", encoding="utf-8") as stream:
                self.assertEqual(json.load(stream), [old_note])


class NotesAttachmentUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            cls.app = None
            return
        cls.app = QApplication.instance() or QApplication([])

    def test_rename_and_remove_attachment_persist_and_clean_asset(self):
        if self.app is None:
            self.skipTest("PySide6 is not installed")
        from types import SimpleNamespace
        from rama.notes_panel import NotesPanel

        root = os.path.join(
            os.getcwd(), "tests", ".notes-ui-" + uuid.uuid4().hex)
        os.makedirs(root)
        previous_notes = state.NOTES
        previous_theme = dict(state.THEME)
        assets = os.path.join(root, "notes_assets")
        path = os.path.join(root, "notes.json")
        note = {"id": "ui-note", "html": (
            '<p><a href="rama-attachment://ui-note/file.pdf">file.pdf</a></p>'),
            "title": "Attachment test", "time": 1, "attachments": [
                {"name": "file.pdf", "path": "notes_assets/ui-note/file.pdf"}]}
        store = _NotesStore(path, [note])
        state.NOTES = store
        state.THEME.update({"name": "light", "accent": "#0a84ff", "danger": "#ff453a"})
        window = SimpleNamespace(
            current_profile_info=lambda: {"name": "Tester", "color": "#888888"},
            private=False, show_web=lambda: None)
        try:
            with mock.patch.object(note_assets, "ASSET_DIR", assets):
                note_assets.save_asset("ui-note", "file.pdf", b"contents")
                panel = NotesPanel(window)
                self.app.processEvents()
                self.assertTrue(panel.rename_attachment(
                    "ui-note", "notes_assets/ui-note/file.pdf", "renamed.pdf"))
                self.assertEqual(store.data[0]["attachments"][0]["name"], "renamed.pdf")
                panel.editor.setHtml("<p>Attachment removed while editing.</p>")
                panel._commit()
                self.assertEqual(store.data[0]["attachments"], [])
                self.assertFalse(os.path.exists(
                    note_assets.asset_path("ui-note", "file.pdf")))
                store.data[0]["attachments"] = [{
                    "name": "renamed.pdf",
                    "path": "notes_assets/ui-note/file.pdf",
                }]
                store.data[0]["html"] = (
                    '<p><a href="rama-attachment://ui-note/file.pdf">'
                    'renamed.pdf</a></p>')
                store.flush()
                note_assets.save_asset("ui-note", "file.pdf", b"contents")
                panel._load("ui-note")
                self.assertTrue(panel.remove_attachment(
                    "ui-note", "notes_assets/ui-note/file.pdf"))
                self.assertEqual(store.data[0]["attachments"], [])
                self.assertFalse(os.path.exists(
                    note_assets.asset_path("ui-note", "file.pdf")))
                store.data[0]["attachments"] = [{
                    "name": "renamed.pdf",
                    "path": "notes_assets/ui-note/file.pdf",
                }]
                store.flush()
                note_assets.save_asset("ui-note", "file.pdf", b"contents")
                from PySide6.QtWidgets import QMessageBox
                with mock.patch.object(QMessageBox, "question",
                                       return_value=QMessageBox.StandardButton.Yes):
                    panel.delete_note("ui-note")
                self.assertEqual(store.data, [])
                self.assertFalse(os.path.exists(
                    note_assets.asset_path("ui-note", "file.pdf")))
                panel.close()
                panel.deleteLater()
                self.app.processEvents()
        finally:
            state.NOTES = previous_notes
            state.THEME.clear()
            state.THEME.update(previous_theme)
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
