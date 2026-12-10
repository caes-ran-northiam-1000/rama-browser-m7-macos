"""Encryption at rest for sensitive stores (clipboard history).

A random Fernet key is stored through the platform credential service when
available. If that service is missing or unavailable, Rama keeps the key in a
0600 file (best-effort permissions on platforms that support them). The local
file fallback is not equivalent to an OS credential vault. Old plain-JSON
files are read transparently and re-written encrypted on the next save.
"""
import base64
import binascii
import hashlib
import os

from cryptography.fernet import InvalidToken

from .config import DATA_DIR
from .credential_store import delete_password, set_password
from .startup_trace import timed_stage, trace

MAGIC = "RAMAENC1:"
IMAGE_MAGIC = b"RAMAIMG1:"
SERVICE, ACCOUNT = "Rama Browser", "data-encryption-key"
SYNC_ACCOUNT = "sync-passphrase"
SYNC_MAGIC = "RAMASYNCENC1:"
_fernet = None
_tried = False
_last_status = None


def _benchmark_skips_key_provisioning():
    return (
        os.environ.get("RAMA_BENCHMARK_TRACE_STARTUP") == "1"
        and os.environ.get("RAMA_BENCHMARK_SKIP_CLIPBOARD_KEY_PROVISION")
        == "1"
    )


class DataProtectionError(ValueError):
    """Base class for protected local data that cannot safely be read."""


class MissingDataKeyError(DataProtectionError):
    pass


class InvalidDataKeyError(DataProtectionError):
    pass


class DataAuthenticationError(DataProtectionError):
    pass


class CorruptProtectedDataError(DataProtectionError):
    pass


def _local_key(create=False):
    path = os.path.join(DATA_DIR, ".datakey")
    try:
        if os.path.isfile(path):
            with open(path, "rb") as stream:
                key = stream.read().strip()
            if key:
                return key
        if not create:
            return None
        from cryptography.fernet import Fernet
        os.makedirs(DATA_DIR, exist_ok=True)
        key = Fernet.generate_key()
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(key)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return key
    except FileExistsError:
        try:
            with open(path, "rb") as stream:
                return stream.read().strip()
        except OSError:
            return None
    except OSError:
        return None


def _keyring_key():
    try:
        with timed_stage("keyring.import"):
            import keyring
        with timed_stage(
                "keyring.get_password", service=SERVICE, account=ACCOUNT):
            value = keyring.get_password(SERVICE, ACCOUNT)
        trace("keyring.get_password.result", found=bool(value))
        return value, None
    except Exception as exc:
        trace("keyring.get_password.failed", error_type=type(exc).__name__)
        return None, exc


def _validated_key(value):
    if not value:
        return None
    try:
        from cryptography.fernet import Fernet
        encoded = value.encode("ascii") if isinstance(value, str) else value
        Fernet(encoded)
        return encoded
    except (ValueError, TypeError, UnicodeError, binascii.Error):
        return None


