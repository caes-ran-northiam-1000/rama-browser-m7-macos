"""Rama Backup & Restore: encrypted, versioned ``.ramabackup`` files.

File layout
-----------
    MAGIC | u32 header_len | header (JSON) | AES-256-GCM ciphertext

* A random 256-bit data key (DEK) encrypts the payload (AES-256-GCM, the
  header is authenticated as AAD).
* The DEK is wrapped twice, each time with a key derived by Argon2id: once from
  the user's passphrase and once from a randomly generated recovery key.
* Passwords are never stored in plain text: the optional password vault is a
  separate AES-256-GCM blob under its own Argon2id-derived key.
* Biometric credentials / passkeys, caches, locks, temp files and machine
  specific settings are never exported.

Restore validates and decrypts into a temporary staging directory, checks
compatibility and integrity, snapshots the current data, applies, verifies and
rolls back automatically if anything fails.
"""
import base64
import copy
import hashlib
import json
import math
import os
import secrets
import shutil
import struct
import tempfile
import time
import zlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from . import state
from .config import DATA_DIR, VERSION
from .repository import Repository

MAGIC = b"RAMABACKUP\x01"
FORMAT_VERSION = 1
EXTENSION = ".ramabackup"
MAX_BACKUP_BYTES = 512 * 1024 * 1024
MAX_HEADER_BYTES = 1024 * 1024
MAX_PAYLOAD_BYTES = 512 * 1024 * 1024
KDF = {"name": "argon2id", "iterations": 3, "lanes": 4, "memory_cost": 65536}

CATEGORIES = {
    "bookmarks": "Bookmarks",
    "history": "History",
    "notes": "Notes",
    "tasks": "Tasks",
    "clipboard": "Clipboard history (encrypted)",
    "reading_lists": "Reading lists",
    "settings": "Settings",
    "downloads": "Download metadata",
    "workspaces": "Workspaces",
    "passwords": "Passwords (encrypted separately)",
    "cookies": "Cookies & active sessions",
}
SENSITIVE = ("passwords", "cookies", "clipboard")
SUPPORTED = ("bookmarks", "history", "notes", "tasks", "reading_lists",
             "settings", "downloads", "workspaces", "passwords",
             "clipboard")  # cookies: not exportable yet
DEFAULT_ON = ("bookmarks", "history", "notes", "tasks", "reading_lists",
              "settings", "workspaces")

# QSettings keys that must never leave the machine
SETTINGS_EXCLUDE = (
    "pw_index", "pw_index_local", "session", "dl_dir", "geometry", "window",
    "passkey", "biometric", "touch", "lock", "cache", "tmp", "temp",
    "machine", "device", "sync_", "backup_", "onboarding", "migration",
    "last_", "task_lists",
)

FILES = {"bookmarks": "bookmarks.json", "history": "history.json", "notes": "notes.json",
         "tasks": "tasks.json", "reading_lists": "reading_lists.json",
         "downloads": "downloads.json", "workspaces": "workspaces.json",
         "clipboard": "clipboard.json"}


class BackupError(Exception):
    pass


class WrongSecret(BackupError):
    pass


class RestoreError(BackupError):
    pass


class BackupCancelled(BackupError):
    pass


def _report_progress(progress, stage, current, total):
    if progress is not None and progress(stage, current, total) is False:
        raise BackupCancelled("The backup operation was cancelled.")


def _decode_b64(value, expected_length=None):
    if not isinstance(value, str):
        raise ValueError("Expected base64 text.")
    decoded = base64.b64decode(value.encode("ascii"), validate=True)
    if expected_length is not None and len(decoded) != expected_length:
        raise ValueError("Unexpected decoded length.")
    return decoded


def _decompress_limited(compressed, label):
    try:
        inflater = zlib.decompressobj()
        decoded = inflater.decompress(compressed, MAX_PAYLOAD_BYTES + 1)
        if len(decoded) > MAX_PAYLOAD_BYTES or inflater.unconsumed_tail:
            raise BackupError(f"{label} expands beyond the supported 512 MB limit.")
        decoded += inflater.flush(MAX_PAYLOAD_BYTES + 1 - len(decoded))
    except zlib.error as exc:
        raise BackupError(f"{label} compression data is invalid.") from exc
    if (len(decoded) > MAX_PAYLOAD_BYTES or not inflater.eof
            or inflater.unused_data):
        raise BackupError(f"{label} is incomplete or exceeds the supported limit.")
    return decoded


# ---------------------------------------------------------------- crypto
def _b64(b):
    return base64.b64encode(b).decode()


def _unb64(s):
    return base64.b64decode(s.encode())


def derive_key(secret, salt):
    """Argon2id -> 32-byte key."""
    return Argon2id(salt=salt, length=32, iterations=KDF["iterations"],
                    lanes=KDF["lanes"], memory_cost=KDF["memory_cost"]
                    ).derive(secret.encode("utf-8"))


def new_recovery_key():
    raw = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")   # 160 bits
    return "-".join(raw[i:i + 4] for i in range(0, len(raw), 4))


def _norm_recovery(text):
    return "".join(text.split()).replace("-", "").upper()


def _wrap(dek, secret):
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    ct = AESGCM(derive_key(secret, salt)).encrypt(nonce, dek, b"rama-dek")
    return {"salt": _b64(salt), "nonce": _b64(nonce), "wrapped": _b64(ct)}


def _unwrap(w, secret):
    try:
        return AESGCM(derive_key(secret, _unb64(w["salt"]))).decrypt(
            _unb64(w["nonce"]), _unb64(w["wrapped"]), b"rama-dek")
    except InvalidTag:
        raise WrongSecret("Wrong passphrase or recovery key.")


def seal_vault(passwords, vault_secret):
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    compressed = bytearray()
    for block in _iter_compressed_json_limited(passwords):
        compressed.extend(block)
        if len(compressed) + 16 > MAX_BACKUP_BYTES:
            raise BackupError("Password vault exceeds the supported size limit.")
    ct = AESGCM(derive_key(vault_secret, salt)).encrypt(
        nonce, bytes(compressed), b"rama-vault")
    return {"salt": _b64(salt), "nonce": _b64(nonce), "ct": _b64(ct)}


