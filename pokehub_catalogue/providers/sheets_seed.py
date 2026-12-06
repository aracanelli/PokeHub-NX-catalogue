"""One-time seed from the public "Compendium of Pokemon Fan Games & Rom Hacks" Google Sheet (Rom Hacks tab).

DISABLED BY DEFAULT: the sheet is stale (last row update 2022-03). Enable with `--enable-sheets-seed`.
Either reads a local CSV (`--sheets-csv path`, recommended; no network) or the sheet's public CSV export
(subject to robots.txt like every other fetch). Lowest reliability: only fills gaps.
"""
from __future__ import annotations

import csv
import io

from ..model import RELIABILITY, RawGame, slugify
from . import FetchContext, Provider

SHEET_ID = "1ZkEjsFK4x1RI1XIXxjb1Ezndm4TYzgQyVtm3t2h09zE"
ROM_HACKS_GID = "1453109482"
URL = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/export?format=csv&gid={ROM_HACKS_GID}"
BASES = {  # sheet "Base" text (lowercased) -> (base_game, platform)
    "firered": ("pokemon-firered", "gba"), "fire red": ("pokemon-firered", "gba"),
    "leafgreen": ("pokemon-leafgreen", "gba"), "emerald": ("pokemon-emerald", "gba"),
    "ruby": ("pokemon-ruby", "gba"), "sapphire": ("pokemon-sapphire", "gba"),
    "crystal": ("pokemon-crystal", "gbc"), "heartgold": ("pokemon-heartgold", "nds"),
    "soulsilver": ("pokemon-soulsilver", "nds"), "platinum": ("pokemon-platinum", "nds"),
}
STATUS = {"complete": "complete", "completed": "complete", "released": "complete", "in development": "active",
          "abandoned": "abandoned", "hiatus": "hiatus"}


def parse_csv(text: str) -> list[RawGame]:
    out = []
    for i, row in enumerate(csv.DictReader(io.StringIO(text))):
        title = (row.get("Title") or "").strip()
        if not title:
            continue
        data: dict = {"title": title}
        base = BASES.get((row.get("Base") or "").strip().lower())
        if base:
            data["base_game"], data["platform"] = base
        st = STATUS.get((row.get("Development Status") or "").strip().lower())
        if st:
            data["status"] = st
        link = (row.get("Link") or "").strip()
        if link.startswith("https://"):
            data["links"] = [{"kind": "forum", "url": link, "label": "Thread (Compendium sheet)", "provider": "sheets_seed"}]
        out.append(RawGame("sheets_seed", slugify(title) or f"row-{i}", None, data))
    return out


class SheetsSeedProvider(Provider):
    id = "sheets_seed"
    reliability = RELIABILITY["sheets_seed"]
    rate_limit_s = 1.0
    network = True

    def fetch(self, ctx: FetchContext) -> list[RawGame]:
        path = ctx.options.get("sheets_csv")
        if path:
            with open(path, encoding="utf-8", newline="") as f:
                return parse_csv(f.read())
        return parse_csv(ctx.http.get(URL, min_interval=max(1.0, self.rate_limit_s)).text())
