"""Dark / Light / System / Classic themes."""
from string import Template

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

from . import state

PALETTES = {
    "light": dict(
        bg="#f6f7f9", btn="#eaedf1", btn_hover="#e1e6ec", btn_on="#d2dae4",
        border="#c7cdd5", text="#252a30", dim="#5e6772", pill="#ffffff",
        pill_focus="#ffffff", panel="#f0f2f5", field="#ffffff",
        field_border="#b9c1cb", sel="#c6daf9", tab="#e6e9ee",
        tab_sel="#ffffff", menu="#ffffff", menu_sel="#dce5f2",
        card="#ffffff", accent="#245fe5", danger="#b42318", ok="#247a45"),
    "dark": dict(
        bg="#1b1e22", btn="#353b43", btn_hover="#424950", btn_on="#505962",
        border="#5c646e", text="#f2f4f7", dim="#c0c6ce", pill="#30363d",
        pill_focus="#373e46", panel="#242a30", field="#2b3138",
        field_border="#606a74", sel="#355780", tab="#30363d",
        tab_sel="#454c55", menu="#2c3239", menu_sel="#48525d",
        card="#323941", accent="#4285f4", danger="#ff8178", ok="#74d68b"),
    "classic": dict(
        bg="#777777", btn="#626262", btn_hover="#505050", btn_on="#3f3f3f",
        border="#858585", text="#ffffff", dim="#d0d0d0", pill="#606060",
        pill_focus="#535353", panel="#3a3a3a", field="#2c2c2c",
        field_border="#555555", sel="#5a5a5a", tab="#626262",
        tab_sel="#3f3f3f", menu="#343434", menu_sel="#555555",
        card="#4a4a4a", accent="#8ab4f8", danger="#ff8a80", ok="#7bd88f"),
}

