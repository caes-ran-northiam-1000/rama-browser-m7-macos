"""URL resolution helpers for browser navigation."""

from PySide6.QtCore import QUrl

from .util import url_from_text


def resolve_navigation_url(value):
    """Convert typed navigation text to a QUrl without rewriting QUrl inputs."""
    if isinstance(value, QUrl):
        return value
    text = value.strip()
    return QUrl(text) if text.startswith(("rama:", "about:")) else url_from_text(text)
