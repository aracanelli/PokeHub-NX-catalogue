"""Build orchestration + publishing.

Failure policy (documented choice):
  * A provider that errors (or is skipped via --offline/--providers) keeps contributing the records it
    contributed to the previous catalogue (reconstructed from field-level provenance). Games are never
    removed because a provider failed.
  * A game whose sources are ALL providers that succeeded this run, and which none of them (nor any other
    source) still lists, is kept ONE extra run flagged `"stale": true`, then removed on the next run.
Publishing is atomic: everything is built and schema-validated in a temp dir, then swapped in by rename.
The replaced catalogue is kept as `.catalogue-v1.previous` next to it (dotfile: not deployed by Pages).
"""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import jsonschema

from . import SCHEMA
from .log import log
from .merge import merge
from .model import Game, RawGame
from .providers import DEFAULT_PROVIDERS, FetchContext, registry
from .providers.base_roms import load_base_roms
from .versioning import is_prerelease, ordering_warnings

SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schema"
SUBDIR = Path("catalogue") / "v1"


class ValidationError(Exception):
    pass


def _schemas() -> dict:
    return {n: json.loads((SCHEMA_DIR / f"{n}.schema.json").read_text(encoding="utf-8"))
            for n in ("manifest", "index", "game", "base_roms")}


def validate(name: str, doc: dict, what: str) -> None:
    v = jsonschema.Draft202012Validator(_schemas()[name])
    errs = sorted(v.iter_errors(doc), key=lambda e: list(e.path))
    if errs:
        msg = "; ".join(f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message[:200]}" for e in errs[:5])
        raise ValidationError(f"{what} failed {name} schema: {msg}")


