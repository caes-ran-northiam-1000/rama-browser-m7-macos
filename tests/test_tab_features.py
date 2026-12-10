"""Focused tests for tab search and recently-closed tab selection."""
import os
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

try:
    from PySide6.QtWidgets import (
        QApplication, QPushButton, QTabBar, QToolButton, QWidget,
    )
    HAVE_QT = True
except Exception:  # pragma: no cover
    HAVE_QT = False


class _View:
    def __init__(self, title, url, group=""):
        self.title_text = title
        self.url = url
        self.tab_group = group
        self.pinned = False
        self.is_start = False
        self.is_blank = False


class _Window(QWidget):
    def __init__(self):
        super().__init__()
        self.tabbar = QTabBar(self)
        self.reordered = None
        self.views = {
            1: _View("Project docs", "https://docs.example.test", "Work"),
            2: _View("News", "https://news.example.test"),
        }
        for tab_id, view in self.views.items():
            view.tab_id = tab_id
            index = self.tabbar.addTab(view.title_text)
            self.tabbar.setTabData(index, tab_id)
        self.opened = None

    def view_at(self, index):
        if index < 0:
            return None
        return self.views.get(self.tabbar.tabData(index))

    def view_url(self, view):
        return view.url

    def tab_index(self, view):
        for index in range(self.tabbar.count()):
            if self.tabbar.tabData(index) == view.tab_id:
                return index
        return -1

    def show_web(self):
        self.opened = self.tabbar.currentIndex()

    def reopen_closed_at(self, index):
        self.opened = index

    def reorder_tabs(self, tab_ids):
        self.reordered = list(tab_ids)
        from rama.tab_order import apply_tab_order
        apply_tab_order(self.tabbar, self.views, self.tab_index, tab_ids)


class _MemorySettings:
    def __init__(self, values=None):
        self.values = values or {}

    def value(self, key, default=None, type=None):
        value = self.values.get(key, default)
        return type(value) if type is not None and value is not None else value

    def setValue(self, key, value):
        self.values[key] = value

    def sync(self):
        pass


