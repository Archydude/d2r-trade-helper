# D2R Trade Helper

A **100% local, offline Windows companion tool** for **Diablo II: Resurrected** players trading on **Traderie** — pixel-based OCR only, zero game memory reading, zero low-level keyboard hooks, and zero automated Traderie submissions.

> **Work in Progress & AI Transparency Disclaimer:** This project is an active work in progress built with heavy AI coding assistance while I direct the features, test everything live in-game, and iterate on bugs. All code is 100% open-source, readable Python (no compiled `.exe` black box) backed by automated tests — feel free to inspect the source before running it.

---

## Screenshots

### Trade Inventory Dashboard
![D2R Trade Helper Dashboard](docs/screenshots/dashboard.png)

### Post-Scan Item & Stats Editor (Item-Scoped Roll Ranges & Autocomplete)
![Edit Item & Stats Modal](docs/screenshots/edit-item-stats.png)

---

## Features

- **Local Offline D2R Exocet OCR & Tooltip Detection:** Combines neural text-line detection (`RapidOCR`) with an MIT-licensed **Diablo II: Resurrected Exocet-trained OCR model (`d2r.traineddata` via `tesserocr`)**, 1px morphological Top-Hat border detection, background bleed-through filtering, and color-based rarity detection (Unique, Runeword, Set, Rare, Magic, Crafted, Rune, Material, Socketed/Ethereal, Normal). No external Tesseract installation is needed.
- **Safe Windows Hotkeys (`RegisterHotKey`):**
  - `Ctrl + Alt + S` — Capture active monitor around cursor, auto-crop the D2R tooltip, parse stats, and save to your local inventory.
  - `Ctrl + Alt + V` — Scan an image directly from the Windows clipboard (e.g., after `Win + Shift + S`).
- **One-Click Pre-Filled Traderie Create Listing:** Opens `traderie.com/diablo2resurrected/listings/create` with the item, skin/variant, Runeword base, Platform, Mode, Ladder, Game Version, Rarity, Unidentified/Ethereal, Asking Price, and **Variable Stats Only** (powered by a bundled 863-item D2R roll database so static Unique/Set/Runeword stats are skipped automatically).
- **Pre-Filtered Traderie Price Check (`PC Exact`, `PC ±%`, `PC ±pts`):** Three dedicated one-click buttons per item (and batch) to check exact rolls, percentage ranges, or fixed point ranges — with sockets and class/tree skills always kept exact.
- **Characters, Shared Stash, Auto-Routing, Realm Tabs & Season Reset:**
  - Organize items across 5 **Realm Tabs** (`All Realms`, `Ladder Softcore`, `Ladder Hardcore`, `Non-Ladder Softcore`, `Non-Ladder Hardcore`).
  - Manage characters right underneath the active Realm Tab, rename characters (`✎`), transfer all items between characters (`⇄ Move Char → Char`), and convert a single character (`→ NL`) or an entire season (**End Season → NL**) from Ladder to Non-Ladder in one click.
  - Automatically route scanned **Gems**, **Materials** (Essences, Token of Absolution, Keys, Organs, Worldstone Shards, Ancient Statues, Rejuvenation Potions), and **Runes** straight to `Shared Stash / Gems`, `Materials`, or `Runes`.
- **Listing Refresh Reminders:** Tracks how long each `Listed` item has been on Traderie and highlights overdue listings (default `24h`, configurable) with a reminder banner, filter, and one-click **Mark Refreshed** timer reset.
- **Batch Actions & Exports:** Multi-select items for **Batch Create Listings**, **Batch PC Exact / ±% / ±pts**, **Move Selected**, bulk status updates, CSV export, and **Copy For Trade List**.
- **In-App Updater & Release Notes:** Click **Release Notes** in the header anytime to view the changelog right inside the dashboard, or **Check Updates → Update Now → Restart App Now** to update safely without touching your `data/` folder.

---

## Quick Windows Installation (No Command Line Needed!)

> **System Requirements:** Windows 10 or Windows 11 (64-bit).  
> You do **not** need to install Python, Git, or Tesseract — **`run.bat`** sets up everything automatically on first launch.

### Option A — One-Click Release ZIP (Easiest — Recommended)

