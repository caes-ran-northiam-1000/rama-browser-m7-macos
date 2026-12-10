"""Tests for honest benchmark readiness reporting and timeout cleanup."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication, QWidget


class BenchmarkingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_watchdog_marks_incomplete_phase_and_stops_loading_tab(self):
        from rama.benchmarking import StartupBenchmarkProbe

        class FakeWindow(QWidget):
            def __init__(self):
                super().__init__()
                self.tabbar = SimpleNamespace(count=lambda: 1)
                self.view = SimpleNamespace(loading=True, stopped=False)
                self.view.stop = lambda: setattr(self.view, "stopped", True)
                self.closed = False

            def current_view(self):
                return self.view

            def close(self):
                self.closed = True
                super().close()

        with tempfile.TemporaryDirectory() as root:
            window = FakeWindow()
            self.addCleanup(window.deleteLater)
            path = os.path.join(root, "benchmark.json")
            probe = StartupBenchmarkProbe(
                self.app, window, path, 0.0, False)
            probe._phase = "repeat_load"
            probe._watchdog()

            with open(path, encoding="utf-8") as stream:
                report = json.load(stream)
            self.assertFalse(report["benchmark_complete"])
            self.assertEqual(report["incomplete_phase"], "repeat_load")
            self.assertNotIn("time_to_first_interactive_ms", report)
            self.assertFalse(report["interactive_time_measurement"]["measured"])
            self.assertTrue(window.view.stopped)
            self.assertTrue(window.closed)


class StartupTraceTests(unittest.TestCase):
    def test_trace_writes_flushed_process_milestones(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "startup.jsonl")
            env = os.environ.copy()
            env["RAMA_STARTUP_TRACE_PATH"] = path
            subprocess.run(
                [
                    sys.executable, "-c",
                    "from rama.startup_trace import trace; "
                    "trace('test.milestone', value=7)",
                ],
                cwd=ROOT, env=env, check=True, timeout=10,
            )
            with open(path, encoding="utf-8") as stream:
                record = json.loads(stream.readline())

        self.assertEqual(record["event"], "test.milestone")
        self.assertEqual(record["details"]["value"], 7)
        self.assertGreaterEqual(record["elapsed_ms"], 0)
        self.assertGreater(record["pid"], 0)
        self.assertGreater(record["native_thread_id"], 0)

    def test_timed_stage_records_duration_and_preserves_exceptions(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "startup.jsonl")
            env = os.environ.copy()
            env["RAMA_STARTUP_TRACE_PATH"] = path
            subprocess.run(
                [
                    sys.executable, "-c",
                    "from rama.startup_trace import timed_stage\n"
                    "with_stage = timed_stage\n"
                    "with with_stage('test.success', operation='existing'):\n"
                    "    pass\n"
                    "try:\n"
                    "    with with_stage('test.failure'):\n"
                    "        raise RuntimeError('expected')\n"
                    "except RuntimeError:\n"
                    "    pass\n",
                ],
                cwd=ROOT, env=env, check=True, timeout=10,
            )
            with open(path, encoding="utf-8") as stream:
                records = [json.loads(line) for line in stream]

        by_event = {record["event"]: record for record in records}
        self.assertIn("test.success.begin", by_event)
        self.assertIn("test.success.end", by_event)
        self.assertGreaterEqual(
            by_event["test.success.end"]["details"]["elapsed_ms"], 0)
        self.assertIn("test.failure.error", by_event)
        self.assertEqual(
            by_event["test.failure.error"]["details"]["exception_type"],
            "RuntimeError")
        self.assertNotIn("test.failure.end", by_event)

    def test_benchmark_timeout_preserves_failure_artifacts(self):
        from benchmarks.browser_benchmark import _run_scenario

        with tempfile.TemporaryDirectory() as root:
            executable = os.path.join(root, "sleep-app")
            with open(executable, "w", encoding="utf-8") as stream:
                stream.write(
                    "#!/usr/bin/env python3\n"
                    "import time\n"
                    "time.sleep(20)\n")
            os.chmod(executable, 0o755)
            with self.assertRaises(TimeoutError) as raised:
                _run_scenario(
                    1, 12345, 2, executable=executable, artifact_dir=root,
                    diagnostics=True, skip_clipboard_key_provisioning=True,
                )

            match = re.search(
                r"diagnostics retained at ([^\n]+)", str(raised.exception))
            self.assertIsNotNone(match)
            run_dir = match.group(1)
            self.assertTrue(os.path.isdir(run_dir))
            self.assertTrue(os.path.isfile(
                os.path.join(run_dir, "stdout.log")))
            self.assertTrue(os.path.isfile(
                os.path.join(run_dir, "stderr.log")))
            self.assertTrue(os.path.isfile(
                os.path.join(run_dir, "process-tree-timeout.json")))
            with open(os.path.join(run_dir, "metadata.json"),
                      encoding="utf-8") as stream:
                metadata = json.load(stream)
            self.assertTrue(
                metadata["environment"]["HOME"].startswith(run_dir))
            self.assertEqual(metadata["outcome"], "failed")
            self.assertTrue(metadata["diagnostics_enabled"])
            self.assertEqual(
                metadata["environment"]["PYTHON_KEYRING_BACKEND"],
                "keyring.backends.null.Keyring")
            self.assertEqual(
                metadata["environment"][
                    "RAMA_BENCHMARK_DISABLE_CLIPBOARD_CAPTURE"],
                "1")
            self.assertEqual(
                metadata["environment"][
                    "RAMA_BENCHMARK_READ_ONLY_CREDENTIALS"],
                "1")
            self.assertEqual(
                metadata["environment"][
                    "RAMA_BENCHMARK_SKIP_CLIPBOARD_KEY_PROVISION"],
                "1")

    def test_system_keychain_benchmark_uses_real_home_read_only(self):
        from benchmarks.browser_benchmark import _run_scenario

        with tempfile.TemporaryDirectory() as root:
            executable = os.path.join(root, "sleep-app")
            with open(executable, "w", encoding="utf-8") as stream:
                stream.write(
                    "#!/usr/bin/env python3\n"
                    "import time\n"
                    "time.sleep(20)\n")
            os.chmod(executable, 0o755)
            with self.assertRaises(TimeoutError) as raised:
                _run_scenario(
                    1, 12345, 2, executable=executable, artifact_dir=root,
                    diagnostics=True, use_system_keychain=True,
                )

            match = re.search(
                r"diagnostics retained at ([^\n]+)", str(raised.exception))
            self.assertIsNotNone(match)
            with open(os.path.join(match.group(1), "metadata.json"),
                      encoding="utf-8") as stream:
                metadata = json.load(stream)
            self.assertEqual(
                metadata["environment"]["HOME"], os.path.expanduser("~"))
            self.assertEqual(
                metadata["environment"]["PYTHON_KEYRING_BACKEND"],
                "keyring.backends.macOS.Keyring")
            self.assertEqual(
                metadata["environment"][
                    "RAMA_BENCHMARK_READ_ONLY_CREDENTIALS"],
                "1")


if __name__ == "__main__":
    unittest.main()
