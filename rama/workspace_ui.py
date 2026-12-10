"""Workspace management dialog."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton,
                               QInputDialog, QVBoxLayout)

from . import workspaces
from .util import bind


class WorkspaceManager(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Workspaces")
        self.resize(520, 440)
        layout = QVBoxLayout(self)
        note = QLabel(
            "Workspaces save tabs, groups, order, and the active tab. Cookies, "
            "history, settings, and profile data remain separate.")
        note.setWordWrap(True)
        note.setObjectName("meta")
        layout.addWidget(note)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda *_: self.activate_selected())
        layout.addWidget(self.list, 1)

        row = QHBoxLayout()
        for label, fn in (
                ("Save Current…", self.save_current),
                ("Switch", self.activate_selected),
                ("Rename…", self.rename_selected),
                ("Delete", self.delete_selected)):
            button = QPushButton(label)
            button.clicked.connect(bind(fn))
            row.addWidget(button)
        layout.addLayout(row)
        done = QPushButton("Done")
        done.clicked.connect(bind(self.accept))
        layout.addWidget(done, 0, Qt.AlignmentFlag.AlignRight)
        self.reload()

    def reload(self):
        self.list.clear()
        active_id = getattr(self.window, "workspace_id", None)
        profile_name = self.window.current_profile_info()["name"]
        active_item = None
        matching_profile_item = None
        for record in workspaces.items():
            active = "  ·  Active" if record["id"] == active_id else ""
            profile = str(record.get("profile_name", "Default profile"))
            item = QListWidgetItem(
                f"{record.get('name', 'Workspace')}{active}  —  {profile}")
            item.setData(Qt.ItemDataRole.UserRole, record["id"])
            self.list.addItem(item)
            if record["id"] == active_id:
                active_item = item
            elif (matching_profile_item is None
                  and profile.casefold() == profile_name.casefold()):
                matching_profile_item = item
        if active_item or matching_profile_item:
            self.list.setCurrentItem(active_item or matching_profile_item)

    def _selected_id(self):
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def save_current(self):
        name, ok = QInputDialog.getText(self, "Save Workspace", "Workspace name:")
        if not ok:
            return
        try:
            record = workspaces.create(self.window, name)
        except ValueError as exc:
            QMessageBox.information(self, "Workspaces", str(exc))
            return
        self.window.flash(f"Workspace “{record['name']}” saved.")
        self.reload()

    def activate_selected(self):
        record = workspaces.find(self._selected_id())
        if record is None:
            return
        if self.window.activate_workspace(record):
            self.accept()

    def rename_selected(self):
        record = workspaces.find(self._selected_id())
        if record is None:
            return
        name, ok = QInputDialog.getText(
            self, "Rename Workspace", "Workspace name:",
            text=record["name"])
        if not ok:
            return
        try:
            workspaces.rename(record["id"], name)
        except ValueError as exc:
            QMessageBox.information(self, "Workspaces", str(exc))
            return
        self.reload()

    def delete_selected(self):
        record = workspaces.find(self._selected_id())
        if record is None:
            return
        answer = QMessageBox.question(
            self, "Delete Workspace",
            f"Delete the saved “{record['name']}” workspace? "
            "Open tabs will not be closed.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        workspaces.delete(record["id"])
        if getattr(self.window, "workspace_id", None) == record["id"]:
            self.window.workspace_id = None
            from .browser import schedule_session_save
            schedule_session_save()
        self.reload()
