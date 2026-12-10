"""Rama-native appearance popups: font management and accent management."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase
from PySide6.QtWidgets import (QColorDialog, QDialog, QFrame,
    QCheckBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QRadioButton, QVBoxLayout,
    QWidget, QButtonGroup)
from .combo import RamaCombo
from . import state, fonts as fontmod, profiles

PALETTE = [
    ("Ocean", "#1689F8"), ("Sky", "#29B8D8"), ("Leaf", "#35A86B"),
    ("Sun", "#E8A72E"), ("Coral", "#F06B55"), ("Rose", "#E55283"),
    ("Violet", "#8056D9"),
]


def _soft_tint(color, amount=.84):
    source = QColor(color)
    white = QColor("#ffffff")
    return QColor(
        round(source.red() * (1 - amount) + white.red() * amount),
        round(source.green() * (1 - amount) + white.green() * amount),
        round(source.blue() * (1 - amount) + white.blue() * amount),
    ).name()

class SquircleDialog(QDialog):
    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(520)
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(22, 20, 22, 20)
        self.root.setSpacing(14)
        self.setStyleSheet("QDialog{border-radius:26px;} QFrame#appearanceCard{border:1px solid palette(mid);border-radius:22px;padding:8px;} QPushButton{border-radius:18px;min-height:38px;padding:5px 16px;} QRadioButton{spacing:8px;padding:7px;}")
    def actions(self, apply_fn, reset_fn):
        row=QHBoxLayout(); row.addStretch(1)
        reset=QPushButton("Reset to Defaults"); reset.clicked.connect(reset_fn)
        apply=QPushButton("Apply"); apply.setObjectName("primarySquircle"); apply.clicked.connect(apply_fn)
        row.addWidget(reset); row.addWidget(apply); self.root.addLayout(row)

class FontManagerDialog(SquircleDialog):
    def __init__(self, parent):
        super().__init__(parent, "Rama Intrinsic Font Changer")
        F=state.FONT_STATE
        self.root.addWidget(QLabel("Choose the typeface used throughout Rama."))
        card=QFrame(); card.setObjectName("appearanceCard"); grid=QGridLayout(card); grid.setSpacing(10)
        grid.addWidget(QLabel("System font family"),0,0)
        self.family=RamaCombo(); self.family.setEditable(True); self.family.addItems(sorted(QFontDatabase.families()))
        self.family.setCurrentText(F.get("family") or state.DEFAULT_APP_FONT.family()); grid.addWidget(self.family,0,1)
        grid.addWidget(QLabel("Font style"),1,0)
        self.style=RamaCombo(); self._styles(); grid.addWidget(self.style,1,1)
        grid.addWidget(QLabel("Font size"),2,0)
        self.size=RamaCombo(); self.size.addItems([str(n) for n in range(9,33)]); self.size.setCurrentText(str(F.get("size",13))); grid.addWidget(self.size,2,1)
        self.family.currentTextChanged.connect(self._styles)
        self.root.addWidget(card)
        self.root.addWidget(QLabel("Application scope"))
        self.scope=QButtonGroup(self)
        self.ui=QRadioButton("Rama Interface only"); self.both=QRadioButton("Rama + Websites")
        self.scope.addButton(self.ui,0); self.scope.addButton(self.both,1)
        (self.both if F.get("override") else self.ui).setChecked(True)
        self.root.addWidget(self.ui); self.root.addWidget(self.both)
        self.preview=QLabel("Aa Bb Cc 123 — The quick brown fox"); self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter); self.preview.setMinimumHeight(62); self.root.addWidget(self.preview)
        self.family.currentTextChanged.connect(self._preview); self.style.currentTextChanged.connect(self._preview); self.size.currentTextChanged.connect(self._preview)
        self.actions(self.apply_changes,self.reset_defaults)
        self._preview()
    def _styles(self,*_):
        fam=self.family.currentText().strip()
        current=self.style.currentText()
        self.style.blockSignals(True); self.style.clear()
        styles=QFontDatabase.styles(fam) if fam else []
        self.style.addItems(styles or ["Regular"])
        if current in styles: self.style.setCurrentText(current)
        elif state.FONT_STATE.get("style") in styles: self.style.setCurrentText(state.FONT_STATE["style"])
        self.style.blockSignals(False)
    def _preview(self,*_):
        f=QFontDatabase.font(self.family.currentText(),self.style.currentText(),int(self.size.currentText() or 13)); f.setPixelSize(int(self.size.currentText() or 13)); self.preview.setFont(f)
    def apply_changes(self):
        fam=self.family.currentText().strip()
        if not fam: return
        F=state.FONT_STATE; F.update(family=fam,style=self.style.currentText() or "Regular",size=int(self.size.currentText()),ui=True,override=self.both.isChecked())
        fontmod.save_font_state(); fontmod.apply_ui_font(); profiles.apply_fonts(live=True)
        self.accept()
    def reset_defaults(self):
        F=state.FONT_STATE; F.update(family=state.DEFAULT_APP_FONT.family(),style="Regular",size=13,ui=False,override=False)
        fontmod.save_font_state(); fontmod.apply_ui_font(); profiles.apply_fonts(live=True)
        self.accept()

class AccentManagerDialog(SquircleDialog):
    def __init__(self, parent):
        super().__init__(parent, "Rama Accent")
        self.setMinimumWidth(600)
        self.setMaximumWidth(700)
        self.start = state.S.value("accent_gradient_start", "#1689F8", type=str)
        self.end = state.S.value("accent_gradient_end", "#B6DCFF", type=str)
        self.gradient = state.S.value("accent_gradient_enabled", False, type=bool)
        self.selected = (
            state.S.value("accent_color", "#1689F8", type=str) or "#1689F8")
        self._selection_kind = "solid"

        title = QLabel("Make Rama yours")
        title.setObjectName("panelTitle")
        self.root.addWidget(title)
        self.root.addWidget(QLabel("Choose a color or a soft fade for your accent."))

        self.primary_group = QButtonGroup(self)
        self.primary_buttons = []
        primary_grid = QGridLayout()
        primary_grid.setHorizontalSpacing(12)
        primary_grid.setVerticalSpacing(4)
        for index, (name, color) in enumerate(PALETTE):
            button = QPushButton()
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.setCheckable(True)
            button.setFixedSize(44, 44)
            button.setStyleSheet(
                f"QPushButton{{background:{color};border:3px solid transparent;"
                "border-radius:22px;}"
                "QPushButton:checked{border:3px solid palette(text);}")
            self.primary_group.addButton(button, index)
            button.clicked.connect(
                lambda _checked=False, c=color: self._select_solid(c))
            primary_grid.addWidget(button, 0, index)
            self.primary_buttons.append(button)
        self.root.addWidget(QLabel("PRIMARY COLORS"))
        self.root.addLayout(primary_grid)

        self.fade_group = QButtonGroup(self)
        self.fade_buttons = []
        fade_grid = QGridLayout()
        fade_grid.setHorizontalSpacing(8)
        for index, (name, color) in enumerate(PALETTE):
            tint = _soft_tint(color)
            button = QPushButton()
            button.setAccessibleName(name + " soft fade")
            button.setToolTip(name + " soft fade")
            button.setCheckable(True)
            button.setFixedSize(64, 34)
            button.setStyleSheet(
                f"QPushButton{{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,"
                f"stop:0 {color},stop:1 {tint});border:2px solid transparent;"
                "border-radius:13px;}"
                "QPushButton:checked{border:2px solid palette(text);}")
            self.fade_group.addButton(button, index)
            button.clicked.connect(
                lambda _checked=False, c=color, e=tint:
                self._select_fade(c, e))
            fade_grid.addWidget(button, 0, index)
            self.fade_buttons.append(button)
        self.root.addWidget(QLabel("SOFT FADE GRADIENTS"))
        self.root.addLayout(fade_grid)

        custom_row = QHBoxLayout()
        self.custom_button = QPushButton("Pick your own color…")
        self.custom_button.clicked.connect(self._pick_custom_color)
        custom_row.addWidget(self.custom_button)
        self.gradient_check = QCheckBox("Use a gradient accent")
        self.gradient_check.setChecked(self.gradient)
        self.gradient_check.toggled.connect(self._gradient_toggled)
        custom_row.addWidget(self.gradient_check)
        custom_row.addStretch(1)
        self.root.addLayout(custom_row)

        endpoints = QHBoxLayout()
        self.start_btn = QPushButton("Start color")
        self.end_btn = QPushButton("End color")
        self.start_btn.clicked.connect(lambda: self._pick_gradient(True))
        self.end_btn.clicked.connect(lambda: self._pick_gradient(False))
        endpoints.addWidget(self.start_btn)
        endpoints.addWidget(self.end_btn)
        self.root.addLayout(endpoints)
        self.gradient_bar = QFrame()
        self.gradient_bar.setObjectName("accentGradientBar")
        self.gradient_bar.setFixedHeight(20)
        self.root.addWidget(self.gradient_bar)

        actions = QHBoxLayout()
        actions.addStretch(1)
        reset = QPushButton("Reset Accent")
        reset.clicked.connect(self.reset_defaults)
        apply = QPushButton("Apply")
        apply.setObjectName("primarySquircle")
        apply.clicked.connect(self.apply_changes)
        actions.addWidget(reset)
        actions.addWidget(apply)
        self.root.addLayout(actions)
        self.gradient_check.toggled.connect(self._preview)
        self._sync_selection()
        self._preview()

    def _sync_selection(self):
        self.primary_group.setExclusive(False)
        self.fade_group.setExclusive(False)
        for button in self.primary_buttons + self.fade_buttons:
            button.setChecked(False)
        self.primary_group.setExclusive(True)
        self.fade_group.setExclusive(True)
        if self._selection_kind == "solid":
            index = next(
                (i for i, (_, color) in enumerate(PALETTE)
                 if color.lower() == self.selected.lower()), -1)
            if index >= 0:
                self.primary_buttons[index].setChecked(True)
        elif self._selection_kind == "fade":
            index = next(
                (i for i, (_, color) in enumerate(PALETTE)
                 if color.lower() == self.start.lower()), -1)
            if index >= 0:
                self.fade_buttons[index].setChecked(True)

    def _select_solid(self, color):
        self.selected = color
        self.start = color
        self._selection_kind = "solid"
        self.gradient_check.setChecked(False)
        self._sync_selection()
        self._preview()

    def _select_fade(self, color, end):
        self.start, self.end = color, end
        self.selected = color
        self._selection_kind = "fade"
        self.gradient_check.setChecked(True)
        self._sync_selection()
        self._preview()

    def _pick_custom_color(self):
        color = QColorDialog.getColor(QColor(self.selected), self, "Choose accent")
        if color.isValid():
            self.selected = self.start = color.name()
            self._selection_kind = "custom"
            self.gradient_check.setChecked(False)
            self._sync_selection()
            self._preview()

    def _pick_gradient(self, first):
        current = self.start if first else self.end
        color = QColorDialog.getColor(QColor(current), self, "Gradient color")
        if color.isValid():
            if first:
                self.start = color.name()
            else:
                self.end = color.name()
            self._selection_kind = "custom_gradient"
            self.gradient_check.setChecked(True)
            self._sync_selection()
            self._preview()

    def _gradient_toggled(self, enabled):
        if enabled and self._selection_kind == "solid":
            self.start = self.selected
            self.end = _soft_tint(self.selected, .84)
        self._preview()

    def _preview(self, *_):
        self.start_btn.setStyleSheet(f"background:{self.start};")
        self.end_btn.setStyleSheet(f"background:{self.end};")
        if self.gradient_check.isChecked():
            fill = (f"qlineargradient(x1:0,y1:0,x2:1,y2:0,"
                    f"stop:0 {self.start},stop:1 {self.end})")
        else:
            fill = self.selected
        self.gradient_bar.setStyleSheet(
            f"QFrame#accentGradientBar{{background:{fill};border-radius:10px;}}")

    def apply_changes(self):
        if self.gradient_check.isChecked():
            state.S.setValue("accent_gradient_start", self.start)
            state.S.setValue("accent_gradient_end", self.end)
            state.S.setValue("accent_gradient_enabled", True)
            state.S.setValue("accent_color", self.start)
        else:
            state.S.setValue("accent_gradient_enabled", False)
            state.S.setValue("accent_color", self.selected)
        state.S.sync()
        from .themes import apply_theme
        apply_theme()
        self.accept()

    def reset_defaults(self):
        for key in ("accent_color", "accent_gradient_start",
                    "accent_gradient_end", "accent_gradient_enabled"):
            state.S.remove(key)
        from .themes import apply_theme
        apply_theme()
        self.accept()
