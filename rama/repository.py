"""Pure-Python persistence primitives for app-managed files and records."""
import json
import os
import shutil
import tempfile
import uuid
import filecmp
from datetime import datetime, timezone


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _utc_timestamp(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc).isoformat(
            timespec="microseconds")
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")
        except ValueError:
            pass
    return utc_now()


def normalize_record(record, id_mapping=None):
    """Upgrade one persisted model without discarding legacy fields."""
    normalized = dict(record)
    original_id = normalized.get("id")
    if not isinstance(original_id, str) or not original_id:
        normalized["id"] = str(uuid.uuid4())
    else:
        try:
            parsed_id = uuid.UUID(normalized["id"])
            normalized["id"] = (str(parsed_id) if parsed_id.version == 4
                                else str(uuid.uuid4()))
        except (ValueError, AttributeError):
            normalized["id"] = str(uuid.uuid4())
    if (id_mapping is not None and isinstance(original_id, str)
            and original_id and original_id != normalized["id"]):
        id_mapping[original_id] = normalized["id"]
    created = normalized.get("created_at") or normalized.get("time")
    normalized["created_at"] = _utc_timestamp(created)
    normalized["updated_at"] = _utc_timestamp(
        normalized.get("updated_at") or created or normalized["created_at"])
    normalized["is_deleted"] = bool(normalized.get("is_deleted", False))
    return normalized


def normalize_records(records, id_mapping=None):
    if not isinstance(records, list):
        return records
    return [normalize_record(record, id_mapping) if isinstance(record, dict) else record
            for record in records]


class Repository:
    """Filesystem repository; deliberately independent of Qt and widgets."""

    @staticmethod
    def read_json(path, default=None):
        try:
            with open(path, "r", encoding="utf-8") as stream:
                return json.load(stream)
        except FileNotFoundError:
            return default

    @staticmethod
    def write_json(path, data):
        text = json.dumps(data)
        Repository.write_text(path, text)

    @staticmethod
    def read_text(path, encoding="utf-8"):
        with open(path, "r", encoding=encoding) as stream:
            return stream.read()

    @staticmethod
    def write_text(path, text, encoding="utf-8"):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=".rama-write-", dir=os.path.dirname(os.path.abspath(path)))
        try:
            with os.fdopen(descriptor, "w", encoding=encoding) as stream:
                stream.write(text)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)

    @staticmethod
    def read_bytes(path):
        with open(path, "rb") as stream:
            return stream.read()

    @staticmethod
    def write_bytes(path, data):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=".rama-write-", dir=os.path.dirname(os.path.abspath(path)))
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)

    @staticmethod
    def copy_tree_missing(source, destination):
        """Copy legacy user data without overwriting newer app-data files."""
        source = os.path.abspath(source)
        destination = os.path.abspath(destination)
        if not os.path.isdir(source) or source == destination:
            return
        os.makedirs(destination, exist_ok=True)
        for root, dirs, files in os.walk(source):
            rel = os.path.relpath(root, source)
            target_root = destination if rel == "." else os.path.join(destination, rel)
            os.makedirs(target_root, exist_ok=True)
            dirs[:] = [name for name in dirs if not os.path.islink(
                os.path.join(root, name))]
            for name in files:
                old_path = os.path.join(root, name)
                new_path = os.path.join(target_root, name)
                if os.path.islink(old_path) or os.path.exists(new_path):
                    continue
                shutil.copy2(old_path, new_path)
                if not filecmp.cmp(old_path, new_path, shallow=False):
                    raise OSError(f"Could not verify migrated data file: {old_path}")
