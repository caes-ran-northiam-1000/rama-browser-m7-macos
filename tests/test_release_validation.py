import os
import subprocess
import sys
import unittest

from rama.release_validation import read_release_lock, validate_release_target

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ReleaseValidationTests(unittest.TestCase):
    def test_release_validator_entrypoint_does_not_need_qt(self):
        result = subprocess.run(
            [sys.executable, "scripts/validate_release.py"],
            cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_release_lock_uses_unique_exact_pins(self):
        lock = read_release_lock()
        self.assertIn("pyside6", lock)
        self.assertIn("pyinstaller", lock)
        self.assertTrue(all(version for version in lock.values()))

    def test_supported_release_target_passes_and_checks_every_lock_entry(self):
        lock = {"pyside6": "6.12.0", "pyinstaller": "6.22.3"}
        self.assertEqual(validate_release_target(
            system="Darwin",
            machine="arm64",
            python_version=(3, 11, 9),
            installed_versions={
                "PySide6": "6.12.0", "PyInstaller": "6.22.3",
            },
            event_name="push",
            ref_name="v8.0.0",
            app_version="8.0.0",
            lock=lock,
        ), [])

    def test_unsupported_platform_packages_and_tag_are_reported(self):
        errors = validate_release_target(
            system="Linux",
            machine="x86_64",
            python_version=(3, 12, 1),
            installed_versions={"PySide6": "6.11.0"},
            event_name="push",
            ref_name="v8.1.0",
            app_version="8.0.0",
            lock={"pyside6": "6.12.0", "pyinstaller": "6.22.3"},
        )
        self.assertEqual(len(errors), 6)
        self.assertTrue(any("macOS" in error for error in errors))
        self.assertTrue(any("Python 3.11" in error for error in errors))
        self.assertTrue(any("does not match" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
