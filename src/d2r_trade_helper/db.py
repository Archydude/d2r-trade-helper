"""SQLite storage for scanned D2R items and user settings."""

from __future__ import annotations

import json
import sqlite3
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
    slugify_traderie_name,
)
from .skins import get_variant_options_for_ui

ALLOWED_UPDATE_FIELDS = {
    "name",
    "base_type",
    "rarity",
    "ethereal",
    "sockets",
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
    "mode",
    "ladder",
    "notes",
}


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
                mode TEXT NOT NULL DEFAULT 'Softcore',
                ladder TEXT NOT NULL DEFAULT 'Ladder',
                image_filename TEXT NOT NULL DEFAULT '',
                source_file TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                variant TEXT NOT NULL DEFAULT '',
                listed_at TEXT NOT NULL DEFAULT '',
                character_name TEXT NOT NULL DEFAULT '',
                stash_tab TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS characters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                char_class TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT 'Mule',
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


def _row_to_dict(row: sqlite3.Row, settings: dict[str, str] | None = None) -> dict[str, Any]:
    d = dict(row)
    d["ethereal"] = bool(d["ethereal"])
    try:
        d["stats"] = json.loads(d.pop("stats_json", "{}"))
    except json.JSONDecodeError:
        d["stats"] = {}

    term = (d.get("traderie_search_term") or d.get("name") or "").strip()
    variant = str(d.get("variant") or "")
    slug = slugify_traderie_name(term)
    base_val = str(d.get("base_type") or "")
    item_cfg: dict[str, str] | None = None
    if settings is not None:
        item_cfg = {
            **settings,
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
    d["roll_quality"] = compute_roll_quality(
        search_term=term,
        stats=d["stats"],
        rarity=str(d.get("rarity") or ""),
        ethereal=bool(d.get("ethereal")),
        sockets=int(d.get("sockets") or 0),
        base_type=base_val,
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
            "SELECT ladder, mode, COUNT(*) as cnt FROM items "
            "WHERE character_name = 'Shared Stash' GROUP BY ladder, mode"
        ):
            rk = f"{row['ladder'] or 'Ladder'}|{row['mode'] or 'Softcore'}"
            cnt = int(row["cnt"])
            counts[rk] = counts.get(rk, 0) + cnt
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

            if sync_items and ("mode" in updates or "ladder" in updates):
                new_mode = updates.get("mode", existing["mode"])
                new_ladder = updates.get("ladder", existing["ladder"])
                cur = conn.execute(
                    "UPDATE items SET mode = ?, ladder = ?, updated_at = ? "
                    "WHERE character_name = ? AND (mode != ? OR ladder != ?)",
                    (new_mode, new_ladder, now, char_name, new_mode, new_ladder),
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

    now = _now_iso()
    with _connect(db_path) as conn:
        if target_mode:
            c_cur = conn.execute(
                "UPDATE characters SET ladder = 'Non-Ladder' WHERE ladder = 'Ladder' AND mode = ?",
                (target_mode,),
            )
            if include_shared_stash:
                i_cur = conn.execute(
                    "UPDATE items SET ladder = 'Non-Ladder', updated_at = ? "
                    "WHERE ladder = 'Ladder' AND mode = ?",
                    (now, target_mode),
                )
            else:
                i_cur = conn.execute(
                    "UPDATE items SET ladder = 'Non-Ladder', updated_at = ? "
                    "WHERE ladder = 'Ladder' AND mode = ? AND character_name != 'Shared Stash'",
                    (now, target_mode),
                )
        else:
            c_cur = conn.execute(
                "UPDATE characters SET ladder = 'Non-Ladder' WHERE ladder = 'Ladder'"
            )
            if include_shared_stash:
                i_cur = conn.execute(
                    "UPDATE items SET ladder = 'Non-Ladder', updated_at = ? WHERE ladder = 'Ladder'",
                    (now,),
                )
            else:
                i_cur = conn.execute(
                    "UPDATE items SET ladder = 'Non-Ladder', updated_at = ? "
                    "WHERE ladder = 'Ladder' AND character_name != 'Shared Stash'",
                    (now,),
                )

        # Keep active scanner settings aligned if currently scanning in a migrated Ladder realm
        s_lad = conn.execute("SELECT value FROM settings WHERE key = 'ladder'").fetchone()
        s_mod = conn.execute("SELECT value FROM settings WHERE key = 'mode'").fetchone()
        cur_lad = s_lad["value"] if s_lad else "Ladder"
        cur_mod = s_mod["value"] if s_mod else "Softcore"
        if cur_lad == "Ladder" and (target_mode is None or cur_mod == target_mode):
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('ladder', 'Non-Ladder') "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            )

    return {
        "moved_characters": int(c_cur.rowcount),
        "moved_items": int(i_cur.rowcount),
        "mode": target_mode or "all",
    }


def transfer_items(
    from_character: str,
    to_character: str,
    from_tab: str = "all",
    to_tab: str = "keep",
    filter_mode: str | None = None,
    filter_ladder: str | None = None,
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

    now = _now_iso()
    with _connect(db_path) as conn:
        dst_mode: str | None = None
        dst_ladder: str | None = None
        if dst_ch != "Shared Stash":
            ch_row = conn.execute(
                "SELECT mode, ladder FROM characters WHERE name = ?", (dst_ch,)
            ).fetchone()
            if ch_row:
                dst_mode = ch_row["mode"] or None
                dst_ladder = ch_row["ladder"] or None

        rows = conn.execute(
            f"SELECT id, stash_tab, mode, ladder FROM items WHERE {' AND '.join(clauses)}",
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
            conn.execute(
                "UPDATE items SET character_name = ?, stash_tab = ?, mule_location = ?, "
                "mode = ?, ladder = ?, updated_at = ? WHERE id = ?",
                (dst_ch, new_tab, new_loc, new_mode, new_ladder, now, r["id"]),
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
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    init_db(db_path)
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Character name is required")
    clean_role = "Main" if role.strip().lower() == "main" else "Mule"
    clean_mode = "Hardcore" if mode.strip().lower() == "hardcore" else "Softcore"
    clean_ladder = "Non-Ladder" if "non" in ladder.strip().lower() else "Ladder"
    now = _now_iso()
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO characters (name, char_class, role, mode, ladder, created_at) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET char_class = excluded.char_class, role = excluded.role, "
            "mode = excluded.mode, ladder = excluded.ladder",
            (clean_name, char_class.strip(), clean_role, clean_mode, clean_ladder, now),
        )
        row = conn.execute("SELECT * FROM characters WHERE name = ?", (clean_name,)).fetchone()
        cnt = conn.execute(
            "SELECT COUNT(*) as cnt FROM items WHERE character_name = ?", (clean_name,)
        ).fetchone()["cnt"]
    d = dict(row)
    d["item_count"] = int(cnt)
    return d


def delete_character(char_id: int, db_path: Path = DB_PATH) -> bool:
    init_db(db_path)
    with _connect(db_path) as conn:
        cur = conn.execute("DELETE FROM characters WHERE id = ?", (char_id,))
    return cur.rowcount > 0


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
    if char_name and char_name != "Shared Stash":
        with _connect(db_path) as conn:
            ch_row = conn.execute(
                "SELECT mode, ladder FROM characters WHERE name = ?", (char_name,)
            ).fetchone()
        if ch_row:
            item_mode = ch_row["mode"] or item_mode
            item_ladder = ch_row["ladder"] or item_ladder

    if cfg.get("auto_route_shared_tabs", "true").lower() == "true":
        auto_tab = classify_auto_shared_tab(parsed.name, parsed.base_type, parsed.rarity)
        if auto_tab:
            char_name = "Shared Stash"
            stash_tab = auto_tab
            mule = _compose_mule_location(char_name, stash_tab)

    item_cfg = dict(cfg)
    item_cfg["mode"] = item_mode
    item_cfg["ladder"] = item_ladder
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

    with _connect(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO items (
                created_at, updated_at, name, base_type, rarity, ethereal, sockets,
                stats_json, summary_note, raw_ocr, confidence,
                traderie_search_term, traderie_url, status,
                mule_location, character_name, stash_tab,
                platform, mode, ladder, image_filename, source_file, variant
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'scanned', ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                item_mode,
                item_ladder,
                image_filename,
                source_file,
                variant,
            ),
        )
        item_id = cur.lastrowid
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    return _row_to_dict(row, settings=cfg)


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
    q: str | None = None,
    db_path: Path = DB_PATH,
) -> list[dict[str, Any]]:
    init_db(db_path)
    clauses: list[str] = []
    params: list[Any] = []

    stale_only = status == "stale"
    if stale_only:
        clauses.append("status = 'listed'")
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
    items = [_row_to_dict(r, settings=cfg) for r in rows]
    if stale_only:
        items = [it for it in items if it["is_stale"]]
    return items


def get_item(item_id: int, db_path: Path = DB_PATH) -> dict[str, Any] | None:
    init_db(db_path)
    cfg = get_settings(db_path)
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    return _row_to_dict(row, settings=cfg) if row else None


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
    for k, v in fields.items():
        if k in ALLOWED_UPDATE_FIELDS:
            clean[k] = int(v) if k == "ethereal" else v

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
        # When moving an item onto a specific character, inherit its realm unless explicitly overridden
        if "character_name" in fields and new_ch and new_ch != "Shared Stash":
            if "mode" not in clean or "ladder" not in clean:
                with _connect(db_path) as conn:
                    ch_row = conn.execute(
                        "SELECT mode, ladder FROM characters WHERE name = ?", (new_ch,)
                    ).fetchone()
                if ch_row:
                    if "mode" not in clean and ch_row["mode"]:
                        clean["mode"] = ch_row["mode"]
                    if "ladder" not in clean and ch_row["ladder"]:
                        clean["ladder"] = ch_row["ladder"]
    elif "mule_location" in clean:
        new_ch, new_tb = _split_mule_location(str(clean["mule_location"]))
        clean["character_name"] = new_ch
        clean["stash_tab"] = new_tb

    if "traderie_search_term" in clean and "traderie_url" not in clean:
        term = str(clean["traderie_search_term"]).strip()
        clean["traderie_url"] = build_traderie_url(
            search_term=term,
            stats=existing["stats"],
            ethereal=bool(existing["ethereal"]),
            sockets=int(existing["sockets"]),
            rarity=str(existing["rarity"]),
            settings=cfg,
        )

    if not clean:
        return existing

    clean["updated_at"] = _now_iso()
    sets = ", ".join(f"{k} = ?" for k in clean)
    params = list(clean.values()) + [item_id]

    with _connect(db_path) as conn:
        conn.execute(f"UPDATE items SET {sets} WHERE id = ?", params)
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    return _row_to_dict(row, settings=cfg) if row else None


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
        img_path = (captures_dir / Path(img_name).name).resolve()
        try:
            if img_path.parent == captures_dir.resolve() and img_path.exists():
                img_path.unlink()
        except OSError:
            pass
    return True


def get_summary(db_path: Path = DB_PATH) -> dict[str, Any]:
    init_db(db_path)
    cfg = get_settings(db_path)
    counts = {"scanned": 0, "listed": 0, "stale": 0, "sold": 0, "archived": 0, "total": 0}
    mules: list[str] = []
    characters: list[str] = []
    tabs: list[str] = []
    realm_counts: dict[str, int] = {
        "Ladder|Softcore": 0,
        "Ladder|Hardcore": 0,
        "Non-Ladder|Softcore": 0,
        "Non-Ladder|Hardcore": 0,
    }
    with _connect(db_path) as conn:
        for row in conn.execute("SELECT status, COUNT(*) as cnt FROM items GROUP BY status"):
            st = row["status"]
            if st in counts:
                counts[st] = row["cnt"]
            counts["total"] += row["cnt"]
        for row in conn.execute("SELECT ladder, mode, COUNT(*) as cnt FROM items GROUP BY ladder, mode"):
            rk = f"{row['ladder'] or 'Ladder'}|{row['mode'] or 'Softcore'}"
            realm_counts[rk] = realm_counts.get(rk, 0) + int(row["cnt"])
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
        "mules": mules,
        "characters": characters,
        "tabs": tabs,
    }
