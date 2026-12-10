"""Opt-in, in-memory UI timing samples without recording user content."""
import json
import os
import tempfile
import time
from collections import deque
from weakref import WeakKeyDictionary

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QWidget


class UiPerformanceRecorder(QObject):
    MAX_SAMPLES = 512

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.enabled = False
        self._widget_paint_intervals = deque(maxlen=self.MAX_SAMPLES)
        self._interaction_to_paint = deque(maxlen=self.MAX_SAMPLES)
        self._quick_frame_intervals = deque(maxlen=self.MAX_SAMPLES)
        self._last_window_paint = WeakKeyDictionary()
        self._last_quick_frame = None
        self._pending_interaction = WeakKeyDictionary()

    def start(self):
        if self.enabled:
            return
        self.enabled = True
        self.app.installEventFilter(self)

    def stop(self):
        if not self.enabled:
            return
        self.app.removeEventFilter(self)
        self.enabled = False
        self._last_window_paint.clear()
        self._pending_interaction.clear()
        self._last_quick_frame = None

    def clear(self):
        self._widget_paint_intervals.clear()
        self._interaction_to_paint.clear()
        self._quick_frame_intervals.clear()
        self._last_window_paint.clear()
        self._pending_interaction.clear()
        self._last_quick_frame = None

    def eventFilter(self, watched, event):
        if not self.enabled or not isinstance(watched, QWidget):
            return False
        try:
            window = watched.window()
        except RuntimeError:
            return False
        now = time.perf_counter()
        event_type = event.type()
        if event_type == QEvent.Type.Paint:
            interaction = self._pending_interaction.pop(window, None)
            if interaction is not None and now - interaction <= 5:
                self._interaction_to_paint.append((now - interaction) * 1000)
            if watched is window:
                previous = self._last_window_paint.get(window)
                if previous is not None:
                    self._widget_paint_intervals.append((now - previous) * 1000)
                self._last_window_paint[window] = now
        elif event_type in (
                QEvent.Type.KeyPress, QEvent.Type.MouseButtonPress,
                QEvent.Type.Wheel, QEvent.Type.TouchBegin):
            self._pending_interaction[window] = now
        return False

    def record_quick_frame(self):
        if not self.enabled:
            return
        now = time.perf_counter()
        if self._last_quick_frame is not None:
            self._quick_frame_intervals.append(
                (now - self._last_quick_frame) * 1000)
        self._last_quick_frame = now

    @staticmethod
    def _summary(samples):
        if not samples:
            return {"count": 0, "p50_ms": None, "p95_ms": None, "max_ms": None}
        ordered = sorted(samples)
        return {
            "count": len(ordered),
            "p50_ms": ordered[int((len(ordered) - 1) * 0.50)],
            "p95_ms": ordered[int((len(ordered) - 1) * 0.95)],
            "max_ms": ordered[-1],
        }

    def report(self):
        return {
            "measurement_scope": (
                "Numeric timings only. No URLs, page text, input values, or "
                "widget names are captured."),
            "capture_enabled": self.enabled,
            "top_level_window_paint_interval_ms": self._summary(
                self._widget_paint_intervals),
            "interaction_to_next_widget_paint_ms": self._summary(
                self._interaction_to_paint),
            "qt_quick_frame_swap_interval_ms": self._summary(
                self._quick_frame_intervals),
        }

    def export(self, path):
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=".rama-performance-", dir=directory)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(self.report(), stream, indent=2)
                stream.write("\n")
            os.replace(temporary, path)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
