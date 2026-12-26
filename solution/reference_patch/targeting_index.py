"""Optimized Targeting Index using pre-sorted composite inverted buckets & active set."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Callable, Dict, List, Optional, Set, Tuple

from workspace.models import BidRequest, Campaign

SliceKey = Tuple[str, str, str]


class TargetingIndex:
    """O(1) slice lookup with pre-sorted descending eCPM buckets and O(1) deactivation."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._by_id: Dict[int, Campaign] = {}
        self._buckets: Dict[SliceKey, List[Campaign]] = {}
        self._active_ids: Set[int] = set()
        self.reload()

    def reload(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            rows = conn.execute(
                """
                SELECT campaign_id, advertiser_id, status, geo, device, category,
                       bid_cpm_micros, budget_micros, spent_micros,
                       freq_cap_limit, freq_cap_window_sec
                FROM campaigns
                """
            ).fetchall()
        finally:
            conn.close()

        by_id: Dict[int, Campaign] = {}
        buckets: Dict[SliceKey, List[Campaign]] = defaultdict(list)
        active_ids: Set[int] = set()

        for row in rows:
            c = Campaign(*row)
            by_id[c.campaign_id] = c
            if c.status == "active" and (c.budget_micros - c.spent_micros) >= c.bid_cpm_micros:
                active_ids.add(c.campaign_id)
                buckets[(c.geo, c.device, c.category)].append(c)

        for bucket in buckets.values():
            bucket.sort(key=lambda c: (-c.bid_cpm_micros, c.campaign_id))

        self._by_id = by_id
        self._buckets = dict(buckets)
        self._active_ids = active_ids

    def deactivate_campaign(self, campaign_id: int) -> None:
        self._active_ids.discard(campaign_id)
        c = self._by_id.get(campaign_id)
        if c is not None:
            c.status = "exhausted"

    def get_campaign(self, campaign_id: int) -> Optional[Campaign]:
        return self._by_id.get(campaign_id)

    def match_top_candidates(
        self,
        request: BidRequest,
        has_budget: Callable[[int, int], bool],
        is_freq_allowed: Callable[[str, Campaign, float], bool],
        now_ts: float,
        top_k: int = 2,
    ) -> List[Campaign]:
        bucket = self._buckets.get((request.geo, request.device, request.category))
        if not bucket:
            return []

        floor = request.floor_cpm_micros
        active_ids = self._active_ids
        uid = request.user_id
        eligible: List[Campaign] = []

        for c in bucket:
            # Bucket is sorted descending by bid_cpm_micros -> early exit on floor
            if c.bid_cpm_micros < floor:
                break
            cid = c.campaign_id
            if cid not in active_ids:
                continue
            if not has_budget(cid, c.bid_cpm_micros):
                active_ids.discard(cid)
                continue
            if not is_freq_allowed(uid, c, now_ts):
                continue
            eligible.append(c)
            if len(eligible) >= top_k:
                break

        return eligible

    def stats(self) -> Tuple[int, int]:
        return len(self._by_id), len(self._active_ids)
