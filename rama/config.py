"""Constants. Edit these to tweak the look and default behaviour."""

import os
import sys

from PySide6.QtCore import QCoreApplication, QStandardPaths

from .version import VERSION

APP_NAME = "Rama Browser"
ORGANIZATION = "Ran Inc."

# Set metadata before resolving AppDataLocation; modules import these paths before
# QApplication is constructed in app.main().
QCoreApplication.setOrganizationName(ORGANIZATION)
QCoreApplication.setApplicationName(APP_NAME)

MAX_HISTORY = 5000
MAX_CLIPS = 100

# Uniform padding on all sides (left, right, top, bottom)
VIEWPORT_PADDING = 8
LEFT_INSET = 80      # Keep it the same, aligns the controls a little inside which is perfect for the rounded corners and shadows.
TOOLBAR_HEIGHT = 70                # Controls top area height; set to VIEWPORT_PADDING if no toolbar offset is needed
CONTROL_HEIGHT = 36
ADDRESS_WIDTH = 340
ADDRESS_FOCUS_WIDTH = 320

WINDOW_MIN_WIDTH = 1040
WINDOW_MIN_HEIGHT = 560

DEFAULT_FONT_FAMILY = "Helvetica Neue"
DEFAULT_FONT_STYLE = "Regular"
DEFAULT_FONT_SIZE = 16
FONT_SCRIPT_NAME = "rama-font-override"
PW_SCRIPT_NAME = "rama-passwords"

SEARCH_ENGINES = {
    "Google": "https://www.google.com/search?q=",
    "DuckDuckGo": "https://duckduckgo.com/?q=",
    "Bing": "https://www.bing.com/search?q=",
    "Brave": "https://search.brave.com/search?q=",
    "Ecosia": "https://www.ecosia.org/search?q=",
}

SEARCH_ENGINE_HOMEPAGES = {
    "Google": "https://www.google.com/",
    "DuckDuckGo": "https://duckduckgo.com/",
    "Bing": "https://www.bing.com/",
    "Brave": "https://search.brave.com/",
    "Ecosia": "https://www.ecosia.org/",
}

MAC = sys.platform == "darwin"

# Legacy portable-install location, retained for non-destructive migration.
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEGACY_DATA_DIR = os.path.join(ROOT_DIR, "data")
# The benchmark harness supplies isolated paths instead of touching user data.
DATA_DIR = os.environ.get(
    "RAMA_BENCHMARK_DATA_DIR",
    QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppDataLocation))
CACHE_DIR = os.environ.get(
    "RAMA_BENCHMARK_CACHE_DIR",
    QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.CacheLocation))
