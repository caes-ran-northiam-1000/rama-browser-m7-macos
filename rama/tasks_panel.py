"""Reminders with category navigation, custom lists, recurrence, and snooze."""
import html as _html
import time
from datetime import date, datetime, timedelta

from PySide6.QtCore import QDate, QTimer, Qt
from PySide6.QtWidgets import (QCalendarWidget, QCheckBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMenu, QMessageBox, QPushButton, QScrollArea,
                               QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from . import state
from .panels import Panel
from .util import bind, fmt_due, new_id, pref_json, set_json, short
from .squircle import SquircleButton
from .widgets import DueEdit
from .combo import RamaCombo
from .reminders import next_due
from .notify import notification_guidance

CATS = [("today", "☀︎  Today"), ("scheduled", "🗓  Scheduled"), ("all", "▤  All"),
        ("urgent", "❗  Urgent"), ("done", "✓  Completed"),
        ("archived", "▣  Archived")]
HEADER = "__mylists__"


def tbtn(text, fn, danger=False):
    """Rounded task button, ~60% thicker than the old mini buttons."""
    b = SquircleButton(text)
    b.setObjectName("taskBtnDanger" if danger else "taskBtn")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.clicked.connect(bind(fn))
    return b


def _today():
    return date.today().isoformat()


def get_lists():
    if state.TASK_LISTS is not None:
        return state.TASK_LISTS.data
    return pref_json("task_lists", [])


def save_lists(lists):
    if state.TASK_LISTS is not None:
        state.TASK_LISTS.data[:] = lists
        state.TASK_LISTS.save()
    else:
        set_json("task_lists", lists)
        state.S.sync()


class TasksPanel(Panel):
    title = "Reminders"
    show_head = False

    def __init__(self, window):
        super().__init__(window)
        self.cat = "today"
        self._search_dlg = None
        self.root.setContentsMargins(22, 18, 22, 18)
        toolbar_pill = QFrame()
        toolbar_pill.setObjectName("reminderToolbarPill")
        toolbar = QHBoxLayout(toolbar_pill)
        toolbar.setContentsMargins(12, 8, 12, 8)
        toolbar.setSpacing(10)
        self.view_select = RamaCombo()
        self.view_select.setMinimumWidth(160)
        self._set_bar_combo_height(self.view_select)
        self.view_select.currentIndexChanged.connect(self._view_changed)
        toolbar.addWidget(self.view_select)
        self.search_button = tbtn("⌕  Search", self.open_search)
        self.search_button.setObjectName("reminderToolbarButton")
        self.search_button.setFixedHeight(40)
        toolbar.addWidget(self.search_button)
        self.new_list_button = tbtn("＋  New List", self.new_list)
        self.new_list_button.setObjectName("reminderToolbarButton")
        self.new_list_button.setFixedHeight(40)
        toolbar.addWidget(self.new_list_button)
        toolbar.addStretch(1)
        self.root.addWidget(toolbar_pill)

        main = QVBoxLayout()
        main.setSpacing(10)
        self.root.addLayout(main, 1)
        ctl = QHBoxLayout()
        self.composer = QFrame()
        self.composer.setObjectName("taskComposer")
        composer = QHBoxLayout(self.composer)
        composer.setContentsMargins(10, 8, 10, 8)
        composer.setSpacing(8)
        self.entry = QLineEdit()
        self.entry.setObjectName("taskEntry")
        self.entry.setPlaceholderText("Add a reminder…")
        self.entry.setFixedHeight(40)
        self.entry.returnPressed.connect(self.add_task)
        composer.addWidget(self.entry, 1)
        self.due = DueEdit()
        self.due.setObjectName("taskDue")
        self.due.setFixedHeight(40)
        self.due.button.setFixedHeight(40)
        composer.addWidget(self.due)
        self.repeat = RamaCombo()
        self._set_bar_combo_height(self.repeat)
        self.repeat.addItems(["Does not repeat", "Every day", "Every week"])
        self.repeat.setToolTip("Repeat this reminder")
        composer.addWidget(self.repeat)
        self.list_select = RamaCombo()
        self._set_bar_combo_height(self.list_select)
        self.list_select.setToolTip("Choose a list for the new task")
        composer.addWidget(self.list_select)
        self.urgent = QCheckBox("P")
        self.urgent.setFixedHeight(40)
        self.urgent.setObjectName("reminderPriorityToggle")
        self.urgent.setToolTip("Mark this reminder as urgent")
        composer.addWidget(self.urgent)
        add_button = tbtn("Add", self.add_task)
        add_button.setFixedHeight(40)
        add_button.setFixedWidth(50)
        add_button.setObjectName("taskAddButton")
        composer.addWidget(add_button)
        main.addWidget(self.composer)
        self.notification_help = QLabel(notification_guidance())
        self.notification_help.setObjectName("reminderSubtitle")
        self.notification_help.setWordWrap(True)
        main.addWidget(self.notification_help)

        # A horizontal board keeps every list in its own vertical task column.
        header = QHBoxLayout()
        header.setSpacing(8)
        self.heading = QLabel("Today")
        self.heading.setObjectName("reminderHeading")
        header.addWidget(self.heading)
        header.addStretch(1)
        self.count = QLabel("")
        self.count.setObjectName("reminderCount")
        header.addWidget(self.count)
        self.clear_completed = tbtn("Clear completed", self.delete_all_completed, True)
        self.clear_completed.hide()
        header.addWidget(self.clear_completed)
        main.addLayout(header)
        self.subtitle = QLabel("")
        self.subtitle.setObjectName("reminderSubtitle")
        main.addWidget(self.subtitle)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("reminderScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        main.addWidget(self.scroll, 1)

        state.TASKS.changed.connect(self._store_changed)
        self._build_side()
        self.reload()

    @staticmethod
    def _set_bar_combo_height(combo):
        combo.setFixedHeight(40)
        combo.value_btn.setFixedHeight(40)
        combo.arrow_btn.setFixedSize(40, 40)

    def _counts(self):
        T = state.TASKS.data
        t = _today()
        visible = [x for x in T if not x.get("archived")]
        open_ = [x for x in visible if not x["done"]]
        c = {"today": sum(1 for x in open_ if x.get("due") and x["due"] <= t),
             "scheduled": sum(1 for x in open_ if x.get("due")),
             "all": len(visible),
             "urgent": sum(1 for x in open_ if x.get("urgent")),
             "done": sum(1 for x in visible if x["done"]),
             "archived": sum(1 for x in T if x.get("archived"))}
        for lst in get_lists():
            c[lst["id"]] = sum(
                1 for x in visible if x.get("list") == lst["id"])
        return c

    def _build_side(self):
        keep = self.cat
        c = self._counts()
        selected_list = self.list_select.currentData()
        self.list_select.blockSignals(True)
        self.list_select.clear()
        self.list_select.addItem("Inbox", "")
        for task_list in get_lists():
            self.list_select.addItem(task_list["name"], task_list["id"])
        list_index = self.list_select.findData(selected_list)
        self.list_select.setCurrentIndex(max(0, list_index))
        self.list_select.blockSignals(False)
        self.view_select.blockSignals(True)
        self.view_select.clear()
        for key, label in CATS:
            self.view_select.addItem(label.strip(), key)
        for task_list in get_lists():
            self.view_select.addItem("☰  " + task_list["name"], task_list["id"])
        index = self.view_select.findData(keep)
        if index < 0:
            keep = "today"
            index = self.view_select.findData(keep)
        self.cat = keep
        self.view_select.setCurrentIndex(max(0, index))
        self.view_select.blockSignals(False)

    def _view_changed(self, index):
        key = self.view_select.itemData(index)
        if key:
            self.cat = key
            if key not in dict(CATS):
                list_index = self.list_select.findData(key)
                if list_index >= 0:
                    self.list_select.setCurrentIndex(list_index)
            self.reload(rebuild=False)

    def new_list(self):
        name, ok = QInputDialog.getText(self, "New list", "List name:")
        if ok and name.strip():
            lists = get_lists()
            lst = {"id": new_id(), "name": short(name.strip(), 40)}
            lists.append(lst)
            save_lists(lists)
            self.cat = "all"
            self.reload()

    def rename_list(self, lid):
        lists = get_lists()
        cur = next((x for x in lists if x["id"] == lid), None)
        if not cur:
            return
        name, ok = QInputDialog.getText(self, "Rename list", "List name:", text=cur["name"])
        if ok and name.strip():
            cur["name"] = short(name.strip(), 40)
            save_lists(lists)
            self.reload()

    def delete_list(self, lid):
        n = sum(1 for t in state.TASKS.data if t.get("list") == lid)
        box = QMessageBox(self)
        box.setWindowTitle("Delete list")
        box.setText(f"Delete this list{f' and its {n} task(s)' if n else ''}?")
        keep = box.addButton("Delete list only", QMessageBox.ButtonRole.AcceptRole)
        both = box.addButton("Delete list and tasks", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() not in (keep, both):
            return
        if box.clickedButton() is both:
            state.TASKS.data[:] = [t for t in state.TASKS.data if t.get("list") != lid]
        else:
            for t in state.TASKS.data:
                if t.get("list") == lid:
                    t["list"] = ""
        state.TASKS.save(origin=self)
        save_lists([x for x in get_lists() if x["id"] != lid])
        if self.cat == lid:
            self.cat = "all"
        self.reload()

    def on_show(self):
        self.reload()

    def _store_changed(self, origin):
        if origin is not self:
            self.reload()

    def _tasks(self):
        return self._tasks_for(self.cat)

    def _tasks_for(self, c):
        T, t = state.TASKS.data, _today()
        if c == "archived":
            r = [x for x in T if x.get("archived")]
            r.sort(key=lambda x: -x.get("time", 0))
            return r
        T = [x for x in T if not x.get("archived")]
        if c == "today":
            r = [x for x in T if not x["done"] and x.get("due") and x["due"] <= t]
        elif c == "scheduled":
            r = [x for x in T if not x["done"] and x.get("due")]
        elif c == "all":
            r = list(T)
        elif c == "urgent":
            r = [x for x in T if not x["done"] and x.get("urgent")]
        elif c == "done":
            r = [x for x in T if x["done"]]
        else:
            r = [x for x in T if x.get("list") == c]
        r.sort(key=lambda x: (x["done"], x.get("due") or "9999", -x.get("time", 0)))
        return r

    def add_task(self):
        text = self.entry.text().strip()
        if not text:
            return
        due = self.due.value()
        if self.cat == "today" and not due:
            due = _today()
        lst = self.list_select.currentData() or (
            self.cat if self.cat not in dict(CATS) else "")
        state.TASKS.data.insert(0, {
            "id": new_id(), "text": short(text, 200), "done": False, "due": due,
            "time": time.time(), "list": lst,
            "urgent": self.urgent.isChecked() or self.cat == "urgent",
            "archived": False,
            "repeat": {"Does not repeat": "", "Every day": "daily",
                       "Every week": "weekly"}[
                self.repeat.currentText()]})
        state.TASKS.save(origin=self)
        self.entry.clear()
        self.due.reset()
        self.urgent.setChecked(False)
        self.repeat.setCurrentText("Does not repeat")
        self.reload()

    def delete_all_completed(self):
        n = sum(1 for t in state.TASKS.data
                if t["done"] and not t.get("archived"))
        if not n:
            return
        if QMessageBox.question(self, "Delete all completed",
                                f"Permanently delete {n} completed task(s)?") != \
                QMessageBox.StandardButton.Yes:
            return
        # One source of truth: removing from the store removes them from
        # Today, Scheduled, All, Urgent, Completed and every custom list.
        state.TASKS.data[:] = [
            t for t in state.TASKS.data
            if not (t["done"] and not t.get("archived"))]
        state.TASKS.save(origin=self)
        self.reload()

    def _categories(self):
        names = [(k, v.strip().lstrip("☀︎🗓▤❗✓▣ ").strip()) for k, v in CATS]
        return names + [(x["id"], x["name"]) for x in get_lists()]

    def _update_header(self, key):
        cats = dict(self._categories())
        self.heading.setText(cats.get(key, "Reminders"))
        n = len(self._tasks_for(key))
        self.count.setText(f"{n} reminder{'s' if n != 1 else ''}")
        open_tasks = [task for task in state.TASKS.data
                      if not task.get("done") and not task.get("archived")]
        overdue = sum(1 for task in open_tasks
                      if task.get("due") and task["due"] < _today())
        scheduled = sum(1 for task in open_tasks if task.get("due"))
        self.subtitle.setText(
            f"{len(open_tasks)} active · {scheduled} scheduled · {overdue} overdue")
        self.clear_completed.setVisible(key == "done" and n > 0)

    def reload(self, *_, rebuild=True):
        if rebuild:
            self._build_side()
        host = QWidget()
        host.setObjectName("reminderBoard")
        layout = QHBoxLayout(host)
        layout.setContentsMargins(2, 2, 8, 8)
        layout.setSpacing(12)
        tasks = self._tasks()
        list_defs = [{"id": "", "name": "Inbox"}] + list(get_lists())
        for task_list in list_defs:
            list_id = task_list["id"]
            list_tasks = [task for task in tasks
                          if (task.get("list") or "") == list_id]
            layout.addWidget(self._list_column(task_list, list_tasks), 0)
        layout.addStretch(1)
        old = self.scroll.takeWidget()
        if old:
            old.deleteLater()
        self.scroll.setWidget(host)
        self._update_header(self.cat)

    def _list_column(self, task_list, tasks):
        list_id = task_list["id"]
        column = QFrame()
        column.setObjectName("reminderListCard")
        column.setMinimumWidth(350)
        column.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        column.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        column.customContextMenuRequested.connect(
            lambda pos, col=column, data=task_list:
            self._column_menu(data, col, pos))
        column_layout = QVBoxLayout(column)
        column_layout.setContentsMargins(12, 12, 12, 12)
        column_layout.setSpacing(8)
        header = QHBoxLayout()
        title = QLabel(task_list["name"])
        title.setObjectName("reminderColumnTitle")
        header.addWidget(title, 1)
        count = QLabel(str(len(tasks)))
        count.setObjectName("reminderColumnCount")
        header.addWidget(count)
        column_layout.addLayout(header)
        separator = QFrame()
        separator.setObjectName("reminderSeparator")
        column_layout.addWidget(separator)

        task_scroll = QScrollArea()
        task_scroll.setObjectName("reminderColumnScroll")
        task_scroll.setMinimumHeight(200)
        task_scroll.setWidgetResizable(True)
        task_scroll.setFrameShape(QFrame.Shape.NoFrame)
        task_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        task_host = QWidget()
        task_host.setObjectName("reminderColumnTasks")
        task_layout = QVBoxLayout(task_host)
        task_layout.setContentsMargins(1, 1, 5, 5)
        task_layout.setSpacing(8)
        if tasks:
            for task in tasks:
                task_layout.addWidget(self._row(task, self.cat))
        else:
            empty = QLabel("No tasks yet")
            empty.setObjectName("reminderColumnEmpty")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            task_layout.addWidget(empty, 1)
        task_layout.addStretch(1)
        task_scroll.setWidget(task_host)
        column_layout.addWidget(task_scroll, 1)
        quick_add = QLineEdit()
        quick_add.setObjectName("taskEntry")
        quick_add.setProperty("reminderListId", list_id)
        quick_add.setPlaceholderText("Add a reminder…")
        quick_add.setClearButtonEnabled(True)
        quick_add.returnPressed.connect(
            lambda field=quick_add, lid=list_id: self._add_quick_task(
                lid, field.text()))
        column_layout.addWidget(quick_add)
        return column

    def confirm_close(self):
        fields = self.findChildren(QLineEdit, "taskEntry")
        pending = [(field, field.text().strip()) for field in fields
                   if field.text().strip()]
        if not pending:
            return True
        box = QMessageBox(self)
        box.setWindowTitle("Unsaved reminders")
        box.setText("Save the reminder text you entered before leaving?")
        save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is save:
            for field, text in pending:
                if field is self.entry:
                    list_id = self.list_select.currentData() or (
                        self.cat if self.cat not in dict(CATS) else "")
                    due = self.due.value()
                    if self.cat == "today" and not due:
                        due = _today()
                    repeat = {"Does not repeat": "", "Every day": "daily",
                              "Every week": "weekly"}[self.repeat.currentText()]
                    urgent = self.urgent.isChecked() or self.cat == "urgent"
                else:
                    list_id = field.property("reminderListId") or ""
                    due, repeat, urgent = "", "", False
                state.TASKS.data.insert(0, {
                    "id": new_id(), "text": short(text, 200), "done": False,
                    "due": due, "time": time.time(), "list": list_id,
                    "urgent": urgent, "archived": False, "repeat": repeat,
                })
                field.clear()
            state.TASKS.save(origin=self)
            self.due.reset()
            self.urgent.setChecked(False)
            self.repeat.setCurrentText("Does not repeat")
            self.reload()
            return True
        if box.clickedButton() is discard:
            for field, _text in pending:
                field.clear()
            self.due.reset()
            self.urgent.setChecked(False)
            self.repeat.setCurrentText("Does not repeat")
            return True
        return False

    def _add_quick_task(self, list_id, text):
        text = text.strip()
        if not text:
            return
        state.TASKS.data.insert(0, {
            "id": new_id(), "text": short(text, 200), "done": False,
            "due": _today() if self.cat == "today" else "",
            "time": time.time(), "list": list_id,
            "urgent": False, "archived": False, "repeat": "",
        })
        state.TASKS.save(origin=self)
        self.reload()

    def _column_menu(self, task_list, column, pos):
        menu = QMenu(self)
        menu.addAction(
            "Add reminder",
            lambda field=column.findChild(QLineEdit, "taskEntry"):
            field.setFocus() if field else None)
        list_id = task_list["id"]
        if list_id:
            menu.addSeparator()
            menu.addAction("Rename…", lambda: self.rename_list(list_id))
            menu.addAction("Delete list…", lambda: self.delete_list(list_id))
        menu.exec(column.mapToGlobal(pos))

    def _edit_task(self, task_id):
        task = next((item for item in state.TASKS.data
                     if item.get("id") == task_id), None)
        if not task:
            return
        text, accepted = QInputDialog.getText(
            self, "Edit reminder", "Reminder:", text=task.get("text", ""))
        if accepted and text.strip():
            task["text"] = short(text.strip(), 200)
            state.TASKS.save(origin=self)
            self.reload()

    def _edit_due(self, task_id):
        task = next((item for item in state.TASKS.data
                     if item.get("id") == task_id), None)
        if not task:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Due date")
        layout = QVBoxLayout(dialog)
        calendar = QCalendarWidget(dialog)
        current = QDate.fromString(task.get("due", ""), "yyyy-MM-dd")
        if current.isValid():
            calendar.setSelectedDate(current)
        layout.addWidget(calendar)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Save)
        clear = buttons.addButton(
            "Clear date", QDialogButtonBox.ButtonRole.ResetRole)
        buttons.rejected.connect(dialog.reject)
        buttons.accepted.connect(dialog.accept)
        clear.clicked.connect(lambda: dialog.done(2))
        layout.addWidget(buttons)
        result = dialog.exec()
        if result == QDialog.DialogCode.Accepted:
            task["due"] = calendar.selectedDate().toString("yyyy-MM-dd")
        elif result == 2:
            task["due"] = ""
        else:
            return
        state.TASKS.save(origin=self)
        self.reload()

    def _row(self, t, cat=None):
        cat = cat or self.cat
        f = QFrame()
        f.setObjectName("taskRow")
        f.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        f.customContextMenuRequested.connect(
            lambda pos, task=t, row=f: self._task_context_menu(task, row, pos))
        h = QHBoxLayout(f)
        h.setContentsMargins(14, 8, 14, 8)
        h.setSpacing(10)
        box = QCheckBox()
        box.setChecked(t["done"])
        box.toggled.connect(lambda on, tid=t["id"]: self._toggle(tid, on))
        h.addWidget(box)
        content = QVBoxLayout()
        content.setSpacing(5)
        label = QLabel(f"<s>{_html.escape(t['text'])}</s>" if t["done"]
                       else _html.escape(t["text"]))
        label.setObjectName("reminderTaskText")
        label.setWordWrap(True)
        content.addWidget(label)
        meta = QHBoxLayout()
        meta.setSpacing(10)
        lname = next((x["name"] for x in get_lists() if x["id"] == t.get("list")), "")
        if lname and cat != t.get("list"):
            tag = QLabel("☰ " + lname)
            tag.setObjectName("reminderMeta")
            meta.addWidget(tag)
        due = fmt_due(t.get("due", ""))
        if due:
            d = QToolButton()
            d.setObjectName("reminderDue")
            d.setText(due)
            d.setCursor(Qt.CursorShape.PointingHandCursor)
            d.setToolTip("Change due date")
            d.setAutoRaise(False)
            d.clicked.connect(bind(self._edit_due, t["id"]))
            d.setProperty("overdue", due.startswith("Overdue") and not t["done"])
            meta.addWidget(d)
        repeat = t.get("repeat")
        if repeat in ("daily", "weekly"):
            repetition = QLabel("Repeats " + repeat)
            repetition.setObjectName("reminderMeta")
            meta.addWidget(repetition)
        snoozed_until = t.get("snoozed_until")
        if snoozed_until and not t["done"]:
            try:
                snoozed = datetime.fromisoformat(snoozed_until).strftime("Snoozed until %b %d")
            except ValueError:
                snoozed = ""
            if snoozed:
                snooze_label = QLabel(snoozed)
                snooze_label.setObjectName("reminderMeta")
                meta.addWidget(snooze_label)
        if t.get("archived"):
            archived = QLabel("Archived")
            archived.setObjectName("reminderMeta")
            meta.addWidget(archived)
        meta.addStretch(1)
        content.addLayout(meta)
        h.addLayout(content, 1)
        star = QToolButton()
        star.setObjectName("reminderPriority")
        star.setText("❗" if t.get("urgent") else "○")
        star.setToolTip("Urgent" if t.get("urgent") else "Mark urgent")
        star.setFixedSize(26, 26)
        star.clicked.connect(bind(self._urgent, t["id"]))
        h.addWidget(star)
        archive = QToolButton()
        archive.setObjectName("reminderArchive")
        archive.setText("↩" if t.get("archived") else "▣")
        archive.setToolTip(
            "Restore reminder" if t.get("archived") else "Archive reminder")
        archive.setFixedSize(28, 28)
        archive.clicked.connect(bind(self._archive, t["id"]))
        h.addWidget(archive)
        menu_button = QToolButton()
        menu_button.setObjectName("dots")
        menu_button.setText("⋯")
        menu_button.setToolTip("Reminder actions")
        menu_button.clicked.connect(
            lambda _=False, task=t, button=menu_button: self._task_menu(task, button))
        h.addWidget(menu_button)
        delete = QToolButton()
        delete.setObjectName("reminderDelete")
        delete.setText("×")
        delete.setToolTip("Delete reminder")
        delete.setFixedSize(28, 28)
        delete.clicked.connect(bind(self._delete, t["id"]))
        h.addWidget(delete)
        return f

    def _task_context_menu(self, task, row, pos):
        menu = QMenu(self)
        menu.addAction("Edit reminder…", lambda: self._edit_task(task["id"]))
        menu.addAction(
            "Mark incomplete" if task.get("done") else "Mark complete",
            lambda: self._toggle(task["id"], not task.get("done", False)))
        menu.addAction(
            "Mark urgent" if not task.get("urgent") else "Remove priority",
            lambda: self._urgent(task["id"]))
        menu.addAction(
            "Restore reminder" if task.get("archived") else "Archive reminder",
            lambda: self._archive(task["id"]))
        menu.addSeparator()
        menu.addAction("More reminder options…",
                       lambda: self._task_menu(task, row))
        menu.addAction("Delete reminder", lambda: self._delete(task["id"]))
        menu.exec(row.mapToGlobal(pos))

    def _task_menu(self, task, anchor):
        menu = QMenu(self)
        repeat = task.get("repeat", "")
        repeat_menu = menu.addMenu("Repeat")
        for label, value in (("Never", ""), ("Daily", "daily"), ("Weekly", "weekly")):
            action = repeat_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(repeat == value)
            action.triggered.connect(
                lambda _=False, t=task, r=value: self._set_repeat(t["id"], r))
        snooze = menu.addMenu("Snooze")
        for label, seconds in (("1 hour", 3600), ("1 day", 86400), ("1 week", 604800)):
            snooze.addAction(
                label, lambda _=False, tid=task["id"], delay=seconds:
                self._snooze(tid, delay))
        menu.addAction(
            "Edit reminder…", lambda: self._edit_task(task["id"]))
        menu.addAction(
            "Delete reminder", lambda: self._delete(task["id"]))
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomRight()))

    def _set_repeat(self, tid, repeat):
        task = next((t for t in state.TASKS.data if t.get("id") == tid), None)
        if task:
            task["repeat"] = repeat
            state.TASKS.save(origin=self)
            self.reload()

    def _snooze(self, tid, seconds):
        task = next((t for t in state.TASKS.data if t.get("id") == tid), None)
        if task:
            task["snoozed_until"] = (datetime.now() + timedelta(seconds=seconds)).isoformat(
                timespec="seconds")
            task.pop("notified_for", None)
            state.TASKS.save(origin=self)
            self.reload()

    # ---- search widget ---------------------------------------------------
    def open_search(self):
        if self._search_dlg is None:
            self._search_dlg = TaskSearch(self)
        self._search_dlg.refresh()
        self._search_dlg.show()
        self._search_dlg.raise_()
        self._search_dlg.input.setFocus()

    def _toggle(self, tid, on):
        for t in state.TASKS.data:
            if t["id"] == tid:
                if on and t.get("repeat") in ("daily", "weekly"):
                    t["due"] = next_due(t.get("due", ""), t["repeat"])
                    t["done"] = False
                    t.pop("notified_for", None)
                    t.pop("snoozed_until", None)
                else:
                    t["done"] = bool(on)
        state.TASKS.save(origin=self)
        QTimer.singleShot(0, self.reload)

    def _urgent(self, tid):
        for t in state.TASKS.data:
            if t["id"] == tid:
                t["urgent"] = not t.get("urgent")
        state.TASKS.save(origin=self)
        self.reload()

    def _delete(self, tid):
        state.TASKS.data[:] = [t for t in state.TASKS.data if t["id"] != tid]
        state.TASKS.save(origin=self)
        self.reload()

    def _archive(self, tid):
        task = next((task for task in state.TASKS.data
                     if task.get("id") == tid), None)
        if task is None:
            return
        task["archived"] = not task.get("archived", False)
        state.TASKS.save(origin=self)
        self.reload()


