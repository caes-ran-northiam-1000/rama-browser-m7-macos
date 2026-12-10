"""Small helpers with no UI of their own."""
import json
import os
import re
import uuid
from datetime import date, datetime
from urllib.parse import quote_plus

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QPainter, QPainterPath, QPixmap

from . import state
from .config import SEARCH_ENGINES, SEARCH_ENGINE_HOMEPAGES


def bind(fn, *args, **kwargs):
    """Connect-safe wrapper.

    Qt signals such as QAction.triggered / QPushButton.clicked pass a
    `checked` bool. PySide forwards it into any optional parameter of the
    slot (new_tab(url=None) would receive url=False). Wrapping in a lambda
    that swallows extra arguments avoids that whole class of bug."""
    return lambda *_: fn(*args, **kwargs)


def as_list(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value else []
    return list(value)


def pref_bool(key, default):
    return state.S.value(key, default, type=bool)


def pref_int(key, default):
    return state.S.value(key, default, type=int)


def pref_str(key, default=""):
    return state.S.value(key, default, type=str)


def pref_json(key, default):
    try:
        return json.loads(state.S.value(key, "", type=str)) or default
    except Exception:
        return default


def set_json(key, value):
    state.S.setValue(key, json.dumps(value))


def new_id():
    return str(uuid.uuid4())


def short(text, n=60):
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n - 1] + "…"


def human_size(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def fmt_time(ts):
    try:
        return datetime.fromtimestamp(ts).strftime("%b %d, %I:%M %p")
    except Exception:
        return ""


def fmt_due(iso):
    try:
        d = date.fromisoformat(iso)
    except Exception:
        return ""
    delta = (d - date.today()).days
    if delta == 0:
        return "Today"
    if delta == 1:
        return "Tomorrow"
    if delta < 0:
        return f"Overdue · {d.strftime('%b %d')}"
    return d.strftime("%b %d")


def unique_path(path):
    base, ext = os.path.splitext(path)
    n = 1
    while os.path.exists(path):
        path = f"{base} ({n}){ext}"
        n += 1
    return path


def dir_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def display_site(url):
    return url.replace("https://", "").replace("http://", "").split("/")[0]


def is_internal(url):
    if not isinstance(url, str):
        url = url.toString()
    return not url or QUrl(url).scheme() in ("", "rama", "about", "data", "reader")


def rounded_pixmap(pm, radius):
    out = QPixmap(pm.size())
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0, 0, pm.width(), pm.height(), radius, radius)
    p.setClipPath(path)
    p.drawPixmap(0, 0, pm)
    p.end()
    return out


def search_url(query):
    engine = pref_str("engine", "Google")
    base = SEARCH_ENGINES.get(engine, SEARCH_ENGINES["Google"])
    return base + quote_plus(query)


_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://")
_LOCAL = re.compile(r"^(localhost|(\d{1,3}\.){3}\d{1,3})(:\d+)?([/?#].*)?$")


def url_from_text(text):
    """Turn whatever was typed in the address bar into a QUrl."""
    t = text.strip()
    if not t:
        return QUrl()
    if t.startswith(("about:", "view-source:", "data:", "file:")) or _SCHEME.match(t):
        return QUrl(t)
    if " " not in t:
        if _LOCAL.match(t):
            return QUrl("http://" + t)
        host = re.split(r"[/?#]", t, 1)[0]
        if "." in host and not host.endswith(".") and not host.startswith("."):
            return QUrl("https://" + t)
    return QUrl(search_url(t))


def home_url():
    engine = pref_str("engine", "Google")
    return SEARCH_ENGINE_HOMEPAGES.get(
        engine, SEARCH_ENGINE_HOMEPAGES["Google"])
