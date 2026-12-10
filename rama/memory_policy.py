"""Conservative background-page lifecycle policy."""
import time


AVAILABLE_MEMORY_RATIO = 0.10
MIN_AVAILABLE_BYTES = 512 * 1024 * 1024
MAX_AVAILABLE_THRESHOLD_BYTES = 2 * 1024 * 1024 * 1024
MIN_IDLE_SECONDS = 15 * 60
MAX_DISCARDS_PER_CHECK = 3


def lifecycle_supported(page_type):
    states = getattr(page_type, "LifecycleState", None)
    return states is not None and hasattr(page_type, "setLifecycleState")


def system_memory_pressure():
    """Return whether system memory is low, or None when telemetry is unavailable."""
    try:
        import psutil
    except ImportError:
        return None
    try:
        memory = psutil.virtual_memory()
    except (OSError, psutil.Error):
        return None
    threshold = min(
        MAX_AVAILABLE_THRESHOLD_BYTES,
        max(MIN_AVAILABLE_BYTES, int(memory.total * AVAILABLE_MEMORY_RATIO)),
    )
    return memory.available < threshold


def can_discard(view, active_view, split_ids, now=None):
    """Only choose long-idle, cleanly trackable, silent background pages."""
    now = time.monotonic() if now is None else now
    if (view is active_view or getattr(view, "pinned", False)
            or getattr(view, "loading", False)
            or getattr(view, "pip", None)
            or getattr(view, "pending", "")
            or getattr(view, "is_start", False)
            or getattr(view, "reader_src", "")
            or getattr(view, "_renderer_crashed", False)
            or getattr(view, "_memory_discarded", False)
            or getattr(view, "_memory_check_pending", False)
            or view.tab_id in split_ids):
        return False
    last_active = getattr(view, "_last_active_at", None)
    if last_active is None or now - last_active < MIN_IDLE_SECONDS:
        return False
    page = view.page()
    states = getattr(type(page), "LifecycleState", None)
    if page is None or states is None or page.lifecycleState() != states.Active:
        return False
    recently_audible = getattr(page, "recentlyAudible", None)
    if recently_audible is None or recently_audible():
        return False
    return True
