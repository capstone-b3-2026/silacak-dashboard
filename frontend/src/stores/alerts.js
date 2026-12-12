import { defineStore } from "pinia";
import { acknowledgeAlert, fetchAlerts } from "../services/api";
import { reconcileAlerts } from "../utils/alerts";

// Cegah alarm yang sudah ditangani muncul lagi dari respons yang terlambat.
const acked = new Set();

// Normalisasi timestamp dari SSE atau REST.
function toMs(v) {
  if (!v) return null;
  const t = Date.parse(String(v).replace(" ", "T").replace(/(\.\d{3})\d+/, "$1"));
  return Number.isNaN(t) ? null : t;
}

export const useAlertStore = defineStore("alerts", {
  state: () => ({
    alerts: [],
    // Alarm yang ada saat pemuatan pertama tidak membunyikan notifikasi.
    loaded: false,
  }),
  actions: {
    // Sinkronkan alarm server tanpa menganggap alarm lama sebagai alarm baru.
    mergeFromServer(list) {
      if (!Array.isArray(list)) return;
      if (this.loaded) {
        // Hapus alarm yang sudah tidak aktif di server, termasuk jika SSE terlewat.
        this.alerts = reconcileAlerts(this.alerts, list, acked, Date.now());
      } else {
        const have = new Set(this.alerts.map((a) => a.id));
        const missing = list.filter((a) => !have.has(a.id) && !acked.has(a.id));
        this.alerts = [...this.alerts, ...missing];
        this.loaded = true;
      }
    },
    async loadInitial() {
      this.mergeFromServer(await fetchAlerts());
    },
    async sync() {
      try {
        this.mergeFromServer(await fetchAlerts());
      } catch (e) {
      }
    },
    // Tandai alarm baru dari SSE agar bisa dibunyikan.
    addAlert(alert) {
      if (this.alerts.some((a) => a.id === alert.id) || acked.has(alert.id)) return;
      this.alerts.unshift({ ...alert, _live: true, _liveAt: Date.now() });
    },
    removeBySession(sessionId) {
      this.alerts = this.alerts.filter((a) => a.session_id !== sessionId);
    },
    // Batalkan SOS hanya jika paket terbaru diterima setelah alarm dibuat.
    cancelBySosFlag(hikers) {
      for (const a of [...this.alerts]) {
        if (a.alert_type !== "MANUAL_SOS") continue;
        const h = hikers?.[a.hiker_code];
        if (!h || !("sos" in h) || h.sos) continue;
        if (a.session_id != null && h.session_id != null && a.session_id !== h.session_id) continue;
        const sentAt = toMs(h.received_at);
        const raisedAt = toMs(a.triggered_at);
        if (sentAt == null || raisedAt == null || sentAt <= raisedAt) continue;
        acked.add(a.id);
        this.alerts = this.alerts.filter((x) => x.id !== a.id);
        acknowledgeAlert(a.id).catch(() => {});
      }
    },
    async acknowledge(alertId) {
      acked.add(alertId);
      await acknowledgeAlert(alertId);
      this.alerts = this.alerts.filter((a) => a.id !== alertId);
    },
    // Hapus alarm yang sudah diselesaikan backend tanpa menandai sebagai di-ack operator.
    resolveById(id) {
      this.alerts = this.alerts.filter((a) => a.id !== id);
    },
  },
});