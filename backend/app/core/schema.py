"""Buat dan migrasikan skema database saat backend dimulai."""
import logging

log = logging.getLogger("silacak.schema")

BASE_SQL = """
CREATE TABLE IF NOT EXISTS hikers (
    id                SERIAL PRIMARY KEY,
    hiker_code        TEXT UNIQUE NOT NULL,   -- contoh: "H01" -- harus match ID yang dikirim node LoRa
    full_name         TEXT,
    phone_number      TEXT,
    emergency_contact TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS hiking_sessions (
    id              SERIAL PRIMARY KEY,
    hiker_id        INTEGER NOT NULL REFERENCES hikers(id),
    trail_name      TEXT,
    checked_in_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    checked_out_at  TIMESTAMPTZ,
    status          TEXT NOT NULL DEFAULT 'active'  -- active | completed | emergency
);

CREATE TABLE IF NOT EXISTS alerts (
    id              SERIAL PRIMARY KEY,
    hiker_id        INTEGER NOT NULL REFERENCES hikers(id),
    alert_type      TEXT NOT NULL,                  -- STAGNANT | MANUAL_SOS | LOW_BATTERY
    status          TEXT NOT NULL DEFAULT 'ACTIVE', -- ACTIVE | ACKNOWLEDGED | RESOLVED
    triggered_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at     TIMESTAMPTZ,
    meta            JSONB
);
CREATE INDEX IF NOT EXISTS idx_alerts_hiker_status ON alerts (hiker_id, status);

-- Data posisi; location bernilai NULL jika paket tidak punya GPS fix.
-- Field radio mengikuti format CSV_DATA.
CREATE TABLE IF NOT EXISTS positions (
    hiker_id                INTEGER NOT NULL REFERENCES hikers(id),
    session_id              INTEGER REFERENCES hiking_sessions(id),
    location                POINT,
    elevation               DOUBLE PRECISION,
    hop_count               INTEGER,
    route_path              TEXT,
    sequence                BIGINT,
    rssi_dbm                SMALLINT,
    missing_since_previous  INTEGER,
    total_missing           INTEGER,
    satellites              SMALLINT,
    hdop                    DOUBLE PRECISION,
    battery_pct             DOUBLE PRECISION,
    recorded_at             TIMESTAMPTZ NOT NULL,                -- jam GPS node (bukan millis())
    received_at             TIMESTAMPTZ NOT NULL DEFAULT now()   -- waktu masuk DB
);
CREATE INDEX IF NOT EXISTS idx_positions_hiker_time ON positions (hiker_id, recorded_at DESC);

-- Jarak dua titik dalam meter dengan rumus Haversine.
CREATE OR REPLACE FUNCTION geo_dist_m(p1 point, p2 point) RETURNS float8 AS $$
    SELECT CASE WHEN p1 IS NULL OR p2 IS NULL THEN NULL ELSE
        2 * 6371008.8 * asin(least(1.0, sqrt(
            power(sin(radians((p2)[1] - (p1)[1]) / 2), 2) +
            cos(radians((p1)[1])) * cos(radians((p2)[1])) *
            power(sin(radians((p2)[0] - (p1)[0]) / 2), 2)
        )))
    END
$$ LANGUAGE sql IMMUTABLE;
"""

# Migrasi kolom location lama dari geography ke point.
MIGRATE_GEOGRAPHY_SQL = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = current_schema() AND table_name = 'positions'
                 AND column_name = 'location' AND udt_name = 'geography') THEN
        DROP INDEX IF EXISTS idx_positions_geo;
        ALTER TABLE positions ALTER COLUMN location TYPE point
            USING (CASE WHEN location IS NULL THEN NULL
                        ELSE point(ST_X(location::geometry), ST_Y(location::geometry)) END);
    END IF;
