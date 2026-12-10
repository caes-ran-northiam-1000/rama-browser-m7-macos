"""Passkey (WebAuthn) UI. Qt WebEngine hands us the request; the macOS
platform authenticator (Touch ID / iCloud Keychain passkeys) or a security
key does the actual cryptography."""
from PySide6.QtWidgets import QInputDialog, QLineEdit, QMessageBox

from .util import pref_bool


class PasskeyController:
    def __init__(self, window):
        self.win = window
        self.dlg = None

    def handle(self, req):
        if not pref_bool("passkeys", True):
            req.cancel()
            return
        try:
            S = type(req).WebAuthUxState
            st = req.state()
            if st == S.SelectAccount:
                names = list(req.userNames()) if hasattr(req, "userNames") else []
                if not names:
                    req.cancel()
                    return
                if len(names) == 1:
                    req.setSelectedAccount(names[0])
                    return
                pick, ok = QInputDialog.getItem(
                    self.win, "Sign in with a passkey",
                    f"Choose an account for {req.relyingPartyId()}:", names, 0, False)
                if ok:
                    req.setSelectedAccount(pick)
                else:
                    req.cancel()
            elif st == S.CollectPin:
                pin, ok = QInputDialog.getText(
                    self.win, "Security key",
                    "Enter your security key PIN:", QLineEdit.EchoMode.Password)
                if ok:
                    req.setPinRequest(pin)
                else:
                    req.cancel()
            elif st == S.FinishTokenCollection:
                self.win.flash("Touch your security key or use Touch ID…")
            elif st == S.RequestFailed:
                self.win.flash("Passkey request failed.")
            elif st == S.Completed:
                self.win.flash("Signed in with a passkey.")
        except Exception:
            try:
                req.cancel()
            except Exception:
                pass
