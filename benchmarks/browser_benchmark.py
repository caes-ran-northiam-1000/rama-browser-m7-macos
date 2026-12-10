#!/usr/bin/env python3
"""Measure Rama startup/restore on an isolated local session.

Run from the repository root with:
    python benchmarks/browser_benchmark.py --tabs 1 20 100
    python benchmarks/browser_benchmark.py --tabs 1 --executable dist/Rama.app/Contents/MacOS/Rama
"""
import argparse
from datetime import datetime, timezone
import http.server
import json
import os
import platform
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time

import psutil
from PySide6.QtWidgets import QApplication


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


class _PageHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = (
            "<!doctype html><meta charset=utf-8>"
            "<title>Rama benchmark</title>"
            "<body>Local benchmark page</body>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "public, max-age=3600")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class _ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _make_session(count, port):
    tabs = [{
        "id": f"benchmark-{index}",
        "url": f"http://127.0.0.1:{port}/tab/{index}",
        "title": f"Benchmark tab {index}",
        "pinned": index == 0,
        "group": "Benchmark" if index % 2 else "",
    } for index in range(count)]
    return [{
        "id": "benchmark-session",
        "tabs": tabs,
        "active": 0,
        "groups": {"Benchmark": {"color": "#5577dd", "collapsed": False}},
        "profile": "default",
    }]


def _stop_process_tree(process, proc):
    try:
        children = proc.children(recursive=True)
    except psutil.Error:
        children = []
    for child in children:
        try:
            child.terminate()
        except psutil.Error:
            pass
    try:
        process.terminate()
    except OSError:
        pass
    _, alive = psutil.wait_procs(children, timeout=5)
    for child in alive:
        try:
            child.kill()
        except psutil.Error:
            pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _write_json(path, value):
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, default=str)
        stream.write("\n")


def _snapshot_process_tree(pid, path, elapsed):
    snapshot = {"elapsed_seconds": elapsed, "processes": [], "errors": []}
    try:
        root = psutil.Process(pid)
        processes = [root, *root.children(recursive=True)]
    except psutil.Error as exc:
        processes = []
        snapshot["errors"].append(str(exc))
    for process in processes:
        try:
            info = process.as_dict(
                attrs=("pid", "ppid", "name", "exe", "cmdline", "status",
                       "create_time", "num_threads", "memory_info"),
                ad_value=None,
            )
            memory = info.pop("memory_info", None)
            info["rss_bytes"] = memory.rss if memory else None
            info["vms_bytes"] = memory.vms if memory else None
            snapshot["processes"].append(info)
        except psutil.Error as exc:
            snapshot["errors"].append(str(exc))
    _write_json(path, snapshot)


def _start_native_sample(pid, run_dir, label):
    sample_command = shutil.which("sample")
    if sys.platform != "darwin" or not sample_command:
        return None
    sample_path = os.path.join(run_dir, f"native-sample-{label}.txt")
    log = open(os.path.join(run_dir, f"native-sample-{label}.log"), "wb")
    try:
        process = subprocess.Popen(
            [sample_command, str(pid), "10", "-file", sample_path],
            stdout=log, stderr=subprocess.STDOUT,
        )
    except OSError as exc:
        log.write(f"Could not start sample: {exc}\n".encode())
        log.close()
        return None
    return process, log


def _wait_for_samples(samples):
    for process, log in samples:
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        log.close()


