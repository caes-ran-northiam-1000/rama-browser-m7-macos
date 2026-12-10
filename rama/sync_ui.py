"""Rama Sync & Backup: background sync manager, the User app section, the
backup / restore dialogs and first-run onboarding."""
import json
import os
import shutil
import time
import uuid

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox, QInputDialog,
                               QPushButton, QProgressDialog, QVBoxLayout, QWidget)

from .combo import RamaCombo
from . import backup, state, syncing
from .config import DATA_DIR
from .util import human_size, pref_bool, pref_int, pref_json, set_json, short

CAT_LABELS = {"bookmarks": "Bookmarks", "notes": "Notes", "tasks": "Tasks",
              "task_lists": "Task lists", "history": "History",
              "clipboard": "Clipboard history (encrypted)",
              "workspaces": "Workspaces"}


def _fmt(ts):
    return time.strftime("%b %d, %Y %I:%M %p", time.localtime(ts)) if ts else "Never"


# ------------------------------------------------------------------ manager
class _Job(QRunnable):
    def __init__(self, fn, token, signal):
        super().__init__()
        self.fn, self.token, self.signal = fn, token, signal

    def run(self):
        try:
            res = (self.token, True, self.fn())
        except Exception as e:                     # noqa: BLE001
            res = (self.token, False, str(e))
        self.signal.emit(res)


class _Bridge(QObject):
    done = Signal(object)


