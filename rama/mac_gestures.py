"""macOS trackpad gesture routing for browser windows."""
import time
import math

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtGui import QNativeGestureEvent, QWheelEvent
from PySide6.QtWidgets import QWidget


class MacGestureController(QObject):
    """Maps native macOS gestures to browser navigation and view actions."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self._last_swipe = 0.0
        self._last_swipe_direction = 0
        self._command_scroll_y = 0.0
        self._last_tabs_action = 0.0
        self._refresh_pending = False

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.ChildAdded:
            self._schedule_tree_refresh()
            return False
        if event.type() not in (
                QEvent.Type.NativeGesture, QEvent.Type.Wheel):
            return False
        if not self._belongs_to_window(watched):
            return False
        if isinstance(event, QNativeGestureEvent):
            handled = self.handle_native_gesture(
                event.gestureType(), event.delta(), event.value(),
                event.modifiers())
        elif isinstance(event, QWheelEvent):
            handled = self.handle_wheel(event.pixelDelta(), event.angleDelta(),
                                        event.modifiers())
        else:
            return False
        if handled:
            event.accept()
        return handled

    def install_tree(self):
        """Watch this browser window's widgets without a global app event filter."""
        for widget in (self.window, *self.window.findChildren(QWidget)):
            widget.installEventFilter(self)

    def remove_tree(self):
        for widget in (self.window, *self.window.findChildren(QWidget)):
            widget.removeEventFilter(self)

    def _schedule_tree_refresh(self):
        if self._refresh_pending:
            return
        self._refresh_pending = True
        QTimer.singleShot(0, self._refresh_tree)

    def _refresh_tree(self):
        self._refresh_pending = False
        self.install_tree()

    def _belongs_to_window(self, watched):
        if watched is self.window:
            return True
        if isinstance(watched, QWidget):
            return watched.window() is self.window
        return watched is self.window.windowHandle()

    def handle_native_gesture(self, gesture, delta, value, modifiers):
        meta = bool(modifiers & Qt.KeyboardModifier.MetaModifier)
        if gesture == Qt.NativeGestureType.SwipeNativeGesture:
            angle = math.radians(value % 360)
            dx, dy = math.cos(angle), math.sin(angle)
            if meta and dy < -0.65:
                return self._show_tabs()
            direction = -1 if dx < -0.65 else 1 if dx > 0.65 else 0
            now = time.monotonic()
            if (direction and direction == self._last_swipe_direction
                    and now - self._last_swipe < 0.55):
                return True
            if direction < 0:
                self._last_swipe = now
                self._last_swipe_direction = direction
                self.window.go_forward()
                return True
            if direction > 0:
                self._last_swipe = now
                self._last_swipe_direction = direction
                self.window.go_back()
                return True
        elif gesture == Qt.NativeGestureType.PanNativeGesture and meta:
            return self._accumulate_command_scroll(delta.y())
        elif gesture == Qt.NativeGestureType.ZoomNativeGesture:
            if value:
                view = self.window.current_view()
                if view:
                    scale_delta = max(-0.5, min(0.5, value))
                    self.window.zoom(view.zoomFactor() * scale_delta)
                    return True
        elif gesture == Qt.NativeGestureType.SmartZoomNativeGesture:
            self.window.zoom(0)
            return True
        elif gesture == Qt.NativeGestureType.RotateNativeGesture:
            if value:
                self.window.rotate_page(value)
                return True
        return False

    def handle_wheel(self, pixel_delta, angle_delta, modifiers):
        if not modifiers & Qt.KeyboardModifier.MetaModifier:
            self._command_scroll_y = 0.0
            return False
        dy = pixel_delta.y()
        if not dy:
            dy = angle_delta.y() / 120.0 * 40.0
        return self._accumulate_command_scroll(dy)

    def _accumulate_command_scroll(self, dy):
        if dy >= 0:
            self._command_scroll_y = 0.0
            return False
        self._command_scroll_y += dy
        if self._command_scroll_y > -40:
            return True
        self._command_scroll_y = 0.0
        return self._show_tabs()

    def _show_tabs(self):
        now = time.monotonic()
        if now - self._last_tabs_action < 0.7:
            return True
        self._last_tabs_action = now
        self.window.show_open_tabs()
        return True
