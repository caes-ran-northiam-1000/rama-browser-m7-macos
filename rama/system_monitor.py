"""System network and resource telemetry for the navigation bar."""
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import (
    QDialog, QGridLayout, QLabel, QVBoxLayout, QWidget,
)

try:
    import psutil
except ImportError:  # pragma: no cover - dependencies provide psutil in normal installs
    psutil = None


_gpu_probe_failed = False


def format_rate(value):
    value = max(0, float(value))
    for unit in ("B/s", "KB/s", "MB/s", "GB/s"):
        if value < 1024 or unit == "GB/s":
            return f"{value:.0f} {unit}" if unit == "B/s" else f"{value:.1f} {unit}"
        value /= 1024


def _bytes(value):
    value = max(0, float(value))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024


def sample_system(previous=None, now=None):
    """Return one nonblocking system sample and interface-counter deltas."""
    if psutil is None:
        return {
            "available": False, "download": 0, "upload": 0,
            "received": 0, "sent": 0, "cpu": None, "memory": None,
            "gpu": None, "interfaces": [],
        }, previous
    now = time.monotonic() if now is None else now
    counters = psutil.net_io_counters(pernic=True) or {}
    total_received = sum(item.bytes_recv for item in counters.values())
    total_sent = sum(item.bytes_sent for item in counters.values())
    interfaces = []
    stats = psutil.net_if_stats()
    for name, counter in counters.items():
        info = stats.get(name)
        if info and info.isup:
            interfaces.append({
                "name": name, "speed": max(0, info.speed),
                "received": counter.bytes_recv, "sent": counter.bytes_sent,
            })
    download = upload = 0.0
    if previous:
        elapsed = max(.001, now - previous["time"])
        download = max(0, total_received - previous["received"]) / elapsed
        upload = max(0, total_sent - previous["sent"]) / elapsed
    try:
        memory = psutil.virtual_memory().percent
    except (AttributeError, OSError):
        memory = None
    gpu = None
    global _gpu_probe_failed
    if not _gpu_probe_failed:
        try:
            import GPUtil
            values = [float(device.load) * 100 for device in GPUtil.getGPUs()]
            gpu = sum(values) / len(values) if values else None
        except ImportError:
            _gpu_probe_failed = True
        except (OSError, RuntimeError, ValueError):
            pass
    sample = {
        "available": True, "download": download, "upload": upload,
        "received": total_received, "sent": total_sent,
        "cpu": psutil.cpu_percent(interval=None), "memory": memory,
        "gpu": gpu, "interfaces": interfaces,
    }
    return sample, {"time": now, "received": total_received, "sent": total_sent}


class SystemSampler(QObject):
    """One telemetry timer for the whole process, shared by windows and dialogs.

    Sampling psutil/system counters costs a few milliseconds. A browser with
    several windows used to run one timer per window; this keeps the work fixed
    regardless of window count and stops entirely when nothing is listening.
    """

    sample_changed = Signal(object)

    def __init__(self, interval_ms=1000, parent=None):
        super().__init__(parent)
        self._interval_ms = max(200, int(interval_ms))
        self._timer = QTimer(self)
        self._timer.setInterval(self._interval_ms)
        self._timer.timeout.connect(self._tick)
        self._subscribers = []
        self._previous = None
        self._last = None

    def subscribe(self, callback):
        if callback not in self._subscribers:
            self._subscribers.append(callback)
        if self._last is not None:
            callback(self._last)
        else:
            # Sample once synchronously so a new window has data on first paint.
            self._tick()
            if self._subscribers and not self._timer.isActive():
                self._timer.start()
        return callback

    def unsubscribe(self, callback):
        try:
            self._subscribers.remove(callback)
        except ValueError:
            return
        if not self._subscribers:
            self._timer.stop()

    def _tick(self):
        if not self._subscribers:
            self._timer.stop()
            return
        sample, self._previous = sample_system(self._previous)
        self._last = sample
        for callback in tuple(self._subscribers):
            try:
                callback(sample)
            except RuntimeError:
                # The receiving widget was destroyed without unsubscribing.
                self.unsubscribe(callback)
        self.sample_changed.emit(sample)

    def current(self):
        return self._last

    def subscriber_count(self):
        return len(self._subscribers)

    def is_running(self):
        return self._timer.isActive()

    def stop(self):
        self._timer.stop()
        if self._last is not None:
            self._previous = None
        self._subscribers.clear()


_sampler = None


def sampler():
    """The process-wide sampler, created on first use."""
    global _sampler
    if _sampler is None:
        _sampler = SystemSampler()
    return _sampler


def stop_sampler():
    global _sampler
    if _sampler is not None:
        _sampler.stop()
        _sampler.deleteLater()
        _sampler = None


class SystemMonitorDialog(QDialog):
    """Compact live network, CPU, memory, and optional GPU monitor."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Rama System Monitor")
        self.setMinimumWidth(430)
        self._previous = None
        self._last = {}
        self._stats = {}
        self._rate_labels = {}
        root = QVBoxLayout(self)
        root.addWidget(QLabel("Live system and network activity"))
        grid = QGridLayout()
        root.addLayout(grid)
        for index, (key, title) in enumerate((
                ("download", "Download speed"), ("upload", "Upload speed"),
                ("received", "Received total"), ("sent", "Sent total"),
                ("cpu", "CPU load"), ("memory", "Memory load"), ("gpu", "GPU load"))):
            card = QWidget()
            card.setObjectName("systemMetricCard")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(14, 11, 14, 11)
            title_label = QLabel(title)
            title_label.setObjectName("meta")
            value_label = QLabel("Collecting…")
            value_label.setObjectName("systemMetricValue")
            card_layout.addWidget(title_label)
            card_layout.addWidget(value_label)
            grid.addWidget(card, index // 2, index % 2)
            self._rate_labels[key] = value_label
        self.interfaces = QLabel("")
        self.interfaces.setWordWrap(True)
        root.addWidget(self.interfaces)
        self.sampler = sampler()
        self.sampler.subscribe(self._apply_sample)
        self.refresh()

    def refresh(self):
        sample = self.sampler.current()
        if sample is None:
            sample, _ = sample_system()
        self._apply_sample(sample)

    def _apply_sample(self, sample):
        self._last = sample
        if not sample["available"]:
            self._rate_labels["download"].setText("System telemetry unavailable")
            for key in ("upload", "received", "sent", "cpu", "memory", "gpu"):
                self._rate_labels[key].setText("Unavailable")
            self.interfaces.setText(
                "Install or enable the system telemetry provider to view live stats.")
            return
        for key in ("download", "upload"):
            self._rate_labels[key].setText(format_rate(sample[key]))
        for key in ("received", "sent"):
            self._rate_labels[key].setText(_bytes(sample[key]))
        for key in ("cpu", "memory", "gpu"):
            value = sample[key]
            self._rate_labels[key].setText(
                f"{value:.0f}%" if value is not None else "Unavailable on this device")
        self.interfaces.setText(
            "Interfaces: " + (", ".join(
                f"{item['name']} · {item['speed']} Mbps" if item["speed"] else item["name"]
                for item in sample["interfaces"]) or "No active interfaces detected"))

    def closeEvent(self, event):
        self.sampler.unsubscribe(self._apply_sample)
        super().closeEvent(event)
