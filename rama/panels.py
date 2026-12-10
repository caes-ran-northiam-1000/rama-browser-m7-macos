"""In-window panels: Notes, Tasks, Clipboard, Downloads and Settings."""
import html as _html
import os
import time

from PySide6.QtCore import QPoint, QTimer, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFontDatabase, QPixmap, QTextListFormat
from PySide6.QtWidgets import (
    QMenu, QToolButton, QCheckBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QAbstractItemView, QProgressBar, QPlainTextEdit, QPushButton,
    QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QTextEdit,
    QVBoxLayout, QWidget,
)

from .combo import RamaCombo
from . import fonts, profiles, state
from .config import APP_NAME, CACHE_DIR, DATA_DIR, MAC, VERSION
from .downloads import DOWNLOAD_TYPES, matches_download
from .stores import flush_all_stores
from .themes import PALETTES, apply_theme
from .util import (bind, dir_size, fmt_due, fmt_time, human_size, new_id,
                   pref_bool, pref_int, pref_str, short)
from .widgets import CardGrid, CardList, FlowCardGrid, DueEdit, make_card, mini_button, square_card


# ------------------------------------------------------------------
# quick-add helpers used by the page context menu
# ------------------------------------------------------------------

def add_quick_note(text, source_url=""):
    link = (f'<p><a href="{_html.escape(source_url, quote=True)}">'
            f"{_html.escape(short(source_url, 70))}</a></p>") if source_url else ""
    body = "".join(f"<p>{_html.escape(line)}</p>" for line in text.splitlines())
    state.NOTES.data.insert(0, {"id": new_id(), "html": body + link,
                                "title": short(text.strip().splitlines()[0], 60),
                                "time": time.time(), "pinned": False})
    state.NOTES.save()


def add_quick_task(text, due=""):
    state.TASKS.data.insert(0, {"id": new_id(), "text": short(text, 200),
                                "done": False, "due": due, "time": time.time(),
                                "list": "", "urgent": False})
    state.TASKS.save()


