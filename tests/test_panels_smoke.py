"""Opens every panel headlessly. Needs PySide6; skipped otherwise.
Run:  QT_QPA_PLATFORM=offscreen python -m unittest tests.test_panels_smoke"""
import os
import json
import sys
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except Exception:        # pragma: no cover
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class PanelSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from rama import config
        cls.old_data_dir = config.DATA_DIR
        cls.old_cache_dir = config.CACHE_DIR
        cls.temp = tempfile.TemporaryDirectory()
        config.DATA_DIR = cls.temp.name
        config.CACHE_DIR = os.path.join(cls.temp.name, "cache")
        os.makedirs(config.CACHE_DIR)
        from rama import vault
        cls.old_vault_data_dir = vault.DATA_DIR
        vault.DATA_DIR = config.DATA_DIR
        from rama import state
        from rama.stores import ClipboardHistory, JsonStore
        from rama.downloads import DownloadManager
        state.S = QSettings(os.path.join(config.DATA_DIR, "t.ini"), QSettings.Format.IniFormat)
        state.NOTES = JsonStore("notes.json", [])
        state.TASKS = JsonStore("tasks.json", [])
        state.CLIPS = ClipboardHistory()
        state.DOWNLOADS = DownloadManager()
        state.PASSWORDS = None
        state.SYNC = None
        state.THEME.update({"name": "light", "accent": "#0a84ff", "danger": "#ff453a"})
        from rama.themes import PALETTES
        state.THEME.update(PALETTES["light"] if "light" in PALETTES else {})
        cls.win = mock.MagicMock()
        cls.win.private = False
        cls.win.current_profile_info.return_value = {"name": "Tester", "color": "#888888"}

    @classmethod
    def tearDownClass(cls):
        from rama import config, vault
        config.DATA_DIR = cls.old_data_dir
        config.CACHE_DIR = cls.old_cache_dir
        vault.DATA_DIR = cls.old_vault_data_dir
        cls.temp.cleanup()

    def _open(self, cls):
        panel = cls(self.win)
        panel.on_show()
        panel.resize(1000, 700)
        panel.show()
        self.app.processEvents()
        return panel

    def setUp(self):
        from rama import state
        from rama.themes import apply_theme
        state.S.setValue("theme", "light")
        for key in ("accent_color", "accent_gradient_enabled",
                    "accent_gradient_start", "accent_gradient_end"):
            state.S.remove(key)
        apply_theme()

    def test_clipboard(self):
        from rama.clipboard_panel import ClipboardPanel
        self._open(ClipboardPanel)

    def test_notes(self):
        from PySide6.QtWidgets import QToolButton, QPushButton
        from rama.notes_panel import NotesPanel
        p = self._open(NotesPanel)
        p.new_note()
        row = p.list.itemWidget(p.list.item(0))
        self.assertIsNotNone(row.findChild(QToolButton, "noteCardMenu"))
        self.assertFalse(any(
            button.text().casefold().startswith("back to")
            for button in p.findChildren(QPushButton)))

    def test_pasted_note_images_are_files(self):
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QUrl
        from PySide6.QtGui import QImage, QTextDocument
        from rama import config, note_assets, state
        from rama.notes_panel import NotesPanel
        with mock.patch.object(note_assets, "DATA_DIR", config.DATA_DIR), \
                mock.patch.object(note_assets, "ASSET_DIR",
                                  os.path.join(config.DATA_DIR, "notes_assets")):
            p = self._open(NotesPanel)
            p.new_note()
            image = QImage(3, 3, QImage.Format.Format_ARGB32)
            image.fill(0xFF336699)
            data = QByteArray()
            buffer = QBuffer(data)
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            image.save(buffer, "PNG")
            buffer.close()
            url = p._save_pasted_image(image, bytes(data))
            note = next(n for n in state.NOTES.data if n["id"] == p.current)
            attachment = note["attachments"][0]
            self.assertTrue(os.path.isfile(os.path.join(config.DATA_DIR, attachment["path"])))
            self.assertFalse(p.editor.loadResource(
                QTextDocument.ResourceType.ImageResource, QUrl(url)).isNull())

    def test_tasks(self):
        from PySide6.QtWidgets import QFrame, QPushButton
        from rama.tasks_panel import TasksPanel
        panel = self._open(TasksPanel)
        self.addCleanup(panel.close)
        self.assertEqual(panel.search_button.text(), "⌕  Search")
        self.assertEqual(panel.new_list_button.text(), "＋  New List")
        self.assertIsNotNone(panel.findChild(
            QFrame, "reminderToolbarPill"))
        bar_controls = [
            panel.view_select, panel.search_button, panel.new_list_button,
            panel.entry, panel.due, panel.due.button, panel.repeat,
            panel.list_select, panel.urgent,
            panel.findChild(QPushButton, "taskAddButton"),
        ]
        self.assertEqual(
            [(control.objectName(), control.minimumHeight(), control.maximumHeight())
             for control in bar_controls],
            [(control.objectName(), 40, 40) for control in bar_controls],
        )
        for combo in (panel.view_select, panel.repeat, panel.list_select):
            self.assertEqual(combo.value_btn.minimumHeight(), 40)
            self.assertEqual(combo.value_btn.maximumHeight(), 40)
            self.assertEqual(combo.arrow_btn.size().height(), 40)
        self.assertEqual(panel.urgent.text(), "P")
        add_button = panel.findChild(QPushButton, "taskAddButton")
        self.assertEqual(add_button.text(), "Add")
        self.assertEqual(add_button.width(), 50)
        panel.due.set_value("2026-11-20")
        self.assertEqual(panel.due.value(), "2026-11-20")
        self.assertIn("Nov 20", panel.due.button.text())
        panel.due.reset()
        self.assertEqual(panel.due.value(), "")

    def test_reminders_render_one_focused_list(self):
        from datetime import date
        from PySide6.QtWidgets import QLabel
        from rama import state
        from rama.tasks_panel import TasksPanel
        state.TASKS.data[:] = [{
            "id": "daily", "text": "Water the plants", "done": False,
            "due": date.today().isoformat(), "repeat": "daily", "list": "",
            "urgent": False,
        }]
        panel = self._open(TasksPanel)
        self.assertEqual(panel.heading.text(), "Today")
        self.assertEqual(panel.count.text(), "1 reminder")
        self.assertEqual(len(panel.scroll.widget().findChildren(
            QLabel, "reminderTaskText")), 1)

    def test_reminders_render_vertical_columns_for_each_list(self):
        from PySide6.QtWidgets import QFrame, QLabel
        from rama import state
        from rama.tasks_panel import TasksPanel
        old_data = list(state.TASKS.data)
        old_task_lists = state.TASK_LISTS
        old_pref = state.S.value("task_lists", None)
        self.addCleanup(state.TASKS.data.__setitem__, slice(None), old_data)
        self.addCleanup(setattr, state, "TASK_LISTS", old_task_lists)
        if old_pref is None:
            self.addCleanup(state.S.remove, "task_lists")
        else:
            self.addCleanup(state.S.setValue, "task_lists", old_pref)
        state.TASK_LISTS = None
        state.S.setValue("task_lists", json.dumps([
            {"id": "home", "name": "Home"},
            {"id": "work", "name": "Work"},
        ]))
        state.TASKS.data[:] = [
            {"id": "home-task", "text": "Home task", "done": False,
             "list": "home", "due": "", "urgent": False},
            {"id": "work-task", "text": "Work task", "done": False,
             "list": "work", "due": "", "urgent": False},
        ]
        panel = self._open(TasksPanel)
        panel.cat = "all"
        panel.reload()
        self.assertFalse(panel.findChild(QFrame, "sideBar"))
        self.assertEqual(panel.view_select.currentData(), "all")
        columns = panel.scroll.widget().findChildren(
            QFrame, "reminderListCard")
        self.assertEqual(len(columns), 3)
        self.assertTrue(all(column.minimumWidth() >= 350 for column in columns))
        titles = [label.text() for column in columns for label in
                  column.findChildren(QLabel, "reminderColumnTitle")]
        self.assertEqual(titles, ["Inbox", "Home", "Work"])
        self.assertEqual(len(panel.scroll.widget().findChildren(
            QLabel, "reminderTaskText")), 2)
        from rama.themes import PALETTES
        self.assertEqual(PALETTES["light"]["card"], "#ffffff")
        self.assertEqual(PALETTES["dark"]["card"], "#323941")

    def test_reminder_columns_have_quick_add_and_context_menus(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QFrame, QLineEdit
        from rama import state
        from rama.tasks_panel import TasksPanel
        state.TASKS.data[:] = []
        panel = self._open(TasksPanel)
        panel.cat = "all"
        panel.reload()
        column = panel.scroll.widget().findChild(QFrame, "reminderListCard")
        self.assertEqual(
            column.contextMenuPolicy(),
            Qt.ContextMenuPolicy.CustomContextMenu)
        field = column.findChild(QLineEdit, "taskEntry")
        self.assertIsNotNone(field)
        field.setText("Quick entry")
        field.returnPressed.emit()
        self.assertEqual(state.TASKS.data[0]["text"], "Quick entry")
        self.assertEqual(state.TASKS.data[0]["list"], "")
        self.assertEqual(len(panel.scroll.widget().findChildren(
            QLineEdit, "taskEntry")), 1)

    def test_reminder_cards_can_be_archived_and_restored(self):
        from PySide6.QtWidgets import QFrame
        from rama import state
        from rama.tasks_panel import TasksPanel
        state.TASKS.data[:] = [{
            "id": "archive-me", "text": "Archive this reminder", "done": False,
            "due": "", "list": "", "urgent": False,
        }]
        panel = self._open(TasksPanel)
        panel.cat = "all"
        panel.reload()
        self.assertEqual(len(panel.scroll.widget().findChildren(
            QFrame, "taskRow")), 1)
        panel._archive("archive-me")
        task_id = state.TASKS.data[0]["id"]
        self.assertTrue(state.TASKS.data[0]["archived"])
        panel.cat = "archived"
        panel.reload()
        self.assertEqual(len(panel._tasks()), 1)
        panel._archive(task_id)
        archived_task = next(
            task for task in state.TASKS.data if task["id"] == task_id)
        self.assertFalse(archived_task["archived"])

    def test_accent_dialog_has_seven_solid_and_soft_fade_choices(self):
        from rama.appearance import AccentManagerDialog
        dialog = AccentManagerDialog(None)
        self.addCleanup(dialog.close)
        self.assertEqual(len(dialog.primary_buttons), 7)
        self.assertEqual(len(dialog.fade_buttons), 7)
        self.assertEqual(dialog.gradient_bar.objectName(), "accentGradientBar")
        dialog._select_fade("#1689F8", "#D6EAFE")
        self.assertTrue(dialog.gradient_check.isChecked())
        self.assertEqual(dialog.start, "#1689F8")
        self.assertEqual(dialog.end, "#D6EAFE")

    def test_gradient_accent_tints_controls_without_recoloring_surfaces(self):
        from rama import state
        from rama.themes import PALETTES, apply_theme, resolve_theme_name
        keys = ("accent_gradient_enabled", "accent_gradient_start",
                "accent_gradient_end", "accent_color")
        previous = {
            key: state.S.value(key) if state.S.contains(key) else None
            for key in keys
        }
        state.S.setValue("accent_gradient_enabled", True)
        state.S.setValue("accent_gradient_start", "#0A84FF")
        state.S.setValue("accent_gradient_end", "#8B5CF6")
        state.S.setValue("accent_color", "#0A84FF")
        try:
            apply_theme()
            palette = PALETTES[resolve_theme_name()]
            self.assertEqual(state.THEME["bg"], palette["bg"])
            self.assertEqual(state.THEME["panel"], palette["panel"])
            self.assertEqual(state.THEME["bg_fill"], state.THEME["bg"])
            self.assertEqual(state.THEME["panel_fill"], state.THEME["panel"])
            self.assertIn("qlineargradient", state.THEME["accent_fill"])
            self.assertNotIn("qlineargradient", state.THEME["toolbar_fill"])
            self.assertIn("qlineargradient", self.app.styleSheet())
            self.assertEqual(state.THEME["button_accent"], state.THEME["accent"])
            self.assertEqual(state.THEME["button_accent_fill"], state.THEME["accent_fill"])
        finally:
            for key, value in previous.items():
                if value is None:
                    state.S.remove(key)
                else:
                    state.S.setValue(key, value)
            apply_theme()

    def test_buttons_use_neutral_colors_until_accent_is_applied(self):
        from rama import state
        from rama.themes import apply_theme
        keys = ("accent_gradient_enabled", "accent_color")
        previous = {
            key: state.S.value(key) if state.S.contains(key) else None
            for key in keys
        }
        try:
            state.S.remove("accent_color")
            state.S.setValue("accent_gradient_enabled", False)
            apply_theme()
            self.assertFalse(state.THEME["has_custom_accent"])
            self.assertEqual(state.THEME["button_accent"], state.THEME["border"])
            self.assertEqual(state.THEME["button_accent_fill"], state.THEME["btn_on"])
            self.assertEqual(state.THEME["button_accent_text"], state.THEME["text"])
            self.assertIn(state.THEME["button_accent"], self.app.styleSheet())
            state.S.setValue("accent_color", "#1689F8")
            apply_theme()
            self.assertTrue(state.THEME["has_custom_accent"])
            self.assertEqual(state.THEME["button_accent"], state.THEME["accent"])
        finally:
            for key, value in previous.items():
                if value is None:
                    state.S.remove(key)
                else:
                    state.S.setValue(key, value)
            apply_theme()

    def test_downloads(self):
        from rama.panels import DownloadsPanel
        from PySide6.QtWidgets import QFrame, QPushButton
        panel = self._open(DownloadsPanel)
        self.addCleanup(panel.close)
        self.assertIsNotNone(panel.findChild(QFrame, "downloadsToolbarPill"))
        self.assertEqual(panel.root.itemAt(2).spacerItem().sizeHint().height(), 32)
        controls = [
            panel.search, panel.type_filter, panel.status_filter,
            panel.clear_finished_button, panel.open_folder_button,
        ]
        self.assertTrue(all(
            control.minimumHeight() == control.maximumHeight() == 40
            for control in controls
        ))
        for combo in (panel.type_filter, panel.status_filter):
            self.assertEqual(combo.value_btn.minimumHeight(), 40)
            self.assertEqual(combo.arrow_btn.size().height(), 40)
        for button in (panel.clear_finished_button, panel.open_folder_button):
            self.assertIsInstance(button, QPushButton)

    def test_download_filters(self):
        from rama.downloads import matches_download
        record = {"name": "report.pdf", "url": "https://example.test/report.pdf",
                  "state": "done"}
        self.assertTrue(matches_download(record, "example", "Documents", "done"))
        self.assertFalse(matches_download(record, "missing", "Documents", "done"))
        self.assertFalse(matches_download(record, "", "Images", "done"))
        self.assertFalse(matches_download(record, "", "All", "active"))

    def test_reminder_notification_once_per_due_date(self):
        from datetime import datetime
        from rama import state
        from rama.reminders import ReminderScheduler, next_due
        state.TASKS.data[:] = [{
            "id": "due", "text": "Test reminder", "due": "2026-01-01",
            "done": False, "repeat": "daily"}]
        with mock.patch("rama.reminders.notify") as notify:
            scheduler = ReminderScheduler(interval_ms=3_600_000)
            scheduler.check(datetime(2026, 1, 1, 9, 0))
            self.assertEqual(notify.call_count, 1)
            self.assertEqual(next_due("2026-01-01", "daily", datetime(2026, 1, 1).date()),
                             "2026-01-02")
            scheduler.timer.stop()

    def test_settings_search_jumps_to_match(self):
        from rama import state
        state.PASSWORDS = mock.Mock(available=False)
        state.PASSWORDS.rows.return_value = []
        state.SYNC = mock.Mock()
        state.SYNC.providers = []
        state.SYNC.engine = SimpleNamespace(t={"last_sync": 0}, log=[])
        state.SYNC.status = "Idle"
        state.SYNC.problem = ""
        state.SYNC.enabled.return_value = False
        state.SYNC.categories.return_value = []
        from rama.settings_panel import SettingsPanel
        panel = self._open(SettingsPanel)
        panel.search.setText("fingerprinting")
        self.assertEqual(panel.search_results.count(), 1)
        panel._jump_to_setting(panel.search_results.item(0))
        self.assertEqual(panel.tabs.tabText(panel.tabs.currentIndex()), "Privacy")
        self.assertNotIn(
            "Sync & Backup",
            [panel.tabs.tabText(i) for i in range(panel.tabs.count())])

    def test_user_app_dashboard_and_account_tabs(self):
        from rama import state, profiles
        from rama.account_panel import ProfilePasswordDialog, UserPanel
        from PySide6.QtWidgets import QLabel, QPushButton
        state.PROFILE_BOOK = None
        profile = profiles.book().get("default")
        self.win.private = False
        self.win.profile_id = profile["id"]
        self.win.current_profile_info.return_value = profile
        state.BOOKMARKS = None
        state.HISTORY = None
        state.WINDOWS.clear()
        with mock.patch("keyring.get_password", return_value=None):
            panel = self._open(UserPanel)
        self.assertEqual(
            [panel.pages.tabText(i) for i in range(panel.pages.count())],
            ["Overview", "Sync & Backup", "Data & Keys"])
        self.assertIn("Profiles", panel.stat_values)
        self.assertIn("Local data", panel.stat_values)
        self.assertGreaterEqual(len(panel.stat_values["Local data"].text()), 3)
        self.assertEqual(panel.profile_rows.count(), 1)
        self.assertIsNotNone(panel.findChild(QPushButton, "fullResetButton"))
        password_profile = dict(profile, password_access={
            "salt": "salt", "verifier": "verifier"})
        password_dialog = ProfilePasswordDialog(panel, password_profile)
        self.addCleanup(password_dialog.close)
        self.assertIsNotNone(password_dialog.findChild(
            QPushButton, "userSecondaryButton"))
        from rama.panel_registry import PANELS
        self.assertIs(PANELS["user"], UserPanel)

        from PySide6.QtCore import Qt
        from rama.popups import ProfileMenu
        panel.private = False
        panel.profile_id = profile["id"]
        panel.workspace_id = None
        panel.current_profile_info = lambda: profile
        panel.show_user_app = lambda: None
        panel.switch_profile = lambda *_: None
        panel.add_profile = lambda: None
        panel.manage_profiles = lambda: None
        panel.save_workspace = lambda: None
        panel.manage_workspaces = lambda: None
        panel.acts = {}
        menu = ProfileMenu(panel, [])
        self.addCleanup(menu.close)
        workspace_title = menu.findChild(QLabel, "profileWorkspaceTitle")
        self.assertIsNotNone(workspace_title)
        self.assertEqual(workspace_title.height(), 38)
        self.assertTrue(workspace_title.alignment() & Qt.AlignmentFlag.AlignVCenter)

    def test_combo_keyboard(self):
        from rama.combo import RamaCombo
        c = RamaCombo()
        c.addItems(["Apple", "Banana", "Cherry"])
        c.setCurrentText("Banana")
        self.assertEqual(c.currentText(), "Banana")
        c._type_ahead("c")
        self.assertEqual(c.currentText(), "Cherry")

    def test_global_search(self):
        from rama import state
        from rama.globalsearch import search_all
        state.NOTES.data.append({"id": "n1", "html": "<p>hello world</p>", "title": "Greeting",
                                 "time": 0, "tags": ["work"]})
        self.assertEqual(len(search_all("hello")), 1)
        self.assertEqual(len(search_all("#work")), 1)
        self.assertEqual(len(search_all("#nope")), 0)


if __name__ == "__main__":
    unittest.main()
