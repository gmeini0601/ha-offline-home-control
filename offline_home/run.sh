#!/usr/bin/env bash
set -euo pipefail

export DATA_DIR="${DATA_DIR:-/data}"
mkdir -p "${DATA_DIR}"

LOG_LEVEL="${LOG_LEVEL:-info}"

if [ -f "${DATA_DIR}/options.json" ]; then
  PARSED_LEVEL="$(python3 -c '
import json, os
try:
    path = os.path.join(os.environ.get("DATA_DIR", "/data"), "options.json")
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    lvl = str(data.get("log_level", "info")).strip().lower()
    if lvl in {"debug", "info", "warning", "error", "critical"}:
        print(lvl)
except Exception:
    pass
' 2>/dev/null || true)"
  if [ -n "${PARSED_LEVEL}" ]; then
    LOG_LEVEL="${PARSED_LEVEL}"
  fi
fi

echo "[Offline Home Control] Starte Server auf Port 8099 (Log-Level: ${LOG_LEVEL}, Daten: ${DATA_DIR})..."

exec uvicorn app.main:app \
  --host 0.0.0.0 \
  --port 8099 \
  --log-level "${LOG_LEVEL}" \
  --proxy-headers \
  --forwarded-allow-ips="*" \
  --ws-ping-interval 25 \
  --ws-ping-timeout 25
