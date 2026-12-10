"""Shared runtime state (set up once in app.py, read everywhere else)."""

S = None                  # QSettings
PROFILE = None            # persistent QWebEngineProfile
PROFILE_ID = None         # stable id for the main persistent profile
PRIVATE_PROFILE = None    # off-the-record profile
BLOCKER = None            # request interceptor (tracker blocker)
PASSWORDS = None
NOTES = TASKS = CLIPS = DOWNLOADS = HISTORY = BOOKMARKS = None
TASK_LISTS = None
WORKSPACES = None
STORES = []
FONT_STATE = {}
CLOSED_TABS = []          # [(url, title)]
THEME = {}
WINDOWS = []
DEFAULT_APP_FONT = None
AUTO_SIGNIN_TIMES = {}
QUITTING = False
PROFILE_BOOK = None          # ProfileBook (browser profiles)
WEB_PROFILES = {}         # id -> QWebEngineProfile (non-default)
DL_HANDLER = None
NEWS = None
SYNC = None                  # SyncManager (background sync)
REMINDERS = None             # ReminderScheduler (due task notifications)
SERVICES = None              # BrowserServices (performance and resource management)
