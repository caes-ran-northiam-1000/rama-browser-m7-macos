"""Profile setup and management dialogs."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from . import profiles as pf
from .popups import avatar_pixmap
from .util import bind


class ProfileEditor(QDialog):
    """Create (or edit) a profile: a name and a colour."""

    def __init__(self, parent, title="New Profile", name="", color=None, intro=""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(380)
        self.color = color or pf.PALETTE[len(pf.book().items()) % len(pf.PALETTE)]
        v = QVBoxLayout(self)
        v.setSpacing(12)
        if intro:
            lab = QLabel(intro)
            lab.setWordWrap(True)
            v.addWidget(lab)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self.preview)
        self.name = QLineEdit(name)
        self.name.setPlaceholderText("Profile name")
        self.name.textChanged.connect(self._paint)
        v.addWidget(self.name)
        row = QHBoxLayout()
        row.addStretch(1)
        for c in pf.PALETTE:
            b = QPushButton()
            b.setFixedSize(28, 28)
            b.setStyleSheet("background:%s;border-radius:14px;border:2px solid transparent;" % c)
            b.clicked.connect(bind(self._pick, c))
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel, ok = QPushButton("Cancel"), QPushButton("Save")
        ok.setDefault(True)
        cancel.clicked.connect(bind(self.reject))
        ok.clicked.connect(bind(self.accept))
        btns.addWidget(cancel)
        btns.addWidget(ok)
        v.addLayout(btns)
        self._paint()

    def _pick(self, c):
        self.color = c
        self._paint()

    def _paint(self, *_):
        self.preview.setPixmap(avatar_pixmap(self.name.text() or "?", self.color, 72))

    def result_values(self):
        return self.name.text().strip(), self.color


def first_run_setup(window):
    dlg = ProfileEditor(window, "Welcome to Rama", "", pf.PALETTE[0],
                        "Set up your first profile. You can add more at any time from "
                        "the profile icon in the toolbar.")
    if dlg.exec():
        name, color = dlg.result_values()
        pf.book().update("default", name or "Me", color)
    window.refresh_profile_button()


class ProfileManager(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.win = window
        self.setWindowTitle("Manage Profiles")
        self.resize(420, 420)
        v = QVBoxLayout(self)
        self.list = QListWidget()
        self.list.setIconSize(self.list.iconSize() * 1.6)
        v.addWidget(self.list, 1)
        row = QHBoxLayout()
        for text, fn in (("Add…", self.add), ("Edit…", self.edit),
                         ("Open", self.open_sel), ("Delete", self.delete)):
            b = QPushButton(text)
            b.clicked.connect(bind(fn))
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("Done")
        close.clicked.connect(bind(self.accept))
        row.addWidget(close)
        v.addLayout(row)
        self.reload()

    def reload(self):
        self.list.clear()
        for p in pf.book().items():
            it = QListWidgetItem(QIcon(avatar_pixmap(p["name"], p["color"], 34)),
                                 p["name"] + ("   (this window)" if p["id"] == self.win.profile_id else ""))
            it.setData(Qt.ItemDataRole.UserRole, p["id"])
            self.list.addItem(it)

    def _sel(self):
        it = self.list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def add(self):
        dlg = ProfileEditor(self)
        if dlg.exec():
            name, color = dlg.result_values()
            pf.book().add(name, color)
            self.reload()

    def edit(self):
        pid = self._sel()
        if not pid:
            return
        p = pf.book().get(pid)
        dlg = ProfileEditor(self, "Edit Profile", p["name"], p["color"])
        if dlg.exec():
            name, color = dlg.result_values()
            pf.book().update(pid, name, color)
            from . import workspaces
            workspaces.profile_renamed(pid, name)
            self.reload()
            self.win.refresh_profile_button()

    def open_sel(self):
        pid = self._sel()
        if pid:
            self.win.switch_profile(pid)

    def delete(self):
        pid = self._sel()
        if not pid:
            return
        if pid == "default":
            QMessageBox.information(self, "Profiles", "The main profile can't be deleted.")
            return
        if pid == self.win.profile_id:
            QMessageBox.information(self, "Profiles", "Close this profile's windows first.")
            return
        if QMessageBox.question(self, "Delete profile",
                                "Delete this profile and its cookies, logins and cache? "
                                "Saved Workspaces are retained, but require a profile "
                                "with the same name to open them later.") == \
                QMessageBox.StandardButton.Yes:
            pf.book().delete(pid)
            self.reload()
