"""Download manager (pause / resume / cancel, persisted history)."""
import os
import subprocess
import time

from PySide6.QtCore import QObject, QStandardPaths, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWebEngineCore import QWebEngineDownloadRequest
from PySide6.QtWidgets import QApplication, QFileDialog

from . import state
from .config import MAC
from .notify import notify, play_sound
from .stores import JsonStore
from .util import new_id, pref_bool, unique_path

DS = QWebEngineDownloadRequest.DownloadState

DOWNLOAD_TYPES = {
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".tif", ".tiff"},
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".rtf", ".md", ".odt", ".xls",
                  ".xlsx", ".ppt", ".pptx"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2"},
    "Audio": {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"},
    "Video": {".mp4", ".mov", ".avi", ".mkv", ".webm"},
    "Applications": {".dmg", ".pkg", ".exe", ".msi", ".app"},
}


def download_type(name):
    ext = os.path.splitext(name or "")[1].lower()
    return next((kind for kind, extensions in DOWNLOAD_TYPES.items()
                 if ext in extensions), "Other")


def matches_download(record, query="", kind="All", status="All"):
    """Whether a download record matches the panel's current filters."""
    query = (query or "").strip().casefold()
    if kind not in ("", "All") and download_type(record.get("name")) != kind:
        return False
    if status not in ("", "All") and record.get("state") != status:
        return False
    content = f"{record.get('name') or ''} {record.get('url') or ''}".casefold()
    return not query or query in content


class DownloadManager(QObject):
    changed = Signal()
    progress = Signal(str)
    completed = Signal(str)

    def __init__(self):
        super().__init__()
        self.store = JsonStore("downloads.json", [])
        if not isinstance(self.store.data, list):
            self.store.data = []
        self.live = {}
        self.rt = {}
        for r in self.store.data:
            if r["state"] in ("active", "paused"):
                r["state"] = "interrupted"

    def records(self):
        return self.store.data

    def get(self, rid):
        return next((r for r in self.store.data if r["id"] == rid), None)

    def active_count(self):
        return sum(1 for r in self.store.data if r["state"] in ("active", "paused"))

    def default_dir(self):
        d = state.S.value("dl_dir", "", type=str)
        return d or QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation)

    def handle(self, dl):
        name = dl.downloadFileName() or "download"
        if dl.isSavePageDownload():
            path = os.path.join(dl.downloadDirectory(), name)
        elif pref_bool("dl_ask", False):
            path, _ = QFileDialog.getSaveFileName(
                QApplication.activeWindow(), "Save Download",
                os.path.join(self.default_dir(), name))
            if not path:
                dl.cancel()
                return
        else:
            os.makedirs(self.default_dir(), exist_ok=True)
            path = unique_path(os.path.join(self.default_dir(), name))
        dl.setDownloadDirectory(os.path.dirname(path))
        dl.setDownloadFileName(os.path.basename(path))
        rid = new_id()
        self.store.data.insert(0, {
            "id": rid, "name": os.path.basename(path), "path": path,
            "url": dl.url().toString(), "state": "active", "received": 0,
            "total": max(0, dl.totalBytes()), "started": time.time(),
            "error": ""})
        self.live[rid] = dl
        self.rt[rid] = {"t": time.time(), "b": 0, "speed": 0.0}
        dl.receivedBytesChanged.connect(lambda r=rid: self._bytes(r))
        dl.totalBytesChanged.connect(lambda r=rid: self._bytes(r))
        dl.isPausedChanged.connect(lambda r=rid: self._paused(r))
        dl.stateChanged.connect(lambda s, r=rid: self._state(r, s))
        dl.accept()
        self.store.save(notify=False)
        self.changed.emit()

    def speed(self, rid):
        return self.rt.get(rid, {}).get("speed", 0.0)

    def _bytes(self, rid):
        dl, rec, rt = self.live.get(rid), self.get(rid), self.rt.get(rid)
        if not (dl and rec and rt):
            return
        rec["received"], rec["total"] = dl.receivedBytes(), max(0, dl.totalBytes())
        dt = time.time() - rt["t"]
        if dt >= 0.6:
            rt["speed"] = (rec["received"] - rt["b"]) / dt
            rt["t"], rt["b"] = time.time(), rec["received"]
        self.progress.emit(rid)

    def _paused(self, rid):
        dl, rec = self.live.get(rid), self.get(rid)
        if dl and rec and rec["state"] in ("active", "paused"):
            rec["state"] = "paused" if dl.isPaused() else "active"
            self.changed.emit()

    def _state(self, rid, st):
        dl, rec = self.live.get(rid), self.get(rid)
        if not (dl and rec):
            return
        if st == DS.DownloadCompleted:
            rec["state"] = "done"
            rec["received"] = rec["total"] = max(rec["total"], dl.receivedBytes())
            win = QApplication.activeWindow()
            if win is not None:
                QApplication.alert(win)
            if pref_bool("dl_sound", True):
                play_sound("Glass")
            notify("Download complete", rec["name"])
            self.completed.emit(rid)
        elif st == DS.DownloadCancelled:
            rec["state"] = "cancelled"
        elif st == DS.DownloadInterrupted:
            rec["state"] = "interrupted"
            rec["error"] = dl.interruptReasonString()
        else:
            return
        self.live.pop(rid, None)
        self.rt.pop(rid, None)
        self.store.save(notify=False)
        self.changed.emit()

    def pause(self, rid):
        if rid in self.live:
            self.live[rid].pause()

    def resume(self, rid):
        if rid in self.live:
            self.live[rid].resume()

    def cancel(self, rid):
        if rid in self.live:
            self.live[rid].cancel()

    def remove(self, rid):
        self.cancel(rid)
        self.store.data[:] = [r for r in self.store.data if r["id"] != rid]
        self.store.save(notify=False)
        self.changed.emit()

    def clear_finished(self, kind=None):
        """Remove finished history, optionally limited to a file-type group."""
        self.store.data[:] = [
            r for r in self.store.data
            if r["state"] in ("active", "paused")
            or (kind not in (None, "All") and download_type(r.get("name")) != kind)
        ]
        self.store.save(notify=False)
        self.changed.emit()

    def retry(self, rid, page):
        """Starts the download again from its original URL (old entry is replaced)."""
        rec = self.get(rid)
        if not rec or not rec.get("url") or page is None:
            return False
        url = rec["url"]
        self.cancel(rid)
        self.store.data[:] = [r for r in self.store.data if r["id"] != rid]
        self.store.save(notify=False)
        self.changed.emit()
        page.download(QUrl(url))
        return True

    def delete_file(self, rid):
        """Deletes the file on disk; the card stays so the entry can be retried."""
        rec = self.get(rid)
        if not rec:
            return False
        try:
            if os.path.exists(rec["path"]):
                os.remove(rec["path"])
        except OSError as e:
            rec["error"] = str(e)
            return False
        rec["state"] = "deleted"
        self.store.save(notify=False)
        self.changed.emit()
        return True

    def open_file(self, rid):
        rec = self.get(rid)
        if rec and os.path.exists(rec["path"]):
            QDesktopServices.openUrl(QUrl.fromLocalFile(rec["path"]))

    def reveal(self, rid):
        rec = self.get(rid)
        if not rec:
            return
        if MAC and os.path.exists(rec["path"]):
            subprocess.run(["open", "-R", rec["path"]])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(
                os.path.dirname(rec["path"])))
