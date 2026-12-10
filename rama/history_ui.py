"""Search, filter, open, and selectively clear browser history."""
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QColor
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QDialog, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QLineEdit, QMenu, QMessageBox, QPushButton, QVBoxLayout,
)

from . import state
from .combo import RamaCombo
from .util import fmt_time, short

RANGES = (
    ("All time", None),
    ("Last hour", "hour"),
    ("Today", "today"),
    ("Last 7 days", "week"),
    ("Last 30 days", "month"),
)


def _cutoff(value, now=None):
    now = now or datetime.now()
    if value == "hour":
        return (now - timedelta(hours=1)).timestamp()
    if value == "today":
        return now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    if value == "week":
        return (now - timedelta(days=7)).timestamp()
    if value == "month":
        return (now - timedelta(days=30)).timestamp()
    return None


def _record_time(record):
    timestamp = record.get("time")
    if isinstance(timestamp, (int, float)):
        return float(timestamp)
    try:
        return datetime.fromisoformat(
            record["created_at"].replace("Z", "+00:00")).timestamp()
    except (KeyError, AttributeError, TypeError, ValueError):
        return 0.0


def _day_label(timestamp):
    if not timestamp:
        return "Date unknown"
    day = datetime.fromtimestamp(timestamp).date()
    today = datetime.now().date()
    if day == today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    return day.strftime("%A, %B %d, %Y")


def _hostname(url):
    try:
        return urlsplit(str(url or "")).hostname
    except ValueError:
        return None


class HistoryDialog(QDialog):
    """A browser-style history manager with search, date filters, and bulk actions."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("History")
        self.setObjectName("historyDialog")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.resize(820, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(12)
        heading = QHBoxLayout()
        title = QLabel("History")
        title.setObjectName("panelTitle")
        heading.addWidget(title)
        heading.addStretch(1)
        self.summary = QLabel()
        self.summary.setObjectName("meta")
        heading.addWidget(self.summary)
        root.addLayout(heading)

        controls = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search history by title or address…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.reload)
        controls.addWidget(self.search, 1)
        self.range_filter = RamaCombo()
        self.range_filter.setAccessibleName("History date range")
        self.range_filter.addItems([label for label, _ in RANGES])
        self.range_filter.currentTextChanged.connect(self.reload)
        controls.addWidget(self.range_filter)
        root.addLayout(controls)

        self.list = QListWidget()
        self.list.setObjectName("historyList")
        self.list.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.itemSelectionChanged.connect(self._update_actions)
        self.list.itemDoubleClicked.connect(lambda _item: self.open_selected(False))
        root.addWidget(self.list, 1)

        actions = QHBoxLayout()
        self.open_button = QPushButton("Open")
        self.open_button.clicked.connect(lambda: self.open_selected(False))
        actions.addWidget(self.open_button)
        self.new_tab_button = QPushButton("Open in New Tab")
        self.new_tab_button.clicked.connect(lambda: self.open_selected(True))
        actions.addWidget(self.new_tab_button)
        self.delete_button = QPushButton("Delete Selected")
        self.delete_button.clicked.connect(self.delete_selected)
        actions.addWidget(self.delete_button)
        actions.addStretch(1)
        self.clear_button = QPushButton("Clear browsing data…")
        self.clear_button.clicked.connect(self._clear_menu)
        actions.addWidget(self.clear_button)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        actions.addWidget(close)
        root.addLayout(actions)
        self.reload()

    def _range_value(self):
        label = self.range_filter.currentText()
        return next((value for name, value in RANGES if name == label), None)

    def _filtered_records(self):
        records = list(state.HISTORY.items() if state.HISTORY else [])
        cutoff = _cutoff(self._range_value())
        query = self.search.text().strip().casefold()
        result = []
        for record in sorted(records, key=_record_time, reverse=True):
            timestamp = _record_time(record)
            if cutoff is not None and timestamp < cutoff:
                continue
            url = str(record.get("url") or "")
            title = str(record.get("title") or url)
            if query and query not in (title + " " + url).casefold():
                continue
            result.append((record, timestamp, title, url))
        return result

    def reload(self, *_):
        records = self._filtered_records()
        total = len(state.HISTORY.items()) if state.HISTORY else 0
        self.summary.setText(
            f"{len(records)} shown · {total} total"
            if len(records) != total else f"{total} visits")
        self.list.clear()
        day = None
        for record, timestamp, title, url in records:
            section = _day_label(timestamp)
            if section != day:
                header = QListWidgetItem(section)
                header.setData(Qt.ItemDataRole.UserRole, None)
                header.setFlags(Qt.ItemFlag.NoItemFlags)
                font = QFont(header.font())
                font.setBold(True)
                header.setFont(font)
                header.setForeground(QColor(state.THEME.get("accent", "#0a84ff")))
                self.list.addItem(header)
                day = section
            item = QListWidgetItem(
                f"{short(title, 100)}\n{short(url, 140)}"
                + (f"   ·   {fmt_time(timestamp)}" if timestamp else ""))
            item.setData(Qt.ItemDataRole.UserRole, url)
            item.setToolTip(url)
            self.list.addItem(item)
        self._update_actions()

    def _update_actions(self):
        enabled = bool(self._selected_urls())
        self.delete_button.setEnabled(enabled)
        self.open_button.setEnabled(enabled)
        self.new_tab_button.setEnabled(enabled)

    def _selected_urls(self):
        return list(dict.fromkeys(
            item.data(Qt.ItemDataRole.UserRole)
            for item in self.list.selectedItems()
            if item.data(Qt.ItemDataRole.UserRole)))

    def open_selected(self, new_tab):
        urls = self._selected_urls()
        if not urls:
            return
        for index, url in enumerate(urls):
            self.window.open_url(url, new_tab=(new_tab or index > 0))

    def delete_selected(self):
        urls = self._selected_urls()
        if urls and state.HISTORY:
            state.HISTORY.remove_many(urls)
            self.reload()

    def _clear_menu(self):
        menu = QMenu(self)
        for label, value in RANGES:
            menu.addAction(
                f"Clear {label.lower()}",
                lambda _checked=False, selected=value, text=label:
                    self._clear_range(selected, text))
        menu.exec(self.clear_button.mapToGlobal(
            self.clear_button.rect().bottomLeft()))

    def _clear_range(self, value, label):
        answer = QMessageBox.question(
            self, "Clear browsing data",
            f"Remove browsing history for {label.lower()}? This cannot be undone.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        if state.HISTORY:
            state.HISTORY.clear_since(_cutoff(value))
        self.reload()

    def _context_menu(self, position):
        item = self.list.itemAt(position)
        url = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not url:
            return
        menu = QMenu(self)
        menu.addAction("Open", lambda: self.window.open_url(url))
        menu.addAction("Open in New Tab",
                       lambda: self.window.open_url(url, new_tab=True))
        menu.addAction("Copy Link", lambda: QApplication.clipboard().setText(url))
        menu.addSeparator()
        menu.addAction("Remove from history", lambda: self._remove_url(url))
        host = _hostname(url)
        if host:
            menu.addAction(
                f"Remove all from {host}",
                lambda: self._remove_domain(host))
        menu.exec(self.list.viewport().mapToGlobal(position))

    def _remove_url(self, url):
        if state.HISTORY:
            state.HISTORY.remove(url)
        self.reload()

    def _remove_domain(self, host):
        urls = {
            str(record.get("url") or "")
            for record in (state.HISTORY.items() if state.HISTORY else [])
            if _hostname(record.get("url")) == host
        }
        if state.HISTORY:
            state.HISTORY.remove_many(urls)
        self.reload()
