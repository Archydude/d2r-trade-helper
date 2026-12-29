"""Diablo II: Resurrected item tooltip parser and Traderie URL/note builder."""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from .skins import get_variant_spec

_VARIABLE_STATS_PATH = Path(__file__).resolve().parent / "data" / "variable_stats.json"
_VARIABLE_STATS_DB: dict[str, frozenset[str]] | None = None


def get_variable_stat_keys(slug: str, rarity: str) -> frozenset[str] | None:
    """Return the set of genuinely rollable (variable) stat keys for a D2R Unique, Set, or Runeword.

    Returns None for Magic/Rare/Crafted/Normal/Socketed items (where all affixes are variable)
    or for items not present in the offline D2R data table (safe fallback: include all scanned stats).
    """
    if (rarity or "").strip() not in {"Unique", "Set", "Runeword"}:
        return None
    global _VARIABLE_STATS_DB
    if _VARIABLE_STATS_DB is None:
        try:
            raw = json.loads(_VARIABLE_STATS_PATH.read_text(encoding="utf-8"))
            _VARIABLE_STATS_DB = {k: frozenset(v) for k, v in raw.items() if isinstance(v, list)}
        except Exception:
            _VARIABLE_STATS_DB = {}
    return _VARIABLE_STATS_DB.get((slug or "").strip().lower())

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
    "Buckler", "Small Shield", "Large Shield", "Kite Shield", "Tower Shield",
    "Gothic Shield", "Bone Shield", "Spiked Shield", "Grim Shield", "Barbed Shield",
    # Popular Armors
    "Mage Plate", "Archon Plate", "Dusk Shroud", "Wyrmhide", "Scarab Husk",
    "Wire Fleece", "Great Hauberk", "Balrog Skin", "Hellforge Plate",
    "Kraken Shell", "Lacquered Plate", "Shadow Plate", "Sacred Armor",
    "Breast Plate", "Light Plate", "Cuirass", "Russet Armor",
    "Quilted Armor", "Leather Armor", "Hard Leather Armor", "Studded Leather",
    "Ring Mail", "Scale Mail", "Chain Mail", "Splint Mail", "Plate Mail",
    "Field Plate", "Gothic Plate", "Full Plate Mail", "Ancient Armor",
    # Popular Helms & Circlets
    "Shako", "Diadem", "Tiara", "Coronet", "Circlet", "Corona", "Spired Helm",
    "Bone Visage", "Bone Helm", "Grim Helm", "Demonhead", "Grand Crown", "Death Mask",
    "Cap", "Skull Cap", "Helm", "Full Helm", "Great Helm", "Crown", "Mask", "Casque", "Sallet",
    "Winged Helm", "War Hat", "Armet", "Giant Conch", "Basinet",
    "Slayer Guard", "Fury Visor", "Conqueror Crown", "Guardian Crown",
    "Totemic Mask", "Blood Spirit", "Earth Spirit", "Sky Spirit", "Antlers",
    # Popular Polearms & Spears
    "Giant Thresher", "Thresher", "Cryptic Axe", "Colossus Voulge",
    "Great Poleaxe", "Mancatcher", "War Pike", "Ghost Spear", "Matriarchal Pike",
    "Matriarchal Spear", "Scythe", "Voulge", "Bardiche", "Halberd", "War Scythe",
    "Bill", "Battle Scythe", "Partizan", "Grim Scythe", "Brandistock", "Trident",
    # Popular Weapons
    "Phase Blade", "Berserker Axe", "Crystal Sword", "Broad Sword", "Flail",
    "Scourge", "Caduceus", "Colossus Blade", "Colossus Sword", "Ettin Axe",
    "Decapitator", "Glorious Axe", "Champion Axe", "Silver-Edged Axe", "War Spike",
    "Small Crescent", "Feral Axe", "Ancient Axe", "Battle Axe", "Great Axe",
    "Dimensional Blade", "Executioner Sword", "Zweihander", "Champion Sword",
    "Highland Blade", "Balrog Blade", "Conquest Sword", "Cryptic Sword", "Mythical Sword",
    "Grand Matron Bow", "Matriarchal Bow", "Hydra Bow", "Shadow Bow",
    "Ward Bow", "Diamond Bow", "Great Bow", "Crusader Bow", "Blade Bow", "Spider Bow",
    "Long Battle Bow", "Short Battle Bow", "Long War Bow", "Short War Bow",
    "Long Bow", "Short Bow", "Hunter's Bow", "Composite Bow", "Edge Bow", "Razor Bow",
    "Cedar Bow", "Double Bow", "Short Siege Bow", "Large Siege Bow", "Rune Bow", "Gothic Bow",
    "Stag Bow", "Reflex Bow", "Ashwood Bow", "Ceremonial Bow",
    "Javelin", "Pilum", "Short Spear", "Glaive", "Throwing Spear",
    "War Javelin", "Great Pilum", "Simbilan", "Spiculum", "Harpoon",
    "Hyperion Javelin", "Stygian Pilum", "Balrog Spear", "Ghost Glaive", "Winged Harpoon",
    "Maiden Javelin", "Ceremonial Javelin", "Matriarchal Javelin",
    "Greater Talons", "Runic Talons", "Suwayyah", "Scissors Suwayyah",
    "Feral Claws", "Dimensional Shard", "Eldritch Orb", "Swirling Crystal",
    "Unearthed Wand", "Lich Wand", "Bone Wand",
    "Short Staff", "Long Staff", "Gnarled Staff", "Battle Staff", "War Staff",
    "Cedar Staff", "Gothic Staff", "Rune Staff", "Archon Staff", "Elder Staff", "Shillelagh",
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

_GEM_RE = re.compile(
    r"^(?:(chipped|flawed|flawless|perfect)\s+)?(ruby|sapphire|topaz|emerald|diamond|amethyst|skull)$",
    re.IGNORECASE,
)


def _exocet_o_norm(text: str) -> str:
    """Normalize Exocet '⊕' confusions ('e' <-> 'o', punctuation/spaces stripped) for fuzzy lookup."""
    s = re.sub(r"[^a-z0-9]", "", text.lower())
    return s.replace("e", "o")


def _exocet_no_o(text: str) -> str:
    """Skeleton with 'o' removed — recovers words like 'Bts' -> 'Boots' where OCR dropped Exocet '⊕'."""
    s = re.sub(r"[^a-z0-9]", "", text.lower())
    return s.replace("o", "")


