"""Mutation Testing Harness for ad-rtb-capacity-bench (14 semantic mutants).

Applies each semantic mutant to an isolated copy of the reference solution and runs
tests/test_outputs.py to verify that the grading suite kills >= 90% of mutants.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from typing import Callable, List, Dict, Any


@dataclass
class Mutant:
    id: str
    target_file: str
    category: str
    description: str
    apply: Callable[[str], str]


def _replace_once(src: str, old: str, new: str) -> str:
    if old not in src:
        raise ValueError(f"Pattern not found for mutation: {old!r}")
    return src.replace(old, new, 1)


MUTANTS: List[Mutant] = [
    Mutant(
        id="M01_overspend_no_budget_guard",
        target_file="budget_ledger.py",
        category="budget_safety",
        description="Removes remaining budget sufficiency check during win settlement (allows overspend).",
        apply=lambda s: _replace_once(
            s,
            "if (budget - spent) < price_micros:",
            "if False and (budget - spent) < price_micros:",
        ),
    ),
    Mutant(
        id="M02_skip_idempotency_claim",
        target_file="budget_ledger.py",
        category="idempotency",
        description="Makes claim_request_id always return True (allows duplicate win double-charging).",
        apply=lambda s: _replace_once(
            s,
            "if request_id in self._settled_requests:\n                return False",
            "if False and request_id in self._settled_requests:\n                return False",
        ),
    ),
    Mutant(
        id="M03_noop_wal_flush",
        target_file="budget_ledger.py",
        category="durability",
        description="Makes BudgetLedger.flush() a no-op (loses settled spend across restarts).",
        apply=lambda s: _replace_once(
            s,
            "def flush(self) -> None:\n        with self._pending_lock:",
            "def flush(self) -> None:\n        return\n        with self._pending_lock:",
        ),
    ),
    Mutant(
        id="M04_skip_restart_settled_load",
        target_file="budget_ledger.py",
        category="durability_idempotency",
        description="Skips loading settled_wins on startup (breaks post-restart idempotency).",
        apply=lambda s: _replace_once(
            s,
            "self._settled_requests.add(req_id)",
            "pass  # mutant: skip loading settled_wins",
        ),
    ),
    Mutant(
        id="M05_wrong_ecpm_sort_order",
        target_file="targeting_index.py",
        category="auction_correctness",
        description="Sorts targeting buckets ascending instead of descending eCPM (picks lowest bid).",
        apply=lambda s: _replace_once(
            s,
            "bucket.sort(key=lambda c: (-c.bid_cpm_micros, c.campaign_id))",
            "bucket.sort(key=lambda c: (c.bid_cpm_micros, c.campaign_id))",
        ),
    ),
    Mutant(
        id="M06_ignore_floor_price",
        target_file="targeting_index.py",
        category="auction_correctness",
        description="Removes floor_cpm_micros check in TargetingIndex (bids below reserve floor).",
        apply=lambda s: _replace_once(
            s,
            "if c.bid_cpm_micros < floor:\n                break",
            "if False and c.bid_cpm_micros < floor:\n                break",
        ),
    ),
    Mutant(
        id="M07_wrong_tie_break",
        target_file="targeting_index.py",
        category="auction_correctness",
        description="Breaks deterministic smallest-campaign_id tie-break by sorting largest ID first.",
        apply=lambda s: _replace_once(
            s,
            "bucket.sort(key=lambda c: (-c.bid_cpm_micros, c.campaign_id))",
            "bucket.sort(key=lambda c: (-c.bid_cpm_micros, -c.campaign_id))",
        ),
    ),
    Mutant(
        id="M08_first_price_instead_of_second_price",
        target_file="bidding_engine.py",
        category="pricing_correctness",
        description="Always charges winner's full bid instead of second-price / 85% clearing price.",
        apply=lambda s: _replace_once(
            s,
            "raw = max(floor_cpm_micros, int(winner.bid_cpm_micros * 0.85))",
            "raw = winner.bid_cpm_micros",
        ),
    ),
    Mutant(
        id="M09_no_exhausted_deactivation",
        target_file="bidding_engine.py",
        category="budget_index_coupling",
        description="Disables budget guard & deactivation coupling so exhausted campaign stays eligible.",
        apply=lambda s: _replace_once(
            s,
            "has_budget=self.ledger.has_sufficient_budget,",
            "has_budget=lambda cid, req: True,",
        ).replace(
            "self.index.deactivate_campaign(campaign.campaign_id)",
            "pass  # mutant: no deactivation",
        ),
    ),
    Mutant(
        id="M10_freq_cap_off_by_one",
        target_file="freq_cap.py",
        category="freq_cap_safety",
        description="Off-by-one bug allowing freq_cap_limit + 1 impressions in rolling window.",
        apply=lambda s: _replace_once(
            s,
            "if len(dq) >= limit:",
            "if len(dq) > limit:",
        ),
    ),
    Mutant(
        id="M11_freq_cap_no_window_expiry",
        target_file="freq_cap.py",
        category="freq_cap_correctness",
        description="Disables sliding-window timestamp pruning (capped users never recover eligibility).",
        apply=lambda s: _replace_once(
            s,
            "while dq and dq[0] <= cutoff:\n            dq.popleft()",
            "return  # mutant: never expire old timestamps",
        ),
    ),
    Mutant(
        id="M12_freq_cap_no_rollback_on_budget_fail",
        target_file="bidding_engine.py",
        category="coupled_rollback",
        description="Skips freq_cap.rollback_record when budget deduction fails (corrupts user cap).",
        apply=lambda s: _replace_once(
            s,
            "self.freq_cap.rollback_record(notice.user_id, campaign.campaign_id, now_ts)",
            "pass  # mutant: skip freq cap rollback",
        ),
    ),
    Mutant(
        id="M13_unbounded_metrics_heap_leak",
        target_file="metrics_collector.py",
        category="memory_capacity",
        description="Re-introduces unbounded raw event list retention in MetricsCollector (breaches 25 MB heap cap).",
        apply=lambda s: _replace_once(
            s,
            "self.total_spend_micros = 0",
            "self.total_spend_micros = 0\n        self._leaked_events = []",
        ).replace(
            "if self._ring_count < self.max_samples:",
            "self._leaked_events.append({'id': request_id, 'payload': ('trace_' + request_id) * 180})\n            if self._ring_count < self.max_samples:",
            1,
        ),
    ),
    Mutant(
        id="M14_linear_scan_performance_regression",
        target_file="targeting_index.py",
        category="performance_sla",
        description="Replaces O(1) slice lookup with full sorted 50k campaign scan (breaks QPS & P99 SLA).",
        apply=lambda s: _replace_once(
            s,
            "bucket = self._buckets.get((request.geo, request.device, request.category))",
            "bucket = sorted([c for c in self._by_id.values() if c.geo == request.geo and c.device == request.device and c.category == request.category], key=lambda c: (-c.bid_cpm_micros, c.campaign_id))",
        ),
    ),
    Mutant(
        id="M15_freq_cap_lru_evicts_live_keys",
        target_file="freq_cap.py",
        category="freq_cap_memory_coupling",
        description="Evicts live in-window keys during LRU cap enforcement (breaks exact frequency capping under flood).",
        apply=lambda s: _replace_once(
            s,
            "shard.move_to_end(old_key)",
            "shard.popitem(last=False)",
        ),
    ),
]


def run_mutation_suite(repo_root: str, report_out: str) -> Dict[str, Any]:
    workspace_src = os.path.join(repo_root, "workspace")
    patch_src = (
        "/solution/reference_patch"
        if os.path.isdir("/solution/reference_patch")
        else os.path.join(repo_root, "solution", "reference_patch")
    )
    tests_src = (
        "/tests/test_outputs.py"
        if os.path.isfile("/tests/test_outputs.py")
        else os.path.join(repo_root, "tests", "test_outputs.py")
    )

    results: List[Dict[str, Any]] = []
    killed = 0
    started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    t_suite0 = time.perf_counter()

    for m in MUTANTS:
        with tempfile.TemporaryDirectory(prefix=f"mut_{m.id}_") as tmp:
            ws_dir = os.path.join(tmp, "workspace")
            shutil.copytree(workspace_src, ws_dir)
            # Overlay reference patch first
            for fname in os.listdir(patch_src):
                if fname.endswith(".py"):
                    shutil.copy2(os.path.join(patch_src, fname), os.path.join(ws_dir, fname))

            target_path = os.path.join(ws_dir, m.target_file)
            with open(target_path, "r", encoding="utf-8") as f:
                original = f.read()
            mutated = m.apply(original)
            with open(target_path, "w", encoding="utf-8") as f:
                f.write(mutated)

            env = os.environ.copy()
            env["PYTHONPATH"] = tmp
            t0 = time.perf_counter()
            try:
                proc = subprocess.run(
                    [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "-x", tests_src],
                    cwd=tmp,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=180,
                )
                elapsed = round(time.perf_counter() - t0, 3)
                rc = proc.returncode
                is_killed = rc != 0
                combined = proc.stdout + "\n" + proc.stderr
            except subprocess.TimeoutExpired:
                elapsed = round(time.perf_counter() - t0, 3)
                rc = -9
                is_killed = True
                combined = "TimeoutExpired: mutant exceeded 180s evaluation timeout"

            if is_killed:
                killed += 1

            summary_line = ""
            for line in combined.splitlines():
                if "FAILED" in line or "AssertionError" in line or "Failed:" in line or "TimeoutExpired" in line or "Error" in line:
                    summary_line = line.strip()[:200]
                    break

            status = "KILLED" if is_killed else "SURVIVED"
            print(f"[{status:8s}] {m.id:42s} ({elapsed:5.2f}s) {summary_line}")
            results.append(
                {
                    "id": m.id,
                    "target_file": m.target_file,
                    "category": m.category,
                    "description": m.description,
                    "status": status,
                    "exit_code": rc,
                    "elapsed_sec": elapsed,
                    "failure_evidence": summary_line,
                }
            )

    total = len(MUTANTS)
    kill_rate = round(killed / total, 4) if total else 0.0
    report = {
        "benchmark": "ad-rtb-capacity-bench",
        "started_at_utc": started_at,
        "total_elapsed_sec": round(time.perf_counter() - t_suite0, 3),
        "total_mutants": total,
        "killed": killed,
        "survived": total - killed,
        "kill_rate": kill_rate,
        "threshold_required": 0.90,
        "passed_threshold": kill_rate >= 0.90,
        "mutants": results,
    }

    os.makedirs(os.path.dirname(os.path.abspath(report_out)), exist_ok=True)
    with open(report_out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    print(
        f"\nMutation testing summary: {killed}/{total} killed ({kill_rate * 100:.1f}%), "
        f"threshold >= 90.0% -> {'PASS' if report['passed_threshold'] else 'FAIL'}"
    )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run 14-mutant verification suite.")
    default_root = "/app" if os.path.isdir("/app/workspace") else os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    parser.add_argument("--root", default=default_root)
    default_report = (
        "/logs/verifier/mutation_report.json"
        if os.path.isdir("/logs/verifier") and not os.path.isdir(os.path.join(default_root, "reports"))
        else os.path.join(default_root, "reports", "mutation_report.json")
    )
    parser.add_argument("--report", default=default_report)
    args = parser.parse_args()
    rep = run_mutation_suite(args.root, args.report)
    sys.exit(0 if rep["passed_threshold"] else 1)
