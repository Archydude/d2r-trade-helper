"""FastAPI local server and REST API for D2R Trade Helper."""

from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pyperclip
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

from . import __version__, capture, db, locales, ocr_engine, updater
from .config import CAPTURES_DIR, DB_PATH, PROJECT_ROOT, STATIC_DIR, ensure_data_dirs
from .parser import EDITABLE_STAT_CATALOG, get_item_editable_stat_ranges, slugify_traderie_name


class ItemUpdateRequest(BaseModel):
    name: str | None = None
    base_type: str | None = None
    rarity: str | None = None
    ethereal: bool | None = None
    sockets: int | None = None
    quantity: int | None = None
    variant: str | None = None
    stats: dict[str, Any] | None = None
    summary_note: str | None = None
    traderie_search_term: str | None = None
    traderie_url: str | None = None
    listing_url: str | None = None
    asking_price: str | None = None
    sold_price: str | None = None
    status: str | None = None
    listed_at: str | None = None
    character_name: str | None = None
    stash_tab: str | None = None
    mule_location: str | None = None
    platform: str | None = None
    game_version: str | None = None
    mode: str | None = None
    ladder: str | None = None
    notes: str | None = None


class FolderScanRequest(BaseModel):
    folder_path: str
    mule_location: str | None = None
    character_name: str | None = None
    stash_tab: str | None = None
    skip_existing: bool = True


class CharacterCreateRequest(BaseModel):
    name: str
    char_class: str = ""
    role: str = "Mule"
    game_version: str = "reign of the warlock"
    mode: str = "Softcore"
    ladder: str = "Ladder"


class CharacterUpdateRequest(BaseModel):
    name: str | None = None
    char_class: str | None = None
    role: str | None = None
    game_version: str | None = None
    mode: str | None = None
    ladder: str | None = None
    sync_items: bool = True


class EndSeasonRequest(BaseModel):
    mode: str = "all"  # "all" | "Softcore" | "Hardcore"
    game_version: str = "all"  # "all" | "reign of the warlock" | "lord of destruction" | "classic (base game)"
    include_shared_stash: bool = True


class BatchAssignRequest(BaseModel):
    item_ids: list[int]
    character_name: str | None = None
    stash_tab: str | None = None
    game_version: str | None = None
    mode: str | None = None
    ladder: str | None = None


class TransferItemsRequest(BaseModel):
    from_character: str
    to_character: str
    from_tab: str = "all"
    to_tab: str = "keep"
    filter_mode: str | None = None
    filter_ladder: str | None = None
    filter_game_version: str | None = None


class SettingsUpdateRequest(BaseModel):
    settings: dict[str, str]


class DownloadOcrModelRequest(BaseModel):
    locale: str


def _load_ui_i18n() -> dict[str, Any]:
    i18n_path = Path(__file__).resolve().parent / "data" / "ui_i18n.json"
    if not i18n_path.is_file():
        return {"locales": [{"code": "en", "label": "English", "rtl": False}], "strings": {"en": {}}}
    try:
        return json.loads(i18n_path.read_text(encoding="utf-8"))
    except Exception:
        return {"locales": [{"code": "en", "label": "English", "rtl": False}], "strings": {"en": {}}}


class BatchOpenRequest(BaseModel):
    item_ids: list[int]
    target: str = "create"  # "create" | "product"
    mode: str = "exact"     # "exact" | "percent" | "fixed" (for target == "product")


class BatchStatusRequest(BaseModel):
    item_ids: list[int]
    status: str


class BatchDeleteRequest(BaseModel):
    item_ids: list[int]


class ResolveDuplicatesRequest(BaseModel):
    action: str = "dedupe_exact"  # "merge_stacks" | "dedupe_exact" | "stack_group"
    keep_id: int | None = None
    item_ids: list[int] | None = None


MAX_BATCH_TABS = 15
RESTART_EXIT_CODE = 75