1. Go to the [GitHub Releases](https://github.com/Archydude/d2r-trade-helper/releases/latest) page and download **`d2r-trade-helper-vX.Y.Z.zip`** (~13 MB).
2. Right-click the ZIP → **Extract All...** into a permanent folder (for example: `D:\D2R Trade Helper`).
3. **Double-click `run.bat`** inside the extracted folder.
   - On the very first launch, `run.bat` automatically installs `uv`, downloads Python 3.13, and installs the offline Exocet OCR engine (~30–60 seconds, one time only).
   - Every launch after that opens **`http://127.0.0.1:8765`** in seconds!
   - Keep the window open (you can minimize it) while playing D2R.

---

### Option B — Install via Git (For Developers)

1. **Install Git** (skip if `git --version` already works):
   ```powershell
   winget install --id Git.Git -e --source winget
   ```
2. **Clone the repository:**
   ```powershell
   cd D:\
   git clone https://github.com/Archydude/d2r-trade-helper.git "D2R Trade Helper"
   cd "D2R Trade Helper"
   ```
3. **Double-click `run.bat`** (automatically installs `uv` and `.venv` on first run and starts the dashboard).
   *(Or run `uv run d2r-trade-helper --no-browser` / `--port 8766` from PowerShell.)*

---

## First-Time Usage in Diablo II: Resurrected

1. Set Diablo II: Resurrected to **Windowed** or **Windowed Fullscreen** mode (standard Windows screenshot capture works cleanly in both).
2. Open the dashboard at **`http://127.0.0.1:8765`**, select your **Platform**, **Game Version**, and **Realm Tab** (`Ladder Softcore`, `Non-Ladder Softcore`, etc.), and add your characters/mules.
3. In-game, hover over any item and press **`Ctrl + Alt + S`** (or snip with `Win + Shift + S` and press **`Ctrl + Alt + V`** or **`Ctrl + V`** directly in the dashboard).
4. Click **`PC Exact`**, **`PC ±10%`**, or **`PC ±2 pts`** to price-check on Traderie, enter your **Asking Price**, and click **`Create Listing`** to open a pre-filled Traderie listing page.

---

## Updating

- **Inside the Dashboard:** Click **`Check Updates`** in the header (the app also checks automatically on startup). When a new version is available, click **`Update Now`** → **`Restart App Now`** — the updater verifies the archive's **SHA-256 checksum** before extracting, restarts cleanly, and reloads the page automatically while **strictly preserving your `data/` folder** (inventory DB, settings, and captures).
- **Via Script / CLI:** Double-click **`update.bat`** or run:
  ```powershell
  uv run d2r-trade-helper --update
  ```
- **Release Notes:** Click **`Release Notes`** (or the version pill) in the dashboard header at any time to read the full changelog offline inside the app.

---

## Troubleshooting

- **`uv` is not recognized after installing:** Close PowerShell completely and open a new PowerShell window so Windows reloads your `PATH`.
- **`Ctrl + Alt + S` does not trigger while D2R is focused:** If Diablo II: Resurrected is running as Administrator, Windows blocks normal-privilege hotkeys over elevated windows. Either run D2R normally, run `run.bat` as Administrator, or use `Win + Shift + S` + `Ctrl + V` into the dashboard.
- **Port `8765` already in use:** Run on another port:
  ```powershell
  uv run d2r-trade-helper --port 8766
  ```

---

## Safety & ToS Compliance

- **Battle.net Safe:** Reads only screen pixels via standard Windows GDI capture (`PIL.ImageGrab`) and standard OS hotkeys (`RegisterHotKey`). Zero process memory reading, zero DLL injection, zero game file modification, and zero low-level keyboard hooks.
- **Traderie Safe:** Zero scraping bots, zero automated form submission, and zero CAPTCHA/Cloudflare bypass. Opens standard pre-filled Traderie URLs in your own browser for you to review and submit manually.
- **Verified Updates (SHA-256):** Every GitHub Release publishes a `SHA256SUMS.txt` file alongside GitHub's immutable release asset digest. Built-in ZIP updates enforce HTTPS-only allowlisted GitHub hosts (including across redirects), cross-check `SHA256SUMS.txt` against GitHub's asset digest, verify the downloaded archive's SHA-256 before extracting a single byte (failing closed on any mismatch or missing digest), block Zip-Slip traversal, and preserve `data/`.

---

## Contact & Feedback

Have questions, bug reports, or feature ideas? Reach out on Discord:
- **Discord:** [`@archdudee`](https://discord.com/users/231758820940972033) (or open a GitHub Issue on this repository)

---

## Development & Releases (Maintainer)

See **[`AGENTS.md`](AGENTS.md)** for the full architecture map, coding conventions, safety boundaries, and AI-assisted development guide.

### Running the Test Suite

```powershell
uv run pytest -v
```

### Publishing a New Release

1. Develop features on the `develop` branch.
2. When ready to release, update the version in `pyproject.toml`, `src/d2r_trade_helper/__init__.py`, and add an entry to `src/d2r_trade_helper/data/release_notes.json` (if you omit the version bump, CI automatically bumps the patch version).
3. Merge `develop` into `main` and push `main` to GitHub.
4. GitHub Actions (`.github/workflows/release.yml` on `windows-latest`) automatically runs `pytest`, tags `vX.Y.Z`, builds a clean `d2r-trade-helper-vX.Y.Z.zip` (excluding personal `data/`) plus `SHA256SUMS.txt`, and publishes the GitHub Release.