def open_vault(blob, vault_secret):
    try:
        raw = AESGCM(derive_key(vault_secret, _decode_b64(blob["salt"], 16))).decrypt(
            _decode_b64(blob["nonce"], 12), _decode_b64(blob["ct"]), b"rama-vault")
    except InvalidTag:
        raise WrongSecret("Wrong password-vault password.")
    except (KeyError, TypeError, ValueError, UnicodeError) as exc:
        raise BackupError("The password vault is incomplete or invalid.") from exc
    try:
        items = json.loads(
            _decompress_limited(raw, "The password vault"),
            object_pairs_hook=_unique_json_object)
    except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
        raise BackupError("The password vault contents are invalid.") from exc
    if (not isinstance(items, list) or any(
            not isinstance(item, dict)
            or not all(isinstance(item.get(key), str)
                       for key in ("origin", "user", "password"))
            for item in items)):
        raise BackupError("The password vault contents are invalid.")
    return items


def _json_byte_chunks(obj, sort_keys=False, default=None):
    encoder = json.JSONEncoder(
        sort_keys=sort_keys, separators=(",", ":"), default=default)
    for part in encoder.iterencode(obj):
        for offset in range(0, len(part), 256 * 1024):
            yield part[offset:offset + 256 * 1024].encode("utf-8")


def _serialized_size(obj):
    return sum(len(chunk) for chunk in _json_byte_chunks(obj, sort_keys=True,
                                                          default=str))


def _digest(obj):
    digest = hashlib.sha256()
    size = 0
    for chunk in _json_byte_chunks(obj, sort_keys=True, default=str):
        size += len(chunk)
        if size > MAX_PAYLOAD_BYTES:
            raise BackupError("Category contents exceed the supported 512 MB limit.")
        digest.update(chunk)
    return digest.hexdigest()


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON field: {key}")
        result[key] = value
    return result


def _iter_compressed_json_limited(value, progress=None):
    encoder = json.JSONEncoder(separators=(",", ":"))
    compressor = zlib.compressobj()
    plain_size = 0
    last_reported = 0
    compressed_size = 0
    for part in encoder.iterencode(value):
        for offset in range(0, len(part), 256 * 1024):
            encoded = part[offset:offset + 256 * 1024].encode("utf-8")
            plain_size += len(encoded)
            if plain_size > MAX_PAYLOAD_BYTES:
                raise BackupError("Backup contents exceed the supported 512 MB limit.")
            compressed = compressor.compress(encoded)
            compressed_size += len(compressed)
            if compressed_size > MAX_BACKUP_BYTES:
                raise BackupError("Backup contents exceed the supported 512 MB limit.")
            if compressed:
                yield compressed
            if plain_size - last_reported >= 1024 * 1024:
                _report_progress(progress, "Compressing backup contents",
                                 plain_size, MAX_PAYLOAD_BYTES)
                last_reported = plain_size
    tail = compressor.flush()
    compressed_size += len(tail)
    if compressed_size > MAX_BACKUP_BYTES:
        raise BackupError("Backup contents exceed the supported 512 MB limit.")
    if tail:
        yield tail
    _report_progress(progress, "Compressing backup contents",
                     plain_size, max(plain_size, 1))


def _read_header_stream(stream, size):
    if size > MAX_BACKUP_BYTES:
        raise BackupError("This backup exceeds the supported 512 MB size limit.")
    prefix = stream.read(len(MAGIC) + 4)
    if len(prefix) != len(MAGIC) + 4:
        raise BackupError("Corrupted backup header.")
    if prefix[:len(MAGIC)] != MAGIC:
        raise BackupError("This is not a Rama backup file.")
    (header_size,) = struct.unpack(">I", prefix[len(MAGIC):])
    if header_size > MAX_HEADER_BYTES:
        raise BackupError("Corrupted backup header.")
    raw = prefix + stream.read(header_size)
    if len(raw) != len(prefix) + header_size:
        raise BackupError("Corrupted backup header.")
    header, aad_end = _parse_header(raw)
    return header, raw, aad_end


def _decrypt_stream(stream, file_size, aad_end, dek, nonce, aad, progress=None):
    encrypted_size = file_size - aad_end
    if encrypted_size < 16:
        raise BackupError("The backup payload is incomplete.")
    ciphertext_size = encrypted_size - 16
    stream.seek(file_size - 16)
    tag = stream.read(16)
    if len(tag) != 16:
        raise BackupError("The backup payload is incomplete.")
    decryptor = Cipher(
        algorithms.AES(dek), modes.GCM(nonce, tag)
    ).decryptor()
    decryptor.authenticate_additional_data(aad)
    inflater = zlib.decompressobj()
    decoded = bytearray()

    def inflate(compressed):
        if not compressed:
            return
        plain = inflater.decompress(
            compressed, MAX_PAYLOAD_BYTES + 1 - len(decoded))
        decoded.extend(plain)
        if len(decoded) > MAX_PAYLOAD_BYTES or inflater.unconsumed_tail:
            raise BackupError(
                "The backup payload expands beyond the supported 512 MB limit.")

    stream.seek(aad_end)
    remaining = ciphertext_size
    read_total = 0
    while remaining:
        chunk = stream.read(min(1024 * 1024, remaining))
        if not chunk:
            raise BackupError("The backup payload is incomplete.")
        remaining -= len(chunk)
        read_total += len(chunk)
        inflate(decryptor.update(chunk))
        _report_progress(progress, "Reading and unlocking backup",
                         read_total, max(ciphertext_size, 1))
    if stream.read(16) != tag or stream.read(1):
        raise BackupError("The backup changed while it was being read.")
    try:
        inflate(decryptor.finalize())
    except InvalidTag as exc:
        raise BackupError("The backup is damaged or has been modified.") from exc
    tail = inflater.flush(MAX_PAYLOAD_BYTES + 1 - len(decoded))
    decoded.extend(tail)
    if (len(decoded) > MAX_PAYLOAD_BYTES or not inflater.eof
            or inflater.unused_data or inflater.unconsumed_tail):
        raise BackupError("The backup payload is incomplete or exceeds the supported limit.")
    return bytes(decoded)


