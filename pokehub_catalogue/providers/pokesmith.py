"""PokeSmith (https://www.pokesmith.com): RSS feed + hacks sitemap + (capped) public hack pages.

Metadata and links only; no ROM/patch data. robots.txt is enforced by Http at runtime
(robots currently allows `/`, disallows `/admin` and `/login`, and lists feed.xml and sitemap-hacks.xml).
"""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

from ..http import HttpError
from ..log import log
from ..model import RELIABILITY, RawGame, slugify
from . import FetchContext, Provider

BASE = "https://www.pokesmith.com"
FEED_URL = BASE + "/feed.xml"
SITEMAP_URL = BASE + "/sitemap-hacks.xml"
PLATFORMS = {"gba": "gba", "gbc": "gbc", "gb": "gb", "nds": "nds", "ds": "nds", "3ds": "3ds"}
STATUS = {"completed": "complete", "complete": "complete", "released": "complete", "in development": "active",
          "ongoing": "active", "active": "active", "hiatus": "hiatus", "on hold": "hiatus",
          "abandoned": "abandoned", "cancelled": "abandoned", "discontinued": "abandoned"}


def _xml(body: bytes) -> ET.Element:
    if b"<!DOCTYPE" in body or b"<!ENTITY" in body:  # stdlib ET is not hardened against entity bombs
        raise HttpError("refusing XML with DTD/entities")
    return ET.fromstring(body)


def parse_feed(body: bytes) -> list[dict]:
    items = []
    for it in _xml(body).iter("item"):
        link = (it.findtext("link") or "").strip()
        title = html.unescape((it.findtext("title") or "").strip())
        if not link or not title:
            continue
        pub = None
        try:
            pub = parsedate_to_datetime(it.findtext("pubDate") or "").date().isoformat()
        except (TypeError, ValueError):
            pass
        items.append({"url": link, "title": title, "description": (it.findtext("description") or "").strip() or None,
                      "pub": pub})
    return items


def parse_sitemap(body: bytes) -> list[dict]:
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    out = []
    for u in _xml(body).iter(ns + "url"):
        loc = (u.findtext(ns + "loc") or "").strip()
        if "/hacks/" in loc:
            out.append({"url": loc, "lastmod": (u.findtext(ns + "lastmod") or "").strip()[:10] or None})
    return out


def _meta(page: str, key: str) -> str | None:
    m = re.search(r'<meta\s+(?:property|name)="%s"\s+content="([^"]*)"' % re.escape(key), page)
    return html.unescape(m.group(1)).strip() or None if m else None


def parse_page(page: str) -> dict:
    """Extract title/platform/base/status/author/description/cover from a hack page."""
    out: dict = {}
    og = _meta(page, "og:title")
    if og:
        m = re.match(r"^(.*?)\s*\(([A-Za-z0-9 ]+)\)\s*[—-]", og)
        if m:
            out["title"] = m.group(1).strip()
            out["platform"] = PLATFORMS.get(m.group(2).strip().lower())
    desc = _meta(page, "og:description") or _meta(page, "description")
    if desc:
        out["description"] = desc
    img = _meta(page, "og:image")
    if img and img.startswith("https://"):
        out["cover"] = img
    # Visible text, one token per line: "Base game", <value>, "Platform", <value>, "Status", <value>; "by", <author>
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page, flags=re.S)
    lines = [html.unescape(x).strip() for x in re.sub(r"<[^>]+>", "\n", text).split("\n")]
    lines = [x for x in lines if x]

    def after(label, skip=0):
        for i, x in enumerate(lines):
            if x == label and i + 1 + skip < len(lines):
                return lines[i + 1 + skip]
        return None

    base = after("Base game")
    if base:
        out["base_game"] = slugify(base)
    plat = after("Platform")
    if plat and not out.get("platform"):
        out["platform"] = PLATFORMS.get(plat.lower())
    status = after("Status")
    if status:
        out["status"] = STATUS.get(status.lower(), "unknown")
    author = after("by")
    if author and len(author) < 80:
        out["authors"] = [author]
    return {k: v for k, v in out.items() if v}


class PokesmithProvider(Provider):
    id = "pokesmith"
    reliability = RELIABILITY["pokesmith"]
    rate_limit_s = 1.0
    network = True

    @staticmethod
    def _ok(resp):
        if resp.status != 200:
            raise HttpError(f"HTTP {resp.status} for {resp.url}")
        return resp

    def fetch(self, ctx: FetchContext) -> list[RawGame]:
        http = ctx.http
        interval = max(1.0, self.rate_limit_s)   # never faster than 1 req/s
        feed = parse_feed(self._ok(http.get(FEED_URL, min_interval=interval)).body)
        sitemap = parse_sitemap(self._ok(http.get(SITEMAP_URL, min_interval=interval)).body)
        entries: dict[str, dict] = {}
        for it in feed:
            entries[it["url"]] = {"title": it["title"], "pub": it["pub"], "description": it["description"], "lastmod": None}
        for s in sitemap:
            e = entries.setdefault(s["url"], {"title": None, "pub": None, "description": None, "lastmod": None})
            e["lastmod"] = s["lastmod"]
        # Fetch pages for entries we know nothing about first (newest first), capped per run.
        def known(url):
            return bool(ctx.previous_fields(self.id, urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]))
        order = sorted(entries, key=lambda u: (known(u), -int((entries[u]["lastmod"] or "0").replace("-", "") or 0)))
        pages: dict[str, dict] = {}
        for url in ctx.refresh_urls(order, [u for u in order if not known(u)]):
            try:
                pages[url] = parse_page(self._ok(http.get(url, min_interval=interval)).text())
            except HttpError as e:
                log("pokesmith_page_failed", level="warn", url=url, error=str(e))
        log("pokesmith_pages", feed=len(feed), sitemap=len(sitemap), fetched=len(pages), cap=ctx.max_pages)

        out = []
        for url, e in entries.items():
            slug = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
            data = dict(ctx.previous_fields(self.id, slug))
            data.update(pages.get(url, {}))
            data.setdefault("title", e["title"])
            if not data.get("title"):
                continue            # sitemap-only entry we could not fetch yet: title unknown, skip (never invent)
            if e["description"] and not data.get("description"):
                data["description"] = e["description"]
            data.pop("links", None)
            out.append(RawGame(self.id, slug, url, data))
        return out