_BASE_BY_EO_NORM: dict[str, str] = {}
_BASE_BY_NO_O: dict[str, list[str]] = {}
for _b in KNOWN_BASES:
    _BASE_BY_EO_NORM.setdefault(_exocet_o_norm(_b), _b)
    _BASE_BY_NO_O.setdefault(_exocet_no_o(_b), []).append(_b)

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
    re.compile(r"^sell\s+value\s*:", re.IGNORECASE),
    re.compile(r"^eligible\s+for\s+chronicle$", re.IGNORECASE),
    re.compile(r"\bctrl\s*\+", re.IGNORECASE),
    re.compile(r"(ctrl|shift|alt)\s*[\+\-]?\s*(left|right)?\s*cl[i1l]ck", re.IGNORECASE),
    re.compile(r"(left|right)\s*c[il1]{1,2}ck\s+t[oe0θ]", re.IGNORECASE),
    re.compile(r"h[oe0θ]ld\s+sh[i1l]ft.*c[o0θ]m?[i1l]?m?[i1l]?p[a@]re", re.IGNORECASE),
    re.compile(r"m[il1]?[oe0θ]ve\s+t[oe0θ]\s+([i1l]nvent|h[oe0θ]radric|stash|cube)", re.IGNORECASE),
    re.compile(r"h[oe0θ]radric\s+cube", re.IGNORECASE),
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
    # Popular D2R Uniques (Normal, Exceptional & Elite)
    "Biggin's Bonnet", "Tarnhelm", "Coif of Glory", "Duskdeep", "Wormskull", "Howltusk",
    "Undead Crown", "The Face of Horror", "Harlequin Crest", "Griffon's Eye", "Nightwing's Veil",
    "Andariel's Visage", "Vampire Gaze", "Crown of Ages", "Arreat's Face", "Jalal's Mane",
    "Kira's Guardian", "Crown of Thieves", "Peasant Crown", "Valkyrie Wing", "Stealskull",
    "Giant Skull", "Rockstopper", "Blackhorn's Face", "Darksight Helm", "Veil of Steel",
    "Greyform", "Blinkbat's Form", "The Centurion", "Twitchthroe", "Darkglow", "Hawkmail",
    "Sparking Mail", "Venom Ward", "Iceblink", "Boneflesh", "Rockfleece", "Rattlecage",
    "Goldskin", "Silks of the Victor", "Heavenly Garb", "Skin of the Vipermagi", "Skullder's Ire",
    "Shaftstop", "Duriel's Shell", "Guardian Angel", "Ormus' Robes", "Arkaine's Valor",
    "Templar's Might", "Tyrael's Might", "Leviathan", "Que-Hegan's Wisdom", "Atma's Wail",
    "Black Hades", "Corpsemourn", "Crow Caw", "Gladiator's Bane", "Iron Pelt", "Spirit Shroud",
    "Pelta Lunata", "Umbral Disk", "Stormguild", "Wall of the Eyeless", "Bverrit Keep",
    "The Ward", "Swordback Hold", "Steelclash", "Herald of Zakarum", "Stormshield", "Homunculus",
    "Lidless Wall", "Moser's Blessed Circle", "Head Hunter's Glory", "Boneflame", "Darkforce Spawn",
    "Alma Negra", "Dragonscale", "Visceratuant", "Lance Guard", "Tiamat's Rebuke", "Gerke's Sanctuary",
    "Lenymo", "Snakecord", "Nightsmoke", "Goldwrap", "Bladebuckle", "Arachnid Mesh",
    "Thundergod's Vigor", "Verdungo's Hearty Cord", "String of Ears", "Razortail", "Snowclash",
    "Nosferatu's Coil", "Gloom's Trap",
    "The Hand of Broc", "Bloodfist", "Chance Guards", "Magefist", "Frostburn", "Dracul's Grasp",
    "Steelrend", "Soul Drainer", "Lava Gout", "Ghoulhide", "Venom Grip", "Hellmouth", "Gravepalm",
    "Hotspur", "Gorefoot", "Treads of Cthon", "Goblin Toe", "Tearhaunch", "War Traveler",
    "Gore Rider", "Sandstorm Trek", "Waterwalk", "Silkweave", "Marrowwalk", "Infernostride",
    "Shadow Dancer",
    "The Stone of Jordan", "Bul-Kathos' Wedding Band", "Raven Frost", "Nagelring", "Dwarf Star",
    "Wisp Projector", "Nature's Peace", "Carrion Wind", "Manald Heal",
    "Nokozan Relic", "The Eye of Etlich", "The Mahim-Oak Curio", "Mara's Kaleidoscope",
    "Highlord's Wrath", "The Cat's Eye", "Metalgrid", "Seraph's Hymn", "Atma's Scarab",
    "The Rising Sun", "Crescent Moon", "Saracen's Chance",
    "The Oculus", "Death's Fathom", "Eschuta's Temper", "Death's Web", "Arm of King Leoric",
    "Titan's Revenge", "Thunderstroke", "Windforce", "Buriza-Do Kyanon", "Witchwild String",
    "Raven Claw", "Wizendraw", "Kuko Shakaku", "Lycander's Aim", "Eaglehorn", "Goldstrike Arch",
    "The Reaper's Toll", "Tomb Reaver", "Bonehew", "Kelpie Snare", "Hone Sundan", "Bonesnap",
    "Steeldriver", "Wizardspike", "Ali Baba", "Blade of Ali Baba", "Gull", "Spectral Shard",
    "Bartuc's Cut-Throat", "Shadow Killer", "Jade Talon", "Firelizard's Talons", "Lightsabre",
    "Azurewrath", "The Grandfather", "Doombringer", "Schaefer's Hammer", "Stormlash",
    "Heaven's Light", "Astreon's Iron Ward", "Ondal's Wisdom", "Mang Song's Lesson", "Ribcracker",
    "Annihilus", "Hellfire Torch", "Gheed's Fortune", "Rainbow Facet",
]
_CANONICAL_LOWER_MAP = {n.lower(): n for n in CANONICAL_SET_AND_UNIQUE_NAMES}
_CANONICAL_EO_MAP = {_exocet_o_norm(n): n for n in CANONICAL_SET_AND_UNIQUE_NAMES}

