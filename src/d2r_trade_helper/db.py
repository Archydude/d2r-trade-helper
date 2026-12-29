"""SQLite storage for scanned D2R items and user settings."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .config import CAPTURES_DIR, DB_PATH, DEFAULT_SETTINGS, ensure_data_dirs
from .parser import (
    ParsedItem,
    build_traderie_create_url,
    build_traderie_search_url,
    build_traderie_url,
    classify_auto_shared_tab,
    compute_roll_quality,
    format_summary_note,
    get_item_editable_stat_ranges,
    is_stackable_item,
    normalize_edited_stats,
    slugify_traderie_name,
)
from .skins import get_variant_options_for_ui

ALLOWED_UPDATE_FIELDS = {
    "name",
    "base_type",
    "rarity",
    "ethereal",
    "sockets",
    "quantity",
    "variant",
    "summary_note",
    "traderie_search_term",
    "traderie_url",
    "listing_url",
    "asking_price",
    "sold_price",
    "status",
    "listed_at",
    "character_name",
    "stash_tab",
    "mule_location",
    "platform",
    "game_version",
    "mode",
    "ladder",
    "notes",
}

DEFAULT_GAME_VERSION = "reign of the warlock"


def normalize_game_version(raw: str | None) -> str:
    low = (raw or "").strip().lower()
    if "classic" in low:
        return "classic (base game)"
    if "destruction" in low or low == "lod":
        return "lord of destruction"
    return DEFAULT_GAME_VERSION


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    ensure_data_dirs()
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path = DB_PATH) -> None:
    with _connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                name TEXT NOT NULL,
                base_type TEXT NOT NULL DEFAULT '',
                rarity TEXT NOT NULL DEFAULT 'Normal',
                ethereal INTEGER NOT NULL DEFAULT 0,
                sockets INTEGER NOT NULL DEFAULT 0,
                stats_json TEXT NOT NULL DEFAULT '{}',
                summary_note TEXT NOT NULL DEFAULT '',
                raw_ocr TEXT NOT NULL DEFAULT '',
                confidence REAL NOT NULL DEFAULT 0.0,
                traderie_search_term TEXT NOT NULL DEFAULT '',
                traderie_url TEXT NOT NULL DEFAULT '',
                listing_url TEXT NOT NULL DEFAULT '',
                asking_price TEXT NOT NULL DEFAULT '',
                sold_price TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'scanned',
                mule_location TEXT NOT NULL DEFAULT '',
                platform TEXT NOT NULL DEFAULT 'PC',
                game_version TEXT NOT NULL DEFAULT 'reign of the warlock',
                mode TEXT NOT NULL DEFAULT 'Softcore',
                ladder TEXT NOT NULL DEFAULT 'Ladder',
                image_filename TEXT NOT NULL DEFAULT '',
                source_file TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                variant TEXT NOT NULL DEFAULT '',
                listed_at TEXT NOT NULL DEFAULT '',
                character_name TEXT NOT NULL DEFAULT '',
                stash_tab TEXT NOT NULL DEFAULT '',
                quantity INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS characters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                char_class TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT 'Mule',
                game_version TEXT NOT NULL DEFAULT 'reign of the warlock',
                mode TEXT NOT NULL DEFAULT 'Softcore',
                ladder TEXT NOT NULL DEFAULT 'Ladder',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(items)")}
        if "variant" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN variant TEXT NOT NULL DEFAULT ''")
        if "listed_at" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN listed_at TEXT NOT NULL DEFAULT ''")
            conn.execute(
                "UPDATE items SET listed_at = updated_at WHERE status = 'listed' AND listed_at = ''"
            )
        if "character_name" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN character_name TEXT NOT NULL DEFAULT ''")
        if "stash_tab" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN stash_tab TEXT NOT NULL DEFAULT ''")
        if "quantity" not in cols:
            conn.execute("ALTER TABLE items ADD COLUMN quantity INTEGER NOT NULL DEFAULT 1")
            conn.execute("UPDATE items SET quantity = 1 WHERE quantity IS NULL OR quantity < 1")
        if "game_version" not in cols:
            conn.execute(
                "ALTER TABLE items ADD COLUMN game_version TEXT NOT NULL DEFAULT 'reign of the warlock'"
            )
            conn.execute(
                "UPDATE items SET game_version = 'reign of the warlock' WHERE game_version IS NULL OR game_version = ''"
            )
        # Backfill character_name / stash_tab from legacy mule_location ("Char / Tab")
        for r in conn.execute(
            "SELECT id, mule_location FROM items WHERE character_name = '' AND stash_tab = '' AND mule_location != ''"
        ).fetchall():
            ch, tb = _split_mule_location(r["mule_location"])
            conn.execute(
                "UPDATE items SET character_name = ?, stash_tab = ? WHERE id = ?",
                (ch, tb, r["id"]),
            )
        char_cols = {r["name"] for r in conn.execute("PRAGMA table_info(characters)")}
        if "mode" not in char_cols:
            conn.execute("ALTER TABLE characters ADD COLUMN mode TEXT NOT NULL DEFAULT 'Softcore'")
        if "ladder" not in char_cols:
            conn.execute("ALTER TABLE characters ADD COLUMN ladder TEXT NOT NULL DEFAULT 'Ladder'")
        if "game_version" not in char_cols:
            conn.execute(
                "ALTER TABLE characters ADD COLUMN game_version TEXT NOT NULL DEFAULT 'reign of the warlock'"
            )
            conn.execute(
                "UPDATE characters SET game_version = 'reign of the warlock' WHERE game_version IS NULL OR game_version = ''"
            )
        # Seed characters table from existing items / defaults if empty
        char_count = conn.execute("SELECT COUNT(*) as cnt FROM characters").fetchone()["cnt"]
        if char_count == 0:
            now = _now_iso()
            seed_names = ["Main"]
            for r in conn.execute(
                "SELECT DISTINCT character_name FROM items WHERE character_name != '' AND character_name != 'Shared Stash'"
            ).fetchall():
                if r["character_name"] not in seed_names:
                    seed_names.append(r["character_name"])
            for idx, nm in enumerate(seed_names):
                conn.execute(
                    "INSERT OR IGNORE INTO characters (name, char_class, role, created_at) VALUES (?, ?, ?, ?)",
                    (nm, "", "Main" if idx == 0 else "Mule", now),
                )
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (k, v),
            )
        conn.execute(
            "DELETE FROM settings WHERE key IN ('game_name', 'game_pass', 'battletag', 'region', 'trade_chat_template')"
        )
        # One-time migration from legacy use_stat_max checkbox to Exact default mode
        legacy_max = conn.execute(
            "SELECT 1 FROM settings WHERE key = 'use_stat_max'"
        ).fetchone()
        if legacy_max:
            conn.execute(
                "UPDATE settings SET value = 'exact' WHERE key = 'stat_tolerance_mode'"
            )
            conn.execute("DELETE FROM settings WHERE key = 'use_stat_max'")


def _compute_listing_age(
    status: str,
    listed_at: str,
    updated_at: str,
    settings: dict[str, str] | None = None,
) -> tuple[float | None, bool]:
    """Return (hours_since_listed, is_stale) for listed items."""
    if status != "listed":
        return None, False
    ts_raw = (listed_at or updated_at or "").strip()
    if not ts_raw:
        return 0.0, False
    try:
        dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        hours = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0)
    except ValueError:
        return 0.0, False

    cfg = settings or {}
    try:
        threshold = float(cfg.get("stale_listing_hours", DEFAULT_SETTINGS["stale_listing_hours"]))
    except (TypeError, ValueError):
        threshold = 24.0
    is_stale = threshold > 0 and hours >= threshold
    return round(hours, 1), is_stale


def _duplicate_fingerprint(row: sqlite3.Row | dict[str, Any]) -> tuple[Any, ...] | None:
    """Compute an exact-match fingerprint for active non-stackable equipment to detect duplicate scans."""
    status = str(row["status"] or "")
    if status not in {"scanned", "listed"}:
        return None
    name = str(row["name"] or "").strip()
    base_type = str(row["base_type"] or "").strip()
    rarity = str(row["rarity"] or "").strip()
    if not name or is_stackable_item(name, base_type, rarity):
        return None
    raw_stats = row["stats_json"] if "stats_json" in row.keys() else "{}"  # type: ignore[union-attr]
    try:
        parsed_stats = json.loads(raw_stats) if isinstance(raw_stats, str) else (raw_stats or {})
    except json.JSONDecodeError:
        parsed_stats = {}
    # Normalize stats deterministically so identical rolls match while different rolls stay distinct
    norm_stats: list[tuple[str, str]] = []
    if isinstance(parsed_stats, dict):
        for k, v in sorted(parsed_stats.items()):
            if isinstance(v, list):
                norm_val = "|".join(sorted(str(x).strip().lower() for x in v))
            else:
                norm_val = str(v).strip().lower()
            norm_stats.append((str(k).lower(), norm_val))
    return (
        name.lower(),
        base_type.lower(),
        rarity.lower(),
        int(bool(row["ethereal"])),
        int(row["sockets"] or 0),
        normalize_game_version(row["game_version"] if "game_version" in row.keys() else None),  # type: ignore[union-attr]
        str(row["mode"] or "Softcore").lower(),
        str(row["ladder"] or "Ladder").lower(),
        tuple(norm_stats),
    )


def _compute_duplicate_map(conn: sqlite3.Connection) -> tuple[dict[int, list[int]], int, int]:
    """Return ({item_id: [other_duplicate_ids]}, extra_duplicate_rows, duplicate_group_count)."""
    groups: dict[tuple[Any, ...], list[int]] = {}
    for r in conn.execute(
        "SELECT id, name, base_type, rarity, ethereal, sockets, stats_json, game_version, mode, ladder, status "
        "FROM items WHERE status IN ('scanned', 'listed') ORDER BY id DESC"
    ):
        fp = _duplicate_fingerprint(r)
        if fp is not None:
            groups.setdefault(fp, []).append(int(r["id"]))

    dup_map: dict[int, list[int]] = {}
    extra_rows = 0
    group_count = 0
    for ids in groups.values():
        if len(ids) > 1:
            group_count += 1
            extra_rows += len(ids) - 1
            for item_id in ids:
                dup_map[item_id] = [other for other in ids if other != item_id]
    return dup_map, extra_rows, group_count


def _row_to_dict(
    row: sqlite3.Row,
    settings: dict[str, str] | None = None,
    dup_map: dict[int, list[int]] | None = None,
) -> dict[str, Any]:
    d = dict(row)
    d["ethereal"] = bool(d["ethereal"])
    try:
        qty = int(d.get("quantity") or 1)
    except (TypeError, ValueError):
        qty = 1
    d["quantity"] = max(1, qty)
    try:
        d["stats"] = json.loads(d.pop("stats_json", "{}"))
    except json.JSONDecodeError:
        d["stats"] = {}
    d["is_stackable"] = is_stackable_item(
        str(d.get("name") or ""),
        str(d.get("base_type") or ""),
        str(d.get("rarity") or ""),
    )
    other_dups = (dup_map or {}).get(int(d["id"]), [])
    d["duplicate_ids"] = other_dups
    d["duplicate_count"] = len(other_dups) + 1
    d["is_duplicate"] = len(other_dups) > 0

    term = (d.get("traderie_search_term") or d.get("name") or "").strip()
    variant = str(d.get("variant") or "")
    slug = slugify_traderie_name(term)
    base_val = str(d.get("base_type") or "")
    d["game_version"] = normalize_game_version(d.get("game_version"))
    item_cfg: dict[str, str] | None = None
    if settings is not None:
        item_cfg = {
            **settings,
            "game_version": d["game_version"],
            "mode": str(d.get("mode") or settings.get("mode", "Softcore")),
            "ladder": str(d.get("ladder") or settings.get("ladder", "Ladder")),
        }
        pct_tol = item_cfg.get("stat_tolerance_percent", item_cfg.get("stat_tolerance", "10"))
        pts_tol = item_cfg.get("stat_tolerance_fixed", "2")
        exact_cfg = {**item_cfg, "stat_tolerance_mode": "exact", "stat_tolerance": "0"}
        pct_cfg = {**item_cfg, "stat_tolerance_mode": "percent", "stat_tolerance": str(pct_tol)}
        pts_cfg = {**item_cfg, "stat_tolerance_mode": "fixed", "stat_tolerance": str(pts_tol)}
        d["traderie_url_exact"] = build_traderie_url(
            search_term=term,
            stats=d["stats"],
            ethereal=d["ethereal"],
            sockets=int(d.get("sockets") or 0),
            rarity=str(d.get("rarity") or ""),
            settings=exact_cfg,
            variant=variant,
            base_type=base_val,
        )
        d["traderie_url_percent"] = build_traderie_url(
            search_term=term,
            stats=d["stats"],
            ethereal=d["ethereal"],
            sockets=int(d.get("sockets") or 0),
            rarity=str(d.get("rarity") or ""),
            settings=pct_cfg,
            variant=variant,
            base_type=base_val,
        )
        d["traderie_url_fixed"] = build_traderie_url(
            search_term=term,
            stats=d["stats"],
            ethereal=d["ethereal"],
            sockets=int(d.get("sockets") or 0),
            rarity=str(d.get("rarity") or ""),
            settings=pts_cfg,
            variant=variant,
            base_type=base_val,
        )
        d["traderie_url"] = d["traderie_url_exact"]
    d["traderie_search_url"] = build_traderie_search_url(term)
    d["traderie_create_url"] = build_traderie_create_url(
        search_term=term,
        stats=d["stats"],
        ethereal=d["ethereal"],
        sockets=int(d.get("sockets") or 0),
        rarity=str(d.get("rarity") or ""),
        settings=item_cfg if item_cfg is not None else settings,
        asking_price=str(d.get("asking_price") or ""),
        variant=variant,
        base_type=base_val,
    )
    d["variant_options"] = get_variant_options_for_ui(slug)
    d["item_stat_ranges"] = get_item_editable_stat_ranges(
        slug,
        str(d.get("rarity") or ""),
        base_type=str(d.get("base_type") or ""),
    )
    d["roll_quality"] = compute_roll_quality(
        search_term=term,
        stats=d["stats"],
        rarity=str(d.get("rarity") or ""),
        ethereal=bool(d.get("ethereal")),
        sockets=int(d.get("sockets") or 0),
        base_type=base_val,
    )
    if (
        settings is not None
        and str(d.get("rarity") or "") in {"Unique", "Set", "Runeword"}
        and d["stats"]
        and not d["stats"].get("unidentified")
    ):
        var_only = settings.get("variable_stats_only", "true").lower() == "true"
        d["summary_note"] = format_summary_note(
            name=str(d.get("name") or ""),
            base_type=base_val,
            rarity=str(d.get("rarity") or ""),
            stats=d["stats"],
            ethereal=bool(d.get("ethereal")),
            sockets=int(d.get("sockets") or 0),
            search_term=term,
            variable_stats_only=var_only,
        )
    listed_hours, is_stale = _compute_listing_age(
        status=str(d.get("status") or ""),
        listed_at=str(d.get("listed_at") or ""),
        updated_at=str(d.get("updated_at") or ""),
        settings=settings,
    )
    d["listed_hours"] = listed_hours
    d["is_stale"] = is_stale
    return d


def get_settings(db_path: Path = DB_PATH) -> dict[str, str]:
    init_db(db_path)
    result = dict(DEFAULT_SETTINGS)
    with _connect(db_path) as conn:
        for row in conn.execute("SELECT key, value FROM settings"):
            result[row["key"]] = row["value"]
    return result


def update_settings(updates: dict[str, str], db_path: Path = DB_PATH) -> dict[str, str]:
    init_db(db_path)
    with _connect(db_path) as conn:
        for k, v in updates.items():
            if k in DEFAULT_SETTINGS:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, str(v)),
                )
    return get_settings(db_path)


def _split_mule_location(loc: str) -> tuple[str, str]:
    raw = (loc or "").strip()
    if not raw:
        return "", ""
    if "/" in raw:
        left, right = raw.split("/", 1)
        ch, tb = left.strip(), right.strip()
        if tb.lower() in {"tab 1", "tab1"}:
            tb = "Personal"
        return ch, tb
    return raw, "Personal"


def _compose_mule_location(character_name: str, stash_tab: str) -> str:
    ch = (character_name or "").strip()
    tb = (stash_tab or "").strip()
    if ch and tb:
        return f"{ch} / {tb}"
    return ch or tb


def list_characters(db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    init_db(db_path)
    with _connect(db_path) as conn:
        counts = {
            r["character_name"]: r["cnt"]
            for r in conn.execute(
                "SELECT character_name, COUNT(*) as cnt FROM items WHERE character_name != '' GROUP BY character_name"
            )
        }
        rows = conn.execute("SELECT * FROM characters ORDER BY CASE WHEN role='Main' THEN 0 ELSE 1 END, name COLLATE NOCASE").fetchall()
    result = []
    for r in rows:
        d = dict(r)
        d["item_count"] = int(counts.get(d["name"], 0))
        result.append(d)
    return result


def get_shared_stash_counts(db_path: Path = DB_PATH) -> dict[str, int]:
    init_db(db_path)
    counts: dict[str, int] = {
        "all": 0,
        "Ladder|Softcore": 0,
        "Ladder|Hardcore": 0,
        "Non-Ladder|Softcore": 0,
        "Non-Ladder|Hardcore": 0,
    }
    with _connect(db_path) as conn:
        for row in conn.execute(
            "SELECT game_version, ladder, mode, COUNT(*) as cnt FROM items "
            "WHERE character_name = 'Shared Stash' GROUP BY game_version, ladder, mode"
        ):
            gv = normalize_game_version(row["game_version"])
            lad = row["ladder"] or "Ladder"
            mod = row["mode"] or "Softcore"
            rk = f"{lad}|{mod}"
            rk3 = f"{gv}|{lad}|{mod}"
            cnt = int(row["cnt"])
            counts[rk] = counts.get(rk, 0) + cnt
            counts[rk3] = counts.get(rk3, 0) + cnt
            counts[f"{gv}|all|all"] = counts.get(f"{gv}|all|all", 0) + cnt
            counts[f"{gv}|{lad}|all"] = counts.get(f"{gv}|{lad}|all", 0) + cnt
            counts[f"{gv}|all|{mod}"] = counts.get(f"{gv}|all|{mod}", 0) + cnt
            counts[f"all|{lad}|all"] = counts.get(f"all|{lad}|all", 0) + cnt
            counts[f"all|all|{mod}"] = counts.get(f"all|all|{mod}", 0) + cnt
            counts[f"all|{lad}|{mod}"] = counts.get(f"all|{lad}|{mod}", 0) + cnt
            counts["all"] += cnt
    return counts


def get_shared_stash_count(db_path: Path = DB_PATH) -> int:
    return get_shared_stash_counts(db_path=db_path)["all"]


def update_character(
    char_id: int,
    fields: dict[str, Any],
    sync_items: bool = True,
    db_path: Path = DB_PATH,
) -> dict[str, Any] | None:
    init_db(db_path)
    with _connect(db_path) as conn:
        existing = conn.execute("SELECT * FROM characters WHERE id = ?", (char_id,)).fetchone()
        if not existing:
            return None
        old_name = existing["name"]
        char_name = old_name
        updates: dict[str, str] = {}
        if fields.get("name") is not None:
            new_name = str(fields["name"]).strip()
            if not new_name:
                raise ValueError("Character name cannot be empty")
            if new_name.lower() == "shared stash":
                raise ValueError("'Shared Stash' is reserved for shared stash tabs")
            dup = conn.execute(
                "SELECT id FROM characters WHERE LOWER(name) = LOWER(?) AND id != ?",
                (new_name, char_id),
            ).fetchone()
            if dup:
                raise ValueError(f"Character '{new_name}' already exists")
            if new_name != old_name:
                updates["name"] = new_name
                char_name = new_name
        if fields.get("char_class") is not None:
            updates["char_class"] = str(fields["char_class"]).strip()
        if fields.get("role") is not None:
            updates["role"] = "Main" if str(fields["role"]).strip().lower() == "main" else "Mule"
        if fields.get("mode") is not None:
            updates["mode"] = "Hardcore" if str(fields["mode"]).strip().lower() == "hardcore" else "Softcore"
        if fields.get("ladder") is not None:
            updates["ladder"] = "Non-Ladder" if "non" in str(fields["ladder"]).strip().lower() else "Ladder"
        if fields.get("game_version") is not None:
            updates["game_version"] = normalize_game_version(str(fields["game_version"]))

        moved_items = 0
        renamed_items = 0
        now = _now_iso()
        if updates:
            sets = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE characters SET {sets} WHERE id = ?", list(updates.values()) + [char_id])

            if "name" in updates:
                item_rows = conn.execute(
                    "SELECT id, stash_tab FROM items WHERE character_name = ?",
                    (old_name,),
                ).fetchall()
                for ir in item_rows:
                    new_loc = _compose_mule_location(char_name, ir["stash_tab"] or "Personal")
                    conn.execute(
                        "UPDATE items SET character_name = ?, mule_location = ?, updated_at = ? WHERE id = ?",
                        (char_name, new_loc, now, ir["id"]),
                    )
                renamed_items = len(item_rows)
                active_ch = conn.execute(
                    "SELECT value FROM settings WHERE key = 'current_character'"
                ).fetchone()
                if active_ch and active_ch["value"] == old_name:
                    active_tb_row = conn.execute(
                        "SELECT value FROM settings WHERE key = 'current_tab'"
                    ).fetchone()
                    active_tb = active_tb_row["value"] if active_tb_row else "Personal"
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES ('current_character', ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (char_name,),
                    )
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES ('current_mule', ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (_compose_mule_location(char_name, active_tb),),
                    )

            if sync_items and ("mode" in updates or "ladder" in updates or "game_version" in updates):
                new_mode = updates.get("mode", existing["mode"])
                new_ladder = updates.get("ladder", existing["ladder"])
                new_gv = updates.get("game_version", normalize_game_version(existing["game_version"]))
                cur = conn.execute(
                    "UPDATE items SET mode = ?, ladder = ?, game_version = ?, updated_at = ? "
                    "WHERE character_name = ? AND (mode != ? OR ladder != ? OR game_version != ?)",
                    (new_mode, new_ladder, new_gv, now, char_name, new_mode, new_ladder, new_gv),
                )
                moved_items = int(cur.rowcount)
                # Keep active scanner settings in sync if this character is currently active
                active_ch = conn.execute(
                    "SELECT value FROM settings WHERE key = 'current_character'"
                ).fetchone()
                if active_ch and active_ch["value"] == char_name:
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES ('mode', ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (new_mode,),
                    )
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES ('ladder', ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (new_ladder,),
                    )
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES ('game_version', ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (new_gv,),
                    )

        row = conn.execute("SELECT * FROM characters WHERE id = ?", (char_id,)).fetchone()
        cnt = conn.execute(
            "SELECT COUNT(*) as cnt FROM items WHERE character_name = ?", (char_name,)
        ).fetchone()["cnt"]
    d = dict(row)
    d["item_count"] = int(cnt)
    return {"character": d, "moved_items": moved_items, "renamed_items": renamed_items}


def migrate_character_to_non_ladder(
    char_id: int,
    db_path: Path = DB_PATH,
) -> dict[str, Any] | None:
    """Season-end migration: move one Ladder character + all its Ladder items to Non-Ladder."""
    init_db(db_path)
    with _connect(db_path) as conn:
        existing = conn.execute("SELECT * FROM characters WHERE id = ?", (char_id,)).fetchone()
        if not existing:
            return None
        char_name = existing["name"]
        conn.execute("UPDATE characters SET ladder = 'Non-Ladder' WHERE id = ?", (char_id,))
        cur = conn.execute(
            "UPDATE items SET ladder = 'Non-Ladder', updated_at = ? "
            "WHERE character_name = ? AND ladder = 'Ladder'",
            (_now_iso(), char_name),
        )
        moved_items = int(cur.rowcount)
        active_ch = conn.execute(
            "SELECT value FROM settings WHERE key = 'current_character'"
        ).fetchone()
        if active_ch and active_ch["value"] == char_name:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('ladder', 'Non-Ladder') "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            )
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (char_id,)).fetchone()
        cnt = conn.execute(
            "SELECT COUNT(*) as cnt FROM items WHERE character_name = ?", (char_name,)
        ).fetchone()["cnt"]
    d = dict(row)
    d["item_count"] = int(cnt)
    return {"character": d, "moved_items": moved_items}


def end_ladder_season(
    mode: str | None = None,
    include_shared_stash: bool = True,
    game_version: str | None = None,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Full D2R Ladder season reset: convert Ladder characters & items to Non-Ladder."""
    init_db(db_path)
    raw_mode = (mode or "all").strip().lower()
    target_mode: str | None = None
    if raw_mode == "softcore":
        target_mode = "Softcore"
    elif raw_mode == "hardcore":
        target_mode = "Hardcore"

    raw_gv = (game_version or "all").strip().lower()
    target_gv: str | None = None if raw_gv in {"", "all"} else normalize_game_version(raw_gv)

    c_clauses = ["ladder = 'Ladder'"]
    c_params: list[Any] = []
    if target_mode:
        c_clauses.append("mode = ?")
        c_params.append(target_mode)
    if target_gv:
        c_clauses.append("game_version = ?")
        c_params.append(target_gv)

    i_clauses = ["ladder = 'Ladder'"]
    i_params: list[Any] = []
    if target_mode:
        i_clauses.append("mode = ?")
        i_params.append(target_mode)
    if target_gv:
        i_clauses.append("game_version = ?")
        i_params.append(target_gv)
    if not include_shared_stash:
        i_clauses.append("character_name != 'Shared Stash'")

    now = _now_iso()
    with _connect(db_path) as conn:
        c_cur = conn.execute(
            f"UPDATE characters SET ladder = 'Non-Ladder' WHERE {' AND '.join(c_clauses)}",
            c_params,
        )
        i_cur = conn.execute(
            f"UPDATE items SET ladder = 'Non-Ladder', updated_at = ? WHERE {' AND '.join(i_clauses)}",
            [now] + i_params,
        )

        # Keep active scanner settings aligned if currently scanning in a migrated Ladder realm
        s_lad = conn.execute("SELECT value FROM settings WHERE key = 'ladder'").fetchone()
        s_mod = conn.execute("SELECT value FROM settings WHERE key = 'mode'").fetchone()
        s_gv = conn.execute("SELECT value FROM settings WHERE key = 'game_version'").fetchone()
        cur_lad = s_lad["value"] if s_lad else "Ladder"
        cur_mod = s_mod["value"] if s_mod else "Softcore"
        cur_gv = normalize_game_version(s_gv["value"] if s_gv else DEFAULT_GAME_VERSION)
        if (
            cur_lad == "Ladder"
            and (target_mode is None or cur_mod == target_mode)
            and (target_gv is None or cur_gv == target_gv)
        ):
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('ladder', 'Non-Ladder') "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            )

    return {
        "moved_characters": int(c_cur.rowcount),
        "moved_items": int(i_cur.rowcount),
        "mode": target_mode or "all",
        "game_version": target_gv or "all",
    }


