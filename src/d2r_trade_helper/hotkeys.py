"""Safe Windows OS-level global hotkeys using Win32 RegisterHotKey (no keyboard hooks)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import threading
import traceback
from typing import Callable

import pyperclip

from . import capture, db

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

HOTKEY_SCAN_CURSOR = 1
HOTKEY_SCAN_CLIPBOARD = 2
HOTKEY_COPY_TRADE_CHAT = 3

VK_S = 0x53
VK_V = 0x56
VK_T = 0x54


class HotkeyListener:
    """Runs a dedicated Win32 message loop for OS-registered hotkeys."""

    def __init__(self, on_log: Callable[[str], None] | None = None) -> None:
        self._log = on_log or print
        self._thread: threading.Thread | None = None
        self._win_thread_id: int | None = None
        self._ready = threading.Event()
        self._registered_ids: list[int] = []

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="d2r-hotkeys", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)

    def stop(self) -> None:
        if self._win_thread_id is not None:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._win_thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _handle_hotkey(self, hk_id: int) -> None:
        try:
            if hk_id == HOTKEY_SCAN_CURSOR:
                item = capture.capture_around_cursor(trigger_side_effects=True)
                capture.play_feedback_beep(True)
                self._log(
                    f"[Ctrl+Alt+S] Scanned: {item['name']} ({item['rarity']}) "
                    f"| Search: {item['traderie_search_term']}"
                )
            elif hk_id == HOTKEY_SCAN_CLIPBOARD:
                item = capture.capture_from_clipboard(trigger_side_effects=True)
                capture.play_feedback_beep(True)
                self._log(
                    f"[Ctrl+Alt+V] Scanned clipboard: {item['name']} ({item['rarity']}) "
                    f"| Search: {item['traderie_search_term']}"
                )
            elif hk_id == HOTKEY_COPY_TRADE_CHAT:
                msg = db.format_trade_chat_message()
                pyperclip.copy(msg)
                capture.play_feedback_beep(True)
                self._log(f"[Ctrl+Alt+T] Copied trade chat: {msg}")
        except Exception as exc:
            capture.play_feedback_beep(False)
            self._log(f"[Hotkey error] {exc}")
            traceback.print_exc()

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._win_thread_id = kernel32.GetCurrentThreadId()

        mods = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT
        bindings = [
            (HOTKEY_SCAN_CURSOR, mods, VK_S, "Ctrl+Alt+S (Scan near cursor)"),
            (HOTKEY_SCAN_CLIPBOARD, mods, VK_V, "Ctrl+Alt+V (Scan clipboard)"),
            (HOTKEY_COPY_TRADE_CHAT, mods, VK_T, "Ctrl+Alt+T (Copy trade chat)"),
        ]

        for hk_id, mod, vk, label in bindings:
            if user32.RegisterHotKey(None, hk_id, mod, vk):
                self._registered_ids.append(hk_id)
                self._log(f"Hotkey active: {label}")
            else:
                self._log(f"Warning: could not register {label} (already in use?)")

        self._ready.set()

        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    hk_id = int(msg.wParam)
                    # Run OCR off the Win32 message thread so hotkeys stay responsive
                    threading.Thread(
                        target=self._handle_hotkey,
                        args=(hk_id,),
                        daemon=True,
                    ).start()
        finally:
            for hk_id in self._registered_ids:
                user32.UnregisterHotKey(None, hk_id)
            self._registered_ids.clear()