# Single-unique/set bases where (rarity, base) uniquely determines the exact item name (strictly 1-to-1 only;
# ambiguous bases with 2+ items such as Unique Spired Helm/Sacred Armor/Phase Blade or Set Cap/Crown/Belt/Light Gauntlets are excluded).
_UNIQUE_OR_SET_BY_BASE: dict[tuple[str, str], str] = {
    # Uniques (1-to-1 bases)
    ("unique", "cap"): "Biggin's Bonnet",
    ("unique", "skull cap"): "Tarnhelm",
    ("unique", "helm"): "Coif of Glory",
    ("unique", "full helm"): "Duskdeep",
    ("unique", "bone helm"): "Wormskull",
    ("unique", "great helm"): "Howltusk",
    ("unique", "crown"): "Undead Crown",
    ("unique", "mask"): "The Face of Horror",
    ("unique", "shako"): "Harlequin Crest",
    ("unique", "diadem"): "Griffon's Eye",
    ("unique", "demonhead"): "Andariel's Visage",
    ("unique", "grim helm"): "Vampire Gaze",
    ("unique", "corona"): "Crown of Ages",
    ("unique", "slayer guard"): "Arreat's Face",
    ("unique", "totemic mask"): "Jalal's Mane",
    ("unique", "tiara"): "Kira's Guardian",
    ("unique", "grand crown"): "Crown of Thieves",
    ("unique", "war hat"): "Peasant Crown",
    ("unique", "spiderweb sash"): "Arachnid Mesh",
    ("unique", "war belt"): "Thundergod's Vigor",
    ("unique", "mithril coil"): "Verdungo's Hearty Cord",
    ("unique", "battle boots"): "War Traveler",
    ("unique", "war boots"): "Gore Rider",
    ("unique", "scarabshell boots"): "Sandstorm Trek",
    ("unique", "myrmidon greaves"): "Shadow Dancer",
    ("unique", "vampirebone gloves"): "Dracul's Grasp",
    ("unique", "ogre gauntlets"): "Steelrend",
    ("unique", "light gauntlets"): "Magefist",
    ("unique", "chain gloves"): "Chance Guards",
    ("unique", "monarch"): "Stormshield",
    ("unique", "serpentskin armor"): "Skin of the Vipermagi",
    ("unique", "russet armor"): "Skullder's Ire",
    ("unique", "swirling crystal"): "The Oculus",
    ("unique", "dimensional shard"): "Death's Fathom",
    ("unique", "eldritch orb"): "Eschuta's Temper",
    ("unique", "unearthed wand"): "Death's Web",
    ("unique", "hydra bow"): "Windforce",
    ("unique", "ceremonial javelin"): "Titan's Revenge",
    ("unique", "matriarchal javelin"): "Thunderstroke",
    ("unique", "thresher"): "The Reaper's Toll",
    # Classic Sets (strictly 1-to-1 bases)
    ("set", "battle staff"): "Cathan's Rule",
    ("set", "mask"): "Cathan's Visage",
    ("set", "chain mail"): "Cathan's Mesh",
    ("set", "war staff"): "Arcanna's Deathwand",
    ("set", "skull cap"): "Arcanna's Head",
    ("set", "light plate"): "Arcanna's Flesh",
    ("set", "sabre"): "Angelic Sickle",
    ("set", "ring mail"): "Angelic Mantle",
    ("set", "short war bow"): "Arctic Horn",
    ("set", "quilted armor"): "Arctic Furs",
    ("set", "helm"): "Berserker's Headgear",
    ("set", "splint mail"): "Berserker's Hauberk",
    ("set", "double axe"): "Berserker's Hatchet",
    ("set", "grand scepter"): "Civerb's Cudgel",
    ("set", "large shield"): "Civerb's Ward",
    ("set", "long sword"): "Cleglaw's Tooth",
    ("set", "small shield"): "Cleglaw's Claw",
    ("set", "chain gloves"): "Cleglaw's Pincers",
    ("set", "war sword"): "Death's Touch",
    ("set", "leather gloves"): "Death's Hand",
    ("set", "sash"): "Death's Guard",
    ("set", "buckler"): "Hsarus' Iron Fist",
    ("set", "chain boots"): "Hsarus' Iron Heel",
    ("set", "grim wand"): "Infernal Torch",
    ("set", "broad sword"): "Isenhart's Lightbrand",
    ("set", "full helm"): "Isenhart's Horns",
    ("set", "breast plate"): "Isenhart's Case",
    ("set", "gothic shield"): "Isenhart's Parry",
    ("set", "ancient armor"): "Milabrega's Robe",
    ("set", "kite shield"): "Milabrega's Orb",
    ("set", "war scepter"): "Milabrega's Rod",
    ("set", "great helm"): "Sigon's Visor",
    ("set", "gothic plate"): "Sigon's Shelter",
    ("set", "greaves"): "Sigon's Sabot",
    ("set", "tower shield"): "Sigon's Guard",
    ("set", "plated belt"): "Sigon's Wrap",
    ("set", "gauntlets"): "Sigon's Gage",
    ("set", "bone helm"): "Tancred's Skull",
    ("set", "full plate mail"): "Tancred's Spine",
    ("set", "boots"): "Tancred's Hobnails",
    ("set", "military pick"): "Tancred's Crowbill",
    ("set", "long battle bow"): "Vidala's Barb",
    ("set", "leather armor"): "Vidala's Ambush",
    ("set", "light plated boots"): "Vidala's Fetlock",
    # Expansion Sets (strictly 1-to-1 bases)
    ("set", "swirling crystal"): "Tal Rasha's Lidless Eye",
    ("set", "death mask"): "Tal Rasha's Horadric Crest",
    ("set", "lacquered plate"): "Tal Rasha's Guardianship",
    ("set", "mesh belt"): "Tal Rasha's Fine-Spun Cloth",
    ("set", "avenger guard"): "Immortal King's Will",
    ("set", "ogre maul"): "Immortal King's Stone Crusher",
    ("set", "sacred armor"): "Immortal King's Soul Cage",
    ("set", "war belt"): "Immortal King's Detail",
    ("set", "war gauntlets"): "Immortal King's Forge",
    ("set", "war boots"): "Immortal King's Pillar",
    ("set", "bone visage"): "Trang-Oul's Guise",
    ("set", "chaos armor"): "Trang-Oul's Scales",
    ("set", "cantor trophy"): "Trang-Oul's Wing",
    ("set", "heavy bracers"): "Trang-Oul's Claws",
    ("set", "troll belt"): "Trang-Oul's Girth",
    ("set", "hunter's guise"): "Aldur's Stony Gaze",
    ("set", "battle boots"): "Aldur's Advance",
    ("set", "shadow plate"): "Aldur's Deception",
    ("set", "jagged star"): "Aldur's Rhythm",
    ("set", "grim helm"): "Natalya's Totem",
    ("set", "scissors suwayyah"): "Natalya's Mark",
    ("set", "loricated mail"): "Natalya's Shadow",
    ("set", "mesh boots"): "Natalya's Soul",
    ("set", "ornate plate"): "Griswold's Heart",
    ("set", "corona"): "Griswold's Valor",
    ("set", "caduceus"): "Griswold's Redemption",
    ("set", "vortex shield"): "Griswold's Honor",
    ("set", "diadem"): "M'avina's True Sight",
    ("set", "grand matron bow"): "M'avina's Caster",
    ("set", "kraken shell"): "M'avina's Embrace",
    ("set", "battle gauntlets"): "M'avina's Icy Clutch",
    ("set", "sharkskin belt"): "M'avina's Tenet",
    ("set", "winged helm"): "Guillaume's Face",
    ("set", "round shield"): "Whitstan's Guard",
    ("set", "sharkskin gloves"): "Magnus' Skin",
    ("set", "battle belt"): "Wilhelm's Pride",
    ("set", "bramble mitts"): "Laying of Hands",
    ("set", "dusk shroud"): "Dark Adherent",
    ("set", "demonhide boots"): "Rite of Passage",
    ("set", "mithril coil"): "Credendum",
    ("set", "circlet"): "Naj's Circlet",
    ("set", "hellforge plate"): "Naj's Light Plate",
    ("set", "elder staff"): "Naj's Puzzler",
    ("set", "colossus blade"): "Bul-Kathos' Sacred Charge",
    ("set", "mythical sword"): "Bul-Kathos' Tribal Guardian",
    ("set", "war hat"): "Cow King's Horns",
    ("set", "studded leather"): "Cow King's Hide",
    ("set", "reinforced mace"): "Dangoon's Teaching",
    ("set", "cuirass"): "Haemosu's Adamant",
    ("set", "spired helm"): "Ondal's Almighty",
    ("set", "ward"): "Taebaek's Glory",
    ("set", "grand crown"): "Hwanin's Splendor",
    ("set", "bill"): "Hwanin's Justice",
    ("set", "tigulated mail"): "Hwanin's Refuge",
    ("set", "bone wand"): "Sander's Superstition",
    ("set", "heavy gloves"): "Sander's Taboo",
    ("set", "basinet"): "Sazabi's Mental Sheath",
    ("set", "cryptic sword"): "Sazabi's Cobalt Redeemer",
    ("set", "balrog skin"): "Sazabi's Ghost Liberator",
}

