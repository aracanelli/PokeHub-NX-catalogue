import pytest

from pokehub_catalogue.merge import merge
from pokehub_catalogue.model import RawGame, normalize_title, title_markers
from pokehub_catalogue.publish import validate


def raw(provider, ext, title, platform="gba", base="pokemon-firered", **data):
    d = {"title": title, **data}
    if platform:
        d["platform"] = platform
    if base:
        d["base_game"] = base
    return RawGame(provider, ext, f"https://{provider}.test/{ext}", d, pinned_id=ext if provider == "manual" else None)


def ids(games):
    return sorted(g.id for g in games)


def test_normalize():
    assert normalize_title("Pokémon Hyper Emerald: Lost Artifacts V5.7 (October 2026)") == "hyper emerald lost artifacts"
    assert normalize_title("Pokemon Radical Red 4.1") == "radical red"


def test_radical_red_vs_hard_not_merged():
    gs = merge([raw("manual", "radical-red", "Pokémon Radical Red"), raw("pokesmith", "rrh", "Pokémon Radical Red Hard")])
    assert len(gs) == 2


@pytest.mark.parametrize("other", ["Radical Red Redux", "Radical Red Remake", "Radical Red Plus", "Radical Red DX",
                                   "Radical Red Translation", "Radical Red Easy", "Radical Red Version", "Radical Red 2"])
def test_edition_markers_never_merge(other):
    assert len(merge([raw("manual", "radical-red", "Pokémon Radical Red"), raw("pokesmith", "x", other)])) == 2


def test_markers():
    assert title_markers("Foo Hard") != title_markers("Foo")
    assert title_markers("Foo v1.2 (June 2026)") == title_markers("Foo")


def test_exact_and_normalized_merge_keeps_sources():
    gs = merge([raw("pokesmith", "rr", "Radical Red v4.1"), raw("manual", "radical-red", "Pokémon Radical Red")])
    assert ids(gs) == ["radical-red"]
    g = gs[0].to_record()
    assert {s["provider"] for s in g["sources"]} == {"manual", "pokesmith"}
    assert g["title"] == "Pokémon Radical Red" and "Radical Red v4.1" in g["alt"]


def test_alt_title_match():
    m = raw("manual", "generation-3-evolved", "Pokémon Generation 3 Evolved", alt=["Gen 3 Evolved"])
    assert len(merge([m, raw("pokesmith", "g3e", "Gen 3 Evolved")])) == 1


def test_platform_or_base_mismatch_blocks_merge():
    assert len(merge([raw("manual", "a", "Pokémon Foo"), raw("pokesmith", "b", "Pokemon Foo", platform="nds")])) == 2
    assert len(merge([raw("manual", "a", "Pokémon Foo"), raw("pokesmith", "b", "Pokemon Foo", base="pokemon-emerald")])) == 2


def test_missing_platform_is_wildcard_for_exact_title():
    assert len(merge([raw("manual", "a", "Pokémon Foo"), raw("pokesmith", "b", "Pokemon Foo", platform=None, base=None)])) == 1


def test_fuzzy_requires_same_platform_and_base():
    a, b = "Pokemon Emerald Kaizo Adventure", "Pokemon Emerald Kaizo Adventures"
    assert len(merge([raw("manual", "a", a, base="pokemon-emerald"), raw("pokesmith", "b", b, base="pokemon-emerald")])) == 1
    assert len(merge([raw("manual", "a", a, base="pokemon-emerald"), raw("pokesmith", "b", b, base=None)])) == 2
    assert len(merge([raw("manual", "a", a, base="pokemon-emerald"), raw("pokesmith", "b", b, base="pokemon-firered")])) == 2
    assert len(merge([raw("manual", "a", a, base="pokemon-emerald"), raw("pokesmith", "b", b, platform="nds", base="pokemon-emerald")])) == 2


def test_fuzzy_is_conservative():
    assert len(merge([raw("manual", "a", "Pokemon Emerald Rouge"), raw("pokesmith", "b", "Pokemon Emerald Rogue")])) == 2


def test_official_url_match():
    m = raw("manual", "a", "Totally Different Name")
    m.data["links"] = [{"kind": "official", "url": "https://Example.com/hack/", "provider": "manual"}]
    p = raw("pokesmith", "b", "Another Name")
    p.data["links"] = [{"kind": "official", "url": "http://www.example.com/hack", "provider": "pokesmith"}]
    assert len(merge([m, p])) == 1


def test_conflict_resolution_prefers_reliability_and_fills_gaps():
    m = raw("manual", "a", "Pokémon Foo", description="manual desc", cover=None, status="complete")
    s = raw("pokesmith", "b", "Pokemon Foo", description="smith desc", cover="https://img.test/c.png", status="active")
    sh = raw("sheets_seed", "c", "Pokemon Foo", description="sheet desc", status="hiatus", authors=["sheet author"])
    g = merge([sh, s, m])[0]
    r = g.record
    assert (r["description"], r["status"], r["cover"], r["authors"]) == ("manual desc", "complete", "https://img.test/c.png", ["sheet author"])
    assert g.provenance["description"] == "manual" and g.provenance["cover"] == "pokesmith" and g.provenance["authors"] == "sheets_seed"


def test_versions_come_from_most_reliable_source():
    mv = [{"version": "1.0", "channel": "stable", "save_compat": "unknown", "variants": []}]
    m = raw("manual", "a", "Pokémon Foo", versions=mv)
    s = raw("pokesmith", "b", "Pokemon Foo", versions=[{"version": "9", "channel": "stable", "save_compat": "unknown", "variants": []}])
    g = merge([s, m])[0]
    assert g.record["versions"] == mv and g.provenance["versions"] == "manual"


def test_missing_metadata_record_is_schema_valid():
    g = merge([RawGame("pokesmith", "bare", "https://pokesmith.test/bare", {"title": "Bare Hack"})])[0].to_record()
    assert g["id"] == "bare-hack" and "platform" not in g
    validate("game", g, "bare")
    assert g["versions"] == [] and g["status"] == "unknown"


def test_overrides_force_merge_split_and_fields():
    a, b = raw("manual", "a", "Alpha Name"), raw("pokesmith", "b", "Completely Other")
    assert len(merge([a, b], {"force_merge": [["manual:a", "pokesmith:b"]]})) == 1
    c, d = raw("manual", "c", "Same Title"), raw("pokesmith", "d", "Same Title")
    assert len(merge([c, d], {"force_split": [["manual:c", "pokesmith:d"]]})) == 2
    g = merge([c], {"fields": {"c": {"description": "override!"}}})[0]
    assert g.record["description"] == "override!" and g.provenance["description"] == "override"


def test_ids_stable_and_unique():
    s1, s2 = raw("pokesmith", "x1", "Dup Game"), raw("pokesmith", "x2", "Dup Game")      # same provider: never auto-merged
    gs = merge([s1, s2])
    assert len(set(ids(gs))) == 2
    gs = merge([raw("pokesmith", "x1", "Renamed Game")], prev_ids={("pokesmith", "x1"): "old-id"})
    assert ids(gs) == ["old-id"]