def transfer_items(
    from_character: str,
    to_character: str,
    from_tab: str = "all",
    to_tab: str = "keep",
    filter_mode: str | None = None,
    filter_ladder: str | None = None,
    filter_game_version: str | None = None,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Bulk-move all items from one Character (or Shared Stash tab) to another Character / Shared Stash."""
    init_db(db_path)
    src_ch = (from_character or "").strip()
    dst_ch = (to_character or "").strip()
    src_tb = (from_tab or "all").strip()
    dst_tb = (to_tab or "keep").strip()
    if not src_ch or not dst_ch:
        raise ValueError("Source and destination characters are required")
    if src_ch == dst_ch and (dst_tb == "keep" or (src_tb != "all" and src_tb == dst_tb)):
        raise ValueError("Source and destination are the same")

    personal_tabs = {"Personal", "Inventory", "Cube", "Mercenary"}
    shared_tabs = {"Shared 1", "Shared 2", "Shared 3", "Shared 4", "Shared 5", "Gems", "Materials", "Runes"}
    allowed_dst_tabs = shared_tabs if dst_ch == "Shared Stash" else personal_tabs
    default_dst_tab = "Shared 1" if dst_ch == "Shared Stash" else "Personal"

    clauses = ["character_name = ?"]
    params: list[Any] = [src_ch]
    if src_tb and src_tb.lower() != "all":
        clauses.append("stash_tab = ?")
        params.append(src_tb)
    if filter_mode and filter_mode.lower() != "all":
        clauses.append("mode = ?")
        params.append(filter_mode)
    if filter_ladder and filter_ladder.lower() != "all":
        clauses.append("ladder = ?")
        params.append(filter_ladder)
    if filter_game_version and filter_game_version.lower() != "all":
        clauses.append("game_version = ?")
        params.append(normalize_game_version(filter_game_version))

    now = _now_iso()
    with _connect(db_path) as conn:
        dst_mode: str | None = None
        dst_ladder: str | None = None
        dst_gv: str | None = None
        if dst_ch != "Shared Stash":
            ch_row = conn.execute(
                "SELECT mode, ladder, game_version FROM characters WHERE name = ?", (dst_ch,)
            ).fetchone()
            if ch_row:
                dst_mode = ch_row["mode"] or None
                dst_ladder = ch_row["ladder"] or None
                dst_gv = normalize_game_version(ch_row["game_version"])

        rows = conn.execute(
            f"SELECT id, stash_tab, mode, ladder, game_version FROM items WHERE {' AND '.join(clauses)}",
            params,
        ).fetchall()

        moved = 0
        for r in rows:
            cur_tab = (r["stash_tab"] or "").strip()
            if dst_tb.lower() == "keep":
                new_tab = cur_tab if cur_tab in allowed_dst_tabs else default_dst_tab
            else:
                new_tab = dst_tb
            new_loc = _compose_mule_location(dst_ch, new_tab)
            new_mode = dst_mode if dst_mode is not None else (r["mode"] or "Softcore")
            new_ladder = dst_ladder if dst_ladder is not None else (r["ladder"] or "Ladder")
            new_gv = dst_gv if dst_gv is not None else normalize_game_version(r["game_version"])
            conn.execute(
                "UPDATE items SET character_name = ?, stash_tab = ?, mule_location = ?, "
                "mode = ?, ladder = ?, game_version = ?, updated_at = ? WHERE id = ?",
                (dst_ch, new_tab, new_loc, new_mode, new_ladder, new_gv, now, r["id"]),
            )
            moved += 1

    return {
        "moved_count": moved,
        "from_character": src_ch,
        "to_character": dst_ch,
        "to_tab": dst_tb,
    }


def create_character(
    name: str,
    char_class: str = "",
    role: str = "Mule",
    mode: str = "Softcore",
    ladder: str = "Ladder",
    game_version: str = DEFAULT_GAME_VERSION,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    init_db(db_path)
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Character name is required")
    clean_role = "Main" if role.strip().lower() == "main" else "Mule"
    clean_mode = "Hardcore" if mode.strip().lower() == "hardcore" else "Softcore"
    clean_ladder = "Non-Ladder" if "non" in ladder.strip().lower() else "Ladder"
    clean_gv = normalize_game_version(game_version)
    now = _now_iso()
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO characters (name, char_class, role, game_version, mode, ladder, created_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET char_class = excluded.char_class, role = excluded.role, "
            "game_version = excluded.game_version, mode = excluded.mode, ladder = excluded.ladder",
            (clean_name, char_class.strip(), clean_role, clean_gv, clean_mode, clean_ladder, now),
        )
        row = conn.execute("SELECT * FROM characters WHERE name = ?", (clean_name,)).fetchone()
        cnt = conn.execute(
            "SELECT COUNT(*) as cnt FROM items WHERE character_name = ?", (clean_name,)
        ).fetchone()["cnt"]
    d = dict(row)
    d["game_version"] = normalize_game_version(d.get("game_version"))
    d["item_count"] = int(cnt)
    return d


def delete_character(
    char_id: int,
    item_action: str = "keep",
    target_character: str | None = None,
    target_tab: str | None = None,
    db_path: Path = DB_PATH,
    captures_dir: Path = CAPTURES_DIR,
) -> dict[str, Any] | None:
    """Delete a character and optionally move or delete all items assigned to it."""
    init_db(db_path)
    act = (item_action or "keep").strip().lower()
    if act not in {"move", "delete", "keep"}:
        raise ValueError(f"Unsupported item_action: {item_action}")

    personal_tabs = {"Personal", "Inventory", "Cube", "Mercenary"}
    shared_tabs = {"Shared 1", "Shared 2", "Shared 3", "Shared 4", "Shared 5", "Gems", "Materials", "Runes"}
    now = _now_iso()
    moved_items = 0
    deleted_items = 0
    removed_imgs: list[str] = []

    with _connect(db_path) as conn:
        existing = conn.execute("SELECT * FROM characters WHERE id = ?", (char_id,)).fetchone()
        if not existing:
            return None
        old_name = existing["name"]

        if act == "delete":
            rows = conn.execute(
                "SELECT id, image_filename FROM items WHERE character_name = ?",
                (old_name,),
            ).fetchall()
            for r in rows:
                if r["image_filename"]:
                    removed_imgs.append(r["image_filename"])
            cur_del = conn.execute("DELETE FROM items WHERE character_name = ?", (old_name,))
            deleted_items = int(cur_del.rowcount)

        elif act == "move":
            dst_ch = (target_character or "").strip() or "Shared Stash"
            if dst_ch.lower() == old_name.lower():
                raise ValueError("Cannot move items to the character being deleted")
            allowed_dst_tabs = shared_tabs if dst_ch == "Shared Stash" else personal_tabs
            default_dst_tab = "Shared 1" if dst_ch == "Shared Stash" else "Personal"
            explicit_tab = (target_tab or "").strip()

            dst_mode: str | None = None
            dst_ladder: str | None = None
            dst_gv: str | None = None
            if dst_ch != "Shared Stash":
                ch_row = conn.execute(
                    "SELECT mode, ladder, game_version FROM characters WHERE name = ?",
                    (dst_ch,),
                ).fetchone()
                if ch_row:
                    dst_mode = ch_row["mode"] or None
                    dst_ladder = ch_row["ladder"] or None
                    dst_gv = normalize_game_version(ch_row["game_version"])

            rows = conn.execute(
                "SELECT id, stash_tab, mode, ladder, game_version FROM items WHERE character_name = ?",
                (old_name,),
            ).fetchall()
            for r in rows:
                cur_tab = (r["stash_tab"] or "").strip()
                if explicit_tab and explicit_tab.lower() != "keep":
                    new_tab = explicit_tab
                else:
                    new_tab = cur_tab if cur_tab in allowed_dst_tabs else default_dst_tab
                new_loc = _compose_mule_location(dst_ch, new_tab)
                new_mode = dst_mode if dst_mode is not None else (r["mode"] or "Softcore")
                new_ladder = dst_ladder if dst_ladder is not None else (r["ladder"] or "Ladder")
                new_gv = dst_gv if dst_gv is not None else normalize_game_version(r["game_version"])
                conn.execute(
                    "UPDATE items SET character_name = ?, stash_tab = ?, mule_location = ?, "
                    "mode = ?, ladder = ?, game_version = ?, updated_at = ? WHERE id = ?",
                    (dst_ch, new_tab, new_loc, new_mode, new_ladder, new_gv, now, r["id"]),
                )
                moved_items += 1

        conn.execute("DELETE FROM characters WHERE id = ?", (char_id,))

        # Ensure active scan target never stays pointing at a deleted character
        active_ch = conn.execute(
            "SELECT value FROM settings WHERE key = 'current_character'"
        ).fetchone()
        if active_ch and active_ch["value"] == old_name:
            fallback_row = conn.execute(
                "SELECT name FROM characters ORDER BY CASE WHEN role='Main' THEN 0 ELSE 1 END, id ASC LIMIT 1"
            ).fetchone()
            next_ch = (
                (target_character or "").strip()
                if act == "move" and (target_character or "").strip()
                else (fallback_row["name"] if fallback_row else "Shared Stash")
            )
            next_tb = "Shared 1" if next_ch == "Shared Stash" else "Personal"
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('current_character', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (next_ch,),
            )
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('current_tab', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (next_tb,),
            )
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('current_mule', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (_compose_mule_location(next_ch, next_tb),),
            )

    _unlink_unreferenced_captures(removed_imgs, db_path=db_path, captures_dir=captures_dir)

    return {
        "deleted": True,
        "name": old_name,
        "item_action": act,
        "moved_items": moved_items,
        "deleted_items": deleted_items,
    }


def add_item(
    parsed: ParsedItem,
    confidence: float,
    image_filename: str = "",
    source_file: str = "",
    mule_override: str | None = None,
    character_override: str | None = None,
    tab_override: str | None = None,
    variant: str = "",
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    init_db(db_path)
    cfg = get_settings(db_path)
    now = _now_iso()
    if character_override is not None or tab_override is not None:
        char_name = (character_override if character_override is not None else cfg.get("current_character", "")).strip()
        stash_tab = (tab_override if tab_override is not None else cfg.get("current_tab", "Personal")).strip()
        # If a character-scoped tab (Inventory/Personal/Cube/Mercenary) was auto-detected while
        # active storage was left on "Shared Stash", pick the best real character instead of "Shared Stash / Inventory"
        if (
            character_override is None
            and char_name == "Shared Stash"
            and stash_tab in {"Personal", "Inventory", "Cube", "Mercenary"}
        ):
            with _connect(db_path) as conn:
                ch_fallback = conn.execute(
                    """
                    SELECT name FROM characters
                    WHERE name != 'Shared Stash'
                    ORDER BY
                        CASE WHEN game_version = ? AND mode = ? AND ladder = ? THEN 0 ELSE 1 END,
                        CASE WHEN role = 'Main' THEN 0 ELSE 1 END,
                        id ASC
                    LIMIT 1
                    """,
                    (
                        normalize_game_version(cfg.get("game_version", DEFAULT_GAME_VERSION)),
                        cfg.get("mode", "Softcore"),
                        cfg.get("ladder", "Ladder"),
                    ),
                ).fetchone()
            char_name = ch_fallback["name"] if ch_fallback else "Main"
        mule = _compose_mule_location(char_name, stash_tab)
    elif mule_override is not None:
        mule = mule_override.strip()
        char_name, stash_tab = _split_mule_location(mule)
    else:
        char_name = cfg.get("current_character", "Main").strip()
        stash_tab = cfg.get("current_tab", "Personal").strip()
        mule = _compose_mule_location(char_name, stash_tab) or cfg.get("current_mule", "")
    item_mode = cfg.get("mode", "Softcore")
    item_ladder = cfg.get("ladder", "Ladder")
    item_gv = normalize_game_version(cfg.get("game_version", DEFAULT_GAME_VERSION))
    # Inherit realm & expansion from the target character, or from the active playing character
    # when auto-routing an item into Shared Stash
    realm_char = char_name if (char_name and char_name != "Shared Stash") else cfg.get("current_character", "").strip()
    if realm_char and realm_char != "Shared Stash":
        with _connect(db_path) as conn:
            ch_row = conn.execute(
                "SELECT mode, ladder, game_version FROM characters WHERE name = ?", (realm_char,)
            ).fetchone()
        if ch_row:
            item_mode = ch_row["mode"] or item_mode
            item_ladder = ch_row["ladder"] or item_ladder
            item_gv = normalize_game_version(ch_row["game_version"] or item_gv)

    if cfg.get("auto_route_shared_tabs", "true").lower() == "true":
        auto_tab = classify_auto_shared_tab(parsed.name, parsed.base_type, parsed.rarity)
        if auto_tab:
            char_name = "Shared Stash"
            stash_tab = auto_tab
            mule = _compose_mule_location(char_name, stash_tab)

    item_cfg = dict(cfg)
    item_cfg["mode"] = item_mode
    item_cfg["ladder"] = item_ladder
    item_cfg["game_version"] = item_gv
    traderie_url = build_traderie_url(
        search_term=parsed.traderie_search_term or parsed.name,
        stats=parsed.stats,
        ethereal=parsed.ethereal,
        sockets=parsed.sockets,
        rarity=parsed.rarity,
        settings=item_cfg,
        variant=variant,
        base_type=parsed.base_type,
    )

    stackable = is_stackable_item(parsed.name, parsed.base_type, parsed.rarity)
    auto_stack = cfg.get("auto_stack_consumables", "true").lower() == "true"

    with _connect(db_path) as conn:
        if stackable and auto_stack:
            existing_stack = conn.execute(
                """
                SELECT * FROM items
                WHERE LOWER(name) = LOWER(?)
                  AND character_name = ?
                  AND stash_tab = ?
                  AND game_version = ?
                  AND mode = ?
                  AND ladder = ?
                  AND status IN ('scanned', 'listed')
                ORDER BY CASE WHEN status = 'listed' THEN 0 ELSE 1 END, id ASC
                LIMIT 1
                """,
                (parsed.name, char_name, stash_tab, item_gv, item_mode, item_ladder),
            ).fetchone()
            if existing_stack is not None:
                new_qty = max(1, int(existing_stack["quantity"] or 1)) + 1
                keep_img = existing_stack["image_filename"] or image_filename
                conn.execute(
                    "UPDATE items SET quantity = ?, updated_at = ?, image_filename = ? WHERE id = ?",
                    (new_qty, now, keep_img, existing_stack["id"]),
                )
                row = conn.execute(
                    "SELECT * FROM items WHERE id = ?", (existing_stack["id"],)
                ).fetchone()
                dup_map, _, _ = _compute_duplicate_map(conn)
                result = _row_to_dict(row, settings=cfg, dup_map=dup_map)
                result["stacked"] = True
                return result

        cur = conn.execute(
            """
            INSERT INTO items (
                created_at, updated_at, name, base_type, rarity, ethereal, sockets, quantity,
                stats_json, summary_note, raw_ocr, confidence,
                traderie_search_term, traderie_url, status,
                mule_location, character_name, stash_tab,
                platform, game_version, mode, ladder, image_filename, source_file, variant
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, 'scanned', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now,
                now,
                parsed.name,
                parsed.base_type,
                parsed.rarity,
                int(parsed.ethereal),
                int(parsed.sockets),
                json.dumps(parsed.stats, ensure_ascii=False),
                parsed.summary_note,
                parsed.raw_text,
                float(confidence),
                parsed.traderie_search_term,
                traderie_url,
                mule,
                char_name,
                stash_tab,
                cfg.get("platform", "PC"),
                item_gv,
                item_mode,
                item_ladder,
                image_filename,
                source_file,
                variant,
            ),
        )
        item_id = cur.lastrowid
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        dup_map, _, _ = _compute_duplicate_map(conn)
    result = _row_to_dict(row, settings=cfg, dup_map=dup_map)
    result["stacked"] = False
    return result


