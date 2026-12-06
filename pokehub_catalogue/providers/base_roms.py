"""Base ROM table (data/base_roms.json). Not a game provider: it feeds base_roms.json directly."""
from __future__ import annotations

import json
from pathlib import Path


def load_base_roms(data_dir: Path) -> list[dict]:
    doc = json.loads((data_dir / "base_roms.json").read_text(encoding="utf-8"))
    return doc["roms"]
