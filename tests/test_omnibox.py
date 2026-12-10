import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


class OmniboxTests(unittest.TestCase):
    def test_calculator_accepts_only_safe_arithmetic(self):
        from rama.omnibox import calculate
        self.assertEqual(calculate("(2 + 3) * 4 / 2"), "10")
        self.assertEqual(calculate("-2 ** 2"), "-4")
        self.assertIsNone(calculate("__import__('os').system('true')"))
        self.assertIsNone(calculate("1 / 0"))
        self.assertIsNone(calculate("2 ** 1000"))

    def test_unit_conversion_checks_dimensions(self):
        from rama.omnibox import convert_units, parse_conversion
        self.assertEqual(convert_units(1, "km", "m"), "1000")
        self.assertEqual(convert_units(32, "F", "C"), "0")
        self.assertIsNone(convert_units(1, "km", "kg"))
        self.assertEqual(parse_conversion("3 miles to km")[:4],
                         ("unit", 3.0, "miles", "km"))
        self.assertIsNone(parse_conversion("2 kg to meters"))

    def test_currency_conversion_uses_cached_usd_rates(self):
        from rama.omnibox import convert_currency, parse_conversion
        query = parse_conversion("10 EUR to USD")
        self.assertEqual(query, ("currency", 10.0, "EUR", "USD"))
        rates = {"rates": {"USD": 1.0, "EUR": 0.8}}
        self.assertEqual(convert_currency(10, "EUR", "USD", rates), "12.5")
        self.assertIsNone(convert_currency(1, "ABC", "USD", rates))

    def test_currency_rate_cache_expires_but_can_be_read_stale(self):
        from rama import omnibox
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "currency_rates.json")
            with mock.patch.object(omnibox, "DATA_DIR", temp_dir):
                omnibox.Repository.write_json(path, {
                    "rates": {"USD": 1, "EUR": 0.8},
                    "fetched_at": 1000,
                    "provider_updated": "Thu, 01 Jan 1970 00:16:40 +0000",
                })
                self.assertIsNone(omnibox.read_rates(now=1000 + omnibox._RATE_TTL + 1))
                self.assertIsNotNone(omnibox.read_rates(
                    now=1000 + omnibox._RATE_TTL + 1, allow_stale=True))


if __name__ == "__main__":
    unittest.main()
