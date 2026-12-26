"""Baseline Frequency Capper (unbounded memory leak + non-atomic concurrency race)."""

from __future__ import annotations

from typing import Any, Dict, List, Tuple


class FrequencyCapManager:
    """Baseline frequency cap store that leaks memory per impression and lacks locking."""

    def __init__(self, max_keys: int = 200_000) -> None:
        self.max_keys = max_keys
        # Unbounded dict of verbose event records -> linear RSS memory growth
        self._history: Dict[Tuple[str, int], List[Dict[str, Any]]] = {}

    def is_allowed(
        self,
        user_id: str,
        campaign_id: int,
        limit: int,
        window_sec: int,
        now_ts: float,
    ) -> bool:
        records = self._history.get((user_id, campaign_id), [])
        cutoff = now_ts - window_sec
        count = 0
        for rec in records:
            if rec["ts"] > cutoff:
                count += 1
        return count < limit

    def check_and_record(
        self,
        user_id: str,
        campaign_id: int,
        limit: int,
        window_sec: int,
        now_ts: float,
        request_id: str = "",
    ) -> bool:
        # Non-atomic check-then-record + leaks ~2 KB diagnostic payload per impression
        if not self.is_allowed(user_id, campaign_id, limit, window_sec, now_ts):
            return False
        key = (user_id, campaign_id)
        bucket = self._history.setdefault(key, [])
        bucket.append(
            {
                "ts": now_ts,
                "user_id": user_id,
                "campaign_id": campaign_id,
                "request_id": request_id,
                "attribution_blob": ("attr_" + request_id + "_" + user_id) * 64,
            }
        )
        return True

    def count_in_window(
        self,
        user_id: str,
        campaign_id: int,
        window_sec: int,
        now_ts: float,
    ) -> int:
        cutoff = now_ts - window_sec
        return sum(1 for rec in self._history.get((user_id, campaign_id), []) if rec["ts"] > cutoff)

    def tracked_keys(self) -> int:
        return len(self._history)
