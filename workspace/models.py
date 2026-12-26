"""Shared domain models and API schemas for the Ad-Tech RTB engine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from pydantic import BaseModel, Field


@dataclass(slots=True)
class Campaign:
    campaign_id: int
    advertiser_id: int
    status: str
    geo: str
    device: str
    category: str
    bid_cpm_micros: int
    budget_micros: int
    spent_micros: int
    freq_cap_limit: int
    freq_cap_window_sec: int


class BidRequest(BaseModel):
    request_id: str = Field(..., min_length=1, max_length=128)
    user_id: str = Field(..., min_length=1, max_length=128)
    geo: str
    device: str
    category: str
    floor_cpm_micros: int = Field(ge=0)
    timestamp: Optional[float] = None


class BidResponse(BaseModel):
    request_id: str
    matched: bool
    campaign_id: Optional[int] = None
    bid_cpm_micros: int = 0
    price_micros: int = 0
    reason: str = "ok"


class WinNotice(BaseModel):
    request_id: str = Field(..., min_length=1, max_length=128)
    campaign_id: int
    user_id: str = Field(..., min_length=1, max_length=128)
    price_micros: int = Field(gt=0)
    timestamp: Optional[float] = None


class WinResult(BaseModel):
    request_id: str
    accepted: bool
    duplicate: bool = False
    charged_micros: int = 0
    remaining_micros: int = 0
    reason: str = "ok"


class BudgetState(BaseModel):
    campaign_id: int
    budget_micros: int
    spent_micros: int
    remaining_micros: int
    active: bool


class MetricsSnapshot(BaseModel):
    total_bid_requests: int
    total_bids_matched: int
    total_no_bids: int
    total_wins_accepted: int
    total_wins_rejected: int
    total_duplicate_wins: int
    total_spend_micros: int
    p50_ms: float
    p95_ms: float
    p99_ms: float
    retained_metric_samples: int
