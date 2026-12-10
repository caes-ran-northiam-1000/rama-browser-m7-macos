"""User app: profile management, account statistics, sync and data portability."""
import os
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QMessageBox, QPushButton, QScrollArea, QTabWidget, QVBoxLayout,
    QWidget,
)

from . import profile_access, profiles, state
from .config import CACHE_DIR, DATA_DIR
from .data_lifecycle import (backup_category_status, clear_records,
                             inventory_entries, verify_backup)
from .panels import Panel
from .popups import avatar_pixmap
from .util import dir_size, human_size


class BackupUnlockDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Verify backup")
        self.setMinimumWidth(400)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "Unlock a Rama backup to verify its category coverage and compare "
            "included data with the current local records. The passphrase and "
            "contents are not saved by this screen."))
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.secret.setPlaceholderText("Backup passphrase or recovery key")
        layout.addWidget(self.secret)
        self.recovery = QCheckBox("Use recovery key")
        layout.addWidget(self.recovery)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel |
            QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class ProfilePasswordDialog(QDialog):
    def __init__(self, parent, profile):
        super().__init__(parent)
        self.profile = profile
        self.setWindowTitle("Profile password")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        intro = QLabel(
            "This password gates future access to the profile in Rama. "
            "Already-open windows stay available, and profile files are not "
            "encrypted by this setting.")
        intro.setObjectName("meta")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.current = QLineEdit()
        self.current.setEchoMode(QLineEdit.EchoMode.Password)
        self.current.setPlaceholderText("Current password")
        self.current.setVisible(profile_access.has_password(profile))
        if self.current.isVisible():
            form.addRow("Current password", self.current)
        self.new = QLineEdit()
        self.new.setEchoMode(QLineEdit.EchoMode.Password)
        self.new.setPlaceholderText("At least 8 characters")
        self.confirm = QLineEdit()
        self.confirm.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm.setPlaceholderText("Repeat new password")
        form.addRow("New password", self.new)
        form.addRow("Confirm password", self.confirm)
        layout.addLayout(form)
        self.error = QLabel()
        self.error.setObjectName("meta")
        self.error.setStyleSheet("color: palette(bright-text);")
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        if profile_access.has_password(profile):
            remove = QPushButton("Remove password")
            remove.setObjectName("userSecondaryButton")
            remove.clicked.connect(self._remove)
            buttons.addWidget(remove)
        self.save = QPushButton(
            "Update password" if profile_access.has_password(profile)
            else "Set password")
        self.save.setObjectName("primarySquircle")
        self.save.clicked.connect(self._submit)
        buttons.addWidget(cancel)
        buttons.addWidget(self.save)
        layout.addLayout(buttons)
        self.setStyleSheet(
            "QLineEdit{min-height:24px;} QPushButton{min-height:34px;}")

    def _remove(self):
        try:
            profile_access.clear_password(
                self.profile["id"], self.current.text())
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        self.accept()

    def _submit(self):
        try:
            if self.new.text() != self.confirm.text():
                raise ValueError("The new passwords do not match.")
            profile_access.set_password(
                self.profile["id"], self.new.text(),
                self.current.text() if profile_access.has_password(self.profile)
                else None)
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        self.accept()