class SyncManager(QObject):
    """Runs sync in the background: folder I/O on a worker thread, merging on
    the UI thread. Local data stays fully usable offline at all times."""
    changed = Signal()

    def __init__(self):
        super().__init__()
        dev = state.S.value("sync_device_id", "", type=str)
        if not dev:
            dev = uuid.uuid4().hex[:16]
            state.S.setValue("sync_device_id", dev)
            state.S.sync()
        self.engine = syncing.SyncEngine(os.path.join(DATA_DIR, "sync_state.json"), dev)
        self.providers = [syncing.FolderProvider(p["id"], p["path"], p.get("name", ""),
                                                 p.get("kind", "folder"), p.get("enabled", True))
                          for p in pref_json("sync_providers", [])]
        self.status = "Idle"
        self.busy = False
        self.problem = ""
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.sync_now())
        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.setInterval(20000)
        self.debounce.timeout.connect(lambda: self.sync_now())
        self._jobs = {}
        self._bridge = _Bridge()
        # bound method of a QObject living in the UI thread -> always queued to it
        self._bridge.done.connect(self._finished)

    # ---- configuration
    def enabled(self):
        return pref_bool("sync_enabled", False)

    def categories(self):
        return [c for c in pref_json("sync_cats", list(syncing.DEFAULT_CATS)) if c in syncing.ALL_CATS]

    def set_enabled(self, on):
        state.S.setValue("sync_enabled", bool(on))
        state.S.sync()
        self.apply_schedule()
        if on:
            self.sync_now()
        self._set("Idle" if on else "Automatic sync is off")

    def set_categories(self, cats):
        set_json("sync_cats", cats)
        state.S.sync()

    def set_encryption_passphrase(self, secret):
        if len(secret) < 8:
            raise ValueError("Use a sync passphrase with at least 8 characters.")
        from . import vault
        old_secret = vault.get_sync_secret()
        if old_secret and old_secret != secret:
            raise ValueError(
                "The sync passphrase cannot be changed while encrypted sync history may exist. "
                "Keep using the old passphrase to read that history. To start with a new "
                "passphrase, first make a verified backup, then connect a new empty sync "
                "folder; Rama cannot re-encrypt files owned by other devices.")
        if not old_secret:
            for provider in self.providers:
                if provider.has_encrypted_documents():
                    raise ValueError(
                        f"{provider.name} already contains encrypted sync history. "
                        "Enter the passphrase that encrypted it; if it is lost, restore from "
                        "a backup/recovery key. Do not replace it with a new passphrase.")
        old_key = vault.current_key()
        try:
            vault.set_sync_secret(secret)
            vault.set_key(vault.derive_sync_key(secret))
            if state.CLIPS is not None:
                state.CLIPS.store.save()
                state.CLIPS.store.flush()
                if not state.CLIPS.store.verify():
                    raise RuntimeError("The clipboard history could not be verified.")
        except Exception as exc:
            try:
                if old_secret:
                    vault.set_sync_secret(old_secret)
                else:
                    vault.clear_sync_secret()
                vault.set_key(old_key) if old_key else vault.clear_key()
                if state.CLIPS is not None:
                    state.CLIPS.store.save()
                    state.CLIPS.store.flush()
            except Exception as rollback_exc:
                raise RuntimeError(
                    f"Could not change the sync passphrase ({exc}); restoring the prior "
                    f"encryption settings also failed ({rollback_exc}).") from exc
            raise
        self.changed.emit()
        if self.providers:
            self.sync_now()

    def set_interval(self, minutes):
        state.S.setValue("sync_interval", int(minutes))
        state.S.sync()
        self.apply_schedule()

    def _save_providers(self):
        set_json("sync_providers", [p.to_dict() for p in self.providers])
        state.S.sync()
        self.changed.emit()

    def add_provider(self, kind, path, name=""):
        if any(os.path.abspath(p.path) == os.path.abspath(path) for p in self.providers):
            return None
        p = syncing.FolderProvider(uuid.uuid4().hex[:8], path, name, kind)
        self.providers.append(p)
        self._save_providers()
        return p

    def remove_provider(self, pid):
        self.providers = [p for p in self.providers if p.id != pid]
        self._save_providers()

    def set_provider_enabled(self, pid, on):
        for p in self.providers:
            if p.id == pid:
                p.enabled = bool(on)
        self._save_providers()

    # ---- lifecycle
    def start(self):
        for st in (state.NOTES, state.TASKS, getattr(state.BOOKMARKS, "store", None)):
            if st is not None:
                st.changed.connect(self._local_change)
        self.apply_schedule()
        if self.enabled():
            QTimer.singleShot(8000, lambda: self.sync_now())
        self._set("Idle" if self.enabled() else "Automatic sync is off")

    def apply_schedule(self):
        self.timer.stop()
        if self.enabled():
            self.timer.start(max(1, pref_int("sync_interval", 5)) * 60000)

    def _local_change(self, origin=None):
        if self.enabled() and not self.busy and origin != "sync":
            self.debounce.start()            # push local edits soon after they happen

    def _set(self, text, problem=""):
        self.status, self.problem = text, problem
        self.changed.emit()

    def _run(self, fn, cb):
        token = uuid.uuid4().hex
        self._jobs[token] = cb
        QThreadPool.globalInstance().start(_Job(fn, token, self._bridge.done))

    def _finished(self, payload):
        token, ok, val = payload
        cb = self._jobs.pop(token, None)
        if cb:
            cb(ok, val)

    # ---- the sync cycle
    def sync_now(self):
        if self.busy:
            return
        from .vault import get_sync_secret
        secret = get_sync_secret()
        if not secret:
            self._set("Set a sync passphrase to enable encrypted sync")
            return
        live = [p for p in self.providers if p.enabled]
        if not live:
            self._set("No storage connected")
            return
        cats = self.categories()
        if not cats:
            self._set("No data categories selected")
            return
        skip_clipboard = False
        if "clipboard" in cats:
            from .vault import current_key, derive_sync_key
            if current_key() != derive_sync_key(secret):
                skip_clipboard = True
        self.busy = True
        self._set("Syncing…" if not skip_clipboard else
                  "Syncing… (clipboard skipped: local key differs)")
        try:
            snap = self.engine.snapshot(
                [cat for cat in cats if cat != "clipboard"] if skip_clipboard else cats)
        except Exception as exc:
            self.busy = False
            self._set("Sync problem", str(exc))
            return
        dev = self.engine.t["device"]

        def read():
            docs, own_docs, down, legacy = [], {}, [], 0
            for p in live:
                if not p.available():
                    down.append(p.name)
                    continue
                remote, own, old_count = p.read_documents(dev, secret)
                docs += remote
                own_docs[p.id] = own
                legacy += old_count
            return docs, own_docs, down, legacy
        self._run(read, lambda ok, res: self._merge(
            ok, res, cats, snap, live, secret, skip_clipboard))

    def _merge(self, ok, res, cats, snap, live, secret, skip_clipboard=False):
        if not ok:
            self.busy = False
            self._set("Sync problem", str(res))
            return
        docs, own_docs, down, legacy = res
        if len(down) == len(live):
            self.busy = False
            self._set("Storage not reachable — working offline, will retry",
                      ", ".join(down))
            return
        try:
            from . import vault
            expected_key = vault.derive_sync_key(secret).decode("ascii")
            if "clipboard" in cats and any(
                    "clipboard" in doc.get("cats", {}) and
                    doc.get("clipboard_key") != expected_key for doc in docs):
                skip_clipboard = True
            sync_cats = [cat for cat in cats if cat != "clipboard"] if skip_clipboard else cats
            rep = self.engine.merge(sync_cats, snap, docs,
                                    safety_snapshot=lambda: backup.snapshot_current("sync"))
            doc = self.engine.device_doc(self.engine.snapshot(sync_cats))
            if not skip_clipboard and "clipboard" in sync_cats:
                key = vault.current_key()
                doc["clipboard_key"] = key.decode("ascii") if key else None
        except Exception as e:                     # noqa: BLE001
            self.busy = False
            self._set("Sync problem", str(e))
            return
        reach = [p for p in live if p.name not in down]

        def write():
            for p in reach:
                p.write_own(doc, secret,
                            preserve_categories=("clipboard",) if skip_clipboard else (),
                            prior_doc=own_docs.get(p.id), prior_doc_checked=True)
        self._rep = rep

        def wrote(ok2, res2):
            self.busy = False
            if not ok2:
                self._set("Could not write to storage", str(res2))
                return
            n = sum(rep["applied"].values())
            txt = "Up to date" if not n else f"Merged {n} change{'s' if n != 1 else ''}"
            if rep["conflicts"]:
                txt += f" · {rep['conflicts']} conflict(s) kept as copies"
            if down:
                txt += f" · {', '.join(down)} offline"
            if skip_clipboard:
                txt += (" · Clipboard skipped; use matching clipboard keys/passphrases on "
                        "all devices. Local clipboard was left unchanged")
            if legacy:
                txt += (" · Imported legacy plaintext sync data; this device publishes encrypted "
                        "data, but old device files remain plaintext until those devices sync")
            self._set(txt)
        self._run(write, wrote)

    def write_on_quit(self):
        """Last chance to publish local edits (short, synchronous, best effort)."""
        if not self.enabled() or self.busy:
            return
        try:
            from . import vault
            secret = vault.get_sync_secret()
            if not secret:
                return
            cats = self.categories()
            if "clipboard" in cats and vault.current_key() != vault.derive_sync_key(secret):
                return
            doc = self.engine.device_doc(self.engine.snapshot(cats))
            key = vault.current_key()
            doc["clipboard_key"] = key.decode("ascii") if key else None
            self.engine.save()
            for p in self.providers:
                if p.enabled and p.available():
                    p.write_own(doc, secret)
        except Exception:                          # noqa: BLE001
            pass


