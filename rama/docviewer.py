"""Unified document viewer: PDF, RTF, TXT and Markdown share one toolbar,
one reading theme and one set of zoom / page controls."""
import html as _html
import os
import re

from PySide6.QtCore import QUrl, Qt
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel,
                               QStackedWidget, QTextBrowser,
                               QVBoxLayout)

from .combo import RamaCombo
from . import state
from .panels import Panel
from .repository import Repository
from .util import bind, pref_int, pref_str, short

DOC_EXTS = {".pdf", ".rtf", ".txt", ".md", ".markdown"}
THEMES = {   # name: (background, text, link)
    "Match browser": None,
    "Paper": ("#fbfbf8", "#1f1f1f", "#0a63c9"),
    "Sepia": ("#f4ecd8", "#433422", "#8a5a14"),
    "Night": ("#16161a", "#e4e4ea", "#6cb0ff"),
}
FONTS = {"Serif": "Georgia, 'Times New Roman', serif",
         "Sans": "'Helvetica Neue', Arial, sans-serif",
         "Mono": "Menlo, 'Courier New', monospace"}
WIDTHS = {"Narrow": 560, "Medium": 720, "Wide": 920}


def is_document(path):
    return os.path.splitext(path)[1].lower() in DOC_EXTS


# ---------------------------------------------------------------- RTF
def rtf_to_html(src):
    """Small RTF reader: paragraphs, bold/italic/underline, unicode, escapes."""
    out, stack = [], []
    st = {"b": False, "i": False, "u": False, "skip": False}
    i, n = 0, len(src)
    SKIP = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "header",
            "footer", "generator", "listtable", "listoverridetable", "themedata",
            "datastore", "latentstyles", "xmlnstbl", "rsidtbl"}
    open_tags = []

    def emit(text):
        if st["skip"] or not text:
            return
        t = _html.escape(text)
        if st["b"]:
            t = f"<b>{t}</b>"
        if st["i"]:
            t = f"<i>{t}</i>"
        if st["u"]:
            t = f"<u>{t}</u>"
        out.append(t)

    while i < n:
        c = src[i]
        if c == "{":
            stack.append(dict(st))
            i += 1
        elif c == "}":
            if stack:
                st = stack.pop()
            i += 1
        elif c == "\\":
            i += 1
            if i >= n:
                break
            d = src[i]
            if d in "\\{}":
                emit(d)
                i += 1
            elif d == "'":
                try:
                    emit(bytes([int(src[i + 1:i + 3], 16)]).decode("cp1252", "replace"))
                except ValueError:
                    pass
                i += 3
            elif d == "*":
                st["skip"] = True
                i += 1
            elif d in "~":
                emit("\u00a0")
                i += 1
            elif d == "-":
                i += 1
            elif d.isalpha():
                m = re.compile(r"([a-zA-Z]+)(-?\d+)? ?").match(src, i)
                word, arg = m.group(1), m.group(2)
                i = m.end()
                if word in SKIP:
                    st["skip"] = True
                elif word in ("par", "line"):
                    if not st["skip"]:
                        out.append("<br>" if word == "line" else "</p><p>")
                elif word == "tab":
                    emit("\u2003")
                elif word in ("b", "i"):
                    st[word] = arg != "0"
                elif word == "ul":
                    st["u"] = arg != "0"
                elif word == "ulnone":
                    st["u"] = False
                elif word == "u" and arg:
                    v = int(arg)
                    emit(chr(v + 65536 if v < 0 else v))
                    if i < n and src[i] == "?":
                        i += 1
                elif word in ("emdash",):
                    emit("—")
                elif word in ("endash",):
                    emit("–")
                elif word in ("lquote", "rquote"):
                    emit("’")
                elif word in ("ldblquote", "rdblquote"):
                    emit("”")
                elif word == "bullet":
                    emit("•")
            else:
                i += 1
        elif c in "\r\n":
            i += 1
        else:
            j = i
            while j < n and src[j] not in "\\{}\r\n":
                j += 1
            emit(src[i:j])
            i = j
    body = "".join(out)
    body = re.sub(r"<p>\s*</p>", "<p>&nbsp;</p>", "<p>" + body + "</p>")
    return body


