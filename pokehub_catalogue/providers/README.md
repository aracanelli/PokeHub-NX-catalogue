# Providers

Interface: a class with `id`, `reliability`, `rate_limit_s`, `network`, and `fetch(ctx) -> list[RawGame]`
(see `__init__.py`). Register it in `registry()`. Conflicts are decided by reliability:
override > manual (100) > developer (80) > hackdex (60) > pokesmith (50) > pokepatched (40) > sheets_seed (20).

## Implemented

December 15 continuation: 34 reviewed routes now include automatic Radical Red discovery, explicit English Quetzal alpha/Origin HeartGold RC, separate Spanish Ghost Grey, unnumbered Dreamstone/Evolved and authorized Kaizo maintenance. Patcher feed adapters bind selected project/build/language, base evidence, patch digest and target hashes. Full SHA-256 revision identities track changed mutable patches without invented versions. ID2/LZMA xdelta sections are verified for the updated client; DJW/FGK remain unsupported. Crystal Kaizo's documented save break is marked incompatible.

The allowlist contains 34 creator/organizer routes, including three prerelease routes. Reviewed discovery covers versioned repository files (Git blob identity checked), shared ZIP members, explicitly listed raw release history, creator CDN hosts, and release-bound manifests. IPS accepts creator-declared source SHA-1 or CRC plus known size, or an exact creator game/region/revision mapped to a reviewed canonical SHA-1; output fingerprints remain unknown unless published. Unbound ZA requires existing Unbound 2.1.1.1; no stock-base assembly is claimed.

A failed creator retains its previous verified version contribution while other creators continue updating. The manifest reports `partial`, `failed_games`, and the last fully successful timestamp. A newly configured route with no verified patch still prevents publication through the creator verification gate.

`developer` (rank 80) reads curated creator releases/pages and organizer-authorized patcher manifests. BPS/UPS assets require patch/source CRC and size checks. Creator xdelta manifests bind the exact release/base/patch and declared output hash to supported VCDIFF framing. IPS requires exact base evidence and valid record framing; no output fingerprint is invented. `data/developers.json` is the reviewed allowlist; no scraped third-party download becomes automatically installable. PokeSmith and Pokepatched use bounded rotation that includes known pages.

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
