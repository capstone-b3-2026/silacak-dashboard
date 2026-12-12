const LABELS = {
  STAGNANT: "diam di tempat",
  MANUAL_SOS: "SOS manual",
  LOW_BATTERY: "baterai kritis",
  OFF_TRAIL: "di luar jalur",
};

export function alertLabel(type) {
  const t = LABELS[type] || type?.toLowerCase() || "tidak diketahui";
  return t.charAt(0).toUpperCase() + t.slice(1);
}

// Beri waktu agar alarm dari SSE muncul di respons /alerts.
export const LIVE_GRACE_MS = 15000;

/**
 * Samakan alarm lokal dengan daftar aktif dari server.
 * Alarm SSE yang baru datang dipertahankan sebentar agar tidak kalah cepat dari respons API.
 */
export function reconcileAlerts(current, serverList, acked, nowMs, graceMs = LIVE_GRACE_MS) {
  const cur = Array.isArray(current) ? current : [];
  const srv = Array.isArray(serverList) ? serverList : [];
  const ack = acked || new Set();

  const have = new Set(cur.map((a) => a.id));
  const serverIds = new Set(srv.map((a) => a.id));

  const kept = cur.filter(
    (a) => serverIds.has(a.id) || (a._live && nowMs - (a._liveAt || 0) < graceMs)
  );
  const missing = srv
    .filter((a) => !have.has(a.id) && !ack.has(a.id))
    .map((a) => ({ ...a, _live: true, _liveAt: nowMs }));

  return [...missing, ...kept];
}
