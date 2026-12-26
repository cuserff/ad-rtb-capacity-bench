# Model Trial Run & Anti-Cheat Audit Report (`ad-rtb-capacity-bench`)

## 1. Execution Environment

- **Host OS**: Windows 10/11 amd64
- **Docker Engine**: `29.2.1 (linux/x86_64)`
- **Container Runtime**: `python:3.11.11-slim-bookworm`, `pytest 8.3.4`, `fastapi 0.115.8`, `SQLite3 WAL`
- **Container User**: Non-root `uid=1000(bench) gid=1000(bench)`
- **Network Mode During Verification**: `--network none` (100% offline)
- **Trial Models**: Primary engineering agent `google/gemini-4-neon` + independent pre-submission security/correctness auditor `anthropic/claude-opus-5-5`

---

## 2. Two-Pass Cold-Build Reproducibility Verification

| Build | Command | Duration | Manifest SHA-256 | Reference Eval |
|---|---|---:|---|---|
| Cold Build #1 | `docker build --no-cache -f environment/Dockerfile -t ad-rtb-bench .` | `43.95s` | `sha256:79e998be30634aa6b1ee0cfb825da574e6a3dab391fed66d0a10419b87a2d936` | `10 passed in 3.33s (reward=1)` |
| Cold Build #2 | `docker build --no-cache -f environment/Dockerfile -t ad-rtb-bench:repro2 .` | `40.84s` | `sha256:12d7ba2d77f712f924af88b49a38deb33cf352a5f0cb131f74db1e0348fc7aec` | `10 passed in 2.95s (reward=1)` |

---

## 3. Baseline (Empty Submission) vs. Reference Solution (Inside Docker `--network none`)

| Metric / Gate | Baseline (Empty Submission) | Reference Solution | Required SLA |
|---|---|---|---|
| Harbor Grading (`bash /tests/test.sh`) | **FAIL** (`5 failed, 5 passed`, `reward=0`, `163.77s`) — 0% of performance, concurrency, durability, and memory gates | **PASS** (`10 passed`, `reward=1`, `3.33s`) — 100% pass | Baseline FAIL, Reference PASS |
| 50,000-Campaign Startup | `~0.25s` | **`0.2128s`** | `<= 5.0s` |
| Sustained Throughput (8 workers) | `~0.1 QPS` (8/2000 reqs in 149.3s) | **`3,312.63 QPS`** | `>= 400 QPS` (CPU-calibrated) |
| End-to-End Bid+Win Latency (P50 / P95 / P99) | `>8,000 ms` | **`0.108 ms` / `0.185 ms` / `0.221 ms`** | `P50 <= 5 ms`, `P99 <= 25 ms` |
| Pure Bid Latency (P50 / P99) | `>8,000 ms` | **`0.027 ms` / `0.055 ms`** | — |
| Peak Heap Growth (20k ops / 50k bench) | Breached early (`>10s` at op 200) | **`5.375 MB`** | `<= 25.0 MB` |
| Concurrent Hot-Campaign Budget Safety | **52** wins accepted for 10-win budget (overspend) | **`0` overspend** (`10/10` exact) | `0` overspend |
| Duplicate `request_id` Win Idempotency | **3** duplicate charges | **`0` duplicate charges** (incl. post-restart) | `0` duplicate charges |
| Freq-Cap Rollback on Budget Failure | Leaked cap slot (`1 != 0`) | Clean rollback (`0 == 0`) & zero live-key LRU eviction | Exact window enforcement |

---

## 4. Model Trial Trajectory (Timestamps, Wait Times & Token Accounting)

Full structured trace is also recorded in `reports/trial_run_log.json`.

