"""Animated popups: tabs dropdown, profile+menu panel, and download button."""
import math

from PySide6.QtCore import (
    QEvent, QPointF, QRectF, QTimer, Qt, Signal,
)
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QKeySequence, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QFrame, QPushButton, QHBoxLayout, QLabel, QLineEdit, QScrollArea,
                               QToolButton, QVBoxLayout, QWidget, QGridLayout,
                               QInputDialog, QMenu)

from . import state
from .tab_ui import GROUP_COLORS
from .squircle import SquircleButton, SquircleFrame
from .motion import animate_value, elastic, lift, pop_window, smooth, spring, stagger
from .util import bind, display_site, short


def _c(key):
    return QColor(state.THEME.get(key, "#888888"))


def _blend(a, b, t):
    return QColor(int(a.red() + (b.red() - a.red()) * t),
                  int(a.green() + (b.green() - a.green()) * t),
                  int(a.blue() + (b.blue() - a.blue()) * t))


def squircle_path(r, n=4.6, steps=72):
    """Superellipse ("squircle") outline filling rect r."""
    path = QPainterPath()
    cx, cy, a, b = r.center().x(), r.center().y(), r.width() / 2, r.height() / 2
    for i in range(steps + 1):
        t = 2 * math.pi * i / steps
        c, s = math.cos(t), math.sin(t)
        x = cx + a * math.copysign(abs(c) ** (2 / n), c)
        y = cy + b * math.copysign(abs(s) ** (2 / n), s)
        if i == 0:
            path.moveTo(x, y)
        else:
            path.lineTo(x, y)
    path.closeSubpath()
    return path


def avatar_pixmap(name, color, size=40):
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(QRectF(0, 0, size, size))
    p.setPen(QColor("#ffffff"))
    f = QFont()
    f.setPixelSize(int(size * .46))
    f.setBold(True)
    p.setFont(f)
    p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter,
               (name[:1] or "?").upper())
    p.end()
    return pm


class Stack(QFrame):
    """Translucent rounded card that lifts with a spring on hover."""
    clicked = Signal()
    pressed = Signal()

    def __init__(self, radius=18, squircle=False, clickable=True, parent=None):
        super().__init__(parent)
        self.radius, self.squircle, self.clickable = radius, squircle, clickable
        self._h, self._sel, self._down = 0.0, False, False
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def set_selected(self, on):
        self._sel = on
        if on != getattr(self, "_was", False):
            self._was = on
            self._go(1.0 if on else 0.0)
        self.update()

    def _set_h(self, v):
        self._h = v
        self.update()

    def _go(self, to):
        animate_value(self, self._h, to, self._set_h, 260, spring(1.5))

    def enterEvent(self, e):
        if self.clickable and not self._sel:
            self._go(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        if self.clickable and not self._sel:
            self._go(0.0)
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if self.clickable and e.button() == Qt.MouseButton.LeftButton:
            self._down = True
            self.update()
            self.pressed.emit()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        was, self._down = self._down, False
        self.update()
        if was and self.clickable and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = max(0.0, min(1.0, self._h))
        col = _blend(_c("card"), _c("btn_hover"), h)
        grow = -2.0 if self._down else 0.0
        r = QRectF(self.rect()).adjusted(1.5 - grow, 1.5 - grow, -1.5 + grow, -1.5 + grow)
        path = squircle_path(r) if self.squircle else QPainterPath()
        if not self.squircle:
            path.addRoundedRect(r, self.radius, self.radius)
        p.fillPath(path, col)
        pen = QPen(_c("accent") if self._sel else _c("border"), 1.6 if self._sel else 1)
        p.setPen(pen)
        p.drawPath(path)


class PopupBase(QFrame):
    """Frameless opaque popup that springs open."""

    def __init__(self, win, radius=26):
        super().__init__(win, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.win, self.radius = win, radius
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(12, 12, 12, 12)
        self.outer.setSpacing(8)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), self.radius, self.radius)
        p.fillPath(path, _c("panel"))
        p.setPen(QPen(_c("border"), 1))
        p.drawPath(path)

    def popup_at(self, gpos, animate=True):
        self.adjustSize()
        scr = QGuiApplication.screenAt(gpos) or QGuiApplication.primaryScreen()
        a = scr.availableGeometry()
        x = min(max(gpos.x(), a.left() + 8), a.right() - self.width() - 8)
        y = min(max(gpos.y(), a.top() + 8), a.bottom() - self.height() - 8)
        self.move(x, y)
        self.show()
        if animate:
            pop_window(self)


