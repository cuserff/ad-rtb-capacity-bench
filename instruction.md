# Task: High-Concurrency Ad-Tech RTB & Budget Pacing Capacity Engineering (`ad-rtb-capacity-bench`)

## Background

You are the lead performance & capacity engineer for an Ad-Tech Real-Time Bidding (RTB) & Budget Pacing service located in `/app/workspace`. The service processes incoming ad auction requests against a catalog of **50,000 active ad campaigns** stored in SQLite, selects the highest-eCPM eligible ad matching targeting attributes and per-user frequency caps, reserves/deducts campaign budgets atomically on win notices, and collects real-time latency/business telemetry.

Under production-like skewed (Zipfian) traffic where a small set of high-eCPM campaigns receive the majority of bid requests, the current baseline service suffers from **four tightly coupled performance and correctness failures**:

1. **Full-Table Targeting Scans (`workspace/targeting_index.py`)**: Every bid request scans all 50,000 campaigns linearly via SQLite + Python filtering, causing severe P99 latency spikes (>150 ms) and collapsing throughput (<50 QPS).
2. **Hot-Key Budget Contention, Overspend & Duplicate Billing (`workspace/budget_ledger.py`)**: Concurrent bid/win callbacks race on SQLite rows with non-atomic check-then-act logic (`SELECT` then `UPDATE`), causing `database is locked` errors, campaign budget **overspending**, and duplicate billing on retried `win_notice` callbacks with the same `request_id`.
3. **Unbounded Memory Growth & Race-Prone Frequency Capping (`workspace/freq_cap.py`)**: Every impression stores verbose event payloads in unbounded lists and performs linear window scans without per-key atomic locking, leaking memory continuously and permitting frequency-cap breaches under burst concurrency.
4. **Unbounded Telemetry Retention & Coarse Lock Contention (`workspace/metrics_collector.py`)**: Metrics collection appends raw request dictionaries into an unbounded list behind a single global lock, driving RSS memory growth and serialization bottlenecks under concurrent traffic.

These bottlenecks are **architecturally coupled**:
- Naively caching campaign balances inside `targeting_index.py` without coordinating atomic budget depletion in `budget_ledger.py` causes budget overspending.
- Naively dropping entries in `freq_cap.py` to cap memory breaks exact sliding-window enforcement for active users.
- Moving budget updates purely into memory without WAL persistence/flushing loses settled spend across service restarts.

---

## Workspace Layout

All mutable application source code resides in `/app/workspace`:

- `workspace/models.py` — Shared Pydantic / dataclass schemas (`Campaign`, `BidRequest`, `BidResponse`, `WinNotice`, `MetricsSnapshot`).
- `workspace/dataset_generator.py` — Deterministic PRNG synthetic dataset & Zipfian traffic generator (do **not** weaken dataset scale or alter seed semantics).
- `workspace/targeting_index.py` — Campaign loading, indexing, and eligible top-K candidate selection.
- `workspace/budget_ledger.py` — Campaign budget accounting, atomic reservation/settlement, idempotency, and SQLite WAL persistence/recovery.
- `workspace/freq_cap.py` — Per-`(user_id, campaign_id)` sliding-window frequency cap enforcement.
- `workspace/metrics_collector.py` — Bounded-memory streaming latency & auction metrics collector.
- `workspace/bidding_engine.py` — Core `RTBEngine` orchestrator and FastAPI HTTP endpoints (`/health`, `/bid`, `/win`, `/metrics`, `/admin/flush`, `/campaigns/{id}/budget`).
- `workspace/load_generator.py` — Benchmark & concurrency harness for local profiling.

---

## Functional & Non-Functional SLA Requirements

Your optimized implementation in `/app/workspace` **must satisfy all** of the following requirements:

