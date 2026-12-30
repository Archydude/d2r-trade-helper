"""Pixel-only D2R in-game UI panel & Stash tab detector (100% screenshot-based, no memory reading)."""

from __future__ import annotations

from dataclasses import dataclass
import re

import cv2
import numpy as np
from PIL import Image

from .locales import get_ui_panel_markers, normalize_game_locale
from .ocr_engine import get_ocr_engine

PERSONAL_TABS = ("Personal", "Inventory", "Cube", "Mercenary")
SHARED_TABS = ("Shared 1", "Shared 2", "Shared 3", "Shared 4", "Shared 5", "Gems", "Materials", "Runes")

# Map common Exocet / RapidOCR digit lookalikes inside "PAGE N / 5"
_PAGER_DIGIT_MAP = str.maketrans({
    "I": "1",
    "i": "1",
    "l": "1",
    "|": "1",
    "!": "1",
    "Z": "2",
    "z": "2",
    "S": "5",
    "s": "5",
    "O": "0",
    "o": "0",
})

# Matches "PAGE 1 / 5", "PAGEI/5", "PACE1/S", "PAGE 1/ : 5", "PAGE 3/5", etc.
_PAGER_RE = re.compile(
    r"P[A4][GC][E3]\s*([1-5Iil|!Zz])\s*/\s*[:.\s]*([1-5Iil|!Ss])",
    re.IGNORECASE,
)

# 5 Reign-of-the-Warlock Stash top tab slots (normalized to the 16:9 UI canvas)
_ROTW_TAB_SLOTS: tuple[tuple[str, float, float], ...] = (
    ("Personal", 0.068, 0.128),
    ("Shared", 0.128, 0.188),
    ("Gems", 0.188, 0.242),
    ("Materials", 0.242, 0.296),
    ("Runes", 0.296, 0.350),
)

# 4 Legacy Lord of Destruction Stash top tab slots
_LOD_TAB_SLOTS: tuple[tuple[str, float, float], ...] = (
    ("Personal", 0.068, 0.138),
    ("Shared 1", 0.138, 0.208),
    ("Shared 2", 0.208, 0.278),
    ("Shared 3", 0.278, 0.348),
)


@dataclass(frozen=True)
class DetectedStorage:
    """Result of pixel-based D2R storage location detection from a full-screen capture."""

    character_override: str | None  # "Shared Stash" for Shared/Gems/Materials/Runes, else None (keep active char)
    stash_tab: str | None           # e.g. "Shared 1".."Shared 5", "Personal", "Inventory", "Cube", "Mercenary"
    panel: str = ""                 # Diagnostic label ("shared_pager", "inventory", "cube", "mercenary", "stash_tab", "stash_personal")
    detail: str = ""                # Raw OCR / signal note for debugging


def _ui_canvas(width: int, height: int) -> tuple[int, int, int]:
    """Compute D2R's centered 16:9 HUD canvas (ux0, uw, uh) for standard 16:9 and ultrawide screens."""
    uh = height
    if width >= int(round(height * 1.65)):
        uw = min(width, int(round(height * 16 / 9)))
        ux0 = (width - uw) // 2
    else:
        uw = width
        ux0 = 0
    return ux0, uw, uh


def _crop_norm(
    bgr: np.ndarray,
    ux0: int,
    uw: int,
    uh: int,
    rx1: float,
    ry1: float,
    rx2: float,
    ry2: float,
) -> np.ndarray:
    h, w = bgr.shape[:2]
    x1 = max(0, min(w - 1, ux0 + int(round(rx1 * uw))))
    y1 = max(0, min(h - 1, int(round(ry1 * uh))))
    x2 = max(x1 + 1, min(w, ux0 + int(round(rx2 * uw))))
    y2 = max(y1 + 1, min(h, int(round(ry2 * uh))))
    return bgr[y1:y2, x1:x2]


def _ocr_line_fast(crop: np.ndarray, uh: int, game_locale: str = "enUS") -> tuple[str, float]:
    """Run RapidOCR recognition-only (use_det=False, use_cls=False) on a single-line UI ROI (~15-50 ms)."""
    if crop.size == 0:
        return "", 0.0
    work = crop
    if uh < 900:
        scale = max(1.5, 1080.0 / max(1, uh))
        work = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    res, _ = get_ocr_engine(game_locale)(work, use_det=False, use_cls=False)
    if not res:
        return "", 0.0
    first = res[0]
    if isinstance(first, (list, tuple)) and len(first) >= 2:
        return str(first[0]).strip(), float(first[1])
    return "", 0.0