def _inspect_key_state():
    """Read the local key and the Keychain copy once; return status plus raw parts.

    Startup needs both the status and the key itself. Splitting these into
    separate helper calls used to hit the Keychain several times per launch,
    which is the slowest part of a cold start on macOS.
    """
    local = _local_key()
    local_path = os.path.join(DATA_DIR, ".datakey")
    local_present = os.path.lexists(local_path)
    stored, keyring_error = _keyring_key()
    local_key = _validated_key(local)
    keyring_key = _validated_key(stored)
    encrypted_store = os.path.join(DATA_DIR, "clipboard.json")
    read_error = None
    try:
        with open(encrypted_store, "rb") as stream:
            has_encrypted_data = stream.read(len(MAGIC)) == MAGIC.encode("ascii")
    except FileNotFoundError:
        has_encrypted_data = False
    except OSError:
        read_error = {
            "state": "unavailable", "source": None,
            "message": "Clipboard encryption status could not be read.",
            "has_encrypted_data": None,
            "keychain_available": keyring_error is None,
        }
    if read_error is not None:
        status = read_error
    elif local and local_key:
        mismatch = bool(keyring_key and keyring_key != local_key)
        status = {
            "state": "available", "source": "file",
            "message": ("Protected local key file is active; it is weaker than "
                        "the macOS Keychain." if not mismatch else
                        "Protected local key file is active; the Keychain copy differs."),
            "has_encrypted_data": has_encrypted_data,
            "keychain_available": keyring_error is None,
            "keychain_mismatch": mismatch,
        }
    elif stored and keyring_key:
        status = {
            "state": "available", "source": "keychain",
            "message": "Clipboard key is stored in the macOS Keychain.",
            "has_encrypted_data": has_encrypted_data,
            "keychain_available": True,
        }
    elif local or stored or local_present:
        status = {
            "state": "invalid",
            "source": "file" if local or local_present else "keychain",
            "message": "A stored clipboard key is malformed; encrypted data was preserved.",
            "has_encrypted_data": has_encrypted_data,
            "keychain_available": keyring_error is None,
        }
    elif keyring_error is not None:
        status = {
            "state": "unavailable", "source": None,
            "message": "The macOS Keychain could not be read and no local key file is available.",
            "has_encrypted_data": has_encrypted_data,
            "keychain_available": False,
        }
    elif has_encrypted_data:
        status = {
            "state": "missing", "source": None,
            "message": "Encrypted clipboard data exists, but its key is missing.",
            "has_encrypted_data": True,
            "keychain_available": True,
        }
    else:
        status = {
            "state": "not_provisioned", "source": None,
            "message": "No clipboard key has been provisioned yet.",
            "has_encrypted_data": False,
            "keychain_available": keyring_error is None,
        }
    return {
        "status": status, "local": local, "stored": stored,
        "local_key": local_key, "keyring_key": keyring_key,
        "keyring_error": keyring_error, "local_present": local_present,
    }


def key_status():
    """Describe the active clipboard key without provisioning or changing it."""
    return _inspect_key_state()["status"]


def cipher_status():
    """Status from the most recent key load, avoiding a second Keychain read."""
    return dict(_last_status) if _last_status is not None else key_status()


def _load_key():
    global _last_status
    _last_status = None
    with timed_stage("vault.key_status"):
        info = _inspect_key_state()
    status = info["status"]
    local = info["local"]
    stored = info["stored"]
    if local and info["local_key"]:
        _last_status = status
        if _benchmark_skips_key_provisioning():
            trace("vault.keyring_write.skipped", reason="benchmark_isolation")
            return local
        if stored == local.decode("ascii"):
            return local
        if info["keyring_error"] is None and not stored:
            try:
                with timed_stage("keyring.import"):
                    import keyring
                with timed_stage(
                        "keyring.set_password.existing_key",
                        service=SERVICE, account=ACCOUNT):
                    set_password(
                        keyring, SERVICE, ACCOUNT, local.decode("ascii"),
                        operation="clipboard_key.sync_existing")
                with timed_stage(
                        "keyring.verify_password.existing_key",
                        service=SERVICE, account=ACCOUNT):
                    stored = keyring.get_password(SERVICE, ACCOUNT)
                if stored == local.decode("ascii"):
                    return local
            except Exception:
                pass
        # Prefer a present local copy when the credential service was reset.
        return local
    if stored and info["keyring_key"]:
        _last_status = status
        return stored.encode("ascii")
    if (status["state"] != "not_provisioned"
            and not (status["state"] == "unavailable"
                     and status.get("has_encrypted_data") is False)):
        return None

    if _benchmark_skips_key_provisioning():
        trace("vault.keyring_write.skipped", reason="benchmark_isolation")
        with timed_stage("vault.local_key.create"):
            return _local_key(create=True)

    # Do not enroll a new key over malformed credentials or encrypted history.
    from cryptography.fernet import Fernet
    with timed_stage("vault.fernet.generate_key"):
        key = Fernet.generate_key()
    try:
        with timed_stage("keyring.import"):
            import keyring
        with timed_stage(
                "keyring.set_password.new_key",
                service=SERVICE, account=ACCOUNT):
            set_password(
                keyring, SERVICE, ACCOUNT, key.decode("ascii"),
                operation="clipboard_key.provision")
        with timed_stage(
                "keyring.verify_password.new_key",
                service=SERVICE, account=ACCOUNT):
            stored = keyring.get_password(SERVICE, ACCOUNT)
        if stored == key.decode("ascii"):
            return key
    except Exception:
        pass
    with timed_stage("vault.local_key.create"):
        return _local_key(create=True)


