"""Persistence and retention helpers for recently closed tabs."""
import os
import importlib
import json

from . import state
from .repository import Repository, normalize_records, utc_now
from .util import new_id, pref_int

RETENTION_KEY = "recent_tabs_retention"
HISTORY_KEY = "recently_closed_tabs"
DEFAULT_RETENTION = 30
_entries = []


def _path():
    config = importlib.import_module("rama.config")
    return os.path.join(config.DATA_DIR, "recent_tabs.json")


def retention_limit():
    return max(1, min(500, pref_int(RETENTION_KEY, DEFAULT_RETENTION)))


def _entry_parts(entry):
    if isinstance(entry, dict):
        return str(entry.get("url") or ""), str(entry.get("title") or "")
    if isinstance(entry, (list, tuple)) and len(entry) >= 2:
        return str(entry[0] or ""), str(entry[1] or "")
    return "", ""


def _persist():
    Repository.write_json(_path(), _entries)
    if state.S is not None:
        contains = (state.S.contains(HISTORY_KEY) if hasattr(state.S, "contains")
                    else bool(state.S.value(HISTORY_KEY, "", type=str)))
        if contains and hasattr(state.S, "remove"):
            state.S.remove(HISTORY_KEY)
            state.S.sync()


def load():
    """Load app-data entries, migrating the legacy QSettings representation."""
    global _entries
    entries = Repository.read_json(_path(), None)
    if entries is None:
        raw = (state.S.value(HISTORY_KEY, "", type=str)
               if state.S is not None else "")
        entries = json.loads(raw) if raw else []
    if not isinstance(entries, list):
        raise ValueError("Recently closed tabs have an unexpected format.")
    state.CLOSED_TABS[:] = [
        pair for entry in entries
        if (pair := _entry_parts(entry))[0]
    ][-retention_limit():]
    normalized = normalize_records([
        entry if isinstance(entry, dict) else
        {"url": _entry_parts(entry)[0], "title": _entry_parts(entry)[1]}
        for entry in entries if _entry_parts(entry)[0]
    ])
    _entries = normalized[-retention_limit():]
    _persist()


def record(url, title):
    if not url:
        return
    state.CLOSED_TABS.append((str(url), str(title or "")))
    del state.CLOSED_TABS[:-retention_limit()]
    _entries.append(normalize_records([{
        "id": new_id(), "url": str(url), "title": str(title or ""),
        "created_at": utc_now(), "updated_at": utc_now(), "is_deleted": False,
    }])[0])
    del _entries[:-retention_limit()]
    _persist()


def remove(index):
    if 0 <= index < len(state.CLOSED_TABS):
        entry = state.CLOSED_TABS.pop(index)
        if index < len(_entries):
            _entries.pop(index)
        _persist()
        return entry
    return None


def clear():
    state.CLOSED_TABS.clear()
    _entries.clear()
    _persist()


def clear_since(cutoff):
    remove_indexes = []
    for index, entry in enumerate(_entries):
        created = entry.get("created_at")
        try:
            from datetime import datetime
            timestamp = datetime.fromisoformat(
                created.replace("Z", "+00:00")).timestamp()
        except (AttributeError, TypeError, ValueError):
            continue
        if timestamp >= cutoff:
            remove_indexes.append(index)
    for index in reversed(remove_indexes):
        _entries.pop(index)
        if index < len(state.CLOSED_TABS):
            state.CLOSED_TABS.pop(index)
    _persist()


def set_retention_limit(limit):
    limit = max(1, min(500, int(limit)))
    state.S.setValue(RETENTION_KEY, limit)
    state.S.sync()
    del state.CLOSED_TABS[:-limit]
    del _entries[:-limit]
    _persist()
