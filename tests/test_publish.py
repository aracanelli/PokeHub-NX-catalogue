import json
import shutil
import struct
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path

import pytest

from conftest import make_http
from pokehub_catalogue import publish
from pokehub_catalogue.model import RawGame
from pokehub_catalogue.providers import Provider
from pokehub_catalogue.providers.manual import ManualProvider
from pokehub_catalogue.publish import PreviousError, ValidationError, build, load_previous, sha256

T0 = datetime(2026, 12, 6, 4, 0, tzinfo=timezone.utc)


class FakeSmith(Provider):
    id, reliability, network = "pokesmith", 50, True

    def __init__(self, games=None, error=None):
        self.games, self.error = games or [], error

    def fetch(self, ctx):
        if self.error:
            raise RuntimeError(self.error)
        return [RawGame("pokesmith", ext, f"https://www.pokesmith.com/hacks/{ext}",
                        {"title": t, "platform": "gba", "base_game": (b or ["pokemon-emerald"])[0], "cover": "https://img.test/x.png"})
                for ext, t, *b in self.games]


def run(out, data_dir, smith, previous=None, **kw):
    kw.setdefault("provider_ids", ["manual", "pokesmith"])
    return build(out=out, previous=previous, data_dir=data_dir, now=kw.pop("now", T0),
                 providers={"manual": ManualProvider(), "pokesmith": smith}, **kw)


def v1(out):
    return Path(out) / "catalogue" / "v1"


def load(out, rel):
    return json.loads((v1(out) / rel).read_text(encoding="utf-8"))


def synthetic_patch_game(data_dir):
    game=json.loads((data_dir/'games/radical-red.json').read_text(encoding='utf-8'))
    game['versions']=[{'version':'test','channel':'stable','save_compat':'unknown','verified':False,
        'notes':'Synthetic patch fixture, not a real release.',
        'variants':[{'id':'standard','default':True,'install':{'type':'patch','base_roms':['pokemon-firered-usa-rev0'],
            'output_ext':'gba','steps':[{'format':'ups','url':'https://patch.example/test.ups'}]}}]}]
    return game


def test_offline_seed_build_validates_and_hashes(tmp_path):
    from pokehub_catalogue.cli import main
    assert main(["build", "--out", str(tmp_path / "dist"), "--offline"]) == 0
    m = load(tmp_path / "dist", "manifest.json")
    assert m["game_count"] == 4
    for key in ("index", "base_roms"):
        b = (v1(tmp_path / "dist") / m["files"][key]["path"]).read_bytes()
        assert sha256(b) == m["files"][key]["sha256"] and len(b) == m["files"][key]["size"]
    idx = load(tmp_path / "dist", "index.json")
    by = {g["id"]: g for g in idx["games"]}
    for gid, g in by.items():
        assert sha256((v1(tmp_path / "dist") / "games" / f"{gid}.json").read_bytes()) == g["detail_sha256"]
    assert by["radical-red"]["installable"] is False and by["radical-red"]["latest"] is None
    assert not any(by[g]["installable"] for g in ("generation-3-evolved", "origin-heartgold", "infinite-fusion"))
    assert by["infinite-fusion"]["runtime_status"] is None
    assert {p["id"]: p["status"] for p in m["providers"]}["pokesmith"] == "skipped"


def test_seed_facts_not_invented(data_dir):
    rr = json.loads((data_dir / "games" / "radical-red.json").read_text(encoding="utf-8"))
    assert rr['versions']==[]  # automatic discovery owns versions, including future releases
    route=next(g for g in json.loads((data_dir/'developers.json').read_text()) if g['id']=='radical-red')
    assert route['discovery_url']=='https://patch.radicalred.net/'
    g3 = json.loads((data_dir / "games" / "generation-3-evolved.json").read_text(encoding="utf-8"))
    assert g3["versions"] == []  # creator provider owns releases; manual seeds must not mask newer versions
    assert any(l["kind"] == "hackdex" for l in g3["links"])
    roms = {r["id"]: r for r in json.loads((data_dir / "base_roms.json").read_text(encoding="utf-8"))["roms"]}
    assert roms["pokemon-firered-usa-rev0"]["sha1"] == "41cb23d8dccc8ebd7c649cd8fbb58eeace6e2fdc"
    assert roms["pokemon-sapphire-usa-rev1"]["verified"] is False and roms["pokemon-emerald-usa"]["size"] == 16777216


def test_schema_rejects_http_url(tmp_path, data_dir):
    p = data_dir / "games" / "radical-red.json"
    d = synthetic_patch_game(data_dir)
    d["versions"][0]["variants"][0]["install"]["steps"][0]["url"] = "http://insecure.test/x.zip"
    p.write_text(json.dumps(d), encoding="utf-8")
    with pytest.raises(ValidationError):
        run(tmp_path / "dist", data_dir, FakeSmith())


