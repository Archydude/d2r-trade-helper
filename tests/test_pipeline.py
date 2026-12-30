"""End-to-end tests for D2R Trade Helper OCR, color rarity detection, parser, DB, and API."""

from __future__ import annotations

import io
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from d2r_trade_helper.capture import scan_folder
from d2r_trade_helper.ocr_engine import detect_tooltip_crop, run_ocr_on_image
from d2r_trade_helper.parser import (
    build_traderie_create_url,
    build_traderie_url,
    compute_roll_quality,
    parse_tooltip_lines,
)
from d2r_trade_helper.server import create_app
from d2r_trade_helper.skins import SKINS_DIR, detect_charm_skin


def _load_font(size: int = 24) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (
        r"C:\Windows\Fonts\georgia.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _render_tooltip(lines: list[tuple[str, tuple[int, int, int]]], width: int = 520) -> Image.Image:
    font = _load_font(22)
    line_h = 30
    pad_y = 20
    height = pad_y * 2 + line_h * len(lines)
    img = Image.new("RGB", (width, height), (8, 8, 10))
    draw = ImageDraw.Draw(img)
    y = pad_y
    for text, color in lines:
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        x = max(12, (width - tw) // 2)
        draw.text((x, y), text, fill=color, font=font)
        y += line_h
    return img


def test_unique_shako_ocr_and_parse():
    gold = (199, 179, 119)
    white = (240, 240, 240)
    blue = (105, 105, 255)
    img = _render_tooltip(
        [
            ("HARLEQUIN CREST", gold),
            ("SHAKO", gold),
            ("Defense: 138", white),
            ("Required Level: 62", white),
            ("+2 to All Skills", blue),
            ("Damage Reduced by 10%", blue),
            ("50% Better Chance of Getting Magic Items", blue),
        ]
    )
    ocr = run_ocr_on_image(img, auto_crop=False)
    parsed = parse_tooltip_lines([l.text for l in ocr.lines], detected_rarity=ocr.detected_rarity)

    assert ocr.detected_rarity == "Unique"
    assert parsed.rarity == "Unique"
    assert "harlequin crest" in parsed.name.lower()
    assert parsed.base_type.lower() == "shako"
    assert parsed.stats.get("defense") == 138
    assert parsed.stats.get("mf") == "50% MF"
    assert "/product/harlequin-crest?" in parsed.traderie_url
    # Default variable_stats_only=true: Shako's Defense (98-141) is variable, while 50% MF is static (skipped)
    assert "prop_1855Min=138&prop_1855Max=138" in parsed.traderie_url
    assert "prop_461" not in parsed.traderie_url
    # When variable_stats_only=false, static 50% MF is also included
    shako_all = build_traderie_url(
        parsed.traderie_search_term,
        stats=parsed.stats,
        rarity=parsed.rarity,
        settings={"variable_stats_only": "false"},
    )
    assert "prop_461Min=50&prop_461Max=50" in shako_all

    # Roll Quality % & Perfect indicator checks
    from d2r_trade_helper.parser import compute_roll_quality

    rq_shako = compute_roll_quality("Harlequin Crest", {"defense": 138}, "Unique")
    assert rq_shako is not None and rq_shako["overall_pct"] == 93 and rq_shako["tier"] == "high"
    rq_shako_perf = compute_roll_quality("Harlequin Crest", {"defense": 141}, "Unique")
    assert rq_shako_perf is not None and rq_shako_perf["is_perfect"] is True and rq_shako_perf["tier"] == "perfect"
    rq_inf = compute_roll_quality("Infinity", {"ed_dmg": "+287% EDmg", "minus_light_res": 51}, "Runeword")
    assert rq_inf is not None and rq_inf["overall_pct"] == 53 and len(rq_inf["stats"]) == 2
    rq_torch = compute_roll_quality("Hellfire Torch", {"all_attr": "+20 Attr", "all_res": "+20 All Res", "skill_druid": 3}, "Unique")
    assert rq_torch is not None and rq_torch["is_perfect"] is True and rq_torch["overall_pct"] == 100
    rq_unid = compute_roll_quality("Chance Guards", {"defense": 28, "unidentified": "Unid"}, "Unique")
    assert rq_unid is None
    rq_rare = compute_roll_quality("Ring", {"fcr": "10% FCR"}, "Rare")
    assert rq_rare is None


def test_eth_4os_thresher_ocr_and_parse():
    gray = (140, 140, 145)
    white = (235, 235, 235)
    blue = (105, 105, 255)
    img = _render_tooltip(
        [
            ("SUPERIOR THRESHER", gray),
            ("Two-Hand Damage: 20 to 243", white),
            ("+15% Enhanced Damage", blue),
            ("Ethereal (Cannot be Repaired), Socketed (4)", blue),
        ]
    )
    ocr = run_ocr_on_image(img, auto_crop=False)
    parsed = parse_tooltip_lines([l.text for l in ocr.lines], detected_rarity=ocr.detected_rarity)

    assert parsed.rarity == "Socketed"
    assert parsed.ethereal is True
    assert parsed.sockets == 4
    assert parsed.stats.get("superior") == "Superior"
    assert parsed.traderie_search_term == "Thresher"
    assert "prop_Rarity=superior" in parsed.traderie_url
    assert "prop_Ethereal=true" in parsed.traderie_url
    assert "prop_402Min=4&prop_402Max=4" in parsed.traderie_url  # sockets stay exact
    assert "prop_510Min=15&prop_510Max=15" in parsed.traderie_url  # default exact match
    # Sockets still stay exact even in percent range mode
    pct_eth = build_traderie_url(
        "Thresher",
        stats=parsed.stats,
        ethereal=True,
        sockets=4,
        rarity="Socketed",
        settings={"stat_tolerance_mode": "percent", "stat_tolerance": "10"},
    )
    assert "prop_402Min=4&prop_402Max=4" in pct_eth
    assert "prop_510Min=13&prop_510Max=17" in pct_eth
    assert "Eth 4os" in parsed.summary_note
    assert "+15% EDmg" in parsed.summary_note


def test_ber_rune_ocr_and_parse():
    orange = (255, 168, 0)
    white = (235, 235, 235)
    img = _render_tooltip(
        [
            ("BER RUNE", orange),
            ("Can be Inserted into Socketed Items", white),
            ("Required Level: 63", white),
        ]
    )
    ocr = run_ocr_on_image(img, auto_crop=False)
    parsed = parse_tooltip_lines([l.text for l in ocr.lines], detected_rarity=ocr.detected_rarity)

    assert parsed.rarity == "Rune"
    assert parsed.name == "Ber Rune"
    assert parsed.traderie_search_term == "Ber Rune"


def test_runeword_enigma_ocr_and_parse():
    gold = (199, 179, 119)
    gray = (150, 150, 155)
    blue = (105, 105, 255)
    img = _render_tooltip(
        [
            ("ENIGMA", gold),
            ("MAGE PLATE", gray),
            ("'JahIthBer'", gold),
            ("+2 to All Skills", blue),
            ("+45% Faster Run/Walk", blue),
            ("+775 Defense", blue),
        ]
    )
    ocr = run_ocr_on_image(img, auto_crop=False)
    parsed = parse_tooltip_lines([l.text for l in ocr.lines], detected_rarity=ocr.detected_rarity)

    assert parsed.rarity == "Runeword"
    assert parsed.name == "Enigma"
    assert parsed.base_type == "Mage Plate"
    assert parsed.traderie_search_term == "Enigma"


def test_rare_ring_searches_by_base():
    yellow = (255, 255, 100)
    blue = (105, 105, 255)
    img = _render_tooltip(
        [
            ("GRIM CIRCLE", yellow),
            ("RING", yellow),
            ("+10% Faster Cast Rate", blue),
            ("+18 to Strength", blue),
            ("All Resistances +11", blue),
        ]
    )
    ocr = run_ocr_on_image(img, auto_crop=False)
    parsed = parse_tooltip_lines([l.text for l in ocr.lines], detected_rarity=ocr.detected_rarity)

    assert parsed.rarity == "Rare"
    assert parsed.name == "Ring"
    assert parsed.base_type == "Ring"
    assert parsed.traderie_search_term == "Ring"
    assert parsed.stats.get("fcr") == "10% FCR"
    assert parsed.stats.get("all_res") == "+11 All Res"
    assert "prop_Rarity=rare" in parsed.traderie_url
    assert "prop_520Min=10&prop_520Max=10" in parsed.traderie_url


def test_rare_long_battle_bow_all_props_and_rarity():
    parsed = parse_tooltip_lines(
        [
            "Dread Nock",
            "INVENT",
            "Long Battle Bow",
            "Two-Hand Damage: 8 to 28",
            "Required dexterity: 50",
            "Required Strength: 40",
            "Required Level: 15",
            "Bow Class - fast Attack SpeEd",
            "+Io% Increased Attack Spee d",
            "+49% Enhanced Daimage",
            "+4 TΦ mInImum DAmAgE",
            "+77 to Attack rating",
            "+8O poison damagE over 4 seconds",
            "HOLd SHIfT TO COImPaRE",
        ],
        detected_rarity="Rare",
    )
    assert parsed.rarity == "Rare"
    assert parsed.name == "Long Battle Bow"
    assert parsed.base_type == "Long Battle Bow"
    assert parsed.traderie_search_term == "Long Battle Bow"
    assert parsed.stats.get("ias") == "10% IAS"
    assert parsed.stats.get("ed_dmg") == "+49% EDmg"
    assert parsed.stats.get("min_dmg") == "+4 Min Dmg"
    assert parsed.stats.get("ar") == "+77 AR"
    assert parsed.stats.get("poison_dmg") == "+80 Poison Dmg"

    create_url = build_traderie_create_url(
        parsed.traderie_search_term,
        stats=parsed.stats,
        rarity=parsed.rarity,
    )
    assert "item=long-battle-bow" in create_url
    assert "prop_Rarity=rare" in create_url
    assert "prop_416=4" in create_url
    assert "prop_423=77" in create_url
    assert "prop_457=10" in create_url
    assert "prop_510=49" in create_url
    assert "prop_518=80" in create_url


def test_magic_charm_exocet_ocr_noise():
    parsed = parse_tooltip_lines(
        [
            "INVENTORY",
            "RuGGEd LarGE CHARIm",
            "Keep In lnventory to. GAIN BONUS",
            "+ 1 6mlAxImUm STAmINA",
            "CTRL LEfT CLIcK TO DrOP",
            "3211",
            "Mana: 87 / 118",
        ],
        detected_rarity="Magic",
    )
    assert parsed.rarity == "Magic"
    assert parsed.name == "Rugged Large Charm"
    assert parsed.base_type == "Large Charm"
    assert parsed.traderie_search_term == "Large Charm"
    assert parsed.stats.get("stamina") == "+16 Max Stamina"
    # Default exact match: 16..16
    assert (
        parsed.traderie_url
        == "https://traderie.com/diablo2resurrected/product/large-charm"
        "?prop_Platform=PC&prop_Mode=softcore&prop_Ladder=true"
        "&prop_Game%20version=reign%20of%20the%20warlock&prop_452Min=16&prop_452Max=16"
    )
    # Percent mode (+/-10% on 16 -> 14..18, on 200 -> 180..220)
    pct_small = build_traderie_url(
        "Large Charm", stats=parsed.stats, settings={"stat_tolerance_mode": "percent", "stat_tolerance": "10"}
    )
    assert pct_small.endswith("&prop_452Min=14&prop_452Max=18")
    pct_big = build_traderie_url(
        "Shako", stats={"ed_def": "+200% ED"}, settings={"stat_tolerance_mode": "percent", "stat_tolerance": "10"}
    )
    assert "prop_425Min=180&prop_425Max=220" in pct_big
    # Fixed mode (+/- 2 pts on 16 -> 14..18, on 200 -> 198..202)
    fixed_url = build_traderie_url(
        "Large Charm", stats=parsed.stats, settings={"stat_tolerance_mode": "fixed", "stat_tolerance": "2"}
    )
    assert fixed_url.endswith("&prop_452Min=14&prop_452Max=18")
    fixed_big = build_traderie_url(
        "Shako", stats={"ed_def": "+200% ED"}, settings={"stat_tolerance_mode": "fixed", "stat_tolerance": "2"}
    )
    assert "prop_425Min=198&prop_425Max=202" in fixed_big
    # Explicit exact mode ignores non-zero tolerance value
    exact_url = build_traderie_url(
        "Large Charm", stats=parsed.stats, settings={"stat_tolerance_mode": "exact", "stat_tolerance": "10"}
    )
    assert exact_url.endswith("&prop_452Min=16&prop_452Max=16")


def test_exocet_split_defense_and_unidentified_greaves():
    parsed = parse_tooltip_lines(
        [
            "GREAVES",
            "D EfensE: I6",
            "D urability: 22 Φf 24",
            "R EquirEd S trength: 70",
            "U nIdEntifiEd",
        ],
        detected_rarity="Rare",
    )
    assert parsed.name == "Greaves"
    assert parsed.base_type == "Greaves"
    assert parsed.stats.get("defense") == 16
    assert parsed.stats.get("req_str") == 70
    assert parsed.stats.get("unidentified") == "Unid"
    assert parsed.traderie_search_term == "Greaves"
    assert "/product/greaves?" in parsed.traderie_url
    assert "16 Def" in parsed.summary_note
    assert "(Unid)" in parsed.summary_note
    greaves_create = build_traderie_create_url(parsed.traderie_search_term, stats=parsed.stats)
    assert "item=greaves" in greaves_create
    assert "prop_Unidentified=true" in greaves_create


def test_tancreds_skull_set_self_verify_and_ocr_stats():
    parsed = parse_tooltip_lines(
        [
            "TancrEd'sfskurl",
            "Bone Helm",
            "Defense: 35",
            "Durability: 35 of 40",
            "Required Strength: 25",
            "Required Level: 20",
            "+Io% enhanced Damiage",
            "+4 O t? Attack Rating",
            "TancrEd's battlegear",
            "Tancred's Skull",
            "Tancred's Weird",
            "Tancred's Hobnails",
            "TancrEd's SPine",
            "TancrEd's Crowbill",
        ],
        detected_rarity="Set",
    )
    assert parsed.rarity == "Set"
    assert parsed.name == "Tancred's Skull"
    assert parsed.base_type == "Bone Helm"
    assert parsed.stats.get("ed_dmg") == "+10% EDmg"
    assert parsed.stats.get("ar") == "+40 AR"
    assert "/product/tancreds-skull?" in parsed.traderie_url
    # Default variable_stats_only=true: on Tancred's Skull, Defense (33-36) is variable while +10% EDmg / +40 AR are static
    assert "prop_1855Min=35&prop_1855Max=35" in parsed.traderie_url
    assert "prop_423" not in parsed.traderie_url
    assert "prop_510" not in parsed.traderie_url
    assert (
        build_traderie_create_url(
            parsed.traderie_search_term, stats=parsed.stats, rarity=parsed.rarity, asking_price="Ist"
        )
        == "https://traderie.com/diablo2resurrected/listings/create"
        "?item=tancreds-skull&prop_Platform=PC&prop_Mode=softcore&prop_Ladder=true"
        "&prop_Game%20version=reign%20of%20the%20warlock&prop_1855=35&price=ist-rune"
    )
    # With variable_stats_only=false, static +40 AR / +10% EDmg / Req Lvl 20 are also sent
    tancred_all = build_traderie_create_url(
        parsed.traderie_search_term,
        stats=parsed.stats,
        rarity=parsed.rarity,
        settings={"variable_stats_only": "false"},
        asking_price="Ist",
    )
    assert "prop_423=40&prop_510=10&prop_796=20&prop_1855=35&price=ist-rune" in tancred_all
    assert (
        build_traderie_create_url("Large Charm", stats={"stamina": "+16 Max Stamina"}, asking_price="2 Ber")
        == "https://traderie.com/diablo2resurrected/listings/create"
        "?item=large-charm&prop_Platform=PC&prop_Mode=softcore&prop_Ladder=true"
        "&prop_Game%20version=reign%20of%20the%20warlock&prop_452=16&price=ber-rune"
    )
    assert "price=" not in build_traderie_create_url("Large Charm", asking_price="Ask for Offers")


def test_charm_skin_urls_and_auto_detection():
    # 1. Verify variant=<id> in both Create Listing and Price Check URLs for Large Charm (Obelisk)
    create_url = build_traderie_create_url(
        "Large Charm",
        stats={"stamina": "+16 Max Stamina"},
        variant="235865829",
    )
    assert "item=large-charm&variant=235865829&" in create_url
    assert "prop_452=16" in create_url

    product_url = build_traderie_url(
        "Large Charm",
        stats={"stamina": "+16 Max Stamina"},
        variant="235865829",
    )
    assert "/product/large-charm?variant=235865829&" in product_url

    # Ring uses prop_Ring Variant
    ring_create = build_traderie_create_url("Ring", rarity="Rare", variant="big blue")
    assert "prop_Ring%20Variant=big%20blue" in ring_create

    # 2. Synthetic 1920x1080 D2R inventory with 3 adjacent Large Charm skins (Horn, Obelisk, Paper)
    canvas = Image.new("RGB", (1920, 1080), (14, 14, 22))
    placements = [
        ("1502741354", "Horn", "large-charm_1502741354.png", 1300, 620),
        ("235865829", "Obelisk", "large-charm_235865829.png", 1352, 620),
        ("1770486612", "Paper", "large-charm_1770486612.png", 1404, 620),
    ]
    for vid, label, fname, px, py in placements:
        icon = Image.open(SKINS_DIR / fname).convert("RGBA")
        scaled = icon.resize((int(icon.width * 1.5), int(icon.height * 1.5)), Image.Resampling.BICUBIC)
        canvas.paste(scaled, (px, py), scaled)

    # Hover cursor over EACH charm and confirm detector picks ONLY the hovered charm, not its neighbor!
    for expected_vid, expected_label, _, px, py in placements:
        hit = detect_charm_skin(canvas, "large-charm", cursor_pos=(px + 45, py + 48))
        assert hit is not None, f"Failed to detect {expected_label}"
        assert hit[0] == expected_vid, f"Expected {expected_label} ({expected_vid}), got {hit}"

    # 3. Jewel color auto-detection (green, blue, red, pink, white)
    jewel_colors = [
        ("green", (35, 225, 85)),
        ("blue", (40, 110, 240)),
        ("red", (235, 35, 40)),
        ("pink", (220, 60, 210)),
        ("white", (235, 238, 240)),
    ]
    for expected_color, rgb_col in jewel_colors:
        jcanvas = Image.new("RGB", (1920, 1080), (14, 14, 22))
        jdraw = ImageDraw.Draw(jcanvas)
        jdraw.rectangle([1420, 700, 1468, 748], fill=(22, 46, 28))
        jdraw.ellipse([1428, 708, 1460, 740], fill=rgb_col)
        jhit = detect_charm_skin(jcanvas, "jewel", cursor_pos=(1444, 724))
        assert jhit is not None and jhit[0] == expected_color, f"Expected {expected_color}, got {jhit}"


def test_exocet_o_and_m_confusions_coif_ring_boots_gem_charm():
    # 1. Coif of Glory: Exocet '⊕' read as 'e' -> 'CeIf of GLerY', +IOO -> +100, Hit Blinds, ATLD, Defense: 27
    coif = parse_tooltip_lines(
        [
            "CeIf of GLerY",
            "HELm",
            "Defense: 27",
            "Required Level: 14",
            "Hit Blinds TargET",
            "+10 DefeNse",
            "+IOO DEfense vs. missile",
            "LighTning Resist +15%",
            "AttackEr Takes lightning Damage of 7",
        ],
        detected_rarity="Unique",
    )
    assert coif.name == "Coif of Glory"
    assert coif.stats.get("defense") == 27
    assert coif.stats.get("plus_def") == "+10 Def"
    assert coif.stats.get("def_vs_missile") == "+100 Def vs Missile"
    assert coif.stats.get("hit_blinds") == "Hit Blinds +1"
    assert coif.stats.get("atld") == "ATLD 7"
    assert coif.stats.get("light_res") == "+15% Light Res"
    # Default variable_stats_only=true: Coif of Glory only rolls base Defense (25-28); other 6 stats are fixed
    coif_create = build_traderie_create_url(coif.traderie_search_term, stats=coif.stats, rarity=coif.rarity)
    assert "item=coif-of-glory" in coif_create
    assert "prop_1855=27" in coif_create
    assert "prop_428" not in coif_create
    # With variable_stats_only=false, all 7 mapped stats are emitted
    coif_all = build_traderie_create_url(
        coif.traderie_search_term,
        stats=coif.stats,
        rarity=coif.rarity,
        settings={"variable_stats_only": "false"},
    )
    for expected in ("prop_399=10", "prop_428=15", "prop_568=1", "prop_611=7", "prop_612=100", "prop_796=14", "prop_1855=27"):
        assert expected in coif_all

    # 2. Rare Boots: Exocet '⊕⊕' dropped ('BTs') + 'mlagic' -> 'magic' + Fire Res + PLR + Light Radius
    boots = parse_tooltip_lines(
        [
            "Eagle Shank",
            "BTs",
            "Defense: 5",
            "Required Level: 14",
            "+41% enhanced Defense",
            "Fire Resist +7%",
            "Poison Length Reduced by 25%",
            "24% Better Chance of Getting mlagic Items",
            "+2 to LiGht Radius",
        ],
        detected_rarity="Rare",
    )
    assert boots.name == "Boots"
    assert boots.base_type == "Boots"
    assert boots.stats.get("ed_def") == "+41% ED"
    assert boots.stats.get("fire_res") == "+7% Fire Res"
    assert boots.stats.get("plr") == "PLR 25%"
    assert boots.stats.get("mf") == "24% MF"
    assert boots.stats.get("light_radius") == "+2 Light Rad"
    boots_create = build_traderie_create_url(boots.traderie_search_term, stats=boots.stats, rarity=boots.rarity)
    assert "item=boots" in boots_create
    assert "prop_Rarity=rare" in boots_create
    for expected in ("prop_425=41", "prop_427=7", "prop_419=25", "prop_461=24", "prop_422=2"):
        assert expected in boots_create

    # 3. Magic Ring: '+8 上 ENERGY' (CJK glitch for 'T⊕') + Lightning Resist
    ring = parse_tooltip_lines(
        [
            "OCHER RING BRILLIANCE",
            "REquirEd Level: 16",
            "+8 上 ENERGY",
            "LIGHTNING Resist +12%",
        ],
        detected_rarity="Magic",
    )
    assert ring.base_type == "Ring"
    assert ring.stats.get("energy") == "+8 Energy"
    assert ring.stats.get("light_res") == "+12% Light Res"
    ring_create = build_traderie_create_url(ring.traderie_search_term, stats=ring.stats, rarity=ring.rarity)
    assert "prop_421=8" in ring_create
    assert "prop_428=12" in ring_create

    # 4. Flawed Ruby (Gem): must NOT absorb 'Armor: +17 to Life' as an item stat
    gem = parse_tooltip_lines(
        [
            "FLaWEd RuBY",
            "Can bE Inserted Into Socketed Iteimis",
            "Weapons: Adds 5-8 fire Damage",
            "Armor: +17 to Life",
            "Shields: fire Resist +i6%",
        ],
        detected_rarity="Normal",
    )
    assert gem.name == "Flawed Ruby"
    assert gem.stats == {}

    # 5. Large Charm with 'Adds I-4 LIGhTNING Damage' -> prop_478=1, prop_479=4
    charm = parse_tooltip_lines(
        [
            "BRONZE LARGE Charm Of ShOcK",
            "Keep in Inventory to Gain BONUS",
            "+4 TO AtTaCK RaTIng",
            "AddS I-4 LIGhTNING Damage",
        ],
        detected_rarity="Magic",
    )
    assert charm.stats.get("min_light_dmg") == 1
    assert charm.stats.get("max_light_dmg") == 4
    charm_create = build_traderie_create_url(charm.traderie_search_term, stats=charm.stats, variant="235865829")
    assert "variant=235865829" in charm_create
    assert "prop_423=4" in charm_create
    assert "prop_478=1" in charm_create
    assert "prop_479=4" in charm_create

    # 6. Magic Jewel with dropped 'J' & 'of' ('EWEL DARING') and typo 'CAN BE EINSERTED INTO SOcKETEd ITEmS'
    jewel = parse_tooltip_lines(
        [
            "EWEL DARING",
            "CAN BE EINSERTED INTO SOcKETEd ITEmS",
            "RequirEd Level: 14",
            "+4 To DExtErIty",
        ],
        detected_rarity="Magic",
    )
    assert jewel.name == "Jewel of Daring"
    assert jewel.base_type == "Jewel"
    assert jewel.traderie_search_term == "Jewel"
    assert jewel.stats.get("req_lvl") == 14
    assert jewel.stats.get("dex") == "+4 Dex"
    jewel_create = build_traderie_create_url(
        jewel.traderie_search_term, stats=jewel.stats, rarity=jewel.rarity, variant="green"
    )
    assert "item=jewel" in jewel_create
    assert "prop_Jewel%20Variant=green" in jewel_create
    assert "prop_Rarity=magic" in jewel_create
    assert "prop_429=4" in jewel_create
    assert "prop_796=14" in jewel_create

    # 7. Ring with 'Requirfd' typo & Horadric Cube footer line
    ring2 = parse_tooltip_lines(
        [
            "CHER RING OF BRILLIANCE",
            "Requirfd LEvel: 16",
            "+8 To EnErGy",
            "LiGHTninG REsIsT +12%",
            "+ LEFT CLick TO miOvE TO HOradriC Cube",
        ],
        detected_rarity="Magic",
    )
    assert ring2.base_type == "Ring"
    assert ring2.stats.get("req_lvl") == 16
    assert "Horadric" not in ring2.raw_text

    # 8. Ethereal Superior Glaive with '+I te Maximum Damage' -> prop_Rarity=superior, prop_Ethereal=true, prop_448=1
    glaive = parse_tooltip_lines(
        [
            "SUPERIOR GLAIVE",
            "Throw Damage: 24 to -34",
            "ne -hand Damage: 7 to 26",
            "quantity:43 @f 60",
            "Required dexterity: 25",
            "Required Strength: 42",
            "Iavelin Ceass - Normial Attack Speed",
            "+I te Maximum Damage",
            "EtherEal [cannot bE REpaired",
        ],
        detected_rarity="Socketed",
    )
    assert glaive.name == "Superior Glaive"
    assert glaive.base_type == "Glaive"
    assert glaive.traderie_search_term == "Glaive"
    assert glaive.ethereal is True
    assert glaive.stats.get("superior") == "Superior"
    assert glaive.stats.get("max_dmg") == "+1 Max Dmg"
    glaive_create = build_traderie_create_url(
        glaive.traderie_search_term,
        stats=glaive.stats,
        ethereal=glaive.ethereal,
        rarity=glaive.rarity,
    )
    assert "item=glaive" in glaive_create
    assert "prop_Rarity=superior" in glaive_create
    assert "prop_Ethereal=true" in glaive_create
    assert "prop_448=1" in glaive_create
    assert "prop_Rarity=superior" in glaive.traderie_url
    assert "prop_448Min=1&prop_448Max=1" in glaive.traderie_url

    # 9. Reflex Bow ('Required ) Level: 20', '+I to bow...') -> prop_454=1 (+1 Bow & Crossbow Skills)
    rbow = parse_tooltip_lines(
        [
            "Reflex Bow",
            "Required ) Level: 20",
            "+I to bow and Crossbow Skills [AmAzON ONLY",
        ],
        detected_rarity="Normal",
    )
    assert rbow.stats.get("req_lvl") == 20
    assert rbow.stats.get("skills") == ["+1 to bow and Crossbow Skills"]
    assert rbow.stats.get("skill_bow_xbow") == 1
    rbow_create = build_traderie_create_url(rbow.traderie_search_term, stats=rbow.stats, rarity=rbow.rarity)
    assert "item=reflex-bow" in rbow_create
    assert "prop_454=1" in rbow_create
    assert "prop_796=20" in rbow_create
    assert "prop_454Min=1&prop_454Max=1" in rbow.traderie_url

    # 10. Unidentified 1-to-1 Set/Unique resolution:
    # - Set Battle Staff (Unid) -> uniquely Cathan's Rule (Unid)
    # - Set Light Gauntlets (Unid) -> ambiguous (Arctic Mitts vs Iratha's Cuff), must stay Light Gauntlets
    cathan = parse_tooltip_lines(
        ["BATTLE STAfF", "Two-Hand Damage: 6 to 13", "UnidEntified"],
        detected_rarity="Set",
    )
    assert cathan.name == "Cathan's Rule"
    assert cathan.base_type == "Battle Staff"
    assert cathan.traderie_search_term == "Cathan's Rule"
    assert "(Unid)" in cathan.summary_note
    assert "/product/cathans-rule?" in cathan.traderie_url
    assert "prop_Unidentified=true" in cathan.traderie_url
    cathan_create = build_traderie_create_url(cathan.traderie_search_term, stats=cathan.stats, rarity=cathan.rarity)
    assert "item=cathans-rule" in cathan_create
    assert "prop_Unidentified=true" in cathan_create

    gaunt = parse_tooltip_lines(
        ["LIGHT GauntlEts", "Defense: Il", "UnidEntified"],
        detected_rarity="Set",
    )
    assert gaunt.name == "Light Gauntlets"
    assert gaunt.stats.get("defense") == 11
    assert "Arctic Mitts / Iratha's Cuff" in gaunt.summary_note

    # 11. Merged 'SUPERIORBONE SHIELD' + 'SCKETEd' (1os) + 5% ED + 14% Max Dura
    bshield = parse_tooltip_lines(
        [
            "SUPERIORBONE SHIELD",
            "DEfense: 32",
            "Chance to Block: 45%",
            "Durability: 45 of 45",
            "Required Strength: 25",
            "+5% Enhanced DefensE",
            "Increase mlaximum durability I4%",
            "SCKETEd",
        ],
        detected_rarity="Socketed",
    )
    assert bshield.name == "Superior Bone Shield"
    assert bshield.base_type == "Bone Shield"
    assert bshield.traderie_search_term == "Bone Shield"
    assert bshield.sockets == 1
    assert bshield.stats.get("superior") == "Superior"
    assert bshield.stats.get("ed_def") == "+5% ED"
    assert bshield.stats.get("max_dur") == "+14% Max Dura"
    bshield_create = build_traderie_create_url(
        bshield.traderie_search_term,
        stats=bshield.stats,
        sockets=bshield.sockets,
        rarity=bshield.rarity,
    )
    assert "item=bone-shield" in bshield_create
    assert "prop_Rarity=superior" in bshield_create
    assert "prop_402=1" in bshield_create
    assert "prop_425=5" in bshield_create
    assert "prop_937=14" in bshield_create

    # 12. Hellfire Torch ('+16 t all AttrIbutEs', 'All resistances +i5', '+3 to Druid Skill LEvels')
    torch = parse_tooltip_lines(
        [
            "HellfirE TOrch",
            "LarGE Charm",
            "Keep in Inventory to Gain Bonus",
            "Required Level: 75",
            "5% Chance to cast level 10 firestorm on striking",
            "+3 to Druid Skill LEvels",
            "+16 t all AttrIbutEs",
            "All resistances +i5",
            "+8 to Light Radius",
            "LEvel 30 Hydra (io/Io ChargEs)",
        ],
        detected_rarity="Unique",
    )
    assert torch.name == "Hellfire Torch"
    assert torch.stats.get("skill_druid") == 3
    assert torch.stats.get("all_attr") == "+16 Attr"
    assert torch.stats.get("all_res") == "+15 All Res"
    torch_create = build_traderie_create_url(torch.traderie_search_term, stats=torch.stats, rarity=torch.rarity)
    assert "item=hellfire-torch" in torch_create
    assert "prop_488=3" in torch_create
    assert "prop_727=16" in torch_create
    assert "prop_441=15" in torch_create
    # In percent mode (+/-10%), Druid Skills stay exact (3..3) while All Attr (14..18) & All Res (13..17) flex!
    torch_pct = build_traderie_url(
        torch.traderie_search_term,
        stats=torch.stats,
        rarity=torch.rarity,
        settings={"stat_tolerance_mode": "percent", "stat_tolerance": "10"},
    )
    # Default variable_stats_only=true: Hellfire Torch sends ONLY Class Skill, All Attr, All Res (skips static Light Radius & Req Lvl)
    assert "prop_488Min=3&prop_488Max=3" in torch_pct
    assert "prop_727Min=14&prop_727Max=18" in torch_pct
    assert "prop_441Min=13&prop_441Max=17" in torch_pct
    assert "prop_422" not in torch_pct
    assert "prop_422" not in torch_create
    assert "prop_796" not in torch_create

    # 13. Death Runeword in Ethereal Decapitator (variable_stats_only=true -> ONLY Decapitator, Ethereal, ED%!)
    death = parse_tooltip_lines(
        [
            "DEATH",
            "DECAPITATOR",
            "'HelElVexOrtGul'",
            "Two-Hand Damage: 326 to 915",
            "Required Level: 55",
            "+344% Enhanced Damage",
            "+50 to Attack Rating",
            "7% Mana Stolen Per Hit",
            "+50% Chance of Crushing Blow",
            "Ethereal (Cannot be Repaired), Socketed (5)",
        ],
        detected_rarity="Unique",
    )
    assert death.rarity == "Runeword"
    assert death.name == "Death"
    assert death.base_type == "Decapitator"
    assert death.ethereal is True
    assert death.stats.get("ed_dmg") == "+344% EDmg"
    assert death.stats.get("mana_leech") == "7% ML"
    assert death.stats.get("crushing_blow") == "+50% CB"
    death_create = build_traderie_create_url(
        death.traderie_search_term,
        stats=death.stats,
        ethereal=death.ethereal,
        sockets=death.sockets,
        rarity=death.rarity,
        base_type=death.base_type,
    )
    assert "item=death" in death_create
    assert "prop_Base%20Item%20%28Axe%2C%20Sword%29%205=Decapitator" in death_create
    assert "prop_Ethereal=true" in death_create
    assert "prop_510=344" in death_create
    # Static stats on Death (7% ML, 50% CB, +50 AR, Req Lvl 55) are skipped under variable_stats_only=true
    assert "prop_463" not in death_create
    assert "prop_567" not in death_create
    assert "prop_423" not in death_create
    assert "prop_796" not in death_create
    # All-stats mode still emits them when requested
    death_all = build_traderie_create_url(
        death.traderie_search_term,
        stats=death.stats,
        ethereal=death.ethereal,
        sockets=death.sockets,
        rarity=death.rarity,
        base_type=death.base_type,
        settings={"variable_stats_only": "false"},
    )
    assert "prop_463=7" in death_all
    assert "prop_567=50" in death_all

    # 14. Infinity Runeword in Scythe with '- 51% tO Enemy LighTning ResisTance' (space after minus)
    inf = parse_tooltip_lines(
        [
            "INfInItY",
            "SCYTHE",
            "'BErmALBERIST'",
            "Required Level: 63",
            "+287% EnhancEd Damage",
            "- 51% tO Enemy LighTning ResisTance",
            "+40% Chance of Crushing Blow",
            "30% BEtter Chance of Getting mAgic ITEmS",
            "Socketed [4]",
        ],
        detected_rarity="Unique",
    )
    assert inf.rarity == "Runeword"
    assert inf.name == "Infinity"
    assert inf.base_type == "Scythe"
    assert inf.stats.get("ed_dmg") == "+287% EDmg"
    assert inf.stats.get("minus_light_res") == 51
    assert inf.stats.get("minus_res") == "-51% Enemy Lightning Res"
    inf_create = build_traderie_create_url(
        inf.traderie_search_term,
        stats=inf.stats,
        ethereal=inf.ethereal,
        sockets=inf.sockets,
        rarity=inf.rarity,
        base_type=inf.base_type,
    )
    assert "item=infinity" in inf_create
    assert "prop_Base%20Item%20%28Polearm%2C%20Spear%29%204=Scythe" in inf_create
    assert "prop_510=287" in inf_create
    assert "prop_736=51" in inf_create
    # Static Infinity stats (40% CB, 30% MF, Req Lvl 63) skipped under variable_stats_only=true
    assert "prop_567" not in inf_create
    assert "prop_461" not in inf_create
    assert "prop_796" not in inf_create


def test_fullscreen_tooltip_auto_crop():
    # Create a noisy 1920x1080 background and paste a dark tooltip near cursor (960, 620)
    bg = Image.new("RGB", (1920, 1080), (95, 72, 60))
    tooltip = _render_tooltip(
        [
            ("IST RUNE", (255, 168, 0)),
            ("Can be Inserted into Socketed Items", (240, 240, 240)),
            ("Required Level: 51", (240, 240, 240)),
        ],
        width=460,
    )
    bg.paste(tooltip, (730, 320))

    cropped = detect_tooltip_crop(bg, cursor_pos=(960, 560))
    assert cropped.width < 600
    assert cropped.height < 300

    ocr = run_ocr_on_image(bg, cursor_pos=(960, 560), auto_crop=True)
    parsed = parse_tooltip_lines([l.text for l in ocr.lines], detected_rarity=ocr.detected_rarity)
    assert parsed.name == "Ist Rune"


def test_very_tall_framed_tooltip_with_two_line_footer_and_broken_top_border():
    """Regression test: tall (>900px) D2R tooltip with 2-line footer and broken top border over dark grass."""
    # Simulate dark green Cow-Level grass background (~RGB 42, 48, 36; gray ~45)
    bg = Image.new("RGB", (1920, 1080), (42, 48, 36))
    gold = (199, 179, 119)
    white = (235, 235, 235)
    blue = (105, 105, 255)
    gray = (155, 155, 155)

    body_lines = [
        ("ENIGMA", gold),
        ("MAGE PLATE", gray),
        ("'JahIthBer'", gold),
        ("Defense: 1036", white),
        ("Durability: 60 of 60", white),
        ("Required Strength: 55", white),
        ("Required Level: 65", white),
        ("+2 to All Skills", blue),
        ("+45% Faster Run/Walk", blue),
        ("+1 to Teleport", blue),
        ("+775 Defense", blue),
        ("+74 to Strength (Based on Character Level)", blue),
        ("Increase Maximum Life 5%", blue),
        ("Damage Reduced by 8%", blue),
        ("+14 Life After Each Kill", blue),
        ("15% Damage Taken Goes to Mana", blue),
        ("99% Better Chance of Getting Magic Items", blue),
        ("Socketed (3)", blue),
        ("+10% Enhanced Defense", blue),
        ("Increase Maximum Durability 15%", blue),
        ("+20 to Energy", blue),
        ("+25 to Mana", blue),
        ("All Resistances +15", blue),
        ("+10% Faster Hit Recovery", blue),
        ("+5 to Light Radius", blue),
        ("Replenish Life +8", blue),
    ]
    footer_lines = [
        ("Ctrl + Left Click to Move to Inventory", gray),
        ("Hold Shift to Compare", gray),
    ]

    font = _load_font(22)
    box_w = 560
    line_h = 31
    body_h = 20 + line_h * len(body_lines) + 12  # ~838px
    footer_h = 72
    total_h = body_h + footer_h  # ~910px tall!
    x0, y0 = 280, 60

    draw = ImageDraw.Draw(bg)
    # Dark translucent tooltip box
    draw.rectangle([x0, y0, x0 + box_w, y0 + total_h], fill=(10, 10, 12))
    # Crisp 1px gray outer frame & divider above 2-line footer
    border_col = (105, 105, 110)
    draw.rectangle([x0, y0, x0 + box_w, y0 + total_h], outline=border_col, width=1)
    y_div = y0 + body_h
    draw.line([(x0, y_div), (x0 + box_w, y_div)], fill=border_col, width=1)
    # Deliberately break the top border with bright orange fire patches so naive H-line detection misses y0!
    for gx in range(x0 + 40, x0 + box_w - 40, 80):
        draw.line([(gx, y0), (gx + 30, y0)], fill=(255, 140, 20), width=2)

    y = y0 + 14
    for text, col in body_lines:
        bb = draw.textbbox((0, 0), text, font=font)
        tw = bb[2] - bb[0]
        draw.text((x0 + (box_w - tw) // 2, y), text, fill=col, font=font)
        y += line_h

    fy = y_div + 8
    for text, col in footer_lines:
        bb = draw.textbbox((0, 0), text, font=font)
        tw = bb[2] - bb[0]
        draw.text((x0 + (box_w - tw) // 2, fy), text, fill=col, font=font)
        fy += 30

    # Cursor hovering near the bottom of the screen
    cropped = detect_tooltip_crop(bg, cursor_pos=(520, 990))
    assert cropped.height > 750, f"Expected full tall tooltip body, got height={cropped.height}"
    assert cropped.height < body_h + 20, f"Expected footer trimmed, got height={cropped.height}"

    ocr = run_ocr_on_image(bg, cursor_pos=(520, 990), auto_crop=True)
    parsed = parse_tooltip_lines([l.text for l in ocr.lines], detected_rarity=ocr.detected_rarity)
    assert parsed.rarity == "Runeword"
    assert parsed.name == "Enigma"
    assert parsed.base_type == "Mage Plate"
    assert parsed.stats.get("mf") == "99% MF"
    assert parsed.stats.get("frw") == "45% FRW"


def test_wide_runeword_tooltip_broken_by_vertical_inventory_pillar():
    """Regression test: wide Death Runeword tooltip whose horizontal borders are broken by an Inventory pillar."""
    bg = Image.new("RGB", (1920, 1080), (50, 52, 42))
    draw = ImageDraw.Draw(bg)
    x0, y0, box_w, box_h = 820, 120, 860, 480
    # Dark translucent tooltip box + crisp 1px outer frame
    draw.rectangle([x0, y0, x0 + box_w, y0 + box_h], fill=(10, 10, 12))
    draw.rectangle([x0, y0, x0 + box_w, y0 + box_h], outline=(105, 105, 110), width=1)
    # Break BOTH top and bottom horizontal borders with a 28px Inventory pillar right at x=1200!
    pillar_x = 1200
    draw.line([(pillar_x, y0), (pillar_x + 28, y0)], fill=(12, 12, 14), width=3)
    draw.line([(pillar_x, y0 + box_h), (pillar_x + 28, y0 + box_h)], fill=(12, 12, 14), width=3)
    # Render wide Death Runeword lines spanning across the broken pillar
    font = _load_font(22)
    lines = [
        ("DEATH", (199, 179, 119)),
        ("DECAPITATOR", (155, 155, 155)),
        ("'HelElVexOrtGul'", (199, 179, 119)),
        ("Two-Hand Damage: 326 to 915", (235, 235, 235)),
        ("100% Chance to cast level 44 Chain Lightning When You Die", (105, 105, 255)),
        ("+344% Enhanced Damage", (105, 105, 255)),
        ("7% Mana Stolen Per Hit", (105, 105, 255)),
        ("+50% Chance of Crushing Blow", (105, 105, 255)),
        ("Ethereal (Cannot be Repaired), Socketed (5)", (105, 105, 255)),
    ]
    y = y0 + 24
    for txt, col in lines:
        bb = draw.textbbox((0, 0), txt, font=font)
        tw = bb[2] - bb[0]
        draw.text((x0 + (box_w - tw) // 2, y), txt, fill=col, font=font)
        y += 44

    cropped = detect_tooltip_crop(bg, cursor_pos=(1380, 260))
    assert cropped.width >= box_w - 20, f"Wide tooltip was sliced! Got width={cropped.width}, expected ~{box_w}"
    ocr = run_ocr_on_image(bg, cursor_pos=(1380, 260), auto_crop=True)
    parsed = parse_tooltip_lines([l.text for l in ocr.lines], detected_rarity=ocr.detected_rarity)
    assert parsed.rarity == "Runeword"
    assert parsed.name == "Death"
    assert parsed.base_type == "Decapitator"
    assert parsed.stats.get("ed_dmg") == "+344% EDmg"


def test_borderless_equipped_tooltip_over_inventory_grid_not_sliced():
    """Regression test: borderless equipped Unique tooltip (Skin of the Vipermagi) over Inventory grid lines."""
    bg = Image.new("RGB", (1920, 1080), (54, 48, 42))
    draw = ImageDraw.Draw(bg)
    # Inventory backpack panel with brass horizontal grid dividers running behind the tooltip
    draw.rectangle([1230, 110, 1798, 860], fill=(38, 34, 30), outline=(120, 112, 96), width=2)
    draw.line([(1270, 466), (1712, 466)], fill=(125, 118, 102), width=1)
    draw.line([(1270, 601), (1712, 601)], fill=(125, 118, 102), width=1)

    # Borderless translucent black equipped tooltip spanning y=468..820 right over the y=601 divider
    x0, y0, box_w, box_h = 1339, 468, 365, 352
    draw.rectangle([x0, y0, x0 + box_w, y0 + box_h], fill=(8, 8, 10))
    # Faint Inventory divider peeking at sides (y=466 and y=601 outside/faintly inside)
    draw.line([(1270, 466), (1712, 466)], fill=(115, 110, 98), width=1)
    draw.line([(1270, 601), (1338, 601)], fill=(115, 110, 98), width=1)
    draw.line([(1705, 601), (1712, 601)], fill=(115, 110, 98), width=1)

    font = _load_font(19)
    lines = [
        ("SKIN OF THE VIPERMAGI", (199, 179, 119)),
        ("SERPENTSKIN ARMOR", (199, 179, 119)),
        ("Defense: 279", (105, 105, 255)),
        ("Durability: 16 of 24", (235, 235, 235)),
        ("Required Strength: 43", (235, 235, 235)),
        ("Required Level: 47", (235, 235, 235)),
        ("+1 to All Skills", (105, 105, 255)),
        ("+30% Faster Cast Rate", (105, 105, 255)),
        ("+120% Enhanced Defense", (105, 105, 255)),
        ("All Resistances +35", (105, 105, 255)),
        ("Magic Damage Reduced by 11", (105, 105, 255)),
        ("Socketed (1)", (105, 105, 255)),
    ]
    y = y0 + 10
    for txt, col in lines:
        bb = draw.textbbox((0, 0), txt, font=font)
        tw = bb[2] - bb[0]
        draw.text((x0 + (box_w - tw) // 2, y), txt, fill=col, font=font)
        y += 27

    cropped = detect_tooltip_crop(bg, cursor_pos=(1510, 365))
    assert cropped.height >= 330, f"Borderless equipped tooltip was sliced! Got height={cropped.height}"
    ocr = run_ocr_on_image(bg, cursor_pos=(1510, 365), auto_crop=True)
    parsed = parse_tooltip_lines([l.text for l in ocr.lines], detected_rarity=ocr.detected_rarity)
    assert parsed.rarity == "Unique"
    assert parsed.name == "Skin of the Vipermagi"
    assert parsed.stats.get("fcr") == "30% FCR"
    assert parsed.stats.get("all_res") == "+35 All Res"
    assert parsed.stats.get("mdr") == "MDR 11"
    assert parsed.sockets == 1
    rq = compute_roll_quality(parsed.name, parsed.stats, parsed.rarity, base_type=parsed.base_type)
    assert rq is not None
    assert rq["overall_pct"] == 75  # All Res 35/35 (100%) + MDR 11/13 (50%) -> avg 75%
    assert rq["is_perfect"] is False


def test_socketed_um_rune_in_vipermagi_and_base_roll_quality():
    """Socketed runes ('Um', 'UmMm' stutter, 'BerBer') stay Unique, emit prop_Sockets + prop_402 + prop_414, and subtract rune bonus for Roll Quality %."""
    # 1. Perfect 35 All Res Vipermagi socketed with Um -> displays +50 All Res, base roll 35 (100% ★)
    parsed = parse_tooltip_lines(
        [
            "Skin of the Vipermagi",
            "Serpentskin Armor",
            "'UmMm'",  # also tests Exocet LSTM stutter recovery -> ['Um']
            "Defense: 279",
            "+1 to all Skills",
            "+30% Faster Cast Rate",
            "+120% Enhanced Defense",
            "All Resistances +50",
            "Magic Damage Reduced by 11",
            "Socketed (1)",
        ],
        detected_rarity="Unique",
    )
    assert parsed.rarity == "Unique"  # Must NOT be misclassified as Runeword!
    assert parsed.sockets == 1
    assert parsed.stats.get("socketed_runes") == ["Um"]
    assert "1os [Um]" in parsed.summary_note

    rq = compute_roll_quality(parsed.name, parsed.stats, parsed.rarity, sockets=parsed.sockets, base_type=parsed.base_type)
    assert rq is not None
    assert rq["overall_pct"] == 75
    res_entry = next(s for s in rq["stats"] if s["key"] == "all_res")
    assert res_entry["value"] == 35
    assert res_entry["raw_value"] == 50
    assert res_entry["socket_bonus"] == 15
    assert res_entry["perfect"] is True

    # 2. Mid-roll 28 All Res Vipermagi socketed with Um -> displays +43 All Res, base roll 28 (53%, NOT fake 100%!)
    mid = parse_tooltip_lines(
        [
            "Skin of the Vipermagi",
            "Serpentskin Armor",
            "'Um'",
            "All Resistances +43",
            "Magic Damage Reduced by 11",
            "Socketed (1)",
        ],
        detected_rarity="Unique",
    )
    rq_mid = compute_roll_quality(mid.name, mid.stats, mid.rarity, sockets=mid.sockets, base_type=mid.base_type)
    assert rq_mid is not None
    mid_res = next(s for s in rq_mid["stats"] if s["key"] == "all_res")
    assert mid_res["value"] == 28
    assert mid_res["pct"] == 53
    assert mid_res["perfect"] is False

    # 3. Traderie Create Listing & Price Check URLs separate base roll (All Res 35) from socketed rune (Um Rune)
    create_u = build_traderie_create_url(
        parsed.traderie_search_term,
        stats=parsed.stats,
        sockets=parsed.sockets,
        rarity=parsed.rarity,
        base_type=parsed.base_type,
    )
    assert "prop_Sockets=Um%20Rune" in create_u
    assert "prop_402=1" in create_u
    assert "prop_414=11" in create_u
    assert "prop_441=35" in create_u

    pc_u = build_traderie_url(
        parsed.traderie_search_term,
        stats=parsed.stats,
        sockets=parsed.sockets,
        rarity=parsed.rarity,
        base_type=parsed.base_type,
    )
    assert "prop_Sockets=Um%20Rune" in pc_u
    assert "prop_402Min=1&prop_402Max=1" in pc_u
    assert "prop_414Min=11&prop_414Max=11" in pc_u
    assert "prop_441Min=35&prop_441Max=35" in pc_u

    # 4. Double identical rune ('BerBer') in Unique Crown of Ages stays Unique, NOT Runeword
    coa = parse_tooltip_lines(
        ["Crown of Ages", "Corona", "'BerBer'", "All Resistances +30", "Socketed (2)"],
        detected_rarity="Unique",
    )
    assert coa.rarity == "Unique"
    assert coa.stats.get("socketed_runes") == ["Ber", "Ber"]
    assert coa.sockets == 2

    # 5. Griffon's Eye maps +14% to Lightning Skill Damage -> prop_743 & -16% Enemy Light Res -> prop_736
    grif = parse_tooltip_lines(
        [
            "Griffon's Eye",
            "Diadem",
            "Defense: 229",
            "Required Level: 76",
            "+1 to all Skills",
            "+25% Faster Cast Rate",
            "+14% to Lightning Skill Damage",
            "-16% to Enemy Lightning Resistance",
            "+178 Defense",
            "24% Better Chance of Getting Magic Items",
            "Socketed (1)",
        ],
        detected_rarity="Unique",
    )
    assert grif.stats.get("plus_light_dmg") == 14
    assert grif.stats.get("minus_light_res") == 16
    grif_create = build_traderie_create_url(
        grif.traderie_search_term, stats=grif.stats, sockets=grif.sockets, rarity=grif.rarity, base_type=grif.base_type
    )
    assert "prop_743=14" in grif_create
    assert "prop_736=16" in grif_create
    assert "prop_399=178" in grif_create
    assert "prop_1855=229" in grif_create
    assert "prop_461" not in grif_create  # static/socketed MF omitted from Griffon's Eye variable stats
    grif_pc = build_traderie_url(
        grif.traderie_search_term,
        stats=grif.stats,
        sockets=grif.sockets,
        rarity=grif.rarity,
        settings={"price_check_target": "price-check"},
        base_type=grif.base_type,
    )
    assert "/price-check/griffons-eye?" in grif_pc
    assert "prop_743Min=14&prop_743Max=14" in grif_pc
    assert "prop_736Min=16&prop_736Max=16" in grif_pc
    grif_rq = compute_roll_quality(grif.name, grif.stats, grif.rarity, sockets=grif.sockets, base_type=grif.base_type)
    assert grif_rq is not None
    assert grif_rq["overall_pct"] == 59  # -16 (20%) + +178 Def (78%) + +14% Light Dmg (80%) -> avg 59%
    assert any(s["key"] == "plus_light_dmg" and s["value"] == 14 for s in grif_rq["stats"])


def test_fastapi_end_to_end_and_batch_folder(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "test.db"
    cap_dir = tmp_path / "captures"
    app = create_app(db_path=db_file, captures_dir=cap_dir)
    client = TestClient(app)

    # 1. Upload scan
    img = _render_tooltip(
        [
            ("MARA'S KALEIDOSCOPE", (199, 179, 119)),
            ("AMULET", (199, 179, 119)),
            ("+2 to All Skills", (105, 105, 255)),
            ("+5 to All Attributes", (105, 105, 255)),
            ("All Resistances +29", (105, 105, 255)),
        ]
    )
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    r = client.post(
        "/api/scan/upload",
        files={"file": ("mara.png", buf, "image/png")},
        data={"mule_location": "Mule-Jewelry / Tab 1"},
    )
    assert r.status_code == 200
    created = r.json()
    assert created["rarity"] == "Unique"
    assert created["mule_location"] == "Mule-Jewelry / Tab 1"
    assert created["stats"].get("all_res") == "+29 All Res"
    assert created["roll_quality"] is not None
    assert created["roll_quality"]["overall_pct"] == 90
    assert created["roll_quality"]["tier"] == "high"
    assert created["roll_quality"]["is_perfect"] is False
    # With default variable_stats_only=true, static '+2 to All Skills' / '+5 Attr' are hidden from Mara's summary_note
    assert "+29 All Res" in created["summary_note"]
    assert "+2 to All Skills" not in created["summary_note"]

    # Toggling variable_stats_only=false shows static stats again in summary_note dynamically
    client.put("/api/settings", json={"settings": {"variable_stats_only": "false"}})
    mara_all = client.get("/api/items").json()["items"][0]
    assert "+2 to All Skills" in mara_all["summary_note"]
    assert "+29 All Res" in mara_all["summary_note"]
    client.put("/api/settings", json={"settings": {"variable_stats_only": "true"}})

    # 2. Update asking price and status -> listed_at tracked & stale listing reminders work
    r = client.patch(
        f"/api/items/{created['id']}",
        json={"asking_price": "Ohm", "status": "listed"},
    )
    assert r.status_code == 200
    assert r.json()["asking_price"] == "Ohm"
    assert r.json()["status"] == "listed"
    assert r.json()["listed_at"] != ""
    assert r.json()["is_stale"] is False
    assert client.get("/api/items").json()["summary"]["counts"]["stale"] == 0

    # Backdate listed_at to 48h ago -> item becomes stale & appears under status=stale filter
    r_old = client.patch(
        f"/api/items/{created['id']}",
        json={"listed_at": "2020-01-01T00:00:00+00:00"},
    )
    assert r_old.status_code == 200
    assert r_old.json()["is_stale"] is True
    assert r_old.json()["listed_hours"] >= 24.0
    stale_res = client.get("/api/items?status=stale").json()
    assert stale_res["summary"]["counts"]["stale"] == 1
    assert len(stale_res["items"]) == 1 and stale_res["items"][0]["id"] == created["id"]

    # Reset timer ("Mark Refreshed") clears stale flag
    r_bump = client.patch(f"/api/items/{created['id']}", json={"listed_at": "now"})
    assert r_bump.status_code == 200
    assert r_bump.json()["is_stale"] is False
    assert client.get("/api/items?status=stale").json()["items"] == []

    # 3. Export trade list & CSV
    r_ft = client.get("/api/export/tradelist?status=listed")
    assert r_ft.status_code == 200
    assert "Ohm" in r_ft.text

    r_csv = client.get("/api/export/csv")
    assert r_csv.status_code == 200
    assert "Mule-Jewelry / Tab 1" in r_csv.text

    # 4. Batch folder scan + deduplication
    shots = tmp_path / "shots"
    shots.mkdir()
    img.save(shots / "shot1.png")
    res1 = scan_folder(shots, mule_override="BatchMule", db_path=db_file, captures_dir=cap_dir)
    assert res1["scanned_count"] == 1
    assert res1["skipped_count"] == 0

    res2 = scan_folder(shots, mule_override="BatchMule", db_path=db_file, captures_dir=cap_dir)
    assert res2["scanned_count"] == 0
    assert res2["skipped_count"] == 1

    # 5. Settings update (global platform) & independent per-item Ladder / Mode realms
    r_set = client.put(
        "/api/settings",
        json={"settings": {"platform": "xbox"}},
    )
    assert r_set.status_code == 200
    s_out = r_set.json()["settings"]
    assert s_out["platform"] == "xbox"
    assert "battletag" not in s_out
    assert "game_name" not in s_out

    items_before = client.get("/api/items").json()["items"]
    assert len(items_before) == 2
    # Item 0 switched to Non-Ladder + Hardcore; Item 1 stays Ladder + Softcore
    r_realm = client.patch(
        f"/api/items/{items_before[0]['id']}",
        json={"ladder": "Non-Ladder", "mode": "Hardcore"},
    )
    assert r_realm.status_code == 200
    assert "prop_Platform=xbox" in r_realm.json()["traderie_create_url"]
    assert "prop_Mode=hardcore" in r_realm.json()["traderie_create_url"]
    assert "prop_Ladder=false" in r_realm.json()["traderie_create_url"]

    nl_only = client.get("/api/items?ladder=Non-Ladder&mode=Hardcore").json()["items"]
    assert len(nl_only) == 1 and nl_only[0]["id"] == items_before[0]["id"]
    l_only = client.get("/api/items?ladder=Ladder&mode=Softcore").json()["items"]
    assert len(l_only) == 1 and l_only[0]["id"] == items_before[1]["id"]
    assert "prop_Ladder=true" in l_only[0]["traderie_create_url"]
    assert "prop_Mode=softcore" in l_only[0]["traderie_create_url"]

    # 6. Batch open & batch status & batch delete
    opened_urls: list[str] = []
    monkeypatch.setattr("d2r_trade_helper.server.webbrowser.open_new_tab", opened_urls.append)
    monkeypatch.setattr("d2r_trade_helper.server.webbrowser.open", opened_urls.append)
    all_ids = [it["id"] for it in client.get("/api/items").json()["items"]]
    assert len(all_ids) == 2

    # Check Exact, Percent, and Fixed Price Check URLs directly on an item (defaults to Traderie Price Check Tool)
    first_item = client.get("/api/items").json()["items"][0]
    assert "/price-check/maras-kaleidoscope?" in first_item["traderie_url_exact"]
    assert "prop_441Min=29&prop_441Max=29" in first_item["traderie_url_exact"]
    assert "prop_441Min=26&prop_441Max=32" in first_item["traderie_url_percent"]
    assert "prop_441Min=27&prop_441Max=31" in first_item["traderie_url_fixed"]
    r_pc_pts = client.post(f"/api/items/{first_item['id']}/open-traderie?target=product&mode=fixed")
    assert r_pc_pts.status_code == 200
    assert "/price-check/maras-kaleidoscope?" in r_pc_pts.json()["url"]
    assert "prop_441Min=27&prop_441Max=31" in r_pc_pts.json()["url"]

    # Switch price_check_target -> Recent Trades (/product/<slug>/recent) and Active Listings (/product/<slug>)
    client.put("/api/settings", json={"settings": {"price_check_target": "recent"}})
    item_recent = client.get("/api/items").json()["items"][0]
    assert "/product/maras-kaleidoscope/recent?" in item_recent["traderie_url_exact"]
    client.put("/api/settings", json={"settings": {"price_check_target": "listings"}})
    item_listings = client.get("/api/items").json()["items"][0]
    assert "/product/maras-kaleidoscope?" in item_listings["traderie_url_exact"]
    client.put("/api/settings", json={"settings": {"price_check_target": "price-check"}})
    opened_urls.clear()

    r_bo = client.post("/api/items/batch-open", json={"item_ids": all_ids, "target": "create"})
    assert r_bo.status_code == 200
    assert r_bo.json()["opened_count"] == 2
    assert len(opened_urls) == 2
    assert all("/listings/create?item=" in u for u in opened_urls)

    r_bs = client.post("/api/items/batch-status", json={"item_ids": all_ids, "status": "sold"})
    assert r_bs.status_code == 200
    assert r_bs.json()["updated_count"] == 2

    # 7. Characters / Mules CRUD, Realm inheritance, Ladder -> Non-Ladder season migration & batch move
    r_ch = client.post(
        "/api/characters",
        json={
            "name": "StormDruid",
            "char_class": "Druid",
            "role": "Main",
            "mode": "Softcore",
            "ladder": "Ladder",
        },
    )
    assert r_ch.status_code == 200
    druid_id = r_ch.json()["id"]
    assert r_ch.json()["name"] == "StormDruid"
    assert r_ch.json()["mode"] == "Softcore"
    assert r_ch.json()["ladder"] == "Ladder"

    r_hc = client.post(
        "/api/characters",
        json={
            "name": "HcBarb",
            "char_class": "Barbarian",
            "role": "Mule",
            "mode": "Hardcore",
            "ladder": "Ladder",
        },
    )
    assert r_hc.status_code == 200
    hc_id = r_hc.json()["id"]

    # Assigning item 0 to StormDruid inherits StormDruid's Ladder Softcore realm automatically;
    # assigning item 1 to HcBarb inherits Ladder Hardcore
    r_ba1 = client.post(
        "/api/items/batch-assign",
        json={"item_ids": [all_ids[0]], "character_name": "StormDruid", "stash_tab": "Personal"},
    )
    assert r_ba1.status_code == 200 and r_ba1.json()["updated_count"] == 1
    r_ba2 = client.post(
        "/api/items/batch-assign",
        json={"item_ids": [all_ids[1]], "character_name": "HcBarb", "stash_tab": "Inventory"},
    )
    assert r_ba2.status_code == 200 and r_ba2.json()["updated_count"] == 1

    filtered = client.get("/api/items?character=StormDruid&tab=Personal").json()["items"]
    assert len(filtered) == 1
    assert filtered[0]["mule_location"] == "StormDruid / Personal"
    assert filtered[0]["ladder"] == "Ladder" and filtered[0]["mode"] == "Softcore"
    assert "prop_Ladder=true" in filtered[0]["traderie_create_url"]
    assert "prop_Mode=softcore" in filtered[0]["traderie_create_url"]

    chars = client.get("/api/characters").json()["characters"]
    druid_row = next(c for c in chars if c["name"] == "StormDruid")
    assert druid_row["item_count"] == 1

    # Single-character Ladder season end: StormDruid (Ladder SC -> Non-Ladder SC)
    r_mig = client.post(f"/api/characters/{druid_id}/to-non-ladder")
    assert r_mig.status_code == 200
    assert r_mig.json()["character"]["ladder"] == "Non-Ladder"
    assert r_mig.json()["character"]["mode"] == "Softcore"
    assert r_mig.json()["moved_items"] == 1

    druid_items = client.get("/api/items?character=StormDruid").json()["items"]
    assert len(druid_items) == 1
    assert druid_items[0]["ladder"] == "Non-Ladder" and druid_items[0]["mode"] == "Softcore"
    assert "prop_Ladder=false" in druid_items[0]["traderie_create_url"]
    assert "prop_Mode=softcore" in druid_items[0]["traderie_create_url"]

    # Rename character: updates character + all its items & mule_location cleanly; rejects reserved/duplicate names
    r_ren = client.patch(f"/api/characters/{druid_id}", json={"name": "WindDruid"})
    assert r_ren.status_code == 200
    assert r_ren.json()["character"]["name"] == "WindDruid"
    assert r_ren.json()["renamed_items"] == 1
    wind_items = client.get("/api/items?character=WindDruid").json()["items"]
    assert len(wind_items) == 1
    assert wind_items[0]["mule_location"] == "WindDruid / Personal"
    assert client.patch(f"/api/characters/{druid_id}", json={"name": "Shared Stash"}).status_code == 400
    assert client.patch(f"/api/characters/{druid_id}", json={"name": "HcBarb"}).status_code == 400

    # Bulk character-to-character item transfer (WindDruid -> HcBarb)
    r_xfer = client.post(
        "/api/items/transfer",
        json={
            "from_character": "WindDruid",
            "from_tab": "all",
            "to_character": "HcBarb",
            "to_tab": "keep",
        },
    )
    assert r_xfer.status_code == 200
    assert r_xfer.json()["moved_count"] == 1
    assert client.get("/api/items?character=WindDruid").json()["items"] == []
    hc_after_xfer = client.get("/api/items?character=HcBarb").json()["items"]
    assert len(hc_after_xfer) == 2
    assert all(it["mode"] == "Hardcore" and it["ladder"] == "Ladder" for it in hc_after_xfer)
    # Move back so subsequent Hardcore season-reset assertion sees expected count
    r_xfer_back = client.post(
        "/api/items/transfer",
        json={
            "from_character": "HcBarb",
            "from_tab": "Personal",
            "to_character": "WindDruid",
            "to_tab": "Personal",
        },
    )
    assert r_xfer_back.status_code == 200 and r_xfer_back.json()["moved_count"] == 1

    # HcBarb is still Ladder Hardcore until season reset runs for Hardcore
    hc_items_before = client.get("/api/items?character=HcBarb").json()["items"]
    assert len(hc_items_before) == 1
    assert hc_items_before[0]["ladder"] == "Ladder" and hc_items_before[0]["mode"] == "Hardcore"

    r_season = client.post(
        "/api/characters/end-season",
        json={"mode": "Hardcore", "include_shared_stash": True},
    )
    assert r_season.status_code == 200
    assert r_season.json()["moved_characters"] == 1
    assert r_season.json()["moved_items"] == 1

    hc_items_after = client.get("/api/items?character=HcBarb").json()["items"]
    assert hc_items_after[0]["ladder"] == "Non-Ladder" and hc_items_after[0]["mode"] == "Hardcore"
    assert "prop_Ladder=false" in hc_items_after[0]["traderie_create_url"]
    assert "prop_Mode=hardcore" in hc_items_after[0]["traderie_create_url"]

    assert client.delete(f"/api/characters/{druid_id}").status_code == 200
    assert client.delete(f"/api/characters/{hc_id}").status_code == 200

    # 8. Auto-routing Gems, Materials & Runes straight to Shared Stash / Gems | Materials | Runes
    from d2r_trade_helper import db
    from d2r_trade_helper.parser import ParsedItem, classify_auto_shared_tab

    assert classify_auto_shared_tab("Flawless Skull", "Gem", "Normal") == "Gems"
    assert classify_auto_shared_tab("Perfect Amethyst", "", "Normal") == "Gems"
    assert classify_auto_shared_tab("Ber Rune", "Rune", "Rune") == "Runes"
    assert classify_auto_shared_tab("Key of Terror", "", "Normal") == "Materials"
    assert classify_auto_shared_tab("Twisted Essence of Suffering", "", "Normal") == "Materials"
    assert classify_auto_shared_tab("Token of Absolution", "", "Normal") == "Materials"
    assert classify_auto_shared_tab("Western Worldstone Shard", "", "Normal") == "Materials"
    assert classify_auto_shared_tab("Talic's Anguish", "", "Normal") == "Materials"
    assert classify_auto_shared_tab("Full Rejuvenation Potion", "", "Normal") == "Materials"
    assert classify_auto_shared_tab("Death", "Decapitator", "Runeword") is None
    assert classify_auto_shared_tab("Tancred's Skull", "Bone Helm", "Set") is None
    assert classify_auto_shared_tab("Jewel of Daring", "Jewel", "Magic") is None

    # Orange D2R Materials (Essences, Token of Absolution, Keys) must NEVER become Crafted equipment or Horadric Cube footer
    tw_ess = parse_tooltip_lines(
        [
            "TwistEd EssencE Suffering",
            "CTRL + SHIFT + LEFT Ciick to meve Te HORAdRIC CUBE",
            "CTRL + LEFT CLICK TO MOVE TO INVENTORY",
        ],
        detected_rarity="Crafted",
    )
    assert tw_ess.name == "Twisted Essence of Suffering"
    assert tw_ess.base_type == "Material"
    assert tw_ess.rarity == "Material"
    assert "prop_Rarity=" not in build_traderie_create_url(tw_ess.traderie_search_term, rarity=tw_ess.rarity)
    assert classify_auto_shared_tab(tw_ess.name, tw_ess.base_type, tw_ess.rarity) == "Materials"

    tok = parse_tooltip_lines(["TeKEn ABSOLuTION"], detected_rarity="Crafted")
    assert tok.name == "Token of Absolution"
    assert tok.base_type == "Material"
    assert tok.rarity == "Material"

    key_d = parse_tooltip_lines(["Ky of Destruction", "Ctrl + Left Click to Move to Inventory"], detected_rarity="Normal")
    assert key_d.name == "Key of Destruction"
    assert key_d.base_type == "Material"

    burn = parse_tooltip_lines(["Burning Essence 田 Terror"], detected_rarity="Crafted")
    assert burn.name == "Burning Essence of Terror"
    assert burn.base_type == "Material"

    vend_jewel = parse_tooltip_lines(
        ["Sell Value: 500", "Jewel", "Can be Inserted into Socketed Items", "Unidentified"],
        detected_rarity="Rare",
    )
    assert vend_jewel.name == "Jewel"
    assert vend_jewel.base_type == "Jewel"

    # Scanning a Gem onto a Ladder Hardcore character keeps Ladder Hardcore realm but routes to Shared Stash / Gems
    db.create_character("GemCarrier", char_class="Sorceress", role="Main", mode="Hardcore", ladder="Ladder", db_path=db_file)
    routed_gem = db.add_item(
        ParsedItem(name="Flawless Skull", base_type="Gem", rarity="Normal", traderie_search_term="Flawless Skull"),
        confidence=0.95,
        character_override="GemCarrier",
        tab_override="Personal",
        db_path=db_file,
    )
    assert routed_gem["character_name"] == "Shared Stash"
    assert routed_gem["stash_tab"] == "Gems"
    assert routed_gem["mule_location"] == "Shared Stash / Gems"
    assert routed_gem["mode"] == "Hardcore" and routed_gem["ladder"] == "Ladder"

    routed_rune = db.add_item(
        ParsedItem(name="Ber Rune", base_type="Rune", rarity="Rune", traderie_search_term="Ber Rune"),
        confidence=0.98,
        character_override="GemCarrier",
        tab_override="Inventory",
        db_path=db_file,
    )
    assert routed_rune["character_name"] == "Shared Stash"
    assert routed_rune["stash_tab"] == "Runes"

    routed_mat = db.add_item(
        ParsedItem(name="Key of Terror", base_type="", rarity="Normal", traderie_search_term="Key of Terror"),
        confidence=0.95,
        character_override="GemCarrier",
        tab_override="Personal",
        db_path=db_file,
    )
    assert routed_mat["character_name"] == "Shared Stash"
    assert routed_mat["stash_tab"] == "Materials"

    shared_counts = client.get("/api/characters").json()["shared_stash_counts"]
    assert shared_counts["all"] == 3
    assert shared_counts["Ladder|Hardcore"] == 3
    all_ids.extend([routed_gem["id"], routed_rune["id"], routed_mat["id"]])

    r_bd = client.post("/api/items/batch-delete", json={"item_ids": all_ids})
    assert r_bd.status_code == 200
    assert r_bd.json()["deleted_count"] == 5
    assert client.get("/api/items").json()["items"] == []


def test_stackable_quantities_and_duplicate_detection(tmp_path: Path):
    """End-to-end: auto-stacking consumables (Runes/Gems/Materials), Qty stepper/export, and exact duplicate resolution."""
    test_stack_db = tmp_path / "stack_test.db"
    test_stack_caps = tmp_path / "stack_caps"
    stack_app = create_app(db_path=test_stack_db, captures_dir=test_stack_caps)
    s_client = TestClient(stack_app)

    # 4a. Scan Ber Rune twice -> auto-stacks into a single row with quantity=2 and cleans redundant PNG
    ber_img = _render_tooltip(
        [
            ("BER RUNE", (255, 165, 0)),
            ("Can be Inserted into Socketed Items", (235, 235, 235)),
            ("Required Level: 63", (235, 235, 235)),
        ]
    )
    buf1 = io.BytesIO()
    ber_img.save(buf1, format="PNG")
    buf1.seek(0)
    r_ber1 = s_client.post("/api/scan/upload", files={"file": ("ber1.png", buf1, "image/png")})
    assert r_ber1.status_code == 200
    ber1 = r_ber1.json()
    assert ber1["name"] == "Ber Rune"
    assert ber1["is_stackable"] is True
    assert ber1["quantity"] == 1
    assert ber1["stacked"] is False

    buf2 = io.BytesIO()
    ber_img.save(buf2, format="PNG")
    buf2.seek(0)
    r_ber2 = s_client.post("/api/scan/upload", files={"file": ("ber2.png", buf2, "image/png")})
    assert r_ber2.status_code == 200
    ber2 = r_ber2.json()
    assert ber2["id"] == ber1["id"]
    assert ber2["quantity"] == 2
    assert ber2["stacked"] is True
    assert len(list(test_stack_caps.glob("*.png"))) == 1  # redundant capture cleaned up!

    # Adjust quantity manually via PATCH -> reflected in Trade List ("5x Ber Rune") and CSV
    r_qty = s_client.patch(f"/api/items/{ber1['id']}", json={"quantity": 5, "asking_price": "Jah"})
    assert r_qty.status_code == 200 and r_qty.json()["quantity"] == 5
    ft_text = s_client.get("/api/export/tradelist?status=scanned").text
    assert "- 5x Ber Rune — Jah" in ft_text
    csv_text = s_client.get("/api/export/csv").text
    assert "Qty" in csv_text and ",5,Ber Rune," in csv_text

    # 4b. Scan identical Mara's Kaleidoscope (+29 All Res) twice + different roll (+24 All Res) once
    mara29 = _render_tooltip(
        [
            ("MARA'S KALEIDOSCOPE", (199, 179, 119)),
            ("AMULET", (199, 179, 119)),
            ("+2 to All Skills", (105, 105, 255)),
            ("All Resistances +29", (105, 105, 255)),
        ]
    )
    mara24 = _render_tooltip(
        [
            ("MARA'S KALEIDOSCOPE", (199, 179, 119)),
            ("AMULET", (199, 179, 119)),
            ("+2 to All Skills", (105, 105, 255)),
            ("All Resistances +24", (105, 105, 255)),
        ]
    )
    m_ids = []
    for tag, im in [("m1.png", mara29), ("m2.png", mara29), ("m3.png", mara24)]:
        b = io.BytesIO()
        im.save(b, format="PNG")
        b.seek(0)
        res = s_client.post("/api/scan/upload", files={"file": (tag, b, "image/png")})
        assert res.status_code == 200
        m_ids.append(res.json())
    assert m_ids[0]["is_duplicate"] is False
    assert m_ids[1]["is_duplicate"] is True and m_ids[1]["duplicate_count"] == 2
    assert m_ids[2]["is_duplicate"] is False  # Different roll (+24) is NOT flagged as duplicate!

    dups_resp = s_client.get("/api/items?status=duplicates").json()
    assert dups_resp["summary"]["counts"]["duplicates"] == 1
    assert dups_resp["summary"]["counts"]["duplicate_groups"] == 1
    assert len(dups_resp["items"]) == 2

    # Stack the 2 identical Mara +29s into Qty ×2 via /api/items/duplicates/resolve (stack_group)
    r_stack_eq = s_client.post(
        "/api/items/duplicates/resolve",
        json={"action": "stack_group", "keep_id": m_ids[0]["id"]},
    )
    assert r_stack_eq.status_code == 200
    assert r_stack_eq.json()["removed_count"] == 1
    after_stack = s_client.get("/api/items").json()
    assert after_stack["summary"]["counts"]["duplicates"] == 0
    kept_mara = next(x for x in after_stack["items"] if x["id"] == m_ids[0]["id"])
    assert kept_mara["quantity"] == 2

    # Upload 2 more identical Mara +24 copies and clean extra copies via action="dedupe_exact"
    for tag in ("m4.png", "m5.png"):
        b = io.BytesIO()
        mara24.save(b, format="PNG")
        b.seek(0)
        assert s_client.post("/api/scan/upload", files={"file": (tag, b, "image/png")}).status_code == 200
    assert s_client.get("/api/items").json()["summary"]["counts"]["duplicates"] == 2
    r_clean = s_client.post("/api/items/duplicates/resolve", json={"action": "dedupe_exact"})
    assert r_clean.status_code == 200
    assert r_clean.json()["removed_count"] == 2
    assert s_client.get("/api/items").json()["summary"]["counts"]["duplicates"] == 0

    # 4c. Per-character & per-item Expansion (Reign of the Warlock vs Lord of Destruction vs Classic)
    r_lod = s_client.post(
        "/api/characters",
        json={
            "name": "LodSorc",
            "char_class": "Sorceress",
            "role": "Main",
            "game_version": "lord of destruction",
            "mode": "Softcore",
            "ladder": "Ladder",
        },
    )
    assert r_lod.status_code == 200
    assert r_lod.json()["game_version"] == "lord of destruction"

    r_cls = s_client.post(
        "/api/characters",
        json={
            "name": "ClassicBarb",
            "char_class": "Barbarian",
            "role": "Mule",
            "game_version": "classic (base game)",
            "mode": "Hardcore",
            "ladder": "Non-Ladder",
        },
    )
    assert r_cls.status_code == 200
    assert r_cls.json()["game_version"] == "classic (base game)"

    # Scan identical Mara's (+24) onto LodSorc -> inherits 'lord of destruction', emits Traderie prop_Game version=lord of destruction,
    # and is NOT flagged as duplicate of the Reign of the Warlock Mara's (+24)!
    b_lod = io.BytesIO()
    mara24.save(b_lod, format="PNG")
    b_lod.seek(0)
    r_lod_item = s_client.post(
        "/api/scan/upload",
        files={"file": ("mara_lod.png", b_lod, "image/png")},
        data={"character_name": "LodSorc", "stash_tab": "Personal"},
    )
    assert r_lod_item.status_code == 200
    lod_it = r_lod_item.json()
    assert lod_it["game_version"] == "lord of destruction"
    assert lod_it["is_duplicate"] is False
    assert "prop_Game%20version=lord%20of%20destruction" in lod_it["traderie_create_url"]
    assert "prop_Game%20version=lord%20of%20destruction" in lod_it["traderie_url_exact"]

    # Filter /api/items by game_version -> only returns LoD items
    lod_list = s_client.get("/api/items?game_version=lord%20of%20destruction").json()
    assert len(lod_list["items"]) == 1
    assert lod_list["items"][0]["id"] == lod_it["id"]
    assert lod_list["summary"]["expansion_counts"]["lord of destruction"] == 1
    assert lod_list["summary"]["expansion_counts"]["reign of the warlock"] >= 2

    # Moving item onto ClassicBarb inherits Classic + Hardcore + Non-Ladder automatically
    r_mv_cls = s_client.patch(
        f"/api/items/{lod_it['id']}",
        json={"character_name": "ClassicBarb", "stash_tab": "Personal"},
    )
    assert r_mv_cls.status_code == 200
    cls_it = r_mv_cls.json()
    assert cls_it["game_version"] == "classic (base game)"
    assert cls_it["mode"] == "Hardcore"
    assert cls_it["ladder"] == "Non-Ladder"
    assert "prop_Game%20version=classic%20%28base%20game%29" in cls_it["traderie_create_url"]

    # Scoped End Season only migrates the requested expansion
    r_lod_l = s_client.post(
        "/api/characters",
        json={"name": "RotwLad", "game_version": "reign of the warlock", "mode": "Softcore", "ladder": "Ladder"},
    )
    assert r_lod_l.status_code == 200
    r_end_lod = s_client.post(
        "/api/characters/end-season",
        json={"mode": "Softcore", "game_version": "lord of destruction", "include_shared_stash": True},
    )
    assert r_end_lod.status_code == 200
    chars_after = {c["name"]: c for c in s_client.get("/api/characters").json()["characters"]}
    assert chars_after["LodSorc"]["ladder"] == "Non-Ladder"
    assert chars_after["RotwLad"]["ladder"] == "Ladder"  # RotW untouched when migrating LoD!

    # 4d. Safe Character Deletion: move items to another character OR delete items atomically
    cls_id = chars_after["ClassicBarb"]["id"]
    rotw_id = chars_after["RotwLad"]["id"]
    r_del_move = s_client.delete(
        f"/api/characters/{cls_id}?item_action=move&target_character=LodSorc&target_tab=Personal"
    )
    assert r_del_move.status_code == 200
    assert r_del_move.json()["deleted"] is True
    assert r_del_move.json()["moved_items"] == 1
    assert s_client.get("/api/items?character=ClassicBarb").json()["items"] == []
    lod_items_after_move = s_client.get("/api/items?character=LodSorc").json()["items"]
    assert len(lod_items_after_move) == 1
    assert lod_items_after_move[0]["game_version"] == "lord of destruction"  # inherited LodSorc's expansion!

    # Delete LodSorc with item_action=delete -> deletes both character and its item atomically
    lod_id = chars_after["LodSorc"]["id"]
    r_del_all = s_client.delete(f"/api/characters/{lod_id}?item_action=delete")
    assert r_del_all.status_code == 200
    assert r_del_all.json()["deleted"] is True
    assert r_del_all.json()["deleted_items"] == 1
    assert s_client.get("/api/items?character=LodSorc").json()["items"] == []
    assert s_client.delete(f"/api/characters/{rotw_id}?item_action=keep").status_code == 200


def test_github_updater_check_and_safe_zip_apply(tmp_path: Path, monkeypatch):
    import urllib.error
    import zipfile

    from d2r_trade_helper import updater

    # 1. Semantic version comparisons
    assert updater.is_newer_version("v0.2.1", "0.2.0") is True
    assert updater.is_newer_version("0.10.0", "0.2.9") is True
    assert updater.is_newer_version("0.2.0", "0.2.0") is False
    assert updater.is_newer_version("0.1.9", "0.2.0") is False

    # 2. Mock GitHub Releases API returning a newer version with a ZIP asset
    fake_release = {
        "tag_name": "v99.0.0",
        "html_url": "https://github.com/Archydude/d2r-trade-helper/releases/tag/v99.0.0",
        "body": "Added auto-updater and Jewel color detection.",
        "zipball_url": "https://api.github.com/repos/Archydude/d2r-trade-helper/zipball/v99.0.0",
        "assets": [
            {
                "name": "d2r-trade-helper-v99.0.0.zip",
                "browser_download_url": "https://github.com/Archydude/d2r-trade-helper/releases/download/v99.0.0/d2r-trade-helper-v99.0.0.zip",
            }
        ],
    }
    monkeypatch.setattr(updater, "_http_get_json", lambda url, timeout=5.0: fake_release)

    info = updater.check_for_updates(current_version="0.2.0", project_root=tmp_path, force=True)
    assert info["status"] == "update_available"
    assert info["update_available"] is True
    assert info["latest_version"] == "99.0.0"
    assert info["download_url"].endswith("d2r-trade-helper-v99.0.0.zip")

    # Already on 99.0.0 -> up to date
    same = updater.check_for_updates(current_version="99.0.0", project_root=tmp_path, force=True)
    assert same["status"] == "up_to_date"
    assert same["update_available"] is False

    # HTTP 404 (private repo or no release published yet) -> graceful no_release
    def _raise_404(url, timeout=5.0):
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    monkeypatch.setattr(updater, "_http_get_json", _raise_404)
    no_rel = updater.check_for_updates(current_version="0.2.0", project_root=tmp_path, force=True)
    assert no_rel["status"] == "no_release"
    assert no_rel["update_available"] is False

    # 3. Safe ZIP extraction updates code while strictly preserving user data/inventory.db
    install_dir = tmp_path / "install"
    (install_dir / "src" / "d2r_trade_helper").mkdir(parents=True)
    (install_dir / "data").mkdir(parents=True)
    (install_dir / "src" / "d2r_trade_helper" / "__init__.py").write_text('__version__ = "0.2.0"\n', encoding="utf-8")
    (install_dir / "data" / "inventory.db").write_text("USER_INVENTORY_MUST_SURVIVE", encoding="utf-8")

    zip_path = tmp_path / "release.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("d2r-trade-helper-v99.0.0/pyproject.toml", 'version = "99.0.0"\n')
        zf.writestr("d2r-trade-helper-v99.0.0/src/d2r_trade_helper/__init__.py", '__version__ = "99.0.0"\n')
        # Even if a zip accidentally contained a data/ folder, updater must ignore it
        zf.writestr("d2r-trade-helper-v99.0.0/data/inventory.db", "OVERWRITTEN_BAD")

    res = updater.apply_zip_update(zip_path, project_root=install_dir, run_uv_sync=False)
    assert res["updated"] is True
    assert res["restart_required"] is True
    assert '99.0.0' in (install_dir / "src" / "d2r_trade_helper" / "__init__.py").read_text(encoding="utf-8")
    assert (install_dir / "data" / "inventory.db").read_text(encoding="utf-8") == "USER_INVENTORY_MUST_SURVIVE"

    # 3b. Strict SHA-256 integrity verification (valid digest, tampered ZIP, mismatch, missing digest, untrusted host)
    import pytest as _pytest

    good_sha = updater.compute_file_sha256(zip_path)
    assert len(good_sha) == 64

    # Valid SHA-256 succeeds and marks sha256_verified=True
    install_sha_ok = tmp_path / "install_sha_ok"
    (install_sha_ok / "src" / "d2r_trade_helper").mkdir(parents=True)
    (install_sha_ok / "data").mkdir(parents=True)
    (install_sha_ok / "src" / "d2r_trade_helper" / "__init__.py").write_text('__version__ = "0.2.0"\n', encoding="utf-8")
    (install_sha_ok / "data" / "inventory.db").write_text("KEEP_ME", encoding="utf-8")
    res_ok = updater.apply_zip_update(zip_path, project_root=install_sha_ok, run_uv_sync=False, expected_sha256=f"sha256:{good_sha}")
    assert res_ok["updated"] is True
    assert res_ok["sha256_verified"] is True
    assert res_ok["sha256"] == good_sha
    assert "SHA-256 verified" in res_ok["message"]

    # Tampered ZIP fails closed before extracting a single file
    tampered_dir = tmp_path / "install_tampered"
    (tampered_dir / "src" / "d2r_trade_helper").mkdir(parents=True)
    (tampered_dir / "src" / "d2r_trade_helper" / "__init__.py").write_text('__version__ = "0.2.0"\n', encoding="utf-8")
    wrong_sha = ("0" if good_sha[0] != "0" else "1") + good_sha[1:]
    with _pytest.raises(ValueError, match="SHA-256 checksum mismatch"):
        updater.apply_zip_update(zip_path, project_root=tampered_dir, run_uv_sync=False, expected_sha256=wrong_sha)
    assert '0.2.0' in (tampered_dir / "src" / "d2r_trade_helper" / "__init__.py").read_text(encoding="utf-8")

    # Cross-check between GitHub API asset.digest and SHA256SUMS.txt
    sums_url = "https://github.com/Archydude/d2r-trade-helper/releases/download/v99.0.0/SHA256SUMS.txt"
    monkeypatch.setattr(updater, "_http_get_text", lambda url, timeout=10.0: f"{good_sha}  d2r-trade-helper-v99.0.0.zip\n")
    assert updater.resolve_expected_sha256(
        asset_name="d2r-trade-helper-v99.0.0.zip",
        asset_sha256=f"sha256:{good_sha}",
        checksum_url=sums_url,
    ) == good_sha

    # Disagreement between GitHub API digest and SHA256SUMS.txt aborts
    with _pytest.raises(RuntimeError, match="disagree"):
        updater.resolve_expected_sha256(
            asset_name="d2r-trade-helper-v99.0.0.zip",
            asset_sha256=f"sha256:{wrong_sha}",
            checksum_url=sums_url,
        )

    # Full apply_update() end-to-end with verified SHA256SUMS.txt + asset.digest
    e2e_dir = tmp_path / "install_e2e_sha"
    (e2e_dir / "src" / "d2r_trade_helper").mkdir(parents=True)
    (e2e_dir / "src" / "d2r_trade_helper" / "__init__.py").write_text('__version__ = "0.2.0"\n', encoding="utf-8")
    signed_release = {
        "tag_name": "v99.0.0",
        "html_url": "https://github.com/Archydude/d2r-trade-helper/releases/tag/v99.0.0",
        "body": "Signed test release",
        "assets": [
            {
                "name": "d2r-trade-helper-v99.0.0.zip",
                "digest": f"sha256:{good_sha}",
                "browser_download_url": "https://github.com/Archydude/d2r-trade-helper/releases/download/v99.0.0/d2r-trade-helper-v99.0.0.zip",
            },
            {
                "name": "SHA256SUMS.txt",
                "browser_download_url": sums_url,
            },
        ],
    }
    monkeypatch.setattr(updater, "_http_get_json", lambda url, timeout=5.0: signed_release)
    monkeypatch.setattr(updater, "_download_to_file", lambda url, dest, timeout=45.0: dest.write_bytes(zip_path.read_bytes()))
    e2e_res = updater.apply_update(project_root=e2e_dir, run_uv_sync=False)
    assert e2e_res["updated"] is True
    assert e2e_res["sha256_verified"] is True
    assert e2e_res["sha256"] == good_sha
    assert '99.0.0' in (e2e_dir / "src" / "d2r_trade_helper" / "__init__.py").read_text(encoding="utf-8")

    # Fail-closed when a release has NO SHA-256 digest and NO SHA256SUMS.txt
    unsigned_dir = tmp_path / "install_unsigned"
    (unsigned_dir / "src" / "d2r_trade_helper").mkdir(parents=True)
    (unsigned_dir / "src" / "d2r_trade_helper" / "__init__.py").write_text('__version__ = "0.2.0"\n', encoding="utf-8")
    monkeypatch.setattr(updater, "_http_get_json", lambda url, timeout=5.0: fake_release)
    with _pytest.raises(RuntimeError, match="no SHA-256 digest"):
        updater.apply_update(project_root=unsigned_dir, run_uv_sync=False)
    assert '0.2.0' in (unsigned_dir / "src" / "d2r_trade_helper" / "__init__.py").read_text(encoding="utf-8")

    # Untrusted download host rejected immediately
    with _pytest.raises(ValueError, match="untrusted host"):
        updater._validate_download_url("https://evil.example/d2r-trade-helper-v99.0.0.zip")
    with _pytest.raises(ValueError, match="untrusted host"):
        updater._validate_download_url("http://github.com/Archydude/d2r-trade-helper/releases/download/v99.0.0/x.zip")

    # 4. FastAPI /api/update/check & /api/release-notes endpoints
    monkeypatch.setattr(updater, "_http_get_json", lambda url, timeout=5.0: fake_release)
    app = create_app(db_path=tmp_path / "api.db", captures_dir=tmp_path / "api_caps")
    client = TestClient(app)

    # 5. Git ahead update check extracts real upcoming release_notes.json highlights (not just "1 new commit")
    import json as _json
    import subprocess as _sp

    bare_repo = tmp_path / "remote.git"
    work_a = tmp_path / "work_a"
    work_b = tmp_path / "work_b"
    _sp.run(["git", "init", "--bare", str(bare_repo)], check=True, capture_output=True)
    _sp.run(["git", "clone", str(bare_repo), str(work_a)], check=True, capture_output=True)
    for k, v in [("user.email", "test@example.com"), ("user.name", "Test")]:
        _sp.run(["git", "config", k, v], cwd=str(work_a), check=True, capture_output=True)
    (work_a / "src" / "d2r_trade_helper" / "data").mkdir(parents=True)
    (work_a / "src" / "d2r_trade_helper" / "__init__.py").write_text('__version__ = "0.2.5"\n', encoding="utf-8")
    (work_a / "src" / "d2r_trade_helper" / "data" / "release_notes.json").write_text(
        _json.dumps([{"version": "0.2.5", "date": "2026-12-29", "title": "Old", "highlights": ["Old item"]}]),
        encoding="utf-8",
    )
    _sp.run(["git", "add", "."], cwd=str(work_a), check=True, capture_output=True)
    _sp.run(["git", "commit", "-m", "v0.2.5"], cwd=str(work_a), check=True, capture_output=True)
    _sp.run(["git", "push", "origin", "HEAD"], cwd=str(work_a), check=True, capture_output=True)

    # Clone work_b at v0.2.5, then push v0.2.6 from work_a
    _sp.run(["git", "clone", str(bare_repo), str(work_b)], check=True, capture_output=True)
    (work_a / "src" / "d2r_trade_helper" / "__init__.py").write_text('__version__ = "0.2.6"\n', encoding="utf-8")
    (work_a / "src" / "d2r_trade_helper" / "data" / "release_notes.json").write_text(
        _json.dumps([
            {
                "version": "0.2.6",
                "date": "2026-12-29",
                "title": "Stacking & Expansion Realms",
                "highlights": ["Added Qty stepper", "Added Expansion filter bar"],
            },
            {"version": "0.2.5", "date": "2026-12-29", "title": "Old", "highlights": ["Old item"]},
        ]),
        encoding="utf-8",
    )
    _sp.run(["git", "add", "."], cwd=str(work_a), check=True, capture_output=True)
    _sp.run(["git", "commit", "-m", "Release v0.2.6"], cwd=str(work_a), check=True, capture_output=True)
    _sp.run(["git", "push", "origin", "HEAD"], cwd=str(work_a), check=True, capture_output=True)

    ahead_info = updater._check_git_ahead(project_root=work_b, current_version="0.2.5")
    assert ahead_info is not None
    assert ahead_info["update_available"] is True
    assert ahead_info["latest_version"] == "0.2.6"
    assert len(ahead_info["remote_releases"]) == 1
    assert ahead_info["remote_releases"][0]["title"] == "Stacking & Expansion Realms"
    assert "Added Qty stepper" in ahead_info["release_notes"]
    assert "new commit(s) available" not in ahead_info["release_notes"]
    r_upd = client.get("/api/update/check?force=true")
    assert r_upd.status_code == 200
    body = r_upd.json()
    assert body["update_available"] is True
    assert body["latest_version"] == "99.0.0"

    # Regression: when files on disk are already newer than the running process's __version__,
    # check_for_updates flags restart_pending=True instead of leaving Update Now stuck on "Already up to date"
    disk_proj = tmp_path / "disk_ahead_proj"
    (disk_proj / "src" / "d2r_trade_helper").mkdir(parents=True)
    (disk_proj / "src" / "d2r_trade_helper" / "__init__.py").write_text('__version__ = "0.2.10"\n', encoding="utf-8")
    monkeypatch.setattr(
        updater,
        "_http_get_json",
        lambda url, timeout=5.0: {"tag_name": "v0.2.10", "body": "", "html_url": "https://github.com/Archydude/d2r-trade-helper/releases/tag/v0.2.10", "assets": []},
    )
    pending = updater.check_for_updates(current_version="0.2.9", project_root=disk_proj, force=True)
    assert pending["update_available"] is True
    assert pending["restart_pending"] is True
    assert pending["latest_version"] == "0.2.10"

    r_notes = client.get("/api/release-notes")
    assert r_notes.status_code == 200
    notes_data = r_notes.json()
    assert notes_data["current_version"]
    versions = [r["version"] for r in notes_data["releases"]]
    assert "0.2.3" in versions and "0.2.2" in versions and "0.2.1" in versions and "0.2.0" in versions


def test_supervised_cli_restart_recovers_cleanly():
    """Verify the cli.py supervisor reliably restarts the worker when /api/system/restart is called."""
    import socket
    import subprocess
    import sys
    import time
    import urllib.request

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    proc = subprocess.Popen(
        [sys.executable, "-m", "d2r_trade_helper.cli", "--no-browser", "--no-hotkeys", "--port", str(port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        # Wait for initial worker boot
        ready = False
        for _ in range(40):
            try:
                with urllib.request.urlopen(f"{base}/api/settings", timeout=1.0) as resp:
                    if resp.status == 200:
                        ready = True
                        break
            except Exception:
                time.sleep(0.35)
        assert ready, "Supervised server failed to boot initially"

        # Trigger in-app restart
        req = urllib.request.Request(f"{base}/api/system/restart", method="POST")
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            assert resp.status == 200

        # Wait briefly for worker exit (code 75) + supervisor respawn, then confirm it recovers HTTP 200
        time.sleep(1.5)
        assert proc.poll() is None, "Supervisor exited instead of staying alive to respawn worker!"

        recovered = False
        for _ in range(40):
            try:
                with urllib.request.urlopen(f"{base}/api/settings", timeout=1.0) as resp:
                    if resp.status == 200:
                        recovered = True
                        break
            except Exception:
                time.sleep(0.35)
        assert recovered, "Supervised server did not come back up after /api/system/restart"

        # Trigger clean in-app shutdown and confirm BOTH worker and supervisor exit cleanly with code 0
        import json as _json
        req_down = urllib.request.Request(f"{base}/api/system/shutdown", method="POST")
        with urllib.request.urlopen(req_down, timeout=3.0) as resp:
            assert resp.status == 200
            payload = _json.loads(resp.read().decode("utf-8"))
            assert payload.get("shutting_down") is True

        rc = proc.wait(timeout=10)
        assert rc == 0, f"Expected clean exit code 0 after /api/system/shutdown, got {rc}"
    finally:
        if proc.poll() is None:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    capture_output=True,
                    timeout=5,
                )
            else:
                proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


def _make_d2r_ui_screen(
    width: int = 1920,
    height: int = 1080,
    *,
    left_header: str = "",
    left_pager: str = "",
    left_gold: str = "",
    right_header: str = "",
    right_gold: str = "",
    rotw_active_tab: str | None = None,
    cover_left_top_tabs: bool = False,
) -> Image.Image:
    """Synthesize a D2R-proportioned HUD screenshot (16:9 or 21:9 ultrawide) for ui_detector tests."""
    img = Image.new("RGB", (width, height), (32, 28, 24))
    draw = ImageDraw.Draw(img)
    uh = height
    uw = min(width, int(round(height * 16 / 9))) if width >= int(round(height * 1.65)) else width
    ux0 = (width - uw) // 2

    def _font(px: int):
        for candidate in (
            "arialbd.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ):
            try:
                return ImageFont.truetype(candidate, max(12, px))
            except OSError:
                continue
        return ImageFont.load_default()

    def _draw_centered(text: str, rx1: float, ry1: float, rx2: float, ry2: float, color=(205, 195, 170), scale=0.62):
        x1 = ux0 + int(round(rx1 * uw))
        y1 = int(round(ry1 * uh))
        x2 = ux0 + int(round(rx2 * uw))
        y2 = int(round(ry2 * uh))
        fnt = _font(int(round((y2 - y1) * scale)))
        bbox = draw.textbbox((0, 0), text, font=fnt)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((x1 + (x2 - x1 - tw) // 2, y1 + (y2 - y1 - th) // 2), text, fill=color, font=fnt)

    # Optional RotW 5-tab top strip
    if rotw_active_tab is not None:
        tabs = [
            ("Personal", 0.068, 0.128),
            ("Shared", 0.128, 0.188),
            ("Gems", 0.188, 0.242),
            ("Materials", 0.242, 0.296),
            ("Runes", 0.296, 0.350),
        ]
        y1, y2 = int(round(0.166 * uh)), int(round(0.200 * uh))
        for label, rx1, rx2 in tabs:
            x1, x2 = ux0 + int(round(rx1 * uw)), ux0 + int(round(rx2 * uw))
            is_act = label == rotw_active_tab
            fill = (68, 58, 44) if is_act else (42, 38, 34)
            draw.rectangle([x1, y1, x2, y2], fill=fill)
            if is_act:
                draw.rectangle([x1, y1, x2, y1 + max(4, (y2 - y1) // 4)], fill=(195, 165, 105))
            _draw_centered(label.upper(), rx1, 0.172, rx2, 0.194, color=(235, 220, 180) if is_act else (150, 142, 130), scale=0.58)

    if cover_left_top_tabs:
        # Simulate a pitch-black hovered tooltip obscuring Personal / Shared / Gems top tabs
        draw.rectangle(
            [ux0 + int(0.06 * uw), int(0.05 * uh), ux0 + int(0.25 * uw), int(0.26 * uh)],
            fill=(5, 5, 5),
        )

    if left_header:
        _draw_centered(left_header, 0.135, 0.126, 0.290, 0.158, color=(215, 200, 165), scale=0.65)
    if left_pager:
        _draw_centered(left_pager, 0.184, 0.664, 0.242, 0.692, color=(210, 205, 190), scale=0.62)
    if left_gold:
        _draw_centered(left_gold, 0.168, 0.718, 0.244, 0.746, color=(225, 220, 205), scale=0.65)
    if right_header:
        _draw_centered(right_header, 0.738, 0.126, 0.840, 0.158, color=(215, 200, 165), scale=0.65)
    if right_gold:
        _draw_centered(right_gold, 0.748, 0.716, 0.828, 0.746, color=(225, 220, 205), scale=0.65)

    return img


def test_pixel_auto_detect_stash_tab_and_panel(tmp_path: Path):
    """Verify pixel-only D2R panel & Stash tab detection across 1080p, 1440p, ultrawide, and full scan_pil_image."""
    from d2r_trade_helper import db
    from d2r_trade_helper.capture import scan_pil_image
    from d2r_trade_helper.ui_detector import detect_d2r_storage_location

    # 1. Shared Stash PAGE 3 / 5 on 1920x1080 even with tooltip covering the top tab row!
    img_shared3 = _make_d2r_ui_screen(
        1920, 1080, left_pager="PAGE 3 / 5", left_gold="74668",
        right_header="INVENTORY", rotw_active_tab="Shared", cover_left_top_tabs=True,
    )
    det_s3 = detect_d2r_storage_location(img_shared3, cursor_pos=(320, 380))
    assert det_s3 is not None
    assert det_s3.character_override == "Shared Stash"
    assert det_s3.stash_tab == "Shared 3"

    # Same screenshot, hovering on the RIGHT side -> Inventory on active character!
    det_inv = detect_d2r_storage_location(img_shared3, cursor_pos=(1520, 420))
    assert det_inv is not None
    assert det_inv.character_override is None
    assert det_inv.stash_tab == "Inventory"

    # 2. Inventory gold fallback when a tall tooltip covers the INVENTORY header
    img_inv_covered = _make_d2r_ui_screen(1920, 1080, right_gold="819578")
    det_inv_gold = detect_d2r_storage_location(img_inv_covered, cursor_pos=(1500, 400))
    assert det_inv_gold is not None
    assert det_inv_gold.character_override is None
    assert det_inv_gold.stash_tab == "Inventory"

    # 3. Ultrawide 3440x1440 Shared Stash PAGE 5 / 5 (centered 16:9 UI canvas!)
    img_uw = _make_d2r_ui_screen(3440, 1440, left_pager="PAGE 5 / 5", right_header="INVENTORY")
    det_uw = detect_d2r_storage_location(img_uw, cursor_pos=(1050, 500))
    assert det_uw is not None
    assert det_uw.character_override == "Shared Stash"
    assert det_uw.stash_tab == "Shared 5"

    # 4. Horadric Cube & Mercenary panels on the left
    img_cube = _make_d2r_ui_screen(1920, 1080, left_header="HORADRIC CUBE")
    det_cube = detect_d2r_storage_location(img_cube, cursor_pos=(360, 420))
    assert det_cube is not None and det_cube.character_override is None and det_cube.stash_tab == "Cube"

    img_merc = _make_d2r_ui_screen(1920, 1080, left_header="MERCENARY")
    det_merc = detect_d2r_storage_location(img_merc, cursor_pos=(360, 420))
    assert det_merc is not None and det_merc.character_override is None and det_merc.stash_tab == "Mercenary"

    # 5. Personal Stash (no PAGE N/5 pager, RotW layout)
    img_pers = _make_d2r_ui_screen(1920, 1080, left_header="STASH", left_gold="50000", rotw_active_tab="Personal")
    det_pers = detect_d2r_storage_location(img_pers, cursor_pos=(340, 400))
    assert det_pers is not None and det_pers.character_override is None and det_pers.stash_tab == "Personal"

    # 6. Ground hover (no UI panels) and small cropped snips safely return None
    img_ground = _make_d2r_ui_screen(1920, 1080)
    assert detect_d2r_storage_location(img_ground, cursor_pos=(340, 400)) is None
    assert detect_d2r_storage_location(img_ground, cursor_pos=(1500, 400)) is None
    assert detect_d2r_storage_location(Image.new("RGB", (450, 320), (10, 10, 10)), cursor_pos=(200, 150)) is None
    assert detect_d2r_storage_location(img_shared3, cursor_pos=None) is None

    # 7. End-to-end scan_pil_image: active char BankOne (Non-Ladder SC, RotW) scans an item in Shared 2 ->
    #    auto-routes to Shared Stash / Shared 2 while inheriting BankOne's Non-Ladder SC realm!
    db_file = tmp_path / "autotab.db"
    cap_dir = tmp_path / "caps"
    db.init_db(db_file)
    db.create_character(
        "BankOne", role="Mule", mode="Softcore", ladder="Non-Ladder",
        game_version="reign of the warlock", db_path=db_file,
    )
    db.update_settings(
        {
            "current_character": "BankOne",
            "current_tab": "Personal",
            "mode": "Softcore",
            "ladder": "Ladder",  # Deliberately different from BankOne to prove realm inheritance!
            "auto_detect_stash_tab": "true",
        },
        db_path=db_file,
    )

    shako_tip = _render_tooltip(
        [
            ("HARLEQUIN CREST", (199, 179, 119)),
            ("SHAKO", (199, 179, 119)),
            ("Defense: 138", (240, 240, 240)),
            ("+2 to All Skills", (105, 105, 255)),
            ("50% Better Chance of Getting Magic Items", (105, 105, 255)),
        ],
        width=480,
    )
    screen_s2 = _make_d2r_ui_screen(1920, 1080, left_pager="PAGE 2 / 5", right_header="INVENTORY")
    screen_s2.paste(shako_tip, (140, 220))
    scanned_s2 = scan_pil_image(
        screen_s2, cursor_pos=(360, 480), auto_crop=True, trigger_side_effects=False,
        db_path=db_file, captures_dir=cap_dir,
    )
    assert scanned_s2["character_name"] == "Shared Stash"
    assert scanned_s2["stash_tab"] == "Shared 2"
    assert scanned_s2["ladder"] == "Non-Ladder"
    assert scanned_s2["mode"] == "Softcore"
    assert scanned_s2["game_version"] == "reign of the warlock"

    # When current_character was left on "Shared Stash", scanning Inventory resolves to a real character (never Shared Stash / Inventory)
    db.update_settings({"current_character": "Shared Stash", "current_tab": "Shared 1"}, db_path=db_file)
    screen_inv = _make_d2r_ui_screen(1920, 1080, right_header="INVENTORY")
    screen_inv.paste(shako_tip, (1280, 260))
    scanned_inv = scan_pil_image(
        screen_inv, cursor_pos=(1520, 520), auto_crop=True, trigger_side_effects=False,
        db_path=db_file, captures_dir=cap_dir,
    )
    assert scanned_inv["character_name"] != "Shared Stash"
    assert scanned_inv["stash_tab"] == "Inventory"

    # 8. Regression: Reign of the Warlock Set item ("Bane's Wraithskin") keeps its exact title from lower Set piece list
    banes = parse_tooltip_lines(
        [
            "Bane's wraithskin",
            "Hard Leather Armor",
            "Defense: 71",
            "Required Level: 8",
            "+50 Defense",
            "Magic Resist +30%",
            "Bane's Garments",
            "Bane's Authority",
            "Bane's Wraithskin",
            "Bane's Oathmaker",
        ],
        detected_rarity="Set",
    )
    assert banes.name == "Bane's Wraithskin"
    assert banes.base_type == "Hard Leather Armor"


def test_capture_image_cleanup_on_delete_and_orphans(tmp_path: Path):
    """Verify data/captures never bloats: item delete, batch delete, char delete, startup & API sweep orphans."""
    import os
    import time
    from d2r_trade_helper import db

    db_file = tmp_path / "cleanup.db"
    cap_dir = tmp_path / "captures"
    cap_dir.mkdir(parents=True, exist_ok=True)
    db.init_db(db_file)

    def _seed_item(name: str, img_name: str, status: str = "scanned", char_name: str = "Main") -> int:
        (cap_dir / img_name).write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
        parsed = parse_tooltip_lines([name, "Shako", "Defense: 130"], detected_rarity="Unique")
        it = db.add_item(
            parsed=parsed,
            confidence=0.95,
            image_filename=img_name,
            character_override=char_name,
            tab_override="Personal",
            db_path=db_file,
        )
        if status != "scanned":
            db.update_item(it["id"], {"status": status}, db_path=db_file)
        return int(it["id"])

    # 1. Single delete removes PNG
    id1 = _seed_item("Harlequin Crest", "item1.png")
    assert (cap_dir / "item1.png").exists()
    assert db.delete_item(id1, db_path=db_file, captures_dir=cap_dir) is True
    assert not (cap_dir / "item1.png").exists()

    # 2. Shared filename guard: if two rows reference same PNG, deleting one preserves it until both are deleted
    id2a = _seed_item("Magefist", "shared.png")
    id2b = _seed_item("Frostburn", "shared.png")
    assert db.delete_item(id2a, db_path=db_file, captures_dir=cap_dir) is True
    assert (cap_dir / "shared.png").exists()
    assert db.delete_item(id2b, db_path=db_file, captures_dir=cap_dir) is True
    assert not (cap_dir / "shared.png").exists()

    # 3. Orphan cleanup on startup (skips fresh files < 60s old, removes stale orphans, preserves live items)
    id_live = _seed_item("Vipermagi", "live.png")
    id_sold = _seed_item("Shako Sold", "sold.png", status="sold")
    stale_orphan = cap_dir / "stale_orphan.png"
    fresh_orphan = cap_dir / "fresh_orphan.png"
    stale_orphan.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 128)
    fresh_orphan.write_bytes(b"\x89PNG\r\n\x1a\n" + b"y" * 128)
    old_time = time.time() - 300
    os.utime(stale_orphan, (old_time, old_time))

    app = create_app(db_path=db_file, captures_dir=cap_dir)
    # Startup sweep removed stale_orphan.png, kept fresh_orphan.png (<60s), live.png, and sold.png
    assert not stale_orphan.exists()
    assert fresh_orphan.exists()
    assert (cap_dir / "live.png").exists()
    assert (cap_dir / "sold.png").exists()

    # 4. On-demand API cleanup sweeps immediate orphans & optionally purges sold/archived thumbnails
    client = TestClient(app)
    r1 = client.post("/api/maintenance/cleanup-captures")
    assert r1.status_code == 200
    assert r1.json()["removed_count"] == 1
    assert not fresh_orphan.exists()
    assert (cap_dir / "live.png").exists()
    assert (cap_dir / "sold.png").exists()

    r2 = client.post("/api/maintenance/cleanup-captures?purge_sold_archived=true")
    assert r2.status_code == 200
    assert r2.json()["purged_item_images"] == 1
    assert r2.json()["removed_count"] == 1
    assert not (cap_dir / "sold.png").exists()
    assert (cap_dir / "live.png").exists()
    # Sold item row itself stays in trade history, only its thumbnail file was pruned
    sold_row = db.get_item(id_sold, db_path=db_file)
    assert sold_row is not None and sold_row["image_filename"] == ""
    assert db.get_item(id_live, db_path=db_file) is not None


def test_backup_and_restore_zip_and_db(tmp_path: Path):
    """Verify full .zip backup, .db backup, corruption rejection, safety snapshot, and restore."""
    import zipfile
    from d2r_trade_helper import db

    db_file = tmp_path / "inventory.db"
    cap_dir = tmp_path / "captures"
    cap_dir.mkdir(parents=True, exist_ok=True)
    app = create_app(db_path=db_file, captures_dir=cap_dir)
    client = TestClient(app)

    # Seed character, settings, and 2 items with tooltip PNGs
    db.create_character("BackupSorc", char_class="Sorceress", role="Main", mode="Softcore", ladder="Non-Ladder", db_path=db_file)
    db.update_settings({"current_character": "BackupSorc", "stale_listing_hours": "48"}, db_path=db_file)
    (cap_dir / "shako_thumb.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"S" * 96)
    (cap_dir / "torch_thumb.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"T" * 120)
    shako = parse_tooltip_lines(["Harlequin Crest", "Shako", "Defense: 141"], detected_rarity="Unique")
    torch = parse_tooltip_lines(["Hellfire Torch", "Large Charm", "+3 to Sorceress Skill Levels"], detected_rarity="Unique")
    it1 = db.add_item(shako, 0.96, image_filename="shako_thumb.png", character_override="BackupSorc", tab_override="Personal", db_path=db_file)
    it2 = db.add_item(torch, 0.94, image_filename="torch_thumb.png", character_override="BackupSorc", tab_override="Inventory", db_path=db_file)

    # 1. Check /api/backup/info storage stats
    r_info = client.get("/api/backup/info")
    assert r_info.status_code == 200
    info = r_info.json()
    assert info["item_count"] == 2
    assert info["character_count"] >= 2
    assert info["capture_count"] == 2
    assert info["orphan_count"] == 0
    assert info["db_bytes"] > 0

    # 2. Download full .zip backup and verify contents
    r_zip = client.get("/api/backup/download?include_captures=true")
    assert r_zip.status_code == 200
    assert "d2r-trade-helper-backup-" in r_zip.headers.get("content-disposition", "")
    zip_bytes = r_zip.content
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "inventory.db" in names
        assert "backup_meta.json" in names
        assert "captures/shako_thumb.png" in names
        assert "captures/torch_thumb.png" in names

    # 3. Download DB-only .db snapshot
    r_db = client.get("/api/backup/download?include_captures=false")
    assert r_db.status_code == 200
    assert r_db.content[:16] == b"SQLite format 3\x00"
    db_bytes = r_db.content

    # 4. Reject invalid / corrupt restore uploads without touching live data
    r_bad = client.post(
        "/api/backup/restore",
        files={"file": ("broken.db", b"not a sqlite database at all", "application/octet-stream")},
    )
    assert r_bad.status_code == 400
    assert len(db.list_items(db_path=db_file)) == 2

    # 5. Simulate data loss (delete all items & captures + change setting), then restore full .zip
    db.delete_item(it1["id"], db_path=db_file, captures_dir=cap_dir)
    db.delete_item(it2["id"], db_path=db_file, captures_dir=cap_dir)
    db.update_settings({"stale_listing_hours": "12"}, db_path=db_file)
    assert len(db.list_items(db_path=db_file)) == 0
    assert not (cap_dir / "shako_thumb.png").exists()

    r_rest = client.post(
        "/api/backup/restore",
        files={"file": ("backup.zip", zip_bytes, "application/zip")},
    )
    assert r_rest.status_code == 200
    body = r_rest.json()
    assert body["restored"] is True
    assert body["item_count"] == 2
    assert body["restored_captures"] == 2
    assert body["safety_backup"].startswith("pre-restore-")
    assert (tmp_path / "backups" / body["safety_backup"]).is_file()
    assert (cap_dir / "shako_thumb.png").is_file()
    assert (cap_dir / "torch_thumb.png").is_file()
    assert db.get_settings(db_path=db_file)["stale_listing_hours"] == "48"

    # 6. Also verify standalone .db restore works cleanly
    db.delete_item(it1["id"], db_path=db_file, captures_dir=cap_dir)
    assert len(db.list_items(db_path=db_file)) == 1
    r_rest_db = client.post(
        "/api/backup/restore",
        files={"file": ("inventory.db", db_bytes, "application/x-sqlite3")},
    )
    assert r_rest_db.status_code == 200
    assert r_rest_db.json()["item_count"] == 2
    assert len(db.list_items(db_path=db_file)) == 2


def test_edit_item_stats_recalculates_roll_and_traderie_urls(tmp_path: Path):
    """Verify editing item stats via PATCH /api/items/{id} updates stats_json, Roll %, summary, and Traderie URLs."""
    from d2r_trade_helper import db

    db_file = tmp_path / "edit_stats.db"
    cap_dir = tmp_path / "captures"
    app = create_app(db_path=db_file, captures_dir=cap_dir)
    client = TestClient(app)

    # /api/settings exposes the editable stat catalog
    r_cfg = client.get("/api/settings")
    assert r_cfg.status_code == 200
    catalog_keys = {e["key"] for e in r_cfg.json().get("stat_catalog", [])}
    assert {"all_res", "mdr", "ed_dmg", "minus_light_res", "plus_light_dmg", "fcr"}.issubset(catalog_keys)

    # Seed a Skin of the Vipermagi with an OCR misread (+28 All Res instead of +50 w/ Um, missing MDR 13)
    parsed = parse_tooltip_lines(
        [
            "Skin of the Vipermagi",
            "Serpentskin Armor",
            "Defense: 279",
            "All Resistances +28",
        ],
        detected_rarity="Unique",
    )
    item = db.add_item(parsed, 0.90, db_path=db_file)
    assert item["roll_quality"]["overall_pct"] < 100
    assert "prop_414" not in item["traderie_create_url"]

    # Edit via PATCH /api/items/{id}: fix All Res to 50 (with Um socketed -> 35 base!), add MDR 13 & 1 socket
    r_patch = client.patch(
        f"/api/items/{item['id']}",
        json={
            "sockets": 1,
            "stats": {
                "defense": 279,
                "all_res": 50,
                "mdr": 13,
                "socketed_runes": "Um",
            },
        },
    )
    assert r_patch.status_code == 200
    updated = r_patch.json()
    assert updated["sockets"] == 1
    assert updated["stats"]["all_res"] == "+50 All Res"
    assert updated["stats"]["mdr"] == "MDR 13"
    assert updated["stats"]["socketed_runes"] == ["Um"]
    # 50 - 15 (Um) = 35 All Res (max!) & MDR 13 (max!) -> 100% PERFECT roll!
    assert updated["roll_quality"]["is_perfect"] is True
    assert updated["roll_quality"]["overall_pct"] == 100
    assert "prop_441=35" in updated["traderie_create_url"]
    assert "prop_414=13" in updated["traderie_create_url"]
    assert "prop_Sockets=Um%20Rune" in updated["traderie_create_url"]
    assert "prop_402=1" in updated["traderie_create_url"]
    assert "prop_441Min=35&prop_441Max=35" in updated["traderie_url_exact"]
    assert "MDR 13" in updated["summary_note"]

    # Also test editing elemental -Enemy Res & +Skill Dmg on Griffon's Eye
    grif_parsed = parse_tooltip_lines(["Griffon's Eye", "Diadem", "Defense: 210"], detected_rarity="Unique")
    grif = db.add_item(grif_parsed, 0.90, db_path=db_file)
    r_grif = client.patch(
        f"/api/items/{grif['id']}",
        json={"stats": {"minus_light_res": 20, "plus_light_dmg": 15}},
    )
    assert r_grif.status_code == 200
    gu = r_grif.json()
    assert gu["stats"]["minus_light_res"] == 20
    assert gu["stats"]["plus_light_dmg"] == 15
    assert gu["stats"]["minus_res"] == "-20% Enemy Lightning Res"
    assert gu["stats"]["plus_elem"] == "+15% Lightning Dmg"
    assert "prop_736=20" in gu["traderie_create_url"]
    assert "prop_743=15" in gu["traderie_create_url"]

    # Item-scoped editable stat ranges (Vipermagi -> only all_res & mdr; Griffon's -> defense, minus_light_res, plus_light_dmg; Rare -> None)
    assert set(updated["item_stat_ranges"].keys()) == {"all_res", "mdr"}
    assert updated["item_stat_ranges"]["all_res"] == [20, 35]
    assert set(gu["item_stat_ranges"].keys()) == {"defense", "plus_def", "minus_light_res", "plus_light_dmg"}
    r_for_item = client.get("/api/stats/for-item?name=Griffon's%20Eye&rarity=Unique")
    assert r_for_item.status_code == 200
    assert r_for_item.json()["item_stat_ranges"]["minus_light_res"] == [15, 20]
    r_rare = client.get("/api/stats/for-item?name=Chaos%20Band&rarity=Rare")
    assert r_rare.status_code == 200
    assert r_rare.json()["item_stat_ranges"] is None

    # Rare Hard Leather Armor: space after '+' ('Cold Resist + 9%'), flat DR ('Damage Reduced by 1' -> prop_413),
    # and self-repair ('Repairs 1 Durability in 33 Seconds' -> prop_431), plus % DR ('Damage Reduced by 10%' -> prop_1865)
    rare_armor = parse_tooltip_lines(
        [
            "Bramble Carapace",
            "Hard Leather Armor",
            "Defense: 23",
            "Required Strength: 20",
            "Required Level: 5",
            "+15 to Attack Rating",
            "Cold Resist + 9%",
            "Poison resist +10%",
            "Damage Reduced by 1",
            "+3 to Light Radius",
            "Repairs 1 Durability in 33 Seconds",
        ],
        detected_rarity="Rare",
    )
    assert rare_armor.stats["cold_res"] == "+9% Cold Res"
    assert rare_armor.stats["poison_res"] == "+10% Poison Res"
    assert rare_armor.stats["dr"] == "DR 1"
    assert rare_armor.stats["repair_dur"] == "Repairs in 33s"
    assert "Repairs in 33s" in rare_armor.summary_note
    assert "+9% Cold Res" in rare_armor.summary_note
    rare_create = build_traderie_create_url(
        rare_armor.traderie_search_term, stats=rare_armor.stats, rarity=rare_armor.rarity
    )
    assert "prop_426=9" in rare_create
    assert "prop_413=1" in rare_create
    assert "prop_431=33" in rare_create
    assert "prop_1865" not in rare_create
    rare_pc = build_traderie_url(
        rare_armor.traderie_search_term, stats=rare_armor.stats, rarity=rare_armor.rarity
    )
    assert "prop_426Min=9&prop_426Max=9" in rare_pc
    assert "prop_413Min=1&prop_413Max=1" in rare_pc
    assert "prop_431Min=33&prop_431Max=33" in rare_pc

    # Percentage DR ('Damage Reduced by 10%') maps to prop_1865 instead of flat prop_413
    shaft = parse_tooltip_lines(
        ["Shaftstop", "Mesh Armor", "Defense: 650", "+200% Enhanced Defense", "Damage Reduced by 30%"],
        detected_rarity="Unique",
    )
    shaft_create = build_traderie_create_url(
        shaft.traderie_search_term, stats=shaft.stats, rarity=shaft.rarity, settings={"variable_stats_only": "false"}
    )
    assert "prop_1865=30" in shaft_create
    assert "prop_413" not in shaft_create

    # Flat +N Cold/Fire/Lightning damage (when min == max) and Adds X-Y Cold/Fire damage -> verified Traderie prop IDs
    short_bow = parse_tooltip_lines(
        [
            "Bone Needle",
            "Short Bow",
            "Two-Hand Damage: 1 to 4",
            "Required Dexterity: 15",
            "Bow Class - Fast Attack Speed",
            "Adds 1-3 Lightning Damage",
            "+1 Cold Damage",
            "+2 Poison Damage Over 2 Seconds",
        ],
        detected_rarity="Rare",
    )
    assert short_bow.stats["min_cold_dmg"] == 1
    assert short_bow.stats["max_cold_dmg"] == 1
    assert short_bow.stats["cold_dmg"] == "+1 Cold Dmg"
    assert "+1 Cold Dmg" in short_bow.summary_note
    assert "Adds 1-3 Light Dmg" in short_bow.summary_note
    bow_create = build_traderie_create_url(
        short_bow.traderie_search_term, stats=short_bow.stats, rarity=short_bow.rarity
    )
    assert "prop_478=1" in bow_create and "prop_479=3" in bow_create
    assert "prop_482=1" in bow_create and "prop_483=1" in bow_create
    assert "prop_518=2" in bow_create
    bow_pc = build_traderie_url(
        short_bow.traderie_search_term, stats=short_bow.stats, rarity=short_bow.rarity
    )
    assert "prop_482Min=1&prop_482Max=1" in bow_pc
    assert "prop_483Min=1&prop_483Max=1" in bow_pc

    # Range Cold & Fire damage (Adds X-Y) and flat +N Fire Damage
    elem_bow = parse_tooltip_lines(
        [
            "Storm Horn",
            "Short Bow",
            "Adds 2-5 Cold Damage",
            "Adds 5-12 Fire Damage",
        ],
        detected_rarity="Rare",
    )
    assert elem_bow.stats["cold_dmg"] == "Adds 2-5 Cold Dmg"
    assert elem_bow.stats["fire_dmg"] == "Adds 5-12 Fire Dmg"
    elem_create = build_traderie_create_url(
        elem_bow.traderie_search_term, stats=elem_bow.stats, rarity=elem_bow.rarity
    )
    assert "prop_482=2" in elem_create and "prop_483=5" in elem_create
    assert "prop_458=5" in elem_create and "prop_459=12" in elem_create

    # Ensure '% to Cold Skill Damage' is NOT misclassified as flat '+N Cold Damage'
    nw = parse_tooltip_lines(
        ["Nightwing's Veil", "Spired Helm", "Defense: 320", "+15% to Cold Skill Damage", "+2 to All Skills"],
        detected_rarity="Unique",
    )
    assert nw.stats.get("plus_cold_dmg") == 15
    assert "min_cold_dmg" not in nw.stats and "cold_dmg" not in nw.stats

    # Paladin Scepter staffmods (+N to <Skill> (Paladin Only)) + base detection ('Scepter') + Damage to Undead
    scepter = parse_tooltip_lines(
        [
            "IROn Scepter of Energy",
            "one- hand Damage: 6 to 11",
            "Durability: 28 of 50",
            "Required Strength: 25",
            "Required Level: 12",
            "Mace Class - Fast Attack Speed",
            "+29 to Attack Rating",
            "+1 to Blessed aim (Paladin Only)",
            "+1 to Resist Fire (Paladin Only)",
            "+2 to Prayer (Paladin Only)",
            "+1 to Energy",
            "+50% Damage to Undead",
        ],
        detected_rarity="Magic",
    )
    assert scepter.base_type == "Scepter"
    assert scepter.traderie_search_term == "Scepter"
    assert scepter.stats["skill_pala_blessed_aim"] == 1
    assert scepter.stats["skill_pala_resist_fire"] == 1
    assert scepter.stats["skill_pala_prayer"] == 2
    assert scepter.stats["dmg_undead"] == "+50% Dmg Undead"
    assert scepter.stats["skills"] == [
        "+1 to Blessed Aim (Paladin Only)",
        "+1 to Resist Fire (Paladin Only)",
        "+2 to Prayer (Paladin Only)",
    ]
    assert "+1 to Blessed Aim (Paladin Only)" in scepter.summary_note
    assert "+1 to Resist Fire (Paladin Only)" in scepter.summary_note
    assert "+2 to Prayer (Paladin Only)" in scepter.summary_note
    scepter_create = build_traderie_create_url(
        scepter.traderie_search_term, stats=scepter.stats, rarity=scepter.rarity
    )
    assert "item=scepter" in scepter_create
    assert "prop_1036=1" in scepter_create  # Blessed Aim
    assert "prop_1031=1" in scepter_create  # Resist Fire
    assert "prop_1030=2" in scepter_create  # Prayer
    assert "prop_538=50" in scepter_create  # +50% Damage to Undead
    assert "prop_423=29" in scepter_create  # +29 AR
    assert "prop_421=1" in scepter_create   # +1 Energy
    scepter_pc = build_traderie_url(
        scepter.traderie_search_term, stats=scepter.stats, rarity=scepter.rarity
    )
    assert "/product/scepter?" in scepter_pc
    assert "prop_1036Min=1&prop_1036Max=1" in scepter_pc
    assert "prop_1031Min=1&prop_1031Max=1" in scepter_pc
    assert "prop_1030Min=2&prop_1030Max=2" in scepter_pc
    assert "prop_538" not in scepter_pc  # inherent undead dmg skipped on Price Check

    # Other class staffmods (e.g. Necro/Sorc) also get captured cleanly into stats['skills']
    wand = parse_tooltip_lines(
        ["Bone Wand", "+3 to Bone Spear (Necromancer Only)", "+2 to Decrepify (Necromancer Only)"],
        detected_rarity="Normal",
    )
    assert wand.base_type == "Bone Wand"
    assert wand.stats["skills"] == [
        "+3 to Bone Spear (Necromancer Only)",
        "+2 to Decrepify (Necromancer Only)",
    ]

    # Slot-based valid stat scoping in Edit Stats autocomplete for Magic / Rare / Crafted / Normal bases
    r_scep = client.get("/api/stats/for-item?name=Iron%20Scepter%20of%20Energy&rarity=Magic&base_type=Scepter")
    assert r_scep.status_code == 200
    scep_keys = set(r_scep.json()["item_stat_ranges"].keys())
    assert {"skill_pala_blessed_aim", "skill_pala_blessed_hammer", "skill_paladin", "dmg_undead", "ar", "fcr", "ias"}.issubset(scep_keys)
    assert not ({"defense", "ed_def", "frw", "fhr", "skill_amazon", "skill_sorc", "stack_size"} & scep_keys)

    r_bow = client.get("/api/stats/for-item?name=Short%20Bow&rarity=Rare&base_type=Short%20Bow")
    assert r_bow.status_code == 200
    bow_keys = set(r_bow.json()["item_stat_ranges"].keys())
    assert {"ed_dmg", "ias", "min_cold_dmg", "max_cold_dmg", "min_light_dmg", "skill_bow_xbow"}.issubset(bow_keys)
    assert not ({"defense", "ed_def", "fcr", "frw", "repair_dur", "stack_size", "skill_pala_blessed_aim", "skill_paladin"} & bow_keys)

    r_arm = client.get("/api/stats/for-item?name=Hard%20Leather%20Armor&rarity=Rare&base_type=Hard%20Leather%20Armor")
    assert r_arm.status_code == 200
    arm_keys = set(r_arm.json()["item_stat_ranges"].keys())
    assert {"defense", "ed_def", "cold_res", "poison_res", "dr", "mdr", "fhr", "life", "repair_dur"}.issubset(arm_keys)
    assert not ({"ed_dmg", "ias", "fcr", "frw", "min_cold_dmg", "skill_pala_prayer", "skill_paladin"} & arm_keys)

    r_ring = client.get("/api/stats/for-item?name=Ring&rarity=Rare")
    assert r_ring.status_code == 200
    ring_keys = set(r_ring.json()["item_stat_ranges"].keys())
    assert {"fcr", "all_res", "life_leech", "mana_leech", "str", "dex", "life", "mf"}.issubset(ring_keys)
    assert not ({"defense", "ed_dmg", "ias", "frw", "fhr", "skill_paladin", "skill_pala_zeal"} & ring_keys)

    r_sc = client.get("/api/stats/for-item?name=Small%20Charm&rarity=Magic")
    r_gc = client.get("/api/stats/for-item?name=Grand%20Charm&rarity=Magic")
    sc_keys = set(r_sc.json()["item_stat_ranges"].keys())
    gc_keys = set(r_gc.json()["item_stat_ranges"].keys())
    assert "skill_jav_spear" in gc_keys and "skill_jav_spear" not in sc_keys
    assert "fcr" not in sc_keys and "skill_pala_prayer" not in gc_keys

    r_norm_armor = client.get("/api/stats/for-item?name=Archon%20Plate&rarity=Socketed")
    assert set(r_norm_armor.json()["item_stat_ranges"].keys()) == {"defense", "ed_def", "max_dur", "req_lvl", "req_str"}


def test_multilanguage_d2r_parsing_ui_i18n_and_model_registry(tmp_path: Path, monkeypatch):
    """Verify 13-locale D2R tooltip translation, Traderie URL generation, localized pager parsing, /api/languages, and SHA-256 OCR model checks."""
    import io
    import pytest as _pytest
    from d2r_trade_helper import locales, ui_detector

    # 1. All 13 Blizzard D2R locales are registered with pinned SHA-256 hashes for non-built-in OCR models
    assert len(locales.GAME_LOCALES) == 13
    for key, spec in locales.OCR_MODEL_SPECS.items():
        if not spec["builtin"]:
            assert len(spec["sha256"]) == 64, f"Missing pinned SHA-256 for {key}"
            assert spec["url"].startswith("https://")

    # 2. German (deDE) Unique Skin of the Vipermagi -> canonical English + 100% Perfect Roll + Traderie URLs
    de_viper = parse_tooltip_lines(
        [
            "Haut des Vipernmagiers",
            "Schlangenlederrüstung",
            "Verteidigung: 279",
            "+1 zu allen Fertigkeiten",
            "+30% Schnellere Zauberrate",
            "+120% Verbesserte Verteidigung",
            "Alle Widerstände +35",
            "Magieschaden reduziert um 13",
        ],
        detected_rarity="Unique",
        game_locale="deDE",
    )
    assert de_viper.name == "Skin of the Vipermagi"
    assert de_viper.base_type == "Serpentskin Armor"
    assert de_viper.stats["all_res"] == "+35 All Res"
    assert de_viper.stats["mdr"] == "MDR 13"
    assert de_viper.stats["fcr"] == "30% FCR"
    rq_de = compute_roll_quality(de_viper.traderie_search_term, de_viper.stats, de_viper.rarity)
    assert rq_de is not None and rq_de["overall_pct"] == 100
    de_url = build_traderie_create_url(de_viper.traderie_search_term, stats=de_viper.stats, rarity=de_viper.rarity)
    assert "item=skin-of-the-vipermagi" in de_url and "prop_441=35" in de_url and "prop_414=13" in de_url

    # Diacritic-dropped Latin OCR tolerance ('Kaltewiderstand +9%' without umlaut) + Magic German base detection
    de_magic = parse_tooltip_lines(
        ["Eisernes Szepter der Energie", "Kaltewiderstand +9%", "+1 zu Energie"],
        detected_rarity="Magic",
        game_locale="deDE",
    )
    assert de_magic.base_type == "Scepter"
    assert de_magic.traderie_search_term == "Scepter"
    assert de_magic.stats["cold_res"] == "+9% Cold Res"

    # 3. Korean (koKR) Unique Skin of the Vipermagi with Socketed (1)
    ko_viper = parse_tooltip_lines(
        [
            "독사마술사의 가죽",
            "서펀트스킨 아머",
            "방어력: 279",
            "모든 기술 +1",
            "시전 속도 +30%",
            "방어력 +120% 증가",
            "모든 저항 +35",
            "마법 피해 13 감소",
            "홈 있음 (1)",
        ],
        detected_rarity="Unique",
        game_locale="koKR",
    )
    assert ko_viper.name == "Skin of the Vipermagi"
    assert ko_viper.sockets == 1
    assert ko_viper.stats["all_res"] == "+35 All Res"
    assert ko_viper.stats["mdr"] == "MDR 13"
    assert "독사마술사의 가죽" in ko_viper.raw_text

    # 4. Russian (ruRU), Polish (plPL), French (frFR), Japanese (jaJP), Traditional Chinese (zhTW)
    ru_viper = parse_tooltip_lines(
        ["Кожа змеемага", "Защита: 279", "+35 к сопротивлению всем видам урона", "–13 к магическому урону"],
        detected_rarity="Unique",
        game_locale="ruRU",
    )
    assert ru_viper.name == "Skin of the Vipermagi"
    assert ru_viper.stats["all_res"] == "+35 All Res" and ru_viper.stats["mdr"] == "MDR 13"

    pl_armor = parse_tooltip_lines(
        ["Twarda skórzana zbroja", "Obrona: 23", "Zmniejsza otrzymywane obrażenia o 1 pkt.", "Przywraca 1 pkt. trwałości na 33 sek."],
        detected_rarity="Rare",
        game_locale="plPL",
    )
    assert pl_armor.stats["dr"] == "DR 1" and pl_armor.stats["repair_dur"] == "Repairs in 33s"

    fr_shako = parse_tooltip_lines(
        ["Cimier arlequin", "Shako", "Défense : 141", "+2 à toutes les compétences", "Dégâts réduits de 10%"],
        detected_rarity="Unique",
        game_locale="frFR",
    )
    assert fr_shako.name == "Harlequin Crest" and fr_shako.stats["defense"] == 141 and fr_shako.stats["dr"] == "DR 10%"

    ja_viper = parse_tooltip_lines(
        ["ヴァイパーマギの皮", "スキル発動速度（+30%）", "全属性耐性（+35）", "魔法ダメージを軽減（13）"],
        detected_rarity="Unique",
        game_locale="jaJP",
    )
    assert ja_viper.name == "Skin of the Vipermagi" and ja_viper.stats["all_res"] == "+35 All Res" and ja_viper.stats["mdr"] == "MDR 13"

    zhtw_armor = parse_tooltip_lines(
        ["硬皮甲", "防禦: 23", "冰寒抗性 +9%", "每 33 秒修復 1 點耐久度"],
        detected_rarity="Rare",
        game_locale="zhTW",
    )
    assert zhtw_armor.name == "Hard Leather Armor"
    assert zhtw_armor.stats["cold_res"] == "+9% Cold Res"
    assert zhtw_armor.stats["repair_dur"] == "Repairs in 33s"

    # 5. Localized Shared Stash pager parsing in ui_detector
    assert ui_detector._parse_shared_pager_text("SEITE 2 / 5", "deDE") == (2, 5)
    assert ui_detector._parse_shared_pager_text("페이지 3 / 5", "koKR") == (3, 5)
    assert ui_detector._parse_shared_pager_text("СТР 4 / 5", "ruRU") == (4, 5)

    # 6. FastAPI /api/languages returns all 13 D2R game locales & 13 UI locales (incl. Hebrew RTL)
    app = create_app(db_path=tmp_path / "lang.db", captures_dir=tmp_path / "lang_caps")
    client = TestClient(app)
    r_lang = client.get("/api/languages")
    assert r_lang.status_code == 200
    ld = r_lang.json()
    assert len(ld["game_locales"]) == 13
    assert len(ld["ui_locales"]) == 13
    assert any(u["code"] == "he" and u["rtl"] is True for u in ld["ui_locales"])
    assert "he" in ld["ui_strings"] and "en" in ld["ui_strings"] and "ko" in ld["ui_strings"]

    # Persist game_language & ui_language via /api/settings
    r_set = client.put("/api/settings", json={"settings": {"game_language": "koKR", "ui_language": "he"}})
    assert r_set.status_code == 200
    assert r_set.json()["settings"]["game_language"] == "koKR"
    assert r_set.json()["settings"]["ui_language"] == "he"

    # 7. Fail-closed SHA-256 verification on OCR model download
    class _FakeResp(io.BytesIO):
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    class _FakeOpener:
        def open(self, req, timeout=90.0):
            return _FakeResp(b"CORRUPTED_ONNX_BYTES")

    monkeypatch.setattr(locales.urllib.request, "build_opener", lambda *a, **kw: _FakeOpener())
    models_dir = tmp_path / "ocr_models"
    with _pytest.raises(RuntimeError, match="SHA-256 verification failed"):
        locales.ensure_ocr_model("deDE", models_dir=models_dir)
    assert not (models_dir / "latin_PP-OCRv5_rec_mobile.onnx").exists()




