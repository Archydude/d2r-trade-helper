"""Multi-language D2R localization engine & SHA-256-verified RapidOCR model manager.

Supports all 13 Blizzard Diablo II: Resurrected locales (enUS, deDE, frFR, itIT, esES, esMX,
ptBR, plPL, ruRU, koKR, jaJP, zhTW, zhCN) by translating localized in-game tooltips back into
canonical English item names, base types, and stat lines so Traderie URLs, Roll Quality %,
socketed rune math, and duplicate detection work identically in every language.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import shutil
import tempfile
import unicodedata
import urllib.parse
import urllib.request
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import __version__
from .config import DATA_DIR

_LOCALES_DATA_PATH = Path(__file__).resolve().parent / "data" / "d2r_locales.json"
OCR_MODELS_DIR = DATA_DIR / "ocr_models"

_ALLOWED_MODEL_HOSTS = {
    "www.modelscope.cn",
    "modelscope.cn",
    "modelscope.oss-cn-beijing.aliyuncs.com",
    "cdn-lfs.modelscope.cn",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "huggingface.co",
}

GAME_LOCALES: list[dict[str, Any]] = [
    {"code": "enUS", "label": "English (US)", "native": "English", "model_key": "english"},
    {"code": "deDE", "label": "German", "native": "Deutsch", "model_key": "latin"},
    {"code": "frFR", "label": "French", "native": "Français", "model_key": "latin"},
    {"code": "itIT", "label": "Italian", "native": "Italiano", "model_key": "latin"},
    {"code": "esES", "label": "Spanish (EU)", "native": "Español (EU)", "model_key": "latin"},
    {"code": "esMX", "label": "Spanish (LatAm)", "native": "Español (LatAm)", "model_key": "latin"},
    {"code": "ptBR", "label": "Portuguese (BR)", "native": "Português (BR)", "model_key": "latin"},
    {"code": "plPL", "label": "Polish", "native": "Polski", "model_key": "latin"},
    {"code": "ruRU", "label": "Russian", "native": "Русский", "model_key": "cyrillic"},
    {"code": "koKR", "label": "Korean", "native": "한국어", "model_key": "korean"},
    {"code": "jaJP", "label": "Japanese", "native": "日本語", "model_key": "japan"},
    {"code": "zhTW", "label": "Chinese (Traditional)", "native": "繁體中文", "model_key": "chinese_trad"},
    {"code": "zhCN", "label": "Chinese (Simplified)", "native": "简体中文", "model_key": "chinese_simp"},
]

VALID_GAME_LOCALE_CODES: set[str] = {g["code"] for g in GAME_LOCALES}
_GAME_LOCALE_MAP: dict[str, dict[str, Any]] = {g["code"]: g for g in GAME_LOCALES}

# Official RapidAI/RapidOCR ONNX recognition models (embedded character dicts + pinned SHA-256)
OCR_MODEL_SPECS: dict[str, dict[str, Any]] = {
    "english": {
        "builtin": True,
        "filename": "",
        "url": "",
        "sha256": "",
        "size_mb": 0.0,
        "label": "Built-in English + Exocet",
    },
    "chinese_simp": {
        "builtin": True,
        "filename": "",
        "url": "",
        "sha256": "",
        "size_mb": 0.0,
        "label": "Built-in Simplified Chinese (PP-OCRv4)",
    },
    "latin": {
        "builtin": False,
        "filename": "latin_PP-OCRv5_rec_mobile.onnx",
        "url": "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/latin_PP-OCRv5_rec_mobile.onnx",
        "sha256": "b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a",
        "size_mb": 7.5,
        "label": "Latin European (DE/FR/IT/ES/PT/PL)",
    },
    "cyrillic": {
        "builtin": False,
        "filename": "eslav_PP-OCRv5_rec_mobile.onnx",
        "url": "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/eslav_PP-OCRv5_rec_mobile.onnx",
        "sha256": "08705d6721849b1347d26187f15a5e362c431963a2a62bfff4feac578c489aab",
        "size_mb": 7.5,
        "label": "Cyrillic / Russian (PP-OCRv5)",
    },
    "korean": {
        "builtin": False,
        "filename": "korean_PP-OCRv5_rec_mobile.onnx",
        "url": "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/korean_PP-OCRv5_rec_mobile.onnx",
        "sha256": "cd6e2ea50f6943ca7271eb8c56a877a5a90720b7047fe9c41a2e541a25773c9b",
        "size_mb": 11.0,
        "label": "Korean / Hangul (PP-OCRv5)",
    },
    "japan": {
        "builtin": False,
        "filename": "japan_PP-OCRv4_rec_mobile.onnx",
        "url": "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv4/rec/japan_PP-OCRv4_rec_mobile.onnx",
        "sha256": "e1075a67dba758ecfc7ebc78a10ae61c95ac8fb66a9c86fab5541e33f085cb7a",
        "size_mb": 11.0,
        "label": "Japanese (PP-OCRv4)",
    },
    "chinese_trad": {
        "builtin": False,
        "filename": "chinese_cht_PP-OCRv3_rec_mobile.onnx",
        "url": "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv4/rec/chinese_cht_PP-OCRv3_rec_mobile.onnx",
        "sha256": "779656d044ce388045e02ea9244724616194e63928606436cdfc6dc3c9528cc6",
        "size_mb": 12.0,
        "label": "Traditional Chinese (PP-OCRv3)",
    },
}

# Localized HUD panel & stash tab keywords for pixel-only ui_detector.py across all 13 D2R locales
UI_PANEL_MARKERS: dict[str, dict[str, tuple[str, ...]]] = {
    "enUS": {
        "shared": ("shared",),
        "personal": ("personal",),
        "inventory": ("inventory",),
        "cube": ("horadric", "cube", "transmute"),
        "merc": ("mercenary", "hireling"),
        "page": ("page",),
    },
    "deDE": {
        "shared": ("geteilt", "gemeinsam"),
        "personal": ("persönlich", "personlich"),
        "inventory": ("inventar",),
        "cube": ("horadrim", "würfel", "wurfel", "verwandeln"),
        "merc": ("söldner", "soldner"),
        "page": ("seite",),
    },
    "frFR": {
        "shared": ("partagé", "partage"),
        "personal": ("personnel",),
        "inventory": ("inventaire",),
        "cube": ("horadrim", "cube", "transmuter"),
        "merc": ("mercenaire",),
        "page": ("page",),
    },
    "itIT": {
        "shared": ("condivis",),
        "personal": ("personal",),
        "inventory": ("inventario",),
        "cube": ("horadrim", "cubo", "trasmuta"),
        "merc": ("mercenario",),
        "page": ("pagina",),
    },
    "esES": {
        "shared": ("compartid",),
        "personal": ("personal",),
        "inventory": ("inventario",),
        "cube": ("horadrim", "cubo", "transmutar"),
        "merc": ("mercenario",),
        "page": ("página", "pagina"),
    },
    "esMX": {
        "shared": ("compartid",),
        "personal": ("personal",),
        "inventory": ("inventario",),
        "cube": ("horadrim", "cubo", "transmutar"),
        "merc": ("mercenario",),
        "page": ("página", "pagina"),
    },
    "ptBR": {
        "shared": ("compartilhad",),
        "personal": ("pessoal",),
        "inventory": ("inventário", "inventario"),
        "cube": ("horadrim", "cubo", "transmutar"),
        "merc": ("mercenário", "mercenario"),
        "page": ("página", "pagina"),
    },
    "plPL": {
        "shared": ("wspóln", "wspoln"),
        "personal": ("osobist",),
        "inventory": ("ekwipunek",),
        "cube": ("horadrim", "kostka", "przemień", "przemien"),
        "merc": ("najemnik",),
        "page": ("strona",),
    },
    "ruRU": {
        "shared": ("общий", "общая", "общее"),
        "personal": ("личный", "личная", "личное"),
        "inventory": ("инвентарь",),
        "cube": ("хорадрим", "куб", "преобразовать"),
        "merc": ("наемник", "наёмник"),
        "page": ("стр", "страница"),
    },
    "koKR": {
        "shared": ("공유",),
        "personal": ("개인",),
        "inventory": ("소지품",),
        "cube": ("호라드림", "함", "조합"),
        "merc": ("용병",),
        "page": ("페이지",),
    },
    "jaJP": {
        "shared": ("共有",),
        "personal": ("個人",),
        "inventory": ("インベントリ", "所持品"),
        "cube": ("ホラドリム", "キューブ", "合成"),
        "merc": ("傭兵",),
        "page": ("ページ",),
    },
    "zhTW": {
        "shared": ("共用", "共享"),
        "personal": ("個人",),
        "inventory": ("物品欄",),
        "cube": ("赫拉迪姆", "方塊", "轉換"),
        "merc": ("傭兵",),
        "page": ("頁",),
    },
    "zhCN": {
        "shared": ("共享", "共用"),
        "personal": ("个人",),
        "inventory": ("物品栏",),
        "cube": ("赫拉迪克", "方块", "转换"),
        "merc": ("佣兵",),
        "page": ("页",),
    },
}


def normalize_game_locale(locale: str | None) -> str:
    code = (locale or "").strip()
    if code in VALID_GAME_LOCALE_CODES:
        return code
    low = code.lower().replace("-", "").replace("_", "")
    for valid in VALID_GAME_LOCALE_CODES:
        if valid.lower() == low or valid[:2].lower() == low:
            return valid
    return "enUS"


def get_model_key_for_locale(locale: str | None) -> str:
    loc = normalize_game_locale(locale)
    return str(_GAME_LOCALE_MAP[loc]["model_key"])


def get_ocr_model_path(locale: str | None, models_dir: Path = OCR_MODELS_DIR) -> Path | None:
    """Return local cached path for the locale's ONNX rec model, or None if built-in."""
    key = get_model_key_for_locale(locale)
    spec = OCR_MODEL_SPECS[key]
    if spec["builtin"]:
        return None
    return models_dir / str(spec["filename"])


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def is_ocr_model_ready(locale: str | None, models_dir: Path = OCR_MODELS_DIR) -> bool:
    """Return True if the locale uses a built-in OCR model or its downloaded ONNX model exists locally."""
    path = get_ocr_model_path(locale, models_dir=models_dir)
    if path is None:
        return True
    return path.is_file() and path.stat().st_size > 1024


