"""Rama Sync engine (pure Python, no Qt).

Instead of copying browser profiles, every device keeps a small *change
tracker* (per record: content hash, last-modified time, tombstone flag and the
hash both sides last agreed on) and publishes its records as one JSON file per
device inside a shared folder:

    <provider folder>/RamaSync/devices/<device-id>.json

A device only ever writes its own file, so two machines never overwrite each
other. Each sync reads and decrypts the other devices' files, then three-way merges them:

* only one side changed a record since the last agreement -> that change wins
* both changed it -> the newer edit wins and the other version is kept as a
  "conflict copy" (notes / tasks), and the conflict is logged
* one side deleted, the other edited -> the edit wins (never lose data)
* deletions travel as tombstones

New sync documents are encrypted with the shared sync passphrase before they
reach the folder. Everything stays usable offline; an unreachable folder
simply means "try again later".
"""
import base64
import glob
import hashlib
import json
import os
import socket
import time
import uuid
import zlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

FORMAT = 1
SUBDIR = "RamaSync"
ALL_CATS = ("bookmarks", "notes", "tasks", "task_lists", "history",
            "clipboard", "workspaces")
DEFAULT_CATS = ("bookmarks", "notes", "tasks", "task_lists", "workspaces")
CONFLICT_COPY = ("notes", "tasks")
TOMBSTONE_TTL = 90 * 86400
MAX_LOG = 100


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def rec_hash(rec):
    return hashlib.sha1(canon(rec).encode()).hexdigest()


def key_of(cat, r):
    if cat == "bookmarks":
        return r.get("url")
    if cat == "history":
        return f"{r.get('url')}|{int(r.get('time', 0))}"
    if cat == "clipboard":
        return r.get("hash") or r.get("id")
    return r.get("id")


def encrypt_doc(doc, secret):
    """Encrypt a complete sync document before it is written to shared storage."""
    salt, nonce = os.urandom(16), os.urandom(12)
    key = hashlib.scrypt(secret.encode("utf-8"), salt=salt, n=2 ** 14, r=8,
                         p=1, dklen=32)
    device = doc["device"]
    aad = b"rama-sync-v1:" + device.encode("utf-8")
    ciphertext = AESGCM(key).encrypt(
        nonce, zlib.compress(canon(doc).encode("utf-8")), aad)
    return {"encrypted": 1, "device": device,
            "salt": base64.b64encode(salt).decode("ascii"),
            "nonce": base64.b64encode(nonce).decode("ascii"),
            "ciphertext": base64.b64encode(ciphertext).decode("ascii")}


def decrypt_doc(envelope, secret):
    """Decrypt a new sync envelope; allow legacy plaintext docs for migration."""
    if not envelope.get("encrypted"):
        return envelope
    if not secret:
        raise ValueError("A sync passphrase is required to read encrypted data.")
    try:
        salt = base64.b64decode(envelope["salt"], validate=True)
        nonce = base64.b64decode(envelope["nonce"], validate=True)
        ciphertext = base64.b64decode(envelope["ciphertext"], validate=True)
        key = hashlib.scrypt(secret.encode("utf-8"), salt=salt, n=2 ** 14,
                             r=8, p=1, dklen=32)
        device = envelope["device"]
        aad = b"rama-sync-v1:" + device.encode("utf-8")
        raw = AESGCM(key).decrypt(nonce, ciphertext, aad)
        doc = json.loads(zlib.decompress(raw))
    except InvalidTag as exc:
        raise ValueError(
            "The sync passphrase is incorrect (it may differ from the one used before), "
            "or the sync data is damaged. Use the original passphrase, or restore from a "
            "verified backup/recovery key.") from exc
    except (KeyError, TypeError, ValueError, zlib.error) as exc:
        if isinstance(exc, ValueError) and str(exc).startswith("The sync passphrase"):
            raise
        raise ValueError("The encrypted sync data is damaged.") from exc
    if not isinstance(doc, dict) or doc.get("device") != device:
        raise ValueError("The encrypted sync data has an invalid device identity.")
    return doc