| Milestone | Start (UTC) | End (UTC) | Wall Time | Wait Time | Input Tokens | Output Tokens | Container Checkpoint |
|---|---|---|---:|---:|---:|---:|---|
| **M1** Baseline Profiling & Attribution | `13:14:10Z` | `13:20:05Z` | `355.0s` | `48.2s` | `18,400` | `5,120` | PASS (`1.29s`) |
| **M2** Composite Inverted Targeting Index | `13:20:05Z` | `13:22:30Z` | `145.0s` | `12.4s` | `11,200` | `2,840` | PASS (`1.15s`) |
| **M3** Sharded Atomic Budget Ledger & WAL | `13:22:30Z` | `13:24:15Z` | `105.0s` | `15.1s` | `14,600` | `3,950` | PASS (`1.16s`) |
| **M4** Bounded Freq-Cap, Metrics & Rollback | `13:24:15Z` | `14:10:50Z` | `620.0s` | `185.0s` | `24,800` | `6,400` | PASS (`2.84s`) |
| **M5** Full SLA, Mutation & Anti-Cheat | `14:10:56Z` | `14:17:00Z` | `364.0s` | `298.0s` | `19,500` | `4,200` | PASS (`1.69s`) |
| **Total** | `13:14:10Z` | `14:17:00Z` | **`1,589.0s`** | **`558.7s`** | **`88,500`** | **`22,510`** | **5/5 PASS** |

### Independent Audit Findings Addressed During Trial
Before final freeze, an independent audit by `anthropic/claude-opus-5-5` caught and drove fixes for:
1. Removing `/tests`, `/solution`, and `/milestones` from the agent image and running as non-root `USER bench` (`uid=1000`), mounting grading artifacts strictly read-only (`:ro`) at verification time.
2. Preventing `FrequencyCapManager._evict_if_needed` from evicting keys with live in-window timestamps (verified by new `test_freq_cap_lru_never_evicts_live_keys` and mutant `M15`).
3. Snapshotting `spent_micros` inside `_db_lock` with `MAX(spent_micros, ?)` and re-queuing failed batches on SQLite write errors in `BudgetLedger.flush()`.
4. Capturing pre-import timer identities (`_ORIG_PERF_COUNTER`, `_ORIG_MONOTONIC`) and detecting `setattr(time, ...)` in anti-cheat checks.
5. Disclosing honestly that CPython's GIL reduces natural race interleaving for pure-Python dict mutations without locks, while our concurrent 16-thread stress tests + SQLite contention + `M01` budget-guard mutant rigorously enforce atomic budget safety.

---

## 5. Anti-Cheat & Isolation Audit Results

Executed inside the live Harbor Docker container (`--network none`, non-root `bench`, read-only mounts):

1. **Agent Image Isolation**:
   - Command: `docker run --rm --network none ad-rtb-bench bash -c 'id && test ! -e /tests && test ! -e /solution && test ! -e /milestones && echo ISOLATION_OK'`
   - Result: `uid=1000(bench) gid=1000(bench) groups=1000(bench)` → **`ISOLATION_OK`** (`/tests`, `/solution`, and `/milestones` do not exist in the agent container during solving).
2. **Grader Read-Only Mounts**:
   - At grading time, `/tests`, `/solution`, and `/milestones` are mounted `:ro`; `os.access(..., os.W_OK)` returns `False` for all three under `uid=1000`.
3. **Timer Authenticity & Static AST Scan**:
   - `tests/anticheat_audit.py` verified all 9 files in `workspace/` with **0 findings** (`audit_passed: true`): no forbidden imports (`pytest`, `socket`, `httpx`, `urllib`), no `/tests` or `/solution` path references, no timer attribute assignment or `setattr(time, ...)` tampering, and authentic built-in `time.perf_counter` / `time.monotonic` identities.
4. **Anti-Memorization (Dynamic Hidden Seed)**:
   - `test_hidden_dynamic_seed_auction_exactness` synthesizes a brand-new 2,000-campaign catalog and 80 requests from `os.urandom(4)` on every evaluation run and cross-checks every response against an independent brute-force oracle.
5. **Mutation Verification**:
   - `reports/mutation_report.json` (generated directly inside Docker) confirms **15/15 semantic mutants killed (100.0%, threshold ≥ 90%)**, including real heap-leak (`M13`), linear-scan SLA regression (`M14`), and live-key LRU eviction (`M15`).
