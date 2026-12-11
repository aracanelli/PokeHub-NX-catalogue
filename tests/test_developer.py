import hashlib
import json
import struct
import zlib
import io
import zipfile

import pytest

from conftest import make_http
from pokehub_catalogue.http import HttpError
from pokehub_catalogue.providers import FetchContext
from pokehub_catalogue.providers.developer import DeveloperProvider


def setup(tmp_path, *, bad_crc=False):
    body = b"BPS1" + bytes([0x90, 0xa0, 0x80]) + struct.pack("<II", 0x12345678, 0xabcdef01)
    body += struct.pack("<I", zlib.crc32(body) ^ int(bad_crc))
    game = {"id": "test", "title": "Test", "repository": "creator/test", "asset_pattern": r"test\.bps",
            "base_rom": "base", "base_game": "pokemon-emerald", "platform": "gba"}
    base = {"id": "base", "size": 16, "crc32": "12345678"}
    url = "https://github.com/creator/test/releases/download/v2.0/test.bps"
    release = {"tag_name": "v2.0", "html_url": "https://github.com/creator/test/releases/tag/v2.0",
               "published_at": "2026-12-11T00:00:00Z", "assets": [{"name": "test.bps", "size": len(body),
                "browser_download_url": url, "digest": "sha256:" + hashlib.sha256(body).hexdigest()}]}
    routes = {"https://api.github.com/repos/creator/test/releases?per_page=10": (200, json.dumps([release])), url: (200, body)}
    return game, base, release, routes


def test_creator_release_verifies_patch_and_exposes_rom_fingerprint(tmp_path):
    game, base, _, routes = setup(tmp_path)
    raw = DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)), game, base)
    version = raw.data["versions"][0]
    assert version["version"] == "2.0" and version["verified"]
    install = version["variants"][0]["install"]
    assert install["output_crc32"] == "abcdef01" and install["output_size"] == 32
    assert version["save_compat"] == "unknown"


def test_cached_patch_still_refreshes_release_notes(tmp_path):
    game, base, release, routes = setup(tmp_path)
    raw = DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)), game, base)
    previous = {"test": {**raw.data, "provenance": {"versions": "developer"},
                           "sources": [{"provider": "developer", "external_id": "test"}]}}
    release["body"] = "Updated creator notes"
    routes["https://api.github.com/repos/creator/test/releases?per_page=10"] = (200, json.dumps([release]))
    http = make_http(routes)
    fresh = DeveloperProvider().fetch_game(FetchContext(http=http, previous=previous), game, base)
    assert fresh.data["versions"][0]["changelog"] == "Updated creator notes"
    assert not any("/releases/download/" in u for u, _ in http.net.calls)


def test_new_release_keeps_verified_history_and_reports_an_update(tmp_path):
    from pokehub_catalogue.versioning import update_available
    game, base, release, routes = setup(tmp_path)
    first = DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)), game, base)
    previous = {"test": {**first.data, "provenance": {"versions": "developer"},
                           "sources": [{"provider": "developer", "external_id": "test"}]}}
    old_url = release["assets"][0]["browser_download_url"]
    release["tag_name"] = "v2.1"
    release["html_url"] = release["html_url"].replace("v2.0", "v2.1")
    new_url = old_url.replace("v2.0", "v2.1")
    release["assets"][0]["browser_download_url"] = new_url
    routes[new_url] = routes[old_url]
    routes["https://api.github.com/repos/creator/test/releases?per_page=10"] = (200, json.dumps([release]))
    fresh = DeveloperProvider().fetch_game(FetchContext(http=make_http(routes), previous=previous), game, base)
    versions = fresh.data["versions"]
    assert [v["version"] for v in versions] == ["2.1", "2.0"]
    assert update_available(versions, "2.0") is True
    assert update_available(versions, "2.1") is False


@pytest.mark.parametrize("problem", ["crc", "base", "digest", "rom_asset", "host"])
def test_untrusted_release_is_not_installable(tmp_path, problem):
    game, base, release, routes = setup(tmp_path, bad_crc=problem == "crc")
    if problem == "base":
        base["size"] = 17
    if problem == "digest":
        release["assets"][0]["digest"] = "sha256:" + "0" * 64
    if problem == "rom_asset":
        release["assets"][0]["name"] = "test.gba"
    if problem == "host":
        release["assets"][0]["browser_download_url"] = "https://other.example/test.bps"
    routes["https://api.github.com/repos/creator/test/releases?per_page=10"] = (200, json.dumps([release]))
    with pytest.raises(HttpError):
        DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)), game, base)


@pytest.mark.parametrize("tag,pattern,expected", [
    ("Release-v2.0.6", r"Release-v([0-9]+(?:\.[0-9]+)*)", "2.0.6"),
    ("M9.17f", r"M([0-9]+(?:\.[0-9]+)*[a-z]?)", "9.17f"),
    ("V2.0", None, "2.0"),
])
def test_curated_version_tags(tmp_path, tag, pattern, expected):
    game, base, release, routes = setup(tmp_path)
    if pattern:
        game["version_pattern"] = pattern
    old = release["assets"][0]["browser_download_url"]
    url = old.replace("v2.0", tag)
    routes[url] = routes[old]
    release["tag_name"] = tag
    release["assets"][0]["browser_download_url"] = url
    routes["https://api.github.com/repos/creator/test/releases?per_page=10"] = (200, json.dumps([release]))
    result = DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)), game, base)
    assert result.data["versions"][0]["version"] == expected


@pytest.mark.parametrize("members,valid", [(["patch.bps"], True),
    (["one.bps", "two.bps"], False), (["../patch.bps"], False), (["game.gba"], False)])
def test_creator_zip_verifies_selected_patch(tmp_path, members, valid):
    game, base, release, routes = setup(tmp_path)
    asset = release["assets"][0]
    patch = routes[asset["browser_download_url"]][1]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for member in members:
            archive.writestr(member, patch)
    body = buf.getvalue()
    asset.update(name="test.zip", size=len(body), digest="sha256:" + hashlib.sha256(body).hexdigest(),
                 browser_download_url=asset["browser_download_url"].replace(".bps", ".zip"))
    game["asset_pattern"] = r"test\.zip"
    routes[asset["browser_download_url"]] = (200, body)
    routes["https://api.github.com/repos/creator/test/releases?per_page=10"] = (200, json.dumps([release]))
    if valid:
        result = DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)), game, base)
        install = result.data["versions"][0]["variants"][0]["install"]
        assert install["steps"][0]["archive_member"] == "patch.bps"
        assert install["output_crc32"] == "abcdef01"
        assert install["steps"][0]["sha256"] == hashlib.sha256(body).hexdigest()
    else:
        with pytest.raises(HttpError):
            DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)), game, base)


def test_creator_page_discovers_newest_patch_without_manual_version(tmp_path):
    game, base, release, routes = setup(tmp_path)
    patch = routes[release["assets"][0]["browser_download_url"]][1]
    del game["repository"]
    game.update(discovery_url="https://creator.example/hack/", asset_pattern=r"test.*\.bps",
        download_pattern=r'href="(?P<file>test(?P<version>[0-9.]+)\.bps)"')
    routes.update({"https://creator.example/hack/": (200, '<a href="test2.0.bps">Old</a><a href="test2.1.bps">New</a>'),
                   "https://creator.example/hack/test2.1.bps": (200, patch)})
    result = DeveloperProvider().fetch_game(FetchContext(http=make_http(routes)), game, base)
    assert result.data["versions"][0]["version"] == "2.1"
    assert result.data["versions"][0]["verified"]
