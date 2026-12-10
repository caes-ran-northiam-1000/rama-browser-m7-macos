"""World-news headlines for the start page (RSS, fetched in the background)."""
import os
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET

from PySide6.QtCore import QObject, QTimer, Signal

from .config import DATA_DIR
from .repository import Repository

FEEDS = [
    ("BBC News", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("NPR", "https://feeds.npr.org/1004/rss.xml"),
    ("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml"),
]
CACHE = os.path.join(DATA_DIR, "news.json")


class NewsFeed(QObject):
    updated = Signal()

    def __init__(self):
        super().__init__()
        self.items = []
        try:
            self.items = Repository.read_json(CACHE, [])
        except Exception:
            pass
        self.timer = QTimer(self)
        self.timer.setInterval(15 * 60 * 1000)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        QTimer.singleShot(1500, self.refresh)

    def refresh(self):
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        for source, url in FEEDS:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "RamaBrowser/3"})
                with urllib.request.urlopen(req, timeout=8) as r:
                    root = ET.fromstring(r.read())
                out = []
                for it in root.iter("item"):
                    t = (it.findtext("title") or "").strip()
                    link = (it.findtext("link") or "").strip()
                    if t and link:
                        out.append({"title": t, "url": link, "source": source,
                                    "desc": (it.findtext("description") or "").strip()[:160]})
                    if len(out) >= 10:
                        break
                if out:
                    self.items = out
                    Repository.write_json(CACHE, out)
                    self.updated.emit()
                    return
            except Exception:
                continue
