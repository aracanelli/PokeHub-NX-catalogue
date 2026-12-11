"""Curated creator repositories: release metadata and checksum-verified BPS/UPS patches only."""
from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy
from urllib.parse import quote

from ..http import HttpError
from ..log import log
from ..model import RELIABILITY, RawGame
from ..verify import CAP, patch_footer
from ..versioning import is_prerelease, order_versions
from . import FetchContext, Provider


class DeveloperProvider(Provider):
    id = "developer"
    reliability = RELIABILITY[id]
    network = True

    def fetch(self, ctx: FetchContext) -> list[RawGame]:
        config = ctx.data_dir / "developers.json"
        if not config.exists():
            return []
        bases = {b["id"]: b for b in json.loads((ctx.data_dir / "base_roms.json").read_text())["roms"]}
        out = []
        for game in json.loads(config.read_text(encoding="utf-8")):
            try:
                out.append(self.fetch_game(ctx, game, bases[game["base_rom"]]))
            except Exception as ex:
                # Fail as a provider so publishing reuses every previous developer contribution.
                raise HttpError(f"{game['id']}: {ex}") from ex
        return out

    def fetch_game(self, ctx, game, base):
        repo = game["repository"]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
            raise HttpError("invalid curated repository")
        response = ctx.http.get(f"https://api.github.com/repos/{repo}/releases?per_page=10")
        if response.status != 200:
            raise HttpError(f"release API HTTP {response.status}")
        releases = json.loads(response.body)
        previous = ctx.previous_fields(self.id, game["id"])
        versions = {v["version"]: deepcopy(v) for v in previous.get("versions", [])}
        accepted = 0
        for release in releases:
            tag = release.get("tag_name", "")
            if release.get("draft") or not re.fullmatch(r"v?\d+(?:\.\d+)*(?:[-.][A-Za-z0-9.-]+)?", tag):
                continue
            assets = [a for a in release.get("assets", []) if re.fullmatch(game["asset_pattern"], a["name"])]
            if len(assets) != 1:
                continue
            asset = assets[0]
            url = asset["browser_download_url"]
            prefix = f"https://github.com/{repo}/releases/download/{quote(tag, safe='')}/"
            if not url.startswith(prefix) or not asset["name"].lower().endswith((".bps", ".ups")):
                raise HttpError("asset is not a creator patch URL")
            if not 0 < asset["size"] <= CAP:
                raise HttpError("patch exceeds size cap")
            version = tag[1:] if tag.startswith("v") else tag
            old = versions.get(version)
            # GitHub supplies a SHA-256 digest for immutable release assets. A changed digest forces revalidation.
            if old and asset.get("digest") == "sha256:" + old["variants"][0]["install"]["steps"][0]["sha256"]:
                old["channel"] = "prerelease" if release.get("prerelease") or is_prerelease(version) else "stable"
                old["changelog"] = (release.get("body") or "")[:16000]
                old["changelog_url"] = release["html_url"]
                old["date"] = (release.get("published_at") or "")[:10] or None
                accepted += 1
                continue
            limit = ctx.http.max_bytes
            try:
                ctx.http.max_bytes = CAP
                patch = ctx.http.get(url)
            finally:
                ctx.http.max_bytes = limit
            if patch.status != 200 or len(patch.body) != asset["size"]:
                raise HttpError("patch download failed or size changed")
            sha = hashlib.sha256(patch.body).hexdigest()
            if asset.get("digest") and asset["digest"] != "sha256:" + sha:
                raise HttpError("release asset digest mismatch")
            footer = patch_footer(patch.body)
            if (not footer.get("patch_crc_ok") or footer["src_crc32"] != base.get("crc32")
                    or footer["source_size"] != base.get("size")):
                raise HttpError("patch does not match its declared base ROM")
            install = {"type": "patch", "base_roms": [base["id"]], "output_ext": game["platform"],
                       "output_crc32": footer["dst_crc32"], "output_size": footer["target_size"],
                       "steps": [{"format": footer["format"], "url": url, "sha256": sha, "size": len(patch.body)}]}
            versions[version] = {"version": version,
                "channel": "prerelease" if release.get("prerelease") or is_prerelease(version) else "stable",
                "date": (release.get("published_at") or "")[:10] or None,
                "changelog": (release.get("body") or "")[:16000], "changelog_url": release["html_url"],
                "save_compat": "unknown", "verified": True, "provider": self.id,
                "notes": "Creator patch SHA-256, patch CRC32, source CRC32 and source size verified. Runtime untested.",
                "variants": [{"id": "standard", "label": "Standard", "default": True, "install": install}]}
            accepted += 1
        if not accepted:
            raise HttpError("no verified release patches found")
        log("developer_releases", game=game["id"], versions=len(versions))
        data = {"title": game["title"], "platform": game["platform"], "base_game": game["base_game"],
                "engine": "rom-patch", "versions": order_versions(list(versions.values())),
                "links": [{"kind": "official", "url": f"https://github.com/{repo}", "label": "Creator repository"}],
                "runtime": {"recommended": "retroarch:mgba", "compat": [{"runtime": "retroarch:mgba", "status": "untested"}]}}
        return RawGame(self.id, game["id"], f"https://github.com/{repo}", data, pinned_id=game["id"])