# Bases shared by 2+ Set/Unique items in D2R: never guess one name when Unidentified,
# instead surface the exact possible candidates in summary_note!
_AMBIGUOUS_UNID_BY_BASE: dict[tuple[str, str], tuple[str, ...]] = {
    ("set", "light gauntlets"): ("Arctic Mitts", "Iratha's Cuff"),
    ("set", "belt"): ("Hsarus' Iron Stay", "Hwanin's Blessing"),
    ("set", "cap"): ("Infernal Cranium", "Sander's Paragon"),
    ("set", "crown"): ("Iratha's Coil", "Milabrega's Diadem"),
    ("set", "heavy belt"): ("Iratha's Cord", "Infernal Sign"),
    ("set", "heavy boots"): ("Cow King's Hooves", "Sander's Riprap"),
    ("unique", "spired helm"): ("Nightwing's Veil", "Veil of Steel"),
    ("unique", "sacred armor"): ("Templar's Might", "Tyrael's Might"),
    ("unique", "phase blade"): ("Lightsabre", "Azurewrath"),
    ("unique", "scourge"): ("Horizon's Tornado", "Stormlash"),
    ("unique", "mighty scepter"): ("Heaven's Light", "The Redeemer"),
    ("unique", "thunder maul"): ("Earth Shifter", "The Cranium Basher"),
    ("unique", "legendary mallet"): ("Stone Crusher", "Schaefer's Hammer"),
}


