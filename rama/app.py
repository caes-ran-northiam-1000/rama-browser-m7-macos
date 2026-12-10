"""Application start-up."""
import os
import shlex
import shutil
import sys
import json
import time

from .startup_trace import timed_stage, trace

trace("module.app.import.begin")
trace("import.qtcore.begin")
from PySide6.QtCore import QCoreApplication, QSettings, Qt
trace("import.qtcore.end")
trace("import.qtgui.begin")
from PySide6.QtGui import QGuiApplication
trace("import.qtgui.end")
trace("import.qtwidgets.begin")
from PySide6.QtWidgets import QApplication, QMessageBox
trace("import.qtwidgets.end")

trace("module.app.dependencies.begin")
from . import fonts, state
from .config import (APP_NAME, CACHE_DIR, DATA_DIR, LEGACY_DATA_DIR,
                     MAC, ORGANIZATION, VERSION)
from .news import NewsFeed
from . import recent_tabs
from .repository import Repository, normalize_records
from .security import PasswordStore
from .stores import (BookmarkStore, ClipboardHistory, HistoryStore, JsonStore,
                     flush_all_stores)
from .themes import apply_theme
from .util import home_url, pref_bool, pref_str
trace("module.app.dependencies.end")
trace("module.app.import.end")


def configure_webengine_gpu(settings):
    """Keep hardware rendering enabled by default; honor an explicit opt-out."""
    disabled = settings.value("disable_gpu", False, type=bool)
    if disabled:
        flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
        if "--disable-gpu" not in shlex.split(flags):
            os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (
                f"{flags} --disable-gpu".strip())
    return disabled


def _warn_keychain_fallback(key_status, password_store):
    if not MAC:
        return False
    password_store_available = password_store.available
    keychain_problem = (
        key_status.get("keychain_available") is False
        or key_status.get("keychain_mismatch", False)
        or key_status.get("state") in ("missing", "invalid", "unavailable")
        or password_store.using_local_vault
        or getattr(password_store, "local_error", None) is not None
    )
    if not keychain_problem:
        return False
    if os.environ.get("RAMA_BENCHMARK_SUPPRESS_KEYCHAIN_WARNING") == "1":
        return True

    details = (
        "Rama could not safely use the previous macOS Keychain data. The "
        "existing Keychain and its saved items have not been changed. "
    )
    if password_store.using_local_vault and password_store_available:
        details += (
            "Rama is using its separate encrypted app-local password vault. "
            "Existing Keychain logins are not copied or deleted and "
            "will reappear when Keychain access returns. This fallback is less "
            "protected than the system Keychain. "
        )
    elif password_store.local_error:
        details += (
            "Rama could not open its local password vault. Existing local "
            "vault data was preserved. "
        )
    elif not password_store_available:
        details += (
            "Saved website logins are unavailable because Rama could not open "
            "its app-local vault either. Existing Keychain logins remain "
            "untouched."
        )
    else:
        details += (
            "Clipboard encryption is using a local fallback, which is less "
            "protected than Keychain storage. If encrypted clipboard data "
            "exists without its key, it is preserved and Rama will not replace "
            "that key."
        )
    details += " Unlock or repair the existing Keychain, then restart Rama."
    QMessageBox.warning(None, "System Keychain unavailable", details)
    return True


def _legacy_json_value(settings, key, default):
    if not settings.contains(key):
        return default
    raw = settings.value(key, "", type=str)
    if not raw:
        return default
    value = json.loads(raw)
    if not isinstance(value, type(default)):
        raise ValueError(f"Legacy setting {key!r} has an unexpected format.")
    return value


def _wipe_if_requested():
    """Clear queued WebEngine data before Chromium profiles are opened."""
    if state.S.value("wipe_site_data_on_start", False, type=bool):
        for path in (os.path.join(DATA_DIR, "profile"),
                     os.path.join(DATA_DIR, "profiles")):
            if os.path.islink(path):
                os.remove(path)
            elif os.path.isdir(path):
                shutil.rmtree(path)
        state.S.setValue("wipe_site_data_on_start", False)
        state.S.sync()

    if state.S.value("wipe_cache_on_start", False, type=bool):
        if os.path.islink(CACHE_DIR):
            os.remove(CACHE_DIR)
        elif os.path.isdir(CACHE_DIR):
            shutil.rmtree(CACHE_DIR)
        state.S.setValue("wipe_cache_on_start", False)
        state.S.sync()

    # Compatibility with the previous single-profile cookie/cache flag.
    if state.S.value("wipe_on_start", False, type=bool):
        for path in (os.path.join(DATA_DIR, "profile"), CACHE_DIR):
            shutil.rmtree(path, ignore_errors=True)
        state.S.setValue("wipe_on_start", False)


