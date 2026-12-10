"""The main browser window: tabs, toolbar, find bar, menus, session."""
import json
import logging
import os
import time

from .startup_trace import trace

# Resolve optional WebEngine resources before importing QtWebEngineCore.
trace("import.browser.profiles.begin")
from . import profiles
trace("import.browser.profiles.end")

trace("import.browser.qtcore.begin")
from PySide6.QtCore import (
    QPointF, QStringListModel, QTimer, QUrl, Qt, QRectF,
)
trace("import.browser.qtcore.end")
from PySide6.QtGui import (
    QAction, QBrush, QColor, QConicalGradient, QDesktopServices, QFont, QFontDatabase,
    QGuiApplication, QIcon, QKeySequence, QPainter, QPen, QShortcut,
)
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineContextMenuRequest, QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QFileDialog, QFontDialog, QFrame, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox,
    QPushButton, QSizePolicy, QSplitter, QStackedWidget, QTabBar, QToolButton,
    QVBoxLayout, QWidget,
)

from rama_shell import AppShell

from . import fonts as fontmod, motion, notify, reader, recent_tabs, state
from .config import DATA_DIR
from .repository import Repository, utc_now
from .appearance import FontManagerDialog, AccentManagerDialog
from .command_palette import CommandPalette
from .popups import (
    AddressDropdown, DownloadButton, ProfileMenu,
    avatar_pixmap, squircle_path,
)
from .config import (ADDRESS_WIDTH, APP_NAME, CONTROL_HEIGHT, MAC, ORGANIZATION,
                     VIEWPORT_PADDING, WINDOW_MIN_HEIGHT, WINDOW_MIN_WIDTH)
from .docviewer import DocumentViewer
from .panels import add_quick_note, add_quick_task
from .history_ui import HistoryDialog
from .system_monitor import SystemMonitorDialog, sampler
from .scrollbar import RamaScrollbar
from .pip import ENTER_JS as PIP_ENTER_JS, EXIT_JS as PIP_EXIT_JS, PipWindow
from .settings_panel import permission_default
from .panel_registry import PANELS
from .security import Auth, Bridge
from .navigation import resolve_navigation_url
from .site_privacy import effective_option, hostname_for_url, with_site_override
from .tab_ui import (GROUP_COLORS, OpenTabsDialog, RecentlyClosedDialog,
                     VerticalTabsPanel)
from .tab_order import apply_tab_order
from .mac_gestures import MacGestureController
from . import memory_policy
from .util import (bind, display_site, home_url, is_internal, pref_bool,
                   new_id, pref_int, pref_json, pref_str, search_url, set_json,
                   short, url_from_text)
from .widgets import (AddressBar, DeferredTab, ListDialog, RamaPage,
                      RoundedWebView, TabBar)


# ======================================================================
# 1. CONSTANTS & PERMISSION MAPPINGS
# Defines internal URLs, human-readable permission prompts, and sidebar panel classes.
# ======================================================================
START_URL = "rama://start/"
BLANK_URL = "rama://blank/"
PERM_TEXT = {
    "Geolocation": "know your location",
    "MediaAudioCapture": "use your microphone",
    "MediaVideoCapture": "use your camera",
    "MediaAudioVideoCapture": "use your camera and microphone",
    "DesktopVideoCapture": "capture your screen",
    "DesktopAudioVideoCapture": "capture your screen and audio",
    "Notifications": "show notifications",
    "ClipboardReadWrite": "read your clipboard",
}
PERM_AUTO = {"ClipboardSanitizedWrite", "MouseLock"}

_session_timer = None


