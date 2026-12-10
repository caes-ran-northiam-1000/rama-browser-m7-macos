"""Tracker / ad blocker, Do-Not-Track header and optional HTTPS upgrade.

interceptRequest runs on Chromium's IO thread, so it only touches plain
Python attributes (never Qt widgets or QSettings)."""
import threading
import time
import re
from collections import deque

from PySide6.QtCore import QUrl
from PySide6.QtWebEngineCore import (QWebEngineUrlRequestInfo,
                                     QWebEngineUrlRequestInterceptor)

TRACKER_DOMAINS = """
doubleclick.net googlesyndication.com googleadservices.com google-analytics.com
googletagmanager.com googletagservices.com adservice.google.com 2mdn.net
scorecardresearch.com quantserve.com adnxs.com taboola.com outbrain.com
criteo.com criteo.net rubiconproject.com pubmatic.com openx.net adsrvr.org
amazon-adsystem.com moatads.com hotjar.com mixpanel.com fullstory.com
mouseflow.com crazyegg.com chartbeat.net ads.twitter.com analytics.twitter.com
bat.bing.com clarity.ms adform.net casalemedia.com smartadserver.com
advertising.com zedo.com yieldmo.com teads.tv ads.linkedin.com
sharethrough.com media.net bidswitch.net contextweb.com lijit.com
servedby-buysellads.com adroll.com permutive.com demdex.net krxd.net
bluekai.com agkn.com mathtag.com tapad.com id5-sync.com
segment.io cdn.segment.com api.segment.io analytics.tiktok.com
connect.facebook.net pixel.facebook.com px.ads.linkedin.com
sc-static.net tr.snapchat.com analytics.pinterest.com
api2.branch.io app-measurement.com google-analytics.com
heapanalytics.com pendo.io cdn.amplitude.com api.amplitude.com
events.launchdarkly.com bat.bing.com stats.g.doubleclick.net
ads.yahoo.com analytics.yahoo.com tags.tiqcdn.com
""".split()

PRIVACY_PROTECTION_POLICY_VERSION = 1
PRIVACY_PROTECTION_POLICY = (
    "Version 1: tracker blocking filters matching third-party subresource requests "
    "from the built-in domain list and the user's optional custom list; it does not "
    "block main-frame navigation or guarantee that all trackers are detected. "
    "Third-party cookies are blocked by default, with site exceptions in regular "
    "profiles; Incognito always blocks them. Do Not Track is sent as a request "
    "header and is advisory. HTTPS-only upgrades are off by default and apply to "
    "eligible top-level HTTP navigations. Fingerprint reduction is off by default "
    "and changes only selected navigator and WebGL signals. The bounded in-memory "
    "privacy log stores timestamps, hosts, and resource types, never full URLs; "
    "it is discarded when the app exits."
)

_SKIP_UPGRADE = ("localhost", "127.0.0.1", "::1")


def _host_match(host, domains):
    while host:
        if host in domains:
            return True
        _, _, host = host.partition(".")
    return False


def _normalize_domain(domain):
    domain = str(domain or "").strip().lower().rstrip(".")
    if domain.startswith("*."):
        domain = domain[2:]
    try:
        domain = domain.encode("idna").decode("ascii")
    except UnicodeError:
        return ""
    if len(domain) > 253 or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in domain.split(".")):
        return ""
    return domain


class Blocker(QWebEngineUrlRequestInterceptor):

    def __init__(self):
        super().__init__()
        self.block_trackers = True
        self.dnt = True
        self.https_only = False
        self.domains = set(TRACKER_DOMAINS)
        self.site_overrides = {}
        self.count = 0
        self._blocked_lock = threading.Lock()
        self._recent_blocked = deque(maxlen=200)

    def configure(self, block_trackers, dnt, https_only, custom_text="",
                  site_overrides=None):
        custom = {_normalize_domain(line) for line in custom_text.splitlines()
                  if line.strip() and not line.strip().startswith("#")}
        custom.discard("")
        self.domains = set(TRACKER_DOMAINS) | custom
        self.block_trackers = bool(block_trackers)
        self.dnt = bool(dnt)
        self.https_only = bool(https_only)
        self.site_overrides = {
            _normalize_domain(host): options
            for host, options in (site_overrides or {}).items()
            if isinstance(options, dict) and _normalize_domain(host)
        }

    def _site_option(self, host, option, default):
        while host:
            options = self.site_overrides.get(host, {})
            if option in options:
                return options[option]
            _, _, host = host.partition(".")
        return default

    def recent_blocked(self):
        """Return recent blocked request metadata without sensitive URL paths."""
        with self._blocked_lock:
            return list(self._recent_blocked)

    def recent_blocked_summary(self):
        """Summarize the bounded in-memory sample by site and blocked host."""
        with self._blocked_lock:
            counts = {}
            for item in self._recent_blocked:
                key = (item["first_party_host"], item["request_host"])
                counts[key] = counts.get(key, 0) + 1
        return [
            {"first_party_host": first_party, "request_host": request,
             "count": count}
            for (first_party, request), count in sorted(
                counts.items(), key=lambda entry: (-entry[1], entry[0]))
        ]

    def _record_blocked(self, request_host, first_party_host, resource_type):
        with self._blocked_lock:
            self.count += 1
            self._recent_blocked.append({
                "time": time.time(),
                "request_host": request_host,
                "first_party_host": first_party_host,
                "resource_type": resource_type,
            })

    def interceptRequest(self, info):
        try:
            url = info.requestUrl()
            host = url.host().lower()
            RT = QWebEngineUrlRequestInfo.ResourceType
            is_main = info.resourceType() == RT.ResourceTypeMainFrame

            if self.https_only and is_main and url.scheme() == "http" \
                    and host not in _SKIP_UPGRADE and not host.endswith(".local") \
                    and url.port() in (-1, 80):
                up = QUrl(url)
                up.setScheme("https")
                up.setPort(-1)
                info.redirect(up)
                return

            first = info.firstPartyUrl().host().lower()
            block_trackers = self._site_option(
                first, "block_trackers", self.block_trackers)
            if block_trackers and not is_main and host:
                if _host_match(host, self.domains) and \
                        not (first and _host_match(first, {host})):
                    info.block(True)
                    resource_name = getattr(info.resourceType(), "name", "resource")
                    self._record_blocked(host, first, resource_name)
                    return

            if self.dnt:
                info.setHttpHeader(b"DNT", b"1")
        except Exception:
            pass
