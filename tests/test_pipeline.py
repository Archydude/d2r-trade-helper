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
    parse_tooltip_lines,
)
from d2r_trade_helper.server import create_app


def _load_font(size: int = 24) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (
        r"C:\Windows\Fonts\georgia.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\arial.ttf",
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
    assert "prop_461Min=45&prop_461Max=55" in parsed.traderie_url  # default +/-10% of 50 = +/-5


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
    assert parsed.traderie_search_term == "Thresher"
    assert "prop_Ethereal=true" in parsed.traderie_url
    assert "prop_402Min=4&prop_402Max=4" in parsed.traderie_url  # sockets stay exact!
    assert "prop_510Min=13&prop_510Max=17" in parsed.traderie_url  # +15% EDmg +/-10% = +/-2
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
    assert "prop_520Min=9&prop_520Max=11" in parsed.traderie_url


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
    # Default tolerance +/- 10%: round(1.6)=2 -> 14..18
    assert (
        parsed.traderie_url
        == "https://traderie.com/diablo2resurrected/product/large-charm"
        "?prop_Platform=PC&prop_Mode=softcore&prop_Ladder=true"
        "&prop_Game%20version=reign%20of%20the%20warlock&prop_452Min=14&prop_452Max=18"
    )
    # Percent scaling on large stat (e.g. +200% ED @ +/-10% -> 180..220)
    pct_big = build_traderie_url(
        "Shako", stats={"ed_def": "+200% ED"}, settings={"stat_tolerance_mode": "percent", "stat_tolerance": "10"}
    )
    assert "prop_425Min=180&prop_425Max=220" in pct_big
    # Fixed mode (+/- 3 pts on 16 -> 13..19)
    fixed_url = build_traderie_url(
        "Large Charm", stats=parsed.stats, settings={"stat_tolerance_mode": "fixed", "stat_tolerance": "3"}
    )
    assert fixed_url.endswith("&prop_452Min=13&prop_452Max=19")
    # Tolerance 0 -> exact 16..16
    exact_url = build_traderie_url(
        "Large Charm", stats=parsed.stats, settings={"stat_tolerance": "0", "use_stat_max": "true"}
    )
    assert exact_url.endswith("&prop_452Min=16&prop_452Max=16")
    # Min only (use_stat_max = false) -> 14+ without Max
    min_only_url = build_traderie_url(
        "Large Charm", stats=parsed.stats, settings={"stat_tolerance_mode": "percent", "stat_tolerance": "10", "use_stat_max": "false"}
    )
    assert min_only_url.endswith("&prop_452Min=14")
    assert "prop_452Max" not in min_only_url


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
    assert "prop_423Min=36&prop_423Max=44" in parsed.traderie_url
    assert "prop_510Min=9&prop_510Max=11" in parsed.traderie_url
    assert (
        build_traderie_create_url(parsed.traderie_search_term, stats=parsed.stats, asking_price="Ist")
        == "https://traderie.com/diablo2resurrected/listings/create"
        "?item=tancreds-skull&prop_Platform=PC&prop_Mode=softcore&prop_Ladder=true"
        "&prop_Game%20version=reign%20of%20the%20warlock&prop_423=40&prop_510=10&price=ist-rune"
    )
    assert (
        build_traderie_create_url("Large Charm", stats={"stamina": "+16 Max Stamina"}, asking_price="2 Ber")
        == "https://traderie.com/diablo2resurrected/listings/create"
        "?item=large-charm&prop_Platform=PC&prop_Mode=softcore&prop_Ladder=true"
        "&prop_Game%20version=reign%20of%20the%20warlock&prop_452=16&price=ber-rune"
    )
    assert "price=" not in build_traderie_create_url("Large Charm", asking_price="Ask for Offers")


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

    # 2. Update asking price and status
    r = client.patch(
        f"/api/items/{created['id']}",
        json={"asking_price": "Ohm", "status": "listed"},
    )
    assert r.status_code == 200
    assert r.json()["asking_price"] == "Ohm"
    assert r.json()["status"] == "listed"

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

    # 5. Settings update & trade chat preview
    r_set = client.put(
        "/api/settings",
        json={"settings": {"battletag": "Player#1234", "game_name": "d2sell", "game_pass": "99"}},
    )
    assert r_set.status_code == 200
    assert "Player#1234" in r_set.json()["trade_chat_preview"]
    assert "d2sell // 99" in r_set.json()["trade_chat_preview"]

    # 6. Batch open & batch status & batch delete
    opened_urls: list[str] = []
    monkeypatch.setattr("d2r_trade_helper.server.webbrowser.open_new_tab", opened_urls.append)
    all_ids = [it["id"] for it in client.get("/api/items").json()["items"]]
    assert len(all_ids) == 2

    r_bo = client.post("/api/items/batch-open", json={"item_ids": all_ids, "target": "create"})
    assert r_bo.status_code == 200
    assert r_bo.json()["opened_count"] == 2
    assert len(opened_urls) == 2
    assert all("/listings/create?item=" in u for u in opened_urls)

    r_bs = client.post("/api/items/batch-status", json={"item_ids": all_ids, "status": "sold"})
    assert r_bs.status_code == 200
    assert r_bs.json()["updated_count"] == 2

    r_bd = client.post("/api/items/batch-delete", json={"item_ids": all_ids})
    assert r_bd.status_code == 200
    assert r_bd.json()["deleted_count"] == 2
    assert client.get("/api/items").json()["items"] == []
