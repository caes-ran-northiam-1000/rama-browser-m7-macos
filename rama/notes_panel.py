"""Notes: profile card, pill search, notes list (Add New Note first, per-note
three-dot menu) and a rich-text editor with an always-visible toolbar."""
import base64
import copy
import html
import os
import re
import time

from PySide6.QtCore import (QBuffer, QByteArray, QIODevice, QPoint, Qt, QTimer,
                            QUrl, Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QIcon, QImage, QKeySequence,
                           QPixmap, QFontDatabase,
                           QShortcut, QTextBlockFormat, QTextCharFormat,
                           QTextCursor, QTextDocument, QTextListFormat)
from PySide6.QtWidgets import (QColorDialog, QFileDialog, QFrame, QHBoxLayout,
                               QDialog, QGridLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu, QMessageBox,
                               QTextEdit, QToolButton, QVBoxLayout, QWidget,
                               QPushButton)

from .combo import RamaCombo
from . import state
from . import note_assets
from .repository import Repository
from .panels import Panel
from .util import fmt_time, new_id, short
from .squircle import SquircleButton
from .widgets import mini_button, profile_card

NEW_KEY = "__new__"
MAX_IMAGE_WIDTH = 640

TEXT_COLORS = [("Default", None), ("Red", "#e5484d"), ("Orange", "#f76b15"),
               ("Green", "#2e9e5b"), ("Blue", "#0a84ff"), ("Purple", "#8e4ec6"),
               ("Gray", "#8b8d98"), ("Black", "#111111"), ("White", "#ffffff")]
HIGHLIGHTS = [("None", None), ("Yellow", "#fff3a3"), ("Green", "#b8f0c0"),
              ("Blue", "#b5d8ff"), ("Pink", "#ffc2e0"), ("Orange", "#ffd2a8"),
              ("Gray", "#d9d9de")]
SIZES = [("Small", 10), ("Normal", 13), ("Large", 16), ("Huge", 20)]


def _swatch(color):
    pm = QPixmap(14, 14)
    pm.fill(QColor(color) if color else Qt.GlobalColor.transparent)
    return QIcon(pm)


class RichEdit(QTextEdit):
    """Rich editor that stores pasted images as note attachment files."""
    link_clicked = Signal(str)

    def __init__(self, notify, save_image):
        super().__init__()
        self.notify = notify
        self.save_image = save_image
        self.setAcceptRichText(True)

    def canInsertFromMimeData(self, source):
        return source.hasImage() or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        if source.hasImage():
            img = source.imageData()
            img = img if isinstance(img, QImage) else QImage(img)
            if img.isNull():
                return
            data = QByteArray()
            buf = QBuffer(data)
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            img.save(buf, "PNG")
            buf.close()
            uri = self.save_image(img, bytes(data))
            if not uri:
                return
            w = min(img.width(), MAX_IMAGE_WIDTH)
            self.textCursor().insertHtml(
                f'<img src="{html.escape(uri, quote=True)}" width="{w}">')
            return
        super().insertFromMimeData(source)

    def loadResource(self, rtype, name):
        s = name.toString() if hasattr(name, "toString") else str(name)
        url = QUrl(s)
        if url.scheme() == "rama-note-asset":
            try:
                path = note_assets.asset_path(url.host(), os.path.basename(url.path()))
                return QImage(path)
            except (OSError, ValueError):
                return None
        if s.startswith("data:image"):
            try:
                return QImage.fromData(base64.b64decode(s.split(",", 1)[1]))
            except Exception:
                return None
        return super().loadResource(rtype, name)

    def mousePressEvent(self, event):
        href = self.anchorAt(event.position().toPoint())
        link_modifier = (Qt.KeyboardModifier.ControlModifier |
                         Qt.KeyboardModifier.MetaModifier)
        if href and event.button() == Qt.MouseButton.LeftButton \
                and event.modifiers() & link_modifier:
            self.link_clicked.emit(href)
            return
        super().mousePressEvent(event)