def validate_header(header):
    """Reject malformed metadata before trusting it to describe a backup."""
    required = {
        "format", "app", "app_version", "created", "categories", "counts",
        "kdf", "cipher", "payload_nonce", "wraps",
    }
    if not isinstance(header, dict) or set(header) != required:
        raise BackupError("The backup header is incomplete or contains unknown fields.")
    if type(header["format"]) is not int:
        raise BackupError("The backup header has an invalid format version.")
    if header["format"] > FORMAT_VERSION:
        raise BackupError("This backup was made by a newer version of Rama. "
                          "Please update Rama to restore it.")
    created = header["created"]
    try:
        created_is_finite = (not isinstance(created, bool)
                             and isinstance(created, (int, float))
                             and math.isfinite(float(created)))
    except (OverflowError, ValueError):
        created_is_finite = False
    if (header["format"] != FORMAT_VERSION or header["app"] != "Rama Browser"
            or not isinstance(header["app_version"], str)
            or not created_is_finite):
        raise BackupError("The backup header has an invalid version or identity.")
    categories = header["categories"]
    if (not isinstance(categories, list) or not categories
            or any(not isinstance(category, str) or category not in SUPPORTED
                   for category in categories)
            or len(set(categories)) != len(categories)):
        raise BackupError("The backup header has invalid category names.")
    counts = header["counts"]
    if (not isinstance(counts, dict) or set(counts) != set(categories)
            or any(type(count) is not int or count < 0
                   for count in counts.values())):
        raise BackupError("The backup header has invalid category counts.")
    if header["kdf"] != KDF or header["cipher"] != "aes-256-gcm":
        raise BackupError("The backup uses unsupported encryption settings.")
    wraps = header["wraps"]
    if not isinstance(wraps, dict) or set(wraps) != {"passphrase", "recovery"}:
        raise BackupError("The backup encryption keys are incomplete.")
    try:
        _decode_b64(header["payload_nonce"], 12)
        for wrapped in wraps.values():
            if not isinstance(wrapped, dict) or set(wrapped) != {
                    "salt", "nonce", "wrapped"}:
                raise ValueError("Invalid wrapped key.")
            _decode_b64(wrapped["salt"], 16)
            _decode_b64(wrapped["nonce"], 12)
            _decode_b64(wrapped["wrapped"], 48)
    except (ValueError, UnicodeError) as exc:
        raise BackupError("The backup encryption metadata is malformed.") from exc


# ------------------------------------------------------- collecting data
def _read_file(name):
    try:
        with open(os.path.join(DATA_DIR, name), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _settings_dump():
    S, out = state.S, {}
    if S is None:
        return out
    for k in S.allKeys():
        if any(x in k.lower() for x in SETTINGS_EXCLUDE):
            continue
        v = S.value(k)
        if isinstance(v, (str, int, float, bool)) or v is None:
            out[k] = v
    return out


def _task_lists():
    if state.TASK_LISTS is not None:
        return state.TASK_LISTS.all_records
    try:
        return json.loads(state.S.value("task_lists", "[]", type=str)) or []
    except Exception:
        return []


def collect(category, update_active_workspaces=True):
    """Current data of one category (live stores first, files as a fallback)."""
    if category == "bookmarks":
        return copy.deepcopy(state.BOOKMARKS.store.all_records) if state.BOOKMARKS else (_read_file("bookmarks.json") or [])
    if category == "history":
        return copy.deepcopy(state.HISTORY.store.all_records) if state.HISTORY else (_read_file("history.json") or [])
    if category == "notes":
        notes = copy.deepcopy(state.NOTES.all_records) if state.NOTES else (_read_file("notes.json") or [])
        from .note_assets import export_notes
        return export_notes(notes)
    if category == "clipboard":
        from .vault import current_key, encrypt_image_bytes
        records = copy.deepcopy(state.CLIPS.store.all_records) if state.CLIPS else []
        for record in records:
            if record.get("type") == "image":
                if not record.get("is_deleted"):
                    record["_content_b64"] = _b64(
                        encrypt_image_bytes(Repository.read_bytes(record["path"])))
                record.pop("path", None)
        key = current_key()
        return {"items": records, "key": key.decode("ascii") if key else None}
    if category == "tasks":
        tasks = copy.deepcopy(state.TASKS.all_records) if state.TASKS else (_read_file("tasks.json") or [])
        return {"tasks": tasks, "lists": _task_lists()}
    if category == "reading_lists":
        return _read_file("reading_lists.json") or []
    if category == "workspaces":
        from . import workspaces
        if update_active_workspaces:
            for window in list(state.WINDOWS):
                if not window.private and not window._closing:
                    workspaces.update_active(window)
        return (copy.deepcopy(state.WORKSPACES.all_records)
                if state.WORKSPACES else (_read_file("workspaces.json") or []))
    if category == "downloads":
        recs = copy.deepcopy(state.DOWNLOADS.records()) if state.DOWNLOADS else (_read_file("downloads.json") or [])
        for r in recs:                       # machine-specific paths stay behind
            r.pop("path", None)
        return recs
    if category == "settings":
        return _settings_dump()
    return None


def collect_passwords(parent=None):
    """[(origin, user, password)] read from the active secure store (needs auth)."""
    P = state.PASSWORDS
    if P is None or not P.available:
        raise BackupError("No usable password credential store is available.")
    out = []
    for r in P.rows():
        profile_id = r.get("profile_id", "default")
        pw = P.get(r["origin"], r["user"], profile_id)
        if pw is not None:
            out.append({"origin": r["origin"], "user": r["user"],
                        "profile_id": profile_id, "password": pw})
    return out


# ------------------------------------------------------------ create
def create_backup(path, categories, passphrase, vault_password=None, passwords=None,
                  progress=None):
    """Writes an encrypted backup. Returns the one-time recovery key."""
    if len(passphrase) < 8:
        raise BackupError("Use a passphrase with at least 8 characters.")
    cats = list(dict.fromkeys(c for c in categories if c in SUPPORTED))
    if not cats:
        raise BackupError("Choose at least one category.")
    flush = getattr(state, "STORES", [])
    for s in flush:
        s.flush()
    body, counts = {}, {}
    for index, c in enumerate(cats, 1):
        _report_progress(progress, f"Collecting {CATEGORIES[c]}",
                         index - 1, len(cats))
        if c == "passwords":
            continue
        data = collect(c)
        body[c] = {"data": data, "sha256": _digest(data)}
        counts[c] = (len(data["tasks"]) if c == "tasks" else
                     len(data["items"]) if c == "clipboard" else len(data))
    vault = None
    if "passwords" in cats:
        if not vault_password or len(vault_password) < 8:
            raise BackupError("Passwords need their own vault password (8+ characters).")
        vault = seal_vault(passwords if passwords is not None else collect_passwords(),
                           vault_password)
        counts["passwords"] = len(passwords) if passwords is not None else len(state.PASSWORDS.rows())
    dek = secrets.token_bytes(32)
    recovery = new_recovery_key()
    payload_nonce = secrets.token_bytes(12)
    header = {
        "format": FORMAT_VERSION, "app": "Rama Browser", "app_version": VERSION,
        "created": time.time(), "categories": cats, "counts": counts, "kdf": KDF,
        "cipher": "aes-256-gcm", "payload_nonce": _b64(payload_nonce),
        "wraps": {"passphrase": _wrap(dek, passphrase),
                  "recovery": _wrap(dek, _norm_recovery(recovery))},
    }
    hb = json.dumps(header, sort_keys=True).encode()
    aad = MAGIC + struct.pack(">I", len(hb)) + hb
    if len(aad) + 16 > MAX_BACKUP_BYTES:
        raise BackupError("Backup exceeds the supported 512 MB size limit.")
    encryptor = Cipher(
        algorithms.AES(dek), modes.GCM(payload_nonce)
    ).encryptor()
    encryptor.authenticate_additional_data(aad)
    directory = os.path.dirname(os.path.abspath(path))
    descriptor, tmp = tempfile.mkstemp(prefix=".rama-backup-", suffix=".part",
                                       dir=directory)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(aad)
            written = len(aad)
            for compressed in _iter_compressed_json_limited(
                    {"categories": body, "vault": vault}, progress):
                block = encryptor.update(compressed)
                if written + len(block) + 16 > MAX_BACKUP_BYTES:
                    raise BackupError(
                        "Backup exceeds the supported 512 MB size limit.")
                stream.write(block)
                written += len(block)
                _report_progress(progress, "Writing encrypted backup", 0, 0)
            tail = encryptor.finalize()
            if written + len(tail) + len(encryptor.tag) > MAX_BACKUP_BYTES:
                raise BackupError("Backup exceeds the supported 512 MB size limit.")
            stream.write(tail)
            stream.write(encryptor.tag)
            _report_progress(progress, "Finishing encrypted backup", 1, 1)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)                 # never leaves a half-written backup
    except Exception:
        try:
            os.remove(tmp)
        except FileNotFoundError:
            pass
        raise
    state.S.setValue("last_backup_ts", time.time())
    state.S.sync()
    return recovery


