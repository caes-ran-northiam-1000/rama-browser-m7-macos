"""Rama Command: a keyboard-first palette for tabs, records, actions and the web.

The palette is deliberately split into a pure ranking layer (:func:`build_entries`,
:func:`fuzzy_score`, :func:`execute_entry`) and a thin Qt dialog. The pure layer
is inexpensive to test and never materialises a WebEngine page.
"""
from dataclasses import dataclass, field, replace
import re
import time

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout, QWidget,
)

from . import state
from .util import short, url_from_text

MAX_RESULTS = 40
HISTORY_SCAN = 2000
RECORD_SCAN = 1500

KIND_BOOST = {
    "tab": 45, "action": 35, "recent": 25, "bookmark": 30,
    "history": 12, "note": 18, "task": 16, "clip": 10, "go": 0,
}
KIND_ICON = {
    "tab": "⇥", "action": "⌘", "recent": "↺", "bookmark": "★",
    "history": "◷", "note": "✎", "task": "☑", "clip": "▤", "go": "↵",
}
KIND_LABEL = {
    "tab": "Tab", "action": "Command", "recent": "Recently closed",
    "bookmark": "Bookmark", "history": "History", "note": "Note",
    "task": "Reminder", "clip": "Clipboard", "go": "Open",
}

# A short, curated set shown before anything is typed.
QUICK_ACTIONS = (
    "new_tab", "search_tabs", "reopen", "bookmark", "bookmarks", "history",
    "notes", "tasks", "clips", "split_view", "vertical_tabs", "reader",
    "workspaces", "profiles", "recently_closed", "settings", "search_all",
    "downloads", "system_monitor",
)
SKIP_ACTIONS = {"palette"} | {f"tab{n}" for n in range(1, 10)}


@dataclass(frozen=True)
class Entry:
    kind: str
    title: str
    subtitle: str = ""
    target: str = ""
    action_key: str = ""
    tab_id: int = 0
    shortcut: str = ""
    boost: int = 0
    order: int = field(default=0, compare=False)


