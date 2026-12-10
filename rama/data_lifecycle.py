"""Read-only inventory and verification helpers for the data lifecycle center."""
import hashlib
import os
import shutil

from . import state


def _paths_size(paths):
    total = 0
    unknown = False
    for path in paths:
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            continue
        except OSError:
            unknown = True
            continue
        if os.path.islink(path):
            unknown = True
            continue
        if os.path.isfile(path):
            total += info.st_size
            continue
        if not os.path.isdir(path):
            continue
        def walk_error(_exc):
            nonlocal unknown
            unknown = True

        for root, dirs, files in os.walk(
                path, followlinks=False, onerror=walk_error):
            dirs[:] = [name for name in dirs
                       if not os.path.islink(os.path.join(root, name))]
            for name in files:
                filename = os.path.join(root, name)
                try:
                    if not os.path.islink(filename):
                        total += os.path.getsize(filename)
                except OSError:
                    unknown = True
    return (None if unknown else total)


def inventory_entries():
    """Return local Rama-owned storage categories without reading their contents."""
    from . import config, vault

    data = config.DATA_DIR
    settings_path = state.S.fileName() if state.S is not None else ""
    rows = [
        ("Bookmarks", ["bookmarks.json"], "bookmarks", "Plaintext app JSON"),
        ("Browsing history", ["history.json"], "history", "Plaintext app JSON"),
        ("Notes and attachments", ["notes.json", "notes_assets"], "notes",
         "Plaintext app JSON and files"),
        ("Tasks and task lists", ["tasks.json", "task_lists.json"], "tasks",
         "Plaintext app JSON"),
        ("Workspaces", ["workspaces.json"], "workspaces", "Plaintext app JSON"),
        ("Reading lists", ["reading_lists.json"], "reading_lists", "Plaintext app JSON"),
        ("Download metadata", ["downloads.json"], "downloads",
         "Plaintext metadata; downloaded files are separate"),
        ("Clipboard history", ["clipboard.json", "clips"], "clipboard",
         "Encrypted text/index; images encrypted with local key"),
        ("Browser profiles and site data", ["profile", "profiles"], None,
         "WebEngine storage; not app-encrypted or backed up"),
        ("Browser cache", [], None, "Regenerable cache; not backed up"),
        ("Browser session", ["session.json"], None, "Plaintext; not backed up"),
        ("Profile metadata", ["profiles.json"], None,
         "Plaintext; profile passwords are access gates, not file encryption"),
        ("Sync tracker", ["sync_state.json"], None,
         "Plaintext change metadata; provider files are external"),
        ("Settings", [], "settings", "Platform settings; not app-encrypted"),
        ("Saved logins", [], "passwords", "OS Keychain; values are not in app data"),
    ]
    result = []
    for label, names, backup_category, protection in rows:
        paths = [os.path.join(data, name) for name in names]
        if label == "Browser profiles and site data":
            paths = [os.path.join(data, "profile"),
                     os.path.join(data, "profiles")]
        elif label == "Browser cache":
            paths = [config.CACHE_DIR]
        elif label == "Settings":
            paths = [settings_path] if settings_path else []
        size = _paths_size(paths)
        result.append({
            "label": label,
            "paths": paths,
            "size": size,
            "backup_category": backup_category,
            "protection": protection,
        })

    clip_row = next(row for row in result if row["label"] == "Clipboard history")
    key = vault.key_status()
    clip_row["key_status"] = key
    load_error = getattr(getattr(state.CLIPS, "store", None), "_load_error", None)
    if load_error is not None:
        clip_row["protection"] = f"Encrypted clipboard cannot be authenticated: {load_error}"
    elif key["state"] in ("missing", "invalid", "unavailable"):
        clip_row["protection"] = "Encrypted data unavailable: " + key["message"]
    elif getattr(state.CLIPS, "image_migration_errors", []):
        clip_row["protection"] = (
            "One or more image files could not be authenticated or migrated; "
            "the originals were preserved.")
    else:
        image_dir = os.path.join(data, "clips")
        try:
            image_paths = [os.path.join(image_dir, name)
                           for name in os.listdir(image_dir)
                           if not os.path.islink(os.path.join(image_dir, name))
                           and os.path.isfile(os.path.join(image_dir, name))]
            if image_paths:
                with open(os.path.join(data, "clipboard.json"), "rb") as stream:
                    encrypted_index = stream.read(len(vault.MAGIC)) == \
                        vault.MAGIC.encode("ascii")
                images_encrypted = True
                for path in image_paths:
                    with open(path, "rb") as stream:
                        if not vault.is_image_encrypted(stream.read()):
                            images_encrypted = False
                            break
                if not images_encrypted:
                    clip_row["protection"] = "Legacy plaintext image migration incomplete"
                elif not encrypted_index:
                    clip_row["protection"] = "Legacy plaintext clipboard index"
        except FileNotFoundError:
            pass
        except OSError:
            clip_row["protection"] = "Clipboard encryption status unavailable"

    if state.S is not None:
        rows = ([row for row in state.PASSWORDS.rows()
                 if isinstance(row, dict)]
                if state.PASSWORDS is not None else [])
        found = (sum(1 for row in rows
                     if state.PASSWORDS.get(row.get("origin", ""),
                                     row.get("user", ""),
                                     row.get("profile_id", "default")) is not None)
                 if state.PASSWORDS is not None else 0)
        store_name = (
            "Rama encrypted local vault"
            if (state.PASSWORDS is not None
                and state.PASSWORDS.using_local_vault)
            else "OS Keychain")
        result[-1]["protection"] = (
            f"{store_name}; {found} of {len(rows)} indexed entries available")

    return result


