"""Process-scoped browser services shared by windows and utility interfaces."""
import os

from PySide6.QtCore import QObject, QTimer, Signal

from . import memory_policy, state
from .performance import UiPerformanceRecorder


class BrowserResourceManager(QObject):
    snapshot_changed = Signal(object)

    def __init__(self, app, interval_ms=30_000):
        super().__init__(app)
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.sample)
        self._timer.start()
        self._last_snapshot = None

    def snapshot(self):
        pressure = memory_policy.system_memory_pressure()
        try:
            import psutil
        except ImportError:
            process_rss = tree_rss = available = None
        else:
            process_rss = tree_rss = available = None
            try:
                process = psutil.Process(os.getpid())
                process_rss = process.memory_info().rss
                tree_rss = process_rss
                for child in process.children(recursive=True):
                    try:
                        tree_rss += child.memory_info().rss
                    except psutil.Error:
                        continue
            except psutil.Error:
                process_rss = tree_rss = None
            try:
                available = psutil.virtual_memory().available
            except psutil.Error:
                available = None
        windows = [window for window in state.WINDOWS
                   if not getattr(window, "_closing", False)]
        views = [view for window in windows
                 for view in getattr(window, "views", {}).values()]
        materialized = sum(callable(getattr(view, "page", None)) for view in views)
        discarded = sum(
            bool(getattr(view, "_memory_discarded", False)) for view in views)
        return {
            "pressure": (
                "unavailable" if pressure is None else
                "low" if pressure else "normal"),
            "system_available_bytes": available,
            "process_rss_bytes": process_rss,
            "process_tree_rss_bytes": tree_rss,
            "windows": len(windows),
            "tabs": len(views),
            "materialized_tabs": materialized,
            "deferred_tabs": len(views) - materialized,
            "discarded_tabs": discarded,
        }

    def sample(self):
        self._last_snapshot = self.snapshot()
        self.snapshot_changed.emit(self._last_snapshot)
        if self._last_snapshot["pressure"] == "low":
            for window in tuple(state.WINDOWS):
                if not getattr(window, "_closing", False):
                    window._check_memory_pressure()
        return self._last_snapshot

    def stop(self):
        self._timer.stop()


class BrowserServices:
    """Owns process-scoped services; windows borrow them rather than duplicating them."""

    def __init__(self, app):
        self.performance = UiPerformanceRecorder(app)
        self.resources = BrowserResourceManager(app)

    def stop(self):
        self.performance.stop()
        self.resources.stop()
