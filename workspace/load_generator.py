"""Deterministic concurrent load generator & capacity profiler for RTBEngine."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import tempfile
import time
import tracemalloc
from typing import Dict, Any

from workspace.bidding_engine import RTBEngine
from workspace.dataset_generator import generate_campaigns_db, generate_zipf_requests
from workspace.models import WinNotice


def run_benchmark(
    num_campaigns: int = 50_000,
    num_requests: int = 2_000,
    workers: int = 8,
    seed: int = 20261226,
) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="rtb_bench_") as tmpdir:
        db_path = os.path.join(tmpdir, "campaigns.db")
        generate_campaigns_db(db_path, num_campaigns=num_campaigns, seed=seed)
        requests = generate_zipf_requests(count=num_requests, seed=seed + 1)

        t_start = time.perf_counter()
        engine = RTBEngine(db_path)
        startup_sec = time.perf_counter() - t_start

        tracemalloc.start()
        _, mem_before = tracemalloc.get_traced_memory()
        latencies_ms = []

        def process_one(req):
            t0 = time.perf_counter()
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
            return (time.perf_counter() - t0) * 1000.0

        wall_t0 = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for lat in pool.map(process_one, requests):
                latencies_ms.append(lat)
        wall_sec = time.perf_counter() - wall_t0

        engine.flush()
        _, mem_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        latencies_ms.sort()
        n = len(latencies_ms)
        p50 = latencies_ms[int(0.50 * (n - 1))] if n else 0.0
        p95 = latencies_ms[int(0.95 * (n - 1))] if n else 0.0
        p99 = latencies_ms[int(0.99 * (n - 1))] if n else 0.0

        overspent = engine.ledger.all_overspent_campaigns()
        snap = engine.get_metrics()
        engine.close()

        return {
            "num_campaigns": num_campaigns,
            "num_requests": num_requests,
            "workers": workers,
            "startup_sec": round(startup_sec, 4),
            "wall_sec": round(wall_sec, 4),
            "qps": round(num_requests / max(wall_sec, 1e-9), 2),
            "p50_ms": round(p50, 4),
            "p95_ms": round(p95, 4),
            "p99_ms": round(p99, 4),
            "peak_heap_growth_mb": round((mem_peak - mem_before) / (1024 * 1024), 3),
            "overspent_campaigns": len(overspent),
            "metrics": snap.model_dump(),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Profile RTBEngine performance & capacity.")
    parser.add_argument("--campaigns", type=int, default=50_000)
    parser.add_argument("--requests", type=int, default=1_000)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--seed", type=int, default=20261226)
    args = parser.parse_args()
    result = run_benchmark(
        num_campaigns=args.campaigns,
        num_requests=args.requests,
        workers=args.workers,
        seed=args.seed,
    )
    print(json.dumps(result, indent=2))
