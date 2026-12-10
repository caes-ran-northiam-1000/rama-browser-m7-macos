import os
import sys
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication, QKeySequenceEdit, QSplitter, QStackedWidget, QWidget,
)


class PhaseTwoFeatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_split_view_moves_existing_tabs_and_restores_single_view(self):
        from rama.browser import BrowserWindow

        pages = QStackedWidget()
        web_stack = QStackedWidget()
        splitter = QSplitter()
        split_left, split_right = QStackedWidget(), QStackedWidget()
        splitter.addWidget(split_left)
        splitter.addWidget(split_right)
        container = QStackedWidget()
        container.addWidget(web_stack)
        container.addWidget(splitter)
        views = {}
        for tab_id in (1, 2):
            view = QWidget()
            view.tab_id = tab_id
            view.pip = None
            view.pending = ""
            views[tab_id] = view
            web_stack.addWidget(view)
        pages.addWidget(container)
        fake = SimpleNamespace(
            views=views, web_stack=web_stack, split_left=split_left,
            split_right=split_right, web_container=container,
            web_splitter=splitter, _split_tabs=None, _split_active_slot=0,
            acts={"split_view": QAction("Split View")},
            current_view=lambda: views[1],
            show_web=lambda: pages.setCurrentWidget(container),
            pip_hold=QWidget(),
            _materialize_tab=lambda view: view,
            _tab_content=BrowserWindow._tab_content,
        )

        BrowserWindow._enter_split_view(fake, 1, 2)
        self.assertEqual(fake._split_tabs, (1, 2))
        self.assertIs(container.currentWidget(), splitter)
        self.assertIs(split_left.currentWidget(), views[1])
        self.assertIs(split_right.currentWidget(), views[2])

        BrowserWindow._leave_split(fake)
        self.assertIsNone(fake._split_tabs)
        self.assertIs(container.currentWidget(), web_stack)
        self.assertEqual(web_stack.count(), 2)
        self.assertIs(web_stack.currentWidget(), views[1])

    def test_reader_mode_detects_low_content_for_fallback_prompt(self):
        from rama.reader import has_readable_content
        self.assertTrue(has_readable_content({
            "text": "A useful article body with more than forty characters.",
            "html": "<p>Body</p>",
        }))
        self.assertFalse(has_readable_content({
            "text": "Short", "html": "<p>Short</p>",
        }))
        self.assertTrue(has_readable_content({
            "selection": True, "text": "Selected", "html": "<p>Selected</p>",
        }))
        self.assertFalse(has_readable_content({
            "selection": True, "text": "", "html": "",
        }))

    def test_shortcut_editor_rejects_duplicate_sequences(self):
        from unittest import mock
        from rama.settings_panel import SettingsPanel

        one, two = QAction("One"), QAction("Two")
        window = SimpleNamespace(
            shortcut_actions={"one": one, "two": two},
            shortcut_defaults={"one": ["Ctrl+A"], "two": ["Ctrl+B"]},
            apply_shortcut_overrides=mock.Mock(),
        )
        edits = {"one": QKeySequenceEdit(), "two": QKeySequenceEdit()}
        edits["one"].setKeySequence("Ctrl+K")
        edits["two"].setKeySequence("Ctrl+K")
        panel = SimpleNamespace(win=window, _shortcut_edits=edits)
        with mock.patch("rama.settings_panel.QMessageBox.warning") as warning:
            SettingsPanel._apply_shortcuts(panel)
        warning.assert_called_once()
        window.apply_shortcut_overrides.assert_not_called()

    def test_shortcut_editor_persists_unique_changes(self):
        from unittest import mock
        from rama.settings_panel import SettingsPanel

        action = QAction("One")
        window = SimpleNamespace(
            shortcut_actions={"one": action},
            shortcut_defaults={"one": ["Ctrl+A"]},
            apply_shortcut_overrides=mock.Mock(),
        )
        edit = QKeySequenceEdit()
        edit.setKeySequence("Ctrl+K")
        panel = SimpleNamespace(win=window, _shortcut_edits={"one": edit})
        with mock.patch("rama.settings_panel.QMessageBox.information"):
            SettingsPanel._apply_shortcuts(panel)
        window.apply_shortcut_overrides.assert_called_once_with({"one": "Ctrl+K"})

    def test_shortcut_overrides_update_actions_and_restore_defaults(self):
        from unittest import mock
        from rama.browser import BrowserWindow

        action = QAction("One")
        window = SimpleNamespace(
            shortcut_actions={"one": action},
            shortcut_defaults={"one": ["Ctrl+A", "Ctrl+B"]},
        )
        with mock.patch("rama.browser.set_json") as save:
            BrowserWindow.apply_shortcut_overrides(window, {"one": "Ctrl+K"})
            self.assertEqual(action.shortcut().toString(), "Ctrl+K")
            save.assert_called_once_with("shortcut_overrides", {"one": "Ctrl+K"})
            BrowserWindow.apply_shortcut_overrides(window, {})
        self.assertEqual([sequence.toString() for sequence in action.shortcuts()],
                         ["Ctrl+A", "Ctrl+B"])


if __name__ == "__main__":
    unittest.main()