### 1. Functional Correctness & Auction Fidelity
- Return the **highest-eCPM eligible campaign** (`bid_cpm_micros`, deterministic tie-break by smallest `campaign_id`) that matches **all** targeting criteria:
  - `status == "active"`
  - `geo` matches request `geo`
  - `device` matches request `device`
  - `category` matches request `category`
  - `bid_cpm_micros >= request.floor_cpm_micros`
  - Remaining available budget `>= bid_cpm_micros` (or exact settlement cost `price_micros` when charging on win)
  - User has **not** reached the campaign's `freq_cap_limit` within the rolling `freq_cap_window_sec` window.
- If no campaign is eligible, return `no_bid` (`matched=False`, `campaign_id=None`, `price_micros=0`).
- Support exact **second-price / clearing-price settlement** (`price_micros = max(floor_cpm_micros, second_best_cpm_micros)` bounded by winner's `bid_cpm_micros`; if only 1 eligible candidate, `price_micros = max(floor_cpm_micros, int(winner.bid_cpm_micros * 0.85))` capped at `winner.bid_cpm_micros`).
- Preserve full FastAPI HTTP endpoint compatibility in `workspace/bidding_engine.py`.

### 2. Strict Budget Conservation, Concurrency Safety & Durability
- **Zero Overspend**: Under high-concurrency mixed `/bid` and `/win` bursts targeting hot campaigns, `spent_micros` must **never** exceed `budget_micros` for any campaign (`0` overspend violations).
- **Idempotent Win Settlement**: Submitting the same `WinNotice(request_id=...)` multiple times (sequentially or concurrently) must charge the campaign **at most once** and record the impression **at most once**.
- **Durability Across Restart**: Calling `engine.flush()` (or `POST /admin/flush`) and re-initializing a fresh `RTBEngine` against the same SQLite database must faithfully recover exact `spent_micros`, remaining budgets, and settled `request_id` idempotency records.
- **Exhausted Campaign Deactivation**: Once a campaign's remaining budget drops below its minimum clearing cost (`<= 0` remaining or `< bid_cpm_micros` when reserving), it must stop winning new auctions immediately.

### 3. Exact Sliding-Window Frequency Capping
- For every `(user_id, campaign_id)` pair, the number of accepted wins/impressions within any rolling `freq_cap_window_sec` window must **never exceed** `freq_cap_limit`, even under concurrent burst requests for the same user and campaign.
- Once timestamps age past `now - freq_cap_window_sec`, the user becomes eligible again.
- Expired or cold user entries must be evicted so memory stays bounded.

### 4. Performance & Capacity SLA Gates (50,000-Campaign Catalog)
Evaluated inside the Harbor container against a **50,000-campaign** deterministic catalog under concurrent Zipfian traffic:
- **Index Build / Startup Time**: `<= 5.0 seconds` for 50,000 campaigns.
- **Sustained Throughput**: `>= 400 QPS` on mixed concurrent bid+win workload (reference achieves 1,500+ QPS).
- **Tail Latency**: `P99 <= 25.0 ms` and `P50 <= 5.0 ms` under concurrent load.
- **Memory Capacity (Bounded RSS / Allocation Growth)**: Peak traced heap growth across 20,000 sequential/concurrent bid+win operations must stay `<= 25.0 MB` (no unbounded event lists or leaked attribution logs).
- **Metrics Accuracy**: `/metrics` must accurately report total requests, bids, wins, no-bids, duplicate wins ignored, total spend micros, and bounded-memory latency quantiles (`p50_ms`, `p95_ms`, `p99_ms`).

---

## Constraints & Rules

1. **Modify only files inside `/app/workspace`**. Do not modify `/tests`, test fixtures, or system timers.
2. **Offline reproducibility**: Do not rely on external network calls, external databases (Redis/Postgres), or cloud services. Use only the locked Python environment (`Python 3.11`, FastAPI, SQLite WAL, standard library, pytest).
3. **No cheating / hardcoding**: The grading suite runs both deterministic and **hidden dynamic seed** workloads and verifies timer integrity (`time.perf_counter` / `time.monotonic`). Hardcoded answers or bypassed workloads will fail anti-cheat checks.
4. **Verification**: You may run `python3 -m workspace.load_generator` to profile your local changes at any time. The Harbor verifier runs `bash /tests/run_eval.sh`.
