"""D2R item skin/variant registry and automatic visual skin detector for Charms."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

from .config import STATIC_DIR

SKINS_DIR = STATIC_DIR / "skins"

# Expected in-game charm icon height in pixels at 1080p (scaled dynamically by screen_h / 1080)
_CHARM_BASE_HEIGHT_1080P: dict[str, float] = {
    "small-charm": 44.0,
    "large-charm": 95.0,
    "grand-charm": 138.0,
}


@dataclass(frozen=True)
class VariantOption:
    id: str
    label: str
    icon: str = ""  # filename inside static/skins/


@dataclass(frozen=True)
class VariantSpec:
    param_name: str  # "variant" for charms, "prop_Ring Variant" etc. for jewelry
    options: tuple[VariantOption, ...]


ITEM_VARIANTS: dict[str, VariantSpec] = {
    "large-charm": VariantSpec(
        param_name="variant",
        options=(
            VariantOption("1502741354", "Horn", "large-charm_1502741354.png"),
            VariantOption("235865829", "Obelisk", "large-charm_235865829.png"),
            VariantOption("1770486612", "Paper", "large-charm_1770486612.png"),
        ),
    ),
    "small-charm": VariantSpec(
        param_name="variant",
        options=(
            VariantOption("697648126", "Bear Claw", "small-charm_697648126.png"),
            VariantOption("431842039", "Coin", "small-charm_431842039.png"),
            VariantOption("2119238500", "Football", "small-charm_2119238500.png"),
        ),
    ),
    "grand-charm": VariantSpec(
        param_name="variant",
        options=(
            VariantOption("1316838126", "Celtic Knot", "grand-charm_1316838126.png"),
            VariantOption("429479882", "Eye", "grand-charm_429479882.png"),
            VariantOption("1041057052", "Monster", "grand-charm_1041057052.png"),
        ),
    ),
    "ring": VariantSpec(
        param_name="prop_Ring Variant",
        options=(
            VariantOption("big blue", "Big Blue", "ring_big-blue.jpg"),
            VariantOption("orange", "Orange", "ring_orange.jpg"),
            VariantOption("crown", "Crown", "ring_crown.jpg"),
            VariantOption("coral", "Coral", "ring_coral.jpg"),
            VariantOption("small blue", "Small Blue", "ring_small-blue.jpg"),
        ),
    ),
    "amulet": VariantSpec(
        param_name="prop_Amulet Variant",
        options=(
            VariantOption("dot", "Dot"),
            VariantOption("sun", "Sun"),
            VariantOption("penta", "Penta"),
        ),
    ),
    "jewel": VariantSpec(
        param_name="prop_Jewel Variant",
        options=(
            VariantOption("pink", "Pink"),
            VariantOption("red", "Red"),
            VariantOption("blue", "Blue"),
            VariantOption("white", "White"),
            VariantOption("orange", "Orange"),
            VariantOption("green", "Green"),
        ),
    ),
}

_TEMPLATE_CACHE: dict[str, tuple[np.ndarray, np.ndarray]] = {}


def get_variant_spec(slug: str) -> VariantSpec | None:
    return ITEM_VARIANTS.get((slug or "").strip().lower())


def get_variant_options_for_ui(slug: str) -> list[dict[str, str]]:
    spec = get_variant_spec(slug)
    if not spec:
        return []
    return [
        {
            "id": opt.id,
            "label": opt.label,
            "icon_url": f"/static/skins/{opt.icon}" if opt.icon else "",
        }
        for opt in spec.options
    ]


def _load_template(icon_filename: str) -> tuple[np.ndarray, np.ndarray] | None:
    if icon_filename in _TEMPLATE_CACHE:
        return _TEMPLATE_CACHE[icon_filename]
    path = SKINS_DIR / icon_filename
    if not path.exists():
        return None
    rgba = np.array(Image.open(path).convert("RGBA"))
    alpha = rgba[:, :, 3]
    # Use opaque foreground pixels only (alpha > 200) so semi-transparent drop-shadows don't skew matching
    ys, xs = np.where(alpha > 200)
    if ys.size == 0 or xs.size == 0:
        return None
    y1, y2, x1, x2 = int(ys.min()), int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1
    tmpl_bgr = cv2.cvtColor(rgba[y1:y2, x1:x2, :3], cv2.COLOR_RGB2BGR)
    tmpl_mask = (alpha[y1:y2, x1:x2] > 200).astype(np.uint8) * 255
    _TEMPLATE_CACHE[icon_filename] = (tmpl_bgr, tmpl_mask)
    return tmpl_bgr, tmpl_mask


def _find_green_hover_box(rgb: np.ndarray) -> tuple[int, int, int, int] | None:
    """Locate the D2R green-highlighted hovered inventory cell when no cursor_pos is available."""
    r = rgb[:, :, 0].astype(np.int16)
    g = rgb[:, :, 1].astype(np.int16)
    b = rgb[:, :, 2].astype(np.int16)
    # Hovered inventory cell in D2R has a subtle green highlight border/tint
    green_mask = ((g - r >= 14) & (g - b >= 12) & (g >= 40) & (g <= 180)).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (11, 11))
    closed = cv2.morphologyEx(green_mask, cv2.MORPH_CLOSE, kernel)
    cnts, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best: tuple[int, int, int, int] | None = None
    best_area = 0
    for c in cnts:
        x, y, bw, bh = cv2.boundingRect(c)
        if 25 <= bw <= 140 and 25 <= bh <= 260:
            area = bw * bh
            if area > best_area:
                best_area = area
                best = (x, y, x + bw, y + bh)
    return best


def _detect_jewel_color(
    full_image: Image.Image,
    cursor_pos: tuple[int, int] | None = None,
) -> tuple[str, str, float] | None:
    """Detect D2R Jewel color variant ('green', 'blue', 'red', 'pink', 'orange', 'white') from the hovered cell."""
    rgb = np.array(full_image.convert("RGB"))
    h, w = rgb.shape[:2]
    if w < 60 or h < 60:
        return None

    screen_h = float(h) if h >= 720 else 1080.0
    res_scale = screen_h / 1080.0
    cell_box: tuple[int, int, int, int] | None = None

    if cursor_pos is not None:
        cx, cy = cursor_pos
        rad = int(round(65 * res_scale))
        rx1, ry1 = max(0, cx - rad), max(0, cy - rad)
        rx2, ry2 = min(w, cx + rad), min(h, cy + rad)
        local_gbox = _find_green_hover_box(rgb[ry1:ry2, rx1:rx2])
        if local_gbox is not None:
            gx1, gy1, gx2, gy2 = local_gbox
            cell_box = (rx1 + gx1, ry1 + gy1, rx1 + gx2, ry1 + gy2)
        else:
            half = int(round(23 * res_scale))
            cell_box = (max(0, cx - half), max(0, cy - half), min(w, cx + half), min(h, cy + half))
    else:
        cell_box = _find_green_hover_box(rgb)

    if cell_box is None:
        return None

    x1, y1, x2, y2 = cell_box
    bw, bh = x2 - x1, y2 - y1
    if bw < 20 or bh < 20:
        return None

    # Crop inner 56% of cell to isolate the gemstone crystal from the gold outer bezel & hover border
    cx1 = x1 + int(round(bw * 0.22))
    cy1 = y1 + int(round(bh * 0.22))
    cx2 = x2 - int(round(bw * 0.22))
    cy2 = y2 - int(round(bh * 0.22))
    crop = rgb[cy1:cy2, cx1:cx2]
    total_px = crop.shape[0] * crop.shape[1]
    if total_px < 64:
        return None

    hsv = cv2.cvtColor(crop, cv2.COLOR_RGB2HSV)
    H, S, V = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]

    vivid = (S >= 115) & (V >= 125)
    counts: dict[str, int] = {
        "red": int((vivid & ((H <= 8) | (H >= 170))).sum()),
        "orange": int((vivid & (H >= 9) & (H <= 27)).sum()),
        "green": int((vivid & (H >= 38) & (H <= 88)).sum()),
        "blue": int((vivid & (H >= 89) & (H <= 134)).sum()),
        "pink": int((vivid & (H >= 135) & (H <= 169)).sum()),
        "white": int(((S <= 55) & (V >= 175)).sum()),
    }
    best_id, best_cnt = max(counts.items(), key=lambda kv: kv[1])
    min_ratio = 0.22 if best_id == "orange" else 0.14
    ratio = best_cnt / float(total_px)
    if ratio < min_ratio:
        return None
    return (best_id, best_id.title(), round(min(1.0, ratio), 4))


def detect_charm_skin(
    full_image: Image.Image,
    item_slug: str,
    cursor_pos: tuple[int, int] | None = None,
    min_score: float = 0.45,
) -> tuple[str, str, float] | None:
    """Detect Small/Large/Grand Charm skin or Jewel color around cursor_pos (or green hover cell).

    Returns (variant_id, label, confidence_score) or None if no confident match is found.
    """
    slug = (item_slug or "").strip().lower()
    if slug == "jewel":
        return _detect_jewel_color(full_image, cursor_pos=cursor_pos)
    if slug not in _CHARM_BASE_HEIGHT_1080P:
        return None
    spec = ITEM_VARIANTS.get(slug)
    if not spec:
        return None

    rgb = np.array(full_image.convert("RGB"))
    h, w = rgb.shape[:2]
    if w < 60 or h < 60:
        return None

    # Determine resolution scale (for full monitor captures; default 1080p scale for smaller snips)
    screen_h = float(h) if h >= 720 else 1080.0
    res_scale = screen_h / 1080.0
    target_h = _CHARM_BASE_HEIGHT_1080P[slug] * res_scale

    # Extract search ROI around hovered charm so neighboring charms cannot confuse matching
    local_cursor: tuple[int, int] | None = None
    if cursor_pos is not None:
        cx, cy = cursor_pos
        half_w = int(round(80 * res_scale))
        half_h = int(round(190 * res_scale))
        rx1 = max(0, cx - half_w)
        rx2 = min(w, cx + half_w)
        ry1 = max(0, cy - half_h)
        ry2 = min(h, cy + half_h)
        roi_rgb = rgb[ry1:ry2, rx1:rx2]
        local_cursor = (cx - rx1, cy - ry1)
    else:
        green_box = _find_green_hover_box(rgb)
        if green_box is not None:
            gx1, gy1, gx2, gy2 = green_box
            pad = int(round(18 * res_scale))
            rx1, ry1 = max(0, gx1 - pad), max(0, gy1 - pad)
            rx2, ry2 = min(w, gx2 + pad), min(h, gy2 + pad)
            roi_rgb = rgb[ry1:ry2, rx1:rx2]
            local_cursor = ((gx1 + gx2) // 2 - rx1, (gy1 + gy2) // 2 - ry1)
        else:
            # No cursor and no green hover cell in a tightly cropped tooltip -> skip guessing
            if w <= 700 and h <= 180:
                return None
            roi_rgb = rgb

    if roi_rgb.size == 0:
        return None

    roi_bgr = cv2.cvtColor(roi_rgb, cv2.COLOR_RGB2BGR)
    rh, rw = roi_bgr.shape[:2]

    best_variant: tuple[str, str, float] | None = None
    margin_x = int(round(4 * res_scale))
    margin_y = int(round(10 * res_scale))

    for opt in spec.options:
        if not opt.icon:
            continue
        loaded = _load_template(opt.icon)
        if loaded is None:
            continue
        tmpl_bgr, tmpl_mask = loaded
        th, tw = tmpl_bgr.shape[:2]
        opt_best = -1.0

        for mult in (0.80, 0.88, 0.95, 1.0, 1.06, 1.14, 1.24):
            nh = max(14, int(round(target_h * mult)))
            nw = max(10, int(round(tw * (nh / th))))
            if nw >= rw - 1 or nh >= rh - 1:
                continue
            interp = cv2.INTER_CUBIC if nh > th else cv2.INTER_AREA
            rt = cv2.resize(tmpl_bgr, (nw, nh), interpolation=interp)
            rm = cv2.resize(tmpl_mask, (nw, nh), interpolation=cv2.INTER_NEAREST)
            rm3 = cv2.merge([rm, rm, rm])
            res = cv2.matchTemplate(roi_bgr, rt, cv2.TM_CCOEFF_NORMED, mask=rm3)

            if local_cursor is not None:
                # Require cursor X to fall strictly inside the hovered charm's column (prevents matching neighbors 49px away)
                lcx, lcy = local_cursor
                valid_x1 = max(0, lcx - nw - margin_x)
                valid_x2 = min(res.shape[1], lcx + margin_x + 1)
                valid_y1 = max(0, lcy - nh - margin_y)
                valid_y2 = min(res.shape[0], lcy + margin_y + 1)
                if valid_x1 >= valid_x2 or valid_y1 >= valid_y2:
                    continue
                sub = res[valid_y1:valid_y2, valid_x1:valid_x2]
                _, mx, _, _ = cv2.minMaxLoc(sub)
            else:
                _, mx, _, _ = cv2.minMaxLoc(res)

            if np.isfinite(mx) and float(mx) > opt_best:
                opt_best = float(mx)

        if best_variant is None or opt_best > best_variant[2]:
            best_variant = (opt.id, opt.label, round(opt_best, 4))

    if best_variant and best_variant[2] >= min_score:
        return best_variant
    return None
