"""Reduced-motion behavior for Rama's shared UI animation helpers."""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication, QWidget


class ReducedMotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_motion_helpers_finish_immediately_when_reduced_motion_is_enabled(self):
        from rama import motion, state

        class Settings:
            def value(self, key, default=None, type=None):
                result = {"reduce_motion": True}.get(key, default)
                return type(result) if type is not None else result

        original_settings = state.S
        state.S = Settings()
        self.addCleanup(setattr, state, "S", original_settings)
        widget = QWidget()
        self.addCleanup(widget.close)
        reached = []

        with mock.patch.object(motion.QTimer, "singleShot") as single_shot:
            self.assertIsNone(motion.fade_in(widget))
            self.assertIsNone(motion.rise_in(widget))
            self.assertIsNone(motion.animate_value(
                widget, 0, 1, reached.append))
            motion.lift(widget)

        self.assertIsNone(widget.graphicsEffect())
        self.assertEqual(reached, [1.0])
        single_shot.assert_not_called()

    def test_motion_setting_is_not_read_after_qsettings_cpp_object_is_deleted(self):
        from rama import motion, state

        class DeletedSettings:
            def value(self, *_args, **_kwargs):
                raise AssertionError("invalid QSettings wrapper must not be used")

        previous = state.S
        state.S = DeletedSettings()
        self.addCleanup(setattr, state, "S", previous)
        with mock.patch.object(motion.shiboken6, "isValid", return_value=False):
            self.assertFalse(motion._reduced_motion())

    def test_motion_setting_runtime_error_during_qt_shutdown_is_safe(self):
        from rama import motion, state

        class TearingDownSettings:
            def value(self, *_args, **_kwargs):
                raise RuntimeError("C++ object already deleted")

        previous = state.S
        state.S = TearingDownSettings()
        self.addCleanup(setattr, state, "S", previous)
        with mock.patch.object(motion.shiboken6, "isValid", return_value=True):
            self.assertFalse(motion._reduced_motion())

    def test_system_reduced_motion_preference_is_honored(self):
        from rama import motion, state

        class Settings:
            def value(self, key, default=None, type=None):
                result = {"reduce_motion": False}.get(key, default)
                return type(result) if type is not None else result

        previous = state.S
        state.S = Settings()
        self.addCleanup(setattr, state, "S", previous)
        with mock.patch.object(
                motion, "_system_prefers_reduced_motion", return_value=True):
            self.assertTrue(motion._reduced_motion())

    def test_restarting_a_named_motion_stops_the_previous_animation(self):
        from PySide6.QtCore import QVariantAnimation
        from rama.motion import _keep

        widget = QWidget()
        self.addCleanup(widget.close)
        first = QVariantAnimation(widget)
        second = QVariantAnimation(widget)
        _keep(widget, first, key="entrance")
        first.start()
        _keep(widget, second, key="entrance")
        self.assertEqual(first.state(), QVariantAnimation.State.Stopped)
        self.assertIs(widget.__dict__["_motion_anims_by_key"]["entrance"], second)


if __name__ == "__main__":
    unittest.main()
