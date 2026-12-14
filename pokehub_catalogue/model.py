"""Normalized data model. Provenance is tracked per top-level field (field -> provider id)."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# Source reliability: manual > developer > hackdex > pokesmith > pokepatched > sheets. "override" (overrides.json) beats all.
RELIABILITY = {"override": 1000, "manual": 100, "developer": 80, "hackdex": 60, "pokesmith": 50, "pokepatched": 40, "sheets_seed": 20}

# Fields where the highest-reliability non-empty value wins.
SCALAR_FIELDS = [
    "title", "description", "authors", "platform", "base_game", "engine", "region", "generations",
    "languages", "released", "updated", "status", "completion", "difficulty", "length_hours", "cover",
    "screenshots",
]
# Fields merged as a union across sources.
UNION_FIELDS = ["alt", "tags", "links"]
# Fields taken as a block from the best source that has them (they are internally coupled).
BLOCK_FIELDS = ["versions", "runtime"]


@dataclass
class RawGame:
    """One provider's view of a game. `data` uses contract (games/<id>.json) field names, partial."""
    provider: str
    external_id: str
    url: str | None
    data: dict
    hint: dict = field(default_factory=dict)   # identity-only data (matching), never merged as fields
    pinned_id: str | None = None

    def get(self, key):
        v = self.data.get(key)
        return v if v not in (None, "", []) else self.hint.get(key)


@dataclass
class Game:
    """A merged game: contract record + field provenance."""
    id: str
    record: dict
    provenance: dict
    stale: bool = False

    def to_record(self) -> dict:
        r = dict(self.record)
        r["id"] = self.id
        r["slug"] = self.id
        r["provenance"] = dict(self.provenance)
        if self.stale:
            r["stale"] = True
        return r


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", strip_accents(s).lower()).strip("-")


def canonical_base_game(value: str) -> str:
    """Normalize game names, never infer an exact ROM revision or a hack/fork base."""
    value = slugify(value)
    name = value.removeprefix("pokemon-")
    name = re.sub(r"^(fire|leaf|heart|soul)-(red|green|gold|silver)(?=-|$)", r"\1\2", name)
    if name == "firered-v1-0-squirrels-clean-rom-required-for-patching":
        name = "firered"
    name = re.sub(r"-(?:usa|europe|world)$", "", name)
    known = {"red", "blue", "yellow", "gold", "silver", "crystal", "ruby", "sapphire", "emerald",
             "firered", "leafgreen", "diamond", "pearl", "platinum", "heartgold", "soulsilver", "black", "white", "black-2", "white-2"}
    return "pokemon-" + name if name in known else value


_VER = re.compile(r"\bv\d+(?:\.\d+)*[a-z]?\b|\b\d+\.\d+(?:\.\d+)*[a-z]?\b")
_PAREN_DIGIT = re.compile(r"\([^)]*\d[^)]*\)")
MARKERS = {"redux", "remake", "plus", "dx", "translation", "translated", "hard", "easy", "hardcore",
           "version", "fork", "randomizer"}


def normalize_title(title: str) -> str:
    """Lowercase, accent-free, version/date suffixes and the 'Pokemon' prefix removed."""
    t = strip_accents(title or "").lower().replace("&", " and ")
    t = _PAREN_DIGIT.sub(" ", t)
    t = _VER.sub(" ", t)
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    t = re.sub(r"^pokemon\s+", "", t)
    return t


def title_markers(title: str) -> frozenset:
    """Edition/fork markers plus bare sequel numbers: titles differing in these are different games."""
    n = normalize_title(title)
    toks = n.split()
    return frozenset([x for x in toks if x in MARKERS] + [x for x in toks if x.isdigit()])