def _on_quit():
    if state.S.value("full_reset_on_start", False, type=bool):
        state.S.sync()
        return
    if pref_bool("clear_on_exit_history", False):
        state.HISTORY.clear()
    if pref_bool("clear_on_exit_cookies", False):
        state.S.setValue("wipe_site_data_on_start", True)
    if state.SYNC is not None:
        state.SYNC.write_on_quit()
    flush_all_stores()
    state.S.sync()


def _is_within(path, root):
    try:
        return os.path.commonpath((path, root)) == root
    except ValueError:
        return False


def _remove_tree_except(root, keep_paths):
    """Remove app data while retaining selected download files and folders."""
    for entry in os.scandir(root):
        path = entry.path
        if path in keep_paths:
            continue
        if (entry.is_dir(follow_symlinks=False)
                and any(_is_within(keep, path) for keep in keep_paths)):
            _remove_tree_except(path, keep_paths)
        elif entry.is_dir(follow_symlinks=False):
            shutil.rmtree(path)
        elif path not in keep_paths:
            os.remove(path)


def _wipe_all_personal_data_if_requested(settings):
    """Apply a confirmed full reset before any stores or web profiles are opened."""
    if not settings.value("full_reset_on_start", False, type=bool):
        return False

    download_dir = settings.value("dl_dir", "", type=str).strip()
    download_dir = (os.path.abspath(os.path.expanduser(download_dir))
                    if download_dir else "")
    data_root, cache_root = os.path.abspath(DATA_DIR), os.path.abspath(CACHE_DIR)
    preserve_download_dir = next(
        (download_dir for root in (data_root, cache_root)
         if download_dir and _is_within(download_dir, root)), None)
    if preserve_download_dir in (data_root, cache_root):
        raise RuntimeError(
            "The selected download folder is Rama's entire app-data or cache folder. "
            "Move it to a separate folder before resetting so downloaded files can be retained.")
    preserve_paths = set()
    if preserve_download_dir:
        preserve_paths.add(preserve_download_dir)
        resolved = os.path.realpath(preserve_download_dir)
        if resolved != preserve_download_dir:
            preserve_paths.add(resolved)
    downloads_index = os.path.join(data_root, "downloads.json")
    try:
        with open(downloads_index, "r", encoding="utf-8") as stream:
            downloads = json.load(stream)
    except FileNotFoundError:
        downloads = []
    except (OSError, ValueError) as exc:
        raise RuntimeError(
            f"Download records could not be checked before reset: {exc}") from exc
    if not isinstance(downloads, list):
        raise RuntimeError(
            "Download records are invalid; reset stopped to protect downloaded files.")
    for record in downloads:
        if not isinstance(record, dict) or not isinstance(record.get("path"), str):
            continue
        path = os.path.abspath(os.path.expanduser(record["path"]))
        for root in (data_root, cache_root):
            if _is_within(path, root):
                preserve_paths.add(path)
                resolved = os.path.realpath(path)
                if resolved != path:
                    preserve_paths.add(resolved)

    from .security import PasswordStore
    from . import vault

    PasswordStore().clear()
    vault.clear_key()
    vault.clear_sync_secret()
    for path in dict.fromkeys((data_root, cache_root)):
        if os.path.isdir(path):
            if any(_is_within(keep, path) for keep in preserve_paths):
                _remove_tree_except(path, preserve_paths)
            else:
                shutil.rmtree(path)
        elif os.path.exists(path):
            os.remove(path)
        os.makedirs(path, exist_ok=True)

    settings.clear()
    settings.setValue("legacy_migration_disabled", True)
    if preserve_download_dir:
        settings.setValue("dl_dir", preserve_download_dir)
    settings.sync()
    return True


def _migrate_legacy_data_if_requested(settings):
    """Ask before copying project-local data into the current app-data folder."""
    if settings.value("legacy_migration_disabled", False, type=bool) \
            or settings.value("legacy_migration_decided", False, type=bool):
        return False
    source = os.path.abspath(LEGACY_DATA_DIR)
    destination = os.path.abspath(DATA_DIR)
    if source == destination or not os.path.isdir(source):
        settings.setValue("legacy_migration_decided", True)
        settings.sync()
        return False
    answer = QMessageBox.question(
        None, "Migrate existing Rama data?",
        "Rama found data in its previous project-local folder:\n"
        f"{source}\n\n"
        f"Copy files that are missing from the current data folder?\n{destination}\n\n"
        "Existing current files will not be overwritten. The original folder "
        "will be left untouched. If you skip, you can still copy the files "
        "manually later.",
        QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes |
        QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.Yes,
    )
    if answer == QMessageBox.StandardButton.Cancel:
        return None
    if answer == QMessageBox.StandardButton.No:
        settings.setValue("legacy_migration_decided", True)
        settings.sync()
        return False
    Repository.copy_tree_missing(source, destination)
    settings.setValue("legacy_migration_decided", True)
    settings.sync()
    return True