# ------------------------------------------------------------ open
def _parse_header(raw):
    try:
        if raw[:len(MAGIC)] != MAGIC:
            raise BackupError("This is not a Rama backup file.")
        length = raw[len(MAGIC):len(MAGIC) + 4]
        if len(length) != 4:
            raise BackupError("Corrupted backup header.")
        (size,) = struct.unpack(">I", length)
        if size > MAX_HEADER_BYTES:
            raise BackupError("Corrupted backup header.")
        end = len(MAGIC) + 4 + size
        if end > len(raw):
            raise BackupError("Corrupted backup header.")
        header = json.loads(raw[len(MAGIC) + 4:end],
                            object_pairs_hook=_unique_json_object)
        validate_header(header)
        return header, end
    except OSError as exc:
        raise BackupError(f"Could not read backup: {exc}") from exc
    except (ValueError, struct.error, TypeError) as exc:
        if isinstance(exc, BackupError):
            raise
        raise BackupError("Corrupted backup header.") from exc


def read_header(path):
    try:
        with open(path, "rb") as stream:
            return _read_header_stream(
                stream, os.fstat(stream.fileno()).st_size)[0]
    except OSError as exc:
        raise BackupError(f"Could not read backup: {exc}") from exc


def decrypt_to_staging(path, secret, use_recovery=False, progress=None):
    """Decrypts into a private temp directory; returns (header, staging_dir, payload).

    The plaintext only ever exists in memory and in the 0700 staging directory,
    which the caller must remove with ``shutil.rmtree``."""
    try:
        with open(path, "rb") as stream:
            file_size = os.fstat(stream.fileno()).st_size
            header, raw_header, aad_end = _read_header_stream(stream, file_size)
            which = "recovery" if use_recovery else "passphrase"
            dek = _unwrap(
                header["wraps"][which],
                _norm_recovery(secret) if use_recovery else secret)
            plain = _decrypt_stream(
                stream, file_size, aad_end, dek,
                _decode_b64(header["payload_nonce"], 12),
                raw_header, progress)
    except BackupError:
        raise
    except OSError as exc:
        raise BackupError(f"Could not read backup: {exc}") from exc
    except (InvalidTag, KeyError, TypeError, ValueError, struct.error,
            zlib.error) as exc:
        if isinstance(exc, InvalidTag):
            raise BackupError("The backup is damaged or has been modified.") from exc
        raise BackupError("The backup header or payload is incomplete or invalid.") from exc
    try:
        payload = json.loads(plain, object_pairs_hook=_unique_json_object)
    except BackupError:
        raise
    except Exception as exc:
        raise BackupError("The backup contents could not be read.") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("categories"), dict):
        raise BackupError("The backup contents have an invalid structure.")
    # Validate categories and records before creating any staged files. Category
    # names used as paths must be from our fixed allowlist.
    problems = validate(payload, header, strict=True)
    if problems:
        raise BackupError("Backup failed validation:\n• " + "\n• ".join(problems))
    staging = tempfile.mkdtemp(prefix="rama-restore-")
    try:
        os.chmod(staging, 0o700)
        for index, category in enumerate(payload["categories"], 1):
            _report_progress(progress, "Preparing restore preview",
                             index - 1, len(payload["categories"]))
            if category not in SUPPORTED:
                raise BackupError(f"Unsupported backup category: {category}")
            entry = payload["categories"][category]
            with open(os.path.join(staging, category + ".json"), "w", encoding="utf-8") as f:
                json.dump(entry["data"], f)
        return header, staging, payload
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _valid_notes(data):
    if not isinstance(data, list):
        return False
    note_ids = set()
    for note in data:
        if not isinstance(note, dict) or "id" not in note or "html" not in note:
            return False
        if not isinstance(note["id"], str) or note["id"] in note_ids:
            return False
        note_ids.add(note["id"])
        attachments = note.get("attachments", [])
        if not isinstance(attachments, list):
            return False
        filenames = set()
        for attachment in attachments:
            if not isinstance(attachment, dict) or not isinstance(attachment.get("path"), str):
                return False
            try:
                from .note_assets import asset_path
                filename = os.path.basename(attachment["path"])
                asset_path(note["id"], filename)
            except (TypeError, ValueError):
                return False
            if filename in filenames:
                return False
            filenames.add(filename)
            if "_content_b64" in attachment:
                try:
                    base64.b64decode(attachment["_content_b64"], validate=True)
                except (TypeError, ValueError):
                    return False
    return True


