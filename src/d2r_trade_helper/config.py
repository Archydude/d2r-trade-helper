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

DEFAULT_SETTINGS: dict[str, str] = {
    "platform": "PC",
    "mode": "Softcore",
    "ladder": "Ladder",
    "game_version": "reign of the warlock",
    "include_stat_filters": "true",
    "use_stat_max": "true",
    "stat_tolerance_mode": "percent",
    "stat_tolerance": "10",
    "current_mule": "Main / Tab 1",
    "battletag": "",
    "region": "EU",
    "game_name": "d2trade1",
    "game_pass": "123",
    "trade_chat_template": "Game: {game_name} // {game_pass} | Region: {region} | BTag: {battletag}",
    "auto_open_traderie": "false",
    "auto_copy_note": "true",
    "watch_folder": str(Path.home() / "Documents" / "Diablo II" / "Screenshots"),
}


def ensure_data_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
