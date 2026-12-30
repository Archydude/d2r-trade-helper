"""Build src/d2r_trade_helper/data/d2r_locales.json from official vanilla D2R 13-locale CASC string tables.

Run manually whenever a new D2R patch adds items or modifiers:
    uv run python scripts/build_d2r_locales.py
"""

from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path

CASC_BASE_URL = "https://raw.githubusercontent.com/locbones/D2RLAN-WPF/main/src/D2RLAN/D2RLAN/Resources/CASC"
OUT_PATH = Path(__file__).resolve().parents[1] / "src" / "d2r_trade_helper" / "data" / "d2r_locales.json"

ALL_LOCALES = [
    "enUS", "deDE", "frFR", "itIT", "esES", "esMX", "ptBR",
    "plPL", "ruRU", "koKR", "jaJP", "zhTW", "zhCN",
]
NON_EN_LOCALES = [loc for loc in ALL_LOCALES if loc != "enUS"]

# Blizzard CASC grammatical gender/number prefixes like [fs], [ms], [ns], [fp], [mp] and ÿc color codes
_GENDER_TAG_RE = re.compile(r"\[(?:fs|ms|ns|fp|mp|f|m|n|p|s)\]", re.IGNORECASE)
_COLOR_TAG_RE = re.compile(r"ÿc[0-9a-zA-Z:;<>./+=-]")
_MULTI_SPACE_RE = re.compile(r"\s+")

