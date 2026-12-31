<template>
  <div class="sos-stack">
    <div v-if="sosAlerts.length" class="sos-pill" role="status">
      <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 7v6M12 16.5h.01" /></svg>
      {{ sosAlerts.length }} alarm SOS perlu ditangani
    </div>
    <button v-if="sosAlerts.length > 1" class="sos-ack-all" :title="ACK_HINT" @click="acknowledgeAll">
      Tandai semua sudah ditangani ({{ sosAlerts.length }})
    </button>
    <button v-if="alarmActive && !sound.enabled" class="sos-sound" @click="enableSound">
      Suara alarm diblokir browser. Klik di sini untuk mengaktifkan
    </button>
    <transition-group name="drop" tag="div" class="sos-list">
      <div v-for="a in sosAlerts" :key="a.id" class="sos-card" role="alert">
        <span class="sos-icon">SOS</span>
        <div class="sos-text">
          <strong>{{ a.hiker_code || "?" }} — SOS</strong>
          <span>{{ alertLabel(a.alert_type) }} · {{ fmtTime(a.triggered_at) }}</span>
        </div>
        <button class="sos-ack" :title="ACK_HINT" @click="alertStore.acknowledge(a.id)">Sudah ditangani</button>
      </div>
    </transition-group>

    <!-- Peringatan: kartu satuan bila sedikit, satu kartu ringkas per jenis bila banyak. SOS tidak pernah diringkas. -->
    <transition-group name="drop" tag="div" class="sos-list">
      <div v-for="c in warnCards" :key="c.key" class="sos-card warn" :class="{ group: c.items }" :role="c.items ? 'status' : 'alert'">
        <span class="sos-icon">{{ c.icon }}</span>
        <div class="sos-text">
          <strong>{{ c.title }}</strong>
          <span>{{ c.detail }}</span>
        </div>
        <template v-if="c.items">
          <button class="sos-ack" :aria-expanded="!!opened[c.kind]" @click="opened[c.kind] = !opened[c.kind]">
            {{ opened[c.kind] ? "Tutup" : "Lihat daftar" }}
          </button>
          <button v-if="c.kind === 'silent'" class="sos-ack" title="Sembunyikan sampai alat-alat ini terdengar lagi"
            @click="c.items.forEach((i) => muteSilent(i.code))">Senyapkan semua</button>
          <ul v-if="opened[c.kind]" class="sos-group">
            <li v-for="i in c.items" :key="i.key">
              <strong>{{ i.code || "?" }}</strong><span>{{ i.short }}</span>
              <button class="sos-ack" @click="hikerStore.selectHiker(i.code)">Lihat</button>
            </li>
          </ul>
        </template>
        <template v-else>
          <button class="sos-ack" @click="hikerStore.selectHiker(c.code)">Lihat</button>
          <button v-if="c.kind === 'silent'" class="sos-ack" title="Sembunyikan sampai alat ini terdengar lagi"
            @click="muteSilent(c.code)">Senyapkan</button>
        </template>
      </div>
    </transition-group>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, watch } from "vue";
import { useAlertStore } from "../stores/alerts";
import { useHikerStore } from "../stores/hikers";
import { useDiagnosticsStore } from "../stores/diagnostics";
import { enableSound, play, sound } from "../composables/useAlarmSound";
import { ACK_HINT, alertLabel, groupWarnings, isSosAlert, summarizeCodes } from "../utils/alerts";

const alertStore = useAlertStore();
const hikerStore = useHikerStore();
const diagStore = useDiagnosticsStore();
// OFF_TRAIL dan LOW_BATTERY tampil sebagai peringatan terpisah dan tidak memicu bunyi SOS.
const sosAlerts = computed(() => alertStore.alerts.filter(isSosAlert));
const offTrailAlerts = computed(() => alertStore.alerts.filter((a) => a.alert_type === "OFF_TRAIL"));
function fmtTime(ts) {
  if (!ts) return "—";
  return new Date(ts).toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" });
}

