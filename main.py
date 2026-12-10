"""RAMA BROWSER launcher:  python main.py [url ...]"""
import faulthandler
import os
import sys

_benchmark_trace = os.environ.get("RAMA_BENCHMARK_TRACE_STARTUP") == "1"
if _benchmark_trace:
    faulthandler.dump_traceback_later(30, repeat=True)

from rama.startup_trace import trace

trace("process.entry", executable=sys.executable, argv=sys.argv)
trace("import.rama_app.begin")
from rama.app import main
trace("import.rama_app.end")

if __name__ == "__main__":
    try:
        trace("app.main.call.begin")
        exit_code = main()
        trace("app.main.call.end", exit_code=exit_code)
        sys.exit(exit_code)
    finally:
        if _benchmark_trace:
            faulthandler.cancel_dump_traceback_later()