def _file_signature(path):
    info = os.stat(path)
    return (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino)


def _file_digest(path, progress=None):
    from .backup import BackupError, MAX_BACKUP_BYTES

    digest = hashlib.sha256()
    total = os.path.getsize(path)
    if total > MAX_BACKUP_BYTES:
        raise BackupError("This backup exceeds the supported 512 MB size limit.")
    size = 0
    with open(path, "rb") as stream:
        while True:
            block = stream.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
            size += len(block)
            if progress is not None \
                    and progress("Checking backup file", size, max(total, 1)) is False:
                from .backup import BackupCancelled
                raise BackupCancelled("The backup operation was cancelled.")
    return digest.hexdigest()


def verify_backup(path, secret, use_recovery=False, progress=None):
    """Unlock and validate a chosen backup, returning metadata only."""
    from . import backup

    before_signature = _file_signature(path)
    before_digest = _file_digest(path, progress)
    header, staging, payload = backup.decrypt_to_staging(
        path, secret, use_recovery=use_recovery, progress=progress)
    try:
        problems = backup.validate(payload, header)
        if problems:
            raise backup.BackupError(
                "Backup failed validation:\n• " + "\n• ".join(problems))
        categories = tuple(header.get("categories", ()))
        digests = {
            category: entry["sha256"]
            for category, entry in payload.get("categories", {}).items()
            if isinstance(entry, dict) and isinstance(entry.get("sha256"), str)
        }
        after_digest = _file_digest(path, progress)
        after_signature = _file_signature(path)
        if (after_digest != before_digest
                or after_signature != before_signature):
            raise backup.BackupError(
            "The backup changed while it was being verified. Try again.")
        return {
            "path": os.path.abspath(path),
            "file_digest": after_digest,
            "file_signature": after_signature,
            "created": header.get("created"),
            "categories": categories,
            "digests": digests,
        }
    finally:
        payload.clear()
        shutil.rmtree(staging, ignore_errors=True)


def backup_category_status(category, verified):
    """Compare one category only against a backup successfully unlocked here."""
    from . import backup

    if category is None:
        return "Not backed up"
    if verified is None:
        return "Not verified"
    try:
        if _file_signature(verified["path"]) != verified["file_signature"]:
            return "Backup changed since verification"
    except OSError:
        return "Verified backup is no longer available"
    except backup.BackupError:
        return "Backup changed since verification"
    if category not in verified["categories"]:
        return "Not included"
    if category == "passwords":
        return "Included; separate vault password not checked"
    expected = verified["digests"].get(category)
    if expected is None:
        return "Included; freshness unavailable"
    try:
        current = backup.collect(category, update_active_workspaces=False)
        return ("Matches current data" if backup._digest(current) == expected
                else "Changed since backup")
    except Exception as exc:
        return f"Included; freshness unavailable ({exc})"


def clear_records(category):
    """Clear a supported local record category, retaining sync tombstones."""
    from . import state
    from .repository import Repository

    stores = {
        "bookmarks": getattr(state.BOOKMARKS, "store", None),
        "history": getattr(state.HISTORY, "store", None),
        "notes": state.NOTES,
        "tasks": state.TASKS,
        "task_lists": state.TASK_LISTS,
        "workspaces": state.WORKSPACES,
    }
    if category == "clipboard":
        if state.CLIPS is None:
            raise RuntimeError("Clipboard history is unavailable.")
        state.CLIPS.clear(keep_pinned=False)
        return
    if category == "downloads":
        store = getattr(state.DOWNLOADS, "store", None)
        if store is None:
            raise RuntimeError("Download metadata is unavailable.")
        store.data[:] = [
            record for record in store.data
            if record.get("state") in ("active", "paused")
        ]
        store.save()
        return
    if category == "reading_lists":
        from .config import DATA_DIR
        Repository.write_json(os.path.join(DATA_DIR, "reading_lists.json"), [])
        return
    if category == "tasks":
        if state.TASKS is None or state.TASK_LISTS is None:
            raise RuntimeError("Task data is unavailable.")
        for store in (state.TASKS, state.TASK_LISTS):
            store.data.clear()
            store.save()
        return
    store = stores.get(category)
    if store is None:
        raise ValueError(f"Clearing {category!r} is not supported.")
    store.data.clear()
    store.save()
    if category == "notes":
        from . import note_assets
        note_assets.cleanup_assets(state.NOTES.data)