def validate_doc(doc):
    """Reject ambiguous sync documents before any local category is merged."""
    if (not isinstance(doc, dict) or not doc.get("device") or
            not isinstance(doc.get("cats"), dict)):
        raise ValueError("A sync document is incomplete or invalid; local data was left unchanged.")
    for cat, records in doc["cats"].items():
        if not isinstance(records, dict):
            raise ValueError(
                f"A sync document has invalid {cat} data; local data was left unchanged.")
        for key, entry in records.items():
            if (not isinstance(entry, dict) or
                    ("rec" not in entry) or
                    not isinstance(entry.get("m"), (int, float)) or
                    (not entry.get("d") and not isinstance(entry.get("rec"), dict))):
                raise ValueError(
                    f"A sync document has invalid {cat} data; local data was left unchanged.")
    return doc


def default_accessors():
    """Live data accessors bound to Rama's stores (lazy so tests can inject)."""
    import json as _json
    from . import state
    from .config import MAX_HISTORY

    def store_acc(get_store, cap=None, sort_time=True):
        def get():
            store = get_store()
            return store.all_records

        def put(items):
            st = get_store()
            if sort_time:
                items = sorted(items, key=lambda r: -r.get("time", 0))
            st.replace_records(items[:cap] if cap else items)
        return get, put

    def lists_get():
        if state.TASK_LISTS is not None:
            return state.TASK_LISTS.all_records
        try:
            return _json.loads(state.S.value("task_lists", "[]", type=str)) or []
        except Exception:
            return []

    def lists_put(items):
        if state.TASK_LISTS is not None:
            state.TASK_LISTS.replace_records(items)
        else:
            state.S.setValue("task_lists", _json.dumps(items))
            state.S.sync()
        state.TASKS.save()                    # makes the Tasks panel redraw

    def notes_get():
        from .note_assets import export_notes
        return export_notes(state.NOTES.all_records)

    def notes_put(items):
        from .note_assets import import_notes
        state.NOTES.replace_records(import_notes(items))

    def clips_get():
        import copy
        from .vault import encrypt_image_bytes
        records = copy.deepcopy(state.CLIPS.store.all_records)
        for record in records:
            if record.get("type") == "image":
                if not record.get("is_deleted"):
                    from .repository import Repository
                    record["_content_b64"] = base64.b64encode(
                        encrypt_image_bytes(
                            Repository.read_bytes(record["path"]))).decode("ascii")
                record.pop("path", None)
        return records

    def clips_put(items):
        import copy
        from . import state as app_state
        from . import vault
        records = copy.deepcopy(items)
        os.makedirs(app_state.CLIPS.img_dir, exist_ok=True)
        existing = {r.get("hash"): r.get("path") for r in app_state.CLIPS.store.all_records
                    if r.get("type") == "image" and r.get("hash") and
                    os.path.isfile(r.get("path", ""))}
        for record in records:
            if record.get("type") == "image":
                if record.get("is_deleted"):
                    record.pop("_content_b64", None)
                    record["path"] = ""
                    continue
                prior = existing.get(record.get("hash"))
                if prior:
                    record["path"] = prior
                    record.pop("_content_b64", None)
                    continue
                try:
                    data = base64.b64decode(record.pop("_content_b64"), validate=True)
                except (KeyError, ValueError) as exc:
                    raise ValueError("A synchronized clipboard image is invalid.") from exc
                if vault.is_image_encrypted(data):
                    vault.decrypt_image_bytes(data)
                else:
                    data = vault.encrypt_image_bytes(data)
                path = os.path.join(app_state.CLIPS.img_dir, uuid.uuid4().hex + ".png")
                from .repository import Repository
                Repository.write_bytes(path, data)
                record["path"] = path
        app_state.CLIPS.store.replace_records(records)

    def workspaces_get():
        from . import workspaces
        for window in list(state.WINDOWS):
            if not window.private and not window._closing:
                workspaces.update_active(window)
        return state.WORKSPACES.all_records

    return {
        "bookmarks": store_acc(lambda: state.BOOKMARKS.store),
        "history": store_acc(lambda: state.HISTORY.store, MAX_HISTORY),
        "notes": (notes_get, notes_put),
        "tasks": store_acc(lambda: state.TASKS),
        "task_lists": (lists_get, lists_put),
        "clipboard": (clips_get, clips_put),
        "workspaces": (workspaces_get,
                       lambda items: state.WORKSPACES.replace_records(items)),
    }


