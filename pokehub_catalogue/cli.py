"""python -m pokehub_catalogue build --out dist --previous <dir|url> [--providers a,b] [--offline]"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .log import log


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="pokehub_catalogue")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build and publish the catalogue")
    b.add_argument("--out", default="dist")
    b.add_argument("--previous", help="previous catalogue: directory or https URL of catalogue/v1/ (404 tolerated)")
    b.add_argument("--providers", help="comma list; default manual,developer,hackdex,pokesmith,pokepatched")
    b.add_argument("--offline", action="store_true", help="skip network providers (previous data is reused)")
    b.add_argument("--full-refresh", action="store_true", help="ignore cached provider fields; raise page cap")
    b.add_argument("--max-pages", type=int, default=40, help="hard cap on per-game page fetches per run")
    b.add_argument("--enable-sheets-seed", action="store_true")
    b.add_argument("--sheets-csv", help="local CSV for sheets_seed (avoids network)")
    b.add_argument("--data-dir", type=Path)
    v = sub.add_parser("verify", help="download patch URLs, record sha256/size, check UPS/BPS source CRC32")
    v.add_argument("--game", action="append", help="game id (repeatable); default all patch games")
    v.add_argument("--write", action="store_true", help="write results into data/games and data/base_roms.json")
    v.add_argument("--data-dir", type=Path)
    a = ap.parse_args(argv)

    from .providers import DATA_DIR
    data_dir = a.data_dir or DATA_DIR
    try:
        if a.cmd == "build":
            from .publish import build
            ids = a.providers.split(",") if a.providers else None
            if a.enable_sheets_seed or a.sheets_csv:
                from .providers import DEFAULT_PROVIDERS
                ids = list(ids or DEFAULT_PROVIDERS)
                if "sheets_seed" not in ids:
                    ids.append("sheets_seed")
            res = build(out=Path(a.out), previous=a.previous, provider_ids=ids, offline=a.offline, data_dir=data_dir,
                        max_pages=a.max_pages, full_refresh=a.full_refresh, options={"sheets_csv": a.sheets_csv})
            print(json.dumps({"path": res["path"], "version": res["manifest"]["catalogue_version"],
                              "games": res["manifest"]["game_count"], "changes": {k: v for k, v in res["changes"].items() if isinstance(v, list)}}))
        else:
            from .verify import run
            print(json.dumps(run(data_dir, a.game, a.write), indent=2))
        return 0
    except Exception as e:
        log("fatal", level="error", error=f"{type(e).__name__}: {e}")
        return 2
