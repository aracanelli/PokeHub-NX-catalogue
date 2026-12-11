import pytest

from conftest import FIX, make_http
from pokehub_catalogue.http import HttpError
from pokehub_catalogue.providers import FetchContext, DATA_DIR
from pokehub_catalogue.providers.hackdex import HackdexProvider, parse_page, parse_sitemap
from pokehub_catalogue.providers.hackdex import to_record
from pokehub_catalogue.providers.base_roms import load_base_roms

HD = FIX / "hackdex"
BASE = "https://www.hackdex.app"
CHECKPOINT = (429, "<!DOCTYPE html><html><head><title>Vercel Security Checkpoint</title></head></html>")


def routes(**extra):
    r = {
        BASE + "/robots.txt": (200, (HD / "robots.txt").read_text()),
        BASE + "/sitemap.xml": (200, (HD / "sitemap.xml").read_text(encoding="utf-8")),
        BASE + "/hack/synthetic-quest": (200, (HD / "synthetic-quest.html").read_text(encoding="utf-8")),
        BASE + "/hack/mystery-base": (200, (HD / "mystery-base.html").read_text(encoding="utf-8")),
    }
    r.update(extra)
    return r


def test_parse_sitemap_only_hack_pages_on_hackdex():
    sm = parse_sitemap((HD / "sitemap.xml").read_bytes())
    assert [s["slug"] for s in sm] == ["synthetic-quest", "mystery-base", "gone"]
    assert sm[0]["lastmod"] == "2026-12-01"


def test_parse_page_open_graph():
    p = parse_page((HD / "synthetic-quest.html").read_text(encoding="utf-8"))
    assert p == {"title": "Synthetic Quest", "base_name": "Pokémon FireRed (Rev 0)", "description": "A test region & story.",
                 "authors": ["tester"], "updated": "2026-12-01", "cover": "https://images.hackdex.app/synthetic-quest/box.png"}


def test_json_ld_release_version_becomes_a_manual_update_record():
    page = (HD / "synthetic-quest.html").read_text(encoding="utf-8") + '''
        <script type="application/ld+json">{"@context":"https://schema.org","@type":"CreativeWork",
          "name":"Synthetic Quest","version":"1.2.3","dateModified":"2026-12-10T12:00:00Z",
          "isBasedOn":{"@type":"VideoGame","name":"Pokémon FireRed (Rev 0)"}}</script>'''
    parsed = parse_page(page)
    assert parsed["version"] == "1.2.3"
    roms = {r["sha1"]: r for r in load_base_roms(DATA_DIR) if r.get("sha1")}
    record = to_record("synthetic-quest", BASE + "/hack/synthetic-quest", parsed, roms)
    assert record["versions"][0]["version"] == "1.2.3"
    assert record["versions"][0]["variants"][0]["install"]["type"] == "manual"


def test_json_ld_ignores_other_games_and_unpublished_version_labels():
    page = (HD / "synthetic-quest.html").read_text(encoding="utf-8")
    other = '<script type="application/ld+json">{"@type":"CreativeWork","name":"Other Game","version":"9.0"}</script>'
    assert "version" not in parse_page(page + other)
    pending = other.replace("Other Game", "Synthetic Quest").replace("9.0", "Pre-release")
    assert "version" not in parse_page(page + pending)


def test_parse_page_ignores_not_found_and_archive():
    assert parse_page('<meta property="og:title" content="Hack not found"/>') == {}


def test_creator_version_labels_are_preserved_and_archives_have_no_installs():
    page = (HD / "synthetic-quest.html").read_text(encoding="utf-8")
    script = '<script type="application/ld+json">{"@type":"CreativeWork","name":"Synthetic Quest","version":"%s"}</script>'
    assert parse_page(page + script % "Beta 5.7")["version"] == "Beta 5.7"
    assert parse_page(page + script % "9.17f")["version"] == "9.17f"
    parsed = parse_page(page + script % "Archive")
    roms = {r["sha1"]: r for r in load_base_roms(DATA_DIR) if r.get("sha1")}
    record = to_record("synthetic-quest", BASE + "/hack/synthetic-quest", parsed, roms)
    assert record["versions"] == []


def test_fetch_maps_base_rom_by_sha1_and_links_only():
    http = make_http(routes())
    raws = {r.external_id: r for r in HackdexProvider().fetch(FetchContext(http=http, max_pages=10))}
    assert set(raws) == {"synthetic-quest", "mystery-base"}          # "gone" 404 -> no title -> skipped
    q = raws["synthetic-quest"].data
    assert (q["platform"], q["base_game"]) == ("gba", "pokemon-firered")
    inst = q["versions"][0]["variants"][0]["install"]
    assert inst == {"type": "manual", "base_roms": ["pokemon-firered-usa-rev0"], "format": None,
                    "instructions_url": BASE + "/hack/synthetic-quest", "expected_patch_sha256": None}
    assert q["versions"][0]["version"] == "unknown"                  # never invented
    assert q["links"] == [{"kind": "hackdex", "url": BASE + "/hack/synthetic-quest", "label": "Get the patch on HackDex"}]
    m = raws["mystery-base"].data                                       # base ROM we do not track: link only
    assert "versions" not in m and "base_game" not in m
    urls = [u for u, _ in http.net.calls]
    assert not any("/api/" in u for u in urls)
    assert http.sleeps and min(http.sleeps) >= 1.0


def test_checkpoint_fails_provider_without_retrying_around_it():
    http = make_http(routes(**{BASE + "/sitemap.xml": CHECKPOINT}))
    with pytest.raises(HttpError):
        HackdexProvider().fetch(FetchContext(http=http, max_pages=10))
    assert not any("/hack/" in u for u, _ in http.net.calls)


def test_unreadable_robots_blocks_everything():
    http = make_http(routes(**{BASE + "/robots.txt": CHECKPOINT}))
    with pytest.raises(HttpError):
        HackdexProvider().fetch(FetchContext(http=http, max_pages=10))
    assert [u for u, _ in http.net.calls if not u.endswith("/robots.txt")] == []


def test_known_pages_are_refreshed_for_new_version_metadata():
    prev = {"synthetic-quest": {"id": "synthetic-quest", "title": "Synthetic Quest", "updated": "2026-12-01",
                                "provenance": {"title": "hackdex", "updated": "hackdex"},
                                "sources": [{"provider": "hackdex", "external_id": "synthetic-quest"}]}}
    http = make_http(routes())
    raws = {r.external_id: r for r in HackdexProvider().fetch(FetchContext(http=http, max_pages=10, previous=prev))}
    assert BASE + "/hack/synthetic-quest" in [u for u, _ in http.net.calls]
    assert raws["synthetic-quest"].data["title"] == "Synthetic Quest"
