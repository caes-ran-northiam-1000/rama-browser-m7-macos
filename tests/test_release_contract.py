import unittest

from rama import __version__
from rama.config import VERSION


class ReleaseContractTests(unittest.TestCase):
    def test_package_version_uses_the_runtime_version(self):
        self.assertEqual(VERSION, "8.0.0")
        self.assertEqual(__version__, VERSION)


if __name__ == "__main__":
    unittest.main()
