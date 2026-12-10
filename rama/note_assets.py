"""Portable note attachment storage and backup/sync serialization."""
import base64
import copy
import os
import re
import shutil

from .config import DATA_DIR
from .repository import Repository
from .util import new_id

_COMPONENT = re.compile(r"^[A-Za-z0-9_.-]+$")
ASSET_DIR = os.path.join(DATA_DIR, "notes_assets")


def asset_path(note_id, filename):
    """Resolve a generated note asset path without permitting path traversal."""
    if not isinstance(note_id, str) or not _COMPONENT.fullmatch(note_id) \
            or note_id in (".", ".."):
        raise ValueError("Invalid note attachment owner.")
    if not isinstance(filename, str) or not _COMPONENT.fullmatch(filename) \
            or filename in (".", "..") or os.path.basename(filename) != filename:
        raise ValueError("Invalid note attachment name.")
    return os.path.join(ASSET_DIR, note_id, filename)


def save_asset(note_id, filename, data):
    path = asset_path(note_id, filename)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Repository.write_bytes(path, data)
    return os.path.relpath(path, DATA_DIR)


def copy_asset(note_id, filename, source):
    path = asset_path(note_id, filename)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Repository.write_bytes(path, Repository.read_bytes(source))
    return os.path.relpath(path, DATA_DIR)


def new_asset_name(original_name):
    ext = os.path.splitext(os.path.basename(original_name or ""))[1].lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,10}", ext):
        ext = ""
    return new_id() + ext


def export_notes(notes):
    """Copy note records with their file attachments embedded for transport."""
    result = copy.deepcopy(notes)
    for note in result:
        if note.get("is_deleted"):
            continue
        note_id = note.get("id")
        for attachment in note.get("attachments", []):
            filename = os.path.basename(attachment.get("path", ""))
            path = asset_path(note_id, filename)
            attachment["_content_b64"] = base64.b64encode(
                Repository.read_bytes(path)).decode("ascii")
            attachment["path"] = os.path.join("notes_assets", note_id, filename)
    return result


def import_notes(notes):
    """Restore portable attachment bytes to the local asset store."""
    result, assets = decode_notes(notes)
    write_assets(assets)
    return result


def decode_notes(notes):
    """Normalize portable records and return their embedded files separately."""
    result = copy.deepcopy(notes)
    assets = {}
    for note in result:
        note_id = note.get("id")
        for attachment in note.get("attachments", []):
            filename = os.path.basename(attachment.get("path", ""))
            path = asset_path(note_id, filename)
            encoded = attachment.pop("_content_b64", None)
            if encoded is not None:
                try:
                    assets[path] = base64.b64decode(encoded, validate=True)
                except (ValueError, TypeError) as exc:
                    raise ValueError("A note attachment in the backup is invalid.") from exc
            attachment["path"] = os.path.join("notes_assets", note_id, filename)
    return result, assets


def write_assets(assets):
    """Write a set of asset files, restoring overwritten files if a write fails."""
    before = snapshot_assets()
    try:
        for path, data in assets.items():
            directory, filename = os.path.split(path)
            note_id = os.path.basename(directory)
            save_asset(note_id, filename, data)
    except Exception:
        restore_assets(before)
        raise


def snapshot_assets():
    """Capture the exact asset tree in memory for an all-or-nothing update."""
    if not os.path.isdir(ASSET_DIR):
        return None
    snapshot = {}
    for root, dirs, files in os.walk(ASSET_DIR):
        rel_dir = os.path.relpath(root, ASSET_DIR)
        if rel_dir != ".":
            snapshot[rel_dir] = None
        for filename in files:
            path = os.path.join(root, filename)
            relpath = os.path.relpath(path, ASSET_DIR)
            snapshot[relpath] = Repository.read_bytes(path)
    return snapshot


def restore_assets(snapshot):
    """Atomically replace the asset tree with a previously captured state."""
    staged = ASSET_DIR + ".restore-" + new_id()
    displaced = ASSET_DIR + ".displaced-" + new_id()
    try:
        if snapshot is not None:
            os.makedirs(staged)
            for relpath, data in snapshot.items():
                target = os.path.abspath(os.path.join(staged, relpath))
                if os.path.commonpath((os.path.abspath(staged), target)) != os.path.abspath(staged):
                    raise ValueError("Invalid note attachment snapshot.")
                if data is None:
                    os.makedirs(target, exist_ok=True)
                else:
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    Repository.write_bytes(target, data)
        if os.path.exists(ASSET_DIR):
            os.replace(ASSET_DIR, displaced)
        if snapshot is not None:
            try:
                os.replace(staged, ASSET_DIR)
            except Exception:
                if os.path.exists(displaced):
                    os.replace(displaced, ASSET_DIR)
                raise
        shutil.rmtree(displaced, ignore_errors=True)
    finally:
        shutil.rmtree(staged, ignore_errors=True)


def cleanup_assets(notes):
    """Remove stored files not referenced by the supplied note records."""
    referenced = {}
    for note in notes:
        note_id = note.get("id")
        for attachment in note.get("attachments", []):
            filename = os.path.basename(attachment.get("path", ""))
            path = asset_path(note_id, filename)
            referenced.setdefault(note_id, set()).add(filename)
    if not os.path.isdir(ASSET_DIR):
        return
    for note_id in os.listdir(ASSET_DIR):
        note_dir = os.path.join(ASSET_DIR, note_id)
        if not os.path.isdir(note_dir):
            continue
        if note_id not in referenced:
            shutil.rmtree(note_dir)
            continue
        keep = referenced[note_id]
        for filename in os.listdir(note_dir):
            if filename not in keep:
                path = os.path.join(note_dir, filename)
                if os.path.isfile(path):
                    os.remove(path)
        if not os.listdir(note_dir):
            os.rmdir(note_dir)


def cleanup_note_assets(note_id, keep_filenames=()):
    """Remove assets for one note that are no longer referenced."""
    directory = os.path.join(ASSET_DIR, note_id)
    if not os.path.isdir(directory):
        return
    keep = set(keep_filenames)
    for filename in os.listdir(directory):
        if filename not in keep:
            path = asset_path(note_id, filename)
            if os.path.isfile(path):
                os.remove(path)
    if not os.listdir(directory):
        os.rmdir(directory)


def referenced_attachment_names(note_id, html):
    """Return generated attachment filenames still linked from note HTML."""
    import html as html_module
    source = html_module.unescape(html or "")
    pattern = re.compile(
        rf"(?:rama-attachment|rama-note-asset)://{re.escape(note_id)}/"
        r"([A-Za-z0-9_.-]+)")
    return set(pattern.findall(source))


def remove_note_assets(note_id):
    if isinstance(note_id, str) and _COMPONENT.fullmatch(note_id) \
            and note_id not in (".", ".."):
        shutil.rmtree(os.path.join(ASSET_DIR, note_id), ignore_errors=True)


def migrate_note_owner(old_id, new_id):
    """Keep note attachments aligned when a legacy ID is upgraded to UUID4."""
    source = os.path.join(ASSET_DIR, old_id)
    target = os.path.join(ASSET_DIR, new_id)
    if not os.path.isdir(source):
        return
    if os.path.exists(target):
        for root, _, files in os.walk(source):
            rel = os.path.relpath(root, source)
            target_root = target if rel == "." else os.path.join(target, rel)
            os.makedirs(target_root, exist_ok=True)
            for name in files:
                old_path = os.path.join(root, name)
                new_path = os.path.join(target_root, name)
                if not os.path.exists(new_path):
                    shutil.copy2(old_path, new_path)
        return
    os.replace(source, target)
