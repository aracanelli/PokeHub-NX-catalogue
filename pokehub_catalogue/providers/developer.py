"""Curated creator releases, patcher pages and checksum-verified patch files."""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from copy import deepcopy
from urllib.parse import quote, urlsplit

from ..http import HttpError
from ..log import log
from ..model import RELIABILITY, RawGame
from ..verify import CAP, ips_target_size, patch_footer, vcdiff_target_size
from ..versioning import is_prerelease, order_versions
from . import FetchContext, Provider
from .creator_manifests import creator_url, manifest_releases


class DeveloperProvider(Provider):
    id = "developer"
    reliability = RELIABILITY[id]
    network = True

    def fetch(self, ctx: FetchContext) -> list[RawGame]:
        self.partial_errors = []
        config = ctx.data_dir / "developers.json"
        if not config.exists():
            return []
        bases = {b["id"]: b for b in json.loads((ctx.data_dir / "base_roms.json").read_text())["roms"]}
        out = []
        for game in json.loads(config.read_text(encoding="utf-8")):
            try:
                out.append(self.fetch_game(ctx, game, bases[game["base_rom"]]))
            except Exception as ex:
                self.partial_errors.append({"id": game["id"], "error": str(ex)[:300]})
                log("developer_game_failed", level="warn", game=game["id"], error=str(ex))
                cached = deepcopy(ctx.previous_fields(self.id, game["id"]))
                if cached.get("versions"):
                    for key in ("title", "platform", "base_game"):
                        cached.setdefault(key, game[key])
                    url = "https://github.com/" + game["repository"] if game.get("repository") else game["discovery_url"]
                    out.append(RawGame(self.id, game["id"], url, cached, pinned_id=game["id"]))
        return out

    def fetch_game(self, ctx, game, base):
        repo = game.get("repository")
        if repo:
            if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
                raise HttpError("invalid curated repository")
            official = f"https://github.com/{repo}"
            if game.get("directory"):
                directory = "" if game["directory"] == "." else game["directory"].strip("/")
                ref = game["ref"]
                response = ctx.http.get(f"https://api.github.com/repos/{repo}/contents/{quote(directory, safe='/')}?ref={quote(ref, safe='')}")
            else:
                response = ctx.http.get(f"https://api.github.com/repos/{repo}/releases?per_page=10")
            if response.status != 200:
                raise HttpError(f"release API HTTP {response.status}")
            releases = json.loads(response.body)
            if game.get("directory"):
                files = releases
                releases = []
                for entry in files:
                    match = re.fullmatch(game["file_pattern"], entry.get("name", ""))
                    if entry.get("type") != "file" or not match:
                        continue
                    releases.append({"tag_name": match.group("version"),
                        "html_url": entry["html_url"], "assets": [{"name": entry["name"],
                        "size": entry["size"], "browser_download_url": entry["download_url"], "git_blob": entry["sha"]}]})
                releases = [r["release"] for r in order_versions([{"version": r["tag_name"], "release": r} for r in releases])]
        else:
            official = game["discovery_url"]
            response = ctx.http.get(official)
            if response.status != 200:
                raise HttpError(f"creator page HTTP {response.status}")
            releases = []
            if game.get("manifest_format") == "base-rom-patch":
                doc = json.loads(response.body)
                if (doc["base"]["sha1"] != base.get("sha1") or doc["base"]["crc32"] != base.get("crc32")
                        or doc["base"]["size"] != base.get("size")):
                    raise HttpError("creator manifest base fingerprint mismatch")
                url = creator_url(game, official, doc["patch"]["file"])
                releases.append({"tag_name": doc["version"], "html_url": official, "published_at": doc.get("date"),
                    "body": "\n".join(doc.get("changes", [])), "declared_output": doc["rom"],
                    "assets": [{"name": urlsplit(url).path.rsplit("/", 1)[-1], "size": doc["patch"]["size"],
                                "browser_download_url": url, "digest": "sha256:" + doc["patch"]["sha256"]}]})
            elif game.get("manifest_format"):
                releases = manifest_releases(game, base, response, ctx.http)
            else:
                for match in re.finditer(game["download_pattern"], response.body.decode("utf-8")):
                    url = creator_url(game, official, game.get("download_url") or match.group("file"))
                    releases.append({"tag_name": match.group("version"), "html_url": official, "base_evidence": response.text(),
                        "assets": [{"name": urlsplit(url).path.rsplit("/", 1)[-1],
                                    "browser_download_url": url, "size": None}]})
            # A page's newest numeric version is selected; verified history is retained below.
            ordered = order_versions([{"version": r["tag_name"], "release": r} for r in releases])
            releases = ([r["release"] for r in ordered] if game.get("archive_member_template") or game.get("all_listed_releases") else
                        [ordered[0]["release"]] if ordered else [])
            if game.get("release_limit"):
                releases = releases[:max(1, min(10, int(game["release_limit"])))]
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
        downloaded = {}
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
                source = release.get("base_evidence") or release.get("body") or ""
                if game.get("source_sha1_path") or (game.get("source_evidence_url") and not game.get("source_label_pattern")):
                    source_url = game.get("source_evidence_url") or f"https://raw.githubusercontent.com/{repo}/{quote(tag, safe='')}/{quote(game['source_sha1_path'], safe='/')}"
                    source_response = ctx.http.get(source_url)
                    if source_response.status != 200:
                        raise HttpError("creator base hash file unavailable")
                    source = source_response.text()
                label_source = game.get("source_label_pattern")
                if label_source:
                    evidence = ctx.http.get(game["source_evidence_url"])
                    source_ok = (evidence.status == 200 and game["source_label_sha1"] == base.get("sha1")
                                 and bool(re.search(label_source, evidence.text(), re.I | re.M)))
                else:
                    crc_source = bool(game.get("source_crc32_pattern"))
                    declared = re.findall(game.get("source_crc32_pattern") or game["source_sha1_pattern"], source, re.I | re.M)
                    expected = base.get("crc32") if crc_source else base.get("sha1")
                    source_ok = len(declared) == 1 and declared[0].lower() == expected and (not crc_source or bool(base.get("size")))
                if not source_ok:
                    if accepted:
                        continue  # Older IPS releases without exact base evidence are not guessed.
                    raise HttpError("IPS source does not declare the exact configured base fingerprint")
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
            directory_path = "" if game.get("directory") == "." else game.get("directory", "").strip("/")
            prefix = (f"https://raw.githubusercontent.com/{repo}/{quote(game['ref'], safe='')}/" + (quote(directory_path, safe='/') + "/" if directory_path else "") if game.get("directory") else
                      f"https://github.com/{repo}/releases/download/{quote(tag, safe='')}/" if repo
                      else "https://" + urlsplit(url).netloc + "/")
            if not url.startswith(prefix) or not asset["name"].lower().endswith((".bps", ".ups", ".zip", ".xdelta", ".ips")):
                raise HttpError("asset is not a creator patch URL")
            if asset["size"] is not None and not 0 < asset["size"] <= CAP:
                raise HttpError("patch exceeds size cap")
            version = match.group(1)
            if game.get("asset_template") and asset["name"] != game["asset_template"].format(version=version):
                raise HttpError("asset filename disagrees with creator version")
            channel = ("prerelease" if release.get("prerelease") or
                       (game.get("channel_source") != "github" and is_prerelease(version)) else "stable")
            if game.get("channel"):
                channel = game["channel"]
            revision = game.get("version_source") == "patch-sha256"
            if revision and re.fullmatch(r"sha256:[0-9a-f]{64}", asset.get("digest") or ""):
                version = "patch-sha256-" + asset["digest"][7:]
            old = versions.get(version)
            # GitHub supplies a SHA-256 digest for immutable release assets. A changed digest forces revalidation.
            if old and not manifest and not release.get("declared_output") and asset.get("digest") == "sha256:" + old["variants"][0]["install"]["steps"][0]["sha256"]:
                old["channel"] = channel
                old["changelog"] = (release.get("body") or "")[:16000]
                old["changelog_url"] = release["html_url"]
                old["date"] = (release.get("published_at") or "")[:10] or None
                if revision:
                    old["notes"] = old.get("notes", "").replace("No numbered upstream game version. This patch revision", "This checksum-based patch revision")
                for field in ("save_compat", "save_compat_notes", "save_compat_source"):
                    if field in game:
                        old[field] = game[field]
                release_order.append(version)
                accepted += 1
                continue
            limit = ctx.http.max_bytes
            try:
                ctx.http.max_bytes = CAP
                if url not in downloaded:
                    downloaded[url] = ctx.http.get(url)
                patch = downloaded[url]
            finally:
                ctx.http.max_bytes = limit
            if patch.status != 200 or not 0 < len(patch.body) <= CAP or (asset["size"] is not None and len(patch.body) != asset["size"]):
                raise HttpError("patch download failed or size changed")
            sha = hashlib.sha256(patch.body).hexdigest()
            if asset.get("digest") and asset["digest"] != "sha256:" + sha:
                raise HttpError("release asset digest mismatch")
            if asset.get("git_blob"):
                blob = hashlib.sha1(b"blob " + str(len(patch.body)).encode() + b"\0" + patch.body).hexdigest()
                if blob != asset["git_blob"]:
                    raise HttpError("creator file changed since repository listing")
            if revision:
                version = "patch-sha256-" + sha
            release_order.append(version)
            data = patch.body
            member = None
            if asset["name"].lower().endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    member_pattern = (re.escape(game["archive_member_template"].format(version=version))
                                      if game.get("archive_member_template") else game.get("archive_member_pattern", r".*\.(?:bps|ups)"))
                    members = [i for i in archive.infolist() if not i.is_dir()
                               and re.fullmatch(member_pattern, i.filename)]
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
                notes = "Creator declares the base fingerprint; patch SHA-256 and IPS framing verified. No output checksum published; external ROM version identification unavailable. Runtime untested."
                if game.get("source_label_pattern"):
                    notes = "Creator names the exact base game/revision, mapped to its independently reviewed SHA-1; patch SHA-256 and IPS framing verified. No output checksum published; arbitrary external ROM version unknown. Runtime untested."
            elif output:
                if sha != output["sha256"] or vcdiff_target_size(data) != manifest["decodedRomBytes"]:
                    raise HttpError("xdelta patch does not match creator release manifest")
                install.update(output_sha256=output["decodedRomSha256"], output_size=manifest["decodedRomBytes"])
                fmt = "xdelta"
                notes = "Creator-declared exact base, patch SHA-256, VCDIFF framing and declared output SHA-256/size checked. ROM application/runtime untested."
            elif game.get("format") == "xdelta":
                target = release.get("declared_output") or {}
                size = vcdiff_target_size(data, allow_lzma=game.get("allow_lzma", False))
                if not re.fullmatch(r"[0-9a-f]{40}", target.get("sha1", "")):
                    raise HttpError("creator xdelta output SHA-1 missing")
                install.update(output_sha1=target["sha1"], output_size=size)
                fmt = "xdelta"
                notes = "Creator base evidence, patch SHA-256, VCDIFF framing/sections and declared output SHA-1 checked. Updated LZMA-capable client required; runtime untested."
            else:
                footer = patch_footer(data)
                if (not footer.get("patch_crc_ok") or footer["src_crc32"] != base.get("crc32")
                        or footer["source_size"] != base.get("size")):
                    raise HttpError("patch does not match its declared base ROM")
                install.update(output_crc32=footer["dst_crc32"], output_size=footer["target_size"])
                if release.get("declared_output"):
                    declared = release["declared_output"]
                    if declared.get("crc32", footer["dst_crc32"]) != footer["dst_crc32"] or declared.get("size", footer["target_size"]) != footer["target_size"]:
                        raise HttpError("creator manifest target disagrees with patch footer")
                    for field, length in (("sha1", 40), ("sha256", 64)):
                        if field not in declared:
                            continue
                        if not re.fullmatch(r"[0-9a-f]{%d}" % length, declared.get(field, "")):
                            raise HttpError("invalid creator target hash")
                        install["output_" + field] = declared[field]
                fmt = footer["format"]
                notes = "Creator patch SHA-256, patch CRC32, source CRC32 and source size verified. Runtime untested."
            install["steps"] = [{"format": fmt, "url": url, "sha256": sha, "size": len(patch.body)}]
            if member:
                install["steps"][0]["archive_member"] = member
            if revision:
                notes = "This checksum-based patch revision is its exact SHA-256; observed revision history determines updates. Source label: " + tag + ". " + notes
            versions[version] = {"version": version,
                "channel": channel,
                "date": (release.get("published_at") or "")[:10] or None,
                "changelog": (release.get("body") or "")[:16000], "changelog_url": release["html_url"],
                "save_compat": game.get("save_compat", "unknown"), "verified": True, "provider": self.id,
                "notes": notes,
                "variants": [{"id": game.get("variant_id", "standard"), "label": game.get("variant_label", "Standard"), "default": True, "install": install}]}
            if game.get("save_compat_notes"):
                versions[version]["save_compat_notes"] = game["save_compat_notes"]
                versions[version]["save_compat_source"] = game["save_compat_source"]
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
        if game.get("languages"):
            data["languages"] = game["languages"]
        if game.get("authors"):
            data["authors"] = game["authors"]
        return RawGame(self.id, game["id"], official, data, pinned_id=game["id"])
