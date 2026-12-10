"""Focused tests for portable attachments and encrypted sync records."""
import os
import shutil
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace

from rama import backup, note_assets, syncing


class NoteAssetTests(unittest.TestCase):
    def test_attachment_round_trip(self):
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.object(note_assets, "ASSET_DIR", root):
                path = note_assets.save_asset("note1", "image.png", b"image bytes")
                note = {"id": "note1", "html": "", "attachments": [
                    {"name": "Image", "path": path}]}
                exported = note_assets.export_notes([note])
                os.remove(note_assets.asset_path("note1", "image.png"))
                restored = note_assets.import_notes(exported)
                self.assertEqual(restored[0]["attachments"][0]["name"], "Image")
                self.assertNotIn("_content_b64", restored[0]["attachments"][0])
                with open(note_assets.asset_path("note1", "image.png"), "rb") as stream:
                    self.assertEqual(stream.read(), b"image bytes")

    def test_attachment_path_rejects_traversal(self):
        with self.assertRaises(ValueError):
            note_assets.asset_path("../outside", "image.png")
        with self.assertRaises(ValueError):
            note_assets.asset_path("note1", "../outside")


class SyncEncryptionTests(unittest.TestCase):
    def test_encrypted_document_round_trip_and_wrong_secret(self):
        document = {"format": 1, "device": "device1", "cats": {"notes": {}}}
        envelope = syncing.encrypt_doc(document, "correct horse battery")
        self.assertNotIn("notes", str(envelope))
        self.assertEqual(syncing.decrypt_doc(envelope, "correct horse battery"), document)
        with self.assertRaisesRegex(ValueError, "passphrase is incorrect"):
            syncing.decrypt_doc(envelope, "wrong passphrase")

    def test_legacy_plaintext_document_is_readable_for_migration(self):
        document = {"format": 1, "device": "device1", "cats": {}}
        self.assertIs(syncing.decrypt_doc(document, None), document)

    def test_folder_provider_stores_only_encrypted_documents(self):
        document = {"format": 1, "device": "device1", "cats": {"notes": {}}}
        with tempfile.TemporaryDirectory() as root:
            provider = syncing.FolderProvider("test", root)
            provider.write_own(document, "sync passphrase")
            path = os.path.join(provider.root, "devices", "device1.json")
            with open(path, "rb") as stream:
                self.assertNotIn(b'"notes"', stream.read())
            self.assertEqual(provider.read_remotes("device2", "sync passphrase"),
                             [document])
            with self.assertRaisesRegex(ValueError, "passphrase is incorrect"):
                provider.read_remotes("device2", "wrong passphrase")


class BackupClipboardTests(unittest.TestCase):
    def test_clipboard_key_is_inside_encrypted_backup(self):
        from cryptography.fernet import Fernet
        data = {"items": [{"id": "clip1", "type": "text", "text": "private text",
                           "hash": "hash1"}], "key": Fernet.generate_key().decode("ascii")}
        with tempfile.TemporaryDirectory() as root:
            fake_settings = SimpleNamespace(setValue=mock.Mock(), sync=mock.Mock())
            with mock.patch.object(backup, "collect", return_value=data), \
                    mock.patch.object(backup.state, "S", fake_settings), \
                    mock.patch.object(backup.state, "STORES", []):
                path = os.path.join(root, "clipboard.ramabackup")
                backup.create_backup(path, ["clipboard"], "passphrase123")
                with open(path, "rb") as stream:
                    encrypted = stream.read()
                self.assertNotIn(b"private text", encrypted)
                header, staging, payload = backup.decrypt_to_staging(path, "passphrase123")
                try:
                    self.assertEqual(backup.validate(payload, header), [])
                    self.assertEqual(payload["categories"]["clipboard"]["data"]["key"],
                                     data["key"])
                finally:
                    shutil.rmtree(staging)


if __name__ == "__main__":
    unittest.main()
