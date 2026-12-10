"""Registry of panels that can be opened from a browser window."""

from .clipboard_panel import ClipboardPanel
from .account_panel import UserPanel
from .docviewer import DocumentViewer
from .notes_panel import NotesPanel
from .panels import DownloadsPanel
from .settings_panel import SettingsPanel
from .tasks_panel import TasksPanel


PANELS = {
    "notes": NotesPanel,
    "tasks": TasksPanel,
    "clips": ClipboardPanel,
    "downloads": DownloadsPanel,
    "settings": SettingsPanel,
    "user": UserPanel,
    "docs": DocumentViewer,
}
