"""Safe calculations, unit conversions, and cached currency-rate lookups."""
import ast
import json
import math
import os
import re
import time
import urllib.request
from datetime import datetime, timezone

from PySide6.QtCore import QObject, QRunnable, Signal

from .config import DATA_DIR
from .repository import Repository

_CURRENCY = re.compile(
    r"^\s*(-?(?:\d+(?:\.\d*)?|\.\d+))\s*([A-Za-z]{3})\s+"
    r"(?:to|in)\s+([A-Za-z]{3})\s*$", re.IGNORECASE)
_UNIT = re.compile(
    r"^\s*(-?(?:\d+(?:\.\d*)?|\.\d+))\s*([A-Za-z°]+)\s+"
    r"(?:to|in)\s+([A-Za-z°]+)\s*$", re.IGNORECASE)
_RATE_TTL = 12 * 60 * 60
_RATE_URL = "https://open.er-api.com/v6/latest/USD"
_RATE_FILE = "currency_rates.json"

_UNITS = {
    "length": {
        "m": ("m", 1.0), "meter": ("m", 1.0), "meters": ("m", 1.0),
        "km": ("m", 1000.0), "kilometer": ("m", 1000.0),
        "kilometers": ("m", 1000.0), "cm": ("m", 0.01),
        "mm": ("m", 0.001), "mi": ("m", 1609.344),
        "mile": ("m", 1609.344), "miles": ("m", 1609.344),
        "ft": ("m", 0.3048), "feet": ("m", 0.3048),
        "in": ("m", 0.0254), "inch": ("m", 0.0254),
        "inches": ("m", 0.0254),
    },
    "mass": {
        "kg": ("kg", 1.0), "g": ("kg", 0.001),
        "lb": ("kg", 0.45359237), "lbs": ("kg", 0.45359237),
        "pound": ("kg", 0.45359237), "pounds": ("kg", 0.45359237),
        "oz": ("kg", 0.028349523125),
    },
    "volume": {
        "l": ("l", 1.0), "liter": ("l", 1.0), "liters": ("l", 1.0),
        "ml": ("l", 0.001), "gal": ("l", 3.785411784),
        "gallon": ("l", 3.785411784), "gallons": ("l", 3.785411784),
    },
}
_TEMPERATURES = {
    "c": "c", "°c": "c", "celsius": "c",
    "f": "f", "°f": "f", "fahrenheit": "f",
    "k": "k", "kelvin": "k",
}


def _format_number(value):
    if not math.isfinite(value):
        raise ValueError("The result is not finite.")
    return f"{value:.10g}"


def calculate(expression):
    """Evaluate only numeric literals and a small set of arithmetic operators."""
    if len(expression) > 128:
        return None
    try:
        tree = ast.parse(expression, mode="eval")
        if sum(1 for _ in ast.walk(tree)) > 80:
            return None
    except (SyntaxError, ValueError, RecursionError):
        return None

    def visit(node):
        if isinstance(node, ast.Expression):
            return visit(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = visit(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp):
            left, right = visit(node.left), visit(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return left / right
            if isinstance(node.op, ast.FloorDiv):
                return left // right
            if isinstance(node.op, ast.Mod):
                return left % right
            if isinstance(node.op, ast.Pow) and abs(right) <= 100:
                return left ** right
        raise ValueError("Unsupported expression.")

    try:
        result = visit(tree)
        return _format_number(result)
    except (ValueError, TypeError, OverflowError, ZeroDivisionError):
        return None


def convert_units(amount, source, target):
    source, target = source.casefold(), target.casefold()
    if source in _TEMPERATURES and target in _TEMPERATURES:
        value = float(amount)
        src, dst = _TEMPERATURES[source], _TEMPERATURES[target]
        celsius = (value - 32) * 5 / 9 if src == "f" else value - 273.15 if src == "k" else value
        result = celsius * 9 / 5 + 32 if dst == "f" else celsius + 273.15 if dst == "k" else celsius
        return _format_number(result)
    for units in _UNITS.values():
        if source in units and target in units:
            src_base, src_factor = units[source]
            dst_base, dst_factor = units[target]
            if src_base == dst_base:
                return _format_number(float(amount) * src_factor / dst_factor)
    return None


def parse_conversion(text):
    match = _CURRENCY.fullmatch(text)
    if match:
        amount = float(match.group(1))
        if math.isfinite(amount):
            return "currency", amount, match.group(2).upper(), match.group(3).upper()
    match = _UNIT.fullmatch(text)
    if match:
        amount = float(match.group(1))
        if not math.isfinite(amount):
            return None
        result = convert_units(amount, match.group(2), match.group(3))
        if result is not None:
            return "unit", amount, match.group(2), match.group(3), result
    return None


def _rate_path():
    return os.path.join(DATA_DIR, _RATE_FILE)


def read_rates(now=None, allow_stale=False):
    record = Repository.read_json(_rate_path(), {})
    if not isinstance(record, dict):
        return None
    rates = record.get("rates")
    fetched_at = record.get("fetched_at")
    if not isinstance(rates, dict) or not isinstance(fetched_at, (int, float)):
        return None
    if not allow_stale and (time.time() if now is None else now) - fetched_at > _RATE_TTL:
        return None
    return record


def convert_currency(amount, source, target, rates):
    try:
        table = rates["rates"]
        base_per_source = float(table[source.upper()])
        target_per_base = float(table[target.upper()])
        if base_per_source <= 0 or target_per_base <= 0:
            return None
        return _format_number(float(amount) / base_per_source * target_per_base)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def fetch_rates():
    """Fetch only the public USD rate table; no address-bar query is sent."""
    request = urllib.request.Request(
        _RATE_URL, headers={"User-Agent": "RamaBrowser/1.0"})
    with urllib.request.urlopen(request, timeout=5) as response:
        data = json.loads(response.read(1_000_000).decode("utf-8"))
    rates = data.get("rates")
    if data.get("result") != "success" or not isinstance(rates, dict):
        raise ValueError("The exchange-rate provider returned an invalid response.")
    record = {
        "rates": rates,
        "fetched_at": time.time(),
        "provider_updated": data.get("time_last_update_utc", ""),
    }
    Repository.write_json(_rate_path(), record)
    return record


def rate_label(record):
    provider_updated = record.get("provider_updated")
    if provider_updated:
        return f"Rates updated {provider_updated}"
    timestamp = datetime.fromtimestamp(record["fetched_at"], timezone.utc)
    return "Rates fetched " + timestamp.strftime("%Y-%m-%d %H:%M UTC")


class _RateSignals(QObject):
    finished = Signal(object, str)


class _RateWorker(QRunnable):
    def __init__(self):
        super().__init__()
        self.signals = _RateSignals()

    def run(self):
        try:
            self.signals.finished.emit(fetch_rates(), "")
        except Exception as exc:
            self.signals.finished.emit(None, str(exc))


def start_rate_lookup(callback):
    """Fetch rates away from the UI thread, reporting errors to the caller."""
    from PySide6.QtCore import QThreadPool
    worker = _RateWorker()
    worker.signals.finished.connect(callback)
    QThreadPool.globalInstance().start(worker)
    return worker
