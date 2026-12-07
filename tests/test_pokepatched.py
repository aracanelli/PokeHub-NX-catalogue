import pytest

from conftest import FIX, make_http
from pokehub_catalogue.http import HttpError
from pokehub_catalogue.providers import FetchContext
from pokehub_catalogue.providers.pokepatched import PokepatchedProvider, creator_link, parse_page, parse_sitemap

PP = FIX / "pokepatched"
BASE = "https://pokepatched.com"


def routes(**extra):
    r = {
        BASE + "/robots.txt": (200, (PP / "robots.txt").read_text()),
        BASE + "/sitemap-0.xml": (200, (PP / "sitemap-0.xml").read_text(encoding="utf-8")),
        BASE + "/hacks/synthetic-quest/": (200, (PP / "synthetic-quest.html").read_text(encoding="utf-8")),
        BASE + "/hacks/no-data/": (200, (PP / "no-data.html").read_text(encoding="utf-8")),
        BASE + "/hacks/pc-fangame/": (200, (PP / "pc-fangame.html").read_text(encoding="utf-8")),
    }
    r.update(extra)
    return r


def test_parse_sitemap_only_hack_pages():
    assert [s["slug"] for s in parse_sitemap((PP / "sitemap-0.xml").read_bytes())] == ["synthetic-quest", "no-data", "pc-fangame"]


def test_parse_page_json_ld_and_creator_links_only():
    p = parse_page((PP / "synthetic-quest.html").read_text(encoding="utf-8"))
    assert p == {
        "title": "Synthetic Quest", "description": "A test region & story.",
        "cover": "https://img.example/synthetic-quest/cover.jpg", "authors": ["tester"],
        "platform": "gba", "base_game": "pokemon-firered",
        "links": [{"kind": "release", "url": "https://github.com/tester/synthetic-quest/raw/main/quest.ips",
                   "label": "Download from github.com (creator)"}],
    }
    assert "updated" not in p and "released" not in p     # JSON-LD dates are page dates, not game dates


def test_parse_page_without_video_game_is_empty():
    assert parse_page((PP / "no-data.html").read_text(encoding="utf-8")) == {}


@pytest.mark.parametrize("url,ok", [
    ("https://patch.example.net/patches/4.1.zip", True),
    ("https://github.com/a/b/raw/main/x.ips", True),
    ("https://www.mediafire.com/file/x/Game.zip/file", False),
    ("https://mega.nz/file/x#k", False),
    ("https://drive.google.com/file/d/x", False),
    ("https://creator.example/Game-English-ROM.zip", False),
    ("https://creator.example/game.nds", False),
    ("http://creator.example/game.ups", False),
])
def test_creator_link_filter(url, ok):
    assert creator_link(url) is ok


def test_fetch_keeps_rom_hacks_only_and_rate_limits():
    http = make_http(routes())
    raws = {r.external_id: r for r in PokepatchedProvider().fetch(FetchContext(http=http, max_pages=10))}
    assert set(raws) == {"synthetic-quest"}                                 # no-data: no JSON-LD; pc-fangame: no platform
    assert BASE + "/hacks/pc-fangame/" in [u for u, _ in http.net.calls]
    assert raws["synthetic-quest"].url == BASE + "/hacks/synthetic-quest/"
    assert "versions" not in raws["synthetic-quest"].data                   # link only, never an install
    assert http.sleeps and min(http.sleeps) >= 1.0
    assert not any("mediafire" in u or "mega.nz" in u for u, _ in http.net.calls)


def test_known_pages_not_refetched_and_links_kept():
    link = {"kind": "release", "url": "https://github.com/x/y/raw/main/q.ips", "label": "l", "provider": "pokepatched"}
    prev = {"synthetic-quest": {"id": "synthetic-quest", "title": "Synthetic Quest", "platform": "gba", "base_game": "pokemon-firered",
                                "provenance": {"title": "pokepatched", "platform": "pokepatched", "base_game": "pokepatched"},
                                "links": [link, {"kind": "official", "url": "https://o.example/", "provider": "manual"}],
                                "sources": [{"provider": "pokepatched", "external_id": "synthetic-quest"}]}}
    http = make_http(routes())
    raws = {r.external_id: r for r in PokepatchedProvider().fetch(FetchContext(http=http, max_pages=10, previous=prev))}
    assert BASE + "/hacks/synthetic-quest/" not in [u for u, _ in http.net.calls]
    assert raws["synthetic-quest"].data == {"title": "Synthetic Quest", "platform": "gba", "base_game": "pokemon-firered",
                                            "links": [link]}


def test_sitemap_failure_fails_provider():
    http = make_http(routes(**{BASE + "/sitemap-0.xml": (503, "")}))
    with pytest.raises(HttpError):
        PokepatchedProvider().fetch(FetchContext(http=http, max_pages=10))


def test_base_game_doubled_prefix_collapsed():
    page = '<script type="application/ld+json">{"@type":"VideoGame","name":"X","gamePlatform":"NDS","isBasedOn":"Pokémon Pokémon White 2"}</script>'
    assert parse_page(page)["base_game"] == "pokemon-white-2"
    assert parse_page(page.replace("White 2", "Leaf Green"))["base_game"] == "pokemon-leafgreen"
