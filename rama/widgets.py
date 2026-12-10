"""Reusable widgets: web view/page, address bar, tab bar, cards, dialogs."""
from .startup_trace import trace

trace("import.widgets.qtcore.begin")
from PySide6.QtCore import QDate, QUrl, Qt, Signal
trace("import.widgets.qtcore.end")
from PySide6.QtGui import QPainterPath, QRegion
trace("import.widgets.webengine.begin")
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
trace("import.widgets.webengine.end")
from PySide6.QtWidgets import (
    QCalendarWidget, QCheckBox, QDateEdit, QDialog, QFrame, QHBoxLayout, QInputDialog,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QMenu, QScrollArea, QTabBar, QToolButton, QVBoxLayout, QWidget,
    QWidgetAction,
)

from .config import ADDRESS_FOCUS_WIDTH, ADDRESS_WIDTH
from .motion import animate_value, smooth, spring
from .squircle import SquircleButton
from .util import bind, fmt_time, short


class DeferredTab(QWidget):
    """Lightweight restored-tab metadata; no WebEngine view exists until activation."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._deferred = True
        self.tab_id = 0
        self.loading = False
        self.devtools = None
        self.pending = ""
        self.pinned = False
        self.is_start = False
        self.is_blank = False
        self.reader_src = ""
        self.reader_text = ""
        self.title_text = ""
        self.progress = 0
        self.pip = None
        self.tab_group = ""

    def page(self):
        return None

    def url(self):
        return QUrl(self.pending or self.reader_src)


class RoundedWebView(QWebEngineView):
    focused = Signal()

    def __init__(self, window):
        trace("webengine.view.qt_construct.begin")
        super().__init__()
        trace("webengine.view.qt_construct.end")
        self.window_ref = window
        self.tab_id = 0
        self.loading = False
        self.devtools = None
        self.pending = ""        # URL of a lazily-restored tab (not loaded yet)
        self.pinned = False
        self.is_start = False
        self.is_blank = False    # True for the empty page opened by the + button
        self.reader_src = ""     # original URL when showing Reader Mode
        self.reader_text = ""
        self.title_text = ""
        self.progress = 0
        self.pip = None          # PipWindow while in Picture-in-Picture

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.focused.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        path = QPainterPath()
        path.addRoundedRect(self.rect().adjusted(0, 0, -1, -1), 11, 11)
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))

    def contextMenuEvent(self, event):
        self.window_ref.show_context_menu(self, event.globalPos())
        event.accept()


class RamaPage(QWebEnginePage):
    """New-tab links, pop-ups, permission prompts and HTTP auth."""

    def __init__(self, profile, parent, window):
        super().__init__(profile, parent)
        self.window_ref = window
        self.authenticationRequired.connect(self._ask_auth)
        if hasattr(self, "permissionRequested"):          # Qt 6.8+
            self.permissionRequested.connect(self._perm_new)
        else:
            self.featurePermissionRequested.connect(self._perm_old)
        if hasattr(self, "webAuthUxRequested"):           # Qt 6.7+: passkeys / WebAuthn
            self.webAuthUxRequested.connect(self._passkey_ux)
        self._passkey_dlg = None

    def createWindow(self, window_type):
        W = QWebEnginePage.WebWindowType
        win = self.window_ref
        if window_type in (W.WebBrowserTab, W.WebBrowserBackgroundTab):
            view = win.add_tab(blank=True,
                               background=window_type == W.WebBrowserBackgroundTab)
            return view.page()
        from .browser import BrowserWindow
        nw = BrowserWindow(blank=True, private=win.private, profile_id=win.profile_id)
        return nw.add_tab(blank=True).page()

    def javaScriptConsoleMessage(self, level, message, line, source):
        self.window_ref._on_rama_scroll_message(self, message)

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        """rama://save|action/... and reader://act/... are commands from our own
        pages (start page / reader mode): handle them and cancel the navigation."""
        if url.scheme() in ("rama", "reader") and url.host() in ("save", "action", "act"):
            self.window_ref.handle_internal(self, url)
            return False
        if is_main_frame and url.isLocalFile():          # PDF / RTF / TXT / MD
            from .docviewer import is_document
            if is_document(url.toLocalFile()):
                self.window_ref.open_document(url.toLocalFile())
                return False
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)

    # --- HTTP basic auth ------------------------------------------------
    def _ask_auth(self, url, auth):
        host = url.host()
        user, ok = QInputDialog.getText(
            self.window_ref, "Sign in", f"Username for {host}:")
        if not ok:
            return
        pw, ok = QInputDialog.getText(
            self.window_ref, "Sign in", f"Password for {user}@{host}:",
            QLineEdit.EchoMode.Password)
        if ok:
            auth.setUser(user)
            auth.setPassword(pw)

    # --- passkeys (macOS Touch ID / iCloud Keychain / security keys) ------
    def _passkey_ux(self, request):
        from .passkeys import PasskeyController
        if self._passkey_dlg is None:
            self._passkey_dlg = PasskeyController(self.window_ref)
        self._passkey_dlg.handle(request)

    # --- permissions ----------------------------------------------------
    def _perm_new(self, perm):
        ptype = perm.permissionType()
        name = getattr(ptype, "name", str(ptype))
        if self.window_ref.ask_permission(perm.origin(), name):
            perm.grant()
        else:
            perm.deny()

    def _perm_old(self, origin, feature):
        name = getattr(feature, "name", str(feature))
        P = QWebEnginePage.PermissionPolicy
        allowed = self.window_ref.ask_permission(origin, name)
        self.setFeaturePermission(
            origin, feature,
            P.PermissionGrantedByUser if allowed else P.PermissionDeniedByUser)


class AddressBar(QLineEdit):
    focusGained = Signal()
    focusLost = Signal()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        animate_value(self, self.width(), ADDRESS_FOCUS_WIDTH,
                      lambda v: self.setFixedWidth(int(v)), 420, spring(1.1))
        self.focusGained.emit()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if event.reason() != Qt.FocusReason.PopupFocusReason:
            animate_value(self, self.width(), ADDRESS_WIDTH,
                          lambda v: self.setFixedWidth(int(v)), 320, smooth())
            self.focusLost.emit()


class TabBar(QTabBar):
    middleClicked = Signal(int)
    emptyDoubleClicked = Signal()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            i = self.tabAt(event.position().toPoint())
            if i >= 0:
                self.middleClicked.emit(i)
                return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.tabAt(event.position().toPoint()) < 0:
            self.emptyDoubleClicked.emit()
        else:
            super().mouseDoubleClickEvent(event)


class CardList(QScrollArea):
    """Scrolling vertical stack of rounded cards."""

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.inner = QWidget()
        self.inner.setObjectName("cardHost")
        self.box = QVBoxLayout(self.inner)
        self.box.setContentsMargins(2, 2, 8, 2)
        self.box.setSpacing(10)
        self.box.addStretch(1)
        self.setWidget(self.inner)

    def clear(self):
        while self.box.count() > 1:
            item = self.box.takeAt(0)
            w = item.widget()
            if w:
                w.setParent(None)
                w.deleteLater()

    def add(self, widget):
        self.box.insertWidget(self.box.count() - 1, widget)


def make_card():
    """(frame, layout) for a rounded card row."""
    f = QFrame()
    f.setObjectName("card")
    h = QHBoxLayout(f)
    h.setContentsMargins(14, 10, 14, 10)
    h.setSpacing(10)
    return f, h


def mini_button(text, fn, name="mini"):
    b = SquircleButton(text)
    b.setObjectName(name)
    b.clicked.connect(bind(fn))
    return b


class DueEdit(QWidget):
    def __init__(self):
        super().__init__()
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.date = QDate.currentDate()
        self.button = QToolButton(self)
        self.button.setObjectName("reminderDuePicker")
        self.button.setText("◷  Due")
        self.button.setToolTip("Choose a due date")
        self.button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self.button)
        self.calendar = QCalendarWidget(self.menu)
        self.calendar.setGridVisible(True)
        self.calendar.setSelectedDate(self.date)
        calendar_action = QWidgetAction(self.menu)
        calendar_action.setDefaultWidget(self.calendar)
        self.menu.addAction(calendar_action)
        self.menu.addSeparator()
        self.menu.addAction("Clear due date", self.reset)
        self.button.setMenu(self.menu)
        self.calendar.clicked.connect(self._select_date)
        h.addWidget(self.button)

    def _select_date(self, chosen):
        self.date = chosen
        self.button.setText("◷  " + chosen.toString("MMM d"))
        self.menu.hide()

    def value(self):
        return self.date.toString("yyyy-MM-dd") if self.button.text() != "◷  Due" else ""

    def set_value(self, iso):
        d = QDate.fromString(iso or "", "yyyy-MM-dd")
        self.date = d if d.isValid() else QDate.currentDate()
        self.calendar.setSelectedDate(self.date)
        self.button.setText(
            "◷  " + self.date.toString("MMM d") if iso and d.isValid()
            else "◷  Due")

    def reset(self):
        self.set_value("")


class ListDialog(QDialog):
    """Searchable list used for History and Bookmarks."""

    def __init__(self, parent, title, fetch, remove, clear, opener):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.resize(720, 520)
        self.fetch, self.remove, self.clear, self.opener = fetch, remove, clear, opener
        v = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search…")
        self.search.textChanged.connect(self.reload)
        v.addWidget(self.search)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(
            lambda it: self.opener(it.data(Qt.ItemDataRole.UserRole), False))
        v.addWidget(self.list, 1)
        row = QHBoxLayout()
        for text, fn in (("Open", bind(self.open_sel, False)),
                         ("Open in New Tab", bind(self.open_sel, True)),
                         ("Delete", bind(self.delete_sel)),
                         ("Clear All", bind(self.clear_all))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(bind(self.close))
        row.addWidget(close)
        v.addLayout(row)
        self.reload()

    def reload(self, *_):
        q = self.search.text().lower().strip()
        self.list.clear()
        for r in list(self.fetch())[:1500]:
            label = r.get("title") or r["url"]
            if q and q not in (label + r["url"]).lower():
                continue
            when = f"   ·   {fmt_time(r['time'])}" if r.get("time") else ""
            item = QListWidgetItem(f"{short(label, 80)}\n{short(r['url'], 90)}{when}")
            item.setData(Qt.ItemDataRole.UserRole, r["url"])
            self.list.addItem(item)

    def open_sel(self, new_tab):
        it = self.list.currentItem()
        if it:
            self.opener(it.data(Qt.ItemDataRole.UserRole), new_tab)

    def delete_sel(self):
        it = self.list.currentItem()
        if it:
            self.remove(it.data(Qt.ItemDataRole.UserRole))
            self.reload()

    def clear_all(self):
        if QMessageBox.question(self, "Clear all", "Remove every entry?") == \
                QMessageBox.StandardButton.Yes:
            self.clear()
            self.reload()


# ----------------------------------------------------------------------
# Grid of rounded-square cards (clipboard: 5 per row)
# ----------------------------------------------------------------------
from PySide6.QtWidgets import QGridLayout, QLabel as _QLabel   # noqa: E402


class CardGrid(QScrollArea):
    """Scrolling grid with a fixed number of columns; every cell is a square
    that grows/shrinks with the window so the column count never changes."""

    def __init__(self, cols=5, gap=14):
        super().__init__()
        self.cols, self.gap = cols, gap
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.inner = QWidget()
        self.inner.setObjectName("cardHost")
        self.grid = QGridLayout(self.inner)
        self.grid.setContentsMargins(2, 2, 10, 2)
        self.grid.setSpacing(gap)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.setWidget(self.inner)
        self.items = []

    def clear(self):
        for w in self.items:
            w.setParent(None)
            w.deleteLater()
        self.items = []

    def add(self, widget):
        i = len(self.items)
        self.items.append(widget)
        self.grid.addWidget(widget, i // self.cols, i % self.cols)
        self._size(widget)

    def cell(self):
        avail = self.viewport().width() - 12 - self.gap * (self.cols - 1)
        return max(110, avail // self.cols)

    def _size(self, w):
        w.setFixedSize(self.cell(), self.cell())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        for w in self.items:
            self._size(w)


def square_card():
    """(frame, vbox) rounded-square card."""
    f = QFrame()
    f.setObjectName("tile")
    v = QVBoxLayout(f)
    v.setContentsMargins(12, 12, 12, 10)
    v.setSpacing(6)
    return f, v


def profile_card(win, scale=1.0):
    """Rounded card with the user avatar and name (Tasks / Notes)."""
    from .popups import avatar_pixmap
    p = win.current_profile_info()
    f = QFrame()
    f.setObjectName("profileCard")
    h = QHBoxLayout(f)
    h.setContentsMargins(int(12 * scale), int(10 * scale), int(14 * scale), int(10 * scale))
    h.setSpacing(int(10 * scale))
    av = _QLabel()
    av.setPixmap(avatar_pixmap(p["name"], p["color"], int(38 * scale)))
    av.setFixedSize(int(38 * scale), int(38 * scale))
    h.addWidget(av)
    col = QVBoxLayout()
    col.setSpacing(0)
    n = _QLabel(p["name"])
    n.setStyleSheet(f"font-weight:700; font-size:{14 * scale:.0f}px;")
    s = _QLabel("Incognito" if win.private else "Profile")
    s.setObjectName("meta")
    col.addWidget(n)
    col.addWidget(s)
    h.addLayout(col, 1)
    if scale != 1.0:
        f.setMaximumHeight(int(64 * scale))
    return f


class FlowCardGrid(QScrollArea):
    """Scrolling grid whose cards size themselves to their content (title
    length) and whose cards-per-row count follows the available width."""
    MIN_W, MAX_W = 210, 380

    def __init__(self, gap=14):
        super().__init__()
        self.gap = gap
        self.setWidgetResizable(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.inner = QWidget()
        self.inner.setObjectName("cardHost")
        self.setWidget(self.inner)
        self.items = []          # [(widget, title_len)]

    def clear(self):
        for w, _ in self.items:
            w.setParent(None)
            w.deleteLater()
        self.items = []
        self.relayout()

    def add(self, widget, title_len=20):
        widget.setParent(self.inner)
        widget.show()
        self.items.append((widget, title_len))
        self.relayout()

    def _want_width(self, title_len):
        # longer titles ask for wider cards (about 7px per character)
        return max(self.MIN_W, min(self.MAX_W, 120 + title_len * 7))

    def relayout(self):
        avail = max(self.MIN_W, self.viewport().width() - 12)
        x = y = row_h = 0
        row = []

        def flush():
            nonlocal x, y, row_h, row
            if not row:
                return
            # stretch cards in this row so the row fills the width evenly
            extra = (avail - x + self.gap) // len(row)
            xx = 0
            for w, cw in row:
                w.setFixedWidth(cw + extra)
                w.setFixedHeight(row_h)
                w.move(xx, y)
                xx += cw + extra + self.gap
            y += row_h + self.gap
            x, row_h, row = 0, 0, []

        for w, tl in self.items:
            cw = min(self._want_width(tl), avail)
            w.setFixedWidth(cw)
            h = w.layout().totalHeightForWidth(cw) if w.layout() else w.sizeHint().height()
            h = max(h, w.sizeHint().height(), 130)
            if row and x + cw > avail:
                flush()
            row.append((w, cw))
            row_h = max(row_h, h)
            x += cw + self.gap
        flush()
        self.inner.setFixedSize(self.viewport().width(), max(y, 1))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.relayout()
