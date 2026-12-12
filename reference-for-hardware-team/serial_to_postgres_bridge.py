#!/usr/bin/env python3
"""Bridge serial ke Postgres untuk penggunaan atau debug mandiri.

Fungsi serupa tersedia di backend/app/services/serial_ingest.py. Jangan
jalankan keduanya pada port serial yang sama.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
import time

try:
    import asyncpg
    import serial
    from serial.tools import list_ports
except ImportError:
    print(
        "Butuh pyserial & asyncpg. Jalankan: pip install pyserial asyncpg",
        file=sys.stderr,
    )
    raise SystemExit(1)


DEFAULT_DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://silacak:silacak@localhost:5432/silacak"
)

# Urutan 18 field ini mengikuti format CSV_DATA di firmware.
FIELDNAMES = [
    "sequence",
    "node_id",
    "node_name",
    "route",
    "relay_hops",
    "tracker_uptime_ms",
    "base_received_uptime_ms",
    "gps_flags",
    "gps_utc",
    "latitude",
    "longitude",
    "altitude_m",
    "speed_kph",
    "satellites",
    "hdop",
    "rssi_dbm",
    "missing_since_previous",
    "total_missing",
]


_warned_extra = False


def parse_data(parts: list[str]) -> dict[str, str] | None:
    """Sama persis dengan parse_data() di tools/serial_logger.py."""
    global _warned_extra
    if len(parts) < 19:
        return None
    if len(parts) > 21 and not _warned_extra:
        _warned_extra = True
        print(f"[PERINGATAN] CSV_DATA punya {len(parts) - 1} field (>20): field di luar baterai/SOS diabaikan. "
              "Perbarui FIELDNAMES + INSERT kalau mau dipakai.", file=sys.stderr)
    row = dict(zip(FIELDNAMES, parts[1:19]))
    row["battery_pct"] = parts[19] if len(parts) > 19 else ""  # field ke-19 (firmware baru)
    row["sos"] = parts[20] if len(parts) > 20 else ""          # field ke-20 (firmware baru)
    return row


def select_port(requested: str | None) -> str:
    if requested:
        return requested
    ports = list(list_ports.comports())
    if len(ports) == 1:
        print(f"Port otomatis: {ports[0].device} ({ports[0].description})")
        return ports[0].device
    if not ports:
        raise SystemExit("Tidak ada port serial. Sambungkan ESP32 base lewat USB.")
    choices = "\n".join(f"  {p.device}: {p.description}" for p in ports)
    raise SystemExit("Ada lebih dari satu port serial. Pilih dengan --port.\n" + choices)


async def get_or_create_hiker_id(conn: asyncpg.Connection, hiker_code: str) -> int:
    """Cari hiker dari node_id; buat record jika belum ada."""
    row = await conn.fetchrow("SELECT id FROM hikers WHERE hiker_code = $1", hiker_code)
    if row:
        return row["id"]
    row = await conn.fetchrow(
        "INSERT INTO hikers (hiker_code) VALUES ($1) RETURNING id", hiker_code
    )
    return row["id"]


def parse_recorded_at(row: dict[str, str]) -> tuple[datetime, bool]:
    """Pakai waktu GPS yang valid; selain itu gunakan waktu baris diterima."""
    gps_utc = row.get("gps_utc", "")
    if gps_utc:
        try:
            t = datetime.fromisoformat(gps_utc.replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
            if t.year >= 2024:  # GPS kadang mengirim tanggal default 2000.
                return t, True
        except ValueError:
            pass
    return datetime.now(timezone.utc), False


def to_int(value: str) -> int | None:
    return int(value) if value not in ("", "-") else None


def to_float(value: str) -> float | None:
    return float(value) if value not in ("", "-") else None


async def write_to_postgres(pool: asyncpg.Pool, row: dict[str, str]) -> None:
    node_id = int(row["node_id"])
    hiker_code = f"H{node_id:02d}"

    lat = to_float(row["latitude"])
    lon = to_float(row["longitude"])
    sats = to_int(row["satellites"])
    hdop = to_float(row["hdop"])
    flags = to_int(row["gps_flags"])
    # Tanpa fix, firmware mengirim koordinat (0,0) dan menonaktifkan LocationValid.
    if (flags is not None and not (flags & 1)) or (lat == 0.0 and lon == 0.0):
        lat = lon = None
    if lat is None or lon is None:
        lat = lon = None
    # GPS dianggap valid jika minimal 4 satelit dan HDOP maksimal 5.
    gps_valid = lat is not None and (sats is None or sats >= 4) and (hdop is None or hdop <= 5.0)
    recorded_at, time_from_gps = parse_recorded_at(row)
    sos = row.get("sos", "").strip() == "1"
    if sos:
        # Alarm dibuat backend setelah posisi masuk ke Postgres.
        print(f"[SOS] node {row['node_id']} paket #{row['sequence']}: SOS aktif (alarm dibuat backend; cek dashboard)")
    try:
        battery = int(row["battery_pct"]) if row.get("battery_pct", "") not in ("", "-") else None
    except ValueError:
        battery = None
    if battery is not None and not 0 <= battery <= 100:
        battery = None
    speed = to_float(row["speed_kph"])
    if flags is not None and not (flags & 0x10):
        speed = None
    elevation = to_float(row["altitude_m"])
    if flags is not None and not (flags & 0x08):
        elevation = None

    async with pool.acquire() as conn:
        # Perangkat relay dan base bukan pendaki.
        try:
            role = await conn.fetchval("SELECT role FROM devices WHERE node_id = $1", node_id)
        except asyncpg.UndefinedTableError:  # backend belum pernah start -> tabel devices belum ada
            role = None
        if role in ("relay", "base"):
            return
        hiker_id = await get_or_create_hiker_id(conn, hiker_code)
        await conn.execute(
            """
            INSERT INTO positions
                (hiker_id, location, elevation, hop_count, route_path,
                 sequence, rssi_dbm, satellites, hdop, missing_since_previous,
                 total_missing, recorded_at, gps_valid, gps_flags, time_from_gps, battery_pct, sos, speed_kph)
            VALUES
                ($1, CASE WHEN $2::float8 IS NULL OR $3::float8 IS NULL THEN NULL
                          ELSE point($2::float8, $3::float8) END,
                 $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18, $19)
            """,
            hiker_id,
            lon,
            lat,
            elevation,
            to_int(row["relay_hops"]),
            row["route"] or None,
            to_int(row["sequence"]),
            to_int(row["rssi_dbm"]),
            sats,
            hdop,
            to_int(row["missing_since_previous"]),
            to_int(row["total_missing"]),
            recorded_at,
            gps_valid,
            row["gps_flags"] or None,
            time_from_gps,
            None if battery is None else float(battery),
            sos,
            speed,
        )


async def handle_timing(pool: asyncpg.Pool, raw: str) -> None:
    """CSV_TIMING,<seq>,<node_id>,<nama>,<rtt_ms>,<satu_arah_ms> -> isi positions.rtt_ms (sama dengan serial_ingest.py)."""
    parts = next(csv.reader([raw]))
    if len(parts) < 6:
        return
    seq, node, rtt = int(parts[1]), int(parts[2]), int(parts[4])
    if rtt < 0:
        return
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE positions p SET rtt_ms = $3
            FROM hikers h
            WHERE h.id = p.hiker_id AND h.hiker_code = $1 AND p.sequence = $2
              AND p.rtt_ms IS NULL AND p.received_at > now() - interval '2 minutes'
            """,
            f"H{node:02d}", seq, rtt,
        )


