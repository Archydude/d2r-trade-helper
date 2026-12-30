# AGENTS.md — Developer & AI Agent Guide for D2R Trade Helper

This document is the canonical engineering guide for human contributors and AI coding agents (Antigravity, Claude Code, Codex, Cursor, GitHub Copilot, etc.) working on **D2R Trade Helper**. Read this before making code changes.

---

## 1. Non-Negotiable Project Boundaries

1. **100% Local, Offline & Pixel-Only (Battle.net ToS):**
   - **NEVER** add process memory reading, DLL injection, packet sniffing, game-file modification, or low-level keyboard hooks (`WH_KEYBOARD_LL`).
   - Only standard Windows screen capture (`PIL.ImageGrab`) and standard OS global hotkeys (`RegisterHotKey` via `ctypes`) are allowed.
2. **Zero Scraping or Automation on Traderie:**
   - **NEVER** automate Traderie posting, scrape Traderie listings in the background, bypass Cloudflare/CAPTCHAs, or store user Traderie credentials.
   - Integration is strictly via pre-filled browser URLs (`Create Listing`, `Price Check Tool`, `Recent Trades`, `Active Listings`) that the user reviews and submits manually.
3. **Zero Telemetry & Strict Privacy / Anonymity:**
   - Never add analytics, crash-reporting beacons, or external uploads of screenshots or inventory data. The only outbound network requests are explicit user-facing GitHub update checks/downloads (`updater.py`) and user-clicked Traderie links.
   - Never commit `data/`, `dashboard-images/`, local user paths, or personal identifying information. Git commits in this repo use the maintainer identity `Archydude <13352973+Archydude@users.noreply.github.com>`.
4. **Never Guess Traderie `prop_<id>` Values:**
   - Every Traderie numeric property ID (`TRADERIE_STAT_PROP_IDS`, `TRADERIE_CREATE_ONLY_PROP_IDS`, `STAFFMOD_SKILL_SPECS`) and item slug must be verified against live Traderie (`/product/<slug>` and `/listings/create`) before merging.

---

## 2. Repository Map

| Path | Responsibility |
| --- | --- |
| `src/d2r_trade_helper/cli.py` | Entry point (`d2r-trade-helper`), Windows parent supervisor loop (`RESTART_EXIT_CODE = 75` respawns worker; exit `0` shuts down cleanly), CLI flags (`--port`, `--no-browser`, `--no-hotkeys`, `--check-update`, `--update`, `--version`). |
| `src/d2r_trade_helper/server.py` | FastAPI backend: scan/upload/clipboard endpoints, CRUD for items & characters, bulk move & season end, duplicate resolution, backup/restore (`.zip`/`.db`), `/api/stats/for-item`, `/api/release-notes`, `/api/update/*`, `/api/system/restart`, `/api/system/shutdown`. |
| `src/d2r_trade_helper/db.py` | SQLite persistence (`data/inventory.db`), schema auto-migration, `_row_to_dict()` (dynamically computes all 4 Traderie URLs, Roll Quality %, `item_stat_ranges`, charm/ring `variant_options`, and `summary_note`), capture ref-counting & orphan cleanup, online SQLite `backup()`/restore. |
| `src/d2r_trade_helper/parser.py` | Tooltip line normalization, stat extraction, rarity/base/runeword/unid resolution, 863-item variable roll quality (`compute_roll_quality`), socketed rune base-stat subtraction, Traderie URL builders, `EDITABLE_STAT_CATALOG`, `normalize_edited_stats`, and 25-slot D2R valid-stat scoping (`get_item_editable_stat_ranges`). |
| `src/d2r_trade_helper/ocr_engine.py` | Hybrid offline OCR pipeline: dual framed + borderless floating tooltip auto-cropper, rarity color classifier, RapidOCR (`rapidocr-onnxruntime`) paired with D2R Exocet-trained `tesserocr` (`data/tessdata/d2r.traineddata`). |
| `src/d2r_trade_helper/ui_detector.py` | Pixel-only active D2R panel & stash tab detector (`Shared 1–5` via `PAGE N / 5`, `Personal`, `Inventory`, `Horadric Cube`, `Mercenary`) across 1080p, 1440p, 4K, and 21:9 ultrawide. |
| `src/d2r_trade_helper/capture.py` | Screen grab, clipboard image capture, lossless PNG saving (`data/captures/`), and end-to-end scan pipeline wiring (`ocr_engine` + `ui_detector` + `parser` + `db`). |
| `src/d2r_trade_helper/hotkeys.py` | Safe Windows `RegisterHotKey` listener (`Ctrl+Alt+S` full-screen scan, `Ctrl+Alt+V` clipboard scan). |
| `src/d2r_trade_helper/skins.py` | Charm & Ring visual skin classifier and Traderie skin parameter mapper (`static/skins/`). |
| `src/d2r_trade_helper/updater.py` | GitHub Releases & Git updater: HTTPS-only allowlisted host & redirect enforcement (`_SafeRedirectHandler`), dual-source SHA-256 verification (`SHA256SUMS.txt` cross-checked with GitHub API `asset.digest`, fail-closed), Zip-Slip guard, strict `data/` preservation, disk-vs-running version detection. |
| `src/d2r_trade_helper/static/index.html` | Zero-build vanilla HTML/CSS/JS dashboard SPA (Quick-Scan bar, 3-axis Realm filters, Character & Mule chips, Trade Inventory table, Edit Item & Stats modal with item/slot-scoped Autocomplete, Settings modal, Backup & Data modal, Release Notes modal, Quit confirmation & Stopped overlay). |
| `src/d2r_trade_helper/data/variable_stats.json` | Offline 863-item D2R variable roll min–max database (generated via `scripts/build_d2r_variable_stats.py`). |
| `src/d2r_trade_helper/data/release_notes.json` | Structured changelog read offline by the dashboard `Release Notes` modal and automatically embedded into GitHub Releases by CI. |
| `tests/test_pipeline.py` | Comprehensive pytest suite covering OCR, cropping, parsing, socketed runes, roll quality, Traderie URLs, slot-scoped autocomplete, FastAPI endpoints, stacking/duplicates, backups, capture cleanup, SHA-256 updater security, and live supervised restart + shutdown. |
| `.github/workflows/release.yml` | Windows CI (`windows-latest`): `uv sync --frozen` -> `uv run pytest -v` -> tag `vX.Y.Z` (auto-bumping patch if tag already exists) -> clean ZIP + `SHA256SUMS.txt` -> GitHub Release. |
| `run.bat` / `update.bat` | One-click Windows launcher & updater (auto-installs `uv` & Python 3.13; CRLF enforced by `.gitattributes`). |