# ------------------------------------------------------------------ dialogs
def _secret_edit(placeholder):
    e = QLineEdit()
    e.setEchoMode(QLineEdit.EchoMode.Password)
    e.setPlaceholderText(placeholder)
    return e


def _tbtn(text, fn, primary=False):
    b = QPushButton(text)
    b.setObjectName("taskBtn")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.clicked.connect(lambda _=False: fn())
    return b


def _progress_dialog(parent, title):
    dialog = QProgressDialog(title, "Cancel", 0, 100, parent)
    dialog.setWindowTitle(title)
    dialog.setWindowModality(Qt.WindowModality.WindowModal)
    dialog.setMinimumDuration(0)
    dialog.setAutoClose(False)
    dialog.setAutoReset(False)
    dialog.show()

    def update(stage, current, total):
        dialog.setLabelText(stage)
        if total == 0:
            dialog.setRange(0, 0)
            QApplication.processEvents()
            return not dialog.wasCanceled()
        dialog.setRange(0, max(1, total))
        dialog.setValue(min(current, max(1, total)))
        QApplication.processEvents()
        return not dialog.wasCanceled()

    return dialog, update


class RecoveryKeyDialog(QDialog):
    def __init__(self, parent, key):
        super().__init__(parent)
        self._key = key
        self.setWindowTitle("Save your recovery key")
        self.setModal(True)
        v = QVBoxLayout(self)
        v.setSpacing(12)
        t = QLabel("Your backup is encrypted. If you forget the passphrase, this "
                   "recovery key is the <b>only</b> other way to open it. It is shown "
                   "once and is not stored anywhere — keep it somewhere safe. If "
                   "clipboard history is included, its encryption key is protected "
                   "inside this backup.")
        t.setWordWrap(True)
        v.addWidget(t)
        k = QLabel(key)
        k.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        k.setStyleSheet("font-family: Menlo, monospace; font-size: 15px; font-weight: 700; padding: 10px;")
        v.addWidget(k)
        row = QHBoxLayout()
        row.addWidget(_tbtn("Copy", lambda: QGuiApplication.clipboard().setText(key)))
        row.addStretch(1)
        v.addLayout(row)
        self.confirm_key = QLineEdit()
        self.confirm_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm_key.setPlaceholderText("Re-enter the recovery key to confirm")
        v.addWidget(self.confirm_key)
        self.ack = QCheckBox("I have saved my recovery key somewhere separate")
        v.addWidget(self.ack)
        self.ok = _tbtn("Done", self.accept)
        self.ok.setEnabled(False)
        self.ack.toggled.connect(self._update_confirmation)
        self.confirm_key.textChanged.connect(self._update_confirmation)
        v.addWidget(self.ok)

    def _update_confirmation(self):
        self.ok.setEnabled(
            self.ack.isChecked()
            and backup._norm_recovery(self.confirm_key.text())
            == backup._norm_recovery(self._key))

    def accept(self):
        if self.ok.isEnabled():
            super().accept()

    def reject(self):                               # cannot be dismissed by accident
        return