def cipher():
    """Fernet instance, or None when encryption isn't available."""
    global _fernet, _tried
    if not _tried:
        _tried = True
        try:
            from cryptography.fernet import Fernet
            with timed_stage("vault.load_key"):
                key = _load_key()
            with timed_stage("vault.fernet.initialize"):
                _fernet = Fernet(key) if key else None
        except (ValueError, TypeError, UnicodeError, binascii.Error):
            _fernet = None
    return _fernet


def current_key():
    """Return the existing key, preferring its local recovery copy."""
    local = _validated_key(_local_key())
    if local:
        return local
    stored, _error = _keyring_key()
    return _validated_key(stored)


def set_key(key):
    """Replace the local clipboard key and persist it in the keychain or a 0600 file."""
    global _fernet, _tried, _last_status
    from cryptography.fernet import Fernet
    key = key.encode("ascii") if isinstance(key, str) else key
    cipher_value = Fernet(key)
    encoded = key.decode("ascii")
    stored = False
    keyring_error = None
    try:
        import keyring
        previous = keyring.get_password(SERVICE, ACCOUNT)
        set_password(
            keyring, SERVICE, ACCOUNT, encoded,
            operation="clipboard_key.replace")
        stored = keyring.get_password(SERVICE, ACCOUNT) == encoded
        if not stored and previous and previous != encoded:
            raise RuntimeError("The clipboard key could not be updated in the system keychain.")
    except RuntimeError:
        raise
    except Exception as exc:
        keyring_error = exc
    if stored:
        # Avoid a stale fallback shadowing the freshly restored key.
        try:
            os.remove(os.path.join(DATA_DIR, ".datakey"))
        except FileNotFoundError:
            pass
    if not stored:
        if keyring_error is None:
            try:
                import keyring
                previous = keyring.get_password(SERVICE, ACCOUNT)
                if previous and previous != encoded:
                    raise RuntimeError(
                        "The clipboard key could not be updated in the system keychain.")
            except RuntimeError:
                raise
            except Exception:
                pass
        path = os.path.join(DATA_DIR, ".datakey")
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(key)
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    _fernet = cipher_value
    _tried = True
    _last_status = None


def clear_key():
    """Remove a key when restoring an intentionally unencrypted legacy store."""
    global _fernet, _tried, _last_status
    try:
        import keyring
        delete_password(
            keyring, SERVICE, ACCOUNT, operation="clipboard_key.clear")
    except Exception:
        pass
    try:
        os.remove(os.path.join(DATA_DIR, ".datakey"))
    except FileNotFoundError:
        pass
    _fernet = None
    _tried = True
    _last_status = None


def clear_sync_secret():
    """Remove the locally stored sync passphrase."""
    try:
        import keyring
        existing = keyring.get_password(SERVICE, SYNC_ACCOUNT)
        if existing:
            delete_password(
                keyring, SERVICE, SYNC_ACCOUNT, operation="sync_secret.clear")
            if keyring.get_password(SERVICE, SYNC_ACCOUNT):
                raise RuntimeError("The sync passphrase could not be removed from the keychain.")
    except RuntimeError:
        raise
    except Exception:
        pass
    try:
        os.remove(os.path.join(DATA_DIR, ".syncsecret"))
    except FileNotFoundError:
        pass