# Common Exocet font OCR confusions (number spacing first so word boundaries match)
_OCR_WORD_FIXES = [
    # Exocet crossed-O glyphs (Φ, θ, Θ, ⊕, Ø) -> '0' next to digits, 'o' inside letters
    (re.compile(r"(?<=\d)[ΦθΘ⊕ØoO]"), "0"),
    (re.compile(r"[ΦθΘ⊕Ø](?=\d)"), "0"),
    (re.compile(r"[ΦθΘ⊕Ø]"), "o"),
    # RapidOCR sometimes reads Exocet 'T⊕' ('to') as a CJK glyph (e.g. '+8 上 ENERGY' -> '+8 to ENERGY')
    (re.compile(r"(?<=\d)\s*[\u4e00-\u9fff]+\s*"), " to "),
    # Exocet '1' / '0' inside leading '+...' / ': ...' stat numbers (e.g. "+Io%" -> "+10%", "+IOO" -> "+100", "+i5" -> "+15", "I-4" -> "1-4")
    (re.compile(r"(?<=[:\+\-\s])[Iil]([oO0]{1,4})(?=[%\s]|$)"), lambda m: "1" + "0" * len(m.group(1))),
    (re.compile(r"(?<=[:\+\-\s])(\d)([oO]{1,3})(?=[%\s]|$)"), lambda m: m.group(1) + "0" * len(m.group(2))),
    (re.compile(r"(?<=[:\+\-\s])[Iil](?=\d)"), "1"),
    (re.compile(r"(?<=\d)[Il](?=[\d%\s]|$)"), "1"),
    (re.compile(r"(?<=\s)[Il](?=-\d)"), "1"),
    (re.compile(r"(?<=\d-)[Il](?=\s|$)"), "1"),
    (re.compile(r"^\+\s*(\d)\s+([oO0])(?=[%\s]|$)"), r"+\g<1>0"),
    (re.compile(r"^\+\s*(\d)\s+(\d)"), r"+\1\2"),
    (re.compile(r"^\+\s*[iIl](\d)"), r"+1\1"),
    # Standalone Exocet 'I'/'l' right after '+' or ':' (e.g. "+I te Maximum Damage" -> "+1 to ...", "Defense: Il" -> "Defense: 11")
    (re.compile(r"^\+\s*([Iil]{1,3})(?=[%\s]|$)"), lambda m: "+" + "1" * len(m.group(1))),
    (re.compile(r"(?<=:)\s*([Iil]{1,3})(?=[%\s]|$)"), lambda m: " " + "1" * len(m.group(1))),
    (re.compile(r"^\+\s*(\d+)\s*([A-Za-z])"), r"+\1 \2"),
    # Exocet 'to' after a number misread as 't' / 'te' / 't0' ('+16 t all Attributes' -> '+16 to all Attributes')
    (re.compile(r"(?<=\d)\s+t[eo0θ]?\s+", re.IGNORECASE), " to "),
    # Exocet 'M' has wide split feet -> often OCR'd as 'ml' before a vowel ('mlagic' -> 'magic')
    (re.compile(r"\bml([aeiouy])", re.IGNORECASE), r"m\1"),
    # Exocet tall/thin 'J' on Jewel is often dropped or read as I/l ('EWEL DARING' -> 'Jewel Daring')
    (re.compile(r"\b[i1lj]?\s*ewel\b", re.IGNORECASE), "Jewel"),
    # Exocet 'Required' / 'Inserted' / 'Socketed' glitches ('Requirfd', 'Einserted', 'SCKETEd')
    (re.compile(r"\brequ[i1l]r[a-z]d\b", re.IGNORECASE), "Required"),
    (re.compile(r"\b[el1]?[il1]nserted\b", re.IGNORECASE), "Inserted"),
    (re.compile(r"\bs[o0eθ]?cket[eo]?d\b", re.IGNORECASE), "Socketed"),
    # Merged base quality prefixes when Exocet spacing collapses ('SUPERIORBONE SHIELD' -> 'Superior Bone Shield')
    (re.compile(r"^(superior|cracked|crude|damaged)([a-z]{3,})", re.IGNORECASE), r"\1 \2"),
    (re.compile(r"^low\s*quality([a-z]{3,})", re.IGNORECASE), r"Low Quality \1"),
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


def _snap_canonical_name(name: str, rarity: str, all_lines: list[str], base_type: str = "") -> str:
    """Snap noisy Exocet OCR titles (e.g. 'Ceif of Glery', 'Tancred'Sfskurl') to canonical Set/Unique names."""
    if rarity not in {"Set", "Unique"}:
        return name

    low_name = name.lower()
    if low_name in _CANONICAL_LOWER_MAP:
        return _CANONICAL_LOWER_MAP[low_name]

    # Exact match under Exocet e<->o normalization ('Ceif of Glery' -> 'Coif of Glory')
    eo_key = _exocet_o_norm(name)
    if eo_key in _CANONICAL_EO_MAP:
        return _CANONICAL_EO_MAP[eo_key]

    # Single-unique/set base disambiguation (e.g. Unique + Helm -> 'Coif of Glory')
    if base_type:
        by_base = _UNIQUE_OR_SET_BY_BASE.get((rarity.lower(), base_type.lower()))
        if by_base:
            sim = difflib.SequenceMatcher(None, eo_key, _exocet_o_norm(by_base)).ratio()
            if sim >= 0.45:
                return by_base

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
                canon_hits = difflib.get_close_matches(
                    snapped.lower(), list(_CANONICAL_LOWER_MAP.keys()), n=1, cutoff=0.78
                )
                return _CANONICAL_LOWER_MAP[canon_hits[0]] if canon_hits else snapped

    # 2. Fuzzy match against canonical D2R Set & Unique catalog (both raw and Exocet e<->o normalized)
    eo_hits = difflib.get_close_matches(eo_key, list(_CANONICAL_EO_MAP.keys()), n=1, cutoff=0.74)
    if eo_hits:
        return _CANONICAL_EO_MAP[eo_hits[0]]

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
            cleaned_parts = []
            for idx, p in enumerate(parts):
                if not p:
                    cleaned_parts.append("")
                elif idx > 0 and p.lower() == "s":
                    cleaned_parts.append("s")
                else:
                    cleaned_parts.append(p[0].upper() + p[1:].lower())
            words.append("'".join(cleaned_parts))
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
    if re.search(r"nserted\s+into\s+s[o0e]cket", low):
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
    # Exocet 'e' <-> 'o' exact match (e.g. 'Bene Helm' -> 'Bone Helm')
    eo = _exocet_o_norm(text)
    if eo in _BASE_BY_EO_NORM:
        return _BASE_BY_EO_NORM[eo]
    # Exocet dropped '⊕' exact consonant skeleton match (e.g. 'Bts' -> 'Boots', 'Crwn' -> 'Crown')
    no_o = _exocet_no_o(text)
    if len(no_o) >= 3 and no_o in _BASE_BY_NO_O:
        cands = _BASE_BY_NO_O[no_o]
        # Prefer the candidate closest in length (within +3 dropped 'o' chars)
        cands_sorted = sorted(cands, key=lambda c: abs(len(c) - len(text)))
        if len(cands_sorted[0]) - len(compact) <= 3:
            return cands_sorted[0]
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

        # Skip per-slot socket instruction lines on Gems/Runes ("Weapons: ...", "Armor: ...", "Helms: ...", "Shields: ...")
        if low.startswith(("weapons:", "armor:", "helms:", "shields:")):
            continue

        if "ethereal" in low:
            ethereal = True

        m = re.search(r"socketed\s*[\(\[]?\s*([1-6il\|])\s*[\)\]]?", low)
        if m and "inserted" not in low and "items" not in low:
            raw_os = m.group(1)
            sockets = 1 if raw_os in {"i", "l", "|"} else int(raw_os)
        elif re.match(r"^socketed(?:\s*[\(\[]\s*[\)\]])?$", low):
            # Exocet '(1)' is a thin vertical bar often dropped or read as '[]' by RapidOCR
            sockets = 1

        m = re.search(r"defense:\s*(\d+)", low)
        if m:
            stats["defense"] = int(m.group(1))

        m = re.search(r"^\+(\d+)\s*defense\s*vs\.?\s*missiles?", low)
        if m:
            stats["def_vs_missile"] = f"+{m.group(1)} Def vs Missile"
        else:
            m = re.search(r"^\+(\d+)\s*defense\b", low)
            if m:
                stats["plus_def"] = f"+{m.group(1)} Def"

        m = re.search(r"hit blinds target(?:\s*\+(\d+))?", low)
        if m:
            lvl = int(m.group(1)) if m.group(1) else 1
            stats["hit_blinds"] = f"Hit Blinds +{lvl}"

        m = re.search(r"takes\s+lightning\s+damage\s+of\s*(\d+)", low)
        if m:
            stats["atld"] = f"ATLD {m.group(1)}"

        m = re.search(r"\+?(\d+)%\s*enhanced defense", low)
        if m:
            stats["ed_def"] = f"+{m.group(1)}% ED"

        m = re.search(r"\+?(\d+)%\s*enhanced damage", low)
        if m:
            stats["ed_dmg"] = f"+{m.group(1)}% EDmg"

        m = re.search(r"all resistances\s*\+(\d+)", low)
        if m:
            stats["all_res"] = f"+{m.group(1)} All Res"

        m = re.search(r"fire resist\s*\+(\d+)%", low)
        if m:
            stats["fire_res"] = f"+{m.group(1)}% Fire Res"

        m = re.search(r"lightning resist\s*\+(\d+)%", low)
        if m:
            stats["light_res"] = f"+{m.group(1)}% Light Res"

        m = re.search(r"cold resist\s*\+(\d+)%", low)
        if m:
            stats["cold_res"] = f"+{m.group(1)}% Cold Res"

        m = re.search(r"poison resist\s*\+(\d+)%", low)
        if m:
            stats["poison_res"] = f"+{m.group(1)}% Poison Res"

        m = re.search(r"poison length reduced by\s*(\d+)%", low)
        if m:
            stats["plr"] = f"PLR {m.group(1)}%"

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

        m = re.search(r"\+(\d+)\s*to energy", low)
        if m:
            stats["energy"] = f"+{m.group(1)} Energy"

        m = re.search(r"\+(\d+)\s*to light radius", low)
        if m:
            stats["light_radius"] = f"+{m.group(1)} Light Rad"

        m = re.search(r"adds\s*(\d+)\s*[-–]\s*(\d+)\s*lightning damage", low)
        if m:
            stats["min_light_dmg"] = int(m.group(1))
            stats["max_light_dmg"] = int(m.group(2))
            stats["light_dmg"] = f"Adds {m.group(1)}-{m.group(2)} Light Dmg"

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

        m = re.search(r"-\s*(\d+)%\s*to\s+enemy\s+(\w+)\s+resistance", low)
        if m:
            elem = m.group(2).lower()
            val = int(m.group(1))
            stats["minus_res"] = f"-{val}% Enemy {elem.title()} Res"
            if elem.startswith("light"):
                stats["minus_light_res"] = val
            elif elem.startswith("fire"):
                stats["minus_fire_res"] = val
            elif elem.startswith("cold"):
                stats["minus_cold_res"] = val
            elif elem.startswith("pois"):
                stats["minus_poison_res"] = val

        m = re.search(r"\+(\d+)%\s*to\s+(\w+)\s+skill damage", low)
        if m:
            stats["plus_elem"] = f"+{m.group(1)}% {m.group(2).title()} Dmg"

        m = re.search(r"(\+\d+\s+to\s+.*skill(?:s| levels)?(?:\s*\([^)]+\))?)", ln, re.IGNORECASE)
        if m:
            skill_lines.append(m.group(1).strip())

        # Specific Traderie-mapped class & skill-tree bonuses
        m = re.search(r"\+(\d+)\s+to\s+bow\s+and\s+crossbow\s+skills?", low)
        if m:
            stats["skill_bow_xbow"] = int(m.group(1))
        m = re.search(r"\+(\d+)\s+to\s+passive\s+and\s+magic\s+skills?", low)
        if m:
            stats["skill_passive_magic"] = int(m.group(1))
        m = re.search(r"\+(\d+)\s+to\s+javelin\s+and\s+spear\s+skills?", low)
        if m:
            stats["skill_jav_spear"] = int(m.group(1))
        m = re.search(r"\+(\d+)\s+to\s+amazon\s+skill\s+levels?", low)
        if m:
            stats["skill_amazon"] = int(m.group(1))
        m = re.search(r"\+(\d+)\s+to\s+assassin\s+skill\s+levels?", low)
        if m:
            stats["skill_assassin"] = int(m.group(1))
        m = re.search(r"\+(\d+)\s+to\s+barbarian\s+skill\s+levels?", low)
        if m:
            stats["skill_barb"] = int(m.group(1))
        m = re.search(r"\+(\d+)\s+to\s+combat\s+skills?\s*[\(\[]?\s*barb", low)
        if m:
            stats["skill_barb_combat"] = int(m.group(1))
        m = re.search(r"\+(\d+)\s+to\s+druid\s+skill\s+levels?", low)
        if m:
            stats["skill_druid"] = int(m.group(1))
        m = re.search(r"\+(\d+)\s+to\s+necromancer\s+skill\s+levels?", low)
        if m:
            stats["skill_necro"] = int(m.group(1))
        m = re.search(r"\+(\d+)\s+to\s+paladin\s+skill\s+levels?", low)
        if m:
            stats["skill_paladin"] = int(m.group(1))
        m = re.search(r"\+(\d+)\s+to\s+sorceress\s+skill\s+levels?", low)
        if m:
            stats["skill_sorc"] = int(m.group(1))
        m = re.search(r"\+(\d+)\s+to\s+warlock\s+skill(?:s|\s+levels?)", low)
        if m:
            stats["skill_warlock"] = int(m.group(1))

        m = re.search(r"\+?(\d+)%\s+chance\s+of\s+crushing\W+blow", low)
        if m:
            stats["crushing_blow"] = f"+{m.group(1)}% CB"

        m = re.search(r"increase\s+maximum\s+durability\s*(\d+)%", low)
        if m:
            stats["max_dur"] = f"+{m.group(1)}% Max Dura"

        m = re.search(r"(?:\+?(\d+)\s+increased\s+stack\s+size|increased\s+stack\s+size\s*\+?(\d+))", low)
        if m:
            val = m.group(1) or m.group(2)
            stats["stack_size"] = f"+{val} Stack Size"

        m = re.search(r"required\W+level:\s*(\d+)", low)
        if m:
            stats["req_lvl"] = int(m.group(1))

        m = re.search(r"required\W+strength:\s*(\d+)", low)
        if m:
            stats["req_str"] = int(m.group(1))

        if "unidentified" in low:
            stats["unidentified"] = "Unid"

    if skill_lines:
        stats["skills"] = skill_lines

    return stats, ethereal, sockets


# Verified Traderie D2R numeric property IDs
TRADERIE_STAT_PROP_IDS: dict[str, int] = {
    "plus_def": 399,        # +X Defense
    "mana": 400,            # +X to Mana
    "poison_res": 401,      # Poison Resist +X%
    "sockets": 402,         # Socketed (X)
    "skill_barb": 403,      # +X to Barbarian Skill Levels
    "skill_barb_combat": 404,  # +X to Combat Skills (Barbarian Only)
    "min_dmg": 416,         # +X to Minimum Damage
    "life": 418,            # +X to Life
    "plr": 419,             # Poison Length Reduced by X%
    "energy": 421,          # +X to Energy
    "ar": 423,              # +X to Attack Rating
    "ed_def": 425,          # +X% Enhanced Defense
    "cold_res": 426,        # Cold Resist +X%
    "fire_res": 427,        # Fire Resist +X%
    "light_res": 428,       # Lightning Resist +X%
    "dex": 429,             # +X to Dexterity
    "fhr": 430,             # +X% Faster Hit Recovery
    "str": 437,             # +X to Strength
    "all_res": 441,         # +X to All Resistances
    "skill_paladin": 442,   # +X to Paladin Skill Levels
    "max_dmg": 448,         # +X to Maximum Damage
    "stamina": 452,         # +X Maximum Stamina
    "skill_amazon": 453,    # +X to Amazon Skill Levels
    "skill_bow_xbow": 454,  # +X to Bow and Crossbow Skills (Amazon Only)
    "skill_passive_magic": 455,  # +X to Passive and Magic Skills (Amazon Only)
    "skill_jav_spear": 456,  # +X to Javelin and Spear Skills (Amazon Only)
    "ias": 457,             # +X% Increased Attack Speed
    "mf": 461,              # X% Better Chance of Getting Magic Items
    "life_leech": 462,      # X% Life stolen per hit
    "mana_leech": 463,      # X% Mana stolen per hit
    "min_light_dmg": 478,   # +X to Minimum Lightning Damage
    "max_light_dmg": 479,   # +X to Maximum Lightning Damage
    "frw": 480,             # +X% Faster Run/Walk
    "skill_druid": 488,     # +X to Druid Skill Levels
    "skill_necro": 498,     # +X to Necromancer Skill Levels
    "ed_dmg": 510,          # +X% Enhanced Damage
    "skill_sorc": 514,      # +X to Sorceress Skill Levels
    "poison_dmg": 518,      # +X poison damage over Y seconds
    "skill_assassin": 519,  # +X to Assassin Skill Levels
    "fcr": 520,             # +X% Faster Cast Rate
    "stack_size": 562,      # X Increased Stack Size
    "crushing_blow": 567,   # +X% Chance of Crushing Blow
    "hit_blinds": 568,      # Hit Blinds Target +X
    "atld": 611,            # Attacker Takes Lightning Damage of X
    "def_vs_missile": 612,  # +X Defense vs. Missile
    "all_attr": 727,        # +X to All Attributes
    "minus_light_res": 736, # -X% to Enemy Lightning Resistance
    "max_dur": 937,         # % Increase Maximum Durability
    "defense": 1855,        # Total item Defense
    "skill_warlock": 1862,  # +X to Warlock Skills
}

# Exact-only stats that never widen under +/- % or +/- pts Price Check tolerance (sockets & class/tree skills)
_EXACT_ONLY_STAT_KEYS = {
    "sockets", "skill_amazon", "skill_assassin", "skill_barb", "skill_barb_combat",
    "skill_bow_xbow", "skill_druid", "skill_jav_spear", "skill_necro",
    "skill_paladin", "skill_passive_magic", "skill_sorc", "skill_warlock",
}

# Verified Runeword Base Item dropdown parameter names on Traderie
RUNEWORD_BASE_PROP_NAMES: dict[str, str] = {
    "death": "prop_Base Item (Axe, Sword) 5",
    "infinity": "prop_Base Item (Polearm, Spear) 4",
}

# Properties sent only on Create Listing (not Price Check, to avoid over-filtering market searches)
TRADERIE_CREATE_ONLY_PROP_IDS: dict[str, int] = {
    "light_radius": 422,    # +X to Light Radius (sellers rarely fill this on Price Check searches)
    "req_lvl": 796,         # Required Level X
}

# Fixed/non-variable stats on specific Uniques/Runewords that sellers omit on Traderie (skip on Price Check, keep on Create)
_PRICE_CHECK_SKIP_STATS_BY_SLUG: dict[str, set[str]] = {
    "death": {"mana_leech", "crushing_blow", "ar", "min_light_dmg", "max_light_dmg"},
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


_NON_EQUIPMENT_BASES = {"small charm", "large charm", "grand charm", "jewel", "ring", "amulet"}
_EQUIPMENT_BASES_LOWER = {b.lower() for b in KNOWN_BASES if b.lower() not in _NON_EQUIPMENT_BASES}

_GEM_AUTO_ROUTE_RE = re.compile(
    r"^(?:(?:chipped|flawed|flawless|perfect)\s+)?(?:amethyst|diamond|emerald|ruby|sapphire|topaz|skull)$",
    re.IGNORECASE,
)

_RUNE_AUTO_ROUTE_RE = re.compile(
    r"^(?:el|eld|tir|nef|eth|ith|tal|ral|ort|thul|amn|sol|shael|dol|hel|io|lum|ko|fal|lem|pul|um|mal|ist|gul|vex|ohm|lo|sur|ber|jah|cham|zod)\s+rune$",
    re.IGNORECASE,
)

_MATERIAL_EXACT_NAMES = {
    # Pandemonium Keys & Organs
    "key of terror",
    "key of hate",
    "key of hatred",
    "key of destruction",
    "diablo's horn",
    "diablos horn",
    "mephisto's brain",
    "mephistos brain",
    "baal's eye",
    "baals eye",
    # Respec Essences & Token
    "twisted essence of suffering",
    "charged essence of hatred",
    "burning essence of terror",
    "festering essence of destruction",
    "token of absolution",
    # Reign of the Warlock Worldstone Shards & Colossal Ancient Statues
    "worldstone shard",
    "western worldstone shard",
    "eastern worldstone shard",
    "southern worldstone shard",
    "deep worldstone shard",
    "northern worldstone shard",
    "tainted worldstone shard",
    "talic's anguish",
    "talics anguish",
    "korlic's pain",
    "korlics pain",
    "madawc's ire",
    "madawcs ire",
    "bul-kathos' nightmare",
    "bul-kathos's nightmare",
    "bul-kathos nightmare",
    "worusk's end",
    "worusks's end",
    "worusks end",
    # Stackable utility & endgame materials
    "standard of heroes",
    "rejuvenation potion",
    "full rejuvenation potion",
}


CANONICAL_MATERIAL_NAMES: list[str] = [
    # Pandemonium Keys & Organs
    "Key of Terror",
    "Key of Hate",
    "Key of Destruction",
    "Diablo's Horn",
    "Mephisto's Brain",
    "Baal's Eye",
    # Respec Essences & Token of Absolution (orange text in D2R, never Crafted equipment!)
    "Twisted Essence of Suffering",
    "Charged Essence of Hatred",
    "Burning Essence of Terror",
    "Festering Essence of Destruction",
    "Token of Absolution",
    # Reign of the Warlock Worldstone Shards & Colossal Ancient Statues
    "Worldstone Shard",
    "Western Worldstone Shard",
    "Eastern Worldstone Shard",
    "Southern Worldstone Shard",
    "Deep Worldstone Shard",
    "Northern Worldstone Shard",
    "Tainted Worldstone Shard",
    "Talic's Anguish",
    "Korlic's Pain",
    "Madawc's Ire",
    "Bul-Kathos' Nightmare",
    "Worusk's End",
    # Stackable endgame/utility materials
    "Standard of Heroes",
    "Rejuvenation Potion",
    "Full Rejuvenation Potion",
]

_MATERIAL_BY_LOWER = {m.lower(): m for m in CANONICAL_MATERIAL_NAMES}
_MATERIAL_BY_EO = {_exocet_o_norm(m): m for m in CANONICAL_MATERIAL_NAMES}
_MATERIAL_BY_NO_OF = {
    _exocet_o_norm(re.sub(r"\bof\b", "", m, flags=re.IGNORECASE)): m
    for m in CANONICAL_MATERIAL_NAMES
}


def _match_canonical_material(title: str) -> str | None:
    """Match a noisy or clean tooltip title to a canonical D2R Shared-Stash Material."""
    clean = re.sub(r"\s+", " ", (title or "").strip()).lower()
    if not clean or len(clean) < 8:
        return None
    if clean in _MATERIAL_BY_LOWER:
        return _MATERIAL_BY_LOWER[clean]
    eo = _exocet_o_norm(clean)
    if eo in _MATERIAL_BY_EO:
        return _MATERIAL_BY_EO[eo]
    eo_no_of = _exocet_o_norm(re.sub(r"\bof\b", "", clean))
    if eo_no_of in _MATERIAL_BY_NO_OF:
        return _MATERIAL_BY_NO_OF[eo_no_of]
    # Fuzzy match for minor Exocet OCR errors (e.g., "Ky of Destruction", "Burning Essence Terror")
    hits = difflib.get_close_matches(eo, list(_MATERIAL_BY_EO.keys()), n=1, cutoff=0.80)
    if hits:
        return _MATERIAL_BY_EO[hits[0]]
    hits_no_of = difflib.get_close_matches(eo_no_of, list(_MATERIAL_BY_NO_OF.keys()), n=1, cutoff=0.82)
    if hits_no_of:
        return _MATERIAL_BY_NO_OF[hits_no_of[0]]
    return None


def classify_auto_shared_tab(name: str, base_type: str = "", rarity: str = "") -> str | None:
    """Return 'Gems', 'Materials', or 'Runes' if an item auto-routes to a Shared Stash tab."""
    nm = re.sub(r"\s+", " ", (name or "").strip()).lower()
    bt = (base_type or "").strip().lower()
    rr = (rarity or "").strip().lower()

    if rr == "runeword":
        return None
    if rr == "rune" or bt == "rune" or _RUNE_AUTO_ROUTE_RE.match(nm):
        return "Runes"
    if bt == "gem" or _GEM_AUTO_ROUTE_RE.match(nm):
        return "Gems"
    if bt in {"material", "essence", "organ", "token"}:
        return "Materials"
    if nm in _MATERIAL_EXACT_NAMES:
        return "Materials"
    if (
        "worldstone shard" in nm
        or "essence of " in nm
        or "token of absolution" in nm
        or re.match(r"^key of (?:terror|hate|hatred|destruction)$", nm)
        or "rejuvenation potion" in nm
    ):
        return "Materials"
    return None


def _traderie_rarity_param(
    rarity: str,
    search_term: str,
    stats: dict[str, str | int | list[str]] | None = None,
) -> str | None:
    """Map D2R base-item rarity / quality to Traderie's `prop_Rarity` parameter when applicable."""
    r = (rarity or "").strip().lower()
    term_low = (search_term or "").strip().lower()
    if r in {"rare", "crafted"}:
        return r
    # Magic charms don't use a Rarity filter on Traderie, whereas Magic weapons/armor/rings/amulets/jewels do
    if r == "magic" and "charm" not in term_low:
        return "magic"
    if r in {"normal", "socketed", ""}:
        if stats and stats.get("superior"):
            return "superior"
        if stats and stats.get("low_quality"):
            return "low quality"
        if term_low in _EQUIPMENT_BASES_LOWER:
            return "normal"
    return None


def _append_variant_param(params: list[tuple[str, str]], slug: str, variant: str) -> None:
    val = (variant or "").strip()
    if not val:
        return
    spec = get_variant_spec(slug)
    param_name = spec.param_name if spec else "variant"
    params.append((param_name, val))


def build_traderie_create_url(
    search_term: str,
    stats: dict[str, str | int | list[str]] | None = None,
    ethereal: bool = False,
    sockets: int = 0,
    rarity: str = "",
    settings: dict[str, str] | None = None,
    asking_price: str = "",
    variant: str = "",
    base_type: str = "",
) -> str:
    """Build Traderie Create Listing URL with item, variant/skin, options, exact scanned stats, and asking price pre-filled.

    Traderie's /listings/create natively reads `item=<slug>`, `variant=<id>` (for charms),
    `prop_Platform`, `prop_Mode`, `prop_Ladder`, `prop_Game version`, `prop_Rarity`,
    `prop_Ethereal`, `prop_Unidentified`, bare `prop_<stat_id>=<exact_value>`, and `price=<item-slug>`.
    """
    slug = slugify_traderie_name(search_term)
    if not slug:
        return "https://traderie.com/diablo2resurrected/listings/create"

    cfg = settings or {}
    params: list[tuple[str, str]] = [("item", slug)]
    _append_variant_param(params, slug, variant)
    params.extend(_build_common_traderie_props(cfg))

    if rarity == "Runeword" and base_type and slug in RUNEWORD_BASE_PROP_NAMES:
        params.append((RUNEWORD_BASE_PROP_NAMES[slug], base_type))

    rarity_val = _traderie_rarity_param(rarity, search_term, stats=stats)
    if rarity_val:
        params.append(("prop_Rarity", rarity_val))

    include_stats = cfg.get("include_stat_filters", "true").lower() == "true"
    variable_only = cfg.get("variable_stats_only", "true").lower() == "true"
    allowed_var_keys = get_variable_stat_keys(slug, rarity) if variable_only else None
    if include_stats:
        if stats and stats.get("unidentified"):
            params.append(("prop_Unidentified", "true"))
        if ethereal:
            params.append(("prop_Ethereal", "true"))
        if sockets > 0 and rarity != "Runeword":
            if allowed_var_keys is None or "sockets" in allowed_var_keys:
                sid = TRADERIE_STAT_PROP_IDS["sockets"]
                params.append((f"prop_{sid}", str(sockets)))
        if stats:
            create_props = {**TRADERIE_STAT_PROP_IDS, **TRADERIE_CREATE_ONLY_PROP_IDS}
            for stat_key, prop_id in sorted(create_props.items(), key=lambda kv: kv[1]):
                if stat_key == "sockets" or stat_key not in stats:
                    continue
                if allowed_var_keys is not None and stat_key not in allowed_var_keys:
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
    variant: str = "",
    base_type: str = "",
) -> str:
    """Build a direct, pre-filtered Traderie /product/<slug> URL with variant/platform/mode/ladder/version/stat filters."""
    slug = slugify_traderie_name(search_term)
    if not slug:
        return "https://traderie.com/diablo2resurrected/products"

    cfg = settings or {}
    params: list[tuple[str, str]] = []
    _append_variant_param(params, slug, variant)
    params.extend(_build_common_traderie_props(cfg))

    if rarity == "Runeword" and base_type and slug in RUNEWORD_BASE_PROP_NAMES:
        params.append((RUNEWORD_BASE_PROP_NAMES[slug], base_type))

    rarity_val = _traderie_rarity_param(rarity, search_term, stats=stats)
    if rarity_val:
        params.append(("prop_Rarity", rarity_val))

    include_stats = cfg.get("include_stat_filters", "true").lower() == "true"
    variable_only = cfg.get("variable_stats_only", "true").lower() == "true"
    allowed_var_keys = get_variable_stat_keys(slug, rarity) if variable_only else None
    tol_mode = cfg.get("stat_tolerance_mode", "exact").strip().lower()
    if tol_mode not in {"exact", "percent", "fixed"}:
        tol_mode = "exact"
    default_tol = "10" if tol_mode == "percent" else ("2" if tol_mode == "fixed" else "0")
    try:
        tolerance = max(0, int(cfg.get("stat_tolerance", default_tol)))
    except (TypeError, ValueError):
        tolerance = 10 if tol_mode == "percent" else (2 if tol_mode == "fixed" else 0)

    if include_stats:
        if stats and stats.get("unidentified"):
            params.append(("prop_Unidentified", "true"))
        if ethereal:
            params.append(("prop_Ethereal", "true"))
        if sockets > 0 and rarity != "Runeword":
            if allowed_var_keys is None or "sockets" in allowed_var_keys:
                # Sockets are always exact (e.g. 4os stays 4..4 even when stat tolerance > 0)
                sid = TRADERIE_STAT_PROP_IDS["sockets"]
                params.append((f"prop_{sid}Min", str(sockets)))
                params.append((f"prop_{sid}Max", str(sockets)))
        if stats:
            skip_keys = _PRICE_CHECK_SKIP_STATS_BY_SLUG.get(slug, set())
            for stat_key, prop_id in TRADERIE_STAT_PROP_IDS.items():
                if stat_key == "sockets" or stat_key in skip_keys or stat_key not in stats:
                    continue
                if allowed_var_keys is not None and stat_key not in allowed_var_keys:
                    continue
                num = _extract_first_int(stats[stat_key])
                if num is not None and num > 0:
                    if tol_mode == "exact" or tolerance == 0 or stat_key in _EXACT_ONLY_STAT_KEYS:
                        delta = 0
                    elif tol_mode == "percent":
                        delta = max(1, int(round(num * tolerance / 100.0)))
                    else:
                        delta = tolerance
                    min_val = max(1, num - delta)
                    max_val = num + delta
                    params.append((f"prop_{prop_id}Min", str(min_val)))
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

    # Check if this is a Gem / Skull (e.g. "Flawed Ruby", "Perfect Amethyst")
    gem_match = _GEM_RE.match(first_clean)
    if gem_match:
        gem_name = _clean_title(first_clean)
        return ParsedItem(
            name=gem_name,
            base_type="Gem",
            rarity="Normal",
            stats={},
            traderie_search_term=gem_name,
            traderie_url=build_traderie_url(gem_name),
            summary_note=gem_name,
            raw_text=raw_text,
        )

    # Check if this is a D2R Material (Essences, Token of Absolution, Keys, Organs, Worldstone Shards, Statues, Rejuv)
    # Note: Essences & Token of Absolution render in orange text (looks like 'Crafted'), so handle before Crafted/Rare!
    matched_mat = _match_canonical_material(first_clean)
    if matched_mat:
        return ParsedItem(
            name=matched_mat,
            base_type="Material",
            rarity="Material",
            stats={},
            traderie_search_term=matched_mat,
            traderie_url=build_traderie_url(matched_mat),
            summary_note=matched_mat,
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
        if len(header_lines) < max_header_lines:
            header_lines.append(_clean_title(ln))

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

    # Snap noisy Set/Unique line-1 titles (e.g. 'Ceif of Glery' -> 'Coif of Glory', 'Tancred'Sfskurl' -> 'Tancred's Skull')
    name = _snap_canonical_name(name, rarity, lines, base_type=base_type)

    # Infer base_type when not on line 2 (Magic items, Superior/Normal bases, etc.)
    if not base_type:
        found = _find_known_base(name)
        if found:
            base_type = found
        elif rarity != "Unique" and any(
            re.search(r"nserted\s+into\s+s[o0e]cket", ln, re.IGNORECASE) for ln in lines
        ):
            # In D2R, only Runes, Gems (both handled above), and Jewels say "Can be Inserted into Socketed Items"
            base_type = "Jewel"
        elif rarity in {"Normal", "Socketed"}:
            stripped = re.sub(
                r"^(Superior|Low Quality|Cracked|Crude|Damaged)\s+",
                "",
                name,
                flags=re.IGNORECASE,
            ).strip()
            base_type = _normalize_known_base(stripped)

    # Restore dropped Exocet 'of' on Magic Jewels (e.g. 'Jewel Daring' -> 'Jewel of Daring')
    if rarity == "Magic" and base_type == "Jewel":
        name = re.sub(r"\bJewel\s+(?!of\b)([A-Za-z])", r"Jewel of \1", name)

    # Auto-resolve Unidentified Set/Unique items whose base maps 1-to-1 to a single item in D2R
    # (e.g. Unid Set Battle Staff -> Cathan's Rule; ambiguous bases like Set Light Gauntlets show candidates)
    unid_candidates: tuple[str, ...] = ()
    if stats.get("unidentified") and rarity in {"Set", "Unique"}:
        unid_base = base_type or _find_known_base(name) or _normalize_known_base(name)
        resolved = _UNIQUE_OR_SET_BY_BASE.get((rarity.lower(), unid_base.lower()))
        if resolved:
            base_type = unid_base
            name = resolved
        else:
            unid_candidates = _AMBIGUOUS_UNID_BY_BASE.get((rarity.lower(), unid_base.lower()), ())

    # Detect Superior / Low Quality base prefix (Traderie uses prop_Rarity=superior / prop_Rarity=low quality)
    if rarity in {"Normal", "Socketed"}:
        low_title = name.lower()
        if low_title.startswith("superior "):
            stats["superior"] = "Superior"
        elif low_title.startswith(("low quality ", "cracked ", "crude ", "damaged ")):
            stats["low_quality"] = "Low Quality"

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
        base_type=base_type,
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
        if unid_candidates:
            title_str = f"{title_str} (Unid — {' / '.join(unid_candidates)})"
        else:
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
        "all_res", "fire_res", "light_res", "cold_res", "poison_res",
        "mf", "minus_res", "plus_elem", "plr",
        "all_attr", "min_dmg", "max_dmg", "light_dmg", "poison_dmg", "crushing_blow",
        "ar", "life_leech", "mana_leech",
        "life", "mana", "energy", "stamina", "str", "dex", "dr",
        "plus_def", "def_vs_missile", "hit_blinds", "atld", "light_radius", "max_dur", "stack_size",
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