def has_source_file(source_file: str, db_path: Path = DB_PATH) -> bool:
    if not source_file:
        return False
    init_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT 1 FROM items WHERE source_file = ? LIMIT 1", (source_file,)
        ).fetchone()
    return row is not None


def list_items(
    status: str | None = None,
    rarity: str | None = None,
    mule: str | None = None,
    character: str | None = None,
    tab: str | None = None,
    mode: str | None = None,
    ladder: str | None = None,
    game_version: str | None = None,
    q: str | None = None,
    db_path: Path = DB_PATH,
) -> list[dict[str, Any]]:
    init_db(db_path)
    clauses: list[str] = []
    params: list[Any] = []

    stale_only = status == "stale"
    dups_only = status == "duplicates"
    if stale_only:
        clauses.append("status = 'listed'")
    elif dups_only:
        clauses.append("status IN ('scanned', 'listed')")
    elif status and status != "all":
        clauses.append("status = ?")
        params.append(status)
    if rarity and rarity != "all":
        clauses.append("rarity = ?")
        params.append(rarity)
    if mule and mule != "all":
        clauses.append("mule_location = ?")
        params.append(mule)
    if character and character != "all":
        clauses.append("character_name = ?")
        params.append(character)
    if tab and tab != "all":
        clauses.append("stash_tab = ?")
        params.append(tab)
    if mode and mode != "all":
        clauses.append("mode = ?")
        params.append(mode)
    if ladder and ladder != "all":
        clauses.append("ladder = ?")
        params.append(ladder)
    if game_version and game_version != "all":
        clauses.append("game_version = ?")
        params.append(normalize_game_version(game_version))
    if q:
        like = f"%{q.strip()}%"
        clauses.append(
            "(name LIKE ? OR base_type LIKE ? OR summary_note LIKE ? "
            "OR raw_ocr LIKE ? OR mule_location LIKE ? OR character_name LIKE ? OR stash_tab LIKE ? OR asking_price LIKE ?)"
        )
        params.extend([like] * 8)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"SELECT * FROM items {where} ORDER BY id DESC"

    cfg = get_settings(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
        dup_map, _, _ = _compute_duplicate_map(conn)
    items = [_row_to_dict(r, settings=cfg, dup_map=dup_map) for r in rows]
    if stale_only:
        items = [it for it in items if it["is_stale"]]
    elif dups_only:
        items = [it for it in items if it["is_duplicate"]]
    return items


def get_item(item_id: int, db_path: Path = DB_PATH) -> dict[str, Any] | None:
    init_db(db_path)
    cfg = get_settings(db_path)
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        dup_map, _, _ = _compute_duplicate_map(conn) if row else ({}, 0, 0)
    return _row_to_dict(row, settings=cfg, dup_map=dup_map) if row else None


def update_item(
    item_id: int,
    fields: dict[str, Any],
    db_path: Path = DB_PATH,
) -> dict[str, Any] | None:
    init_db(db_path)
    cfg = get_settings(db_path)
    existing = get_item(item_id, db_path=db_path)
    if not existing:
        return None

    clean: dict[str, Any] = {}
    stats_updated = False
    new_stats: dict[str, Any] = dict(existing.get("stats") or {})
    if "stats" in fields and isinstance(fields["stats"], dict):
        new_stats = normalize_edited_stats(fields["stats"])
        clean["stats_json"] = json.dumps(new_stats, ensure_ascii=False)
        stats_updated = True

    for k, v in fields.items():
        if k in ALLOWED_UPDATE_FIELDS:
            if k == "ethereal":
                clean[k] = int(v)
            elif k == "sockets":
                try:
                    clean[k] = max(0, min(6, int(v)))
                except (TypeError, ValueError):
                    continue
            elif k == "quantity":
                try:
                    clean[k] = max(1, min(9999, int(v)))
                except (TypeError, ValueError):
                    continue
            elif k == "game_version":
                clean[k] = normalize_game_version(str(v))
            else:
                clean[k] = v

    # Ensure sockets is at least the number of socketed runes when runes were edited
    if stats_updated and isinstance(new_stats.get("socketed_runes"), list):
        cur_os = int(clean.get("sockets", existing.get("sockets") or 0))
        if len(new_stats["socketed_runes"]) > cur_os:
            clean["sockets"] = min(6, len(new_stats["socketed_runes"]))

    if clean.get("listed_at") == "now":
        clean["listed_at"] = _now_iso()
    elif clean.get("status") == "listed" and "listed_at" not in clean:
        if existing.get("status") != "listed" or not existing.get("listed_at"):
            clean["listed_at"] = _now_iso()

    if "character_name" in clean or "stash_tab" in clean:
        new_ch = str(clean.get("character_name", existing.get("character_name", ""))).strip()
        new_tb = str(clean.get("stash_tab", existing.get("stash_tab", ""))).strip()
        clean["character_name"] = new_ch
        clean["stash_tab"] = new_tb
        clean["mule_location"] = _compose_mule_location(new_ch, new_tb)
        # When moving an item onto a specific character, inherit its realm & expansion unless explicitly overridden
        if "character_name" in fields and new_ch and new_ch != "Shared Stash":
            if "mode" not in clean or "ladder" not in clean or "game_version" not in clean:
                with _connect(db_path) as conn:
                    ch_row = conn.execute(
                        "SELECT mode, ladder, game_version FROM characters WHERE name = ?", (new_ch,)
                    ).fetchone()
                if ch_row:
                    if "mode" not in clean and ch_row["mode"]:
                        clean["mode"] = ch_row["mode"]
                    if "ladder" not in clean and ch_row["ladder"]:
                        clean["ladder"] = ch_row["ladder"]
                    if "game_version" not in clean and ch_row["game_version"]:
                        clean["game_version"] = normalize_game_version(ch_row["game_version"])
    elif "mule_location" in clean:
        new_ch, new_tb = _split_mule_location(str(clean["mule_location"]))
        clean["character_name"] = new_ch
        clean["stash_tab"] = new_tb

    item_core_changed = stats_updated or any(
        k in clean for k in ("name", "base_type", "rarity", "ethereal", "sockets", "variant", "traderie_search_term", "mode", "ladder", "game_version")
    )
    if item_core_changed:
        eff_name = str(clean.get("name", existing.get("name") or "")).strip()
        eff_base = str(clean.get("base_type", existing.get("base_type") or "")).strip()
        eff_rarity = str(clean.get("rarity", existing.get("rarity") or "Normal")).strip()
        eff_eth = bool(clean.get("ethereal", existing.get("ethereal")))
        eff_sockets = int(clean.get("sockets", existing.get("sockets") or 0))
        eff_variant = str(clean.get("variant", existing.get("variant") or ""))
        eff_term = str(clean.get("traderie_search_term", existing.get("traderie_search_term") or eff_name)).strip()
        if "name" in clean and "traderie_search_term" not in clean and (
            existing.get("traderie_search_term") == existing.get("name")
        ):
            eff_term = eff_name
            clean["traderie_search_term"] = eff_term
        eff_cfg = {
            **cfg,
            "mode": str(clean.get("mode", existing.get("mode") or cfg.get("mode", "Softcore"))),
            "ladder": str(clean.get("ladder", existing.get("ladder") or cfg.get("ladder", "Ladder"))),
            "game_version": str(clean.get("game_version", existing.get("game_version") or cfg.get("game_version", DEFAULT_GAME_VERSION))),
        }
        if "summary_note" not in clean:
            clean["summary_note"] = format_summary_note(
                name=eff_name,
                base_type=eff_base,
                rarity=eff_rarity,
                ethereal=eff_eth,
                sockets=eff_sockets,
                stats=new_stats,
                search_term=eff_term,
                variable_stats_only=cfg.get("variable_stats_only", "true").lower() == "true",
            )
        if "traderie_url" not in clean:
            clean["traderie_url"] = build_traderie_url(
                search_term=eff_term,
                stats=new_stats,
                ethereal=eff_eth,
                sockets=eff_sockets,
                rarity=eff_rarity,
                settings=eff_cfg,
                variant=eff_variant,
                base_type=eff_base,
            )

    if not clean:
        return existing

    clean["updated_at"] = _now_iso()
    sets = ", ".join(f"{k} = ?" for k in clean)
    params = list(clean.values()) + [item_id]

    with _connect(db_path) as conn:
        conn.execute(f"UPDATE items SET {sets} WHERE id = ?", params)
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        dup_map, _, _ = _compute_duplicate_map(conn) if row else ({}, 0, 0)
    return _row_to_dict(row, settings=cfg, dup_map=dup_map) if row else None


def resolve_duplicates(
    action: str = "dedupe_exact",
    keep_id: int | None = None,
    item_ids: list[int] | None = None,
    db_path: Path = DB_PATH,
    captures_dir: Path = CAPTURES_DIR,
) -> dict[str, Any]:
    """Merge duplicate stackables or resolve exact-duplicate equipment groups safely.

    Actions:
    - "merge_stacks": combine separate rows of identical stackable items (Runes/Gems/Materials)
      sharing (name, character, tab, mode, ladder, status) into a single row summing `quantity`.
    - "dedupe_exact": remove redundant exact-duplicate equipment scans (keeping the best copy:
      listed > scanned, priced > unpriced, highest confidence, newest ID).
    - "stack_group": merge a group of identical items into a single row summing their `quantity`.
    """
    init_db(db_path)
    act = (action or "dedupe_exact").strip().lower()
    now = _now_iso()
    removed_ids: list[int] = []
    removed_imgs: list[str] = []
    merged_groups = 0

    def _pick_best(rows: list[sqlite3.Row]) -> sqlite3.Row:
        return sorted(
            rows,
            key=lambda r: (
                0 if r["status"] == "listed" else 1,
                0 if (r["asking_price"] or "").strip() else 1,
                -float(r["confidence"] or 0.0),
                -int(r["id"]),
            ),
        )[0]

    with _connect(db_path) as conn:
        if act == "merge_stacks":
            all_rows = conn.execute(
                "SELECT * FROM items WHERE status IN ('scanned', 'listed') ORDER BY id ASC"
            ).fetchall()
            stack_groups: dict[tuple[str, str, str, str, str, str], list[sqlite3.Row]] = {}
            for r in all_rows:
                if is_stackable_item(r["name"] or "", r["base_type"] or "", r["rarity"] or ""):
                    key = (
                        (r["name"] or "").strip().lower(),
                        r["character_name"] or "",
                        r["stash_tab"] or "",
                        normalize_game_version(r["game_version"]),
                        r["mode"] or "Softcore",
                        r["ladder"] or "Ladder",
                        r["status"] or "scanned",
                    )
                    stack_groups.setdefault(key, []).append(r)
            for grp in stack_groups.values():
                if len(grp) < 2:
                    continue
                keeper = _pick_best(grp)
                total_qty = sum(max(1, int(r["quantity"] or 1)) for r in grp)
                conn.execute(
                    "UPDATE items SET quantity = ?, updated_at = ? WHERE id = ?",
                    (min(9999, total_qty), now, keeper["id"]),
                )
                for r in grp:
                    if r["id"] != keeper["id"]:
                        removed_ids.append(int(r["id"]))
                        if r["image_filename"] and r["image_filename"] != keeper["image_filename"]:
                            removed_imgs.append(r["image_filename"])
                        conn.execute("DELETE FROM items WHERE id = ?", (r["id"],))
                merged_groups += 1

        elif act in {"dedupe_exact", "stack_group"}:
            if keep_id is not None:
                keeper = conn.execute("SELECT * FROM items WHERE id = ?", (keep_id,)).fetchone()
                if not keeper:
                    raise ValueError(f"Item #{keep_id} not found")
                target_ids = [int(i) for i in (item_ids or []) if int(i) != int(keep_id)]
                if not target_ids:
                    dup_map, _, _ = _compute_duplicate_map(conn)
                    target_ids = dup_map.get(int(keep_id), [])
                if target_ids:
                    placeholders = ",".join("?" for _ in target_ids)
                    others = conn.execute(
                        f"SELECT * FROM items WHERE id IN ({placeholders})", target_ids
                    ).fetchall()
                    if others:
                        if act == "stack_group":
                            total_qty = max(1, int(keeper["quantity"] or 1)) + sum(
                                max(1, int(r["quantity"] or 1)) for r in others
                            )
                            conn.execute(
                                "UPDATE items SET quantity = ?, updated_at = ? WHERE id = ?",
                                (min(9999, total_qty), now, keeper["id"]),
                            )
                        for r in others:
                            removed_ids.append(int(r["id"]))
                            if r["image_filename"] and r["image_filename"] != keeper["image_filename"]:
                                removed_imgs.append(r["image_filename"])
                            conn.execute("DELETE FROM items WHERE id = ?", (r["id"],))
                        merged_groups = 1
            else:
                all_active = conn.execute(
                    "SELECT * FROM items WHERE status IN ('scanned', 'listed') ORDER BY id DESC"
                ).fetchall()
                fp_groups: dict[tuple[Any, ...], list[sqlite3.Row]] = {}
                for r in all_active:
                    fp = _duplicate_fingerprint(r)
                    if fp is not None:
                        fp_groups.setdefault(fp, []).append(r)
                for grp in fp_groups.values():
                    if len(grp) < 2:
                        continue
                    keeper = _pick_best(grp)
                    if act == "stack_group":
                        total_qty = sum(max(1, int(r["quantity"] or 1)) for r in grp)
                        conn.execute(
                            "UPDATE items SET quantity = ?, updated_at = ? WHERE id = ?",
                            (min(9999, total_qty), now, keeper["id"]),
                        )
                    for r in grp:
                        if r["id"] != keeper["id"]:
                            removed_ids.append(int(r["id"]))
                            if r["image_filename"] and r["image_filename"] != keeper["image_filename"]:
                                removed_imgs.append(r["image_filename"])
                            conn.execute("DELETE FROM items WHERE id = ?", (r["id"],))
                    merged_groups += 1
        else:
            raise ValueError(f"Unsupported duplicate action: {action}")

    _unlink_unreferenced_captures(removed_imgs, db_path=db_path, captures_dir=captures_dir)

    return {
        "action": act,
        "merged_groups": merged_groups,
        "removed_count": len(removed_ids),
        "removed_ids": removed_ids,
    }


def _unlink_unreferenced_captures(
    img_names: list[str],
    db_path: Path = DB_PATH,
    captures_dir: Path = CAPTURES_DIR,
) -> int:
    """Safely unlink capture files only when no remaining DB row references them."""
    unique_names = {Path(nm).name for nm in img_names if nm}
    if not unique_names:
        return 0
    with _connect(db_path) as conn:
        still_used = {
            Path(r["image_filename"]).name
            for r in conn.execute(
                "SELECT DISTINCT image_filename FROM items WHERE image_filename != ''"
            ).fetchall()
            if r["image_filename"]
        }
    removed = 0
    resolved_dir = captures_dir.resolve()
    for name in unique_names:
        if name in still_used:
            continue
        img_path = (captures_dir / name).resolve()
        try:
            if img_path.parent == resolved_dir and img_path.is_file():
                img_path.unlink()
                removed += 1
        except OSError:
            pass
    return removed


def cleanup_orphan_captures(
    db_path: Path = DB_PATH,
    captures_dir: Path = CAPTURES_DIR,
    min_age_seconds: float = 60.0,
    purge_statuses: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Remove unreferenced image files from `data/captures` (and optionally prune images of sold/archived rows).

    Skips files modified within `min_age_seconds` so an in-flight scan is never raced.
    """
    init_db(db_path)
    if not captures_dir.exists():
        return {"removed_count": 0, "freed_bytes": 0, "purged_item_images": 0}

    purged_item_images = 0
    if purge_statuses:
        clean_statuses = [s.strip().lower() for s in purge_statuses if s.strip()]
        if clean_statuses:
            placeholders = ",".join("?" for _ in clean_statuses)
            now_iso = _now_iso()
            with _connect(db_path) as conn:
                cur = conn.execute(
                    f"UPDATE items SET image_filename = '', updated_at = ? "
                    f"WHERE LOWER(status) IN ({placeholders}) AND image_filename != ''",
                    [now_iso, *clean_statuses],
                )
                purged_item_images = int(cur.rowcount)

    with _connect(db_path) as conn:
        referenced = {
            Path(r["image_filename"]).name
            for r in conn.execute(
                "SELECT DISTINCT image_filename FROM items WHERE image_filename != ''"
            ).fetchall()
            if r["image_filename"]
        }

    removed_count = 0
    freed_bytes = 0
    now_ts = datetime.now(timezone.utc).timestamp()
    resolved_dir = captures_dir.resolve()
    image_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}

    for entry in list(captures_dir.iterdir()):
        if not entry.is_file() or entry.suffix.lower() not in image_exts:
            continue
        if entry.name in referenced:
            continue
        try:
            st = entry.stat()
            if min_age_seconds > 0 and (now_ts - st.st_mtime) < min_age_seconds:
                continue
            resolved = entry.resolve()
            if resolved.parent == resolved_dir:
                size = int(st.st_size)
                resolved.unlink()
                removed_count += 1
                freed_bytes += size
        except OSError:
            pass

    return {
        "removed_count": removed_count,
        "freed_bytes": freed_bytes,
        "purged_item_images": purged_item_images,
    }


def get_storage_stats(
    db_path: Path = DB_PATH,
    captures_dir: Path = CAPTURES_DIR,
) -> dict[str, Any]:
    """Return local database, tooltip captures, orphan files, and auto-backup storage metrics."""
    init_db(db_path)
    image_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
    db_bytes = int(db_path.stat().st_size) if db_path.is_file() else 0

    with _connect(db_path) as conn:
        item_count = int(conn.execute("SELECT COUNT(*) FROM items").fetchone()[0])
        char_count = int(conn.execute("SELECT COUNT(*) FROM characters").fetchone()[0])
        sold_arch_imgs = int(
            conn.execute(
                "SELECT COUNT(*) FROM items WHERE LOWER(status) IN ('sold', 'archived') AND image_filename != ''"
            ).fetchone()[0]
        )
        referenced = {
            Path(r["image_filename"]).name
            for r in conn.execute(
                "SELECT DISTINCT image_filename FROM items WHERE image_filename != ''"
            ).fetchall()
            if r["image_filename"]
        }

    capture_count = 0
    capture_bytes = 0
    orphan_count = 0
    orphan_bytes = 0
    if captures_dir.exists():
        for entry in captures_dir.iterdir():
            if not entry.is_file() or entry.suffix.lower() not in image_exts:
                continue
            try:
                sz = int(entry.stat().st_size)
            except OSError:
                continue
            capture_count += 1
            capture_bytes += sz
            if entry.name not in referenced:
                orphan_count += 1
                orphan_bytes += sz

    backups_dir = db_path.parent / "backups"
    auto_backup_count = (
        sum(1 for p in backups_dir.glob("pre-restore-*.db") if p.is_file())
        if backups_dir.exists()
        else 0
    )

    return {
        "db_bytes": db_bytes,
        "item_count": item_count,
        "character_count": char_count,
        "sold_archived_with_images": sold_arch_imgs,
        "capture_count": capture_count,
        "capture_bytes": capture_bytes,
        "orphan_count": orphan_count,
        "orphan_bytes": orphan_bytes,
        "auto_backup_count": auto_backup_count,
    }


def _sqlite_snapshot_to_file(src_db: Path, dst_db: Path) -> None:
    """Create a transactionally consistent SQLite copy using SQLite's online backup API."""
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(src_db))
    dst = sqlite3.connect(str(dst_db))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def create_backup_bytes(
    include_captures: bool = True,
    app_version: str = "",
    db_path: Path = DB_PATH,
    captures_dir: Path = CAPTURES_DIR,
) -> tuple[bytes, str, str]:
    """Build a downloadable full backup (.zip with DB + captures) or DB-only (.db) snapshot."""
    init_db(db_path)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")

    with tempfile.TemporaryDirectory(prefix="d2r_backup_") as tmp:
        tmp_db = Path(tmp) / "inventory.db"
        _sqlite_snapshot_to_file(db_path, tmp_db)

        if not include_captures:
            return (
                tmp_db.read_bytes(),
                f"d2r-trade-helper-db-{stamp}.db",
                "application/x-sqlite3",
            )

        conn = _connect(tmp_db)
        try:
            item_count = int(conn.execute("SELECT COUNT(*) FROM items").fetchone()[0])
            char_count = int(conn.execute("SELECT COUNT(*) FROM characters").fetchone()[0])
            referenced = sorted(
                {
                    Path(r["image_filename"]).name
                    for r in conn.execute(
                        "SELECT DISTINCT image_filename FROM items WHERE image_filename != ''"
                    ).fetchall()
                    if r["image_filename"]
                }
            )
        finally:
            conn.close()

        zip_path = Path(tmp) / f"d2r-trade-helper-backup-{stamp}.zip"
        captured_files = 0
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.write(tmp_db, arcname="inventory.db")
            if captures_dir.exists():
                resolved_dir = captures_dir.resolve()
                for fname in referenced:
                    img_path = (captures_dir / fname).resolve()
                    if img_path.parent == resolved_dir and img_path.is_file():
                        zf.write(img_path, arcname=f"captures/{fname}")
                        captured_files += 1
            meta = {
                "format": "d2r-trade-helper-backup-v1",
                "app_version": app_version,
                "created_at": _now_iso(),
                "item_count": item_count,
                "character_count": char_count,
                "capture_count": captured_files,
            }
            zf.writestr("backup_meta.json", json.dumps(meta, indent=2))

        return (
            zip_path.read_bytes(),
            f"d2r-trade-helper-backup-{stamp}.zip",
            "application/zip",
        )


def _save_pre_restore_safety_snapshot(db_path: Path, keep_last: int = 5) -> str:
    """Save an automatic pre-restore safety snapshot under `data/backups/` and prune older ones."""
    if not db_path.is_file():
        return ""
    backups_dir = db_path.parent / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    safety_file = backups_dir / f"pre-restore-{stamp}.db"
    suffix = 1
    while safety_file.exists():
        safety_file = backups_dir / f"pre-restore-{stamp}-{suffix}.db"
        suffix += 1
    _sqlite_snapshot_to_file(db_path, safety_file)

    existing = sorted(
        (p for p in backups_dir.glob("pre-restore-*.db") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in existing[keep_last:]:
        try:
            old.unlink()
        except OSError:
            pass
    return safety_file.name


def restore_backup_bytes(
    raw_bytes: bytes,
    filename: str = "",
    db_path: Path = DB_PATH,
    captures_dir: Path = CAPTURES_DIR,
) -> dict[str, Any]:
    """Validate and restore a `.zip` full backup or `.db` SQLite snapshot safely.

    Always validates SQLite integrity BEFORE touching live data and saves an automatic
    pre-restore safety copy under `data/backups/`.
    """
    if not raw_bytes:
        raise ValueError("Uploaded backup file is empty.")
    if len(raw_bytes) > 250 * 1024 * 1024:
        raise ValueError("Backup file exceeds the 250 MB safety limit.")

    init_db(db_path)
    captures_dir.mkdir(parents=True, exist_ok=True)
    image_exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}

    with tempfile.TemporaryDirectory(prefix="d2r_restore_") as tmp:
        tmp_dir = Path(tmp)
        candidate_db = tmp_dir / "candidate.db"
        extracted_captures: list[Path] = []
        is_zip = raw_bytes[:4] in {b"PK\x03\x04", b"PK\x05\x06"} or filename.lower().endswith(".zip")

        if is_zip:
            zip_file = tmp_dir / "upload.zip"
            zip_file.write_bytes(raw_bytes)
            try:
                with zipfile.ZipFile(zip_file, "r") as zf:
                    db_member = None
                    cap_members: list[zipfile.ZipInfo] = []
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        norm = info.filename.replace("\\", "/").lstrip("/")
                        parts = [p for p in norm.split("/") if p]
                        if not parts or any(p == ".." for p in parts):
                            raise ValueError(f"Unsafe path in backup archive: {info.filename}")
                        base = parts[-1]
                        if base.lower() == "inventory.db" and db_member is None:
                            db_member = info
                        elif "captures" in [p.lower() for p in parts[:-1]] and Path(base).suffix.lower() in image_exts:
                            cap_members.append(info)
                    if db_member is None:
                        raise ValueError("ZIP backup does not contain an inventory.db file.")
                    candidate_db.write_bytes(zf.read(db_member))
                    cap_stage = tmp_dir / "captures"
                    cap_stage.mkdir(exist_ok=True)
                    for info in cap_members:
                        safe_name = Path(info.filename.replace("\\", "/")).name
                        if safe_name and safe_name not in {".", ".."}:
                            out_p = cap_stage / safe_name
                            out_p.write_bytes(zf.read(info))
                            extracted_captures.append(out_p)
            except zipfile.BadZipFile as exc:
                raise ValueError("Invalid or corrupted ZIP backup file.") from exc
        else:
            candidate_db.write_bytes(raw_bytes)

        # Verify SQLite header, integrity, and required schema before replacing live DB
        header = candidate_db.read_bytes()[:16]
        if header != b"SQLite format 3\x00":
            raise ValueError("File is not a valid D2R Trade Helper backup (.zip) or SQLite database (.db).")

        try:
            chk_conn = sqlite3.connect(str(candidate_db))
            try:
                integrity = chk_conn.execute("PRAGMA integrity_check").fetchone()
                if not integrity or str(integrity[0]).lower() != "ok":
                    raise ValueError("SQLite integrity check failed — backup database may be corrupted.")
                tables = {
                    r[0]
                    for r in chk_conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    ).fetchall()
                }
                if "items" not in tables or "settings" not in tables:
                    raise ValueError("Database is missing required D2R Trade Helper tables (items / settings).")
            finally:
                chk_conn.close()
        except sqlite3.DatabaseError as exc:
            raise ValueError(f"Invalid SQLite database: {exc}") from exc

        # Save pre-restore safety copy of current DB, then restore atomically via SQLite backup API
        safety_name = _save_pre_restore_safety_snapshot(db_path)
        _sqlite_snapshot_to_file(candidate_db, db_path)
        # Auto-migrate any older backup schema cleanly to the current version
        init_db(db_path)

        restored_captures = 0
        if extracted_captures:
            resolved_dir = captures_dir.resolve()
            for src_img in extracted_captures:
                dest = (captures_dir / src_img.name).resolve()
                if dest.parent == resolved_dir:
                    dest.write_bytes(src_img.read_bytes())
                    restored_captures += 1
            cleanup_orphan_captures(db_path=db_path, captures_dir=captures_dir, min_age_seconds=0.0)

        conn = _connect(db_path)
        try:
            item_count = int(conn.execute("SELECT COUNT(*) FROM items").fetchone()[0])
            char_count = int(conn.execute("SELECT COUNT(*) FROM characters").fetchone()[0])
        finally:
            conn.close()

    return {
        "restored": True,
        "backup_type": "zip" if is_zip else "db",
        "item_count": item_count,
        "character_count": char_count,
        "restored_captures": restored_captures,
        "safety_backup": safety_name,
    }


def delete_item(
    item_id: int,
    db_path: Path = DB_PATH,
    captures_dir: Path = CAPTURES_DIR,
) -> bool:
    init_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT image_filename FROM items WHERE id = ?", (item_id,)
        ).fetchone()
        if not row:
            return False
        img_name = row["image_filename"]
        conn.execute("DELETE FROM items WHERE id = ?", (item_id,))

    if img_name:
        _unlink_unreferenced_captures([img_name], db_path=db_path, captures_dir=captures_dir)
    return True


