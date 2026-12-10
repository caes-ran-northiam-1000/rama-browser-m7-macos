"""Tests for the full browser history manager."""
import os
import sys
import time
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication, QWidget


class HistoryUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from rama import state
        self.old_history = state.HISTORY
        self.addCleanup(setattr, state, "HISTORY", self.old_history)
        now = time.time()
        self.records = [
            {"url": "https://one.example.test/a", "title": "Alpha page",
             "time": now},
            {"url": "https://one.example.test/b", "title": "Beta page",
             "time": now - 60},
            {"url": "https://two.example.test/", "title": "Gamma page",
             "time": now - 2 * 86400},
        ]
        self.removed = []
        state.HISTORY = SimpleNamespace(
            items=lambda: self.records,
            remove_many=self._remove_many,
            remove=self._remove,
            clear_since=lambda cutoff: None,
        )

    def _remove_many(self, urls):
        urls = set(urls)
        self.removed.extend(urls)
        self.records[:] = [r for r in self.records if r["url"] not in urls]

    def _remove(self, url):
        self._remove_many([url])

    def test_search_and_time_filter_scope_history(self):
        from rama.history_ui import HistoryDialog

        parent = QWidget()
        dialog = HistoryDialog(parent)
        self.addCleanup(parent.close)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.summary.text(), "3 visits")
        dialog.range_filter.setCurrentText("Last hour")
        self.assertEqual(dialog.summary.text(), "2 shown · 3 total")
        dialog.search.setText("Beta")
        self.assertEqual(dialog.summary.text(), "1 shown · 3 total")
        self.assertEqual(dialog.list.count(), 2)  # day header and one visit

    def test_remove_all_visits_for_domain(self):
        from rama.history_ui import HistoryDialog

        parent = QWidget()
        dialog = HistoryDialog(parent)
        self.addCleanup(parent.close)
        self.addCleanup(dialog.close)
        dialog._remove_domain("one.example.test")
        self.assertEqual(set(self.removed), {
            "https://one.example.test/a", "https://one.example.test/b"})
        self.assertEqual(len(self.records), 1)

    def test_delete_selected_removes_selected_visit_addresses(self):
        from rama.history_ui import HistoryDialog
        from PySide6.QtCore import Qt

        parent = QWidget()
        dialog = HistoryDialog(parent)
        self.addCleanup(parent.close)
        self.addCleanup(dialog.close)
        for index in range(dialog.list.count()):
            item = dialog.list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == "https://two.example.test/":
                item.setSelected(True)
        dialog.delete_selected()
        self.assertEqual(self.removed, ["https://two.example.test/"])
        self.assertEqual(len(self.records), 2)


if __name__ == "__main__":
    unittest.main()
