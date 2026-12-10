"""Tests for macOS trackpad gesture mappings."""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

try:
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtWidgets import QApplication, QWidget
    HAVE_QT = True
except Exception:  # pragma: no cover
    HAVE_QT = False


class _Window(QWidget):
    def __init__(self):
        super().__init__()
        self.view = type("View", (), {"zoomFactor": lambda _self: 1.0})()
        self.tabs_shown = 0
        self.back_count = 0
        self.forward_count = 0
        self.zooms = []
        self.rotations = []

    def show_open_tabs(self):
        self.tabs_shown += 1

    def current_view(self):
        return self.view

    def go_back(self):
        self.back_count += 1

    def go_forward(self):
        self.forward_count += 1

    def zoom(self, delta):
        self.zooms.append(delta)

    def rotate_page(self, delta):
        self.rotations.append(delta)


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class MacGestureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from rama.mac_gestures import MacGestureController
        cls.controller_type = MacGestureController

    def setUp(self):
        self.window = _Window()
        self.controller = self.controller_type(self.window)
        self.addCleanup(self.window.close)

    def test_horizontal_swipes_navigate_forward_and_back(self):
        gesture = Qt.NativeGestureType.SwipeNativeGesture
        no_modifiers = Qt.KeyboardModifier.NoModifier

        self.assertTrue(self.controller.handle_native_gesture(
            gesture, QPointF(), 180, no_modifiers))
        self.assertEqual(self.window.forward_count, 1)
        self.assertTrue(self.controller.handle_native_gesture(
            gesture, QPointF(), 0, no_modifiers))
        self.assertEqual(self.window.back_count, 1)

    def test_command_two_finger_swipe_up_opens_tabs(self):
        gesture = Qt.NativeGestureType.SwipeNativeGesture
        command = Qt.KeyboardModifier.MetaModifier
        self.assertTrue(self.controller.handle_native_gesture(
            gesture, QPointF(), 270, command))
        self.assertEqual(self.window.tabs_shown, 1)

    def test_command_pan_and_wheel_accumulate_until_tabs_threshold(self):
        pan = Qt.NativeGestureType.PanNativeGesture
        command = Qt.KeyboardModifier.MetaModifier
        self.assertTrue(self.controller.handle_native_gesture(
            pan, QPointF(0, -22), 0, command))
        self.assertEqual(self.window.tabs_shown, 0)
        self.assertTrue(self.controller.handle_wheel(
            QPointF(0, -22), QPointF(), command))
        self.assertEqual(self.window.tabs_shown, 1)

    def test_pinch_rotation_and_smart_zoom_dispatch_to_browser(self):
        no_modifiers = Qt.KeyboardModifier.NoModifier
        self.controller.handle_native_gesture(
            Qt.NativeGestureType.ZoomNativeGesture, QPointF(), 0.12, no_modifiers)
        self.controller.handle_native_gesture(
            Qt.NativeGestureType.RotateNativeGesture, QPointF(), 3.5, no_modifiers)
        self.controller.handle_native_gesture(
            Qt.NativeGestureType.SmartZoomNativeGesture, QPointF(), 0, no_modifiers)
        self.assertEqual(self.window.zooms, [0.12, 0])
        self.assertEqual(self.window.rotations, [3.5])

    def test_event_filter_ignores_non_gesture_events_before_widget_lookup(self):
        from PySide6.QtCore import QEvent

        class UnexpectedWidget:
            def window(self):
                raise AssertionError("non-gesture event should be ignored")

        event = QEvent(QEvent.Type.KeyPress)
        self.assertFalse(self.controller.eventFilter(
            UnexpectedWidget(), event))


if __name__ == "__main__":
    unittest.main()
