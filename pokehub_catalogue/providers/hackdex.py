"""HackDex (https://www.hackdex.app): sitemap + capped public pages, Open Graph and CreativeWork JSON-LD.

Permission: the project owner states Rax Labs holds HackDex's written permission for automated catalogue
access (2026-12-06; document held by the owner, not in this repo). Without that, ToS s.8 forbids this provider.

Scope kept to what the permission and the site allow:
- Only `/sitemap.xml` and `/hack/<slug>` (robots allows both; `/api/` is never touched). robots.txt enforced by Http.
- >= 1 request/s, descriptive User-Agent, page fetches capped per run.
- No patch download: API paths are robots-disallowed, and creator download permissions must be respected.
  Source has a stable download redirect; short-lived signed URLs alone are not the blocker.
- The site answers automated clients with a Vercel bot checkpoint (HTTP 429). We never work around it: the
  provider fails, and the pipeline keeps the previous HackDex data. Access must come from HackDex allowing us.

Page markup source (MIT): github.com/Hackdex-App/hackdex-website, src/app/hack/[slug]/hack-page-shared.ts
(og:title "<title> | ROM hack download", og:description "Play <title>, a fan-made ROM hack for <base>. <summary>").
"""
from __future__ import annotations

import re
import json
from urllib.parse import urlsplit

from ..http import HttpError
from ..log import log
from ..model import RELIABILITY, RawGame
from ..versioning import is_prerelease
from . import FetchContext, Provider
from .base_roms import load_base_roms
from .pokesmith import _meta, _xml

BASE = "https://www.hackdex.app"
SITEMAP_URL = BASE + "/sitemap.xml"
LINK_LABEL = "Get the patch on HackDex"

# HackDex base ROM display names -> SHA-1, from their MIT-licensed src/data/baseRoms.ts.
# Matched against our data/base_roms.json by SHA-1, so a name maps only to a dump we already verified.
BASE_SHA1 = {
    "Pokémon Emerald": "f3ae088181bf583e55daf962a92bb46f4f1d07b7",
    "Pokémon FireRed (Rev 0)": "41cb23d8dccc8ebd7c649cd8fbb58eeace6e2fdc",
    "Pokémon FireRed (Rev 1)": "dd5945db9b930750cb39d00c84da8571feebf417",
    "Pokémon LeafGreen (Rev 0)": "574fa542ffebb14be69902d1d36f1ec0a4afd71e",
    "Pokémon LeafGreen (Rev 1)": "7862c67bdecbe21d1d69ce082ce34327e1c6ed5e",
    "Pokémon Ruby (Rev 0)": "f28b6ffc97847e94a6c21a63cacf633ee5c8df1e",
    "Pokémon Ruby (Rev 1)": "610b96a9c9a7d03d2bafb655e7560ccff1a6d894",
    "Pokémon Ruby (Rev 2)": "5b64eacf892920518db4ec664e62a086dd5f5bc8",
    "Pokémon Sapphire (Rev 0)": "3ccbbd45f8553c36463f13b938e833f652b793e4",
    "Pokémon Sapphire (Rev 1)": "4722efb8cd45772ca32555b98fd3b9719f8e60a9",
    "Pokémon Sapphire (Rev 2)": "89b45fb172e6b55d51fc0e61989775187f6fe63c",
    "Pokémon Gold": "d8b8a3600a465308c9953dfa04f0081c05bdcb94",
    "Pokémon Silver": "49b163f7e57702bc939d642a18f591de55d92dae",
    "Pokémon Crystal (Rev 0)": "f4cd194bdee0d04ca4eac29e09b8e4e9d818c133",
    "Pokémon Crystal (Rev 1)": "f2f52230b536214ef7c9924f483392993e226cfb",
    "Pokémon Red": "ea9bcae617fdf159b045185467ae58b2e4a48b9a",
    "Pokémon Blue": "d7037c83e1ae5b39bde3c30787637ba1d4c48ce2",
    "Pokémon Yellow": "cc7d03262ebfaf2f06772c1a480c7d9d5f4a38e1",
    "Pokémon Platinum (Rev 0)": "ce81046eda7d232513069519cb2085349896dec7",
    "Pokémon Platinum (Rev 1)": "0862ec35b24de5c7e2dcb88c9eea0873110d755c",
    "Pokémon Diamond": "a46233d8b79a69ea87aa295a0efad5237d02841e",
    "Pokémon Pearl": "99083bf15ec7c6b81b4ba241ee10abd9e80999ac",
    "Pokémon HeartGold": "4fcded0e2713dc03929845de631d0932ea2b5a37",
    "Pokémon SoulSilver": "f8dc38ea20c17541a43b58c5e6d18c1732c7e582",
    "Pokémon Black": "26ad0b9967aa279c4a266ee69f52b9b2332399a5",
    "Pokémon White": "bc696a0dfb448c7b3a8a206f0f8214411a039208",
    "Pokémon Black 2": "e51e6dfb8678a3d19dcd2a10691b96a569ca0abb",
    "Pokémon White 2": "b5d7490be7b415b8f1e672a53e978a9cc667e56a",
}
_DESC = re.compile(r"^Play (?P<title>.+?), a fan-made ROM hack for (?P<base>.+?)\. ?(?P<summary>.*)$", re.S)


def parse_sitemap(body: bytes) -> list[dict]:
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    out = []
    for u in _xml(body).iter(ns + "url"):
        loc = (u.findtext(ns + "loc") or "").strip()
        parts = urlsplit(loc)
        if parts.scheme == "https" and parts.netloc == "www.hackdex.app" and re.fullmatch(r"/hack/[a-z0-9-]+", parts.path):
            out.append({"url": loc, "slug": parts.path.rsplit("/", 1)[-1],
                        "lastmod": (u.findtext(ns + "lastmod") or "").strip()[:10] or None})
    return out