---

## 3. Local Setup & Essential Commands

This project targets **Windows + Python 3.13** managed with **`uv`**.

```powershell
# Install / sync environment (includes dev dependencies: pytest, httpx)
uv sync

# Run full test suite (must pass 100% before committing or merging)
uv run pytest -v

# Run a single targeted test quickly during iteration
uv run pytest tests/test_pipeline.py -k test_edit_item_stats_recalculates_roll_and_traderie_urls -v

# Start local dashboard server without opening a browser tab
uv run d2r-trade-helper --no-browser

# Run without re-syncing .venv (use when another server process holds .venv\Scripts\*.exe on Windows)
uv run --no-sync pytest -v
```

### Windows-Specific Gotchas

- **`.venv` executable lock:** Stop any running `d2r-trade-helper` server process before running `uv lock` or `uv sync`, otherwise Windows raises file-in-use errors on `.venv\Scripts\d2r-trade-helper.exe`.
- **`uv.lock` must stay in sync:** CI runs `uv sync --frozen`. Whenever `pyproject.toml` changes (including version bumps!), always run `uv lock` and commit `uv.lock`.
- **SQLite file handles on Windows:** `with sqlite3.connect(...) as conn:` commits transactions but does **not** close the OS handle. Always wrap connections in `try / finally: conn.close()`, especially in tests or backup/restore code using `TemporaryDirectory`.
- **CRLF for `.bat` files:** Keep `run.bat` and `update.bat` in CRLF (enforced in `.gitattributes`).

---

## 4. Coding Conventions & Architecture Rules

### Adding or Fixing an Item Stat (6-Point Checklist)

`parser.py` is the single source of truth for item stats. Whenever you add a new stat key, check **all six** touchpoints so scanning, display, editing, and Traderie URLs never drift out of sync:

1. **Extraction (`_extract_stats`):**
   - Always tolerate Exocet OCR spacing after `+` (`\+\s*(\d+)` instead of `\+(\d+)`).
   - Guard against collisions (e.g. `+% to Cold Skill Damage` must not match flat `+N Cold Damage`; `Magic Damage Reduced by X` must match before physical `Damage Reduced by X`).
2. **Traderie Mapping:**
   - Add verified numeric IDs to `TRADERIE_STAT_PROP_IDS` (sent on both Create Listing and Price Check) or `TRADERIE_CREATE_ONLY_PROP_IDS` (sent only on Create Listing for noisy/inherent stats like `light_radius`, `req_lvl`, `dmg_undead`).
   - Add exact-only stats (sockets, skills, `repair_dur`) to `_EXACT_ONLY_STAT_KEYS` so ±% / ±pts Price Check tolerances never widen them.
   - For individual class staffmods (`+N to <Skill> (<Class> Only)`), add tuples to `STAFFMOD_SKILL_SPECS` — registration into `TRADERIE_STAT_PROP_IDS`, `_EXACT_ONLY_STAT_KEYS`, `_INT_DIRECT_STAT_KEYS`, `EDITABLE_STAT_CATALOG`, and `normalize_edited_stats` happens automatically.
3. **Edit Item & Stats Catalog (`EDITABLE_STAT_CATALOG` + `_INT_DIRECT_STAT_KEYS` / `_FORMATTED_INT_STATS`):**
   - Keep group names distinct (e.g. `"Defense"` vs `"Damage & AR"`) so autocomplete keyword search doesn't cross-match unrelated groups.
   - If the stat has a synthetic display-only companion key (like `cold_dmg` alongside `min_cold_dmg`/`max_cold_dmg`), add that display key to `skipKeys` in `static/index.html` and rebuild it inside `normalize_edited_stats()`.
