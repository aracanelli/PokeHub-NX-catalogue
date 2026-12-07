"""Pokepatched (https://pokepatched.com): sitemap + (capped) public /hacks/<slug>/ pages, schema.org JSON-LD only.

robots.txt is `Allow: /` (enforced by Http at runtime). The site says it hosts no ROMs or patches and links to
creators' own downloads. No terms-of-service page was found (docs/research/CATALOGUE_RESEARCH.md s.2.1).

Metadata + links only, no versions and no install block: the JSON-LD base game has no revision, so it cannot be
mapped to one verified base ROM dump. Download links are kept only when they point at a creator's own host; generic
file hosts (Mega, MediaFire, Drive...) and ROM-looking files are dropped, because they may be pre-patched ROMs
(AGENTS rule 4). The sitemap has no lastmod, so known pages are not refetched.
"""
from __future__ import annotations

import json
import re
from datetime import date
from urllib.parse import unquote, urlsplit

from ..http import HttpError
from ..log import log
from ..model import RELIABILITY, RawGame, slugify
from . import FetchContext, Provider
from .pokesmith import PLATFORMS, _xml

BASE = "https://pokepatched.com"
SITEMAP_URL = BASE + "/sitemap-0.xml"
FILE_HOSTS = ("mega.nz", "mega.co.nz", "mediafire.com", "drive.google.com", "docs.google.com", "dropbox.com",
              "1drv.ms", "onedrive.live.com", "pixeldrain.com", "gofile.io", "anonfiles.com", "zippyshare.com",
              "wetransfer.com", "we.tl", "4shared.com", "sendspace.com", "terabox.com", "box.com", "archive.org")
ROM_EXT = (".gba", ".gbc", ".gb", ".nds", ".3ds", ".cia", ".nes", ".sfc", ".smc", ".z64", ".n64", ".iso")
_LD = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)
_DL = re.compile(r'<a\s+href="(https://[^"]+)"[^>]*?data-umami-event="outbound_download"')


def parse_sitemap(body: bytes) -> list[dict]:
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    out = []
    for u in _xml(body).iter(ns + "url"):
        loc = (u.findtext(ns + "loc") or "").strip()
        parts = urlsplit(loc)
        m = re.fullmatch(r"/hacks/([a-z0-9-]+)/", parts.path)
        if parts.scheme == "https" and parts.netloc == "pokepatched.com" and m and not m.group(1).isdigit():  # /hacks/2/ = list page
            out.append({"url": loc, "slug": m.group(1)})
    return out


def creator_link(url: str) -> bool:
    """True for a download on a creator's own host; False for generic file hosts and ROM-looking files."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or any(host == h or host.endswith("." + h) for h in FILE_HOSTS):
        return False
    name = unquote(parts.path.rsplit("/", 1)[-1]).lower()
    return not name.endswith(ROM_EXT) and not re.search(r"(^|[^a-z])rom([^a-z]|$)", name)


def parse_page(page: str) -> dict:
    """VideoGame JSON-LD fields (title, description, cover, authors, platform, base_game) + creator download links."""
    game = None
    for block in _LD.findall(page):
        try:
            d = json.loads(block)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("@type") == "VideoGame":
            game = d
            break
    if not game:
        return {}
    out: dict = {"title": (game.get("name") or "").strip(), "description": (game.get("description") or "").strip()}
    img = game.get("image")
    if isinstance(img, str) and img.startswith("https://"):
        out["cover"] = img
    author = game.get("author")
    name = (author.get("name") or "").strip() if isinstance(author, dict) else ""
    if name and len(name) < 80:
        out["authors"] = [name]
    out["platform"] = PLATFORMS.get(str(game.get("gamePlatform") or "").strip().lower())
    if isinstance(game.get("isBasedOn"), str) and game["isBasedOn"].strip():
        base = re.sub(r"^(pokemon-)+", "pokemon-", slugify(game["isBasedOn"]))       # "Pokémon Pokémon White 2"
        out["base_game"] = re.sub(r"\b(fire|leaf|heart|soul)-(red|green|gold|silver)\b", r"\1\2", base)  # our ids
    links, seen = [], set()
    for url in _DL.findall(page):
        if url not in seen and creator_link(url):
            seen.add(url)
            links.append({"kind": "release", "url": url, "label": f"Download from {urlsplit(url).hostname} (creator)"})
    out["links"] = links
    return {k: v for k, v in out.items() if v}


class PokepatchedProvider(Provider):
    id = "pokepatched"
    reliability = RELIABILITY["pokepatched"]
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
        entries = parse_sitemap(self._ok(http.get(SITEMAP_URL, min_interval=interval)).body)
        prev = {e["slug"]: ctx.previous_fields(self.id, e["slug"]) for e in entries}
        # shortcut: no lastmod in the sitemap, so known pages are never refreshed; add a rotation if data goes stale.
        todo = [e for e in entries if not prev[e["slug"]].get("title")]
        # Pages we skip (PC fangames, articles) are never cached, so walk the list in a daily window instead of
        # always from the top, or they would use up the cap every run.
        start = (date.today().toordinal() * ctx.max_pages) % len(todo) if todo else 0
        todo = todo[start:] + todo[:start]
        pages: dict[str, dict] = {}
        for e in todo[: ctx.max_pages]:
            try:
                pages[e["slug"]] = parse_page(self._ok(http.get(e["url"], min_interval=interval)).text())
            except HttpError as ex:
                log("pokepatched_page_failed", level="warn", url=e["url"], error=str(ex))
        log("pokepatched_pages", sitemap=len(entries), fetched=len(pages), cap=ctx.max_pages)

        out = []
        for e in entries:
            data = pages.get(e["slug"]) or dict(prev[e["slug"]])
            if not data.get("title"):
                continue                        # never fetched: title unknown, skip (never invent)
            if not (data.get("platform") and data.get("base_game")):
                continue                        # not a ROM hack of a known platform (PC fangame, article page)
            out.append(RawGame(self.id, e["slug"], e["url"], data))
        return out
