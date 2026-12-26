"""Optimized RTB Bidding Engine with coupled atomic win settlement & FastAPI app."""

from __future__ import annotations

from contextlib import asynccontextmanager
import os
import time
from typing import Optional

from fastapi import FastAPI, HTTPException

from workspace.budget_ledger import BudgetLedger
from workspace.dataset_generator import generate_campaigns_db
from workspace.freq_cap import FrequencyCapManager
from workspace.metrics_collector import MetricsCollector
from workspace.models import (
    BidRequest,
    BidResponse,
    BudgetState,
    Campaign,
    MetricsSnapshot,
    WinNotice,
    WinResult,
)
from workspace.targeting_index import TargetingIndex


def compute_clearing_price(
    winner: Campaign,
    runner_up: Optional[Campaign],
    floor_cpm_micros: int,
) -> int:
    """Second-price auction clearing price bounded by [floor, winner.bid_cpm_micros]."""
    if runner_up is not None:
        raw = max(floor_cpm_micros, runner_up.bid_cpm_micros)
    else:
        raw = max(floor_cpm_micros, int(winner.bid_cpm_micros * 0.85))
    return min(winner.bid_cpm_micros, max(1, raw))


class RTBEngine:
    """Coupled RTB auction orchestrator with atomic idempotency, freq-cap rollback & deactivation."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self.ledger = BudgetLedger(db_path)
        self.freq_cap = FrequencyCapManager()
        self.metrics = MetricsCollector()
        self.index = TargetingIndex(db_path)

    def handle_bid(self, request: BidRequest) -> BidResponse:
        t0 = time.perf_counter()
        now_ts = request.timestamp if request.timestamp is not None else time.time()

        candidates = self.index.match_top_candidates(
            request=request,
            has_budget=self.ledger.has_sufficient_budget,
            is_freq_allowed=lambda uid, c, ts: self.freq_cap.is_allowed(
                uid, c.campaign_id, c.freq_cap_limit, c.freq_cap_window_sec, ts
            ),
            now_ts=now_ts,
            top_k=2,
        )

        if not candidates:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.metrics.record_bid(request.request_id, False, elapsed_ms)
            return BidResponse(
                request_id=request.request_id,
                matched=False,
                campaign_id=None,
                bid_cpm_micros=0,
                price_micros=0,
                reason="no_eligible_campaign",
            )

        winner = candidates[0]
        runner_up = candidates[1] if len(candidates) > 1 else None
        price_micros = compute_clearing_price(winner, runner_up, request.floor_cpm_micros)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.metrics.record_bid(request.request_id, True, elapsed_ms, winner.campaign_id)
        return BidResponse(
            request_id=request.request_id,
            matched=True,
            campaign_id=winner.campaign_id,
            bid_cpm_micros=winner.bid_cpm_micros,
            price_micros=price_micros,
            reason="ok",
        )

    def handle_win(self, notice: WinNotice) -> WinResult:
        now_ts = notice.timestamp if notice.timestamp is not None else time.time()
        campaign = self.index.get_campaign(notice.campaign_id)
        if campaign is None:
            res = WinResult(
                request_id=notice.request_id,
                accepted=False,
                reason="campaign_not_found",
            )
            self.metrics.record_win(notice.request_id, False, False, 0)
            return res

        # Step 1: Claim request_id atomically BEFORE mutating frequency cap so retries never consume cap slots
        if not self.ledger.claim_request_id(notice.request_id):
            state = self.ledger.get_budget_state(notice.campaign_id)
            rem = state.remaining_micros if state is not None else 0
            res = WinResult(
                request_id=notice.request_id,
                accepted=False,
                duplicate=True,
                charged_micros=0,
                remaining_micros=rem,
                reason="duplicate_request_id",
            )
            self.metrics.record_win(notice.request_id, False, True, 0)
            return res

        # Step 2: Atomically validate and reserve frequency cap slot
        if not self.freq_cap.check_and_record(
            notice.user_id,
            campaign.campaign_id,
            campaign.freq_cap_limit,
            campaign.freq_cap_window_sec,
            now_ts,
            request_id=notice.request_id,
        ):
            self.ledger.release_request_id(notice.request_id)
            state = self.ledger.get_budget_state(notice.campaign_id)
            rem = state.remaining_micros if state is not None else 0
            res = WinResult(
                request_id=notice.request_id,
                accepted=False,
                duplicate=False,
                charged_micros=0,
                remaining_micros=rem,
                reason="frequency_capped",
            )
            self.metrics.record_win(notice.request_id, False, False, 0)
            return res

        # Step 3: Atomically charge budget; rollback freq cap & request_id claim on failure
        res = self.ledger.charge_win(
            request_id=notice.request_id,
            campaign_id=notice.campaign_id,
            user_id=notice.user_id,
            price_micros=notice.price_micros,
            now_ts=now_ts,
            request_already_claimed=True,
        )
        if not res.accepted:
            self.freq_cap.rollback_record(notice.user_id, campaign.campaign_id, now_ts)
            self.ledger.release_request_id(notice.request_id)
            if res.remaining_micros < campaign.bid_cpm_micros:
                self.index.deactivate_campaign(campaign.campaign_id)
        elif res.remaining_micros < campaign.bid_cpm_micros:
            self.index.deactivate_campaign(campaign.campaign_id)

        self.metrics.record_win(
            notice.request_id, res.accepted, res.duplicate, res.charged_micros
        )
        return res

    def get_budget(self, campaign_id: int) -> Optional[BudgetState]:
        return self.ledger.get_budget_state(campaign_id)

    def get_metrics(self) -> MetricsSnapshot:
        return self.metrics.snapshot()

    def flush(self) -> None:
        self.ledger.flush()

    def close(self) -> None:
        self.ledger.close()


def create_app(engine: Optional[RTBEngine] = None) -> FastAPI:
    db_path = os.environ.get("RTB_DB_PATH", "/app/data/campaigns.db")
    owns_engine = engine is None
    if engine is None:
        if not os.path.exists(db_path):
            generate_campaigns_db(db_path, num_campaigns=50_000, seed=20261226)
        rtb = RTBEngine(db_path)
    else:
        rtb = engine

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            rtb.flush()
            if owns_engine:
                rtb.close()

    app = FastAPI(title="Ad-Tech RTB & Budget Pacing Service", version="1.0.0", lifespan=lifespan)

    @app.get("/health")
    def health() -> dict:
        total, active = rtb.index.stats()
        return {"status": "ok", "campaigns_total": total, "campaigns_active": active}

    @app.post("/bid", response_model=BidResponse)
    def bid(req: BidRequest) -> BidResponse:
        return rtb.handle_bid(req)

    @app.post("/win", response_model=WinResult)
    def win(notice: WinNotice) -> WinResult:
        return rtb.handle_win(notice)

    @app.get("/metrics", response_model=MetricsSnapshot)
    def metrics() -> MetricsSnapshot:
        return rtb.get_metrics()

    @app.post("/admin/flush")
    def admin_flush() -> dict:
        rtb.flush()
        return {"flushed": True}

    @app.get("/campaigns/{campaign_id}/budget", response_model=BudgetState)
    def campaign_budget(campaign_id: int) -> BudgetState:
        state = rtb.get_budget(campaign_id)
        if state is None:
            raise HTTPException(status_code=404, detail="campaign_not_found")
        return state

    return app
