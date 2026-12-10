"""Due-reminder notifications and recurring task date helpers."""
from datetime import date, datetime, timedelta

from PySide6.QtCore import QObject, QTimer

from . import state
from .notify import notify


def next_due(due, repeat, today=None):
    """Return the next recurrence date strictly after today."""
    try:
        current = date.fromisoformat(due)
    except (TypeError, ValueError):
        current = today or date.today()
    today = today or date.today()
    step = {"daily": 1, "weekly": 7}.get(repeat)
    if step is None:
        return due
    while current <= today:
        current += timedelta(days=step)
    return current.isoformat()


class ReminderScheduler(QObject):
    """Polls persistent tasks and notifies once per due date."""

    def __init__(self, parent=None, interval_ms=30_000):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setInterval(interval_ms)
        self.timer.timeout.connect(self.check)
        self.timer.start()
        self.check()

    def check(self, now=None):
        tasks = getattr(state, "TASKS", None)
        if tasks is None or not isinstance(tasks.data, list):
            return
        now = now or datetime.now().astimezone()
        if now.tzinfo is None:
            now = now.astimezone()
        today = now.date().isoformat()
        changed = False
        for task in tasks.data:
            if task.get("done") or not task.get("due") or task["due"] > today:
                continue
            snooze = task.get("snoozed_until")
            if snooze:
                try:
                    snoozed_until = datetime.fromisoformat(snooze)
                    if snoozed_until.tzinfo is None:
                        snoozed_until = snoozed_until.astimezone()
                    if snoozed_until > now:
                        continue
                except (TypeError, ValueError):
                    task.pop("snoozed_until", None)
                    changed = True
            due_key = task.get("due")
            if task.get("notified_for") == due_key:
                continue
            notify("Reminder due", task.get("text") or "A reminder is due")
            task["notified_for"] = due_key
            task.pop("snoozed_until", None)
            changed = True
        if changed:
            tasks.save(notify=False)
