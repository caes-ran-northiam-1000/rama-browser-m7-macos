"""Native manager for app buttons shown on the navigation toolbar."""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel,
    QMessageBox, QPushButton, QScrollArea, QStackedWidget, QToolButton,
    QVBoxLayout, QWidget,
)

from .util import pref_json, set_json

HIDDEN_KEY = "hidden_navigation_buttons"


class NavigationButtonEditor(QDialog):
    app_activated = Signal(str)
    APP_KEYS = {
        "notes", "tasks", "clips", "downloads", "bookmarks", "history",
        "search_all", "settings", "user",
    }

    def __init__(self, buttons, parent=None, available_width=None):
        super().__init__(parent)
        self.setWindowTitle("Navigation Bar")
        self.resize(650, 600)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)
        self.pages = QStackedWidget(self)
        root.addWidget(self.pages, 1)

        self.surface = QFrame(self)
        self.surface.setObjectName("navigationAppsSurface")
        surface_layout = QVBoxLayout(self.surface)
        surface_layout.setContentsMargins(18, 16, 18, 14)
        surface_layout.setSpacing(10)
        header = QHBoxLayout()
        title = QLabel("Apps")
        title.setObjectName("navigationAppsTitle")
        header.addWidget(title)
        header.addStretch(1)
        surface_layout.addLayout(header)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("navigationAppsList")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.apps_host = QWidget()
        self.apps_layout = QVBoxLayout(self.apps_host)
        self.apps_layout.setContentsMargins(2, 2, 8, 2)
        self.apps_layout.setSpacing(9)
        self.scroll.setWidget(self.apps_host)
        surface_layout.addWidget(self.scroll, 1)

        self.manage_button = QPushButton("Manage Navigation Bar")
        self.manage_button.setObjectName("navigationManageButton")
        self.manage_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.manage_button.clicked.connect(self._show_manage_page)
        surface_layout.addWidget(self.manage_button)
        self.pages.addWidget(self.surface)

        hidden = pref_json(HIDDEN_KEY, [])
        self.checkboxes = {}
        self.launch_buttons = {}
        self.widths = {}
        self.available_width = available_width
        self._managed_keys = set()
        self._labels = {}
        for entry in buttons:
            key, label, width, default_visible = entry[:4]
            category = entry[4] if len(entry) > 4 else "Apps"
            self._labels[key] = label
            self.widths[key] = width
            self._managed_keys.add(key)
            if key not in self.APP_KEYS or category != "Apps":
                continue
            checkbox = QCheckBox(label)
            checkbox.setObjectName("navigationAppVisibility")
            checkbox.setCursor(Qt.CursorShape.PointingHandCursor)
            checkbox.setChecked(key not in hidden and default_visible)
            self.checkboxes[key] = checkbox
            row = QFrame(self.apps_host)
            row.setObjectName("navigationAppRow")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(4, 2, 4, 2)
            launch = QPushButton(label, row)
            launch.setObjectName("navigationAppPill")
            launch.setCursor(Qt.CursorShape.PointingHandCursor)
            launch.setMinimumHeight(44)
            launch.clicked.connect(
                lambda _checked=False, app_key=key: self._launch_app(app_key))
            self.launch_buttons[key] = launch
            row_layout.addWidget(launch, 1)
            self.apps_layout.addWidget(row)
        self.apps_layout.addStretch(1)

        self.manage_surface = QFrame(self)
        self.manage_surface.setObjectName("navigationAppsSurface")
        manage_layout = QVBoxLayout(self.manage_surface)
        manage_layout.setContentsMargins(18, 16, 18, 14)
        manage_layout.setSpacing(10)
        manage_header = QHBoxLayout()
        self.back_button = QPushButton("‹  Apps")
        self.back_button.setObjectName("navigationManageBack")
        self.back_button.clicked.connect(self._show_apps_page)
        manage_header.addWidget(self.back_button)
        manage_header.addStretch(1)
        manage_title = QLabel("Manage Navigation Bar")
        manage_title.setObjectName("navigationAppsTitle")
        manage_header.addWidget(manage_title)
        manage_layout.addLayout(manage_header)
        self.manage_scroll = QScrollArea()
        self.manage_scroll.setWidgetResizable(True)
        self.manage_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.manage_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.manage_host = QWidget()
        self.manage_layout = QVBoxLayout(self.manage_host)
        self.manage_layout.setContentsMargins(2, 2, 8, 2)
        self.manage_layout.setSpacing(10)
        self.manage_scroll.setWidget(self.manage_host)
        manage_layout.addWidget(self.manage_scroll, 1)

        controls = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Save)
        controls.rejected.connect(self.reject)
        controls.accepted.connect(self._save)
        manage_layout.addWidget(controls)
        self.pages.addWidget(self.manage_surface)
        self._build_manage_options(buttons, hidden)

    def _build_manage_options(self, buttons, hidden):
        groups = {}
        for entry in buttons:
            key, label = entry[0], entry[1]
            category = entry[4] if len(entry) > 4 else "Apps"
            groups.setdefault(category, []).append((key, label))
        for category, entries in groups.items():
            title = QLabel(category)
            title.setObjectName("navigationManageSection")
            self.manage_layout.addWidget(title)
            for key, label in entries:
                checkbox = QCheckBox(label)
                checkbox.setObjectName("navigationManageToggle")
                checkbox.setCursor(Qt.CursorShape.PointingHandCursor)
                checkbox.setChecked(key not in hidden and
                                    self._default_visible(buttons, key))
                self.checkboxes[key] = checkbox
                self.manage_layout.addWidget(checkbox)
        self.manage_layout.addStretch(1)

    @staticmethod
    def _default_visible(buttons, key):
        entry = next((item for item in buttons if item[0] == key), None)
        return bool(entry[3]) if entry else False

    def _show_manage_page(self):
        self.pages.setCurrentWidget(self.manage_surface)

    def _show_apps_page(self):
        self.pages.setCurrentWidget(self.surface)

    def _launch_app(self, key):
        self.hide()
        self.accept()
        QTimer.singleShot(0, lambda app_key=key: self.app_activated.emit(app_key))

    def _save(self):
        selected = [
            key for key, checkbox in self.checkboxes.items()
            if checkbox.isChecked()
        ]
        requested = sum(self.widths[key] + 6 for key in selected)
        if self.available_width is not None and requested > self.available_width:
            QMessageBox.information(
                self, "Navigation bar is full",
                "Navigation bar is full. Hide one or more apps to make room.")
            return
        hidden = [
            key for key in pref_json(HIDDEN_KEY, [])
            if key not in self._managed_keys
        ]
        hidden.extend(
            key for key, checkbox in self.checkboxes.items()
            if not checkbox.isChecked())
        set_json(HIDDEN_KEY, hidden)
        self.accept()
