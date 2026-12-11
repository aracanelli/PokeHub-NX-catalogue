from pokehub_catalogue.merge import merge
from pokehub_catalogue.model import RawGame
from pokehub_catalogue.providers import FetchContext
from pokehub_catalogue.providers.manual import ManualProvider
from pokehub_catalogue.publish import index_entry


def test_generation3_creator_releases_are_not_masked_by_old_manual_unknown_version():
    manual = next(r for r in ManualProvider().fetch(FetchContext(http=None)) if r.external_id == "generation-3-evolved")
    creator = RawGame("developer", "generation-3-evolved", "https://github.com/specimendelta/Pokemon-Gen-3-Evolved",
        {"title": manual.data["title"], "platform": "gba", "base_game": "pokemon-firered", "versions": [
            {"version":"1.1.7", "channel":"stable", "variants":[{"id":"standard", "default":True,
                "install":{"type":"patch","base_roms":["pokemon-firered-usa-rev0"],"output_ext":"gba",
                    "steps":[{"format":"bps","url":"https://github.com/specimendelta/Pokemon-Gen-3-Evolved/releases/download/v1.1.7/test.bps"}]}}]}]})
    games = merge([manual, creator])
    assert len(games) == 1 and games[0].id == "generation-3-evolved"
    record = games[0].to_record()
    assert record["provenance"]["versions"] == "developer"
    assert index_entry(record, "0" * 64)["latest"] == "1.1.7"
    assert index_entry(record, "0" * 64)["installable"]