class ProfileIndicatorButton(QToolButton):
    """Round avatar button with an accent orbit while a page is loading."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loading = False
        self._angle = 0
        self._spinner = QTimer(self)
        self._spinner.setInterval(16)
        self._spinner.timeout.connect(self._advance)

    def set_loading(self, loading):
        self._loading = bool(loading)
        if self._loading:
            self._spinner.start()
        else:
            self._spinner.stop()
        self.update()

    def _advance(self):
        self._angle = (self._angle + 8) % 360
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._loading:
            return
        rect = QRectF(self.rect()).adjusted(2.5, 2.5, -2.5, -2.5)
        gradient = QConicalGradient(rect.center(), self._angle)
        start = QColor(state.S.value(
            "accent_gradient_start", state.THEME.get("accent", "#0a84ff"), type=str))
        end = QColor(state.S.value(
            "accent_gradient_end", state.THEME.get("accent", "#0a84ff"), type=str))
        if not pref_bool("accent_gradient_enabled", False):
            end = QColor(state.THEME.get("accent", "#0a84ff"))
        gradient.setColorAt(0, start)
        gradient.setColorAt(.72, end)
        gradient.setColorAt(1, start)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QBrush(gradient), 2.5))
        painter.drawEllipse(rect)


# ======================================================================
# 2. SESSION PERSISTENCE HELPERS
# Debounces and saves open windows and tabs to disk so sessions can be restored.
# ======================================================================
def save_session():
    """Writes a snapshot of all non-private open windows to persistent storage."""
    if state.QUITTING:
        return
    wins = [w for w in state.WINDOWS if not w.private and not w._closing and w.views]
    if wins:
        from . import workspaces
        for window in wins:
            workspaces.update_active(window)
        snapshots = [w.snapshot() for w in wins]
        for snapshot in snapshots:
            snapshot["updated_at"] = utc_now()
        Repository.write_json(os.path.join(DATA_DIR, "session.json"), snapshots)


def schedule_session_save():
    """Delays saving the session by 1 second to avoid excessive disk writes."""
    global _session_timer
    if _session_timer is None:
        _session_timer = QTimer()
        _session_timer.setSingleShot(True)
        _session_timer.setInterval(1000)
        _session_timer.timeout.connect(save_session)
    _session_timer.start()


# ======================================================================
# 3. MAIN BROWSER WINDOW CLASS
# Manages window initialization, layout, tabs, navigation, panels, and lifecycle.
# ======================================================================
_SHELL_CTX = None


def _browser_shell_ctx():
    """Shared rama-shell context (prefs + UIStyle) for every browser window.

    The shell keeps its own QSettings group ("RamaBrowserShell") so chrome
    preferences never collide with browser settings in state.S.
    """
    global _SHELL_CTX
    if _SHELL_CTX is None:
        from rama_shell import AppContext, Prefs, UIStyle
        prefs = Prefs(ORGANIZATION, "RamaBrowserShell",
                      defaults={"reduce_transparency": True})
        ui = UIStyle(prefs)
        ui.apply()
        # ui.apply() owns the app stylesheet/palette/font; restore the
        # browser's own theme pass and then re-apply the combined sheet so
        # the shell chrome is styled on top of the browser QSS.
        from .themes import apply_theme
        apply_theme()
        fontmod.apply_ui_font()
        app = QApplication.instance()
        ui._base_qss = app.styleSheet()
        app.setStyleSheet(ui.qss())
        # Nearly-square main panel: the shell paints its corner radius from
        # PANEL_RADIUS, which panel.py bound at import time.
        import rama_shell.chrome.panel as _shell_panel
        _shell_panel.PANEL_RADIUS = 4
        _SHELL_CTX = AppContext(prefs, ui, APP_NAME, ORGANIZATION)
    return _SHELL_CTX


class BrowserWindow(AppShell):
    app_name = APP_NAME
    org = ORGANIZATION

    # ------------------------------------------------------------------
    # 3A. Initialization & Window Setup
    # The rama-shell AppShell supplies the frame (title bar, left rail,
    # drawer, page stack); this class supplies the browsing surface.
    # ------------------------------------------------------------------
    def __init__(self, blank=False, private=False, session=None, profile_id=None):
        self._bw_args = (blank, private, session, profile_id)
        trace("browser.window.qt_base_construct.begin")
        super().__init__(_browser_shell_ctx())
        trace("browser.window.qt_base_construct.end")
        if self.private:
            self.setWindowTitle(APP_NAME + " — Incognito")
        self.resize(1280, 800)
        self.setMinimumSize(WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT)
        self.rama_scrollbar = RamaScrollbar(self)
        self.rama_scrollbar.setObjectName("ramaScrollbar")
        self._memory_policy_warned = False
        self._memory_timer = None
        if state.SERVICES is None and memory_policy.lifecycle_supported(
                QWebEnginePage):
            self._memory_timer = QTimer(self)
            self._memory_timer.setInterval(30_000)
            self._memory_timer.timeout.connect(self._check_memory_pressure)
            self._memory_timer.start()
        self._gesture_controller = MacGestureController(self)
        if MAC:
            self._gesture_controller.install_tree()
        state.WINDOWS.append(self)

        _blank, _private, session, _profile_id = self._bw_args
        if session:
            trace("session.restore.begin", tab_count=len(session.get("tabs", [])))
            self.restore(session)
            trace("session.restore.end")
        elif not _blank:
            self.add_tab(url=home_url())
        trace("browser.window.show.begin")
        self.show()
        trace("browser.window.show.end")

    # ------------------------------------------------------------------
    # rama-shell hooks: state, chrome placement, drawer body, main page
    # ------------------------------------------------------------------
    def setup(self):
        """Initialise browser state before the shell builds its chrome."""
        _blank, private, session, profile_id = self._bw_args
        session = session or {}
        self._session_id = session.get("id") or new_id()
        self._session_created_at = session.get("created_at") or utc_now()
        self.private = private
        self.workspace_id = session.get("workspace_id")
        self.profile_id = None if private else (profile_id or "default")
        self.profile = (state.PRIVATE_PROFILE if private
                        else profiles.get_profile(self.profile_id))
        self.views = {}
        self.tab_groups = {}
        self._next_id = 1
        self._closing = False
        self._printer = None
        self._fs_active = False
        self.panels = {}
        self.acts = {}
        self.shortcut_defaults = {}
        self.shortcut_actions = {}
        self.nav_buttons = {}
        self._last_offer = None
        self._build_nav_widgets()

    def _build_actions(self):
        """Shell shortcuts first, then browser shortcuts.

        Page zoom keeps Ctrl+= / Ctrl+- / Ctrl+0 and Ctrl+, keeps opening the
        Rama settings panel, so the colliding shell actions are disabled.
        """
        before = set(self.findChildren(QAction))
        super()._build_actions()
        for act in self.findChildren(QAction):
            if act not in before and act.text() in (
                    "Zoom In", "Zoom Out", "Reset Zoom", "Settings"):
                act.setEnabled(False)
        self._build_browser_actions()

    def build_drawer_body(self):
        """The drawer hosts only the tab list."""
        self.vertical_tabs = VerticalTabsPanel(self)
        self.vertical_tabs.setMinimumWidth(0)
        return self.vertical_tabs

    def build_main_page(self):
        """The browsing surface hosted inside the shell's HOME page."""
        return self._build_content()

    def _rail_button(self, text, tip, fn):
        button = QToolButton(self)
        button.setObjectName("navButton")
        button.setText(text)
        button.setToolTip(tip)
        button.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
        button.clicked.connect(bind(fn))
        return button

    def _build_apps_menu(self):
        """Every secondary feature lives here, grouped like the profile menu."""
        menu = QMenu(self)
        for group in self.menu_groups:
            for key in group:
                act = self.acts.get(key)
                if act is not None:
                    menu.addAction(act)
            menu.addSeparator()
        for key in ("system_monitor", "profiles", "workspaces",
                    "recently_closed"):
            act = self.acts.get(key)
            if act is not None:
                menu.addAction(act)
        menu.addSeparator()
        user_act = QAction("User & Account", menu)
        user_act.triggered.connect(lambda: self.show_panel("user"))
        menu.addAction(user_act)
        return menu

    def on_ready(self):
        """Minimal chrome: essentials on the title bar, three icons on the rail."""
        # Top railing: the browsing cluster, left of the title-bar stretch.
        # _title_layout items are [toggle, back, page_title, stretch, extras].
        self.page_title.setVisible(False)   # window title already says it
        insert_at = 3
        for widget in (self.btn_profile, self.btn_back, self.btn_fwd,
                       self.btn_home, self.btn_reload, self.address,
                       self.tabs_control, self.btn_privacy):
            self._title_layout.insertWidget(insert_at, widget)
            insert_at += 1
        # Left rail: tabs, apps menu and downloads only.
        self.add_rail_widget(
            self._rail_button("▤", "Tabs (Ctrl+B)", self.toggle_drawer))
        self.btn_apps = QToolButton(self)
        self.btn_apps.setObjectName("navButton")
        self.btn_apps.setText("≡")
        self.btn_apps.setToolTip("Apps and options")
        self.btn_apps.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
        self.btn_apps.setMenu(self._build_apps_menu())
        self.btn_apps.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.add_rail_widget(self.btn_apps)
        self.add_rail_widget(self.btn_dl)
        self.userRequested.connect(lambda: self.show_panel("user"))
        state.DOWNLOADS.changed.connect(self._dl_update)
        state.DOWNLOADS.progress.connect(self._dl_update)
        state.DOWNLOADS.completed.connect(self._dl_done)
        self.refresh_profile_button()
        # Widgets not placed on the chrome stay parented to the window.
        for entry in self.nav_buttons.values():
            widget = entry["widget"]
            if widget.parent() is None:
                widget.setParent(self)

    # ------------------------------------------------------------------
    # 3B. Keyboard Shortcuts & Menu Actions
    # Creates QActions and binds global keyboard shortcuts to browser methods.
    # ------------------------------------------------------------------
    def _act(self, key, text, shortcut, fn, extra=()):
        """Helper to register a QAction with primary and secondary shortcuts."""
        a = QAction(text, self)
        defaults = [QKeySequence(s) for s in ((shortcut,) if shortcut else ()) + tuple(extra)]
        self.shortcut_defaults[key] = [seq.toString(QKeySequence.SequenceFormat.PortableText)
                                       for seq in defaults]
        self.shortcut_actions[key] = a
        overrides = pref_json("shortcut_overrides", {})
        custom = overrides.get(key)
        keys = ([QKeySequence(custom)] if isinstance(custom, str) and custom
                else [] if key in overrides else defaults)
        if keys:
            a.setShortcuts(keys)
        a.triggered.connect(bind(fn))
        self.addAction(a)
        self.acts[key] = a
        return a

    def _build_browser_actions(self):
        """Registers all browser shortcuts (tabs, navigation, zoom, panels, tools)."""
        A = self._act
        A("new_tab", "New Tab", "Ctrl+T", self.new_tab)
        A("new_window", "New Window", "Ctrl+N", self.new_window)
        A("new_private", "New Incognito Window", "Ctrl+Shift+N", self.new_private)
        A("close_tab", "Close Tab", "Ctrl+W", self.close_current_tab)
        A("reopen", "Reopen Closed Tab", "Ctrl+Shift+T", self.reopen_tab)
        A("search_tabs", "Search Open Tabs…", "Ctrl+Shift+A", self.show_open_tabs)
        A("palette", "Rama Command…", "Ctrl+K", self.show_command_palette,
          ("Ctrl+Shift+P",))
        A("vertical_tabs", "Toggle Vertical Tabs", None, self.toggle_vertical_tabs)
        A("split_view", "Split View", None, self.toggle_split_view)
        A("focus_addr", "Focus Address Bar", "Ctrl+L", self.focus_address)
        A("find", "Find in Page…", "Ctrl+F", self.open_find)
        A("reload", "Reload", "Ctrl+R", self.reload_or_stop, ("F5",))
        A("hard_reload", "Hard Reload", "Ctrl+Shift+R", self.hard_reload)
        A("back", "Back", "Alt+Left", self.go_back, ("Ctrl+[",))
        A("forward", "Forward", "Alt+Right", self.go_forward, ("Ctrl+]",))
        A("home", "Home", "Alt+Home", self.go_home)
        A("open_doc", "Open Document…", "Ctrl+O", self.open_document_dialog)
        A("pip", "Picture in Picture", "Ctrl+Alt+P", self.toggle_pip)
        A("zoom_in", "Zoom In", "Ctrl+=", lambda: self.zoom(+0.1), ("Ctrl++",))
        A("zoom_out", "Zoom Out", "Ctrl+-", lambda: self.zoom(-0.1))
        A("zoom_reset", "Actual Size", "Ctrl+0", lambda: self.zoom(0))
        A("bookmark", "Bookmark This Page", "Ctrl+D", self.toggle_bookmark)
        A("bookmarks", "Bookmarks…", "Ctrl+Shift+O", self.show_bookmarks)
        A("history", "History…", "Meta+Y", self.show_history, ("Ctrl+Y",))
        A("downloads", "Downloads", "Ctrl+Shift+J", lambda: self.show_panel("downloads"))
        A("notes", "Notes", "Ctrl+Alt+N", lambda: self.show_panel("notes"))
        A("tasks", "Reminders", "Ctrl+Alt+K", lambda: self.show_panel("tasks"))
        A("clips", "Clipboard History", "Ctrl+Alt+V", lambda: self.show_panel("clips"))
        A("search_all", "Search Notes, Reminders & Clipboard…", "Ctrl+Alt+F", self.show_global_search)
        A("workspaces", "Workspaces…", None, self.manage_workspaces)
        A("profiles", "Manage Profiles…", None, self.manage_profiles)
        A("recently_closed", "Recently Closed Tabs…", None, self.show_recently_closed)
        A("system_monitor", "System Monitor…", None, self.show_system_monitor)
        A("settings", "Settings…", "Ctrl+,", lambda: self.show_panel("settings"))
        A("print", "Print…", "Ctrl+P", self.print_page)
        A("pdf", "Save Page as PDF…", None, self.save_pdf)
        A("save_page", "Save Page As…", "Ctrl+S", self.save_page)
        A("reader", "Reader Mode", "Ctrl+Alt+R", self.toggle_reader)
        A("read_aloud", "Read Page Aloud", None, self.read_page_aloud)
        A("reset_accent", "Reset Window Color", None, self.reset_accent)
        A("view_source", "View Page Source", "Ctrl+U", self.view_source)
        A("devtools", "Developer Tools", "F12", self.open_devtools, ("Ctrl+Alt+I",))
        A("fullscreen", "Toggle Full Screen", "F11", self.toggle_fullscreen)
        A("next_tab", "Next Tab", "Ctrl+Tab", lambda: self.cycle_tab(1))
        A("prev_tab", "Previous Tab", "Ctrl+Shift+Tab", lambda: self.cycle_tab(-1))
        A("quit", "Quit", "Ctrl+Q", self.quit_app)
        for n in range(1, 10):
            A(f"tab{n}", f"Tab {n}", f"Ctrl+{n}", lambda n=n: self.jump_tab(n))

    def apply_shortcut_overrides(self, overrides):
        """Apply and persist one primary key sequence per browser action."""
        for key, action in self.shortcut_actions.items():
            if key in overrides:
                shortcut = overrides[key]
                sequences = [QKeySequence(shortcut)] if shortcut else []
            else:
                sequences = [QKeySequence(value)
                             for value in self.shortcut_defaults.get(key, [])]
            action.setShortcuts(sequences)
        set_json("shortcut_overrides", overrides)

    def _nav_button(self, text, tip, fn, menu=None):
        """Creates a uniform square toolbar button with optional dropdown menu."""
        b = QToolButton()
        b.setObjectName("navButton")
        b.setText(text)
        b.setToolTip(tip)
        b.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
        if menu is not None:
            b.setMenu(menu)
            b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        else:
            b.clicked.connect(bind(fn))
        return b

    def _add_nav_widget(self, toolbar, key, label, widget):
        if not widget.accessibleName():
            widget.setAccessibleName(label)
        # `toolbar` is kept for signature compatibility; the shell places the
        # widget itself, so no QToolBar action is created (action=None).
        action = toolbar.addWidget(widget) if toolbar is not None else None
        self.nav_buttons[key] = {
            "label": label, "widget": widget, "action": action,
            "width": widget.sizeHint().width(),
        }
        return widget

    def _add_nav_button(self, toolbar, key, label, text, callback, width=None):
        button = self._nav_button(text, label, callback)
        if width:
            button.setFixedWidth(width)
        self._add_nav_widget(toolbar, key, label, button)
        return button

    def show_system_monitor(self):
        if getattr(self, "_stats_dialog", None) is not None:
            self._stats_dialog.raise_()
            self._stats_dialog.activateWindow()
            return
        dialog = SystemMonitorDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dialog.destroyed.connect(lambda *_: setattr(self, "_stats_dialog", None))
        self._stats_dialog = dialog
        dialog.show()

    def _update_monitor_buttons(self):
        sample = sampler().current()
        if sample is not None:
            self._on_system_sample(sample)

    def _on_system_sample(self, sample):
        if not sample["available"]:
            self.btn_network.setText("↓ —")
            self.btn_cpu.setText("CPU —")
            self.btn_gpu.setText("GPU —")
            return
        from .system_monitor import format_rate
        self.btn_network.setText(
            "↓%s ↑%s" % (
                format_rate(sample["download"]), format_rate(sample["upload"])))
        self.btn_cpu.setText(
            "CPU %d%%" % sample["cpu"] if sample["cpu"] is not None else "CPU —")
        self.btn_gpu.setText(
            "GPU %d%%" % sample["gpu"] if sample["gpu"] is not None else "GPU —")
        self.btn_network.setToolTip(
            "Current network rates · click for interface totals")
        self.btn_cpu.setToolTip("Current CPU utilization · click for system stats")
        self.btn_gpu.setToolTip(
            "GPU utilization · unavailable unless a supported GPU telemetry provider is installed")

    # ------------------------------------------------------------------
    # 3C. UI Layout Construction (Nav Widgets, Find Bar, Viewport)
    # Buttons are created here unplaced; the rama-shell places them on the
    # title bar, left rail and drawer in on_ready()/build_drawer_body().
    # ------------------------------------------------------------------
    def _build_nav_widgets(self):
        """Creates the navigation cluster and app buttons (unplaced)."""
        # Profile icon (immediately before Back) -> unified profile + menu panel
        self.btn_profile = ProfileIndicatorButton()
        self.btn_profile.setObjectName("profileButton")
        self.btn_profile.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
        self.btn_profile.setIconSize(self.btn_profile.size() * 0.72)
        self.btn_profile.setToolTip("Profile & menu")
        self.btn_profile.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_profile.clicked.connect(bind(self.show_profile_menu))
        self._add_nav_widget(None, "profile", "Profile & menu", self.btn_profile)

        # Back, Forward, and Reload buttons
        self.btn_back = self._nav_button("◀", "Back", self.go_back)
        self.btn_fwd = self._nav_button("▶", "Forward", self.go_forward)
        self.btn_home = self._nav_button("⌂", "Home (Alt+Home)", self.go_home)
        self.btn_reload = self._nav_button("⟳", "Reload", self.reload_or_stop)
        for key, label, button in (
                ("back", "Back", self.btn_back), ("forward", "Forward", self.btn_fwd),
                ("home", "Home", self.btn_home), ("reload", "Reload", self.btn_reload)):
            self._add_nav_widget(None, key, label, button)

        # Address bar: direct URL entry and search submission
        self.address = AddressBar()
        self.address.setObjectName("addressPill")
        self.address.setFixedSize(ADDRESS_WIDTH, CONTROL_HEIGHT)
        self.address.setPlaceholderText("Search or enter address")
        self.address.setClearButtonEnabled(True)
        self.address.returnPressed.connect(self.navigate_from_address)
        self.address.focusGained.connect(self._address_focus)
        self.address_dd = AddressDropdown(self, self.address)
        self._add_nav_widget(None, "address", "Address bar", self.address)

        # "Tabs" opens the shell drawer, which hosts the tab list
        self.tabs_control = QFrame()
        self.tabs_control.setObjectName("tabsControl")
        self.tabs_control.setFixedHeight(CONTROL_HEIGHT)
        tabs_layout = QHBoxLayout(self.tabs_control)
        tabs_layout.setContentsMargins(2, 2, 2, 2)
        tabs_layout.setSpacing(0)
        self.btn_tabs = QToolButton(self.tabs_control)
        self.btn_tabs.setObjectName("tabsButton")
        self.btn_tabs.setText("Tabs")
        self.btn_tabs.setFixedHeight(CONTROL_HEIGHT - 4)
        self.btn_tabs.setToolTip("Show tabs (Ctrl+B)")
        self.btn_tabs.clicked.connect(self.toggle_drawer)
        self.btn_new_tab = QToolButton(self.tabs_control)
        self.btn_new_tab.setObjectName("newTabButton")
        self.btn_new_tab.setText("＋")
        self.btn_new_tab.setFixedSize(CONTROL_HEIGHT - 4, CONTROL_HEIGHT - 4)
        self.btn_new_tab.setToolTip("New tab (Ctrl+T)")
        self.btn_new_tab.clicked.connect(bind(self.new_tab))
        tabs_layout.addWidget(self.btn_tabs)
        tabs_layout.addWidget(self.btn_new_tab)
        self._add_nav_widget(None, "tabs", "Tabs and new tab", self.tabs_control)

        self.btn_privacy = QToolButton()
        self.btn_privacy.setObjectName("privacyButton")
        self.btn_privacy.setText("🛡")
        self.btn_privacy.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
        self.btn_privacy.setToolTip("Privacy protections for this site")
        self.privacy_menu = QMenu(self)
        self.privacy_menu.aboutToShow.connect(self._refresh_privacy_menu)
        self.btn_privacy.setMenu(self.privacy_menu)
        self.btn_privacy.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._add_nav_widget(None, "privacy", "Site privacy", self.btn_privacy)

        # The real tab strip stays as the (hidden) model behind the drawer
        # tab list, keyboard shortcuts and session logic.
        self.tabbar = TabBar(self)
        self.tabbar.setMovable(True)
        self.tabbar.setExpanding(False)
        self.tabbar.setDrawBase(False)
        self.tabbar.setUsesScrollButtons(True)
        self.tabbar.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabbar.setMinimumHeight(38)
        self.tabbar.setMaximumHeight(42)
        self.tabbar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tabbar.currentChanged.connect(self._on_tab_changed)
        self.tabbar.tabMoved.connect(lambda *_: schedule_session_save())
        self.tabbar.middleClicked.connect(self._close_index)
        self.tabbar.emptyDoubleClicked.connect(self.new_tab)
        self.tabbar.customContextMenuRequested.connect(self._tab_menu)
        self.tabbar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.tabbar.hide()

        # Incognito button: an "I" tinted with the browser accent colour
        self.btn_private = QToolButton()
        self.btn_private.setObjectName("privateButton")
        self.btn_private.setText("I")
        self.btn_private.setFixedSize(34, CONTROL_HEIGHT)
        self.btn_private.setCheckable(True)
        self.btn_private.setChecked(self.private)
        self.btn_private.setToolTip("Incognito window" if self.private
                                    else "New Incognito window (Ctrl+Shift+N)")
        self.btn_private.clicked.connect(bind(self._private_clicked))
        self._add_nav_widget(None, "private", "Incognito", self.btn_private)

        self.btn_star = self._nav_button("☆", "Bookmark this page (Ctrl+D)", self.toggle_bookmark)
        self._add_nav_widget(None, "bookmark", "Bookmark", self.btn_star)
        for text, tip, key, label in (("✎", "Notes", "notes", "Notes"),
                                      ("☑", "Reminders", "tasks", "Reminders"),
                                      ("⧉", "Clipboard history", "clips", "Clipboard")):
            button = self._nav_button(text, tip, lambda k=key: self.show_panel(k))
            setattr(self, f"btn_{key}", button)
            self._add_nav_widget(None, key, label, button)
        self.btn_dl = DownloadButton()
        self.btn_dl.setToolTip("Downloads")
        self.btn_dl.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
        self.btn_dl.clicked.connect(bind(self.show_panel, "downloads"))
        self._add_nav_widget(None, "downloads", "Downloads", self.btn_dl)
        self.btn_reader = self._nav_button("📖", "Reader Mode (Ctrl+Alt+R)", self.toggle_reader)
        self.btn_dark = self._nav_button("◐", "Dark / light mode", self.toggle_dark)
        self.btn_font = self._nav_button("Aa", "Rama Font Manager", self.show_font_menu)
        self.btn_font.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.btn_font.customContextMenuRequested.connect(
            lambda p: (lambda m: (m.addAction("Reset to default font", self.reset_font),
                                  m.exec(self.btn_font.mapToGlobal(p))))(QMenu(self)))
        self.btn_accent = self._nav_button("◉", "Rama Accent Manager", self.pick_accent)
        for key, label, button in (
                ("reader", "Reader Mode", self.btn_reader), ("dark", "Dark mode", self.btn_dark),
                ("font", "Font settings", self.btn_font), ("accent", "Accent color", self.btn_accent)):
            self._add_nav_widget(None, key, label, button)

        self.btn_bookmarks = self._add_nav_button(
            None, "bookmarks", "Bookmarks", "★", self.show_bookmarks)
        self.btn_history = self._add_nav_button(
            None, "history", "History", "History ▾", self.show_history, width=88)
        self.btn_history.setToolTip("Open browsing history")
        self.btn_search_all = self._add_nav_button(
            None, "search_all", "Search notes, reminders & clipboard", "⌕",
            self.show_global_search)
        self.btn_split = self._add_nav_button(
            None, "split", "Split View", "◫", self.toggle_split_view)
        self.btn_pip = self._add_nav_button(
            None, "pip", "Picture in Picture", "▣", self.toggle_pip)
        self.btn_rama_settings = self._add_nav_button(
            None, "settings", "Rama Settings", "⚙",
            lambda: self.show_panel("settings"))
        self.btn_user = self._add_nav_button(
            None, "user", "User & Account", "☺",
            lambda: self.show_panel("user"), width=72)
        self.btn_network = self._add_nav_button(
            None, "net", "Network speed and interface statistics", "↓ —",
            self.show_system_monitor, width=76)
        self.btn_cpu = self._add_nav_button(
            None, "cpu", "CPU utilization · click for system stats", "CPU —",
            self.show_system_monitor, width=68)
        self.btn_gpu = self._add_nav_button(
            None, "gpu", "GPU utilization · click for system stats", "GPU —",
            self.show_system_monitor, width=68)
        self._system_subscribed = True
        sampler().subscribe(self._on_system_sample)

    def _build_content(self):
        """Find bar + page stack hosted as the shell's HOME page."""
        # Keep statusBar unset so Qt never recreates a bottom strip that makes
        # bottom padding thicker.
        self.setStatusBar(None)
        root = QWidget()
        root.setObjectName("central")
        v = QVBoxLayout(root)
        v.setContentsMargins(VIEWPORT_PADDING, 0, VIEWPORT_PADDING, VIEWPORT_PADDING)
        v.setSpacing(0)

        v.addWidget(self._build_find_bar())

        self.pages = QStackedWidget()
        self.web_stack = QStackedWidget()
        self.web_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.split_left = QStackedWidget()
        self.split_right = QStackedWidget()
        self.web_splitter.addWidget(self.split_left)
        self.web_splitter.addWidget(self.split_right)
        self.web_container = QStackedWidget()
        self.web_container.addWidget(self.web_stack)
        self.web_container.addWidget(self.web_splitter)
        self.web_container.setCurrentWidget(self.web_stack)
        self._split_tabs = None
        self._split_active_slot = 0
        self.pages.addWidget(self.web_container)
        self.pip_hold = QWidget()
        hl = QVBoxLayout(self.pip_hold)
        hl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        msg = QLabel("Playing in Picture-in-Picture")
        msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        msg.setObjectName("pipMessage")
        hl.addWidget(msg)
        bk = QPushButton("Bring video back to this tab")
        bk.clicked.connect(bind(self._pip_bring_back))
        hl.addWidget(bk, 0, Qt.AlignmentFlag.AlignCenter)
        self.web_stack.addWidget(self.pip_hold)
        self._fs_exit = QShortcut(QKeySequence("Escape"), self)
        self._fs_exit.setEnabled(False)
        self._fs_exit.activated.connect(self._exit_page_fullscreen)
        content = QWidget()
        content_layout = QHBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(8)
        content_layout.addWidget(self.pages, 1)
        v.addWidget(content, 1)
        return root

    menu_groups = [
        ["new_tab", "new_window", "new_private", "reopen", "open_doc"],
        ["search_tabs", "vertical_tabs", "split_view"],
        ["find", "print", "pdf", "save_page", "zoom_in", "zoom_out", "zoom_reset"],
        ["bookmark", "bookmarks", "history"],
        ["notes", "tasks", "clips", "downloads", "search_all"],
        ["reader", "read_aloud", "pip", "view_source", "devtools", "fullscreen"],
        ["reset_accent", "settings", "quit"],
    ]

    def _build_find_bar(self):
        """Constructs the hidden in-page search bar triggered by Ctrl+F."""
        bar = QFrame()
        bar.setObjectName("findBar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(12, 6, 12, 6)
        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("Find in page")
        self.find_edit.textChanged.connect(lambda *_: self.find_text(False))
        self.find_edit.returnPressed.connect(bind(self.find_text, False))
        self.find_case = QCheckBox("Match case")
        self.find_case.toggled.connect(lambda *_: self.find_text(False))
        self.find_count = QLabel("")
        self.find_count.setObjectName("meta")
        prev = QPushButton("▲")
        nxt = QPushButton("▼")
        close = QPushButton("✕")
        prev.clicked.connect(bind(self.find_text, True))
        nxt.clicked.connect(bind(self.find_text, False))
        close.clicked.connect(bind(self.close_find))
        for w in (self.find_edit, self.find_case, self.find_count, prev, nxt, close):
            h.addWidget(w)
        h.setStretch(0, 1)
        sc = QShortcut(QKeySequence("Escape"), bar)
        sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        sc.activated.connect(self.close_find)
        bar.hide()
        self.find_bar = bar
        return bar

    # ------------------------------------------------------------------
    # 3D. Tab Management
    # Handles creating, closing, pinning, switching, and context-menu actions for tabs.
    # ------------------------------------------------------------------
    def current_view(self):
        """Returns the active RoundedWebView instance."""
        return self.view_at(self.tabbar.currentIndex())

    def view_at(self, i):
        """Returns the RoundedWebView associated with tab index i."""
        if i < 0 or i >= self.tabbar.count():
            return None
        return self.views.get(self.tabbar.tabData(i))

    def tab_index(self, view):
        """Finds the current tab bar index for a given view."""
        for i in range(self.tabbar.count()):
            if self.tabbar.tabData(i) == view.tab_id:
                return i
        return -1

    def view_url(self, view):
        """Returns the pending URL (for lazy tabs) or the loaded URL string."""
        return view.pending or view.reader_src or view.url().toString()

    def add_tab(self, url=None, blank=False, background=False, pinned=False,
                lazy=False, title="", index=None, group="", record_id=None,
                created_at=None):
        """Adds a tab, deferring WebEngine allocation for lazy restored tabs."""
        tab_id = self._next_id
        self._next_id += 1
        trace("webengine.view.construct.begin", tab_id=tab_id, lazy=lazy)
        view = DeferredTab(self) if lazy and url else RoundedWebView(self)
        trace("webengine.view.construct.end", tab_id=tab_id,
              deferred=isinstance(view, DeferredTab))
        view.tab_id = tab_id
        view._session_record_id = record_id or new_id()
        view._session_created_at = created_at or utc_now()
        view._last_active_at = time.monotonic()
        view.pinned = pinned
        view.tab_group = group or ""
        if view.tab_group:
            self.tab_groups.setdefault(
                view.tab_group,
                {"color": state.THEME.get("accent", "#5577dd"), "collapsed": False},
            )
        view.title_text = title
        self.views[view.tab_id] = view
        self.web_stack.addWidget(view)

        if not isinstance(view, DeferredTab):
            trace("webengine.view.initialize.begin", tab_id=tab_id)
            self._initialize_web_view(view)
            trace("webengine.view.initialize.end", tab_id=tab_id)

        if lazy and url:
            view.pending = url

        if index is None:
            i = self._pinned_count() if pinned else self.tabbar.count()
        else:
            i = index
        i = self.tabbar.insertTab(i, "New Tab")
        self.tabbar.setTabData(i, view.tab_id)
        self._attach_close_button(view)

        if not blank and not view.pending:
            if url:
                self._load_into(view, url)
            else:
                self._load_new_tab_page(view)
        self._refresh_tab(view)
        if not background:
            self.tabbar.setCurrentIndex(self.tab_index(view))
        if self.tabbar.count() == 1 and not view.pending:
            self._on_tab_changed(0)
        schedule_session_save()
        return view

    def _initialize_web_view(self, view):
        """Attach a QWebEnginePage and browser event handlers to a real view."""
        trace("webengine.page.construct.begin", tab_id=view.tab_id)
        page = RamaPage(self.profile, view, self)
        trace("webengine.page.construct.end", tab_id=view.tab_id)
        view.setPage(page)
        channel = QWebChannel(page)
        channel.registerObject("bridge", Bridge(self, view, channel))
        view._web_channel = channel
        page.setWebChannel(channel, profiles.APP_WORLD)
        view.titleChanged.connect(lambda t, v=view: self._title_changed(v, t))
        view.urlChanged.connect(lambda u, v=view: self._url_changed(v, u))
        view.iconChanged.connect(lambda ic, v=view: self._icon_changed(v, ic))
        view.loadStarted.connect(lambda v=view: self._load_started(v))
        view.loadProgress.connect(lambda p, v=view: self._load_progress(v, p))
        view.loadFinished.connect(lambda ok, v=view: self._load_finished(v, ok))
        if hasattr(page, "renderProcessTerminated"):
            page.renderProcessTerminated.connect(
                lambda status, code, v=view:
                self._renderer_terminated(v, status, code))
        page.windowCloseRequested.connect(lambda v=view: self.close_tab(v.tab_id))
        page.fullScreenRequested.connect(self._fullscreen_request)
        page.recentlyAudibleChanged.connect(lambda a, v=view: self._refresh_tab(v))
        page.findTextFinished.connect(lambda r, v=view: self._find_done(v, r))
        view.focused.connect(lambda v=view: self._view_focused(v))

    def _materialize_tab(self, tab):
        """Replace a deferred tab placeholder with its WebEngine view."""
        if not isinstance(tab, DeferredTab):
            return tab
        view = RoundedWebView(self)
        for name in (
            "tab_id", "_session_record_id", "_session_created_at", "pinned",
            "tab_group", "title_text", "pending", "is_start", "is_blank",
            "reader_src", "reader_text", "_last_active_at",
        ):
            setattr(view, name, getattr(tab, name))
        self._initialize_web_view(view)
        self.views[view.tab_id] = view

        for stack in (self.web_stack, self.split_left, self.split_right):
            index = stack.indexOf(tab)
            if index < 0:
                continue
            was_current = stack.currentWidget() is tab
            stack.insertWidget(index, view)
            stack.removeWidget(tab)
            if was_current:
                stack.setCurrentWidget(view)
        tab.deleteLater()
        self._refresh_tab(view)
        return view

    def _pinned_count(self):
        """Counts how many tabs are currently pinned."""
        return sum(1 for i in range(self.tabbar.count())
                   if getattr(self.view_at(i), "pinned", False))

    def _attach_close_button(self, view):
        """Places a custom close button on unpinned tabs."""
        btn = QToolButton()
        btn.setObjectName("tabClose")
        btn.setText("✕")
        btn.setFixedSize(18, 18)
        btn.setToolTip("Close tab")
        btn.setAccessibleName("Close tab")
        btn.clicked.connect(bind(self.close_tab, view.tab_id))
        i = self.tab_index(view)
        self.tabbar.setTabButton(i, QTabBar.ButtonPosition.RightSide, btn)
        btn.setVisible(not view.pinned)

    def _load_new_tab_page(self, view):
        """Loads the selected search engine homepage in a new tab."""
        self._load_into(view, home_url())

    def show_blank(self, view):
        view.is_start = True
        view.is_blank = True
        view.title_text = "New Tab"
        page = ('<!doctype html><html><head><meta charset="utf-8"><title>New Tab</title>'
                '<style>html,body{height:100%%;margin:0;background:%s}</style></head>'
                '<body></body></html>' % state.THEME["panel"])
        view.setHtml(page, QUrl(BLANK_URL))

    def show_start(self, view):
        """Loads the selected search engine homepage in the given tab."""
        view.is_blank = False
        view.title_text = "New Tab"
        self._load_into(view, home_url())

    def _load_into(self, view, url):
        """Resolves text or QUrl and loads it into the target web view."""
        trace("navigation.resolve.begin", tab_id=view.tab_id)
        qurl = resolve_navigation_url(url)
        trace("navigation.resolve.end", tab_id=view.tab_id,
              scheme=qurl.scheme(), host=qurl.host())
        if qurl.scheme() == "rama":
            (self.show_blank if qurl.host() == "blank" else self.show_start)(view)
        elif qurl.isValid() and not qurl.isEmpty():
            view.is_start = False
            trace("webengine.navigation.load.begin", tab_id=view.tab_id,
                  scheme=qurl.scheme(), host=qurl.host())
            view.load(qurl)
            trace("webengine.navigation.load.end", tab_id=view.tab_id,
                  scheme=qurl.scheme(), host=qurl.host())

    def new_tab(self, url=None):
        return self.add_tab(url=home_url() if url is None else url)

    def new_window(self):
        BrowserWindow(profile_id=self.profile_id)

    def new_private(self):
        BrowserWindow(private=True)

    def close_current_tab(self):
        v = self.current_view()
        if v:
            self.close_tab(v.tab_id)

    def _close_index(self, i):
        v = self.view_at(i)
        if v:
            self.close_tab(v.tab_id)

    def close_tab(self, tab_id, remember=True, ensure_tab=True):
        """Closes a tab, records it for reopen, and opens a fresh tab if none remain."""
        view = self.views.get(tab_id)
        if view is None:
            return
        if self._split_tabs and tab_id in self._split_tabs:
            self._leave_split()
        url = self.view_url(view)
        if remember and not self.private and url and not is_internal(url):
            recent_tabs.record(url, view.title_text)
        if getattr(view, "pip", None):
            win, view.pip = view.pip, None
            win.take_view()
            win.close()
        i = self.tab_index(view)
        self.views.pop(tab_id, None)
        if view.devtools is not None:
            view.devtools.close()
            view.devtools.deleteLater()
            view.devtools = None
        crash_widget = getattr(view, "_crash_widget", None)
        if crash_widget is not None:
            for stack in (self.web_stack, self.split_left, self.split_right):
                if stack.indexOf(crash_widget) >= 0:
                    stack.removeWidget(crash_widget)
            crash_widget.deleteLater()
        if i >= 0:
            self.tabbar.removeTab(i)
        self.web_stack.removeWidget(view)
        view.deleteLater()
        if not self.views and ensure_tab:
            if len(state.WINDOWS) > 1:
                self.close()
            else:
                self.add_tab()
        schedule_session_save()
        self.vertical_tabs.rebuild()

    def reopen_tab(self):
        """Restores the most recently closed tab."""
        if state.CLOSED_TABS:
            self.reopen_closed_at(len(state.CLOSED_TABS) - 1)

    def reopen_closed_at(self, index):
        """Restores one entry from the recently-closed list."""
        if not 0 <= index < len(state.CLOSED_TABS):
            return
        entry = recent_tabs.remove(index)
        if entry:
            url, title = entry[:2]
            self.add_tab(url=url, title=title)

    def show_open_tabs(self):
        OpenTabsDialog(self).exec()

    def show_command_palette(self):
        CommandPalette(self).exec()

    def show_recently_closed(self):
        RecentlyClosedDialog(self).exec()

    def jump_tab(self, n):
        """Switches to tab index n-1 (or the last tab when n == 9)."""
        count = self.tabbar.count()
        if count:
            self.tabbar.setCurrentIndex(count - 1 if n == 9 else min(n - 1, count - 1))

    def cycle_tab(self, step):
        """Moves forward or backward through open tabs."""
        count = self.tabbar.count()
        if count:
            self.tabbar.setCurrentIndex((self.tabbar.currentIndex() + step) % count)

    def reorder_tabs(self, tab_ids):
        """Applies drag order from the open-tabs list, keeping pinned tabs first."""
        apply_tab_order(self.tabbar, self.views, self.tab_index, tab_ids)
        self.vertical_tabs.rebuild()
        schedule_session_save()

    def _tab_label(self, view):
        """Formats tab text with pin and audio status icons."""
        title = view.title_text or (
            "New Tab" if view.is_start else
            display_site(self.view_url(view)) or "New Tab"
        )
        page = view.page()
        prefix = "📌 " if view.pinned else ""
        if getattr(view, "_renderer_crashed", False):
            prefix += "⚠ "
        elif getattr(view, "_memory_discarded", False):
            prefix += "⟳ "
        if page is not None:
            if page.isAudioMuted():
                prefix += "🔇 "
            elif page.recentlyAudible():
                prefix += "🔊 "
        return title, prefix + short(title, 26)

    def _refresh_tab(self, view):
        """Updates a tab's label text and hover tooltip."""
        i = self.tab_index(view)
        if i < 0:
            return
        title, label = self._tab_label(view)
        self.tabbar.setTabText(i, label)
        self.tabbar.setTabToolTip(i, f"{title}\n{self.view_url(view)}")
        if hasattr(self, "vertical_tabs"):
            self.vertical_tabs.rebuild()

    def _tab_menu(self, pos):
        """Shows the right-click context menu on the tab bar."""
        i = self.tabbar.tabAt(pos)
        m = QMenu(self)
        m.addAction("New Tab", lambda: self.new_tab())
        v = self.view_at(i)
        if v is not None:
            m.addSeparator()
            m.addAction("Reload", lambda: self._reload_tab(v))
            m.addAction("Duplicate", lambda: self.add_tab(url=self.view_url(v)))
            m.addAction("Unpin Tab" if v.pinned else "Pin Tab", lambda: self.toggle_pin(v))
            page = v.page()
            muted = bool(page and page.isAudioMuted())
            mute_action = m.addAction(
                "Unmute Tab" if muted else "Mute Tab",
                lambda: (page.setAudioMuted(not muted), self._refresh_tab(v)),
            )
            mute_action.setEnabled(page is not None)
            m.addSeparator()
            m.addAction("Close Tab", lambda: self.close_tab(v.tab_id))
            m.addAction("Close Other Tabs", lambda: self._close_others(v))
            m.addAction("Close Tabs to the Right", lambda: self._close_right(i))
        m.addSeparator()
        ro = m.addAction("Reopen Closed Tab", self.reopen_tab)
        ro.setEnabled(bool(state.CLOSED_TABS))
        recent = m.addAction("Recently Closed Tabs…", self.show_recently_closed)
        recent.setEnabled(bool(state.CLOSED_TABS))
        if v is not None:
            m.addSeparator()
            groups = sorted({getattr(tab, "tab_group", "") for tab in self.views.values()
                             if getattr(tab, "tab_group", "")})
            group_menu = m.addMenu("Move to Group")
            for group in groups:
                action = group_menu.addAction(group)
                action.setCheckable(True)
                action.setChecked(getattr(v, "tab_group", "") == group)
                action.triggered.connect(
                    lambda checked=False, name=group: self.set_tab_group(v, name))
            group_menu.addSeparator()
            group_menu.addAction("New Group…", lambda: self.create_tab_group(v))
            if getattr(v, "tab_group", ""):
                group = v.tab_group
                group_menu.addAction(
                    "Expand Group" if self.tab_groups.get(group, {}).get("collapsed")
                    else "Collapse Group",
                    lambda checked=False, name=group:
                    self.toggle_tab_group_collapsed(name),
                )
                colors = group_menu.addMenu("Group Color")
                for label, color in GROUP_COLORS:
                    action = colors.addAction(label)
                    action.setData(color)
                    action.triggered.connect(
                        lambda checked=False, name=group, value=color:
                        self.set_tab_group_color(name, value))
                group_menu.addAction("Remove from Group",
                                     lambda: self.set_tab_group(v, ""))
        m.exec(self.tabbar.mapToGlobal(pos))

    def set_tab_group(self, view, group):
        """Assigns a tab to a named group and persists the session."""
        if view not in self.views.values():
            return
        view.tab_group = group.strip()
        if view.tab_group:
            self.tab_groups.setdefault(
                view.tab_group,
                {"color": state.THEME.get("accent", "#5577dd"), "collapsed": False},
            )
        self._prune_tab_groups()
        self._refresh_tab(view)
        schedule_session_save()

    def _prune_tab_groups(self):
        used = {getattr(view, "tab_group", "") for view in self.views.values()}
        self.tab_groups = {name: meta for name, meta in self.tab_groups.items()
                           if name in used}

    def get_tab_group_color(self, group):
        return self.tab_groups.get(group, {}).get(
            "color", state.THEME.get("accent", "#5577dd"))

    def set_tab_group_color(self, group, color):
        if group not in {getattr(view, "tab_group", "")
                         for view in self.views.values()}:
            return
        self.tab_groups.setdefault(group, {})["color"] = color
        self.vertical_tabs.rebuild()
        schedule_session_save()

    def toggle_tab_group_collapsed(self, group):
        if group not in {getattr(view, "tab_group", "")
                         for view in self.views.values()}:
            return
        meta = self.tab_groups.setdefault(group, {})
        meta["collapsed"] = not meta.get("collapsed", False)
        self.vertical_tabs.rebuild()
        schedule_session_save()

    def create_tab_group(self, view):
        from PySide6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(self, "New Tab Group", "Group name:")
        if ok and name.strip():
            self.set_tab_group(view, name)

    def toggle_pin(self, view):
        """Pins or unpins a tab and moves it to the pinned group on the left."""
        view.pinned = not view.pinned
        i = self.tab_index(view)
        n = self._pinned_count()
        if view.pinned and n - 1 < i:
            self.tabbar.moveTab(i, n - 1)
        elif not view.pinned and n > i:
            self.tabbar.moveTab(i, n)
        self._attach_close_button(view)
        self._refresh_tab(view)
        schedule_session_save()

    def _close_others(self, keep):
        for v in list(self.views.values()):
            if v is not keep and not v.pinned:
                self.close_tab(v.tab_id)

    def _close_right(self, i):
        for j in range(self.tabbar.count() - 1, i, -1):
            v = self.view_at(j)
            if v and not v.pinned:
                self.close_tab(v.tab_id)

    # ------------------------------------------------------------------
    # 3E. WebView Signal Handlers & UI State Sync
    # Synchronizes toolbar buttons, URL bar, progress bar, and window title.
    # ------------------------------------------------------------------
    def _title_changed(self, view, title):
        view.title_text = title
        self._refresh_tab(view)
        if view is self.current_view():
            self._sync_title()

    def _url_changed(self, view, qurl):
        candidate = getattr(view, "_password_candidate", None)
        if candidate:
            origin = QUrl(candidate["origin"])
            if (qurl.host().lower() != origin.host().lower()
                    or qurl.scheme() != origin.scheme()):
                BrowserWindow._clear_password_candidate(view)
        view.is_start = qurl.scheme() == "rama"
        view.is_blank = view.is_start and qurl.host() == "blank"
        self._apply_zoom(view)
        self._refresh_tab(view)
        if view is self.current_view():
            self._sync_address()
            self._sync_nav()
            self._sync_privacy_button()

    def _icon_changed(self, view, icon):
        i = self.tab_index(view)
        if i >= 0:
            self.tabbar.setTabIcon(i, icon)

    def _load_started(self, view):
        view.loading = True
        view.progress = 5
        view._load_started_at = time.perf_counter()
        trace("webengine.navigation.started", tab_id=view.tab_id,
              host=view.url().host())
        if view is self.current_view():
            self._sync_loading()

    def _load_progress(self, view, p):
        view.progress = p
        if view is self.current_view() and self.btn_profile._loading:
            self.btn_profile.setToolTip(f"Loading page… {p}%")

    def _load_finished(self, view, ok):
        view.loading = False
        view.progress = 100
        trace("webengine.navigation.finished", tab_id=view.tab_id, ok=bool(ok),
              host=view.url().host())
        started = getattr(view, "_load_started_at", None)
        if started is not None:
            view._last_load_duration_ms = (
                time.perf_counter() - started) * 1000
            view._load_started_at = None
        self._apply_page_rotation(view)
        if view is self.current_view():
            self._sync_loading()
            self._sync_nav()
        url = view.url().toString()
        if ok and not self.private and not is_internal(url):
            state.HISTORY.add(url, view.title())
        self._refresh_tab(view)
        if view is self.current_view():
            self._request_scroll_metrics(view)
        schedule_session_save()

    def _on_tab_changed(self, i):
        """Activates the selected web view and loads lazy tabs on demand."""
        view = self.view_at(i)
        self.rama_scrollbar.clear()
        if view is None:
            return
        view = self._materialize_tab(view)
        view._last_active_at = time.monotonic()
        if self._split_tabs:
            if view.tab_id in self._split_tabs:
                slot = self._split_tabs.index(view.tab_id)
                self._split_active_slot = slot
                stack = self.split_left if slot == 0 else self.split_right
                stack.setCurrentWidget(self._tab_content(view))
                self.web_container.setCurrentWidget(self.web_splitter)
            else:
                self._leave_split()
                self.web_stack.setCurrentWidget(self._tab_content(view))
        else:
            self.web_stack.setCurrentWidget(self._tab_content(view))
        if getattr(view, "_memory_discarded", False):
            url = getattr(view, "_memory_discarded_url", "") or self.view_url(view)
            view.page().setLifecycleState(QWebEnginePage.LifecycleState.Active)
            view._memory_discarded = False
            if url:
                self._load_into(view, url)
                self.flash("Reloading this idle tab after freeing memory.")
        elif view.pending and not getattr(self, "_benchmark_skip_pending", False):
            url, view.pending = view.pending, ""
            self._load_into(view, url)
        self.show_web()
        self.find_count.setText("")
        self._sync_all()
        self.vertical_tabs.rebuild()
        self._request_scroll_metrics(view)
        schedule_session_save()

    def _check_memory_pressure(self):
        if not pref_bool("memory_pressure_tabs", True):
            return
        pressure = memory_policy.system_memory_pressure()
        if pressure is None:
            if not self._memory_policy_warned:
                logging.getLogger(__name__).warning(
                    "Background-tab memory policy is unavailable: system memory "
                    "telemetry could not be read.")
                self._memory_policy_warned = True
            return
        if not pressure:
            return

        active_views = [
            view for window in state.WINDOWS if not window._closing
            if (view := window.current_view()) is not None
        ]
        split_ids = set(self._split_tabs or ())
        candidates = sorted(
            (view for view in self.views.values()
             if all(view is not active for active in active_views)
             and not is_internal(self.view_url(view))
             and memory_policy.can_discard(
                 view, self.current_view(), split_ids)),
            key=lambda view: view._last_active_at,
        )[:memory_policy.MAX_DISCARDS_PER_CHECK]
        for view in candidates:
            url = self.view_url(view)
            BrowserWindow._clear_password_candidate(view)
            view._memory_check_pending = True
            view.page().runJavaScript(
                "window.__ramaDirtyContent === false",
                lambda is_clean, candidate=view, expected_url=url:
                self._discard_if_clean(candidate, expected_url, is_clean),
            )

    def _discard_if_clean(self, view, expected_url, is_clean):
        view._memory_check_pending = False
        if memory_policy.system_memory_pressure() is not True:
            return
        active_views = [
            current for window in state.WINDOWS if not window._closing
            if (current := window.current_view()) is not None
        ]
        if (is_clean is not True or self.views.get(view.tab_id) is not view
                or self.view_url(view) != expected_url
                or any(view is active for active in active_views)
                or not memory_policy.can_discard(
                    view, self.current_view(), set(self._split_tabs or ()))):
            return
        if is_internal(expected_url):
            return
        view._memory_discarded_url = expected_url
        view._memory_discarded = True
        view.page().setLifecycleState(QWebEnginePage.LifecycleState.Discarded)
        self._refresh_tab(view)
        schedule_session_save()

    @staticmethod
    def _tab_content(view):
        if getattr(view, "_renderer_crashed", False):
            return view._crash_widget
        if getattr(view, "pip", None):
            return view.window_ref.pip_hold
        return view

    def _reload_tab(self, view):
        """Reload a materialized tab or retain a deferred tab's URL for activation."""
        if isinstance(view, DeferredTab):
            return
        if getattr(view, "_renderer_crashed", False):
            self._recover_crashed_tab(view.tab_id)
        else:
            view.reload()

    def _renderer_terminated(self, view, status, exit_code):
        """Show a recovery card for one failed renderer without affecting other tabs."""
        if (self.views.get(view.tab_id) is not view
                or getattr(view, "_renderer_crashed", False)
                or getattr(view, "_memory_discarded", False)):
            return
        url = self.view_url(view)
        if url:
            view._recovery_url = url
        BrowserWindow._clear_password_candidate(view)
        view._renderer_crashed = True
        card = QFrame()
        card.setObjectName("rendererRecovery")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(32, 32, 32, 32)
        layout.setSpacing(12)
        heading = QLabel("This page stopped responding")
        heading.setObjectName("rendererRecoveryTitle")
        detail = QLabel(
            "The rest of Rama is still available. Some unsaved changes on this "
            "page may have been lost.")
        detail.setWordWrap(True)
        retry = QPushButton("Reload page")
        retry.clicked.connect(bind(self._recover_crashed_tab, view.tab_id))
        layout.addWidget(heading)
        layout.addWidget(detail)
        layout.addWidget(retry)
        view._crash_widget = card
        stack = next((candidate for candidate in (
            self.web_stack, self.split_left, self.split_right)
            if candidate.indexOf(view) >= 0), self.web_stack)
        index = stack.indexOf(view)
        stack.insertWidget(index + 1, card)
        if stack.currentWidget() is view:
            stack.setCurrentWidget(card)
        self._refresh_tab(view)
        schedule_session_save()

    def _recover_crashed_tab(self, tab_id):
        view = self.views.get(tab_id)
        if view is None or not getattr(view, "_renderer_crashed", False):
            return
        url = getattr(view, "_recovery_url", "") or self.view_url(view)
        card = getattr(view, "_crash_widget", None)
        view._renderer_crashed = False
        view._crash_widget = None
        if card is not None:
            for stack in (self.web_stack, self.split_left, self.split_right):
                if stack.indexOf(card) >= 0:
                    was_current = stack.currentWidget() is card
                    stack.removeWidget(card)
                    if was_current:
                        stack.setCurrentWidget(view)
            card.deleteLater()
        if url:
            self._load_into(view, url)
        self._refresh_tab(view)
        schedule_session_save()

    def _on_rama_scroll_message(self, page, message):
        prefix = "RAMA_SCROLL:"
        if not message.startswith(prefix):
            return
        view = self.current_view()
        if view is None or view.page() is not page:
            return
        try:
            metrics = json.loads(message[len(prefix):])
        except (TypeError, ValueError):
            return
        self.rama_scrollbar.update_metrics(metrics)

    def _request_scroll_metrics(self, view):
        if (view is None or view.pending
                or getattr(view, "_renderer_crashed", False)):
            return
        view.page().runJavaScript(
            "window.dispatchEvent(new Event('resize'));")

    def _view_focused(self, view):
        if not self._split_tabs or view.tab_id not in self._split_tabs:
            return
        self._split_active_slot = self._split_tabs.index(view.tab_id)
        index = self.tab_index(view)
        if index >= 0 and index != self.tabbar.currentIndex():
            self.tabbar.setCurrentIndex(index)

    def toggle_vertical_tabs(self):
        # The tab list lives in the shell drawer; this toggles the drawer.
        self.toggle_drawer()

    def toggle_split_view(self):
        if self._split_tabs:
            self._leave_split()
            return
        active = self.current_view()
        if active is None:
            self.flash("Open a tab before starting Split View.")
            return
        choices = []
        for index in range(self.tabbar.count()):
            candidate = self.view_at(index)
            if candidate is not None and candidate is not active:
                label = f"{candidate.title_text or 'New Tab'} — {self.view_url(candidate)}"
                choices.append((label, candidate.tab_id))
        if not choices:
            self.flash("Open another tab to use Split View.")
            return
        selected, ok = QInputDialog.getItem(
            self, "Split View", "Choose the other open tab:",
            [label for label, _tab_id in choices], 0, False)
        if ok:
            tab_id = next((tab_id for label, tab_id in choices if label == selected), None)
            if tab_id is not None:
                self._enter_split_view(active.tab_id, tab_id)

    def _enter_split_view(self, left_id, right_id):
        if left_id == right_id or left_id not in self.views or right_id not in self.views:
            return
        left = self._materialize_tab(self.views[left_id])
        right = self._materialize_tab(self.views[right_id])
        if left.pip or right.pip:
            self.flash("Exit Picture-in-Picture before starting Split View.")
            return
        self.web_stack.removeWidget(left)
        self.web_stack.removeWidget(right)
        self.split_left.addWidget(left)
        self.split_right.addWidget(right)
        if getattr(left, "_renderer_crashed", False):
            self.web_stack.removeWidget(left._crash_widget)
            self.split_left.addWidget(left._crash_widget)
        if getattr(right, "_renderer_crashed", False):
            self.web_stack.removeWidget(right._crash_widget)
            self.split_right.addWidget(right._crash_widget)
        self.split_left.setCurrentWidget(self._tab_content(left))
        self.split_right.setCurrentWidget(self._tab_content(right))
        self._split_tabs = (left_id, right_id)
        self._split_active_slot = 0
        self.web_container.setCurrentWidget(self.web_splitter)
        self.web_splitter.setSizes([1, 1])
        for view in (left, right):
            if view.pending:
                url, view.pending = view.pending, ""
                self._load_into(view, url)
        if "split_view" in self.acts:
            self.acts["split_view"].setText("Exit Split View")
        self.show_web()

    def _leave_split(self):
        if not self._split_tabs:
            return
        for stack in (self.split_left, self.split_right):
            while stack.count():
                view = stack.widget(0)
                stack.removeWidget(view)
                if (view in self.views.values()
                        or getattr(view, "objectName", lambda: "")()
                        == "rendererRecovery"):
                    self.web_stack.addWidget(view)
        self._split_tabs = None
        if "split_view" in self.acts:
            self.acts["split_view"].setText("Split View")
        active = self.current_view()
        if active is not None:
            self.web_stack.setCurrentWidget(self._tab_content(active))
        self.web_container.setCurrentWidget(self.web_stack)

    def _sync_all(self):
        self._sync_address()
        self._sync_nav()
        self._sync_loading()
        self._sync_title()
        self.update_bookmark_button()
        self._sync_privacy_button()

    def _active_site_host(self):
        view = self.current_view()
        if view is None:
            return ""
        url = self.view_url(view)
        if is_internal(url):
            return ""
        return hostname_for_url(url)

    def _site_privacy_settings(self, host):
        rules = pref_json("site_privacy", {})
        trackers = effective_option(
            rules, host, "block_trackers", pref_bool("block_trackers", True))
        fingerprint = effective_option(
            rules, host, "fingerprint", pref_bool("fingerprint_protection", False))
        return trackers, fingerprint

    def _sync_privacy_button(self):
        host = self._active_site_host()
        self.btn_privacy.setEnabled(bool(host))
        if not host:
            self.btn_privacy.setToolTip("Privacy protections are unavailable on this page")
            return
        trackers, fingerprint = self._site_privacy_settings(host)
        active = []
        if trackers:
            active.append("tracker blocking")
        if fingerprint:
            active.append("fingerprint protection")
        status = ", ".join(active) if active else "no protections enabled"
        self.btn_privacy.setToolTip(f"Privacy for {host}: {status}")

    def _refresh_privacy_menu(self):
        self.privacy_menu.clear()
        host = self._active_site_host()
        if not host:
            action = self.privacy_menu.addAction("No website is active")
            action.setEnabled(False)
            return

        header = self.privacy_menu.addAction(f"Privacy for {host}")
        header.setEnabled(False)
        self.privacy_menu.addSeparator()
        rules = pref_json("site_privacy", {})
        options = (
            ("block_trackers", "Block trackers", pref_bool("block_trackers", True)),
            ("fingerprint", "Fingerprint protection", pref_bool(
                "fingerprint_protection", False)),
        )
        for option, label, default in options:
            action = self.privacy_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(effective_option(rules, host, option, default))
            action.toggled.connect(
                lambda enabled, key=option, site=host:
                    self._set_site_privacy(site, key, enabled))

    def _set_site_privacy(self, host, option, enabled):
        if not host:
            return
        rules = with_site_override(pref_json("site_privacy", {}), host, option, enabled)
        set_json("site_privacy", rules)
        profiles.apply_runtime_settings()
        self._sync_privacy_button()
        view = self.current_view()
        if view is not None and hostname_for_url(self.view_url(view)) == host:
            view.reload()

    def _sync_address(self):
        v = self.current_view()
        if v is None or self.address.hasFocus():
            return
        url = self.view_url(v)
        self.address.setText("" if is_internal(url) else url)
        self.address.setCursorPosition(0)

    def _sync_nav(self):
        v = self.current_view()
        h = v.page().history() if v else None
        self.btn_back.setEnabled(bool(h and h.canGoBack()))
        self.btn_fwd.setEnabled(bool(h and h.canGoForward()))
        self.update_bookmark_button()

    def _sync_loading(self):
        v = self.current_view()
        loading = bool(v and v.loading)
        self.btn_reload.setText("✕" if loading else "⟳")
        self.btn_reload.setToolTip("Stop" if loading else "Reload")
        self.btn_profile.set_loading(loading)
        self.btn_profile.setToolTip(
            f"Loading {v.progress}%" if loading and v else "Profile & menu")

    def _sync_title(self):
        v = self.current_view()
        t = v.title_text if v else ""
        base = APP_NAME + (" — Incognito" if self.private else "")
        self.setWindowTitle(f"{t} — {base}" if t else base)

    def on_theme_changed(self):
        """Refreshes UI icons and re-renders open start pages on theme switch."""
        self.update_bookmark_button()
        self.refresh_profile_button()
        self.btn_dark.setText("☀" if state.THEME.get("name") == "dark" else "◐")
        for v in self.views.values():
            if (not isinstance(v, DeferredTab) and v.is_start
                    and v.is_blank and not v.pending):
                self.show_blank(v)
        for pn in self.panels.values():
            if hasattr(pn, "on_theme_changed"):
                pn.on_theme_changed()
        # apply_theme() rewrote the app stylesheet; fold the fresh browser QSS
        # back in as the shell's host sheet so chrome styling survives.
        ui, app = getattr(self, "ui", None), QApplication.instance()
        if ui is not None and app is not None:
            ui._base_qss = app.styleSheet()
            app.setStyleSheet(ui.qss())

    # ------------------------------------------------------------------
    # 3F. Navigation, Zoom, Bookmarks, & History
    # Controls URL loading, page zoom levels, bookmark toggling, and history lists.
    # ------------------------------------------------------------------
    def focus_address(self):
        self.show_web()
        self.address.setFocus()
        self.address.selectAll()

    def _address_focus(self):
        """Select the current address and show matching suggestions."""
        QTimer.singleShot(0, self.address.selectAll)
        QTimer.singleShot(0, self.address_dd.open)

    def navigate_from_address(self):
        text = self.address.text().strip()
        if not text:
            return
        v = self.current_view() or self.add_tab(blank=True)
        self.address_dd.hide()
        self.address.clearFocus()
        self.show_web()
        self._load_into(v, text)
        v.setFocus()

    def open_url(self, url, new_tab=False):
        self.show_web()
        if new_tab or self.current_view() is None:
            self.add_tab(url=url)
        else:
            self._load_into(self.current_view(), url)

    def go_back(self):
        v = self.current_view()
        if v:
            v.back()

    def go_forward(self):
        v = self.current_view()
        if v:
            v.forward()

    def go_home(self):
        v = self.current_view()
        if v:
            self.show_web()
            self._load_into(v, home_url())

    def reload_or_stop(self):
        v = self.current_view()
        if not v:
            return
        if v.loading:
            v.stop()
        elif v.is_start:
            self.show_blank(v) if v.is_blank else self.show_start(v)
        else:
            v.reload()

    def hard_reload(self):
        v = self.current_view()
        if v:
            v.page().triggerAction(QWebEnginePage.WebAction.ReloadAndBypassCache)

    def _zoom_key(self, view):
        return view.url().host() or ""

    def _apply_zoom(self, view):
        """Applies per-domain saved zoom factor or falls back to default zoom."""
        levels = pref_json("zoom_levels", {})
        default = pref_int("default_zoom", 100) / 100.0
        view.setZoomFactor(levels.get(self._zoom_key(view), default))

    def zoom(self, delta):
        """Adjusts and persists zoom level for the current website."""
        v = self.current_view()
        if not v:
            return
        default = pref_int("default_zoom", 100) / 100.0
        f = default if delta == 0 else max(0.25, min(5.0, v.zoomFactor() + delta))
        v.setZoomFactor(f)
        levels = pref_json("zoom_levels", {})
        key = self._zoom_key(v)
        if key:
            if abs(f - default) < 0.001:
                levels.pop(key, None)
            else:
                levels[key] = round(f, 2)
            set_json("zoom_levels", levels)

    def rotate_page(self, delta):
        """Rotates the current page in response to a trackpad rotation gesture."""
        view = self.current_view()
        if not view:
            return
        view.gesture_rotation = (getattr(view, "gesture_rotation", 0.0) + delta) % 360
        self._apply_page_rotation(view)

    def _apply_page_rotation(self, view):
        rotation = getattr(view, "gesture_rotation", 0.0)
        if abs(rotation) < 0.01:
            rotation = 0.0
        view.page().runJavaScript(
            "(() => {"
            "const root = document.documentElement;"
            "root.style.transition = 'transform 120ms ease-out';"
            "root.style.transformOrigin = 'center center';"
            f"root.style.transform = 'rotate({rotation:.2f}deg)';"
            "})()")

    def update_bookmark_button(self):
        v = self.current_view()
        url = v.url().toString() if v else ""
        on = bool(url) and state.BOOKMARKS.has(url)
        self.btn_star.setText("★" if on else "☆")
        self.btn_star.setChecked(False)

    def toggle_bookmark(self):
        v = self.current_view()
        if not v or is_internal(v.url().toString()):
            return
        state.BOOKMARKS.toggle(v.url().toString(), v.title())
        self.update_bookmark_button()

    def show_bookmarks(self):
        B = state.BOOKMARKS
        ListDialog(self, "Bookmarks", B.items, B.remove, B.clear, self.open_url).show()

    def show_history(self):
        HistoryDialog(self).show()

    # ------------------------------------------------------------------
    # 3G. Built-in Side Panels & Find-in-Page
    # Switches between web views and Notes, Tasks, Clipboard, Downloads, or Settings.
    # ------------------------------------------------------------------
    def show_web(self):
        """Switches the main stacked widget back to the active web viewport."""
        self.pages.setCurrentWidget(self.web_container)

    def close_active_surface(self):
        """Close the topmost Rama surface, returning safely from editable panels."""
        popup = QApplication.activePopupWidget()
        if popup is not None:
            popup.close()
            return
        address_suggestions = getattr(self, "address_dd", None)
        if address_suggestions is not None and address_suggestions.isVisible():
            address_suggestions.hide()
            return
        global_search = getattr(self, "_global_search", None)
        if global_search is not None and global_search.isVisible():
            global_search.close()
            return
        if self.find_bar.isVisible():
            self.close_find()
            return
        current = self.pages.currentWidget()
        if current is not self.web_container:
            confirm = getattr(current, "confirm_close", None)
            if confirm is not None and not confirm():
                return
            self.show_web()
            return
        view = self.current_view()
        if view is None:
            self.close()
            return
        page = getattr(view, "page", None)
        page = page() if callable(page) else None
        run_js = getattr(page, "runJavaScript", None)
        if not callable(run_js):
            self.go_back()
            return
        run_js("""(() => {
          const fields = [...document.querySelectorAll('input,textarea,select')];
          const changed = fields.some(el => {
            if (el.type === 'checkbox' || el.type === 'radio')
              return el.checked !== el.defaultChecked;
            if (el.tagName === 'SELECT')
              return [...el.options].some(option => option.selected !== option.defaultSelected);
            return el.value !== el.defaultValue;
          });
          return changed || window.__ramaDirtyContent === true;
        })()""", lambda dirty: self._back_after_dirty_check(bool(dirty)))

    def _back_after_dirty_check(self, dirty):
        if dirty and QMessageBox.question(
                self, "Unsaved changes",
                "This page may have unsaved changes. Leave this page?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return
        self.go_back()

    def show_global_search(self):
        from .globalsearch import GlobalSearch
        dlg = getattr(self, "_global_search", None)
        if dlg is None:
            dlg = self._global_search = GlobalSearch(self)
        dlg.input.selectAll()
        dlg.refresh()
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        dlg.input.setFocus()

    def show_panel(self, name):
        """Toggles a built-in utility panel (notes, tasks, clips, downloads, settings)."""
        panel = self.panels.get(name)
        if panel is not None and self.pages.currentWidget() is panel:
            self.show_web()
            return
        if panel is None:
            try:
                panel = PANELS[name](self)
            except Exception as exc:       # a broken panel must never crash the UI
                import traceback
                traceback.print_exc()
                from PySide6.QtWidgets import QMessageBox
                QMessageBox.warning(self, "Rama", f"Could not open {name}:\n{exc}")
                return
            self.panels[name] = panel
            self.pages.addWidget(panel)
        panel.on_show()
        self.pages.setCurrentWidget(panel)

    def open_find(self):
        self.show_web()
        self.find_bar.show()
        motion.fade_in(self.find_bar, 220)
        self.find_edit.setFocus()
        self.find_edit.selectAll()
        if self.find_edit.text():
            self.find_text(False)

    def close_find(self):
        v = self.current_view()
        if v and not v.pending:
            v.findText("")
        self.find_bar.hide()
        self.find_count.setText("")
        if v:
            v.setFocus()

    def find_text(self, backward=False):
        v = self.current_view()
        if not v or v.pending:
            return
        text = self.find_edit.text()
        if not text:
            v.findText("")
            self.find_count.setText("")
            return
        flags = QWebEnginePage.FindFlag(0)
        if backward:
            flags |= QWebEnginePage.FindFlag.FindBackward
        if self.find_case.isChecked():
            flags |= QWebEnginePage.FindFlag.FindCaseSensitively
        v.findText(text, flags)

    def _find_done(self, view, result):
        if view is self.current_view() and self.find_edit.text():
            n = result.numberOfMatches()
            self.find_count.setText(
                f"{result.activeMatchOrdinal()} / {n}" if n else "No matches"
            )

    # ------------------------------------------------------------------
    # 3H. Printing, Exporting, DevTools, & Full Screen
    # Handles print dialogs, PDF/HTML saving, Web Inspector, and fullscreen transitions.
    # ------------------------------------------------------------------
    def print_page(self):
        v = self.current_view()
        if not v:
            return
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        if QPrintDialog(printer, self).exec():
            self._printer = printer
            v.page().print(printer, lambda ok: None)

    def save_pdf(self):
        v = self.current_view()
        if not v:
            return
        name = (v.title() or "page").replace("/", "-")[:60] + ".pdf"
        path, _ = QFileDialog.getSaveFileName(
            self, "Save as PDF", os.path.join(state.DOWNLOADS.default_dir(), name),
            "PDF (*.pdf)"
        )
        if path:
            v.page().printToPdf(path)

    def save_page(self):
        v = self.current_view()
        if v:
            v.page().triggerAction(QWebEnginePage.WebAction.SavePage)

    def view_source(self):
        v = self.current_view()
        if v and not is_internal(v.url().toString()):
            self.add_tab(url="view-source:" + v.url().toString())

    def open_devtools(self):
        v = self.current_view()
        if not v or v.pending:
            return
        if v.devtools is None:
            dev = QWebEngineView()
            dev.setWindowTitle("Developer Tools — " + short(v.title(), 40))
            dev.resize(1000, 640)
            v.page().setDevToolsPage(dev.page())
            v.devtools = dev
        v.devtools.show()
        v.devtools.raise_()

    def toggle_fullscreen(self):
        """F11: full-screen the browser window itself; the toolbar stays."""
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()
        toolbar = getattr(self, "toolbar", None)
        if toolbar is not None:
            toolbar.show()

    def _fullscreen_request(self, request):
        """HTML5 full-screen stays inside the page area: the window, its
        padding, the toolbar and the navigation bar are never hidden."""
        request.accept()
        self._fs_active = bool(request.toggleOn())
        self._fs_exit.setEnabled(self._fs_active)

    def _exit_page_fullscreen(self):
        v = self.current_view()
        if v is not None and self._fs_active:
            v.page().triggerAction(QWebEnginePage.WebAction.ExitFullScreen)

    # ------------------------------------------------------------------
    # Picture-in-Picture
    # ------------------------------------------------------------------
    def flash(self, text):
        from PySide6.QtWidgets import QToolTip
        QToolTip.showText(self.mapToGlobal(self.rect().center()), text, self, self.rect(), 2500)

    def toggle_pip(self, view=None):
        v = view if isinstance(view, RoundedWebView) else self.current_view()
        if v is None or v.pending:
            return
        if self._split_tabs and v.tab_id in self._split_tabs:
            self._leave_split()
        if getattr(v, "pip", None):
            self.exit_pip(v)
            return
        v.page().runJavaScript(PIP_ENTER_JS, lambda r, v=v: self._pip_enter(v, r))

    def _pip_enter(self, v, res):
        if res != "ok":
            self.flash("No playing video found on this page.")
            return
        if getattr(v, "pip", None):
            return
        if v is self.current_view():
            self.web_stack.setCurrentWidget(self.pip_hold)
        self.web_stack.removeWidget(v)
        v.pip = PipWindow(self, v)
        v.pip.show()
        v.pip.raise_()

    def exit_pip(self, v, closing=False):
        win = getattr(v, "pip", None)
        if win is None:
            return
        v.pip = None
        win.take_view()
        self.web_stack.addWidget(v)
        v.show()
        v.page().runJavaScript(PIP_EXIT_JS)
        if v is self.current_view():
            self.web_stack.setCurrentWidget(v)
        if not closing:
            win.close()

    def _pip_bring_back(self):
        v = self.current_view()
        if v is not None:
            self.exit_pip(v)

    # ------------------------------------------------------------------
    # Documents (PDF, RTF, TXT, Markdown)
    # ------------------------------------------------------------------
    def open_document_dialog(self):
        panel = self._doc_panel()
        panel.choose()

    def _doc_panel(self):
        panel = self.panels.get("docs")
        if panel is None:
            panel = DocumentViewer(self)
            self.panels["docs"] = panel
            self.pages.addWidget(panel)
        self.pages.setCurrentWidget(panel)
        return panel

    def open_document(self, path):
        self._doc_panel().open_path(path)

    # ------------------------------------------------------------------
    # 3I. Context Menu, Site Permissions, & Password Autofill
    # Builds dynamic right-click menus and manages permission prompts & credentials.
    # ------------------------------------------------------------------
    def show_context_menu(self, view, gpos):
        """Displays context-sensitive actions for links, images, text, and pages."""
        req = view.lastContextMenuRequest()
        page = view.page()
        WA = QWebEnginePage.WebAction
        m = QMenu(self)

        def add(text, fn, enabled=True):
            a = m.addAction(text)
            a.triggered.connect(bind(fn))
            a.setEnabled(enabled)
            return a

        link = req.linkUrl() if req else QUrl()
        has_link = link.isValid() and not link.isEmpty()
        sel = (req.selectedText() if req else "").strip()
        editable = bool(req and req.isContentEditable())
        MT = QWebEngineContextMenuRequest.MediaType
        is_img = bool(req and req.mediaType() == MT.MediaTypeImage
                      and req.mediaUrl().isValid())

        if has_link:
            add("Open Link in New Tab", lambda: self.add_tab(url=link.toString()))
            add("Open Link in Background Tab",
                lambda: self.add_tab(url=link.toString(), background=True))
            add("Open Link in New Window", lambda: self._open_in_window(link.toString()))
            add("Copy Link Address", lambda: QGuiApplication.clipboard().setText(link.toString()))
            add("Download Linked File", lambda: page.download(link))
            add("Bookmark Link", lambda: state.BOOKMARKS.add(link.toString(), link.toString()))
            m.addSeparator()
        if is_img:
            img = req.mediaUrl()
            add("Open Image in New Tab", lambda: self.add_tab(url=img.toString()))
            add("Save Image As…", lambda: page.triggerAction(WA.DownloadImageToDisk))
            add("Copy Image", lambda: page.triggerAction(WA.CopyImageToClipboard))
            add("Copy Image Address", lambda: QGuiApplication.clipboard().setText(img.toString()))
            add("Open Image in Preview", lambda: self._open_image_native(img.toString(), False))
            add("Quick Look Image", lambda: self._open_image_native(img.toString(), True))
            m.addSeparator()
        if editable:
            add("Undo", lambda: page.triggerAction(WA.Undo))
            add("Redo", lambda: page.triggerAction(WA.Redo))
            m.addSeparator()
            add("Cut", lambda: page.triggerAction(WA.Cut), bool(sel))
            add("Copy", lambda: page.triggerAction(WA.Copy), bool(sel))
            add("Paste", lambda: page.triggerAction(WA.Paste))
            add("Select All", lambda: page.triggerAction(WA.SelectAll))
            if state.PASSWORDS.available and not self.private:
                add("Fill Saved Login", lambda: page.runJavaScript(
                    "window.__ramaFill&&window.__ramaFill(true)", profiles.APP_WORLD))
            m.addSeparator()
        if sel and not editable:
            add("Copy", lambda: page.triggerAction(WA.Copy))
        if sel:
            add(f"Look Up “{short(sel, 22)}”", lambda: notify.look_up(sel))
            add("Read Aloud", lambda: notify.speak(sel))
            add("Stop Speaking", notify.stop_speaking)
            add("Open in Reader Mode", lambda: self.open_reader(True, view))
            share = m.addMenu("Share")
            share.addAction("Mail…", lambda: self._share("mail", sel, view))
            share.addAction("Messages…", lambda: self._share("sms", sel, view))
            share.addAction("Copy as Quote", lambda: QGuiApplication.clipboard().setText(
                f"“{sel}”\n{view.url().toString()}"))
            m.addSeparator()
            engine = pref_str("engine", "Google")
            add(f"Search {engine} for “{short(sel, 24)}”",
                lambda: self.add_tab(url=search_url(sel)))
            add("Add Selection to Notes", lambda: add_quick_note(sel, view.url().toString()))
            add("Add Selection as Reminder", lambda: add_quick_task(sel))
            m.addSeparator()
        if not (editable or has_link or is_img or sel):
            h = page.history()
            add("Back", self.go_back, h.canGoBack())
            add("Forward", self.go_forward, h.canGoForward())
            add("Reload", self.reload_or_stop)
            m.addSeparator()
            add("Picture in Picture", self.toggle_pip)
            add("Read Page Aloud", self.read_page_aloud)
            add("Stop Speaking", notify.stop_speaking)
            if not is_internal(view.url().toString()):
                add("Open in Reader Mode", lambda: self.open_reader(False, view))
                share = m.addMenu("Share")
                share.addAction("Mail Link…", lambda: self._share("mail", "", view))
                share.addAction("Messages…", lambda: self._share("sms", "", view))
                share.addAction("Copy Link", lambda: QGuiApplication.clipboard().setText(
                    view.url().toString()))
                add("Bookmark This Page", self.toggle_bookmark)
                add("Save Page As…", self.save_page)
                add("Print…", self.print_page)
                add("View Page Source", self.view_source)
            add("Inspect", self.open_devtools)
        m.exec(gpos)

    def _open_in_window(self, url):
        w = BrowserWindow(blank=True, private=self.private, profile_id=self.profile_id)
        w.add_tab(url=url)

    def ask_permission(self, origin, name):
        """Prompts user for hardware/site permissions and optionally remembers choice."""
        if name in PERM_AUTO:
            return True
        host = origin.host() if hasattr(origin, "host") else str(origin)
        key = f"{host}|{name}"
        profile_id = self.profile_id or "default"
        profile_perms = pref_json("profile_perms", {}) if not self.private else {}
        if not isinstance(profile_perms, dict):
            profile_perms = {}
        perms = profile_perms.get(profile_id, {})
        if not isinstance(perms, dict):
            perms = {}
        if not self.private and profile_id == "default":
            legacy = pref_json("perms", {})
            if isinstance(legacy, dict):
                perms = {**legacy, **perms}
        if key in perms:
            return bool(perms[key])
        default = permission_default(name)
        if default == "Allow":
            return True
        if default == "Block":
            return False
        what = PERM_TEXT.get(name, f"use “{name}”")
        box = QMessageBox(self)
        box.setWindowTitle("Permission request")
        box.setText(f"{host} wants to {what}.")
        remember = QCheckBox("Remember my choice for this site")
        remember.setChecked(not self.private)
        remember.setEnabled(not self.private)
        box.setCheckBox(remember)
        allow = box.addButton("Allow", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Block", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        ok = box.clickedButton() is allow
        if remember.isChecked() and not self.private:
            perms[key] = ok
            profile_perms[profile_id] = perms
            set_json("profile_perms", profile_perms)
        return ok

    def queue_password_candidate(self, view, origin, user, password):
        """Keep a submitted credential only until this view confirms login success."""
        P = state.PASSWORDS
        if self.private or not P.available or not pref_bool("offer_save", True):
            return
        candidate_origin = QUrl(origin)
        current_url = view.url()
        if (candidate_origin.scheme() != "https"
                and not (candidate_origin.scheme() == "http"
                         and candidate_origin.host() == "localhost")):
            return
        if (candidate_origin.host().lower() != current_url.host().lower()
                or candidate_origin.scheme() != current_url.scheme()):
            return
        if not password or len(password) > 4096 or len(user) > 1024:
            return
        view._password_candidate = {
            "origin": origin,
            "user": user,
            "password": password,
            "expires": time.monotonic() + 120,
        }
        timer = getattr(view, "_password_candidate_timer", None)
        if timer is None:
            timer = QTimer(view)
            timer.setSingleShot(True)
            timer.timeout.connect(
                lambda target=view: self._expire_password_candidate(target))
            view._password_candidate_timer = timer
        timer.start(120_000)

    @staticmethod
    def _clear_password_candidate(view):
        timer = getattr(view, "_password_candidate_timer", None)
        if timer is not None:
            timer.stop()
        view._password_candidate = None

    @staticmethod
    def _expire_password_candidate(view):
        candidate = getattr(view, "_password_candidate", None)
        if candidate and time.monotonic() >= candidate["expires"]:
            view._password_candidate = None

    def confirm_password_candidate(self, view, origin, has_password_form):
        """Offer a login only after the submitted password form is gone."""
        candidate = getattr(view, "_password_candidate", None)
        if candidate is None:
            return
        if time.monotonic() >= candidate["expires"]:
            BrowserWindow._clear_password_candidate(view)
            return
        if candidate["origin"] != origin:
            return
        if has_password_form:
            BrowserWindow._clear_password_candidate(view)
            return
        BrowserWindow._clear_password_candidate(view)
        self.offer_save(candidate["origin"], candidate["user"], candidate["password"])

    def offer_save(self, origin, user, password):
        """Queues a prompt after a successful same-origin login transition."""
        P = state.PASSWORDS
        if self.private or not P.available or not pref_bool("offer_save", True):
            return
        never = pref_json("pw_never", [])
        if origin in never or self._last_offer == (origin, user, password):
            return
        self._last_offer = (origin, user, password)
        QTimer.singleShot(0, lambda: self._offer_dialog(origin, user, password))

    def _offer_dialog(self, origin, user, password):
        P = state.PASSWORDS
        existing = next((r for r in P.find(origin, self.profile_id)
                         if r["user"] == user), None)
        if existing and P.get(origin, user, self.profile_id) == password:
            return
        verb = "Update" if existing else "Save"
        box = QMessageBox(self)
        box.setWindowTitle(f"{verb} password?")
        box.setText(f"{verb} the password for “{user or 'this account'}” on "
                    f"{display_site(origin)}?")
        yes = box.addButton(verb, QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
        never_btn = box.addButton("Never for this site", QMessageBox.ButtonRole.DestructiveRole)
        box.exec()
        if box.clickedButton() is yes:
            if not P.save(origin, user, password, self.profile_id):
                QMessageBox.warning(self, "Passwords", "Could not save to the keychain.")
        elif box.clickedButton() is never_btn:
            never = pref_json("pw_never", [])
            never.append(origin)
            set_json("pw_never", never)

    def lookup_credentials(self, origin):
        """Authenticates the user and returns saved credentials as JSON for autofill."""
        P = state.PASSWORDS
        if self.private or not P.available or not pref_bool("autofill", True):
            return ""
        if not (origin.startswith("https://") or origin.startswith("http://localhost")):
            return ""
        rows = P.find(origin, self.profile_id)
        if not rows:
            return ""
        row = rows[0]
        if not Auth.check(f"fill your saved login for {display_site(origin)}", self):
            return ""
        pw = P.get(origin, row["user"], self.profile_id)
        if pw is None:
            return ""
        auto = False
        if pref_bool("auto_signin", False):
            last = state.AUTO_SIGNIN_TIMES.get(origin, 0)
            if time.time() - last > 60:
                auto = True
                state.AUTO_SIGNIN_TIMES[origin] = time.time()
        P.touch(origin, row["user"], self.profile_id)
        return json.dumps({"user": row["user"], "password": pw, "auto": auto})

    # ------------------------------------------------------------------
    # 3J. Session Snapshot & Restore
    # Serializes and reconstructs tabs when closing or reopening the browser.
    # ------------------------------------------------------------------
    def snapshot(self):
        """Captures open tab URLs, titles, pin states, and active tab index."""
        tabs = []
        for i in range(self.tabbar.count()):
            v = self.view_at(i)
            if v is None:
                continue
            url = (
                getattr(v, "_recovery_url", "") if
                getattr(v, "_renderer_crashed", False) else
                getattr(v, "_memory_discarded_url", "") if
                getattr(v, "_memory_discarded", False) else ""
            ) or self.view_url(v)
            tabs.append({
                "id": getattr(v, "_session_record_id", None) or new_id(),
                "created_at": getattr(v, "_session_created_at", None) or utc_now(),
                "updated_at": utc_now(),
                "is_deleted": False,
                "url": (BLANK_URL if v.is_blank else START_URL) if (v.is_start or not url) else url,
                "title": v.title_text,
                "pinned": v.pinned,
                "group": getattr(v, "tab_group", ""),
            })
        groups = sorted({tab["group"] for tab in tabs if tab["group"]})
        return {"id": getattr(self, "_session_id", None) or new_id(),
                "created_at": getattr(self, "_session_created_at", None) or utc_now(),
                "updated_at": utc_now(), "is_deleted": False,
                "tabs": tabs, "active": self.tabbar.currentIndex(),
                "groups": {
                    name: {
                        "color": self.tab_groups.get(name, {}).get(
                            "color", state.THEME.get("accent", "#5577dd")),
                        "collapsed": bool(self.tab_groups.get(name, {}).get(
                            "collapsed", False)),
                    } for name in groups
                },
                "profile": self.profile_id,
                "workspace_id": getattr(self, "workspace_id", None)}

    def restore(self, snap):
        """Rebuilds tabs from a saved session snapshot using lazy loading for inactive tabs."""
        raw_tabs = snap.get("tabs")
        tabs = raw_tabs if isinstance(raw_tabs, list) else []
        saved_groups = snap.get("groups", {})
        if not isinstance(saved_groups, dict):
            saved_groups = {}
        self.tab_groups = {
            name: {
                "color": meta.get("color", state.THEME.get("accent", "#5577dd")),
                "collapsed": bool(meta.get("collapsed", False)),
            }
            for name, meta in saved_groups.items()
            if isinstance(name, str) and isinstance(meta, dict)
        }
        try:
            active_index = int(snap.get("active", 0))
        except (TypeError, ValueError):
            active_index = 0
        active = min(max(active_index, 0), max(len(tabs) - 1, 0))
        lazy_ok = pref_bool("lazy_tabs", True)
        self.tabbar.blockSignals(True)
        try:
            for i, t in enumerate(tabs):
                if not isinstance(t, dict):
                    t = {}
                url = t.get("url")
                if not isinstance(url, str) or not url:
                    url = START_URL
                title = t.get("title", "")
                group = t.get("group", "")
                self.add_tab(
                    url=url,
                    pinned=t.get("pinned") is True,
                    title=title if isinstance(title, str) else "",
                    group=group if isinstance(group, str) else "",
                    record_id=t.get("id") if isinstance(t.get("id"), str) else None,
                    created_at=(t.get("created_at")
                                if isinstance(t.get("created_at"), str) else None),
                    background=True,
                    lazy=lazy_ok and i != active,
                )
        finally:
            self.tabbar.blockSignals(False)
        if not tabs:
            self.add_tab()
        else:
            self.tabbar.setCurrentIndex(active)
            self._on_tab_changed(active)

    # ------------------------------------------------------------------
    # 3K. Window Closing & Application Shutdown
    # Warns about active downloads, closes DevTools windows, and saves final state.
    # ------------------------------------------------------------------
    def quit_app(self):
        save_session()
        state.QUITTING = True
        QApplication.closeAllWindows()

    def closeEvent(self, event):
        """Handles window close requests, prompts if downloads are active, and cleans up."""
        others = [w for w in state.WINDOWS if w is not self]
        if not others and state.DOWNLOADS.active_count():
            if QMessageBox.question(
                self, "Downloads in progress",
                "Downloads are still running. Quit anyway?"
            ) != QMessageBox.StandardButton.Yes:
                state.QUITTING = False
                event.ignore()
                return
        if not self.private and not others:
            save_session()
        self._closing = True
        if getattr(self, "_system_subscribed", False):
            sampler().unsubscribe(self._on_system_sample)
            self._system_subscribed = False
        if self._memory_timer is not None:
            self._memory_timer.stop()
        if MAC:
            self._gesture_controller.remove_tree()
        if self in state.WINDOWS:
            state.WINDOWS.remove(self)
        if not self.private:
            schedule_session_save()
        for v in list(self.views.values()):
            if v.devtools is not None:
                v.devtools.close()
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # 3L. Profiles, unified menu, tabs dropdown
    # ------------------------------------------------------------------
    def current_profile_info(self):
        if self.private:
            return {"id": "private", "name": "Incognito", "color": state.THEME.get("accent", "#0a84ff")}
        from . import profiles as pf
        return pf.book().get(self.profile_id)

    def refresh_profile_button(self):
        p = self.current_profile_info()
        self.btn_profile.setIcon(QIcon(avatar_pixmap(p["name"], p["color"], 36)))

    def show_profile_menu(self):
        m = ProfileMenu(self, self.menu_groups)
        m.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        m.show_below(self.btn_profile)

    def manage_workspaces(self):
        if self.private:
            return
        from .workspace_ui import WorkspaceManager
        WorkspaceManager(self).exec()

    def save_workspace(self):
        if self.private:
            return
        name, ok = QInputDialog.getText(
            self, "Save Workspace", "Workspace name:")
        if not ok:
            return
        from . import workspaces
        try:
            record = workspaces.create(self, name)
        except ValueError as exc:
            QMessageBox.information(self, "Workspaces", str(exc))
            return
        self.flash(f"Workspace “{record['name']}” saved.")
        schedule_session_save()

    def switch_workspace(self):
        if not self.private:
            self.manage_workspaces()

    def activate_workspace(self, record):
        """Replace this window's tabs with a saved workspace snapshot."""
        if self.private or not isinstance(record, dict):
            return False
        tabs = record.get("tabs")
        groups = record.get("groups", {})
        profile_name = record.get("profile_name", "")
        if (not isinstance(tabs, list) or not isinstance(groups, dict)
                or not isinstance(profile_name, str)
                or any(not isinstance(tab, dict)
                       or not isinstance(tab.get("url"), str)
                       for tab in tabs)
                or any(not isinstance(name, str)
                       or not isinstance(meta, dict)
                       for name, meta in groups.items())):
            QMessageBox.warning(self, "Workspaces", "This workspace is invalid.")
            return False
        try:
            active_index = int(record.get("active", 0))
        except (TypeError, ValueError):
            active_index = 0

        from . import profiles as profile_module, workspaces
        book = profile_module.book()
        profile_id = record.get("profile_id")
        profiles_on_device = book.items()
        profile = (
            profiles_on_device[0] if profile_id == "default" and profiles_on_device
            else next((item for item in profiles_on_device
                       if item.get("id") == profile_id), None))
        if profile is None:
            matches = [item for item in profiles_on_device
                       if item.get("name", "").casefold()
                       == profile_name.casefold()]
            profile = matches[0] if len(matches) == 1 else None
        if profile is None:
            QMessageBox.information(
                self, "Profile unavailable",
                f"This workspace belongs to the “{profile_name}” profile. "
                "Create or restore that profile (with a unique name) before "
                "opening the workspace.")
            return False
        from . import profile_access
        if not profile_access.request_unlock(profile, self):
            return False
        target_profile_id = (
            "default" if book.items() and
            profile["id"] == book.items()[0]["id"] else profile["id"])
        if (self.workspace_id == record.get("id")
                and self.profile_id == target_profile_id):
            return True

        workspaces.update_active(self)
        old_ids = list(self.views)
        self.tabbar.blockSignals(True)
        try:
            for tab_id in old_ids:
                self.close_tab(tab_id, remember=False, ensure_tab=False)
        finally:
            self.tabbar.blockSignals(False)

        self.profile_id = target_profile_id
        self.profile = profile_module.get_profile(target_profile_id)
        self.workspace_id = record["id"]
        self.setWindowTitle(APP_NAME)
        self.refresh_profile_button()
        snapshot = {
            "tabs": tabs,
            "groups": groups,
            "active": active_index,
        }
        self.restore(snapshot)
        self.flash(f"Workspace “{record.get('name', 'Workspace')}” opened.")
        schedule_session_save()
        return True

    def switch_profile(self, pid):
        target = profiles.book().get(pid)
        from . import profile_access
        if not profile_access.request_unlock(target, self):
            return
        pid = target["id"]
        mine = [
            w for w in state.WINDOWS
            if not w.private and profiles.book().get(w.profile_id)["id"] == pid
        ]
        if mine:
            mine[0].raise_()
            mine[0].activateWindow()
        else:
            BrowserWindow(profile_id=pid)

    def add_profile(self):
        from . import profiles as pf
        from .profile_ui import ProfileEditor
        dlg = ProfileEditor(self, "New Profile")
        if dlg.exec():
            name, color = dlg.result_values()
            p = pf.book().add(name, color)
            BrowserWindow(profile_id=p["id"])

    def manage_profiles(self):
        from .profile_ui import ProfileManager
        ProfileManager(self).exec()

    def show_user_app(self):
        self.show_panel("user")

    def _private_clicked(self):
        """Normal window: open Incognito. Incognito window: go back to normal."""
        self.btn_private.setChecked(self.private)
        if not self.private:
            self.new_private()
            return
        normal = next((w for w in state.WINDOWS
                       if not w.private and not w._closing and w is not self), None)
        if normal is None:
            normal = BrowserWindow()
        normal.show()
        normal.raise_()
        normal.activateWindow()
        self.close()

    # ------------------------------------------------------------------
    # 3M. Appearance: dark mode, fonts, window colour
    # ------------------------------------------------------------------
    def toggle_dark(self):
        dark = state.THEME.get("name") == "dark"
        state.S.setValue("accent_color", "")
        state.S.setValue("theme", "light" if dark else "dark")
        from .themes import apply_theme
        apply_theme()

    def show_font_menu(self):
        """Open Rama's integrated font manager with explicit application scope."""
        dlg = FontManagerDialog(self)
        dlg.exec()

    def _font_chosen(self, font):
        """Applies a font picked in the font panel everywhere it is supported."""
        family = font.family()
        if not family:
            return
        F = state.FONT_STATE
        style = font.styleName() or "Regular"
        if style not in QFontDatabase.styles(family):
            styles = QFontDatabase.styles(family)
            style = "Regular" if "Regular" in styles else (styles[0] if styles else "Regular")
        px = font.pixelSize()
        if px <= 0:
            px = int(round(font.pointSizeF() * 96 / 72))
        F.update(family=family, style=style, size=max(8, min(72, px)),
                 override=True, ui=True)
        fontmod.save_font_state()
        fontmod.apply_ui_font()
        profiles.apply_fonts(live=True)

    def reset_font(self):
        F = state.FONT_STATE
        F["override"] = F["ui"] = False
        fontmod.save_font_state()
        fontmod.apply_ui_font()
        profiles.apply_fonts(live=True)

    def pick_accent(self):
        """Open the integrated 15-color and gradient accent manager."""
        AccentManagerDialog(self).exec()

    def reset_accent(self):
        for key in ("accent_color", "accent_gradient_start", "accent_gradient_end", "accent_gradient_enabled"):
            state.S.remove(key)
        from .themes import apply_theme
        apply_theme()

    # ------------------------------------------------------------------
    # 3N. Reader Mode, speech, sharing, native helpers
    # ------------------------------------------------------------------
    def toggle_reader(self):
        v = self.current_view()
        if v is None:
            return
        if v.reader_src:
            src, v.reader_src = v.reader_src, ""
            self._load_into(v, src)
        else:
            self.open_reader(False, v)

    def open_reader(self, selection_only=False, view=None):
        v = view or self.current_view()
        if v is None or v.pending or v.is_start or v.reader_src:
            return
        v.page().runJavaScript(reader.extract_script(selection_only),
                               lambda res, v=v: self._reader_ready(v, res))

    def _reader_ready(self, source_view, res):
        try:
            data = json.loads(res) if isinstance(res, str) else res
            if not reader.has_readable_content(data):
                answer = QMessageBox.question(
                    self, "Reader Mode",
                    "Rama found little article text on this page. Open the simplified "
                    "view anyway?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
            page_html = reader.build_page(data)
        except Exception:
            QMessageBox.information(self, "Reader Mode", "Couldn't read this page.")
            return
        nv = self.add_tab(blank=True)
        nv.reader_src = data.get("url", "")
        nv.reader_text = data.get("text", "")
        nv.title_text = "Reader · " + short(data.get("title", ""), 30)
        nv.setHtml(page_html, QUrl("reader://view/"))
        self._refresh_tab(nv)

    def read_page_aloud(self):
        v = self.current_view()
        if v and not v.pending:
            if v.reader_src:
                notify.speak(v.reader_text)
            else:
                v.page().runJavaScript("document.body.innerText", notify.speak)

    def _share(self, kind, text, view):
        from urllib.parse import quote
        url = view.url().toString()
        body = (f"“{text}”\n{url}" if text else f"{view.title()}\n{url}")
        if kind == "mail":
            target = f"mailto:?subject={quote(view.title() or url)}&body={quote(body)}"
        else:
            target = f"sms:&body={quote(body)}"
        QDesktopServices.openUrl(QUrl(target))

    def _open_image_native(self, url, quick_look):
        """Fetch an image to a temp file, then open it with Preview / Quick Look."""
        import subprocess
        import tempfile
        import urllib.request
        try:
            ext = os.path.splitext(url.split("?")[0])[1][:5] or ".png"
            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as temp_file:
                path = temp_file.name
            req = urllib.request.Request(url, headers={"User-Agent": "RamaBrowser/3"})
            with urllib.request.urlopen(req, timeout=10) as response:
                Repository.write_bytes(path, response.read())
            if quick_look:
                subprocess.Popen(["qlmanage", "-p", path], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            else:
                subprocess.Popen(["open", "-a", "Preview", path])
        except Exception:
            QMessageBox.information(self, "Image", "Couldn't open that image.")

    def handle_internal(self, page, url):
        """Commands sent by the start page (rama://) and Reader Mode (reader://)."""
        from urllib.parse import parse_qs
        q = parse_qs(url.query(QUrl.ComponentFormattingOption.FullyEncoded))
        one = lambda k: (q.get(k) or [""])[0]
        cmd = (url.host() + url.path()).rstrip("/")
        view = QWebEngineView.forPage(page)
        if cmd == "action/bookmarks":
            self.show_bookmarks()
        elif cmd == "action/history":
            self.show_history()
        elif cmd == "action/settings":
            self.show_panel("settings")
        elif cmd == "action/notes":
            self.show_panel("notes")
        elif cmd == "action/tasks":
            self.show_panel("tasks")
        elif cmd == "action/clips":
            self.show_panel("clips")
        elif cmd == "action/downloads":
            self.show_panel("downloads")
        elif cmd == "action/tabs":
            self.show_open_tabs()
        elif cmd == "action/recent-tabs":
            self.show_recently_closed()
        elif cmd == "action/reopen-tab":
            index = one("i")
            if index.isdigit():
                self.reopen_closed_at(int(index))
        elif cmd == "act/prefs":
            try:
                reader.save_prefs(json.loads(one("j")))
            except Exception:
                pass
        elif cmd == "act/speak" and view is not None:
            notify.speak(view.reader_text)
        elif cmd == "act/stop":
            notify.stop_speaking()
        elif cmd == "act/copy" and view is not None:
            QGuiApplication.clipboard().setText(view.reader_text)
        elif cmd == "act/original" and view is not None and view.reader_src:
            src, view.reader_src = view.reader_src, ""
            self._load_into(view, src)

    # ------------------------------------------------------------------
    # 3O. Download button animation
    # ------------------------------------------------------------------
    def _dl_update(self, *_):
        recs = [r for r in state.DOWNLOADS.records() if r["state"] in ("active", "paused")]
        total = sum(r["total"] for r in recs)
        frac = (sum(r["received"] for r in recs) / total
                if recs and all(r["total"] > 0 for r in recs) and total else -1.0)
        self.btn_dl.set_state(bool(recs), frac)

    def _dl_done(self, *_):
        self.btn_dl.celebrate()