def list_game_locales_with_status(models_dir: Path = OCR_MODELS_DIR) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for g in GAME_LOCALES:
        spec = OCR_MODEL_SPECS[g["model_key"]]
        out.append({
            **g,
            "builtin": bool(spec["builtin"]),
            "model_ready": is_ocr_model_ready(g["code"], models_dir=models_dir),
            "model_size_mb": spec["size_mb"],
            "model_label": spec["label"],
        })
    return out


def _validate_model_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not (
        host in _ALLOWED_MODEL_HOSTS or host.endswith(".aliyuncs.com") or host.endswith(".githubusercontent.com")
    ):
        raise ValueError(f"Refusing to download OCR model from untrusted URL: {url}")


class _SafeModelRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_model_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def ensure_ocr_model(
    locale: str | None,
    models_dir: Path = OCR_MODELS_DIR,
    timeout: float = 90.0,
) -> Path | None:
    """Ensure the locale's ONNX recognition model is downloaded and SHA-256 verified. Returns None if built-in."""
    loc = normalize_game_locale(locale)
    key = get_model_key_for_locale(loc)
    spec = OCR_MODEL_SPECS[key]
    if spec["builtin"]:
        return None

    models_dir.mkdir(parents=True, exist_ok=True)
    dest = models_dir / str(spec["filename"])
    expected_sha = str(spec["sha256"]).lower()

    if dest.is_file():
        if hmac.compare_digest(_sha256_file(dest), expected_sha):
            return dest
        dest.unlink(missing_ok=True)

    url = str(spec["url"])
    _validate_model_url(url)
    opener = urllib.request.build_opener(_SafeModelRedirectHandler())
    req = urllib.request.Request(url, headers={"User-Agent": f"d2r-trade-helper/{__version__}"})

    with tempfile.TemporaryDirectory(prefix="d2r_ocr_dl_") as tmp:
        tmp_file = Path(tmp) / str(spec["filename"])
        with opener.open(req, timeout=timeout) as resp, open(tmp_file, "wb") as out:
            shutil.copyfileobj(resp, out)
        actual_sha = _sha256_file(tmp_file)
        if not hmac.compare_digest(actual_sha, expected_sha):
            raise RuntimeError(
                f"SHA-256 verification failed for OCR model {spec['filename']}! "
                f"Expected {expected_sha}, got {actual_sha}."
            )
        shutil.move(str(tmp_file), str(dest))
    return dest


