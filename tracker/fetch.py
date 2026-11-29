"""HTTP layer: polite, cached, robots-aware. Has a fixture mode for offline tests."""
from __future__ import annotations

import json
import os
import time
import urllib.robotparser
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


@dataclass
class Response:
    url: str
    status: int
    text: str
    content_type: str = ""
    not_modified: bool = False


class FetchError(Exception):
    def __init__(self, kind: str, detail: str = ""):
        super().__init__(f"{kind}: {detail}")
        self.kind = kind          # http_error | network | blocked_by_robots | fixture_missing
        self.detail = detail


class Fetcher:
    def __init__(self, user_agent: str, timeout: int = 25, delay: float = 1.5,
                 fixtures: Path | None = None, respect_robots: bool = True):
        self.timeout = timeout
        self.delay = delay
        self.fixtures = fixtures
        self.respect_robots = respect_robots and fixtures is None
        self._last_hit: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.user_agent = user_agent
        self.session = requests.Session()
        retry = Retry(total=2, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504],
                      allowed_methods=["GET"], respect_retry_after_header=True)
        self.session.mount("https://", HTTPAdapter(max_retries=retry))
        self.session.mount("http://", HTTPAdapter(max_retries=retry))
        self.session.headers.update({
            "User-Agent": user_agent,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, "
                      "application/json, text/html;q=0.9, */*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        })
        self._fixture_map = {}
        if fixtures:
            map_file = fixtures / "map.json"
            self._fixture_map = json.loads(map_file.read_text()) if map_file.exists() else {}

    # robots.txt -----------------------------------------------------------
    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        host = urlparse(url).scheme + "://" + urlparse(url).netloc
        if host not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.session.get(host + "/robots.txt", timeout=self.timeout)
                if r.status_code >= 400:
                    self._robots[host] = None          # no robots.txt means allowed
                else:
                    rp.parse(r.text.splitlines())
                    self._robots[host] = rp
            except requests.RequestException:
                self._robots[host] = None
        rp = self._robots[host]
        return True if rp is None else rp.can_fetch(self.user_agent, url)

    # main GET ---------------------------------------------------------------
    def get(self, url: str, accept: str | None = None) -> Response:
        if self.fixtures is not None:
            return self._from_fixture(url)
        if not self.allowed(url):
            raise FetchError("blocked_by_robots", url)
        host = urlparse(url).netloc
        wait = self.delay - (time.time() - self._last_hit.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        try:
            r = self.session.get(url, timeout=self.timeout, allow_redirects=True,
                                 headers={"Accept": accept} if accept else None)
        except requests.RequestException as e:
            raise FetchError("network", str(e)[:200])
        finally:
            self._last_hit[host] = time.time()
        if r.status_code >= 400:
            raise FetchError("http_error", f"HTTP {r.status_code} for {url}")
        r.encoding = r.encoding or r.apparent_encoding
        return Response(r.url, r.status_code, r.text, r.headers.get("Content-Type", ""))

    def get_bytes(self, url: str) -> bytes:
        """Binary download (ZIP archives, PDFs)."""
        if self.fixtures is not None:
            name = self._fixture_map.get(url)
            if name and name.startswith("HTTP"):
                raise FetchError("http_error", f"{name} for {url}")
            if not name or not (self.fixtures / name).exists():
                raise FetchError("fixture_missing", url)
            return (self.fixtures / name).read_bytes()
        if not self.allowed(url):
            raise FetchError("blocked_by_robots", url)
        host = urlparse(url).netloc
        wait = self.delay - (time.time() - self._last_hit.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        try:
            r = self.session.get(url, timeout=self.timeout * 3)
        except requests.RequestException as e:
            raise FetchError("network", str(e)[:200])
        finally:
            self._last_hit[host] = time.time()
        if r.status_code >= 400:
            raise FetchError("http_error", f"HTTP {r.status_code} for {url}")
        return r.content

    def render(self, url: str, wait_for: str | None = None, timeout_ms: int = 30000) -> Response:
        """Load a page in headless Chromium so script-built content (tables, lists) exists.

        Used only by sources marked render: true. Needs `pip install playwright` and
        `python -m playwright install chromium` (the workflow does both)."""
        if self.fixtures is not None:
            return self._from_fixture(url)
        if not self.allowed(url):
            raise FetchError("blocked_by_robots", url)
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise FetchError("render_unavailable", "playwright not installed")
        host = urlparse(url).netloc
        wait = self.delay - (time.time() - self._last_hit.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(user_agent=self.user_agent)
                page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
                if wait_for:
                    page.wait_for_selector(wait_for, timeout=timeout_ms)
                else:
                    page.wait_for_load_state("networkidle", timeout=timeout_ms)
                html, final = page.content(), page.url
                browser.close()
        except Exception as e:   # timeouts, crashes: report, never stop the run
            raise FetchError("render_error", str(e)[:200])
        finally:
            self._last_hit[host] = time.time()
        return Response(final, 200, html, "text/html")

    def _from_fixture(self, url: str) -> Response:
        name = self._fixture_map.get(url)
        if name and name.startswith("HTTP"):           # e.g. "HTTP 404" simulates a dead URL
            raise FetchError("http_error", f"{name} for {url}")
        if not name or not (self.fixtures / name).exists():
            raise FetchError("fixture_missing", url)
        return Response(url, 200, (self.fixtures / name).read_text(encoding="utf-8"))


def build_user_agent(template: str) -> str:
    email = os.environ.get("CONTACT_EMAIL", "").strip() or "set-CONTACT_EMAIL@example.com"
    return template.replace("{email}", email)
