"""Local offline OCR engine and D2R tooltip detector/color classifier."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import threading
from typing import Sequence

import cv2
import numpy as np
from PIL import Image
from rapidocr_onnxruntime import RapidOCR

from .locales import ensure_ocr_model, get_model_key_for_locale, normalize_game_locale

_OCR_INSTANCE: RapidOCR | None = None
_OCR_INSTANCES: dict[str, RapidOCR] = {}
_OCR_LOCK = threading.Lock()
_TESSDATA_DIR = Path(__file__).resolve().parent / "data" / "tessdata"
_EXOCET_API = None
_EXOCET_CHECKED = False
_EXOCET_LOCK = threading.Lock()


def get_ocr_engine(game_locale: str = "enUS") -> RapidOCR:
    """Return a cached RapidOCR engine for the given D2R game locale (downloads ONNX rec model on demand)."""
    global _OCR_INSTANCE
    loc = normalize_game_locale(game_locale)
    model_key = get_model_key_for_locale(loc)

    if model_key in _OCR_INSTANCES:
        return _OCR_INSTANCES[model_key]

    with _OCR_LOCK:
        if model_key in _OCR_INSTANCES:
            return _OCR_INSTANCES[model_key]

        model_path: Path | None = None
        if model_key not in {"english", "chinese_simp"}:
            try:
                model_path = ensure_ocr_model(loc)
            except Exception:
                model_path = None

        if model_path is not None and model_path.is_file():
            engine = RapidOCR(rec_model_path=str(model_path))
        else:
            if _OCR_INSTANCE is None:
                _OCR_INSTANCE = RapidOCR()
            engine = _OCR_INSTANCE

        _OCR_INSTANCES[model_key] = engine
        if model_key == "english":
            _OCR_INSTANCE = engine
        return engine


def get_exocet_api():
    """Return a cached tesserocr PyTessBaseAPI loaded with the D2R Exocet model (or None if unavailable)."""
    global _EXOCET_API, _EXOCET_CHECKED
    if _EXOCET_CHECKED:
        return _EXOCET_API
    with _EXOCET_LOCK:
        if _EXOCET_CHECKED:
            return _EXOCET_API
        _EXOCET_CHECKED = True
        traineddata = _TESSDATA_DIR / "d2r.traineddata"
        if not traineddata.is_file():
            return None
        try:
            import tesserocr

            _EXOCET_API = tesserocr.PyTessBaseAPI(
                path=str(_TESSDATA_DIR),
                lang="d2r",
                psm=tesserocr.PSM.SINGLE_LINE,
            )
        except Exception:
            _EXOCET_API = None
    return _EXOCET_API


@dataclass
class OcrLine:
    text: str
    confidence: float
    bbox: tuple[int, int, int, int]  # x1, y1, x2, y2 on cropped image


@dataclass
class OcrResult:
    lines: list[OcrLine]
    detected_rarity: str
    avg_confidence: float
    cropped_image: Image.Image


def _expand_tooltip_upward(
    gray: np.ndarray,
    thin_h: np.ndarray,
    thin_v: np.ndarray,
    x1: int,
    x2: int,
    y_start: int,
) -> int:
    """Walk upward from a detected horizontal line (e.g. footer divider) to find the true top of a tall tooltip."""
    if y_start <= 4 or x2 - x1 < 120:
        return y_start

    # Check if the strip immediately above y_start is genuinely pitch-black D2R tooltip interior
    probe_top = max(0, y_start - 24)
    probe = gray[probe_top : max(probe_top + 1, y_start - 2), x1 + 6 : x2 - 6]
    if probe.size == 0 or float(np.median(probe)) > 32 or float(np.mean(probe < 42)) < 0.65:
        return y_start

    best_top = y_start
    misses = 0
    for y in range(y_start - 2, -1, -1):
        row_gray = gray[y, x1 + 6 : x2 - 6]
        row_hborder = thin_h[y, x1 : x2]
        if row_gray.size == 0:
            break

        border_cov = float(np.mean(row_hborder > 0))
        dark_cov = float(np.mean(row_gray < 42))

        lx1 = max(0, x1 - 2)
        lx2 = min(thin_v.shape[1], x1 + 3)
        rx1 = max(0, x2 - 3)
        rx2 = min(thin_v.shape[1], x2 + 2)
        has_sides = bool(thin_v[y, lx1:lx2].any()) and bool(thin_v[y, rx1:rx2].any())

        # Hit the true top 1px horizontal border line (only stop if above it is NOT dark tooltip interior)
        if border_cov >= 0.55 and y < y_start - 25:
            above_top = max(0, y - 12)
            above_patch = gray[above_top:y, x1 + 6 : x2 - 6]
            above_dark = float(np.mean(above_patch < 42)) if above_patch.size else 0.0
            best_top = y
            if above_dark < 0.55:
                break
            misses = 0
            continue

        if dark_cov >= 0.50 or (dark_cov >= 0.35 and has_sides):
            best_top = y
            misses = 0
        else:
            misses += 1
            if misses >= 4:
                break

    return best_top


def _expand_tooltip_downward(
    gray: np.ndarray,
    thin_h: np.ndarray,
    thin_v: np.ndarray,
    x1: int,
    x2: int,
    y_start: int,
) -> int:
    """Walk downward from a detected horizontal line when dark tooltip interior continues below it."""
    h = gray.shape[0]
    if y_start >= h - 6 or x2 - x1 < 120:
        return y_start

    # Check if the strip immediately below y_start is still genuinely pitch-black D2R tooltip interior
    probe_bot = min(h, y_start + 26)
    probe = gray[min(h - 1, y_start + 3) : max(min(h, y_start + 4), probe_bot), x1 + 6 : x2 - 6]
    if probe.size == 0 or float(np.median(probe)) > 22 or float(np.mean(probe < 32)) < 0.72:
        return y_start

    best_bot = y_start
    misses = 0
    for y in range(y_start + 2, h):
        row_gray = gray[y, x1 + 6 : x2 - 6]
        row_hborder = thin_h[y, x1 : x2]
        if row_gray.size == 0:
            break

        border_cov = float(np.mean(row_hborder > 0))
        dark_cov = float(np.mean(row_gray < 34))
        med_row = float(np.median(row_gray))

        # Stop if we hit a genuine bottom 1px border whose exterior below is NOT dark tooltip interior
        if border_cov >= 0.55 and y > y_start + 25:
            below_bot = min(h, y + 14)
            below_patch = gray[min(h - 1, y + 2) : below_bot, x1 + 6 : x2 - 6]
            below_dark = float(np.mean(below_patch < 34)) if below_patch.size else 0.0
            best_bot = y
            if below_dark < 0.58:
                break
            misses = 0
            continue

        if dark_cov >= 0.65 and med_row <= 24:
            best_bot = y
            misses = 0
        else:
            misses += 1
            if misses >= 6:
                break

    return best_bot


def _expand_tooltip_horizontally(
    gray: np.ndarray,
    max_rgb: np.ndarray,
    thin_v: np.ndarray,
    x1: int,
    x2: int,
    y1: int,
    y2: int,
) -> tuple[int, int]:
    """Expand/refine a tooltip left & right using strict pitch-black tooltip darkness (rejects night grass)."""
    h, w = gray.shape[:2]
    vy1 = min(h - 1, y1 + 8)
    vy2 = max(vy1 + 1, y2 - 8)
    if vy2 - vy1 < 28:
        return x1, x2

    def _is_outer_vborder(col_x: int, direction: int) -> bool:
        lx = max(0, col_x - 2)
        rx = min(w, col_x + 3)
        v_cov = float(np.mean(thin_v[vy1:vy2, lx:rx].max(axis=1) > 0))
        if v_cov < 0.50:
            return False
        if direction > 0:
            ox1, ox2 = min(w, col_x + 3), min(w, col_x + 19)
        else:
            ox1, ox2 = max(0, col_x - 19), max(0, col_x - 3)
        if ox2 <= ox1:
            return True
        out_patch = gray[vy1:vy2, ox1:ox2]
        return float(np.mean(out_patch < 32)) < 0.62

    def _col_is_tooltip(col_x: int) -> bool:
        col_gray = gray[vy1:vy2, col_x]
        dark28 = float(np.mean(col_gray < 28))
        med = float(np.median(col_gray))
        has_text = float(np.mean(max_rgb[vy1:vy2, col_x] >= 120)) >= 0.015
        return (dark28 >= 0.72 and med <= 20) or (dark28 >= 0.55 and med <= 24 and has_text)

    # Expand right if x2 is not already a clean outer right border
    best_x2 = x2
    if not _is_outer_vborder(x2, +1):
        misses = 0
        limit_r = min(w - 1, x2 + 950)
        for x in range(x2 + 1, limit_r + 1):
            if x > x2 + 12 and _is_outer_vborder(x, +1):
                best_x2 = x
                break
            if _col_is_tooltip(x):
                best_x2 = x
                misses = 0
            else:
                misses += 1
                if misses >= 8:
                    break

    # Expand left if x1 is not already a clean outer left border
    best_x1 = x1
    if not _is_outer_vborder(x1, -1):
        misses = 0
        limit_l = max(0, x1 - 950)
        for x in range(x1 - 1, limit_l - 1, -1):
            if x < x1 - 12 and _is_outer_vborder(x, -1):
                best_x1 = x
                break
            if _col_is_tooltip(x):
                best_x1 = x
                misses = 0
            else:
                misses += 1
                if misses >= 8:
                    break

    return best_x1, best_x2


def _find_floating_d2r_tooltip(
    rgb: np.ndarray,
    cursor_pos: tuple[int, int] | None = None,
) -> tuple[int, int, int, int] | None:
    """Detect borderless floating D2R tooltips (such as equipped-slot tooltips) via pitch-black local density."""
    h, w = rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    max_rgb = rgb.max(axis=2)

    # D2R translucent tooltip backdrop has ~85-95% pixels with gray < 26 even over terrain/inventory
    dark26 = (gray < 26).astype(np.float32)
    local_dark = cv2.blur(dark26, (45, 25))
    interior = (local_dark >= 0.78).astype(np.uint8) * 255
    interior = cv2.morphologyEx(interior, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (35, 35)))
    cnts, _ = cv2.findContours(interior, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    best_score = -1.0
    best_box: tuple[int, int, int, int] | None = None

    for c in cnts:
        x, y, bw, bh = cv2.boundingRect(c)
        if bw < 170 or bh < 60 or bw > 1400 or bh > h:
            continue
        fill = cv2.contourArea(c) / max(1, bw * bh)
        if fill < 0.55:
            continue

        # Tighten all 4 sides to exact pitch-black rectangular tooltip bounds (strips stray night-sky lobes)
        sub_g = gray[y : y + bh, x : x + bw]
        sub_m = max_rgb[y : y + bh, x : x + bw]
        # Require rows/cols to be genuinely pitch-black tooltip (dark<28 >= 0.65)
        col_dark = np.mean(sub_g < 28, axis=0)
        good_cols = np.where(col_dark >= 0.65)[0]
        if good_cols.size < 160:
            continue
        cx1 = x + int(good_cols[0])
        cx2 = x + int(good_cols[-1]) + 1

        row_dark = np.mean(gray[y : y + bh, cx1:cx2] < 28, axis=1)
        good_rows = np.where(row_dark >= 0.65)[0]
        if good_rows.size < 55:
            continue
        cy1 = y + int(good_rows[0])
        cy2 = y + int(good_rows[-1]) + 1

        # Re-check trimmed width/height and verify bright centered D2R text exists inside
        tbw, tbh = cx2 - cx1, cy2 - cy1
        if tbw < 170 or tbh < 55 or tbw > 1350:
            continue
        patch_g = gray[cy1:cy2, cx1:cx2]
        patch_m = max_rgb[cy1:cy2, cx1:cx2]
        med_g = float(np.median(patch_g))
        d28 = float(np.mean(patch_g < 28))
        txt = float(np.mean(patch_m >= 120))
        if med_g > 18 or d28 < 0.72 or txt < 0.015:
            continue

        score = (d28 ** 6) * min(tbw * tbh, 700000) * (1.0 + min(txt, 0.25) * 6.0)
        if cursor_pos is not None:
            cx, cy = cursor_pos
            dx = max(0.0, max(cx1 - cx, cx - cx2))
            dy = max(0.0, max(cy1 - cy, cy - cy2))
            score /= 1.0 + float(np.hypot(dx, dy)) / 400.0

        if score > best_score:
            best_score = score
            # Add a small horizontal/vertical safety margin so wide stat lines (e.g. 'Magic Damage Reduced by 11')
            # never touch the exact crop boundary and lose their first/last character.
            best_box = (max(0, cx1 - 10), max(0, cy1 - 4), min(w, cx2 + 10), min(h, cy2 + 4))

    return best_box


def _find_framed_d2r_tooltip(
    rgb: np.ndarray,
    cursor_pos: tuple[int, int] | None = None,
) -> tuple[int, int, int, int] | None:
    """Detect real D2R item tooltips via 1px morphological top-hat border lines and pitch-black interior.

    Using vertical/horizontal 1px Top-Hat rejects grass, mud, walls, and solid UI panels while
    finding razor-sharp D2R tooltip frames of any height (up to full-screen height) and trimming
    1-line or 2-line action footers ('Ctrl + Left Click...' / 'Hold Shift to Compare').
    """
    h, w = rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    max_rgb = rgb.max(axis=2)

    # 1px thin bright horizontal lines (rejects solid blobs like grass/stone/HUD frames)
    tophat_h = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 5)))
    thin_h_raw = ((tophat_h >= 14) & (hsv[:, :, 1] < 75)).astype(np.uint8) * 255

    # 1px thin bright vertical lines (for upward expansion side-border verification)
    tophat_v = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 1)))
    thin_v = ((tophat_v >= 14) & (hsv[:, :, 1] < 75)).astype(np.uint8) * 255

    # Bridge only tiny 1-9px crossings along a genuine 1px horizontal line
    min_line_w = min(170, max(90, int(w * 0.35)))
    thin_h = cv2.morphologyEx(thin_h_raw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 1)))
    hlines = cv2.morphologyEx(thin_h, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (min_line_w, 1)))

    cnts, _ = cv2.findContours(hlines, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    segs = [cv2.boundingRect(c) for c in cnts]
    segs = [s for s in segs if s[3] <= 3 and s[2] >= min_line_w]
    segs.sort(key=lambda s: s[1])  # top to bottom

    # Group horizontal segments sharing nearly identical x-start and width
    groups: list[list[tuple[int, int, int, int]]] = []
    for s in segs:
        placed = False
        for g in groups:
            if abs(g[0][0] - s[0]) <= 12 and abs(g[0][2] - s[2]) <= 20:
                g.append(s)
                placed = True
                break
        if not placed:
            groups.append([s])

    best_score = -1.0
    best_box: tuple[int, int, int, int] | None = None

    for g in groups:
        x = min(s[0] for s in g)
        bw = max(s[2] for s in g)
        if bw < 170 or bw > min(1500, w):
            continue

        # Allow a crisp 1px standalone horizontal divider (e.g. when top/bottom overlap Inventory frame),
        # but require solid raw pixel continuity (>= 75%) so text lines never trigger single-line expansion.
        if len(g) == 1:
            if g[0][3] > 2:
                continue
            sx, sy, sbw, sh = g[0]
            raw_strip = thin_h_raw[sy : sy + sh, sx : min(w, sx + sbw)]
            if raw_strip.size == 0 or float(np.mean(raw_strip.max(axis=0) > 0)) < 0.75:
                continue

        y_top = g[0][1]
        y_bot = g[-1][1]

        # If the top border of a tooltip was broken, near y=0, or overlapped by Inventory UI, expand upward!
        expanded_top = _expand_tooltip_upward(gray, thin_h_raw, thin_v, x, min(w, x + bw), y_top)
        if (y_top - expanded_top) >= 24:
            y_lines = [expanded_top] + [s[1] for s in g]
        else:
            y_lines = [s[1] for s in g]

        if len(y_lines) < 2:
            continue

        full_top = y_lines[0]
        full_bot = y_lines[-1]

        # If pitch-black tooltip interior continues below full_bot (e.g. equipped borderless tooltip overlapping
        # an Inventory grid line), expand downward so the bottom half of the tooltip is never clipped!
        expanded_bot = _expand_tooltip_downward(gray, thin_h_raw, thin_v, x, min(w, x + bw), full_bot)
        expanded_down = (expanded_bot - full_bot) >= 20
        if expanded_down:
            full_bot = expanded_bot

        bh = full_bot - full_top
        if bh < 45 or bh > h:
            continue

        # Trim 1-line (~35-48px) OR 2-line/3-line (~58-140px) bottom action footer ONLY when genuine bottom border was found
        # AND the region below the divider has NO colored item stats (action footers are always neutral gray/white).
        crop_bot = full_bot
        if not expanded_down and len(y_lines) >= 3:
            last_gap = y_lines[-1] - y_lines[-2]
            upper_h = y_lines[-2] - full_top
            if 22 <= last_gap <= 140 and upper_h >= 24:
                footer_patch = rgb[y_lines[-2] + 2 : max(y_lines[-2] + 3, y_lines[-1] - 1), x + 4 : min(w, x + bw - 4)]
                if not _has_colored_stat_text(footer_patch):
                    crop_bot = y_lines[-2]

        body_h = crop_bot - full_top
        if body_h < 22:
            continue

        # Expand horizontally if a vertical Inventory/Stash frame pillar broke the 1px horizontal border mid-tooltip
        x_left, x_right = _expand_tooltip_horizontally(
            gray, max_rgb, thin_v, x, min(w - 1, x + bw), full_top, crop_bot
        )
        # Re-check upward & downward expansion across the full horizontal width (catches wide borderless tooltips)
        new_top = _expand_tooltip_upward(gray, thin_h_raw, thin_v, x_left, x_right, full_top)
        if full_top - new_top >= 20:
            full_top = new_top
        new_bot = _expand_tooltip_downward(gray, thin_h_raw, thin_v, x_left, x_right, crop_bot)
        if new_bot - crop_bot >= 20 and (expanded_down or crop_bot == full_bot):
            crop_bot = new_bot
            full_bot = max(full_bot, new_bot)
        body_h = crop_bot - full_top

        eff_bw = x_right - x_left
        if eff_bw < 170 or eff_bw > min(1600, w):
            continue

        patch_gray = gray[full_top + 2 : max(full_top + 3, crop_bot - 1), x_left + 4 : max(x_left + 5, x_right - 4)]
        patch_max = max_rgb[full_top + 2 : max(full_top + 3, crop_bot - 1), x_left + 4 : max(x_left + 5, x_right - 4)]
        if patch_gray.size == 0:
            continue

        med_gray = float(np.median(patch_gray))
        dark_ratio = float(np.mean(patch_gray < 42))
        text_ratio = float(np.mean(patch_max >= 120))
        # Real D2R tooltips have a pitch-black translucent interior (median <= 30, >= 65% pixels < 42)
        # AND bright colored/white text pixels (max RGB >= 120). Rejects dark green grass (~44) & empty boxes.
        if med_gray > 30 or dark_ratio < 0.65 or text_ratio < 0.012:
            continue

        # Strongly reward very high dark_ratio (clean tooltip ~0.88 vs cluttered Inventory window ~0.70)
        score = (dark_ratio ** 6) * min(eff_bw * body_h, 650000) * (1.0 + min(text_ratio, 0.25) * 6.0)
        if crop_bot < full_bot or (len(g) == 1 and (y_top - expanded_top) >= 80):
            score *= 1.8  # strong bonus for having D2R's signature action-footer divider line
        if cursor_pos is not None:
            cx, cy = cursor_pos
            dx = max(0.0, max(x_left - cx, cx - x_right))
            dy = max(0.0, max(full_top - cy, cy - full_bot))
            dist = float(np.hypot(dx, dy))
            score /= 1.0 + dist / 400.0

        if score > best_score:
            best_score = score
            best_box = (
                max(0, x_left + 2),
                max(0, full_top + 2),
                min(w, x_right - 2),
                min(h, crop_bot - 1),
            )

    return best_box


def _has_colored_stat_text(rgb_patch: np.ndarray) -> bool:
    """Return True if a tooltip patch contains colored D2R text (blue/gold/green/yellow/orange).

    D2R action footers ('Ctrl + Left Click...', 'Hold Shift to Compare') are pure neutral gray/white
    (HSV saturation < 45), whereas item titles and magic/unique stats have high saturation (>= 85).
    """
    if rgb_patch.size == 0:
        return False
    hsv = cv2.cvtColor(rgb_patch, cv2.COLOR_RGB2HSV)
    max_ch = rgb_patch.max(axis=2)
    colored = (max_ch >= 115) & (hsv[:, :, 1] >= 85)
    return int(np.sum(colored)) >= 25


def _trim_gray_action_footer(
    rgb: np.ndarray,
    box: tuple[int, int, int, int],
) -> tuple[int, int, int, int]:
    """Trim a genuine 1px-divided neutral-gray D2R action footer from the bottom of a tooltip box."""
    x1, y1, x2, y2 = box
    bh, bw = y2 - y1, x2 - x1
    if bw < 140 or bh < 60:
        return box

    sub = rgb[y1:y2, x1:x2]
    gray = cv2.cvtColor(sub, cv2.COLOR_RGB2GRAY)
    hsv = cv2.cvtColor(sub, cv2.COLOR_RGB2HSV)
    tophat_h = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 5)))
    thin_h = (tophat_h >= 14) & (hsv[:, :, 1] < 75)

    # Scan bottom 140px from top to bottom for a crisp full-width neutral divider line
    scan_start = max(24, bh - 140)
    scan_end = max(scan_start, bh - 20)
    for ry in range(scan_start, scan_end):
        cov = float(np.mean(thin_h[ry, 6 : max(7, bw - 6)]))
        if cov >= 0.72:
            below = sub[ry + 2 : max(ry + 3, bh - 2), 6 : max(7, bw - 6)]
            if not _has_colored_stat_text(below):
                return (x1, y1, x2, y1 + ry - 1)
    return box


def _is_already_cropped_tooltip(bgr: np.ndarray) -> bool:
    h, w = bgr.shape[:2]
    if w <= 950 and h <= 950:
        return True
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    dark_ratio = float(np.mean(gray < 40))
    return dark_ratio > 0.65 and w <= 1200


def detect_tooltip_crop(
    image: Image.Image,
    cursor_pos: tuple[int, int] | None = None,
) -> Image.Image:
    """Locate and crop a D2R item tooltip box from a full-screen or snipped screenshot."""
    rgb_img = image.convert("RGB")
    rgb = np.array(rgb_img)
    h, w = rgb.shape[:2]

    # 1. Run BOTH the 1px gray-framed detector AND the borderless floating pitch-black detector
    framed = _find_framed_d2r_tooltip(rgb, cursor_pos=cursor_pos)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    already_cropped = _is_already_cropped_tooltip(bgr)
    floating_raw = None if already_cropped else _find_floating_d2r_tooltip(rgb, cursor_pos=cursor_pos)
    floating = _trim_gray_action_footer(rgb, floating_raw) if floating_raw is not None else None

    if framed is not None and floating is not None:
        fx1, fy1, fx2, fy2 = framed
        lx1, ly1, lx2, ly2 = floating
        overlap_x = max(0, min(fx2, lx2) - max(fx1, lx1))
        min_w = max(1, min(fx2 - fx1, lx2 - lx1))
        if overlap_x >= 0.40 * min_w:
            # If framed locked onto a background Inventory grid line and sliced off the bottom or top
            # of a borderless equipped tooltip (e.g. Skin of the Vipermagi over Inventory grid),
            # floating captures the full pitch-black tooltip including all colored stat lines!
            below_extra = ly2 - fy2
            above_extra = fy1 - ly1
            if below_extra > 25:
                extra_below = rgb[min(h - 1, fy2) : min(h, ly2), lx1:lx2]
                below_txt = float(np.mean(extra_below.max(axis=2) >= 120)) if extra_below.size else 0.0
                if below_txt >= 0.010 and (below_extra > 135 or _has_colored_stat_text(extra_below)):
                    return rgb_img.crop(floating)
            if above_extra > 25:
                extra_above = rgb[max(0, ly1) : max(1, fy1), lx1:lx2]
                above_txt = float(np.mean(extra_above.max(axis=2) >= 120)) if extra_above.size else 0.0
                if above_txt >= 0.010:
                    return rgb_img.crop(floating)
        return rgb_img.crop(framed)

    if framed is not None:
        return rgb_img.crop(framed)

    if already_cropped:
        return rgb_img

    if floating is not None:
        return rgb_img.crop(floating)

    # 3. Fallback: dark-box contour detector for unframed tooltips (full vertical height!)
    roi_x1, roi_y1, roi_x2, roi_y2 = 0, 0, w, h
    if cursor_pos is not None:
        cx, cy = cursor_pos
        roi_x1 = max(0, cx - 720)
        roi_x2 = min(w, cx + 720)
        roi_y1 = 0
        roi_y2 = h

    roi = bgr[roi_y1:roi_y2, roi_x1:roi_x2]
    if roi.size == 0:
        return rgb_img

    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    dark_mask = (gray < 34).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (19, 13))
    closed = cv2.morphologyEx(dark_mask, cv2.MORPH_CLOSE, kernel)

    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    best_score = -1.0
    best_rect: tuple[int, int, int, int] | None = None

    for cnt in contours:
        x, y, bw, bh = cv2.boundingRect(cnt)
        if bw < 140 or bh < 55 or bw > 1400 or bh > h:
            continue
        area = bw * bh
        fill_ratio = cv2.contourArea(cnt) / max(area, 1)
        if fill_ratio < 0.65:
            continue

        patch_gray = gray[y : y + bh, x : x + bw]
        bright_ratio = float(np.mean(patch_gray > 95))
        dark_ratio = float(np.mean(patch_gray < 40))
        med_gray = float(np.median(patch_gray))
        if not (0.018 <= bright_ratio <= 0.50 and dark_ratio >= 0.60 and med_gray <= 28):
            continue

        score = area * (0.5 + bright_ratio * 4.0)
        if cursor_pos is not None:
            local_cx = cursor_pos[0] - roi_x1
            local_cy = cursor_pos[1] - roi_y1
            dist = float(np.hypot(x + bw / 2.0 - local_cx, y + bh / 2.0 - local_cy))
            score /= 1.0 + dist / 350.0

        if score > best_score:
            best_score = score
            best_rect = (x, y, bw, bh)

    if best_rect is not None:
        x, y, bw, bh = best_rect
        pad = 8
        gx1 = max(0, roi_x1 + x - pad)
        gy1 = max(0, roi_y1 + y - pad)
        gx2 = min(w, roi_x1 + x + bw + pad)
        gy2 = min(h, roi_y1 + y + bh + pad)
        return rgb_img.crop((gx1, gy1, gx2, gy2))

    if cursor_pos is not None:
        return rgb_img.crop((roi_x1, roi_y1, roi_x2, roi_y2))

    return rgb_img


def classify_title_rarity(rgb: np.ndarray, title_boxes: Sequence[tuple[int, int, int, int]]) -> str:
    """Infer D2R item rarity from the pixel color of the first tooltip title line."""
    if not title_boxes:
        return "Normal"

    h, w = rgb.shape[:2]
    x1, y1, x2, y2 = title_boxes[0]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    patch = rgb[y1:y2, x1:x2]
    if patch.size == 0:
        return "Normal"

    max_channel = patch.max(axis=2)
    text_pixels = patch[max_channel > 85]
    if len(text_pixels) < 8:
        return "Normal"

    brightness = text_pixels.max(axis=1)
    thresh = np.percentile(brightness, 50)
    core_pixels = text_pixels[brightness >= thresh]
    if len(core_pixels) == 0:
        core_pixels = text_pixels

    med_r, med_g, med_b = np.median(core_pixels, axis=0)
    hsv_pixel = cv2.cvtColor(
        np.uint8([[[int(med_b), int(med_g), int(med_r)]]]),
        cv2.COLOR_BGR2HSV,
    )[0, 0]
    hue, sat, val = int(hsv_pixel[0]), int(hsv_pixel[1]), int(hsv_pixel[2])

    if sat < 45:
        return "Socketed" if val < 180 else "Normal"

    if 38 <= hue <= 85 and med_g > med_r + 30 and med_g > med_b + 30:
        return "Set"

    if 95 <= hue <= 138 and med_b > med_r + 30:
        return "Magic"

    if 4 <= hue <= 24:
        if sat >= 165 and med_r >= 190 and med_b < 90:
            return "Crafted"
        if med_r > med_g > med_b and (med_r - med_b) >= 30:
            return "Unique"

    if 24 < hue <= 37:
        if sat >= 115 and med_r >= 195 and med_g >= 185:
            return "Rare"
        return "Unique"

    return "Normal"


def _merge_ocr_boxes(raw_results: list) -> list[OcrLine]:
    """Sort RapidOCR results top-to-bottom and merge fragments on the same text line."""
    if not raw_results:
        return []

    items = []
    for entry in raw_results:
        pts, text, score = entry
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x1, y1, x2, y2 = int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))
        clean = str(text).strip()
        if not clean:
            continue
        items.append((y1, y2, x1, x2, clean, float(score)))

    if not items:
        return []

    items.sort(key=lambda r: ((r[0] + r[1]) / 2.0, r[2]))

    grouped: list[list[tuple[int, int, int, int, str, float]]] = []
    for item in items:
        cy = (item[0] + item[1]) / 2.0
        item_h = max(1, item[1] - item[0])
        if not grouped:
            grouped.append([item])
            continue
        last_line = grouped[-1]
        ref_cy = sum((x[0] + x[1]) / 2.0 for x in last_line) / len(last_line)
        ref_h = max(1.0, sum(x[1] - x[0] for x in last_line) / len(last_line))
        if abs(cy - ref_cy) <= max(item_h, ref_h) * 0.55:
            last_line.append(item)
        else:
            grouped.append([item])

    lines: list[OcrLine] = []
    for row in grouped:
        row.sort(key=lambda r: r[2])
        merged_text = " ".join(r[4] for r in row)
        avg_conf = sum(r[5] for r in row) / len(row)
        bbox = (
            min(r[2] for r in row),
            min(r[0] for r in row),
            max(r[3] for r in row),
            max(r[1] for r in row),
        )
        lines.append(OcrLine(text=merged_text, confidence=avg_conf, bbox=bbox))
    return lines


def _prep_crop_for_exocet(rgb_crop: np.ndarray, scale: float = 2.5) -> Image.Image:
    """Build a crisp black-text-on-white crop for the D2R Exocet Tesseract model."""
    mc = rgb_crop.max(axis=2)
    up = cv2.resize(mc, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    peak = max(120.0, float(np.percentile(up, 99)))
    lo = max(45.0, peak * 0.28)
    hi = max(lo + 40.0, peak * 0.92)
    norm = np.clip((up.astype(np.float32) - lo) * (255.0 / (hi - lo)), 0, 255)
    inv = (255.0 - norm).astype(np.uint8)
    inv = cv2.copyMakeBorder(inv, 14, 14, 18, 18, cv2.BORDER_CONSTANT, value=255)
    return Image.fromarray(inv)


def _detect_line_boxes(
    rgb: np.ndarray,
    bgr_padded: np.ndarray,
    scale: float,
    pad: int,
    engine: RapidOCR,
) -> list[tuple[int, int, int, int]]:
    """Use RapidOCR's neural DBNet text detector to locate tight, ordered tooltip text lines."""
    h, w = rgb.shape[:2]
    dt_boxes, _ = engine.text_det(bgr_padded)
    if dt_boxes is None or len(dt_boxes) == 0:
        return []

    raw: list[tuple[int, int, int, int]] = []
    for pts in dt_boxes:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        ox1 = max(0, int((min(xs) - pad) / scale))
        oy1 = max(0, int((min(ys) - pad) / scale))
        ox2 = min(w, int((max(xs) - pad) / scale))
        oy2 = min(h, int((max(ys) - pad) / scale))
        if ox2 - ox1 < 4 or oy2 - oy1 < 4:
            continue
        # Reject dim background bleed-through (e.g. 'INVENTORY' behind translucent tooltip ~p95 50-75)
        patch = rgb[oy1:oy2, ox1:ox2]
        if patch.size > 0 and float(np.percentile(patch.max(axis=2), 95)) < 100.0:
            continue
        raw.append((oy1, oy2, ox1, ox2))

    if not raw:
        return []

    raw.sort(key=lambda r: ((r[0] + r[1]) / 2.0, r[2]))
    grouped: list[list[tuple[int, int, int, int]]] = []
    for box in raw:
        cy = (box[0] + box[1]) / 2.0
        bh = max(1, box[1] - box[0])
        if not grouped:
            grouped.append([box])
            continue
        last = grouped[-1]
        ref_cy = sum((x[0] + x[1]) / 2.0 for x in last) / len(last)
        ref_h = max(1.0, sum(x[1] - x[0] for x in last) / len(last))
        if abs(cy - ref_cy) <= max(bh, ref_h) * 0.55:
            last.append(box)
        else:
            grouped.append([box])

    merged: list[tuple[int, int, int, int]] = []
    for row in grouped:
        # Generous horizontal padding (+6px) preserves Exocet curved left 'J', '+' and '-'
        x1 = max(0, min(r[2] for r in row) - 6)
        y1 = max(0, min(r[0] for r in row) - 2)
        x2 = min(w, max(r[3] for r in row) + 6)
        y2 = min(h, max(r[1] for r in row) + 2)
        merged.append((x1, y1, x2, y2))
    return merged


