#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PATCH_DIR="${SCRIPT_DIR}/reference_patch"
TARGET_DIR="/app/workspace"

if [ ! -d "${TARGET_DIR}" ]; then
  TARGET_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)/workspace"
fi

echo "[solve.sh] Applying reference optimization patch from ${PATCH_DIR} -> ${TARGET_DIR}"
for f in targeting_index.py budget_ledger.py freq_cap.py metrics_collector.py bidding_engine.py; do
  cp "${PATCH_DIR}/${f}" "${TARGET_DIR}/${f}"
  echo "  patched ${f}"
done

echo "[solve.sh] Reference solution applied cleanly."