class BackupDialog(QDialog):
    """Create an encrypted backup or a selective export."""

    def __init__(self, parent, title="Create backup", preselect=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(460)
        v = QVBoxLayout(self)
        v.setSpacing(8)
        v.addWidget(QLabel("<b>What to include</b>"))
        self.boxes = {}
        for c, label in backup.CATEGORIES.items():
            b = QCheckBox(label)
            on = c in (preselect or backup.DEFAULT_ON)
            b.setChecked(on and c in backup.SUPPORTED)
            if c not in backup.SUPPORTED:
                b.setEnabled(False)
                b.setToolTip("Cookies and live sessions can’t be exported yet.")
                b.setText(label + " (not available yet)")
            elif c in backup.SENSITIVE:
                b.setText(label + " — sensitive")
            self.boxes[c] = b
            v.addWidget(b)
        note = QLabel("Biometric credentials and passkeys are never exported. Caches, "
                      "locks, temporary files and machine-specific data are excluded. "
                      "Clipboard history is optional; its encryption key is included "
                      "inside the encrypted backup. Losing the key without a backup "
                      "means losing that history.")
        note.setObjectName("meta")
        note.setWordWrap(True)
        v.addWidget(note)
        self.p1 = _secret_edit("Backup passphrase (8+ characters)")
        self.p2 = _secret_edit("Repeat passphrase")
        self.vault = _secret_edit("Password-vault password (separate, 8+ characters)")
        self.vault.setEnabled(False)
        self.boxes["passwords"].toggled.connect(self.vault.setEnabled)
        for w in (self.p1, self.p2, self.vault):
            v.addWidget(w)
        self.err = QLabel("")
        self.err.setStyleSheet(f"color: {state.THEME.get('danger', '#ff453a')};")
        v.addWidget(self.err)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(_tbtn("Cancel", self.reject))
        row.addWidget(_tbtn("Continue…", self._go))
        v.addLayout(row)

    def categories(self):
        return [c for c, b in self.boxes.items() if b.isChecked()]

    def _go(self):
        if not self.categories():
            self.err.setText("Choose at least one category.")
        elif len(self.p1.text()) < 8:
            self.err.setText("The passphrase needs at least 8 characters.")
        elif self.p1.text() != self.p2.text():
            self.err.setText("The passphrases don’t match.")
        elif "passwords" in self.categories() and len(self.vault.text()) < 8:
            self.err.setText("The password vault needs its own password (8+ characters).")
        else:
            self.accept()


def run_backup(parent, title="Create backup", preselect=None):
    dlg = BackupDialog(parent, title, preselect)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return
    cats = dlg.categories()
    pws = None
    if "passwords" in cats:
        from .security import Auth
        if not Auth.check("Include saved passwords in a backup", parent, force=True):
            return
        try:
            pws = backup.collect_passwords()
        except backup.BackupError as e:
            QMessageBox.warning(parent, "Backup", str(e))
            return
    path, _ = QFileDialog.getSaveFileName(
        parent, title, os.path.expanduser(f"~/Rama-{time.strftime('%Y%m%d')}{backup.EXTENSION}"),
        f"Rama backup (*{backup.EXTENSION})")
    if not path:
        return
    if not path.endswith(backup.EXTENSION):
        path += backup.EXTENSION
    progress, report_progress = _progress_dialog(parent, "Creating encrypted backup")
    try:
        key = backup.create_backup(
            path, cats, dlg.p1.text(), dlg.vault.text() or None, pws,
            progress=report_progress)
    except backup.BackupCancelled:
        QMessageBox.information(parent, "Backup cancelled",
                                "The backup was not written.")
        return
    except Exception as e:                          # noqa: BLE001
        QMessageBox.warning(parent, "Backup failed", str(e))
        return
    finally:
        progress.close()
    RecoveryKeyDialog(parent, key).exec()
    if state.SYNC:
        state.SYNC.changed.emit()
    QMessageBox.information(parent, "Backup created", f"Saved to:\n{path}")


class RestoreDialog(QDialog):
    """Pick a backup, unlock it into a temporary staging area, choose what to
    restore, then restore with automatic rollback on any failure."""

    def __init__(self, parent, selective=False, path=""):
        super().__init__(parent)
        self.setWindowTitle("Restore from backup")
        self.setMinimumWidth(480)
        self.staged = None
        self.restored = False
        v = QVBoxLayout(self)
        v.setSpacing(8)
        row = QHBoxLayout()
        self.path = QLineEdit(path)
        self.path.setPlaceholderText("Choose a .ramabackup file…")
        row.addWidget(self.path, 1)
        row.addWidget(_tbtn("Browse…", self._browse))
        v.addLayout(row)
        self.secret = _secret_edit("Passphrase")
        v.addWidget(self.secret)
        self.use_rec = QCheckBox("Use recovery key instead")
        self.use_rec.toggled.connect(lambda on: self.secret.setPlaceholderText(
            "Recovery key (XXXX-XXXX-…)" if on else "Passphrase"))
        v.addWidget(self.use_rec)
        self.unlock = _tbtn("Unlock backup", self._unlock)
        v.addWidget(self.unlock)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setObjectName("meta")
        v.addWidget(self.info)
        self.pick = QWidget()
        pv = QVBoxLayout(self.pick)
        pv.setContentsMargins(0, 0, 0, 0)
        self.boxes = {}
        self.pick_box = pv
        v.addWidget(self.pick)
        self.mode = RamaCombo()
        self.mode.addItem("Merge — keep newer data on this Mac", "merge")
        self.mode.addItem("Replace — make selected categories match the backup", "replace")
        v.addWidget(self.mode)
        self.vault = _secret_edit("Password-vault password")
        v.addWidget(self.vault)
        self.err = QLabel("")
        self.err.setWordWrap(True)
        self.err.setStyleSheet(f"color: {state.THEME.get('danger', '#ff453a')};")
        v.addWidget(self.err)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(_tbtn("Cancel", self.reject))
        self.go = _tbtn("Restore", self._restore)
        row.addWidget(self.go)
        v.addLayout(row)
        self._reset_pick()

    def _reset_pick(self):
        for b in self.boxes.values():
            b.setParent(None)
        self.boxes = {}
        for w in (self.pick, self.mode, self.vault, self.go):
            w.setVisible(False)

    def _browse(self):
        p, _ = QFileDialog.getOpenFileName(self, "Choose backup", os.path.expanduser("~"),
                                           f"Rama backup (*{backup.EXTENSION})")
        if p:
            self.path.setText(p)

    def _cleanup_staging(self):
        if self.staged:
            shutil.rmtree(self.staged[1], ignore_errors=True)
            self.staged = None

    def _unlock(self):
        self.err.setText("")
        self._cleanup_staging()
        self._reset_pick()
        path = self.path.text().strip()
        if not os.path.isfile(path):
            self.err.setText("Choose a backup file first.")
            return
        progress, report_progress = _progress_dialog(self, "Unlocking backup")
        try:
            hdr, stg, payload = backup.decrypt_to_staging(path, self.secret.text(),
                                                          self.use_rec.isChecked(),
                                                          progress=report_progress)
        except backup.BackupCancelled:
            self.err.setText("Backup verification was cancelled.")
            return
        except backup.BackupError as e:
            self.err.setText(str(e))
            return
        finally:
            progress.close()
        problems = backup.validate(payload, hdr)
        if problems:
            shutil.rmtree(stg, ignore_errors=True)
            self.err.setText("This backup can’t be restored safely:\n• " + "\n• ".join(problems))
            return
        self.staged = (hdr, stg, payload)
        preview = backup.category_preview(payload, hdr)
        self.info.setText(f"Backup from {_fmt(hdr.get('created'))} · Rama {hdr.get('app_version', '?')}"
                          " — verified. Choose what to restore:")
        for c in hdr["categories"]:
            item = preview[c]
            b = QCheckBox(
                f"{backup.CATEGORIES.get(c, c)} "
                f"({item['count']} items · {human_size(item['size'])})")
            b.setChecked(True)
            self.boxes[c] = b
            self.pick_box.addWidget(b)
        for w in (self.pick, self.mode, self.go):
            w.setVisible(True)
        self.vault.setVisible("passwords" in self.boxes)

    def _restore(self):
        cats = [c for c, b in self.boxes.items() if b.isChecked()]
        if not cats:
            self.err.setText("Select at least one category.")
            return
        if "passwords" in cats and len(self.vault.text()) < 1:
            self.err.setText("Enter the password-vault password.")
            return
        mode = self.mode.currentData()
        if mode == "replace" and QMessageBox.question(
                self, "Replace data",
                "Replace will overwrite the selected data on this Mac with the backup's. "
                "A safety copy is made first and restored automatically if anything fails. Continue?"
        ) != QMessageBox.StandardButton.Yes:
            return
        progress, report_progress = _progress_dialog(self, "Restoring from backup")
        try:
            stats = backup.restore(self.path.text().strip(), "", cats, mode=mode,
                                   vault_password=self.vault.text(), staged=self.staged,
                                   progress=report_progress)
            self.staged = None                      # restore() removed the staging dir
        except backup.BackupCancelled:
            self.staged = None
            self.err.setText(
                "Restore cancelled. Any in-progress changes were rolled back.")
            return
        except backup.WrongSecret as e:
            self.staged = None
            self._reset_pick()
            self.err.setText(str(e) + " Nothing was changed — unlock the backup again.")
            return
        except backup.BackupError as e:
            self.staged = None
            QMessageBox.warning(self, "Restore failed", str(e))
            return
        finally:
            progress.close()
        self.restored = True
        lines = "\n".join(f"• {backup.CATEGORIES.get(c, c)}: {n}" for c, n in stats.items())
        QMessageBox.information(
            self, "Restore complete",
            f"Restored successfully:\n{lines}\n\nTouch ID / passkeys are device-specific and "
            "were not restored — set them up again on this Mac. Some settings apply after a restart.")
        self.accept()

    def done(self, r):
        self._cleanup_staging()
        super().done(r)


# ------------------------------------------------------------ settings UI
def build_section(lay, panel_cls):
    """Adds the Rama Sync & Backup cards to an account page layout."""
    M = state.SYNC
    card = panel_cls._card

    # ---- status
    v = card(lay, "Sync status")
    status = QLabel("")
    status.setWordWrap(True)
    detail = QLabel("")
    detail.setObjectName("meta")
    detail.setWordWrap(True)
    last_sync = QLabel("")
    last_backup = QLabel("")
    conflicts = QLabel("")
    conflicts.setObjectName("meta")
    conflicts.setWordWrap(True)
    for w in (status, detail, last_sync, last_backup, conflicts):
        v.addWidget(w)
    row = QHBoxLayout()
    row.addWidget(_tbtn("Sync now", lambda: M.sync_now() if M.providers else
                        QMessageBox.information(None, "Sync", "Connect a storage location first.")))
    row.addStretch(1)
    v.addLayout(row)

    # ---- providers
    v = card(lay, "Connected storage",
             "Pick any folder: a local folder, an external drive, a shared network folder, "
             "or your iCloud Drive / Google Drive folder. Rama syncs records — never whole profiles.")
    plist = QVBoxLayout()
    plist.setSpacing(6)
    v.addLayout(plist)
    row = QHBoxLayout()

    def add_folder():
        p = QFileDialog.getExistingDirectory(None, "Choose a sync folder", os.path.expanduser("~"))
        if p and M.add_provider("folder", p):
            M.set_enabled(True) if not M.enabled() else M.sync_now()

    def add_cloud(kind, finder, label):
        p = finder()
        if not p:
            QMessageBox.information(None, label, f"{label} doesn’t seem to be set up on this Mac. "
                                    "Install/sign in to its desktop app, or choose the folder manually.")
            return
        if M.add_provider(kind, p, label):
            M.sync_now()
    row.addWidget(_tbtn("Add folder / drive…", add_folder))
    row.addWidget(_tbtn("iCloud Drive", lambda: add_cloud("icloud", syncing.detect_icloud, "iCloud Drive")))
    row.addWidget(_tbtn("Google Drive", lambda: add_cloud("gdrive", syncing.detect_gdrive, "Google Drive")))
    row.addStretch(1)
    v.addLayout(row)

    # ---- automatic sync
    v = card(lay, "Automatic sync",
             "Runs quietly in the background. Newer data is never silently overwritten — "
             "conflicts are kept as copies and a safety snapshot is taken before changes.")
    on = QCheckBox("Sync automatically")
    on.setChecked(M.enabled())
    on.toggled.connect(M.set_enabled)
    v.addWidget(on)
    ivl = RamaCombo()
    for m, t in ((1, "Every minute"), (5, "Every 5 minutes"), (15, "Every 15 minutes"),
                 (30, "Every 30 minutes"), (60, "Every hour")):
        ivl.addItem(t, m)
    ivl.setCurrentIndex(max(0, ivl.findData(pref_int("sync_interval", 5))))
    ivl.currentIndexChanged.connect(lambda _i: M.set_interval(ivl.currentData()))
    r = QHBoxLayout()
    r.addWidget(QLabel("Frequency"))
    r.addWidget(ivl)
    r.addStretch(1)
    v.addLayout(r)
    cur = set(M.categories())
    boxes = {}

    def cats_changed():
        M.set_categories([c for c, b in boxes.items() if b.isChecked()])
    for c in syncing.ALL_CATS:
        b = QCheckBox(CAT_LABELS[c] + ("  (large)" if c == "history" else ""))
        b.setChecked(c in cur)
        b.toggled.connect(lambda _on: cats_changed())
        boxes[c] = b
        v.addWidget(b)

    v = card(
        lay, "Encrypted sync",
        "Use the same sync passphrase on every device; without the original passphrase, "
        "encrypted sync history cannot be read. Encrypted backups have a separate recovery "
        "key—save it safely, because it is the alternate way to open a backup. Clipboard "
        "history cannot be recovered without its matching key, except from a backup that "
        "includes clipboard history and its key.")

    def set_sync_passphrase():
        secret, ok = QInputDialog.getText(
            None, "Set sync passphrase", "Sync passphrase (8+ characters):",
            QLineEdit.EchoMode.Password)
        if not ok:
            return
        repeat, confirmed = QInputDialog.getText(
            None, "Confirm sync passphrase", "Enter the same passphrase again:",
            QLineEdit.EchoMode.Password)
        if not confirmed:
            return
        if secret != repeat:
            QMessageBox.warning(None, "Sync passphrase", "The passphrases do not match.")
            return
        try:
            M.set_encryption_passphrase(secret)
        except Exception as exc:
            QMessageBox.warning(None, "Sync passphrase", str(exc))

    r = QHBoxLayout()
    r.addWidget(_tbtn("Set / change passphrase…", set_sync_passphrase))
    r.addStretch(1)
    v.addLayout(r)

    # ---- backup / restore
    v = card(lay, "Backup & restore",
             "Encrypted .ramabackup files (Argon2id + AES-256-GCM) with a recovery key. "
             "Restore works on this Mac, a new Mac or a fresh install, and rolls back on failure.")
    r = QHBoxLayout()
    r.addWidget(_tbtn("Create backup…", lambda: run_backup(None)))
    r.addWidget(_tbtn("Restore from backup…", lambda: _restore_flow(None)))
    r.addStretch(1)
    v.addLayout(r)
    v = card(lay, "Selective export & import",
             "Choose individual categories to export, or import only the parts you want.")
    r = QHBoxLayout()
    r.addWidget(_tbtn("Export selected data…",
                      lambda: run_backup(None, "Export selected data", ("bookmarks", "notes", "tasks"))))
    r.addWidget(_tbtn("Import selected data…", lambda: _restore_flow(None, True)))
    r.addStretch(1)
    v.addLayout(r)

    def refresh(*_):
        try:
            _refresh()
        except RuntimeError:                       # settings page was destroyed
            try:
                M.changed.disconnect(refresh)
            except (TypeError, RuntimeError):
                pass

    def _refresh():
        status.setText(f"<b>{M.status}</b>")
        detail.setText(M.problem)
        detail.setVisible(bool(M.problem))
        last_sync.setText(f"Last sync: {_fmt(M.engine.t.get('last_sync'))}")
        last_backup.setText(f"Last backup: {_fmt(state.S.value('last_backup_ts', 0, type=float))}")
        log = M.engine.log[:3]
        conflicts.setText("Recent conflicts: " + "; ".join(
            f"{CAT_LABELS.get(e['cat'], e['cat'])} — {e['what']}" for e in log) if log else "")
        conflicts.setVisible(bool(log))
        while plist.count():
            it = plist.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if not M.providers:
            e = QLabel("No storage connected yet.")
            e.setObjectName("meta")
            plist.addWidget(e)
        for p in M.providers:
            w = QFrame()
            w.setObjectName("card")
            h = QHBoxLayout(w)
            h.setContentsMargins(12, 8, 12, 8)
            ok = p.available()
            lab = QLabel(f"{'●' if ok else '○'}  <b>{short(p.name, 30)}</b><br>"
                         f"<span style='font-size:10px'>{short(p.path, 60)} · "
                         f"{'available' if ok else 'not reachable'}</span>")
            h.addWidget(lab, 1)
            cb = QCheckBox("Enabled")
            cb.setChecked(p.enabled)
            cb.toggled.connect(lambda on_, pid=p.id: M.set_provider_enabled(pid, on_))
            h.addWidget(cb)
            h.addWidget(_tbtn("Remove", lambda pid=p.id: M.remove_provider(pid)))
            plist.addWidget(w)
    M.changed.connect(refresh)
    refresh()


def _restore_flow(parent, selective=False):
    dlg = RestoreDialog(parent, selective)
    dlg.exec()
    if dlg.restored and state.SYNC:
        state.SYNC.changed.emit()


# -------------------------------------------------------------- onboarding
def _fresh_install():
    if pref_bool("onboarding_done", False):
        return False
    from .config import DATA_DIR
    from .repository import Repository
    has_data = any([state.NOTES.data if state.NOTES else [], state.TASKS.data if state.TASKS else [],
                    state.BOOKMARKS.items() if state.BOOKMARKS else [],
                    state.HISTORY.items() if state.HISTORY else [],
                    Repository.read_json(os.path.join(DATA_DIR, "session.json"), [])])
    if has_data:
        state.S.setValue("onboarding_done", True)     # existing install: never nag
        state.S.sync()
        return False
    return True


def maybe_onboard(window):
    """First launch on a fresh install / new computer: start fresh, restore or sync."""
    if not _fresh_install():
        return
    d = QDialog(window)
    d.setWindowTitle("Welcome to Rama")
    d.setMinimumWidth(420)
    v = QVBoxLayout(d)
    v.setSpacing(10)
    t = QLabel("<h3>Welcome to Rama</h3>Setting up a new Mac, or coming from another computer? "
               "Bring your bookmarks, notes, tasks and settings with you.")
    t.setWordWrap(True)
    v.addWidget(t)
    choice = {}

    def pick(what):
        choice["v"] = what
        d.accept()
    v.addWidget(_tbtn("Restore from a backup…", lambda: pick("restore")))
    v.addWidget(_tbtn("Connect a sync folder…", lambda: pick("sync")))
    v.addWidget(_tbtn("Start fresh", lambda: pick("fresh")))
    d.exec()
    state.S.setValue("onboarding_done", True)
    state.S.sync()
    if choice.get("v") == "restore":
        _restore_flow(window)
    elif choice.get("v") == "sync":
        p = QFileDialog.getExistingDirectory(window, "Choose a sync folder", os.path.expanduser("~"))
        if p and state.SYNC.add_provider("folder", p):
            state.SYNC.set_enabled(True)
