#!/usr/bin/env bash
set -euo pipefail

export DATA_DIR="${DATA_DIR:-/data}"
mkdir -p "${DATA_DIR}"

echo "[Offline Home Control] Starte Server auf Port 8099 (Datenverzeichnis: ${DATA_DIR})..."

exec uvicorn app.main:app \
    --host 0.0.0.0 \
    --port 8099 \
    --proxy-headers \
    --forwarded-allow-ips="*" \
    --ws-ping-interval 25 \
    --ws-ping-timeout 25
