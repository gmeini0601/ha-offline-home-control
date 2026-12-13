#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
OUT_EXE="${ROOT_DIR}/offline_home/app/static/OfflineHome.exe"

cd "${SCRIPT_DIR}"

# Regenerate icon & resource object if rsrc is installed and inputs are newer
if command -v rsrc >/dev/null 2>&1 || [ -x "${HOME}/go/bin/rsrc" ]; then
  RSRC_BIN="$(command -v rsrc || echo "${HOME}/go/bin/rsrc")"
  "${RSRC_BIN}" \
    -arch amd64 \
    -ico "${SCRIPT_DIR}/app.ico" \
    -manifest "${SCRIPT_DIR}/OfflineHome.exe.manifest" \
    -o "${SCRIPT_DIR}/rsrc_windows_amd64.syso"
fi

GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go mod tidy
GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build \
  -trimpath \
  -ldflags="-s -w -H windowsgui" \
  -o "${OUT_EXE}" \
  .

ls -lh "${OUT_EXE}"
file "${OUT_EXE}"
