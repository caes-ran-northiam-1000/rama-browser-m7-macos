"""Focused tests for safe sync migration and recovery behavior."""
import json
import os
import shutil
import unittest
from unittest import mock

from PySide6.QtCore import QObject

from rama import syncing
from rama.sync_ui import SyncManager


class SyncRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = os.path.join(os.path.dirname(__file__), ".sync-recovery-test-data")
        shutil.rmtree(self.root, ignore_errors=True)
        os.makedirs(self.root)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _provider(self, name="provider"):
        path = os.path.join(self.root, name)
        os.makedirs(path)
        return syncing.FolderProvider(name, path)

    def _write_plain(self, provider, device="old"):
        directory = os.path.join(provider.root, "devices")
        os.makedirs(directory, exist_ok=True)
        doc = {
            "format": 1,
            "device": device,
            "name": device,
            "cats": {"bookmarks": {
                "https://example.test": {
                    "rec": {"url": "https://example.test", "title": "Saved"},
                    "m": 10,
                    "d": False,
                    "b": None,
                },
            }},
        }
        path = os.path.join(directory, device + ".json")
        with open(path, "w", encoding="utf-8") as stream:
            json.dump(doc, stream)
        return path, doc

    def test_legacy_plaintext_is_reported_and_new_device_publishes_encrypted_copy(self):
        provider = self._provider()
        old_path, old_doc = self._write_plain(provider)

        docs, own, legacy_count = provider.read_documents("new", "sync phrase")
        self.assertEqual(docs, [old_doc])
        self.assertIsNone(own)
        self.assertEqual(legacy_count, 1)

        provider.write_own({
            "format": 1, "device": "new", "name": "new",
            "cats": old_doc["cats"],
        }, "sync phrase")
        with open(os.path.join(provider.root, "devices", "new.json"),
                  "r", encoding="utf-8") as stream:
            self.assertEqual(json.load(stream)["encrypted"], 1)
        with open(old_path, "r", encoding="utf-8") as stream:
            self.assertNotIn("encrypted", json.load(stream))

    def test_unreadable_remote_is_rejected_before_it_can_be_merged(self):
        provider = self._provider()
        provider.write_own({
            "format": 1, "device": "old", "cats": {"notes": {}},
        }, "old passphrase")
        with self.assertRaisesRegex(ValueError, "original passphrase"):
            provider.read_documents("new", "new passphrase")

    def test_skipped_clipboard_data_is_preserved_in_own_device_file(self):
        provider = self._provider()
        prior = {
            "format": 1,
            "device": "local",
            "cats": {
                "notes": {},
                "clipboard": {"clip1": {
                    "rec": {"id": "clip1", "text": "preserve"},
                    "m": 1, "d": False, "b": None,
                }},
            },
            "clipboard_key": "prior-key",
        }
        provider.write_own(prior, "sync phrase")
        _, previous, _ = provider.read_documents("local", "sync phrase")

        provider.write_own(
            {"format": 1, "device": "local", "cats": {"notes": {}}},
            "sync phrase",
            preserve_categories=("clipboard",),
            prior_doc=previous,
            prior_doc_checked=True,
        )
        _, updated, _ = provider.read_documents("local", "sync phrase")
        self.assertEqual(updated["cats"]["clipboard"], prior["cats"]["clipboard"])
        self.assertEqual(updated["clipboard_key"], "prior-key")

    def test_invalid_remote_document_fails_closed(self):
        provider = self._provider()
        directory = os.path.join(provider.root, "devices")
        os.makedirs(directory)
        with open(os.path.join(directory, "old.json"), "w", encoding="utf-8") as stream:
            json.dump({"device": "old", "cats": {"notes": []}}, stream)
        with self.assertRaisesRegex(ValueError, "local data was left unchanged"):
            provider.read_documents("new", "passphrase")

    def test_merge_failure_rolls_back_local_records(self):
        local = [{"id": "local", "text": "keep me"}]
        original = [dict(local[0])]
        puts = {"count": 0}

        def put(items):
            local[:] = items
            puts["count"] += 1
            if puts["count"] == 1:
                raise OSError("simulated local store failure")

        engine = syncing.SyncEngine(
            os.path.join(self.root, "sync-state.json"),
            "local",
            {"notes": (lambda: local, put)},
        )
        snap = {"notes": {
            "local": {"rec": original[0], "m": 1, "d": False, "b": None},
        }}
        remote = {
            "format": 1,
            "device": "remote",
            "cats": {"notes": {
                "remote": {
                    "rec": {"id": "remote", "text": "incoming"},
                    "m": 2,
                    "d": False,
                    "b": None,
                },
            }},
        }
        with self.assertRaisesRegex(OSError, "simulated local store failure"):
            engine.merge(["notes"], snap, [remote])
        self.assertEqual(local, original)

    def test_changing_an_existing_passphrase_is_refused_without_mutation(self):
        manager = SyncManager.__new__(SyncManager)
        QObject.__init__(manager)
        with mock.patch("rama.vault.get_sync_secret", return_value="old passphrase"), \
                mock.patch("rama.vault.set_sync_secret") as set_secret, \
                mock.patch("rama.vault.set_key") as set_key:
            with self.assertRaisesRegex(ValueError, "Keep using the old passphrase"):
                manager.set_encryption_passphrase("new passphrase")
        set_secret.assert_not_called()
        set_key.assert_not_called()

    def test_new_passphrase_cannot_replace_existing_encrypted_history(self):
        provider = self._provider()
        provider.write_own({
            "format": 1, "device": "old", "cats": {"notes": {}},
        }, "old passphrase")
        manager = SyncManager.__new__(SyncManager)
        QObject.__init__(manager)
        manager.providers = [provider]
        with mock.patch("rama.vault.get_sync_secret", return_value=None), \
                mock.patch("rama.vault.set_sync_secret") as set_secret:
            with self.assertRaisesRegex(ValueError, "Enter the passphrase"):
                manager.set_encryption_passphrase("new passphrase")
        set_secret.assert_not_called()

    def test_local_clipboard_key_mismatch_still_syncs_other_categories(self):
        class FakeEngine:
            t = {"device": "local"}

            def __init__(self):
                self.snapshot_cats = []
                self.merge_cats = []

            def snapshot(self, cats):
                self.snapshot_cats.append(list(cats))
                return {cat: {} for cat in cats}

            def merge(self, cats, snap, docs, safety_snapshot=None):
                self.merge_cats = list(cats)
                return {"applied": {}, "conflicts": 0}

            def device_doc(self, snap):
                return {"format": 1, "device": "local", "cats": snap}

            def save(self):
                pass

        class FakeProvider:
            id, name, enabled = "p", "provider", True

            def __init__(self):
                self.written = None

            def available(self):
                return True

            def read_documents(self, *_):
                return [], None, 0

            def write_own(self, doc, secret, **kwargs):
                self.written = (doc, kwargs)

        engine, provider = FakeEngine(), FakeProvider()
        manager = SyncManager.__new__(SyncManager)
        QObject.__init__(manager)
        manager.engine = engine
        manager.providers = [provider]
        manager.busy = False
        manager.categories = lambda: ["notes", "clipboard"]
        manager._run = lambda fn, cb: cb(True, fn())

        with mock.patch("rama.vault.get_sync_secret", return_value="sync phrase"), \
                mock.patch("rama.vault.current_key", return_value=b"local clipboard key"), \
                mock.patch("rama.vault.derive_sync_key", return_value=b"sync clipboard key"):
            manager.sync_now()

        self.assertEqual(engine.snapshot_cats, [["notes"], ["notes"]])
        self.assertEqual(engine.merge_cats, ["notes"])
        self.assertEqual(provider.written[1]["preserve_categories"], ("clipboard",))
        self.assertTrue(provider.written[1]["prior_doc_checked"])
        self.assertIn("Clipboard skipped", manager.status)
        self.assertIn("clipboard was left unchanged", manager.status.lower())

    def test_remote_clipboard_key_mismatch_skips_only_clipboard_and_preserves_prior_copy(self):
        class FakeEngine:
            t = {"device": "local"}

            def __init__(self):
                self.merge_cats = None

            def merge(self, cats, snap, docs, safety_snapshot=None):
                self.merge_cats = list(cats)
                return {"applied": {}, "conflicts": 0}

            def snapshot(self, cats):
                return {cat: {} for cat in cats}

            def device_doc(self, snap):
                return {"format": 1, "device": "local", "cats": snap}

            def save(self):
                pass

        class FakeProvider:
            id, name = "p", "provider"

            def __init__(self):
                self.written = None

            def write_own(self, doc, secret, **kwargs):
                self.written = kwargs

        engine, provider = FakeEngine(), FakeProvider()
        manager = SyncManager.__new__(SyncManager)
        QObject.__init__(manager)
        manager.engine, manager.busy = engine, True
        manager._run = lambda fn, cb: cb(True, fn())
        manager._merge(
            True,
            ([{"format": 1, "device": "remote",
               "cats": {"clipboard": {"clip1": {
                   "rec": {"text": "remote"}, "m": 1, "d": False, "b": None,
               }}},
               "clipboard_key": "different-key"}], {"p": {"cats": {
                   "clipboard": {"clip1": {"rec": {"text": "old"}, "m": 1,
                                           "d": False, "b": None}},
               }}}, [], 0),
            ["notes", "clipboard"], {"notes": {}, "clipboard": {}},
            [provider], "sync phrase",
        )

        self.assertEqual(engine.merge_cats, ["notes"])
        self.assertEqual(provider.written["preserve_categories"], ("clipboard",))
        self.assertIn("Clipboard skipped", manager.status)


if __name__ == "__main__":
    unittest.main()
