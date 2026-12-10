"""Settings: stacked, left-aligned cards with consistent spacing, plus the
password manager, passkeys and site-permission manager."""
import secrets
import string
import time

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices, QFontDatabase, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QInputDialog,
    QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QTableWidget,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget, QKeySequenceEdit,
)

from .combo import RamaCombo
from . import fonts, profiles, state
from . import recent_tabs
from .config import APP_NAME, CACHE_DIR, DATA_DIR, MAC, SEARCH_ENGINES, VERSION
from .panels import Panel
from .stores import flush_all_stores
from .themes import PALETTES, apply_theme
from .util import (dir_size, human_size, pref_bool, pref_int, pref_json,
                   pref_str, set_json)
from .widgets import mini_button

PAGE_MARGIN = 28          # comfortable outer margin
CARD_GAP = 18             # space between stacked cards
MAX_W = 780               # cards stay left aligned and readable

# permission groups: label -> Qt permission names
PERM_GROUPS = {
    "Location": ["Geolocation"],
    "Camera": ["MediaVideoCapture", "MediaAudioVideoCapture"],
    "Microphone": ["MediaAudioCapture", "MediaAudioVideoCapture"],
    "Screen sharing": ["DesktopVideoCapture", "DesktopAudioVideoCapture"],
    "Notifications": ["Notifications"],
    "Clipboard": ["ClipboardReadWrite"],
}
PERM_LABEL = {
    "Geolocation": "Location", "MediaAudioCapture": "Microphone",
    "MediaVideoCapture": "Camera", "MediaAudioVideoCapture": "Camera & microphone",
    "DesktopVideoCapture": "Screen sharing",
    "DesktopAudioVideoCapture": "Screen & audio sharing",
    "Notifications": "Notifications", "ClipboardReadWrite": "Clipboard",
}


def permission_default(name):
    """'Ask' | 'Allow' | 'Block' — the global default for a permission."""
    for group, names in PERM_GROUPS.items():
        if name in names:
            return pref_str("permdef_" + group, "Ask")
    return "Ask"


def generate_password(n=20):
    alpha = string.ascii_letters + string.digits + "!@#$%^&*-_=+"
    while True:
        pw = "".join(secrets.choice(alpha) for _ in range(n))
        if (any(c.islower() for c in pw) and any(c.isupper() for c in pw)
                and any(c.isdigit() for c in pw) and any(c in "!@#$%^&*-_=+" for c in pw)):
            return pw


def strength(pw):
    score = (len(pw) >= 8) + (len(pw) >= 12) + (len(pw) >= 16) + \
        any(c.islower() for c in pw) + any(c.isupper() for c in pw) + \
        any(c.isdigit() for c in pw) + any(not c.isalnum() for c in pw)
    return "Weak" if score <= 3 else "Fair" if score <= 5 else "Strong"


class LoginDialog(QDialog):
    def __init__(self, parent, site="", user="", pw="", edit=False):
        super().__init__(parent)
        self.setWindowTitle("Edit login" if edit else "Add login")
        self.setMinimumWidth(440)
        f = QFormLayout(self)
        f.setContentsMargins(22, 20, 22, 20)
        f.setVerticalSpacing(12)
        self.site = QLineEdit(site or "https://")
        self.site.setReadOnly(edit)
        self.user = QLineEdit(user)
        self.user.setReadOnly(edit)
        self.pw = QLineEdit(pw)
        self.pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.meter = QLabel("")
        self.meter.setObjectName("meta")
        self.pw.textChanged.connect(lambda t: self.meter.setText(strength(t) if t else ""))
        self.meter.setText(strength(pw) if pw else "")
        row = QHBoxLayout()
        row.addWidget(self.pw, 1)
        show = QPushButton("Show")
        show.setCheckable(True)
        show.toggled.connect(lambda on: (self.pw.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password),
            show.setText("Hide" if on else "Show")))
        row.addWidget(show)
        gen = QPushButton("Generate")
        gen.clicked.connect(lambda: (self.pw.setText(generate_password()),
                                     show.setChecked(True)))
        row.addWidget(gen)
        f.addRow("Site", self.site)
        f.addRow("Username", self.user)
        f.addRow("Password", row)
        f.addRow("", self.meter)
        btns = QHBoxLayout()
        btns.addStretch(1)
        c = QPushButton("Cancel")
        c.clicked.connect(self.reject)
        ok = QPushButton("Save")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        btns.addWidget(c)
        btns.addWidget(ok)
        f.addRow(btns)

    def values(self):
        return self.site.text().strip().rstrip("/"), self.user.text().strip(), self.pw.text()


