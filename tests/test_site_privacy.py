"""Focused tests for per-site privacy override resolution."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace

from PySide6.QtCore import QUrl

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


class SitePrivacyTests(unittest.TestCase):
    def test_protection_policy_is_versioned_and_states_limits(self):
        from rama.blocker import (
            PRIVACY_PROTECTION_POLICY,
            PRIVACY_PROTECTION_POLICY_VERSION,
        )

        self.assertEqual(PRIVACY_PROTECTION_POLICY_VERSION, 1)
        self.assertIn("not block main-frame navigation", PRIVACY_PROTECTION_POLICY)
        self.assertIn("advisory", PRIVACY_PROTECTION_POLICY)
        self.assertIn("never full URLs", PRIVACY_PROTECTION_POLICY)

    def test_profile_storage_uses_per_id_directories_and_migrates_without_overwrite(self):
        from rama import profiles

        with tempfile.TemporaryDirectory() as root:
            data = os.path.join(root, "data")
            cache = os.path.join(root, "cache")
            os.makedirs(os.path.join(data, "profile"))
            os.makedirs(os.path.join(cache, "secondary"))
            with open(os.path.join(data, "profile", "cookies"), "w") as stream:
                stream.write("legacy")
            with open(os.path.join(cache, "main-cache"), "w") as stream:
                stream.write("legacy cache")
            with open(os.path.join(cache, "secondary", "secondary-cache"), "w") as stream:
                stream.write("secondary cache")
            main_cache = os.path.join(cache, "profiles", "main")
            os.makedirs(main_cache)
            with open(os.path.join(main_cache, "kept-cache"), "w") as stream:
                stream.write("newer")

            with mock.patch.object(profiles, "DATA_DIR", data), \
                    mock.patch.object(profiles, "CACHE_DIR", cache):
                profiles._migrate_profile_storage(["main", "secondary"])
                self.assertEqual(profiles.profile_data_path("main"),
                                 os.path.join(data, "profiles", "main"))
                self.assertEqual(profiles.profile_cache_path("secondary"),
                                 os.path.join(cache, "profiles", "secondary"))
                with open(os.path.join(data, "profiles", "main", "cookies")) as stream:
                    self.assertEqual(stream.read(), "legacy")
                with open(os.path.join(main_cache, "main-cache")) as stream:
                    self.assertEqual(stream.read(), "legacy cache")
                with open(os.path.join(main_cache, "kept-cache")) as stream:
                    self.assertEqual(stream.read(), "newer")
                with open(os.path.join(
                        cache, "profiles", "secondary", "secondary-cache")) as stream:
                    self.assertEqual(stream.read(), "secondary cache")
                with self.assertRaises(ValueError):
                    profiles.profile_data_path("../outside")

    def test_spellchecking_requires_a_real_bdic_dictionary(self):
        from rama import profiles

        with tempfile.TemporaryDirectory() as directory:
            self.assertFalse(profiles._is_dictionary_directory(directory))
            dictionary = os.path.join(directory, "en-US.bdic")
            with open(dictionary, "wb") as stream:
                stream.write(b"test")
            self.assertTrue(profiles._is_dictionary_directory(directory))
            with mock.patch.dict(
                    os.environ, {"QTWEBENGINE_DICTIONARIES_PATH": directory}):
                self.assertEqual(
                    profiles.find_webengine_dictionaries(),
                    os.path.abspath(directory))
            with mock.patch.object(
                    profiles, "WEBENGINE_DICTIONARIES", ""):
                class Profile:
                    def setSpellCheckEnabled(self, enabled):
                        raise AssertionError("spellchecking has no dictionary")

                profile = Profile()
                self.assertFalse(profiles.configure_spellchecking(profile))
            with mock.patch.object(
                    profiles, "WEBENGINE_DICTIONARIES", directory):
                class Profile:
                    enabled = None

                    def setSpellCheckEnabled(self, enabled):
                        self.enabled = enabled

                profile = Profile()
                self.assertTrue(profiles.configure_spellchecking(profile))
                self.assertTrue(profile.enabled)

    def test_invalid_dictionary_override_is_removed_when_no_dictionary_exists(self):
        from rama import profiles

        with tempfile.TemporaryDirectory() as directory:
            missing = os.path.join(directory, "missing")
            with mock.patch.dict(
                    os.environ, {"QTWEBENGINE_DICTIONARIES_PATH": missing}):
                with mock.patch.object(
                        profiles.QLibraryInfo, "path", return_value=missing):
                    self.assertEqual(profiles.find_webengine_dictionaries(), "")
                self.assertNotIn("QTWEBENGINE_DICTIONARIES_PATH", os.environ)

    def test_hostname_and_inherited_overrides(self):
        from rama.site_privacy import (
            effective_option, hostname_for_url, with_site_override,
        )

        self.assertEqual(hostname_for_url("https://Sub.Example.test/path"), "sub.example.test")
        initial = {"example.test": {"fingerprint": True}}
        updated = with_site_override(initial, "sub.example.test", "fingerprint", False)
        self.assertTrue(initial["example.test"]["fingerprint"])
        self.assertFalse(effective_option(updated, "sub.example.test", "fingerprint", True))
        self.assertTrue(effective_option(updated, "other.example.test", "fingerprint", False))

    def test_fingerprint_script_respects_most_specific_site_override(self):
        from rama.profiles import fingerprint_script

        rules = {
            "example.test": {"fingerprint": True},
            "private.example.test": {"fingerprint": False},
        }
        with mock.patch("rama.profiles.pref_json", return_value=rules), \
             mock.patch("rama.profiles.pref_bool", return_value=False):
            script = fingerprint_script()

        expected_sites = {"example.test": True, "private.example.test": False}
        self.assertIn(f"const sites={json.dumps(expected_sites)}", script)
        self.assertIn("domain.length>specificity", script)
        self.assertIn("if(!protection) return", script)
        self.assertNotIn("hosts.some", script)

    def test_cookie_policy_blocks_third_party_by_default_and_allows_site_override(self):
        from rama.profiles import cookie_allowed

        self.assertTrue(cookie_allowed(False, "shop.example.test"))
        self.assertFalse(cookie_allowed(True, "shop.example.test"))
        self.assertTrue(cookie_allowed(
            True, "shop.example.test", site_overrides={
                "example.test": {"block_third_party_cookies": False}}))
        self.assertFalse(cookie_allowed(
            True, "shop.example.test", block_third_party=False,
            site_overrides={
                "example.test": {"block_third_party_cookies": True}}))

    def test_cookie_filter_callback_applies_global_per_site_and_private_rules(self):
        from rama import profiles
        request = SimpleNamespace(
            thirdParty=True, firstPartyUrl=QUrl("https://shop.example.test/"))
        with mock.patch.object(profiles, "_block_third_party_cookies", True), \
             mock.patch.object(profiles, "_cookie_site_overrides", {}):
            self.assertFalse(profiles._cookie_filter_request(request))
            self.assertFalse(profiles._cookie_filter_request(request, private=True))
        with mock.patch.object(profiles, "_block_third_party_cookies", True), \
             mock.patch.object(profiles, "_cookie_site_overrides", {
                 "example.test": {"block_third_party_cookies": False}}):
            self.assertTrue(profiles._cookie_filter_request(request))
            self.assertFalse(profiles._cookie_filter_request(request, private=True))

    def test_fingerprint_script_masks_webgl_renderer_values(self):
        from rama.profiles import fingerprint_script

        with mock.patch("rama.profiles.pref_json", return_value={}), \
             mock.patch("rama.profiles.pref_bool", return_value=True):
            script = fingerprint_script()

        self.assertIn("hardwareConcurrency:4", script)
        self.assertIn("deviceMemory:8", script)
        self.assertIn("Generic GPU Vendor", script)
        self.assertIn("Generic WebGL Renderer", script)
        self.assertIn("maskWebGL(WebGL2RenderingContext.prototype)", script)


if __name__ == "__main__":
    unittest.main()
