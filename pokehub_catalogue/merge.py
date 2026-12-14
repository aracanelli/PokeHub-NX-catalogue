"""Dedup + merge of provider records into canonical games.

Matching (all require equal edition markers and compatible platform/base_game; see model.title_markers):
  force_merge override > official URL > exact normalized title / alt title > conservative fuzzy
  (difflib ratio >= 0.93 AND same non-null platform AND same non-null base_game).
Conflicts: highest provider reliability wins per field; lists (alt/tags/links/sources) are unioned.
"""
from __future__ import annotations

from difflib import SequenceMatcher
from dataclasses import replace
from urllib.parse import urlsplit

from .model import (BLOCK_FIELDS, RELIABILITY, SCALAR_FIELDS, UNION_FIELDS, Game, RawGame, normalize_title,
                    slugify, title_markers, canonical_base_game)

FUZZY = 0.93


def _empty(v) -> bool:
    return v in (None, "", [], {})


def ref(r: RawGame) -> str:
    return f"{r.provider}:{r.external_id}"


def norm_url(u: str | None) -> str | None:
    if not u:
        return None
    p = urlsplit(u.strip().lower())
    return (p.netloc.removeprefix("www.") + p.path.rstrip("/")) or None


def official_urls(r: RawGame) -> set:
    return {norm_url(l.get("url")) for l in (r.data.get("links") or []) if l.get("kind") == "official"} - {None}


def titles(r: RawGame) -> list[str]:
    t = [r.get("title")] + list(r.data.get("alt") or [])
    return [x for x in t if x]


def match_reason(a: RawGame, b: RawGame, ovr: dict) -> str | None:
    pair = {ref(a), ref(b)}
    for s in ovr.get("force_split", []):
        if pair <= set(s):
            return None
    for m in ovr.get("force_merge", []):
        if pair <= set(m):
            return "force"
    ta, tb = titles(a), titles(b)
    if not ta or not tb:
        return None
    # Titles differing by edition/fork marker or sequel number never merge (alt titles included).
    if title_markers(ta[0]) != title_markers(tb[0]):
        return None
    for fld in ("platform", "base_game"):
        x, y = a.get(fld), b.get(fld)
        if fld == "base_game":
            x, y = canonical_base_game(x) if x else x, canonical_base_game(y) if y else y
        if x and y and x != y:
            return None
    if official_urls(a) & official_urls(b):
        return "url"
    na = {normalize_title(t) for t in ta}
    nb = {normalize_title(t) for t in tb}
    if (na & nb) - {""}:
        return "title"
    if a.get("platform") and a.get("platform") == b.get("platform") and a.get("base_game") and canonical_base_game(a.get("base_game")) == canonical_base_game(b.get("base_game") or ""):
        if any(SequenceMatcher(None, x, y).ratio() >= FUZZY for x in na for y in nb if x and y):
            return "fuzzy"
    return None


def cluster(raws: list[RawGame], ovr: dict) -> list[list[RawGame]]:
    clusters: list[list[RawGame]] = []
    for r in raws:
        hit = None
        for c in clusters:
            reasons = [(m, match_reason(r, m, ovr)) for m in c]
            if not any(why for _, why in reasons):
                continue
            # two entries of the same provider only merge when forced
            if any(why != "force" for m, why in reasons if why and m.provider == r.provider):
                continue
            members = c + [r]
            if len({x.get("platform") for x in members if x.get("platform")}) > 1:
                continue
            if len({canonical_base_game(x.get("base_game")) for x in members if x.get("base_game")}) > 1:
                continue
            hit = c
            break
        if hit is None:
            clusters.append([r])
        else:
            hit.append(r)
    return clusters


def rank(r: RawGame) -> int:
    return RELIABILITY.get(r.provider, 0)


def build_game(members: list[RawGame]) -> Game:
    members = sorted(members, key=lambda r: (-rank(r), r.provider, r.external_id))
    rec: dict = {"schema": 1}
    prov: dict = {}
    for f in SCALAR_FIELDS:
        for m in members:
            if not _empty(m.data.get(f)):
                rec[f], prov[f] = m.data[f], m.provider
                break
    if rec.get("base_game"):
        rec["base_game"] = canonical_base_game(rec["base_game"])
    for f in BLOCK_FIELDS:
        for m in members:
            if not _empty(m.data.get(f)):
                rec[f], prov[f] = m.data[f], m.provider
                break
    # unions
    seen_t = {rec.get("title", "").lower()}
    alt, tags, links, seen_l = [], [], [], set()
    for m in members:
        for t in ([m.data.get("title")] if m.data.get("title") else []) + list(m.data.get("alt") or []):
            if t.lower() not in seen_t:
                seen_t.add(t.lower())
                alt.append(t)
        for t in m.data.get("tags") or []:
            if t not in tags:
                tags.append(t)
        for l in m.data.get("links") or []:
            if l.get("url") not in seen_l:
                seen_l.add(l.get("url"))
                links.append({**l, "provider": l.get("provider") or m.provider})
    rec["alt"], rec["tags"], rec["links"] = alt, tags, links
    rec["sources"] = [{"provider": m.provider, "url": m.url, "external_id": m.external_id} for m in members]
    rec.setdefault("versions", [])
    rec.setdefault("status", "unknown")
    rec.setdefault("completion", "unknown")
    for f in ("authors", "screenshots", "generations", "languages"):
        rec.setdefault(f, [])
    lv = next((m.hint.get("last_verified") for m in members if m.hint.get("last_verified")), None)
    rec["last_verified"] = lv
    return Game(id="", record=rec, provenance=prov)


def apply_overrides(game: Game, ovr: dict) -> None:
    for k, v in (ovr.get("fields", {}).get(game.id) or {}).items():
        game.record[k] = v
        game.provenance[k] = "override"


def merge(raws: list[RawGame], overrides: dict | None = None, prev_ids: dict | None = None) -> list[Game]:
    """prev_ids: (provider, external_id) -> id issued by the previous catalogue (keeps ids stable)."""
    ovr = overrides or {}
    raws = [replace(r, data={**r.data, **ovr.get("source_fields", {}).get(ref(r), {})}) for r in raws]
    prev_ids = prev_ids or {}
    raws = sorted(raws, key=lambda r: (-rank(r), r.provider, r.external_id))
    games: list[Game] = []
    taken: set = set()
    for members in cluster(raws, ovr):
        g = build_game(members)
        cands = [m.pinned_id for m in members if m.pinned_id and m.provider == "manual"]
        cands += [prev_ids.get((m.provider, m.external_id)) for m in members]
        cands += [m.pinned_id for m in members]
        gid = next((c for c in cands if c and c not in taken), None)
        if gid is None:
            base = slugify(normalize_title(g.record.get("title", ""))) or slugify(members[0].external_id) or "game"
            gid = base
            for suffix in (g.record.get("platform"), g.record.get("base_game")):
                if gid in taken and suffix:
                    gid = f"{base}-{suffix}"
            n = 2
            while gid in taken:
                gid = f"{base}-{n}"
                n += 1
        taken.add(gid)
        g.id = gid
        apply_overrides(g, ovr)
        games.append(g)
    return sorted(games, key=lambda g: g.id)
