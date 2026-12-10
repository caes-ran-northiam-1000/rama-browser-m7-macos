"""RamaCombo: the single dropdown design used everywhere in Rama.

[ selected value (squircle) ][ ▾ (squircle) ]  -> popup with the options.
Accessible: keyboard (Up/Down/Home/End/Space/Enter/Esc), type-ahead jump,
visible focus ring, screen-reader name/description, and a filter box in the
popup when the list is long (e.g. fonts). API-compatible with the parts of
QComboBox the app uses.
"""
import time

from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QLineEdit,
                               QListWidget, QListWidgetItem, QSizePolicy,
                               QVBoxLayout, QWidget)

from .squircle import SquircleButton

FILTER_THRESHOLD = 12          # show the filter box above this many items


class _Popup(QFrame):
    picked = Signal(int)

    def __init__(self, parent, show_filter):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("comboPopup")
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(6)
        self.filter = None
        if show_filter:
            self.filter = QLineEdit()
            self.filter.setObjectName("comboFilter")
            self.filter.setPlaceholderText("Type to filter…")
            self.filter.setClearButtonEnabled(True)
            self.filter.setAccessibleName("Filter options")
            self.filter.textChanged.connect(self._apply_filter)
            self.filter.installEventFilter(self)
            v.addWidget(self.filter)
        self.list = QListWidget()
        self.list.setObjectName("comboList")
        self.list.setAccessibleName("Options")
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setMouseTracking(True)
        self.list.itemClicked.connect(self._choose)
        self.list.itemActivated.connect(self._choose)       # Enter / Return
        v.addWidget(self.list)

    def _choose(self, item):
        self.picked.emit(item.data(Qt.ItemDataRole.UserRole))
        self.close()

    def _apply_filter(self, text):
        t = text.lower().strip()
        first = None
        for i in range(self.list.count()):
            it = self.list.item(i)
            hide = bool(t) and t not in it.text().lower()
            it.setHidden(hide)
            if not hide and first is None:
                first = it
        if first is not None:
            self.list.setCurrentItem(first)

    def eventFilter(self, obj, ev):
        # in the filter box: Up/Down move through the list, Enter picks
        if obj is self.filter and ev.type() == QEvent.Type.KeyPress:
            k = ev.key()
            if k in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                self.list.setFocus()
                self.list.keyPressEvent(ev)
                return True
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                it = self.list.currentItem()
                if it is not None and not it.isHidden():
                    self._choose(it)
                return True
        return super().eventFilter(obj, ev)


