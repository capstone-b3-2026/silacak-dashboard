"""Audit log mentah serial dari Pengaturan > Diagnostik lanjutan (lihat services/raw_log_audit.py). Hanya membaca berkas."""
import asyncio
import os

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from app.core.config import settings
from app.services import raw_log_audit as rla

router = APIRouter(prefix="/raw-logs", tags=["raw-logs"])

Window = Query(600, ge=60, le=5000)


def _folder() -> str:
    return os.path.join(settings.data_dir, "raw")


def _path(name: str) -> str:
    """Hanya nama berkas harian yang diterima, jadi permintaan tidak bisa keluar dari folder raw."""
    if not rla.LOG_NAME.fullmatch(name):
        raise HTTPException(400, "Nama berkas log tidak valid.")
    path = os.path.join(_folder(), name)
    if not os.path.isfile(path):
        raise HTTPException(404, "Berkas log tidak ditemukan.")
    return path


def _download(text: str, filename: str, media: str) -> Response:
    return Response(text.encode("utf-8"), media_type=f"{media}; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("")
async def list_raw_logs():
    return await asyncio.to_thread(rla.list_logs, _folder())


@router.get("/{name}/audit")
async def audit(name: str, window: int = Window):
    return await asyncio.to_thread(rla.audit, _path(name), window)


@router.get("/{name}/audit.csv")
async def audit_csv(name: str, window: int = Window):
    path = _path(name)
    text = await asyncio.to_thread(lambda: rla.windows_csv(rla.analyze([path], window)))
    return _download(text, f"audit_{name[:-4]}_utc.csv", "text/csv")


@router.get("/{name}/audit.txt")
async def audit_txt(name: str, window: int = Window):
    path = _path(name)
    text = await asyncio.to_thread(lambda: rla.report_text(rla.audit(path, window)))
    return _download(text, f"audit_{name[:-4]}_utc.txt", "text/plain")


@router.get("/{name}/lines.csv")
async def lines_csv(name: str, types: str = Query("CSV_LINK,CSV_BOOT")):
    want = [t.strip() for t in types.split(",") if t.strip()]
    if not want or any(t not in rla.SUPPORT_TYPES for t in want):
        raise HTTPException(400, f"Jenis baris harus salah satu dari: {', '.join(rla.SUPPORT_TYPES)}.")
    text = await asyncio.to_thread(rla.support_lines, _path(name), want)
    return _download(text, f"diagnostik_{name[:-4]}_utc.csv", "text/csv")
