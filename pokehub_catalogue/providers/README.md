# Providers

Interface: a class with `id`, `reliability`, `rate_limit_s`, `network`, and `fetch(ctx) -> list[RawGame]`
(see `__init__.py`). Register it in `registry()`. Conflicts are decided by reliability:
override > manual (100) > developer (80) > hackdex (60) > pokesmith (50) > pokepatched (40) > sheets_seed (20).

## Implemented

`developer` (rank 80) reads curated official GitHub release APIs and downloads only BPS/UPS assets. SHA-256, patch CRC32 and source CRC32/size are checked before publishing installation metadata. `data/developers.json` is the reviewed allowlist; no scraped third-party download becomes automatically installable. PokeSmith and Pokepatched use bounded rotation that includes known pages.

| id | reliability | rate limit | network | notes |
|----|-------------|-----------|---------|-------|
| `manual` | 100 | n/a | no | `data/games/*.json`; owns versions, patch URLs, save compat |
| `base_roms` | n/a | n/a | no | `data/base_roms.json` -> `base_roms.json` (not a game provider) |
| `hackdex` | 60 | >= 1 req/s | yes | `sitemap.xml` + capped `/hack/<slug>` Open Graph fields; link + manual install; stops on bot checkpoint |
| `pokesmith` | 50 | >= 1 req/s | yes | `feed.xml` + `sitemap-hacks.xml` + capped page fetches; robots enforced at runtime; metadata/links only |
| `pokepatched` | 40 | >= 1 req/s | yes | `sitemap-0.xml` + capped `/hacks/<slug>/` JSON-LD; ROM hacks only; creator-host download links only (file hosts and ROM-looking files dropped); no install |
| `sheets_seed` | 20 | >= 1 req/s | yes | opt-in (`--enable-sheets-seed`), stale one-time seed; prefer `--sheets-csv <file>` |

## Not implemented (link-only / permission pending)

| Site | Status | Reason (docs/research/CATALOGUE_RESEARCH.md) |
|------|--------|----------------------------------------------|
| HackDex | implemented (`hackdex`), blocked by bot checkpoint | owner-stated written permission 2026-12-06; see CATALOGUE_PROVIDERS.md |
| PokeCommunity | link-only / permission pending | no confirmed feed or ToS; automated fetch returns 403; `ai-train=no` |
| Eevee Expo | link-only / permission pending | robots blocks unknown crawlers |
| gohantips | link-only / permission pending | Wix HTML only, no structured data |
| poke-hack-hub (pokehackzone.com) | link-only / permission pending | API disallowed, hosting unclear |
