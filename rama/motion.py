"""Opaque motion helpers with bounded animation lifetime."""
from PySide6.QtCore import (QEasingCurve, QObject, QParallelAnimationGroup,
                            QPoint, QPropertyAnimation, QRect, QTimer,
                            QVariantAnimation)
from PySide6.QtWidgets import QWidget
import shiboken6

from . import state


def _reduced_motion():
    settings = state.S
    if settings is None or not shiboken6.isValid(settings):
        return False
    try:
        if settings.value("reduce_motion", False, type=bool):
            return True
    except RuntimeError:
        # Qt can destroy QSettings before Python-owned event filters are
        # released during interpreter shutdown.
        return False
    return _system_prefers_reduced_motion()


def _system_prefers_reduced_motion():
    try:
        from AppKit import NSWorkspace
    except ImportError:
        return False
    workspace = NSWorkspace.sharedWorkspace()
    query = getattr(workspace, "accessibilityDisplayShouldReduceMotion", None)
    return bool(query()) if callable(query) else False


def spring(overshoot=1.6):
    c = QEasingCurve(QEasingCurve.Type.OutBack)
    c.setOvershoot(overshoot)
    return c


def elastic():
    c = QEasingCurve(QEasingCurve.Type.OutElastic)
    c.setAmplitude(1.0)
    c.setPeriod(0.55)
    return c


def smooth():
    return QEasingCurve(QEasingCurve.Type.OutCubic)


def _keep(w, anim, key=None):
    lst = w.__dict__.setdefault("_motion_anims", [])
    keyed = w.__dict__.setdefault("_motion_anims_by_key", {})
    if key is not None:
        previous = keyed.get(key)
        if previous is not None:
            previous.stop()
            previous.deleteLater()
            if previous in lst:
                lst.remove(previous)
        keyed[key] = anim
    lst.append(anim)

    def finished():
        if anim in lst:
            lst.remove(anim)
        if key is not None and keyed.get(key) is anim:
            keyed.pop(key, None)

    anim.finished.connect(finished)
    return anim


def fade_in(w, ms=240, delay=0):
    """Compatibility helper; translucent fades are intentionally disabled."""
    return None


def rise_in(w, dy=16, ms=380, delay=0):
    """Spring up from slightly below without changing widget opacity."""
    if _reduced_motion():
        return None

    def go():
        try:
            visible = w.isVisible()
        except RuntimeError:       # widget already deleted
            return
        if not visible:
            return
        end2 = w.pos()
        w.move(end2.x(), end2.y() + dy)
        g = QParallelAnimationGroup(w)
        p = QPropertyAnimation(w, b"pos", w)
        p.setDuration(ms)
        p.setStartValue(QPoint(end2.x(), end2.y() + dy))
        p.setEndValue(end2)
        p.setEasingCurve(spring(1.2))
        g.addAnimation(p)
        _keep(w, g, key="rise")
        g.start()
    QTimer.singleShot(delay, go)


def stagger(widgets, step=28, **kw):
    for i, w in enumerate(widgets):
        rise_in(w, delay=i * step, **kw)


def pop_window(win, ms=330, from_scale=0.90):
    """Top-level popup: scale from the top edge with a spring."""
    if _reduced_motion():
        return None
    g = win.geometry()
    w0, h0 = int(g.width() * from_scale), int(g.height() * from_scale)
    start = QRect(g.x() + (g.width() - w0) // 2, g.y(), w0, h0)
    geo = QPropertyAnimation(win, b"geometry", win)
    geo.setDuration(ms)
    geo.setStartValue(start)
    geo.setEndValue(g)
    geo.setEasingCurve(spring(1.1))
    _keep(win, geo, key="popup-geometry")
    geo.start()


def animate_value(owner, start, end, fn, ms=300, curve=None):
    if _reduced_motion():
        fn(float(end))
        return None
    a = QVariantAnimation(owner)
    a.setStartValue(float(start))
    a.setEndValue(float(end))
    a.setDuration(ms)
    a.setEasingCurve(curve or smooth())
    a.valueChanged.connect(lambda v: fn(float(v)))
    _keep(owner, a)
    a.start()
    return a


def crossfade_to(stack, widget, ms=260):
    """Compatibility helper that switches pages without translucent fades."""
    stack.setCurrentWidget(widget)


class HoverLift(QObject):
    """Compatibility event filter; hover shadows are disabled for opaque UI."""

    def eventFilter(self, w, e):
        return False


_LIFT = None


def lift(*widgets):
    return None
