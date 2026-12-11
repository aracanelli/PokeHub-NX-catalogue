"""Provider registry. Each provider module exposes a class with: id, reliability, rate_limit_s, network, fetch(ctx)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from ..http import Http
from ..model import RawGame

DATA_DIR = Path(__file__).resolve().parents[2] / "data"


@dataclass
class FetchContext:
    http: Http
    data_dir: Path = DATA_DIR
    max_pages: int = 40                       # hard cap on per-game page fetches per run
    previous: dict = field(default_factory=dict)   # previous catalogue: game id -> record
    reuse_previous_fields: bool = True        # False on full refresh
    options: dict = field(default_factory=dict)
    today: date = field(default_factory=date.today)
    refresh_round: int | None = None

    def refresh_urls(self, urls: list[str], new: list[str]) -> list[str]:
        """Reserve half the budget for a rotating sweep so old pages cannot starve."""
        urls = sorted(set(urls))
        cap = max(0, self.max_pages)
        if not urls or not cap:
            return []
        sweep = max(1, cap // 2)
        slot = self.today.toordinal() if self.refresh_round is None else self.refresh_round
        start = slot * sweep % len(urls)
        rotating = (urls[start:] + urls[:start])[:sweep]
        return list(dict.fromkeys(rotating + new + urls))[:cap]

    def previous_fields(self, provider: str, external_id: str) -> dict:
        """Fields a provider contributed last run for one source entry (for incremental page caching)."""
        if not self.reuse_previous_fields:
            return {}
        for rec in self.previous.values():
            for s in rec.get("sources", []):
                if s.get("provider") == provider and s.get("external_id") == external_id:
                    out = {f: rec[f] for f, p in rec.get("provenance", {}).items() if p == provider and f in rec}
                    links = [l for l in rec.get("links") or [] if l.get("provider") == provider]
                    if links:                 # links are unioned, so they carry their provider, not provenance
                        out["links"] = links
                    return out
        return {}


class Provider:
    id: str = ""
    reliability: int = 0
    rate_limit_s: float = 1.0
    network: bool = False

    def fetch(self, ctx: FetchContext) -> list[RawGame]:  # pragma: no cover - interface
        raise NotImplementedError


def registry() -> dict[str, Provider]:
    from .developer import DeveloperProvider
    from .hackdex import HackdexProvider
    from .manual import ManualProvider
    from .pokepatched import PokepatchedProvider
    from .pokesmith import PokesmithProvider
    from .sheets_seed import SheetsSeedProvider
    return {p.id: p for p in (ManualProvider(), DeveloperProvider(), HackdexProvider(), PokesmithProvider(), PokepatchedProvider(),
                              SheetsSeedProvider())}


# Enabled by default (sheets_seed is opt-in).
DEFAULT_PROVIDERS = ["manual", "developer", "hackdex", "pokesmith", "pokepatched"]