# Format CFG ini perlu didukung firmware base.
#   CFG,<node_id>,<name>,<role>,<report_interval_s>,<tx_power_dbm>,<air_data_rate_kbps>,<version>
# CFG_ACK mengonfirmasi perintah; opsi --no-ack melewati konfirmasi ini.
DOWNLINK_POLL_SECONDS = 2.0


def build_cfg_line(p: dict) -> str:
    c = p["config"]
    name = str(p["name"]).replace(",", " ")
    return (
        f"CFG,{p['node_id']},{name},{p['role']},{c['report_interval_s']},"
        f"{c['tx_power_dbm']},{c['air_data_rate']},{p['version']}\n"
    )


async def mark_command(pool: asyncpg.Pool, cmd_id: int, status: str, error: str | None = None) -> None:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "UPDATE device_commands SET status=$2, error=$3, updated_at=now() "
            "WHERE id=$1 RETURNING device_id, payload",
            cmd_id, status, error,
        )
        if row and status == "acked":
            payload = row["payload"]
            if isinstance(payload, str):
                payload = json.loads(payload)
            await conn.execute(
                "UPDATE devices SET pushed_version = GREATEST(pushed_version, $2) WHERE id=$1",
                row["device_id"], payload.get("version", 0),
            )


async def flush_commands(pool: asyncpg.Pool, device: "serial.Serial", no_ack: bool) -> None:
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT id, payload FROM device_commands WHERE status='pending' ORDER BY id")
    for r in rows:
        payload = r["payload"]
        if isinstance(payload, str):
            payload = json.loads(payload)
        try:
            device.write(build_cfg_line(payload).encode("utf-8"))
            device.flush()
        except Exception as exc:  # noqa: BLE001
            await mark_command(pool, r["id"], "failed", f"gagal tulis serial: {exc}")
            continue
        await mark_command(pool, r["id"], "acked" if no_ack else "sent")
        print(f"[CFG] node {payload['node_id']} v{payload['version']} -> {'acked (tanpa ACK)' if no_ack else 'terkirim'}")