// Notifikasi browser bersifat tambahan; kartu alarm tetap tampil jika izin ditolak.
if (typeof Notification !== "undefined" && Notification.permission === "default") {
  Notification.requestPermission();
}

let knownIds = new Set();

function beep() {
  play("sos");
}

function notifyBrowser(alert) {
  if (typeof Notification === "undefined" || Notification.permission !== "granted") return;
  new Notification("SOS AKTIF", {
    body: `${alert.hiker_code || "?"} — ${alertLabel(alert.alert_type)}`,
    requireInteraction: true,
    tag: `sos-${alert.id}`, // tag sama + renotify: pengulangan tetap berbunyi/muncul lagi, bukan diam-diam menimpa
    renotify: true,
  });
}

// Ulangi pengingat SOS yang belum ditangani tiap 5 menit.
const REPEAT_MS = 5 * 60 * 1000;
let repeatTimer = null;
function stopRepeat() {
  if (repeatTimer) clearInterval(repeatTimer);
  repeatTimer = null;
}
function repeatAlarm() {
  const pending = sosAlerts.value;
  if (!pending.length) {
    stopRepeat();
    return;
  }
  beep();
  pending.forEach(notifyBrowser);
}
function startRepeat() {
  stopRepeat();
  repeatTimer = setInterval(repeatAlarm, REPEAT_MS);
}

// Bunyi hanya untuk alarm baru; alarm yang sudah aktif tetap tampil tanpa bunyi saat halaman dibuka.
watch(
  sosAlerts,
  (alerts) => {
    let fresh = false;
    for (const a of alerts) {
      if (!knownIds.has(a.id) && a._live) {
        beep();
        notifyBrowser(a);
        fresh = true;
      }
    }
    knownIds = new Set(alerts.map((a) => a.id));
    if (!alerts.length) stopRepeat();
    else if (fresh || !repeatTimer) startRepeat();
  },
  { deep: true, immediate: true }
);

// Sinkronkan berkala untuk menangkap alarm yang terlewat saat SSE terputus.
let syncTimer = null;
onMounted(() => {
  syncTimer = setInterval(() => alertStore.sync(), 10000);
});
onBeforeUnmount(() => {
  clearInterval(syncTimer);
  stopRepeat();
});

// Hilangkan kartu SOS saat paket terbaru menyatakan SOS sudah mati.
watch(
  [() => hikerStore.hikers, () => alertStore.alerts.length],
  () => alertStore.cancelBySosFlag(hikerStore.hikers),
  { deep: true }
);

// Peringatan turunan dari diagnostik dan data baterai.
const muted = reactive({}); // kode alat -> true = disenyapkan sampai terdengar lagi

