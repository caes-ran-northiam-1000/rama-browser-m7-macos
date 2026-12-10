"""Rama-owned encrypted password storage for system-keychain outages."""
import json
import os
import tempfile

from cryptography.fernet import Fernet, InvalidToken

from . import config


class LocalCredentialVault:
    """Encrypted fallback that never reads or modifies the OS Keychain."""
    FILENAME = "passwords.local.enc"
    KEY_FILENAME = ".passwords.local.key"

    def __init__(self):
        self.path = os.path.join(config.DATA_DIR, self.FILENAME)
        self.key_path = os.path.join(config.DATA_DIR, self.KEY_FILENAME)

    def _key(self, create=False):
        try:
            with open(self.key_path, "rb") as stream:
                key = stream.read().strip()
        except FileNotFoundError:
            if not create:
                return None
            os.makedirs(config.DATA_DIR, exist_ok=True)
            key = Fernet.generate_key()
            try:
                fd = os.open(
                    self.key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                return self._key()
            with os.fdopen(fd, "wb") as stream:
                stream.write(key)
            try:
                os.chmod(self.key_path, 0o600)
            except OSError:
                pass
        Fernet(key)
        return key

    def load(self, create=False):
        if not os.path.isfile(self.path):
            if not create:
                return {}
            key = self._key(create=True)
            self._write({}, key)
            return {}

        key = self._key()
        if key is None:
            raise RuntimeError(
                "The local password-vault key is missing; existing credentials "
                "were preserved.")
        try:
            with open(self.path, "rb") as stream:
                plaintext = Fernet(key).decrypt(stream.read())
            records = json.loads(plaintext)
        except (OSError, InvalidToken, UnicodeDecodeError, ValueError) as exc:
            raise RuntimeError(
                "The local password vault could not be decrypted; its file was "
                "preserved.") from exc
        if not isinstance(records, dict):
            raise RuntimeError(
                "The local password vault has an invalid format; its file was "
                "preserved.")
        if any(
                not isinstance(account, str)
                or not isinstance(record, dict)
                or not isinstance(record.get("password"), str)
                for account, record in records.items()):
            raise RuntimeError(
                "The local password vault has invalid records; its file was "
                "preserved.")
        return records

    def _write(self, records, key=None):
        os.makedirs(config.DATA_DIR, exist_ok=True)
        key = key or self._key(create=True)
        encrypted = Fernet(key).encrypt(
            json.dumps(records, ensure_ascii=False).encode("utf-8"))
        fd, temporary = tempfile.mkstemp(
            prefix=".passwords-local-", dir=config.DATA_DIR)
        try:
            try:
                os.fchmod(fd, 0o600)
            except (AttributeError, OSError):
                pass
            with os.fdopen(fd, "wb") as stream:
                stream.write(encrypted)
            os.replace(temporary, self.path)
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)

    def put(self, account, record):
        records = self.load(create=True)
        records[account] = record
        self._write(records)

    def get(self, account):
        return self.load().get(account, {}).get("password")

    def remove(self, account):
        records = self.load()
        if account in records:
            del records[account]
            self._write(records)

    def clear(self):
        for path in (self.path, self.key_path):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
