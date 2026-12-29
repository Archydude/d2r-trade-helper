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
    "extra-fire": ["plus_elem"],
    "extra-cold": ["plus_elem"],
    "extra-ltng": ["plus_elem"],
    "extra-pois": ["plus_elem"],
}

SKILLTAB_MAP = {
    0: "skill_bow_xbow",
    1: "skill_passive_magic",
    2: "skill_jav_spear",
    12: "skill_barb_combat",
}


def extract_variable_keys(
    props: list[tuple[object, object, object, object]],
    armor_table: dict,
    armor_code: str | None = None,
) -> list[str]:
    keys: set[str] = set()
    has_ed_def = False
    for code, par, mn, mx in props:
        if not code:
            continue
        c = str(code).strip().lower()
        if c == "ac%":
            has_ed_def = True
        if c == "randclassskill":
            keys.update(PROP_CODE_TO_STAT_KEYS["randclassskill"])
            continue
        if mn is None or mx is None:
            continue
        try:
            is_var = float(mn) != float(mx)
        except (TypeError, ValueError):
            is_var = str(mn) != str(mx)
        if not is_var:
            continue
        if c == "skilltab" and par is not None:
            try:
                sk = SKILLTAB_MAP.get(int(par))
                if sk:
                    keys.add(sk)
            except (TypeError, ValueError):
                pass
            continue
        if c in PROP_CODE_TO_STAT_KEYS:
            keys.update(PROP_CODE_TO_STAT_KEYS[c])

    # In D2R, armor items WITH fixed ac% spawn at maxac+1 (fixed defense);
    # armor items WITHOUT ac% roll random base defense when minac < maxac.
    if armor_code and armor_code in armor_table and not has_ed_def:
        a = armor_table[armor_code]
        minac, maxac = a.get("minac"), a.get("maxac")
        if isinstance(minac, (int, float)) and isinstance(maxac, (int, float)) and minac < maxac:
            keys.add("defense")

    return sorted(keys)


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

    db_out: dict[str, list[str]] = {}

    def record(raw_name: str, var_keys: list[str]) -> None:
        for nm in resolve_names(raw_name):
            slug = slugify(nm)
            if slug:
                db_out[slug] = sorted(set(db_out.get(slug, [])) | set(var_keys))

    for v in uniqueitems.values():
        if not isinstance(v, dict) or not v.get("index"):
            continue
        if v.get("enabled") == 0 or v.get("spawnable") == 0:
            if v.get("index") not in ("Hellfire Torch", "Annihilus", "Gheed's Fortune"):
                continue
        props = [(v.get(f"prop{i}"), v.get(f"par{i}"), v.get(f"min{i}"), v.get(f"max{i}")) for i in range(1, 13)]
        var_keys = extract_variable_keys(props, armor, armor_code=str(v.get("code") or ""))
        record(str(v["index"]).strip(), var_keys)

    for v in setitems.values():
        if not isinstance(v, dict) or not v.get("index"):
            continue
        props = [(v.get(f"prop{i}"), v.get(f"par{i}"), v.get(f"min{i}"), v.get(f"max{i}")) for i in range(1, 10)]
        var_keys = extract_variable_keys(props, armor, armor_code=str(v.get("item") or ""))
        record(str(v["index"]).strip(), var_keys)

    for k, v in runes.items():
        if not isinstance(v, dict) or not v.get("complete"):
            continue
        props = [(v.get(f"T1Code{i}"), v.get(f"T1Param{i}"), v.get(f"T1Min{i}"), v.get(f"T1Max{i}")) for i in range(1, 8)]
        var_keys = extract_variable_keys(props, armor, armor_code=None)
        rw_name = str(v.get("*Rune Name") or k).strip()
        record(rw_name, var_keys)
        if v.get("Name"):
            record(str(v["Name"]).strip(), var_keys)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(db_out, indent=2, sort_keys=True), encoding="utf-8")
    print(f"Wrote {len(db_out)} slugs to {OUT_PATH}")


if __name__ == "__main__":
    main()