class RamaCombo(QWidget):
    currentIndexChanged = Signal(int)
    currentTextChanged = Signal(str)
    activated = Signal(int)

    class SizeAdjustPolicy:          # mirrors QComboBox.SizeAdjustPolicy names
        AdjustToContents = 0
        AdjustToContentsOnFirstShow = 1
        AdjustToMinimumContentsLengthWithIcon = 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ramaCombo")
        self._items = []             # [(text, data)]
        self._index = -1
        self._adjust = False
        self._typed, self._typed_at = "", 0.0
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.value_btn = SquircleButton("", kind="field")
        self.value_btn.setObjectName("comboValue")
        self.value_btn.align_left = True
        self.value_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.value_btn.setMinimumHeight(38)
        self.value_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.value_btn.installEventFilter(self)
        self.arrow_btn = SquircleButton("▾", kind="button")
        self.arrow_btn.setObjectName("comboArrow")
        self.arrow_btn.setFixedSize(38, 38)
        self.arrow_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)   # one tab stop per dropdown
        self.arrow_btn.setAccessibleName("Open options")
        row.addWidget(self.value_btn, 1)
        row.addWidget(self.arrow_btn, 0)
        self.value_btn.clicked.connect(self.showPopup)
        self.arrow_btn.clicked.connect(self.showPopup)
        self.setFocusProxy(self.value_btn)
        self.setMinimumWidth(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._describe()

    # ---- accessibility ---------------------------------------------------
    def setAccessibleName(self, name):
        super().setAccessibleName(name)
        self.value_btn.setAccessibleName(name)
        self._describe()

    def _describe(self):
        self.value_btn.setAccessibleDescription(
            f"Dropdown, current value {self.currentText() or 'none'}. "
            "Press Space or Enter to open, Up and Down to change, or type to jump.")
        self.value_btn.setToolTip(self.currentText())

    # ---- QComboBox-compatible API -------------------------------------
    def setSizeAdjustPolicy(self, p):
        self._adjust = (p == 0 or getattr(p, "value", None) == 0)
        self._fit()

    def setEditable(self, _on):      # value field is a squircle button; no free text
        pass

    def setMinimumContentsLength(self, _n):
        pass

    def addItem(self, text, data=None):
        self._items.append((str(text), data))
        if self._index < 0:
            self._set_index(0, emit=False)
        self._fit()

    def addItems(self, texts):
        for t in texts:
            self.addItem(t)

    def clear(self):
        self._items, self._index = [], -1
        self.value_btn.setText("")
        self._describe()

    def count(self):
        return len(self._items)

    def itemText(self, i):
        return self._items[i][0] if 0 <= i < len(self._items) else ""

    def itemData(self, i, role=None):
        return self._items[i][1] if 0 <= i < len(self._items) else None

    def currentIndex(self):
        return self._index

    def currentText(self):
        return self.itemText(self._index)

    def currentData(self, role=None):
        return self.itemData(self._index)

    def findText(self, text, *a):
        return next((i for i, (t, _) in enumerate(self._items) if t == text), -1)

    def findData(self, data, *a):
        return next((i for i, (_, d) in enumerate(self._items) if d == data), -1)

    def setCurrentIndex(self, i):
        if 0 <= i < len(self._items):
            self._set_index(i)

    def setCurrentText(self, text):
        i = self.findText(str(text))
        if i >= 0:
            self._set_index(i)

    def _set_index(self, i, emit=True):
        changed = i != self._index
        self._index = i
        self.value_btn.setText(self.itemText(i))
        self._describe()
        if emit and changed and not self.signalsBlocked():
            self.currentIndexChanged.emit(i)
            self.currentTextChanged.emit(self.itemText(i))

    def _fit(self):
        if self._adjust and self._items:
            w = max(self.value_btn.fontMetrics().horizontalAdvance(t) for t, _ in self._items)
            self.setMinimumWidth(min(w + 100, 360))
            self.setMaximumWidth(min(w + 100, 360))

    def setEnabled(self, on):
        super().setEnabled(on)

    # ---- keyboard ---------------------------------------------------------
    def eventFilter(self, obj, ev):
        if obj is self.value_btn and ev.type() == QEvent.Type.KeyPress:
            if self._key(ev):
                return True
        return super().eventFilter(obj, ev)

    def _key(self, e):
        k, n = e.key(), len(self._items)
        if not n:
            return False
        step = None
        if k == Qt.Key.Key_Down:
            step = min(self._index + 1, n - 1)
        elif k == Qt.Key.Key_Up:
            step = max(self._index - 1, 0)
        elif k == Qt.Key.Key_Home:
            step = 0
        elif k == Qt.Key.Key_End:
            step = n - 1
        if step is not None:
            if step != self._index:
                self._set_index(step)
                self.activated.emit(step)
            return True
        if k in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.showPopup()
            return True
        txt = e.text()
        if txt and txt.isprintable() and not (e.modifiers() & (
                Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier)):
            return self._type_ahead(txt)
        return False

    def _type_ahead(self, ch):
        now = time.monotonic()
        self._typed = (self._typed if now - self._typed_at < 0.9 else "") + ch.lower()
        self._typed_at = now
        order = list(range(self._index + 1, len(self._items))) + list(range(0, self._index + 1))
        if len(self._typed) > 1:                       # keep current match while refining
            order = [self._index] + order
        for i in order:
            if self.itemText(i).lower().startswith(self._typed):
                if i != self._index:
                    self._set_index(i)
                    self.activated.emit(i)
                return True
        return True

    # ---- popup ----------------------------------------------------------
    def showPopup(self):
        if not self._items or not self.isEnabled():
            return
        pop = _Popup(self, len(self._items) > FILTER_THRESHOLD)
        pop.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        for i, (t, _) in enumerate(self._items):
            it = QListWidgetItem(t)
            it.setData(Qt.ItemDataRole.UserRole, i)
            pop.list.addItem(it)
        pop.list.setCurrentRow(max(0, self._index))
        rows = min(len(self._items), 8)
        h = rows * 36 + 20 + (46 if pop.filter else 0)
        pop.setFixedSize(max(self.width(), 180), h)
        surface = self.palette().base().color().name()
        pop.list.setStyleSheet(
            f"QListWidget#comboList{{background:{surface};border:none;}}"
                               "QListWidget#comboList::item{padding:7px 12px;border-radius:14px;}")
        pop.picked.connect(self._picked)
        pop.move(self.mapToGlobal(QPoint(0, self.height() + 4)))
        pop.show()
        pop.list.scrollToItem(pop.list.currentItem(), QAbstractItemView.ScrollHint.PositionAtCenter)
        (pop.filter or pop.list).setFocus()

    def _picked(self, i):
        self._set_index(i)
        self.activated.emit(i)
        self.value_btn.setFocus()

    def wheelEvent(self, e):
        e.ignore()