const silentNodes = computed(() => diagStore.list.filter((d) => d.stale && !muted[d.hiker_code]));
// Alarm dibuat backend (< 20%) dan selesai otomatis (>= 25%), lihat low_battery_watch.py. Persennya dari paket terbaru.
const lowBattery = computed(() =>
  alertStore.alerts
    .filter((a) => a.alert_type === "LOW_BATTERY")
    .map((a) => ({ code: a.hiker_code, pct: hikerStore.hikers[a.hiker_code]?.battery_pct ?? null }))
);
// Bahan kartu peringatan. `short` dipakai di daftar yang dibuka, `detail` di kartu satuan.
const opened = reactive({}); // jenis peringatan -> daftar sedang dibuka
const warnCards = computed(() => {
  const offTrail = offTrailAlerts.value.map((a) => {
    const m = a.meta?.dist_to_trail_m;
    const dist = m != null ? `${Math.round(m)} m dari jalur` : "";
    return {
      key: `offtrail-${a.id}`, code: a.hiker_code, short: dist || "di luar jalur", title: `${a.hiker_code || "?"} — di luar jalur`,
      detail: `Keluar perimeter${dist && ` · ${dist}`}. Pantau dan hubungi pendaki.`,
    };
  });
  const silent = [...silentNodes.value].sort((a, b) => (b.silent_s ?? 0) - (a.silent_s ?? 0)).map((n) => ({
    key: `silent-${n.hiker_code}`, code: n.hiker_code, short: `sejak ${fmtAge(n.silent_s)} lalu`, title: `${n.hiker_code} — tidak terdengar`,
    detail: `Tidak ada paket sejak ${fmtAge(n.silent_s)}. Cek posisi terakhir & hubungi pendaki.`,
  }));
  const battery = lowBattery.value.map((b) => {
    const pct = b.pct != null ? `${Math.round(b.pct)}%` : "";
    return {
      key: `bat-${b.code}`, code: b.code, short: pct || "rendah", title: `${b.code} — baterai rendah${pct && ` (${pct})`}`,
      detail: "Minta pendaki menghemat daya atau turun.",
    };
  });
  // Semua alat diam bersamaan lebih mungkin berasal dari base daripada dari tiap pendaki.
  const allSilent = silent.length === diagStore.list.length;
  return groupWarnings([
    { kind: "offtrail", icon: "Jalur", items: offTrail, title: (n) => `${n} pendaki di luar jalur`, detail: summarizeCodes },
    {
      kind: "silent", icon: "Sinyal", items: silent, title: (n) => `${n} pendaki tidak terdengar`,
      detail: (codes) => (allSilent ? "Semua alat diam. Cek base station dan kabel USB lebih dulu." : summarizeCodes(codes)),
    },
    { kind: "battery", icon: "Baterai", items: battery, title: (n) => `${n} pendaki baterai rendah`, detail: summarizeCodes },
  ]);
});
const alarmActive = computed(() => alertStore.alerts.length + silentNodes.value.length > 0);

function muteSilent(code) {
  muted[code] = true;
}
function fmtAge(s) {
  if (s == null) return "—";
  return s >= 3600 ? `${Math.floor(s / 3600)} jam` : s >= 60 ? `${Math.floor(s / 60)} menit` : `${Math.round(s)} detik`;
}

// Bunyi saat node mulai tidak terdengar atau baterainya turun.
let knownSilent = new Set();
watch(
  () => diagStore.list.map((d) => `${d.hiker_code}:${d.stale}`).join("|"),
  () => {
    const now = new Set(diagStore.list.filter((d) => d.stale).map((d) => d.hiker_code));
    for (const c of Object.keys(muted)) if (!now.has(c)) delete muted[c]; // terdengar lagi -> alarm bisa muncul lagi nanti
    if ([...now].some((c) => !knownSilent.has(c) && !muted[c])) play("silent");
    knownSilent = now;
  }
);
let knownLow = new Set();
watch(
  () => lowBattery.value.map((b) => b.code).join("|"),
  () => {
    const now = new Set(lowBattery.value.map((b) => b.code));
    if ([...now].some((c) => !knownLow.has(c))) play("battery");
    knownLow = now;
  }
);

function acknowledgeAll() {
  [...sosAlerts.value].forEach((a) => alertStore.acknowledge(a.id));
}
</script>

<style scoped>
/* Tumpukan alarm di kiri atas peta. */
.sos-stack {
  position: fixed;
  top: calc(var(--top) + 12px);
  left: calc(var(--lw) + 3 * var(--edge));
  z-index: 5000;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  pointer-events: none;
  max-width: calc(100vw - var(--lw) - var(--rw) - 6 * var(--edge));
}
.sos-list { display: flex; flex-direction: column; gap: 6px; align-items: flex-start; max-width: 100%; }

