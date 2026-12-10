"""Native notifications and sounds (macOS: Notification Center + system sounds)."""
import os
import shutil
import subprocess
import sys

from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from .config import APP_NAME, MAC

_tray = None


def notification_guidance():
    """Explain where to enable notifications if the operating system blocks them."""
    if MAC:
        return ("If reminders do not appear, allow notifications for Rama Browser "
                "in System Settings > Notifications.")
    if sys.platform == "win32":
        return ("If reminders do not appear, allow app notifications in "
                "Windows Settings > System > Notifications.")
    return ("If reminders do not appear, check notification permissions and the "
            "notification service provided by your desktop environment.")


def _esc(s):
    return str(s).replace("\\", "\\\\").replace('"', '\\"')[:400]


def play_sound(name="Glass"):
    """Play a macOS system sound (non-blocking). Falls back to the Qt beep."""
    path = f"/System/Library/Sounds/{name}.aiff"
    if MAC and os.path.exists(path) and shutil.which("afplay"):
        subprocess.Popen(["afplay", path], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    else:
        QApplication.beep()


def notify(title, body="", sound=False):
    """Show a native on-device notification."""
    if MAC:
        tn = shutil.which("terminal-notifier")
        try:
            if tn:
                subprocess.Popen([tn, "-title", title, "-message", body or " ",
                                  "-group", APP_NAME] + (["-sound", "Glass"] if sound else []))
            else:
                script = f'display notification "{_esc(body)}" with title "{_esc(title)}"'
                if sound:
                    script += ' sound name "Glass"'
                subprocess.Popen(["osascript", "-e", script])
            return
        except Exception:
            pass
    global _tray
    if QSystemTrayIcon.isSystemTrayAvailable():
        if _tray is None:
            _tray = QSystemTrayIcon(QApplication.instance().windowIcon())
            _tray.show()
        _tray.showMessage(title, body)


def install_web_presenter(profile):
    """Route the JS Notification API of a web profile to native notifications."""
    def present(n):
        notify(n.title() or APP_NAME, n.message() or "")
        try:
            n.show()
        except Exception:
            pass
    try:
        profile.setNotificationPresenter(present)
    except Exception:
        pass


def speak(text):
    """Read text aloud with the macOS speech synthesizer."""
    stop_speaking()
    if MAC and text.strip():
        global _say
        _say = subprocess.Popen(["say", text[:20000]])


_say = None


def stop_speaking():
    global _say
    if _say and _say.poll() is None:
        _say.terminate()
    _say = None


def look_up(text):
    """Open macOS Dictionary (Look Up) for a word or phrase."""
    from urllib.parse import quote
    if MAC:
        subprocess.Popen(["open", "dict://" + quote(text[:200])])