def validate(payload, header, strict=False):
    """Compatibility + integrity checks. Returns a list of problems (empty = ok)."""
    problems = []
    if not isinstance(payload, dict) or not isinstance(payload.get("categories"), dict):
        return ["Backup: unexpected top-level structure."]
    if strict and set(payload) != {"categories", "vault"}:
        problems.append("Backup: unexpected top-level fields.")
    categories = payload["categories"]
    header_categories = header.get("categories", []) if isinstance(header, dict) else []
    if not isinstance(header_categories, list) or any(
            not isinstance(category, str) for category in header_categories):
        problems.append("Backup: header categories are invalid.")
        header_categories = []
    elif strict or header_categories:
        expected_body = set(header_categories) - {"passwords"}
        if expected_body != set(categories):
            problems.append("Backup: header and payload categories do not match.")
    vault = payload.get("vault")
    if not isinstance(vault, (dict, type(None))):
        problems.append("Password vault: unexpected structure.")
    elif "passwords" in header_categories and (not isinstance(vault, dict) or
            set(vault) != {"salt", "nonce", "ct"} or
            not all(isinstance(vault.get(key), str)
                    for key in ("salt", "nonce", "ct"))):
        problems.append("Password vault: encrypted data is missing or invalid.")
    elif "passwords" in header_categories:
        try:
            _decode_b64(vault["salt"], 16)
            _decode_b64(vault["nonce"], 12)
            if len(_decode_b64(vault["ct"])) < 16:
                raise ValueError("Ciphertext is too short.")
        except (ValueError, UnicodeError):
            problems.append("Password vault: encrypted data is malformed.")
    for c, entry in categories.items():
        if c not in SUPPORTED or c == "passwords":
            problems.append(f"Unknown or unsupported category “{c}”.")
            continue
        if not isinstance(entry, dict) or "data" not in entry \
                or "sha256" not in entry or strict and set(entry) != {"data", "sha256"}:
            problems.append(f"{CATEGORIES[c]}: unexpected structure.")
            continue
        data = entry.get("data")
        try:
            digest = _digest(data)
        except (TypeError, ValueError, RecursionError, BackupError):
            digest = None
        if digest != entry.get("sha256"):
            problems.append(f"{CATEGORIES[c]}: checksum mismatch.")
        if c == "settings" and not isinstance(data, dict):
            problems.append("Settings: unexpected structure.")
        elif c == "tasks":
            if not (isinstance(data, dict) and isinstance(data.get("tasks"), list)
                    and isinstance(data.get("lists", []), list)
                    and all(isinstance(row, dict) for row in data["tasks"])
                    and all(isinstance(row, dict) for row in data.get("lists", []))):
                problems.append("Tasks: unexpected structure.")
        elif c == "clipboard":
            if not (isinstance(data, dict) and isinstance(data.get("items"), list)
                    and (data.get("key") is None or isinstance(data.get("key"), str))):
                problems.append("Clipboard history: unexpected structure.")
            else:
                try:
                    if data.get("key") is not None:
                        from cryptography.fernet import Fernet
                        Fernet(data["key"].encode("ascii"))
                    for record in data["items"]:
                        if not isinstance(record, dict):
                            raise ValueError
                        if record.get("type") == "image":
                            base64.b64decode(record["_content_b64"].encode("ascii"),
                                             validate=True)
                except (KeyError, UnicodeError, TypeError, ValueError):
                    problems.append("Clipboard history: its key or image data is invalid.")
        elif c not in ("settings", "tasks") and not isinstance(data, list):
            problems.append(f"{CATEGORIES[c]}: unexpected structure.")
        elif c in ("bookmarks", "history", "notes", "reading_lists", "downloads", "workspaces") \
                and isinstance(data, list) and any(not isinstance(row, dict) for row in data):
            problems.append(f"{CATEGORIES[c]}: records must be objects.")
        elif c == "notes" and not _valid_notes(data):
            problems.append("Notes: records or attachment metadata are invalid.")
        elif c == "bookmarks" and isinstance(data, list) and any("url" not in r for r in data):
            problems.append("Bookmarks: records are missing required fields.")
        elif c == "workspaces" and any(
                not isinstance(record, dict)
                or not isinstance(record.get("id"), str)
                or not isinstance(record.get("name"), str)
                or not isinstance(record.get("profile_name"), str)
                or not isinstance(record.get("tabs"), list)
                or not isinstance(record.get("groups", {}), dict)
                or any(not isinstance(tab, dict)
                       or not isinstance(tab.get("url"), str)
                       for tab in record.get("tabs", []))
                for record in data):
            problems.append("Workspaces: records are missing required fields.")
    if isinstance(header, dict) and isinstance(header.get("counts"), dict):
        counts = header["counts"]
        for category in header_categories:
            if category == "passwords":
                continue
            entry = categories.get(category)
            if not isinstance(entry, dict):
                continue
            data = entry.get("data")
            count = (len(data.get("tasks", [])) if category == "tasks"
                     and isinstance(data, dict) else
                     len(data.get("items", [])) if category == "clipboard"
                     and isinstance(data, dict) else
                     len(data) if isinstance(data, (list, dict)) else None)
            if count is not None and counts.get(category) != count:
                problems.append(
                    f"{CATEGORIES[category]}: header count does not match contents.")
        if "passwords" not in header_categories and vault is not None:
            problems.append("Password vault: unexpected data without a password category.")
    return problems


