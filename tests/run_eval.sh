#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="${VERIFIER_LOG_DIR:-/logs/verifier}"
mkdir -p "${LOG_DIR}"

echo "[run_eval.sh] Starting Harbor evaluation suite at $(date -u +%Y-%m-%dT%H:%M:%SZ)"
python3 -m pytest -p no:cacheprovider -v --tb=short "${SCRIPT_DIR}/test_outputs.py"
RC=$?

if [ "${RC}" -eq 0 ]; then
  echo "1" > "${LOG_DIR}/reward.txt"
  echo "[run_eval.sh] RESULT: PASS (reward=1)"
else
  echo "0" > "${LOG_DIR}/reward.txt"
  echo "[run_eval.sh] RESULT: FAIL (reward=0, exit=${RC})"
fi

exit "${RC}"
