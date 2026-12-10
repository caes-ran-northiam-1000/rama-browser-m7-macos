"""Persistent data: JSON stores, history, bookmarks, clipboard history."""
import copy
import hashlib
import importlib
import json
import logging
import os
import tempfile
import time
from datetime import datetime

from cryptography.fernet import InvalidToken
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QTimer, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from . import state
from .config import MAX_CLIPS, MAX_HISTORY
from .repository import Repository, normalize_records, utc_now
from .startup_trace import timed_stage, trace
from .util import is_internal, new_id, pref_bool


def _data_dir():
    return importlib.import_module("rama.config").DATA_DIR


def _record_is_since(record, cutoff):
    timestamp = record.get("time")
    if not isinstance(timestamp, (int, float)):
        try:
            timestamp = datetime.fromisoformat(
                record["created_at"].replace("Z", "+00:00")).timestamp()
        except (KeyError, TypeError, ValueError):
            return False
    return timestamp >= cutoff


class JsonStore(QObject):
    """List/dict persisted to a JSON file (debounced, atomic writes).
    encrypted=True stores the file encrypted at rest (see vault.py)."""
    changed = Signal(object)

    def __init__(self, filename, default, encrypted=False, id_references=None):
        super().__init__()
        self.path = os.path.join(_data_dir(), filename)
        self.encrypted = encrypted
        self.data = default
        self._tombstones = []
        self._active_snapshot = {}
        self._prior_records = {}
        self.id_mapping = {}
        self.id_references = id_references or {}
        self._load_error = None
        self._load_error_reported = False
        migrate = False
        try:
            raw = Repository.read_text(self.path)
            if encrypted:
                from .vault import decrypt_text, is_encrypted
                migrate = not is_encrypted(raw)
                raw = decrypt_text(raw)
            loaded = json.loads(raw)
            if isinstance(default, list):
                if not isinstance(loaded, list):
                    raise ValueError(f"Expected a list in JSON store {self.path}")
                id_mapping = {}
                normalized = normalize_records(loaded, id_mapping)
                self.id_mapping.update(id_mapping)
                self._rewrite_references(normalized)
                if filename == "clipboard.json":
                    settings = importlib.import_module("rama.config")
                    legacy_root = os.path.abspath(settings.LEGACY_DATA_DIR)
                    for record in normalized:
                        if not isinstance(record, dict):
                            continue
                        old_path = record.get("path")
                        if not isinstance(old_path, str):
                            continue
                        absolute_path = os.path.abspath(old_path)
                        try:
                            if os.path.commonpath((legacy_root, absolute_path)) != legacy_root:
                                continue
                        except ValueError:
                            continue
                        new_path = os.path.join(
                            _data_dir(), os.path.relpath(absolute_path, legacy_root))
                        if os.path.isfile(new_path):
                            record["path"] = new_path
                            migrate = True
                if filename == "notes.json" and id_mapping:
                    from . import note_assets
                    for old_id, new_record_id in id_mapping.items():
                        note_assets.migrate_note_owner(old_id, new_record_id)
                        for record in normalized:
                            if isinstance(record, dict):
                                record["html"] = str(record.get("html", "")).replace(
                                    f"rama-note://{old_id}",
                                    f"rama-note://{new_record_id}")
                                for attachment in record.get("attachments", []):
                                    if isinstance(attachment, dict):
                                        attachment["path"] = str(
                                            attachment.get("path", "")).replace(
                                                old_id, new_record_id)
                self._tombstones = [r for r in normalized
                                    if isinstance(r, dict) and r.get("is_deleted")]
                self.data = [r for r in normalized
                             if not isinstance(r, dict) or not r.get("is_deleted")]
                migrate = migrate or normalized != loaded
            else:
                self.data = loaded
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, InvalidToken) as exc:
            if encrypted and os.path.exists(self.path):     # keep an undecryptable file
                import shutil
                shutil.copy2(self.path, self.path + ".undecryptable")
                self._load_error = exc
            else:
                raise
        self._capture_active_snapshot()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self.flush)
        state.STORES.append(self)
        if migrate:                        # legacy plain file -> encrypted now
            self.flush()

    def _capture_active_snapshot(self):
        self._prior_records = {
            record["id"]: copy.deepcopy(record)
            for record in self.data if isinstance(record, dict) and record.get("id")
        }
        self._active_snapshot = {
            record["id"]: json.dumps(record, sort_keys=True, default=str)
            for record in self.data if isinstance(record, dict) and record.get("id")
        }

    def _materialize_pending_deletions(self):
        if not isinstance(self.data, list):
            return
        active_ids = {record.get("id") for record in self.data
                      if isinstance(record, dict)}
        tombstone_ids = {record.get("id") for record in self._tombstones}
        now = utc_now()
        for rid, prior in self._prior_records.items():
            if rid in active_ids or rid in tombstone_ids:
                continue
            deleted = copy.deepcopy(prior)
            deleted.update(is_deleted=True, updated_at=now)
            self._tombstones.append(deleted)

    def mark_persisted(self):
        """Reset the change baseline after an external transactional restore."""
        self._capture_active_snapshot()

    def _rewrite_references(self, records):
        if not self.id_references:
            return
        for record in records:
            if isinstance(record, dict):
                for field in ("list", "list_id", "listId"):
                    if record.get(field) in self.id_references:
                        record[field] = self.id_references[record[field]]

    @property
    def all_records(self):
        """Return active records and retained tombstones for backup/sync."""
        self._materialize_pending_deletions()
        return list(self.data) + list(self._tombstones)

    def replace_records(self, records):
        id_mapping = {}
        normalized = normalize_records(records, id_mapping)
        self.id_mapping.update(id_mapping)
        self._rewrite_references(normalized)
        if not isinstance(normalized, list):
            raise ValueError("A record collection must be a list.")
        self.data[:] = [r for r in normalized
                        if not isinstance(r, dict) or not r.get("is_deleted")]
        self._tombstones = [r for r in normalized
                            if isinstance(r, dict) and r.get("is_deleted")]
        self.save()

    def purge_records(self, record_ids):
        ids = set(record_ids)
        self._tombstones = [r for r in self._tombstones if r.get("id") not in ids]
        for rid in ids:
            self._prior_records.pop(rid, None)
        self.save()

    def purge_all(self):
        self.data.clear()
        self._tombstones.clear()
        self._prior_records.clear()
        self.save()

    def save(self, origin=None, notify=True):
        if isinstance(self.data, list):
            id_mapping = {}
            self.data[:] = normalize_records(self.data, id_mapping)
            self.id_mapping.update(id_mapping)
            self._rewrite_references(self.data)
            self._materialize_pending_deletions()
        self._timer.start()
        if notify:
            self.changed.emit(origin)

    def flush(self):
        self._timer.stop()
        if self._load_error is not None:
            if not self._load_error_reported:
                logging.error(
                    "Refusing to overwrite unreadable store %s (%s): %s",
                    self.path, type(self._load_error).__name__,
                    self._load_error)
                self._load_error_reported = True
            return False
        if not isinstance(self.data, list):
            Repository.write_json(self.path, self.data)
            return True
        active = normalize_records(self.data)
        previous = self._prior_records
        now = utc_now()
        for record in active:
            if not isinstance(record, dict):
                continue
            prior = previous.get(record["id"])
            if prior:
                before = dict(prior)
                after = dict(record)
                before.pop("updated_at", None)
                after.pop("updated_at", None)
                if before != after:
                    record["updated_at"] = now
            record["is_deleted"] = False
        current_ids = {r["id"] for r in active if isinstance(r, dict)}
        for rid, prior in previous.items():
            if rid not in current_ids and not prior.get("is_deleted"):
                deleted = normalize_records([prior])[0]
                deleted.update(is_deleted=True, updated_at=now)
                self._tombstones = [r for r in self._tombstones
                                    if r.get("id") != rid]
                self._tombstones.append(deleted)
        # Keep at most one copy of each retained record ID.
        active_by_id = {r["id"]: r for r in active if isinstance(r, dict)}
        tombstones_by_id = {r["id"]: r for r in self._tombstones if r.get("id")}
        records = list(active_by_id.values()) + [
            record for rid, record in tombstones_by_id.items()
            if rid not in active_by_id
        ]
        text = json.dumps(records)
        if self.encrypted:
            from .vault import encrypt_text
            text = encrypt_text(text)
        Repository.write_text(self.path, text)
        self._tombstones = [r for r in records if r.get("is_deleted")]
        self.data[:] = [r for r in records if not r.get("is_deleted")]
        self._capture_active_snapshot()
        return True

    def verify(self):
        persisted = Repository.read_text(self.path)
        if self.encrypted:
            from .vault import decrypt_text
            persisted = decrypt_text(persisted)
        return json.loads(persisted) == self.all_records


