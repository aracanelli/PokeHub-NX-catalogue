# PokéHub NX catalogue pipeline

Builds the static JSON catalogue (`catalogue/v1/`) consumed by the Switch client. Contract: `docs/CATALOGUE_SCHEMA.md`;
JSON Schemas (authoritative, enforced before every write): `schema/*.schema.json`. Python 3.10+, deps: `jsonschema` (+ `pytest`).

Individual creator outages retain that game's previously verified contribution while other creators update. The manifest reports `partial` and `failed_games`, preserving the last fully successful timestamp. New routes without any verified version still fail the publication gate.

```
pip install -r requirements.txt
cd catalogue
python -m pytest -q                                   # fully offline
python -m pokehub_catalogue build --out dist --offline            # manual + base_roms only
python -m pokehub_catalogue build --out dist --previous https://<owner>.github.io/<repo>/catalogue/v1/
python -m pokehub_catalogue build --out dist --previous dist --providers manual,pokesmith --max-pages 40
python -m pokehub_catalogue verify --game radical-red [--write]   # downloads the patch (<= 64 MB), checks UPS/BPS base CRC32
```

Flags: `--providers a,b`, `--offline` (skips network providers), `--full-refresh`, `--max-pages N` (PokeSmith page cap),
`--enable-sheets-seed` / `--sheets-csv file.csv` (stale one-time seed, off by default). Logs are JSON lines on stderr.

## Output (`dist/catalogue/v1/`)
`manifest.json`, `index.json`, `base_roms.json`, `games/<id>.json`, plus `changes.json` (added / updated / removed / stale vs previous).
Built in a temp dir, validated, then swapped in by rename. The replaced catalogue stays in `dist/.catalogue-v1.previous`
(dotfile, not deployed). If validation fails nothing is replaced.

## Failure policy

The current allowlist contains 36 creator routes. Sword & Shield Ultimate Plus selects the standard English FireRed 1.0 BPS member; optional post-patches are not applied. Original-graphics Blue Kaizo uses a creator-listed canonical Blue SHA-1 (also matched to pret). `source_evidence_url` selects a reviewed creator hash table; mismatching evidence fails closed. Radical Red's official patch list is discovered automatically, with its latest three patches and history retained. Its manual seed cannot mask a newer release. `all_listed_releases` verifies raw history (Wasteland 1.5/1.4); `release_limit` bounds the window to ten. Other adapters bind Quetzal's build/language, Origin HeartGold's English manifest/base evidence, and SeCaVa projects to patch/output hashes. Multipart patches remain unsupported. Translation and prerelease channels are explicit.

`version_source: "patch-sha256"` gives unnumbered patches or reused creator labels a full `patch-sha256-<digest>` identity. This is a patch revision, not a fabricated game version. Changed bytes create separate history; unchanged bytes do not announce an update. A cached digest may reuse validated bytes. `source_label_pattern` plus `source_label_sha1` is reserved for reviewed creator instructions naming an exact game/region/revision independently mapped to a canonical SHA-1; changed or missing evidence fails closed. Curated save incompatibility notes are carried into the client.

December 14 route discovery additionally supports GitHub `directory`/`ref`/`file_pattern` listings (file bytes must match their Git blob SHA), a reviewed `download_url` alongside version-only discovery, exact `download_hosts` for creator CDNs, `archive_member_template` for versioned members in a shared ZIP, and creator `manifest_format: "base-rom-patch"` metadata. Shared ZIPs are downloaded once and every explicitly listed version/member is verified. Manifests bind base SHA-1/CRC/size, patch SHA-256/size and output CRC/size/SHA-1/SHA-256; `asset_template` binds filename to version.

Curated `channel_source: "github"` uses the creator's explicit prerelease flag while retaining the original version label (Mercury's `beta-33` remains named beta-33). An explicit `channel: "prerelease"` keeps ROWE Experimental opt-in. IPS base evidence may come from an immutable tag's `source_sha1_path` or an exact patcher `source_crc32_pattern`; unrelated example CRCs are not accepted.

`data/overrides.json` may include `source_fields`, keyed by `provider:external_id`, for reviewed corrections before identity matching. Known game-name aliases normalize without guessing ROM revisions or stripping hack/fork suffixes. These corrections repair wrong base-game metadata for Shin and Unbound ZA; install bases still use exact fingerprints.

Base ROM `sha1` may be null only with a valid CRC32 and exact positive size. This supports creator-declared patched prerequisites such as Unbound 2.1.1.1, supplied by the user. No prerequisite ROM is distributed or fetched. Its SHA-1 stays unknown; the client recognizes it by CRC plus size. This does not promise assembly from FireRed when the first-stage patch source is inaccessible.

Curated IPS releases must declare the exact configured base SHA-1 in the release text and pass IPS framing validation. The publisher records patch SHA-256 without inventing an output checksum or unknown base size. Managed installs can track those versions, but identifying arbitrary pre-existing IPS outputs needs a separately verified output fingerprint. Older IPS releases lacking exact base evidence are skipped.