def test_failed_publish_keeps_existing_catalogue(tmp_path, data_dir):
    out = tmp_path / "dist"
    run(out, data_dir, FakeSmith([("a", "Alpha")]))
    before = (v1(out) / "manifest.json").read_bytes()
    p = data_dir / "games" / "radical-red.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["status"] = "bogus"
    p.write_text(json.dumps(d), encoding="utf-8")
    with pytest.raises(ValidationError):
        run(out, data_dir, FakeSmith([("a", "Alpha")]), previous=str(out))
    assert (v1(out) / "manifest.json").read_bytes() == before
    assert not [x for x in out.iterdir() if x.name.startswith(".catalogue-build-")]   # temp dir cleaned


def test_previous_catalogue_retained_on_publish(tmp_path, data_dir):
    out = tmp_path / "dist"
    run(out, data_dir, FakeSmith([("a", "Alpha")]))
    run(out, data_dir, FakeSmith([("a", "Alpha"), ("b", "Beta")]), previous=str(out))
    kept = json.loads((out / ".catalogue-v1.previous" / "manifest.json").read_text())
    assert kept["catalogue_version"] == "2026.12.06.1" and kept["game_count"] == 5
    assert load(out, "manifest.json")["catalogue_version"] == "2026.12.06.2" and load(out, "manifest.json")["game_count"] == 6


def test_incremental_changes(tmp_path, data_dir):
    out = tmp_path / "dist"
    r1 = run(out, data_dir, FakeSmith([("a", "Alpha")]))
    assert r1["changes"]["added"] == ["alpha", "generation-3-evolved", "infinite-fusion", "origin-heartgold", "radical-red"]
    r2 = run(out, data_dir, FakeSmith([("a", "Alpha")]), previous=str(out))
    assert r2["changes"]["added"] == r2["changes"]["updated"] == r2["changes"]["removed"] == []
    p = data_dir / "games" / "radical-red.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["description"] = "changed"
    p.write_text(json.dumps(d), encoding="utf-8")
    r3 = run(out, data_dir, FakeSmith([("a", "Alpha"), ("b", "Beta")]), previous=str(out))
    assert r3["changes"]["updated"] == ["radical-red"] and r3["changes"]["added"] == ["beta"]
    assert json.loads((v1(out) / "changes.json").read_text())["to"] == r3["manifest"]["catalogue_version"]


def test_provider_failure_reuses_previous_records(tmp_path, data_dir):
    out = tmp_path / "dist"
    run(out, data_dir, FakeSmith([("a", "Alpha"), ("b", "Beta")]))
    r = run(out, data_dir, FakeSmith(error="boom"), previous=str(out))
    ids = {g["id"] for g in load(out, "index.json")["games"]}
    assert {"alpha", "beta"} <= ids and r["changes"]["removed"] == [] and r["changes"]["stale"] == []
    assert load(out, "games/alpha.json")["cover"] == "https://img.test/x.png"          # provider data retained
    prov = {p["id"]: p for p in load(out, "manifest.json")["providers"]}["pokesmith"]
    assert prov["status"] == "error" and "boom" in prov["error"]
    assert prov["last_success"] == "2026-12-06T04:00:00Z" and prov["count"] == 2        # carried from previous


def test_skipped_provider_reuses_previous(tmp_path, data_dir):
    out = tmp_path / "dist"
    run(out, data_dir, FakeSmith([("a", "Alpha")]))
    run(out, data_dir, FakeSmith([("zzz", "Never")]), previous=str(out), offline=True)
    assert {"alpha"} <= {g["id"] for g in load(out, "index.json")["games"]} and "never" not in {g["id"] for g in load(out, "index.json")["games"]}


def test_vanished_game_is_stale_one_run_then_removed(tmp_path, data_dir):
    out = tmp_path / "dist"
    run(out, data_dir, FakeSmith([("a", "Alpha"), ("b", "Beta")]))
    r2 = run(out, data_dir, FakeSmith([("a", "Alpha")]), previous=str(out))
    assert r2["changes"]["stale"] == ["beta"] and r2["changes"]["removed"] == []
    assert load(out, "games/beta.json")["stale"] is True
    assert next(g for g in load(out, "index.json")["games"] if g["id"] == "beta")["stale"] is True
    r3 = run(out, data_dir, FakeSmith([("a", "Alpha")]), previous=str(out))
    assert r3["changes"]["removed"] == ["beta"]
    assert not (v1(out) / "games" / "beta.json").exists()