def main():
    trace("app.main.begin")
    app_main_started = time.monotonic()
    startup_started = app_main_started
    benchmark_result = os.environ.get("RAMA_BENCHMARK_RESULT")
    if benchmark_result:
        start_ns = os.environ.get("RAMA_BENCHMARK_START_MONOTONIC_NS")
        if start_ns:
            startup_started = int(start_ns) / 1_000_000_000
    trace("qsettings.configure.begin")
    if benchmark_result:
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(
            QSettings.Format.IniFormat, QSettings.Scope.UserScope, DATA_DIR)
    S = QSettings(ORGANIZATION, "RamaBrowser")
    trace("qsettings.configure.end")
    trace("webengine.gpu.configure.begin")
    gpu_disabled = configure_webengine_gpu(S)
    trace("webengine.gpu.configure.end", disabled=gpu_disabled)
    try:
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    except Exception:
        pass

    trace("qapplication.construct.begin")
    app = QApplication(sys.argv)
    trace("qapplication.construct.end")
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORGANIZATION)
    app.setApplicationVersion(VERSION)
    trace("qapplication.platform", plugin=QApplication.platformName())

    # Chromium reads its environment flags during QtWebEngine initialization.
    # Import WebEngine-backed modules only after the selected flags are set.
    trace("application.modules.import.begin")
    from . import profiles as profiles_mod
    from .browser import BrowserWindow
    from .downloads import DownloadManager
    from .profiles import make_profiles
    trace("application.modules.import.end")

    trace("application.data.initialize.begin")
    state.S = S
    try:
        reset_completed = _wipe_all_personal_data_if_requested(S)
    except (OSError, RuntimeError) as exc:
        QMessageBox.critical(
            None, "Full reset could not finish",
            f"Rama could not remove all local data:\n{exc}\n\n"
            "The reset remains pending. Close Rama and try again.")
        return 1
    if not benchmark_result and not reset_completed:
        try:
            migration = _migrate_legacy_data_if_requested(S)
        except OSError as exc:
            QMessageBox.critical(
                None, "Data migration could not finish",
                f"Rama could not copy the existing data:\n{exc}\n\n"
                "The original folder was left untouched. Restart Rama to retry.")
            return 1
        if migration is None:
            return 0
    with timed_stage("data.recent_tabs.load"):
        recent_tabs.load()
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(CACHE_DIR, exist_ok=True)
    # Provision Rama's app-scoped clipboard encryption key on first launch.
    # Existing encrypted data with a missing key is preserved; vault.cipher()
    # intentionally refuses to mint a replacement in that case.
    from . import vault
    defer_key_provisioning = (
        benchmark_result
        and os.environ.get("RAMA_BENCHMARK_TRACE_STARTUP") == "1"
        and os.environ.get("RAMA_BENCHMARK_SKIP_CLIPBOARD_KEY_PROVISION")
        == "1"
    )
    if defer_key_provisioning:
        trace("clipboard.vault_cipher.initialize.skipped",
              reason="controlled_benchmark")
    else:
        with timed_stage("clipboard.vault_cipher.initialize"):
            vault.cipher()
    session_path = os.path.join(DATA_DIR, "session.json")
    if not os.path.exists(session_path):
        Repository.write_json(
            session_path, _legacy_json_value(S, "session", []))
    _wipe_if_requested()

    state.DEFAULT_APP_FONT = app.font()
    fonts.load_font_state()
    fonts.apply_ui_font()

    with timed_stage("data.stores.initialize"):
        state.HISTORY = HistoryStore()
        state.BOOKMARKS = BookmarkStore()
        state.NOTES = JsonStore("notes.json", [])
        state.WORKSPACES = JsonStore("workspaces.json", [])
        state.TASK_LISTS = JsonStore("task_lists.json", [])
        if not os.path.exists(state.TASK_LISTS.path) \
                or not isinstance(state.TASK_LISTS.data, list):
            state.TASK_LISTS.data = _legacy_json_value(S, "task_lists", [])
            state.TASK_LISTS.save(notify=False)
            state.TASK_LISTS.flush()
        if S.contains("task_lists"):
            S.remove("task_lists")
            S.sync()
        state.TASKS = JsonStore(
            "tasks.json", [], id_references=state.TASK_LISTS.id_mapping)
    trace("state.stores.initialize.end")
    for st in (state.NOTES, state.TASKS):
        if not isinstance(st.data, list):
            st.data = []
    from .reminders import ReminderScheduler
    state.REMINDERS = ReminderScheduler()
    with timed_stage("clipboard.history.initialize"):
        state.CLIPS = ClipboardHistory()
    if state.CLIPS.store._load_error is not None:
        QMessageBox.warning(
            None, "Clipboard history unavailable",
            f"{state.CLIPS.store._load_error}\n\nThe encrypted clipboard file "
            "has been preserved and will not be overwritten. Restore the matching "
            "clipboard encryption key or recover it from a verified encrypted backup.")
    if state.CLIPS.image_migration_errors:
        QMessageBox.warning(
            None, "Clipboard image migration incomplete",
            "Some clipboard images could not be encrypted. Their original files "
            "were preserved; see Your Rama → Data & Keys for the affected status.")
    state.DOWNLOADS = DownloadManager()
    with timed_stage("clipboard.key_status"):
        key_status = vault.cipher_status()
    with timed_stage("password_store.initialize"):
        state.PASSWORDS = PasswordStore(
            keychain_available=key_status.get("keychain_available"))
    trace("password_store.initialize.result",
          using_local_vault=state.PASSWORDS.using_local_vault)
    _warn_keychain_fallback(key_status, state.PASSWORDS)
    trace("application.data.initialize.end")

    apply_theme()
    try:      # follow the OS theme live when set to "system"
        QGuiApplication.styleHints().colorSchemeChanged.connect(
            lambda *_: pref_str("theme", "system") == "system" and apply_theme())
    except Exception:
        pass
    trace("webengine.profiles.initialize.begin")
    make_profiles(state.DOWNLOADS.handle)
    trace("webengine.profiles.initialize.end")
    from .services import BrowserServices
    trace("services.initialize.begin")
    state.SERVICES = BrowserServices(app)
    state.NEWS = NewsFeed()
    from .sync_ui import SyncManager
    state.SYNC = SyncManager()
    state.SYNC.start()
    trace("services.initialize.end")
    book = profiles_mod.book()
    app.aboutToQuit.connect(_on_quit)
    app.aboutToQuit.connect(state.SERVICES.stop)

    startup = pref_str("startup", "Restore last session")
    session = Repository.read_json(session_path, [])
    if isinstance(session, list):
        for snapshot in session:
            if isinstance(snapshot, dict):
                old_profile_id = snapshot.get("profile")
                if old_profile_id != "default":
                    snapshot["profile"] = book.store.id_mapping.get(
                        old_profile_id, old_profile_id)
        normalized_session = normalize_records(session)
        if normalized_session != session:
            session = normalized_session
            Repository.write_json(session_path, session)
    if S.contains("session") and os.path.exists(session_path):
        S.remove("session")
        S.sync()
    cli_urls = [a for a in sys.argv[1:] if not a.startswith("-")]

    first = None
    unlocked_profiles = set()

    def profile_unlocked(profile_id):
        profile = book.get(profile_id or "default")
        if profile["id"] in unlocked_profiles:
            return True
        from .profile_access import request_unlock
        trace("profile.unlock.begin", profile_id=profile["id"])
        unlocked = request_unlock(profile)
        trace("profile.unlock.end", profile_id=profile["id"],
              unlocked=unlocked)
        if unlocked:
            unlocked_profiles.add(profile["id"])
            return True
        return False

    if startup == "Restore last session" and session and not cli_urls:
        for snap in session:
            profile_id = snap.get("profile")
            if profile_id not in [p["id"] for p in book.items()]:
                profile_id = None
            if not profile_unlocked(profile_id or "default"):
                continue
            trace("browser.window.construct.begin", mode="restore")
            w = BrowserWindow(blank=True, session=snap, profile_id=profile_id)
            trace("browser.window.construct.end", mode="restore")
            first = first or w
    elif startup in ("Search engine homepage", "Home page") and not cli_urls:
        if profile_unlocked("default"):
            trace("browser.window.construct.begin", mode="homepage")
            first = BrowserWindow(blank=True)
            trace("browser.window.construct.end", mode="homepage")
            first.add_tab(url=home_url())
    else:
        if profile_unlocked("default"):
            trace("browser.window.construct.begin", mode="default")
            first = BrowserWindow(blank=bool(cli_urls))
            trace("browser.window.construct.end", mode="default")
            for url in cli_urls:
                first.add_tab(url=url)

    if benchmark_result and first is not None:
        from .benchmarking import StartupBenchmarkProbe
        first._benchmark_skip_pending = True
        trace("benchmark.probe.install.begin")
        probe = StartupBenchmarkProbe(
            app, first, benchmark_result, startup_started, gpu_disabled,
            app_main_started_at=app_main_started,
        )
        app._rama_benchmark_probe = probe
        trace("benchmark.probe.install.end")
    elif book.first_run and first is not None:
        from .profile_ui import first_run_setup
        first_run_setup(first)
    if first is not None and not benchmark_result:
        from .sync_ui import maybe_onboard
        maybe_onboard(first)
    trace("qt.eventloop.exec.begin")
    exit_code = app.exec()
    trace("qt.eventloop.exec.end", exit_code=exit_code)
    return exit_code