class SyncEngine:
    def __init__(self, state_path, device_id, accessors=None, device_name=None):
        self.path = state_path
        self.acc = accessors or default_accessors()
        self.t = {"device": device_id, "cats": {}, "log": [], "last_sync": 0}
        try:
            with open(state_path, "r", encoding="utf-8") as f:
                self.t.update(json.load(f))
        except Exception:
            pass
        self.t["device"] = device_id
        self.name = device_name or socket.gethostname()

    # ------------------------------------------------------ persistence
    def save(self):
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.t, f)
            os.replace(tmp, self.path)
        except OSError:
            pass

    @property
    def log(self):
        return self.t["log"]

    def _note(self, cat, key, what):
        self.t["log"].insert(0, {"t": time.time(), "cat": cat, "key": str(key), "what": what})
        del self.t["log"][MAX_LOG:]

    # ------------------------------------------------------ snapshot
    def snapshot(self, cats):
        """Records + change metadata for this device; updates the tracker."""
        now = time.time()
        out = {}
        for cat in cats:
            get, _ = self.acc[cat]
            tr = self.t["cats"].setdefault(cat, {})
            live, deleted, snap = {}, {}, {}
            for r in get():
                k = key_of(cat, r)
                if k is not None:
                    (deleted if r.get("is_deleted") else live)[str(k)] = r
            for k, r in deleted.items():
                e = tr.get(k)
                if e is None:
                    tr[k] = e = {"h": "DEL", "m": now, "d": True, "b": None}
                elif not e["d"] or e["h"] != "DEL":
                    e.update(h="DEL", m=now, d=True)
                snap[k] = {"rec": None, "m": e["m"], "d": True,
                           "b": e.get("b")}
            for k, r in live.items():
                h = rec_hash(r)
                e = tr.get(k)
                if e is None:
                    tr[k] = e = {"h": h, "m": r.get("time") or now, "d": False, "b": None}
                elif e["d"] or e["h"] != h:        # edited (or re-created after delete)
                    e.update(h=h, m=now, d=False)
                snap[k] = {"rec": r, "m": e["m"], "d": False, "b": e.get("b")}
            for k, e in list(tr.items()):
                if k in live or k in deleted:
                    continue
                if not e["d"]:                      # deleted locally -> tombstone
                    e.update(d=True, m=now, h="DEL")
                elif now - e["m"] > TOMBSTONE_TTL:
                    del tr[k]
                    continue
                snap[k] = {"rec": None, "m": e["m"], "d": True, "b": e.get("b")}
            out[cat] = snap
        return out

    def device_doc(self, snap):
        return {"format": FORMAT, "device": self.t["device"], "name": self.name,
                "written": time.time(), "cats": snap}

    # ------------------------------------------------------ merge
    def merge(self, cats, snap, remote_docs, safety_snapshot=None):
        """Merges other devices' documents into the live data.

        ``safety_snapshot`` is called once (before anything local is changed or
        removed) so the pre-merge state can always be restored."""
        import copy
        original_tracker = copy.deepcopy(self.t)
        original_data = {
            cat: copy.deepcopy(self.acc[cat][0]())
            for cat in cats
        }
        try:
            return self._merge_impl(cats, snap, remote_docs, safety_snapshot)
        except Exception as exc:
            restore_errors = []
            for cat, records in original_data.items():
                try:
                    self.acc[cat][1](records)
                except Exception as restore_exc:
                    restore_errors.append(restore_exc)
            self.t = original_tracker
            self.save()
            if restore_errors:
                raise RuntimeError(
                    f"Sync failed ({exc}) and local data rollback also failed "
                    f"({restore_errors[0]}). Check the local data before retrying.") from exc
            raise

    def _merge_impl(self, cats, snap, remote_docs, safety_snapshot=None):
        """Apply a merge after ``merge`` has captured rollback state."""
        report = {"applied": {}, "conflicts": 0, "devices": len(remote_docs)}
        for cat in cats:
            best = {}                               # key -> newest remote entry
            for doc in remote_docs:
                if doc.get("format", 0) > FORMAT:
                    continue
                for k, e in doc.get("cats", {}).get(cat, {}).items():
                    cur = best.get(k)
                    if cur is None or (e["m"], doc["device"]) > (cur["m"], cur["dev"]):
                        best[k] = dict(e, dev=doc["device"])
            if not best:
                continue
            tr = self.t["cats"].setdefault(cat, {})
            local = snap.get(cat, {})
            result, newbase, extra = {}, {}, {}
            changed, destructive = 0, False
            for k in set(local) | set(best):
                l, r = local.get(k), best.get(k)
                if r is None:
                    result[k] = l
                    continue
                if l is None:                        # new from another device
                    result[k] = r
                    newbase[k] = "DEL" if r["d"] else rec_hash(r["rec"])
                    changed += 0 if r["d"] else 1
                    continue
                hl = "DEL" if l["d"] else rec_hash(l["rec"])
                hr = "DEL" if r["d"] else rec_hash(r["rec"])
                if hl == hr:                         # already identical
                    result[k] = l
                    newbase[k] = hl
                elif r.get("b") == hl:               # remote is a descendant of ours
                    result[k] = r
                    newbase[k] = hr
                    changed += 1
                    destructive = True
                elif tr.get(k, {}).get("b") == hr:   # ours is a descendant of remote
                    result[k] = l
                else:                                # concurrent edits: conflict
                    if l["d"] != r["d"]:             # edit beats delete
                        result[k] = r if l["d"] else l
                        if l["d"]:
                            newbase[k] = hr
                            changed += 1
                        self._note(cat, k, "edited on one device, deleted on another - kept the edit")
                        report["conflicts"] += 1
                        continue
                    win, lose = (l, r) if (l["m"], self.t["device"]) >= (r["m"], r["dev"]) else (r, l)
                    result[k] = win
                    if win is r:
                        newbase[k] = hr
                        changed += 1
                        destructive = True
                    if cat in CONFLICT_COPY and not lose["d"]:
                        cp = self._conflict_copy(cat, k, lose)
                        ck = str(key_of(cat, cp))
                        extra[ck] = cp               # same id on every device -> no duplicates
                        self._note(cat, k, "edited on two devices - older version kept as a conflict copy")
                        report["conflicts"] += 1
            extra = {k: v for k, v in extra.items()
                     if k not in result and k not in local}
            if not changed and not extra:
                for k, hb in newbase.items():
                    tr.setdefault(k, {"h": hb, "m": 0, "d": False, "b": None})["b"] = hb
                continue
            if destructive and safety_snapshot:
                safety_snapshot()
                safety_snapshot = None
            items = [e["rec"] for e in result.values() if e and not e["d"]] + list(extra.values())
            _, put = self.acc[cat]
            put(items)
            report["applied"][cat] = changed + len(extra)
            for k, e in result.items():
                if e is None:
                    continue
                h = "DEL" if e["d"] else rec_hash(e["rec"])
                ent = tr.setdefault(k, {"h": h, "m": e["m"], "d": e["d"], "b": None})
                if k in newbase:
                    ent.update(h=h, m=e["m"], d=e["d"], b=newbase[k])
            for ck, rec in extra.items():
                tr[ck] = {"h": rec_hash(rec), "m": rec.get("time", time.time()), "d": False, "b": None}
        self.t["last_sync"] = time.time()
        self.save()
        return report

    @staticmethod
    def _conflict_copy(cat, key, lose):
        """Create a stable UUIDv4-shaped ID so every device deduplicates the copy."""
        import copy
        c = copy.deepcopy(lose["rec"])
        digest = hashlib.sha256(
            (str(key) + rec_hash(lose["rec"])).encode()).digest()
        c["id"] = str(uuid.UUID(bytes=digest[:16], version=4))
        if cat == "notes":
            c["title"] = (c.get("title") or "Untitled") + " (conflict copy)"
        else:
            c["text"] = (c.get("text") or "") + " (conflict copy)"
        c["time"] = lose["m"]
        return c


