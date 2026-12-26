"""Deterministic synthetic Ad-Tech campaign catalog & Zipfian RTB traffic generator.

All data is 100% synthetic and desensitized, generated solely from explicit PRNG seeds.
"""

from __future__ import annotations

import os
import random
import sqlite3
from typing import List, Sequence, Tuple

from workspace.models import BidRequest, Campaign

GEOS: Tuple[str, ...] = ("US", "GB", "DE", "JP", "SG", "CA", "AU", "FR")
DEVICES: Tuple[str, ...] = ("mobile", "desktop", "tablet", "ctv")
CATEGORIES: Tuple[str, ...] = (
    "ecommerce",
    "gaming",
    "fintech",
    "travel",
    "saas",
    "auto",
    "media",
    "health",
)


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS campaigns (
            campaign_id INTEGER PRIMARY KEY,
            advertiser_id INTEGER NOT NULL,
            status TEXT NOT NULL,
            geo TEXT NOT NULL,
            device TEXT NOT NULL,
            category TEXT NOT NULL,
            bid_cpm_micros INTEGER NOT NULL,
            budget_micros INTEGER NOT NULL,
            spent_micros INTEGER NOT NULL DEFAULT 0,
            freq_cap_limit INTEGER NOT NULL,
            freq_cap_window_sec INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS settled_wins (
            request_id TEXT PRIMARY KEY,
            campaign_id INTEGER NOT NULL,
            user_id TEXT NOT NULL,
            price_micros INTEGER NOT NULL,
            settled_at REAL NOT NULL
        );
        """
    )
    conn.commit()


def generate_campaigns_db(
    db_path: str,
    num_campaigns: int = 50_000,
    seed: int = 20261226,
    overwrite: bool = True,
) -> str:
    """Populate a deterministic SQLite database with synthetic ad campaigns."""
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    if overwrite and os.path.exists(db_path):
        for suffix in ("", "-wal", "-shm"):
            p = db_path + suffix
            if os.path.exists(p):
                os.remove(p)

    rng = random.Random(seed)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        init_schema(conn)

        rows: List[Tuple] = []
        for cid in range(1, num_campaigns + 1):
            advertiser_id = (cid % 2500) + 1
            # 90% active, 10% paused
            status = "active" if (cid % 10 != 0) else "paused"
            geo = GEOS[rng.randrange(len(GEOS))]
            device = DEVICES[rng.randrange(len(DEVICES))]
            category = CATEGORIES[rng.randrange(len(CATEGORIES))]

            # Skewed bids: top 5% are high-eCPM hot campaigns
            if cid <= max(1, num_campaigns // 20):
                bid_cpm_micros = rng.randint(12_000, 25_000)
                budget_micros = rng.randint(150_000, 800_000)
            else:
                bid_cpm_micros = rng.randint(500, 12_000)
                budget_micros = rng.randint(50_000, 5_000_000)

            freq_cap_limit = rng.choice((2, 3, 4, 5))
            freq_cap_window_sec = rng.choice((60, 180, 300))
            rows.append(
                (
                    cid,
                    advertiser_id,
                    status,
                    geo,
                    device,
                    category,
                    bid_cpm_micros,
                    budget_micros,
                    0,
                    freq_cap_limit,
                    freq_cap_window_sec,
                )
            )

        conn.executemany(
            """
            INSERT INTO campaigns (
                campaign_id, advertiser_id, status, geo, device, category,
                bid_cpm_micros, budget_micros, spent_micros,
                freq_cap_limit, freq_cap_window_sec
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def generate_zipf_requests(
    count: int = 5_000,
    seed: int = 20261227,
    user_pool_size: int = 4_000,
    base_timestamp: float = 1_700_000_000.0,
) -> List[BidRequest]:
    """Generate deterministic Zipfian RTB bid requests concentrating traffic on hot slices."""
    rng = random.Random(seed)
    requests: List[BidRequest] = []

    # Hot slices (top 2 geos x top 2 devices x top 2 categories receive ~65% traffic)
    hot_geos = GEOS[:2]
    hot_devices = DEVICES[:2]
    hot_cats = CATEGORIES[:2]

    for i in range(count):
        if rng.random() < 0.65:
            geo = hot_geos[rng.randrange(len(hot_geos))]
            device = hot_devices[rng.randrange(len(hot_devices))]
            category = hot_cats[rng.randrange(len(hot_cats))]
        else:
            geo = GEOS[rng.randrange(len(GEOS))]
            device = DEVICES[rng.randrange(len(DEVICES))]
            category = CATEGORIES[rng.randrange(len(CATEGORIES))]

        # Skewed user IDs: 30% traffic comes from 200 repeat users to stress freq caps
        if rng.random() < 0.30:
            uid = f"hot_user_{rng.randrange(200)}"
        else:
            uid = f"user_{rng.randrange(user_pool_size)}"

        floor = rng.choice((500, 1_000, 2_000, 5_000, 10_000))
        ts = base_timestamp + (i * 0.01)
        requests.append(
            BidRequest(
                request_id=f"req_{seed}_{i}",
                user_id=uid,
                geo=geo,
                device=device,
                category=category,
                floor_cpm_micros=floor,
                timestamp=ts,
            )
        )
    return requests


def load_all_campaigns(db_path: str) -> List[Campaign]:
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.execute(
            """
            SELECT campaign_id, advertiser_id, status, geo, device, category,
                   bid_cpm_micros, budget_micros, spent_micros,
                   freq_cap_limit, freq_cap_window_sec
            FROM campaigns
            ORDER BY campaign_id ASC
            """
        )
        return [Campaign(*row) for row in cur.fetchall()]
    finally:
        conn.close()


if __name__ == "__main__":
    out = generate_campaigns_db("/app/data/campaigns.db")
    print(f"Generated 50,000 synthetic campaigns at {out}")
