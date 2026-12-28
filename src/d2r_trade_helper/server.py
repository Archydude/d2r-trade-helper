"""FastAPI local server and REST API for D2R Trade Helper."""

from __future__ import annotations

import csv
import io
import time
import webbrowser
from pathlib import Path
from typing import Any

import pyperclip
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

from . import capture, db
from .config import CAPTURES_DIR, DB_PATH, STATIC_DIR, ensure_data_dirs


class ItemUpdateRequest(BaseModel):
    name: str | None = None
    base_type: str | None = None
    rarity: str | None = None
    ethereal: bool | None = None
    sockets: int | None = None
    summary_note: str | None = None
    traderie_search_term: str | None = None
    traderie_url: str | None = None
    listing_url: str | None = None
    asking_price: str | None = None
    sold_price: str | None = None
    status: str | None = None
    mule_location: str | None = None
    platform: str | None = None
    mode: str | None = None
    ladder: str | None = None
    notes: str | None = None


class FolderScanRequest(BaseModel):
    folder_path: str
    mule_location: str | None = None
    skip_existing: bool = True


class SettingsUpdateRequest(BaseModel):
    settings: dict[str, str]


class BatchOpenRequest(BaseModel):
    item_ids: list[int]
    target: str = "create"  # "create" | "product"


class BatchStatusRequest(BaseModel):
    item_ids: list[int]
    status: str


class BatchDeleteRequest(BaseModel):
    item_ids: list[int]


MAX_BATCH_TABS = 15


def create_app(db_path: Path = DB_PATH, captures_dir: Path = CAPTURES_DIR) -> FastAPI:
    ensure_data_dirs()
    captures_dir.mkdir(parents=True, exist_ok=True)
    db.init_db(db_path)

    app = FastAPI(title="D2R Trade Helper", version="0.1.0")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/captures/{filename}")
    def get_capture(filename: str) -> FileResponse:
        safe = (captures_dir / Path(filename).name).resolve()
        if safe.parent != captures_dir.resolve() or not safe.exists():
            raise HTTPException(status_code=404, detail="Image not found")
        return FileResponse(safe)

    @app.get("/api/items")
    def api_list_items(
        status: str | None = Query(default=None),
        rarity: str | None = Query(default=None),
        mule: str | None = Query(default=None),
        q: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return {
            "items": db.list_items(status=status, rarity=rarity, mule=mule, q=q, db_path=db_path),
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
            trigger_side_effects=False,
            db_path=db_path,
            captures_dir=captures_dir,
        )

    @app.post("/api/scan/clipboard")
    def api_scan_clipboard(mule_location: str | None = Query(default=None)) -> dict[str, Any]:
        try:
            return capture.capture_from_clipboard(
                mule_override=mule_location,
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
                skip_existing=body.skip_existing,
                db_path=db_path,
                captures_dir=captures_dir,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/settings")
    def api_get_settings() -> dict[str, Any]:
        cfg = db.get_settings(db_path=db_path)
        return {
            "settings": cfg,
            "trade_chat_preview": db.format_trade_chat_message(cfg),
        }

    @app.put("/api/settings")
    def api_update_settings(body: SettingsUpdateRequest) -> dict[str, Any]:
        cfg = db.update_settings(body.settings, db_path=db_path)
        return {
            "settings": cfg,
            "trade_chat_preview": db.format_trade_chat_message(cfg),
        }

    @app.post("/api/actions/copy-trade-chat")
    def api_copy_trade_chat() -> dict[str, str]:
        msg = db.format_trade_chat_message(db.get_settings(db_path=db_path))
        try:
            pyperclip.copy(msg)
        except Exception:
            pass
        return {"message": msg}

    @app.post("/api/items/{item_id}/open-traderie")
    def api_open_traderie(
        item_id: int,
        target: str = Query(default="product"),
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
            url = (
                item.get("listing_url")
                or item.get("traderie_url")
                or item.get("traderie_search_url")
                or "https://traderie.com/diablo2resurrected/products"
            )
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
                url = (
                    item.get("listing_url")
                    or item.get("traderie_url")
                    or "https://traderie.com/diablo2resurrected/products"
                )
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

    @app.post("/api/items/batch-delete")
    def api_batch_delete(body: BatchDeleteRequest) -> dict[str, int]:
        deleted = 0
        for item_id in body.item_ids:
            if db.delete_item(item_id, db_path=db_path, captures_dir=captures_dir):
                deleted += 1
        return {"deleted_count": deleted}

    @app.get("/api/export/csv")
    def api_export_csv(status: str | None = Query(default=None)) -> StreamingResponse:
        items = db.list_items(status=status, db_path=db_path)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "ID", "Status", "Rarity", "Name", "Base", "Ethereal", "Sockets",
                "Summary Note", "Asking Price", "Sold Price", "Mule / Tab",
                "Platform", "Mode", "Ladder", "Traderie Search URL", "Listing URL", "Created At",
            ]
        )
        for it in items:
            writer.writerow(
                [
                    it["id"], it["status"], it["rarity"], it["name"], it["base_type"],
                    "Yes" if it["ethereal"] else "No", it["sockets"],
                    it["summary_note"], it["asking_price"], it["sold_price"],
                    it["mule_location"], it["platform"], it["mode"], it["ladder"],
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
        header = f"FT ({cfg.get('platform', 'PC')} {cfg.get('mode', 'SC')} {cfg.get('ladder', 'Ladder')}):"
        lines = [header]
        for it in items:
            price = f" — {it['asking_price']}" if it["asking_price"] else ""
            lines.append(f"- {it['summary_note']}{price}")
        return "\n".join(lines)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    return app