.sos-pill {
  pointer-events: none; display: inline-flex; align-items: center; gap: 8px; background: var(--red); color: #fff;
  border-radius: 8px; padding: 6px 12px; font-size: 13px; font-weight: 700; box-shadow: var(--shadow-pop);
}
.sos-pill svg { width: 18px; height: 18px; fill: none; stroke: #fff; stroke-width: 2.2; stroke-linecap: round; }

.sos-ack-all {
  pointer-events: auto; background: var(--panel-2); border: 1px solid var(--line-3); color: var(--text);
  border-radius: 8px; padding: 5px 12px; font-size: 12px; font-weight: 600; cursor: pointer; font-family: inherit;
}
.sos-ack-all:hover { background: var(--panel-3); }
.sos-sound {
  pointer-events: auto; background: var(--btn-alt); border: 1px solid var(--btn-alt); color: var(--on-btn-alt); border-radius: 8px;
  padding: 6px 12px; font-size: 12px; font-weight: 700; cursor: pointer; font-family: inherit;
}
.sos-sound:hover { background: var(--btn-alt-hover); border-color: var(--btn-alt-hover); }

/* SOS memakai bingkai merah; peringatan lain memakai bingkai netral. */
.sos-card {
  pointer-events: auto; display: flex; align-items: center; flex-wrap: nowrap; gap: 10px;
  background: var(--panel-2); color: var(--text); border: 2px solid var(--red); border-radius: 10px;
  padding: 7px 10px; box-shadow: var(--shadow-pop); width: max-content; min-width: 300px; max-width: min(580px, 100%);
  animation: sos-pulse 1.6s ease-in-out infinite;
}
.sos-card.warn { border-width: 1px; border-color: var(--line-3); animation: none; }
.sos-icon {
  font-size: 11px; font-weight: 800; flex-shrink: 0; background: var(--red); color: #fff;
  border-radius: 999px; padding: 5px 8px; line-height: 1;
}
/* Peringatan memakai amber, terpisah dari warna SOS dan jalur. */
.sos-card.warn .sos-icon { background: var(--amber); color: var(--on-amber); border-radius: 6px; }
.sos-text { display: flex; flex-direction: column; font-size: 12px; line-height: 1.35; flex: 1; min-width: 0; color: var(--text-2); }
.sos-text strong { font-size: 13px; color: var(--text); }
.sos-text span { text-transform: none; }
.sos-ack {
  background: var(--red); border: 1px solid var(--red); color: #fff; border-radius: 6px; padding: 5px 10px;
  font-size: 12px; font-weight: 700; cursor: pointer; white-space: nowrap; flex-shrink: 0; font-family: inherit;
}
.sos-ack:hover { filter: brightness(0.92); }
.sos-card.warn .sos-ack { background: transparent; color: var(--text); border-color: var(--line-3); }
.sos-card.warn .sos-ack:hover { background: var(--panel-3); color: var(--text); filter: none; }
/* Kartu ringkas: daftar dibuka di bawah baris utama dan bergulir sendiri supaya peta tidak tertutup. */
.sos-card.group { flex-wrap: wrap; width: min(500px, 100%); }
.sos-group {
  flex-basis: 100%; list-style: none; margin: 0; padding: 6px 0 0; border-top: 1px solid var(--line-3);
  max-height: min(240px, 35vh); overflow-y: auto; scrollbar-width: thin; scrollbar-color: var(--line-3) transparent;
}
.sos-group li { display: flex; align-items: center; gap: 10px; padding: 3px 4px 3px 0; font-size: 12px; color: var(--text-2); }
.sos-group strong { min-width: 40px; color: var(--text); font-size: 13px; }
.sos-group span { flex: 1; min-width: 0; }
@keyframes sos-pulse {
  0%, 100% { box-shadow: 0 0 0 0 transparent; }
  50% { box-shadow: 0 0 0 5px var(--red-pulse); }
}
.drop-enter-active, .drop-leave-active { transition: all 0.25s ease; }
.drop-enter-from, .drop-leave-to { opacity: 0; transform: translateY(-16px); }
.drop-move { transition: transform 0.25s ease; }
@media (max-width: 1100px) {
  .sos-stack { left: 8px; top: 140px; max-width: 96vw; }
}
</style>