def category_preview(payload, header):
    """Return category record counts and serialized data sizes without exposing data."""
    result = {}
    categories = payload.get("categories", {})
    counts = header.get("counts", {})
    for category in header.get("categories", []):
        if category == "passwords":
            vault = payload.get("vault")
            size = _serialized_size(vault) if vault is not None else 0
        else:
            entry = categories.get(category, {})
            data = entry.get("data") if isinstance(entry, dict) else None
            size = _serialized_size(data)
        result[category] = {
            "count": counts.get(category, 0),
            "size": size,
        }
    return result


# ------------------------------------------------------------ rollback
def snapshot_current(reason="restore"):
    """Copies every data file + settings next to the data so a failed restore
    (or merge) can be undone. Keeps the newest few."""
    for s in getattr(state, "STORES", []):
        s.flush()
    root = os.path.join(DATA_DIR, ".rollback")
    snap = os.path.join(root, time.strftime("%Y%m%d-%H%M%S") + "-" + reason)
    os.makedirs(snap, exist_ok=True)
    for name in FILES.values():
        src = os.path.join(DATA_DIR, name)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(snap, name))
    assets = os.path.join(DATA_DIR, "notes_assets")
    if os.path.isdir(assets):
        shutil.copytree(assets, os.path.join(snap, "notes_assets"), dirs_exist_ok=True)
    with open(os.path.join(snap, "_settings.json"), "w", encoding="utf-8") as f:
        json.dump({"all": {k: state.S.value(k) for k in state.S.allKeys()
                           if isinstance(state.S.value(k), (str, int, float, bool))},
                   "task_lists": _task_lists()}, f)
    olds = sorted(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)))
    for d in olds[:-5]:
        shutil.rmtree(os.path.join(root, d), ignore_errors=True)
    return snap


def _live_target(c):
    return {"bookmarks": getattr(state.BOOKMARKS, "store", None),
            "history": getattr(state.HISTORY, "store", None),
            "notes": state.NOTES, "tasks": state.TASKS,
            "downloads": getattr(state.DOWNLOADS, "store", None),
            "workspaces": state.WORKSPACES,
            "clipboard": getattr(state.CLIPS, "store", None)}.get(c)


def rollback(snap):
    """Puts the snapshot back (files, live stores and settings)."""
    for c, name in FILES.items():
        src = os.path.join(snap, name)
        dst = os.path.join(DATA_DIR, name)
        if os.path.exists(src):
            shutil.copy2(src, dst)
            st = _live_target(c)
            if st is not None:
                try:
                    with open(src, "r", encoding="utf-8") as f:
                        raw = f.read()
                    if c == "clipboard":
                        from .vault import decrypt_text
                        raw = decrypt_text(raw)
                    loaded = json.loads(raw)
                    if hasattr(st, "replace_records"):
                        st.replace_records(loaded)
                        st.flush()
                    else:
                        st.data = loaded
                        st.save()
                except Exception:
                    pass
    assets = os.path.join(DATA_DIR, "notes_assets")
    saved_assets = os.path.join(snap, "notes_assets")
    if os.path.isdir(assets):
        shutil.rmtree(assets)
    if os.path.isdir(saved_assets):
        shutil.copytree(saved_assets, assets)
    try:
        with open(os.path.join(snap, "_settings.json"), "r", encoding="utf-8") as f:
            saved = json.load(f)
        for k, v in saved["all"].items():
            state.S.setValue(k, v)
        if state.TASK_LISTS is not None:
            state.TASK_LISTS.replace_records(saved["task_lists"])
        state.S.sync()
    except Exception:
        pass


def _snapshot_notes_state():
    """Capture live note records and their exact on-disk representations."""
    from . import note_assets
    store = state.NOTES
    path = getattr(store, "path", os.path.join(DATA_DIR, FILES["notes"]))
    try:
        with open(path, "rb") as stream:
            raw = stream.read()
    except FileNotFoundError:
        raw = None
    return {
        "data": copy.deepcopy(getattr(store, "all_records", store.data))
        if store is not None else None,
        "path": path,
        "raw": raw,
        "assets": note_assets.snapshot_assets(),
    }


def _restore_notes_state(snapshot):
    """Restore note JSON and assets even if a later restore category failed."""
    from . import note_assets
    store = state.NOTES
    if store is not None:
        timer = getattr(store, "_timer", None)
        if timer is not None:
            timer.stop()
        _replace_store_records(store, copy.deepcopy(snapshot["data"]))
    path, raw = snapshot["path"], snapshot["raw"]
    if raw is None:
        if os.path.exists(path):
            os.remove(path)
    else:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        staged = path + ".rollback"
        with open(staged, "wb") as stream:
            stream.write(raw)
        os.replace(staged, path)
    note_assets.restore_assets(snapshot["assets"])
    if store is not None:
        mark = getattr(store, "mark_persisted", None)
        if mark:
            mark()
        store.changed.emit(None)


def _rollback_restore(snap, notes_snapshot):
    failure = None
    try:
        rollback(snap)
    except Exception as exc:
        failure = exc
    try:
        _restore_notes_state(notes_snapshot)
    except Exception as exc:
        failure = failure or exc
    return failure


def _records_for_store(store):
    return getattr(store, "all_records", store.data)


def _replace_store_records(store, records):
    replace = getattr(store, "replace_records", None)
    if replace:
        replace(records)
    else:
        store.data[:] = records
        store.save()


