"""Opt-in startup and tab responsiveness probe used by benchmarks/browser_benchmark.py."""
import json
import os
import platform
import tempfile
import time

from PySide6.QtCore import QEvent, QObject, QTimer, qVersion
from PySide6.QtWebEngineCore import qWebEngineChromiumVersion, qWebEngineVersion
from PySide6.QtWidgets import QApplication

from .startup_trace import trace


class StartupBenchmarkProbe(QObject):
    """Measure the first visible frame, tab activation, cached reload, and idle CPU."""

    def __init__(self, app, window, result_path, started_at, gpu_disabled,
                 app_main_started_at=None):
        super().__init__(app)
        self.app = app
        self.window = window
        self.result_path = result_path
        self.started_at = started_at
        self.app_main_started_at = app_main_started_at or started_at
        self.gpu_disabled = gpu_disabled
        self._phase = "waiting_for_first_paint"
        self._finished = False
        self.result = {
            "restored_tabs": window.tabbar.count(),
            "platform": platform.platform(),
            "python": platform.python_version(),
            "qt": qVersion(),
            "qtwebengine": qWebEngineVersion(),
            "chromium": qWebEngineChromiumVersion(),
            "chromium_flags": os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", ""),
            "gpu_acceleration_disabled_by_configuration": bool(gpu_disabled),
            "gpu_acceleration_verified": False,
            "interactive_time_measurement": {
                "measured": False,
                "reason": (
                    "A Qt window paint does not prove that input and navigation "
                    "are ready."),
            },
        }
        window.installEventFilter(self)
        trace("benchmark.probe.installed", tab_count=window.tabbar.count())
        QTimer.singleShot(60_000, self._watchdog)

    def eventFilter(self, watched, event):
        if (watched is self.window and event.type() == QEvent.Type.Paint
                and "first_window_paint_ms" not in self.result):
            elapsed = (time.perf_counter() - self.started_at) * 1000
            self.result["first_window_paint_ms"] = elapsed
            self.result["cold_start_ms"] = elapsed
            self.result["process_to_first_window_paint_ms"] = elapsed
            self.result["app_main_to_first_paint_ms"] = (
                time.perf_counter() - self.app_main_started_at) * 1000
            trace("window.first_paint", elapsed_ms=elapsed)
            try:
                import psutil
                process = psutil.Process(os.getpid())
                self.result["rss_at_first_paint_bytes"] = (
                    process.memory_info().rss)
                self.result["rss_at_first_paint_process_tree_bytes"] = (
                    self._process_tree_rss(psutil))
            except ImportError:
                self.result["rss_at_first_paint_bytes"] = None
                self.result["rss_at_first_paint_process_tree_bytes"] = None
            self._phase = "tab_activation_sweep"
            self._write_report(self.result_path + ".startup", self.result)
            QTimer.singleShot(250, self._measure_tab_switches)
        return False

    def _measure_tab_switches(self):
        count = self.window.tabbar.count()
        original = self.window.tabbar.currentIndex()
        latencies = []
        activation_rss = []
        for index in range(count):
            started = time.perf_counter()
            self.window.tabbar.setCurrentIndex(index)
            self.app.processEvents()
            latencies.append((time.perf_counter() - started) * 1000)
            try:
                import psutil
                activation_rss.append(self._process_tree_rss(psutil))
            except ImportError:
                pass
        self.result["tab_switch_ms"] = latencies
        self.result["tab_switch_median_ms"] = self._percentile(latencies, 0.5)
        self.result["tab_switch_p95_ms"] = self._percentile(latencies, 0.95)
        self.result["rss_peak_during_tab_activation_sweep_bytes"] = (
            max(activation_rss) if activation_rss else None)
        self.result["rss_after_tab_activation_sweep_bytes"] = (
            activation_rss[-1] if activation_rss else None)
        self._phase = "initial_load"
        self._write_report(self.result_path + ".startup", self.result)
        if original >= 0:
            self.window.tabbar.setCurrentIndex(original)
        for view in self.window.views.values():
            if view is not self.window.current_view() and view.loading:
                view.stop()
        current = self.window.current_view()
        if current is None:
            self._finish()
        elif current.loading:
            current.loadFinished.connect(self._start_cached_reload)
        else:
            self._start_cached_reload()

    def _start_cached_reload(self, *_):
        if self._finished or self._phase != "initial_load":
            return
        current = self.window.current_view()
        if current is None:
            self._finish()
            return
        try:
            current.loadFinished.disconnect(self._start_cached_reload)
        except RuntimeError:
            pass
        self.result["initial_load_ms"] = getattr(
            current, "_last_load_duration_ms", None)
        self._phase = "repeat_load"
        self._write_report(self.result_path + ".startup", self.result)
        self._repeat_started = time.perf_counter()
        current.loadFinished.connect(self._cached_reload_finished)
        current.reload()

    def _cached_reload_finished(self, *_):
        if self._finished or self._phase != "repeat_load":
            return
        current = self.window.current_view()
        if current is not None:
            try:
                current.loadFinished.disconnect(self._cached_reload_finished)
            except RuntimeError:
                pass
        self.result["repeat_load_ms"] = (
            time.perf_counter() - self._repeat_started) * 1000
        self._phase = "idle_sample"
        try:
            import psutil
            process = psutil.Process(os.getpid())
            self._idle_cpu = process.cpu_times()
        except ImportError:
            self._idle_cpu = None
            battery = None
        else:
            try:
                battery = psutil.sensors_battery()
            except (AttributeError, OSError):
                battery = None
        self._battery_start_percent = (
            battery.percent if battery is not None else None)
        self.result["battery_plugged"] = (
            battery.power_plugged if battery is not None else None)
        self._idle_started = time.perf_counter()
        QTimer.singleShot(5000, self._finish_idle_sample)

    def _finish_idle_sample(self):
        if self._finished or self._phase != "idle_sample":
            return
        self.result["idle_sample_seconds"] = (
            time.perf_counter() - self._idle_started)
        if self._idle_cpu is not None:
            import psutil
            end = psutil.Process(os.getpid()).cpu_times()
            cpu_seconds = ((end.user + end.system)
                           - (self._idle_cpu.user + self._idle_cpu.system))
            self.result["idle_cpu_percent"] = (
                cpu_seconds / self.result["idle_sample_seconds"] * 100)
            try:
                battery = psutil.sensors_battery()
            except (AttributeError, OSError):
                battery = None
            battery_end = battery.percent if battery is not None else None
            self.result["battery_percent_start"] = self._battery_start_percent
            self.result["battery_percent_end"] = battery_end
            self.result["battery_percent_delta"] = (
                battery_end - self._battery_start_percent
                if battery_end is not None
                and self._battery_start_percent is not None else None)
        self._phase = "complete"
        self._finish()

    def _finish(self):
        if self._finished:
            return
        self._finished = True
        self.result["benchmark_complete"] = self._phase == "complete"
        if not self.result["benchmark_complete"]:
            self.result["incomplete_phase"] = self._phase
        self._write_report(self.result_path, self.result)
        self.window.removeEventFilter(self)
        self.window.close()
        self.app.quit()

    def _watchdog(self):
        if self._finished:
            return
        trace("benchmark.probe.watchdog", phase=self._phase)
        current = self.window.current_view()
        if current is not None and getattr(current, "loading", False):
            current.stop()
        self._finish()

    @staticmethod
    def _process_tree_rss(psutil):
        process = psutil.Process(os.getpid())
        total = process.memory_info().rss
        try:
            children = process.children(recursive=True)
        except psutil.Error:
            children = []
        for child in children:
            try:
                total += child.memory_info().rss
            except psutil.Error:
                continue
        return total

    @staticmethod
    def _write_report(path, data):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=".rama-benchmark-", dir=os.path.dirname(os.path.abspath(path)))
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(data, stream, indent=2)
            os.replace(temporary, path)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    @staticmethod
    def _percentile(values, fraction):
        if not values:
            return None
        ordered = sorted(values)
        return ordered[min(int((len(ordered) - 1) * fraction), len(ordered) - 1)]
