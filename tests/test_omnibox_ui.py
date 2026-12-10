"""Address-bar suggestion popup tests."""
import os
import sys
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtTest import QTest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QWidget, QLineEdit


class OmniboxUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_popup_is_opaque_accented_and_filters_history(self):
        from rama import state
        from rama.popups import AddressDropdown

        old_history, old_bookmarks = state.HISTORY, state.BOOKMARKS
        old_theme = dict(state.THEME)
        self.addCleanup(setattr, state, "HISTORY", old_history)
        self.addCleanup(setattr, state, "BOOKMARKS", old_bookmarks)
        self.addCleanup(lambda: (state.THEME.clear(), state.THEME.update(old_theme)))
        state.THEME.update({
            "accent": "#8a5cff", "panel": "#ffffff", "card": "#ffffff",
            "border": "#cccccc", "text": "#111111", "dim": "#666666",
        })
        state.BOOKMARKS = SimpleNamespace(items=lambda: [{
            "url": "https://docs.example.test/guide", "title": "Rama guide",
        }])
        state.HISTORY = SimpleNamespace(items=lambda: [{
            "url": "https://history.example.test/page", "title": "Rama history",
        }, {
            "url": "https://other.example.test", "title": "Unrelated",
        }])

        parent = QWidget()
        parent.current_view = lambda: None
        parent.view_url = lambda _view: ""
        parent.open_url = lambda url: setattr(parent, "opened_url", url)
        parent.navigate_from_address = lambda: setattr(
            parent, "navigated_query", address.text())
        address = QLineEdit(parent)
        address.resize(460, 36)
        popup = AddressDropdown(parent, address)
        self.addCleanup(parent.close)
        parent.show()
        self.addCleanup(popup.close)
        address.setText("Rama")
        address.setFocus()
        self.app.processEvents()
        popup.refresh()

        self.assertTrue(popup.isVisible())
        self.assertFalse(popup.testAttribute(
            Qt.WidgetAttribute.WA_TranslucentBackground))
        self.assertNotIn("rgba(", popup.styleSheet())
        screen_width = QGuiApplication.primaryScreen().availableGeometry().width()
        expected_width = min(
            round(max(address.width(), 420) * 1.5), screen_width - 24)
        self.assertEqual(popup.width(), expected_width)
        self.assertEqual(
            popup.items,
            [("search", "Rama"),
             ("url", "https://docs.example.test/guide"),
             ("url", "https://history.example.test/page")])
        popup._activate(1)
        self.assertEqual(parent.opened_url, "https://docs.example.test/guide")
        self.assertFalse(popup.isVisible())

    def test_popup_shows_100_history_rows_and_history_button(self):
        from rama import state
        from rama.popups import AddressDropdown

        old_history, old_bookmarks = state.HISTORY, state.BOOKMARKS
        self.addCleanup(setattr, state, "HISTORY", old_history)
        self.addCleanup(setattr, state, "BOOKMARKS", old_bookmarks)
        state.BOOKMARKS = SimpleNamespace(items=lambda: [])
        records = [
            {"url": f"https://site{i}.example.test/", "title": f"Site {i}"}
            for i in range(120)
        ]
        state.HISTORY = SimpleNamespace(items=lambda: records)
        parent = QWidget()
        parent.current_view = lambda: None
        parent.view_url = lambda _view: ""
        parent.open_url = lambda _url: None
        parent.show_history = lambda: setattr(parent, "history_opened", True)
        address = QLineEdit(parent)
        popup = AddressDropdown(parent, address)
        self.addCleanup(parent.close)
        self.addCleanup(popup.close)
        parent.show()
        address.setText("")
        address.setFocus()
        self.app.processEvents()
        popup.refresh()

        self.assertEqual(len(popup.rows), 100)
        self.assertTrue(popup.show_history_button.isVisible())
        popup.show_history_button.click()
        self.assertTrue(parent.history_opened)
        self.assertFalse(popup.isVisible())

    def test_down_arrow_selects_suggestion_and_enter_opens_it(self):
        from rama import state
        from rama.popups import AddressDropdown

        old_history, old_bookmarks = state.HISTORY, state.BOOKMARKS
        self.addCleanup(setattr, state, "HISTORY", old_history)
        self.addCleanup(setattr, state, "BOOKMARKS", old_bookmarks)
        state.BOOKMARKS = SimpleNamespace(items=lambda: [])
        state.HISTORY = SimpleNamespace(items=lambda: [{
            "url": "https://site.example.test", "title": "Example Site",
        }])
        parent = QWidget()
        parent.current_view = lambda: None
        parent.view_url = lambda _view: ""
        parent.open_url = lambda url: setattr(parent, "opened_url", url)
        address = QLineEdit(parent)
        popup = AddressDropdown(parent, address)
        self.addCleanup(parent.close)
        self.addCleanup(popup.close)
        parent.show()
        address.setText("Example")
        address.setFocus()
        self.app.processEvents()
        popup.refresh()
        popup.show()

        QTest.keyClick(address, Qt.Key.Key_Down)
        QTest.keyClick(address, Qt.Key.Key_Down)
        self.assertEqual(popup.selected, 1)
        QTest.keyClick(address, Qt.Key.Key_Return)
        self.assertEqual(parent.opened_url, "https://site.example.test")


if __name__ == "__main__":
    unittest.main()
