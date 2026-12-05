"""Rate limiting (per-IP hourly) and global daily LLM usage cap."""

from __future__ import annotations

from datetime import datetime, timezone

from groklens.db import Database


class RateLimitExceeded(Exception):
    """Raised when per-IP or global daily LLM cap is exceeded."""

    def __init__(self, message: str, retry_after_seconds: int = 3600) -> None:
        super().__init__(message)
        self.message = message
        self.retry_after_seconds = retry_after_seconds


def check_and_consume_ip_limit(db: Database, client_ip: str, limit_per_hour: int) -> None:
    """Enforce a sliding-hour fixed window per client IP on /api/analyze."""
    now = datetime.now(timezone.utc)
    hour_slot = now.strftime("%Y%m%d%H")
    bucket_key = f"ip:{client_ip}:{hour_slot}"
    current = db.get_bucket_count(bucket_key)
    if current >= limit_per_hour:
        seconds_left = 3600 - (now.minute * 60 + now.second)
        raise RateLimitExceeded(
            f"Hourly analysis rate limit ({limit_per_hour}/hour) exceeded for this IP.",
            retry_after_seconds=max(60, seconds_left),
        )
    db.increment_bucket(bucket_key, ttl_seconds=3600)


def check_and_consume_llm_daily_cap(db: Database, daily_cap: int) -> None:
    """Enforce global daily cap on external LLM API calls."""
    if daily_cap <= 0:
        raise RateLimitExceeded(
            "Global daily LLM analysis cap is set to 0.",
            retry_after_seconds=3600,
        )
    now = datetime.now(timezone.utc)
    day_slot = now.strftime("%Y%m%d")
    bucket_key = f"llm_daily:{day_slot}"
    current = db.get_bucket_count(bucket_key)
    if current >= daily_cap:
        raise RateLimitExceeded(
            f"Global daily Grok LLM cap ({daily_cap}/day) reached. Switch to offline mode or try tomorrow.",
            retry_after_seconds=3600,
        )
    db.increment_bucket(bucket_key, ttl_seconds=86400)