# Exact keys from item-modifiers.json that correspond to parser-extracted tooltip lines
MODIFIER_KEYS: set[str] = {
    "Socketable",
    "ItemStats1b",   # Unidentified
    "ItemStats1d",   # Durability: %i of %i
    "ItemStats1e",   # Required Strength: %d
    "ItemStats1f",   # Required Dexterity: %d
    "ItemStats1h",   # Defense: %d
    "ItemStats1i",   # Quantity: %d of %d
    "ItemStats1l",   # One-Hand Damage: %d to %d
    "ItemStats1m",   # Two-Hand Damage: %d to %d
    "ItemStats1n",   # Throw Damage: %d
    "ItemStats1p",   # Required Level: %d
    "ModStr1a",      # %+d to Strength
    "ModStr1b",      # %+d to Dexterity
    "ModStr1c",      # %+d to Vitality
    "ModStr1d",      # %+d to Energy
    "ModStr1e",      # %+d to Mana
    "ModStr1f",      # %+d to Maximum Damage
    "ModStr1g",      # %+d to Minimum Damage
    "ModStr1h",      # %+d to Attack Rating
    "ModStr1i",      # %+d Defense
    "ModStr1j",      # Fire Resist %+d%%
    "ModStr1k",      # Cold Resist %+d%%
    "ModStr1l",      # Lightning Resist %+d%%
    "ModStr1m",      # Magic Resist %+d%%
    "ModStr1n",      # Poison Resist %+d%%
    "ModStr1o",      # %+d to Maximum Fire Damage
    "ModStr1p",      # %+d to Minimum Fire Damage
    "ModStr1q",      # %+d to Maximum Lightning Damage
    "ModStr1r",      # %+d to Minimum Lightning Damage
    "ModStr1s",      # %+d to Maximum Cold Damage
    "ModStr1t",      # %+d to Minimum Cold Damage
    "ModStr1u",      # %+d to Life
    "ModStr1x",      # %d%% Better Chance of Getting Magic Items
    "ModStr2i",      # Increase Maximum Durability %d%%
    "ModStr2t",      # Magic Damage Reduced by %d
    "ModStr2u",      # Damage Reduced by %d
    "ModStr2uPercent",  # Damage Reduced by %d%%
    "Modstr2v",      # %+d%% Enhanced Defense
    "ModStr2y",      # %d%% Mana stolen per hit
    "ModStr2z",      # %d%% Life stolen per hit
    "ModStr3a",      # %+d to Amazon Skill Levels
    "ModStr3b",      # %+d to Paladin Skill Levels
    "ModStr3c",      # %+d to Necromancer Skill Levels
    "ModStr3d",      # %+d to Sorceress Skill Levels
    "ModStr3e",      # %+d to Barbarian Skill Levels
    "ModStr3f",      # %+d to Light Radius
    "ModStr3j",      # Attacker Takes Lightning Damage of %d
    "ModStr3k",      # %+d to All Skills
    "ModStr3r",      # Poison Length Reduced by %d%%
    "ModStr4f",      # %+d%% Damage to Undead
    "ModStr4m",      # %+d%% Increased Attack Speed
    "ModStr4p",      # %+d%% Faster Hit Recovery
    "ModStr4s",      # %+d%% Faster Run/Walk
    "ModStr4v",      # %+d%% Faster Cast Rate
    "ModStr5c",      # %+d%% Chance of Crushing Blow
    "ModStr5d",      # %+d Maximum Stamina
    "ModStr6a",      # %+d Defense vs. Missile
    "ModStr6d",      # Hit Blinds Target
    "ModStre8a",     # %+d to Druid Skill Levels
    "ModStre8b",     # %+d to Assassin Skill Levels
    "ModStre9i",     # Increased Stack Size
    "ModStre9t",     # Repairs %d durability per second
    "ModStre9u",     # Repairs %d durability in %d seconds
    "Moditem2allattrib",     # %+d to all Attributes
    "Moditemenrescoldsk",    # -%d%% to Enemy Cold Resistance
    "Moditemenresfiresk",    # -%d%% to Enemy Fire Resistance
    "Moditemenresltngsk",    # -%d%% to Enemy Lightning Resistance
    "Moditemenrespoissk",    # -%d%% to Enemy Poison Resistance
    "ModitemdamFiresk",      # %+d%% to Fire Skill Damage
    "ModitemdamColdsk",      # %+d%% to Cold Skill Damage
    "ModitemdamLtngsk",      # %+d%% to Lightning Skill Damage
    "ModitemdamPoissk",      # %+d%% to Poison Skill Damage
    "strModEnhancedDamage",      # %+d%% Enhanced Damage
    "strModAllResistances",      # All Resistances %+d
    "strModAllSkillLevels",      # %+d to All Skill Levels
    "strModFireDamage",          # %+d fire damage
    "strModFireDamageRange",     # Adds %d-%d fire damage
    "strModColdDamage",          # %+d cold damage
    "strModColdDamageRange",     # Adds %d-%d cold damage
    "strModLightningDamage",     # %+d lightning damage
    "strModLightningDamageRange",  # Adds %d-%d lightning damage
    "strModPoisonDamage",        # %+d poison damage over %d seconds
    "strModPoisonDamageRange",   # Adds %d-%d poison damage over %d seconds
    "StrSklTabItem1",            # %+d to Javelin and Spear Skills
    "StrSklTabItem2",            # %+d to Passive and Magic Skills
    "StrSklTabItem3",            # %+d to Bow and Crossbow Skills
    "StrSklTabItem6",            # %+d to Combat Skills
    "StrSklTabItem11",           # %+d to Combat Skills
    "strethereal",               # Ethereal (Cannot be Repaired)
    "strItemModEtherealSocketed",  # Ethereal (Cannot be Repaired), Socketed (%i)
    "strGemPlace1",              # Can Be Inserted in Socketed
}

CLASS_ONLY_KEYS: set[str] = {
    "AmaOnly", "SorOnly", "NecOnly", "PalOnly", "BarOnly", "DruOnly", "AssOnly",
}


