"""Clipboard history: rounded-square cards, five per row."""
import html as _html

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu,
                               QMessageBox, QToolButton)

from . import state
from .panels import Panel, add_quick_note
from .util import bind, fmt_time, pref_bool, short
from .widgets import CardGrid, mini_button, square_card


class ClipboardPanel(Panel):
    title = "Clipboard"
    COLS = 5

    def __init__(self, window):
        super().__init__(window)
        header = QFrame()
        header.setObjectName("clipboardHeader")
        row = QHBoxLayout(header)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(12)
        self.search = QLineEdit()
        self.search.setObjectName("clipboardSearch")
        self.search.setPlaceholderText("Search clipboard history…")
        self.search.setMinimumHeight(54)
        self.search.textChanged.connect(self.reload)
        row.addWidget(self.search, 1)
        self.capture = QCheckBox("Clipboard On")
        self.capture.setChecked(pref_bool("clip_capture", True))
        self.capture.toggled.connect(lambda on: state.S.setValue("clip_capture", on))
        row.addWidget(self.capture)
        clear_btn = mini_button("Clear (Keep Pinned)", self.clear)
        clear_btn.setMinimumHeight(48)
        row.addWidget(clear_btn)
        self.root.addWidget(header)
        self.cards = CardGrid(self.COLS)
        self.root.addWidget(self.cards, 1)
        state.CLIPS.store.changed.connect(self._changed)
        self.reload()

    def on_show(self):
        self.reload()

    def _changed(self, _origin=None):
        if self.isVisible():
            self.reload()

    def clear(self):
        state.CLIPS.clear(keep_pinned=True)
        self.reload()

    def reload(self, *_):
        q = self.search.text().lower().strip()
        recs = sorted(state.CLIPS.store.data,
                      key=lambda r: (not r.get("pinned"), -r["time"]))
        self.cards.clear()
        for r in recs:
            if q and (r["type"] != "text" or q not in r["text"].lower()):
                continue
            self.cards.add(self._card(r))

    def _card(self, r):
        card, v = square_card()
        top = QHBoxLayout()
        kind = QLabel(("📌 " if r.get("pinned") else "") +
                      ("Image" if r["type"] == "image" else "Text"))
        kind.setObjectName("meta")
        top.addWidget(kind)
        top.addStretch(1)
        more = QToolButton()
        more.setObjectName("dots")
        more.setText("⋯")
        more.setCursor(Qt.CursorShape.PointingHandCursor)
        menu = QMenu(more)
        menu.addAction("Unpin" if r.get("pinned") else "Pin", bind(self._pin, r["id"]))
        if r["type"] == "text":
            menu.addAction("Save to note", bind(add_quick_note, r["text"]))
        menu.addSeparator()
        menu.addAction("Delete", bind(self._del, r["id"]))
        more.setMenu(menu)
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        top.addWidget(more)
        v.addLayout(top)

        if r["type"] == "image":
            thumb = QLabel()
            thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            try:
                pm = QPixmap()
                pm.loadFromData(state.CLIPS.read_image(r["path"]))
                if not pm.isNull():
                    thumb.setPixmap(pm.scaled(
                        150, 100, Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation))
                else:
                    thumb.setText("Image unavailable")
            except (OSError, ValueError) as exc:
                thumb.setText("Image unavailable")
                thumb.setToolTip(str(exc))
            v.addWidget(thumb, 1)
            sub = f"{r.get('w', '?')}×{r.get('h', '?')}"
        else:
            lab = QLabel(_html.escape(short(r["text"], 160)))
            lab.setWordWrap(True)
            lab.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            v.addWidget(lab, 1)
            sub = f"{len(r['text'])} chars"
        meta = QLabel(f"{sub} · {fmt_time(r['time'])}")
        meta.setObjectName("meta")
        v.addWidget(meta)
        v.addWidget(mini_button("Copy", bind(self._copy_item, r)))
        return card

    def _copy_item(self, record):
        try:
            state.CLIPS.copy_item(record)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Clipboard item unavailable", str(exc))

    def _pin(self, rid):
        state.CLIPS.toggle_pin(rid)
        self.reload()

    def _del(self, rid):
        state.CLIPS.delete(rid)
        self.reload()