def get_summary(db_path: Path = DB_PATH) -> dict[str, Any]:
    init_db(db_path)
    cfg = get_settings(db_path)
    counts = {
        "scanned": 0,
        "listed": 0,
        "stale": 0,
        "sold": 0,
        "archived": 0,
        "total": 0,
        "total_units": 0,
        "duplicates": 0,
        "duplicate_groups": 0,
    }
    mules: list[str] = []
    characters: list[str] = []
    tabs: list[str] = []
    realm_counts: dict[str, int] = {
        "Ladder|Softcore": 0,
        "Ladder|Hardcore": 0,
        "Non-Ladder|Softcore": 0,
        "Non-Ladder|Hardcore": 0,
    }
    expansion_counts: dict[str, int] = {
        "reign of the warlock": 0,
        "lord of destruction": 0,
        "classic (base game)": 0,
    }
    with _connect(db_path) as conn:
        for row in conn.execute(
            "SELECT status, COUNT(*) as cnt, COALESCE(SUM(quantity), COUNT(*)) as units FROM items GROUP BY status"
        ):
            st = row["status"]
            if st in counts:
                counts[st] = row["cnt"]
            counts["total"] += row["cnt"]
            counts["total_units"] += int(row["units"] or row["cnt"])
        _, extra_dups, dup_groups = _compute_duplicate_map(conn)
        counts["duplicates"] = extra_dups
        counts["duplicate_groups"] = dup_groups
        for row in conn.execute(
            "SELECT game_version, ladder, mode, COUNT(*) as cnt FROM items GROUP BY game_version, ladder, mode"
        ):
            gv = normalize_game_version(row["game_version"])
            lad = row["ladder"] or "Ladder"
            mod = row["mode"] or "Softcore"
            cnt = int(row["cnt"])
            rk = f"{lad}|{mod}"
            realm_counts[rk] = realm_counts.get(rk, 0) + cnt
            expansion_counts[gv] = expansion_counts.get(gv, 0) + cnt
        for row in conn.execute(
            "SELECT listed_at, updated_at FROM items WHERE status = 'listed'"
        ):
            _, is_stale = _compute_listing_age(
                status="listed",
                listed_at=row["listed_at"] or "",
                updated_at=row["updated_at"] or "",
                settings=cfg,
            )
            if is_stale:
                counts["stale"] += 1
        for row in conn.execute(
            "SELECT DISTINCT mule_location FROM items WHERE mule_location != '' ORDER BY mule_location"
        ):
            mules.append(row["mule_location"])
        for row in conn.execute(
            "SELECT DISTINCT character_name FROM items WHERE character_name != '' ORDER BY character_name COLLATE NOCASE"
        ):
            characters.append(row["character_name"])
        for row in conn.execute(
            "SELECT DISTINCT stash_tab FROM items WHERE stash_tab != '' ORDER BY stash_tab COLLATE NOCASE"
        ):
            tabs.append(row["stash_tab"])
    return {
        "counts": counts,
        "realm_counts": realm_counts,
        "expansion_counts": expansion_counts,
        "mules": mules,
        "characters": characters,
        "tabs": tabs,
    }
