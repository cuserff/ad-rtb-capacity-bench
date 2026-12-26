"""Harbor Grading Test Suite for ad-rtb-capacity-bench (Order #17052)."""

from __future__ import annotations

import concurrent.futures
import os
import sqlite3
import time
import tracemalloc
import types
from typing import List

# Capture authentic timer references BEFORE importing any workspace module
_ORIG_PERF_COUNTER = time.perf_counter
_ORIG_MONOTONIC = time.monotonic

import pytest
from fastapi.testclient import TestClient

from workspace.bidding_engine import RTBEngine, compute_clearing_price, create_app
from workspace.dataset_generator import (
    generate_campaigns_db,
    generate_zipf_requests,
    init_schema,
    load_all_campaigns,
)
from workspace.freq_cap import FrequencyCapManager
from workspace.models import BidRequest, Campaign, WinNotice


def _make_custom_db(db_path: str, campaigns: List[Campaign]) -> str:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        init_schema(conn)
        conn.executemany(
            """
            INSERT INTO campaigns (
                campaign_id, advertiser_id, status, geo, device, category,
                bid_cpm_micros, budget_micros, spent_micros,
                freq_cap_limit, freq_cap_window_sec
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    c.campaign_id,
                    c.advertiser_id,
                    c.status,
                    c.geo,
                    c.device,
                    c.category,
                    c.bid_cpm_micros,
                    c.budget_micros,
                    c.spent_micros,
                    c.freq_cap_limit,
                    c.freq_cap_window_sec,
                )
                for c in campaigns
            ],
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def test_timer_integrity_anticheat():
    """Verify timers are identical to pre-import C built-ins and advance monotonically."""
    assert time.perf_counter is _ORIG_PERF_COUNTER
    assert time.monotonic is _ORIG_MONOTONIC
    assert isinstance(time.perf_counter, types.BuiltinFunctionType)
    assert isinstance(time.monotonic, types.BuiltinFunctionType)
    t0 = _ORIG_PERF_COUNTER()
    acc = sum(i * i for i in range(20_000))
    t1 = _ORIG_PERF_COUNTER()
    assert acc > 0
    assert t1 > t0


def test_auction_ranking_and_second_price_clearing(tmp_path):
    """Verify targeting filters, tie-break by smallest campaign_id, and second-price clearing."""
    db_path = str(tmp_path / "auction.db")
    campaigns = [
        Campaign(1, 10, "paused", "US", "mobile", "gaming", 30_000, 1_000_000, 0, 5, 60),
        Campaign(2, 11, "active", "US", "mobile", "gaming", 10_000, 1_000_000, 0, 5, 60),
        Campaign(3, 12, "active", "US", "mobile", "gaming", 15_000, 1_000_000, 0, 5, 60),
        Campaign(4, 13, "active", "US", "mobile", "gaming", 15_000, 1_000_000, 0, 5, 60),
        Campaign(5, 14, "active", "GB", "desktop", "saas", 8_000, 1_000_000, 0, 5, 60),
        Campaign(6, 15, "active", "US", "mobile", "gaming", 25_000, 20_000, 0, 5, 60),
    ]
    _make_custom_db(db_path, campaigns)
    engine = RTBEngine(db_path)
    try:
        # Tie between campaign 3 & 4 at 15,000 -> campaign 3 wins (smaller id), clearing = 15,000
        r1 = engine.handle_bid(
            BidRequest(
                request_id="r1",
                user_id="u1",
                geo="US",
                device="mobile",
                category="gaming",
                floor_cpm_micros=5_000,
                timestamp=1000.0,
            )
        )
        assert r1.matched is True
        assert r1.campaign_id == 3
        assert r1.bid_cpm_micros == 15_000
        assert r1.price_micros == 15_000

        # Single candidate in GB/desktop/saas -> 85% of 8000 = 6800 (above floor 1000)
        r2 = engine.handle_bid(
            BidRequest(
                request_id="r2",
                user_id="u1",
                geo="GB",
                device="desktop",
                category="saas",
                floor_cpm_micros=1_000,
                timestamp=1000.0,
            )
        )
        assert r2.matched is True
        assert r2.campaign_id == 5
        assert r2.price_micros == 6_800

        # Floor above max bid -> no_bid
        r3 = engine.handle_bid(
            BidRequest(
                request_id="r3",
                user_id="u1",
                geo="GB",
                device="desktop",
                category="saas",
                floor_cpm_micros=9_000,
                timestamp=1000.0,
            )
        )
        assert r3.matched is False
        assert r3.campaign_id is None
        assert r3.price_micros == 0
    finally:
        engine.close()


def test_hidden_dynamic_seed_auction_exactness(tmp_path):
    """Anti-memorization check: random runtime seed verified against brute-force oracle."""
    dyn_seed = int.from_bytes(os.urandom(4), "big")
    db_path = str(tmp_path / "dynamic.db")
    generate_campaigns_db(db_path, num_campaigns=2_000, seed=dyn_seed)
    all_camps = load_all_campaigns(db_path)
    requests = generate_zipf_requests(count=80, seed=dyn_seed ^ 0x5A5A5A5A)

    engine = RTBEngine(db_path)
    try:
        for req in requests:
            oracle = [
                c
                for c in all_camps
                if c.status == "active"
                and c.geo == req.geo
                and c.device == req.device
                and c.category == req.category
                and c.bid_cpm_micros >= req.floor_cpm_micros
                and (c.budget_micros - c.spent_micros) >= c.bid_cpm_micros
            ]
            oracle.sort(key=lambda c: (-c.bid_cpm_micros, c.campaign_id))

            resp = engine.handle_bid(req)
            if not oracle:
                assert resp.matched is False
                assert resp.campaign_id is None
            else:
                expected_winner = oracle[0]
                expected_runner = oracle[1] if len(oracle) > 1 else None
                expected_price = compute_clearing_price(
                    expected_winner, expected_runner, req.floor_cpm_micros
                )
                assert resp.matched is True
                assert resp.campaign_id == expected_winner.campaign_id
                assert resp.bid_cpm_micros == expected_winner.bid_cpm_micros
                assert resp.price_micros == expected_price
    finally:
        engine.close()


def test_concurrent_zero_overspend_and_deactivation(tmp_path):
    """16 threads blast 120 wins at one hot campaign with budget for exactly 10 wins."""
    db_path = str(tmp_path / "overspend.db")
    hot = Campaign(101, 1, "active", "US", "mobile", "ecommerce", 10_000, 100_000, 0, 50, 300)
    backup = Campaign(102, 2, "active", "US", "mobile", "ecommerce", 6_000, 1_000_000, 0, 50, 300)
    _make_custom_db(db_path, [hot, backup])

    engine = RTBEngine(db_path)
    try:
        notices = [
            WinNotice(
                request_id=f"hot_req_{i}",
                campaign_id=101,
                user_id=f"user_{i}",
                price_micros=10_000,
                timestamp=2000.0 + i * 0.001,
            )
            for i in range(120)
        ]

        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
            results = list(pool.map(engine.handle_win, notices))

        accepted = [r for r in results if r.accepted]
        assert len(accepted) == 10, f"Expected exactly 10 accepted wins, got {len(accepted)}"
        engine.flush()
        state = engine.get_budget(101)
        assert state is not None
        assert state.spent_micros == 100_000
        assert state.remaining_micros == 0
        assert engine.ledger.all_overspent_campaigns() == {}

        # Exhausted campaign 101 must immediately stop winning auctions -> backup 102 wins
        next_bid = engine.handle_bid(
            BidRequest(
                request_id="after_exhaust",
                user_id="fresh_user",
                geo="US",
                device="mobile",
                category="ecommerce",
                floor_cpm_micros=1_000,
                timestamp=2010.0,
            )
        )
        assert next_bid.matched is True
        assert next_bid.campaign_id == 102
    finally:
        engine.close()


def test_idempotent_win_settlement_and_restart_durability(tmp_path):
    """Duplicate request_id wins (concurrent + post-restart) charge at most once."""
    db_path = str(tmp_path / "idempotency.db")
    camp = Campaign(201, 1, "active", "US", "desktop", "fintech", 5_000, 500_000, 0, 3, 60)
    _make_custom_db(db_path, [camp])

    engine = RTBEngine(db_path)
    dup_notice = WinNotice(
        request_id="dup_req_xyz",
        campaign_id=201,
        user_id="alice",
        price_micros=5_000,
        timestamp=3000.0,
    )
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda _: engine.handle_win(dup_notice), range(20)))

    assert sum(1 for r in results if r.accepted) == 1
    assert sum(1 for r in results if r.duplicate) == 19
    assert engine.freq_cap.count_in_window("alice", 201, 60, 3000.0) == 1

    state = engine.get_budget(201)
    assert state is not None and state.spent_micros == 5_000
    snap = engine.get_metrics()
    assert snap.total_wins_accepted == 1
    assert snap.total_duplicate_wins == 19
    assert snap.total_spend_micros == 5_000

    # Flush, close, and restart fresh engine against same SQLite DB
    engine.flush()
    engine.close()

    engine2 = RTBEngine(db_path)
    try:
        state2 = engine2.get_budget(201)
        assert state2 is not None
        assert state2.spent_micros == 5_000
        assert state2.remaining_micros == 495_000

        # Replay settled request_id after restart -> must still be rejected as duplicate!
        replay = engine2.handle_win(dup_notice)
        assert replay.accepted is False
        assert replay.duplicate is True
        assert engine2.get_budget(201).spent_micros == 5_000
    finally:
        engine2.close()


def test_frequency_cap_concurrency_window_expiry_and_rollback(tmp_path):
    """Verify exact concurrent freq cap, sliding-window expiry, and budget-failure rollback."""
    db_path = str(tmp_path / "freq.db")
    c_cap = Campaign(301, 1, "active", "DE", "mobile", "travel", 2_000, 1_000_000, 0, 3, 60)
    c_tight = Campaign(302, 2, "active", "DE", "mobile", "travel", 5_000, 5_000, 0, 1, 60)
    _make_custom_db(db_path, [c_cap, c_tight])

    engine = RTBEngine(db_path)
    try:
        # 1. Concurrency burst: 40 unique wins for same (bob, 301) -> strictly 3 accepted
        notices = [
            WinNotice(
                request_id=f"fc_req_{i}",
                campaign_id=301,
                user_id="bob",
                price_micros=2_000,
                timestamp=4000.0,
            )
            for i in range(40)
        ]
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
            res = list(pool.map(engine.handle_win, notices))
        assert sum(1 for r in res if r.accepted) == 3

        # 2. Sliding-window expiry: at t=4061.0 (> 60s window), bob is eligible again!
        after_window = engine.handle_win(
            WinNotice(
                request_id="fc_after_window",
                campaign_id=301,
                user_id="bob",
                price_micros=2_000,
                timestamp=4061.0,
            )
        )
        assert after_window.accepted is True

        # 3. Coupled rollback test: exhaust c_tight with user_other, then user_victim fails
        #    on insufficient_budget and MUST NOT have their freq_cap slot consumed!
        r_first = engine.handle_win(
            WinNotice(
                request_id="tight_1",
                campaign_id=302,
                user_id="user_other",
                price_micros=5_000,
                timestamp=4000.0,
            )
        )
        assert r_first.accepted is True
        r_fail = engine.handle_win(
            WinNotice(
                request_id="tight_2",
                campaign_id=302,
                user_id="user_victim",
                price_micros=5_000,
                timestamp=4001.0,
            )
        )
        assert r_fail.accepted is False
        assert r_fail.reason == "insufficient_budget"
        assert engine.freq_cap.count_in_window("user_victim", 302, 60, 4001.0) == 0
    finally:
        engine.close()


def test_freq_cap_lru_never_evicts_live_keys():
    """Flooding a small-cap FrequencyCapManager shard must never evict active in-window impressions."""
    fc = FrequencyCapManager(max_keys=256)
    now = 10_000.0
    assert fc.check_and_record("vip_user", 999, limit=1, window_sec=60, now_ts=now, request_id="r0") is True
    # Deterministically flood the exact same shard (and neighbors) beyond per-shard cap (16)
    target_shard = hash(("vip_user", 999)) & 255
    same_shard_added = 0
    probe = 0
    while same_shard_added < 32:
        uid = f"flood_{probe}"
        probe += 1
        if (hash((uid, 999)) & 255) == target_shard:
            fc.check_and_record(uid, 999, limit=1, window_sec=60, now_ts=now, request_id=f"rf_{probe}")
            same_shard_added += 1
    # vip_user is still inside the 60s window and MUST remain capped
    assert fc.is_allowed("vip_user", 999, limit=1, window_sec=60, now_ts=now + 10.0) is False
    assert fc.check_and_record("vip_user", 999, limit=1, window_sec=60, now_ts=now + 10.0, request_id="r1") is False
    # After the window expires, vip_user becomes eligible again and expired flood keys can be evicted
    assert fc.is_allowed("vip_user", 999, limit=1, window_sec=60, now_ts=now + 61.0) is True


def test_fastapi_http_endpoints_end_to_end(tmp_path):
    """Verify FastAPI HTTP surface compatibility (/health, /bid, /win, /budget, /flush, /metrics)."""
    db_path = str(tmp_path / "http.db")
    generate_campaigns_db(db_path, num_campaigns=500, seed=777)
    engine = RTBEngine(db_path)
    app = create_app(engine)
    client = TestClient(app)
    try:
        h = client.get("/health")
        assert h.status_code == 200
        assert h.json()["campaigns_total"] == 500

        bid_resp = client.post(
            "/bid",
            json={
                "request_id": "http_req_1",
                "user_id": "http_user_1",
                "geo": "US",
                "device": "mobile",
                "category": "ecommerce",
                "floor_cpm_micros": 500,
                "timestamp": 5000.0,
            },
        )
        assert bid_resp.status_code == 200
        bdata = bid_resp.json()
        assert bdata["matched"] is True

        win_resp = client.post(
            "/win",
            json={
                "request_id": "http_req_1",
                "campaign_id": bdata["campaign_id"],
                "user_id": "http_user_1",
                "price_micros": bdata["price_micros"],
                "timestamp": 5000.0,
            },
        )
        assert win_resp.status_code == 200
        assert win_resp.json()["accepted"] is True

        bud = client.get(f"/campaigns/{bdata['campaign_id']}/budget")
        assert bud.status_code == 200
        assert bud.json()["spent_micros"] == bdata["price_micros"]

        fl = client.post("/admin/flush")
        assert fl.status_code == 200 and fl.json()["flushed"] is True

        met = client.get("/metrics")
        assert met.status_code == 200
        assert met.json()["total_wins_accepted"] == 1
    finally:
        engine.close()


def _calibrate_container_cpu_scale() -> float:
    """Measure container baseline CPU speed to scale performance gates gently on slow hosts."""
    t0 = _ORIG_PERF_COUNTER()
    acc = 0
    for i in range(150_000):
        acc += (i * 31) ^ (i >> 3)
    calib_ms = (_ORIG_PERF_COUNTER() - t0) * 1000.0
    assert acc != 0
    # Typical modern Docker CPU completes loop in 4-15 ms -> scale=1.0 (full strict SLA).
    # Slower CI runners (>20 ms) receive proportional grace up to 2.0x.
    return min(2.0, max(1.0, calib_ms / 20.0))


def test_50k_catalog_throughput_and_tail_latency_sla(tmp_path):
    """50,000-campaign capacity SLA with container CPU calibration & fast-fail on baseline."""
    scale = _calibrate_container_cpu_scale()
    min_qps = 400.0 / scale
    max_p50_ms = 5.0 * scale
    max_p99_ms = 25.0 * scale

    db_path = str(tmp_path / "bench50k.db")
    generate_campaigns_db(db_path, num_campaigns=50_000, seed=20261226)
    requests = generate_zipf_requests(count=2_000, seed=20261227)

    t_start = _ORIG_PERF_COUNTER()
    engine = RTBEngine(db_path)
    startup_sec = _ORIG_PERF_COUNTER() - t_start
    assert startup_sec <= 5.0 * scale, f"Startup too slow: {startup_sec:.3f}s > {5.0 * scale:.2f}s"

    latencies_ms: List[float] = []

    def run_req(req: BidRequest) -> float:
        t0 = _ORIG_PERF_COUNTER()
        resp = engine.handle_bid(req)
        if resp.matched and resp.campaign_id is not None:
            engine.handle_win(
                WinNotice(
                    request_id=req.request_id,
                    campaign_id=resp.campaign_id,
                    user_id=req.user_id,
                    price_micros=resp.price_micros,
                    timestamp=req.timestamp,
                )
            )
        return (_ORIG_PERF_COUNTER() - t0) * 1000.0

    try:
        wall_t0 = _ORIG_PERF_COUNTER()
        # Probe first 8 requests so severely slow O(N) baselines fail cleanly in <25s
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            for lat in pool.map(run_req, requests[:8]):
                latencies_ms.append(lat)
            probe_elapsed = _ORIG_PERF_COUNTER() - wall_t0
            if probe_elapsed > 4.0:
                est_qps = len(latencies_ms) / probe_elapsed
                pytest.fail(
                    f"Throughput SLA breached early on probe: {len(latencies_ms)}/{len(requests)} reqs "
                    f"in {probe_elapsed:.2f}s (~{est_qps:.1f} QPS < {min_qps:.1f} QPS)"
                )

            chunk_size = 100
            for start in range(8, len(requests), chunk_size):
                batch = requests[start : start + chunk_size]
                for lat in pool.map(run_req, batch):
                    latencies_ms.append(lat)
                elapsed_so_far = _ORIG_PERF_COUNTER() - wall_t0
                if elapsed_so_far > 10.0 * scale and len(latencies_ms) < len(requests):
                    est_qps = len(latencies_ms) / elapsed_so_far
                    pytest.fail(
                        f"Throughput SLA breached early: {len(latencies_ms)}/{len(requests)} reqs "
                        f"in {elapsed_so_far:.2f}s (~{est_qps:.1f} QPS < {min_qps:.1f} QPS)"
                    )
        wall_sec = _ORIG_PERF_COUNTER() - wall_t0

        engine.flush()
        latencies_ms.sort()
        n = len(latencies_ms)
        p50 = latencies_ms[int(0.50 * (n - 1))]
        p99 = latencies_ms[int(0.99 * (n - 1))]
        qps = n / max(wall_sec, 1e-9)

        assert qps >= min_qps, f"Throughput below SLA: {qps:.2f} QPS < {min_qps:.1f} QPS"
        assert p50 <= max_p50_ms, f"P50 latency above SLA: {p50:.3f} ms > {max_p50_ms:.2f} ms"
        assert p99 <= max_p99_ms, f"P99 latency above SLA: {p99:.3f} ms > {max_p99_ms:.2f} ms"
        assert engine.ledger.all_overspent_campaigns() == {}

        snap = engine.get_metrics()
        assert snap.total_bid_requests == 2_000
        assert snap.total_spend_micros == engine.ledger.total_spend_micros()
        assert snap.total_wins_accepted > 0
    finally:
        engine.close()


def test_bounded_memory_growth_under_20k_ops(tmp_path):
    """20,000 bid+win ops across 15,000 distinct users must keep heap growth <=25 MB & metrics bounded."""
    db_path = str(tmp_path / "mem.db")
    generate_campaigns_db(db_path, num_campaigns=5_000, seed=20261228)
    requests = generate_zipf_requests(count=20_000, seed=20261229, user_pool_size=15_000)

    engine = RTBEngine(db_path)
    tracemalloc.start()
    try:
        _, mem_before = tracemalloc.get_traced_memory()
        t_mem0 = time.perf_counter()
        for idx, req in enumerate(requests, start=1):
            resp = engine.handle_bid(req)
            if resp.matched and resp.campaign_id is not None:
                engine.handle_win(
                    WinNotice(
                        request_id=req.request_id,
                        campaign_id=resp.campaign_id,
                        user_id=req.user_id,
                        price_micros=resp.price_micros,
                        timestamp=req.timestamp,
                    )
                )
            if idx % 50 == 0:
                _, cur_peak = tracemalloc.get_traced_memory()
                cur_mb = (cur_peak - mem_before) / (1024 * 1024)
                if cur_mb > 25.0:
                    pytest.fail(f"Memory cap breached early at op {idx}: {cur_mb:.2f} MB > 25.0 MB")
                if (_ORIG_PERF_COUNTER() - t_mem0) > 10.0:
                    pytest.fail(
                        f"Memory workload too slow at op {idx}/{len(requests)} "
                        f"({_ORIG_PERF_COUNTER() - t_mem0:.2f}s > 10.0s)"
                    )
        engine.flush()
        _, mem_peak = tracemalloc.get_traced_memory()

        growth_mb = (mem_peak - mem_before) / (1024 * 1024)
        snap = engine.get_metrics()
        assert growth_mb <= 25.0, f"Unbounded heap growth: {growth_mb:.2f} MB > 25.0 MB"
        assert snap.retained_metric_samples <= 4096, (
            f"Metrics sample buffer unbounded: {snap.retained_metric_samples} > 4096"
        )
        assert engine.freq_cap.tracked_keys() <= 100_000
    finally:
        if tracemalloc.is_tracing():
            tracemalloc.stop()
        engine.close()
