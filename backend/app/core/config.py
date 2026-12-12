from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "postgresql://silacak:silacak@localhost:5432/silacak"

    # Pengaturan lama ini dipertahankan agar .env lama tetap terbaca.
    stagnant_window_minutes: int = 180
    stagnant_radius_m: float = 50.0
    stagnant_check_interval_minutes: int = 2

    # Ambang diam berbeda untuk pendaki di dalam dan di luar koridor jalur.
    stagnant_perimeter_m: float = 50.0
    stagnant_window_inside_minutes: int = 480
    stagnant_window_outside_minutes: int = 240

    # Jumlah paket berturut-turut di luar koridor sebelum peringatan aktif.
    offtrail_debounce_packets: int = 3

    # Lama simpan sesi yang selesai dalam hari; 0 berarti tidak dihapus.
    data_retention_days: int = 0

    # Folder DEM, tile peta, dan log serial.
    data_dir: str = "/app/data"

    # Folder hasil build frontend; kosong berarti hanya API yang disajikan.
    frontend_dir: str | None = None

    # Port serial: off, auto, atau nama port tertentu.
    serial_port: str = "off"
    serial_baud: int = 115200
    serial_no_ack: bool = False   # firmware belum membalas CFG_ACK; True = anggap 'acked' begitu ditulis
    # Aktifkan hanya jika firmware base sudah mendukung CFG dan CFG_ACK.
    firmware_supports_cfg: bool = False
    raw_log: bool = True          # Simpan baris CSV_DATA mentah di data_dir/raw/.

    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://localhost:8080",
    ]

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")


settings = Settings()
