# `ad-rtb-capacity-bench` — High-Concurrency Ad-Tech RTB & Budget Pacing Capacity Engineering (Harbor Benchmark)

An Ultra-Long-Horizon **Harbor** performance and capacity engineering benchmark task modeling a real-world **Ad-Tech Real-Time Bidding (RTB) & Budget Pacing** backend service across a **50,000-campaign** catalog under skewed (Zipfian) concurrent traffic.

## Security & Anti-Cheat Isolation

- The agent container (`environment/Dockerfile`) runs as a **non-root user (`bench`, UID 1000)** and contains **ONLY** `/app/workspace`, `/app/instruction.md`, and `/app/task.toml`.
- **`/tests`, `/solution`, and `/milestones` are NOT baked into the agent image.** They are mounted strictly read-only (`:ro`) only during grading/verification, preventing any agent from reading test assertions or copying the reference patch during a trial.

## Repository Structure

```text
.
├── task.toml                           # Harbor task manifest
├── instruction.md                      # Complete task specification & SLA targets
├── LICENSE                             # MIT License
├── LICENSE_AND_PROVENANCE.md           # Originality, desensitization, AI training grant & full SPDX inventory
├── environment/
│   ├── Dockerfile                      # Non-root offline Harbor agent container (Python 3.11 + SQLite WAL)
│   ├── docker-compose.yml              # Offline Harbor compose definition (network_mode: none, :ro mounts)
│   └── requirements.lock               # Exact pinned Python dependencies (all direct + transitive packages)
├── workspace/                          # Baseline (unoptimized) multi-module RTB service
│   ├── models.py                       # Shared domain dataclasses & Pydantic HTTP schemas
│   ├── dataset_generator.py            # Deterministic PRNG 50k campaign & Zipfian traffic generator
│   ├── targeting_index.py              # Baseline O(N) SQLite scan targeting module
│   ├── budget_ledger.py                # Baseline non-atomic SQLite budget ledger (overspend & dup bugs)
│   ├── freq_cap.py                     # Baseline unbounded memory-leaking frequency capper
│   ├── metrics_collector.py            # Baseline unbounded event-list telemetry collector
│   ├── bidding_engine.py               # RTBEngine orchestrator & FastAPI HTTP service
│   └── load_generator.py               # Concurrent throughput/latency/heap profiler
├── solution/
│   ├── solve.sh                        # Reference patch installer script
│   └── reference_patch/                # Full optimized modules (inverted index, sharded ledger, bounded LRU/ring)
├── tests/
│   ├── test.sh                         # Harbor standard verifier wrapper (calls run_eval.sh)
│   ├── run_eval.sh                     # Verifier entrypoint (pytest -p no:cacheprovider -> /logs/verifier/reward.txt)
│   ├── test_outputs.py                 # 10-test Harbor grading suite (correctness, concurrency, SLA, memory, anti-cheat)
│   ├── mutation_test.py                # 15-mutant semantic verification harness
│   └── anticheat_audit.py              # Static + runtime anti-cheat & non-root isolation audit
├── milestones/
│   ├── dependency_graph.mmd            # Mermaid DAG of M1..M5 milestones & sub-tasks
│   ├── checkpoints.json                # 5-stage milestone definitions, dependencies & telemetry schema
│   └── verify_milestones.py            # Automated M1..M5 checkpoint runner
└── reports/
    ├── mutation_report.json            # Real Docker-executed 15-mutant verification report (100% killed)
    ├── trial_run_log.json              # Machine-readable model trial trajectory (timestamps, waits, tokens)
    └── trial_run_and_anticheat.md      # Full model trial run log & anti-cheat audit report
```

## Quick Reproduction (Docker Harbor)

> **Build Context Note**: `environment/Dockerfile` builds from the repository root (`-f environment/Dockerfile .`) so `workspace/` is kept in a single canonical location without duplication inside `environment/`.

```bash
# 1. Cold-build Harbor agent image (pinned dependencies, non-root user, no tests/solution baked in)
docker build --no-cache -f environment/Dockerfile -t ad-rtb-bench .

# 2. Verify agent container isolation (non-root uid=1000, /tests and /solution absent)
docker run --rm --network none ad-rtb-bench bash -c 'id && test ! -e /tests && test ! -e /solution && echo ISOLATION_OK'

# 3. Verify empty submission (baseline) FAILS Harbor grading (expected exit code != 0, reward=0)
docker run --rm --network none -v "$PWD/tests:/tests:ro" ad-rtb-bench bash /tests/test.sh

# 4. Verify reference solution PASSES 100% of Harbor grading (expected exit code 0, reward=1)
docker run --rm --network none -v "$PWD/tests:/tests:ro" -v "$PWD/solution:/solution:ro" \
  ad-rtb-bench bash -c 'bash /solution/solve.sh && bash /tests/test.sh'

# 5. Run 15-mutant verification suite inside container (expected >=90% kill rate)
docker run --rm --network none -v "$PWD/tests:/tests:ro" -v "$PWD/solution:/solution:ro" \
  -v "$PWD/reports:/logs/verifier" ad-rtb-bench \
  python3 /tests/mutation_test.py --report /logs/verifier/mutation_report.json

# 6. Run milestone checkpoints & anti-cheat audit on reference solution
docker run --rm --network none -v "$PWD/tests:/tests:ro" -v "$PWD/solution:/solution:ro" \
  -v "$PWD/milestones:/milestones:ro" ad-rtb-bench \
  bash -c 'bash /solution/solve.sh && python3 /milestones/verify_milestones.py && python3 /tests/anticheat_audit.py'
```

## Provenance & Authorization

100% original code and deterministically generated synthetic data (`workspace/dataset_generator.py`). Contains zero real production data, PII, or credentials. Licensed under MIT with explicit grant for AI model training, evaluation, benchmarking, and derivative adaptation (see `LICENSE_AND_PROVENANCE.md`).
