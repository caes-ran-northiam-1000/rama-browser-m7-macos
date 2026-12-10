"""Tests for Rama Command ranking, matching and execution."""
import os
import tempfile
import time
import unittest
from types import SimpleNamespace

from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication, QWidget

from rama import state
from rama.command_palette import (
    CommandPalette, Entry, build_entries, execute_entry, fuzzy_score,
)


class FakeAction:
    def __init__(self, text, shortcut=""):
        self._text = text
        self._shortcut = shortcut
        self.triggered = 0

    def text(self):
        return self._text

    def shortcuts(self):
        return [QKeySequence(self._shortcut)] if self._shortcut else []

    def trigger(self):
        self.triggered += 1


class FakeTabBar:
    def __init__(self):
        self._index = 0

    def currentIndex(self):
        return self._index

    def setCurrentIndex(self, index):
        self._index = index


class FakeView:
    def __init__(self, tab_id, title, url):
        self.tab_id = tab_id
        self.title_text = title
        self.pending = ""
        self.reader_src = ""
        self._last_active_at = time.monotonic()
        self._url = url

    def url(self):
        return QUrl(self._url)


class FakeWindow:
    def __init__(self):
        self.views = {}
        self.acts = {}
        self.tabbar = FakeTabBar()
        self.panels = {}
        self.opened = []
        self.shown = None

    def tab_index(self, view):
        for index, candidate in enumerate(self.views.values()):
            if candidate.tab_id == view.tab_id:
                return index
        return -1

    def view_url(self, view):
        return view.pending or view.reader_src or view.url().toString()

    def open_url(self, url, new_tab=False):
        self.opened.append((url, new_tab))

    def add_tab(self, url=None, **kwargs):
        self.opened.append((url, True))

    def show_panel(self, name):
        self.shown = name
        self.panels.setdefault(name, SimpleNamespace(
            select_note=lambda _id: None, reload=lambda: None, cat="all",
            search=SimpleNamespace(setText=lambda _text: None)))


class CommandPaletteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = {name: getattr(state, name) for name in (
            "S", "NOTES", "TASKS", "CLIPS", "HISTORY", "BOOKMARKS",
            "CLOSED_TABS")}
        state.S = QSettings(os.path.join(self.tmp.name, "settings.ini"),
                            QSettings.Format.IniFormat)
        state.S.clear()
        state.NOTES = SimpleNamespace(data=[
            {"id": "note-1", "title": "Release checklist", "tags": ["ship"],
             "html": ""},
        ])
        state.TASKS = SimpleNamespace(data=[
            {"id": "task-1", "text": "Write release notes", "done": False},
        ])
        state.CLIPS = SimpleNamespace(store=SimpleNamespace(data=[
            {"id": "clip-1", "type": "text", "text": "deploy staging build"},
        ]))
        state.HISTORY = SimpleNamespace(items=lambda: [
            {"url": "https://github.com/rama", "title": "Rama on GitHub"},
            {"url": "https://example.com/a", "title": "Example A"},
            {"url": "https://example.com/a", "title": "Example A duplicate"},
        ])
        state.BOOKMARKS = SimpleNamespace(items=lambda: [
            {"url": "https://github.com/rama", "title": "Rama bookmark"},
        ])
        state.CLOSED_TABS = [("https://closed.example/", "Closed page")]
        self.window = FakeWindow()
        view = FakeView(1, "GitHub · Rama", "https://github.com/rama")
        self.window.views[1] = view
        self.window.acts = {
            "new_tab": FakeAction("New Tab", "Ctrl+T"),
            "bookmarks": FakeAction("Bookmarks…", "Ctrl+Shift+O"),
            "palette": FakeAction("Rama Command…", "Ctrl+K"),
        }

    def tearDown(self):
        for name, value in self.old.items():
            setattr(state, name, value)
        self.tmp.cleanup()

    def test_fuzzy_prefers_prefix_and_boundary_matches(self):
        self.assertGreater(fuzzy_score("git", "GitHub"), fuzzy_score("gh", "GitHub"))
        self.assertGreater(fuzzy_score("hub", "GitHub"), 0)
        self.assertEqual(fuzzy_score("github", "github"), 1200)
        self.assertIsNone(fuzzy_score("zzz", "GitHub"))

    def test_tabs_rank_above_web_fallback(self):
        results = build_entries(self.window, "github")
        self.assertEqual(results[0].kind, "tab")
        self.assertTrue(any(entry.kind == "go" for entry in results))

    def test_command_and_tab_modes_filter_categories(self):
        commands = build_entries(self.window, ">new")
        self.assertTrue(commands)
        self.assertTrue(all(entry.kind == "action" for entry in commands))
        tabs = build_entries(self.window, "@git")
        self.assertTrue(tabs)
        self.assertTrue(all(entry.kind == "tab" for entry in tabs))

    def test_bookmark_wins_over_duplicate_history_url(self):
        results = build_entries(self.window, "rama")
        github = [entry for entry in results if "github.com/rama" in entry.target]
        self.assertEqual([entry.kind for entry in github], ["bookmark"])

    def test_records_are_searchable(self):
        kinds = {entry.kind for entry in build_entries(
            self.window, "release")}
        self.assertIn("note", kinds)
        self.assertIn("task", kinds)
        kinds = {entry.kind for entry in build_entries(self.window, "deploy")}
        self.assertIn("clip", kinds)

    def test_execute_switches_tab_and_runs_actions(self):
        self.window.views[2] = FakeView(2, "Other page", "https://other.example/")
        tab = build_entries(self.window, "@other")[0]
        execute_entry(self.window, tab)
        self.assertEqual(self.window.tabbar.currentIndex(), 1)

        action = FakeAction("New Tab")
        self.window.acts["new_tab"] = action
        execute_entry(self.window, Entry("action", "New Tab", action_key="new_tab"))
        self.assertEqual(action.triggered, 1)

    def test_execute_opens_bookmarks_and_honours_new_tab(self):
        entry = Entry("bookmark", "Elsewhere", target="https://elsewhere.example/")
        execute_entry(self.window, entry)
        self.assertEqual(self.window.opened[-1],
                         ("https://elsewhere.example/", False))
        execute_entry(self.window, entry, new_tab=True)
        self.assertEqual(self.window.opened[-1],
                         ("https://elsewhere.example/", True))

    def test_execute_reuses_an_already_open_tab(self):
        entry = Entry("bookmark", "Rama", target="https://github.com/rama")
        execute_entry(self.window, entry)
        self.assertEqual(self.window.tabbar.currentIndex(), 0)
        self.assertEqual(self.window.opened, [])

    def test_palette_dialog_filters_and_activates(self):
        parent = QWidget()
        palette = CommandPalette(self.window)
        palette.input.setText("git")
        self.assertGreater(palette.list.count(), 0)
        first = palette.list.item(0).data(Qt.ItemDataRole.UserRole)
        self.assertEqual(first.kind, "tab")
        palette.input.setText("@new")
        self.assertEqual(palette.list.count(), 0)
        palette.deleteLater()
        parent.deleteLater()


if __name__ == "__main__":
    unittest.main()
