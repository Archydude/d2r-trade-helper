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
)

ALLOWED_UPDATE_FIELDS = {
    "name",
    "base_type",
    "rarity",
    "ethereal",
    "sockets",
    "summary_note",
    "traderie_search_term",
    "traderie_url",
    "listing_url",
    "asking_price",
    "sold_price",
    "status",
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
                notes TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (k, v),
            )


def _row_to_dict(row: sqlite3.Row, settings: dict[str, str] | None = None) -> dict[str, Any]:
    d = dict(row)
    d["ethereal"] = bool(d["ethereal"])
    try:
        d["stats"] = json.loads(d.pop("stats_json", "{}"))
    except json.JSONDecodeError:
        d["stats"] = {}

    term = (d.get("traderie_search_term") or d.get("name") or "").strip()
    if settings is not None:
        d["traderie_url"] = build_traderie_url(
            search_term=term,
            stats=d["stats"],
            ethereal=d["ethereal"],
            sockets=int(d.get("sockets") or 0),
            rarity=str(d.get("rarity") or ""),
            settings=settings,
        )
    d["traderie_search_url"] = build_traderie_search_url(term)
    d["traderie_create_url"] = build_traderie_create_url(
        search_term=term,
        stats=d["stats"],
        ethereal=d["ethereal"],
        sockets=int(d.get("sockets") or 0),
        rarity=str(d.get("rarity") or ""),
        settings=settings,
        asking_price=str(d.get("asking_price") or ""),
    )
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


def format_trade_chat_message(settings: dict[str, str] | None = None) -> str:
    cfg = settings or get_settings()
    template = cfg.get("trade_chat_template") or DEFAULT_SETTINGS["trade_chat_template"]
    try:
        return template.format(
            game_name=cfg.get("game_name", ""),
            game_pass=cfg.get("game_pass", ""),
            region=cfg.get("region", ""),
            battletag=cfg.get("battletag", ""),
            platform=cfg.get("platform", ""),
            mode=cfg.get("mode", ""),
            ladder=cfg.get("ladder", ""),
        ).strip()
    except KeyError:
        return template


def add_item(
    parsed: ParsedItem,
    confidence: float,
    image_filename: str = "",
    source_file: str = "",
    mule_override: str | None = None,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    init_db(db_path)
    cfg = get_settings(db_path)
    now = _now_iso()
    mule = mule_override if mule_override is not None else cfg.get("current_mule", "")
    traderie_url = build_traderie_url(
        search_term=parsed.traderie_search_term or parsed.name,
        stats=parsed.stats,
        ethereal=parsed.ethereal,
        sockets=parsed.sockets,
        rarity=parsed.rarity,
        settings=cfg,
    )

    with _connect(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO items (
                created_at, updated_at, name, base_type, rarity, ethereal, sockets,
                stats_json, summary_note, raw_ocr, confidence,
                traderie_search_term, traderie_url, status,
                mule_location, platform, mode, ladder, image_filename, source_file
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'scanned', ?, ?, ?, ?, ?, ?)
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
                cfg.get("platform", "PC"),
                cfg.get("mode", "Softcore"),
                cfg.get("ladder", "Ladder"),
                image_filename,
                source_file,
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
    q: str | None = None,
    db_path: Path = DB_PATH,
) -> list[dict[str, Any]]:
    init_db(db_path)
    clauses: list[str] = []
    params: list[Any] = []

    if status and status != "all":
        clauses.append("status = ?")
        params.append(status)
    if rarity and rarity != "all":
        clauses.append("rarity = ?")
        params.append(rarity)
    if mule and mule != "all":
        clauses.append("mule_location = ?")
        params.append(mule)
    if q:
        like = f"%{q.strip()}%"
        clauses.append(
            "(name LIKE ? OR base_type LIKE ? OR summary_note LIKE ? "
            "OR raw_ocr LIKE ? OR mule_location LIKE ? OR asking_price LIKE ?)"
        )
        params.extend([like] * 6)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"SELECT * FROM items {where} ORDER BY id DESC"

    cfg = get_settings(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_dict(r, settings=cfg) for r in rows]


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
    clean: dict[str, Any] = {}
    for k, v in fields.items():
        if k in ALLOWED_UPDATE_FIELDS:
            clean[k] = int(v) if k == "ethereal" else v

    if "traderie_search_term" in clean and "traderie_url" not in clean:
        existing = get_item(item_id, db_path=db_path)
        term = str(clean["traderie_search_term"]).strip()
        clean["traderie_url"] = build_traderie_url(
            search_term=term,
            stats=existing["stats"] if existing else None,
            ethereal=bool(existing["ethereal"]) if existing else False,
            sockets=int(existing["sockets"]) if existing else 0,
            rarity=str(existing["rarity"]) if existing else "",
            settings=cfg,
        )

    if not clean:
        return get_item(item_id, db_path)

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
    counts = {"scanned": 0, "listed": 0, "sold": 0, "archived": 0, "total": 0}
    mules: list[str] = []
    with _connect(db_path) as conn:
        for row in conn.execute("SELECT status, COUNT(*) as cnt FROM items GROUP BY status"):
            st = row["status"]
            if st in counts:
                counts[st] = row["cnt"]
            counts["total"] += row["cnt"]
        for row in conn.execute(
            "SELECT DISTINCT mule_location FROM items WHERE mule_location != '' ORDER BY mule_location"
        ):
            mules.append(row["mule_location"])
    return {"counts": counts, "mules": mules}