def set_sync_secret(secret):
    """Store the sync passphrase outside QSettings, preferably in the OS keychain."""
    if not isinstance(secret, str) or not secret:
        raise ValueError("A non-empty sync passphrase is required.")
    stored = False
    keyring_error = None
    try:
        import keyring
        previous = keyring.get_password(SERVICE, SYNC_ACCOUNT)
        set_password(
            keyring, SERVICE, SYNC_ACCOUNT, secret,
            operation="sync_secret.store")
        stored = keyring.get_password(SERVICE, SYNC_ACCOUNT) == secret
        if not stored and previous and previous != secret:
            raise RuntimeError("The sync passphrase could not be updated in the system keychain.")
        if stored:
            try:
                os.remove(os.path.join(DATA_DIR, ".syncsecret"))
            except FileNotFoundError:
                pass
    except RuntimeError:
        raise
    except Exception as exc:
        keyring_error = exc
    if not stored:
        if keyring_error is None:
            try:
                import keyring
                previous = keyring.get_password(SERVICE, SYNC_ACCOUNT)
                if previous and previous != secret:
                    raise RuntimeError(
                        "The sync passphrase could not be updated in the system keychain.")
            except RuntimeError:
                raise
            except Exception:
                pass
        local_cipher = cipher()
        if local_cipher is None:
            raise RuntimeError(
                "No secure credential service or local encryption key is available; "
                "the sync passphrase was not saved.")
        path = os.path.join(DATA_DIR, ".syncsecret")
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = path + ".tmp"
        encoded = SYNC_MAGIC + local_cipher.encrypt(secret.encode("utf-8")).decode("ascii")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(encoded)
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def get_sync_secret():
    """Read the sync passphrase from the OS keychain or its protected fallback file."""
    try:
        import keyring
        secret = keyring.get_password(SERVICE, SYNC_ACCOUNT)
        if secret:
            return secret
    except Exception:
        pass
    try:
        with open(os.path.join(DATA_DIR, ".syncsecret"), "r", encoding="utf-8") as stream:
            value = stream.read()
        if value.startswith(SYNC_MAGIC):
            local_cipher = cipher()
            if local_cipher is None:
                return None
            return local_cipher.decrypt(value[len(SYNC_MAGIC):].encode("ascii")).decode("utf-8")
        # Older versions wrote this fallback in plain text. Read it for
        # compatibility and upgrade it immediately when local encryption works.
        try:
            local_cipher = cipher()
            if local_cipher is not None:
                migrated = SYNC_MAGIC + local_cipher.encrypt(
                    value.encode("utf-8")).decode("ascii")
                tmp = os.path.join(DATA_DIR, ".syncsecret.tmp")
                with open(tmp, "w", encoding="utf-8") as stream:
                    stream.write(migrated)
                os.replace(tmp, os.path.join(DATA_DIR, ".syncsecret"))
                try:
                    os.chmod(os.path.join(DATA_DIR, ".syncsecret"), 0o600)
                except OSError:
                    pass
        except OSError:
            pass
        return value
    except (OSError, ValueError):
        return None


def sync_secret_status():
    """Describe local sync-secret storage without reading or migrating it."""
    keyring_error = None
    try:
        import keyring
        if keyring.get_password(SERVICE, SYNC_ACCOUNT):
            return {
                "state": "available", "source": "keychain",
                "message": "Sync passphrase is in the macOS Keychain.",
            }
    except Exception as exc:
        keyring_error = exc
    path = os.path.join(DATA_DIR, ".syncsecret")
    try:
        with open(path, "r", encoding="utf-8") as stream:
            value = stream.read()
    except FileNotFoundError:
        if keyring_error is not None:
            return {
                "state": "unavailable", "source": None,
                "message": "The Keychain could not be read and no local sync-secret file exists.",
            }
        return {
            "state": "missing", "source": None,
            "message": ("No local sync passphrase is configured. Existing remote "
                        "ciphertext requires the original passphrase or a verified backup; "
                        "there is no separate sync recovery key."),
        }
    except OSError:
        return {
            "state": "unavailable", "source": "file",
            "message": "The local sync-secret file could not be read.",
        }
    if not value.startswith(SYNC_MAGIC):
        return {
            "state": "legacy", "source": "file",
            "message": "A legacy plaintext sync passphrase file needs migration.",
        }
    local_state = key_status()
    if local_state["state"] not in ("available",):
        return {
            "state": "unavailable", "source": "file",
            "message": ("The encrypted local sync-secret file cannot be unlocked "
                        "without the clipboard data key."),
        }
    key = current_key()
    if key is None:
        return {
            "state": "unavailable", "source": "file",
            "message": "The local clipboard key is unavailable for the encrypted sync-secret file.",
        }
    try:
        from cryptography.fernet import Fernet
        token = value[len(SYNC_MAGIC):].encode("ascii")
        _decode_token(token)
        Fernet(key).decrypt(token).decode("utf-8")
    except CorruptProtectedDataError as exc:
        return {
            "state": "damaged", "source": "file",
            "message": str(exc),
        }
    except InvalidToken:
        return {
            "state": "damaged", "source": "file",
            "message": "The local key does not match the encrypted sync-secret file, or it is damaged.",
        }
    except (ValueError, UnicodeError, binascii.Error):
        return {
            "state": "damaged", "source": "file",
            "message": "The local encrypted sync-secret file is damaged or its key does not match.",
        }
    return {
        "state": "available", "source": "file",
        "message": ("Sync passphrase is encrypted with the local clipboard key; "
                    "the key file fallback is weaker than Keychain storage."
                    if local_state["source"] == "file" else
                    "Sync passphrase is encrypted with the local clipboard key."),
    }