QSS = """
QMainWindow, QWidget#central { background: $bg_fill; }
QToolBar#RamaToolbar { background: $toolbar_fill; border: none; padding: 0px; spacing: 6px; }
QFrame#navigationOverflowDivider { color: $border; background: $border; max-width: 1px; }
QToolButton#navigationOverflowButton {
    color: $text; background-color: $button_surface; border: 1px solid $border;
    border-radius: 15px; font-size: 15px; font-weight: 700;
}
QToolButton#navigationOverflowButton:hover { background-color: $button_hover_surface; }
QStatusBar { background: $bg_fill; color: $dim; }
QStatusBar::item { border: none; }
QToolTip { background: $menu; color: $text; border: 1px solid $border; }

QToolButton#navButton {
    color: $text; background-color: $button_surface; border: 1px solid $border;
    border-radius: 15px; font-size: 12px;
}
QToolButton#navButton:hover { background-color: $button_hover_surface; }
QToolButton#navButton:disabled { color: $dim; }
QToolButton#navButton:checked { background-color: $button_hover_surface; border: 1px solid $button_accent; }
QToolButton#navButton::menu-indicator { image: none; width: 0px; }
QToolButton#recentButton {
    color: $text; background-color: $button_surface; border: 1px solid $border;
    border-radius: 15px; padding: 0px 14px; font-size: 12px;
}
QToolButton#recentButton:hover { background-color: $button_hover_surface; }
QToolButton#recentButton::menu-indicator { image: none; width: 0px; }
QLineEdit#addressPill {
    color: $text; background-color: $pill; border: 1px solid $border;
    border-radius: 15px; padding: 0px 12px; font-size: 12px;
    selection-background-color: $sel;
}
QLineEdit#addressPill:focus { background-color: $pill_focus; border: 1px solid $accent; }
QWidget#addressSuggestions {
    background: $panel_fill; border: 1px solid $border;
}
QPushButton#addressShowHistory {
    color: $text; background: $button_surface; border: 1px solid $border;
    border-radius: 17px; padding: 8px 14px; font-size: 11px;
    font-weight: 600;
}
QPushButton#addressShowHistory:hover {
    background: $button_hover_surface; border-color: $button_accent;
}
QScrollArea#addressSuggestionScroll {
    background: $panel_fill; border: none;
}
QLabel#addressSuggestionTitle {
    color: $text; background: $panel_fill; border: none;
    font-size: 12px; font-weight: 600;
}
QLabel#addressSuggestionDetail {
    color: $dim; background: $panel_fill; border: none;
    font-size: 10px;
}
QLabel#addressSuggestionEmpty {
    color: $dim; background: $panel_fill; border: none;
    padding: 14px; font-size: 11px;
}
QListWidget#historyList {
    background: $card; border: 1px solid $border; border-radius: 18px;
}
QListWidget#historyList::item { padding: 8px 10px; }
QToolButton#privateButton {
    color: $button_accent; background-color: $button_surface; border: 1.5px solid $button_accent;
    border-radius: 15px; font-size: 16px; font-weight: 800; padding: 0px;
}
QToolButton#privateButton:hover { background-color: $button_hover_surface; }
QToolButton#privateButton:checked { background-color: $button_accent_fill; color: $button_accent_text; }
QToolButton#tabsButton {
    color: $text; background: $toolbar_fill; border: none;
    border-radius: 13px; padding: 0px 12px; font-size: 12px; font-weight: 600;
}
QToolButton#tabsButton:hover { background-color: $button_hover_surface; }
QToolButton#tabsButton::menu-indicator { image: none; width: 0px; }
QFrame#tabsControl {
    background-color: $pill; border: 1px solid $border; border-radius: 15px;
}
QToolButton#newTabButton {
    color: $text; background: $toolbar_fill; border: none;
    border-radius: 13px; font-size: 17px; font-weight: 500;
}
QToolButton#newTabButton:hover { background-color: $button_hover_surface; }
QToolButton#privacyButton {
    color: $text; background-color: $button_surface; border: 1px solid $border;
    border-radius: 15px; font-size: 15px;
}
QToolButton#privacyButton:hover { background-color: $button_hover_surface; }
QToolButton#privacyButton:disabled { color: $dim; }
QToolButton#profileButton { background: $toolbar_fill; border: none; border-radius: 20px; }
QLabel#privateTag {
    color: #ffffff; background: #6b4fd3; border-radius: 12px; padding: 4px 10px;
    font-size: 11px;
}

QTabBar#tabs { background: $toolbar_fill; }
QTabBar#tabs::tab {
    color: $dim; background: $tab; padding: 6px 8px 6px 12px;
    border-radius: 10px; margin: 3px 3px 3px 0px;
    min-width: 90px; max-width: 190px;
}
QTabBar#tabs::tab:selected { background: $tab_sel; color: $text; }
QTabBar#tabs::tab:hover:!selected { background: $btn_hover; }
QToolButton#tabClose {
    border: none; background: $tab; color: $dim; font-size: 10px;
    border-radius: 9px;
}
QToolButton#tabClose:hover { background: $btn_on; color: $text; }
QToolButton#tabPlus {
    color: $text; background: $button_surface; border: 1px solid $border; border-radius: 13px;
}
QToolButton#tabPlus:hover { background: $button_hover_surface; }
QLabel#pipMessage, QLabel#tabTileTitle, QLabel#newTabLabel {
    font-weight: 600;
}
QLabel#pipMessage { font-size: 16px; }
QLabel#tabGroupBadge {
    color: $accent; background: $btn_hover; border-radius: 8px;
    padding: 2px 6px; font-size: 10px;
}
QLabel#tabDialogHint { color: $dim; font-size: 11px; }
QPushButton#tabUtilityButton {
    color: $text; background: $button_surface; border: 1px solid $border;
    padding: 7px 10px; border-radius: 14px; font-size: 11px;
}
QPushButton#tabUtilityButton:hover, QPushButton#tabUtilityDanger:hover {
    background: $button_hover_surface; color: $text;
}
QFrame#tabActionsPill { background: $card; border: 1px solid $border; border-radius: 24px; }
QWidget#verticalTabsPanel { background: $panel; border: none; }
QLabel#verticalTabsTitle { font-size: 13px; font-weight: 700; }
QLineEdit#verticalTabsSearch { border-radius: 16px; }
QTreeWidget#verticalTabsList {
    background: $panel; border: none; padding: 2px;
}
QTreeWidget#verticalTabsList::item {
    color: $text; background: $button_surface; border: 1px solid $border;
    padding: 9px 12px; margin: 4px 2px; border-radius: 14px;
}
QTreeWidget#verticalTabsList::item:selected {
    color: $text; background: $btn_on; border-color: $button_accent;
}
QTreeWidget#verticalTabsList::item:hover:!selected {
    background: $button_hover_surface;
}
QToolButton#verticalTabsExpandAll {
    color: $text; background: $button_surface; border: 1px solid $border;
    border-radius: 13px; min-width: 30px; max-width: 30px;
    min-height: 28px; max-height: 28px; font-size: 14px;
}
QToolButton#verticalTabsExpandAll:hover { background: $button_hover_surface; }
QWidget#navigationAppsSurface { background: $card; border: none; }
QLabel#navigationAppsTitle { font-size: 15px; font-weight: 700; }
QFrame#navigationAppsSurface {
    background: $card; border: 1px solid $border; border-radius: 16px;
}
QScrollArea#navigationAppsList { background: $card; border: none; }
QFrame#navigationAppRow {
    background: $card; border: 1px solid $border; border-radius: 20px;
}
QFrame#navigationAppRow:hover { border-color: $button_accent; }
QPushButton#navigationAppPill {
    color: $text; background: $button_surface; border: 1px solid $border;
    border-radius: 17px; padding: 9px 16px; font-size: 12px;
    font-weight: 600; text-align: left;
}
QPushButton#navigationAppPill:hover {
    color: $text; background: $button_hover_surface; border-color: $button_accent;
}
QPushButton#navigationManageButton {
    color: $text; background: $button_surface; border: 1px solid $border;
    border-radius: 14px; padding: 9px 14px; font-size: 12px;
    font-weight: 600; text-align: center;
}
QPushButton#navigationManageButton:hover,
QPushButton#navigationManageBack:hover {
    background: $button_hover_surface; border-color: $button_accent;
}
QPushButton#navigationManageBack {
    color: $text; background: $button_surface; border: 1px solid $border;
    border-radius: 12px; padding: 6px 10px; font-size: 11px;
}
QLabel#navigationManageSection {
    color: $dim; font-size: 11px; font-weight: 700;
    padding: 5px 2px 2px;
}
QCheckBox#navigationManageToggle {
    color: $text; background: $button_surface; border: 1px solid $border;
    border-radius: 12px; spacing: 10px; padding: 8px 12px;
}
QCheckBox#navigationManageToggle:hover {
    background: $button_hover_surface; border-color: $button_accent;
}
QCheckBox#navigationAppVisibility {
    color: $dim; background: $button_surface; border: 1px solid $border;
    spacing: 6px; font-size: 10px;
}
QCheckBox#navigationAppVisibility::indicator { width: 16px; height: 16px; }
QPushButton#tabUtilityDanger { color: $danger; background: $button_surface; border: 1px solid $border; padding: 7px 10px; border-radius: 14px; font-size: 11px; }
QProgressBar { background: $btn; border: none; min-height: 3px; max-height: 3px; }
QProgressBar::chunk { background: $accent; border-radius: 1px; }

QFrame#findBar { background: $panel; border-radius: 12px; }
QWidget#panel { background: $panel_fill; border-radius: 11px; }
QWidget#systemMetricCard { background: $card_acc; border: 1px solid $border; border-radius: 18px; }
QLabel#systemMetricValue { font-size: 17px; font-weight: 700; }
QLabel { color: $text; }
QLabel#panelTitle { font-size: 20px; font-weight: 600; }
QLabel#sectionTitle { font-size: 13px; font-weight: 600; color: $dim; padding-top: 6px; }
QLabel#meta { color: $dim; font-size: 11px; }
QCheckBox { color: $text; }
QLineEdit, QSpinBox, QComboBox, QTextEdit, QListWidget, QTableWidget, QDateEdit {
    color: $text; background-color: $field; border: 1px solid $field_border;
    border-radius: 15px; padding: 8px 12px; selection-background-color: $sel;
}
QListWidget::item { padding: 6px; border-radius: 6px; }
QListWidget::item:selected { background: $sel; color: $text; }
QComboBox QAbstractItemView, QListView {
    color: $text; background: $field; selection-background-color: $sel;
}
QHeaderView::section { background-color: $btn; color: $text; border: none; padding: 4px; }
QPushButton {
    color: $text; background-color: $button_surface; border: 1px solid $border;
    border-radius: 17px; padding: 8px 18px;
}
QPushButton:hover { background-color: $button_hover_surface; }
QToolButton, QPushButton, QLineEdit, QComboBox, QCheckBox, QFrame, QListWidget::item { outline: none; }
QToolButton:focus, QPushButton:focus, QLineEdit:focus, QSpinBox:focus,
QComboBox:focus, QTextEdit:focus, QListWidget:focus, QTableWidget:focus,
QDateEdit:focus { border: 1px solid $accent; }
QCheckBox:focus { background: $button_hover_surface; }
QTabBar::tab:focus, QTabWidget QTabBar::tab:focus {
    border: 1px solid $accent;
}
QToolButton { border-radius: 16px; }
QComboBox { border-radius: 16px; min-height: 28px; }
QDateEdit { border-radius: 16px; min-height: 28px; }
QMenu { border-radius: 20px; }
QMenu::item { border-radius: 13px; padding: 9px 24px; }
QPushButton:disabled { color: $dim; }
QWidget#panel QPushButton#mini { padding: 2px 12px; font-size: 11px; border-radius: 11px; }
QWidget#panel QPushButton#danger { color: $danger; }
QTabWidget::pane { border: none; }
QWidget#panel QTabBar::tab {
    color: $dim; background: $tab; padding: 7px 16px; border-radius: 12px;
    margin: 2px 4px 6px 0px;
}
QWidget#panel QTabBar::tab:selected { background: $tab_sel; color: $text; }
QFrame#card { background: $card; border: 1px solid $border; border-radius: 22px; }
QFrame#card QLabel { background: $card; }
QFrame#tile { background: $card; border: 1px solid $border; border-radius: 24px; }
QFrame#tile QLabel { background: $card; }
QFrame#tile:hover { border: 1px solid $accent; }
QFrame#profileCard { background: $card_acc; border: 1px solid $border; border-radius: 18px; }
QFrame#profileCard QLabel { background: $card_acc; }
QFrame#sideBar { background: $side_acc; border-radius: 20px; }
QFrame#catCard { background: $card_acc; border: 1px solid $border; border-radius: 22px; }
QFrame#catCard QLabel { background: $card_acc; }
QFrame#catCard[active="true"] { border: 1px solid $accent; }
QPushButton#taskBtn, QPushButton#taskBtnDanger { padding: 9px 20px; min-height: 18px; border-radius: 18px; font-size: 12px; }
QPushButton#taskBtnDanger { color: $danger; }
QLineEdit#pillSearch { border-radius: 16px; padding: 4px 14px; }
QToolButton#fmtBtn { color: $text; background: $button_surface; border: 1px solid $border; border-radius: 12px; padding: 3px 9px; min-width: 18px; }
QToolButton#fmtBtn:hover { background: $btn_hover; border: 1px solid $border; }
QToolButton#fmtBtn::menu-indicator { image: none; width: 0px; }
QFrame#fmtBar { background: $card; border: 1px solid $border; border-radius: 16px; }
QFrame#fmtBar QComboBox { border-radius: 12px; padding: 2px 10px; }
QFrame#taskRow { background: $card; border: 1px solid $border; border-radius: 20px; min-height: 66px; }
QFrame#taskRow:hover { border: 1px solid $accent; }
QFrame#notesHeader, QFrame#clipboardHeader, QFrame#taskComposer { background: $card; border: 1px solid $border; border-radius: 24px; }
QFrame#reminderToolbarPill {
    background: $card; border: 1px solid $border; border-radius: 22px;
}
QPushButton#reminderToolbarButton {
    color: $text; background: $button_surface; border: 1px solid $border;
    border-radius: 14px; padding: 0px 14px; font-size: 11px; font-weight: 600;
}
QPushButton#reminderToolbarButton:hover {
    background: $button_hover_surface; border-color: $button_accent;
}
QToolButton#reminderDuePicker {
    color: $text; background: $button_surface; border: 1px solid $border;
    border-radius: 14px; padding: 0px 12px;
    font-size: 11px; font-weight: 600;
}
QToolButton#reminderDuePicker:hover {
    background: $button_hover_surface; border-color: $button_accent;
}
QCheckBox#reminderPriorityToggle {
    color: $dim; background: $button_surface; border: 1px solid $border;
    border-radius: 14px; spacing: 0px; padding: 0px 11px;
    font-size: 11px; font-weight: 700;
}
QCheckBox#reminderPriorityToggle:hover { background: $button_hover_surface; }
QCheckBox#reminderPriorityToggle::indicator { width: 0px; height: 0px; }
QCheckBox#reminderPriorityToggle:checked {
    color: $text; background: $btn_on; border-color: $button_accent;
}
QFrame#reminderListCard { background: $card; border: 1px solid $border; border-radius: 18px; }
QFrame#reminderListCard QLineEdit#taskEntry { min-width: 0px; }
QLabel#reminderColumnTitle { font-size: 14px; font-weight: 700; }
QLabel#reminderColumnCount { color: $dim; background: $btn_hover; border-radius: 10px; padding: 3px 8px; font-size: 10px; font-weight: 600; }
QLabel#reminderColumnEmpty { color: $dim; padding: 18px 8px; }
QLabel#reminderHeading { font-size: 26px; font-weight: 700; }
QLabel#reminderSubtitle { color: $dim; font-size: 12px; }
QLabel#reminderTaskText { font-size: 14px; font-weight: 600; }
QLabel#reminderMeta { color: $dim; font-size: 11px; }
QLabel#reminderDue[overdue="true"] { color: $danger; font-weight: 700; }
QToolButton#reminderDue { color: $text; background: $button_surface; border: 1px solid $border; border-radius: 11px; padding: 4px 9px; font-size: 10px; font-weight: 600; }
QToolButton#reminderDue:hover { background: $button_hover_surface; border-color: $button_accent; }
QToolButton#reminderDue[overdue="true"] { color: $danger; }
QLabel#reminderEmptyTitle { font-size: 17px; font-weight: 700; }
QLabel#reminderEmptyText { color: $dim; }
QLabel#reminderCount { color: $text; background: $btn_hover; border-radius: 14px; padding: 6px 12px; font-size: 11px; font-weight: 600; }
QFrame#reminderSeparator { color: $border; background: $border; border: none; max-height: 1px; }
QToolButton#reminderPriority { color: $dim; background: $button_surface; border: 1px solid $border; border-radius: 12px; }
QToolButton#reminderPriority:hover { background: $button_hover_surface; }
QToolButton#reminderArchive { color: $dim; background: $button_surface; border: 1px solid $border; border-radius: 12px; }
QToolButton#reminderArchive:hover { color: $text; background: $button_hover_surface; }
QToolButton#reminderDelete { color: $dim; background: $button_surface; border: 1px solid $border; border-radius: 12px; font-size: 18px; }
QToolButton#reminderDelete:hover { color: $danger; background: $btn_hover; }
QFrame#noteListCard { background: $card; border: 1px solid $border; border-radius: 20px; }
QToolButton#noteCardMenu { color: $text; background: $button_surface; border: 1px solid $border; border-radius: 12px; min-width: 32px; max-width: 32px; min-height: 32px; max-height: 32px; font-size: 16px; font-weight: 700; padding: 0px; }
QToolButton#noteCardMenu:hover { background: $button_hover_surface; border-color: $button_accent; }
QPushButton#primarySquircle { background: $button_accent_fill; color: $button_accent_text; border: none; border-radius: 20px; padding: 10px 18px; font-weight: 700; }
QPushButton#primarySquircle:hover { background: $button_hover_surface; border: 1px solid $button_accent; color: $text; }
QLineEdit#taskEntry { min-height: 22px; padding: 8px 15px; border-radius: 16px; }
QPushButton#taskAddButton { padding: 0px 6px; border-radius: 14px; }
QFrame#reminderToolbarPill QPushButton#comboValue,
QFrame#reminderToolbarPill QPushButton#comboArrow,
QFrame#taskComposer QPushButton#comboValue,
QFrame#taskComposer QPushButton#comboArrow {
    border-radius: 14px; padding-top: 0px; padding-bottom: 0px;
    min-height: 38px; max-height: 38px;
}
QFrame#taskComposer QLineEdit#taskEntry {
    border-radius: 14px; padding-top: 0px; padding-bottom: 0px;
    min-height: 38px; max-height: 38px;
}
QLineEdit#clipboardSearch { border-radius: 18px; padding: 10px 18px; }
QToolButton#dots { min-width: 38px; min-height: 38px; max-width: 38px; max-height: 38px; border-radius: 14px; padding: 0px; }
QFrame#taskRow QLabel { background: $card; }
QFrame#settingsCard { background: $card_acc; border: 1px solid $border; border-radius: 18px; }
QFrame#settingsCard QLabel { background: $card_acc; }
QWidget#userHero { background: $toolbar_fill; border: 1px solid $border; border-radius: 26px; }
QLabel#userHeading { font-size: 24px; font-weight: 700; }
QWidget#userStatTile { background: $button_surface; border: 1px solid $border; border-radius: 18px; }
QLabel#userStatValue { font-size: 20px; font-weight: 700; }
QLabel#userStatLabel { color: $dim; font-size: 11px; }
QWidget#userProfileRow { background: $button_surface; border: 1px solid $border; border-radius: 18px; }
QLabel#userProfileName { font-size: 13px; font-weight: 600; }
QPushButton#userSecondaryButton, QPushButton#userPillButton {
    color: $text; background: $button_surface; border: 1px solid $border;
    border-radius: 15px; padding: 8px 14px; font-size: 11px; font-weight: 600;
}
QPushButton#userSecondaryButton:hover, QPushButton#userPillButton:hover {
    background: $button_hover_surface; border-color: $button_accent;
}
QPushButton#userDangerButton {
    color: $danger; background: $button_surface; border: 1px solid $border;
    border-radius: 15px; padding: 8px 12px; font-size: 11px;
}
QPushButton#userDangerButton:hover { color: $text; background: $button_hover_surface; }
QPushButton#fullResetButton {
    color: $danger; background: $button_surface; border: 1px solid $danger;
    border-radius: 15px; padding: 9px 16px; font-size: 11px; font-weight: 700;
}
QPushButton#fullResetButton:hover { color: $text; background: $danger; }
QLabel#profileWorkspaceTitle { color: $dim; font-size: 11px; font-weight: 600; }
QListWidget#sideList { background: $panel; border: none; outline: none; }
QListWidget#sideList::item { padding: 8px 10px; border-radius: 12px; margin: 1px 0px; }
QListWidget#sideList::item:selected { background: $accent; color: #ffffff; }
QListWidget#sideList::item:hover:!selected { background: $btn_hover; }
QToolButton#dots { color: $text; background: $button_surface; border: 1px solid $border; border-radius: 14px; font-size: 16px; font-weight: 700; padding: 0px 8px; }
QToolButton#dots:hover { background: $button_hover_surface; }
QToolButton#dots::menu-indicator { image: none; width: 0px; }
QScrollArea, QWidget#cardHost { background: $panel; border: none; }
QScrollArea > QWidget > QWidget { background: $panel; }
QScrollBar:vertical, QScrollBar:horizontal {
    width: 0px; height: 0px; min-width: 0px; min-height: 0px;
    max-width: 0px; max-height: 0px; border: none; background: $panel;
}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal,
QScrollBar::add-line, QScrollBar::sub-line,
QScrollBar::add-page, QScrollBar::sub-page { width: 0px; height: 0px; }
QDialog, QMessageBox, QInputDialog { background-color: $panel; }
/* ---- unified squircle dropdown (value field + arrow button) ---- */
QPushButton#comboValue { text-align: left; color: $text; background-color: $field; border: 1px solid $field_border; border-radius: 16px; padding: 6px 14px; min-height: 22px; }
QPushButton#comboValue:hover { border: 1px solid $button_accent; }
QToolButton#comboArrow { color: $text; background-color: $button_surface; border: 1px solid $border; border-radius: 16px; font-size: 15px; font-weight: 700; padding: 0px; }
QToolButton#comboArrow:hover { background-color: $button_hover_surface; border: 1px solid $button_accent; }
QFrame#comboPopup { background-color: $menu; border: 1px solid $border; border-radius: 20px; }
QListWidget#comboList::item:selected { background: $accent; color: #ffffff; }
QListWidget#comboList::item:hover:!selected { background: $btn_hover; }

/* ---- downloads: squircle buttons ---- */
QFrame#downloadsToolbarPill { background: $card; border: 1px solid $border; border-radius: 22px; }
QPushButton#dlBtn, QPushButton#dlBtnDanger { color: $text; background: $button_surface; border: 1px solid $border; border-radius: 14px; padding: 0px 16px; min-height: 38px; max-height: 38px; font-size: 12px; font-weight: 600; }
QPushButton#dlBtnDanger { color: $danger; }
QPushButton#dlBtn:hover, QPushButton#dlBtnDanger:hover { background: $button_hover_surface; border: 1px solid $button_accent; }
QLineEdit#downloadsSearch { min-height: 38px; max-height: 38px; border-radius: 14px; padding-top: 0px; padding-bottom: 0px; }
QWidget#downloadsPanel QWidget#ramaCombo QPushButton#comboValue,
QWidget#downloadsPanel QWidget#ramaCombo QToolButton#comboArrow {
    border-radius: 14px; padding-top: 0px; padding-bottom: 0px;
    min-height: 38px; max-height: 38px;
}
QToolButton#dots { min-width: 38px; min-height: 38px; max-width: 38px; max-height: 38px; border-radius: 16px; }

/* ---- settings: squircle everything ---- */
QFrame#settingsCard { border-radius: 24px; }
QSpinBox { border-radius: 16px; min-height: 22px; }
QCheckBox::indicator { width: 18px; height: 18px; border-radius: 7px; border: 1px solid $field_border; background: $field; }
QCheckBox::indicator:checked { background: $accent; border: 1px solid $accent; }
QPushButton#mini, QPushButton#danger { border-radius: 14px; padding: 5px 16px; min-height: 20px; }
QTableWidget { border-radius: 18px; }
QWidget#panel QTabBar::tab { border-radius: 16px; padding: 8px 18px; }
QToolButton#dots { border-radius: 16px; }
QMenu {
    background-color: $menu; color: $text; border: 1px solid $border;
    border-radius: 14px; padding: 6px;
}
QMenu::item { padding: 7px 24px; border-radius: 9px; }
QMenu::item:selected { background-color: $menu_sel; }
QMenu::item:disabled { color: $dim; }
QMenu::separator { height: 1px; background: $border; margin: 5px 8px; }

/* ---- clean chrome: flat, borderless, low-contrast ---- */
QToolButton#navButton, QToolButton#tabsButton, QToolButton#newTabButton,
QToolButton#privacyButton, QToolButton#privateButton,
QToolButton#recentButton, QToolButton#profileButton,
QToolButton#verticalTabsExpandAll {
    background: transparent; border: none; border-radius: 8px;
}
QToolButton#navButton:hover, QToolButton#tabsButton:hover,
QToolButton#newTabButton:hover, QToolButton#privacyButton:hover,
QToolButton#privateButton:hover, QToolButton#recentButton:hover,
QToolButton#verticalTabsExpandAll:hover { background: $button_hover_surface; }
QToolButton#navButton:checked { background: $button_hover_surface; }
QToolButton#privateButton:checked {
    background: $button_accent_fill; color: $button_accent_text;
}
QLineEdit#addressPill { border-radius: 10px; border: none; }
QLineEdit#addressPill:focus { border: 1px solid $accent; }
QFrame#tabsControl { border-radius: 10px; }
QFrame#findBar { background: transparent; border: none; border-radius: 8px; }
QFrame#findBar QLineEdit { border-radius: 8px; }
QWidget#verticalTabsPanel { background: transparent; border: none; }
QLabel#verticalTabsTitle { font-size: 12px; font-weight: 600; color: $dim; }
QLineEdit#verticalTabsSearch { border-radius: 10px; }
QTreeWidget#verticalTabsList { background: transparent; border: none; padding: 0px; }
QTreeWidget#verticalTabsList::item {
    background: transparent; border: none; border-radius: 8px;
    padding: 7px 10px; margin: 1px 0px;
}
QTreeWidget#verticalTabsList::item:selected { background: $btn_on; }
QTreeWidget#verticalTabsList::item:hover:!selected {
    background: $button_hover_surface;
}
QMenu { border-radius: 10px; }
QMenu::item { border-radius: 6px; }
"""


