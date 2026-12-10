"""Startup configuration tests that do not create a browser window."""
import os
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


class _Settings:
    def __init__(self, values=None):
        self.values = values or {}

    def value(self, key, default=None, type=None):
        result = self.values.get(key, default)
        return type(result) if type is not None else result

    def setValue(self, key, value):
        self.values[key] = value

    def clear(self):
        self.values.clear()

    def sync(self):
        pass


class AppStartupTests(unittest.TestCase):
    def test_keychain_fallback_warns_without_replacing_existing_items(self):
        from rama import app

        with (
            mock.patch.object(app, "MAC", True),
            mock.patch.object(app.QMessageBox, "warning") as warning,
        ):
            self.assertTrue(app._warn_keychain_fallback(
                {"state": "available", "source": "file",
                 "keychain_available": False},
                SimpleNamespace(
                    available=True, using_local_vault=True, local_error=None)))

        warning.assert_called_once()
        self.assertIn("existing Keychain", warning.call_args.args[2])

    def test_available_keychain_does_not_show_fallback_warning(self):
        from rama import app

        with (
            mock.patch.object(app, "MAC", True),
            mock.patch.object(app.QMessageBox, "warning") as warning,
        ):
            self.assertFalse(app._warn_keychain_fallback(
                {"state": "available", "source": "file",
                 "keychain_available": True},
                SimpleNamespace(
                    available=True, using_local_vault=False, local_error=None)))

        warning.assert_not_called()

    def test_benchmark_suppresses_only_the_keychain_warning_dialog(self):
        from rama import app

        with (
            mock.patch.object(app, "MAC", True),
            mock.patch.object(app.QMessageBox, "warning") as warning,
            mock.patch.dict(
                os.environ, {"RAMA_BENCHMARK_SUPPRESS_KEYCHAIN_WARNING": "1"}),
        ):
            self.assertTrue(app._warn_keychain_fallback(
                {"state": "available", "source": "file",
                 "keychain_available": False},
                SimpleNamespace(
                    available=True, using_local_vault=True, local_error=None)))

        warning.assert_not_called()

    def test_importing_startup_module_does_not_initialize_webengine(self):
        code = (
            "import sys; import rama.app; "
            "assert 'PySide6.QtWebEngineCore' not in sys.modules; "
            "assert 'PySide6.QtWebEngineWidgets' not in sys.modules"
        )
        result = subprocess.run(
            [sys.executable, "-c", code], cwd=ROOT, capture_output=True,
            text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_macos_keeps_gpu_acceleration_enabled_by_default(self):
        from rama.app import configure_webengine_gpu

        with mock.patch.dict(os.environ, {"QTWEBENGINE_CHROMIUM_FLAGS": ""}):
            self.assertFalse(configure_webengine_gpu(_Settings()))
            self.assertEqual(os.environ["QTWEBENGINE_CHROMIUM_FLAGS"], "")

    def test_explicit_acceleration_preference_is_respected(self):
        from rama.app import configure_webengine_gpu

        with mock.patch.dict(os.environ, {"QTWEBENGINE_CHROMIUM_FLAGS": ""}):
            self.assertFalse(configure_webengine_gpu(
                _Settings({"disable_gpu": False})))
            self.assertEqual(os.environ["QTWEBENGINE_CHROMIUM_FLAGS"], "")

    def test_non_macos_default_keeps_gpu_acceleration(self):
        from rama.app import configure_webengine_gpu

        with mock.patch.dict(os.environ, {"QTWEBENGINE_CHROMIUM_FLAGS": ""}):
            self.assertFalse(configure_webengine_gpu(_Settings()))
            self.assertEqual(os.environ["QTWEBENGINE_CHROMIUM_FLAGS"], "")

    def test_existing_disable_flag_is_not_duplicated(self):
        from rama.app import configure_webengine_gpu

        flags = "--disable-gpu --disable-features=SomeFeature"
        with mock.patch.dict(os.environ, {"QTWEBENGINE_CHROMIUM_FLAGS": flags}):
            self.assertTrue(configure_webengine_gpu(
                _Settings({"disable_gpu": True})))
            self.assertEqual(os.environ["QTWEBENGINE_CHROMIUM_FLAGS"], flags)

    def test_full_reset_wipes_local_dirs_and_blocks_legacy_migration(self):
        import tempfile
        from pathlib import Path
        from rama import app

        with tempfile.TemporaryDirectory() as root:
            data_dir = Path(root) / "data"
            cache_dir = Path(root) / "cache"
            data_dir.mkdir()
            cache_dir.mkdir()
            (data_dir / "notes.json").write_text("personal")
            downloads = data_dir / "user-downloads"
            downloads.mkdir()
            (downloads / "user-file.zip").write_text("keep")
            tracked_download = data_dir / "saved-in-app-data.zip"
            tracked_download.write_text("keep too")
            (data_dir / "downloads.json").write_text(
                '[{"path":"' + str(tracked_download) + '","state":"done"}]')
            (cache_dir / "cookies").write_text("personal")
            settings = _Settings({
                "full_reset_on_start": True,
                "dl_dir": str(downloads),
            })
            with (
                mock.patch.object(app, "DATA_DIR", str(data_dir)),
                mock.patch.object(app, "CACHE_DIR", str(cache_dir)),
                mock.patch("rama.security.PasswordStore.clear"),
                mock.patch("rama.vault.clear_key"),
                mock.patch("rama.vault.clear_sync_secret"),
            ):
                self.assertTrue(app._wipe_all_personal_data_if_requested(settings))

            self.assertEqual(set(data_dir.iterdir()), {downloads, tracked_download})
            self.assertEqual((downloads / "user-file.zip").read_text(), "keep")
            self.assertEqual(tracked_download.read_text(), "keep too")
            self.assertEqual(list(cache_dir.iterdir()), [])
            self.assertTrue(settings.values["legacy_migration_disabled"])
            self.assertEqual(settings.values["dl_dir"], str(downloads))
            self.assertNotIn("full_reset_on_start", settings.values)

    def test_full_reset_refuses_to_delete_the_entire_download_folder(self):
        import tempfile
        from pathlib import Path
        from rama import app

        with tempfile.TemporaryDirectory() as root:
            data_dir, cache_dir = Path(root) / "data", Path(root) / "cache"
            data_dir.mkdir()
            cache_dir.mkdir()
            (data_dir / "notes.json").write_text("personal")
            settings = _Settings({
                "full_reset_on_start": True,
                "dl_dir": str(data_dir),
            })
            with mock.patch.object(app, "DATA_DIR", str(data_dir)), \
                    mock.patch.object(app, "CACHE_DIR", str(cache_dir)), \
                    mock.patch("rama.security.PasswordStore.clear") as clear_passwords:
                with self.assertRaisesRegex(RuntimeError, "download folder"):
                    app._wipe_all_personal_data_if_requested(settings)
            clear_passwords.assert_not_called()
            self.assertTrue((data_dir / "notes.json").exists())

    def test_legacy_migration_requires_consent_and_preserves_source(self):
        import tempfile
        from pathlib import Path
        from PySide6.QtWidgets import QMessageBox
        from rama import app

        with tempfile.TemporaryDirectory() as root:
            source, destination = Path(root) / "legacy", Path(root) / "current"
            source.mkdir()
            destination.mkdir()
            (source / "notes.json").write_text("legacy")
            (destination / "newer.json").write_text("current")
            settings = _Settings()
            with mock.patch.object(app, "LEGACY_DATA_DIR", str(source)), \
                    mock.patch.object(app, "DATA_DIR", str(destination)), \
                    mock.patch.object(
                        app.QMessageBox, "question",
                        return_value=QMessageBox.StandardButton.No) as question:
                self.assertFalse(app._migrate_legacy_data_if_requested(settings))
                question.assert_called_once()
            self.assertFalse((destination / "notes.json").exists())
            self.assertEqual((source / "notes.json").read_text(), "legacy")
            self.assertTrue(settings.values["legacy_migration_decided"])

            settings = _Settings()
            with mock.patch.object(app, "LEGACY_DATA_DIR", str(source)), \
                    mock.patch.object(app, "DATA_DIR", str(destination)), \
                    mock.patch.object(
                        app.QMessageBox, "question",
                        return_value=QMessageBox.StandardButton.Yes):
                self.assertTrue(app._migrate_legacy_data_if_requested(settings))
            self.assertEqual((destination / "notes.json").read_text(), "legacy")
            self.assertEqual((destination / "newer.json").read_text(), "current")
            self.assertEqual((source / "notes.json").read_text(), "legacy")

    def test_cancelled_migration_does_not_record_a_decision(self):
        from PySide6.QtWidgets import QMessageBox
        from rama import app

        settings = _Settings()
        with mock.patch.object(app.os.path, "isdir", return_value=True), \
                mock.patch.object(app, "LEGACY_DATA_DIR", "/legacy"), \
                mock.patch.object(app, "DATA_DIR", "/current"), \
                mock.patch.object(
                    app.QMessageBox, "question",
                    return_value=QMessageBox.StandardButton.Cancel):
            self.assertIsNone(app._migrate_legacy_data_if_requested(settings))
        self.assertNotIn("legacy_migration_decided", settings.values)

    def test_site_data_wipe_covers_named_profiles_and_keeps_cache_separate(self):
        import tempfile
        from pathlib import Path
        from rama import app, state

        old_settings = state.S
        try:
            with tempfile.TemporaryDirectory() as root:
                data_dir, cache_dir = Path(root) / "data", Path(root) / "cache"
                (data_dir / "profile").mkdir(parents=True)
                (data_dir / "profiles" / "named-id").mkdir(parents=True)
                (data_dir / "profiles.json").write_text("profile metadata")
                (cache_dir / "named-id").mkdir(parents=True)
                (cache_dir / "named-id" / "cache").write_text("cached")
                state.S = _Settings({"wipe_site_data_on_start": True})
                with mock.patch.object(app, "DATA_DIR", str(data_dir)), \
                        mock.patch.object(app, "CACHE_DIR", str(cache_dir)):
                    app._wipe_if_requested()

                self.assertFalse((data_dir / "profile").exists())
                self.assertFalse((data_dir / "profiles").exists())
                self.assertTrue((data_dir / "profiles.json").exists())
                self.assertTrue((cache_dir / "named-id" / "cache").exists())
                self.assertFalse(state.S.values["wipe_site_data_on_start"])

                state.S.setValue("wipe_cache_on_start", True)
                with mock.patch.object(app, "DATA_DIR", str(data_dir)), \
                        mock.patch.object(app, "CACHE_DIR", str(cache_dir)):
                    app._wipe_if_requested()
                self.assertFalse(cache_dir.exists())
        finally:
            state.S = old_settings


if __name__ == "__main__":
    unittest.main()
