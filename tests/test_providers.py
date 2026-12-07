import pytest

from conftest import FIX, make_http, pokesmith_routes
from pokehub_catalogue.http import Http, HttpError, RobotsDisallowed
from pokehub_catalogue.providers import FetchContext
from pokehub_catalogue.providers.manual import ManualProvider
from pokehub_catalogue.providers.pokesmith import PokesmithProvider, parse_feed, parse_page, parse_sitemap
from pokehub_catalogue.providers.sheets_seed import parse_csv


def test_parse_feed():
    items = parse_feed((FIX / "feed.xml").read_bytes())
    assert [i["title"] for i in items] == ["Pokemon Crestfall", "Radical Red", "Pokémon Radical Red Hard", "Celia's Stupid Romhack"]
    assert items[0]["pub"] == "2026-09-30"
    assert items[3]["pub"] is None and items[3]["description"] == "A puzzle hack."   # bad date tolerated


def test_parse_sitemap_only_hacks():
    sm = parse_sitemap((FIX / "sitemap-hacks.xml").read_bytes())
    assert len(sm) == 5 and all("/hacks/" in s["url"] for s in sm)
    assert sm[0]["lastmod"] == "2026-12-02"


def test_xml_with_entities_rejected():
    with pytest.raises(HttpError):
        parse_feed(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><rss><channel/></rss>')


def test_parse_page():
    p = parse_page((FIX / "page_crestfall.html").read_text(encoding="utf-8"))
    assert p == {"title": "Pokemon Crestfall", "platform": "gba", "description": "A new region in Enpale.",
                 "cover": "https://example.invalid/cf.png", "base_game": "pokemon-emerald", "status": "complete",
                 "authors": ["Nanday0"]}


def test_parse_page_missing_metadata():
    assert parse_page("<html><body>nothing here</body></html>") == {}


def ctx(http, **kw):
    return FetchContext(http=http, **kw)


def test_pokesmith_fetch_polite():
    http = make_http(pokesmith_routes())
    raws = {r.external_id: r for r in PokesmithProvider().fetch(ctx(http, max_pages=10))}
    assert set(raws) == {"pokemon-crestfall", "radical-red", "pokemon-radical-red-hard", "celias"}   # sitemap-only: no title -> skipped
    c = raws["pokemon-crestfall"]
    assert (c.data["platform"], c.data["base_game"], c.provider) == ("gba", "pokemon-emerald", "pokesmith")
    assert "versions" not in c.data and "links" not in c.data      # metadata only
    assert raws["celias"].data["title"] == "Celia's Stupid Romhack"   # page 404 -> falls back to feed title
    assert http.sleeps and min(http.sleeps) >= 1.0                   # >= 1s between requests
    assert all(h["User-Agent"].startswith("PokeHubNX-CatalogueBot/0.1 (+https://github.com/aracanelli/PokeHub-NX-catalogue)")
               for _, h in http.net.calls)
    assert http.net.calls[0][0].endswith("/robots.txt")


def test_pokesmith_page_cap():
    http = make_http(pokesmith_routes())
    PokesmithProvider().fetch(ctx(http, max_pages=2))
    assert len([u for u, _ in http.net.calls if "/hacks/" in u]) == 2


def test_pokesmith_reuses_cached_page_fields():
    http = make_http(pokesmith_routes())
    prev = {"x": {"id": "x", "sources": [{"provider": "pokesmith", "external_id": "pokemon-crestfall"}],
                  "provenance": {"platform": "pokesmith", "title": "pokesmith"}, "platform": "gba", "title": "Pokemon Crestfall"}}
    raws = {r.external_id: r for r in PokesmithProvider().fetch(ctx(http, max_pages=10, previous=prev))}
    assert not any(u.endswith("pokemon-crestfall") for u, _ in http.net.calls)
    assert raws["pokemon-crestfall"].data["platform"] == "gba"


def test_robots_disallow_pages_but_feed_ok():
    routes = pokesmith_routes(**{"https://www.pokesmith.com/robots.txt": (200, "User-agent: *\nDisallow: /hacks\n")})
    http = make_http(routes)
    raws = PokesmithProvider().fetch(ctx(http, max_pages=10))
    assert not any("/hacks/" in u for u, _ in http.net.calls)
    assert {r.data["title"] for r in raws} >= {"Pokemon Crestfall"}     # feed titles still ingested


def test_robots_disallow_feed_fails_provider():
    routes = pokesmith_routes(**{"https://www.pokesmith.com/robots.txt": (200, "User-agent: *\nDisallow: /feed.xml\n")})
    with pytest.raises(RobotsDisallowed):
        PokesmithProvider().fetch(ctx(make_http(routes), max_pages=10))


def test_robots_unreadable_is_conservative():
    http = make_http({"https://x.test/robots.txt": (503, b""), "https://x.test/a": (200, b"hi")}, retries=0)
    with pytest.raises(RobotsDisallowed):
        http.get("https://x.test/a")


def test_retry_exponential_backoff():
    n = {"i": 0}

    def flaky():
        n["i"] += 1
        return (503, b"") if n["i"] < 3 else (200, b"ok")
    http = make_http({"https://x.test/a": flaky}, min_interval=0, respect_robots=False, backoff=1.0)
    assert http.get("https://x.test/a").body == b"ok"
    assert http.sleeps == [1.0, 2.0]


def test_retries_exhausted_and_timeouts():
    http = make_http({"https://x.test/a": TimeoutError("timed out")}, min_interval=0, respect_robots=False, retries=2)
    with pytest.raises(HttpError, match="3 attempts"):
        http.get("https://x.test/a")
    assert http.requests == 3


def test_https_only_and_request_cap():
    http = make_http({"https://x.test/a": (200, b"x")}, min_interval=0, respect_robots=False, max_requests=2)
    with pytest.raises(HttpError):
        http.get("http://x.test/a")
    http.get("https://x.test/a")
    http.get("https://x.test/a")
    with pytest.raises(HttpError, match="cap"):
        http.get("https://x.test/a")


def test_default_http_is_polite():
    h = Http()
    assert h.min_interval >= 1.0 and h.timeout > 0 and "PokeHubNX-CatalogueBot" in h.user_agent


def test_manual_provider_seed(data_dir):
    raws = ManualProvider().fetch(FetchContext(http=None, data_dir=data_dir))
    assert {r.external_id for r in raws} == {"radical-red", "generation-3-evolved", "origin-heartgold", "infinite-fusion"}
    assert all("sources" not in r.data and r.pinned_id for r in raws)


def test_sheets_csv():
    csv_text = ("Title,Base,Link,Version,Development Status\nFoo Hack,FireRed,https://forum.example/t/1,1.0,Complete\n"
                ",x,,,\nBar,Weird,http://insecure,,?\n")
    raws = parse_csv(csv_text)
    assert [r.data["title"] for r in raws] == ["Foo Hack", "Bar"]
    assert raws[0].data["base_game"] == "pokemon-firered" and raws[0].data["status"] == "complete"
    assert "base_game" not in raws[1].data and "links" not in raws[1].data
