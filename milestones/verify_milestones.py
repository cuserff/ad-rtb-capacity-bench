"""Automated Milestone Checkpoint Verifier for M1..M5."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import Any, Dict, List


CHECKPOINT_TESTS = [
    ("M1", "Baseline Profiling & Bottleneck Attribution", ["tests/test_outputs.py::test_timer_integrity_anticheat"]),
    (
        "M2",
        "Composite Inverted Targeting Index",
        [
            "tests/test_outputs.py::test_auction_ranking_and_second_price_clearing",
            "tests/test_outputs.py::test_hidden_dynamic_seed_auction_exactness",
        ],
    ),
    (
        "M3",
        "Sharded Atomic Budget Ledger & WAL Persistence",
        [
            "tests/test_outputs.py::test_concurrent_zero_overspend_and_deactivation",
            "tests/test_outputs.py::test_idempotent_win_settlement_and_restart_durability",
        ],
    ),
    (
        "M4",
        "Bounded Freq-Cap, Metrics & Coupled Rollback",
        [
            "tests/test_outputs.py::test_frequency_cap_concurrency_window_expiry_and_rollback",
            "tests/test_outputs.py::test_freq_cap_lru_never_evicts_live_keys",
            "tests/test_outputs.py::test_bounded_memory_growth_under_20k_ops",
        ],
    ),
    (
        "M5",
        "End-to-End Capacity SLA & HTTP Verification",
        [
            "tests/test_outputs.py::test_fastapi_http_endpoints_end_to_end",
            "tests/test_outputs.py::test_50k_catalog_throughput_and_tail_latency_sla",
        ],
    ),
]


def verify_all(root_dir: str) -> Dict[str, Any]:
    results: List[Dict[str, Any]] = []
    tests_base = "/tests/test_outputs.py" if os.path.isfile("/tests/test_outputs.py") else os.path.join(root_dir, "tests", "test_outputs.py")

    for mid, title, node_specs in CHECKPOINT_TESTS:
        resolved = [spec.replace("tests/test_outputs.py", tests_base) for spec in node_specs]
        t0 = time.perf_counter()
        started_utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", *resolved],
            cwd=root_dir,
            capture_output=True,
            text=True,
        )
        elapsed = round(time.perf_counter() - t0, 3)
        passed = proc.returncode == 0
        print(f"[{'PASS' if passed else 'FAIL'}] {mid} ({elapsed:.2f}s) - {title}")
        results.append(
            {
                "milestone_id": mid,
                "title": title,
                "started_at_utc": started_utc,
                "elapsed_sec": elapsed,
                "passed": passed,
                "exit_code": proc.returncode,
                "tests": node_specs,
            }
        )

    return {
        "verified_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "all_passed": all(r["passed"] for r in results),
        "checkpoints": results,
    }


if __name__ == "__main__":
    root = "/app" if os.path.isdir("/app/workspace") else os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    out = verify_all(root)
    print(json.dumps(out, indent=2, ensure_ascii=False))
    sys.exit(0 if out["all_passed"] else 1)