class NotesPanel(Panel):
    title = "Notes"
    show_head = False

    def __init__(self, window):
        super().__init__(window)
        self.current = None
        # Unified top row: enlarged profile card and search field.
        self.top = QHBoxLayout()
        self.top.setSpacing(12)
        self.profile = profile_card(window, scale=0.8)
        self.profile.setFixedHeight(46)
        self.top.addWidget(self.profile)
        self.search = QLineEdit()
        self.search.setObjectName("pillSearch")
        self.search.setPlaceholderText("Search notes…")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(46)
        self.search.textChanged.connect(self.reload)
        self.top.addWidget(self.search, 1)
        self.root.addLayout(self.top)

        body = QHBoxLayout()
        left = QVBoxLayout()
        self.add_note_btn = SquircleButton("＋  Add a New Note", kind="accent")
        self.add_note_btn.setObjectName("primarySquircle")
        self.add_note_btn.setMinimumHeight(52)
        self.add_note_btn.clicked.connect(self.new_note)
        left.addWidget(self.add_note_btn)
        imp = mini_button("Import Markdown…", self.import_markdown, "dlBtn")
        left.addWidget(imp)
        self.list = QListWidget()
        self.list.setMaximumWidth(460)
        self.list.setMinimumWidth(320)
        self.list.currentItemChanged.connect(self._selected)
        left.addWidget(self.list, 1)
        body.addLayout(left)

        right = QVBoxLayout()
        self.meta = QLabel("")
        self.meta.setObjectName("meta")
        right.addWidget(self.meta)

        # Create the editor before building the toolbar: the toolbar reads the
        # editor's current font while initializing its font-family selector.
        self.editor = RichEdit(self._say, self._save_pasted_image)
        self.editor.link_clicked.connect(self._open_note_link)
        self.editor.setPlaceholderText("Start typing…")
        self.editor.textChanged.connect(self._edited)
        right.addWidget(self._build_toolbar())
        right.addWidget(self.editor, 1)
        body.addLayout(right, 1)
        self.root.addLayout(body, 1)

        for key, fn in (("Ctrl+B", self.bold), ("Ctrl+I", self.italic),
                        ("Ctrl+U", self.underline)):
            sc = QShortcut(QKeySequence(key), self.editor)
            sc.setContext(Qt.ShortcutContext.WidgetShortcut)
            sc.activated.connect(fn)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self._commit)
        state.NOTES.changed.connect(self._store_changed)
        self.reload()

    # ---- always-visible rich-text toolbar -----------------------------
    def _tool(self, text, tip, fn, bold=False, italic=False):
        b = QToolButton()
        b.setObjectName("fmtBtn")
        b.setText(text)
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        f = b.font()
        f.setBold(bold)
        f.setItalic(italic)
        b.setFont(f)
        b.setMinimumSize(42, 40)
        b.clicked.connect(lambda _=False: fn())
        return b

    def _menu_tool(self, text, tip, entries):
        """Toolbar button that drops down a rounded menu of (label, color)."""
        b = QToolButton()
        b.setObjectName("fmtBtn")
        b.setText(text)
        b.setToolTip(tip)
        b.setMinimumSize(46, 40)
        b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        m = QMenu(b)
        for label, c, fn in entries:
            act = m.addAction(_swatch(c), label) if c is not None or label in ("None", "Default") \
                else m.addAction(label)
            act.triggered.connect(lambda _=False, c=c, fn=fn: fn(c))
        b.setMenu(m)
        return b

    def _build_font_toolbar(self):
        bar = QWidget()          # flat: lives inside the single unified toolbar
        bar.setObjectName("fmtInner")
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)
        self.font_box = RamaCombo()
        self.font_box.setSizeAdjustPolicy(RamaCombo.SizeAdjustPolicy.AdjustToContents)
        self.font_box.addItems(sorted(QFontDatabase.families()))
        self.font_box.setCurrentText(self.editor.currentFont().family())
        self.font_box.activated.connect(lambda i: self.set_font(self.font_box.itemText(i)))
        self.font_box.currentTextChanged.connect(self._populate_font_styles)
        self.size_box = RamaCombo()
        self.size_box.setSizeAdjustPolicy(RamaCombo.SizeAdjustPolicy.AdjustToContents)
        for label, px in SIZES:
            self.size_box.addItem(f"{label} ({px})", px)
        self.size_box.setCurrentIndex(1)
        self.size_box.activated.connect(lambda i: self.set_size(self.size_box.itemData(i)))
        self.font_style_box = RamaCombo()
        self.font_style_box.setSizeAdjustPolicy(RamaCombo.SizeAdjustPolicy.AdjustToContents)
        self._populate_font_styles()
        self.font_style_box.activated.connect(self._apply_font_style)
        row.addWidget(QLabel("Font")); row.addWidget(self.font_box)
        row.addWidget(QLabel("Size")); row.addWidget(self.size_box)
        row.addWidget(QLabel("Style")); row.addWidget(self.font_style_box)
        row.addStretch(1)
        return bar

    def _populate_font_styles(self):
        family = self.font_box.currentText() if hasattr(self, "font_box") else self.editor.currentFont().family()
        styles = QFontDatabase.styles(family) or ["Regular"]
        current = self.font_style_box.currentText() if hasattr(self, "font_style_box") else ""
        self.font_style_box.blockSignals(True)
        self.font_style_box.clear(); self.font_style_box.addItems(styles)
        if current in styles: self.font_style_box.setCurrentText(current)
        self.font_style_box.blockSignals(False)

    def _apply_font_style(self, index):
        from PySide6.QtGui import QFontDatabase
        family = self.font_box.currentText()
        style = self.font_style_box.itemText(index)
        f = QFontDatabase.font(family, style, 13)
        cur = self.editor.textCursor()
        fmt = QTextCharFormat()
        fmt.setFontWeight(f.weight())
        fmt.setFontItalic(f.italic())
        cur.mergeCharFormat(fmt)
        self.editor.mergeCurrentCharFormat(fmt)
        self.editor.setFocus()

    def _build_toolbar(self):
        bar = QFrame()
        bar.setObjectName("fmtBar")
        v = QVBoxLayout(bar)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(9)
        r1, r2 = QHBoxLayout(), QHBoxLayout()
        for r in (r1, r2):
            r.setSpacing(8)
        self.paragraph_box = RamaCombo()
        self.paragraph_box.addItems(["Body", "Title", "Heading", "Subheading"])
        self.paragraph_box.activated.connect(lambda i: self.heading({0: 0, 1: 1, 2: 2, 3: 3}[i]))
        r1.addWidget(self.paragraph_box)
        r1.addWidget(self._tool("B", "Bold (Ctrl+B)", self.bold, bold=True))
        r1.addWidget(self._tool("I", "Italic (Ctrl+I)", self.italic, italic=True))
        r1.addWidget(self._tool("U", "Underline (Ctrl+U)", self.underline))
        r1.addWidget(self._tool("S̶", "Strikethrough", self.strike))
        r1.addWidget(self._tool("x²", "Superscript",
                                lambda: self._vert(QTextCharFormat.VerticalAlignment.AlignSuperScript)))
        r1.addWidget(self._tool("x₂", "Subscript",
                                lambda: self._vert(QTextCharFormat.VerticalAlignment.AlignSubScript)))
        r1.addWidget(self._menu_tool("A▾", "Text color",
                                     [(l, c, self.text_color) for l, c in TEXT_COLORS]
                                     + [("Custom…", None, lambda _c: self.custom_color())]))
        r1.addWidget(self._menu_tool("🖍▾", "Highlight",
                                     [(l, c, self.highlight) for l, c in HIGHLIGHTS]))
        r1.addStretch(1)
        LF = QTextListFormat.Style
        r2.addWidget(self._tool("•≡", "Bulleted list", lambda: self.list_style(LF.ListDisc)))
        r2.addWidget(self._tool("1≡", "Numbered list", lambda: self.list_style(LF.ListDecimal)))
        r2.addWidget(self._tool("a≡", "Lettered list", lambda: self.list_style(LF.ListLowerAlpha)))
        r2.addWidget(self._tool("⊘≡", "Remove list", lambda: self.list_style(None)))
        AF = Qt.AlignmentFlag
        for glyph, tip, f in (("⇤", "Align left", AF.AlignLeft), ("↔", "Center", AF.AlignHCenter),
                              ("⇥", "Align right", AF.AlignRight), ("☰", "Justify", AF.AlignJustify)):
            r2.addWidget(self._tool(glyph, tip, lambda f=f: self.editor.setAlignment(f)))
        r2.addWidget(self._tool("→|", "Indent", lambda: self.indent(+1)))
        r2.addWidget(self._tool("|←", "Outdent", lambda: self.indent(-1)))
        r2.addWidget(self._tool("🔗", "Insert link…", self.insert_link))
        r2.addWidget(self._tool("↗", "Link to another note…", self.insert_note_link))
        r2.addWidget(self._tool("📎", "Attach files…", self.attach_files))
        r2.addWidget(self._tool("▧", "Manage note attachments",
                                self.manage_attachments))
        r2.addWidget(self._tool("―", "Insert divider",
                                lambda: self.editor.textCursor().insertHtml("<hr>")))
        r2.addWidget(self._tool("⌫", "Clear formatting", self.clear_format))
        r2.addStretch(1)
        v.addWidget(self._build_font_toolbar())
        v.addLayout(r1)
        v.addLayout(r2)
        self.toolbar = bar
        return bar

    # ---- helpers -----------------------------------------------------
    def _say(self, text):
        QMessageBox.information(self, "Notes", text)

    def _save_notes_durably(self):
        state.NOTES.save(origin=self)
        try:
            state.NOTES.flush()
            verify = getattr(state.NOTES, "verify", None)
            if verify:
                return verify()
            return Repository.read_json(state.NOTES.path) == state.NOTES.data
        except (OSError, ValueError):
            return False

    def _persist_note_change(self, note, before):
        if self._save_notes_durably():
            return True
        note.clear()
        note.update(before)
        self._save_notes_durably()
        QMessageBox.warning(self, "Notes", "Could not save this note change.")
        return False

    def _save_pasted_image(self, image, data):
        note = self._find(self.current) if self.current else None
        if not note:
            return ""
        filename = note_assets.new_asset_name("pasted-image.png")
        try:
            relpath = note_assets.save_asset(note["id"], filename, data)
        except (OSError, ValueError) as exc:
            self._say(f"Could not save the image attachment: {exc}")
            return ""
        note.setdefault("attachments", []).append(
            {"name": "Pasted image", "path": relpath, "type": "image/png"})
        if not self._save_notes_durably():
            note["attachments"].pop()
            note_assets.cleanup_note_assets(note["id"], [
                os.path.basename(item.get("path", ""))
                for item in note.get("attachments", [])])
            self._say("Could not save the image attachment.")
            return ""
        return f"rama-note-asset://{note['id']}/{filename}"

    def attach_files(self):
        note = self._find(self.current) if self.current else None
        if not note:
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "Attach files to note")
        if not paths:
            return
        before = copy.deepcopy(note)
        before_html = self.editor.toHtml()
        links = []
        for source in paths:
            filename = note_assets.new_asset_name(os.path.basename(source))
            try:
                relpath = note_assets.copy_asset(note["id"], filename, source)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Notes", f"Could not attach {source}: {exc}")
                continue
            name = os.path.basename(source)
            note.setdefault("attachments", []).append({"name": name, "path": relpath})
            href = f"rama-attachment://{note['id']}/{filename}"
            links.append(f'<p><a href="{html.escape(href, quote=True)}">'
                         f'{html.escape(name)}</a></p>')
        if links:
            cursor = self.editor.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            cursor.insertHtml("".join(links))
            if not self._commit():
                note.clear()
                note.update(before)
                self.editor.setHtml(before_html)
                self._save_notes_durably()
                note_assets.cleanup_assets(state.NOTES.data)
                self._say("Could not save the note attachments.")

    def manage_attachments(self):
        note = self._find(self.current) if self.current else None
        if not note:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Note attachments")
        dialog.resize(560, 420)
        layout = QVBoxLayout(dialog)
        listing = QListWidget()
        layout.addWidget(listing)

        def refresh():
            listing.clear()
            current = self._find(note["id"])
            if not current:
                return
            for attachment in current.get("attachments", []):
                row = QListWidgetItem()
                row.setData(Qt.ItemDataRole.UserRole, attachment.get("path"))
                listing.addItem(row)
                widget = self._attachment_row(dialog, note["id"], attachment,
                                             lambda a=attachment: self._preview_attachment(
                                                 note["id"], a),
                                             lambda a=attachment: rename(a),
                                             lambda a=attachment: remove(a))
                row.setSizeHint(widget.sizeHint())
                listing.setItemWidget(row, widget)

        def rename(attachment):
            current = self._find(note["id"])
            if not current:
                return
            filename = attachment.get("name") or os.path.basename(
                attachment.get("path", ""))
            name, ok = QInputDialog.getText(
                dialog, "Rename attachment", "Name:", text=filename)
            if ok and name.strip() and self.rename_attachment(
                    note["id"], attachment.get("path"), name.strip()):
                refresh()

        def remove(attachment):
            if QMessageBox.question(dialog, "Remove attachment",
                                    "Remove this attachment from the note?") \
                    == QMessageBox.StandardButton.Yes:
                self.remove_attachment(note["id"], attachment.get("path"))
                refresh()

        refresh()
        dialog.exec()

    def _attachment_row(self, parent, note_id, attachment, open_fn, rename_fn,
                        remove_fn):
        row = QWidget(parent)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(6, 4, 6, 4)
        filename = os.path.basename(attachment.get("path", ""))
        try:
            path = note_assets.asset_path(note_id, filename)
        except ValueError:
            path = ""
        image = QLabel()
        image.setFixedSize(52, 48)
        pixmap = QPixmap(path) if path and os.path.isfile(path) else QPixmap()
        if not pixmap.isNull():
            image.setPixmap(pixmap.scaled(
                image.size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
        else:
            image.setText("📄")
            image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(image)
        name = QLabel(attachment.get("name") or filename)
        name.setWordWrap(True)
        layout.addWidget(name, 1)
        for label, callback in (("Open / Preview", open_fn),
                                ("Rename", rename_fn), ("Remove", remove_fn)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            layout.addWidget(button)
        return row

    def _preview_attachment(self, note_id, attachment):
        filename = os.path.basename(attachment.get("path", ""))
        try:
            path = note_assets.asset_path(note_id, filename)
        except ValueError:
            return
        if not os.path.isfile(path):
            QMessageBox.warning(self, "Notes", "This attachment file is missing.")
            return
        pixmap = QPixmap(path)
        if pixmap.isNull():
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(attachment.get("name") or filename)
        layout = QVBoxLayout(dialog)
        preview = QLabel()
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setPixmap(pixmap.scaled(
            760, 560, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        layout.addWidget(preview)
        dialog.resize(min(pixmap.width() + 32, 800),
                      min(pixmap.height() + 32, 600))
        dialog.exec()

    def rename_attachment(self, note_id, attachment_path, name):
        note = self._find(note_id)
        if not note or not isinstance(name, str) or not name.strip():
            return False
        attachment = next((item for item in note.get("attachments", [])
                           if item.get("path") == attachment_path), None)
        if not attachment:
            return False
        before = copy.deepcopy(note)
        attachment["name"] = name.strip()
        filename = os.path.basename(attachment.get("path", ""))
        href = re.escape(
            html.escape(f"rama-attachment://{note_id}/{filename}", quote=True))
        note["html"] = re.sub(
            rf'(<a\b(?=[^>]*href=["\']{href}["\'])[^>]*>).*?(</a>)',
            lambda match: match.group(1) + html.escape(name.strip()) + match.group(2),
            note.get("html", ""), flags=re.IGNORECASE | re.DOTALL)
        if not self._persist_note_change(note, before):
            return False
        self.reload()
        return True

    def remove_attachment(self, note_id, attachment_path):
        note = self._find(note_id)
        if not note:
            return False
        attachment = next((item for item in note.get("attachments", [])
                           if item.get("path") == attachment_path), None)
        if not attachment:
            return False
        filename = os.path.basename(attachment_path)
        before = copy.deepcopy(note)
        note["attachments"].remove(attachment)
        hrefs = (f"rama-attachment://{note_id}/{filename}",
                 f"rama-note-asset://{note_id}/{filename}")
        source = note.get("html", "")
        for href in hrefs:
            escaped = re.escape(html.escape(href, quote=True))
            source = re.sub(
                rf'<a\b(?=[^>]*href=["\']{escaped}["\'])[^>]*>.*?</a>',
                "", source, flags=re.IGNORECASE | re.DOTALL)
            source = re.sub(
                rf'<img\b(?=[^>]*src=["\']{escaped}["\'])[^>]*>',
                "", source, flags=re.IGNORECASE | re.DOTALL)
        note["html"] = source
        if not self._persist_note_change(note, before):
            return False
        note_assets.cleanup_assets(state.NOTES.data)
        if self.current == note_id:
            self._load(note_id)
        self.reload()
        return True

    def insert_note_link(self):
        choices = [(n.get("title") or "Untitled note", n["id"])
                   for n in state.NOTES.data if n.get("id") != self.current]
        if not choices:
            self._say("Create another note before adding a note-to-note link.")
            return
        labels = [f"{label} ({nid})" for label, nid in choices]
        selected, ok = QInputDialog.getItem(self, "Link to another note", "Note:",
                                            labels, 0, False)
        if not ok:
            return
        target = next(((label, nid) for label, nid in choices
                       if f"{label} ({nid})" == selected), None)
        if target:
            title, note_id = target
            self.editor.textCursor().insertHtml(
                f'<a href="rama-note://{html.escape(note_id, quote=True)}">'
                f'{html.escape(title)}</a>')

    def _open_note_link(self, href):
        url = QUrl(href)
        if url.scheme() == "rama-note":
            note_id = url.host() or url.path().lstrip("/")
            if self._find(note_id):
                self.select_note(note_id)
        elif url.scheme() == "rama-attachment":
            try:
                path = note_assets.asset_path(url.host(), os.path.basename(url.path()))
            except ValueError:
                return
            if os.path.isfile(path):
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def on_show(self):
        self.reload()

    def _store_changed(self, origin):
        if origin is not self:
            self.reload()
            n = self._find(self.current) if self.current else None
            # a sync merged a newer version of the open note: show it unless the
            # user is mid-edit (then the next sync keeps both as a conflict copy)
            if n and n["html"] != getattr(self, "_loaded_html", n["html"]) \
                    and not self._timer.isActive():
                self._load(self.current)

    def _find(self, nid):
        return next((n for n in state.NOTES.data if n["id"] == nid), None)

    # ---- list --------------------------------------------------------
    def _note_row(self, n, label):
        """A note card with its actions button inset at the right edge."""
        w = QWidget()
        h = QGridLayout(w)
        h.setContentsMargins(12, 8, 8, 8)
        h.setHorizontalSpacing(8)
        h.setVerticalSpacing(4)
        w.setMinimumHeight(68)
        w.setObjectName("noteListCard")
        title = n.get("title") or "Untitled note"
        t = QLabel(
            f"<b>{html.escape(short(title, 42))}</b><br>"
            f"<span style='color:#888'>{html.escape(fmt_time(n.get('time')))}</span>")
        t.setWordWrap(True)
        t.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        h.addWidget(t, 0, 0)
        d = QToolButton()
        d.setObjectName("noteCardMenu")
        d.setText("⋯")
        d.setAccessibleName("Note actions")
        d.setToolTip("Note actions")
        d.setCursor(Qt.CursorShape.PointingHandCursor)
        d.clicked.connect(lambda _=False, nid=n["id"], b=d: self._note_menu(nid, b))
        h.addWidget(d, 0, 1, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        h.setColumnStretch(0, 1)
        return w


    # ---- tags, search, export / import --------------------------------
    @staticmethod
    def _plain_text(html_text):
        doc = QTextDocument()
        doc.setHtml(html_text or "")
        return doc.toPlainText()

    def _matches(self, n, q):
        tags = [t.lower() for t in n.get("tags", [])]
        if q.startswith("#"):
            want = q[1:].strip()
            return any(want in t for t in tags)
        hay = " ".join([n.get("title", ""), self._plain_text(n.get("html", "")),
                        " ".join(tags)]).lower()
        return q in hay

    def edit_tags(self, nid=None):
        nid = nid or self.current
        n = self._find(nid) if nid else None
        if not n:
            return
        text, ok = QInputDialog.getText(
            self, "Note tags", "Tags, separated by commas:", text=", ".join(n.get("tags", [])))
        if ok:
            seen, tags = set(), []
            for t in text.replace("#", "").split(","):
                t = t.strip()
                if t and t.lower() not in seen:
                    seen.add(t.lower())
                    tags.append(t[:30])
            n["tags"] = tags
            state.NOTES.save(origin=self)
            self.reload()

    def _export_doc(self, nid):
        self._commit()
        n = self._find(nid)
        if not n:
            return None, None
        doc = QTextDocument()
        doc.setHtml(n.get("html", ""))
        return n, doc

    @staticmethod
    def _safe_name(n):
        base = re.sub(r"[^\w\- ]+", "", n.get("title") or "note").strip() or "note"
        return base[:60]

    def export_markdown(self, nid=None):
        n, doc = self._export_doc(nid or self.current)
        if not n:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export note as Markdown", self._safe_name(n) + ".md", "Markdown (*.md)")
        if not path:
            return
        md = doc.toMarkdown()
        head = f"# {n.get('title') or 'Untitled'}\n\n"
        if n.get("tags"):
            head += "Tags: " + " ".join("#" + t.replace(" ", "-") for t in n["tags"]) + "\n\n"
        Repository.write_text(path, head + md)
        self._say(f"Exported to {path}")

    def export_pdf(self, nid=None):
        n, doc = self._export_doc(nid or self.current)
        if not n:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export note as PDF", self._safe_name(n) + ".pdf", "PDF (*.pdf)")
        if not path:
            return
        from PySide6.QtGui import QPageSize
        from PySide6.QtPrintSupport import QPrinter
        pr = QPrinter(QPrinter.PrinterMode.HighResolution)
        pr.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        pr.setOutputFileName(path)
        pr.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
        doc.print_(pr)
        self._say(f"Exported to {path}")

    def import_markdown(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Import Markdown notes", "", "Markdown / text (*.md *.markdown *.txt)")
        added = 0
        for path in paths:
            try:
                text = Repository.read_text(path)
            except OSError:
                continue
            doc = QTextDocument()
            doc.setMarkdown(text)
            first = next((ln.strip().lstrip("# ").strip() for ln in text.splitlines()
                          if ln.strip()), "") or os.path.splitext(os.path.basename(path))[0]
            state.NOTES.data.insert(0, {"id": new_id(), "html": doc.toHtml(),
                                        "title": short(first, 60), "time": time.time(),
                                        "pinned": False, "tags": []})
            added += 1
        if added:
            state.NOTES.save(origin=self)
            self.reload()
            self._say(f"Imported {added} note(s)")

    def select_note(self, nid):
        """Used by global search: show the note in the list and open it."""
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.current = nid
        self.reload()

    def _note_menu(self, nid, anchor):
        n = self._find(nid)
        if not n:
            return
        m = QMenu(self)
        m.addAction("Unpin Note" if n.get("pinned") else "Pin Note",
                    lambda: self.toggle_pin(nid))
        m.addAction("Edit Tags…", lambda: self.edit_tags(nid))
        m.addSeparator()
        m.addAction("Export as Markdown…", lambda: self.export_markdown(nid))
        m.addAction("Export as PDF…", lambda: self.export_pdf(nid))
        m.addSeparator()
        m.addAction("Delete Note", lambda: self.delete_note(nid))
        m.exec(anchor.mapToGlobal(anchor.rect().bottomRight()) - QPoint(m.sizeHint().width(), 0))

    def reload(self, *_):
        q = self.search.text().lower().strip()
        keep = self.current
        self.list.blockSignals(True)
        self.list.clear()
        notes = sorted(state.NOTES.data,
                       key=lambda n: (not n.get("pinned"), -n.get("time", 0)))
        for n in notes:
            if q and not self._matches(n, q):
                continue
            label = ("📌 " if n.get("pinned") else "") + (n.get("title") or "Untitled")
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, n["id"])
            row = self._note_row(n, label)
            item.setSizeHint(row.sizeHint())
            self.list.addItem(item)
            self.list.setItemWidget(item, row)
            if n["id"] == keep:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        if keep is None or self._find(keep) is None:
            if self.list.count() > 0:
                self.list.setCurrentRow(0)
            else:
                self._load(None)

    def _selected(self, item, _prev=None):
        self._commit()
        key = item.data(Qt.ItemDataRole.UserRole) if item else None
        self._load(key)

    def _load(self, nid):
        self.current = nid
        n = self._find(nid) if nid else None
        self._loaded_html = n["html"] if n else ""
        self.editor.blockSignals(True)
        self.editor.setHtml(n["html"] if n else "")
        self.editor.setEnabled(n is not None)
        self.toolbar.setEnabled(n is not None)
        self.editor.blockSignals(False)
        self.meta.setText(f"Edited {fmt_time(n['time'])}" if n else "")

    def _edited(self):
        self._timer.start()

    def _commit(self):
        self._timer.stop()
        n = self._find(self.current) if self.current else None
        if not n:
            return True
        html = self.editor.toHtml()
        if html == n["html"]:
            return True
        text = self.editor.toPlainText().strip()
        before = copy.deepcopy(n)
        n["html"] = html
        used = note_assets.referenced_attachment_names(n["id"], html)
        n["attachments"] = [
            item for item in n.get("attachments", [])
            if os.path.basename(item.get("path", "")) in used]
        self._loaded_html = html
        n["title"] = short(text.splitlines()[0], 60) if text else ""
        n["time"] = time.time()
        if not self._persist_note_change(n, before):
            self.editor.setHtml(n.get("html", ""))
            self._loaded_html = n.get("html", "")
            return False
        note_assets.cleanup_assets(state.NOTES.data)
        self.meta.setText(f"Edited {fmt_time(n['time'])}")
        it = self.list.currentItem()
        if it and it.data(Qt.ItemDataRole.UserRole) == n["id"]:
            label = ("📌 " if n.get("pinned") else "") + (n["title"] or "Untitled")
            row = self._note_row(n, label)
            it.setSizeHint(row.sizeHint())
            self.list.setItemWidget(it, row)
        return True

    def confirm_close(self):
        """Ask what to do with edits that have not yet been autosaved."""
        note = self._find(self.current) if self.current else None
        dirty = bool(note and self.editor.toHtml() != self._loaded_html)
        if not dirty:
            return True
        box = QMessageBox(self)
        box.setWindowTitle("Unsaved note")
        box.setText("Save changes to this note before leaving?")
        save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is save:
            return self._commit()
        if box.clickedButton() is discard:
            self._timer.stop()
            self._load(self.current)
            return True
        return False

    def new_note(self):
        self._commit()
        n = {"id": new_id(), "html": "", "title": "", "time": time.time(),
             "pinned": False, "tags": [], "attachments": []}
        state.NOTES.data.insert(0, n)
        state.NOTES.save(origin=self)
        self.current = n["id"]
        self.search.clear()
        self.reload()
        self._load(self.current)
        self.editor.setFocus()

    def toggle_pin(self, nid=None):
        n = self._find(nid or self.current) if (nid or self.current) else None
        if n:
            self._commit()
            n["pinned"] = not n.get("pinned")
            state.NOTES.save(origin=self)
            self.reload()

    def delete_note(self, nid=None):
        nid = nid or self.current
        n = self._find(nid) if nid else None
        if n and QMessageBox.question(self, "Delete note", "Delete this note?") == \
                QMessageBox.StandardButton.Yes:
            if self.current == nid:
                self._commit()
            old_data = copy.deepcopy(state.NOTES.data)
            state.NOTES.data.remove(n)
            if not self._save_notes_durably():
                state.NOTES.data[:] = old_data
                self._save_notes_durably()
                QMessageBox.warning(self, "Notes", "Could not delete this note.")
                return
            note_assets.cleanup_assets(state.NOTES.data)
            if self.current == nid:
                self.current = None
            self.reload()

    # ---- formatting primitives ---------------------------------------
    def _merge(self, fmt):
        cur = self.editor.textCursor()
        if not cur.hasSelection():
            cur.select(QTextCursor.SelectionType.WordUnderCursor)
        cur.mergeCharFormat(fmt)
        self.editor.mergeCurrentCharFormat(fmt)

    def bold(self):
        f = QTextCharFormat()
        f.setFontWeight(400 if self.editor.fontWeight() > 500 else 700)
        self._merge(f)

    def italic(self):
        f = QTextCharFormat()
        f.setFontItalic(not self.editor.fontItalic())
        self._merge(f)

    def underline(self):
        f = QTextCharFormat()
        f.setFontUnderline(not self.editor.fontUnderline())
        self._merge(f)

    def strike(self):
        f = QTextCharFormat()
        f.setFontStrikeOut(not self.editor.currentCharFormat().fontStrikeOut())
        self._merge(f)

    def _vert(self, va):
        f = QTextCharFormat()
        cur = self.editor.currentCharFormat().verticalAlignment()
        f.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignNormal
                               if cur == va else va)
        self._merge(f)

    def set_font(self, family):
        self._populate_font_styles()
        f = QTextCharFormat()
        f.setFontFamily(family)
        self._merge(f)

    def set_size(self, px):
        f = QTextCharFormat()
        f.setFontPointSize(px * 0.75)
        self._merge(f)

    def heading(self, level):
        cur = self.editor.textCursor()
        cur.beginEditBlock()
        bf = QTextBlockFormat()
        bf.setHeadingLevel(level)
        cur.mergeBlockFormat(bf)
        cf = QTextCharFormat()
        cf.setFontWeight(700 if level else 400)
        cf.setFontPointSize({1: 20, 2: 16, 3: 13.5, 0: 10}[level])
        cur.select(QTextCursor.SelectionType.BlockUnderCursor)
        cur.mergeCharFormat(cf)
        cur.endEditBlock()

    def text_color(self, c):
        f = QTextCharFormat()
        f.setForeground(QColor(c) if c else self.editor.palette().text())
        self._merge(f)

    def custom_color(self):
        c = QColorDialog.getColor(QColor("#0a84ff"), self, "Text color")
        if c.isValid():
            self.text_color(c.name())

    def highlight(self, c):
        f = QTextCharFormat()
        if c:
            f.setBackground(QColor(c))
        else:
            f.clearBackground()
        self._merge(f)

    def list_style(self, style):
        cur = self.editor.textCursor()
        if style is None:
            if cur.currentList():
                bf = cur.blockFormat()
                bf.setIndent(0)
                cur.setBlockFormat(bf)
                cur.currentList().remove(cur.block())
        else:
            cur.createList(style)

    def indent(self, d):
        cur = self.editor.textCursor()
        bf = cur.blockFormat()
        bf.setIndent(max(0, bf.indent() + d))
        cur.setBlockFormat(bf)

    def insert_link(self):
        url, ok = QInputDialog.getText(self, "Insert link", "Address:")
        if ok and url.strip():
            cur = self.editor.textCursor()
            text = cur.selectedText() or url.strip()
            cur.insertHtml(f'<a href="{url.strip()}">{text}</a>&nbsp;')

    def clear_format(self):
        cur = self.editor.textCursor()
        if not cur.hasSelection():
            cur.select(QTextCursor.SelectionType.BlockUnderCursor)
        cur.setCharFormat(QTextCharFormat())
