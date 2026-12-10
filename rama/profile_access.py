"""Local password access controls for browser profiles."""
import base64
import hmac
import secrets

from cryptography.hazmat.primitives.kdf.argon2 import Argon2id


_KDF = {"iterations": 3, "lanes": 4, "memory_cost": 65536}


def _derive(password, salt):
    return Argon2id(
        salt=salt, length=32, iterations=_KDF["iterations"],
        lanes=_KDF["lanes"], memory_cost=_KDF["memory_cost"],
    ).derive(password.encode("utf-8"))


def has_password(profile):
    access = profile.get("password_access")
    return isinstance(access, dict) and bool(access.get("salt")) \
        and bool(access.get("verifier"))


def verify_password(profile, password):
    access = profile.get("password_access")
    if not has_password(profile) or not isinstance(password, str):
        return False
    try:
        salt = base64.b64decode(access["salt"], validate=True)
        expected = base64.b64decode(access["verifier"], validate=True)
        actual = _derive(password, salt)
    except (ValueError, KeyError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def set_password(profile_id, password, current_password=None):
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("Use a profile password with at least 8 characters.")
    from .profiles import book
    profile = book().get(profile_id)
    if has_password(profile) and not verify_password(profile, current_password or ""):
        raise ValueError("The current profile password is incorrect.")
    salt = secrets.token_bytes(16)
    profile["password_access"] = {
        "salt": base64.b64encode(salt).decode("ascii"),
        "verifier": base64.b64encode(_derive(password, salt)).decode("ascii"),
    }
    book().store.save()


def clear_password(profile_id, current_password):
    from .profiles import book
    profile = book().get(profile_id)
    if not has_password(profile):
        return
    if not verify_password(profile, current_password):
        raise ValueError("The current profile password is incorrect.")
    profile.pop("password_access", None)
    book().store.save()


def request_unlock(profile, parent=None):
    """Prompt until the profile password is correct or the user cancels."""
    if not has_password(profile):
        return True
    from PySide6.QtWidgets import QInputDialog, QLineEdit, QMessageBox
    for attempt in range(3):
        password, ok = QInputDialog.getText(
            parent, "Unlock profile",
            f"Enter the password for “{profile['name']}” "
            f"({3 - attempt} attempts remaining):",
            QLineEdit.EchoMode.Password,
        )
        if not ok:
            return False
        if verify_password(profile, password):
            return True
        QMessageBox.warning(parent, "Profile locked", "That password is incorrect.")
    return False
