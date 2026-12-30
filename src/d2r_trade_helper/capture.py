"""Passive screen, clipboard, and folder image capture pipeline for D2R tooltips."""

from __future__ import annotations

import ctypes
import uuid
import webbrowser
from pathlib import Path
from typing import Any

import pyperclip
from PIL import Image, ImageGrab

from . import db
from .config import CAPTURES_DIR, DB_PATH, ensure_data_dirs
from .ocr_engine import run_ocr_on_image
from .parser import parse_tooltip_lines, slugify_traderie_name
from .skins import detect_charm_skin
from .ui_detector import detect_d2r_storage_location

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", ctypes.c_ulong),
    ]


def _ensure_dpi_aware() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def get_cursor_and_monitor() -> tuple[tuple[int, int] | None, tuple[int, int, int, int] | None]:
    """Return cursor (x, y) relative to its active monitor and monitor bbox (l, t, r, b)."""
    _ensure_dpi_aware()
    try:
        user32 = ctypes.windll.user32
        pt = _POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return None, None
        # MONITOR_DEFAULTTONEAREST = 2
        hmon = user32.MonitorFromPoint(pt, 2)
        if hmon:
            info = _MONITORINFO()
            info.cbSize = ctypes.sizeof(_MONITORINFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                r = info.rcMonitor
                mon_bbox = (int(r.left), int(r.top), int(r.right), int(r.bottom))
                local_cursor = (int(pt.x - r.left), int(pt.y - r.top))
                return local_cursor, mon_bbox
        vx = user32.GetSystemMetrics(76)
        vy = user32.GetSystemMetrics(77)
        return (int(pt.x - vx), int(pt.y - vy)), None
    except Exception:
        return None, None


def get_cursor_position() -> tuple[int, int] | None:
    """Return Windows desktop cursor (x, y) adjusted for multi-monitor virtual screen."""
    cursor, _ = get_cursor_and_monitor()
    return cursor


def play_feedback_beep(success: bool = True) -> None:
    """Subtle audible confirmation so hotkey scans give feedback while in-game."""
    try:
        import winsound

        if success:
            winsound.Beep(880, 75)
        else:
            winsound.Beep(320, 140)
    except Exception:
        pass


def scan_pil_image(
    image: Image.Image,
    cursor_pos: tuple[int, int] | None = None,
    auto_crop: bool = True,
    mule_override: str | None = None,
    character_override: str | None = None,
    tab_override: str | None = None,
    source_file: str = "",
    trigger_side_effects: bool = True,
    db_path: Path = DB_PATH,
    captures_dir: Path = CAPTURES_DIR,
) -> dict[str, Any]:
    """Run local OCR + D2R parser on an image, save crop + DB entry, copy/open if configured."""
    ensure_data_dirs()
    captures_dir.mkdir(parents=True, exist_ok=True)

    cfg_pre = db.get_settings(db_path)
    game_locale = cfg_pre.get("game_language", "enUS")

    ocr_res = run_ocr_on_image(
        image,
        cursor_pos=cursor_pos,
        auto_crop=auto_crop,
        game_locale=game_locale,
    )
    raw_lines = [ln.text for ln in ocr_res.lines]
    parsed = parse_tooltip_lines(
        raw_lines,
        detected_rarity=ocr_res.detected_rarity,
        game_locale=game_locale,
    )

    # Auto-detect charm skin/variant from the hovered item icon in the original screenshot
    detected_variant = ""
    item_slug = slugify_traderie_name(parsed.traderie_search_term or parsed.name)
    skin_hit = detect_charm_skin(image, item_slug, cursor_pos=cursor_pos)
    if skin_hit:
        detected_variant = skin_hit[0]

    # Auto-detect active D2R panel & Stash tab from full-screen hotkey captures (pixel-only)
    detected_storage = None
    if (
        auto_crop
        and cursor_pos is not None
        and mule_override is None
        and character_override is None
        and tab_override is None
    ):
        if cfg_pre.get("auto_detect_stash_tab", "true").lower() == "true":
            detected_storage = detect_d2r_storage_location(
                image,
                cursor_pos=cursor_pos,
                game_locale=game_locale,
            )
            if detected_storage is not None:
                character_override = detected_storage.character_override
                tab_override = detected_storage.stash_tab

    img_name = f"{uuid.uuid4().hex[:12]}.png"
    img_file_path = captures_dir / img_name
    ocr_res.cropped_image.save(img_file_path, format="PNG", optimize=True)

    try:
        item = db.add_item(
            parsed=parsed,
            confidence=ocr_res.avg_confidence,
            image_filename=img_name,
            source_file=source_file,
            mule_override=mule_override,
            character_override=character_override,
            tab_override=tab_override,
            variant=detected_variant,
            db_path=db_path,
        )
    except Exception:
        try:
            img_file_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    if detected_storage is not None:
        item["detected_panel"] = detected_storage.panel
        item["detected_tab"] = detected_storage.stash_tab
    # If auto-stack incremented an existing stackable row that already owns an image, remove the redundant PNG
    if item.get("stacked") and item.get("image_filename") and item["image_filename"] != img_name:
        try:
            img_file_path.unlink(missing_ok=True)
        except OSError:
            pass

    if trigger_side_effects:
        cfg = db.get_settings(db_path)
        if cfg.get("auto_copy_note", "true").lower() == "true" and item.get("summary_note"):
            try:
                pyperclip.copy(item["summary_note"])
            except Exception:
                pass
        if cfg.get("auto_open_traderie", "false").lower() == "true" and item.get("traderie_url"):
            try:
                webbrowser.open(item["traderie_url"])
            except Exception:
                pass

    return item


def capture_around_cursor(
    mule_override: str | None = None,
    trigger_side_effects: bool = True,
    db_path: Path = DB_PATH,
    captures_dir: Path = CAPTURES_DIR,
) -> dict[str, Any]:
    """Capture the full active monitor containing the cursor using standard Windows GDI."""
    cursor, mon_bbox = get_cursor_and_monitor()
    if mon_bbox is not None:
        screenshot = ImageGrab.grab(bbox=mon_bbox, all_screens=True)
    else:
        screenshot = ImageGrab.grab(all_screens=True)
    try:
        ensure_data_dirs()
        screenshot.save(CAPTURES_DIR.parent / "last_hotkey_screen.png", format="PNG")
    except Exception:
        pass
    return scan_pil_image(
        screenshot,
        cursor_pos=cursor,
        auto_crop=True,
        mule_override=mule_override,
        trigger_side_effects=trigger_side_effects,
        db_path=db_path,
        captures_dir=captures_dir,
    )


def capture_from_clipboard(
    mule_override: str | None = None,
    character_override: str | None = None,
    tab_override: str | None = None,
    trigger_side_effects: bool = True,
    db_path: Path = DB_PATH,
    captures_dir: Path = CAPTURES_DIR,
) -> dict[str, Any]:
    """Scan an image (or copied image file) currently in the Windows clipboard."""
    clip = ImageGrab.grabclipboard()
    if isinstance(clip, Image.Image):
        return scan_pil_image(
            clip,
            auto_crop=True,
            mule_override=mule_override,
            character_override=character_override,
            tab_override=tab_override,
            trigger_side_effects=trigger_side_effects,
            db_path=db_path,
            captures_dir=captures_dir,
        )
    if isinstance(clip, list):
        for item_path in clip:
            p = Path(item_path)
            if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS:
                with Image.open(p) as im:
                    return scan_pil_image(
                        im.copy(),
                        auto_crop=True,
                        mule_override=mule_override,
                        character_override=character_override,
                        tab_override=tab_override,
                        source_file=str(p.resolve()),
                        trigger_side_effects=trigger_side_effects,
                        db_path=db_path,
                        captures_dir=captures_dir,
                    )
    raise ValueError("Clipboard does not contain an image. Take a snip (Win+Shift+S) first.")


def scan_folder(
    folder_path: str | Path,
    mule_override: str | None = None,
    character_override: str | None = None,
    tab_override: str | None = None,
    skip_existing: bool = True,
    db_path: Path = DB_PATH,
    captures_dir: Path = CAPTURES_DIR,
) -> dict[str, Any]:
    """Batch-scan screenshot images from a folder into the local inventory."""
    folder = Path(folder_path)
    if not folder.exists() or not folder.is_dir():
        raise FileNotFoundError(f"Folder not found: {folder}")

    scanned: list[dict[str, Any]] = []
    skipped = 0
    errors: list[str] = []

    files = sorted(
        (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS),
        key=lambda p: p.stat().st_mtime,
    )

    for img_file in files:
        resolved = str(img_file.resolve())
        if skip_existing and db.has_source_file(resolved, db_path=db_path):
            skipped += 1
            continue
        try:
            with Image.open(img_file) as im:
                item = scan_pil_image(
                    im.copy(),
                    auto_crop=True,
                    mule_override=mule_override,
                    character_override=character_override,
                    tab_override=tab_override,
                    source_file=resolved,
                    trigger_side_effects=False,
                    db_path=db_path,
                    captures_dir=captures_dir,
                )
                scanned.append(item)
        except Exception as exc:
            errors.append(f"{img_file.name}: {exc}")

    return {
        "scanned_count": len(scanned),
        "skipped_count": skipped,
        "error_count": len(errors),
        "errors": errors,
        "items": scanned,
    }
