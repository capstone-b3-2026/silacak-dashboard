"""Aturan LOW_BATTERY (low_battery_watch.py) dengan pool/repo palsu. SQL-nya diuji di test_db_integration.py."""
import asyncio
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from app.core import database  # noqa: E402
from app.services import low_battery_watch as lb  # noqa: E402


class Conn:
    async def fetchval(self, sql, *a):
        return 7


class Pool:
    def acquire(self):
        class Ctx:
            async def __aenter__(self):
                return Conn()

            async def __aexit__(self, *a):
                return False
        return Ctx()


class LowBattery(unittest.TestCase):
    def play(self, pcts, together=False):
        active, sent = [], []

        async def get_active(conn, sid, kind):
            await asyncio.sleep(0)
            return active[0] if active else None

        async def create(conn, hid, sid, kind, meta=None):
            await asyncio.sleep(0)
            active.append({"id": 1, "session_id": sid, "alert_type": kind})
            return active[0]

        async def resolve(conn, sid, kind):
            return active.pop() if active else None

        async def broadcast(msg):
            sent.append(json.loads(msg)["type"])

        async def main():
            lb._lock = asyncio.Lock()
            jobs = [lb.handle_position({"hiker_code": "H01", "session_id": 3, "battery_pct": p}) for p in pcts]
            if together:
                await asyncio.gather(*jobs)
            else:
                for j in jobs:
                    await j
        with mock.patch.object(database, "pool", Pool()), mock.patch.object(lb.alert_repo, "get_active_alert", get_active), \
                mock.patch.object(lb.alert_repo, "create_alert", create), mock.patch.object(lb.alert_repo, "resolve_active", resolve), \
                mock.patch.object(lb.notifier, "broadcast", broadcast):
            asyncio.run(main())
        return sent

    def test_naik_turun_di_ambang_tidak_berkedip(self):
        self.assertEqual(self.play([21, 20, 19, 20, 19, 24, 18]), ["alert"])

    def test_selesai_setelah_diisi_lalu_bisa_muncul_lagi(self):
        self.assertEqual(self.play([19, 25, 60, 19]), ["alert", "alert_resolved", "alert"])

    def test_tanpa_nilai_baterai_tidak_mengubah_apa_pun(self):
        self.assertEqual(self.play([None, 19, None]), ["alert"])

    def test_paket_bersamaan_satu_alarm(self):
        self.assertEqual(self.play([10, 10, 10], together=True), ["alert"])


if __name__ == "__main__":
    unittest.main()
