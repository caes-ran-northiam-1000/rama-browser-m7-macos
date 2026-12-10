"""Tests for the search-only start page and toolbar overflow."""
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QSettings, QTimer, QUrl
from PySide6.QtWidgets import (
    QApplication, QLabel, QLineEdit, QToolBar, QToolButton,
)


class BrowserUiFeatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from rama import state
        cls.state = state
        cls._old = {key: getattr(state, key) for key in ("S", "THEME")}
        cls._tmp = tempfile.TemporaryDirectory()

    @classmethod
    def tearDownClass(cls):
        for key, value in cls._old.items():
            setattr(cls.state, key, value)
        cls._tmp.cleanup()

    def setUp(self):
        self.state.S = QSettings(
            os.path.join(self._tmp.name, "ui.ini"), QSettings.Format.IniFormat)
        self.state.S.clear()
        self.state.THEME = {
            "panel": "#ffffff", "card": "#eeeeee", "text": "#111111",
            "dim": "#666666", "accent": "#3366cc", "border": "#cccccc",
        }

    def test_homepage_mapping_uses_each_engine_home_not_search_results(self):
        from rama.config import SEARCH_ENGINES, SEARCH_ENGINE_HOMEPAGES
        from rama.util import home_url

        self.assertEqual(set(SEARCH_ENGINE_HOMEPAGES), set(SEARCH_ENGINES))
        for engine, homepage in SEARCH_ENGINE_HOMEPAGES.items():
            with self.subTest(engine=engine):
                self.state.S.setValue("engine", engine)
                self.assertEqual(home_url(), homepage)
                self.assertNotEqual(homepage, SEARCH_ENGINES[engine])

        self.state.S.setValue("home", "https://legacy-home.example/")
        self.state.S.setValue("engine", "Unknown")
        self.assertEqual(home_url(), SEARCH_ENGINE_HOMEPAGES["Google"])

    def test_new_tab_and_home_action_load_selected_engine_homepage(self):
        from rama.browser import BrowserWindow
        from rama.config import SEARCH_ENGINE_HOMEPAGES
        from rama.util import home_url

        self.state.S.setValue("engine", "Brave")
        tab_window = SimpleNamespace(add_tab=mock.Mock())
        BrowserWindow.new_tab(tab_window)
        tab_window.add_tab.assert_called_once_with(
            url=SEARCH_ENGINE_HOMEPAGES["Brave"])

        view = object()
        home_window = SimpleNamespace(
            current_view=lambda: view,
            show_web=mock.Mock(),
            _load_into=mock.Mock(),
        )
        BrowserWindow.go_home(home_window)
        home_window._load_into.assert_called_once_with(view, home_url())

    def test_toolbar_widgets_receive_accessible_names_from_navigation_labels(self):
        from PySide6.QtWidgets import QToolBar, QToolButton
        from rama.browser import BrowserWindow

        toolbar = QToolBar()
        window = SimpleNamespace(nav_buttons={})
        button = QToolButton()
        BrowserWindow._add_nav_widget(window, toolbar, "downloads", "Downloads", button)
        self.assertEqual(button.accessibleName(), "Downloads")

    def test_explicit_blank_tab_still_renders_without_custom_home_ui(self):
        from rama.browser import BrowserWindow

        view = SimpleNamespace(setHtml=mock.Mock())
        BrowserWindow.show_blank(SimpleNamespace(), view)
        page, url = view.setHtml.call_args.args
        self.assertIn("height:100%", page)
        self.assertEqual(url.toString(), "rama://blank/")
        self.assertTrue(view.is_start)
        self.assertTrue(view.is_blank)

    def test_password_save_waits_for_same_origin_success_and_discards_failure(self):
        from rama.browser import BrowserWindow
        from PySide6.QtWidgets import QWidget

        view = QWidget()
        view.url = lambda: QUrl("https://login.example.test/signin")
        self.addCleanup(view.deleteLater)
        window = SimpleNamespace(
            private=False,
            _last_offer=None,
            offer_save=mock.Mock(),
        )
        old_passwords = self.state.PASSWORDS
        old_settings = self.state.S
        self.state.PASSWORDS = SimpleNamespace(available=True)
        self.state.S = QSettings(
            os.path.join(self._tmp.name, "passwords.ini"), QSettings.Format.IniFormat)
        self.addCleanup(setattr, self.state, "PASSWORDS", old_passwords)
        self.addCleanup(setattr, self.state, "S", old_settings)

        BrowserWindow.queue_password_candidate(
            window, view, "https://login.example.test", "person", "secret")
        window.offer_save.assert_not_called()
        BrowserWindow.confirm_password_candidate(
            window, view, "https://login.example.test", True)
        self.assertIsNone(view._password_candidate)
        window.offer_save.assert_not_called()

        BrowserWindow.queue_password_candidate(
            window, view, "https://login.example.test", "person", "secret")
        BrowserWindow.confirm_password_candidate(
            window, view, "https://login.example.test", False)
        self.assertIsNone(view._password_candidate)
        window.offer_save.assert_called_once_with(
            "https://login.example.test", "person", "secret")

    def test_password_save_rejects_cross_origin_and_private_candidates(self):
        from rama.browser import BrowserWindow
        from PySide6.QtWidgets import QWidget

        view = QWidget()
        view.url = lambda: QUrl("https://other.example.test/")
        self.addCleanup(view.deleteLater)
        window = SimpleNamespace(private=False)
        old_passwords = self.state.PASSWORDS
        self.state.PASSWORDS = SimpleNamespace(available=True)
        self.addCleanup(setattr, self.state, "PASSWORDS", old_passwords)
        BrowserWindow.queue_password_candidate(
            window, view, "https://login.example.test", "person", "secret")
        self.assertFalse(hasattr(view, "_password_candidate"))
        window.private = True
        view.url = lambda: QUrl("https://login.example.test/")
        BrowserWindow.queue_password_candidate(
            window, view, "https://login.example.test", "person", "secret")
        self.assertFalse(hasattr(view, "_password_candidate"))

    def test_remembered_site_permissions_are_profile_scoped(self):
        from rama.browser import BrowserWindow

        class FakeMessageBox:
            instances = []

            class ButtonRole:
                AcceptRole = 1
                RejectRole = 2

            def __init__(self, _parent):
                self.allow = object()
                self.instances.append(self)

            def setWindowTitle(self, _title):
                pass

            def setText(self, _text):
                pass

            def setCheckBox(self, _checkbox):
                pass

            def addButton(self, text, _role):
                return self.allow if text == "Allow" else object()

            def exec(self):
                pass

            def clickedButton(self):
                return self.allow

        with mock.patch("rama.browser.QMessageBox", FakeMessageBox):
            first = SimpleNamespace(private=False, profile_id="work-profile")
            self.assertTrue(BrowserWindow.ask_permission(
                first, QUrl("https://camera.example.test/"), "Geolocation"))
            second = SimpleNamespace(private=False, profile_id="personal-profile")
            self.assertTrue(BrowserWindow.ask_permission(
                second, QUrl("https://camera.example.test/"), "Geolocation"))
        self.assertEqual(len(FakeMessageBox.instances), 2)
        stored = self.state.S.value("profile_perms", type=str)
        self.assertIn("work-profile", stored)
        self.assertIn("camera.example.test|Geolocation", stored)
        self.assertNotIn("camera.example.test|Geolocation", "{}")

    def test_profile_avatar_is_round(self):
        from PySide6.QtGui import QPixmap
        from rama.popups import avatar_pixmap

        avatar = avatar_pixmap("Rama", "#3366cc", 40)
        self.assertIsInstance(avatar, QPixmap)
        self.assertEqual(avatar.toImage().pixelColor(0, 0).alpha(), 0)
        self.assertGreater(avatar.toImage().pixelColor(40, 40).alpha(), 0)

    def test_toolbar_theme_fill_is_opaque_in_solid_and_gradient_themes(self):
        from rama.themes import apply_theme

        self.state.S.setValue("theme", "light")
        self.state.S.setValue("accent_gradient_enabled", False)
        apply_theme()
        self.assertEqual(self.state.THEME["toolbar_fill"],
                         self.state.THEME["bg"])
        self.assertNotIn("rgba(", self.state.THEME["toolbar_fill"])
        self.assertIn(
            "QToolBar#RamaToolbar { background: " +
            self.state.THEME["bg"] + ";", self.app.styleSheet())
        self.assertNotIn("rgba(", self.app.styleSheet())

        self.state.S.setValue("accent_gradient_enabled", True)
        self.state.S.setValue("accent_gradient_start", "#0A84FF")
        self.state.S.setValue("accent_gradient_end", "#8B5CF6")
        apply_theme()
        self.assertNotIn("qlineargradient", self.state.THEME["toolbar_fill"])
        self.assertIn("qlineargradient", self.state.THEME["accent_fill"])
        self.assertEqual(self.state.THEME["scroll"], "#aeb6c1")
        self.state.S.setValue("accent_gradient_enabled", False)
        apply_theme()

    def test_light_and_dark_palettes_use_opaque_ordered_surfaces(self):
        from PySide6.QtGui import QColor
        from rama.themes import PALETTES, apply_theme

        def contrast_ratio(first, second):
            def luminance(color):
                values = [
                    getattr(color, channel)() / 255
                    for channel in ("red", "green", "blue")
                ]
                linear = [
                    value / 12.92 if value <= 0.04045
                    else ((value + 0.055) / 1.055) ** 2.4
                    for value in values
                ]
                return sum(weight * value for weight, value in zip(
                    (0.2126, 0.7152, 0.0722), linear))

            high, low = sorted(
                (luminance(QColor(first)), luminance(QColor(second))),
                reverse=True)
            return (high + 0.05) / (low + 0.05)

        for mode in ("light", "dark"):
            self.state.S.setValue("theme", mode)
            apply_theme()
            palette = self.state.THEME
            with self.subTest(mode=mode):
                for key in ("bg", "panel", "card", "text", "dim",
                            "accent", "btn", "border"):
                    self.assertEqual(QColor(palette[key]).alpha(), 255)
                self.assertGreaterEqual(
                    contrast_ratio(palette["text"], palette["bg"]), 4.5)
                self.assertGreaterEqual(
                    contrast_ratio(palette["dim"], palette["bg"]), 4.5)
                self.assertEqual(palette["toolbar_fill"], palette["bg"])
                if mode == "light":
                    self.assertGreater(
                        QColor(palette["bg"]).lightness(),
                        QColor(palette["text"]).lightness())
                    self.assertEqual(QColor(palette["card"]).name(), "#ffffff")
                else:
                    self.assertLess(
                        QColor(palette["bg"]).lightness(),
                        QColor(palette["panel"]).lightness())
                    self.assertLess(
                        QColor(palette["panel"]).lightness(),
                        QColor(palette["card"]).lightness())
        self.assertIn("QToolButton:focus", self.app.styleSheet())
        self.assertIn("light", PALETTES)
        self.state.S.setValue("theme", "light")
        apply_theme()

    def test_rama_scrollbar_hides_native_and_webpage_scrollbars(self):
        from rama.profiles import scrollbar_theme_script
        from rama.themes import apply_theme

        self.state.S.setValue("theme", "light")
        self.state.S.setValue("accent_gradient_enabled", False)
        apply_theme()
        stylesheet = self.app.styleSheet()
        self.assertIn("max-width: 0px; max-height: 0px", stylesheet)

        script = scrollbar_theme_script()
        self.assertIn("scrollbar-width: none !important", script)
        self.assertIn("::-webkit-scrollbar", script)
        self.assertIn("display: none !important", script)
        self.assertIn("RAMA_SCROLL:", script)
        self.assertIn("!important", script)
        apply_theme()

    def test_rama_scrollbar_tracks_content_size_and_scroll_position(self):
        from rama.scrollbar import RamaScrollbar

        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QWidget
        from types import SimpleNamespace

        window = QWidget()
        window.resize(900, 700)
        view = SimpleNamespace(
            width=lambda: 800, height=lambda: 500,
            rect=lambda: QRect(0, 0, 800, 500),
            mapTo=lambda _parent, _point: QPoint(40, 100),
        )
        window.current_view = lambda: view
        scrollbar = RamaScrollbar(window)
        metrics = {
            "position": 500, "maximum": 900, "client": 500,
            "content": 1400, "target": "nested",
            "rect": {"x": 100, "y": 50, "width": 400, "height": 300},
            "viewportWidth": 800, "viewportHeight": 500,
            "active": False, "edge": 0,
        }
        scrollbar.update_metrics(metrics)
        self.assertFalse(scrollbar.isHidden())
        self.assertEqual(scrollbar._display_thumb()[:2], (10.0, 10.0))
        metrics["active"] = True
        scrollbar.update_metrics(metrics)
        self.assertFalse(scrollbar.isHidden())
        self.assertEqual(scrollbar.x(), 40 + 500 - scrollbar.WIDTH + scrollbar.EDGE_MARGIN)
        self.assertEqual(scrollbar.y(), 150)
        self.assertEqual(scrollbar.height(), 300)
        self.assertLess(scrollbar.thumb_height, scrollbar.height())
        self.assertGreater(scrollbar.thumb_top, 0)
        scrollbar._animate_expansion(False)
        self.assertEqual(scrollbar._expansion_animation.duration(), 440)
        self.assertEqual(scrollbar.WIDTH, 58)
        self.assertEqual(scrollbar.THUMB_WIDTH, 51)
        self.assertEqual(scrollbar.MAX_HEIGHT, 490)
        self.assertEqual(scrollbar.MIN_THUMB_HEIGHT, 48)
        self.assertEqual(scrollbar.HIDE_DELAY, 500)
        self.assertEqual(scrollbar.COLLAPSE_DURATION, 440)
        scrollbar._set_expansion(1.0)
        self.assertEqual(scrollbar._display_thumb()[0], 51)
        short_thumb = scrollbar.thumb_height
        metrics.update({
            "position": 500, "maximum": 1900, "client": 500,
            "content": 2400,
        })
        scrollbar.update_metrics(metrics)
        self.assertLess(scrollbar.thumb_height, short_thumb)
        metrics.update({"position": 0, "edge": -1})
        scrollbar.update_metrics(metrics)
        self.assertFalse(hasattr(scrollbar, "_edge_bounce_animation"))
        scrollbar._hide_transient()
        self.assertFalse(scrollbar.isHidden())
        self.assertEqual(scrollbar._expansion_animation.duration(), 440)
        scrollbar.resize_overlay()
        self.state.THEME["name"] = "light"
        self.assertEqual(scrollbar.thumb_color().alpha(), 255)
        self.state.THEME["name"] = "dark"
        self.assertEqual(scrollbar.thumb_color().alpha(), 255)
        self.state.THEME["name"] = "light"
        window.close()

    def test_rama_scrollbar_activity_detects_slowdown_and_acceleration(self):
        from rama.scrollbar import _activity_transition

        owner = SimpleNamespace(
            _last_activity_time=None,
            _last_activity_position=0.0,
            _last_scroll_speed=0.0,
            _activity_collapsing=False,
        )
        with mock.patch(
                "rama.scrollbar.time.monotonic",
                side_effect=[1.0, 1.1, 1.2, 1.3, 1.4]):
            self.assertEqual(_activity_transition(owner, 0), "expand")
            self.assertEqual(_activity_transition(owner, 100), "expand")
            self.assertIsNone(_activity_transition(owner, 150))
            self.assertIsNone(_activity_transition(owner, 175))
            self.assertEqual(_activity_transition(owner, 250), "expand")

    def test_native_app_scroll_areas_get_local_transient_rama_scrollbars(self):
        from rama.scrollbar import NativeRamaScrollbar
        from PySide6.QtWidgets import QScrollArea, QWidget

        area = QScrollArea()
        area.resize(300, 220)
        content = QWidget()
        content.setMinimumHeight(900)
        area.setWidget(content)
        area.show()
        self.app.processEvents()
        bar = area.verticalScrollBar()
        bar.setRange(0, 700)
        bar.setPageStep(200)
        overlay = NativeRamaScrollbar(area, bar)
        overlay._on_value_changed(120)
        self.assertFalse(overlay.isHidden())
        self.assertEqual(overlay.WIDTH, 58)
        self.assertEqual(overlay.THUMB_WIDTH, 51)
        self.assertEqual(overlay.MAX_HEIGHT, 490)
        self.assertLess(overlay._visual_height, overlay.height())
        expected_x = (
            area.viewport().mapTo(area, area.viewport().rect().topLeft()).x()
            + area.viewport().width() - overlay.WIDTH + overlay.EDGE_MARGIN
        )
        self.assertEqual(
            overlay.x(), min(expected_x, area.width() - overlay.WIDTH))
        self.assertFalse(hasattr(overlay, "_edge_bounce_animation"))
        overlay._hide_transient()
        self.assertFalse(overlay.isHidden())
        self.assertEqual(overlay._expansion_animation.duration(), 440)
        area.resize(300, 700)
        self.app.processEvents()
        overlay._update_geometry()
        self.assertEqual(overlay.height(), overlay.MAX_HEIGHT)
        area.close()

    def test_navigation_manager_warns_when_selected_buttons_exceed_capacity(self):
        from PySide6.QtWidgets import QMessageBox
        from rama.navigation_ui import NavigationButtonEditor

        editor = NavigationButtonEditor(
            [("one", "One", 60, True), ("two", "Two", 60, True)],
            available_width=100)
        self.addCleanup(editor.close)
        with mock.patch.object(QMessageBox, "information") as warning:
            editor._save()
        warning.assert_called_once()
        self.assertEqual(warning.call_args.args[1], "Navigation bar is full")
        self.assertFalse(editor.result())

    def test_navigation_manager_allows_many_buttons_when_width_is_available(self):
        from rama.navigation_ui import NavigationButtonEditor

        buttons = [(str(i), f"Button {i}", 30, True) for i in range(9)]
        editor = NavigationButtonEditor(buttons, available_width=1000)
        self.addCleanup(editor.close)
        editor._save()
        self.assertTrue(editor.result())

    def test_close_surface_only_warns_for_dirty_page_and_goes_back(self):
        from rama.browser import BrowserWindow
        from PySide6.QtWidgets import QMessageBox

        class Panel:
            allow_close = False

            def confirm_close(self):
                return self.allow_close

        panel = Panel()
        window = SimpleNamespace(
            find_bar=SimpleNamespace(isVisible=lambda: False),
            pages=SimpleNamespace(currentWidget=lambda: panel),
            web_container=object(), show_web=mock.Mock(),
        )
        BrowserWindow.close_active_surface(window)
        window.show_web.assert_not_called()
        panel.allow_close = True
        BrowserWindow.close_active_surface(window)
        window.show_web.assert_called_once()

        dirty_state = {"value": False}

        def run_js(_script, callback):
            callback(dirty_state["value"])

        view = SimpleNamespace(page=lambda: SimpleNamespace(runJavaScript=run_js))
        window.pages.currentWidget = lambda: window.web_container
        window._global_search = None
        window.current_view = lambda: view
        window.go_back = mock.Mock()
        window._back_after_dirty_check = (
            lambda dirty: BrowserWindow._back_after_dirty_check(window, dirty))
        with mock.patch.object(QMessageBox, "question") as question:
            BrowserWindow.close_active_surface(window)
        question.assert_not_called()
        window.go_back.assert_called_once()

        dirty_state["value"] = True
        with mock.patch.object(
                QMessageBox, "question",
                return_value=QMessageBox.StandardButton.Yes) as question:
            BrowserWindow.close_active_surface(window)
        self.assertIn("unsaved changes", question.call_args.args[2])
        self.assertEqual(window.go_back.call_count, 2)

    def test_navigation_manager_only_shows_apps_in_one_rounded_panel(self):
        from rama.navigation_ui import NavigationButtonEditor
        from PySide6.QtWidgets import QFrame, QStackedWidget

        editor = NavigationButtonEditor([
            ("notes", "Notes", 40, True, "Apps"),
            ("settings", "Settings", 40, True, "Apps"),
            ("reader", "Reader", 40, True, "Navigation Controls"),
        ])
        self.addCleanup(editor.close)
        self.assertEqual(set(editor.checkboxes), {"notes", "settings", "reader"})
        self.assertIsInstance(editor.surface, QFrame)
        self.assertEqual(editor.windowTitle(), "Navigation Bar")
        self.assertIsInstance(editor.pages, QStackedWidget)
        self.assertEqual(
            editor.surface.findChild(QLabel, "navigationAppsTitle").text(),
            "Apps")
        self.assertEqual(set(editor.launch_buttons), {"notes", "settings"})
        self.assertTrue(all(
            button.objectName() == "navigationAppPill"
            for button in editor.launch_buttons.values()))
        self.assertIs(
            editor.launch_buttons["notes"].parentWidget().parentWidget(),
            editor.apps_host)
        self.assertEqual(editor.manage_button.text(), "Manage Navigation Bar")
        editor.manage_button.click()
        self.assertIs(editor.pages.currentWidget(), editor.manage_surface)
        self.assertEqual(editor.checkboxes["reader"].objectName(),
                         "navigationManageToggle")
        editor.back_button.click()
        self.assertIs(editor.pages.currentWidget(), editor.surface)

    def test_navigation_manager_app_pill_launches_selected_app(self):
        from rama.navigation_ui import NavigationButtonEditor

        editor = NavigationButtonEditor([
            ("notes", "Notes", 40, True, "Apps"),
            ("reader", "Reader", 40, True, "Functions"),
        ])
        self.addCleanup(editor.close)
        state = {"modal_returned": False, "result": None}
        activated = []
        editor.app_activated.connect(
            lambda key: activated.append((key, state["modal_returned"])))
        QTimer.singleShot(0, editor.launch_buttons["notes"].click)
        state["result"] = editor.exec()
        state["modal_returned"] = True
        self.app.processEvents()
        self.assertEqual(activated, [("notes", True)])
        self.assertTrue(state["result"])
        self.assertTrue(state["modal_returned"])

    def test_apps_menu_builder_exists_for_secondary_features(self):
        from rama.browser import BrowserWindow

        self.assertTrue(hasattr(BrowserWindow, "_build_apps_menu"))
        self.assertFalse(hasattr(BrowserWindow, "_show_nav_overflow"))

    def test_shell_chrome_hooks_exist(self):
        from rama.browser import BrowserWindow
        from rama_shell import AppShell

        self.assertTrue(issubclass(BrowserWindow, AppShell))
        for hook in ("setup", "build_drawer_body", "build_main_page",
                     "on_ready", "_build_nav_widgets", "_build_content"):
            self.assertTrue(callable(getattr(BrowserWindow, hook, None)), hook)

    def test_system_monitor_samples_network_rates_and_cpu(self):
        from rama import system_monitor
        counters = {
            "wifi": SimpleNamespace(bytes_recv=1800, bytes_sent=1000),
        }
        fake_psutil = SimpleNamespace(
            net_io_counters=lambda pernic=True: counters,
            net_if_stats=lambda: {
                "wifi": SimpleNamespace(isup=True, speed=600),
            },
            virtual_memory=lambda: SimpleNamespace(percent=42),
            cpu_percent=lambda interval=None: 23.5,
        )
        with mock.patch.object(system_monitor, "psutil", fake_psutil):
            first, previous = system_monitor.sample_system(now=10)
            counters["wifi"] = SimpleNamespace(bytes_recv=2800, bytes_sent=1200)
            second, _ = system_monitor.sample_system(previous, now=12)
        self.assertEqual(first["cpu"], 23.5)
        self.assertEqual(second["download"], 500)
        self.assertEqual(second["upload"], 100)
        self.assertEqual(second["interfaces"][0]["speed"], 600)


if __name__ == "__main__":
    unittest.main()
