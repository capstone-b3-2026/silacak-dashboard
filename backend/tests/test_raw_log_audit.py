"""Audit log mentah dan RSSI per tautan (raw_log_audit.py, hop_rssi.py, api/v1/raw_logs.py). Tanpa DB."""
import asyncio
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from fastapi import HTTPException  # noqa: E402

from app.api.v1 import raw_logs  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.services import hop_rssi, raw_log_audit as rla  # noqa: E402
from app.services.serial_ingest import SerialIngest  # noqa: E402

T0 = datetime(2026, 10, 29, 18, 0, 0, tzinfo=timezone.utc)


def data(seq, s, rssi, relay=None, lat_s=2):
    ts = T0 + timedelta(seconds=s)
    utc = (ts - timedelta(seconds=lat_s)).strftime("%Y-%m-%dT%H:%M:%SZ")
    route, hops = (f"R{relay}", 1) if relay else ("LANGSUNG", 0)
    return f"{ts.isoformat()},CSV_DATA,{seq},1,H01,{route},{hops},{seq * 5000},{s * 1000},31,{utc},-7.5912,110.4001,1450.2,1.2,9,0.95,{rssi},0,0\n"


def aux(s, text):
    return f"{(T0 + timedelta(seconds=s)).isoformat()},{text}\n"


class HopRssi(unittest.TestCase):
    def test_rssi_dipasang_ke_tautan_yang_diukur(self):
        hops = [{"relay_id": 101, "rssi_dbm": -90}, {"relay_id": 102, "rssi_dbm": None}]
        self.assertEqual(hop_rssi.split_links("H01", hops, -70), [("H01", "R101", -90), ("R101", "R102", None), ("R102", "BASE", -70)])
        self.assertEqual(hop_rssi.split_links("H01", [], -60), [("H01", "BASE", -60)])

    def summ(self, first, last, n=10):
        return hop_rssi.summarize([("H01", [{"relay_id": 101, "rssi_dbm": first}], last)] * n)

    def test_terlemah_butuh_sampel_dan_selisih_cukup(self):
        r = self.summ(-100, -80)
        self.assertEqual((r[0]["from"], r[0]["to"], r[0]["weakest"], r[1]["weakest"]), ("H01", "R101", True, False))
        self.assertFalse(any(x["weakest"] for x in self.summ(-98, -97)))         # selisih kecil = setara
        self.assertFalse(any(x["weakest"] for x in self.summ(-100, -80, n=3)))   # sampel kurang

    def test_rssi_tidak_diketahui_tidak_dikarang(self):
        r = hop_rssi.summarize([("H01", [{"relay_id": 101, "rssi_dbm": None}], -80)])
        self.assertEqual((r[-1]["to"], r[-1]["n"], r[-1]["unknown"], r[-1]["rssi_median_dbm"]), ("R101", 0, 1, None))


class RawLog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        old = settings.data_dir
        self.addCleanup(setattr, settings, "data_dir", old)
        settings.data_dir = self.tmp.name
        os.makedirs(os.path.join(self.tmp.name, "raw"))
        self.path = os.path.join(self.tmp.name, "raw", "2026-10-29.log")
        lines = ["baris rusak\n", "bukan-jam,CSV_DATA,1\n"]
        for i in range(30):
            relay = 101 if i % 2 else None
            lines.append(data(i, i * 5, -75 if relay else -60, relay, lat_s=4 if relay else 2))
            lines.append(aux(i * 5, f"CSV_LINK,1,5,{i}" + (",R101:-95" if relay else "")))
        lines.append(aux(200, "CSV_LINK,1,5,99,R101:-95"))    # pasangan CSV_DATA tidak ada -> RSSI base tidak diketahui
        lines.append(aux(201, "CSV_BOOT,1,6"))
        with open(self.path, "w", encoding="utf-8") as f:
            f.writelines(lines)
        open(os.path.join(self.tmp.name, "raw", "catatan.txt"), "w").close()

    def test_daftar_log(self):
        logs = asyncio.run(raw_logs.list_raw_logs())
        self.assertEqual([x["file"] for x in logs], ["2026-10-29.log"])
        self.assertEqual(logs[0]["counts"], {"CSV_DATA": 30, "CSV_LINK": 31, "CSV_BOOT": 1})

    def test_audit_tautan_dan_latensi(self):
        a = asyncio.run(raw_logs.audit("2026-10-29.log", 600))
        self.assertEqual((a["packets"], a["windows"][0]["verdict"]), (30, "tidak_ada_penumpukan"))
        links = {(x["from"], x["to"]): x for x in a["links"]}
        self.assertEqual((links["H01", "R101"]["n"], links["H01", "R101"]["rssi_median_dbm"]), (16, -95))
        self.assertTrue(links["H01", "R101"]["weakest"])
        self.assertEqual((links["R101", "BASE"]["n"], links["R101", "BASE"]["unknown"]), (15, 1))
        self.assertEqual((links["H01", "BASE"]["n"], links["H01", "BASE"]["rssi_median_dbm"]), (15, -60))
        self.assertEqual([(x["hop_count"], x["n"], x["p50_s"]) for x in a["latency"]], [(0, 15, 2.0), (1, 15, 4.0)])

    def test_unduhan(self):
        csv_ = asyncio.run(raw_logs.audit_csv("2026-10-29.log", 600)).body.decode()
        self.assertEqual(len(csv_.splitlines()), 2)
        txt = asyncio.run(raw_logs.audit_txt("2026-10-29.log", 600)).body.decode()
        self.assertIn("H01 -> R101", txt)
        lines = asyncio.run(raw_logs.lines_csv("2026-10-29.log", "CSV_BOOT")).body.decode().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].endswith(",CSV_BOOT,1,6"))

    def test_nama_dan_jenis_tidak_valid_ditolak(self):
        for name, code in (("../2026-10-29.log", 400), ("..\\x.log", 400), ("2026-10-29.log\n", 400), ("2026-10-30.log", 404)):
            with self.assertRaises(HTTPException) as e:
                asyncio.run(raw_logs.audit(name, 600))
            self.assertEqual(e.exception.status_code, code)
        with self.assertRaises(HTTPException):
            asyncio.run(raw_logs.lines_csv("2026-10-29.log", "CSV_DATA"))

    def test_statistik_firmware_masuk_log_mentah(self):
        ing = SerialIngest()
        for raw in ("CSV_SOS,1,5,9,1,BASE_RECEIVED", "CSV_RADIO,1,2,3,4,5,6,7", "CSV_BASE_STATS,0,0,0", "CSV_RELAY_STATS,101,0", "[INFO] teks biasa"):
            ing._on_raw(raw)
        ing._raw_fh.close()
        folder = os.path.join(self.tmp.name, "raw")
        name = max(f for f in os.listdir(folder) if f.endswith(".log"))
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            kinds = [ln.split(",")[1] for ln in f]
        self.assertEqual(kinds, ["CSV_SOS", "CSV_RADIO", "CSV_BASE_STATS", "CSV_RELAY_STATS"])


if __name__ == "__main__":
    unittest.main()