def flush_all_stores():
    for s in state.STORES:
        s.flush()


class HistoryStore:
    def __init__(self):
        self.store = JsonStore("history.json", [])
        if not isinstance(self.store.data, list):
            self.store.data = []

    def add(self, url, title):
        if is_internal(url):
            return
        d = self.store.data
        if d and d[0]["url"] == url:
            d[0].update(title=title or d[0].get("title", ""), time=time.time())
        else:
            d.insert(0, {"url": url, "title": title or "", "time": time.time()})
            del d[MAX_HISTORY:]
        self.store.save()

    def items(self):
        return self.store.data

    def recent_urls(self, n):
        seen, out = set(), []
        for r in self.store.data:
            if r["url"] not in seen:
                seen.add(r["url"])
                out.append(r)
            if len(out) >= n:
                break
        return out

    def most_visited(self, n):
        counts = {}
        for r in self.store.data:
            host = r["url"].split("/")[2] if r["url"].count("/") >= 2 else r["url"]
            c = counts.setdefault(host, {"n": 0, "url": r["url"],
                                         "title": r.get("title", "")})
            c["n"] += 1
        return sorted(counts.values(), key=lambda c: -c["n"])[:n]

    def remove(self, url):
        self.store.data[:] = [r for r in self.store.data if r["url"] != url]
        self.store.save()

    def remove_many(self, urls):
        """Remove matching visits in one save, preserving sync tombstones."""
        urls = set(urls)
        if not urls:
            return
        previous_count = len(self.store.data)
        self.store.data[:] = [
            record for record in self.store.data
            if record.get("url") not in urls
        ]
        if len(self.store.data) != previous_count:
            self.store.save()

    def clear(self):
        self.store.purge_all()

    def clear_since(self, cutoff):
        if cutoff is None:
            self.clear()
            return
        self.store.data[:] = [
            record for record in self.store.data
            if not _record_is_since(record, cutoff)
        ]
        self.store.save()