def fuzzy_score(query, text):
    """Score a fuzzy match, or return None when the query does not match.

    Exact and prefix matches dominate; word-boundary hits beat interior hits;
    spread-out subsequences are still accepted so "ghb" finds "GitHub".
    """
    q = (query or "").strip().lower()
    t = (text or "").lower()
    if not q:
        return 0
    if not t:
        return None
    if q == t:
        return 1200
    position = t.find(q)
    if position == 0:
        return 1000 - min(len(t) - len(q), 120)
    if position > 0:
        boundary = t[position - 1] in " /._-:?&=#@|"
        return (900 if boundary else 700) - min(position, 120)
    index = 0
    gaps = 0
    last = -1
    for position, char in enumerate(t):
        if index < len(q) and char == q[index]:
            if last >= 0:
                gaps += position - last - 1
            last = position
            index += 1
    if index != len(q):
        return None
    return 500 - min(gaps, 250) - min(len(t) // 12, 60)


def _query_mode(raw):
    query = (raw or "").strip()
    if query.startswith(">"):
        return "action", query[1:].strip()
    if query.startswith("@"):
        return "tab", query[1:].strip()
    return "all", query


def _action_entries(window, keys=None):
    out = []
    acts = getattr(window, "acts", {}) or {}
    for key, action in acts.items():
        if key in SKIP_ACTIONS or action is None:
            continue
        if keys is not None and key not in keys:
            continue
        text = action.text() or key.replace("_", " ").title()
        sequences = action.shortcuts() if hasattr(action, "shortcuts") else []
        shortcut = (sequences[0].toString(QKeySequence.SequenceFormat.NativeText)
                    if sequences else "")
        out.append(Entry("action", text, "Command", action_key=key,
                         shortcut=shortcut))
    if keys is not None:
        order = {key: i for i, key in enumerate(keys)}
        out.sort(key=lambda entry: order.get(entry.action_key, 999))
    return out


def _tab_entries(window):
    out = []
    try:
        current = window.tabbar.currentIndex()
    except Exception:
        current = -1
    for view in list(getattr(window, "views", {}).values()):
        index = window.tab_index(view)
        if index < 0:
            continue
        title = (getattr(view, "title_text", "")
                 or getattr(view, "pending", "") or "New Tab")
        url = window.view_url(view)
        last_active = getattr(view, "_last_active_at", 0) or 0
        out.append(Entry(
            "tab", title, url, tab_id=getattr(view, "tab_id", 0),
            boost=(20 if index == current else 0)
            + max(0, 8 - int(max(0.0, time.monotonic() - last_active) // 300)),
        ))
    out.sort(key=lambda entry: -entry.boost)
    return out


def _store_items(store, limit):
    if store is None:
        return []
    try:
        items = store.items()
    except Exception:
        return []
    return list(items or [])[:limit]


def _record_entries(query):
    q = query.lower()
    out = []
    if q:
        for note in (state.NOTES.data if state.NOTES else [])[:RECORD_SCAN]:
            title = note.get("title") or "Untitled note"
            tags = " ".join(str(tag) for tag in note.get("tags", []))
            if fuzzy_score(q, f"{title} {tags}") is None:
                continue
            subtitle = "Tags: " + tags if tags else "Note"
            out.append(Entry("note", title, subtitle,
                             target=note.get("id", ""), boost=4))
        for task in (state.TASKS.data if state.TASKS else [])[:RECORD_SCAN]:
            text = task.get("text", "")
            if fuzzy_score(q, text) is None:
                continue
            out.append(Entry("task", text, "Reminder",
                             target=task.get("id", "")))
        for clip in ((state.CLIPS.store.data if state.CLIPS else [])
                     or [])[:RECORD_SCAN]:
            if clip.get("type") != "text":
                continue
            text = clip.get("text", "")
            if fuzzy_score(q, text) is None:
                continue
            out.append(Entry("clip", short(text.replace("\n", " "), 90),
                             "Clipboard", target=clip.get("id", "")))
    return out


def _history_entries(query, seen_urls):
    out = []
    seen = set(seen_urls)
    for record in _store_items(getattr(state, "HISTORY", None), HISTORY_SCAN):
        url = record.get("url")
        if not url or url in seen:
            continue
        seen.add(url)
        title = record.get("title") or url
        if query and fuzzy_score(query, f"{title} {url}") is None:
            continue
        out.append(Entry("history", title, url, target=url))
    return out


def _bookmark_entries(query):
    out = []
    urls = set()
    for record in _store_items(getattr(state, "BOOKMARKS", None), HISTORY_SCAN):
        url = record.get("url")
        if not url:
            continue
        urls.add(url)
        title = record.get("title") or url
        if query and fuzzy_score(query, f"{title} {url}") is None:
            continue
        out.append(Entry("bookmark", title, url, target=url))
    return out, urls


def _recent_entries(query):
    out = []
    for entry in list(getattr(state, "CLOSED_TABS", []) or [])[:20]:
        if not entry:
            continue
        url = entry[0] if len(entry) > 0 else ""
        title = entry[1] if len(entry) > 1 else url
        if not url:
            continue
        if query and fuzzy_score(query, f"{title} {url}") is None:
            continue
        out.append(Entry("recent", title or url, url, target=url))
    return out


def _go_entry(query):
    if not query:
        return []
    target = url_from_text(query).toString()
    if not target:
        return []
    address_like = bool(re.match(r"^[a-zA-Z][\w+.-]*://", query))
    if not address_like and " " not in query:
        address_like = "." in query or query.startswith(("localhost", "127."))
    title = f"Open {short(query, 60)}" if address_like else (
        f"Search the web for {short(query, 54)}")
    return [Entry("go", title, target, target=query)]


def build_entries(window, raw_query="", limit=MAX_RESULTS):
    """Return ranked :class:`Entry` objects for the current query."""
    mode, query = _query_mode(raw_query)
    entries = []
    if mode in ("all", "tab"):
        entries.extend(_tab_entries(window))
    if mode in ("all", "action"):
        entries.extend(_action_entries(
            window, QUICK_ACTIONS if not query else None))
    if mode == "all":
        bookmarks, bookmark_urls = _bookmark_entries(query)
        entries.extend(bookmarks)
        entries.extend(_history_entries(query, bookmark_urls))
        if query:
            entries.extend(_record_entries(query))
            entries.extend(_recent_entries(query))
        else:
            entries.extend(_recent_entries(""))
            entries.extend(_history_entries("", ())[:5])
        entries.extend(_go_entry(query))
    ranked = []
    for order, entry in enumerate(entries):
        score = fuzzy_score(query, f"{entry.title} {entry.subtitle}")
        if score is None:
            continue
        entry = replace(entry, order=order)
        ranked.append((score + KIND_BOOST.get(entry.kind, 0) + entry.boost,
                       -order, entry))
    ranked.sort(key=lambda row: (row[0], row[1]), reverse=True)
    out = []
    seen = set()
    for _, _, entry in ranked:
        key = (entry.kind, entry.tab_id or entry.target or entry.action_key)
        if key in seen:
            continue
        seen.add(key)
        out.append(entry)
        if len(out) >= limit:
            break
    return out


def _open_url(window, url, new_tab=False):
    if not url:
        return
    if not new_tab:
        for view in getattr(window, "views", {}).values():
            if window.view_url(view) == url:
                index = window.tab_index(view)
                if index >= 0:
                    window.tabbar.setCurrentIndex(index)
                    return
    window.open_url(url, new_tab=new_tab)


def _open_record(window, entry):
    panels = {"note": "notes", "task": "tasks", "clip": "clips"}
    panel_name = panels[entry.kind]
    window.show_panel(panel_name)
    panel = getattr(window, "panels", {}).get(panel_name)
    if panel is None:
        return
    if entry.kind == "note" and hasattr(panel, "select_note"):
        panel.select_note(entry.target)
    elif entry.kind == "task":
        if hasattr(panel, "cat"):
            panel.cat = "all"
        if hasattr(panel, "reload"):
            panel.reload()
        search = getattr(panel, "search", None)
        if search is not None:
            search.setText(entry.title[:40])
    elif entry.kind == "clip":
        search = getattr(panel, "search", None)
        if search is not None:
            search.setText(entry.title[:40])


def execute_entry(window, entry, new_tab=False):
    """Run one palette entry against a BrowserWindow-like object."""
    if entry.kind == "tab":
        view = getattr(window, "views", {}).get(entry.tab_id)
        if view is not None:
            index = window.tab_index(view)
            if index >= 0:
                window.tabbar.setCurrentIndex(index)
        return
    if entry.kind == "action":
        action = (getattr(window, "acts", {}) or {}).get(entry.action_key)
        if action is not None:
            action.trigger()
        return
    if entry.kind in ("bookmark", "history", "recent"):
        _open_url(window, entry.target, new_tab)
        return
    if entry.kind == "go":
        _open_url(window, url_from_text(entry.target).toString(), new_tab)
        return
    if entry.kind in ("note", "task", "clip"):
        _open_record(window, entry)


class CommandPalette(QDialog):
    """Frameless fuzzy launcher; typing filters on every keystroke."""

    def __init__(self, window):
        parent = window if isinstance(window, QWidget) else None
        super().__init__(parent)
        self.win = window
        self.setWindowTitle("Rama Command")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setMinimumSize(640, 420)
        self.resize(720, 480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 10)
        layout.setSpacing(8)
        self.input = QLineEdit()
        self.input.setObjectName("pillSearch")
        self.input.setPlaceholderText(
            "Search tabs, history, bookmarks, notes or run a command…  "
            "(> commands, @ tabs)")
        self.input.setClearButtonEnabled(True)
        self.input.setFixedHeight(46)
        self.input.setAccessibleName("Rama Command search")
        self.input.textChanged.connect(self.refresh)
        self.input.installEventFilter(self)
        layout.addWidget(self.input)
        self.list = QListWidget()
        self.list.setObjectName("paletteList")
        self.list.setAccessibleName("Rama Command results")
        self.list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.list.setUniformItemSizes(True)
        self.list.itemActivated.connect(self._activate_item)
        layout.addWidget(self.list, 1)
        self.footer = QLabel("↑↓ move · ↵ open · ⇧↵ new tab · esc close")
        self.footer.setObjectName("meta")
        layout.addWidget(self.footer)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        parent = self.parentWidget()
        if parent is not None:
            geometry = parent.frameGeometry()
            self.move(geometry.center() - self.rect().center())
        self.input.setFocus()

    def eventFilter(self, obj, event):
        if obj is self.input and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up,
                       Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
                self._move(key)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.activate(bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
                return True
            if key == Qt.Key.Key_Escape:
                self.reject()
                return True
        return super().eventFilter(obj, event)

    def _move(self, key):
        if not self.list.count():
            return
        current = self.list.currentRow()
        if key == Qt.Key.Key_PageDown:
            step = 8
        elif key == Qt.Key.Key_PageUp:
            step = -8
        else:
            step = 1 if key == Qt.Key.Key_Down else -1
        row = min(self.list.count() - 1, max(0, current + step))
        self.list.setCurrentRow(row)
        self.list.scrollToItem(self.list.item(row))

    def refresh(self, *_):
        entries = build_entries(self.win, self.input.text())
        self.list.clear()
        for entry in entries:
            label = f"{KIND_ICON[entry.kind]}  {entry.title}"
            if entry.subtitle:
                label += f"   ·   {short(entry.subtitle, 72)}"
            if entry.shortcut:
                label += f"   [{entry.shortcut}]"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setToolTip(f"{KIND_LABEL[entry.kind]}: {entry.title}\n"
                            f"{entry.subtitle}"
                            + (f"\nShortcut: {entry.shortcut}"
                               if entry.shortcut else ""))
            self.list.addItem(item)
        if entries:
            self.list.setCurrentRow(0)
        self.footer.setText(
            f"{len(entries)} result{'s' if len(entries) != 1 else ''} · "
            "↑↓ move · ↵ open · ⇧↵ new tab · esc close")

    def _activate_item(self, _item):
        self.activate(False)

    def activate(self, new_tab=False):
        item = self.list.currentItem() or (self.list.item(0)
                                           if self.list.count() else None)
        if item is None:
            return
        entry = item.data(Qt.ItemDataRole.UserRole)
        self.accept()
        execute_entry(self.win, entry, new_tab=new_tab)
