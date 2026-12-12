import { defineStore } from "pinia";
import { fetchRelayStatus } from "../services/api";

// Batas baterai rendah; warna merah khusus untuk SOS.
export const RELAY_LOW_PCT = 20;
// Relay melapor sekitar tiap 30 detik.
export const RELAY_STALE_MS = 120000;

// Daftar kosong berarti belum ada laporan baterai relay.
export const useRelayStore = defineStore("relays", {
  state: () => ({ items: [], fetchedAt: Date.now(), error: null, _poll: null }),
  actions: {
    async refresh() {
      try {
        this.items = await fetchRelayStatus();
        this.fetchedAt = Date.now();
        this.error = null;
      } catch (e) {
        this.error = e.message;
      }
    },
    start() {
      if (this._poll) return;
      this.refresh();
      this._poll = setInterval(() => this.refresh(), 5000);
    },
    stop() {
      clearInterval(this._poll);
      this._poll = null;
    },
  },
});