END $$;
"""

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sites (
    id          SERIAL PRIMARY KEY,
    name        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'processing',   -- processing | ready | error
    message     TEXT,
    is_active   BOOLEAN NOT NULL DEFAULT FALSE,
    dem_info    JSONB,                                 -- bounds, elevasi, resolusi, zoom tile
    base        JSONB,                                 -- {"lat":..,"lon":..}
    trail       JSONB NOT NULL DEFAULT '[]'::jsonb,    -- [[lat,lon],...]
    params      JSONB NOT NULL DEFAULT '{}'::jsonb,
    plan        JSONB,                                 -- hasil hitung relay terakhir
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS devices (
    id              SERIAL PRIMARY KEY,
    node_id         INTEGER UNIQUE NOT NULL,              -- node_id di firmware (1,2,3..) = H01,H02,..
    name            TEXT NOT NULL,                        -- node_name
    role            TEXT NOT NULL DEFAULT 'tracker',      -- tracker | relay | base
    config          JSONB NOT NULL DEFAULT '{}'::jsonb,   -- parameter radio/laporan
    config_version  INTEGER NOT NULL DEFAULT 1,           -- naik tiap config disimpan
    pushed_version  INTEGER NOT NULL DEFAULT 0,           -- versi terakhir yang dikonfirmasi sampai ke alat
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Posisi relay pada rencana lokasi, hanya untuk tampilan dashboard.
ALTER TABLE devices ADD COLUMN IF NOT EXISTS plan_slot INTEGER;
CREATE UNIQUE INDEX IF NOT EXISTS uq_devices_plan_slot ON devices (plan_slot) WHERE plan_slot IS NOT NULL;

-- Antrean konfigurasi yang dibaca bridge serial.
CREATE TABLE IF NOT EXISTS device_commands (
    id          SERIAL PRIMARY KEY,
    device_id   INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    payload     JSONB NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',          -- pending | sent | acked | failed
    error       TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_device_commands_status ON device_commands (status, id);

-- Data kontak dan status sesi pendakian.
ALTER TABLE hiking_sessions ADD COLUMN IF NOT EXISTS full_name TEXT;
ALTER TABLE hiking_sessions ADD COLUMN IF NOT EXISTS phone_number TEXT;
ALTER TABLE hiking_sessions ADD COLUMN IF NOT EXISTS emergency_contact TEXT;
-- TRUE jika sesi dibuat otomatis sebelum check-in.
ALTER TABLE hiking_sessions ADD COLUMN IF NOT EXISTS auto_opened BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE alerts ADD COLUMN IF NOT EXISTS session_id INTEGER REFERENCES hiking_sessions(id);

-- Jika data lama punya beberapa sesi aktif, pertahankan yang terbaru.
UPDATE hiking_sessions SET status = 'completed', checked_out_at = COALESCE(checked_out_at, now())
WHERE status = 'active'
  AND id NOT IN (SELECT MAX(id) FROM hiking_sessions WHERE status = 'active' GROUP BY hiker_id);

-- Satu pendaki hanya boleh punya satu sesi aktif.
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_session_per_hiker ON hiking_sessions (hiker_id) WHERE status = 'active';
CREATE INDEX IF NOT EXISTS idx_positions_session_time ON positions (session_id, recorded_at DESC);

-- Kaitkan posisi lama yang belum punya sesi; data terbaru tetap aktif.
DO $$
DECLARE r RECORD; sid INTEGER;
BEGIN
    FOR r IN
        SELECT hiker_id, MIN(recorded_at) AS t0, MAX(recorded_at) AS t1
        FROM positions WHERE session_id IS NULL GROUP BY hiker_id
    LOOP
        IF r.t1 > now() - interval '15 minutes'
           AND NOT EXISTS (SELECT 1 FROM hiking_sessions WHERE hiker_id = r.hiker_id AND status = 'active') THEN
            INSERT INTO hiking_sessions (hiker_id, trail_name, checked_in_at, status, auto_opened)
            VALUES (r.hiker_id, 'Dilanjutkan dari data sebelum fitur sesi', r.t0, 'active', TRUE)
            RETURNING id INTO sid;
        ELSE
            INSERT INTO hiking_sessions (hiker_id, trail_name, checked_in_at, checked_out_at, status, full_name)
            VALUES (r.hiker_id, 'Riwayat sebelum fitur sesi', r.t0, r.t1, 'completed',
                    (SELECT full_name FROM hikers WHERE id = r.hiker_id))
            RETURNING id INTO sid;
        END IF;
        UPDATE positions SET session_id = sid WHERE hiker_id = r.hiker_id AND session_id IS NULL;
        UPDATE alerts SET session_id = sid WHERE hiker_id = r.hiker_id AND session_id IS NULL;
    END LOOP;
END $$;

-- Kaitkan posisi baru ke sesi aktif atau buat sesi otomatis jika belum ada.
CREATE OR REPLACE FUNCTION assign_position_session() RETURNS trigger AS $$
DECLARE sid INTEGER;
BEGIN
    IF NEW.session_id IS NOT NULL THEN RETURN NEW; END IF;
    SELECT id INTO sid FROM hiking_sessions WHERE hiker_id = NEW.hiker_id AND status = 'active' LIMIT 1;
    IF sid IS NULL THEN
        INSERT INTO hiking_sessions (hiker_id, checked_in_at, status, auto_opened)
        VALUES (NEW.hiker_id, now(), 'active', TRUE)
        ON CONFLICT (hiker_id) WHERE status = 'active' DO NOTHING
        RETURNING id INTO sid;
        IF sid IS NULL THEN  -- keduluan insert lain di saat yang sama
            SELECT id INTO sid FROM hiking_sessions WHERE hiker_id = NEW.hiker_id AND status = 'active' LIMIT 1;
        END IF;
    END IF;
    NEW.session_id := sid;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_assign_session ON positions;
CREATE TRIGGER trg_assign_session BEFORE INSERT ON positions
    FOR EACH ROW EXECUTE FUNCTION assign_position_session();

-- Simpan paket tanpa GPS fix untuk PDR dan status lokasi terakhir.
ALTER TABLE positions ALTER COLUMN location DROP NOT NULL;
ALTER TABLE positions ADD COLUMN IF NOT EXISTS gps_valid BOOLEAN;        -- NULL = data lama (anggap valid kalau ada lokasi)
ALTER TABLE positions ADD COLUMN IF NOT EXISTS gps_flags TEXT;           -- mentah dari firmware, buat diselidiki
ALTER TABLE positions ADD COLUMN IF NOT EXISTS time_from_gps BOOLEAN NOT NULL DEFAULT FALSE;  -- recorded_at asli dari GPS? (syarat hitung latency)
ALTER TABLE positions ADD COLUMN IF NOT EXISTS speed_kph REAL;           -- speed_kph dari CSV_DATA (NULL = bit SpeedValid tidak di-set)
ALTER TABLE positions ADD COLUMN IF NOT EXISTS rtt_ms INTEGER;           -- RTT diukur pendaki, dari baris CSV_TIMING (NULL = laporan tidak sampai)
ALTER TABLE positions ADD COLUMN IF NOT EXISTS sos BOOLEAN NOT NULL DEFAULT FALSE;  -- tombol SOS pendaki aktif saat paket ini dikirim (field ke-20 CSV_DATA)
ALTER TABLE positions ADD COLUMN IF NOT EXISTS serial_read_at TIMESTAMPTZ;  -- saat baris serial DIBACA laptop (received_at = saat masuk DB); NULL = data lama

-- Sertakan session_id agar dashboard bisa mendeteksi pergantian sesi.
CREATE OR REPLACE FUNCTION notify_position_insert() RETURNS trigger AS $$
DECLARE
    v_hiker_code TEXT;
BEGIN
    SELECT hiker_code INTO v_hiker_code FROM hikers WHERE id = NEW.hiker_id;
    PERFORM pg_notify(
        'position_updates',
        json_build_object(
            'hiker_code', v_hiker_code,
            'session_id', NEW.session_id,
            'lat', (NEW.location)[1],
            'lon', (NEW.location)[0],
            'elevation', NEW.elevation,
            'battery_pct', NEW.battery_pct,
            'hop_count', NEW.hop_count,
            'route_path', NEW.route_path,
            'rssi_dbm', NEW.rssi_dbm,
            'satellites', NEW.satellites,
            'hdop', NEW.hdop,
            'gps_valid', NEW.gps_valid,
            'sos', NEW.sos,
            'recorded_at', NEW.recorded_at,
            'time_from_gps', NEW.time_from_gps,
            'serial_read_at', NEW.serial_read_at,
            'received_at', NEW.received_at
        )::text
    );
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_notify_position ON positions;
CREATE TRIGGER trg_notify_position
    AFTER INSERT ON positions
    FOR EACH ROW EXECUTE FUNCTION notify_position_insert();

-- Tolak paket ganda berdasarkan pendaki, urutan, waktu, dan status SOS.
-- Jika data lama punya duplikat, indeks tidak dibuat; jalankan scripts/dedupe_positions.py.
DO $$
BEGIN
    CREATE UNIQUE INDEX IF NOT EXISTS uq_positions_packet ON positions (hiker_id, sequence, recorded_at, sos);
EXCEPTION WHEN unique_violation THEN
    RAISE WARNING 'uq_positions_packet belum dibuat: ada paket ganda lama';
END $$;
"""


