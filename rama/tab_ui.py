"""Dialogs for finding open tabs and restoring recently closed tabs."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget, QMenu, QInputDialog, QToolButton,
)

from . import state
from .squircle import SquircleFrame

GROUP_COLORS = (
    ("Blue", "#4f7cff"), ("Purple", "#9b6bdf"), ("Pink", "#d9578c"),
    ("Red", "#d94f4f"), ("Orange", "#d98232"), ("Yellow", "#b28a1c"),
    ("Green", "#3b9b68"), ("Teal", "#279b9b"),
)
TAB_ROLE = Qt.ItemDataRole.UserRole
GROUP_ROLE = Qt.ItemDataRole.UserRole + 1


class VerticalTabsPanel(SquircleFrame):
    """Optional vertical tab list grouped by pin state and saved tab groups."""

    def __init__(self, win):
        super().__init__("panel", radius=28, parent=win)
        self.win = win
        self._collapse_all = None
        self.setObjectName("verticalTabsPanel")
        self.setMinimumWidth(266)
        self.setMaximumWidth(392)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)
        heading_layout = QHBoxLayout()
        heading_layout.setContentsMargins(2, 0, 2, 0)
        heading_layout.setSpacing(8)
        title = QLabel("Tabs")
        title.setObjectName("verticalTabsTitle")
        heading_layout.addWidget(title, 1)
        self.expand_all = QToolButton()
        self.expand_all.setObjectName("verticalTabsExpandAll")
        self.expand_all.setText("▾")
        self.expand_all.setToolTip("Collapse all tabs")
        self.expand_all.setAccessibleName("Expand or collapse all tabs")
        self.expand_all.clicked.connect(self._toggle_all_tabs)
        heading_layout.addWidget(self.expand_all, 0, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(heading_layout)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter tabs…")
        self.search.setClearButtonEnabled(True)
        self.search.setObjectName("verticalTabsSearch")
        self.search.textChanged.connect(self.rebuild)
        layout.addWidget(self.search)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(14)
        self.tree.setObjectName("verticalTabsList")
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.itemActivated.connect(self._activate)
        self.tree.itemClicked.connect(self._activate)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        layout.addWidget(self.tree, 1)

    def _toggle_all_tabs(self):
        sections = [self.tree.topLevelItem(i)
                    for i in range(self.tree.topLevelItemCount())
                    if self.tree.topLevelItem(i).childCount() > 0]
        if not sections:
            return
        collapse = any(item.isExpanded() for item in sections)
        self._collapse_all = collapse
        self.rebuild()

    def rebuild(self, *_):
        query = self.search.text().strip().casefold()
        self.tree.clear()
        sections = []

        def section(name, group=None, color=None):
            item = QTreeWidgetItem([name])
            if group:
                item.setData(0, GROUP_ROLE, group)
            if color:
                item.setForeground(0, QBrush(QColor(color)))
            self.tree.addTopLevelItem(item)
            if query and self._collapse_all is None:
                expanded = True
            elif self._collapse_all is not None:
                expanded = not self._collapse_all
            else:
                expanded = not bool(
                    group and self.win.tab_groups.get(group, {}).get("collapsed"))
            item.setExpanded(expanded)
            sections.append(item)
            return item

        pinned_section = section("Pinned")
        group_sections = {}
        for index in range(self.win.tabbar.count()):
            view = self.win.view_at(index)
            if view is None:
                continue
            title = view.title_text or self.win.tabbar.tabText(index)
            url = self.win.view_url(view)
            group = getattr(view, "tab_group", "")
            if query and query not in " ".join((title, url, group)).casefold():
                continue
            if view.pinned:
                parent = pinned_section
            elif group:
                if group not in group_sections:
                    color = self.win.get_tab_group_color(group)
                    group_sections[group] = section(group, group, color)
                parent = group_sections[group]
            else:
                parent = None
            child = QTreeWidgetItem([title])
            child.setData(0, TAB_ROLE, view.tab_id)
            child.setToolTip(0, url)
            if view.tab_id == getattr(self.win.current_view(), "tab_id", None):
                child.setSelected(True)
            if parent is None:
                self.tree.addTopLevelItem(child)
            else:
                parent.addChild(child)
        for section_item in sections:
            if section_item.childCount() == 0:
                index = self.tree.indexOfTopLevelItem(section_item)
                self.tree.takeTopLevelItem(index)
        if query:
            self.tree.expandToDepth(0)
        sections = [self.tree.topLevelItem(i)
                    for i in range(self.tree.topLevelItemCount())
                    if self.tree.topLevelItem(i).childCount() > 0]
        all_collapsed = bool(sections) and all(
            not item.isExpanded() for item in sections)
        self.expand_all.setText("▸" if all_collapsed else "▾")
        self.expand_all.setToolTip(
            "Expand all tabs" if all_collapsed else "Collapse all tabs")

    def _activate(self, item, *_):
        tab_id = item.data(0, TAB_ROLE)
        if tab_id is None:
            self._collapse_all = None
            item.setExpanded(not item.isExpanded())
            group = item.data(0, GROUP_ROLE)
            if group:
                self.win.toggle_tab_group_collapsed(group)
            return
        for index in range(self.win.tabbar.count()):
            if self.win.tabbar.tabData(index) == tab_id:
                self.win.tabbar.setCurrentIndex(index)
                self.win.show_web()
                return

    def _context_menu(self, pos):
        item = self.tree.itemAt(pos)
        if item is None:
            return
        group = item.data(0, GROUP_ROLE)
        menu = QMenu(self)
        if group:
            menu.addAction(
                "Expand Group" if self.win.tab_groups.get(group, {}).get("collapsed")
                else "Collapse Group",
                lambda: self.win.toggle_tab_group_collapsed(group))
            colors = menu.addMenu("Group color")
            for label, color in GROUP_COLORS:
                colors.addAction(label, lambda checked=False, g=group, c=color:
                                 self.win.set_tab_group_color(g, c))
        else:
            tab_id = item.data(0, TAB_ROLE)
            view = self.win.views.get(tab_id) if tab_id is not None else None
            if view is None:
                return
            menu.addAction("Unpin Tab" if view.pinned else "Pin Tab",
                           lambda: self.win.toggle_pin(view))
            groups = sorted({tab.tab_group for tab in self.win.views.values()
                             if getattr(tab, "tab_group", "")})
            move = menu.addMenu("Move to Group")
            for name in groups:
                move.addAction(name, lambda checked=False, v=view, g=name:
                               self.win.set_tab_group(v, g))
            move.addAction("New Group…", lambda: self.win.create_tab_group(view))
            if view.tab_group:
                menu.addAction("Remove from Group",
                               lambda: self.win.set_tab_group(view, ""))
            menu.addAction("Close Tab", lambda: self.win.close_tab(view.tab_id))
        menu.exec(self.tree.viewport().mapToGlobal(pos))


class _TabListDialog(QDialog):
    def __init__(self, win, title, rows, activate, empty_text):
        super().__init__(win)
        self.setWindowTitle(title)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.resize(620, 480)
        self._rows = rows
        self._activate = activate

        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setObjectName("tabSearch")
        self.search.setPlaceholderText("Search by title, address, or group…")
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)

        self.list = QListWidget()
        self.list.setObjectName("tabSearchResults")
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.itemActivated.connect(self._open_selected)
        layout.addWidget(self.list, 1)

        self.empty = QLabel(empty_text)
        self.empty.setObjectName("meta")
        layout.addWidget(self.empty)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close = QPushButton("Close")
        close.setObjectName("tabUtilityButton")
        close.clicked.connect(self.reject)
        buttons.addWidget(close)
        open_button = QPushButton("Open")
        open_button.setObjectName("tabUtilityButton")
        open_button.setDefault(True)
        open_button.clicked.connect(self._open_selected)
        buttons.addWidget(open_button)
        layout.addLayout(buttons)
        self._filter()

    def _filter(self, *_):
        query = self.search.text().strip().casefold()
        self.list.setDragEnabled(not bool(query))
        self.list.clear()
        for label, searchable, value in self._rows:
            if query and query not in searchable.casefold():
                continue
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, value)
            self.list.addItem(item)
        has_rows = self.list.count() > 0
        self.empty.setVisible(not has_rows)
        if has_rows:
            self.list.setCurrentRow(0)

    def _open_selected(self, *_):
        item = self.list.currentItem()
        if item is not None:
            self._activate(item.data(Qt.ItemDataRole.UserRole))
            self.accept()


class OpenTabsDialog(_TabListDialog):
    def __init__(self, win):
        self.win = win
        rows = []
        for i in range(win.tabbar.count()):
            view = win.view_at(i)
            if view is None:
                continue
            title = view.title_text or win.tabbar.tabText(i)
            url = win.view_url(view)
            group = getattr(view, "tab_group", "")
            details = [url]
            if group:
                details.append(f"Group: {group}")
            if view.pinned:
                details.append("Pinned")
            label = f"{title} — {' · '.join(details)}"
            rows.append((label, " ".join((title, url, group)), view.tab_id))

        def activate(tab_id):
            i = next((idx for idx in range(win.tabbar.count())
                      if win.tabbar.tabData(idx) == tab_id), -1)
            if i >= 0:
                win.tabbar.setCurrentIndex(i)
                win.show_web()

        super().__init__(win, "Search Open Tabs", rows, activate,
                         "No open tabs match your search.")
        hint = QLabel("Drag rows to reorder tabs. Clear the search to reorder the full list.")
        hint.setObjectName("tabDialogHint")
        self.layout().insertWidget(1, hint)
        self.list.model().rowsMoved.connect(self._apply_order)

    def _apply_order(self, *_):
        if self.search.text().strip():
            return
        tab_ids = [self.list.item(i).data(Qt.ItemDataRole.UserRole)
                   for i in range(self.list.count())]
        rows = {row[2]: row for row in self._rows}
        self._rows = [rows[tab_id] for tab_id in tab_ids if tab_id in rows]
        self.win.reorder_tabs(tab_ids)


class RecentlyClosedDialog(_TabListDialog):
    def __init__(self, win):
        rows = []
        closed_tabs = list(state.CLOSED_TABS)
        for reverse_index, entry in enumerate(reversed(closed_tabs)):
            url, title = entry[:2]
            label = f"{title or url} — {url}"
            closed_index = len(closed_tabs) - 1 - reverse_index
            rows.append((label, f"{title} {url}", closed_index))

        super().__init__(
            win, "Recently Closed Tabs", rows, win.reopen_closed_at,
            "No recently closed tabs.",
        )
        self.clear_button = QPushButton("Clear History")
        self.clear_button.setObjectName("dlBtnDanger")
        self.clear_button.setEnabled(bool(state.CLOSED_TABS))
        buttons = self.layout().itemAt(self.layout().count() - 1).layout()
        buttons.insertWidget(0, self.clear_button)
        self.clear_button.clicked.connect(self._clear_history)

    def _clear_history(self):
        from . import recent_tabs
        recent_tabs.clear()
        self._rows.clear()
        self._filter()
        self.clear_button.setEnabled(False)
