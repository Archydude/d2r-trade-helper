"""Application paths and default configuration."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
CAPTURES_DIR = DATA_DIR / "captures"
DB_PATH = DATA_DIR / "inventory.db"
STATIC_DIR = Path(__file__).resolve().parent / "static"

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
GITHUB_REPO = "Archydude/d2r-trade-helper"

DEFAULT_SETTINGS: dict[str, str] = {
    "platform": "PC",
    "mode": "Softcore",
    "ladder": "Ladder",
    "game_version": "reign of the warlock",
    "game_language": "enUS",
    "ui_language": "en",
    "include_stat_filters": "true",
    "variable_stats_only": "true",
    "stat_tolerance_mode": "exact",
    "stat_tolerance": "10",
    "stat_tolerance_percent": "10",
    "stat_tolerance_fixed": "2",
    "price_check_target": "price-check",
    "stale_listing_hours": "24",
    "current_character": "Main",
    "current_tab": "Personal",
    "current_mule": "Main / Personal",
    "auto_detect_stash_tab": "true",
    "auto_route_shared_tabs": "true",
    "auto_stack_consumables": "true",
    "auto_open_traderie": "false",
    "auto_copy_note": "true",
    "watch_folder": str(Path.home() / "Documents" / "Diablo II" / "Screenshots"),
}


def ensure_data_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
