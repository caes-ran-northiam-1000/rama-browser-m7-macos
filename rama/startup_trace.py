"""Low-overhead, opt-in startup tracing for benchmark runs."""
import json
import os
import sys
import threading
import time
from contextlib import contextmanager


_PATH = os.environ.get("RAMA_STARTUP_TRACE_PATH")
_START_NS = time.monotonic_ns()
_LOCK = threading.Lock()
_STREAM = None

if _PATH:
    try:
        os.makedirs(os.path.dirname(os.path.abspath(_PATH)), exist_ok=True)
        _STREAM = open(_PATH, "a", encoding="utf-8", buffering=1)
    except OSError as exc:
        print(f"Rama startup tracing unavailable: {exc}", file=sys.stderr,
              flush=True)


def trace(event, **details):
    """Write one flushed JSONL event when a benchmark trace path is configured."""
    if _STREAM is None:
        return
    now_ns = time.monotonic_ns()
    record = {
        "time_monotonic_ns": now_ns,
        "elapsed_ms": (now_ns - _START_NS) / 1_000_000,
        "pid": os.getpid(),
        "ppid": os.getppid(),
        "native_thread_id": threading.get_native_id(),
        "event": event,
        "details": details,
    }
    try:
        with _LOCK:
            _STREAM.write(json.dumps(record, default=str) + "\n")
            _STREAM.flush()
    except OSError as exc:
        print(f"Rama startup trace write failed: {exc}", file=sys.stderr,
              flush=True)


@contextmanager
def timed_stage(name, **details):
    """Trace an existing synchronous stage without changing its behavior."""
    started_ns = time.monotonic_ns()
    trace(f"{name}.begin", **details)
    try:
        yield
    except BaseException as exc:
        trace(f"{name}.error",
              elapsed_ms=(time.monotonic_ns() - started_ns) / 1_000_000,
              exception_type=type(exc).__name__)
        raise
    else:
        trace(f"{name}.end",
              elapsed_ms=(time.monotonic_ns() - started_ns) / 1_000_000)
