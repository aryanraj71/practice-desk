"""Security / HTTP-layer settings that only the API process needs.

Kept separate from ``app.config`` (shared by every module) but read from the same ``PD_``
environment namespace, so a single ``.env`` configures everything.
"""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class SecuritySettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="PD_", extra="ignore")

    # Sliding sessions: activity extends expiry by session_ttl_hours, but never beyond this.
    session_absolute_max_hours: int = 24 * 7
    # Only refresh last_seen/expires_at when older than this (avoids a write per request).
    session_refresh_seconds: int = 300

    password_min_length: int = 10
    password_max_length: int = 256

    # Number of trusted reverse proxies in front of the API (Next.js proxy = 1). With 0 the
    # socket peer address is used and X-Forwarded-For is ignored (cannot be spoofed).
    trusted_proxy_hops: int = 0

    # Request body limits. Upload requests get room for a full batch; everything else is small.
    max_json_body_bytes: int = 1 * 1024 * 1024

    # Rate limits (fixed one-minute / one-hour windows, stored in Postgres).
    signup_rate_limit_per_hour: int = 20
    invite_rate_limit_per_hour: int = 60
    invite_lookup_rate_limit_per_minute: int = 30

    invitation_ttl_hours: int = 24 * 7

    # OpenAPI docs are always on outside production; in production only with this flag.
    enable_api_docs: bool = False


@lru_cache
def get_security_settings() -> SecuritySettings:
    return SecuritySettings()
