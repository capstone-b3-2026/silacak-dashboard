# Tambahkan TimescaleDB ke image resmi PostgreSQL.
FROM postgres:16-bookworm

RUN apt-get update && apt-get install -y --no-install-recommends \
        gnupg lsb-release ca-certificates curl \
        postgresql-16-postgis-3 \
        postgresql-16-postgis-3-scripts \
    && echo "deb https://packagecloud.io/timescale/timescaledb/debian/ $(lsb_release -c -s) main" \
        > /etc/apt/sources.list.d/timescaledb.list \
    && curl -fsSL https://packagecloud.io/timescale/timescaledb/gpgkey | gpg --dearmor -o /etc/apt/trusted.gpg.d/timescaledb.gpg \
    && apt-get update \
    && apt-get install -y --no-install-recommends timescaledb-2-postgresql-16 \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# Pasang PostGIS saat database pertama kali dibuat.
RUN mkdir -p /docker-entrypoint-initdb.d \
    && echo 'CREATE EXTENSION IF NOT EXISTS postgis;' > /docker-entrypoint-initdb.d/10_postgis.sql \
    && echo 'CREATE EXTENSION IF NOT EXISTS postgis_topology;' >> /docker-entrypoint-initdb.d/10_postgis.sql

# TimescaleDB perlu dimuat sebelum extension digunakan.
RUN echo "shared_preload_libraries = 'timescaledb'" >> /usr/share/postgresql/postgresql.conf.sample