# ------------------------------------------------------------ restore
def _key_of(c, r):
    if c in ("bookmarks",):
        return r.get("url")
    if c == "history":
        return f"{r.get('url')}|{int(r.get('time', 0))}"
    if c == "clipboard":
        return r.get("hash") or r.get("id")
    return r.get("id")


def merge_list(c, local, incoming):
    """Adds records that are missing; for records on both sides the newer 'time'
    wins, and an equal/unknown time keeps the local one. Never deletes."""
    out = {_key_of(c, r): r for r in local}
    added = updated = 0
    for r in incoming:
        k = _key_of(c, r)
        if k is None:
            continue
        cur = out.get(k)
        if cur is None:
            out[k] = r
            added += 1
        elif c in ("notes", "bookmarks") and \
                r.get("time", 0) > cur.get("time", 0):
            out[k] = r
            updated += 1
        elif c == "workspaces" and \
                r.get("updated_at", "") > cur.get("updated_at", ""):
            out[k] = r
            updated += 1
    merged = list(out.values())
    if c in ("notes", "history", "bookmarks"):
        merged.sort(key=lambda r: -r.get("time", 0))
    elif c == "workspaces":
        merged.sort(key=lambda r: r.get("name", "").casefold())
    return merged, added, updated


def _apply_category(c, data, mode, stats):
    st = _live_target(c)
    if c == "settings":
        expected = {}
        for k, v in data.items():
            if any(x in k.lower() for x in SETTINGS_EXCLUDE):
                continue
            if mode == "merge" and state.S.contains(k):
                expected[k] = state.S.value(k)
                continue                      # keep this machine's existing choice
            state.S.setValue(k, v)
            expected[k] = v
        state.S.sync()
        if any(state.S.value(key) != value for key, value in expected.items()):
            raise RestoreError("Settings could not be verified after writing.")
        stats[c] = len(data)
        return
    if c == "tasks":
        local_lists = _task_lists()
        lists = data.get("lists", [])
        if mode == "replace":
            new_lists = lists
        else:
            ids = {x["id"] for x in local_lists}
            new_lists = local_lists + [x for x in lists if x.get("id") not in ids]
        if state.TASK_LISTS is not None:
            state.TASK_LISTS.replace_records(new_lists)
        else:
            state.S.setValue("task_lists", json.dumps(new_lists))
            state.S.sync()
        if state.TASK_LISTS is not None and \
                _records_for_store(state.TASK_LISTS) != new_lists:
            raise RestoreError("Task lists could not be verified after writing.")
        incoming = data.get("tasks", [])
        cur = st.all_records
        if mode == "replace":
            st.replace_records(incoming)
            stats[c] = len(incoming)
        else:
            merged, a, u = merge_list("tasks", cur, incoming)
            st.replace_records(merged)
            stats[c] = a
        return
    if c == "reading_lists":
        path = os.path.join(DATA_DIR, FILES[c])
        cur = _read_file(FILES[c]) or []
        out = data if mode == "replace" else merge_list(c, cur, data)[0]
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(out, f)
        os.replace(path + ".tmp", path)
        if _read_file(FILES[c]) != out:
            raise RestoreError("Reading lists could not be verified after writing.")
        stats[c] = len(data)
        return
    if c == "downloads":
        for r in data:
            r["path"] = os.path.join(state.DOWNLOADS.default_dir(), r.get("name", "file"))
            if r.get("state") in ("active", "paused"):
                r["state"] = "interrupted"
    if c == "notes":
        if st is None:
            raise RestoreError("Notes store is not available.")
        _apply_notes_category(data, mode, stats, st)
        return
    if c == "clipboard":
        if state.CLIPS is None:
            raise RestoreError("Clipboard history store is not available.")
        from . import vault
        backup_key = data.get("key")
        previous_key = vault.current_key()
        target_key = (previous_key if mode == "merge" and previous_key
                      else backup_key)
        if not target_key:
            from cryptography.fernet import Fernet
            target_key = Fernet.generate_key()
        if isinstance(target_key, str):
            target_key = target_key.encode("ascii")
        vault.set_key(target_key)
        incoming = copy.deepcopy(data.get("items", []))
        existing_images = {
            record.get("hash"): record.get("path")
            for record in state.CLIPS.store.all_records
            if record.get("type") == "image" and record.get("hash")
            and os.path.isfile(record.get("path", ""))
        }
        for record in incoming:
            if record.get("type") == "image":
                if record.get("is_deleted"):
                    record.pop("_content_b64", None)
                    record["path"] = ""
                    continue
                prior = (existing_images.get(record.get("hash"))
                         if mode == "merge" else None)
                if prior:
                    record.pop("_content_b64", None)
                    record["path"] = prior
                    prior_bytes = Repository.read_bytes(prior)
                    vault.decrypt_image_bytes(prior_bytes)
                    if not vault.is_image_encrypted(prior_bytes):
                        state.CLIPS._replace_with_encrypted_image(prior, prior_bytes)
                    continue
                try:
                    image = _unb64(record.pop("_content_b64"))
                except (KeyError, ValueError) as exc:
                    raise RestoreError("A clipboard image in the backup is invalid.") from exc
                try:
                    if vault.is_image_encrypted(image):
                        if not backup_key:
                            raise RestoreError(
                                "The backup image is encrypted but its key is missing.")
                        image = vault.reencrypt_image_bytes(
                            image, backup_key, target_key)
                    else:
                        image = vault.encrypt_image_bytes(image)
                except ValueError as exc:
                    raise RestoreError(
                        f"A clipboard image could not be authenticated: {exc}") from exc
                name = secrets.token_hex(12) + ".png"
                path = os.path.join(state.CLIPS.img_dir, name)
                Repository.write_bytes(path, image)
                record["path"] = path
        current = state.CLIPS.store.all_records
        if mode == "replace":
            state.CLIPS.store.replace_records(incoming)
            stats[c] = len(incoming)
        else:
            merged, added, _ = merge_list(c, current, incoming)
            state.CLIPS.store.replace_records(merged)
            stats[c] = added
        return
    if st is None:
        raise RestoreError(f"{CATEGORIES[c]} store is not available.")
    if mode == "replace":
        st.replace_records(data)
        stats[c] = len(data)
    else:
        merged, a, u = merge_list(c, st.all_records, data)
        st.replace_records(merged)
        stats[c] = a + u


