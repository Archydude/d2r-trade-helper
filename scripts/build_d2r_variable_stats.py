"""Generate src/d2r_trade_helper/data/variable_stats.json from official D2R game tables (blizzhackers/d2data).

Run manually whenever a new D2R patch adds items:
    uv run python scripts/build_d2r_variable_stats.py
"""

from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path

BASE_URL = "https://raw.githubusercontent.com/blizzhackers/d2data/master/json"
OUT_PATH = Path(__file__).resolve().parents[1] / "src" / "d2r_trade_helper" / "data" / "variable_stats.json"


def fetch_json(name: str) -> dict:
    req = urllib.request.Request(f"{BASE_URL}/{name}", headers={"User-Agent": "d2r-trade-helper"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def slugify(name: str) -> str:
    clean = name.strip().lower().replace("'", "").replace("\u2019", "")
    return re.sub(r"[^a-z0-9]+", "-", clean).strip("-")


# Map D2R data table property codes -> parser.py stat keys
PROP_CODE_TO_STAT_KEYS: dict[str, list[str]] = {
    "dmg%": ["ed_dmg"],
    "ac%": ["ed_def", "defense"],
    "ac": ["plus_def", "defense"],
    "ac-miss": ["def_vs_missile"],
    "res-all": ["all_res"],
    "res-fire": ["fire_res"],
    "res-ltng": ["light_res"],
    "res-cold": ["cold_res"],
    "res-pois": ["poison_res"],
    "res-pois-len": ["plr"],
    "lifesteal": ["life_leech"],
    "manasteal": ["mana_leech"],
    "mag%": ["mf"],
    "att": ["ar"],
    "str": ["str"],
    "dex": ["dex"],
    "enr": ["energy"],
    "hp": ["life"],
    "mana": ["mana"],
    "stam": ["stamina"],
    "all-stats": ["all_attr"],
    "sock": ["sockets"],
    "cast1": ["fcr"],
    "cast2": ["fcr"],
    "cast3": ["fcr"],
    "swing1": ["ias"],
    "swing2": ["ias"],
    "swing3": ["ias"],
    "move1": ["frw"],
    "move2": ["frw"],
    "move3": ["frw"],
    "balance1": ["fhr"],
    "balance2": ["fhr"],
    "balance3": ["fhr"],
    "dmg-min": ["min_dmg"],
    "dmg-max": ["max_dmg"],
    "crush": ["crushing_blow"],
    "stupidity": ["hit_blinds"],
    "light": ["light_radius"],
    "dur%": ["max_dur"],
    "stack": ["stack_size"],
    "red-dmg%": ["dr"],
    "red-dmg": ["dr"],
    "red-mag": ["mdr"],
    "ama": ["skill_amazon"],
    "ass": ["skill_assassin"],
    "bar": ["skill_barb"],
    "dru": ["skill_druid"],
    "nec": ["skill_necro"],
    "pal": ["skill_paladin"],
    "sor": ["skill_sorc"],
    "randclassskill": [
        "skill_amazon", "skill_assassin", "skill_barb", "skill_druid",
        "skill_necro", "skill_paladin", "skill_sorc", "skill_warlock",
    ],
    "thorns": ["atld"],
    "light-thorns": ["atld"],
    "pierce-fire": ["minus_fire_res", "minus_res"],
    "pierce-cold": ["minus_cold_res", "minus_res"],
    "pierce-ltng": ["minus_light_res", "minus_res"],
    "pierce-pois": ["minus_poison_res", "minus_res"],
    "extra-fire": ["plus_fire_dmg", "plus_elem"],
    "extra-cold": ["plus_cold_dmg", "plus_elem"],
    "extra-ltng": ["plus_light_dmg", "plus_elem"],
    "extra-pois": ["plus_poison_dmg", "plus_elem"],
}

SKILLTAB_MAP = {
    0: "skill_bow_xbow",
    1: "skill_passive_magic",
    2: "skill_jav_spear",
    12: "skill_barb_combat",
}


def _to_int(val: object) -> int | None:
    if val is None:
        return None
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return None


def extract_variable_ranges(
    props: list[tuple[object, object, object, object]],
    armor_table: dict,
    armor_code: str | None = None,
) -> dict[str, list[int] | None]:
    """Return {stat_key: [min_val, max_val] | None} for all variable stats on an item.

    A value of `[min, max]` means the stat rolls numerically between `min` and `max` (inclusive).
    A value of `None` means the stat is variable for Traderie filtering (e.g. random class on Torch)
    but not a numeric min-to-max roll quality metric.
    """
    ranges: dict[str, list[int] | None] = {}
    has_ed_def = False
    flat_ac_min = 0
    flat_ac_max = 0

    def _put(key: str, rng: list[int] | None) -> None:
        if key not in ranges or ranges[key] is None:
            ranges[key] = rng
        elif rng is not None:
            prev = ranges[key]
            assert prev is not None
            ranges[key] = [min(prev[0], rng[0]), max(prev[1], rng[1])]

    for code, par, mn, mx in props:
        if not code:
            continue
        c = str(code).strip().lower()
        if c == "ac%":
            has_ed_def = True
        if c == "ac":
            lo_ac, hi_ac = _to_int(mn), _to_int(mx)
            if lo_ac is not None and hi_ac is not None:
                flat_ac_min += min(lo_ac, hi_ac)
                flat_ac_max += max(lo_ac, hi_ac)
        if c == "randclassskill":
            for sk in PROP_CODE_TO_STAT_KEYS["randclassskill"]:
                _put(sk, None)
            continue
        if mn is None or mx is None:
            continue
        lo_i, hi_i = _to_int(mn), _to_int(mx)
        if lo_i is not None and hi_i is not None:
            is_var = lo_i != hi_i
        else:
            is_var = str(mn) != str(mx)
        if not is_var:
            continue
        if c == "skilltab" and par is not None:
            try:
                sk = SKILLTAB_MAP.get(int(par))
                if sk:
                    rng = [min(lo_i, hi_i), max(lo_i, hi_i)] if (lo_i is not None and hi_i is not None) else None
                    _put(sk, rng)
            except (TypeError, ValueError):
                pass
            continue
        if c in PROP_CODE_TO_STAT_KEYS:
            # For negative enemy res (pierce-*), parser extracts positive magnitude (e.g. 45..55)
            if c.startswith("pierce-") and lo_i is not None and hi_i is not None:
                a, b = abs(lo_i), abs(hi_i)
                rng = [min(a, b), max(a, b)]
            elif lo_i is not None and hi_i is not None:
                rng = [min(lo_i, hi_i), max(lo_i, hi_i)]
            else:
                rng = None
            for stat_key in PROP_CODE_TO_STAT_KEYS[c]:
                # Do not copy ac%/ac raw percentage into total 'defense' range
                if stat_key == "defense" and c in {"ac%", "ac"}:
                    _put("defense", None)
                elif stat_key == "minus_res" and c.startswith("pierce-"):
                    _put("minus_res", None)
                elif stat_key == "plus_elem" and c.startswith("extra-"):
                    _put("plus_elem", None)
                else:
                    _put(stat_key, rng)

    # In D2R, armor items WITH ac% spawn at fixed base maxac+1 (so ed_def is the exact roll);
    # armor items WITHOUT ac% roll random base defense [minac..maxac] (+ any flat +Defense 'ac').
    if armor_code and armor_code in armor_table and not has_ed_def:
        a = armor_table[armor_code]
        minac, maxac = _to_int(a.get("minac")), _to_int(a.get("maxac"))
        if minac is not None and maxac is not None and (minac < maxac or flat_ac_min < flat_ac_max):
            _put("defense", [minac + flat_ac_min, maxac + flat_ac_max])
    elif armor_code and armor_code in armor_table and has_ed_def and "ed_def" in ranges and ranges["ed_def"]:
        # Also compute exact total Defense range for armor with variable ac% (base = maxac + 1)
        a = armor_table[armor_code]
        maxac = _to_int(a.get("maxac"))
        ed_lo, ed_hi = ranges["ed_def"]
        if maxac is not None:
            base_ac = maxac + 1
            def_lo = int(base_ac * (100 + ed_lo) // 100) + flat_ac_min
            def_hi = int(base_ac * (100 + ed_hi) // 100) + flat_ac_max
            if def_lo < def_hi:
                ranges["defense"] = [def_lo, def_hi]

    return dict(sorted(ranges.items()))


def main() -> None:
    uniqueitems = fetch_json("uniqueitems.json")
    setitems = fetch_json("setitems.json")
    runes = fetch_json("runes.json")
    armor = fetch_json("armor.json")
    strings = fetch_json("allstrings-eng.json")

    def resolve_names(raw_key: str) -> list[str]:
        names = [raw_key]
        localized = strings.get(raw_key)
        if isinstance(localized, str) and localized.strip():
            # Clean any D2R color codes like ÿc4
            clean = re.sub(r"ÿc.", "", localized).strip()
            if clean and clean.lower() != raw_key.lower():
                names.append(clean)
        return names

    db_out: dict[str, dict[str, list[int] | None]] = {}

    def record(raw_name: str, var_ranges: dict[str, list[int] | None]) -> None:
        for nm in resolve_names(raw_name):
            slug = slugify(nm)
            if not slug:
                continue
            existing = db_out.setdefault(slug, {})
            for k, rng in var_ranges.items():
                if k not in existing or existing[k] is None:
                    existing[k] = rng
                elif rng is not None:
                    prev = existing[k]
                    assert prev is not None
                    existing[k] = [min(prev[0], rng[0]), max(prev[1], rng[1])]

    for v in uniqueitems.values():
        if not isinstance(v, dict) or not v.get("index"):
            continue
        if v.get("enabled") == 0 or v.get("spawnable") == 0:
            if v.get("index") not in ("Hellfire Torch", "Annihilus", "Gheed's Fortune"):
                continue
        props = [(v.get(f"prop{i}"), v.get(f"par{i}"), v.get(f"min{i}"), v.get(f"max{i}")) for i in range(1, 13)]
        var_ranges = extract_variable_ranges(props, armor, armor_code=str(v.get("code") or ""))
        record(str(v["index"]).strip(), var_ranges)

    for v in setitems.values():
        if not isinstance(v, dict) or not v.get("index"):
            continue
        props = [(v.get(f"prop{i}"), v.get(f"par{i}"), v.get(f"min{i}"), v.get(f"max{i}")) for i in range(1, 10)]
        var_ranges = extract_variable_ranges(props, armor, armor_code=str(v.get("item") or ""))
        record(str(v["index"]).strip(), var_ranges)

    for k, v in runes.items():
        if not isinstance(v, dict) or not v.get("complete"):
            continue
        props = [(v.get(f"T1Code{i}"), v.get(f"T1Param{i}"), v.get(f"T1Min{i}"), v.get(f"T1Max{i}")) for i in range(1, 8)]
        var_ranges = extract_variable_ranges(props, armor, armor_code=None)
        rw_name = str(v.get("*Rune Name") or k).strip()
        record(rw_name, var_ranges)
        if v.get("Name"):
            record(str(v["Name"]).strip(), var_ranges)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(db_out, indent=2, sort_keys=True), encoding="utf-8")
    print(f"Wrote {len(db_out)} slugs with min-max ranges to {OUT_PATH}")


if __name__ == "__main__":
    main()
