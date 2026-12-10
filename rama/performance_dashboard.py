"""Focused Qt Quick pilot for opt-in timing and browser resource metrics."""
import os
from pathlib import Path

from PySide6.QtCore import QObject, Property, QTimer, Qt, Signal, Slot, QUrl
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QVBoxLayout

from . import state


class PerformanceDashboardBackend(QObject):
    changed = Signal()

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services
        self._resources = services.resources.snapshot()
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(1000)
        self._refresh_timer.timeout.connect(self.refresh)

    @Property(str, notify=changed)
    def capture_status(self):
        return "Capturing numeric samples" if self.services.performance.enabled \
            else "Capture paused"

    @Property(str, notify=changed)
    def capture_action(self):
        return "Pause capture" if self.services.performance.enabled \
            else "Start capture"

    @Property(str, notify=changed)
    def paint_summary(self):
        return self._format(
            self.services.performance.report()[
                "top_level_window_paint_interval_ms"])

    @Property(str, notify=changed)
    def interaction_summary(self):
        return self._format(
            self.services.performance.report()[
                "interaction_to_next_widget_paint_ms"])

    @Property(str, notify=changed)
    def frame_summary(self):
        return self._format(
            self.services.performance.report()["qt_quick_frame_swap_interval_ms"])

    @Property(str, notify=changed)
    def resource_summary(self):
        available = self._resources.get("system_available_bytes")
        rss = self._resources.get("process_tree_rss_bytes")
        return (
            f"System available: {self._size(available)}   ·   "
            f"Rama process tree: {self._size(rss)}"
        )

    @Property(str, notify=changed)
    def tab_summary(self):
        return (
            f"{self._resources.get('tabs', 0)} tabs across "
            f"{self._resources.get('windows', 0)} windows   ·   "
            f"{self._resources.get('materialized_tabs', 0)} active views   ·   "
            f"{self._resources.get('deferred_tabs', 0)} deferred   ·   "
            f"{self._resources.get('discarded_tabs', 0)} discarded"
        )

    @Property(str, notify=changed)
    def pressure_status(self):
        return "Memory pressure: " + self._resources.get("pressure", "unavailable")

    @Property(str, notify=changed)
    def background_color(self):
        return state.THEME.get("bg", "#f4f6f8")

    @Property(str, notify=changed)
    def card_color(self):
        return state.THEME.get("card", "#ffffff")

    @Property(str, notify=changed)
    def text_color(self):
        return state.THEME.get("text", "#252a30")

    @Property(str, notify=changed)
    def dim_color(self):
        return state.THEME.get("dim", "#616873")

    @Property(str, notify=changed)
    def border_color(self):
        return state.THEME.get("border", "#c5cbd3")

    @Property(str, notify=changed)
    def accent_color(self):
        return state.THEME.get("accent", "#2463eb")

    @staticmethod
    def _size(value):
        if value is None:
            return "unavailable"
        value = float(value)
        for unit in ("B", "KiB", "MiB", "GiB"):
            if value < 1024 or unit == "GiB":
                return f"{value:.1f} {unit}"
            value /= 1024
        return "unavailable"

    @staticmethod
    def _format(summary):
        if not summary["count"]:
            return "No samples yet"
        return (
            f"p50 {summary['p50_ms']:.1f} ms  ·  "
            f"p95 {summary['p95_ms']:.1f} ms  ·  "
            f"n={summary['count']}"
        )

    @Slot()
    def refresh(self):
        self._resources = self.services.resources.snapshot()
        self.changed.emit()

    @Slot()
    def toggle_capture(self):
        if self.services.performance.enabled:
            self.services.performance.stop()
        else:
            self.services.performance.start()
        self.changed.emit()

    @Slot()
    def clear_samples(self):
        self.services.performance.clear()
        self.changed.emit()

    @Slot()
    def export_report(self):
        path, _ = QFileDialog.getSaveFileName(
            None, "Save numeric performance report",
            os.path.expanduser("~/rama-performance.json"),
            "JSON report (*.json)",
        )
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        try:
            self.services.performance.export(path)
        except OSError as exc:
            QMessageBox.warning(
                None, "Report could not be saved",
                f"The performance report could not be written:\n{exc}",
            )
            return
        QMessageBox.information(
            None, "Report saved", "The numeric-only performance report was saved.")


class PerformanceDashboard(QDialog):
    def __init__(self, parent, services):
        super().__init__(parent)
        self.setWindowTitle("Rama Performance & Resources")
        self.setAccessibleName("Rama performance and resources dashboard")
        self.setMinimumSize(720, 500)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.backend = PerformanceDashboardBackend(services, self)
        self.quick = QQuickWidget(self)
        self.quick.setResizeMode(QQuickWidget.ResizeMode.SizeRootObjectToView)
        self.quick.rootContext().setContextProperty("backend", self.backend)
        self.quick.setSource(QUrl.fromLocalFile(
            str(Path(__file__).with_name("performance_dashboard.qml"))))
        if self.quick.status() == QQuickWidget.Status.Error:
            errors = "\n".join(error.toString() for error in self.quick.errors())
            raise RuntimeError(f"Qt Quick performance dashboard failed to load:\n{errors}")
        layout.addWidget(self.quick)
        self.backend._refresh_timer.start()
        quick_window = self.quick.quickWindow()
        if quick_window is not None:
            quick_window.frameSwapped.connect(
                services.performance.record_quick_frame,
                Qt.ConnectionType.QueuedConnection,
            )
        services.performance.start()

    def closeEvent(self, event):
        self.backend._refresh_timer.stop()
        self.backend.services.performance.stop()
        super().closeEvent(event)
