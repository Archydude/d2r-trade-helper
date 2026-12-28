# D2R Trade Helper

A 100% local, offline Windows companion tool for **Diablo II: Resurrected** players trading on **Traderie** — pixel-based OCR only, zero game memory reading, zero low-level keyboard hooks, and zero automated Traderie submissions.

## Features

- **Local Offline OCR & D2R Tooltip Detection:** Uses `RapidOCR` with 1px morphological Top-Hat border detection, background bleed-through filtering, color-based rarity detection (Unique, Runeword, Set, Rare, Magic, Crafted, Rune, Socketed/Ethereal, Normal), and Exocet font normalization.
- **Safe Windows Hotkeys (`RegisterHotKey`):**
  - `Ctrl + Alt + S` — Capture active monitor around cursor, auto-crop the D2R tooltip, parse stats, and save to local inventory.
  - `Ctrl + Alt + V` — Scan an image from the Windows clipboard (e.g., after `Win + Shift + S`).
  - `Ctrl + Alt + T` — Copy your configured Trade Chat message (Game Name, Password, Region, BattleTag).
- **One-Click Pre-Filled Traderie Create Listing:** Opens `traderie.com/diablo2resurrected/listings/create` with the item, Platform, Mode, Ladder, Game Version (`Reign of the Warlock` / `Lord of Destruction` / `Classic`), Rarity, Unidentified/Ethereal, exact scanned stats, and Asking Price rune/item pre-filled.
- **Pre-Filtered Traderie Price Check:** Opens `/product/<slug>` filtered by Platform, Mode, Ladder, Game Version, Rarity, and a configurable stat tolerance range (`±%` or fixed `pts`, with sockets kept exact).
- **Batch Actions & Stash Tracking:** Multi-select items for **Batch Create Listings**, **Batch Price Check**, bulk status updates, mule/tab tracking, CSV export, and FT trade-list copy.

## Quick Start

Requires Python 3.13+ and [`uv`](https://docs.astral.sh/uv/).

Double-click `run.bat` or run:

```powershell
uv run d2r-trade-helper
```

Then open `http://127.0.0.1:8765` in your browser.

## Running Tests

```powershell
uv run pytest -v
```
