"""True squircles: continuous-curvature corners (superellipse, n=5), painted
with anti-aliasing instead of CSS border-radius."""
import math

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QPushButton

from . import state

N = 5.0          # superellipse exponent (iOS-style squircle is ~5)


def squircle_path(rect, radius=None, n=N, steps=14):
    """Rounded rectangle whose corners are quarter superellipses."""
    r = QRectF(rect)
    rad = min(radius if radius is not None else r.height() / 2.4,
              r.width() / 2, r.height() / 2)
    rad = max(rad, 0.1)
    e = 2.0 / n
    p = QPainterPath()
    l, t, rt, b = r.left(), r.top(), r.right(), r.bottom()

    def corner(cx, cy, sx, sy):
        """Quarter superellipse; a=0 is the horizontal extreme, a=pi/2 the vertical one."""
        out = []
        for i in range(steps + 1):
            a = (i / steps) * (math.pi / 2)
            out.append(QPointF(cx + sx * rad * (abs(math.cos(a)) ** e),
                               cy + sy * rad * (abs(math.sin(a)) ** e)))
        return out

    pts = []
    pts += corner(l + rad, t + rad, -1, -1)                # left edge  -> top edge
    pts += corner(rt - rad, t + rad, 1, -1)[::-1]          # top edge   -> right edge
    pts += corner(rt - rad, b - rad, 1, 1)                 # right edge -> bottom edge
    pts += corner(l + rad, b - rad, -1, 1)[::-1]           # bottom edge-> left edge
    p.moveTo(pts[0])
    for q in pts[1:]:
        p.lineTo(q)
    p.closeSubpath()
    return p


def _parent_surface(widget):
    surface_keys = {
        "central": "bg",
        "RamaToolbar": "toolbar_fill",
        "cardHost": "panel",
        "panel": "panel",
        "card": "card",
        "tile": "card",
        "profileCard": "card_acc",
        "catCard": "card_acc",
        "settingsCard": "card_acc",
        "sideBar": "side_acc",
        "taskRow": "card",
        "noteListCard": "card",
        "reminderListCard": "card",
        "reminderToolbarPill": "card",
        "downloadsToolbarPill": "card",
        "fmtBar": "card",
        "taskComposer": "card",
        "notesHeader": "card",
        "clipboardHeader": "card",
        "tabActionsPill": "card",
    }
    parent = widget.parentWidget()
    while parent is not None:
        key = surface_keys.get(parent.objectName())
        if key:
            return QColor(state.THEME.get(key, "#f0f2f5"))
        parent = parent.parentWidget()
    return QColor(state.THEME.get("panel", "#f0f2f5"))


class SquircleFrame(QFrame):
    """Container with a theme-colored continuous-curvature background."""

    def __init__(self, kind="card", radius=None, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.radius = radius
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        theme = state.THEME
        fill_key = "panel" if self.kind == "panel" else "card"
        fill = QColor(theme.get(fill_key, "#ffffff"))
        edge = QColor(theme.get("border", "#888888"))
        painter.fillRect(self.rect(), _parent_surface(self))
        path = squircle_path(
            QRectF(self.rect()).adjusted(1, 1, -1, -1), self.radius)
        painter.fillPath(path, fill)
        painter.setPen(QPen(edge, 1))
        painter.drawPath(path)


class SquircleButton(QPushButton):
    """Button painted as a squircle. kind: 'button' | 'field' | 'accent'."""

    def __init__(self, text="", kind="button", radius=None, parent=None):
        super().__init__(text, parent)
        self.kind = kind
        self.radius = radius
        self.align_left = False
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def _colors(self):
        T = state.THEME
        if self.kind == "field":
            return QColor(T.get("field", "#ffffff")), QColor(T.get("field_border", "#888888"))
        if self.kind == "accent":
            fill = T.get("accent", "#0a84ff") if T.get("has_custom_accent") \
                else T.get("btn_on", "#dddddd")
            return QColor(fill), QColor(T.get("button_accent", T.get("border", "#888888")))
        return QColor(T.get("btn", "#dddddd")), QColor(T.get("border", "#888888"))

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), _parent_surface(self))
        fill, edge = self._colors()
        T = state.THEME
        if self.isEnabled():
            if self.isDown():
                fill = fill.darker(115)
            elif self.underMouse():
                fill = QColor(T.get("btn_hover", fill.name())) if self.kind != "accent" \
                    else fill.lighter(110)
        else:
            fill = QColor(T.get("btn_on", fill.name()))
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = squircle_path(rect, self.radius)
        p.fillPath(path, fill)
        if self.underMouse():
            edge = QColor(T.get("button_accent", edge.name()))
        p.setPen(QPen(edge, 1.0))
        p.drawPath(path)
        if self.hasFocus():            # visible keyboard-focus ring
            ring = QColor(T.get("button_accent", T.get("border", "#888888")))
            p.setPen(QPen(ring, 2.0))
            p.drawPath(squircle_path(QRectF(self.rect()).adjusted(2.5, 2.5, -2.5, -2.5),
                                     self.radius))
        p.setPen(QColor(T.get("dim", "#666666")) if not self.isEnabled() else
                 self.palette().buttonText().color() if
                 self.kind != "accent" or not T.get("has_custom_accent")
                 else QColor("white"))
        f = self.font()
        if self.kind == "accent":
            f.setBold(True)
        p.setFont(f)
        flags = (Qt.AlignmentFlag.AlignVCenter |
                 (Qt.AlignmentFlag.AlignLeft if self.align_left else Qt.AlignmentFlag.AlignHCenter))
        pad = 14 if self.align_left else 0
        p.drawText(self.rect().adjusted(pad, 0, -pad, 0), int(flags), self.text())

    def event(self, e):
        if e.type() in (QEvent.Type.HoverEnter, QEvent.Type.HoverLeave):
            self.update()
        return super().event(e)