# Data pendukung dari base: baterai relay, RSSI per hop, dan reboot node.
RELAY_STATUS_SQL = """
CREATE TABLE IF NOT EXISTS relay_status (
    id             BIGSERIAL PRIMARY KEY,
    relay_id       INTEGER NOT NULL,              -- RELAY_ID di firmware (mis. 101)
    boot_id        BIGINT,
    sequence       BIGINT,
    battery_pct    SMALLINT,                      -- NULL = sensor tidak OK (lihat gauge_state)
    volts          DOUBLE PRECISION,
    gauge_state    TEXT NOT NULL,                 -- OK | NO_DEVICE | IO_ERROR | INVALID | STALE | WARMING_UP | UNKNOWN
    sample_age_ms  BIGINT,
    route_path     TEXT,
    hop_count      INTEGER,
    rssi_dbm       INTEGER,
    received_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_relay_status_relay_time ON relay_status (relay_id, received_at DESC);

CREATE TABLE IF NOT EXISTS link_hops (
    id           BIGSERIAL PRIMARY KEY,
    node_id      INTEGER NOT NULL,                -- pendaki
    boot_id      BIGINT,
    sequence     BIGINT,
    hops         JSONB NOT NULL,                  -- [{"relay_id":101,"rssi_dbm":-87}, ...] urutan pendaki -> base
    received_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_link_hops_node_time ON link_hops (node_id, received_at DESC);

CREATE TABLE IF NOT EXISTS node_boots (
    id           BIGSERIAL PRIMARY KEY,
    node_id      INTEGER NOT NULL,
    boot_id      BIGINT NOT NULL,
    received_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_node_boots_node_time ON node_boots (node_id, received_at DESC);
"""