class UserPanel(Panel):
    title = "Your Rama"

    def __init__(self, window):
        super().__init__(window)
        self.root.setContentsMargins(26, 22, 26, 24)
        self.root.setSpacing(14)

        self.pages = QTabWidget()
        self.root.addWidget(self.pages, 1)

        self.overview_page = QScrollArea()
        self.overview_page.setWidgetResizable(True)
        self.overview_page.setFrameShape(QScrollArea.Shape.NoFrame)
        self.overview = QWidget()
        self.overview_layout = QVBoxLayout(self.overview)
        self.overview_layout.setContentsMargins(4, 8, 12, 12)
        self.overview_layout.setSpacing(16)
        self.overview_page.setWidget(self.overview)
        self.pages.addTab(self.overview_page, "Overview")

        self.sync_page = QScrollArea()
        self.sync_page.setWidgetResizable(True)
        self.sync_page.setFrameShape(QScrollArea.Shape.NoFrame)
        self.sync_content = QWidget()
        self.sync_layout = QVBoxLayout(self.sync_content)
        self.sync_layout.setContentsMargins(4, 10, 14, 14)
        self.sync_layout.setSpacing(16)
        self.sync_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.sync_page.setWidget(self.sync_content)
        self.pages.addTab(self.sync_page, "Sync & Backup")
        from .sync_ui import build_section
        if state.SYNC is not None:
            build_section(self.sync_layout, UserPanel)
        else:
            message = QLabel("Sync services are not available yet.")
            message.setObjectName("meta")
            self.sync_layout.addWidget(message)
        self.data_page = QScrollArea()
        self.data_page.setWidgetResizable(True)
        self.data_page.setFrameShape(QScrollArea.Shape.NoFrame)
        self.data_content = QWidget()
        self.data_layout = QVBoxLayout(self.data_content)
        self.data_layout.setContentsMargins(4, 10, 14, 14)
        self.data_layout.setSpacing(12)
        self.data_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.data_page.setWidget(self.data_content)
        self.pages.addTab(self.data_page, "Data & Keys")
        self._verified_backup = None
        self._refresh_overview()
        self._refresh_data_inventory()

    @staticmethod
    def _card(layout, title=None, note=None):
        card = QFrame()
        card.setObjectName("settingsCard")
        card.setMaximumWidth(780)
        inner = QVBoxLayout(card)
        inner.setContentsMargins(20, 16, 20, 18)
        inner.setSpacing(12)
        if title:
            heading = QLabel(title)
            heading.setStyleSheet("font-size:14px; font-weight:700;")
            inner.addWidget(heading)
        if note:
            description = QLabel(note)
            description.setObjectName("meta")
            description.setWordWrap(True)
            inner.addWidget(description)
        layout.addWidget(card, 0, Qt.AlignmentFlag.AlignLeft)
        return inner

    @staticmethod
    def _count(store, attr="all_records"):
        if store is None:
            return 0
        value = getattr(store, attr, [])
        if callable(value):
            value = value()
        return len(value or [])

    def stats(self):
        book = profiles.book()
        history = self._count(state.HISTORY, "items")
        bookmarks = self._count(state.BOOKMARKS, "items")
        downloads = self._count(state.DOWNLOADS, "records")
        return {
            "Profiles": len(book.items()),
            "Open tabs": sum(
                len(win.views) for win in state.WINDOWS
                if not win.private and not win._closing),
            "Bookmarks": bookmarks,
            "History": history,
            "Notes": self._count(state.NOTES),
            "Reminders": self._count(state.TASKS),
            "Clipboard items": self._count(
                getattr(state.CLIPS, "store", None)),
            "Downloads": downloads,
            "Saved logins": len(state.PASSWORDS.rows())
            if state.PASSWORDS is not None else 0,
            "Local data": human_size(dir_size(DATA_DIR)),
        }

    def _refresh_overview(self):
        while self.overview_layout.count():
            item = self.overview_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        profile = self.win.current_profile_info()
        hero = QWidget()
        hero.setObjectName("userHero")
        hero_row = QHBoxLayout(hero)
        hero_row.setContentsMargins(22, 20, 22, 20)
        avatar = QLabel()
        avatar.setObjectName("userAvatar")
        avatar.setPixmap(avatar_pixmap(profile["name"], profile["color"], 62))
        hero_row.addWidget(avatar)
        identity = QVBoxLayout()
        heading = QLabel(profile["name"])
        heading.setObjectName("userHeading")
        identity.addWidget(heading)
        identity.addWidget(QLabel(
            "Private profile" if self.win.private else "Your active browser profile"))
        hero_row.addLayout(identity, 1)
        if not self.win.private:
            edit = QPushButton("Edit profile")
            edit.setObjectName("userSecondaryButton")
            edit.clicked.connect(self._edit_current_profile)
            hero_row.addWidget(edit)
        self.overview_layout.addWidget(hero)

        stats_card = self._card(self.overview_layout,
            "Your Rama at a glance",
            "A live overview of the profiles and data stored in this browser.")
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        self.stat_values = {}
        for index, (label, value) in enumerate(self.stats().items()):
            tile = QWidget()
            tile.setObjectName("userStatTile")
            tile_layout = QVBoxLayout(tile)
            tile_layout.setContentsMargins(14, 12, 14, 12)
            number = QLabel(str(value))
            number.setObjectName("userStatValue")
            caption = QLabel(label)
            caption.setObjectName("userStatLabel")
            tile_layout.addWidget(number)
            tile_layout.addWidget(caption)
            self.stat_values[label] = number
            grid.addWidget(tile, index // 3, index % 3)
        stats_card.addLayout(grid)

        profiles_card = self._card(self.overview_layout,
            "Profiles",
            "Keep browsing identities separate. A profile password gates access "
            "inside Rama; it does not encrypt files on this device.")
        self.profile_rows = QVBoxLayout()
        self.profile_rows.setSpacing(8)
        profiles_card.addLayout(self.profile_rows)
        add = QPushButton("＋  Add profile")
        add.setObjectName("userSecondaryButton")
        add.clicked.connect(self._add_profile)
        profiles_card.addWidget(add, 0, Qt.AlignmentFlag.AlignLeft)
        self._refresh_profile_rows()
        if not self.win.private:
            reset_card = self._card(
                self.overview_layout,
                "Delete all personal data & reset",
                "Remove all local Rama data, including profiles, settings, saved "
                "logins, cookies, browsing data, notes and attachments, reminders, "
                "download records, clipboard history, and its encryption key. "
                "On macOS, this removes every generic-password item under Rama's "
                "exact Keychain service, including unindexed entries. Passkeys, "
                "biometrics, and unrelated Keychain items are excluded. "
                "Downloaded files, remote sync copies, and backup files saved "
                "outside Rama's local app-data folder are retained and require "
                "separate explicit deletion. Backups stored inside the app-data "
                "folder are deleted. "
                "Rama will close and complete the reset before it next starts.")
            reset = QPushButton("Delete all personal data…")
            reset.setObjectName("fullResetButton")
            reset.clicked.connect(self._full_reset)
            reset_card.addWidget(reset, 0, Qt.AlignmentFlag.AlignLeft)
        self.overview_layout.addStretch(1)

    def _refresh_profile_rows(self):
        while self.profile_rows.count():
            item = self.profile_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if self.win.private:
            return
        current = self.win.current_profile_info()["id"]
        for profile in profiles.book().items():
            row = QWidget()
            row.setObjectName("userProfileRow")
            layout = QHBoxLayout(row)
            layout.setContentsMargins(10, 8, 10, 8)
            avatar = QLabel()
            avatar.setPixmap(avatar_pixmap(profile["name"], profile["color"], 34))
            layout.addWidget(avatar)
            details = QVBoxLayout()
            name = QLabel(profile["name"])
            name.setObjectName("userProfileName")
            details.addWidget(name)
            locked = profile_access.has_password(profile)
            status = QLabel(
                ("Current profile" if profile["id"] == current else "Profile")
                + ("  ·  Access-gated (files not encrypted)" if locked else ""))
            status.setObjectName("meta")
            details.addWidget(status)
            layout.addLayout(details, 1)
            if profile["id"] != current:
                switch = QPushButton("Open")
                switch.setObjectName("userPillButton")
                switch.clicked.connect(
                    lambda _=False, pid=profile["id"]: self._switch_profile(pid))
                layout.addWidget(switch)
            edit = QPushButton("Edit")
            edit.setObjectName("userPillButton")
            edit.clicked.connect(
                lambda _=False, p=profile: self._edit_profile(p))
            layout.addWidget(edit)
            password = QPushButton("Access")
            password.setObjectName("userPillButton")
            password.setToolTip("Set or update profile password" if not locked
                                else "Update or remove profile password")
            password.clicked.connect(
                lambda _=False, p=profile: self._profile_password(p))
            layout.addWidget(password)
            if profile["id"] != current and profile["id"] != profiles.book().items()[0]["id"]:
                remove = QPushButton("Remove")
                remove.setObjectName("userDangerButton")
                remove.clicked.connect(
                    lambda _=False, p=profile: self._delete_profile(p))
                layout.addWidget(remove)
            self.profile_rows.addWidget(row)

    def _refresh_stats(self):
        values = self.stats()
        for label, number in getattr(self, "stat_values", {}).items():
            number.setText(str(values.get(label, 0)))

    def on_show(self):
        self._refresh_overview()
        self._refresh_data_inventory()

    def _refresh_data_inventory(self):
        while self.data_layout.count():
            item = self.data_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        from . import vault
        key = vault.key_status()
        key_note = QLabel(key["message"])
        key_note.setWordWrap(True)
        key_note.setObjectName("meta")
        key_card = self._card(
            self.data_layout, "Clipboard encryption key",
            "The local data key protects clipboard text, its index, and clipboard image files.")
        key_card.addWidget(key_note)
        if key["source"] == "file":
            warning = QLabel(
                "Weaker protection: the key is stored in a permission-protected "
                "plaintext file, not the macOS Keychain.")
            warning.setWordWrap(True)
            warning.setStyleSheet(f"color: {state.THEME.get('danger', '#ff453a')};")
            key_card.addWidget(warning)
        if key["state"] in ("missing", "invalid", "unavailable"):
            recovery = QLabel(
                "Do not replace this key. Existing encrypted clipboard data is "
                "preserved; recover it with the matching key from a verified backup.")
            recovery.setWordWrap(True)
            recovery.setObjectName("meta")
            key_card.addWidget(recovery)

        sync_key = vault.sync_secret_status()
        sync_card = self._card(
            self.data_layout, "Sync passphrase",
            "Remote sync files do not have a separate recovery key.")
        sync_note = QLabel(sync_key["message"])
        sync_note.setWordWrap(True)
        sync_note.setObjectName("meta")
        sync_card.addWidget(sync_note)

        backup_card = self._card(
            self.data_layout, "Backup verification",
            "The recorded backup time alone does not establish category coverage or freshness.")
        timestamp = (state.S.value("last_backup_ts", 0, type=float)
                     if state.S is not None else 0)
        status_text = (f"Last successful backup recorded: {time.ctime(timestamp)}"
                       if timestamp else "No successful backup time is recorded.")
        status = QLabel(
            status_text + (" A backup is unlocked and verified."
                           if self._verified_backup else
                           " Coverage is not verified until you unlock a backup."))
        status.setWordWrap(True)
        status.setObjectName("meta")
        backup_card.addWidget(status)
        verify_button = QPushButton("Verify a backup…")
        verify_button.clicked.connect(self._verify_selected_backup)
        backup_card.addWidget(verify_button, 0, Qt.AlignmentFlag.AlignLeft)
        if self._verified_backup:
            verified = self._verified_backup
            checked = QLabel(
                f"Verified: {os.path.basename(verified['path'])} · "
                f"{time.ctime(verified['created']) if verified.get('created') else 'date unknown'}")
            checked.setWordWrap(True)
            checked.setObjectName("meta")
            backup_card.addWidget(checked)

        external = self._card(
            self.data_layout, "Retained outside this inventory",
            "Full reset retains downloaded files in their selected download folder, "
            "remote sync-provider copies, and backup files saved outside Rama's "
            "local app-data folder. Backups stored inside app data are deleted. "
            "Passkeys and biometrics "
            "remain with the platform authenticator. To remove retained files or "
            "remote copies, use a separate explicit deletion action in their folder "
            "or provider; local Rama reset never deletes them.")
        if state.DOWNLOADS is not None:
            download_path = QLabel(
                f"Download folder: {state.DOWNLOADS.default_dir()}")
            download_path.setTextFormat(Qt.TextFormat.PlainText)
            download_path.setWordWrap(True)
            external.addWidget(download_path)
        providers = getattr(state.SYNC, "providers", []) if state.SYNC else []
        if providers:
            provider_locations = "\n".join(
                f"{provider.name}: {provider.path}" for provider in providers)
            label = QLabel(f"Configured sync-provider locations:\n{provider_locations}")
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setObjectName("meta")
            external.addWidget(label)

        header = QLabel("Local data inventory")
        header.setStyleSheet("font-size:14px; font-weight:700;")
        self.data_layout.addWidget(header)
        for entry in inventory_entries():
            self._add_inventory_row(entry)
        self.data_layout.addStretch(1)

    def _add_inventory_row(self, entry):
        card = QFrame()
        card.setObjectName("settingsCard")
        layout = QHBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        info = QVBoxLayout()
        title = QLabel(entry["label"])
        title.setStyleSheet("font-weight:700;")
        info.addWidget(title)
        paths = QLabel("\n".join(entry["paths"]) if entry["paths"] else
                       "Stored by the platform credential service")
        paths.setTextFormat(Qt.TextFormat.PlainText)
        paths.setWordWrap(True)
        paths.setObjectName("meta")
        info.addWidget(paths)
        protection = QLabel(entry["protection"])
        protection.setWordWrap(True)
        protection.setObjectName("meta")
        info.addWidget(protection)
        layout.addLayout(info, 1)

        details = QVBoxLayout()
        size = "Size unavailable" if entry["size"] is None else human_size(entry["size"])
        size_label = QLabel(size)
        size_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        details.addWidget(size_label)
        coverage = QLabel(backup_category_status(
            entry["backup_category"], self._verified_backup))
        coverage.setWordWrap(True)
        coverage.setAlignment(Qt.AlignmentFlag.AlignRight)
        coverage.setObjectName("meta")
        details.addWidget(coverage)
        layout.addLayout(details)

        action = self._inventory_action(entry["label"])
        if action:
            button = QPushButton(action[0])
            button.clicked.connect(
                lambda _checked=False, label=entry["label"], category=action[1]:
                self._clear_inventory_data(label, category))
            layout.addWidget(button)
        self.data_layout.addWidget(card, 0, Qt.AlignmentFlag.AlignLeft)

    def _inventory_action(self, label):
        actions = {
            "Bookmarks": ("Clear…", "bookmarks"),
            "Browsing history": ("Clear…", "history"),
            "Notes and attachments": ("Clear…", "notes"),
            "Tasks and task lists": ("Clear…", "tasks"),
            "Workspaces": ("Clear…", "workspaces"),
            "Reading lists": ("Clear…", "reading_lists"),
            "Download metadata": ("Clear metadata…", "downloads"),
            "Clipboard history": ("Clear all…", "clipboard"),
            "Browser profiles and site data": ("Clear all profiles…", "site_data"),
            "Browser cache": ("Clear cache…", "cache"),
        }
        return actions.get(label)

    def _clear_inventory_data(self, label, category):
        if category == "site_data":
            detail = ("Clear cookies and site data for every Rama profile at the next "
                      "launch? Downloaded files and cached files are unchanged.")
        elif category == "cache":
            detail = "Clear only Rama's cached files for every profile?"
        elif category == "clipboard":
            detail = "Permanently clear all clipboard history, including pinned items?"
        elif category == "downloads":
            detail = ("Clear completed download metadata? Active downloads are retained; "
                      "downloaded files are not deleted.")
        elif category == "notes":
            detail = ("Clear notes and their local attachments? If sync is enabled, "
                      "record deletions may be propagated. Existing backups are unchanged.")
        else:
            detail = (
                "Clear these local records? If sync is enabled, deletions may be "
                "propagated to connected devices. Existing backups are not changed.")
        if QMessageBox.question(
                self, f"Clear {label}", detail,
                QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return
        if category == "site_data":
            self._queue_site_data_clear()
        elif category == "cache":
            self._queue_cache_clear()
        else:
            try:
                clear_records(category)
            except Exception as exc:
                QMessageBox.warning(self, "Could not clear data", str(exc))
                return
        self._refresh_data_inventory()
        self._refresh_overview()

    def _queue_site_data_clear(self):
        if state.S is None:
            raise RuntimeError("Settings are unavailable.")
        for web_profile in profiles.profiles():
            web_profile.cookieStore().deleteAllCookies()
        state.S.setValue("wipe_site_data_on_start", True)
        state.S.sync()
        QMessageBox.information(
            self, "Site data",
            "Cookies and site data for every profile will be removed the next time "
            "Rama starts. Cached files are unchanged.")

    def _queue_cache_clear(self):
        for web_profile in profiles.profiles():
            web_profile.clearHttpCache()
        if state.S is not None:
            state.S.setValue("wipe_cache_on_start", True)
            state.S.sync()

    def _verify_selected_backup(self):
        from .backup import BackupCancelled, BackupError, EXTENSION

        path, _ = QFileDialog.getOpenFileName(
            self, "Choose Rama backup", os.path.expanduser("~"),
            f"Rama backup (*{EXTENSION})")
        if not path:
            return
        dialog = BackupUnlockDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        from .sync_ui import _progress_dialog
        progress, report_progress = _progress_dialog(
            self, "Verifying backup without restoring")
        try:
            self._verified_backup = verify_backup(
                path, dialog.secret.text(), dialog.recovery.isChecked(),
                progress=report_progress)
        except BackupCancelled:
            QMessageBox.information(self, "Verification cancelled",
                                    "The backup was not changed.")
            return
        except BackupError as exc:
            QMessageBox.warning(self, "Backup could not be verified", str(exc))
            return
        except OSError as exc:
            QMessageBox.warning(self, "Backup could not be verified", str(exc))
            return
        finally:
            progress.close()
        self._refresh_data_inventory()

    def _switch_profile(self, profile_id):
        self.win.switch_profile(profile_id)
        self._refresh_overview()

    def _add_profile(self):
        from .profile_ui import ProfileEditor
        dialog = ProfileEditor(self, "New Profile")
        if dialog.exec():
            name, color = dialog.result_values()
            profile = profiles.book().add(name, color)
            self.win.switch_profile(profile["id"])
            self._refresh_overview()

    def _edit_current_profile(self):
        if not self.win.private:
            self._edit_profile(self.win.current_profile_info())

    def _edit_profile(self, profile):
        from .profile_ui import ProfileEditor
        dialog = ProfileEditor(
            self, "Edit Profile", profile["name"], profile["color"])
        if not dialog.exec():
            return
        name, color = dialog.result_values()
        profiles.book().update(profile["id"], name, color)
        from . import workspaces
        workspaces.profile_renamed(profile["id"], name)
        self.win.refresh_profile_button()
        self._refresh_overview()

    def _profile_password(self, profile):
        dialog = ProfilePasswordDialog(self, profile)
        if dialog.exec():
            self._refresh_overview()

    def _delete_profile(self, profile):
        if QMessageBox.question(
                self, "Remove profile",
                f"Delete “{profile['name']}” and its local cookies, logins, and cache?") \
                != QMessageBox.StandardButton.Yes:
            return
        if profiles.book().delete(profile["id"]):
            self._refresh_overview()

    def _full_reset(self):
        if self.win.private:
            return
        if state.DOWNLOADS is not None:
            download_dir = os.path.abspath(os.path.expanduser(
                state.DOWNLOADS.default_dir()))
            if download_dir in (os.path.abspath(DATA_DIR), os.path.abspath(CACHE_DIR)):
                QMessageBox.warning(
                    self, "Move the download folder first",
                    "The selected download folder is Rama's entire app-data or cache "
                    "folder. Choose a separate folder in Settings > Downloads before "
                    "resetting so downloaded files can be retained.")
                return
        book = profiles.book()
        current = self.win.current_profile_info()
        entered, ok = QInputDialog.getText(
            self, "Confirm full reset",
            f"Type the active profile name “{current['name']}” to confirm:")
        if not ok or entered != current["name"]:
            if ok:
                QMessageBox.warning(
                    self, "Full reset cancelled",
                    "The profile name did not match. No data was changed.")
            return

        for profile in book.items():
            if profile_access.has_password(profile) \
                    and not profile_access.request_unlock(profile, self):
                return

        answer = QMessageBox.warning(
            self, "Delete all personal data?",
            "This permanently removes Rama Browser's local profiles, settings, "
            "saved logins, browsing data, notes and attachments, reminders, "
            "download records, clipboard history, and clipboard encryption key. "
            "On macOS, all generic-password entries in Rama's exact Keychain "
            "service are removed, including orphaned entries. Unrelated Keychain items, "
            "passkeys, and biometrics are excluded. Downloaded files, remote "
            "sync copies, and backup files outside Rama's local app-data folder "
            "are retained and require separate explicit deletion. Backup files "
            "inside the app-data folder are deleted; their other locations are "
            "user-selected and not tracked here. "
            "Rama will close now and finish the reset before the next start.",
            QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Reset,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Reset:
            return

        state.S.setValue("full_reset_on_start", True)
        state.S.sync()
        if state.SYNC is not None:
            state.SYNC.timer.stop()
            state.SYNC.debounce.stop()
        app = QApplication.instance()
        if app is not None:
            app.quit()
