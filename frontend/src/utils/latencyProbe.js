// Menghitung jeda paket dari backend sampai tampil di browser.
// Perbandingan dengan waktu GPS hanya bermakna jika jam laptop dan GPS sinkron.

export const PROBE_MAX = 300;

const ms = (v) => {
  if (v == null) return null;
  const t = typeof v === "number" ? v : Date.parse(v);
  return Number.isFinite(t) ? t : null;
};

export function makeSample(data, tSse, tRender) {
  const d = data || {};
  return {
    hiker: d.hiker_code ?? null,
    recorded_ms: ms(d.recorded_at),
    serial_read_ms: ms(d.serial_read_at),
    received_ms: ms(d.received_at),
    time_from_gps: d.time_from_gps === true,
    sse_ms: tSse,
    render_ms: tRender,
  };
}

const diff = (a, b) => (a == null || b == null ? null : (a - b) / 1000);

export function stages(s) {
  return {
    serial_to_db_s: diff(s.received_ms, s.serial_read_ms),
    db_to_sse_s: diff(s.sse_ms, s.received_ms),
    sse_to_render_s: diff(s.render_ms, s.sse_ms),
    db_to_render_s: diff(s.render_ms, s.received_ms),
    gps_to_render_s: s.time_from_gps ? diff(s.render_ms, s.recorded_ms) : null,
  };
}

export function quantile(sorted, q) {
  if (!sorted.length) return null;
  const k = (sorted.length - 1) * q;
  const lo = Math.floor(k);
  const hi = Math.min(lo + 1, sorted.length - 1);
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (k - lo);
}

const STAGE_KEYS = ["serial_to_db_s", "db_to_sse_s", "sse_to_render_s", "db_to_render_s", "gps_to_render_s"];

// Nilai negatif tetap disimpan untuk membantu mendeteksi jam yang tidak sinkron.
export function summarize(samples) {
  const out = {};
  for (const k of STAGE_KEYS) {
    const v = samples.map((s) => stages(s)[k]).filter((x) => x != null).sort((a, b) => a - b);
    out[k] = v.length ? { n: v.length, min: v[0], p50: quantile(v, 0.5), p95: quantile(v, 0.95), max: v[v.length - 1] } : null;
  }
  return out;
}

const iso = (t) => (t == null ? "" : new Date(t).toISOString());
const num = (x) => (x == null ? "" : x.toFixed(3));

export function toCsv(samples) {
  const head = ["hiker", "recorded_at", "serial_read_at", "received_at", "sse_at", "render_at", "time_from_gps", ...STAGE_KEYS];
  const rows = samples.map((s) => {
    const st = stages(s);
    return [s.hiker ?? "", iso(s.recorded_ms), iso(s.serial_read_ms), iso(s.received_ms), iso(s.sse_ms), iso(s.render_ms),
      s.time_from_gps ? 1 : 0, ...STAGE_KEYS.map((k) => num(st[k]))].join(",");
  });
  return [head.join(","), ...rows].join("\n");
}
