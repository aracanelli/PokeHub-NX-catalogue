"""Polite HTTP client: User-Agent, robots.txt, per-host rate limit, retries with backoff, timeouts, hard request cap."""
from __future__ import annotations

import time
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from . import USER_AGENT
from .log import log

ROBOTS_TOKEN = "PokeHubNX-CatalogueBot"


class HttpError(Exception):
    pass


class RobotsDisallowed(HttpError):
    pass


@dataclass
class Response:
    status: int
    headers: dict
    body: bytes
    url: str

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        old, new = urlsplit(req.full_url), urlsplit(newurl)
        if redirected is not None and (old.scheme, old.netloc) != (new.scheme, new.netloc):
            redirected.remove_header("Authorization")
        return redirected


def urllib_opener(url: str, timeout: float, max_bytes: int, headers: dict):
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.build_opener(SafeRedirect()).open(req, timeout=timeout) as r:
            body = r.read(max_bytes + 1)
            return r.status, {k.lower(): v for k, v in r.headers.items()}, body
    except urllib.error.HTTPError as e:  # 4xx/5xx are statuses, not exceptions
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read(1024)


class Http:
    """`opener(url, timeout, max_bytes, headers) -> (status, headers, body)` is injectable for tests."""

    def __init__(self, *, user_agent: str = USER_AGENT, min_interval: float = 1.0, timeout: float = 20.0,
                 retries: int = 3, backoff: float = 1.0, max_bytes: int = 5_000_000,
                 max_requests: int = 200, respect_robots: bool = True, opener=None,
                 sleep=time.sleep, clock=time.monotonic):
        self.user_agent, self.min_interval, self.timeout = user_agent, min_interval, timeout
        self.retries, self.backoff, self.max_bytes = retries, backoff, max_bytes
        self.max_requests, self.respect_robots = max_requests, respect_robots
        self._opener = opener or urllib_opener
        self._sleep, self._clock = sleep, clock
        self.requests = 0
        self._last: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser] = {}

    def _throttle(self, host: str, interval: float) -> None:
        last = self._last.get(host)
        if last is not None:
            wait = interval - (self._clock() - last)
            if wait > 0:
                self._sleep(wait)
        self._last[host] = self._clock()

    def _raw_get(self, url: str, interval: float) -> Response:
        host = urlsplit(url).netloc
        headers = {"User-Agent": self.user_agent, "Accept": "*/*"}
        # The Actions token is never sent to patch hosts, scraped sites or Pages.
        if urlsplit(url).scheme == "https" and host == "api.github.com":
            token = os.environ.get("GITHUB_TOKEN", "").strip()
            if token:
                headers["Authorization"] = "Bearer " + token
        last_err = "unknown"
        for attempt in range(self.retries + 1):
            if self.requests >= self.max_requests:
                raise HttpError(f"request cap {self.max_requests} reached")
            self._throttle(host, interval)
            self.requests += 1
            try:
                status, hdrs, body = self._opener(url, self.timeout, self.max_bytes, headers)
                if len(body) > self.max_bytes:
                    raise HttpError(f"response larger than {self.max_bytes} bytes: {url}")
                if status == 429 or status >= 500:
                    last_err = f"HTTP {status}"
                else:
                    return Response(status, hdrs, body, url)
            except HttpError:
                raise
            except Exception as e:  # network error / timeout
                last_err = f"{type(e).__name__}: {e}"
            if attempt < self.retries:
                delay = self.backoff * (2 ** attempt)
                log("http_retry", level="warn", url=url, attempt=attempt + 1, error=last_err, delay=delay)
                self._sleep(delay)
        raise HttpError(f"GET {url} failed after {self.retries + 1} attempts: {last_err}")

    def _robots_for(self, url: str) -> RobotFileParser:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        rp = self._robots.get(origin)
        if rp is None:
            rp = RobotFileParser()
            try:
                r = self._raw_get(origin + "/robots.txt", self.min_interval)
                if r.status in (401, 403):
                    log("robots_denied", level="warn", url=origin + "/robots.txt", status=r.status,
                        rate_limit_remaining=r.headers.get("x-ratelimit-remaining"))
                    rp.disallow_all = True
                elif r.status >= 400:
                    rp.parse([])            # 404 etc.: no rules
                else:
                    rp.parse(r.text().splitlines())
            except HttpError:
                rp.disallow_all = True      # cannot read robots: be conservative
            self._robots[origin] = rp
        return rp

    def can_fetch(self, url: str) -> bool:
        return self._robots_for(url).can_fetch(ROBOTS_TOKEN, url)

    def get(self, url: str, *, min_interval: float | None = None, robots: bool | None = None) -> Response:
        if not url.startswith("https://"):
            raise HttpError(f"only https URLs are allowed: {url}")
        if (self.respect_robots if robots is None else robots) and not self.can_fetch(url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")
        return self._raw_get(url, self.min_interval if min_interval is None else min_interval)
