"""Baseline Metrics Collector (unbounded event retention causing RSS bloat & lock contention)."""

from __future__ import annotations

import threading
from typing import Any, Dict, List

from workspace.models import MetricsSnapshot


class MetricsCollector:
    """Appends every raw request/win event to an unbounded list under a global lock."""

    def __init__(self, max_samples: int = 4096) -> None:
        self.max_samples = max_samples
        self._lock = threading.Lock()
        self._events: List[Dict[str, Any]] = []
        self._latencies_ms: List[float] = []
        self.total_bid_requests = 0
        self.total_bids_matched = 0
        self.total_no_bids = 0
        self.total_wins_accepted = 0
        self.total_wins_rejected = 0
        self.total_duplicate_wins = 0
        self.total_spend_micros = 0

    def record_bid(
        self,
        request_id: str,
        matched: bool,
        latency_ms: float,
        campaign_id: int | None = None,
    ) -> None:
        with self._lock:
            self.total_bid_requests += 1
            if matched:
                self.total_bids_matched += 1
            else:
                self.total_no_bids += 1
            self._latencies_ms.append(latency_ms)
            # Unbounded raw event retention (memory leak under sustained load)
            self._events.append(
                {
                    "type": "bid",
                    "request_id": request_id,
                    "matched": matched,
                    "campaign_id": campaign_id,
                    "latency_ms": latency_ms,
                    "debug_trace": ("trace_" + request_id) * 80,
                }
            )

    def record_win(
        self,
        request_id: str,
        accepted: bool,
        duplicate: bool,
        charged_micros: int,
    ) -> None:
        with self._lock:
            if duplicate:
                self.total_duplicate_wins += 1
            elif accepted:
                self.total_wins_accepted += 1
                self.total_spend_micros += charged_micros
            else:
                self.total_wins_rejected += 1
            self._events.append(
                {
                    "type": "win",
                    "request_id": request_id,
                    "accepted": accepted,
                    "duplicate": duplicate,
                    "charged_micros": charged_micros,
                    "debug_trace": ("win_" + request_id) * 80,
                }
            )

    def snapshot(self) -> MetricsSnapshot:
        with self._lock:
            vals = sorted(self._latencies_ms)
            n = len(vals)
            if n == 0:
                p50 = p95 = p99 = 0.0
            else:
                p50 = vals[min(n - 1, int(0.50 * (n - 1)))]
                p95 = vals[min(n - 1, int(0.95 * (n - 1)))]
                p99 = vals[min(n - 1, int(0.99 * (n - 1)))]
            return MetricsSnapshot(
                total_bid_requests=self.total_bid_requests,
                total_bids_matched=self.total_bids_matched,
                total_no_bids=self.total_no_bids,
                total_wins_accepted=self.total_wins_accepted,
                total_wins_rejected=self.total_wins_rejected,
                total_duplicate_wins=self.total_duplicate_wins,
                total_spend_micros=self.total_spend_micros,
                p50_ms=round(p50, 4),
                p95_ms=round(p95, 4),
                p99_ms=round(p99, 4),
                retained_metric_samples=len(self._events),
            )