def _icon_dot(text, size=30, color=None):
    d = QLabel((text[:1] or "?").upper())
    d.setFixedSize(size, size)
    d.setAlignment(Qt.AlignmentFlag.AlignCenter)
    d.setStyleSheet("background:%s;color:#fff;border-radius:%dpx;font-weight:600;"
                    % (color or state.THEME["accent"], size // 2))
    return d


def _matches_address_query(query, title, url):
    if not query:
        return True
    terms = query.casefold().replace("www.", "").split()
    haystack = (str(title) + " " + str(url)).casefold().replace("www.", "")
    return all(term in haystack for term in terms)


class AddressSuggestionRow(Stack):
    def __init__(self, title, subtitle, icon, parent=None):
        super().__init__(radius=15, clickable=True, parent=parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 7, 12, 7)
        layout.setSpacing(10)
        layout.addWidget(icon)
        labels = QVBoxLayout()
        labels.setSpacing(1)
        primary = QLabel(title)
        primary.setObjectName("addressSuggestionTitle")
        primary.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        labels.addWidget(primary)
        detail = QLabel(subtitle)
        detail.setObjectName("addressSuggestionDetail")
        detail.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        labels.addWidget(detail)
        layout.addLayout(labels, 1)


class AddressDropdown(QFrame):
    """Accent-aware, opaque address suggestions for bookmarks and history."""

    MAX_HISTORY = 100

    def __init__(self, win, edit):
        super().__init__(
            win, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.win, self.edit = win, edit
        self.items = []
        self.rows = []
        self.selected = -1
        self.setObjectName("addressSuggestions")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(10, 10, 10, 10)
        self.outer.setSpacing(8)
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("addressSuggestionScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.inner = QWidget()
        self.list = QVBoxLayout(self.inner)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(5)
        self.scroll.setWidget(self.inner)
        self.outer.addWidget(self.scroll, 1)
        self.show_history_button = QPushButton("Show history")
        self.show_history_button.setObjectName("addressShowHistory")
        self.show_history_button.clicked.connect(self._show_history)
        self.outer.addWidget(self.show_history_button)
        edit.installEventFilter(self)
        edit.textEdited.connect(self.refresh)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, 18, 18)
        fill = _c("panel")
        painter.fillPath(path, fill)
        painter.setPen(QPen(_c("accent"), 1.2))
        painter.drawPath(path)

    def refresh(self, *_):
        query = self.edit.text().strip()
        self.selected = -1
        while self.list.count():
            item = self.list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.items, self.rows = [], []

        if query:
            self._add_row(
                ("search", query), f"Search for “{query}”",
                "Press Enter to search", _icon_dot("⌕", 30, _c("accent").name()))

        seen = set()
        matches = []
        bookmarks = state.BOOKMARKS.items() if state.BOOKMARKS else []
        for record in bookmarks:
            url = str(record.get("url", "") or "")
            title = str(record.get("title") or url)
            if url and url not in seen and _matches_address_query(query, title, url):
                matches.append(("bookmark", title, url))
                seen.add(url)

        history = state.HISTORY.items() if state.HISTORY else []
        history_matches = []
        for record in history:
            url = str(record.get("url", "") or "")
            title = str(record.get("title") or url)
            if (url and url not in seen
                    and _matches_address_query(query, title, url)):
                history_matches.append(("history", title, url))
                seen.add(url)
                if len(history_matches) >= self.MAX_HISTORY:
                    break

        for kind, title, url in [*matches, *history_matches]:
            label = "Bookmark" if kind == "bookmark" else display_site(url)
            self._add_row(
                ("url", url), title, label + " · " + url,
                _icon_dot("★" if kind == "bookmark" else
                          (display_site(url) or "W"), 30,
                          _c("accent").name()))

        if not self.items:
            empty = QLabel("Type an address or search")
            empty.setObjectName("addressSuggestionEmpty")
            self.list.addWidget(empty)
        self.list.addStretch(1)
        self.inner.adjustSize()
        self.scroll.setMaximumHeight(480)
        self._position()
        if self.items and self.edit.hasFocus():
            if not self.isVisible():
                self.show()
            self.raise_()
        else:
            self.hide()

    def _add_row(self, value, title, subtitle, icon):
        row = AddressSuggestionRow(title, subtitle, icon, self)
        row.clicked.connect(lambda index=len(self.rows): self._activate(index))
        self.items.append(value)
        self.rows.append(row)
        self.list.addWidget(row)

    def _position(self):
        self.adjustSize()
        anchor = self.edit.mapToGlobal(self.edit.rect().bottomLeft())
        screen = QGuiApplication.screenAt(anchor) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        width = min(round(max(self.edit.width(), 420) * 1.5),
                    area.width() - 24)
        self.setFixedWidth(width)
        self.adjustSize()
        x = min(max(anchor.x(), area.left() + 12), area.right() - self.width() - 12)
        y = anchor.y() + 7
        if y + self.height() > area.bottom() - 8:
            y = max(area.top() + 8, self.edit.mapToGlobal(QPointF(0, 0).toPoint()).y()
                    - self.height() - 7)
        self.move(x, y)

    def open(self):
        self.refresh()

    def _show_history(self):
        self.hide()
        self.win.show_history()

    def close(self):
        self.hide()

    def _activate(self, index):
        if not 0 <= index < len(self.items):
            return
        kind, value = self.items[index]
        self.hide()
        if kind == "url":
            self.edit.clearFocus()
            self.win.open_url(value)
        else:
            self.edit.setText(value)
            self.win.navigate_from_address()

    def _select(self, index):
        if not self.rows:
            return
        self.selected = index % len(self.rows)
        for row_index, row in enumerate(self.rows):
            row.set_selected(row_index == self.selected)
            row.setProperty("selected", row_index == self.selected)
            row.style().unpolish(row)
            row.style().polish(row)

    def eventFilter(self, obj, event):
        if obj is not self.edit:
            return False
        if event.type() == QEvent.Type.KeyPress and self.isVisible():
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self.rows:
                offset = 1 if key == Qt.Key.Key_Down else -1
                self._select(self.selected + offset)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.selected >= 0:
                self._activate(self.selected)
                return True
            if key == Qt.Key.Key_Escape:
                self.hide()
        elif event.type() == QEvent.Type.FocusOut:
            QTimer.singleShot(0, self._hide_unless_address_focused)
        elif event.type() in (QEvent.Type.Move, QEvent.Type.Resize):
            if self.isVisible():
                self._position()
        return False

    def _hide_unless_address_focused(self):
        if not self.edit.hasFocus():
            self.hide()


# ======================================================================
# Tabs dropdown: squircle stacks with their own close buttons
# ======================================================================
TILE = 150          # tabs are rounded squares, four per row


class TabTile(Stack):
    def __init__(self, win, view, active):
        super().__init__(radius=26, squircle=False)
        self.setFixedSize(TILE, TILE)
        self.set_selected(active)
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 10, 10, 12)
        v.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(6)
        i = win.tab_index(view)
        icon = win.tabbar.tabIcon(i)
        pm = icon.pixmap(18, 18) if not icon.isNull() else QPixmap()
        lab = QLabel()
        lab.setFixedSize(20, 20)
        if not pm.isNull():
            lab.setPixmap(pm)
        else:
            lab = _icon_dot(display_site(win.view_url(view)) or "N", 20)
        top.addWidget(lab)
        top.addStretch(1)
        x = QToolButton()
        x.setObjectName("tabClose")
        x.setText("✕")
        x.setFixedSize(22, 22)
        x.setToolTip("Close tab")
        top.addWidget(x)
        v.addLayout(top)
        title = view.title_text or ("New Tab" if view.is_start else
                                    display_site(win.view_url(view)) or "New Tab")
        t = QLabel(short(("📌 " if view.pinned else "") + title, 40))
        t.setWordWrap(True)
        t.setObjectName("tabTileTitle")
        t.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        v.addWidget(t)
        group = getattr(view, "tab_group", "")
        if group:
            group_label = QLabel(group)
            group_label.setObjectName("tabGroupBadge")
            group_label.setStyleSheet(
                f"color:#fff;background:{win.get_tab_group_color(group)};"
                "border-radius:8px;padding:2px 6px;font-size:10px;")
            v.addWidget(group_label)
        s = QLabel(display_site(win.view_url(view)))
        s.setObjectName("meta")
        v.addWidget(s)
        v.addStretch(1)
        self.close_btn = x


class TabsDropdown(PopupBase):
    COLS = 4

    def __init__(self, win):
        super().__init__(win, radius=30)
        self.grid = QGridLayout()
        self.grid.setSpacing(10)
        self.grid.setContentsMargins(8, 8, 14, 8)
        self.host = QWidget()
        self.host.setObjectName("cardHost")
        self.host.setLayout(self.grid)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setWidget(self.host)
        self.outer.addWidget(self.scroll)
        actions = SquircleFrame("card", radius=28)
        actions.setObjectName("tabActionsPill")
        utilities = QHBoxLayout(actions)
        utilities.setContentsMargins(10, 8, 10, 8)
        utilities.setSpacing(8)
        self.close_all = QPushButton("Close all tabs")
        self.close_all.setObjectName("tabUtilityDanger")
        self.close_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_all.clicked.connect(self._close_all)
        utilities.addWidget(self.close_all)
        self.search_tabs = QPushButton("Search tabs…")
        self.search_tabs.setObjectName("tabUtilityButton")
        self.search_tabs.clicked.connect(self._search_tabs)
        utilities.addWidget(self.search_tabs)
        self.recent_tabs = QPushButton("Recently closed…")
        self.recent_tabs.setObjectName("tabUtilityButton")
        self.recent_tabs.setEnabled(bool(state.CLOSED_TABS))
        self.recent_tabs.clicked.connect(self._recent_tabs)
        utilities.addWidget(self.recent_tabs)
        vertical = QPushButton("Vertical tabs")
        vertical.setObjectName("tabUtilityButton")
        vertical.clicked.connect(self._vertical_tabs)
        utilities.addWidget(vertical)
        split = QPushButton("Split view")
        split.setObjectName("tabUtilityButton")
        split.clicked.connect(self._split_view)
        utilities.addWidget(split)
        self.new_tab_button = QPushButton("New tab")
        self.new_tab_button.setObjectName("tabUtilityButton")
        self.new_tab_button.clicked.connect(self._new_tab)
        utilities.addWidget(self.new_tab_button)
        lift(self.close_all, self.search_tabs, self.recent_tabs, vertical,
             split, self.new_tab_button)
        self.outer.addWidget(actions)
        self.outer.setContentsMargins(22, 22, 22, 18)
        self.outer.setSpacing(14)
        self.rebuild()

    def _search_tabs(self):
        self.close()
        self.win.show_open_tabs()

    def _recent_tabs(self):
        self.close()
        self.win.show_recently_closed()

    def _vertical_tabs(self):
        self.close()
        self.win.toggle_vertical_tabs()

    def _split_view(self):
        self.close()
        self.win.toggle_split_view()

    def _new_tab(self):
        self.close()
        self.win.new_tab()

    def _close_all(self):
        for tid in list(self.win.views.keys()):
            self.win.close_tab(tid)
        self.close()

    def _fit_height(self):
        """Popup never taller than 90% of the main window; scrolls beyond that."""
        m = self.outer.contentsMargins()
        pad = m.top() + m.bottom() + self.outer.spacing() + 58
        want = self.host.sizeHint().height() + pad
        cap = int(self.win.height() * 0.8)
        cols = self.COLS
        self.scroll.setFixedWidth(cols * TILE + (cols - 1) * 12 + 22 + 18)
        self.scroll.setFixedHeight(max(TILE, min(want, cap) - pad))
        self.adjustSize()

    def rebuild(self):
        while self.grid.count():
            it = self.grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        w, tiles = self.win, []
        cur = w.tabbar.currentIndex()
        grouped = {}
        ungrouped = []
        for i in range(w.tabbar.count()):
            view = w.view_at(i)
            if view is None:
                continue
            name = getattr(view, "tab_group", "")
            (grouped.setdefault(name, []) if name else ungrouped).append((i, view))

        def make_tile(i, view):
            tile = TabTile(w, view, i == cur)
            tile.clicked.connect(lambda i=i: self._pick(i))
            tile.close_btn.clicked.connect(bind(self._close, view.tab_id))
            tile.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            tile.customContextMenuRequested.connect(
                lambda pos, t=tile, v=view: self._group_menu(v, t.mapToGlobal(pos)))
            tiles.append(tile)
            return tile

        row = 0
        for group in sorted(grouped):
            members = grouped[group]
            color = w.get_tab_group_color(group)
            header = QPushButton(
                f"{'▸' if w.tab_groups.get(group, {}).get('collapsed') else '▾'}"
                f"  {group}  ·  {len(members)}")
            header.setObjectName("tabGroupHeader")
            header.setStyleSheet(
                f"QPushButton#tabGroupHeader{{color:#fff;background:{color};"
                "border:0;border-radius:12px;padding:7px 12px;text-align:left;"
                "font-weight:600;}}")
            header.clicked.connect(
                lambda checked=False, name=group: self._toggle_group(name))
            self.grid.addWidget(header, row, 0, 1, self.COLS)
            row += 1
            if not w.tab_groups.get(group, {}).get("collapsed", False):
                for member_index, (i, view) in enumerate(members):
                    tile = make_tile(i, view)
                    col = member_index % self.COLS
                    self.grid.addWidget(tile, row, col)
                    if col == self.COLS - 1:
                        row += 1
                if members and len(members) % self.COLS:
                    row += 1
        ungrouped_start = row
        for member_index, (i, view) in enumerate(ungrouped):
            tile = make_tile(i, view)
            row = ungrouped_start + member_index // self.COLS
            col = member_index % self.COLS
            self.grid.addWidget(tile, row, col)
            if col == self.COLS - 1:
                row += 1
        new = Stack(radius=26, squircle=False)
        new.setFixedSize(TILE, TILE)
        nl = QVBoxLayout(new)
        plus = QLabel("＋\nNew Tab")
        plus.setAlignment(Qt.AlignmentFlag.AlignCenter)
        plus.setObjectName("newTabLabel")
        nl.addWidget(plus)
        new.clicked.connect(self._new)
        tiles.append(new)
        if ungrouped:
            last_row = ungrouped_start + (len(ungrouped) - 1) // self.COLS
            last_col = (len(ungrouped) - 1) % self.COLS
            row, col = (last_row, last_col + 1) if last_col < self.COLS - 1 \
                else (last_row + 1, 0)
        else:
            col = 0
        self.grid.addWidget(new, row, col)
        self.host.adjustSize()
        self._fit_height()
        return tiles

    def _group_menu(self, view, global_pos):
        menu = QMenu(self)
        groups = sorted({getattr(tab, "tab_group", "") for tab in self.win.views.values()
                         if getattr(tab, "tab_group", "")})
        group_menu = menu.addMenu("Move to Group")
        for group in groups:
            action = group_menu.addAction(group)
            action.setCheckable(True)
            action.setChecked(getattr(view, "tab_group", "") == group)
            action.triggered.connect(
                lambda checked=False, name=group: self._set_group(view, name))
        group_menu.addSeparator()
        group_menu.addAction("New Group…", lambda: self._new_group(view))
        if getattr(view, "tab_group", ""):
            name = view.tab_group
            colors = group_menu.addMenu("Group color")
            for label, color in GROUP_COLORS:
                action = colors.addAction(label)
                action.triggered.connect(
                    lambda checked=False, g=name, c=color: self._set_group_color(g, c))
            group_menu.addAction(
                "Expand Group" if self.win.tab_groups.get(name, {}).get("collapsed")
                else "Collapse Group",
                lambda checked=False, g=name: self._toggle_group(g),
            )
            group_menu.addAction("Remove from Group",
                                 lambda: self._set_group(view, ""))
        menu.exec(global_pos)

    def _set_group_color(self, group, color):
        self.win.set_tab_group_color(group, color)
        self.rebuild()

    def _toggle_group(self, group):
        self.win.toggle_tab_group_collapsed(group)
        self.rebuild()

    def _set_group(self, view, group):
        self.win.set_tab_group(view, group)
        QTimer.singleShot(0, self.rebuild)

    def _new_group(self, view):
        name, ok = QInputDialog.getText(self, "New Tab Group", "Group name:")
        if ok and name.strip():
            self.win.set_tab_group(view, name)
            self.rebuild()

    def _pick(self, i):
        self.win.tabbar.setCurrentIndex(i)
        self.win.show_web()
        self.close()

    def _new(self):
        self.close()
        self.win.new_tab()

    def _close(self, tab_id):
        self.win.close_tab(tab_id)
        if not self.win.views:
            self.close()
            return
        tiles = self.rebuild()
        self.adjustSize()
        stagger(tiles, step=10, dy=6, ms=220)

    def show_below(self, button):
        tiles = self.rebuild()
        self.popup_at(button.mapToGlobal(button.rect().bottomLeft()) + QPointF(0, 8).toPoint())
        stagger(tiles, step=22, dy=14, ms=380)


# ======================================================================
# Unified profile + menu panel
# ======================================================================
class ProfileMenu(PopupBase):
    WIDTH = 350

    def __init__(self, win, groups):
        super().__init__(win, radius=30)
        self.setFixedWidth(self.WIDTH)
        self.groups = groups
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = QWidget()
        self.col = QVBoxLayout(host)
        self.col.setContentsMargins(0, 0, 4, 0)
        self.col.setSpacing(10)
        sc.setWidget(host)
        self.outer.addWidget(sc)
        self.sc, self.host = sc, host
        self.stacks = []
        self._build()

    def _group_stack(self):
        s = Stack(radius=24, clickable=False)
        v = QVBoxLayout(s)
        v.setContentsMargins(8, 8, 8, 8)
        v.setSpacing(2)
        self.stacks.append(s)
        self.col.addWidget(s)
        return v

    def _item(self, lay, text, fn, shortcut="", icon=None):
        r = Stack(radius=14)
        h = QHBoxLayout(r)
        h.setContentsMargins(12, 7, 12, 7)
        if icon is not None:
            h.addWidget(icon)
        h.addWidget(QLabel(text), 1)
        if shortcut:
            k = QLabel(shortcut)
            k.setObjectName("meta")
            h.addWidget(k)
        r.clicked.connect(lambda: (self.close(), fn()))
        lay.addWidget(r)
        return r

    def _build(self):
        w = self.win
        prof = w.current_profile_info()
        # --- Stack 1: profile -------------------------------------------
        v = self._group_stack()
        head = QHBoxLayout()
        head.setContentsMargins(8, 6, 8, 6)
        av = QLabel()
        av.setPixmap(avatar_pixmap(prof["name"], prof["color"], 48))
        head.addWidget(av)
        nv = QVBoxLayout()
        nv.setSpacing(0)
        n = QLabel(prof["name"] + (" · Incognito" if w.private else ""))
        n.setStyleSheet("font-size:15px;font-weight:700;")
        nv.addWidget(n)
        m = QLabel("Active profile")
        m.setObjectName("meta")
        nv.addWidget(m)
        head.addLayout(nv, 1)
        v.addLayout(head)
        self._item(v, "◉  User & Account", w.show_user_app)
        from . import profiles as pf
        for p in pf.book().items():
            if p["id"] == w.profile_id and not w.private:
                continue
            ic = QLabel()
            ic.setPixmap(avatar_pixmap(p["name"], p["color"], 26))
            self._item(v, "Switch to " + p["name"], lambda pid=p["id"]: w.switch_profile(pid),
                       icon=ic)
        self._item(v, "＋  Add Profile…", w.add_profile)
        self._item(v, "⚙  Manage Profiles…", w.manage_profiles)
        if not w.private:
            from . import workspaces
            workspace_lay = self._group_stack()
            workspace = workspaces.find(getattr(w, "workspace_id", None))
            workspace_title = QLabel(
                "Workspace · " + (workspace["name"] if workspace else "None active"))
            workspace_title.setObjectName("profileWorkspaceTitle")
            workspace_title.setAlignment(Qt.AlignmentFlag.AlignVCenter
                                         | Qt.AlignmentFlag.AlignLeft)
            workspace_title.setContentsMargins(12, 0, 12, 0)
            workspace_title.setFixedHeight(38)
            workspace_lay.addWidget(workspace_title)
            self._item(workspace_lay, "Save Current as Workspace…",
                       w.save_workspace)
            self._item(workspace_lay, "Switch or Manage Workspaces…",
                       w.manage_workspaces)
        # --- following stacks: every existing menu item -----------------
        for group in self.groups:
            lay = self._group_stack()
            for key in group:
                act = w.acts.get(key)
                if act is None:
                    continue
                sc = act.shortcut().toString(QKeySequence.SequenceFormat.NativeText) \
                    if not act.shortcut().isEmpty() else ""
                self._item(lay, act.text().replace("&", ""), act.trigger, sc)

    def show_below(self, button):
        self.sc.setFixedHeight(min(self.host.sizeHint().height() + 4,
                                   max(320, self.win.height() - 140)))
        self.popup_at(button.mapToGlobal(button.rect().bottomLeft()) + QPointF(0, 8).toPoint())
        stagger(self.stacks[:6], step=45, dy=18, ms=420)


# ======================================================================
# Download button with live animation
# ======================================================================
class DownloadButton(QToolButton):

    def __init__(self):
        super().__init__()
        self.setObjectName("navButton")
        self.setText("⬇")
        self.active, self.frac, self._t, self._burst = False, -1.0, 0.0, 0.0
        self.badge = False                  # green check until the user looks
        self.clicked.connect(self.clear_badge)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def set_state(self, active, frac=-1.0):
        self.frac = frac
        if active != self.active:
            self.active = active
            self.setText("" if active else "⬇")
            if active:
                self._timer.start()
            elif self._burst == 0:
                self._timer.stop()
        self.update()

    def clear_badge(self):
        self.badge = False
        self.update()

    def celebrate(self):
        self.badge = True
        self.setToolTip("Download finished")
        self._burst = 0.001
        self._timer.start()
        self.setText("")
        animate_value(self, 0, 1, self._set_burst, 1100, elastic())

    def _set_burst(self, v):
        self._burst = v
        if v >= 0.999:
            self._burst = 0.0
            if not self.active:
                self.setText("⬇")
                self._timer.stop()
        self.update()

    def _tick(self):
        self._t += 0.016
        self.update()

    def paintEvent(self, e):
        super().paintEvent(e)
        if not self.active and self._burst == 0 and not self.badge:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        c = r.center()
        acc = _c("accent")
        if self.active:
            # soft pulsing halo so activity is obvious at a glance
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_c("accent"))
            p.drawEllipse(c, r.width() / 2 - 1, r.height() / 2 - 1)
            ring = r.adjusted(5, 5, -5, -5)
            p.setPen(QPen(_c("border"), 2))
            p.drawEllipse(ring)
            p.setPen(QPen(acc, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            if self.frac >= 0:
                p.drawArc(ring, 90 * 16, int(-360 * 16 * min(self.frac, 1.0)))
            else:
                p.drawArc(ring, int(-self._t * 300 * 16) % (360 * 16), 100 * 16)
            bob = math.sin(self._t * 7) * 2.4
            p.setPen(QPen(_c("text"), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            p.drawLine(QPointF(c.x(), c.y() - 6 + bob), QPointF(c.x(), c.y() + 5 + bob))
            p.drawLine(QPointF(c.x() - 4.5, c.y() + 1 + bob), QPointF(c.x(), c.y() + 5.5 + bob))
            p.drawLine(QPointF(c.x() + 4.5, c.y() + 1 + bob), QPointF(c.x(), c.y() + 5.5 + bob))
        if self._burst > 0:
            s = 0.4 + 0.8 * min(self._burst, 1.2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_c("ok"))
            rad = 13 * s
            p.drawEllipse(c, rad, rad)
            p.setPen(QPen(QColor("#ffffff"), 2.4, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(QPointF(c.x() - 5 * s, c.y()), QPointF(c.x() - 1.5 * s, c.y() + 4 * s))
            p.drawLine(QPointF(c.x() - 1.5 * s, c.y() + 4 * s), QPointF(c.x() + 5.5 * s, c.y() - 4 * s))
        if self.badge and self._burst == 0:
            # persistent green check badge until the Downloads panel is opened
            bc = QPointF(r.right() - 9, r.top() + 9)
            p.setPen(QPen(_c("panel"), 1.6))
            p.setBrush(_c("ok"))
            p.drawEllipse(bc, 7, 7)
            p.setPen(QPen(QColor("#ffffff"), 1.8, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(QPointF(bc.x() - 3, bc.y()), QPointF(bc.x() - 1, bc.y() + 2.4))
            p.drawLine(QPointF(bc.x() - 1, bc.y() + 2.4), QPointF(bc.x() + 3.2, bc.y() - 2.4))