class SettingsPanel(Panel):
    title = "Settings"

    def __init__(self, window):
        super().__init__(window)
        self.root.setContentsMargins(PAGE_MARGIN, 22, PAGE_MARGIN, PAGE_MARGIN)
        self.root.setSpacing(14)
        self._setting_index = []
        self._building_tab = 0
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search settings…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._search_settings)
        self.root.addWidget(self.search)
        self.search_results = QListWidget()
        self.search_results.setMaximumHeight(150)
        self.search_results.hide()
        self.search_results.itemClicked.connect(self._jump_to_setting)
        self.search_results.itemActivated.connect(self._jump_to_setting)
        self.root.addWidget(self.search_results)
        self.tabs = QTabWidget()
        self.root.addWidget(self.tabs, 1)
        for name, builder in (("General", self._general),
                              ("Appearance", self._appearance),
                              ("Passwords", self._passwords),
                              ("Passkeys", self._passkeys),
                              ("Site controls", self._permissions),
                              ("Privacy", self._privacy),
                              ("Performance", self._performance),
                              ("Downloads", self._downloads),
                              ("Shortcuts", self._shortcuts),
                              ("About", self._about)):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            page = QWidget()
            page.setObjectName("cardHost")
            outer = QVBoxLayout(page)
            outer.setContentsMargins(4, 10, 14, 10)
            outer.setSpacing(CARD_GAP)
            outer.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            self._building_tab = self.tabs.count()
            builder(outer)
            outer.addStretch(1)
            scroll.setWidget(page)
            self.tabs.addTab(scroll, name)

    def _index_setting(self, label, widget):
        self._setting_index.append((label, self._building_tab, widget))

    def _search_settings(self, text):
        query = text.casefold().strip()
        self.search_results.clear()
        if not query:
            self.search_results.hide()
            return
        matches = [(index, label, tab) for index, (label, tab, _widget)
                   in enumerate(self._setting_index)
                   if query in label.casefold()
                   or query in self.tabs.tabText(tab).casefold()]
        for index, label, tab in matches:
            item = QListWidgetItem(f"{label} — {self.tabs.tabText(tab)}")
            item.setData(Qt.ItemDataRole.UserRole, index)
            self.search_results.addItem(item)
        self.search_results.setVisible(bool(matches))

    def _jump_to_setting(self, item):
        record = self._setting_index[item.data(Qt.ItemDataRole.UserRole)]
        _, tab, widget = record
        self.tabs.setCurrentIndex(tab)
        page = self.tabs.widget(tab)
        page.ensureWidgetVisible(widget)
        widget.setFocus(Qt.FocusReason.OtherFocusReason)
        self.search_results.hide()

    # ---- card helpers --------------------------------------------------
    @staticmethod
    def _card(lay, title=None, note=None):
        """A left-aligned card; returns its inner QVBoxLayout."""
        card = QFrame()
        card.setObjectName("settingsCard")
        card.setMaximumWidth(MAX_W)
        card.setMinimumWidth(420)
        v = QVBoxLayout(card)
        v.setContentsMargins(20, 16, 20, 18)
        v.setSpacing(12)
        if title:
            t = QLabel(title)
            t.setStyleSheet("font-size:14px; font-weight:700;")
            v.addWidget(t)
        if note:
            n = QLabel(note)
            n.setObjectName("meta")
            n.setWordWrap(True)
            v.addWidget(n)
        lay.addWidget(card, 0, Qt.AlignmentFlag.AlignLeft)
        return v

    @classmethod
    def _form(cls, lay, title=None, note=None):
        v = cls._card(lay, title, note)
        f = QFormLayout()
        f.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        f.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        f.setHorizontalSpacing(24)
        f.setVerticalSpacing(12)
        v.addLayout(f)
        return f

    @staticmethod
    def _apply():
        profiles.apply_runtime_settings()

    def _check(self, form, key, text, default, after=None):
        c = QCheckBox(text)
        c.setChecked(pref_bool(key, default))

        def changed(on):
            state.S.setValue(key, on)
            state.S.sync()
            self._apply()
            if after:
                after()
        c.toggled.connect(changed)
        form.addRow(c)
        self._index_setting(text, c)
        return c

    def _combo(self, form, label, key, options, default, after=None):
        box = RamaCombo()
        box.addItems(options)
        box.setCurrentText(pref_str(key, default))

        def changed(text):
            state.S.setValue(key, text)
            state.S.sync()
            if after:
                after()
        box.currentTextChanged.connect(changed)
        form.addRow(label, box)
        self._index_setting(label, box)
        return box

    def _text(self, form, label, key, default):
        e = QLineEdit(pref_str(key, default))
        e.editingFinished.connect(lambda: (state.S.setValue(key, e.text().strip()),
                                           state.S.sync()))
        form.addRow(label, e)
        self._index_setting(label, e)
        return e

    def _spin(self, form, label, key, default, lo, hi, suffix=""):
        s = QSpinBox()
        s.setRange(lo, hi)
        s.setSuffix(suffix)
        s.setValue(pref_int(key, default))

        def changed(v):
            state.S.setValue(key, v)
            state.S.sync()
            self._apply()
        s.valueChanged.connect(changed)
        form.addRow(label, s)
        self._index_setting(label, s)
        return s

    @staticmethod
    def _buttons(v, *items):
        row = QHBoxLayout()
        for text, fn, *kind in items:
            row.addWidget(mini_button(text, fn, kind[0] if kind else "mini"))
        row.addStretch(1)
        v.addLayout(row)

    @staticmethod
    def _table(headers, height=220):
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.verticalHeader().hide()
        t.setMinimumHeight(height)
        return t

    # ---- pages -----------------------------------------------------------
    def _general(self, lay):
        f = self._form(lay, "Start & search")
        self._combo(f, "Search engine", "engine", list(SEARCH_ENGINES), "Google")
        self._combo(f, "On startup", "startup",
                    ["Search engine homepage", "Restore last session"],
                    "Restore last session")
        f = self._form(lay, "Pages")
        self._spin(f, "Default zoom", "default_zoom", 100, 30, 300, " %")
        self._check(f, "lazy_tabs", "Load restored tabs only when selected", True)
        f = self._form(lay, "Recently closed tabs",
                       "Closed tabs are saved locally and kept across browser restarts.")
        retention = QSpinBox()
        retention.setRange(1, 500)
        retention.setSuffix(" tabs")
        retention.setValue(recent_tabs.retention_limit())
        retention.valueChanged.connect(recent_tabs.set_retention_limit)
        f.addRow("Keep up to", retention)
        self._index_setting("Recently closed tab retention", retention)
        clear = QPushButton("Clear Recently Closed History")
        clear.clicked.connect(recent_tabs.clear)
        f.addRow(clear)
        self._index_setting("Clear recently closed history", clear)

    def _appearance(self, lay):
        f = self._form(lay, "Theme", "Applies to new page loads. 'system' follows your OS.")
        self._combo(f, "Theme", "theme", ["system"] + list(PALETTES), "system",
                    after=apply_theme)
        self._check(f, "force_dark", "Force dark mode on web pages", False)
        self._check(
            f, "reduce_motion",
            "Reduce motion in Rama's interface",
            False)

    # ---- password manager ------------------------------------------------
    def _passwords(self, lay):
        P = state.PASSWORDS
        if P.using_local_vault and P.available:
            v = self._card(lay, "Rama local password vault active")
            warn = QLabel(
                "The system Keychain is unavailable. New logins are stored in "
                "a separate encrypted Rama vault. Existing Keychain logins are "
                "preserved but hidden until Keychain access returns. This local "
                "fallback is less protected than the system credential store.")
            warn.setStyleSheet(f"color: {state.THEME['danger']};")
            warn.setWordWrap(True)
            v.addWidget(warn)
        elif P.local_error:
            v = self._card(lay, "Rama local password vault unavailable")
            warn = QLabel(
                f"{P.local_error} Existing encrypted files were preserved. "
                "Restore the local vault key or system Keychain to access "
                "saved logins.")
            warn.setStyleSheet(f"color: {state.THEME['danger']};")
            warn.setWordWrap(True)
            v.addWidget(warn)
        elif not P.available:
            v = self._card(lay, "Secure credential storage unavailable")
            warn = QLabel(
                "Rama could not open either the system credential store or its "
                "encrypted local fallback. Saved website passwords are disabled. "
                f"{P.local_error or 'Restore credential-store access and restart Rama.'}")
            warn.setStyleSheet(f"color: {state.THEME['danger']};")
            warn.setWordWrap(True)
            v.addWidget(warn)
        f = self._form(
            lay, "Password manager",
            "Saved logins use the operating system credential service (macOS Keychain, "
            "Windows Credential Manager, or a supported Linux Secret Service). "
            "If unavailable, Rama uses a separate encrypted local vault; it never "
            "stores passwords in plaintext. Local-vault protection is weaker, and "
            "old system-Keychain logins are not copied. Autofill and reveal ask for "
            "device authentication or confirmation first.")
        self._check(f, "offer_save", "Offer to save passwords", True)
        self._check(f, "autofill", "Autofill saved logins", True)
        self._check(f, "auto_signin", "Sign in automatically after autofill", False)
        self._check(f, "require_auth", "Require device authentication or confirmation "
                    "before autofill or reveal", True)
        self._spin(f, "Re-ask after", "auth_grace", 60, 0, 3600, " s")
        v = self._card(lay, "Saved passwords")
        self.pw_search = QLineEdit()
        self.pw_search.setPlaceholderText("Search sites and usernames…")
        self.pw_search.textChanged.connect(self._pw_reload)
        v.addWidget(self.pw_search)
        self.pw_table = self._table(
            ["Site", "Username", "Profile", "Last used"], 240)
        v.addWidget(self.pw_table)
        self._buttons(v, ("Add…", self._pw_add), ("Edit…", self._pw_edit),
                      ("Show", self._pw_show), ("Copy password", self._pw_copy),
                      ("Delete", self._pw_delete, "danger"))
        self._pw_reload()

    def _pw_reload(self, *_):
        from .util import fmt_time
        q = self.pw_search.text().lower().strip() if hasattr(self, "pw_search") else ""
        rows = sorted((r for r in state.PASSWORDS.rows()
                       if q in (r["origin"] + r["user"]).lower()),
                      key=lambda r: (r["origin"], r["profile_id"]))
        self.pw_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            self.pw_table.setItem(i, 0, QTableWidgetItem(r["origin"]))
            self.pw_table.setItem(i, 1, QTableWidgetItem(r["user"]))
            profile = profiles.book().get(r["profile_id"])
            profile_item = QTableWidgetItem(profile["name"])
            profile_item.setData(Qt.ItemDataRole.UserRole, r["profile_id"])
            self.pw_table.setItem(i, 2, profile_item)
            self.pw_table.setItem(
                i, 3, QTableWidgetItem(
                    fmt_time(r.get("used")) if r.get("used") else ""))

    def _pw_selected(self):
        i = self.pw_table.currentRow()
        if i < 0:
            return None
        return (
            self.pw_table.item(i, 0).text(),
            self.pw_table.item(i, 1).text(),
            self.pw_table.item(i, 2).data(Qt.ItemDataRole.UserRole),
        )

    def _pw_save(self, site, user, pw, profile_id=None):
        if not site or not pw:
            return
        if profile_id is None:
            profile_id = getattr(self.win, "profile_id", "default")
        if not isinstance(profile_id, str) or not profile_id:
            profile_id = "default"
        if not state.PASSWORDS.save(site, user, pw, profile_id):
            QMessageBox.warning(
                self, "Passwords",
                "Could not save to the active credential store.")
        self._pw_reload()

    def _pw_add(self):
        d = LoginDialog(self)
        if d.exec():
            self._pw_save(*d.values(), profile_id=getattr(
                self.win, "profile_id", "default"))

    def _pw_secret(self, reason):
        sel = self._pw_selected()
        if not sel:
            return None
        from .security import Auth
        if not Auth.check(reason, self, force=True):     # biometric every time
            return None
        return sel, state.PASSWORDS.get(*sel)

    def _pw_edit(self):
        got = self._pw_secret("edit a saved password")
        if got:
            (origin, user, profile_id), pw = got
            d = LoginDialog(self, origin, user, pw or "", edit=True)
            if d.exec():
                self._pw_save(*d.values(), profile_id=profile_id)

    def _pw_show(self):
        got = self._pw_secret("reveal a saved password")
        if got:
            (origin, user, _profile_id), pw = got
            QMessageBox.information(self, origin, f"User: {user}\nPassword: {pw}")

    def _pw_copy(self):
        got = self._pw_secret("copy a saved password")
        if got and got[1]:
            state.CLIPS.copy_secret(got[1])
            self.win.flash("Password copied (clears in 30 s)")

    def _pw_delete(self):
        sel = self._pw_selected()
        if sel and QMessageBox.question(self, "Delete", f"Delete login for {sel[1]} "
                                        f"on {sel[0]} in profile "
                                        f"{self.pw_table.item(self.pw_table.currentRow(), 2).text()}?") == QMessageBox.StandardButton.Yes:
            state.PASSWORDS.remove(*sel)
            self._pw_reload()

    # ---- passkeys --------------------------------------------------------
    def _passkeys(self, lay):
        f = self._form(lay, "Passkeys",
                       "Sign in to websites with a passkey using Touch ID, your Mac "
                       "password, an iPhone or a security key. Passkeys themselves are "
                       "kept by macOS (iCloud Keychain) — never by Rama.")
        self._check(f, "passkeys", "Allow websites to use passkeys / WebAuthn", True)
        self._check(f, "passkey_prompt", "Show Rama's passkey picker when a site asks", True)
        v = self._card(lay, "Manage passkeys")
        lab = QLabel("Create, view and delete passkeys in macOS Passwords." if MAC else
                     "Passkeys are managed by your operating system.")
        lab.setWordWrap(True)
        v.addWidget(lab)
        if MAC:
            self._buttons(v, ("Open macOS Passwords", lambda: QDesktopServices.openUrl(
                QUrl("x-apple.systempreferences:com.apple.Passwords-Settings.extension"))),
                ("AutoFill settings", lambda: QDesktopServices.openUrl(
                    QUrl("x-apple.systempreferences:com.apple.Passwords-Settings.extension"))))
        n = QLabel("Passkey sign-in needs the browser to be a signed macOS app with the "
                   "Keychain entitlement; when run from Python, sites may fall back to "
                   "security keys or password sign-in.")
        n.setObjectName("meta")
        n.setWordWrap(True)
        v.addWidget(n)

    # ---- site permissions ------------------------------------------------
    def _permissions(self, lay):
        f = self._form(lay, "Default behaviour",
                       "What Rama does when a site asks and you haven't chosen for that site.")
        for group in PERM_GROUPS:
            self._combo(f, group, "permdef_" + group, ["Ask", "Allow", "Block"], "Ask")
        v = self._card(lay, "Sites you've decided on")
        self.perm_search = QLineEdit()
        self.perm_search.setPlaceholderText("Search sites…")
        self.perm_search.textChanged.connect(self._perm_reload)
        v.addWidget(self.perm_search)
        self.perm_table = self._table(
            ["Profile", "Site", "Permission", "Setting"], 240)
        v.addWidget(self.perm_table)
        self._buttons(v, ("Allow", lambda: self._perm_set(True)),
                      ("Block", lambda: self._perm_set(False)),
                      ("Reset (ask again)", self._perm_remove),
                      ("Reset all", self._perm_clear, "danger"))
        self._perm_reload()
        v = self._card(
            lay, "Per-site privacy protection",
            "The same site-controls area manages device permissions and privacy exceptions.")
        self.site_privacy_table = self._table(
            ["Site", "Tracker blocking", "3rd-party cookies",
             "Fingerprint protection"], 180)
        v.addWidget(self.site_privacy_table)
        self._index_setting("Per-site protection", self.site_privacy_table)
        self._buttons(
            v, ("Add site…", self._site_privacy_add),
            ("Toggle tracker blocking", lambda: self._site_privacy_toggle("block_trackers")),
            ("Toggle third-party cookies", lambda: self._site_privacy_toggle(
                "block_third_party_cookies")),
            ("Toggle fingerprint protection", lambda: self._site_privacy_toggle("fingerprint")),
            ("Use global settings", self._site_privacy_reset))
        self._site_privacy_reload()

    def _perm_reload(self, *_):
        q = self.perm_search.text().lower().strip() if hasattr(self, "perm_search") else ""
        profile_perms = pref_json("profile_perms", {})
        if not isinstance(profile_perms, dict):
            profile_perms = {}
        default_perms = pref_json("perms", {})
        if not isinstance(default_perms, dict):
            default_perms = {}
        profile_perms = dict(profile_perms)
        profile_perms["default"] = {
            **default_perms,
            **(profile_perms.get("default", {})
               if isinstance(profile_perms.get("default"), dict) else {}),
        }
        rows = []
        for profile_id, perms in profile_perms.items():
            if not isinstance(perms, dict):
                continue
            profile_name = (
                "Default profile" if profile_id == "default"
                else profile_id[:8])
            if profile_id != "default":
                profile = next(
                    (item for item in profiles.book().items()
                     if item["id"] == profile_id), None)
                if profile:
                    profile_name = profile["name"]
            for key, ok in perms.items():
                host, _, name = key.partition("|")
                if q in host.lower() or q in profile_id.lower():
                    rows.append((profile_id, profile_name, key, host,
                                 PERM_LABEL.get(name, name),
                                 "Allowed" if ok else "Blocked"))
        rows.sort(key=lambda row: (row[1], row[3], row[4]))
        self.perm_table.setRowCount(len(rows))
        for i, (profile_id, profile_name, key, host, label, st) in enumerate(rows):
            profile_item = QTableWidgetItem(profile_name)
            profile_item.setData(Qt.ItemDataRole.UserRole, (profile_id, key))
            self.perm_table.setItem(i, 0, profile_item)
            a = QTableWidgetItem(host)
            self.perm_table.setItem(i, 1, a)
            self.perm_table.setItem(i, 2, QTableWidgetItem(label))
            self.perm_table.setItem(i, 3, QTableWidgetItem(st))

    def _perm_key(self):
        i = self.perm_table.currentRow()
        return (self.perm_table.item(i, 0).data(Qt.ItemDataRole.UserRole)
                if i >= 0 else None)

    def _perm_set(self, allow):
        selected = self._perm_key()
        if selected:
            profile_id, key = selected
            profile_perms = pref_json("profile_perms", {})
            if not isinstance(profile_perms, dict):
                profile_perms = {}
            perms = profile_perms.get(profile_id, {})
            if not isinstance(perms, dict):
                perms = {}
            perms[key] = allow
            profile_perms[profile_id] = perms
            set_json("profile_perms", profile_perms)
            self._perm_reload()

    def _perm_remove(self):
        selected = self._perm_key()
        if selected:
            profile_id, key = selected
            profile_perms = pref_json("profile_perms", {})
            if not isinstance(profile_perms, dict):
                profile_perms = {}
            perms = profile_perms.get(profile_id, {})
            if not isinstance(perms, dict):
                perms = {}
            perms.pop(key, None)
            profile_perms[profile_id] = perms
            if profile_id == "default":
                legacy = pref_json("perms", {})
                if isinstance(legacy, dict):
                    legacy.pop(key, None)
                    set_json("perms", legacy)
            set_json("profile_perms", profile_perms)
            self._perm_reload()

    def _perm_clear(self):
        if QMessageBox.question(self, "Reset all", "Forget every saved site decision?") == \
                QMessageBox.StandardButton.Yes:
            state.S.setValue("perms", "{}")
            state.S.setValue("profile_perms", "{}")
            self._perm_reload()

    # ---- privacy / performance / downloads -------------------------------
    def _privacy(self, lay):
        f = self._form(lay, "Protection")
        self._check(f, "block_trackers", "Block ad & tracker requests", True)
        self._check(f, "block_third_party_cookies",
                    "Block third-party cookies", True)
        self._check(f, "fingerprint_protection",
                    "Reduce common fingerprinting signals (may affect some sites)", False)
        recovery = self._card(
            lay, "Protect your recovery keys",
            "Keep the encrypted-backup recovery key separate from the backup file. "
            "Keep your sync passphrase when moving to another device. Clipboard history "
            "cannot be recovered without its encryption key or a backup that contains it.")
        recovery_note = QLabel(
            "Changing a sync passphrase does not make old encrypted data readable by "
            "itself; keep access to the original passphrase until migration is confirmed.")
        recovery_note.setWordWrap(True)
        recovery_note.setObjectName("meta")
        recovery.addWidget(recovery_note)
        v = self._card(
            lay, "Fingerprint protection trade-offs",
            "This reduces a few common device signals. Some sites may use those signals "
            "for compatibility, security checks, or device-specific features. Turn it off "
            "for a site if pages or sign-in flows stop working.")
        fingerprint_note = QLabel(
            "When enabled, Rama standardizes selected device and WebGL renderer signals. "
            "This is not full anonymity; canvas and other browser signals are not masked. "
            "Per-site settings can override the global choice.")
        fingerprint_note.setWordWrap(True)
        fingerprint_note.setObjectName("meta")
        v.addWidget(fingerprint_note)
        self._check(f, "dnt", "Send 'Do Not Track' header", True)
        self._check(f, "https_only", "Upgrade http:// pages to https:// "
                    "(may break sites without HTTPS)", False)
        from .blocker import (
            PRIVACY_PROTECTION_POLICY, PRIVACY_PROTECTION_POLICY_VERSION,
        )
        policy = self._card(
            lay, f"Protection policy · version {PRIVACY_PROTECTION_POLICY_VERSION}")
        policy_note = QLabel(PRIVACY_PROTECTION_POLICY)
        policy_note.setWordWrap(True)
        policy_note.setObjectName("meta")
        policy.addWidget(policy_note)
        self._check(f, "clear_on_exit_history", "Clear history when quitting", False)
        self._check(
            f, "clear_on_exit_cookies",
            "Clear cookies & site data for all profiles when quitting (cache is separate)",
            False)
        v = self._card(lay, "Extra domains to block", "One domain per line.")
        box = QPlainTextEdit(pref_str("block_custom", ""))
        box.setFixedHeight(90)
        v.addWidget(box)

        def save_custom():
            state.S.setValue("block_custom", box.toPlainText())
            state.S.sync()
            self._apply()
        self._buttons(v, ("Save list", save_custom))
        v = self._card(
            lay, "Blocked requests",
            "Recent blocked request metadata is kept in memory only. Full URLs and query "
            "strings are not recorded.")
        self._buttons(v, ("Inspect recent blocked requests", self._show_blocked_requests))
        v = self._card(lay, "Clear data")
        self._buttons(v, ("History", self._clear_history),
                      ("Cookies & site data — all profiles", self._clear_cookies),
                      ("Cache", self._clear_cache), ("Site permissions", self._clear_perms),
                      ("Clear by time range…", self._clear_browsing_data),
                      ("Everything", self._clear_all, "danger"))

    def _show_blocked_requests(self):
        blocker = state.BLOCKER
        rows = blocker.recent_blocked() if blocker is not None else []
        if not rows:
            QMessageBox.information(self, "Blocked requests", "No blocked requests in this session.")
            return
        summary = blocker.recent_blocked_summary()
        summary_lines = [
            f"{item['first_party_host'] or '(unknown site)'} → "
            f"{item['request_host']}: {item['count']}"
            for item in summary
        ]
        lines = []
        for item in reversed(rows):
            stamp = time.strftime("%Y-%m-%d %H:%M:%S",
                                  time.localtime(item.get("time", 0)))
            lines.append(
                f"{stamp}  {item.get('first_party_host', '')} → "
                f"{item.get('request_host', '')} ({item.get('resource_type', 'resource')})")
        box = QMessageBox(self)
        box.setWindowTitle("Privacy activity")
        box.setText(
            f"{len(rows)} recent blocked request(s) shown "
            f"(of {blocker.count} this session).")
        box.setInformativeText(
            "The sample is kept in memory only. Counts describe Rama's known "
            "filter matches, not all trackers or bandwidth saved.")
        box.setDetailedText(
            "Recent sample by site and blocked host:\n"
            + "\n".join(summary_lines)
            + "\n\nRecent requests, latest first:\n"
            + "\n".join(lines))
        box.exec()

    @staticmethod
    def _site_host(value):
        raw = value.strip()
        host = QUrl.fromUserInput(raw).host().lower().rstrip(".")
        if not host:
            host = raw.lower().removeprefix("https://").removeprefix("http://")
            host = host.split("/", 1)[0].split(":", 1)[0].rstrip(".")
        return host

    def _site_privacy_add(self):
        value, ok = QInputDialog.getText(
            self, "Protect a site", "Website address or hostname:", text="https://")
        host = self._site_host(value) if ok else ""
        if not host:
            if ok:
                QMessageBox.warning(self, "Protect a site", "Enter a valid website hostname.")
            return
        rules = self._site_privacy_rules()
        rules.setdefault(host, {})
        set_json("site_privacy", rules)
        profiles.apply_runtime_settings()
        self._site_privacy_reload()

    def _site_privacy_selected(self):
        row = self.site_privacy_table.currentRow()
        if row < 0:
            return None
        return self.site_privacy_table.item(row, 0).data(Qt.ItemDataRole.UserRole)

    def _site_privacy_toggle(self, option):
        host = self._site_privacy_selected()
        if not host:
            return
        rules = self._site_privacy_rules()
        site = rules.get(host)
        if not isinstance(site, dict):
            site = {}
            rules[host] = site
        default = pref_bool("block_trackers", True) if option == "block_trackers" else \
            pref_bool(option, True if option == "block_third_party_cookies" else False)
        site[option] = not bool(site.get(option, default))
        set_json("site_privacy", rules)
        profiles.apply_runtime_settings()
        self._site_privacy_reload()

    def _site_privacy_reset(self):
        host = self._site_privacy_selected()
        if not host:
            return
        rules = self._site_privacy_rules()
        rules.pop(host, None)
        set_json("site_privacy", rules)
        profiles.apply_runtime_settings()
        self._site_privacy_reload()

    def _site_privacy_reload(self):
        if not hasattr(self, "site_privacy_table"):
            return
        rules = self._site_privacy_rules()
        self.site_privacy_table.setRowCount(len(rules))
        for row, (host, options) in enumerate(sorted(rules.items())):
            if not isinstance(options, dict):
                options = {}
            host_item = QTableWidgetItem(host)
            host_item.setData(Qt.ItemDataRole.UserRole, host)
            self.site_privacy_table.setItem(row, 0, host_item)
            trackers = options.get("block_trackers", pref_bool("block_trackers", True))
            fingerprint = options.get(
                "fingerprint", pref_bool("fingerprint_protection", False))
            third_party = options.get(
                "block_third_party_cookies",
                pref_bool("block_third_party_cookies", True))
            self.site_privacy_table.setItem(
                row, 1, QTableWidgetItem("On" if trackers else "Off"))
            self.site_privacy_table.setItem(
                row, 2, QTableWidgetItem("Blocked" if third_party else "Allowed"))
            self.site_privacy_table.setItem(
                row, 3, QTableWidgetItem("On" if fingerprint else "Off"))

    @staticmethod
    def _site_privacy_rules():
        rules = pref_json("site_privacy", {})
        return ({str(host): options for host, options in rules.items()
                 if isinstance(host, str)} if isinstance(rules, dict) else {})

    def _clear_history(self):
        state.HISTORY.clear()

    def _clear_browsing_data(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Clear browsing data")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Choose a time range and the data to clear."))
        period = QComboBox()
        ranges = [
            ("Last hour", 60 * 60),
            ("Last 24 hours", 24 * 60 * 60),
            ("Last 7 days", 7 * 24 * 60 * 60),
            ("All time", None),
        ]
        for label, seconds in ranges:
            period.addItem(label, seconds)
        layout.addWidget(period)
        choices = {}
        for key, label, default in (
                ("history", "Browsing history", True),
                ("recent_tabs", "Recently closed tabs", True),
                ("clipboard", "Clipboard history", False),
                ("cookies", "Cookies", True),
                ("cache", "Cached files", True)):
            choice = QCheckBox(label)
            choice.setChecked(default)
            choices[key] = choice
            layout.addWidget(choice)
        note = QLabel(
            "History, recently closed tabs, and clipboard entries honor the selected "
            "range. Qt does not expose cookie creation times or time-scoped cache "
            "deletion, so cookies/site data and cached files can only be cleared for "
            "all time. Site data is cleared for every profile at the next launch; "
            "cache is a separate choice.")
        note.setWordWrap(True)
        note.setObjectName("meta")
        layout.addWidget(note)

        def update_range(index):
            all_time = period.itemData(index) is None
            for key in ("cookies", "cache"):
                choices[key].setEnabled(all_time)
                if not all_time:
                    choices[key].setChecked(False)
        period.currentIndexChanged.connect(update_range)
        update_range(period.currentIndex())
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel |
            QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        seconds = period.currentData()
        cutoff = None if seconds is None else time.time() - seconds
        selected = {key for key, choice in choices.items() if choice.isChecked()}
        self._clear_data_for_range(cutoff, selected)

    def _clear_data_for_range(self, cutoff, selected):
        """Clear timestamped records by cutoff; cookies/cache require all time."""
        if "history" in selected and state.HISTORY is not None:
            state.HISTORY.clear_since(cutoff)
        if "recent_tabs" in selected:
            if cutoff is None:
                recent_tabs.clear()
            else:
                recent_tabs.clear_since(cutoff)
        if "clipboard" in selected and state.CLIPS is not None:
            state.CLIPS.clear_since(cutoff)
        if cutoff is None:
            if "cookies" in selected:
                self._clear_cookies()
            if "cache" in selected:
                self._clear_cache()

    def _clear_cookies(self):
        for p in profiles.profiles():
            p.cookieStore().deleteAllCookies()
        state.S.setValue("wipe_site_data_on_start", True)
        state.S.sync()
        QMessageBox.information(
            self, "Site data",
            "Cookies and site data for all profiles will be removed the next time "
            "Rama starts. Cached files are unchanged.")

    def _clear_cache(self):
        for p in profiles.profiles():
            p.clearHttpCache()
        state.S.setValue("wipe_cache_on_start", True)
        state.S.sync()
        self._refresh_cache_label()

    def _clear_perms(self):
        state.S.setValue("perms", "{}")
        state.S.setValue("profile_perms", "{}")
        if hasattr(self, "perm_table"):
            self._perm_reload()

    def _clear_all(self):
        if QMessageBox.question(self, "Clear everything",
                                "Clear history, cookies and site data for all profiles "
                                "(on next launch), cached files, clipboard history and "
                                "site permissions?") != QMessageBox.StandardButton.Yes:
            return
        self._clear_history()
        self._clear_cookies()
        self._clear_cache()
        self._clear_perms()
        state.CLIPS.clear(keep_pinned=False)

    def _performance(self, lay):
        f = self._form(lay, "Performance")
        self._spin(f, "Disk cache limit", "cache_mb", 300, 0, 4000, " MB")
        self.cache_label = QLabel("")
        f.addRow("Cache in use", self.cache_label)
        self._check(f, "smooth_scroll", "Smooth scrolling", True)
        self._check(
            f, "disable_gpu",
            "Disable GPU acceleration (restart needed; use for rendering diagnostics)",
            False)
        memory_policy = self._check(
            f, "memory_pressure_tabs",
            "Discard long-idle, clean background tabs under memory pressure",
            True)
        memory_policy.setToolTip(
            "Rama checks system memory periodically and discards at most three "
            "eligible tabs per check. Active, pinned, audible, loading, split, "
            "and detected dirty pages are excluded. A discarded tab reloads "
            "from its saved URL when selected.")
        from PySide6.QtWebEngineCore import QWebEnginePage
        if not hasattr(QWebEnginePage, "LifecycleState"):
            memory_policy.setEnabled(False)
            memory_policy.setToolTip(
                "This QtWebEngine version does not support safe page lifecycle "
                "controls; update QtWebEngine to enable memory-pressure tab cleanup.")
        dashboard = QPushButton("Open performance & resources dashboard…")
        dashboard.setAccessibleName("Open performance and resources dashboard")
        dashboard.clicked.connect(self._open_performance_dashboard)
        f.addRow(dashboard)

    def _open_performance_dashboard(self):
        if state.SERVICES is None:
            QMessageBox.warning(
                self, "Dashboard unavailable",
                "The browser services are not available in this session.")
            return
        dialog = getattr(self.win, "_performance_dashboard", None)
        if dialog is None:
            try:
                from .performance_dashboard import PerformanceDashboard
                dialog = PerformanceDashboard(self.win, state.SERVICES)
            except RuntimeError as exc:
                QMessageBox.critical(
                    self, "Qt Quick dashboard unavailable", str(exc))
                return
            self.win._performance_dashboard = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._refresh_cache_label()
        v = self._card(lay)
        self._buttons(v, ("Clear cache", self._clear_cache))

    def _refresh_cache_label(self):
        if hasattr(self, "cache_label"):
            self.cache_label.setText(human_size(dir_size(CACHE_DIR)))

    def on_show(self):
        self._refresh_cache_label()
        if hasattr(self, "perm_table"):
            self._perm_reload()
        self._site_privacy_reload()

    def _downloads(self, lay):
        f = self._form(lay, "Downloads")
        row = QHBoxLayout()
        self.dl_dir = QLineEdit(state.DOWNLOADS.default_dir())
        self.dl_dir.setReadOnly(True)
        row.addWidget(self.dl_dir, 1)

        def browse():
            d = QFileDialog.getExistingDirectory(self, "Download folder", self.dl_dir.text())
            if d:
                state.S.setValue("dl_dir", d)
                self.dl_dir.setText(d)
        row.addWidget(mini_button("Change…", browse))
        f.addRow("Save to", row)
        self._check(f, "dl_ask", "Ask where to save each file", False)

    def _shortcuts(self, lay):
        v = self._card(
            lay, "Keyboard shortcuts",
            "Edit a shortcut and apply changes. Duplicate key sequences are rejected.")
        actions = sorted(self.win.shortcut_actions.items(),
                         key=lambda item: item[1].text().replace("&", "").casefold())
        self.shortcut_table = self._table(["Action", "Shortcut"], 620)
        self.shortcut_table.setRowCount(len(actions))
        self._shortcut_edits = {}
        for row, (key, action) in enumerate(actions):
            name = QTableWidgetItem(action.text().replace("&", ""))
            name.setData(Qt.ItemDataRole.UserRole, key)
            self.shortcut_table.setItem(row, 0, name)
            edit = QKeySequenceEdit()
            sequences = action.shortcuts()
            edit.setKeySequence(sequences[0] if sequences else QKeySequence())
            self.shortcut_table.setCellWidget(row, 1, edit)
            self._shortcut_edits[key] = edit
        self.shortcut_table.resizeRowsToContents()
        v.addWidget(self.shortcut_table)
        buttons = QHBoxLayout()
        apply_button = QPushButton("Apply shortcuts")
        apply_button.clicked.connect(self._apply_shortcuts)
        reset_button = QPushButton("Restore defaults")
        reset_button.clicked.connect(self._reset_shortcuts)
        buttons.addWidget(reset_button)
        buttons.addStretch(1)
        buttons.addWidget(apply_button)
        v.addLayout(buttons)

    def _apply_shortcuts(self):
        desired = {}
        owners = {}
        for key, edit in self._shortcut_edits.items():
            sequence = edit.keySequence().toString(
                QKeySequence.SequenceFormat.PortableText)
            defaults = self.win.shortcut_defaults.get(key, [])
            active_sequences = ([sequence] if sequence else [])
            if defaults and sequence == defaults[0]:
                active_sequences.extend(defaults[1:])
            for active in active_sequences:
                collision = owners.get(active.casefold())
                if collision is not None:
                    QMessageBox.warning(
                        self, "Shortcut conflict",
                        f"{active} is assigned to both {collision} and "
                        f"{self.win.shortcut_actions[key].text()}.")
                    return
                owners[active.casefold()] = self.win.shortcut_actions[key].text()
            if not defaults or sequence != defaults[0]:
                desired[key] = sequence
        for key, edit in self._shortcut_edits.items():
            if edit.keySequence().isEmpty() and self.win.shortcut_defaults.get(key):
                desired[key] = ""
        self.win.apply_shortcut_overrides(desired)
        QMessageBox.information(self, "Keyboard shortcuts", "Shortcuts saved.")

    def _reset_shortcuts(self):
        self.win.apply_shortcut_overrides({})
        for key, edit in self._shortcut_edits.items():
            defaults = self.win.shortcut_defaults.get(key, [])
            edit.setKeySequence(QKeySequence(defaults[0]) if defaults else QKeySequence())

    def _about(self, lay):
        v = self._card(lay, f"{APP_NAME} {VERSION}")
        info = QLabel(f"Data folder: {DATA_DIR}<br>Cache folder: {CACHE_DIR}")
        info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info.setWordWrap(True)
        v.addWidget(info)
        self._buttons(v, ("Open data folder", lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(DATA_DIR))), ("Save all data now", flush_all_stores))
import time
