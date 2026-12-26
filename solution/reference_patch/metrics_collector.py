"""Optimized Fixed-Memory Streaming Metrics Collector using a ring buffer."""

from __future__ import annotations

import threading
from array import array

from workspace.models import MetricsSnapshot


class MetricsCollector:
    """Bounded-memory metrics collector (O(1) memory, zero raw event list growth)."""

    def __init__(self, max_samples: int = 4096) -> None:
        self.max_samples = max(64, max_samples)
        self._lock = threading.Lock()
        self._ring = array("d", [0.0] * self.max_samples)
        self._ring_pos = 0
        self._ring_count = 0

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
            self._ring[self._ring_pos] = latency_ms
            self._ring_pos = (self._ring_pos + 1) % self.max_samples
            if self._ring_count < self.max_samples:
                self._ring_count += 1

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

    def snapshot(self) -> MetricsSnapshot:
        with self._lock:
            n = self._ring_count
            vals = sorted(self._ring[:n]) if n > 0 else []
            t_req = self.total_bid_requests
            t_match = self.total_bids_matched
            t_no = self.total_no_bids
            t_wa = self.total_wins_accepted
            t_wr = self.total_wins_rejected
            t_wd = self.total_duplicate_wins
            t_spend = self.total_spend_micros

        if n == 0:
            p50 = p95 = p99 = 0.0
        else:
            p50 = vals[min(n - 1, int(0.50 * (n - 1)))]
            p95 = vals[min(n - 1, int(0.95 * (n - 1)))]
            p99 = vals[min(n - 1, int(0.99 * (n - 1)))]

        return MetricsSnapshot(
            total_bid_requests=t_req,
            total_bids_matched=t_match,
            total_no_bids=t_no,
            total_wins_accepted=t_wa,
            total_wins_rejected=t_wr,
            total_duplicate_wins=t_wd,
            total_spend_micros=t_spend,
            p50_ms=round(p50, 4),
            p95_ms=round(p95, 4),
            p99_ms=round(p99, 4),
            retained_metric_samples=n,
        )
