"""Ringkas RSSI per tautan (pendaki -> relay -> base) untuk mencari tautan yang lemah. Fungsi MURNI, tanpa DB.

Sumber: baris CSV_LINK dan CSV_DATA dari firmware base. `hops[i].rssi_dbm` = RSSI saat paket DITERIMA relay ke-i, jadi mengukur
tautan dari pengirim sebelumnya ke relay itu. RSSI tautan terakhir (relay -> base) ada di `rssi_dbm` CSV_DATA.
RSSI bukan SNR: modul E220 hanya memberi byte RSSI per paket.
"""
from __future__ import annotations

from statistics import median

MIN_SAMPLES = 10  # tautan dengan sampel lebih sedikit tetap ditampilkan, tetapi tidak ikut dinilai "terlemah"
MIN_GAP_DB = 3   # selisih median di bawah ini dianggap setara, jadi tidak ada yang disebut terlemah


def split_links(node: str, hops: list[dict], base_rssi: int | None) -> list[tuple[str, str, int | None]]:
    """Satu paket -> daftar (dari, ke, rssi). hops kosong = paket langsung ke base."""
    out, src = [], node
    for h in hops:
        dst = f"R{h['relay_id']}"
        out.append((src, dst, h.get("rssi_dbm")))
        src = dst
    out.append((src, "BASE", base_rssi))
    return out


def summarize(packets) -> list[dict]:
    """packets = iterable (node, hops, base_rssi). Hasil urut dari median terlemah; `weakest` menandai paling banyak satu tautan."""
    vals: dict[tuple[str, str], list[int]] = {}
    unknown: dict[tuple[str, str], int] = {}
    for node, hops, base_rssi in packets:
        for src, dst, rssi in split_links(node, hops, base_rssi):
            vals.setdefault((src, dst), [])
            if rssi is None:
                unknown[(src, dst)] = unknown.get((src, dst), 0) + 1
            else:
                vals[(src, dst)].append(rssi)
    out = [{"from": k[0], "to": k[1], "n": len(v), "unknown": unknown.get(k, 0),
            "rssi_median_dbm": round(median(v), 1) if v else None,
            "rssi_min_dbm": min(v) if v else None, "rssi_max_dbm": max(v) if v else None, "weakest": False}
           for k, v in vals.items()]
    out.sort(key=lambda r: (r["rssi_median_dbm"] is None, r["rssi_median_dbm"] or 0, r["from"], r["to"]))
    enough = [r for r in out if r["n"] >= MIN_SAMPLES]
    if len(enough) >= 2 and enough[1]["rssi_median_dbm"] - enough[0]["rssi_median_dbm"] >= MIN_GAP_DB:
        enough[0]["weakest"] = True
    return out
