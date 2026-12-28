"""Main entry point for D2R Trade Helper (local web dashboard + safe Windows hotkeys)."""

from __future__ import annotations

import argparse
import threading
import time
import webbrowser

import uvicorn

from .config import DEFAULT_HOST, DEFAULT_PORT
from .hotkeys import HotkeyListener
from .ocr_engine import get_ocr_engine
from .server import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Local OCR & Trade Helper for Diablo II: Resurrected")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true", help="Do not open dashboard automatically")
    parser.add_argument("--no-hotkeys", action="store_true", help="Disable Windows global hotkeys")
    args = parser.parse_args()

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