class TaskSearch(QDialog):
    """Search widget: matching tasks, matching labels (lists) and statistics."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.setWindowTitle("Search reminders")
        self.resize(460, 520)
        v = QVBoxLayout(self)
        self.input = QLineEdit()
        self.input.setObjectName("pillSearch")
        self.input.setPlaceholderText("Search reminders and lists…")
        self.input.setClearButtonEnabled(True)
        self.input.setFixedHeight(34)
        self.input.textChanged.connect(self.refresh)
        v.addWidget(self.input)
        self.stats = QLabel("")
        self.stats.setObjectName("meta")
        self.stats.setWordWrap(True)
        v.addWidget(self.stats)
        self.labels = QLabel("")
        self.labels.setObjectName("meta")
        self.labels.setWordWrap(True)
        v.addWidget(self.labels)
        self.results = QListWidget()
        self.results.itemActivated.connect(self._go)
        self.results.itemClicked.connect(self._go)
        v.addWidget(self.results, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(tbtn("Close", self.close))
        v.addLayout(row)

    def refresh(self, *_):
        q = self.input.text().lower().strip()
        names = {x["id"]: x["name"] for x in get_lists()}
        hits = [t for t in state.TASKS.data
                if not q or q in t["text"].lower() or q in names.get(t.get("list"), "").lower()]
        today = _today()
        self.results.clear()
        for t in hits[:200]:
            lab = names.get(t.get("list"))
            due = fmt_due(t.get("due", ""))
            meta = " · ".join(x for x in (("☰ " + lab) if lab else "", due,
                                          "Urgent" if t.get("urgent") else "") if x)
            it = QListWidgetItem(("✓ " if t["done"] else "○ ") + short(t["text"], 60)
                                 + (f"\n{meta}" if meta else ""))
            it.setData(Qt.ItemDataRole.UserRole, t.get("list") or "all")
            self.results.addItem(it)
        open_ = [t for t in hits if not t["done"]]
        self.stats.setText(
            f"{len(hits)} match{'es' if len(hits) != 1 else ''} · {len(open_)} open · "
            f"{len(hits) - len(open_)} completed · "
            f"{sum(1 for t in open_ if t.get('urgent'))} urgent · "
            f"{sum(1 for t in open_ if t.get('due') and t['due'] < today)} overdue")
        matched = [n for n in names.values() if not q or q in n.lower()]
        self.labels.setText("Labels: " + (", ".join(matched) if matched else "none"))

    def _go(self, item):
        self.panel.cat = item.data(Qt.ItemDataRole.UserRole)
        self.panel.reload()
