"""Privacy checks for the bounded blocked-request inspector."""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication


class BlockedRequestInspectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_recent_metadata_is_bounded_and_excludes_full_urls(self):
        from rama.blocker import Blocker
        blocker = Blocker()
        for index in range(205):
            blocker._record_blocked(
                f"tracker{index}.example", "news.example", "ResourceTypeScript")
        records = blocker.recent_blocked()
        self.assertEqual(len(records), 200)
        self.assertEqual(records[0]["request_host"], "tracker5.example")
        self.assertNotIn("url", records[0])
        self.assertNotIn("query", records[0])
        self.assertEqual(blocker.count, 205)

    def test_recent_summary_groups_only_the_bounded_in_memory_sample(self):
        from rama.blocker import Blocker
        blocker = Blocker()
        blocker._record_blocked("cdn.example", "news.example", "Script")
        blocker._record_blocked("cdn.example", "news.example", "Image")
        blocker._record_blocked("ads.example", "shop.example", "Script")

        self.assertEqual(blocker.recent_blocked_summary(), [
            {"first_party_host": "news.example",
             "request_host": "cdn.example", "count": 2},
            {"first_party_host": "shop.example",
             "request_host": "ads.example", "count": 1},
        ])

    def test_tracker_sources_include_more_analytics_and_normalize_custom_domains(self):
        from rama.blocker import Blocker
        blocker = Blocker()
        blocker.configure(True, True, False,
                          "  Example.Tracker.test  \n# comment\ninvalid domain")
        self.assertIn("analytics.tiktok.com", blocker.domains)
        self.assertIn("example.tracker.test", blocker.domains)
        self.assertNotIn("invalid domain", blocker.domains)


if __name__ == "__main__":
    unittest.main()