async def packet_index_exists(conn) -> bool:
    """Apakah indeks anti-paket-ganda (uq_positions_packet) sudah ada. False = DB lama masih berisi paket ganda (lihat scripts/dedupe_positions.py)."""
    return bool(await conn.fetchval("SELECT 1 FROM pg_indexes WHERE indexname = 'uq_positions_packet'"))


async def _try_timescale(conn) -> bool:
    """Opsional: jadikan positions hypertable kalau TimescaleDB tersedia. Tidak pernah fatal."""
    try:
        if not await conn.fetchval("SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb'"):
            return False
        await conn.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
        await conn.execute(
            "SELECT create_hypertable('positions', 'recorded_at', if_not_exists => TRUE, migrate_data => TRUE)"
        )
        return True
    except Exception as exc:  # noqa: BLE001 - extension bukan syarat; lanjut sebagai tabel biasa
        log.warning("TimescaleDB tersedia tapi gagal dipakai (%s); lanjut tanpa hypertable.", exc)
        return False


async def ensure_schema(conn) -> bool:
    """Buat/migrasi skema. Return True kalau positions berjalan sebagai hypertable TimescaleDB."""
    await conn.execute(BASE_SQL)
    await conn.execute(MIGRATE_GEOGRAPHY_SQL)
    await conn.execute(SCHEMA_SQL)
    await conn.execute(RELAY_STATUS_SQL)
    if not await conn.fetchval("SELECT 1 FROM pg_indexes WHERE indexname = 'uq_positions_packet'"):
        log.warning("Indeks anti-paket-ganda (uq_positions_packet) belum ada karena data lama berisi paket ganda. "
                    "Paket baru tetap diterima apa adanya. Jalankan: python scripts/dedupe_positions.py --apply, lalu mulai ulang.")
    return await _try_timescale(conn)