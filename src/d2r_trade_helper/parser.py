"""Diablo II: Resurrected item tooltip parser and Traderie URL/note builder."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from urllib.parse import quote

RUNES = {
    "el", "eld", "tir", "nef", "eth", "ith", "tal", "ral", "ort", "thul",
    "amn", "sol", "shael", "dol", "hel", "io", "lum", "ko", "fal", "lem",
    "pul", "um", "mal", "ist", "gul", "vex", "ohm", "lo", "sur", "ber",
    "jah", "cham", "zod",
}

KNOWN_RUNEWORDS = {
    "enigma", "infinity", "spirit", "call to arms", "grief", "heart of the oak",
    "insight", "fortitude", "chains of honor", "breath of the dying", "faith",
    "pride", "mosaic", "flickering flame", "cure", "hustle", "phoenix", "dream",
    "exile", "last wish", "treachery", "smoke", "stealth", "lore", "oath",
    "death", "beast", "doom", "rift", "crescent moon", "edge", "harmony",
    "leaf", "memory", "plague", "unbending will", "obsession", "mist",
    "metamorphosis", "bulwark", "hearth", "ground", "temper", "chaos", "fury",
    "hand of justice", "dragon", "ice", "wrath", "brand", "destruction",
    "bramble", "duress", "gloom", "stone", "prudence", "sanctuary", "splendor",
    "rhyme", "ancients' pledge", "white", "black", "king's grace", "honor",
    "passion", "voice of reason", "lawbringer", "kingslayer", "delirium",
    "bone", "enlightenment", "myth", "peace", "principle", "rain",
}

KNOWN_BASES = [
    # Charms / Jewelry
    "Small Charm", "Large Charm", "Grand Charm", "Jewel", "Ring", "Amulet",
    # Popular Shields
    "Monarch", "Sacred Targe", "Sacred Rondache", "Kurast Shield",
    "Zakarum Shield", "Vortex Shield", "Troll Nest", "Aegis", "Ward",
    # Popular Armors
    "Mage Plate", "Archon Plate", "Dusk Shroud", "Wyrmhide", "Scarab Husk",
    "Wire Fleece", "Great Hauberk", "Balrog Skin", "Hellforge Plate",
    "Kraken Shell", "Lacquered Plate", "Shadow Plate", "Sacred Armor",
    "Breast Plate", "Light Plate", "Cuirass", "Russet Armor",
    # Popular Helms & Circlets
    "Shako", "Diadem", "Tiara", "Coronet", "Circlet", "Corona", "Spired Helm",
    "Bone Visage", "Bone Helm", "Grim Helm", "Demonhead", "Grand Crown", "Death Mask",
    "Skull Cap", "Helm", "Full Helm", "Great Helm", "Crown", "Mask", "Casque", "Sallet",
    "Winged Helm", "War Hat", "Armet", "Giant Conch",
    "Slayer Guard", "Fury Visor", "Conqueror Crown", "Guardian Crown",
    "Totemic Mask", "Blood Spirit", "Earth Spirit", "Sky Spirit", "Antlers",
    # Popular Polearms & Spears
    "Giant Thresher", "Thresher", "Cryptic Axe", "Colossus Voulge",
    "Great Poleaxe", "Mancatcher", "War Pike", "Ghost Spear", "Matriarchal Pike",
    # Popular Weapons
    "Phase Blade", "Berserker Axe", "Crystal Sword", "Broad Sword", "Flail",
    "Scourge", "Caduceus", "Colossus Blade", "Colossus Sword", "Ettin Axe",
    "Grand Matron Bow", "Matriarchal Bow", "Hydra Bow", "Shadow Bow",
    "Ward Bow", "Diamond Bow", "Great Bow", "Crusader Bow", "Blade Bow", "Spider Bow",
    "Long Battle Bow", "Short Battle Bow", "Long War Bow", "Short War Bow",
    "Long Bow", "Short Bow", "Hunter's Bow", "Composite Bow", "Edge Bow", "Razor Bow",
    "Cedar Bow", "Double Bow", "Short Siege Bow", "Large Siege Bow", "Rune Bow", "Gothic Bow",
    "Greater Talons", "Runic Talons", "Suwayyah", "Scissors Suwayyah",
    "Feral Claws", "Dimensional Shard", "Eldritch Orb", "Swirling Crystal",
    "Unearthed Wand", "Lich Wand", "Bone Wand", "Archon Staff", "Gnarled Staff",
    # Gloves / Boots / Belts
    "Vampirebone Gloves", "Heavy Gloves", "Sharkskin Gloves", "Bramble Mitts",
    "Ogre Gauntlets", "Vambraces", "Chain Gloves", "Light Gauntlets",
    "Leather Gloves", "Gauntlets", "Demonhide Gloves", "War Gauntlets",
    "Boots", "Heavy Boots", "Chain Boots", "Light Plated Boots", "Greaves",
    "Demonhide Boots", "Sharkskin Boots", "Mesh Boots", "Battle Boots", "War Boots",
    "Wyrmhide Boots", "Scarabshell Boots", "Boneweave Boots", "Mirrored Boots", "Myrmidon Greaves",
    "Sash", "Light Belt", "Belt", "Heavy Belt", "Plated Belt",
    "Demonhide Sash", "Sharkskin Belt", "Mesh Belt", "Battle Belt", "War Belt",
    "Spiderweb Sash", "Vampirefang Belt", "Mithril Coil", "Troll Belt", "Colossus Girdle",
]

_KNOWN_BASES_SORTED = sorted(KNOWN_BASES, key=len, reverse=True)
_COMPACT_BASES = {re.sub(r"\s+", "", b.lower()): b for b in KNOWN_BASES}
_COMPACT_RUNEWORDS = {
    re.sub(r"[\s']+", "", rw.lower()): rw.title() for rw in KNOWN_RUNEWORDS
}

_STAT_STOP_PREFIXES = (
    "defense:", "chance to block:", "one-hand damage:", "two-hand damage:",
    "throw damage:", "smite damage:", "durability:", "required strength:",
    "required dexterity:", "required level:", "keep in ", "keep ln ",
    "can be inserted", "item level:", "weapons:", "armor:", "helms:", "shields:",
    "staff class", "mace class", "sword class", "axe class", "polearm class",
    "bow class", "claw class", "dagger class", "spear class", "scepter class",
    "wand class", "orb class", "javelin class", "amazon only", "sorceress only",
    "necromancer only", "paladin only", "barbarian only", "druid only",
    "assassin only", "ethereal", "socketed", "unidentified",
)

# D2R HUD/UI chrome noise lines that are never part of item name/stats
_UI_NOISE_PATTERNS = [
    re.compile(r"^(invent(ory)?|stash|shared|personal|horadric cube|mercenary)$", re.IGNORECASE),
    re.compile(r"^(mana|life)\s*:\s*\d+", re.IGNORECASE),
    re.compile(r"(ctrl|shift|alt)\s*[\+\-]?\s*(left|right)?\s*cl[i1l]ck", re.IGNORECASE),
    re.compile(r"h[oe0θ]ld\s+sh[i1l]ft.*c[o0θ][i1l]?mpare", re.IGNORECASE),
    re.compile(r"m[o0θ]ve\s+t[o0θ]\s+[i1l]nvent", re.IGNORECASE),
    re.compile(r"^\d[\d,\s]*$"),  # standalone gold numbers
]

# D2R Exocet small-caps words where OCR frequently inserts a space after the tall initial letter (e.g. "D Efense")
_EXOCET_JOIN_WORDS = {
    "defense", "durability", "required", "strength", "dexterity", "level",
    "damage", "enhanced", "chance", "block", "faster", "cast", "rate",
    "run", "walk", "hit", "recovery", "increased", "attack", "speed",
    "rating", "better", "magic", "items", "resistances", "resistance",
    "all", "life", "mana", "stamina", "maximum", "minimum", "socketed",
    "ethereal", "unidentified", "repaired", "skills", "levels", "attributes",
    "reduced", "enemy", "poison", "lightning", "cold", "fire", "physical",
    "energy", "vitality", "inventory", "bonus", "inserted", "getting",
    "greaves", "boots", "gloves", "gauntlets", "sash", "belt", "girdle",
    "helm", "armor", "shield", "charm", "ring", "amulet", "jewel", "rune",
    "monarch", "thresher", "shako", "plate", "shroud", "sword", "axe",
    "bow", "wand", "staff", "orb", "claw", "talons", "targe", "diadem",
    "tiara", "coronet", "circlet", "superior", "cannot", "character",
}

_SPLIT_INITIAL_RE = re.compile(r"\b([A-Za-z])\s+([A-Za-z]{2,})\b")

# Canonical D2R Set & top Unique names (for snapping OCR bleed-through on line 1)
CANONICAL_SET_AND_UNIQUE_NAMES: list[str] = [
    # Classic & Expansion Sets
    "Tancred's Skull", "Tancred's Weird", "Tancred's Hobnails", "Tancred's Spine", "Tancred's Crowbill",
    "Tal Rasha's Horadric Crest", "Tal Rasha's Guardianship", "Tal Rasha's Fine-Spun Cloth",
    "Tal Rasha's Adjudication", "Tal Rasha's Lidless Eye",
    "Immortal King's Will", "Immortal King's Soul Cage", "Immortal King's Detail",
    "Immortal King's Forge", "Immortal King's Pillar", "Immortal King's Stone Crusher",
    "Trang-Oul's Guise", "Trang-Oul's Scales", "Trang-Oul's Wing", "Trang-Oul's Claws", "Trang-Oul's Girth",
    "Aldur's Stony Gaze", "Aldur's Deception", "Aldur's Advance", "Aldur's Rhythm",
    "Natalya's Totem", "Natalya's Shadow", "Natalya's Soul", "Natalya's Mark",
    "Griswold's Valor", "Griswold's Heart", "Griswold's Honor", "Griswold's Redemption",
    "M'avina's True Sight", "M'avina's Embrace", "M'avina's Icy Clutch", "M'avina's Tenet", "M'avina's Caster",
    "Guillaume's Face", "Wilhelm's Pride", "Magnus' Skin", "Whitstan's Guard",
    "Laying of Hands", "Rite of Passage", "Credendum", "Dark Adherent", "Telling of Beads",
    "Sigon's Visor", "Sigon's Shelter", "Sigon's Guard", "Sigon's Gage", "Sigon's Sabot", "Sigon's Wrap",
    "Angelic Halo", "Angelic Wings", "Angelic Mantle", "Angelic Sickle",
    "Cathan's Seal", "Cathan's Sigil", "Cathan's Mesh", "Cathan's Visage", "Cathan's Rule",
    "Sander's Riprap", "Sander's Taboo", "Sander's Paragon", "Sander's Superstition",
    "Naj's Puzzler", "Naj's Light Plate", "Naj's Circlet",
    "Bul-Kathos' Sacred Charge", "Bul-Kathos' Tribal Guardian",
    "Cow King's Horns", "Cow King's Hide", "Cow King's Hooves",
    "Death's Hand", "Death's Guard", "Death's Touch",
    "Iratha's Coil", "Iratha's Cuff", "Iratha's Cord", "Iratha's Collar",
    "Isenhart's Case", "Isenhart's Horns", "Isenhart's Parry", "Isenhart's Lightbrand",
    "Milabrega's Orb", "Milabrega's Diadem", "Milabrega's Robe", "Milabrega's Rod",
    "Hsarus' Iron Heel", "Hsarus' Iron Stay", "Hsarus' Iron Fist",
    "Cleglaw's Pincers", "Cleglaw's Tooth", "Cleglaw's Claw",
    "Arctic Furs", "Arctic Binding", "Arctic Mitts", "Arctic Horn",
    "Vidala's Fetlock", "Vidala's Snare", "Vidala's Ambush", "Vidala's Barb",
    "Berserker's Headgear", "Berserker's Hauberk", "Berserker's Hatchet",
    "Infernal Cranium", "Infernal Sign", "Infernal Torch",
    "Civerb's Cudgel", "Civerb's Icon", "Civerb's Ward",
    "Hwanin's Splendor", "Hwanin's Refuge", "Hwanin's Blessing", "Hwanin's Justice",
    "Sazabi's Mental Sheath", "Sazabi's Ghost Liberator", "Sazabi's Cobalt Redeemer",
    "Dangoon's Teaching", "Haemosu's Adamant", "Ondal's Almighty", "Taebaek's Glory",
    # Popular D2R Uniques
    "Harlequin Crest", "Griffon's Eye", "Nightwing's Veil", "Andariel's Visage", "Vampire Gaze",
    "Crown of Ages", "Arreat's Face", "Jalal's Mane", "Kira's Guardian", "Crown of Thieves",
    "Peasant Crown", "Tarnhelm", "Valkyrie Wing", "Stealskull", "Giant Skull",
    "Skin of the Vipermagi", "Skullder's Ire", "Shaftstop", "Duriel's Shell", "Guardian Angel",
    "Ormus' Robes", "Arkaine's Valor", "Templar's Might", "Tyrael's Might", "Leviathan",
    "Herald of Zakarum", "Stormshield", "Homunculus", "Lidless Wall", "Moser's Blessed Circle",
    "Head Hunter's Glory", "Boneflame", "Darkforce Spawn", "Alma Negra", "Dragonscale",
    "Arachnid Mesh", "Thundergod's Vigor", "Verdungo's Hearty Cord", "String of Ears",
    "Razortail", "Goldwrap", "Snowclash", "Nosferatu's Coil", "Nightsmoke",
    "Magefist", "Chance Guards", "Dracul's Grasp", "Steelrend", "Frostburn", "Bloodfist",
    "Soul Drainer", "Lava Gout", "Ghoulhide", "Venom Grip",
    "War Traveler", "Gore Rider", "Sandstorm Trek", "Waterwalk", "Silkweave", "Marrowwalk",
    "Hotspur", "Goblin Toe", "Infernostride", "Shadow Dancer", "Tearhaunch",
    "The Stone of Jordan", "Bul-Kathos' Wedding Band", "Raven Frost", "Nagelring", "Dwarf Star",
    "Wisp Projector", "Nature's Peace", "Carrion Wind", "Manald Heal",
    "Mara's Kaleidoscope", "Highlord's Wrath", "The Cat's Eye", "Metalgrid", "Seraph's Hymn",
    "Atma's Scarab", "The Rising Sun", "Crescent Moon", "Saracen's Chance", "The Eye of Etlich",
    "The Oculus", "Death's Fathom", "Eschuta's Temper", "Death's Web", "Arm of King Leoric",
    "Titan's Revenge", "Thunderstroke", "Windforce", "Buriza-Do Kyanon", "Witchwild String",
    "The Reaper's Toll", "Tomb Reaver", "Bonehew", "Kelpie Snare", "Hone Sundan",
    "Wizardspike", "Ali Baba", "Blade of Ali Baba", "Gull", "Bartuc's Cut-Throat",
    "Shadow Killer", "Jade Talon", "Firelizard's Talons", "Lightsabre", "Azurewrath",
    "The Grandfather", "Doombringer", "Schaefer's Hammer", "Stormlash", "Heaven's Light",
    "Astreon's Iron Ward", "Ondal's Wisdom", "Mang Song's Lesson", "Ribcracker",
    "Annihilus", "Hellfire Torch", "Gheed's Fortune", "Rainbow Facet",
]
_CANONICAL_LOWER_MAP = {n.lower(): n for n in CANONICAL_SET_AND_UNIQUE_NAMES}


# Common Exocet font OCR confusions (number spacing first so word boundaries match)
_OCR_WORD_FIXES = [
    # Exocet crossed-O glyphs (Φ, θ, Θ, ⊕, Ø) -> '0' next to digits, 'o' inside letters
    (re.compile(r"(?<=\d)[ΦθΘ⊕ØoO]"), "0"),
    (re.compile(r"[ΦθΘ⊕Ø](?=\d)"), "0"),
    (re.compile(r"[ΦθΘ⊕Ø]"), "o"),
    # Exocet '1' / '0' inside leading '+...' stat numbers (e.g. "+Io%" -> "+10%", "+4 O" -> "+40")
    (re.compile(r"(?<=[:\+\-\s])[Il][oO0](?=[%\s]|$)"), "10"),
    (re.compile(r"(?<=[:\+\-\s])[Il](?=\d)"), "1"),
    (re.compile(r"(?<=\d)[Il](?=[\d%\s]|$)"), "1"),
    (re.compile(r"^\+\s*(\d)\s+([oO0])(?=[%\s]|$)"), r"+\g<1>0"),
    (re.compile(r"^\+\s*(\d)\s+(\d)"), r"+\1\2"),
    (re.compile(r"^\+\s*[il](\d)", re.IGNORECASE), r"+1\1"),
    (re.compile(r"^\+\s*(\d+)\s*([A-Za-z])"), r"+\1 \2"),
    (re.compile(r"\bt\?\s+", re.IGNORECASE), "to "),
    (re.compile(r"\bspee\s+d\b", re.IGNORECASE), "Speed"),
    (re.compile(r"\bd[a@][i1l]?m[i1l]?age\b", re.IGNORECASE), "Damage"),
    (re.compile(r"\blnventory\b", re.IGNORECASE), "Inventory"),
    (re.compile(r"\bchar[il1m]{1,3}\b", re.IGNORECASE), "Charm"),
    (re.compile(r"\bm[li1]?[a@]x[1il]mum\b", re.IGNORECASE), "Maximum"),
    (re.compile(r"\bstam[1il]na\b", re.IGNORECASE), "Stamina"),
]


@dataclass
class ParsedItem:
    name: str
    base_type: str
    rarity: str
    ethereal: bool = False
    sockets: int = 0
    stats: dict[str, str | int | list[str]] = field(default_factory=dict)
    traderie_search_term: str = ""
    traderie_url: str = ""
    summary_note: str = ""
    raw_text: str = ""


def _rejoin_exocet_splits(text: str) -> str:
    """Rejoin tall-initial small-caps splits like 'D EfensE:' -> 'DEfensE:'."""
    def _repl(m: re.Match[str]) -> str:
        joined = m.group(1) + m.group(2)
        if joined.lower() in _EXOCET_JOIN_WORDS:
            return joined
        return m.group(0)

    # Apply twice in case two adjacent split words share a boundary
    out = _SPLIT_INITIAL_RE.sub(_repl, text)
    return _SPLIT_INITIAL_RE.sub(_repl, out)


def _snap_canonical_name(name: str, rarity: str, all_lines: list[str]) -> str:
    """Snap noisy Exocet OCR titles (e.g. 'Tancred'Sfskurl') to clean Set/Unique names."""
    if rarity not in {"Set", "Unique"}:
        return name

    low_name = name.lower()
    if low_name in _CANONICAL_LOWER_MAP:
        return _CANONICAL_LOWER_MAP[low_name]

    # 1. For Set items, D2R prints every piece of the set cleanly in the lower section of the tooltip!
    if rarity == "Set" and len(all_lines) > 3:
        set_candidates: list[str] = []
        for ln in all_lines[2:]:
            if not _is_stat_line(ln) and len(ln) >= 5:
                cleaned = _clean_title(ln)
                if cleaned.lower() != low_name:
                    set_candidates.append(cleaned)
        if set_candidates:
            cand_map = {c.lower(): c for c in set_candidates}
            hits = difflib.get_close_matches(low_name, list(cand_map.keys()), n=1, cutoff=0.62)
            if hits:
                snapped = cand_map[hits[0]]
                # Also snap through canonical catalog if available (fixes capitalization/apostrophes)
                canon_hits = difflib.get_close_matches(
                    snapped.lower(), list(_CANONICAL_LOWER_MAP.keys()), n=1, cutoff=0.78
                )
                return _CANONICAL_LOWER_MAP[canon_hits[0]] if canon_hits else snapped

    # 2. Fuzzy match against canonical D2R Set & Unique catalog
    hits = difflib.get_close_matches(
        low_name, list(_CANONICAL_LOWER_MAP.keys()), n=1, cutoff=0.68
    )
    if hits:
        return _CANONICAL_LOWER_MAP[hits[0]]

    return name


def _normalize_ocr_line(text: str) -> str:
    s = re.sub(r"\s+", " ", text).strip()
    s = _rejoin_exocet_splits(s)
    for pat, repl in _OCR_WORD_FIXES:
        s = pat.sub(repl, s)
    return s


def _is_ui_noise(line: str) -> bool:
    s = line.strip()
    if not s:
        return True
    return any(p.search(s) for p in _UI_NOISE_PATTERNS)


def _clean_title(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip(" -|•.")
    # D2R Exocet font often OCRs as ALL CAPS or chaotic mixed caps ("RuGGEd LarGE Charm")
    words = []
    for w in text.split():
        lw = w.lower()
        if lw in {"of", "the", "to", "in", "and"} and words:
            words.append(lw)
        elif "'" in w:
            parts = w.split("'")
            words.append("'".join(p[0].upper() + p[1:].lower() if p else "" for p in parts))
        else:
            words.append(w[0].upper() + w[1:].lower() if w else w)
    return " ".join(words)


def _is_stat_line(line: str) -> bool:
    low = line.lower().strip()
    if not low:
        return True
    # No D2R item name or base type contains a colon (always a property like Defense:, Durability:, Required ...)
    if ":" in low:
        return True
    if "gain bonus" in low or "inventory to gain" in low:
        return True
    if low.startswith(("+", "-")):
        return True
    if re.match(r"^\d+%?\s", low):
        return True
    return any(low.startswith(prefix) for prefix in _STAT_STOP_PREFIXES)


def _find_known_base(text: str) -> str | None:
    low = text.lower()
    for base in _KNOWN_BASES_SORTED:
        if re.search(rf"\b{re.escape(base.lower())}\b", low):
            return base
    compact = re.sub(r"\s+", "", low)
    if compact in _COMPACT_BASES:
        return _COMPACT_BASES[compact]
    for base in _KNOWN_BASES_SORTED:
        b_compact = re.sub(r"\s+", "", base.lower())
        if len(b_compact) >= 5 and b_compact in compact:
            return base
    return None


def _normalize_known_base(text: str) -> str:
    compact = re.sub(r"\s+", "", text.lower())
    if compact in _COMPACT_BASES:
        return _COMPACT_BASES[compact]
    return text


def _match_runeword(text: str) -> str | None:
    compact = re.sub(r"[\s']+", "", text.lower())
    return _COMPACT_RUNEWORDS.get(compact)


def _is_rune_formula_line(line: str) -> bool:
    stripped = line.strip()
    if not (stripped.startswith("'") or stripped.endswith("'") or stripped.startswith('"')):
        return False
    inner = stripped.strip("'\"` ").lower()
    if len(inner) < 4:
        return False
    memo: dict[int, bool] = {}

    def can_split(idx: int) -> bool:
        if idx == len(inner):
            return True
        if idx in memo:
            return memo[idx]
        for end in range(idx + 2, min(len(inner), idx + 6) + 1):
            if inner[idx:end] in RUNES and can_split(end):
                memo[idx] = True
                return True
        memo[idx] = False
        return False

    return can_split(0)


def _extract_stats(lines: list[str]) -> tuple[dict[str, str | int | list[str]], bool, int]:
    stats: dict[str, str | int | list[str]] = {}
    ethereal = False
    sockets = 0
    skill_lines: list[str] = []

    for ln in lines:
        low = ln.lower()

        if "ethereal" in low:
            ethereal = True

        m = re.search(r"socketed\s*[\(\[]?\s*(\d)\s*[\)\]]?", low)
        if m:
            sockets = int(m.group(1))

        m = re.search(r"defense:\s*(\d+)", low)
        if m:
            stats["defense"] = int(m.group(1))

        m = re.search(r"^\+(\d+)\s*defense\b", low)
        if m:
            stats["plus_def"] = f"+{m.group(1)} Def"

        m = re.search(r"\+?(\d+)%\s*enhanced defense", low)
        if m:
            stats["ed_def"] = f"+{m.group(1)}% ED"

        m = re.search(r"\+?(\d+)%\s*enhanced damage", low)
        if m:
            stats["ed_dmg"] = f"+{m.group(1)}% EDmg"

        m = re.search(r"all resistances\s*\+(\d+)", low)
        if m:
            stats["all_res"] = f"+{m.group(1)} All Res"

        m = re.search(r"\+?(\d+)%\s*faster cast rate", low)
        if m:
            stats["fcr"] = f"{m.group(1)}% FCR"

        m = re.search(r"\+?(\d+)%\s*increased attack speed", low)
        if m:
            stats["ias"] = f"{m.group(1)}% IAS"

        m = re.search(r"\+?(\d+)%\s*faster run/walk", low)
        if m:
            stats["frw"] = f"{m.group(1)}% FRW"

        m = re.search(r"\+?(\d+)%\s*faster hit recovery", low)
        if m:
            stats["fhr"] = f"{m.group(1)}% FHR"

        m = re.search(r"(\d+)%\s*better chance of getting magic items", low)
        if m:
            stats["mf"] = f"{m.group(1)}% MF"

        m = re.search(r"\+(\d+)\s*to life", low)
        if m:
            stats["life"] = f"+{m.group(1)} Life"

        m = re.search(r"\+(\d+)\s*to mana", low)
        if m:
            stats["mana"] = f"+{m.group(1)} Mana"

        m = re.search(r"\+?(\d+)\s*maximum stamina", low)
        if m:
            stats["stamina"] = f"+{m.group(1)} Max Stamina"

        m = re.search(r"\+(\d+)\s*to minimum damage", low)
        if m:
            stats["min_dmg"] = f"+{m.group(1)} Min Dmg"

        m = re.search(r"\+(\d+)\s*to maximum damage", low)
        if m:
            stats["max_dmg"] = f"+{m.group(1)} Max Dmg"

        m = re.search(r"\+(\d+)\s*poison damage", low)
        if m:
            stats["poison_dmg"] = f"+{m.group(1)} Poison Dmg"

        m = re.search(r"(\d+)%\s*life stolen per hit", low)
        if m:
            stats["life_leech"] = f"{m.group(1)}% LL"

        m = re.search(r"(\d+)%\s*mana stolen per hit", low)
        if m:
            stats["mana_leech"] = f"{m.group(1)}% ML"

        m = re.search(r"\+(\d+)\s*to attack rating", low)
        if m:
            stats["ar"] = f"+{m.group(1)} AR"

        m = re.search(r"\+(\d+)\s*to strength", low)
        if m:
            stats["str"] = f"+{m.group(1)} Str"

        m = re.search(r"\+(\d+)\s*to dexterity", low)
        if m:
            stats["dex"] = f"+{m.group(1)} Dex"

        m = re.search(r"\+(\d+)\s*to all attributes", low)
        if m:
            stats["all_attr"] = f"+{m.group(1)} Attr"

        m = re.search(r"damage reduced by\s*(\d+%?)", low)
        if m:
            stats["dr"] = f"DR {m.group(1)}"

        m = re.search(r"-(\d+)%\s*to enemy\s+(\w+)\s+resistance", low)
        if m:
            stats["minus_res"] = f"-{m.group(1)}% Enemy {m.group(2).title()} Res"

        m = re.search(r"\+(\d+)%\s*to\s+(\w+)\s+skill damage", low)
        if m:
            stats["plus_elem"] = f"+{m.group(1)}% {m.group(2).title()} Dmg"

        m = re.search(r"(\+\d+\s+to\s+.*skill(?:s| levels)?(?:\s*\([^)]+\))?)", ln, re.IGNORECASE)
        if m:
            skill_lines.append(m.group(1).strip())

        m = re.search(r"required level:\s*(\d+)", low)
        if m:
            stats["req_lvl"] = int(m.group(1))

        m = re.search(r"required strength:\s*(\d+)", low)
        if m:
            stats["req_str"] = int(m.group(1))

        if "unidentified" in low:
            stats["unidentified"] = "Unid"

    if skill_lines:
        stats["skills"] = skill_lines

    return stats, ethereal, sockets


# Verified Traderie D2R numeric property IDs
TRADERIE_STAT_PROP_IDS: dict[str, int] = {
    "plus_def": 399,   # +X Defense
    "mana": 400,       # +X to Mana
    "sockets": 402,    # Socketed (X)
    "min_dmg": 416,    # +X to Minimum Damage
    "life": 418,       # +X to Life
    "ar": 423,         # +X to Attack Rating
    "ed_def": 425,     # +X% Enhanced Defense
    "dex": 429,        # +X to Dexterity
    "fhr": 430,        # +X% Faster Hit Recovery
    "str": 437,        # +X to Strength
    "all_res": 441,    # +X to All Resistances
    "max_dmg": 448,    # +X to Maximum Damage
    "stamina": 452,    # +X Maximum Stamina
    "ias": 457,        # +X% Increased Attack Speed
    "mf": 461,         # X% Better Chance of Getting Magic Items
    "life_leech": 462, # X% Life stolen per hit
    "mana_leech": 463, # X% Mana stolen per hit
    "frw": 480,        # +X% Faster Run/Walk
    "ed_dmg": 510,     # +X% Enhanced Damage
    "poison_dmg": 518, # +X poison damage over Y seconds
    "fcr": 520,        # +X% Faster Cast Rate
}

_PLATFORM_MAP = {
    "pc": "PC",
    "playstation": "playstation",
    "ps": "playstation",
    "xbox": "xbox",
    "switch": "switch",
}


def slugify_traderie_name(name: str) -> str:
    """Convert a D2R item name into a Traderie /product/<slug> path segment."""
    clean = name.strip().lower().replace("'", "").replace("\u2019", "")
    slug = re.sub(r"[^a-z0-9]+", "-", clean).strip("-")
    return slug


def _extract_first_int(value: object) -> int | None:
    if isinstance(value, int):
        return value
    m = re.search(r"(\d+)", str(value))
    return int(m.group(1)) if m else None


def build_traderie_search_url(search_term: str) -> str:
    clean = search_term.strip()
    if not clean:
        return "https://traderie.com/diablo2resurrected/products"
    return f"https://traderie.com/diablo2resurrected/products?search={quote(clean)}"


def _build_common_traderie_props(settings: dict[str, str] | None = None) -> list[tuple[str, str]]:
    cfg = settings or {}
    raw_platform = cfg.get("platform", "PC").strip()
    platform = _PLATFORM_MAP.get(raw_platform.lower(), raw_platform or "PC")
    mode = cfg.get("mode", "Softcore").strip().lower()
    if mode not in {"softcore", "hardcore"}:
        mode = "softcore"
    ladder_val = cfg.get("ladder", "Ladder").strip().lower()
    ladder = "false" if ("non" in ladder_val or ladder_val == "false") else "true"
    game_version = cfg.get("game_version", "reign of the warlock").strip().lower()

    params: list[tuple[str, str]] = [
        ("prop_Platform", platform),
        ("prop_Mode", mode),
        ("prop_Ladder", ladder),
    ]
    if game_version:
        params.append(("prop_Game version", game_version))
    return params


_PRICE_SHORTCUTS: dict[str, str] = {
    "pa": "perfect-amethyst",
    "pamethyst": "perfect-amethyst",
    "p amethyst": "perfect-amethyst",
    "pruby": "perfect-ruby",
    "p ruby": "perfect-ruby",
    "pskull": "perfect-skull",
    "p skull": "perfect-skull",
    "tkey": "key-of-terror",
    "hkey": "key-of-hate",
    "dkey": "key-of-destruction",
    "token": "token-of-absolution",
}

_NON_PRICE_WORDS = {"offer", "offers", "ask", "ask for offers", "free", "charsi", "tbd", "none", "?", "-"}


def asking_price_to_traderie_slug(asking_price: str) -> str:
    """Convert user-entered asking price (e.g. 'Ist', '2 Ber', 'Mal + Um') to a single Traderie item slug."""
    raw = (asking_price or "").strip()
    if not raw:
        return ""
    # Use only the first item if the user entered multiple (e.g. "Ist + Mal" or "Ist / Um")
    first = re.split(r"[,+/|]|\bor\b", raw, maxsplit=1, flags=re.IGNORECASE)[0].strip()
    # Strip leading quantity like "2 Ist" or "3x Ber" (Traderie URL supports qty=1 only)
    first = re.sub(r"^\d+\s*[xX]?\s*", "", first).strip()
    low = first.lower()
    if not low or low in _NON_PRICE_WORDS:
        return ""
    if low in RUNES:
        return f"{low}-rune"
    if low in _PRICE_SHORTCUTS:
        return _PRICE_SHORTCUTS[low]
    return slugify_traderie_name(first)


def _traderie_rarity_param(rarity: str, search_term: str) -> str | None:
    """Map D2R base-item rarity to Traderie's `prop_Rarity` parameter when applicable."""
    r = (rarity or "").strip().lower()
    term_low = (search_term or "").strip().lower()
    if r in {"rare", "crafted"}:
        return r
    # Magic charms don't use a Rarity filter on Traderie, whereas Magic weapons/armor/rings/amulets do
    if r == "magic" and "charm" not in term_low:
        return "magic"
    return None


def build_traderie_create_url(
    search_term: str,
    stats: dict[str, str | int | list[str]] | None = None,
    ethereal: bool = False,
    sockets: int = 0,
    rarity: str = "",
    settings: dict[str, str] | None = None,
    asking_price: str = "",
) -> str:
    """Build Traderie Create Listing URL with item, options, exact scanned stats, and asking price pre-filled.

    Traderie's /listings/create natively reads `item=<slug>`, `prop_Platform`, `prop_Mode`,
    `prop_Ladder`, `prop_Game version`, `prop_Rarity`, `prop_Ethereal`, `prop_Unidentified`, bare
    `prop_<stat_id>=<exact_value>`, and `price=<item-slug>` (single item, qty 1).
    """
    slug = slugify_traderie_name(search_term)
    if not slug:
        return "https://traderie.com/diablo2resurrected/listings/create"

    cfg = settings or {}
    params: list[tuple[str, str]] = [("item", slug)]
    params.extend(_build_common_traderie_props(cfg))

    rarity_val = _traderie_rarity_param(rarity, search_term)
    if rarity_val:
        params.append(("prop_Rarity", rarity_val))

    include_stats = cfg.get("include_stat_filters", "true").lower() == "true"
    if include_stats:
        if stats and stats.get("unidentified"):
            params.append(("prop_Unidentified", "true"))
        if ethereal:
            params.append(("prop_Ethereal", "true"))
        if sockets > 0 and rarity != "Runeword":
            sid = TRADERIE_STAT_PROP_IDS["sockets"]
            params.append((f"prop_{sid}", str(sockets)))
        if stats:
            for stat_key, prop_id in TRADERIE_STAT_PROP_IDS.items():
                if stat_key == "sockets" or stat_key not in stats:
                    continue
                num = _extract_first_int(stats[stat_key])
                if num is not None and num > 0:
                    params.append((f"prop_{prop_id}", str(num)))

    price_slug = asking_price_to_traderie_slug(asking_price)
    if price_slug:
        params.append(("price", price_slug))

    query = "&".join(f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in params)
    return f"https://traderie.com/diablo2resurrected/listings/create?{query}"


def build_traderie_url(
    search_term: str,
    stats: dict[str, str | int | list[str]] | None = None,
    ethereal: bool = False,
    sockets: int = 0,
    rarity: str = "",
    settings: dict[str, str] | None = None,
) -> str:
    """Build a direct, pre-filtered Traderie /product/<slug> URL with platform/mode/ladder/version/stat filters."""
    slug = slugify_traderie_name(search_term)
    if not slug:
        return "https://traderie.com/diablo2resurrected/products"

    cfg = settings or {}
    params = _build_common_traderie_props(cfg)

    rarity_val = _traderie_rarity_param(rarity, search_term)
    if rarity_val:
        params.append(("prop_Rarity", rarity_val))

    include_stats = cfg.get("include_stat_filters", "true").lower() == "true"
    use_max = cfg.get("use_stat_max", "true").lower() == "true"
    tol_mode = cfg.get("stat_tolerance_mode", "percent").strip().lower()
    default_tol = "10" if tol_mode == "percent" else "2"
    try:
        tolerance = max(0, int(cfg.get("stat_tolerance", default_tol)))
    except (TypeError, ValueError):
        tolerance = 10 if tol_mode == "percent" else 2

    if include_stats:
        if ethereal:
            params.append(("prop_Ethereal", "true"))
        if sockets > 0 and rarity != "Runeword":
            # Sockets are always exact (e.g. 4os stays 4..4 even when stat tolerance > 0)
            sid = TRADERIE_STAT_PROP_IDS["sockets"]
            params.append((f"prop_{sid}Min", str(sockets)))
            if use_max:
                params.append((f"prop_{sid}Max", str(sockets)))
        if stats:
            for stat_key, prop_id in TRADERIE_STAT_PROP_IDS.items():
                if stat_key == "sockets" or stat_key not in stats:
                    continue
                num = _extract_first_int(stats[stat_key])
                if num is not None and num > 0:
                    if tolerance == 0:
                        delta = 0
                    elif tol_mode == "percent":
                        delta = max(1, int(round(num * tolerance / 100.0)))
                    else:
                        delta = tolerance
                    min_val = max(1, num - delta)
                    max_val = num + delta
                    params.append((f"prop_{prop_id}Min", str(min_val)))
                    if use_max:
                        params.append((f"prop_{prop_id}Max", str(max_val)))

    query = "&".join(f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in params)
    return f"https://traderie.com/diablo2resurrected/product/{slug}?{query}"


def parse_tooltip_lines(raw_lines: list[str], detected_rarity: str = "Normal") -> ParsedItem:
    """Parse OCR lines from a D2R item tooltip into structured trade data."""
    normalized = [_normalize_ocr_line(ln) for ln in raw_lines if ln and ln.strip()]
    lines = [ln for ln in normalized if not _is_ui_noise(ln)]
    raw_text = "\n".join(lines)

    if not lines:
        return ParsedItem(
            name="Unknown Item",
            base_type="",
            rarity=detected_rarity,
            traderie_search_term="",
            traderie_url="https://traderie.com/diablo2resurrected/products",
            summary_note="Unknown Item",
            raw_text="",
        )

    stats, ethereal, sockets = _extract_stats(lines)

    # Check if this is a Rune (e.g., "Ber Rune" or OCR-merged "BERRUNE")
    first_clean = _clean_title(lines[0])
    rune_match = re.match(r"^([A-Za-z]+)\s*rune$", first_clean, re.IGNORECASE)
    if rune_match and rune_match.group(1).lower() in RUNES:
        rune_name = f"{rune_match.group(1).title()} Rune"
        return ParsedItem(
            name=rune_name,
            base_type="Rune",
            rarity="Rune",
            stats=stats,
            traderie_search_term=rune_name,
            traderie_url=build_traderie_url(rune_name),
            summary_note=rune_name,
            raw_text=raw_text,
        )

    # Single-line headers for Magic, Normal, Socketed; 2-line headers for Unique, Set, Rare, Crafted, Runeword
    max_header_lines = 1 if detected_rarity in {"Magic", "Normal", "Socketed"} else 2
    header_lines: list[str] = []
    has_rune_formula = False
    for ln in lines[:4]:
        if _is_rune_formula_line(ln):
            has_rune_formula = True
            break
        if _is_stat_line(ln):
            break
        header_lines.append(_clean_title(ln))
        if len(header_lines) >= max_header_lines:
            # Keep scanning up to line 4 only to detect a runeword formula line
            continue

    if not header_lines:
        header_lines = [first_clean]

    name = header_lines[0]
    base_type = _normalize_known_base(header_lines[1]) if len(header_lines) >= 2 else ""

    matched_rw = _match_runeword(name)
    rarity = detected_rarity
    if has_rune_formula or matched_rw:
        rarity = "Runeword"
        if matched_rw:
            name = matched_rw
        if not base_type and len(lines) >= 2 and not _is_stat_line(lines[1]):
            base_type = _normalize_known_base(_clean_title(lines[1]))
    elif rarity == "Normal" and (sockets > 0 or ethereal):
        rarity = "Socketed"

    # Snap noisy Set/Unique line-1 titles (e.g. when 'INVENTORY' bleeds behind the green title)
    name = _snap_canonical_name(name, rarity, lines)

    # Infer base_type when not on line 2 (Magic items, Superior/Normal bases, etc.)
    if not base_type:
        found = _find_known_base(name)
        if found:
            base_type = found
        elif rarity in {"Normal", "Socketed"}:
            stripped = re.sub(
                r"^(Superior|Low Quality|Cracked|Crude|Damaged)\s+",
                "",
                name,
                flags=re.IGNORECASE,
            ).strip()
            base_type = _normalize_known_base(stripped)

    # For Rare / Crafted items, line 1 is a random flavor name ("Dread Nock", "Grim Circle")
    # and line 2 is the actual item base ("Long Battle Bow", "Ring") — use the real base as item name!
    if rarity in {"Rare", "Crafted"} and base_type:
        name = base_type

    # Choose optimal Traderie search query by rarity
    if rarity in {"Unique", "Set", "Runeword"}:
        search_term = name
    elif rarity in {"Rare", "Crafted", "Magic"}:
        search_term = base_type or _find_known_base(raw_text) or name
    elif rarity in {"Socketed", "Normal"}:
        search_term = base_type or name
    else:
        search_term = name

    traderie_url = build_traderie_url(
        search_term=search_term,
        stats=stats,
        ethereal=ethereal,
        sockets=sockets,
        rarity=rarity,
    )

    # Build concise, ready-to-paste Traderie listing note
    note_parts: list[str] = []
    prefix_tags: list[str] = []
    if ethereal:
        prefix_tags.append("Eth")
    if sockets > 0 and rarity != "Runeword":
        prefix_tags.append(f"{sockets}os")

    title_str = name
    if base_type and base_type.lower() not in name.lower():
        title_str = f"{name} ({base_type})"
    if stats.get("unidentified"):
        title_str = f"{title_str} (Unid)"
    if prefix_tags:
        title_str = f"{' '.join(prefix_tags)} {title_str}"
    note_parts.append(title_str)

    stat_bits: list[str] = []
    if "skills" in stats:
        for sk in stats["skills"][:2]:  # type: ignore[index]
            stat_bits.append(str(sk))
    for key in (
        "ed_dmg", "ed_def", "fcr", "ias", "frw", "fhr",
        "all_res", "mf", "minus_res", "plus_elem",
        "all_attr", "min_dmg", "max_dmg", "poison_dmg",
        "ar", "life_leech", "mana_leech",
        "life", "mana", "stamina", "str", "dex", "dr",
    ):
        if key in stats:
            stat_bits.append(str(stats[key]))
    if "defense" in stats and not stat_bits:
        stat_bits.append(f"{stats['defense']} Def")

    if stat_bits:
        note_parts.append(", ".join(stat_bits[:6]))

    summary_note = " | ".join(note_parts)

    return ParsedItem(
        name=name,
        base_type=base_type,
        rarity=rarity,
        ethereal=ethereal,
        sockets=sockets,
        stats=stats,
        traderie_search_term=search_term,
        traderie_url=traderie_url,
        summary_note=summary_note,
        raw_text=raw_text,
    )