async def handle_ack(pool: asyncpg.Pool, raw: str) -> None:
    """Baris 'CFG_ACK,<node_id>,<version>' dari firmware -> tandai perintah terakhir yang 'sent' jadi 'acked'."""
    parts = raw.split(",")
    if len(parts) < 3:
        return
    node_id, version = int(parts[1]), int(parts[2])
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """SELECT c.id FROM device_commands c JOIN devices d ON d.id = c.device_id
               WHERE d.node_id=$1 AND c.status='sent' AND (c.payload->>'version')::int = $2
               ORDER BY c.id DESC LIMIT 1""",
            node_id, version,
        )
    if row:
        await mark_command(pool, row["id"], "acked")
        print(f"[CFG_ACK] node {node_id} v{version}")


async def main_async(args: argparse.Namespace) -> None:
    port = select_port(args.port)
    print(f"Membuka {port} @ {args.baud} baud")
    print(f"Nulis ke Postgres: {args.database_url}")

    pool = await asyncpg.create_pool(dsn=args.database_url, min_size=1, max_size=4)

    csv_writer = None
    csv_file = None
    if args.also_csv:
        output_path = Path("data") / datetime.now().strftime("lora_log_%Y%m%d_%H%M%S.csv")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        csv_file = output_path.open("a", newline="", encoding="utf-8")
        csv_writer = csv.DictWriter(csv_file, fieldnames=FIELDNAMES, extrasaction="ignore")
        if csv_file.tell() == 0:
            csv_writer.writeheader()
        print(f"Dual-write CSV ke: {output_path.resolve()}")

    print("Tekan Ctrl+C buat berhenti.\n")

    try:
        with serial.Serial(port, args.baud, timeout=1) as device:
            last_poll = 0.0
            while True:
                if time.monotonic() - last_poll >= DOWNLINK_POLL_SECONDS:
                    last_poll = time.monotonic()
                    try:
                        await flush_commands(pool, device, args.no_ack)
                    except Exception as exc:  # noqa: BLE001
                        print(f"[GAGAL downlink] {exc}", file=sys.stderr)

                raw = device.readline().decode("utf-8", errors="replace").strip()
                if raw.startswith("CFG_ACK,"):
                    try:
                        await handle_ack(pool, raw)
                    except Exception as exc:  # noqa: BLE001
                        print(f"[GAGAL ack] {exc}", file=sys.stderr)
                    continue
                if raw.startswith("CSV_TIMING,"):
                    try:
                        await handle_timing(pool, raw)
                    except Exception as exc:  # noqa: BLE001
                        print(f"[GAGAL timing] {exc}", file=sys.stderr)
                    continue
                if not raw.startswith("CSV_DATA,"):
                    continue

                row = parse_data(next(csv.reader([raw])))
                if row is None:
                    continue

                try:
                    await write_to_postgres(pool, row)
                    print(
                        f"[OK] node {row['node_id']} #{row['sequence']} "
                        f"-> {row['latitude'] or 'TANPA FIX'}, {row['longitude']} "
                        f"(RSSI {row['rssi_dbm']} dBm, {row['satellites']} sat)"
                    )
                except Exception as exc:  # noqa: BLE001 - sengaja luas, jangan sampai bridge mati gara-gara satu baris rusak
                    print(f"[GAGAL insert] {exc}", file=sys.stderr)

                if csv_writer is not None:
                    csv_writer.writerow(row)
                    csv_file.flush()
    except KeyboardInterrupt:
        print("\nBerhenti.")
    finally:
        if csv_file is not None:
            csv_file.close()
        await pool.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", help="Contoh: COM5. Otomatis kalau cuma ada satu port.")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--database-url", default=DEFAULT_DATABASE_URL)
    parser.add_argument(
        "--also-csv",
        action="store_true",
        help="Tetap simpan file CSV juga (backup lapangan), selain nulis ke Postgres.",
    )
    parser.add_argument(
        "--no-ack",
        action="store_true",
        help="Firmware belum membalas CFG_ACK: anggap konfigurasi 'acked' begitu baris CFG ditulis ke serial.",
    )
    args = parser.parse_args()
    while True:
        try:
            asyncio.run(main_async(args))
            break  
        except KeyboardInterrupt:
            break
        except Exception as exc:  
            print(f"[BRIDGE] berhenti: {exc!r}. Ulang dalam 3 detik (Ctrl+C untuk berhenti)...", file=sys.stderr)
            time.sleep(3)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())