# ---------------------------------------------------------------- viewer
class DocumentViewer(Panel):
    title = "Documents"
    show_head = False

    def __init__(self, window):
        super().__init__(window)
        self.path = ""
        self.kind = ""
        self.raw = ""
        self.pdf = None
        self.pdf_doc = None
        self._pdf_zoom = 1.0

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.name = QLabel("Documents")
        self.name.setObjectName("panelTitle")
        bar.addWidget(self.name, 1)
        bar.addWidget(mini_btn("Open…", self.choose))
        self.root.addLayout(bar)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.theme = RamaCombo()
        self.theme.addItems(list(THEMES))
        self.theme.setCurrentText(pref_str("doc_theme", "Match browser"))
        self.theme.currentTextChanged.connect(self._pref_changed)
        self.font = RamaCombo()
        self.font.addItems(list(FONTS))
        self.font.setCurrentText(pref_str("doc_font", "Serif"))
        self.font.currentTextChanged.connect(self._pref_changed)
        self.width = RamaCombo()
        self.width.addItems(list(WIDTHS))
        self.width.setCurrentText(pref_str("doc_width", "Medium"))
        self.width.currentTextChanged.connect(self._pref_changed)
        for lab, w in (("Theme", self.theme), ("Font", self.font), ("Width", self.width)):
            l = QLabel(lab)
            l.setObjectName("meta")
            tools.addWidget(l)
            tools.addWidget(w)
        tools.addStretch(1)
        self.prev = mini_btn("◀", lambda: self._page(-1))
        self.page_lbl = QLabel("")
        self.page_lbl.setObjectName("meta")
        self.next = mini_btn("▶", lambda: self._page(+1))
        tools.addWidget(self.prev)
        tools.addWidget(self.page_lbl)
        tools.addWidget(self.next)
        tools.addWidget(mini_btn("A−", lambda: self._zoom(-1)))
        self.zoom_lbl = QLabel("")
        self.zoom_lbl.setObjectName("meta")
        tools.addWidget(self.zoom_lbl)
        tools.addWidget(mini_btn("A+", lambda: self._zoom(+1)))
        self.root.addLayout(tools)

        self.stack = QStackedWidget()
        self.root.addWidget(self.stack, 1)
        self.text = QTextBrowser()
        self.text.setOpenExternalLinks(True)
        self.text.setFrameShape(QTextBrowser.Shape.NoFrame)
        self.stack.addWidget(self.text)
        self.empty = QLabel("Open a PDF, RTF, TXT or Markdown file to read it here.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setObjectName("meta")
        self.stack.addWidget(self.empty)
        self.stack.setCurrentWidget(self.empty)
        self._sync_tools()

    # ---- file handling -------------------------------------------------
    def choose(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open document", state.DOWNLOADS.default_dir(),
            "Documents (*.pdf *.rtf *.txt *.md *.markdown)")
        if path:
            self.open_path(path)

    def open_path(self, path):
        ext = os.path.splitext(path)[1].lower()
        self.path = path
        self.name.setText(short(os.path.basename(path), 60))
        try:
            if ext == ".pdf":
                self.kind = "pdf"
                self._open_pdf(path)
            else:
                self.kind = {".rtf": "rtf", ".txt": "txt"}.get(ext, "md")
                data = Repository.read_bytes(path)
                self.raw = data.decode("utf-8", "replace") if self.kind != "rtf" \
                    else data.decode("latin-1")
                self.stack.setCurrentWidget(self.text)
                self._render()
        except Exception as e:                          # unreadable file
            self.kind = ""
            self.empty.setText(f"Couldn't open this file.\n{e}")
            self.stack.setCurrentWidget(self.empty)
        self._sync_tools()

    def _open_pdf(self, path):
        try:
            from PySide6.QtPdf import QPdfDocument
            from PySide6.QtPdfWidgets import QPdfView
        except Exception:
            QPdfDocument = None
        if QPdfDocument is None:                        # fallback: Chromium viewer
            from PySide6.QtWebEngineWidgets import QWebEngineView
            if not isinstance(self.pdf, QWebEngineView):
                self._drop_pdf()
                self.pdf = QWebEngineView()
                self.stack.addWidget(self.pdf)
            self.pdf.load(QUrl.fromLocalFile(path))
            self.stack.setCurrentWidget(self.pdf)
            return
        if self.pdf is None or self.pdf_doc is None:
            self._drop_pdf()
            self.pdf_doc = QPdfDocument(self)
            self.pdf = QPdfView()
            self.pdf.setDocument(self.pdf_doc)
            self.pdf.setPageMode(QPdfView.PageMode.MultiPage)
            self.pdf.setZoomMode(QPdfView.ZoomMode.Custom)
            self.pdf.pageNavigator().currentPageChanged.connect(lambda *_: self._sync_tools())
            self.stack.addWidget(self.pdf)
        self.pdf_doc.load(path)
        self._pdf_zoom = 1.0
        self.pdf.setZoomFactor(1.0)
        self.stack.setCurrentWidget(self.pdf)

    def _drop_pdf(self):
        if self.pdf is not None:
            self.stack.removeWidget(self.pdf)
            self.pdf.deleteLater()
        self.pdf = self.pdf_doc = None

    # ---- rendering -----------------------------------------------------
    def _colors(self):
        t = THEMES.get(self.theme.currentText())
        if t:
            return t
        T = state.THEME
        return T["field"], T["text"], T["accent"]

    def _render(self):
        bg, fg, link = self._colors()
        size = pref_int("doc_size", 17)
        fam = FONTS[self.font.currentText()]
        mw = WIDTHS[self.width.currentText()]
        css = (f"body{{color:{fg};font-family:{fam};font-size:{size}px;line-height:1.65;}}"
               f"a{{color:{link};}} h1,h2,h3{{font-family:{fam};}}"
               f"pre,code{{font-family:Menlo,monospace;background:{bg};}}"
               f"blockquote{{color:{fg};margin-left:18px;}}")
        doc = self.text.document()
        doc.setDefaultStyleSheet(css)
        doc.setDocumentMargin(0)
        if self.kind == "md":
            doc.setMarkdown(self.raw)
        elif self.kind == "rtf":
            doc.setHtml(f"<body>{rtf_to_html(self.raw)}</body>")
        else:
            doc.setHtml("<body><pre style=\"white-space:pre-wrap;font-family:" + fam + ";\">"
                        + _html.escape(self.raw) + "</pre></body>")
        pad = max(24, (self.text.viewport().width() - mw) // 2)
        self.text.setViewportMargins(0, 0, 0, 0)
        self.text.setStyleSheet(
            f"QTextBrowser{{background:{bg};color:{fg};border-radius:14px;"
            f"padding:26px {pad}px;}}")
        if self.kind == "pdf" and self.pdf is not None:
            self.pdf.setStyleSheet(f"background:{bg};")

    def _pref_changed(self, *_):
        state.S.setValue("doc_theme", self.theme.currentText())
        state.S.setValue("doc_font", self.font.currentText())
        state.S.setValue("doc_width", self.width.currentText())
        if self.kind in ("md", "rtf", "txt"):
            self._render()
        elif self.kind == "pdf":
            self._render()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.kind in ("md", "rtf", "txt"):
            self._render()

    def on_theme_changed(self):
        if self.kind:
            self._render()

    # ---- shared controls ------------------------------------------------
    def _zoom(self, d):
        if self.kind == "pdf" and self.pdf_doc is not None:
            self._pdf_zoom = max(0.3, min(4.0, self._pdf_zoom + 0.15 * d))
            self.pdf.setZoomFactor(self._pdf_zoom)
        elif self.kind in ("md", "rtf", "txt"):
            state.S.setValue("doc_size", max(11, min(32, pref_int("doc_size", 17) + 2 * d)))
            self._render()
        self._sync_tools()

    def _page(self, d):
        if self.kind == "pdf" and self.pdf_doc is not None:
            nav = self.pdf.pageNavigator()
            p = max(0, min(self.pdf_doc.pageCount() - 1, nav.currentPage() + d))
            nav.jump(p, nav.currentLocation())
            self._sync_tools()

    def _sync_tools(self):
        pdf = self.kind == "pdf" and self.pdf_doc is not None
        for w in (self.prev, self.next, self.page_lbl):
            w.setVisible(pdf)
        if pdf:
            self.page_lbl.setText(f"{self.pdf.pageNavigator().currentPage() + 1} / "
                                  f"{self.pdf_doc.pageCount()}")
            self.zoom_lbl.setText(f"{int(self._pdf_zoom * 100)}%")
        elif self.kind:
            self.zoom_lbl.setText(f"{pref_int('doc_size', 17)} px")
        else:
            self.zoom_lbl.setText("")
        reading = self.kind in ("md", "rtf", "txt")
        self.font.setEnabled(reading)
        self.width.setEnabled(reading)


def mini_btn(text, fn):
    from .widgets import mini_button
    return mini_button(text, fn)