def test_stale_game_returns_when_source_returns(tmp_path, data_dir):
    out = tmp_path / "dist"
    run(out, data_dir, FakeSmith([("b", "Beta")]))
    run(out, data_dir, FakeSmith([]), previous=str(out))
    run(out, data_dir, FakeSmith([("b", "Beta")]), previous=str(out))
    assert "stale" not in load(out, "games/beta.json")


def test_previous_overridden_fields_and_ids_survive_failure(tmp_path, data_dir):
    out = tmp_path / "dist"
    run(out, data_dir, FakeSmith([("rr", "Pokémon Radical Red", "pokemon-firered")]))        # merges into manual radical-red
    g = load(out, "games/radical-red.json")
    assert {s["provider"] for s in g["sources"]} == {"manual", "pokesmith"}
    run(out, data_dir, FakeSmith(error="down"), previous=str(out))
    g2 = load(out, "games/radical-red.json")
    assert {s["provider"] for s in g2["sources"]} == {"manual", "pokesmith"} and g2["id"] == "radical-red"


def test_load_previous_from_url_and_404(tmp_path, data_dir):
    out = tmp_path / "dist"
    run(out, data_dir, FakeSmith([("a", "Alpha")]))
    base = "https://site.test/catalogue/v1/"
    routes = {}
    for f in v1(out).rglob("*.json"):
        routes[base + f.relative_to(v1(out)).as_posix()] = (200, f.read_bytes())
    http = make_http(routes, min_interval=0, respect_robots=False)
    prev = load_previous(base, http)
    assert "alpha" in prev.games and prev.manifest["game_count"] == 5
    assert load_previous("https://nowhere.test/catalogue/v1/", make_http({}, min_interval=0, respect_robots=False)) is None
    del routes[base + "games/alpha.json"]
    with pytest.raises(PreviousError):          # partial previous: abort rather than silently drop games
        load_previous(base, make_http(routes, min_interval=0, respect_robots=False))


def test_load_previous_missing_dir(tmp_path):
    assert load_previous(str(tmp_path / "nope")) is None and load_previous(None) is None


# --- verify: UPS footer check (no network)
def make_ups(src_crc, body=b"UPS1" + b"\x80" * 8):
    core = body + struct.pack("<II", src_crc, 0x11223344)
    return core + struct.pack("<I", zlib.crc32(core) & 0xFFFFFFFF)


def test_verify_footer_and_base_match(tmp_path, data_dir):
    from pokehub_catalogue import verify
    patch = tmp_path / "4.1.ups"
    patch.write_bytes(make_ups(0xDD88761C))
    z = tmp_path / "src.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(patch, "4.1.ups")
    info = verify.analyze(z, None)
    assert info["format"] == "ups" and info["src_crc32"] == "dd88761c" and info["patch_crc_ok"] and info["archive_member"] == "4.1.ups"
    game = synthetic_patch_game(data_dir)
    game["versions"][0]["verified"] = False
    game["versions"][0]["variants"][0]["install"]["steps"][0]["sha256"] = None
    roms = json.loads((data_dir / "base_roms.json").read_text(encoding="utf-8"))["roms"]
    http = make_http({"https://patch.radicalred.net/robots.txt": (404, b"")}, min_interval=0)

    def dl(url, dest, **kw):
        shutil.copy(z, dest)
        return "ab" * 32, z.stat().st_size
    verify.verify_game(game, roms, http, tmp_path, downloader=dl)
    ver = game["versions"][0]
    assert ver["verified"] is True and "dd88761c" in ver["notes"]
    assert ver["variants"][0]["install"]["steps"][0]["sha256"] == "ab" * 32


def test_verify_mismatch_does_not_verify(tmp_path, data_dir):
    from pokehub_catalogue import verify
    z = tmp_path / "p.ups"
    z.write_bytes(make_ups(0x00000001))
    game = synthetic_patch_game(data_dir)
    game["versions"][0]["verified"] = False
    game["versions"][0]["notes"] = ""
    game["versions"][0]["variants"][0]["install"]["steps"][0]["sha256"] = None
    roms = json.loads((data_dir / "base_roms.json").read_text(encoding="utf-8"))["roms"]
    http = make_http({"https://patch.radicalred.net/robots.txt": (404, b"")}, min_interval=0)
    reports = verify.verify_game(game, roms, http, tmp_path, downloader=lambda u, d, **k: (shutil.copy(z, d), ("cd" * 32, 10))[1])
    assert reports[0]["base_match"] is False and game["versions"][0]["verified"] is False
    assert game["versions"][0]["variants"][0]["install"]["steps"][0]["sha256"] is None


def test_download_cap(tmp_path):
    from pokehub_catalogue import verify

    class R:
        headers = {"Content-Length": str(10 ** 9)}
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, n): return b""
    with pytest.raises(Exception, match="exceeds cap"):
        verify.stream_download("https://x.test/big", tmp_path / "d", opener=lambda req, timeout: R())
