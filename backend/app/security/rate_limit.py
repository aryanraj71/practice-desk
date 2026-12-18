"""Fixed-window rate limiting backed by the ``rate_limits`` table.

Postgres-backed so limits hold across API instances and restarts. One upsert per check.
"""
from __future__ import annotations

import hashlib
import random

from sqlalchemy import text

from app.api.errors import ApiError
from app.db.session import system_tx


def hashed(value: str) -> str:
    """Bucket keys never store raw e-mail addresses or tokens."""
    return hashlib.sha256(value.lower().encode()).hexdigest()[:32]


def hit(bucket: str, limit: int, window_seconds: int = 60) -> int:
    """Count one event in ``bucket``; raise 429 ``rate_limited`` when over ``limit``."""
    with system_tx() as conn:
        count = conn.execute(
            text(
                """
                INSERT INTO rate_limits (bucket, window_start, count)
                VALUES (:b, to_timestamp(floor(extract(epoch FROM now()) / :w) * :w), 1)
                ON CONFLICT (bucket, window_start)
                DO UPDATE SET count = rate_limits.count + 1
                RETURNING count
                """
            ),
            {"b": bucket, "w": window_seconds},
        ).scalar_one()
        if random.random() < 0.01:  # noqa: S311 - opportunistic cleanup of expired windows
            conn.execute(text("DELETE FROM rate_limits WHERE window_start < now() - interval '2 hours'"))
    if count > limit:
        raise ApiError(429, "rate_limited", "Too many requests. Try again shortly.",
                       headers={"Retry-After": str(window_seconds)})
    return count
