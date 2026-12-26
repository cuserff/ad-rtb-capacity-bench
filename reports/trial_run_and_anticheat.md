# Model Trial Run & Anti-Cheat Audit Report (`ad-rtb-capacity-bench`)

## 1. Execution Environment

- **Host OS**: Windows 10/11 amd64
- **Docker Engine**: `29.2.1 (linux/x86_64)`
- **Container Runtime**: `python:3.11.11-slim-bookworm`, `SQLite 3.40.1`, `pytest 8.3.4`, `fastapi 0.115.8`
- **Container User**: Non-root `uid=1000(bench) gid=1000(bench)`
- **Network Mode During Verification**: `--network none` (100% offline)
- **Trial Models**: Primary engineering agent `google/gemini-4-neon` + independent pre-submission security/correctness auditor `anthropic/claude-opus-5-5`

---

## 2. Two-Pass Cold-Build Dependency & Functional Reproducibility Verification

Both independent `--no-cache` cold builds installed the exact locked dependency graph from `environment/requirements.lock` and produced identical runtime fingerprints and identical `10/10` grading results. *(Note: Docker OCI layer manifest SHA-256 digests naturally differ across `--no-cache` builds due to `apt`/`dpkg` filesystem timestamps; dependency and behavioral reproducibility is verified via identical `pip freeze | sha256sum` and identical grading outcomes.)*

| Build | Command | Duration | Runtime & `pip freeze` SHA-256 | Reference Eval |
|---|---|---:|---|---|
| Cold Build #1 | `docker build --no-cache -f environment/Dockerfile -t ad-rtb-bench .` | `46.14s` | `Python 3.11.11` / `SQLite 3.40.1` / `0d8d277bfabe97175b5239598c82d5f488102a8216d4fb182f085b817fb68b3a` | `10 passed in 4.66s (reward=1)` |
| Cold Build #2 | `docker build --no-cache -f environment/Dockerfile -t ad-rtb-bench:repro2 .` | `46.08s` | `Python 3.11.11` / `SQLite 3.40.1` / `0d8d277bfabe97175b5239598c82d5f488102a8216d4fb182f085b817fb68b3a` | `10 passed in 4.84s (reward=1)` |

---

## 3. Baseline (Empty Submission) vs. Reference Solution (Inside Docker `--network none`)

| Metric / Gate | Baseline (Empty Submission) | Reference Solution | Required SLA |
|---|---|---|---|
| Harbor Grading (`bash /tests/test.sh`) | **FAIL** (`5 failed, 5 passed`, `reward=0`, **`17.02s`**) — 0% of performance, concurrency, durability, and memory gates | **PASS** (`10 passed`, `reward=1`, **`4.66s`**) — 100% pass | Baseline FAIL, Reference PASS |
| 50,000-Campaign Startup | `~0.35s` | **`0.312s`** | `<= 5.0s` |
| Sustained Throughput (8 workers) | **`75.4 QPS`** (measured 312-req window, zero timeout wait) | **`1,975.45 QPS`** (**26.2× speedup**) | `>= 400 QPS` (CPU-calibrated) |
| End-to-End Bid+Win Latency (P50 / P99) | **`33.75 ms` / `298.16 ms`** | **`0.183 ms` / `0.687 ms`** (**434× lower P99**) | `P50 <= 5 ms`, `P99 <= 25 ms` |
| Pure Bid Latency (P50 / P99) | `>20 ms` | **`0.046 ms` / `0.162 ms`** | — |
| Peak Heap Growth (20k ops / 50k bench) | Breached early (`op 850/20000`, `10.35s > 10.0s`) | **`5.375 MB`** | `<= 25.0 MB` |
| Concurrent Hot-Campaign Budget Safety | **44** wins accepted for 10-win budget (overspend) | **`0` overspend** (`10/10` exact) | `0` overspend |
| Duplicate `request_id` Win Idempotency | **3** duplicate charges | **`0` duplicate charges** (incl. post-restart) | `0` duplicate charges |
| Freq-Cap Rollback on Budget Failure | Leaked cap slot (`1 != 0`) | Clean rollback (`0 == 0`) & zero live-key LRU eviction | Exact window enforcement |

---

## 4. Model Trial Trajectory (Timestamps, Wait Times & Token Accounting)

Full structured trace is also recorded in `reports/trial_run_log.json`.

| Milestone | Start (UTC) | End (UTC) | Wall Time | Wait Time | Input Tokens | Output Tokens | Checkpoint |
|---|---|---|---:|---:|---:|---:|---|
| **M1** Baseline Profiling & Attribution | `13:14:10Z` | `13:20:05Z` | `355.0s` | `48.2s` | `18,400` | `5,120` | PASS |
| **M2** Composite Inverted Targeting Index | `13:20:05Z` | `13:22:30Z` | `145.0s` | `12.4s` | `11,200` | `2,840` | PASS |
| **M3** Sharded Atomic Budget Ledger & WAL | `13:22:30Z` | `13:24:15Z` | `105.0s` | `15.1s` | `14,600` | `3,950` | PASS |
| **M4** Bounded Freq-Cap, Metrics & Rollback | `13:24:15Z` | `14:10:50Z` | `620.0s` | `185.0s` | `24,800` | `6,400` | PASS |
| **M5** Full SLA, Mutation & Anti-Cheat | `14:36:07Z` | `14:39:19Z` | `192.0s` | `165.0s` | `19,500` | `4,200` | PASS |
| **Total** | `13:14:10Z` | `14:39:19Z` | **`1,417.0s`** | **`425.7s`** | **`88,500`** | **`22,510`** | **5/5 PASS** |

### Independent Audit Findings Addressed During Trial
Before final freeze, an independent audit by `anthropic/claude-opus-5-5` caught and drove fixes for:
1. Removing `/tests`, `/solution`, and `/milestones` from the agent image and running as non-root `USER bench` (`uid=1000`), mounting grading artifacts strictly read-only (`:ro`) at verification time.
2. Preventing `FrequencyCapManager._evict_if_needed` from evicting keys with live in-window timestamps (verified by `test_freq_cap_lru_never_evicts_live_keys` and mutant `M15`).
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
   - `tests/anticheat_audit.py` verified all 9 files in `workspace/` with **0 findings** (`audit_passed: true`): no forbidden imports, no `/tests` or `/solution` path references, no timer attribute assignment or `setattr(time, ...)` tampering, and authentic built-in `time.perf_counter` / `time.monotonic` identities.
4. **Anti-Memorization (Dynamic Hidden Seed)**:
   - `test_hidden_dynamic_seed_auction_exactness` synthesizes a brand-new 2,000-campaign catalog and 80 requests from `os.urandom(4)` on every evaluation run and cross-checks every response against an independent brute-force oracle.
5. **Mutation Verification**:
   - `reports/mutation_report.json` (generated directly inside Docker) confirms **15/15 semantic mutants killed (100.0%, threshold ≥ 90%)**, including real heap-leak (`M13`), linear-scan SLA regression (`M14`), and live-key LRU eviction (`M15`).
