"""Helpers for resolving per-site privacy overrides."""

from PySide6.QtCore import QUrl


def hostname_for_url(value):
    """Return a normalized hostname for a URL, or an empty string."""
    host = QUrl(value).host().lower().rstrip(".")
    return host


def effective_option(overrides, host, option, default):
    """Resolve an option using the same parent-domain matching as the blocker."""
    if not isinstance(overrides, dict):
        return bool(default)
    host = (host or "").lower().strip(".")
    while host:
        site = overrides.get(host, {})
        if isinstance(site, dict) and option in site:
            return bool(site[option])
        _, _, host = host.partition(".")
    return bool(default)


def with_site_override(overrides, host, option, enabled):
    """Copy overrides and set one option on an exact hostname."""
    if not isinstance(overrides, dict):
        overrides = {}
    updated = {
        key: dict(options) if isinstance(options, dict) else {}
        for key, options in overrides.items()
    }
    if host:
        updated.setdefault(host.lower().strip("."), {})[option] = bool(enabled)
    return updated
