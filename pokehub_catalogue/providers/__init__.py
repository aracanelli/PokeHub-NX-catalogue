"""Provider registry. Each provider module exposes a class with: id, reliability, rate_limit_s, network, fetch(ctx)."""
from __future__ import annotations

from dataclasses import dataclass, field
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
    from .hackdex import HackdexProvider
    from .manual import ManualProvider
    from .pokepatched import PokepatchedProvider
    from .pokesmith import PokesmithProvider
    from .sheets_seed import SheetsSeedProvider
    return {p.id: p for p in (ManualProvider(), HackdexProvider(), PokesmithProvider(), PokepatchedProvider(),
                              SheetsSeedProvider())}


# Enabled by default (sheets_seed is opt-in).
DEFAULT_PROVIDERS = ["manual", "hackdex", "pokesmith", "pokepatched"]
