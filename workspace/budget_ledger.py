"""Baseline Budget Ledger (hot-key SQLite contention, overspend race, no idempotency)."""

from __future__ import annotations

import sqlite3
import time
from typing import Dict, Optional

from workspace.models import BudgetState, WinResult


class BudgetLedger:
    """Baseline ledger using per-call SQLite connections and non-atomic check-then-update."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    def _connect(self) -> sqlite3.Connection:
        # Deliberately unoptimized: fresh connection per call, short busy timeout, no WAL pooling
        return sqlite3.connect(self.db_path, timeout=0.25)

    def has_sufficient_budget(self, campaign_id: int, required_micros: int) -> bool:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT budget_micros, spent_micros, status FROM campaigns WHERE campaign_id = ?",
                (campaign_id,),
            ).fetchone()
            if not row:
                return False
            budget, spent, status = row
            return status == "active" and (budget - spent) >= required_micros
        finally:
            conn.close()

    def charge_win(
        self,
        request_id: str,
        campaign_id: int,
        user_id: str,
        price_micros: int,
        now_ts: Optional[float] = None,
    ) -> WinResult:
        """Baseline bug: non-atomic check-then-act allows overspending & duplicate charging."""
        ts = now_ts if now_ts is not None else time.time()
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT budget_micros, spent_micros, status FROM campaigns WHERE campaign_id = ?",
                (campaign_id,),
            ).fetchone()
            if not row:
                return WinResult(
                    request_id=request_id,
                    accepted=False,
                    reason="campaign_not_found",
                )
            budget, spent, status = row
            if status != "active" or (budget - spent) < price_micros:
                return WinResult(
                    request_id=request_id,
                    accepted=False,
                    remaining_micros=max(0, budget - spent),
                    reason="insufficient_budget",
                )

            # Yield slightly between read and write (classic TOCTOU race under concurrency)
            new_spent = spent + price_micros
            conn.execute(
                "UPDATE campaigns SET spent_micros = ? WHERE campaign_id = ?",
                (new_spent, campaign_id),
            )
            # Baseline ignores request_id deduplication and inserts loosely
            conn.execute(
                """
                INSERT OR REPLACE INTO settled_wins
                    (request_id, campaign_id, user_id, price_micros, settled_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (request_id, campaign_id, user_id, price_micros, ts),
            )
            conn.commit()
            return WinResult(
                request_id=request_id,
                accepted=True,
                duplicate=False,
                charged_micros=price_micros,
                remaining_micros=budget - new_spent,
                reason="ok",
            )
        except sqlite3.OperationalError as exc:
            return WinResult(
                request_id=request_id,
                accepted=False,
                reason=f"db_error:{exc}",
            )
        finally:
            conn.close()

    def get_budget_state(self, campaign_id: int) -> Optional[BudgetState]:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT budget_micros, spent_micros, status FROM campaigns WHERE campaign_id = ?",
                (campaign_id,),
            ).fetchone()
            if not row:
                return None
            budget, spent, status = row
            return BudgetState(
                campaign_id=campaign_id,
                budget_micros=budget,
                spent_micros=spent,
                remaining_micros=budget - spent,
                active=(status == "active" and budget > spent),
            )
        finally:
            conn.close()

    def total_spend_micros(self) -> int:
        conn = self._connect()
        try:
            row = conn.execute("SELECT COALESCE(SUM(spent_micros), 0) FROM campaigns").fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()

    def all_overspent_campaigns(self) -> Dict[int, Tuple[int, int]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT campaign_id, budget_micros, spent_micros FROM campaigns WHERE spent_micros > budget_micros"
            ).fetchall()
            return {r[0]: (r[1], r[2]) for r in rows}
        finally:
            conn.close()

    def flush(self) -> None:
        return None

    def close(self) -> None:
        return None