_applying = False


def resolve_theme_name():
    choice = state.S.value("theme", "system", type=str)
    if choice in PALETTES:
        return choice
    try:
        scheme = QGuiApplication.styleHints().colorScheme()
        return "dark" if scheme == Qt.ColorScheme.Dark else "light"
    except Exception:
        lightness = QApplication.palette().window().color().lightness()
        return "dark" if lightness < 128 else "light"


def apply_theme():
    global _applying
    if _applying:
        return
    _applying = True
    try:
        choice = state.S.value("theme", "system", type=str)
        try:   # Qt 6.8+: also drives Chromium's prefers-color-scheme
            hints = QGuiApplication.styleHints()
            if choice == "system":
                hints.unsetColorScheme()
            else:
                hints.setColorScheme(Qt.ColorScheme.Light if choice == "light"
                                     else Qt.ColorScheme.Dark)
        except Exception:
            pass
        name = resolve_theme_name()
        state.THEME.clear()
        state.THEME.update(PALETTES[name])
        state.THEME["name"] = name
        custom = state.S.value("accent_color", "", type=str)
        if custom:
            _apply_accent(state.THEME, custom)
        T = state.THEME
        T["has_custom_accent"] = bool(custom)

        pal = QPalette()
        R, G = QPalette.ColorRole, QPalette.ColorGroup
        for role, key in ((R.Window, "panel"), (R.WindowText, "text"),
                          (R.Base, "field"), (R.AlternateBase, "card"),
                          (R.Text, "text"), (R.Button, "btn"),
                          (R.ButtonText, "text"), (R.Highlight, "accent"),
                          (R.ToolTipBase, "menu"), (R.ToolTipText, "text"),
                          (R.PlaceholderText, "dim")):
            pal.setColor(role, QColor(state.THEME[key]))
        pal.setColor(R.HighlightedText, QColor("#ffffff"))
        for role in (R.Text, R.ButtonText, R.WindowText):
            pal.setColor(G.Disabled, role, QColor(state.THEME["dim"]))
        app = QApplication.instance()
        app.setPalette(pal)
        T["card_acc"] = _mix(T["panel"], T["accent"], .10)    # accent-blended cards
        T["side_acc"] = _mix(T["panel"], T["accent"], .06)
        T["bg_fill"] = T["bg"]
        T["panel_fill"] = T["panel"]
        T["toolbar_fill"] = T["bg"]
        T["scroll"] = "#aeb6c1" if name == "light" else "#808993"
        T["scroll_hover"] = T["scroll"]
        if state.S.value("accent_gradient_enabled", False, type=bool):
            gs = state.S.value("accent_gradient_start", T["accent"], type=str)
            ge = state.S.value("accent_gradient_end", T["accent"], type=str)
            T["accent_fill"] = f"qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {gs},stop:1 {ge})"
        else:
            T["accent_fill"] = T["accent"]
        T["button_accent"] = T["accent"] if custom else T["border"]
        T["button_accent_fill"] = T["accent_fill"] if custom else T["btn_on"]
        T["button_accent_text"] = "#ffffff" if custom else T["text"]
        T["button_surface"] = T["btn"]
        T["button_hover_surface"] = T["btn_hover"]
        app.setStyleSheet(Template(QSS).safe_substitute(T))
        from . import profiles
        profiles.apply_scrollbar_theme()
        from .scrollbar import install_native_scrollbars
        install_native_scrollbars()
    finally:
        _applying = False
    for w in list(state.WINDOWS):
        w.on_theme_changed()


def _mix(a, b, t):
    a, b = QColor(a), QColor(b)
    return QColor(int(a.red() + (b.red() - a.red()) * t),
                  int(a.green() + (b.green() - a.green()) * t),
                  int(a.blue() + (b.blue() - a.blue()) * t)).name()


def _apply_accent(T, color):
    """Apply the selected color to accents without recoloring the app surfaces."""
    c = QColor(color)
    dark = c.lightness() < 128
    T["accent"] = (_mix(color, "#ffffff", .55) if dark
                   else _mix(color, "#000000", .35))
