const LABELS = {
  STAGNANT: "diam di tempat",
  MANUAL_SOS: "SOS manual",
  LOW_BATTERY: "baterai rendah",
  OFF_TRAIL: "di luar jalur",
};

// Peringatan amber yang selesai otomatis. Selain ini dianggap SOS (merah, berbunyi, perlu ditandai ditangani).
const WARNING_TYPES = new Set(["OFF_TRAIL", "LOW_BATTERY"]);
export const isSosAlert = (a) => !WARNING_TYPES.has(a?.alert_type);

// Tombol "Sudah ditangani" tidak mengirim apa pun ke alat pendaki.
export const ACK_HINT =
  "Hanya mencatat di dashboard bahwa operator sudah menangani. Tidak mengirim pesan ke alat pendaki; konfirmasi di alat (ACK) dikirim otomatis oleh base station saat SOS diterima.";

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

// Lebih dari ini, peringatan sejenis diringkas menjadi satu kartu supaya peta tidak tertutup.
export const GROUP_LIMIT = 2;

// "H01, H02, H03, H04, dan 8 lainnya"
export function summarizeCodes(codes, max = 4) {
  const shown = codes.slice(0, max).map((c) => c || "?").join(", ");
  return codes.length > max ? `${shown}, dan ${codes.length - max} lainnya` : shown;
}

// Ubah kelompok peringatan menjadi daftar kartu: kartu satuan, atau satu kartu ringkas (punya `items`).
export function groupWarnings(groups, limit = GROUP_LIMIT) {
  return groups.flatMap(({ kind, icon, items, title, detail }) =>
    items.length > limit
      ? [{ key: `group-${kind}`, kind, icon, items, title: title(items.length), detail: detail(items.map((i) => i.code)) }]
      : items.map((i) => ({ ...i, kind, icon }))
  );
}