def _restore_real_config():
    """Undo test_static.Vault's process-global rama.config stub."""
    import importlib
    import importlib.util

    package = sys.modules.get("rama")
    if package is None or not hasattr(package, "__path__"):
        package = importlib.import_module("rama")
    config_path = os.path.join(ROOT, "rama", "config.py")
    spec = importlib.util.spec_from_file_location("rama.config", config_path)
    config = importlib.util.module_from_spec(spec)
    sys.modules["rama.config"] = config
    spec.loader.exec_module(config)
    setattr(package, "config", config)


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class TabFeatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _restore_real_config()
        cls.app = QApplication.instance() or QApplication([])
        from rama import state
        cls.state = state

    def test_open_tab_search_includes_group_and_filters(self):
        from rama.tab_ui import OpenTabsDialog

        win = _Window()
        dialog = OpenTabsDialog(win)
        self.addCleanup(win.close)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.list.count(), 2)
        self.assertIn("Work", dialog.list.item(0).text())

        dialog.search.setText("news.example")
        self.assertEqual(dialog.list.count(), 1)
        self.assertIn("News", dialog.list.item(0).text())
        dialog._open_selected()
        self.assertEqual(win.opened, 1)

    def test_open_tabs_dialog_drag_reorders_window_tabs(self):
        from PySide6.QtCore import QModelIndex, Qt
        from rama.tab_ui import OpenTabsDialog

        win = _Window()
        dialog = OpenTabsDialog(win)
        self.addCleanup(win.close)
        self.addCleanup(dialog.close)

        model = dialog.list.model()
        self.assertTrue(model.moveRows(QModelIndex(), 1, 1, QModelIndex(), 0))
        self.assertEqual(
            [dialog.list.item(i).data(Qt.ItemDataRole.UserRole)
             for i in range(dialog.list.count())],
            [2, 1],
        )
        self.assertEqual(win.reordered, [2, 1])
        self.assertEqual(
            [win.tabbar.tabData(i) for i in range(win.tabbar.count())],
            [2, 1],
        )

    def test_recently_closed_dialog_restores_selected_entry(self):
        from rama.tab_ui import RecentlyClosedDialog

        old = list(self.state.CLOSED_TABS)
        self.addCleanup(lambda: self.state.CLOSED_TABS.__setitem__(
            slice(None), old))
        self.state.CLOSED_TABS[:] = [
            ("https://first.example.test", "First"),
            ("https://second.example.test", "Second"),
        ]
        win = _Window()
        dialog = RecentlyClosedDialog(win)
        self.addCleanup(win.close)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.list.count(), 2)
        dialog.search.setText("first.example")
        self.assertEqual(dialog.list.count(), 1)
        dialog._open_selected()
        self.assertEqual(win.opened, 0)

    def test_recently_closed_dialog_clear_history_action(self):
        from rama.tab_ui import RecentlyClosedDialog

        old_history, old_settings = list(self.state.CLOSED_TABS), self.state.S
        self.addCleanup(lambda: self.state.CLOSED_TABS.__setitem__(
            slice(None), old_history))
        self.addCleanup(setattr, self.state, "S", old_settings)
        self.state.S = _MemorySettings()
        self.state.CLOSED_TABS[:] = [("https://example.test", "Example")]
        win = _Window()
        dialog = RecentlyClosedDialog(win)
        self.addCleanup(win.close)
        self.addCleanup(dialog.close)

        dialog.clear_button.click()
        self.assertEqual(self.state.CLOSED_TABS, [])
        self.assertEqual(dialog.list.count(), 0)
        self.assertFalse(dialog.clear_button.isEnabled())

    def test_recently_closed_history_persists_and_obeys_retention(self):
        from rama import config, recent_tabs
        from rama.repository import Repository

        old_history, old_settings = list(self.state.CLOSED_TABS), self.state.S
        old_data_dir = config.DATA_DIR
        temp_dir = tempfile.TemporaryDirectory()
        config.DATA_DIR = temp_dir.name
        self.addCleanup(temp_dir.cleanup)
        self.addCleanup(setattr, config, "DATA_DIR", old_data_dir)
        self.addCleanup(lambda: self.state.CLOSED_TABS.__setitem__(
            slice(None), old_history))
        self.addCleanup(setattr, self.state, "S", old_settings)
        settings = _MemorySettings({recent_tabs.RETENTION_KEY: 2})
        self.state.S = settings
        self.state.CLOSED_TABS[:] = []

        recent_tabs.record("https://one.example.test", "One")
        recent_tabs.record("https://two.example.test", "Two")
        recent_tabs.record("https://three.example.test", "Three")
        self.assertEqual([entry[1] for entry in self.state.CLOSED_TABS],
                         ["Two", "Three"])
        persisted = Repository.read_json(
            os.path.join(config.DATA_DIR, "recent_tabs.json"))
        self.assertEqual(len(persisted), 2)
        self.assertTrue(all(entry["is_deleted"] is False for entry in persisted))
        self.assertNotIn(recent_tabs.HISTORY_KEY, settings.values)

        self.state.CLOSED_TABS[:] = []
        recent_tabs.load()
        self.assertEqual(self.state.CLOSED_TABS, [
            ("https://two.example.test", "Two"),
            ("https://three.example.test", "Three"),
        ])
        recent_tabs.clear()
        self.assertEqual(self.state.CLOSED_TABS, [])
        self.assertEqual(
            Repository.read_json(os.path.join(config.DATA_DIR, "recent_tabs.json")), [])

    def test_tab_group_state_round_trips_in_session_and_reads_legacy_sessions(self):
        # test_static.Vault temporarily installs a stub rama.config in
        # sys.modules; reload the real module before importing BrowserWindow.
        _restore_real_config()

        from rama.browser import BrowserWindow

        win = _Window()
        win.profile_id = "default"
        win.workspace_id = "workspace-1"
        win.tab_groups = {"Work": {"color": "#4f7cff", "collapsed": True}}
        snapshot = BrowserWindow.snapshot(win)
        self.assertEqual(snapshot["workspace_id"], "workspace-1")
        self.assertEqual(snapshot["groups"]["Work"],
                         {"color": "#4f7cff", "collapsed": True})

        class RestoreWindow:
            def __init__(self):
                self.tab_groups = {}
                self.added = []
                self.tabbar = SimpleNamespace(
                    setCurrentIndex=lambda *_: None,
                    blockSignals=lambda *_: None)

            def add_tab(self, **kwargs):
                self.added.append(kwargs)

            def _on_tab_changed(self, *_):
                pass

        old_settings = self.state.S
        self.state.S = _MemorySettings()
        self.addCleanup(setattr, self.state, "S", old_settings)
        restored = RestoreWindow()
        BrowserWindow.restore(restored, snapshot)
        self.assertEqual(restored.tab_groups, snapshot["groups"])
        self.assertEqual(restored.added[0]["group"], "Work")

        legacy = RestoreWindow()
        BrowserWindow.restore(legacy, {
            "tabs": [{"url": "https://legacy.example.test", "group": "Old"}],
        })
        self.assertEqual(legacy.added[0]["group"], "Old")

    def test_large_restore_defers_all_inactive_web_tabs(self):
        from rama.browser import BrowserWindow

        class FakeTabBar:
            def __init__(self):
                self.index = -1
                self.blocked = False

            def blockSignals(self, blocked):
                self.blocked = blocked

            def setCurrentIndex(self, index):
                self.index = index

        class RestoreWindow:
            def __init__(self):
                self.tab_groups = {}
                self.added = []
                self.tabbar = FakeTabBar()

            def add_tab(self, **kwargs):
                self.added.append(kwargs)

            def _on_tab_changed(self, *_):
                pass

        tabs = [{
            "id": f"tab-{index}",
            "url": ("rama://newtab" if index == 1
                    else f"https://example.test/{index}"),
            "pinned": index == 0,
            "group": "Research" if index % 2 else "",
        } for index in range(120)]
        restored = RestoreWindow()
        old_settings = self.state.S
        self.state.S = _MemorySettings({"lazy_tabs": True})
        self.addCleanup(setattr, self.state, "S", old_settings)

        BrowserWindow.restore(restored, {
            "tabs": tabs,
            "active": 73,
            "groups": {"Research": {"color": "#5577dd", "collapsed": True}},
        })

        self.assertEqual(len(restored.added), 120)
        self.assertFalse(restored.added[73]["lazy"])
        self.assertTrue(all(
            tab["lazy"] for index, tab in enumerate(restored.added)
            if index != 73
        ))
        self.assertTrue(restored.added[1]["lazy"])
        self.assertEqual(restored.tabbar.index, 73)
        self.assertFalse(restored.tabbar.blocked)
        self.assertEqual(restored.added[0]["pinned"], True)
        self.assertEqual(restored.added[1]["group"], "Research")
        self.assertEqual(restored.tab_groups["Research"]["collapsed"], True)

    def test_restore_sanitizes_incomplete_tab_records_and_invalid_active_index(self):
        from rama.browser import BrowserWindow, START_URL

        class FakeTabBar:
            index = None

            def blockSignals(self, value):
                self.signals_blocked = value

            def setCurrentIndex(self, index):
                self.index = index

        class RestoreWindow:
            def __init__(self):
                self.tab_groups = {}
                self.added = []
                self.tabbar = FakeTabBar()

            def add_tab(self, **kwargs):
                self.added.append(kwargs)

            def _on_tab_changed(self, *_):
                pass

        old_settings = self.state.S
        self.state.S = _MemorySettings({"lazy_tabs": True})
        self.addCleanup(setattr, self.state, "S", old_settings)
        restored = RestoreWindow()
        BrowserWindow.restore(restored, {
            "tabs": [None, {"url": 42, "title": 7, "pinned": "yes"}],
            "active": "invalid",
        })

        self.assertEqual(len(restored.added), 2)
        self.assertTrue(all(tab["url"] == START_URL for tab in restored.added))
        self.assertEqual(restored.added[1]["title"], "")
        self.assertFalse(restored.added[1]["pinned"])
        self.assertEqual(restored.tabbar.index, 0)
        self.assertFalse(restored.tabbar.signals_blocked)

    def test_deferred_tab_is_lightweight_and_retains_session_metadata(self):
        from PySide6.QtWebEngineWidgets import QWebEngineView
        from rama.widgets import DeferredTab

        tab = DeferredTab()
        tab.tab_id = 8
        tab.pending = "https://example.test/saved"
        tab.pinned = True
        tab.tab_group = "Work"
        tab.title_text = "Saved page"

        self.assertNotIsInstance(tab, QWebEngineView)
        self.assertEqual(tab.url().toString(), tab.pending)
        self.assertIsNone(tab.page())
        self.assertTrue(tab.pinned)
        self.assertEqual(tab.tab_group, "Work")

    def test_renderer_crash_preserves_url_and_recovery_only_reloads_that_tab(self):
        from PySide6.QtWidgets import QStackedWidget
        from rama.browser import BrowserWindow
        from rama.widgets import DeferredTab

        first = DeferredTab()
        first.tab_id = 1
        first.pending = "https://crashed.example.test/"
        first.title_text = "Crashed"
        second = DeferredTab()
        second.tab_id = 2
        second.pending = "https://other.example.test/"
        second.title_text = "Other"
        stack = QStackedWidget()
        stack.addWidget(first)
        stack.addWidget(second)
        stack.setCurrentWidget(first)
        window = SimpleNamespace(
            views={1: first, 2: second},
            web_stack=stack,
            split_left=QStackedWidget(),
            split_right=QStackedWidget(),
            view_url=lambda view: view.pending,
            _refresh_tab=lambda _view: None,
            _load_into=lambda view, url: loaded.append((view.tab_id, url)),
            tabbar=QTabBar(),
            profile_id="default",
            tab_groups={},
        )
        window._recover_crashed_tab = lambda tab_id: (
            BrowserWindow._recover_crashed_tab(window, tab_id))
        window.tabbar.addTab("Crashed")
        window.tabbar.setTabData(0, 1)
        window.tabbar.addTab("Other")
        window.tabbar.setTabData(1, 2)
        window.view_at = lambda index: window.views.get(
            window.tabbar.tabData(index))
        loaded = []

        from unittest.mock import patch
        with patch("rama.browser.schedule_session_save"):
            BrowserWindow._renderer_terminated(window, first, "crashed", 1)
            snapshot = BrowserWindow.snapshot(window)
            self.assertEqual(snapshot["tabs"][0]["url"],
                             "https://crashed.example.test/")
            self.assertTrue(first._renderer_crashed)
            self.assertIs(stack.currentWidget(), first._crash_widget)
            second._memory_discarded = True
            second._memory_discarded_url = "https://other.example.test/saved"
            snapshot = BrowserWindow.snapshot(window)
            self.assertEqual(snapshot["tabs"][1]["url"],
                             "https://other.example.test/saved")

            BrowserWindow._recover_crashed_tab(window, first.tab_id)

        self.assertEqual(loaded, [
            (1, "https://crashed.example.test/"),
        ])
        self.assertFalse(first._renderer_crashed)
        self.assertIs(stack.currentWidget(), first)
        self.assertFalse(getattr(second, "_renderer_crashed", False))

    def test_memory_discard_requires_clean_page_and_retains_reload_url(self):
        from PySide6.QtWebEngineCore import QWebEnginePage
        from rama.browser import BrowserWindow
        from unittest.mock import patch

        class FakePage:
            LifecycleState = QWebEnginePage.LifecycleState

            def __init__(self):
                self.state = self.LifecycleState.Active
                self.audible = False

            def lifecycleState(self):
                return self.state

            def recentlyAudible(self):
                return self.audible

            def setLifecycleState(self, state):
                self.state = state

        now = time.monotonic()
        page = FakePage()
        candidate = SimpleNamespace(
            tab_id=4, pinned=False, loading=False, pip=None, pending="",
            is_start=False, reader_src="", _renderer_crashed=False,
            _memory_discarded=False, _memory_check_pending=True,
            _last_active_at=now - 1000, page=lambda: page,
        )
        active = SimpleNamespace(tab_id=5)
        window = SimpleNamespace(
            views={4: candidate},
            current_view=lambda: active,
            view_url=lambda _view: "https://safe.example.test/",
            _refresh_tab=lambda _view: None,
            _split_tabs=None,
            _closing=False,
        )
        old_windows = self.state.WINDOWS
        self.state.WINDOWS = [window]
        self.addCleanup(setattr, self.state, "WINDOWS", old_windows)

        with patch("rama.browser.schedule_session_save"), \
                patch("rama.browser.memory_policy.system_memory_pressure",
                      return_value=True):
            BrowserWindow._discard_if_clean(
                window, candidate, "https://safe.example.test/", False)
            self.assertFalse(candidate._memory_discarded)
            self.assertEqual(page.state, QWebEnginePage.LifecycleState.Active)
            candidate._memory_check_pending = True
            BrowserWindow._discard_if_clean(
                window, candidate, "https://safe.example.test/", True)

        self.assertTrue(candidate._memory_discarded)
        self.assertEqual(candidate._memory_discarded_url,
                         "https://safe.example.test/")
        self.assertEqual(page.state, QWebEnginePage.LifecycleState.Discarded)

    def test_memory_policy_excludes_active_audio_loading_and_recent_tabs(self):
        from PySide6.QtWebEngineCore import QWebEnginePage
        from rama.memory_policy import MIN_IDLE_SECONDS, can_discard

        class FakePage:
            LifecycleState = QWebEnginePage.LifecycleState

            def __init__(self, audible=False, lifecycle=None):
                self.audible = audible
                self.state = lifecycle or self.LifecycleState.Active

            def lifecycleState(self):
                return self.state

            def recentlyAudible(self):
                return self.audible

        now = 10_000

        def view(tab_id, **overrides):
            values = {
                "tab_id": tab_id, "pinned": False, "loading": False,
                "pip": None, "pending": "", "is_start": False,
                "reader_src": "", "_renderer_crashed": False,
                "_memory_discarded": False, "_last_active_at": now - MIN_IDLE_SECONDS - 1,
                "page": lambda: FakePage(),
            }
            values.update(overrides)
            return SimpleNamespace(**values)

        eligible = view(1)
        pinned = view(2, pinned=True)
        audible = view(3, page=lambda: FakePage(audible=True))
        loading = view(4, loading=True)
        recent = view(5, _last_active_at=now - 1)
        active = view(6)
        split = view(7)
        self.assertTrue(can_discard(eligible, active, set(), now))
        self.assertFalse(can_discard(pinned, active, set(), now))
        self.assertFalse(can_discard(audible, active, set(), now))
        self.assertFalse(can_discard(loading, active, set(), now))
        self.assertFalse(can_discard(recent, active, set(), now))
        self.assertFalse(can_discard(active, active, set(), now))
        self.assertFalse(can_discard(split, active, {7}, now))

    def test_dirty_tracker_initializes_state_before_page_scripts(self):
        from rama.profiles import DIRTY_TRACKER_SCRIPT

        self.assertIn("window.__ramaDirtyContent = false", DIRTY_TRACKER_SCRIPT)

    def test_drag_order_keeps_pinned_tabs_before_unpinned_tabs(self):
        from rama.tab_order import apply_tab_order

        win = _Window()
        apply_tab_order(win.tabbar, win.views, win.tab_index, [2, 1])
        self.assertEqual([win.tabbar.tabData(i) for i in range(2)], [2, 1])

        win.views[1].pinned = True
        apply_tab_order(win.tabbar, win.views, win.tab_index, [2, 1])
        self.assertEqual([win.tabbar.tabData(i) for i in range(2)], [1, 2])

    def test_tab_dropdown_has_padded_layout_and_six_text_actions(self):
        from rama.tab_ui import _TabListDialog
        from rama.popups import TabsDropdown
        from PySide6.QtWidgets import QFrame

        parent = QWidget()
        dialog = _TabListDialog(
            parent, "Tabs", [], lambda _value: None, "No tabs")
        self.addCleanup(parent.close)
        self.addCleanup(dialog.close)
        utility_buttons = dialog.findChildren(QPushButton, "tabUtilityButton")
        self.assertEqual(len(utility_buttons), 2)

        class FakeTabBar:
            def count(self):
                return 0

            def currentIndex(self):
                return -1

        class FakeWindow(QWidget):
            views = {}
            tab_groups = {}
            tabbar = FakeTabBar()

            def view_at(self, _index):
                return None

            def new_tab(self):
                pass

        window = FakeWindow()
        dropdown = TabsDropdown(window)
        self.addCleanup(dropdown.close)
        pill = dropdown.findChild(QFrame, "tabActionsPill")
        self.assertIsNotNone(pill)
        self.assertEqual(len(pill.findChildren(QPushButton)), 6)
        self.assertEqual(
            len(pill.findChildren(QPushButton, "tabUtilityButton")), 5)
        self.assertEqual(dropdown.close_all.parentWidget(), pill)
        self.assertEqual(
            dropdown.outer.contentsMargins().left(), 22)
        self.assertEqual(
            dropdown.grid.contentsMargins().left(), 8)
        from rama.themes import QSS
        self.assertIn(
            "QPushButton#tabUtilityButton:hover, QPushButton#tabUtilityDanger:hover",
            QSS)
        self.assertIn("background: $button_hover_surface", QSS)
        self.assertIn("QFrame#tabActionsPill", QSS)
        from rama.squircle import SquircleFrame
        self.assertIsInstance(pill, SquircleFrame)

    def test_vertical_tabs_are_wider_squircle_pills_with_global_collapse(self):
        from rama.tab_ui import VerticalTabsPanel
        from rama.squircle import SquircleFrame

        window = _Window()
        window.tab_groups = {"Work": {"collapsed": False}}
        window.get_tab_group_color = lambda _group: "#4f7cff"
        window.current_view = lambda: window.view_at(
            window.tabbar.currentIndex())
        window.new_tab = lambda: None
        panel = VerticalTabsPanel(window)
        self.addCleanup(panel.close)
        panel.rebuild()

        self.assertIsInstance(panel, SquircleFrame)
        self.assertGreaterEqual(panel.minimumWidth(), 266)
        from rama.tab_ui import TAB_ROLE
        top_level = [
            panel.tree.topLevelItem(i)
            for i in range(panel.tree.topLevelItemCount())
        ]
        self.assertFalse(any(item.text(0) == "Tabs" for item in top_level))
        self.assertTrue(any(item.data(0, TAB_ROLE) is not None
                            for item in top_level))
        self.assertTrue(any(item.childCount() > 0 for item in top_level))
        from rama.themes import QSS
        self.assertIn("QTreeWidget#verticalTabsList::item {", QSS)
        self.assertIn("border-radius: 14px", QSS)
        self.assertIsNotNone(
            panel.findChild(QToolButton, "verticalTabsExpandAll"))
        self.assertIsNone(panel.findChild(QPushButton, "verticalTabsNewTab"))
        self.assertIs(panel.expand_all.parentWidget(), panel)
        self.assertGreater(panel.tree.topLevelItemCount(), 0)
        def expandable_items():
            return [
                panel.tree.topLevelItem(i)
                for i in range(panel.tree.topLevelItemCount())
                if panel.tree.topLevelItem(i).childCount() > 0
            ]

        panel.expand_all.click()
        self.assertTrue(all(
            not item.isExpanded() for item in expandable_items()))
        self.assertEqual(panel.expand_all.text(), "▸")
        panel.expand_all.click()
        self.assertTrue(all(
            item.isExpanded() for item in expandable_items()))


if __name__ == "__main__":
    unittest.main()