def _read_tail(path, size=4000):
    try:
        with open(path, "rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - size))
            return stream.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _run_scenario(count, port, timeout, executable=None, artifact_dir=None,
                  keep_artifacts=False, diagnostics=False,
                  skip_clipboard_key_provisioning=False,
                  use_system_keychain=False):
    artifact_dir = artifact_dir or os.path.join(
        tempfile.gettempdir(), "rama-browser-benchmark-artifacts")
    os.makedirs(artifact_dir, exist_ok=True)
    run_dir = tempfile.mkdtemp(
        prefix=f"run-{count}-", dir=os.path.abspath(artifact_dir))
    home = os.path.join(run_dir, "home")
    data_dir = os.path.join(home, "RamaBenchmark", "data")
    cache_dir = os.path.join(home, "RamaBenchmark", "cache")
    os.makedirs(data_dir, exist_ok=True)
    os.makedirs(cache_dir, exist_ok=True)

    env = os.environ.copy()
    env["HOME"] = os.path.expanduser("~") if use_system_keychain else home
    env["RAMA_BENCHMARK_DATA_DIR"] = data_dir
    env["RAMA_BENCHMARK_CACHE_DIR"] = cache_dir
    env["RAMA_BENCHMARK_SUPPRESS_KEYCHAIN_WARNING"] = "1"
    env["RAMA_BENCHMARK_RESULT"] = os.path.join(home, "benchmark.json")
    env["RAMA_STARTUP_TRACE_PATH"] = os.path.join(
        run_dir, "startup-trace.jsonl")
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONFAULTHANDLER"] = "1"
    env["RAMA_BENCHMARK_TRACE_STARTUP"] = "1"
    env["RAMA_BENCHMARK_DISABLE_CLIPBOARD_CAPTURE"] = "1"
    env["RAMA_BENCHMARK_READ_ONLY_CREDENTIALS"] = "1"
    env["PYTHON_KEYRING_BACKEND"] = (
        "keyring.backends.macOS.Keyring" if use_system_keychain
        else "keyring.backends.null.Keyring")
    if skip_clipboard_key_provisioning:
        env["RAMA_BENCHMARK_SKIP_CLIPBOARD_KEY_PROVISION"] = "1"
    if os.name == "nt":
        appdata = os.path.join(home, "AppData", "Roaming")
        local_appdata = os.path.join(home, "AppData", "Local")
        os.makedirs(appdata, exist_ok=True)
        os.makedirs(local_appdata, exist_ok=True)
        env["USERPROFILE"] = home
        env["APPDATA"] = appdata
        env["LOCALAPPDATA"] = local_appdata
    with open(os.path.join(data_dir, "session.json"), "w",
              encoding="utf-8") as stream:
        json.dump(_make_session(count, port), stream)

    result_path = env["RAMA_BENCHMARK_RESULT"]
    startup_marker = result_path + ".startup"
    stdout_path = os.path.join(run_dir, "stdout.log")
    stderr_path = os.path.join(run_dir, "stderr.log")
    command = (
        [os.path.abspath(executable)] if executable else
        [sys.executable, os.path.join(ROOT, "main.py")]
    )
    relevant_env = (
        "HOME", "QT_QPA_PLATFORM", "QTWEBENGINE_CHROMIUM_FLAGS",
        "QT_DEBUG_PLUGINS", "QT_LOGGING_RULES",
        "KEYCHAIN_PATH",
        "PYTHON_KEYRING_BACKEND",
        "RAMA_BENCHMARK_DISABLE_CLIPBOARD_CAPTURE",
        "RAMA_BENCHMARK_READ_ONLY_CREDENTIALS",
        "RAMA_BENCHMARK_DATA_DIR", "RAMA_BENCHMARK_CACHE_DIR",
        "RAMA_BENCHMARK_RESULT", "RAMA_STARTUP_TRACE_PATH",
        "RAMA_BENCHMARK_TRACE_STARTUP", "PYTHONUNBUFFERED",
        "PYTHONFAULTHANDLER", "RAMA_BENCHMARK_START_MONOTONIC_NS",
        "RAMA_BENCHMARK_SKIP_CLIPBOARD_KEY_PROVISION",
    )
    metadata = {
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "command": command,
        "cwd": ROOT,
        "python_executable": sys.executable if executable is None else None,
        "tab_count": count,
        "timeout_seconds": timeout,
        "diagnostics_enabled": diagnostics,
        "environment": {key: env.get(key) for key in relevant_env},
        "process_id": None,
        "outcome": "starting",
    }
    _write_json(os.path.join(run_dir, "metadata.json"), metadata)
    process = None
    proc = None
    samples = []
    preserve_run_dir = keep_artifacts
    completed = False
    try:
        with open(stdout_path, "wb") as stdout, open(stderr_path, "wb") as stderr:
            started_ns = time.monotonic_ns()
            env["RAMA_BENCHMARK_START_MONOTONIC_NS"] = str(started_ns)
            metadata["environment"]["RAMA_BENCHMARK_START_MONOTONIC_NS"] = (
                str(started_ns))
            started = started_ns / 1_000_000_000
            process = subprocess.Popen(
                command, cwd=ROOT, env=env, stdout=stdout, stderr=stderr)
            proc = psutil.Process(process.pid)
            metadata["process_id"] = process.pid
            metadata["process_started_at"] = proc.create_time()
            metadata["outcome"] = "running"
            _write_json(os.path.join(run_dir, "metadata.json"), metadata)

            peak_app_rss = 0
            peak_tree_rss = 0
            first_paint_tree_rss = None
            deadline = started + timeout
            report_seen = False
            snapshots = (30, 60, 90)
            next_snapshot = 0
            next_sample = 0
            sample_times = (30, 90)
            while process.poll() is None and time.monotonic() < deadline:
                elapsed = time.monotonic() - started
                try:
                    app_rss = proc.memory_info().rss
                    children = proc.children(recursive=True)
                    tree_rss = app_rss + sum(
                        child.memory_info().rss
                        for child in children if child.is_running())
                    peak_app_rss = max(peak_app_rss, app_rss)
                    peak_tree_rss = max(peak_tree_rss, tree_rss)
                    if first_paint_tree_rss is None and os.path.isfile(
                            startup_marker):
                        first_paint_tree_rss = tree_rss
                except psutil.Error:
                    pass
                while (diagnostics and next_snapshot < len(snapshots)
                       and elapsed >= snapshots[next_snapshot]):
                    label = f"{snapshots[next_snapshot]}s"
                    _snapshot_process_tree(
                        process.pid,
                        os.path.join(run_dir, f"process-tree-{label}.json"),
                        elapsed,
                    )
                    next_snapshot += 1
                while (diagnostics and next_sample < len(sample_times)
                       and elapsed >= sample_times[next_sample]):
                    sample = _start_native_sample(
                        process.pid, run_dir, f"{sample_times[next_sample]}s")
                    if sample is not None:
                        samples.append(sample)
                    next_sample += 1
                if os.path.isfile(result_path):
                    report_seen = True
                    break
                time.sleep(0.1)

            if process.poll() is None and not report_seen:
                elapsed = time.monotonic() - started
                if diagnostics:
                    _snapshot_process_tree(
                        process.pid,
                        os.path.join(run_dir, "process-tree-timeout.json"),
                        elapsed,
                    )
                    _wait_for_samples(samples)
                    samples.clear()
                _stop_process_tree(process, proc)
                stdout.flush()
                stderr.flush()
                details = "\n".join(filter(None, (
                    _read_tail(stdout_path), _read_tail(stderr_path),
                    _read_tail(env["RAMA_STARTUP_TRACE_PATH"]),
                )))
                raise TimeoutError(
                    f"{count}-tab benchmark exceeded {timeout}s; "
                    f"diagnostics retained at {run_dir}\n{details}")
            if process.poll() is None and report_seen:
                _stop_process_tree(process, proc)

        if not os.path.isfile(result_path):
            details = "\n".join(filter(None, (
                _read_tail(stdout_path), _read_tail(stderr_path),
                _read_tail(env["RAMA_STARTUP_TRACE_PATH"]),
            )))
            raise RuntimeError(
                f"{count}-tab benchmark exited {process.returncode} without "
                f"results; diagnostics retained at {run_dir}\n{details}")
        if process.returncode != 0 and not report_seen:
            raise RuntimeError(
                f"{count}-tab benchmark exited with status "
                f"{process.returncode}; diagnostics retained at {run_dir}")
        with open(result_path, encoding="utf-8") as stream:
            result = json.load(stream)
        if not result.get("benchmark_complete"):
            raise RuntimeError(
                f"{count}-tab benchmark ended during "
                f"{result.get('incomplete_phase', 'an unknown phase')}; "
                f"diagnostics retained at {run_dir}")
        result["rss_first_paint_process_tree_observed_bytes"] = first_paint_tree_rss
        result["keychain_warning_dialog_suppression_enabled"] = True
        result["scenario_process_tree_peak_rss_bytes"] = peak_tree_rss
        result["scenario_peak_rss_scope"] = (
            "Entire benchmark scenario: startup, tab activation, local load, "
            "repeat load, and idle sample.")
        result["scenario_app_peak_rss_bytes"] = peak_app_rss
        result["process_exit_code"] = (
            process.returncode if process.returncode == 0 else None)
        result["app_process_shutdown"] = (
            "exited" if process.returncode == 0
            else "stopped by harness after complete report")
        result["diagnostic_artifacts_directory"] = (
            run_dir if keep_artifacts else None)
        metadata["outcome"] = "completed"
        metadata["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
        metadata["exit_code"] = process.returncode
        _write_json(os.path.join(run_dir, "metadata.json"), metadata)
        completed = True
        return result
    except Exception:
        preserve_run_dir = True
        metadata["outcome"] = "failed"
        metadata["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
        _write_json(os.path.join(run_dir, "metadata.json"), metadata)
        raise
    finally:
        if process is not None and process.poll() is None:
            _stop_process_tree(process, proc)
        if samples:
            _wait_for_samples(samples)
        if not completed and not preserve_run_dir:
            preserve_run_dir = True
        if completed and not preserve_run_dir:
            shutil.rmtree(run_dir)


def _environment(app):
    from PySide6 import __version__ as pyside_version
    screen = app.primaryScreen()
    gpu_model = None
    if sys.platform == "darwin":
        try:
            data = subprocess.run(
                ["system_profiler", "SPDisplaysDataType"],
                check=True, capture_output=True, text=True, timeout=20).stdout
            match = re.search(r"^\s*Chipset Model:\s*(.+)$", data, re.MULTILINE)
            gpu_model = match.group(1).strip() if match else None
        except (OSError, subprocess.SubprocessError):
            pass
    return {
        "os": platform.platform(),
        "architecture": platform.machine(),
        "cpu": platform.processor() or None,
        "gpu_model": gpu_model,
        "logical_cpu_count": psutil.cpu_count(),
        "pyside": pyside_version,
        "display_refresh_hz": screen.refreshRate() if screen else None,
        "display_device_pixel_ratio": screen.devicePixelRatio() if screen else None,
        "qt_platform": QApplication.platformName(),
        "qt_qpa_platform_env": os.environ.get("QT_QPA_PLATFORM"),
        "gpu_acceleration": (
            "configuration is recorded per scenario; hardware activity is not "
            "verified by this benchmark"),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tabs", type=int, nargs="+", default=[1, 20, 100])
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--output", help="Write the JSON report to this path")
    parser.add_argument(
        "--artifact-dir",
        default=os.path.join(tempfile.gettempdir(),
                             "rama-browser-benchmark-artifacts"),
        help="Directory for retained run diagnostics",
    )
    parser.add_argument(
        "--keep-artifacts", action="store_true",
        help="Keep run directories after successful scenarios",
    )
    parser.add_argument(
        "--diagnostics", action="store_true",
        help="Capture process-tree snapshots and macOS native samples",
    )
    parser.add_argument(
        "--skip-clipboard-key-provisioning", action="store_true",
        help=("Benchmark-only: keep clipboard-key operations read-only and "
              "use an isolated local key"),
    )
    parser.add_argument(
        "--use-system-keychain", action="store_true",
        help=("Benchmark-only: use the macOS Keychain read-only and retain "
              "the real HOME while isolating Rama data"),
    )
    parser.add_argument(
        "--executable",
        help="Run this built application instead of launching main.py",
    )
    args = parser.parse_args(argv)
    if any(count < 1 for count in args.tabs):
        parser.error("tab counts must be positive")
    if args.executable and not os.path.isfile(args.executable):
        parser.error(f"application executable does not exist: {args.executable}")
    if args.use_system_keychain and sys.platform != "darwin":
        parser.error("--use-system-keychain is available only on macOS")

    app = QApplication.instance() or QApplication(sys.argv[:1])
    server = _ThreadedServer(("127.0.0.1", 0), _PageHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        report = {
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "launch_mode": "packaged" if args.executable else "source",
            "environment": _environment(app),
            "scenarios": [
                _run_scenario(
                    count, server.server_port, args.timeout, args.executable,
                    args.artifact_dir, args.keep_artifacts, args.diagnostics,
                    args.skip_clipboard_key_provisioning,
                    args.use_system_keychain)
                for count in args.tabs
            ],
        }
    finally:
        server.shutdown()
        server.server_close()
    rendered = json.dumps(report, indent=2)
    if args.output:
        output = os.path.abspath(args.output)
        os.makedirs(os.path.dirname(output), exist_ok=True)
        with open(output, "w", encoding="utf-8") as stream:
            stream.write(rendered + "\n")
    else:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
