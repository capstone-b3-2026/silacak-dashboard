"""Peringatan baterai lemah pendaki (LOW_BATTERY, amber) dari field battery_pct CSV_DATA.

Dipicu dari NOTIFY `position_updates` (main.py), sama seperti sos_watch dan off_trail_watch. Histeresis: alarm dibuat di bawah
LOW_PCT dan baru selesai (RESOLVED) otomatis setelah mencapai CLEAR_PCT, supaya tidak berkedip saat pembacaan naik turun di
sekitar ambang. Paket tanpa nilai baterai tidak mengubah apa pun. Bukan SOS: tidak merah dan tidak perlu ditandai ditangani.
"""
from __future__ import annotations

import asyncio
import json
import logging

from app.core import database
from app.repositories import alert_repo
from app.services.notifier import notifier

log = logging.getLogger("silacak.baterai")

LOW_PCT = 20.0    # sama dengan batas merah indikator baterai di dashboard
CLEAR_PCT = 25.0
_lock = asyncio.Lock()  # dua paket beruntun tidak boleh membuat dua alarm


async def handle_position(data: dict) -> None:
    code, session_id, pct = data.get("hiker_code"), data.get("session_id"), data.get("battery_pct")
    if database.pool is None or not code or session_id is None or pct is None:
        return
    if LOW_PCT <= pct < CLEAR_PCT:
        return
    async with _lock, database.pool.acquire() as conn:
        if pct >= CLEAR_PCT:
            done = await alert_repo.resolve_active(conn, session_id, "LOW_BATTERY")
            if done:
                await notifier.broadcast(json.dumps(
                    {"type": "alert_resolved", "data": {"id": done["id"], "session_id": session_id, "alert_type": "LOW_BATTERY"}}))
            return
        if await alert_repo.get_active_alert(conn, session_id, "LOW_BATTERY"):
            return
        hiker_id = await conn.fetchval("SELECT id FROM hikers WHERE hiker_code = $1", code)
        if hiker_id is None:
            return
        alert = await alert_repo.create_alert(conn, hiker_id, session_id, "LOW_BATTERY", meta={"battery_pct": pct})
        await notifier.broadcast(json.dumps({"type": "alert", "data": alert}, default=str))
        log.warning("Baterai %s tinggal %.0f%% (sesi %s)", code, pct, session_id)
