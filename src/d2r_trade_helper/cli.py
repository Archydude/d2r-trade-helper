"""Main entry point for D2R Trade Helper (local web dashboard + safe Windows hotkeys)."""

from __future__ import annotations

import argparse
import threading
import time
import webbrowser

import uvicorn

from . import __version__
from .config import DEFAULT_HOST, DEFAULT_PORT
from .hotkeys import HotkeyListener
from .ocr_engine import get_ocr_engine
from .server import create_app
from .updater import apply_update, check_for_updates


def main() -> None:
    parser = argparse.ArgumentParser(description="Local OCR & Trade Helper for Diablo II: Resurrected")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true", help="Do not open dashboard automatically")
    parser.add_argument("--no-hotkeys", action="store_true", help="Disable Windows global hotkeys")
    parser.add_argument("--check-update", action="store_true", help="Check GitHub for a newer version and exit")
    parser.add_argument("--update", action="store_true", help="Download and install the latest GitHub update")
    parser.add_argument("--version", action="version", version=f"d2r-trade-helper {__version__}")
    args = parser.parse_args()

    if args.check_update:
        info = check_for_updates(force=True)
        print(info["message"])
        if info.get("update_available") and info.get("release_url"):
            print(f"Release page: {info['release_url']}")
        return

    if args.update:
        res = apply_update()
        print(res["message"])
        return

    print("Warming up local offline OCR engine (RapidOCR)...")
    get_ocr_engine()

    app = create_app()
    hotkeys: HotkeyListener | None = None
    if not args.no_hotkeys:
        hotkeys = HotkeyListener()
        hotkeys.start()

    url = f"http://{args.host}:{args.port}"
    print(f"D2R Trade Helper dashboard running at: {url}")

    if not args.no_browser:
        def _open_later() -> None:
            time.sleep(1.0)
            webbrowser.open(url)
        threading.Thread(target=_open_later, daemon=True).start()

    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    finally:
        if hotkeys:
            hotkeys.stop()


if __name__ == "__main__":
    main()
