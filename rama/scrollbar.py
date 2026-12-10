"""Transient Rama scrollbar overlay for web scroll areas."""
import json
import math
import time

import shiboken6
from PySide6.QtCore import (
    QEvent, QObject, QPoint, Qt, QVariantAnimation, QTimer,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QRegion
from PySide6.QtWidgets import (
    QAbstractScrollArea, QApplication, QWidget,
)

from . import state


def _activity_transition(owner, position):
    """Return an expansion transition when scroll activity starts or resumes."""
    now = time.monotonic()
    previous_time = getattr(owner, "_last_activity_time", None)
    previous_position = getattr(owner, "_last_activity_position", None)
    previous_speed = getattr(owner, "_last_scroll_speed", 0.0)
    owner._last_activity_time = now
    owner._last_activity_position = float(position)
    if previous_time is None or now - previous_time > 0.3:
        owner._last_scroll_speed = 0.0
        owner._activity_collapsing = False
        return "expand"

    elapsed = max(0.001, now - previous_time)
    speed = abs(float(position) - previous_position) / elapsed
    owner._last_scroll_speed = speed
    if owner._activity_collapsing:
        if speed > max(previous_speed * 1.2, 20.0):
            owner._activity_collapsing = False
            return "expand"
        return None
    if speed >= 20.0 and speed > previous_speed * 1.2:
        return "expand"
    return None


class RamaScrollbar(QWidget):
    """A compact scroll-position marker aligned with the active web scroll area."""

    WIDTH = 58
    THUMB_WIDTH = 51
    MAX_HEIGHT = 490
    MIN_THUMB_HEIGHT = 48
    DOT_SIZE = 10
    EDGE_MARGIN = 2
    HIDE_DELAY = 500
    COLLAPSE_DURATION = 440
    EXPAND_DURATION = 180

    def __init__(self, window):
        super().__init__(window)
        self.window_ref = window
        self.position = 0.0
        self.maximum = 0.0
        self.client_height = 0.0
        self.content_height = 0.0
        self.target_id = "document"
        self._drag_offset = None
        self._visual_top = 0.0
        self._visual_height = 0.0
        self._geometry = None
        self._viewport_size = (1.0, 1.0)
        self._horizontal_offset = 0
        self._last_activity_time = None
        self._last_activity_position = 0.0
        self._last_scroll_speed = 0.0
        self._activity_collapsing = False
        self._drag_start_x = None
        self._drag_start_offset = 0
        self._expansion = 0.0
        self._expansion_animation = QVariantAnimation(self)
        self._expansion_animation.setStartValue(0.0)
        self._expansion_animation.setEndValue(1.0)
        self._expansion_animation.valueChanged.connect(self._set_expansion)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.setToolTip("Rama scrollbar")
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.setInterval(self.HIDE_DELAY)
        self.hide_timer.timeout.connect(self._hide_transient)
        self.hide()

    @property
    def thumb_height(self):
        if self.content_height <= 0:
            return self.height()
        ratio = self.client_height / self.content_height
        track_height = self.height()
        return min(track_height, max(self.MIN_THUMB_HEIGHT, track_height * ratio))

    @property
    def thumb_top(self):
        travel = self.height() - self.thumb_height
        if self.maximum <= 0:
            return 0
        return travel * min(1.0, max(0.0, self.position / self.maximum))

    def _set_expansion(self, value):
        self._expansion = float(value)
        self._update_hit_region()
        self.update()

    def _animate_expansion(self, expanded):
        self._expansion_animation.stop()
        self._expansion_animation.setStartValue(self._expansion)
        self._expansion_animation.setEndValue(1.0 if expanded else 0.0)
        self._expansion_animation.setDuration(
            self.EXPAND_DURATION if expanded else self.COLLAPSE_DURATION)
        self._expansion_animation.start()

    def _display_thumb(self):
        height = max(self.DOT_SIZE, self._visual_height)
        width = max(self.DOT_SIZE, self.THUMB_WIDTH)
        progress = self._expansion
        display_height = self.DOT_SIZE + (height - self.DOT_SIZE) * progress
        display_width = self.DOT_SIZE + (width - self.DOT_SIZE) * progress
        top = self._visual_top + (self._visual_height - display_height) / 2
        return display_width, display_height, top

    def _update_hit_region(self):
        if self.isHidden() or self.height() <= 0 or self._visual_height <= 0:
            self.clearMask()
            return
        width, height, top = self._display_thumb()
        self.setMask(QRegion(
            round((self.WIDTH - width) / 2), round(top),
            max(1, round(width)), max(1, round(height))))

    def update_metrics(self, metrics):
        try:
            values = {
                key: float(metrics[key])
                for key in ("position", "maximum", "client", "content")
            }
            if not all(math.isfinite(value) for value in values.values()):
                return
            self.position = max(0.0, values["position"])
            self.maximum = max(0.0, values["maximum"])
            self.client_height = max(0.0, values["client"])
            self.content_height = max(0.0, values["content"])
            self.target_id = str(metrics.get("target", "document"))
            rect = metrics["rect"]
            x, y, width, height = (
                float(rect[key]) for key in ("x", "y", "width", "height"))
            if not all(math.isfinite(value) for value in (x, y, width, height)):
                return
            self._geometry = (x, y, width, height)
            if width <= 1 or height <= 1:
                return
            self._viewport_size = (
                max(1.0, float(metrics["viewportWidth"])),
                max(1.0, float(metrics["viewportHeight"])),
            )
            active = bool(metrics.get("active", False))
        except (KeyError, TypeError, ValueError):
            return
        view = self.window_ref.current_view()
        if view is None:
            return
        self._position_overlay(view)
        self._visual_top = self.thumb_top
        self._visual_height = self.thumb_height
        if self.maximum <= 0 or self.height() <= 1:
            self._expansion_animation.stop()
            self._expansion = 0.0
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self.hide()
            self.update()
            return
        self.show()
        self.raise_()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        if active:
            transition = _activity_transition(self, self.position)
            if transition == "expand":
                self._animate_expansion(True)
            self.hide_timer.start()
        self._update_hit_region()
        self.update()

    def clear(self):
        self.hide_timer.stop()
        self._expansion_animation.stop()
        self.maximum = 0.0
        self.client_height = 0.0
        self.content_height = 0.0
        self.position = 0.0
        self.target_id = "document"
        self._visual_top = 0.0
        self._visual_height = 0.0
        self._geometry = None
        self._expansion = 0.0
        self._last_activity_time = None
        self._last_scroll_speed = 0.0
        self._activity_collapsing = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hide()

    def _hide_transient(self):
        if self._drag_offset is not None:
            self.hide_timer.start()
            return
        if self.underMouse():
            return
        self._activity_collapsing = True
        self._animate_expansion(False)

    def _position_overlay(self, view=None):
        if not self._geometry:
            return
        view = view or self.window_ref.current_view()
        if view is None:
            return
        x, y, width, height = self._geometry
        # CSS viewport coordinates map to the web view's logical widget coordinates.
        scale_x = view.width() / self._viewport_size[0]
        scale_y = view.height() / self._viewport_size[1]
        point = view.mapTo(self.window_ref, view.rect().topLeft())
        local_x = min(view.width(), max(0, round((x + width) * scale_x)))
        local_y = min(view.height(), max(0, round(y * scale_y)))
        local_bottom = min(
            view.height(), max(local_y + 1, round((y + height) * scale_y)))
        window_x = (point.x() + local_x - self.WIDTH + self.EDGE_MARGIN
                    + self._horizontal_offset)
        natural_height = local_bottom - local_y
        track_height = min(natural_height, self.MAX_HEIGHT)
        window_y = (point.y() + local_y
                    + max(0, (natural_height - track_height) // 2))
        window_x = min(max(0, window_x),
                       max(0, self.window_ref.width() - self.WIDTH))
        self.setGeometry(
            window_x,
            window_y,
            self.WIDTH,
            track_height,
        )

    def resize_overlay(self):
        self._position_overlay()
        if self.content_height > 0 and self.isVisible():
            self._visual_height = self.thumb_height
            self._visual_top = self.thumb_top
        self._update_hit_region()
        self.update()
        self.raise_()

    def paintEvent(self, _event):
        if not self.isVisible():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        thumb_width, thumb_height, top = self._display_thumb()
        color = self.thumb_color()
        thumb = QPainterPath()
        thumb.addRoundedRect(
            (self.WIDTH - thumb_width) / 2, top,
            thumb_width, thumb_height, thumb_width / 2,
            thumb_width / 2)
        painter.fillPath(thumb, color)

    def enterEvent(self, event):
        self._animate_expansion(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self._drag_offset is None:
            self.hide_timer.start()
        super().leaveEvent(event)

    @staticmethod
    def thumb_color():
        return QColor(state.THEME.get("scroll", "#808993"))

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self._drag_offset = event.position().y() - self._visual_top
        self._drag_start_x = event.globalPosition().x()
        self._drag_start_offset = self._horizontal_offset
        self._animate_expansion(True)
        self._drag_to(event.position().y())
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None:
            self._drag_to(event.position().y())
            delta_x = round(event.globalPosition().x() - self._drag_start_x)
            self._horizontal_offset = self._drag_start_offset + delta_x
            self._position_overlay()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        self._drag_start_x = None
        self.hide_timer.start()
        super().mouseReleaseEvent(event)

    def _drag_to(self, y):
        travel = max(1.0, self.height() - self.thumb_height)
        ratio = min(1.0, max(0.0, (y - self._drag_offset) / travel))
        target = self.target_id
        script = """
          (() => {
            const id = %s;
            const el = id === 'document' ? document.scrollingElement :
              window.__ramaScrollTargets && window.__ramaScrollTargets.get(id);
            if (el) el.scrollTop = %s * Math.max(0, el.scrollHeight - el.clientHeight);
          })();
        """ % (
            json.dumps(target),
            repr(ratio),
        )
        view = self.window_ref.current_view()
        if view is not None:
            view.page().runJavaScript(script)


class NativeRamaScrollbar(QWidget):
    """Compact Rama marker replacing a Qt scroll area's native vertical bar."""

    WIDTH = RamaScrollbar.WIDTH
    THUMB_WIDTH = RamaScrollbar.THUMB_WIDTH
    MAX_HEIGHT = RamaScrollbar.MAX_HEIGHT
    DOT_SIZE = RamaScrollbar.DOT_SIZE
    EDGE_MARGIN = RamaScrollbar.EDGE_MARGIN
    HIDE_DELAY = RamaScrollbar.HIDE_DELAY
    COLLAPSE_DURATION = RamaScrollbar.COLLAPSE_DURATION
    EXPAND_DURATION = RamaScrollbar.EXPAND_DURATION

    def __init__(self, area, bar):
        super().__init__(area)
        self.area = area
        self.bar = bar
        self._drag_offset = None
        self._drag_start_x = None
        self._drag_start_offset = 0
        self._horizontal_offset = 0
        self._visual_top = 0.0
        self._visual_height = 0.0
        self._expansion = 0.0
        self._last_activity_time = None
        self._last_activity_position = 0.0
        self._last_scroll_speed = 0.0
        self._activity_collapsing = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.setInterval(self.HIDE_DELAY)
        self.hide_timer.timeout.connect(self._hide_transient)
        self._expansion_animation = QVariantAnimation(self)
        self._expansion_animation.valueChanged.connect(self._set_expansion)
        area.installEventFilter(self)
        area.viewport().installEventFilter(self)
        bar.valueChanged.connect(self._on_value_changed)
        bar.rangeChanged.connect(self._on_range_changed)
        bar.sliderPressed.connect(lambda: self._on_value_changed(bar.value()))
        bar.sliderReleased.connect(self.hide_timer.start)
        self._update_geometry()
        self._refresh_metrics(False)

    def eventFilter(self, watched, event):
        if not shiboken6.isValid(self.area):
            return False
        viewport = self.area.viewport()
        if watched in (self.area, viewport) and event.type() in (
                QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.LayoutRequest):
            self._update_geometry()
            self._refresh_metrics(False)
        return False

    def _update_geometry(self):
        viewport = self.area.viewport()
        origin = viewport.mapTo(self.area, QPoint(0, 0))
        natural_height = viewport.height()
        height = min(natural_height, self.MAX_HEIGHT)
        y = origin.y() + max(0, (natural_height - height) // 2)
        x = (origin.x() + max(0, viewport.width() - self.WIDTH
                              + self.EDGE_MARGIN) + self._horizontal_offset)
        x = min(max(0, x), max(0, self.area.width() - self.WIDTH))
        self.setGeometry(
            x, y, self.WIDTH, height)
        self.raise_()

    def _set_expansion(self, value):
        self._expansion = float(value)
        self._update_hit_region()
        self.update()

    def _animate_expansion(self, expanded):
        self._expansion_animation.stop()
        self._expansion_animation.setStartValue(self._expansion)
        self._expansion_animation.setEndValue(1.0 if expanded else 0.0)
        self._expansion_animation.setDuration(
            self.EXPAND_DURATION if expanded else self.COLLAPSE_DURATION)
        self._expansion_animation.start()

    def _display_thumb(self):
        height = max(self.DOT_SIZE, self._visual_height)
        width = max(self.DOT_SIZE, self.THUMB_WIDTH)
        progress = self._expansion
        display_height = self.DOT_SIZE + (height - self.DOT_SIZE) * progress
        display_width = self.DOT_SIZE + (width - self.DOT_SIZE) * progress
        top = self._visual_top + (self._visual_height - display_height) / 2
        return display_width, display_height, top

    def _update_hit_region(self):
        if self.isHidden() or self.height() <= 0 or self._visual_height <= 0:
            self.clearMask()
            return
        width, height, top = self._display_thumb()
        self.setMask(QRegion(
            round((self.WIDTH - width) / 2), round(top),
            max(1, round(width)), max(1, round(height))))

    def _refresh_metrics(self, active):
        page = max(0, self.bar.pageStep())
        extent = max(0, self.bar.maximum() - self.bar.minimum()) + page
        track_height = max(0, self.height())
        self._visual_height = (
            min(track_height, max(RamaScrollbar.MIN_THUMB_HEIGHT,
                                  track_height * page / extent))
            if extent and track_height else 0)
        travel = max(0, track_height - self._visual_height)
        value_range = self.bar.maximum() - self.bar.minimum()
        ratio = ((self.bar.value() - self.bar.minimum()) / value_range
                 if value_range > 0 else 0)
        self._visual_top = travel * min(1.0, max(0.0, ratio))
        if value_range > 0 and track_height > 0:
            self._show_transient(active)
        else:
            self.hide_timer.stop()
            self._expansion_animation.stop()
            self._expansion = 0.0
            self.hide()
        self.update()

    def _on_value_changed(self, _value):
        if self._drag_offset is None:
            transition = _activity_transition(self, self.bar.value())
            if transition == "expand":
                self._animate_expansion(True)
        self._refresh_metrics(True)

    def _on_range_changed(self, _minimum, _maximum):
        self._refresh_metrics(False)

    def _show_transient(self, active=False):
        if self._visual_height <= 0:
            return
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.show()
        self.raise_()
        if active:
            self.hide_timer.start()
        self._update_hit_region()

    def _hide_transient(self):
        if self._drag_offset is not None:
            self.hide_timer.start()
            return
        if self.underMouse():
            return
        self._activity_collapsing = True
        self._animate_expansion(False)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        thumb_width, thumb_height, top = self._display_thumb()
        color = RamaScrollbar.thumb_color()
        thumb = QPainterPath()
        thumb.addRoundedRect(
            (self.WIDTH - thumb_width) / 2, top,
            thumb_width, thumb_height, thumb_width / 2, thumb_width / 2)
        painter.fillPath(thumb, color)

    def enterEvent(self, event):
        self._animate_expansion(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self._drag_offset is None:
            self.hide_timer.start()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self._drag_offset = event.position().y() - self._visual_top
        self._drag_start_x = event.globalPosition().x()
        self._drag_start_offset = self._horizontal_offset
        self._animate_expansion(True)
        self._drag_to(event.position().y())
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None:
            self._drag_to(event.position().y())
            delta_x = round(event.globalPosition().x() - self._drag_start_x)
            self._horizontal_offset = self._drag_start_offset + delta_x
            self._update_geometry()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        self._drag_start_x = None
        self.hide_timer.start()
        super().mouseReleaseEvent(event)

    def _drag_to(self, y):
        travel = max(1.0, self.height() - self._visual_height)
        ratio = min(1.0, max(0.0, (y - self._drag_offset) / travel))
        minimum = self.bar.minimum()
        self.bar.setValue(minimum + round(ratio * (self.bar.maximum() - minimum)))


class NativeScrollbarController(QObject):
    """Finds application scroll areas and adds their local Rama overlays."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.scan = QTimer(self)
        self.scan.setInterval(700)
        self.scan.timeout.connect(self.attach_all)
        self.scan.start()
        self.attach_all()

    def attach_all(self):
        for area in self.app.allWidgets():
            if not isinstance(area, QAbstractScrollArea):
                continue
            if getattr(area, "_rama_scrollbar_overlay", None):
                continue
            overlay = NativeRamaScrollbar(area, area.verticalScrollBar())
            area._rama_scrollbar_overlay = overlay


_native_scrollbar_controller = None


def install_native_scrollbars():
    global _native_scrollbar_controller
    app = QApplication.instance()
    if app is None:
        return
    if _native_scrollbar_controller is None:
        _native_scrollbar_controller = NativeScrollbarController(app)
    else:
        _native_scrollbar_controller.attach_all()
