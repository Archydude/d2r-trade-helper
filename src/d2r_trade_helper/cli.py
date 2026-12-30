"""Main entry point for D2R Trade Helper (local web dashboard + safe Windows hotkeys)."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import time
import webbrowser

import uvicorn

from . import __version__
from .config import DEFAULT_HOST, DEFAULT_PORT, PROJECT_ROOT
from .hotkeys import HotkeyListener
from .ocr_engine import get_ocr_engine
from .server import RESTART_EXIT_CODE, create_app
from .updater import apply_update, check_for_updates


def _run_supervisor(args: argparse.Namespace) -> None:
    """Keep a lightweight parent supervisor alive so in-app restarts work reliably on Windows."""
    worker_cmd = [
        sys.executable,
        "-m",
        "d2r_trade_helper.cli",
        "--worker",
        "--host",
        str(args.host),
        "--port",
        str(args.port),
    ]
    if args.no_hotkeys:
        worker_cmd.append("--no-hotkeys")

    first_launch = True
    while True:
        cmd = list(worker_cmd)
        if args.no_browser or not first_launch:
            cmd.append("--no-browser")
        first_launch = False

        proc = subprocess.Popen(cmd, cwd=str(PROJECT_ROOT))
        try:
            rc = proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
            return

        if rc == RESTART_EXIT_CODE:
            print("Restarting D2R Trade Helper into updated version...")
            time.sleep(0.5)
            continue
        if rc == 0:
            print("D2R Trade Helper stopped cleanly.")
        return


def main() -> None:
    parser = argparse.ArgumentParser(description="Local OCR & Trade Helper for Diablo II: Resurrected")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true", help="Do not open dashboard automatically")
    parser.add_argument("--no-hotkeys", action="store_true", help="Disable Windows global hotkeys")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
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

    if not args.worker:
        _run_supervisor(args)
        return

    os.environ["D2R_SUPERVISED_WORKER"] = "1"
    print(f"Warming up local offline OCR engine (v{__version__})...")
    get_ocr_engine()

    hotkeys: HotkeyListener | None = None
    uv_server: uvicorn.Server | None = None

    def _trigger_shutdown() -> None:
        if hotkeys:
            try:
                hotkeys.stop()
            except Exception:
                pass
        if uv_server is not None:
            uv_server.should_exit = True

    app = create_app(on_shutdown=_trigger_shutdown)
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

    uv_server = uvicorn.Server(uvicorn.Config(app, host=args.host, port=args.port, log_level="warning"))
    try:
        uv_server.run()
    finally:
        if hotkeys:
            hotkeys.stop()


if __name__ == "__main__":
    main()
