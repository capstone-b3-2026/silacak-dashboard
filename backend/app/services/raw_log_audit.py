"""Audit LOG MENTAH serial (data/raw/YYYY-MM-DD.log): penumpukan paket, latensi, dan RSSI per tautan. Tanpa DB dan tanpa perangkat.

Dipakai scripts/analyze_raw_log.py dan tombol di Pengaturan > Diagnostik lanjutan. Tiap baris log berbentuk
`<jam laptop ISO>,<baris serial>`. Nama berkas memakai tanggal UTC: sesi pukul 00.00-06.59 WIB ada di berkas tanggal sebelumnya.
Log lama hanya memuat sebagian jenis baris (lihat serial_ingest._on_raw), jadi jenis yang tidak ada bukan berarti tidak dikirim.
"""
from __future__ import annotations

import csv
import io
import os
import re
from datetime import datetime, timezone

from app.services import base_protocol as bp
from app.services import hop_rssi
from app.services.serial_timing import MIN_PACKETS, TimingBuffer, _pct

LOG_NAME = re.compile(r"\d{4}-\d{2}-\d{2}\.log")
SUPPORT_TYPES = ("CSV_LINK", "CSV_BOOT", "CSV_SOS", "CSV_RADIO", "CSV_BASE_STATS", "CSV_RELAY_STATS", "CSV_RELAY_BATTERY", "CSV_TIMING")
WINDOW_FIELDS = ["berkas", "mulai", "n", "verdict", "tunda_p95_s", "tunda_max_s", "terkumpul", "base_resets"]


def _iter_lines(path):
    """Hasilkan (jam_laptop, jenis, baris_serial); baris yang rusak dilewati."""
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            ts, _, rest = line.rstrip("\r\n").partition(",")
            kind = rest.partition(",")[0]
            if not kind.startswith("CSV_"):
                continue
            try:
                t = datetime.fromisoformat(ts)
            except ValueError:
                continue
            yield (t if t.tzinfo else t.replace(tzinfo=timezone.utc)), kind, rest


def iter_packets(paths):
    """Hasilkan (jam_baca_epoch_detik, base_ms, nama_berkas) untuk tiap baris CSV_DATA yang bisa dibaca, urut berkas."""
    for path in paths:
        for t, kind, rest in _iter_lines(path):
            if kind != "CSV_DATA":
                continue
            row = bp.parse_csv_data(rest)
            if not row:
                continue
            try:
                base_ms = int(row["base_received_uptime_ms"])
            except (ValueError, KeyError):
                continue
            yield t.timestamp(), base_ms, os.path.basename(path)


def analyze(paths, window=600):
    """Daftar hasil per jendela: {berkas, mulai, n, verdict, tunda_p95_s, tunda_max_s, terkumpul, base_resets}."""
    out, buf, first_t, last_t, cur_file = [], None, None, None, None

    def flush():
        if buf is None or buf.stats().get("n", 0) == 0:
            return
        s = buf.stats()
        out.append({"berkas": cur_file, "mulai": datetime.fromtimestamp(first_t, timezone.utc).isoformat(timespec="seconds"),
                    "n": s["n"], "verdict": s["verdict"],
                    "tunda_p95_s": (s.get("tunda_ekstra_s") or {}).get("p95"), "tunda_max_s": (s.get("tunda_ekstra_s") or {}).get("max"),
                    "terkumpul": (s.get("terkumpul") or {}).get("kejadian"), "base_resets": s["base_resets"]})

    n = 0
    for t, base_ms, fname in iter_packets(paths):
        if buf is not None and (n >= window or (last_t is not None and t < last_t - 1.0)):
            flush()
            buf, n = None, 0
        if buf is None:
            buf, first_t, cur_file = TimingBuffer(maxlen=window + 5), t, fname
        buf.add(t, base_ms, None, None)
        last_t, n = t, n + 1
    flush()
    return out


def list_logs(folder: str) -> list[dict]:
    """Berkas log yang ada, terbaru dulu, dengan jumlah baris per jenis."""
    if not os.path.isdir(folder):
        return []
    out = []
    for name in sorted((f for f in os.listdir(folder) if LOG_NAME.fullmatch(f)), reverse=True):
        path = os.path.join(folder, name)
        counts, first, last = {}, None, None
        for t, kind, _ in _iter_lines(path):
            counts[kind] = counts.get(kind, 0) + 1
            first, last = first or t, t
        out.append({"file": name, "size_bytes": os.path.getsize(path), "counts": counts,
                    "first_at": first.isoformat() if first else None, "last_at": last.isoformat() if last else None})
    return out


