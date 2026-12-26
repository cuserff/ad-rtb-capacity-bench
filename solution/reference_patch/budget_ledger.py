"""Optimized Sharded Atomic Budget Ledger with Idempotency & Batched SQLite WAL Persistence."""

from __future__ import annotations

import sqlite3
import threading
import time
from typing import Dict, List, Optional, Set, Tuple

from workspace.models import BudgetState, WinResult

NUM_SHARDS = 256
FLUSH_BATCH_SIZE = 2_000


class BudgetLedger:
    """In-memory sharded atomic budget ledger backed by batched SQLite WAL commits."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._campaign_locks = [threading.Lock() for _ in range(NUM_SHARDS)]
        self._req_locks = [threading.Lock() for _ in range(NUM_SHARDS)]
        self._db_lock = threading.Lock()

        self._budget: Dict[int, int] = {}
        self._spent: Dict[int, int] = {}
        self._active: Dict[int, bool] = {}
        self._settled_requests: Set[str] = set()

        self._pending_wins: List[Tuple[str, int, str, int, float]] = []
        self._dirty_campaigns: Set[int] = set()
        self._pending_lock = threading.Lock()

        self._conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute("PRAGMA busy_timeout=30000;")
        self._load_state()

    def _load_state(self) -> None:
        with self._db_lock:
            rows = self._conn.execute(
                "SELECT campaign_id, budget_micros, spent_micros, status FROM campaigns"
            ).fetchall()
            for cid, budget, spent, status in rows:
                self._budget[cid] = int(budget)
                self._spent[cid] = int(spent)
                self._active[cid] = status == "active"

            win_rows = self._conn.execute("SELECT request_id FROM settled_wins").fetchall()
            for (req_id,) in win_rows:
                self._settled_requests.add(req_id)

    def _campaign_lock(self, campaign_id: int) -> threading.Lock:
        return self._campaign_locks[campaign_id & (NUM_SHARDS - 1)]

    def _req_lock(self, request_id: str) -> threading.Lock:
        return self._req_locks[hash(request_id) & (NUM_SHARDS - 1)]

    def has_sufficient_budget(self, campaign_id: int, required_micros: int) -> bool:
        budget = self._budget.get(campaign_id)
        if budget is None or not self._active.get(campaign_id, False):
            return False
        return (budget - self._spent[campaign_id]) >= required_micros

    def is_settled(self, request_id: str) -> bool:
        return request_id in self._settled_requests

    def claim_request_id(self, request_id: str) -> bool:
        """Atomically claim a request_id for settlement. Returns False if already claimed."""
        with self._req_lock(request_id):
            if request_id in self._settled_requests:
                return False
            self._settled_requests.add(request_id)
            return True

    def release_request_id(self, request_id: str) -> None:
        """Release a claimed request_id when settlement fails before charging."""
        with self._req_lock(request_id):
            self._settled_requests.discard(request_id)

    def charge_win(
        self,
        request_id: str,
        campaign_id: int,
        user_id: str,
        price_micros: int,
        now_ts: Optional[float] = None,
        request_already_claimed: bool = False,
    ) -> WinResult:
        """Atomically validate idempotency and deduct budget with zero overspend."""
        ts = now_ts if now_ts is not None else time.time()

        if not request_already_claimed:
            if not self.claim_request_id(request_id):
                rem = max(0, self._budget.get(campaign_id, 0) - self._spent.get(campaign_id, 0))
                return WinResult(
                    request_id=request_id,
                    accepted=False,
                    duplicate=True,
                    charged_micros=0,
                    remaining_micros=rem,
                    reason="duplicate_request_id",
                )

        if campaign_id not in self._budget:
            if not request_already_claimed:
                self.release_request_id(request_id)
            return WinResult(
                request_id=request_id,
                accepted=False,
                duplicate=False,
                charged_micros=0,
                remaining_micros=0,
                reason="campaign_not_found",
            )

        with self._campaign_lock(campaign_id):
            budget = self._budget[campaign_id]
            spent = self._spent[campaign_id]
            active = self._active[campaign_id]

            if not active:
                if not request_already_claimed:
                    self.release_request_id(request_id)
                return WinResult(
                    request_id=request_id,
                    accepted=False,
                    duplicate=False,
                    charged_micros=0,
                    remaining_micros=max(0, budget - spent),
                    reason="campaign_inactive",
                )

            if (budget - spent) < price_micros:
                if not request_already_claimed:
                    self.release_request_id(request_id)
                return WinResult(
                    request_id=request_id,
                    accepted=False,
                    duplicate=False,
                    charged_micros=0,
                    remaining_micros=max(0, budget - spent),
                    reason="insufficient_budget",
                )

            new_spent = spent + price_micros
            self._spent[campaign_id] = new_spent
            remaining = budget - new_spent

        should_flush = False
        with self._pending_lock:
            self._pending_wins.append((request_id, campaign_id, user_id, price_micros, ts))
            self._dirty_campaigns.add(campaign_id)
            if len(self._pending_wins) >= FLUSH_BATCH_SIZE:
                should_flush = True

        if should_flush:
            self.flush()

        return WinResult(
            request_id=request_id,
            accepted=True,
            duplicate=False,
            charged_micros=price_micros,
            remaining_micros=remaining,
            reason="ok",
        )

    def get_budget_state(self, campaign_id: int) -> Optional[BudgetState]:
        if campaign_id not in self._budget:
            return None
        with self._campaign_lock(campaign_id):
            budget = self._budget[campaign_id]
            spent = self._spent[campaign_id]
            active = self._active[campaign_id]
        return BudgetState(
            campaign_id=campaign_id,
            budget_micros=budget,
            spent_micros=spent,
            remaining_micros=budget - spent,
            active=(active and budget > spent),
        )

    def total_spend_micros(self) -> int:
        return sum(self._spent.values())

    def all_overspent_campaigns(self) -> Dict[int, Tuple[int, int]]:
        overspent: Dict[int, Tuple[int, int]] = {}
        for cid, budget in self._budget.items():
            spent = self._spent[cid]
            if spent > budget:
                overspent[cid] = (budget, spent)
        return overspent

    def flush(self) -> None:
        with self._pending_lock:
            if not self._pending_wins and not self._dirty_campaigns:
                return
            wins_batch = self._pending_wins
            dirty_ids = list(self._dirty_campaigns)
            self._pending_wins = []
            self._dirty_campaigns = set()

        with self._db_lock:
            # Snapshot spent_micros while holding _db_lock and use MAX() so concurrent
            # flushes can never roll spent_micros backward in SQLite.
            campaign_updates = []
            for cid in dirty_ids:
                with self._campaign_lock(cid):
                    campaign_updates.append((self._spent[cid], cid))

            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE")
                if campaign_updates:
                    cur.executemany(
                        "UPDATE campaigns SET spent_micros = MAX(spent_micros, ?) WHERE campaign_id = ?",
                        campaign_updates,
                    )
                if wins_batch:
                    cur.executemany(
                        """
                        INSERT OR IGNORE INTO settled_wins
                            (request_id, campaign_id, user_id, price_micros, settled_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        wins_batch,
                    )
                self._conn.commit()
            except Exception:
                try:
                    self._conn.rollback()
                except Exception:
                    pass
                # Re-queue failed batch so no settled wins or spend deltas are lost
                with self._pending_lock:
                    self._pending_wins.extend(wins_batch)
                    self._dirty_campaigns.update(dirty_ids)
                raise

    def close(self) -> None:
        try:
            self.flush()
        finally:
            with self._db_lock:
                self._conn.close()