def create_app(
    db_path: Path = DB_PATH,
    captures_dir: Path = CAPTURES_DIR,
    on_shutdown: Callable[[], None] | None = None,
) -> FastAPI:
    ensure_data_dirs()
    captures_dir.mkdir(parents=True, exist_ok=True)
    db.init_db(db_path)
    # Automatically sweep orphaned PNGs left over from interrupted scans so data/captures stays lean
    db.cleanup_orphan_captures(db_path=db_path, captures_dir=captures_dir, min_age_seconds=60.0)

    app = FastAPI(title="D2R Trade Helper", version=__version__)

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/captures/{filename}")
    def get_capture(filename: str) -> FileResponse:
        safe = (captures_dir / Path(filename).name).resolve()
        if safe.parent != captures_dir.resolve() or not safe.exists():
            raise HTTPException(status_code=404, detail="Image not found")
        return FileResponse(safe)

    @app.get("/api/characters")
    def api_list_characters() -> dict[str, Any]:
        shared_counts = db.get_shared_stash_counts(db_path=db_path)
        return {
            "characters": db.list_characters(db_path=db_path),
            "shared_stash_count": shared_counts["all"],
            "shared_stash_counts": shared_counts,
        }

    @app.post("/api/characters")
    def api_create_character(body: CharacterCreateRequest) -> dict[str, Any]:
        try:
            return db.create_character(
                name=body.name,
                char_class=body.char_class,
                role=body.role,
                game_version=body.game_version,
                mode=body.mode,
                ladder=body.ladder,
                db_path=db_path,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/characters/end-season")
    def api_end_ladder_season(body: EndSeasonRequest) -> dict[str, Any]:
        return db.end_ladder_season(
            mode=body.mode,
            game_version=body.game_version,
            include_shared_stash=body.include_shared_stash,
            db_path=db_path,
        )

    @app.patch("/api/characters/{char_id}")
    def api_update_character(char_id: int, body: CharacterUpdateRequest) -> dict[str, Any]:
        payload = {
            k: v
            for k, v in body.model_dump().items()
            if k != "sync_items" and v is not None
        }
        try:
            res = db.update_character(
                char_id,
                payload,
                sync_items=body.sync_items,
                db_path=db_path,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not res:
            raise HTTPException(status_code=404, detail="Character not found")
        return res

    @app.post("/api/characters/{char_id}/to-non-ladder")
    def api_migrate_character_to_non_ladder(char_id: int) -> dict[str, Any]:
        res = db.migrate_character_to_non_ladder(char_id, db_path=db_path)
        if not res:
            raise HTTPException(status_code=404, detail="Character not found")
        return res

    @app.delete("/api/characters/{char_id}")
    def api_delete_character(
        char_id: int,
        item_action: str = Query(default="keep"),
        target_character: str | None = Query(default=None),
        target_tab: str | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            res = db.delete_character(
                char_id,
                item_action=item_action,
                target_character=target_character,
                target_tab=target_tab,
                db_path=db_path,
                captures_dir=captures_dir,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not res:
            raise HTTPException(status_code=404, detail="Character not found")
        return res

    @app.get("/api/items")
    def api_list_items(
        status: str | None = Query(default=None),
        rarity: str | None = Query(default=None),
        mule: str | None = Query(default=None),
        character: str | None = Query(default=None),
        tab: str | None = Query(default=None),
        mode: str | None = Query(default=None),
        ladder: str | None = Query(default=None),
        game_version: str | None = Query(default=None),
        q: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return {
            "items": db.list_items(
                status=status,
                rarity=rarity,
                mule=mule,
                character=character,
                tab=tab,
                mode=mode,
                ladder=ladder,
                game_version=game_version,
                q=q,
                db_path=db_path,
            ),
            "summary": db.get_summary(db_path=db_path),
        }

    @app.patch("/api/items/{item_id}")
    def api_update_item(item_id: int, body: ItemUpdateRequest) -> dict[str, Any]:
        payload = {k: v for k, v in body.model_dump().items() if v is not None}
        updated = db.update_item(item_id, payload, db_path=db_path)
        if not updated:
            raise HTTPException(status_code=404, detail="Item not found")
        return updated

    @app.delete("/api/items/{item_id}")
    def api_delete_item(item_id: int) -> dict[str, bool]:
        ok = db.delete_item(item_id, db_path=db_path, captures_dir=captures_dir)
        if not ok:
            raise HTTPException(status_code=404, detail="Item not found")
        return {"deleted": True}

    @app.post("/api/scan/upload")
    async def api_scan_upload(
        file: UploadFile = File(...),
        mule_location: str | None = Form(default=None),
        character_name: str | None = Form(default=None),
        stash_tab: str | None = Form(default=None),
        auto_crop: bool = Form(default=True),
    ) -> dict[str, Any]:
        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="Empty upload")
        try:
            img = Image.open(io.BytesIO(raw))
            img.load()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid image: {exc}") from exc

        return capture.scan_pil_image(
            img,
            auto_crop=auto_crop,
            mule_override=mule_location if mule_location else None,
            character_override=character_name if character_name else None,
            tab_override=stash_tab if stash_tab else None,
            trigger_side_effects=False,
            db_path=db_path,
            captures_dir=captures_dir,
        )

    @app.post("/api/scan/clipboard")
    def api_scan_clipboard(
        mule_location: str | None = Query(default=None),
        character_name: str | None = Query(default=None),
        stash_tab: str | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            return capture.capture_from_clipboard(
                mule_override=mule_location,
                character_override=character_name,
                tab_override=stash_tab,
                trigger_side_effects=False,
                db_path=db_path,
                captures_dir=captures_dir,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/scan/folder")
    def api_scan_folder(body: FolderScanRequest) -> dict[str, Any]:
        try:
            return capture.scan_folder(
                folder_path=body.folder_path,
                mule_override=body.mule_location,
                character_override=body.character_name,
                tab_override=body.stash_tab,
                skip_existing=body.skip_existing,
                db_path=db_path,
                captures_dir=captures_dir,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/settings")
    def api_get_settings() -> dict[str, Any]:
        cfg = db.get_settings(db_path=db_path)
        return {"settings": cfg, "version": __version__, "stat_catalog": EDITABLE_STAT_CATALOG}

    @app.get("/api/stats/for-item")
    def api_stats_for_item(
        name: str = Query(default=""),
        rarity: str = Query(default=""),
        base_type: str = Query(default=""),
    ) -> dict[str, Any]:
        slug = slugify_traderie_name(name)
        return {
            "slug": slug,
            "item_stat_ranges": get_item_editable_stat_ranges(slug, rarity, base_type=base_type),
        }

    @app.put("/api/settings")
    def api_update_settings(body: SettingsUpdateRequest) -> dict[str, Any]:
        cfg = db.update_settings(body.settings, db_path=db_path)
        return {"settings": cfg}

    @app.get("/api/languages")
    def api_get_languages() -> dict[str, Any]:
        cfg = db.get_settings(db_path=db_path)
        ui_data = _load_ui_i18n()
        return {
            "game_language": locales.normalize_game_locale(cfg.get("game_language", "enUS")),
            "ui_language": cfg.get("ui_language", "en") or "en",
            "game_locales": locales.list_game_locales_with_status(),
            "ui_locales": ui_data.get("locales", []),
            "ui_strings": ui_data.get("strings", {}),
        }

    @app.post("/api/languages/download-model")
    def api_download_ocr_model(body: DownloadOcrModelRequest) -> dict[str, Any]:
        loc = locales.normalize_game_locale(body.locale)
        try:
            model_path = locales.ensure_ocr_model(loc)
            if model_path is not None:
                ocr_engine.get_ocr_engine(loc)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "locale": loc,
            "model_ready": True,
            "filename": model_path.name if model_path is not None else "",
            "game_locales": locales.list_game_locales_with_status(),
            "message": (
                f"OCR model verified (SHA-256) and ready for {loc}."
                if model_path is not None
                else f"{loc} uses the built-in OCR engine (no download needed)."
            ),
        }

    @app.get("/api/update/check")
    def api_check_update(force: bool = Query(default=False)) -> dict[str, Any]:
        return updater.check_for_updates(force=force)

    @app.get("/api/release-notes")
    def api_release_notes() -> dict[str, Any]:
        notes_path = Path(__file__).resolve().parent / "data" / "release_notes.json"
        releases: list[dict[str, Any]] = []
        if notes_path.is_file():
            try:
                raw = json.loads(notes_path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    releases = raw
            except Exception:
                releases = []
        return {
            "current_version": __version__,
            "releases": releases,
        }

    @app.post("/api/update/apply")
    def api_apply_update() -> dict[str, Any]:
        try:
            return updater.apply_update()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/system/restart")
    def api_restart_server() -> dict[str, Any]:
        """Gracefully restart the local D2R Trade Helper server into the newly updated code."""
        def _do_restart() -> None:
            time.sleep(0.4)
            if os.environ.get("D2R_SUPERVISED_WORKER") == "1":
                os._exit(RESTART_EXIT_CODE)
            # Standalone fallback when not launched under the cli.py supervisor
            launcher_code = (
                "import subprocess, sys, time; "
                "time.sleep(1.1); "
                "flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | "
                "getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0); "
                "subprocess.Popen([sys.executable, '-m', 'd2r_trade_helper.cli', '--no-browser'], "
                f"cwd={str(PROJECT_ROOT)!r}, creationflags=flags, "
                "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)"
            )
            flags = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
            subprocess.Popen(
                [sys.executable, "-c", launcher_code],
                cwd=str(PROJECT_ROOT),
                creationflags=flags,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
            os._exit(0)

        threading.Thread(target=_do_restart, daemon=True).start()
        return {"restarting": True, "message": "Restarting D2R Trade Helper server..."}

    @app.post("/api/system/shutdown")
    def api_shutdown_server() -> dict[str, Any]:
        """Gracefully shut down the local D2R Trade Helper server, hotkeys, and parent supervisor."""
        def _do_shutdown() -> None:
            time.sleep(0.35)
            if on_shutdown is not None:
                try:
                    on_shutdown()
                except Exception:
                    pass
                # Guarantee exit code 0 if keep-alive browser sockets hold uvicorn open
                if os.environ.get("D2R_SUPERVISED_WORKER") == "1":
                    time.sleep(1.5)
                    os._exit(0)
                return
            os._exit(0)

        threading.Thread(target=_do_shutdown, daemon=True).start()
        return {
            "shutting_down": True,
            "message": "Shutting down D2R Trade Helper server...",
        }

    def _resolve_product_url(item: dict[str, Any], mode: str) -> str:
        if item.get("listing_url"):
            return str(item["listing_url"])
        m = (mode or "exact").strip().lower()
        if m == "percent" and item.get("traderie_url_percent"):
            return str(item["traderie_url_percent"])
        if m == "fixed" and item.get("traderie_url_fixed"):
            return str(item["traderie_url_fixed"])
        return str(
            item.get("traderie_url_exact")
            or item.get("traderie_url")
            or item.get("traderie_search_url")
            or "https://traderie.com/diablo2resurrected/products"
        )

    @app.post("/api/items/{item_id}/open-traderie")
    def api_open_traderie(
        item_id: int,
        target: str = Query(default="product"),
        mode: str = Query(default="exact"),
    ) -> dict[str, str]:
        item = db.get_item(item_id, db_path=db_path)
        if not item:
            raise HTTPException(status_code=404, detail="Item not found")
        if target == "create":
            url = item.get("traderie_create_url") or "https://traderie.com/diablo2resurrected/listings/create"
            if item.get("summary_note"):
                try:
                    pyperclip.copy(item["summary_note"])
                except Exception:
                    pass
        elif target == "search":
            url = item.get("traderie_search_url") or "https://traderie.com/diablo2resurrected/products"
        else:
            url = _resolve_product_url(item, mode)
        try:
            webbrowser.open(url)
        except Exception:
            pass
        return {"url": url}

    @app.post("/api/items/batch-open")
    def api_batch_open(body: BatchOpenRequest) -> dict[str, Any]:
        ids = body.item_ids[:MAX_BATCH_TABS]
        if not ids:
            raise HTTPException(status_code=400, detail="No items selected")
        opened_urls: list[str] = []
        for idx, item_id in enumerate(ids):
            item = db.get_item(item_id, db_path=db_path)
            if not item:
                continue
            if body.target == "create":
                url = item.get("traderie_create_url") or "https://traderie.com/diablo2resurrected/listings/create"
            else:
                url = _resolve_product_url(item, body.mode)
            try:
                webbrowser.open_new_tab(url)
            except Exception:
                pass
            opened_urls.append(url)
            if idx < len(ids) - 1:
                time.sleep(0.25)
        return {
            "opened_count": len(opened_urls),
            "truncated": len(body.item_ids) > MAX_BATCH_TABS,
            "urls": opened_urls,
        }

    @app.post("/api/items/batch-status")
    def api_batch_status(body: BatchStatusRequest) -> dict[str, int]:
        updated = 0
        for item_id in body.item_ids:
            if db.update_item(item_id, {"status": body.status}, db_path=db_path):
                updated += 1
        return {"updated_count": updated}

    @app.post("/api/items/batch-assign")
    def api_batch_assign(body: BatchAssignRequest) -> dict[str, int]:
        payload: dict[str, str] = {}
        if body.character_name is not None:
            payload["character_name"] = body.character_name
        if body.stash_tab is not None:
            payload["stash_tab"] = body.stash_tab
        if body.game_version is not None:
            payload["game_version"] = body.game_version
        if body.mode is not None:
            payload["mode"] = body.mode
        if body.ladder is not None:
            payload["ladder"] = body.ladder
        updated = 0
        for item_id in body.item_ids:
            if payload and db.update_item(item_id, payload, db_path=db_path):
                updated += 1
        return {"updated_count": updated}

    @app.post("/api/items/transfer")
    def api_transfer_items(body: TransferItemsRequest) -> dict[str, Any]:
        try:
            return db.transfer_items(
                from_character=body.from_character,
                to_character=body.to_character,
                from_tab=body.from_tab,
                to_tab=body.to_tab,
                filter_mode=body.filter_mode,
                filter_ladder=body.filter_ladder,
                filter_game_version=body.filter_game_version,
                db_path=db_path,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/items/batch-delete")
    def api_batch_delete(body: BatchDeleteRequest) -> dict[str, int]:
        deleted = 0
        for item_id in body.item_ids:
            if db.delete_item(item_id, db_path=db_path, captures_dir=captures_dir):
                deleted += 1
        return {"deleted_count": deleted}

    @app.post("/api/items/duplicates/resolve")
    def api_resolve_duplicates(body: ResolveDuplicatesRequest) -> dict[str, Any]:
        try:
            return db.resolve_duplicates(
                action=body.action,
                keep_id=body.keep_id,
                item_ids=body.item_ids,
                db_path=db_path,
                captures_dir=captures_dir,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/maintenance/cleanup-captures")
    def api_cleanup_captures(purge_sold_archived: bool = Query(default=False)) -> dict[str, Any]:
        statuses = ("sold", "archived") if purge_sold_archived else None
        return db.cleanup_orphan_captures(
            db_path=db_path,
            captures_dir=captures_dir,
            min_age_seconds=0.0,
            purge_statuses=statuses,
        )

    @app.get("/api/backup/info")
    def api_backup_info() -> dict[str, Any]:
        return db.get_storage_stats(db_path=db_path, captures_dir=captures_dir)

    @app.get("/api/backup/download")
    def api_backup_download(include_captures: bool = Query(default=True)) -> StreamingResponse:
        payload, filename, media_type = db.create_backup_bytes(
            include_captures=include_captures,
            app_version=__version__,
            db_path=db_path,
            captures_dir=captures_dir,
        )
        return StreamingResponse(
            io.BytesIO(payload),
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.post("/api/backup/restore")
    async def api_backup_restore(file: UploadFile = File(...)) -> dict[str, Any]:
        raw = await file.read()
        try:
            return db.restore_backup_bytes(
                raw,
                filename=file.filename or "",
                db_path=db_path,
                captures_dir=captures_dir,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/export/csv")
    def api_export_csv(status: str | None = Query(default=None)) -> StreamingResponse:
        items = db.list_items(status=status, db_path=db_path)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "ID", "Status", "Rarity", "Qty", "Name", "Base", "Ethereal", "Sockets",
                "Summary Note", "Asking Price", "Sold Price", "Mule / Tab",
                "Platform", "Expansion", "Mode", "Ladder", "Traderie Search URL", "Listing URL", "Created At",
            ]
        )
        for it in items:
            writer.writerow(
                [
                    it["id"], it["status"], it["rarity"], it.get("quantity", 1), it["name"], it["base_type"],
                    "Yes" if it["ethereal"] else "No", it["sockets"],
                    it["summary_note"], it["asking_price"], it["sold_price"],
                    it["mule_location"], it["platform"], it.get("game_version", ""), it["mode"], it["ladder"],
                    it["traderie_url"], it["listing_url"], it["created_at"],
                ]
            )
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=d2r-inventory.csv"},
        )

    @app.get("/api/export/tradelist", response_class=PlainTextResponse)
    def api_export_tradelist(status: str | None = Query(default="scanned")) -> str:
        items = db.list_items(status=status, db_path=db_path)
        cfg = db.get_settings(db_path=db_path)
        header = f"For Trade ({cfg.get('platform', 'PC')} {cfg.get('mode', 'Softcore')} {cfg.get('ladder', 'Ladder')}):"
        lines = [header]
        for it in items:
            qty = int(it.get("quantity") or 1)
            qty_prefix = f"{qty}x " if qty > 1 else ""
            price = f" — {it['asking_price']}" if it["asking_price"] else ""
            lines.append(f"- {qty_prefix}{it['summary_note']}{price}")
        return "\n".join(lines)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    return app