def derive_sync_key(secret):
    """Derive a deterministic Fernet key shared by devices with the same sync secret."""
    raw = hashlib.scrypt(secret.encode("utf-8"),
                         salt=b"Rama Browser clipboard sync v1",
                         n=2 ** 14, r=8, p=1, dklen=32)
    return base64.urlsafe_b64encode(raw)


def _decode_token(token):
    try:
        decoded = base64.b64decode(token, altchars=b"-_", validate=True)
    except (binascii.Error, ValueError, TypeError) as exc:
        raise CorruptProtectedDataError("The encrypted data has an invalid format.") from exc
    if (len(decoded) < 73 or decoded[0] != 0x80
            or (len(decoded) - 57) % 16):
        raise CorruptProtectedDataError("The encrypted data has an invalid format.")
    return decoded


def _require_cipher():
    f = cipher()
    if f is None:
        status = key_status()
        if status["state"] == "invalid":
            raise InvalidDataKeyError(status["message"])
        if status["state"] in ("missing", "unavailable"):
            raise MissingDataKeyError(status["message"])
        raise DataProtectionError("Clipboard encryption is unavailable.")
    return f


def encrypt_text(text):
    return MAGIC + _require_cipher().encrypt(
        text.encode("utf-8")).decode("ascii")


def decrypt_text(raw):
    """Returns plain JSON text; accepts legacy plain files too."""
    if not raw.startswith(MAGIC):
        return raw
    token = raw[len(MAGIC):].encode("ascii", "strict")
    _decode_token(token)
    try:
        return _require_cipher().decrypt(token).decode("utf-8")
    except (InvalidDataKeyError, MissingDataKeyError, CorruptProtectedDataError):
        raise
    except InvalidToken as exc:
        raise DataAuthenticationError(
            "The clipboard key does not match this data, or the data is damaged."
        ) from exc


def is_image_encrypted(raw):
    return raw.startswith(IMAGE_MAGIC)


def encrypt_image_bytes(data):
    """Encrypt an image blob once; validate already-encrypted input."""
    if is_image_encrypted(data):
        decrypt_image_bytes(data)
        return data
    return IMAGE_MAGIC + _require_cipher().encrypt(data)


def decrypt_image_bytes(raw, key=None):
    """Read encrypted clipboard images and legacy plaintext images."""
    if not is_image_encrypted(raw):
        return raw
    token = raw[len(IMAGE_MAGIC):]
    _decode_token(token)
    try:
        if key is None:
            f = _require_cipher()
        else:
            from cryptography.fernet import Fernet
            f = Fernet(key.encode("ascii") if isinstance(key, str) else key)
        return f.decrypt(token)
    except (InvalidDataKeyError, MissingDataKeyError, CorruptProtectedDataError):
        raise
    except InvalidToken as exc:
        raise DataAuthenticationError(
            "The clipboard key does not match this image, or the image is damaged."
        ) from exc


def reencrypt_image_bytes(raw, source_key, target_key):
    """Re-wrap an image blob during a clipboard restore without changing local data."""
    from cryptography.fernet import Fernet
    plain = decrypt_image_bytes(raw, key=source_key) if is_image_encrypted(raw) else raw
    return IMAGE_MAGIC + Fernet(target_key).encrypt(plain)


def is_encrypted(raw):
    return raw.startswith(MAGIC)