class BookmarkStore:
    def __init__(self):
        had_store = os.path.isfile(os.path.join(_data_dir(), "bookmarks.json"))
        self.store = JsonStore("bookmarks.json", [])
        if not had_store and not self.store.data:
            self.store.data = self._migrate()
            self.store.save(notify=False)
            self.store.flush()
            if state.S is not None:
                legacy = (state.S.contains("bookmarks_v2")
                          if hasattr(state.S, "contains")
                          else bool(state.S.value("bookmarks_v2", "", type=str)))
                if legacy and hasattr(state.S, "remove"):
                    state.S.remove("bookmarks_v2")
                    state.S.sync()

    @staticmethod
    def _migrate():
        """Pick up bookmarks saved by older versions in QSettings."""
        if state.S is None:
            return []
        raw = state.S.value("bookmarks_v2", "", type=str)
        if not raw:
            return []
        records = json.loads(raw)
        if not isinstance(records, list):
            raise ValueError("Legacy bookmarks have an unexpected format.")
        return [dict(record, time=record.get("time", time.time()))
                for record in records]

    def items(self):
        return self.store.data

    def has(self, url):
        return any(m["url"] == url for m in self.store.data)

    def add(self, url, title=""):
        if not self.has(url):
            self.store.data.insert(0, {"url": url, "title": title or url,
                                       "time": time.time()})
            self.store.save()

    def remove(self, url):
        self.store.data[:] = [m for m in self.store.data if m["url"] != url]
        self.store.save()

    def toggle(self, url, title=""):
        if self.has(url):
            self.remove(url)
            return False
        self.add(url, title)
        return True

    def clear(self):
        self.store.purge_all()


