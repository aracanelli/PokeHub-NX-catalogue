"""Curated creator repositories: release metadata and checksum-verified BPS/UPS patches only."""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from copy import deepcopy
from urllib.parse import quote, urljoin, urlsplit

from ..http import HttpError
from ..log import log
from ..model import RELIABILITY, RawGame
from ..verify import CAP, ips_target_size, patch_footer, vcdiff_target_size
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
        repo = game.get("repository")
        if repo:
            if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
                raise HttpError("invalid curated repository")
            official = f"https://github.com/{repo}"
            response = ctx.http.get(f"https://api.github.com/repos/{repo}/releases?per_page=10")
            if response.status != 200:
                raise HttpError(f"release API HTTP {response.status}")
            releases = json.loads(response.body)
        else:
            official = game["discovery_url"]
            response = ctx.http.get(official)
            if response.status != 200:
                raise HttpError(f"creator page HTTP {response.status}")
            releases = []
            for match in re.finditer(game["download_pattern"], response.body.decode("utf-8")):
                url = urljoin(official, match.group("file"))
                if urlsplit(url).scheme != "https" or urlsplit(url).netloc != urlsplit(official).netloc:
                    raise HttpError("creator download left its curated host")
                releases.append({"tag_name": match.group("version"), "html_url": official,
                    "assets": [{"name": urlsplit(url).path.rsplit("/", 1)[-1],
                                "browser_download_url": url, "size": None}]})
            # A page's newest numeric version is selected; verified history is retained below.
            ordered = order_versions([{"version": r["tag_name"], "release": r} for r in releases])
            releases = [ordered[0]["release"]] if ordered else []
        previous = ctx.previous_fields(self.id, game["id"])
        manifest = None
        if game.get("release_manifest_url"):
            metadata = ctx.http.get(game["release_manifest_url"])
            if metadata.status != 200:
                raise HttpError("creator release manifest unavailable")
            manifest = json.loads(metadata.body)
            if (game["manifest_source_sha1"] != base.get("sha1")
                    or manifest.get("sourceRomSha256") != game["manifest_source_sha256"]):
                raise HttpError("creator release manifest base mismatch")
        versions = {v["version"]: deepcopy(v) for v in previous.get("versions", [])}
        accepted = 0
        release_order = []
        for release in releases:
            tag = release.get("tag_name", "")
            match = re.fullmatch(game.get("version_pattern", r"[vV]?(\d+(?:\.\d+)*(?:[-.][A-Za-z0-9.-]+)?)"), tag)
            if release.get("draft") or not match:
                continue
            assets = [a for a in release.get("assets", []) if re.fullmatch(game["asset_pattern"], a["name"])]
            if len(assets) != 1:
                continue
            asset = assets[0]
            if game.get("format") == "ips":
                declared = re.findall(game["source_sha1_pattern"], release.get("body") or "", re.I)
                if len(declared) != 1 or declared[0].lower() != base.get("sha1"):
                    if accepted:
                        continue  # Older IPS releases without exact base evidence are not guessed.
                    raise HttpError("IPS release does not declare the exact configured base SHA-1")
            output = None
            if manifest:
                if tag != manifest.get("tag"):
                    if not accepted:
                        raise HttpError("latest release and creator manifest disagree")
                    continue
                output = manifest["patches"][game["manifest_variant"]]
                if (manifest.get("version", "").removeprefix("v") != match.group(1)
                        or output["path"].rsplit("/", 1)[-1] != asset["name"]
                        or not re.fullmatch(r"[0-9a-f]{64}", output.get("sha256", ""))
                        or not re.fullmatch(r"[0-9a-f]{64}", output.get("decodedRomSha256", ""))
                        or not isinstance(manifest.get("decodedRomBytes"), int)
                        or not 0 < manifest["decodedRomBytes"] <= 4294967295):
                    raise HttpError("invalid creator output manifest")
            url = asset["browser_download_url"]
            prefix = (f"https://github.com/{repo}/releases/download/{quote(tag, safe='')}/" if repo
                      else official.rsplit("/", 1)[0] + "/")
            if not url.startswith(prefix) or not asset["name"].lower().endswith((".bps", ".ups", ".zip", ".xdelta", ".ips")):
                raise HttpError("asset is not a creator patch URL")
            if asset["size"] is not None and not 0 < asset["size"] <= CAP:
                raise HttpError("patch exceeds size cap")
            version = match.group(1)
            release_order.append(version)
            old = versions.get(version)
            # GitHub supplies a SHA-256 digest for immutable release assets. A changed digest forces revalidation.
            if old and not manifest and asset.get("digest") == "sha256:" + old["variants"][0]["install"]["steps"][0]["sha256"]:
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
            if patch.status != 200 or not 0 < len(patch.body) <= CAP or (asset["size"] is not None and len(patch.body) != asset["size"]):
                raise HttpError("patch download failed or size changed")
            sha = hashlib.sha256(patch.body).hexdigest()
            if asset.get("digest") and asset["digest"] != "sha256:" + sha:
                raise HttpError("release asset digest mismatch")
            data = patch.body
            member = None
            if asset["name"].lower().endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    members = [i for i in archive.infolist() if not i.is_dir()
                               and re.fullmatch(game.get("archive_member_pattern", r".*\.(?:bps|ups)"), i.filename)]
                    if len(members) != 1 or not 0 < members[0].file_size <= CAP:
                        raise HttpError("expected one bounded patch member")
                    member = members[0].filename
                    if member.startswith(("/", "\\")) or "\\" in member or ".." in member.split("/"):
                        raise HttpError("unsafe patch member")
                    data = archive.read(members[0])
            install = {"type": "patch", "base_roms": [base["id"]], "output_ext": game["platform"]}
            if game.get("format") == "ips":
                size = ips_target_size(data, base.get("size"))
                if size is not None:
                    install["output_size"] = size
                fmt = "ips"
                notes = "Creator release declares the exact base SHA-1; patch SHA-256 and IPS framing verified. No output checksum published; external ROM version identification unavailable. Runtime untested."
            elif output:
                if sha != output["sha256"] or vcdiff_target_size(data) != manifest["decodedRomBytes"]:
                    raise HttpError("xdelta patch does not match creator release manifest")
                install.update(output_sha256=output["decodedRomSha256"], output_size=manifest["decodedRomBytes"])
                fmt = "xdelta"
                notes = "Creator-declared exact base, patch SHA-256, VCDIFF framing and declared output SHA-256/size checked. ROM application/runtime untested."
            else:
                footer = patch_footer(data)
                if (not footer.get("patch_crc_ok") or footer["src_crc32"] != base.get("crc32")
                        or footer["source_size"] != base.get("size")):
                    raise HttpError("patch does not match its declared base ROM")
                install.update(output_crc32=footer["dst_crc32"], output_size=footer["target_size"])
                fmt = footer["format"]
                notes = "Creator patch SHA-256, patch CRC32, source CRC32 and source size verified. Runtime untested."
            install["steps"] = [{"format": fmt, "url": url, "sha256": sha, "size": len(patch.body)}]
            if member:
                install["steps"][0]["archive_member"] = member
            versions[version] = {"version": version,
                "channel": "prerelease" if release.get("prerelease") or is_prerelease(version) else "stable",
                "date": (release.get("published_at") or "")[:10] or None,
                "changelog": (release.get("body") or "")[:16000], "changelog_url": release["html_url"],
                "save_compat": "unknown", "verified": True, "provider": self.id,
                "notes": notes,
                "variants": [{"id": "standard", "label": "Standard", "default": True, "install": install}]}
            accepted += 1
        if not accepted:
            raise HttpError("no verified release patches found")
        log("developer_releases", game=game["id"], versions=len(versions))
        # Release API order is authoritative when suffix versions cannot be compared.
        current = [versions[v] for v in dict.fromkeys(release_order)]
        history = current + [v for v in versions.values() if v not in current]
        runtime = {"gba": "retroarch:mgba", "nds": "retroarch:melonds", "gb": "retroarch:gambatte", "gbc": "retroarch:gambatte"}[game["platform"]]
        data = {"title": game["title"], "platform": game["platform"], "base_game": game["base_game"],
                "engine": "rom-patch", "versions": order_versions(history),
                "links": [{"kind": "official", "url": official, "label": "Creator releases"}],
                "runtime": {"recommended": runtime, "compat": [{"runtime": runtime, "status": "untested"}]}}
        return RawGame(self.id, game["id"], official, data, pinned_id=game["id"])
