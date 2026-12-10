"""Global search across notes (title, text, #tags), reminders and clipboard text."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import (QDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QVBoxLayout)

from . import state
from .util import short

MAX_RESULTS = 60


def _plain(html_text):
    d = QTextDocument()
    d.setHtml(html_text or "")
    return d.toPlainText()


def search_all(query):
    """[(kind, id, title, subtitle)] — pure data, no widgets (easy to test)."""
    q = (query or "").lower().strip()
    out = []
    if not q:
        return out
    tag_q = q[1:].strip() if q.startswith("#") else None
    for n in (state.NOTES.data if state.NOTES else []):
        tags = [t.lower() for t in n.get("tags", [])]
        if tag_q is not None:
            hit = any(tag_q in t for t in tags)
        else:
            hit = q in " ".join([n.get("title", ""), _plain(n.get("html", "")),
                                 " ".join(tags)]).lower()
        if hit:
            out.append(("note", n["id"], n.get("title") or "Untitled note",
                        ("Tags: " + ", ".join(n["tags"])) if n.get("tags") else ""))
    if tag_q is None:
        for t in (state.TASKS.data if state.TASKS else []):
            if q in t.get("text", "").lower():
                out.append(("task", t["id"], t["text"],
                            "Done" if t.get("done") else (t.get("due") or "Reminder")))
        for c in (state.CLIPS.store.data if state.CLIPS else []):
            if c.get("type") == "text" and q in c.get("text", "").lower():
                out.append(("clip", c["id"], short(c["text"].replace("\n", " "), 80), "Clipboard"))
    return out[:MAX_RESULTS]


class GlobalSearch(QDialog):
    LABEL = {"note": "Note", "task": "Reminder", "clip": "Clipboard"}

    def __init__(self, window):
        super().__init__(window)
        self.win = window
        self.setWindowTitle("Search everything")
        self.setMinimumSize(520, 420)
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(10)
        self.input = QLineEdit()
        self.input.setObjectName("pillSearch")
        self.input.setPlaceholderText("Search notes, reminders and clipboard…  (#tag for tags)")
        self.input.setClearButtonEnabled(True)
        self.input.setFixedHeight(42)
        self.input.setAccessibleName("Search everything")
        self.input.textChanged.connect(self.refresh)
        v.addWidget(self.input)
        self.info = QLabel("")
        self.info.setObjectName("meta")
        v.addWidget(self.info)
        self.list = QListWidget()
        self.list.setAccessibleName("Search results")
        self.list.itemActivated.connect(self._open)
        self.list.itemClicked.connect(self._open)
        v.addWidget(self.list, 1)

    def refresh(self, *_):
        self.list.clear()
        res = search_all(self.input.text())
        for kind, rid, title, sub in res:
            it = QListWidgetItem(f"{self.LABEL[kind]} · {short(title, 70)}"
                                 + (f"\n{sub}" if sub else ""))
            it.setData(Qt.ItemDataRole.UserRole, (kind, rid, title))
            self.list.addItem(it)
        q = self.input.text().strip()
        self.info.setText("" if not q else f"{len(res)} result{'s' if len(res) != 1 else ''}")

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self.input.hasFocus():
            self.list.setFocus()
            if self.list.currentRow() < 0 and self.list.count():
                self.list.setCurrentRow(0)
            return
        super().keyPressEvent(e)

    def _open(self, item):
        kind, rid, title = item.data(Qt.ItemDataRole.UserRole)
        self.accept()
        w = self.win
        panel = w.panels.get(kind_panel := {"note": "notes", "task": "tasks", "clip": "clips"}[kind])
        if panel is None or w.pages.currentWidget() is not panel:
            w.show_panel(kind_panel)
        panel = w.panels.get(kind_panel)
        if panel is None:
            return
        if kind == "note":
            panel.select_note(rid)
        elif kind == "task":
            panel.cat = "all"
            panel.reload()
        else:
            panel.search.setText(title[:40])