class ClipboardHistory(QObject):
    """Watches the system clipboard; keeps text and images."""

    def __init__(self):
        super().__init__()
        with timed_stage("clipboard.history.store_initialize"):
            self.store = JsonStore("clipboard.json", [], encrypted=True)
        self.img_dir = os.path.join(_data_dir(), "clips")
        with timed_stage("clipboard.history.directory_initialize"):
            os.makedirs(self.img_dir, exist_ok=True)
        with timed_stage("clipboard.history.image_migration"):
            self.image_migration_errors = self.migrate_plaintext_images()
        with timed_stage("clipboard.application_clipboard"):
            self.cb = QApplication.clipboard()
        self.ignore_until = 0.0
        if os.environ.get("RAMA_BENCHMARK_DISABLE_CLIPBOARD_CAPTURE") == "1":
            trace("clipboard.capture.monitor_disabled",
                  reason="benchmark_isolation")
        else:
            self.cb.dataChanged.connect(self.capture)

    def read_image(self, path):
        from .vault import decrypt_image_bytes
        return decrypt_image_bytes(Repository.read_bytes(path))

    def _managed_image_path(self, path):
        if not isinstance(path, str) or not path or os.path.islink(path):
            raise ValueError("Clipboard image path is missing or unsafe.")
        root = os.path.realpath(self.img_dir)
        target = os.path.realpath(path)
        try:
            if os.path.commonpath((root, target)) != root:
                raise ValueError("Clipboard image is outside Rama's image store.")
        except ValueError as exc:
            raise ValueError("Clipboard image is outside Rama's image store.") from exc
        if not os.path.isfile(target):
            raise FileNotFoundError("Clipboard image is missing.")
        return target

    @staticmethod
    def _replace_with_encrypted_image(path, raw):
        from .vault import decrypt_image_bytes, encrypt_image_bytes
        encrypted = encrypt_image_bytes(raw)
        directory = os.path.dirname(path)
        fd, temporary = tempfile.mkstemp(
            prefix=".rama-image-migration-", dir=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(encrypted)
                stream.flush()
                os.fsync(stream.fileno())
            with open(temporary, "rb") as stream:
                if decrypt_image_bytes(stream.read()) != raw:
                    raise ValueError("Clipboard image encryption verification failed.")
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)

    def migrate_plaintext_images(self):
        """Encrypt legacy image files one at a time with atomic replacement."""
        from .vault import decrypt_image_bytes, is_image_encrypted
        errors = []
        for record in self.store.data:
            if (not isinstance(record, dict) or record.get("type") != "image"
                    or record.get("is_deleted")):
                continue
            try:
                path = self._managed_image_path(record.get("path"))
                raw = Repository.read_bytes(path)
                if is_image_encrypted(raw):
                    decrypt_image_bytes(raw)
                    continue
                self._replace_with_encrypted_image(path, raw)
            except Exception as exc:
                errors.append(f"{record.get('id', 'unknown')}: {exc}")
        return errors

    def _add(self, rec):
        d = self.store.data
        for old in [r for r in d if r.get("hash") == rec["hash"]]:
            rec["pinned"] = old.get("pinned", False)
            d.remove(old)
            if old["type"] == "image" and old["path"] != rec.get("path"):
                self._drop_file(old)
        d.insert(0, rec)
        unpinned = [r for r in d if not r.get("pinned")]
        for r in unpinned[MAX_CLIPS:]:
            d.remove(r)
            self._drop_file(r)
        self.store.save()

    @staticmethod
    def _drop_file(rec):
        if rec.get("type") == "image":
            try:
                os.remove(rec["path"])
            except OSError:
                pass

    def capture(self):
        if not pref_bool("clip_capture", True) or time.time() < self.ignore_until:
            return
        md = self.cb.mimeData()
        if md is None:
            return
        if md.hasImage():
            img = self.cb.image()
            if img.isNull():
                return
            ba = QByteArray()
            buf = QBuffer(ba)
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            img.save(buf, "PNG")
            data = bytes(ba)
            digest = hashlib.sha1(data).hexdigest()
            existing = next((r for r in self.store.data
                             if r.get("hash") == digest), None)
            path = existing["path"] if existing and os.path.exists(existing["path"]) \
                else os.path.join(self.img_dir, new_id() + ".png")
            if not os.path.exists(path):
                from .vault import encrypt_image_bytes
                Repository.write_bytes(path, encrypt_image_bytes(data))
            else:
                from .vault import is_image_encrypted
                stored = Repository.read_bytes(path)
                self.read_image(path)
                if not is_image_encrypted(stored):
                    self._replace_with_encrypted_image(path, stored)
            self._add({"id": new_id(), "type": "image", "path": path,
                       "hash": digest, "w": img.width(), "h": img.height(),
                       "time": time.time(), "pinned": False})
        elif md.hasText():
            self.add_text(md.text())

    def add_text(self, text):
        text = text[:50000]
        if text.strip():
            digest = hashlib.sha1(text.encode("utf-8", "ignore")).hexdigest()
            self._add({"id": new_id(), "type": "text", "text": text,
                       "hash": digest, "time": time.time(), "pinned": False})

    def copy_item(self, rec):
        self.ignore_until = time.time() + 0.8
        if rec["type"] == "image":
            self.cb.setImage(QImage.fromData(self.read_image(rec["path"])))
        else:
            self.cb.setText(rec["text"])

    def copy_secret(self, text, seconds=30):
        """Copy without recording, and clear again after a while."""
        self.ignore_until = time.time() + 0.8
        self.cb.setText(text)

        def wipe():
            if self.cb.text() == text:
                self.ignore_until = time.time() + 0.8
                self.cb.clear()
        QTimer.singleShot(seconds * 1000, wipe)

    def toggle_pin(self, rid):
        for r in self.store.data:
            if r["id"] == rid:
                r["pinned"] = not r.get("pinned")
        self.store.save()

    def delete(self, rid):
        for r in list(self.store.data):
            if r["id"] == rid:
                self.store.data.remove(r)
                self._drop_file(r)
        self.store.save()

    def clear(self, keep_pinned=True):
        purged_ids = [r["id"] for r in self.store._tombstones if r.get("id")]
        for r in list(self.store.data):
            if keep_pinned and r.get("pinned"):
                continue
            self.store.data.remove(r)
            purged_ids.append(r.get("id"))
            self._drop_file(r)
        self.store.purge_records(purged_ids)

    def clear_since(self, cutoff):
        if cutoff is None:
            self.clear(keep_pinned=False)
            return
        removed = [record for record in self.store.data
                   if _record_is_since(record, cutoff)]
        for record in removed:
            self.store.data.remove(record)
            self._drop_file(record)
        self.store.purge_records(record.get("id") for record in removed)