def fetch_json(filename: str) -> list[dict]:
    req = urllib.request.Request(
        f"{CASC_BASE_URL}/{filename}",
        headers={"User-Agent": "d2r-trade-helper"},
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8-sig"))


def clean_casc_text(raw: str) -> str:
    txt = _COLOR_TAG_RE.sub("", raw or "")
    txt = _GENDER_TAG_RE.sub("", txt)
    # Collapse internal newlines to spaces only if single-line label; preserve first meaningful line for multi-line tooltips
    txt = txt.replace("\r", "")
    if "\n" in txt:
        txt = " ".join(part.strip() for part in txt.splitlines() if part.strip())
    return _MULTI_SPACE_RE.sub(" ", txt).strip()


def main() -> None:
    from d2r_trade_helper.parser import KNOWN_BASES

    known_bases_lower = {b.lower(): b for b in KNOWN_BASES}

    print("Fetching vanilla 13-locale D2R CASC strings...")
    item_names = fetch_json("item-names.json")
    item_runes = fetch_json("item-runes.json")
    item_modifiers = fetch_json("item-modifiers.json")

    items_by_locale: dict[str, dict[str, str]] = {loc: {} for loc in NON_EN_LOCALES}
    bases_by_locale: dict[str, list[list[str]]] = {loc: [] for loc in NON_EN_LOCALES}
    modifiers_by_locale: dict[str, list[list[str]]] = {loc: [] for loc in NON_EN_LOCALES}
    class_tags_by_locale: dict[str, dict[str, str]] = {loc: {} for loc in NON_EN_LOCALES}

    # 1. Item names, base types, runes, and Runewords
    seen_base_pairs: dict[str, set[tuple[str, str]]] = {loc: set() for loc in NON_EN_LOCALES}
    for source in (item_names, item_runes):
        for entry in source:
            en = clean_casc_text(str(entry.get("enUS") or ""))
            if not en or len(en) > 80 or "%" in en:
                continue
            canonical_base = known_bases_lower.get(en.lower())
            for loc in NON_EN_LOCALES:
                loc_val = clean_casc_text(str(entry.get(loc) or ""))
                if not loc_val or loc_val.lower() == en.lower():
                    continue
                # Preserve first (typically more canonical) mapping on collision
                items_by_locale[loc].setdefault(loc_val.lower(), en)
                if canonical_base:
                    pair = (loc_val.lower(), canonical_base)
                    if pair not in seen_base_pairs[loc]:
                        seen_base_pairs[loc].add(pair)
                        bases_by_locale[loc].append([loc_val.lower(), canonical_base])

    # Sort localized base substrings longest-first so compound bases match before short ones
    for loc in NON_EN_LOCALES:
        bases_by_locale[loc].sort(key=lambda pair: len(pair[0]), reverse=True)

    # 2. Modifier templates & Class-Only tags
    seen_mod_pairs: dict[str, set[tuple[str, str]]] = {loc: set() for loc in NON_EN_LOCALES}
    for entry in item_modifiers:
        key = str(entry.get("Key") or "")
        en = clean_casc_text(str(entry.get("enUS") or ""))
        if not en:
            continue
        if key in CLASS_ONLY_KEYS:
            for loc in NON_EN_LOCALES:
                loc_val = clean_casc_text(str(entry.get(loc) or ""))
                if loc_val and loc_val.lower() != en.lower():
                    class_tags_by_locale[loc][loc_val.lower()] = en
            continue
        if key not in MODIFIER_KEYS:
            continue
        for loc in NON_EN_LOCALES:
            loc_val = clean_casc_text(str(entry.get(loc) or ""))
            if not loc_val or loc_val.lower() == en.lower():
                continue
            pair = (loc_val, en)
            if pair not in seen_mod_pairs[loc]:
                seen_mod_pairs[loc].add(pair)
                modifiers_by_locale[loc].append([loc_val, en])

    # Sort modifier templates longest-first (more specific templates match before shorter substrings)
    for loc in NON_EN_LOCALES:
        modifiers_by_locale[loc].sort(key=lambda pair: len(pair[0]), reverse=True)

    payload = {
        "locales": ALL_LOCALES,
        "items": items_by_locale,
        "bases": bases_by_locale,
        "modifiers": modifiers_by_locale,
        "class_tags": class_tags_by_locale,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    size_kb = OUT_PATH.stat().st_size / 1024
    print(f"Wrote {OUT_PATH} ({size_kb:.1f} KB)")
    for loc in NON_EN_LOCALES:
        print(
            f"  {loc}: items={len(items_by_locale[loc])}, "
            f"bases={len(bases_by_locale[loc])}, "
            f"modifiers={len(modifiers_by_locale[loc])}, "
            f"class_tags={len(class_tags_by_locale[loc])}"
        )


if __name__ == "__main__":
    main()
