"""Baseline Targeting Index (deliberately unoptimized O(N) full-table scan)."""

from __future__ import annotations

import sqlite3
from typing import Callable, List, Optional, Tuple

from workspace.models import BidRequest, Campaign


class TargetingIndex:
    """Scans all campaigns from SQLite on every match request (causes P99 latency spike)."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._campaigns_cache: List[Campaign] = []
        self.reload()

    def reload(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            cur = conn.execute(
                """
                SELECT campaign_id, advertiser_id, status, geo, device, category,
                       bid_cpm_micros, budget_micros, spent_micros,
                       freq_cap_limit, freq_cap_window_sec
                FROM campaigns
                """
            )
            self._campaigns_cache = [Campaign(*row) for row in cur.fetchall()]
        finally:
            conn.close()

    def deactivate_campaign(self, campaign_id: int) -> None:
        # Baseline does not maintain an active bitmap; scans SQLite anyway.
        for c in self._campaigns_cache:
            if c.campaign_id == campaign_id:
                c.status = "exhausted"
                break

    def get_campaign(self, campaign_id: int) -> Optional[Campaign]:
        for c in self._campaigns_cache:
            if c.campaign_id == campaign_id:
                return c
        return None

    def match_top_candidates(
        self,
        request: BidRequest,
        has_budget: Callable[[int, int], bool],
        is_freq_allowed: Callable[[str, Campaign, float], bool],
        now_ts: float,
        top_k: int = 2,
    ) -> List[Campaign]:
        """Baseline: full SQLite table scan + Python filtering over all 50,000 campaigns."""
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

        eligible: List[Campaign] = []
        for row in rows:
            c = Campaign(*row)
            if c.status != "active":
                continue
            if c.geo != request.geo:
                continue
            if c.device != request.device:
                continue
            if c.category != request.category:
                continue
            if c.bid_cpm_micros < request.floor_cpm_micros:
                continue
            if not has_budget(c.campaign_id, c.bid_cpm_micros):
                continue
            if not is_freq_allowed(request.user_id, c, now_ts):
                continue
            eligible.append(c)

        eligible.sort(key=lambda c: (-c.bid_cpm_micros, c.campaign_id))
        return eligible[:top_k]

    def stats(self) -> Tuple[int, int]:
        active = sum(1 for c in self._campaigns_cache if c.status == "active")
        return len(self._campaigns_cache), active