def dumps(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------- index
def _step_ok(s) -> bool:
    return bool(s.get("url")) and str(s["url"]).startswith("https://")


def installable(game: dict) -> bool:
    """Latest stable version has a variant whose install steps all have an https URL (patch) or standalone URL."""
    latest = next((v for v in game.get("versions", []) if v.get("channel") == "stable"), None)
    for var in (latest or {}).get("variants", []):
        i = var.get("install", {})
        if i.get("type") == "patch" and i.get("steps") and all(_step_ok(s) for s in i["steps"]):
            return True
        if i.get("type") == "standalone" and _step_ok(i):
            return True
    return False


def index_entry(game: dict, detail_sha: str) -> dict:
    vers = game.get("versions", [])
    latest = next((v["version"] for v in vers if v.get("channel") == "stable" and v["version"] != "unknown"), None)
    pre = None
    for v in vers:           # a prerelease newer than latest stable = listed before it
        if v["version"] == latest:
            break
        if v.get("channel") == "prerelease":
            pre = v["version"]
            break
    rt = game.get("runtime") or {}
    rec = rt.get("recommended")
    rstatus = next((c["status"] for c in rt.get("compat", []) if c["runtime"] == rec), None)
    e = {"id": game["id"], "title": game["title"], "alt": game.get("alt", []), "authors": game.get("authors", []),
         "platform": game.get("platform"), "base_game": game.get("base_game"), "engine": game.get("engine"),
         "status": game.get("status"), "latest": latest, "latest_pre": pre,
         "updated": game.get("updated") or next((v.get("date") for v in vers if v.get("date")), None),
         "released": game.get("released"), "tags": game.get("tags", []), "languages": game.get("languages", []),
         "generations": game.get("generations", []), "cover": game.get("cover"), "installable": installable(game),
         "runtime_status": rstatus, "sources": sorted({s["provider"] for s in game["sources"]}),
         "detail_sha256": detail_sha}
    if game.get("stale"):
        e["stale"] = True
    return e


# ---------------------------------------------------------------- previous catalogue
class PreviousError(Exception):
    pass


class Previous:
    def __init__(self, manifest: dict, games: dict):
        self.manifest, self.games = manifest, games


def load_previous(src: str | None, http=None) -> Previous | None:
    """`src` is a directory (the dist root, the catalogue/v1 dir, or a dir holding manifest.json) or an https URL
    of the catalogue/v1/ directory. Returns None when there is no previous catalogue (first run / 404)."""
    if not src:
        return None
    if src.startswith("https://"):
        base = src.rstrip("/") + "/"

        def fetch(rel):
            r = http.get(base + rel, robots=False)
            if r.status == 404:
                return None
            if r.status != 200:
                raise PreviousError(f"HTTP {r.status} for {base + rel}")
            return r.body
    else:
        root = next((p for p in (Path(src) / SUBDIR, Path(src) / "v1", Path(src)) if (p / "manifest.json").exists()), None)
        if root is None:
            return None

        def fetch(rel):
            p = root / rel
            return p.read_bytes() if p.exists() else None
    mb = fetch("manifest.json")
    if mb is None:
        log("previous_absent", src=src)
        return None
    try:
        manifest = json.loads(mb)
        idx = json.loads(fetch(manifest["files"]["index"]["path"]) or b"")
        games = {}
        for e in idx["games"]:
            gb = fetch(f"{manifest.get('games_path', 'games/')}{e['id']}.json")
            if gb is None:
                raise PreviousError(f"previous game file missing: {e['id']}")
            games[e["id"]] = json.loads(gb)
    except (KeyError, ValueError) as ex:
        raise PreviousError(f"previous catalogue unreadable: {ex}") from ex
    log("previous_loaded", games=len(games), version=manifest.get("catalogue_version"))
    return Previous(manifest, games)


def reconstruct(rec: dict, provider: str) -> RawGame:
    """Rebuild one provider's contribution to a previous merged record from field-level provenance."""
    prov = rec.get("provenance", {})
    data = {f: rec[f] for f, p in prov.items() if p == provider and f in rec}
    src = next((s for s in rec.get("sources", []) if s.get("provider") == provider), {})
    hint = {k: rec.get(k) for k in ("title", "platform", "base_game", "alt")}
    if provider == "manual":
        hint["last_verified"] = rec.get("last_verified")
    data["links"] = [l for l in rec.get("links", []) if l.get("provider") == provider]
    return RawGame(provider, src.get("external_id") or rec["id"], src.get("url"), data, hint, pinned_id=rec["id"])


# ---------------------------------------------------------------- build
def _now(now) -> datetime:
    return now or datetime.now(timezone.utc)


def build(*, out: Path, previous: str | None, provider_ids: list[str] | None = None, offline: bool = False,
          data_dir: Path | None = None, http=None, prev_http=None, max_pages: int = 40, full_refresh: bool = False,
          options: dict | None = None, now: datetime | None = None, providers: dict | None = None) -> dict:
    """Run the pipeline and publish into `out`. Returns a summary dict (includes `changes`)."""
    from .providers import DATA_DIR
    from .http import Http
    data_dir = data_dir or DATA_DIR
    now = _now(now)
    http = http or Http(max_requests=2048)
    providers = providers or registry()
    wanted = provider_ids or list(DEFAULT_PROVIDERS)
    prev = load_previous(previous, prev_http or Http(min_interval=0, respect_robots=False, max_requests=5000, max_bytes=20_000_000))
    prev_games = prev.games if prev else {}
    prev_status = {p["id"]: p for p in (prev.manifest.get("providers", []) if prev else [])}
    ctx = FetchContext(http=http, data_dir=data_dir, max_pages=500 if full_refresh else max_pages, previous=prev_games,
                       reuse_previous_fields=not full_refresh, options=options or {}, today=now.date(),
                       refresh_round=now.date().toordinal() * 4 + now.hour // 6)

    raws: list[RawGame] = []
    status: dict[str, dict] = {}
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    for pid in wanted:
        p = providers.get(pid)
        if p is None:
            raise ValueError(f"unknown provider {pid!r}")
        if offline and p.network:
            status[pid] = {"id": pid, "status": "skipped", "error": "offline"}
            continue
        try:
            got = p.fetch(ctx)
            raws += got
            failures = getattr(p, "partial_errors", [])
            status[pid] = {"id": pid, "status": "partial" if failures else "ok", "last_success": stamp, "count": len(got)}
            if failures:
                status[pid]["failed_games"] = [f["id"] for f in failures]
                status[pid]["error"] = "; ".join(f["id"] + ": " + f["error"] for f in failures)[:300]
            log("provider_ok", provider=pid, count=len(got))
        except Exception as e:  # provider isolation: any failure falls back to previous data
            status[pid] = {"id": pid, "status": "error", "error": f"{type(e).__name__}: {e}"[:300]}
            log("provider_failed", level="error", provider=pid, error=str(e))
    succeeded = {pid for pid, s in status.items() if s["status"] in ("ok", "partial")}

    # Reuse previous contributions of providers that did not succeed (failed, skipped, or not selected).
    reused = 0
    for rec in prev_games.values():
        for s in rec.get("sources", []):
            if s["provider"] not in succeeded and s["provider"] in providers:
                raws.append(reconstruct(rec, s["provider"]))
                reused += 1
    for pid in providers:
        st = status.setdefault(pid, {"id": pid, "status": "skipped", "error": "not selected"})
        if st["status"] != "ok":
            old = prev_status.get(pid, {})
            st["last_success"] = old.get("last_success")
            if st["status"] != "partial":
                st["count"] = old.get("count")
    ovr_path = data_dir / "overrides.json"
    ovr = json.loads(ovr_path.read_text(encoding="utf-8")) if ovr_path.exists() else {}
    prev_ids = {(s["provider"], s.get("external_id")): rec["id"] for rec in prev_games.values() for s in rec.get("sources", [])}
    games: list[Game] = merge(raws, ovr, prev_ids)
    records = {g.id: g.to_record() for g in games}

    # A newly reviewed creator must not silently become link-only after its first fetch fails.
    creators = data_dir / "developers.json"
    if not offline and "developer" in wanted and creators.exists():
        for creator in json.loads(creators.read_text(encoding="utf-8")):
            found = [rec for rec in records.values() if any(
                s.get("provider") == "developer" and s.get("external_id") == creator["id"]
                for s in rec.get("sources", []))]
            if not any(any(v.get("verified") and v.get("version") != "unknown" for v in rec.get("versions", [])) for rec in found):
                raise ValidationError(f"missing verified creator release: {creator['id']}; keeping published catalogue")

    # Games that vanished from every source while all their providers succeeded: one extra run as stale.
    stale_ids, dropped = [], []
    for gid, rec in prev_games.items():
        if gid in records:
            continue
        if rec.get("stale"):
            dropped.append(gid)
        else:
            records[gid] = {**rec, "stale": True}
            stale_ids.append(gid)
    for gid, rec in records.items():
        for w in ordering_warnings(rec.get("versions", [])):
            log("version_order_warning", level="warn", game=gid, detail=w)

    roms = {"schema": SCHEMA, "roms": load_base_roms(data_dir)}
    result = _publish(out, records, roms, status, prev, prev_games, now, data_dir, dropped, stale_ids)
    result["reused_records"] = reused
    return result


def _publish(out: Path, records: dict, roms: dict, status: dict, prev: Previous | None, prev_games: dict,
             now: datetime, data_dir: Path, dropped: list, stale_ids: list) -> dict:
    for gid, rec in sorted(records.items()):
        validate("game", rec, f"game {gid}")
    validate("base_roms", roms, "base_roms.json")
    out.mkdir(parents=True, exist_ok=True)
    tmp_root = Path(tempfile.mkdtemp(prefix=".catalogue-build-", dir=out))
    try:
        v1 = tmp_root / "v1"
        (v1 / "games").mkdir(parents=True)
        game_bytes = {gid: dumps(rec) for gid, rec in records.items()}
        for gid, b in game_bytes.items():
            (v1 / "games" / f"{gid}.json").write_bytes(b)
        index = {"schema": SCHEMA, "games": [index_entry(records[g], sha256(game_bytes[g])) for g in sorted(records)]}
        validate("index", index, "index.json")
        ib, rb = dumps(index), dumps(roms)
        (v1 / "index.json").write_bytes(ib)
        (v1 / "base_roms.json").write_bytes(rb)
        date = now.strftime("%Y.%m.%d")
        n = 1
        pv = (prev.manifest.get("catalogue_version", "") if prev else "")
        if pv.startswith(date + "."):
            n = int(pv.rsplit(".", 1)[1]) + 1
        manifest = {"schema": SCHEMA, "catalogue_version": f"{date}.{n}", "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "game_count": len(records),
                    "files": {"index": {"path": "index.json", "sha256": sha256(ib), "size": len(ib)},
                              "base_roms": {"path": "base_roms.json", "sha256": sha256(rb), "size": len(rb)}},
                    "games_path": "games/",
                    "providers": [status[k] for k in sorted(status)] + [
                        {"id": "base_roms", "status": "ok", "last_success": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "count": len(roms["roms"])}]}
        app = data_dir / "app.json"
        if app.exists():
            manifest["app"] = json.loads(app.read_text(encoding="utf-8"))
        validate("manifest", manifest, "manifest.json")
        changes = {"from": prev.manifest.get("catalogue_version") if prev else None, "to": manifest["catalogue_version"],
                   "added": sorted(set(records) - set(prev_games)),
                   "removed": sorted(dropped),
                   "updated": sorted(g for g in records if g in prev_games and dumps(prev_games[g]) != game_bytes[g]),
                   "stale": sorted(stale_ids)}
        (v1 / "changes.json").write_bytes(dumps(changes))
        (v1 / "manifest.json").write_bytes(dumps(manifest))
        final = out / SUBDIR
        final.parent.mkdir(parents=True, exist_ok=True)
        backup = out / ".catalogue-v1.previous"
        if backup.exists():
            shutil.rmtree(backup)
        if final.exists():
            final.rename(backup)
        try:
            v1.rename(final)
        except OSError:
            if backup.exists() and not final.exists():
                backup.rename(final)    # roll back
            raise
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)
    log("published", out=str(final), games=len(records), version=manifest["catalogue_version"],
        added=len(changes["added"]), updated=len(changes["updated"]), removed=len(changes["removed"]))
    return {"manifest": manifest, "changes": changes, "path": str(final)}