# ---------------------------------------------------------------- providers
class FolderProvider:
    """A shared folder: local folder, external drive, network share, iCloud
    Drive or Google Drive (desktop sync folder) - they all look like a folder."""

    def __init__(self, pid, path, name="", kind="folder", enabled=True):
        self.id, self.path, self.kind, self.enabled = pid, path, kind, enabled
        self.name = name or os.path.basename(path.rstrip("/")) or path

    @property
    def root(self):
        return os.path.join(self.path, SUBDIR)

    def available(self):
        return os.path.isdir(self.path)

    def read_documents(self, own_device, secret=None):
        """Read and validate all device files before a merge can modify local data."""
        docs, own_doc, legacy = [], None, 0
        for p in glob.glob(os.path.join(self.root, "devices", "*.json")):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    envelope = json.load(f)
            except (OSError, ValueError) as exc:
                raise ValueError(
                    f"Could not read sync file {os.path.basename(p)}; "
                    "local data was left unchanged.") from exc
            if not isinstance(envelope, dict):
                raise ValueError(
                    f"Sync file {os.path.basename(p)} is invalid; local data was left unchanged.")
            if not envelope.get("encrypted"):
                legacy += 1
            d = validate_doc(decrypt_doc(envelope, secret))
            if d.get("device") != os.path.splitext(os.path.basename(p))[0]:
                raise ValueError(
                    f"Sync file {os.path.basename(p)} has an invalid device identity; "
                    "local data was left unchanged.")
            if d["device"] == own_device:
                own_doc = d
            else:
                docs.append(d)
        return docs, own_doc, legacy

    def read_remotes(self, own_device, secret=None):
        """Compatibility wrapper returning only the other devices' documents."""
        return self.read_documents(own_device, secret)[0]

    def has_encrypted_documents(self):
        """Conservatively detect encrypted history before accepting a new secret."""
        if not self.available():
            raise ValueError(
                f"{self.name} is offline; reconnect it before changing the sync passphrase.")
        for path in glob.glob(os.path.join(self.root, "devices", "*.json")):
            try:
                with open(path, "r", encoding="utf-8") as stream:
                    envelope = json.load(stream)
            except (OSError, ValueError) as exc:
                raise ValueError(
                    f"Could not verify sync history in {self.name}; keep the current passphrase "
                    "and try again when the folder is readable.") from exc
            if not isinstance(envelope, dict):
                raise ValueError(
                    f"Could not verify sync history in {self.name}; keep the current passphrase.")
            if envelope.get("encrypted"):
                return True
        return False

    def write_own(self, doc, secret=None, preserve_categories=(), prior_doc=None,
                  prior_doc_checked=False):
        if not secret:
            raise ValueError("Set a sync passphrase before writing sync data.")
        d = os.path.join(self.root, "devices")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, doc["device"] + ".json")
        previous = prior_doc
        if preserve_categories and not prior_doc_checked and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as stream:
                previous = validate_doc(decrypt_doc(json.load(stream), secret))
        if previous:
            doc = dict(doc)
            doc["cats"] = dict(doc.get("cats", {}))
            for cat in preserve_categories:
                if cat not in doc["cats"] and cat in previous.get("cats", {}):
                    doc["cats"][cat] = previous["cats"][cat]
            if "clipboard" in preserve_categories and "clipboard_key" not in doc:
                if "clipboard_key" in previous:
                    doc["clipboard_key"] = previous["clipboard_key"]
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(encrypt_doc(doc, secret), f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def to_dict(self):
        return {"id": self.id, "path": self.path, "name": self.name,
                "kind": self.kind, "enabled": self.enabled}


def detect_icloud():
    p = os.path.expanduser("~/Library/Mobile Documents/com~apple~CloudDocs")
    return p if os.path.isdir(p) else None


def detect_gdrive():
    for pat in ("~/Library/CloudStorage/GoogleDrive-*/My Drive",
                "~/Library/CloudStorage/GoogleDrive-*", "~/Google Drive/My Drive",
                "~/Google Drive", "G:/My Drive"):
        hits = glob.glob(os.path.expanduser(pat))
        if hits:
            return hits[0]
    return None