def parse_page(page: str) -> dict:
    """Open Graph fields of a /hack/<slug> page: title, base ROM name, summary, author, modified date, cover."""
    out: dict = {}
    og = _meta(page, "og:title")
    if og and og.endswith(" | ROM hack download"):        # archive / pending / not-found pages are skipped
        out["title"] = og[: -len(" | ROM hack download")].strip()
    m = _DESC.match(_meta(page, "og:description") or "")
    if m:
        out["base_name"] = m.group("base").strip()
        if m.group("summary").strip():
            out["description"] = m.group("summary").strip()
    author = _meta(page, "article:author")
    if author and len(author) < 80:
        out["authors"] = [author.lstrip("@")]
    mod = _meta(page, "article:modified_time")
    if mod and re.match(r"\d{4}-\d{2}-\d{2}", mod):
        out["updated"] = mod[:10]
    img = _meta(page, "og:image")
    if img and img.startswith("https://"):
        out["cover"] = img
    # HackDetailView publishes the current display version as CreativeWork JSON-LD.
    for block in re.findall(r'<script\b[^>]*type=[\"\x27]application/ld\+json[\"\x27][^>]*>(.*?)</script\s*>', page, re.S | re.I):
        try:
            item = json.loads(block)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("@type") != "CreativeWork" or not out.get("title") or item.get("name") != out["title"]:
            continue
        version = item.get("version")
        if version == "Archive":
            out["archive"] = True
        elif isinstance(version, str) and re.fullmatch(r"(?=.*\d)[A-Za-z0-9][A-Za-z0-9 ._()+-]{0,79}", version.strip()):
            version = version.strip()
            out["version"] = version[1:] if re.match(r"v\d", version) else version
        base = item.get("isBasedOn")
        if isinstance(base, dict) and isinstance(base.get("name"), str):
            out["base_name"] = base["name"]
    return {k: v for k, v in out.items() if v}


def to_record(slug: str, url: str, page: dict, roms_by_sha1: dict) -> dict:
    data = {k: page[k] for k in ("title", "description", "authors", "updated", "cover") if k in page}
    rom = roms_by_sha1.get(BASE_SHA1.get(page.get("base_name", ""), ""))
    data["links"] = [{"kind": "hackdex", "url": url, "label": LINK_LABEL}]
    if rom:
        data["platform"], data["base_game"] = rom["platform"], rom["game"]
    if page.get("archive"):
        data["versions"] = []  # Informational archives have no patch; never invent a manual installation.
    elif rom:
        data["versions"] = [{
            "version": page.get("version", "unknown"),
            "channel": "prerelease" if is_prerelease(page.get("version", "unknown")) else "stable",
            "date": None, "changelog": None, "changelog_url": None,
            "save_compat": "unknown", "save_compat_notes": None, "save_compat_source": None, "migration": None,
            "variants": [{"id": "standard", "label": "Standard", "default": True, "install": {
                "type": "manual", "base_roms": [rom["id"]], "format": None, "instructions_url": url,
                "expected_patch_sha256": None}}],
            "verified": False, "provider": "hackdex",
            "notes": f"Download the patch from HackDex, then use Install from SD. Base ROM from HackDex: {page['base_name']}.",
        }]
    return data


class HackdexProvider(Provider):
    id = "hackdex"
    reliability = RELIABILITY["hackdex"]
    rate_limit_s = 1.0
    network = True

    @staticmethod
    def _ok(resp):
        if resp.status != 200:
            raise HttpError(f"HTTP {resp.status} for {resp.url}")
        if b"Vercel Security Checkpoint" in resp.body[:4096]:
            raise HttpError(f"bot checkpoint at {resp.url}; not bypassed")
        return resp

    def fetch(self, ctx: FetchContext) -> list[RawGame]:
        http = ctx.http
        interval = max(1.0, self.rate_limit_s)   # never faster than 1 req/s
        entries = parse_sitemap(self._ok(http.get(SITEMAP_URL, min_interval=interval)).body)
        roms = {r["sha1"].lower(): r for r in load_base_roms(ctx.data_dir) if r.get("sha1")}
        prev = {e["slug"]: ctx.previous_fields(self.id, e["slug"]) for e in entries}
        # Unknown pages first, then pages changed since our copy (sitemap lastmod newer), newest first; capped.
        def stale(e):
            p = prev[e["slug"]]
            return not p or (e["lastmod"] or "") > (p.get("updated") or "")
        priority = sorted((e for e in entries if stale(e)), key=lambda e: e["lastmod"] or "", reverse=True)
        by_url = {e["url"]: e for e in entries}
        todo = ctx.refresh_urls(list(by_url), [e["url"] for e in priority])
        pages: dict[str, dict] = {}
        for url in todo:
            e = by_url[url]
            try:
                pages[e["slug"]] = parse_page(self._ok(http.get(e["url"], min_interval=interval)).text())
            except HttpError as ex:
                if "checkpoint" in str(ex):
                    raise                       # blocked: stop now, keep previous data
                log("hackdex_page_failed", level="warn", url=e["url"], error=str(ex))
        log("hackdex_pages", sitemap=len(entries), fetched=len(pages), cap=ctx.max_pages)

        out = []
        for e in entries:
            if e["slug"] in pages and pages[e["slug"]].get("title"):
                data = to_record(e["slug"], e["url"], pages[e["slug"]], roms)
            elif prev[e["slug"]].get("title"):
                data = dict(prev[e["slug"]])
                data["links"] = [{"kind": "hackdex", "url": e["url"], "label": LINK_LABEL}]
            else:
                continue                        # never fetched: title unknown, skip (never invent)
            out.append(RawGame(self.id, e["slug"], e["url"], data))
        return out
