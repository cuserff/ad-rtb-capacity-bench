"""Optimized Sharded Bounded-Memory Sliding-Window Frequency Cap Manager."""

from __future__ import annotations

import threading
from collections import OrderedDict, deque
from typing import Deque, Tuple

NUM_SHARDS = 256
KeyType = Tuple[str, int]


class FrequencyCapManager:
    """Exact sliding-window frequency capper with per-shard atomic locking and LRU eviction."""

    def __init__(self, max_keys: int = 100_000) -> None:
        self.max_keys = max(NUM_SHARDS, max_keys)
        self._per_shard_cap = max(16, self.max_keys // NUM_SHARDS)
        self._locks = [threading.Lock() for _ in range(NUM_SHARDS)]
        # Each shard maps (user_id, campaign_id) -> (deque[timestamps], window_sec)
        self._shards: list[OrderedDict[KeyType, Tuple[Deque[float], int]]] = [
            OrderedDict() for _ in range(NUM_SHARDS)
        ]

    @staticmethod
    def _shard_idx(key: KeyType) -> int:
        return hash(key) & (NUM_SHARDS - 1)

    @staticmethod
    def _prune(dq: Deque[float], cutoff: float) -> None:
        while dq and dq[0] <= cutoff:
            dq.popleft()

    def _evict_if_needed(self, shard: OrderedDict[KeyType, Tuple[Deque[float], int]], now_ts: float) -> None:
        # Evict ONLY expired (empty-after-pruning) cold keys from the LRU front.
        # Never evict keys with live in-window timestamps, preserving 100% exact capping under bursts.
        checked = 0
        max_probe = 16
        while len(shard) > self._per_shard_cap and checked < max_probe:
            old_key, (old_dq, old_win) = next(iter(shard.items()))
            self._prune(old_dq, now_ts - old_win)
            if not old_dq:
                shard.popitem(last=False)
            else:
                # Key still has live impressions inside window -> rotate to back, do not evict
                shard.move_to_end(old_key)
            checked += 1

    def is_allowed(
        self,
        user_id: str,
        campaign_id: int,
        limit: int,
        window_sec: int,
        now_ts: float,
    ) -> bool:
        key = (user_id, campaign_id)
        idx = self._shard_idx(key)
        with self._locks[idx]:
            entry = self._shards[idx].get(key)
            if entry is None:
                return limit > 0
            dq, _ = entry
            self._prune(dq, now_ts - window_sec)
            if not dq:
                del self._shards[idx][key]
                return limit > 0
            return len(dq) < limit

    def check_and_record(
        self,
        user_id: str,
        campaign_id: int,
        limit: int,
        window_sec: int,
        now_ts: float,
        request_id: str = "",
    ) -> bool:
        if limit <= 0:
            return False
        key = (user_id, campaign_id)
        idx = self._shard_idx(key)
        shard = self._shards[idx]
        with self._locks[idx]:
            entry = shard.get(key)
            if entry is None:
                dq: Deque[float] = deque()
                shard[key] = (dq, window_sec)
            else:
                dq, _ = entry
                shard.move_to_end(key)
                self._prune(dq, now_ts - window_sec)

            if len(dq) >= limit:
                return False

            dq.append(now_ts)
            if len(shard) > self._per_shard_cap:
                self._evict_if_needed(shard, now_ts)
            return True

    def rollback_record(
        self,
        user_id: str,
        campaign_id: int,
        ts: float,
    ) -> None:
        """Undo a tentative frequency-cap impression when budget settlement fails."""
        key = (user_id, campaign_id)
        idx = self._shard_idx(key)
        shard = self._shards[idx]
        with self._locks[idx]:
            entry = shard.get(key)
            if entry is None:
                return
            dq, _ = entry
            if dq and dq[-1] == ts:
                dq.pop()
            else:
                try:
                    dq.remove(ts)
                except ValueError:
                    pass
            if not dq:
                shard.pop(key, None)

    def count_in_window(
        self,
        user_id: str,
        campaign_id: int,
        window_sec: int,
        now_ts: float,
    ) -> int:
        key = (user_id, campaign_id)
        idx = self._shard_idx(key)
        with self._locks[idx]:
            entry = self._shards[idx].get(key)
            if entry is None:
                return 0
            dq, _ = entry
            self._prune(dq, now_ts - window_sec)
            if not dq:
                del self._shards[idx][key]
                return 0
            return len(dq)

    def tracked_keys(self) -> int:
        return sum(len(s) for s in self._shards)