def get_ui_panel_markers(locale: str | None) -> dict[str, tuple[str, ...]]:
    """Return merged English + localized panel/stash markers for ui_detector.py."""
    loc = normalize_game_locale(locale)
    en = UI_PANEL_MARKERS["enUS"]
    if loc == "enUS":
        return en
    extra = UI_PANEL_MARKERS.get(loc, {})
    return {
        k: tuple(dict.fromkeys(en[k] + extra.get(k, ())))
        for k in en
    }


# ---------------------------------------------------------------------------
# Offline 13-locale D2R tooltip text -> canonical English translator
# ---------------------------------------------------------------------------

_PUNCT_TRANS = str.maketrans({
    "（": "(",
    "）": ")",
    "：": ":",
    "，": ",",
    "、": ",",
    "％": "%",
    "＋": "+",
    "－": "-",
    "–": "-",
    "—": "-",
    "−": "-",
    "’": "'",
    "‘": "'",
    "“": '"',
    "”": '"',
    "　": " ",
})

_PLACEHOLDER_RE = re.compile(r"%%|%[+\-]?[di]|%[0-9]")


def _norm_punct(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").translate(_PUNCT_TRANS)).strip()


def _fold_diacritics(text: str) -> str:
    """Fold Latin diacritics (ä->a, é->e, ó->o, ł->l, ß->ss) for accent-tolerant OCR matching."""
    s = text.replace("ł", "l").replace("Ł", "L").replace("ß", "ss")
    nfkd = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


@lru_cache(maxsize=1)
def _load_locale_db() -> dict[str, Any]:
    if not _LOCALES_DATA_PATH.is_file():
        return {"locales": ["enUS"], "items": {}, "bases": {}, "modifiers": {}, "class_tags": {}}
    try:
        return json.loads(_LOCALES_DATA_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"locales": ["enUS"], "items": {}, "bases": {}, "modifiers": {}, "class_tags": {}}


def _compile_modifier_rule(
    loc_tpl: str,
    en_tpl: str,
    locale: str,
    *,
    fold: bool = False,
) -> tuple[re.Pattern[str], str, list[int | None]]:
    """Compile a D2R printf modifier template into a tolerant regex + English formatter."""
    src = _norm_punct(loc_tpl)
    if fold:
        src = _fold_diacritics(src)

    parts: list[str] = []
    arg_positions: list[int | None] = []
    last = 0
    for m in _PLACEHOLDER_RE.finditer(src):
        lit = src[last : m.start()]
        if lit:
            esc = re.escape(lit)
            # Tolerate OCR spacing & optional period after abbreviations ("Sek." / "pkt.")
            esc = re.sub(r"(?:\\\s)+", r"\\s*", esc)
            esc = esc.replace(r"\.", r"\.?")
            parts.append(esc)
        tok = m.group(0)
        if tok == "%%":
            parts.append(r"\s*%")
        elif tok == "%+d":
            parts.append(r"\s*([+\-]?\s*\d+)")
            arg_positions.append(None)
        elif tok in ("%d", "%i"):
            parts.append(r"\s*(\d+)")
            arg_positions.append(None)
        else:
            # 0-indexed positional placeholder like '%0', '%1' (used by zhTW/zhCN Repairs Durability)
            parts.append(r"\s*(\d+)")
            arg_positions.append(int(tok[1:]))
        last = m.end()

    tail = src[last:]
    if tail:
        esc = re.escape(tail)
        esc = re.sub(r"(?:\\\s)+", r"\\s*", esc)
        esc = esc.replace(r"\.", r"\.?")
        parts.append(esc)

    # jaJP '耐久力が回復(%d秒ごとに%d)' has (seconds, durability) reversed relative to English 'Repairs %d durability in %d seconds'
    if locale == "jaJP" and en_tpl == "Repairs %d durability in %d seconds" and len(arg_positions) == 2:
        arg_positions = [1, 0]

    pattern = re.compile(r"^\s*" + "".join(parts) + r"\s*$", re.IGNORECASE)
    return pattern, en_tpl, arg_positions


def _format_english_template(en_tpl: str, groups: tuple[str, ...], arg_positions: list[int | None]) -> str:
    """Substitute captured numbers back into the canonical English printf template."""
    # Reorder if template used explicit positional indices (%0/%1 or jaJP reversed order)
    if any(p is not None for p in arg_positions):
        ordered = [""] * len(groups)
        for cap_idx, target_idx in enumerate(arg_positions):
            if target_idx is not None and 0 <= target_idx < len(ordered):
                ordered[target_idx] = groups[cap_idx]
        vals = [re.sub(r"\s+", "", v) for v in ordered]
    else:
        vals = [re.sub(r"\s+", "", v) for v in groups]

    idx = 0

    def _repl(m: re.Match[str]) -> str:
        nonlocal idx
        tok = m.group(0)
        if tok == "%%":
            return "%"
        if idx >= len(vals):
            return tok
        val = vals[idx]
        idx += 1
        if tok == "%+d":
            if val.startswith(("+", "-")):
                return val
            return f"+{val}"
        return val.lstrip("+")

    return _PLACEHOLDER_RE.sub(_repl, en_tpl)


@lru_cache(maxsize=16)
def _compiled_locale_bundle(locale: str) -> dict[str, Any]:
    db = _load_locale_db()
    items_raw: dict[str, str] = db.get("items", {}).get(locale, {})
    bases_raw: list[list[str]] = db.get("bases", {}).get(locale, [])
    mods_raw: list[list[str]] = db.get("modifiers", {}).get(locale, [])
    class_raw: dict[str, str] = db.get("class_tags", {}).get(locale, {})

    items_norm: dict[str, str] = {}
    items_folded: dict[str, str] = {}
    for k, en in items_raw.items():
        nk = _norm_punct(k).lower()
        items_norm.setdefault(nk, en)
        fk = _fold_diacritics(nk)
        items_folded.setdefault(fk, en)

    bases_norm = [(_norm_punct(b).lower(), en) for b, en in bases_raw if b]
    bases_folded = [(_fold_diacritics(b), en) for b, en in bases_norm]

    class_norm = [(_norm_punct(k), en) for k, en in class_raw.items()]

    mod_rules = [_compile_modifier_rule(lt, et, locale, fold=False) for lt, et in mods_raw]
    is_latin_loc = get_model_key_for_locale(locale) == "latin"
    mod_rules_folded = (
        [_compile_modifier_rule(lt, et, locale, fold=True) for lt, et in mods_raw]
        if is_latin_loc
        else []
    )

    return {
        "items": items_norm,
        "items_folded": items_folded,
        "bases": bases_norm,
        "bases_folded": bases_folded,
        "class_tags": class_norm,
        "mod_rules": mod_rules,
        "mod_rules_folded": mod_rules_folded,
        "is_latin": is_latin_loc,
    }


def translate_item_name(text: str, locale: str) -> str | None:
    """Translate an exact localized D2R item/base/rune/runeword name into canonical English."""
    loc = normalize_game_locale(locale)
    if loc == "enUS":
        return None
    bundle = _compiled_locale_bundle(loc)
    norm = _norm_punct(text).lower()
    if norm in bundle["items"]:
        return bundle["items"][norm]
    if bundle["is_latin"]:
        folded = _fold_diacritics(norm)
        if folded in bundle["items_folded"]:
            return bundle["items_folded"][folded]
    return None


def find_localized_base(text: str, locale: str) -> str | None:
    """Find the longest localized D2R base item name inside a Magic/Rare/Superior title."""
    loc = normalize_game_locale(locale)
    if loc == "enUS":
        return None
    bundle = _compiled_locale_bundle(loc)
    norm = _norm_punct(text).lower()
    for loc_base, en_base in bundle["bases"]:
        if len(loc_base) < 2:
            continue
        if bundle["is_latin"]:
            if re.search(rf"(?<!\w){re.escape(loc_base)}(?!\w)", norm):
                return en_base
        else:
            if loc_base in norm:
                return en_base
    if bundle["is_latin"]:
        folded = _fold_diacritics(norm)
        for loc_base, en_base in bundle["bases_folded"]:
            if len(loc_base) < 3:
                continue
            if re.search(rf"(?<!\w){re.escape(loc_base)}(?!\w)", folded):
                return en_base
    return None


def _translate_quoted_runes(line: str, locale: str) -> str | None:
    """Translate localized quoted socketed rune / runeword formula lines like \"'움'\" or \"'Ум'\" -> \"'Um'\"."""
    m = re.match(r"^['\"`‘’]([^'\"`‘’]{1,36})['\"`‘’]$", line.strip())
    if not m:
        return None
    inner = m.group(1).strip()
    # Try matching whole inner string or space-separated tokens against localized rune names (e.g. '베르' -> 'Ber')
    bundle = _compiled_locale_bundle(locale)
    tokens = [t for t in re.split(r"[\s·•]+", inner) if t]
    if not tokens:
        return None
    en_runes: list[str] = []
    for tok in tokens:
        tl = _norm_punct(tok).lower()
        found = bundle["items"].get(tl)
        if not found:
            # Localized rune entries often include the word "Rune" (e.g. "베르 룬" / "Руна Бер" / "Ber-Rune");
            # check if token matches the non-'Rune' half of a known rune entry
            for k, v in bundle["items"].items():
                if v.endswith(" Rune") and tl in re.split(r"[\s\-:：・]+", k):
                    found = v
                    break
        if found and found.endswith(" Rune"):
            en_runes.append(found[:-5].strip())
        else:
            return None
    return "'" + "".join(en_runes) + "'"


def translate_tooltip_lines(raw_lines: list[str], locale: str = "enUS") -> list[str]:
    """Translate localized D2R tooltip lines into canonical English lines for parser.py.

    Returns `raw_lines` unchanged when `locale == 'enUS'`.
    """
    loc = normalize_game_locale(locale)
    if loc == "enUS" or not raw_lines:
        return raw_lines

    bundle = _compiled_locale_bundle(loc)
    translated: list[str] = []

    for idx, raw_ln in enumerate(raw_lines):
        ln = _norm_punct(raw_ln)
        if not ln:
            continue

        # 1. Check quoted socketed rune / runeword formula lines (e.g. "'움'" -> "'Um'")
        q_rune = _translate_quoted_runes(ln, loc)
        if q_rune:
            translated.append(q_rune)
            continue

        # 2. Replace localized class-only suffix tags (e.g. '(Nur Paladin)' -> '(Paladin Only)')
        work_ln = ln
        class_suffix = ""
        for loc_tag, en_tag in bundle["class_tags"]:
            if loc_tag.lower() in work_ln.lower():
                work_ln = re.sub(re.escape(loc_tag), "", work_ln, flags=re.IGNORECASE).strip()
                class_suffix = f" {en_tag}"
                break

        # 3. Exact item / base / rune / runeword name translation (primarily header lines 0-2)
        if idx <= 2 and not class_suffix:
            en_item = translate_item_name(work_ln, loc)
            if en_item:
                translated.append(en_item)
                continue

        # 4. Printf modifier template match (exact, then diacritic-folded for Latin OCR)
        matched_mod: str | None = None
        for pat, en_tpl, arg_pos in bundle["mod_rules"]:
            m = pat.match(work_ln)
            if m:
                matched_mod = _format_english_template(en_tpl, m.groups(), arg_pos) + class_suffix
                break
        if matched_mod is None and bundle["mod_rules_folded"]:
            folded_work = _fold_diacritics(work_ln)
            for pat, en_tpl, arg_pos in bundle["mod_rules_folded"]:
                m = pat.match(folded_work)
                if m:
                    matched_mod = _format_english_template(en_tpl, m.groups(), arg_pos) + class_suffix
                    break
        if matched_mod is not None:
            translated.append(matched_mod)
            continue

        # 5. Exact item lookup fallback (e.g. Set piece list or Unidentified base line)
        en_item_any = translate_item_name(work_ln, loc)
        if en_item_any:
            translated.append(en_item_any + class_suffix)
            continue

        # 6. Preserve line with normalized class tag
        translated.append(work_ln + class_suffix)

    return translated
