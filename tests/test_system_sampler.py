"""Tests for the process-wide system telemetry sampler."""
import unittest

from PySide6.QtWidgets import QApplication

from rama.system_monitor import SystemSampler, sample_system


class SystemSamplerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_sampler_refcounts_subscribers_and_stops_when_idle(self):
        sampler = SystemSampler(interval_ms=200)
        first, second = [], []
        sampler.subscribe(first.append)
        sampler.subscribe(second.append)
        self.assertEqual(sampler.subscriber_count(), 2)
        self.assertTrue(sampler.is_running())
        self.assertTrue(first and second)
        self.assertIsNotNone(sampler.current())

        sampler.unsubscribe(first.append)
        self.assertEqual(sampler.subscriber_count(), 1)
        self.assertTrue(sampler.is_running())
        sampler.unsubscribe(second.append)
        self.assertEqual(sampler.subscriber_count(), 0)
        self.assertFalse(sampler.is_running())

    def test_sampler_emits_the_same_shape_as_sample_system(self):
        expected, _ = sample_system()
        sampler = SystemSampler(interval_ms=200)
        received = []
        sampler.subscribe(received.append)
        sampler.stop()
        self.assertEqual(set(received[0]), set(expected))
        self.assertIn("download", received[0])
        self.assertIn("cpu", received[0])


if __name__ == "__main__":
    unittest.main()
