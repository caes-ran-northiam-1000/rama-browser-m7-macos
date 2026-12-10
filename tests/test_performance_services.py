import json
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QWidget


class PerformanceServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_recorder_keeps_bounded_numeric_only_paint_and_interaction_samples(self):
        from rama.performance import UiPerformanceRecorder

        recorder = UiPerformanceRecorder(self.app)
        widget = QWidget()
        child = QWidget(widget)
        self.addCleanup(widget.close)
        with mock.patch("rama.performance.time.perf_counter",
                        side_effect=[1.0, 1.025, 1.050, 1.075]):
            recorder.start()
            recorder.eventFilter(child, QEvent(QEvent.Type.KeyPress))
            recorder.eventFilter(child, QEvent(QEvent.Type.Paint))
            recorder.eventFilter(widget, QEvent(QEvent.Type.Paint))
            recorder.eventFilter(widget, QEvent(QEvent.Type.Paint))
        report = recorder.report()
        self.assertAlmostEqual(
            report["interaction_to_next_widget_paint_ms"]["p50_ms"], 25)
        self.assertAlmostEqual(
            report["top_level_window_paint_interval_ms"]["p50_ms"], 25)
        self.assertIn("No URLs", report["measurement_scope"])
        self.assertNotIn("private.test", json.dumps(report))
        recorder.stop()

    def test_recorder_exports_atomic_numeric_report(self):
        from rama.performance import UiPerformanceRecorder

        recorder = UiPerformanceRecorder(self.app)
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "performance.json")
            recorder.export(path)
            with open(path, encoding="utf-8") as stream:
                report = json.load(stream)
        self.assertEqual(report["top_level_window_paint_interval_ms"]["count"], 0)
        self.assertFalse(report["capture_enabled"])

    def test_resource_snapshot_reports_counts_without_tab_content(self):
        from rama import state
        from rama.services import BrowserResourceManager

        class FakeWindow:
            _closing = False

            def __init__(self):
                self.views = {
                    1: type("View", (), {"page": lambda self: None})(),
                    2: type("Deferred", (), {"pending": "https://private.test"})(),
                }

        old_windows = state.WINDOWS
        state.WINDOWS = [FakeWindow()]
        self.addCleanup(setattr, state, "WINDOWS", old_windows)
        manager = BrowserResourceManager(self.app)
        self.addCleanup(manager.stop)
        with mock.patch("rama.services.memory_policy.system_memory_pressure",
                        return_value=False):
            report = manager.snapshot()
        self.assertEqual(report["tabs"], 2)
        self.assertEqual(report["materialized_tabs"], 1)
        self.assertEqual(report["deferred_tabs"], 1)
        self.assertNotIn("private.test", json.dumps(report))

    def test_qt_quick_dashboard_loads_and_stops_capture_on_close(self):
        from rama.services import BrowserServices
        from rama.performance_dashboard import PerformanceDashboard

        services = BrowserServices(self.app)
        self.addCleanup(services.stop)
        dashboard = PerformanceDashboard(None, services)
        self.addCleanup(dashboard.close)
        self.assertIsNotNone(dashboard.quick.rootObject())
        self.assertTrue(services.performance.enabled)
        dashboard.close()
        self.assertFalse(services.performance.enabled)


if __name__ == "__main__":
    unittest.main()