Creator xdelta releases may use `release_manifest_url` plus a selected `manifest_variant`. The manifest's tag, version, patch basename and patch SHA-256 must match the latest eligible GitHub release; its source SHA-256 must match the reviewed `manifest_source_sha256` whose SHA-1 maps to the configured base ROM. A stale manifest fails closed. Supported VCDIFF framing and declared target size are checked without a ROM; creator `decodedRomSha256` is published as `output_sha256`, which the updated client verifies after patching and uses for existing-ROM detection. This currently enables Heartfelt Gold's native-resolution Zoomed In variant; actual ROM application and runtime remain untested on Switch.

Clover is discovered from its creator download page. Palimpsest is discovered from the organizer-authorized Team Aqua patcher's `patches.info`; selected ZIP member/source/output CRCs are verified. The collective Spirits of the Storm 1.1 patch is intentionally not used as its current release: the creator lists 1.2.

The workflow runs every six hours with 80 pages per metadata provider. Half the page budget sweeps all URLs in rotating six-hour windows; remaining slots prefer new entries. At a stable sitemap size N, every URL is revisited within `ceil(N / floor(max_pages / 2))` windows (about ten days for 1,600 URLs). Failed requests keep previous fields and can delay freshness. This does not guarantee immediate detection of every hack update.

The `developer` provider queries the ten most recent releases of each curated repository in `data/developers.json` every run. It accepts BPS/UPS assets, including one explicitly selected bounded member inside a creator ZIP, only after patch CRC and source size/CRC match the declared base ROM. Optional `version_pattern` has one capture group for creator tag formats such as `Release-v2.0.6` and `M9.17f`. SHA-256 digests allow validated patches to be reused while release notes refresh. Previously verified versions remain available for identification and updates. For Gaia and Spectrobes, `discovery_url` plus a curated `download_pattern` with `file` and `version` groups finds the newest numeric patch on the creator page; downloads stay on that host and are reverified each run. No ROMs are fetched. Provider failure retains the previous developer records, and missing verified records for newly configured creators abort publication.

Generation 3 Evolved is tracked through its creator's `specimendelta/Pokemon-Gen-3-Evolved` releases. Its manual seed intentionally has no versions, so it cannot override a newer developer release with a stale `unknown` version. The verified v1.1.7 BPS requires FireRed USA rev0; earlier game copies remain unknown unless their fingerprints have been verified. HackDex itself remains subject to its current robots/bot restrictions. Where page access is permitted, the HackDex parser reads numeric release versions from the matching CreativeWork JSON-LD; it never treats page modification dates as release versions or follows hidden download links.
* A provider that fails (or is skipped) keeps the records it contributed to the previous catalogue (rebuilt from field-level
  provenance); manifest records `status: error|skipped` and keeps its last `last_success`.
* A game absent from every source while all its providers succeeded is kept one more run with `"stale": true`, then removed.
* A previous catalogue that is partially unreadable aborts the build (never publish with games silently dropped). A 404 on the manifest means first run.

## Merging
Same platform and base game required (unknown = wildcard only for exact/normalized title matches). Titles that differ by an edition/fork marker
(Redux, Remake, Plus, DX, Translation, Hard, Easy, Version...) or a sequel number never merge. Order: `overrides.json` force-merge, official URL,
normalized title/alt title, fuzzy (difflib >= 0.93, same non-null platform and base). Conflicts: override > manual > developer > pokesmith > sheets_seed.
`data/overrides.json`: `{"force_merge": [["manual:a","pokesmith:b"]], "force_split": [[...]], "fields": {"<game id>": {"description": "..."}}}`
(refs are `provider:external_id`).

## Add a manual game
Create `data/games/<id>.json` in the full `games/<id>.json` shape (copy `radical-red.json`). `id` is the lowercase slug without the "Pokémon" prefix.
Rules: never invent versions/URLs/checksums (use `null`/`"unknown"` plus a `notes`); `versions` newest first; `save_compat` is `unknown` unless
documented; URLs must be `https://`; use `install.type: "manual"` when the patch is not directly downloadable. For patch games run
`python -m pokehub_catalogue verify --game <id> --write` to fill sha256/size and confirm the base ROM from the patch footer. Base ROM ids come from `data/base_roms.json`
(SHA-1 verified from pret; CRC32 from HackDex's table is flagged in `crc32_source`).

## Add a provider
1. `pokehub_catalogue/providers/<name>.py`: class with `id`, `reliability`, `rate_limit_s`, `network`, `fetch(ctx) -> list[RawGame]`
   (`RawGame.data` uses contract field names; set `external_id` stable). Use `ctx.http.get()` only: it enforces https, robots.txt, the User-Agent,
   per-host rate limit, retries with backoff, timeouts, and the request cap. Respect `ctx.max_pages`.
2. Register it in `providers/__init__.py: registry()`; add its reliability to `model.RELIABILITY`; document it in `providers/README.md`.
3. Add offline fixtures and tests (see `tests/test_providers.py`). Do not add sites that forbid automated access (see `providers/README.md`).