4. **D2R Slot-Scoped Autocomplete (`_valid_stats_for_slot`):**
   - Add the new stat key to every D2R equipment slot/rarity where it can legitimately roll so it appears automatically in scoped autocomplete.
5. **Summary Display (`format_summary_note`):**
   - Place the key in the priority order tuple and ensure `_stat_allowed()` maps composite display keys to their underlying variable keys.
6. **Tests (`tests/test_pipeline.py`):**
   - Add unit assertions covering OCR noise, parsed `stats`, `summary_note`, `build_traderie_create_url`, `build_traderie_url`, and `item_stat_ranges`.

### Updater & Security Rules (`updater.py` & `release.yml`)

- Never weaken SHA-256 verification: `apply_update()` must cross-check `SHA256SUMS.txt` against GitHub API `asset.digest` and verify the downloaded ZIP in constant time (`hmac.compare_digest`) **before** opening or extracting it, failing closed if missing or mismatched.
- All update HTTP requests and redirects must pass through `_validate_download_url` / `_SafeRedirectHandler` (`https://` and `_ALLOWED_DOWNLOAD_HOSTS` only).
- Never overwrite any top-level entry listed in `_PRESERVE_TOP_LEVEL` (`data`, `.venv`, `.git`, `.env`, etc.).
- **Test hygiene:** In `test_github_updater_check_and_safe_zip_apply`, always mock future release versions far ahead (e.g. `v99.0.0`), never near-term versions like `v0.4.0` that will break as soon as the app reaches that version.

### Dynamic DB Fields

- `db._row_to_dict()` computes `traderie_url`, `traderie_create_url`, `roll_quality`, `variant_options`, and `item_stat_ranges` dynamically on read. Do not add redundant SQLite columns for derived URLs or roll scores; simply update `parser.py` and existing items benefit immediately (or re-parse `raw_ocr` -> `db.update_item(id, {"stats": ...})` when fixing extraction of an already-scanned item).

---

## 5. Branching & Release Workflow

- **Active development branch:** **`develop`** — do all feature work, bug fixes, and commits on `develop`.
- **Production / auto-release branch:** **`main`** — pushing to `main` triggers `.github/workflows/release.yml` on `windows-latest` and publishes a public GitHub Release automatically. Never push unverified WIP directly to `main`.

### How to Cut a Release (`vX.Y.Z`)

1. Stop any running local server process so `uv` has no file locks.
2. Update version in **both** `pyproject.toml` and `src/d2r_trade_helper/__init__.py`.
3. Prepend a concise changelog entry for `X.Y.Z` to `src/d2r_trade_helper/data/release_notes.json`.
4. Run `uv lock`, `uv sync --frozen`, and `uv run pytest -v` (100% pass required).
5. Commit on `develop` (`chore: release vX.Y.Z`), push `origin develop`.
6. Fast-forward merge to `main`, push `origin main`, and switch back to `develop`:
   ```powershell
   git checkout main
   git merge --ff-only develop
   git push origin main
   git checkout develop
   ```
7. Watch `.github/workflows/release.yml` complete green (`gh run list --branch main --limit 1`), fetch tags (`git fetch --tags origin`), and verify the published GitHub Release contains both `d2r-trade-helper-vX.Y.Z.zip` and `SHA256SUMS.txt`.

---

## 6. Playbook for AI Agents Working on This Repo

### Diagnosing an OCR / Item Parsing Bug
1. Inspect the item's `raw_ocr`, `stats`, `base_type`, `traderie_create_url`, and `image_filename` in `data/inventory.db` (if working locally with user captures) and visually inspect `data/captures/<image_filename>`.
2. Separate **cropping errors** (`ocr_engine.py`), **OCR text misreads** (`ocr_engine.py` / `_normalize_ocr_line`), **parser regex/base misses** (`parser.py`), and **Traderie `prop_<id>` issues** (verify live on Traderie before editing).
3. Fix the root cause cleanly (generalize to the whole stat/slot class rather than patching a single item name), add regression tests to `tests/test_pipeline.py`, run full `pytest`, re-parse the affected local DB item if present, and verify the live dashboard + Traderie URL with zero console/network errors.

### UI Changes (`static/index.html`)
- Keep the dashboard zero-build (single self-contained `index.html`, no Node/npm bundler required so Windows users stay zero-dependency).
- Preserve compact above-the-fold layout and zero horizontal overflow (keep `min-width: 0` on grid children).
- Always reload the live dashboard and verify zero console errors and zero failed network requests after UI edits.

### Planned Roadmap Areas
- **Multi-language D2R support** (scanning tooltips in Blizzard's 12 official D2R locales via localized string tables + on-demand RapidOCR script models, translating to canonical English Traderie slugs & `prop_<id>`, plus optional dashboard UI i18n).
- **In-game capture feedback & System Tray icon** (subtle Windows Toast / audio chime on hotkey capture + tray menu).
- **Sold Log & Rune Wealth Summary** (analytics card tracking completed trades and rune earnings).