def link_and_latency(path: str) -> tuple[list[dict], list[dict]]:
    """(RSSI per tautan, latensi per jumlah hop). CSV_LINK dicetak base tepat setelah CSV_DATA paket yang sama,
    jadi dipasangkan lewat node + sequence terakhir. Paket langsung dihitung dari CSV_DATA saja."""
    packets, latency, relayed = [], {}, {}
    for t, kind, rest in _iter_lines(path):
        if kind == "CSV_DATA":
            row = bp.parse_csv_data(rest)
            rec = bp.to_record(row, t) if row else None
            if rec is None:
                continue
            node = f"H{bp.to_int(row['node_id']):02d}"
            hop_count, rssi = rec.hop_count or 0, rec.rssi_dbm
            if rec.time_from_gps:
                latency.setdefault(hop_count, []).append((t - rec.recorded_at).total_seconds())
            relayed.pop(node, None)
            if hop_count:
                relayed[node] = (bp.to_int(row["sequence"]), rssi)
            else:
                packets.append((node, [], rssi))
        elif kind == "CSV_LINK":
            link = bp.parse_csv_link(rest)
            if link and link["hops"]:
                node = f"H{link['node_id']:02d}"
                seq, rssi = relayed.pop(node, (None, None))
                packets.append((node, link["hops"], rssi if seq == link["sequence"] else None))
    lat = [{"hop_count": h, "n": len(v), "p50_s": round(_pct(v, .5), 2), "p95_s": round(_pct(v, .95), 2), "max_s": round(max(v), 2)}
           for h, v in sorted(latency.items())]
    return hop_rssi.summarize(packets), lat


def audit(path: str, window: int = 600) -> dict:
    """Hasil lengkap satu berkas untuk halaman Pengaturan."""
    windows = analyze([path], window)
    usable = [w for w in windows if w["verdict"] != "belum_cukup_data"]
    links, latency = link_and_latency(path)
    return {"file": os.path.basename(path), "packets": sum(w["n"] for w in windows), "min_packets": MIN_PACKETS,
            "max_delay_s": max((w["tunda_max_s"] or 0 for w in usable), default=None),
            "max_p95_s": max((w["tunda_p95_s"] or 0 for w in usable), default=None),
            "bunched": sum(w["terkumpul"] or 0 for w in usable),
            "windows": windows, "links": links, "latency": latency}


def windows_csv(windows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=WINDOW_FIELDS, lineterminator="\n")
    w.writeheader()
    w.writerows(windows)
    return buf.getvalue()


def _v(x, unit: str = "") -> str:
    return "-" if x is None else f"{x}{unit}"


def report_text(a: dict) -> str:
    out = [f"Laporan audit log mentah SiLacak: {a['file']} (tanggal berkas dan jam dalam UTC)", "",
           f"Paket CSV_DATA dengan jam base: {a['packets']}",
           f"Tunda ekstra maksimum: {_v(a['max_delay_s'], ' dtk')}; P95 terbesar antarjendela: {_v(a['max_p95_s'], ' dtk')}; "
           f"paket tiba berkelompok: {a['bunched']} kali", "", f"Per jendela (minimal {a['min_packets']} paket):"]
    out += [f"  {w['mulai']}  n={w['n']}  maks={_v(w['tunda_max_s'])} dtk  p95={_v(w['tunda_p95_s'])} dtk  "
            f"terkumpul={_v(w['terkumpul'])}x  -> {w['verdict']}" for w in a["windows"]] or ["  tidak ada data"]
    out += ["", "RSSI per tautan (dBm, dari median terlemah):"]
    out += [f"  {r['from']} -> {r['to']}  median={_v(r['rssi_median_dbm'])}  min={_v(r['rssi_min_dbm'])}  maks={_v(r['rssi_max_dbm'])}  "
            f"n={r['n']}{'  (terlemah)' if r['weakest'] else ''}" for r in a["links"]] or ["  tidak ada data"]
    out += ["", "Latensi jam GPS -> dibaca laptop (bergantung jam laptop sinkron; negatif = jam laptop tertinggal):"]
    out += [f"  {'langsung' if r['hop_count'] == 0 else str(r['hop_count']) + ' relay'}  n={r['n']}  median={r['p50_s']} dtk  "
            f"p95={r['p95_s']} dtk  maks={r['max_s']} dtk" for r in a["latency"]] or ["  tidak ada data"]
    out += ["", "Batas: tunda ekstra bersifat relatif di dalam jendela, bukan latensi absolut. RSSI bukan SNR."]
    return "\n".join(out) + "\n"


def support_lines(path: str, types) -> str:
    """Baris pendukung apa adanya (jam laptop + baris firmware), untuk diolah sendiri."""
    want = set(types)
    return "".join(f"{t.isoformat()},{rest}\n" for t, kind, rest in _iter_lines(path) if kind in want)