class Panel(QWidget):
    title = ""
    show_head = True

    def __init__(self, window):
        super().__init__()
        self.win = window
        self.setObjectName("panel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(22, 18, 22, 18)
        self.root.setSpacing(10)
        if self.show_head:
            head = QHBoxLayout()
            t = QLabel(self.title)
            t.setObjectName("panelTitle")
            head.addWidget(t)
            head.addStretch(1)
            self.head = head
            self.root.addLayout(head)

    def on_show(self):
        pass


# ------------------------------------------------------------------
# Downloads
# ------------------------------------------------------------------

class DownloadsPanel(Panel):
    """Downloads as a grid of rounded-square cards with a three-dot menu."""
    title = "Downloads"

    def __init__(self, window):
        super().__init__(window)
        self.setObjectName("downloadsPanel")
        self.toolbar_pill = QFrame()
        self.toolbar_pill.setObjectName("downloadsToolbarPill")
        row = QHBoxLayout(self.toolbar_pill)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(8)
        self.summary = QLabel("")
        self.summary.setObjectName("meta")
        row.addWidget(self.summary)
        row.addStretch(1)
        self.search = QLineEdit()
        self.search.setObjectName("downloadsSearch")
        self.search.setFixedHeight(40)
        self.search.setPlaceholderText("Search downloads…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.reload)
        row.addWidget(self.search)
        self.type_filter = RamaCombo()
        self._set_toolbar_combo_height(self.type_filter)
        self.type_filter.addItems(["All", *DOWNLOAD_TYPES, "Other"])
        self.type_filter.currentTextChanged.connect(self.reload)
        row.addWidget(self.type_filter)
        self.status_filter = RamaCombo()
        self._set_toolbar_combo_height(self.status_filter)
        self.status_filter.addItems(
            ["All", "active", "paused", "done", "interrupted", "cancelled", "deleted"])
        self.status_filter.currentTextChanged.connect(self.reload)
        row.addWidget(self.status_filter)
        clear = mini_button("Clear finished…", self._clear_menu, "dlBtn")
        clear.setFixedHeight(40)
        self.clear_finished_button = clear
        row.addWidget(clear)
        open_folder = mini_button("Open folder", self.open_folder, "dlBtn")
        open_folder.setFixedHeight(40)
        self.open_folder_button = open_folder
        row.addWidget(open_folder)
        self.root.addWidget(self.toolbar_pill)
        self.root.addSpacing(32)
        self.cards = FlowCardGrid(gap=14)
        self.root.addWidget(self.cards, 1)
        self.live = {}      # rid -> (bar, label)
        state.DOWNLOADS.changed.connect(self.reload)
        state.DOWNLOADS.progress.connect(self._progress)
        self.reload()

    @staticmethod
    def _set_toolbar_combo_height(combo):
        combo.setFixedHeight(40)
        combo.value_btn.setFixedHeight(40)
        combo.arrow_btn.setFixedSize(40, 40)

    def on_show(self):
        self.reload()

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(state.DOWNLOADS.default_dir()))

    def _clear_menu(self, *_):
        menu = QMenu(self)
        menu.addAction("All types", lambda: state.DOWNLOADS.clear_finished())
        menu.addSeparator()
        for kind in (*DOWNLOAD_TYPES, "Other"):
            menu.addAction(kind, lambda _=False, k=kind:
                           state.DOWNLOADS.clear_finished(k))
        menu.exec(self.mapToGlobal(self.rect().topRight()))

    def reload(self):
        self.cards.clear()
        self.live.clear()
        all_recs = state.DOWNLOADS.records()
        recs = [r for r in all_recs if matches_download(
            r, self.search.text(), self.type_filter.currentText(),
            self.status_filter.currentText())]
        for r in recs:
            self.cards.add(self._card(r), len(r["name"]))
        if not recs:
            empty = QLabel("No downloads match these filters" if all_recs else "No downloads yet")
            empty.setObjectName("meta")
            empty.setMinimumHeight(40)
            self.cards.add(empty, 14)
        shown = (f"{len(recs)} of {len(all_recs)} downloads" if len(recs) != len(all_recs)
                 else f"{len(recs)} downloads")
        self.summary.setText(f"{shown} · {state.DOWNLOADS.active_count()} active")

    def _status(self, r):
        st = r["state"]
        if st == "active":
            sp = state.DOWNLOADS.speed(r["id"])
            tail = f" · {human_size(sp)}/s" if sp else ""
            tot = f" of {human_size(r['total'])}" if r["total"] else ""
            return f"{human_size(r['received'])}{tot}{tail}"
        if st == "done":
            return f"Done · {human_size(r['total'])}"
        if st == "paused":
            return f"Paused · {human_size(r['received'])}"
        if st == "deleted":
            return "File deleted"
        return st.capitalize() + (f" · {r['error']}" if r.get("error") else "")

    def _card(self, r):
        rid, st = r["id"], r["state"]
        D = state.DOWNLOADS
        card, v = square_card()
        # top row: type badge (left) + three-dot menu (top-right)
        top = QHBoxLayout()
        ext = (os.path.splitext(r["name"])[1].lstrip(".") or "file").upper()[:5]
        badge = QLabel(ext)
        badge.setObjectName("meta")
        badge.setStyleSheet("font-weight:700;")
        top.addWidget(badge)
        top.addStretch(1)
        dots = QToolButton()
        dots.setObjectName("dots")
        dots.setText("⋯")
        dots.setToolTip("More actions")
        dots.setCursor(Qt.CursorShape.PointingHandCursor)
        dots.clicked.connect(lambda _=False, r=r, b=dots: self._menu(r, b))
        top.addWidget(dots)
        v.addLayout(top)
        name = QLabel(short(r["name"], 120))
        name.setStyleSheet("font-weight: 600;")
        name.setWordWrap(True)
        v.addWidget(name)
        status = QLabel(self._status(r))
        status.setObjectName("meta")
        status.setWordWrap(True)
        v.addWidget(status)
        when = QLabel(fmt_time(r.get("started")) if r.get("started") else "")
        when.setObjectName("meta")
        v.addWidget(when)
        if st in ("active", "paused"):
            bar = QProgressBar()
            bar.setTextVisible(False)
            bar.setFixedHeight(8)
            bar.setRange(0, 100)
            bar.setValue(int(100 * r["received"] / r["total"]) if r["total"] else 0)
            if not r["total"]:
                bar.setRange(0, 0)
            v.addWidget(bar)
            self.live[rid] = (bar, status)
        v.addStretch(1)
        if st in ("active", "paused"):
            row = QHBoxLayout()
            row.addWidget(mini_button("Pause" if st == "active" else "Resume",
                                      bind(D.pause if st == "active" else D.resume, rid), "dlBtn"))
            row.addWidget(mini_button("Cancel", bind(D.cancel, rid), "dlBtnDanger"))
            v.addLayout(row)
        return card

    # ---- three-dot menu -------------------------------------------------
    @staticmethod
    def _reader_supported(path):
        from .docviewer import is_document
        return is_document(path) or os.path.splitext(path)[1].lower() in (".html", ".htm")

    def _menu(self, r, anchor):
        rid, st, D = r["id"], r["state"], state.DOWNLOADS
        exists = os.path.exists(r["path"])
        m = QMenu(self)
        a = m.addAction("Open", lambda: self._open(r))
        a.setEnabled(st == "done" and exists)
        a = m.addAction("Reveal in File Manager", lambda: D.reveal(rid))
        a.setEnabled(exists)
        m.addSeparator()
        m.addAction("Remove from List", lambda: D.remove(rid))
        a = m.addAction("Delete File", lambda: self._delete_file(r))
        a.setEnabled(exists and st in ("done", "cancelled", "interrupted"))
        m.addSeparator()
        a = m.addAction("Retry Download", lambda: self._retry(r))
        a.setEnabled(st in ("interrupted", "cancelled", "deleted", "done") and bool(r.get("url")))
        if st == "done" and exists and self._reader_supported(r["path"]):
            m.addAction("Open in Reader Mode", lambda: self._open_reader(r))
        m.exec(anchor.mapToGlobal(anchor.rect().bottomRight()) - QPoint(m.sizeHint().width(), 0))

    def _open(self, r):
        from .docviewer import is_document
        if is_document(r["path"]) and os.path.exists(r["path"]):
            self.win.open_document(r["path"])
        else:
            state.DOWNLOADS.open_file(r["id"])

    def _open_reader(self, r):
        from .docviewer import is_document
        if is_document(r["path"]):
            self.win.open_document(r["path"])        # document viewer is the reader view
            return
        view = self.win.add_tab(url=QUrl.fromLocalFile(r["path"]).toString())
        self.win.show_web()

        def go(ok, v=view):
            try:
                v.loadFinished.disconnect(go)
            except (TypeError, RuntimeError):
                pass
            if ok:
                self.win.open_reader(False, v)
        view.loadFinished.connect(go)

    def _delete_file(self, r):
        if QMessageBox.question(self, "Delete file",
                                f"Permanently delete “{short(r['name'], 50)}” from disk?") == \
                QMessageBox.StandardButton.Yes:
            if not state.DOWNLOADS.delete_file(r["id"]):
                QMessageBox.warning(self, "Delete file", "The file could not be deleted.")

    def _retry(self, r):
        view = self.win.current_view() or self.win.add_tab(blank=True)
        state.DOWNLOADS.retry(r["id"], view.page())

    def _progress(self, rid):
        pair = self.live.get(rid)
        rec = state.DOWNLOADS.get(rid)
        if not (pair and rec):
            return
        bar, label = pair
        if rec["total"]:
            bar.setRange(0, 100)
            bar.setValue(int(100 * rec["received"] / rec["total"]))
        label.setText(self._status(rec))