def run_ocr_on_image(
    image: Image.Image,
    cursor_pos: tuple[int, int] | None = None,
    auto_crop: bool = True,
    game_locale: str = "enUS",
) -> OcrResult:
    """Detect D2R tooltip, run locale-appropriate offline OCR (Exocet + RapidOCR for EN, script ONNX for others), and classify rarity."""
    loc = normalize_game_locale(game_locale)
    cropped = detect_tooltip_crop(image, cursor_pos=cursor_pos) if auto_crop else image.convert("RGB")
    rgb = np.array(cropped)
    h, w = rgb.shape[:2]

    # Upscale small crops for crisp text detection + add dark margin
    scale = 2.0 if max(w, h) < 900 else 1.5
    pad = 24
    resized = cv2.resize(rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    padded = cv2.copyMakeBorder(
        resized, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(0, 0, 0)
    )
    bgr = cv2.cvtColor(padded, cv2.COLOR_RGB2BGR)

    engine = get_ocr_engine(loc)
    # English Exocet tesserocr is English-only; skip it for non-English locales so umlauts/Cyrillic/CJK stay intact
    exocet_api = get_exocet_api() if loc == "enUS" else None
    lines: list[OcrLine] = []

    if exocet_api is not None:
        line_boxes = _detect_line_boxes(rgb, bgr, scale, pad, engine)
        if line_boxes:
            with _EXOCET_LOCK:
                for line_idx, (ox1, oy1, ox2, oy2) in enumerate(line_boxes):
                    crop_rgb = rgb[oy1:oy2, ox1:ox2]
                    if crop_rgb.size == 0:
                        continue
                    exocet_api.SetImage(_prep_crop_for_exocet(crop_rgb))
                    txt = exocet_api.GetUTF8Text().strip().replace("\u2018", "'").replace("\u2019", "'")
                    conf = max(0.0, min(1.0, float(exocet_api.MeanTextConf()) / 100.0))

                    # Short quoted socketed-rune lines (e.g. "'Um'", "'Ist'", "'BerBer'") in the header area
                    # are tiny (~50-140px) and read much cleaner at 3.0x upscale with Exocet.
                    bw_line = ox2 - ox1
                    is_short_quoted = (
                        line_idx <= 3
                        and bw_line <= 260
                        and (txt.startswith(("'", '"', "`")) or txt.endswith(("'", '"', "`")))
                    )
                    if is_short_quoted and (not txt or conf < 0.88):
                        exocet_api.SetImage(_prep_crop_for_exocet(crop_rgb, scale=3.0))
                        txt3 = exocet_api.GetUTF8Text().strip().replace("\u2018", "'").replace("\u2019", "'")
                        conf3 = max(0.0, min(1.0, float(exocet_api.MeanTextConf()) / 100.0))
                        if txt3 and (conf3 >= conf or (not txt and txt3)):
                            txt, conf = txt3, conf3

                    # Dual-engine confidence handoff: Exocet d2r.traineddata scores 0.90-0.96 on real D2R
                    # Exocet lines (skipping RapidOCR rec completely for speed), whereas on tricky lines
                    # (Runeword formulas, clipped glyphs, or non-Exocet fonts) RapidOCR rec acts as verifier.
                    if not txt or conf < 0.88:
                        try:
                            rec_crop = cv2.cvtColor(
                                cv2.resize(crop_rgb, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC),
                                cv2.COLOR_RGB2BGR,
                            )
                            rec_res, _ = engine.text_rec([rec_crop])
                            if rec_res and rec_res[0]:
                                r_txt = str(rec_res[0][0]).strip().replace("\u2018", "'").replace("\u2019", "'")
                                r_conf = float(rec_res[0][1])
                                has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in r_txt)
                                exocet_letters = sum(ch.isalpha() for ch in txt)
                                rapid_letters = sum(ch.isalpha() for ch in r_txt)
                                # Never let RapidOCR overwrite a quoted Exocet rune reading (e.g. "'Um'")
                                # with non-D2R symbol garbage (e.g. "'C='").
                                has_garbage_sym = any(ch in r_txt for ch in "=~_^<>") and exocet_letters >= 2
                                exocet_is_quoted_alpha = (
                                    (txt.startswith("'") or txt.endswith("'")) and exocet_letters >= 2
                                )
                                rapid_weak_alpha = exocet_is_quoted_alpha and rapid_letters < 2
                                if (
                                    r_txt
                                    and not has_cjk
                                    and not has_garbage_sym
                                    and not rapid_weak_alpha
                                    and (not txt or r_conf > conf + 0.03)
                                ):
                                    txt, conf = r_txt, r_conf
                        except Exception:
                            pass

                    if txt:
                        lines.append(OcrLine(text=txt, confidence=conf, bbox=(ox1, oy1, ox2, oy2)))

    # Full RapidOCR fallback when Exocet model is unavailable or produced no lines
    if not lines:
        raw_results, _ = engine(bgr)
        scaled_lines = _merge_ocr_boxes(raw_results or [])
        for ln in scaled_lines:
            x1, y1, x2, y2 = ln.bbox
            ox1 = max(0, int((x1 - pad) / scale))
            oy1 = max(0, int((y1 - pad) / scale))
            ox2 = min(w, int((x2 - pad) / scale))
            oy2 = min(h, int((y2 - pad) / scale))
            patch = rgb[oy1:oy2, ox1:ox2]
            if patch.size > 0 and float(np.percentile(patch.max(axis=2), 95)) < 100.0:
                continue
            lines.append(OcrLine(text=ln.text, confidence=ln.confidence, bbox=(ox1, oy1, ox2, oy2)))

    # Skip vendor 'Sell Value: ...' line when determining the item title rarity color
    rarity_boxes = [
        ln.bbox for ln in lines[:3]
        if not ln.text.strip().lower().startswith("sell value")
    ] or [ln.bbox for ln in lines[:2]]
    detected_rarity = classify_title_rarity(rgb, rarity_boxes)
    avg_conf = (sum(ln.confidence for ln in lines) / len(lines)) if lines else 0.0

    return OcrResult(
        lines=lines,
        detected_rarity=detected_rarity,
        avg_confidence=round(avg_conf, 4),
        cropped_image=cropped,
    )