def _apply_notes_category(data, mode, stats, store):
    """Commit note records and assets together, preserving losing merge conflicts."""
    from . import note_assets
    incoming, assets = note_assets.decode_notes(data)
    if mode == "replace":
        result = incoming
        chosen = {id(note) for note in incoming}
        stats["notes"] = len(incoming)
    else:
        result, added, updated = merge_list(
            "notes", _records_for_store(store), incoming)
        chosen = {id(note) for note in result if any(note is item for item in incoming)}
        stats["notes"] = added + updated

    writes = {}
    for note in incoming:
        if id(note) not in chosen or note.get("is_deleted"):
            continue
        note_id = note["id"]
        for attachment in note.get("attachments", []):
            filename = os.path.basename(attachment["path"])
            path = note_assets.asset_path(note_id, filename)
            if path in assets:
                writes[path] = assets[path]

    old_assets = note_assets.snapshot_assets()
    old_data = copy.deepcopy(_records_for_store(store))
    try:
        note_assets.write_assets(writes)
        _replace_store_records(store, result)
        store.flush()
        if not _verify("notes"):
            raise RestoreError("Notes could not be verified after writing.")
        note_assets.cleanup_assets(_records_for_store(store))
    except Exception:
        try:
            _replace_store_records(store, old_data)
            store.flush()
        finally:
            note_assets.restore_assets(old_assets)
        raise


def _verify(c):
    """Re-reads what was written; a mismatch triggers rollback."""
    st = _live_target(c)
    if st is None:
        return True
    st.flush()
    if hasattr(st, "verify"):
        return st.verify()
    with open(st.path, "r", encoding="utf-8") as f:
        raw = f.read()
    if c == "clipboard":
        from .vault import decrypt_text
        raw = decrypt_text(raw)
    expected = st.all_records if hasattr(st, "all_records") else st.data
    return json.loads(raw) == expected


def restore(path, secret, categories, use_recovery=False, mode="merge",
            vault_password=None, staged=None, progress=None):
    """Full restore pipeline. ``staged`` = (header, staging, payload) from
    ``decrypt_to_staging`` (so the UI can show contents first).
    Returns a dict of category -> records restored. Raises RestoreError after
    rolling back automatically."""
    header, staging, payload = staged or decrypt_to_staging(path, secret, use_recovery)
    snap = None
    try:
        if "format" in header:
            validate_header(header)
        problems = validate(payload, header, strict="format" in header)
        if problems:
            raise RestoreError("Backup failed validation:\n• " + "\n• ".join(problems))
        wanted = [c for c in categories if c in payload.get("categories", {}) or c == "passwords"]
        password_items = None
        if "passwords" in wanted and payload.get("vault"):
            password_items = open_vault(payload["vault"], vault_password or "")
            if "format" in header and \
                    header["counts"].get("passwords") != len(password_items):
                raise RestoreError(
                    "Password vault count does not match the backup preview.")
        _report_progress(progress, "Preparing safe restore", 0, max(1, len(wanted)))
        stats = {}
        snap = snapshot_current("restore")
        notes_snapshot = _snapshot_notes_state()
        old_clip_key = None
        if "clipboard" in wanted:
            from .vault import current_key
            old_clip_key = current_key()
        clip_key_changed = False
        try:
            apply_order = [c for c in wanted if c != "clipboard"]
            if "clipboard" in wanted:
                apply_order.append("clipboard")
            for index, c in enumerate(apply_order, 1):
                _report_progress(progress, f"Restoring {CATEGORIES[c]}",
                                 index - 1, max(1, len(apply_order)))
                if c == "passwords":
                    continue
                with open(os.path.join(staging, c + ".json"), "r", encoding="utf-8") as f:
                    data = json.load(f)
                if c == "clipboard":
                    clip_key_changed = True
                _apply_category(c, data, mode, stats)
                _report_progress(progress, f"Verifying {CATEGORIES[c]}",
                                 index, max(1, len(apply_order)))
            for c in wanted:
                if c in FILES and c != "reading_lists" and not _verify(c):
                    raise RestoreError(f"{CATEGORIES[c]} could not be verified after writing.")
            if "passwords" in wanted and password_items is not None:
                saved = 0
                skipped = 0
                for index, it in enumerate(password_items, 1):
                    _report_progress(progress, "Restoring saved passwords",
                                     index - 1, max(1, len(password_items)))
                    profile_id = it.get("profile_id", "default")
                    if profile_id != "default":
                        from .profiles import book
                        if not any(item["id"] == profile_id for item in book().items()):
                            profile_id = "default"
                    if not state.PASSWORDS.get(it["origin"], it["user"], profile_id):
                        if not state.PASSWORDS.save(
                                it["origin"], it["user"], it["password"], profile_id):
                            raise RestoreError(
                                "A saved password could not be written to the active credential store.")
                        if state.PASSWORDS.get(
                                it["origin"], it["user"], profile_id) != it["password"]:
                            raise RestoreError(
                                "A saved password could not be verified in the active credential store.")
                        saved += 1
                    else:
                        skipped += 1
                stats["passwords"] = saved
                if skipped:
                    stats["passwords_skipped"] = skipped
        except WrongSecret:
            if clip_key_changed:
                from . import vault
                vault.set_key(old_clip_key) if old_clip_key else vault.clear_key()
            rollback_error = _rollback_restore(snap, notes_snapshot)
            if rollback_error:
                raise RestoreError(
                    f"Restore failed; note rollback encountered an error: {rollback_error}")
            raise
        except Exception as e:
            if clip_key_changed:
                from . import vault
                vault.set_key(old_clip_key) if old_clip_key else vault.clear_key()
            rollback_error = _rollback_restore(snap, notes_snapshot)
            if rollback_error:
                raise RestoreError(
                    f"Restore failed and rollback encountered an error: {rollback_error}")
            if isinstance(e, BackupCancelled):
                raise
            if isinstance(e, RestoreError):
                raise
            raise RestoreError(f"Restore failed and your data was rolled back: {e}")
        return stats
    finally:
        shutil.rmtree(staging, ignore_errors=True)
