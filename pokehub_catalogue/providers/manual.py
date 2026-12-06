"""Curated JSON files in data/games/*.json, already in contract (games/<id>.json) shape. Highest reliability."""
from __future__ import annotations

import json

from ..model import RELIABILITY, RawGame
from . import FetchContext, Provider

DROP = {"schema", "id", "slug", "provenance", "sources", "stale", "last_verified"}


class ManualProvider(Provider):
    id = "manual"
    reliability = RELIABILITY["manual"]
    rate_limit_s = 0.0
    network = False

    def fetch(self, ctx: FetchContext) -> list[RawGame]:
        out = []
        for path in sorted((ctx.data_dir / "games").glob("*.json")):
            rec = json.loads(path.read_text(encoding="utf-8"))   # a broken file fails the provider -> previous reused
            gid = rec.get("id") or path.stem
            data = {k: v for k, v in rec.items() if k not in DROP}
            url = next((s.get("url") for s in rec.get("sources", []) if s.get("provider") == "manual"), None)
            raw = RawGame("manual", gid, url, data, pinned_id=gid)
            raw.hint["last_verified"] = rec.get("last_verified")
            out.append(raw)
        return out
