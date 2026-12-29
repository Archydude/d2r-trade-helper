# D2R Trade Helper

A 100% local, offline Windows companion tool for **Diablo II: Resurrected** players trading on **Traderie** — pixel-based OCR only, zero game memory reading, zero low-level keyboard hooks, and zero automated Traderie submissions.

## Features

- **Local Offline D2R Exocet OCR & Tooltip Detection:** Combines neural text-line detection (`RapidOCR`) with an MIT-licensed **Diablo II: Resurrected Exocet-trained OCR model (`d2r.traineddata` via `tesserocr`)**, 1px morphological Top-Hat border detection, background bleed-through filtering, and color-based rarity detection (Unique, Runeword, Set, Rare, Magic, Crafted, Rune, Socketed/Ethereal, Normal).
- **Safe Windows Hotkeys (`RegisterHotKey`):**
  - `Ctrl + Alt + S` — Capture active monitor around cursor, auto-crop the D2R tooltip, parse stats, and save to local inventory.
  - `Ctrl + Alt + V` — Scan an image from the Windows clipboard (e.g., after `Win + Shift + S`).
- **One-Click Pre-Filled Traderie Create Listing:** Opens `traderie.com/diablo2resurrected/listings/create` with the item, skin/variant, Runeword base, Platform, Mode, Ladder, Game Version, Rarity, Unidentified/Ethereal, Asking Price, and **Variable Stats Only** (powered by an offline 660+ item D2R roll database so static Unique/Set/Runeword stats are skipped automatically).
- **Pre-Filtered Traderie Price Check (`PC Exact`, `PC ±%`, `PC ±pts`):** Three dedicated one-click buttons per item (and batch) to check exact rolls, percentage ranges, or fixed point ranges — with sockets and class/tree skills always kept exact.
- **Listing Refresh Reminders:** Tracks how long each `Listed` item has been on Traderie and highlights overdue listings (default `24h`, configurable) with a dashboard reminder banner, filter, and one-click **Mark Refreshed** timer reset.
- **Characters, Shared Stash, Auto-Routing, Realm Tabs & Season Reset:** Organize items across 5 **Realm Tabs** (`All Realms`, `Ladder Softcore`, `Ladder Hardcore`, `Non-Ladder Softcore`, `Non-Ladder Hardcore`). Assign every character to its exact Realm, choose either a **Character** (`Personal`, `Inventory`, `Cube`, `Mercenary`) or **`Shared Stash`** (`Shared 1–5`, `Gems`, `Materials`, `Runes`), automatically route scanned **Gems**, **Materials** (Keys, Organs, Essences, Tokens, Worldstone Shards, Statues, Rejuv Potions), and **Runes** straight to their Shared Stash tabs, and convert a single character (`→ NL`) or an entire season (**End Season → NL**) from Ladder to Non-Ladder along with all its items in one click.
- **Batch Actions & Stash Tracking:** Multi-select items for **Batch Create Listings**, **Batch PC Exact / ±% / ±pts**, bulk move/status updates, CSV export, and For Trade list copy.

## Quick Start

Requires Python 3.13+ and [`uv`](https://docs.astral.sh/uv/).

Double-click `run.bat` or run:

```powershell
uv run d2r-trade-helper
```

Then open `http://127.0.0.1:8765` in your browser.

## Updating

- **In-App Updater:** Click **Check Updates** in the dashboard header (the app also checks automatically on startup). When a new GitHub Release is published, click **Update Now** — your local `data/` folder (scanned inventory and settings) is always preserved.
- **One-Click Script:** Double-click `update.bat` or run `uv run d2r-trade-helper --update`.

## Publishing a New Release (Maintainer)

1. Bump the version in `pyproject.toml` and `src/d2r_trade_helper/__init__.py` (e.g. `0.3.0`).
2. Commit, tag, and push:
   ```powershell
   git add -A
   git commit -m "Release v0.3.0"
   git tag v0.3.0
   git push origin main --tags
   ```
3. GitHub Actions (`.github/workflows/release.yml`) automatically runs `pytest`, builds a clean `d2r-trade-helper-v0.3.0.zip` (excluding personal `data/`), and publishes the GitHub Release so all users get notified automatically.

## Running Tests

```powershell
uv run pytest -v
```
