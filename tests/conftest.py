import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FIX = Path(__file__).parent / "fixtures"


class FakeNet:
    """Mock opener: routes url -> (status, body) or a callable; records requests."""

    def __init__(self, routes):
        self.routes, self.calls = dict(routes), []

    def __call__(self, url, timeout, max_bytes, headers):
        self.calls.append((url, headers))
        r = self.routes.get(url, (404, b""))
        if callable(r):
            r = r()
        if isinstance(r, Exception):
            raise r
        status, body = r
        if isinstance(body, str):
            body = body.encode()
        return status, {}, body


def make_http(routes, **kw):
    from pokehub_catalogue.http import Http
    sleeps = []
    net = FakeNet(routes)
    http = Http(opener=net, sleep=sleeps.append, clock=lambda: 0.0, **kw)
    http.net, http.sleeps = net, sleeps
    return http


def pokesmith_routes(**extra):
    base = "https://www.pokesmith.com"
    routes = {
        base + "/robots.txt": (200, (FIX / "robots.txt").read_text()),
        base + "/feed.xml": (200, (FIX / "feed.xml").read_text(encoding="utf-8")),
        base + "/sitemap-hacks.xml": (200, (FIX / "sitemap-hacks.xml").read_text(encoding="utf-8")),
        base + "/hacks/pokemon-crestfall": (200, (FIX / "page_crestfall.html").read_text(encoding="utf-8")),
        base + "/hacks/pokemon-radical-red-hard": (200, (FIX / "page_rr_hard.html").read_text(encoding="utf-8")),
        base + "/hacks/radical-red": (200, (FIX / "page_rr.html").read_text(encoding="utf-8")),
    }
    routes.update(extra)
    return routes


@pytest.fixture
def data_dir(tmp_path):
    """Copy of the real seed data so tests can mutate it."""
    import shutil
    d = tmp_path / "data"
    shutil.copytree(ROOT / "data", d)
    return d