def _ocr_det_nocls(crop: np.ndarray, uh: int, game_locale: str = "enUS") -> list[tuple[str, float]]:
    """Run RapidOCR det+rec (without angle cls) on a multi-word ROI as a fallback."""
    if crop.size == 0:
        return []
    work = crop
    if uh < 900:
        scale = max(1.5, 1080.0 / max(1, uh))
        work = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    res, _ = get_ocr_engine(game_locale)(work, use_det=True, use_cls=False)
    if not res:
        return []
    ordered = sorted(res, key=lambda r: (min(p[1] for p in r[0]) // 18, min(p[0] for p in r[0])))
    return [(str(r[1]).strip(), float(r[2])) for r in ordered if str(r[1]).strip()]


def _parse_shared_pager_text(text: str, game_locale: str = "enUS") -> tuple[int, int] | None:
    """Extract (page, total) from D2R Shared Stash pager text ('PAGE 1 / 5', 'SEITE 1 / 5', '페이지 1 / 5', etc.)."""
    if not text:
        return None
    m = _PAGER_RE.search(text)
    if not m and normalize_game_locale(game_locale) != "enUS":
        markers = get_ui_panel_markers(game_locale)
        low = text.lower()
        if any(tok in low for tok in markers["page"]):
            m = re.search(r"([1-5Iil|!Zz])\s*/\s*[:.\s]*([1-5Iil|!Ss])", text)
    if not m:
        return None
    p_str = m.group(1).translate(_PAGER_DIGIT_MAP)
    t_str = m.group(2).translate(_PAGER_DIGIT_MAP)
    if not (p_str.isdigit() and t_str.isdigit()):
        return None
    page = int(p_str)
    total = int(t_str)
    if 1 <= page <= 5 and 2 <= total <= 5 and page <= total:
        return page, total
    return None


def _is_gold_number(txt: str, conf: float) -> bool:
    """Return True if an OCR line is a D2R gold counter integer (e.g. '74668' or '819578')."""
    clean = re.sub(r"[,\s.]", "", txt or "")
    return clean.isdigit() and 1 <= len(clean) <= 7 and conf >= 0.65


def _detect_unobstructed_active_tab(
    bgr: np.ndarray,
    ux0: int,
    uw: int,
    uh: int,
    slots: tuple[tuple[str, float, float], ...],
) -> str | None:
    """Detect the active top stash tab via top-bevel brightness when all tab slots are unobstructed."""
    scores: list[tuple[str, float, float]] = []
    for label, rx1, rx2 in slots:
        crop = _crop_norm(bgr, ux0, uw, uh, rx1, 0.166, rx2, 0.200)
        if crop.size == 0:
            return None
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        v = hsv[:, :, 2]
        # A pitch-black D2R tooltip covering a tab drives dark<25 > 0.62 — bail so we never guess
        dark_ratio = float(np.mean(v < 25))
        if dark_ratio >= 0.62:
            return None
        top_rows = max(2, int(round(crop.shape[0] * 0.25)))
        top_v = float(np.mean(v[:top_rows, :]))
        p90_v = float(np.percentile(v, 90))
        score = top_v * 0.65 + p90_v * 0.35
        scores.append((label, score, top_v))

    if len(scores) < 2:
        return None
    scores.sort(key=lambda item: item[1], reverse=True)
    best_label, best_score, best_top = scores[0]
    second_score = scores[1][1]
    # Require a clear visual highlight margin over the runner-up tab
    if best_top >= 52.0 and (best_score - second_score) >= 14.0:
        return best_label
    return None


def detect_d2r_storage_location(
    image: Image.Image,
    cursor_pos: tuple[int, int] | None = None,
    game_locale: str = "enUS",
) -> DetectedStorage | None:
    """Detect active D2R panel and Stash tab from a full-screen capture + cursor position.

    Works on 16:9 (1080p / 1440p / 4K) and ultrawide (21:9) screens using only screenshot pixels:
    - Right half (`INVENTORY` open): keeps active character, sets tab to `Inventory`.
    - Left half:
      * Shared Stash pager (`PAGE 1 / 5`..`PAGE 5 / 5`): routes to `Shared Stash / Shared N`
        even if the hovered item tooltip covers the top tab row.
      * Horadric Cube (`HORADRIC CUBE` / `CUBE`): keeps active character, sets tab to `Cube`.
      * Mercenary (`MERCENARY`): keeps active character, sets tab to `Mercenary`.
      * Stash without pager: detects `Gems` / `Materials` / `Runes` / `Personal` (or LoD `Shared 1-3`).
    - Small snips (<960x540), missing `cursor_pos`, or world-ground hovers return `None`.
    """
    if cursor_pos is None:
        return None
    w, h = image.size
    if w < 960 or h < 540:
        return None

    cx, cy = int(cursor_pos[0]), int(cursor_pos[1])
    if cx < 0 or cy < 0 or cx >= w or cy >= h:
        return None

    ux0, uw, uh = _ui_canvas(w, h)
    # Ignore clicks outside the central 16:9 HUD canvas or inside the bottom HUD skill bar
    if cx < ux0 or cx > ux0 + uw or cy > int(round(0.84 * uh)):
        return None

    loc = normalize_game_locale(game_locale)
    markers = get_ui_panel_markers(loc)
    bgr = cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2BGR)
    mid_x = ux0 + uw * 0.50

    # --- RIGHT HALF: Character Inventory / Equipped Gear ---
    if cx >= mid_x:
        inv_crop = _crop_norm(bgr, ux0, uw, uh, 0.735, 0.124, 0.842, 0.160)
        inv_txt, inv_conf = _ocr_line_fast(inv_crop, uh, loc)
        inv_up = inv_txt.upper()
        inv_low = inv_txt.lower()
        if inv_conf >= 0.45 and (
            "INVENT" in inv_up
            or "VENTORY" in inv_up
            or "NVENTOR" in inv_up
            or any(tok in inv_low for tok in markers["inventory"])
        ):
            return DetectedStorage(
                character_override=None,
                stash_tab="Inventory",
                panel="inventory",
                detail=inv_up,
            )

        # Fallback when a tall hovered tooltip covers the INVENTORY header: check right Gold counter
        gold_crop = _crop_norm(bgr, ux0, uw, uh, 0.742, 0.714, 0.832, 0.748)
        gold_txt, gold_conf = _ocr_line_fast(gold_crop, uh, loc)
        if _is_gold_number(gold_txt, gold_conf):
            return DetectedStorage(
                character_override=None,
                stash_tab="Inventory",
                panel="inventory_gold",
                detail=gold_txt,
            )
        return None

    # --- LEFT HALF: Shared Stash / Personal Stash / Cube / Mercenary ---
    # 1. Check bottom-center Shared Stash pager ("PAGE 1 / 5" .. "PAGE 5 / 5") FIRST (~30-50 ms) —
    #    this stays unobstructed even when a hovered item tooltip covers the top tab strip!
    pager_tight = _crop_norm(bgr, ux0, uw, uh, 0.182, 0.662, 0.244, 0.694)
    pager_txt, _ = _ocr_line_fast(pager_tight, uh, loc)
    parsed_pager = _parse_shared_pager_text(pager_txt, loc)
    if parsed_pager is None:
        pager_wide = _crop_norm(bgr, ux0, uw, uh, 0.168, 0.656, 0.258, 0.698)
        pager_txt2, _ = _ocr_line_fast(pager_wide, uh, loc)
        parsed_pager = _parse_shared_pager_text(pager_txt2, loc)
        if parsed_pager:
            pager_txt = pager_txt2

    if parsed_pager is not None:
        page_num, _ = parsed_pager
        return DetectedStorage(
            character_override="Shared Stash",
            stash_tab=f"Shared {page_num}",
            panel="shared_pager",
            detail=pager_txt,
        )

    # 2. Check left panel centered header for Horadric Cube, Mercenary, or Stash (~20 ms)
    left_hdr_crop = _crop_norm(bgr, ux0, uw, uh, 0.130, 0.124, 0.295, 0.160)
    left_hdr_txt, left_hdr_conf = _ocr_line_fast(left_hdr_crop, uh, loc)
    left_hdr_up = left_hdr_txt.upper() if left_hdr_conf >= 0.40 else ""
    left_hdr_low = left_hdr_txt.lower() if left_hdr_conf >= 0.40 else ""

    if "HORADRIC" in left_hdr_up or "CUBE" in left_hdr_up or any(tok in left_hdr_low for tok in markers["cube"]):
        return DetectedStorage(
            character_override=None,
            stash_tab="Cube",
            panel="cube",
            detail=left_hdr_up,
        )
    if "MERCENARY" in left_hdr_up or "MERCEN" in left_hdr_up or any(tok in left_hdr_low for tok in markers["merc"]):
        return DetectedStorage(
            character_override=None,
            stash_tab="Mercenary",
            panel="mercenary",
            detail=left_hdr_up,
        )

    # 3. Verify Stash panel is actually open (header, "REMOVE ONLY", or left Stash gold counter)
    rm_crop = _crop_norm(bgr, ux0, uw, uh, 0.246, 0.128, 0.318, 0.154)
    rm_txt, rm_conf = _ocr_line_fast(rm_crop, uh, loc)
    rm_up = rm_txt.upper() if rm_conf >= 0.40 else ""
    has_remove_only = "REMOVE" in rm_up or "ONLY" in rm_up

    has_stash_hdr = ("STASH" in left_hdr_up) or has_remove_only
    left_gold_txt = ""
    has_left_gold = False
    if not has_stash_hdr:
        left_gold_crop = _crop_norm(bgr, ux0, uw, uh, 0.164, 0.716, 0.248, 0.750)
        left_gold_txt, left_gold_conf = _ocr_line_fast(left_gold_crop, uh, loc)
        has_left_gold = _is_gold_number(left_gold_txt, left_gold_conf)

    # Also check rightmost Runes tab label (~15 ms) — stays visible even when a tooltip covers Personal/Shared
    runes_tab_crop = _crop_norm(bgr, ux0, uw, uh, 0.292, 0.168, 0.348, 0.196)
    runes_tab_txt, runes_tab_conf = _ocr_line_fast(runes_tab_crop, uh, loc)
    runes_tab_up = runes_tab_txt.upper() if runes_tab_conf >= 0.45 else ""
    has_rotw_runes_tab = "RUNE" in runes_tab_up

    if not (has_stash_hdr or has_left_gold or has_rotw_runes_tab):
        return None

    # Stash IS open and there is NO "PAGE N / 5" pager at the bottom.
    # Determine whether this is RotW (5 tabs) or legacy LoD (4 tabs) when unobstructed.
    is_rotw_layout = has_rotw_runes_tab or has_remove_only
    if not is_rotw_layout:
        mat_crop = _crop_norm(bgr, ux0, uw, uh, 0.240, 0.168, 0.296, 0.196)
        mat_txt, mat_conf = _ocr_line_fast(mat_crop, uh, loc)
        if mat_conf >= 0.45 and any(tok in mat_txt.upper() for tok in ("MATER", "RIAL", "GEM")):
            is_rotw_layout = True

    if is_rotw_layout:
        active_tab = _detect_unobstructed_active_tab(bgr, ux0, uw, uh, _ROTW_TAB_SLOTS)
        if active_tab in {"Gems", "Materials", "Runes"}:
            return DetectedStorage(
                character_override="Shared Stash",
                stash_tab=active_tab,
                panel="stash_tab",
                detail=f"RotW active tab={active_tab}",
            )
        if active_tab == "Shared":
            return DetectedStorage(
                character_override="Shared Stash",
                stash_tab="Shared 1",
                panel="stash_tab",
                detail="RotW active tab=Shared (pager fallback)",
            )
        return DetectedStorage(
            character_override=None,
            stash_tab="Personal",
            panel="stash_personal",
            detail=left_hdr_up or rm_up or left_gold_txt or runes_tab_up,
        )

    # Legacy LoD 4-tab layout (Personal | Shared 1 | Shared 2 | Shared 3)
    lod_active = _detect_unobstructed_active_tab(bgr, ux0, uw, uh, _LOD_TAB_SLOTS)
    if lod_active and lod_active.startswith("Shared "):
        return DetectedStorage(
            character_override="Shared Stash",
            stash_tab=lod_active,
            panel="lod_stash_tab",
            detail=f"LoD active tab={lod_active}",
        )
    return DetectedStorage(
        character_override=None,
        stash_tab="Personal",
        panel="stash_personal",
        detail=left_hdr_up or left_gold_txt,
    )
