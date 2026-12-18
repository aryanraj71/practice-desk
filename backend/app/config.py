"""Central configuration. Every secret is read from the server environment only.

Nothing in this module is ever sent to the browser.
"""
from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="PD_", extra="ignore")

    # --- runtime -----------------------------------------------------------------
    env: str = "development"  # development | test | production
    app_name: str = "Practice Desk"
    public_base_url: str = "http://localhost:3000"

    # --- database ----------------------------------------------------------------
    # Must be a NON-superuser role: superusers bypass row-level security.
    database_url: str = "postgresql+psycopg://pd_app:pd_app@/pd_dev?host=/tmp"
    db_pool_size: int = 5

    # --- auth / sessions -----------------------------------------------------------
    session_cookie_name: str = "pd_session"
    csrf_cookie_name: str = "pd_csrf"
    session_ttl_hours: int = 12
    cookie_secure: bool = False  # True in production (HTTPS)
    login_rate_limit_per_minute: int = 10
    api_rate_limit_per_minute: int = 240
    demo_password: str = Field(default="", repr=False)

    # --- uploads -------------------------------------------------------------------
    max_upload_bytes: int = 25 * 1024 * 1024  # 25 MB per file
    max_pdf_pages: int = 60
    max_image_pixels: int = 40_000_000  # ~ 6300 x 6300
    max_files_per_batch: int = 20
    max_pdfs_per_workspace: int = 50

    # --- storage -------------------------------------------------------------------
    storage_backend: str = "local"  # local | s3 | postgres
    storage_local_dir: str = "./var/storage"
    s3_bucket: str = ""
    s3_endpoint_url: str = ""  # e.g. Cloudflare R2 endpoint
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_region: str = "auto"

    # --- worker / queue -------------------------------------------------------------
    worker_concurrency: int = 2
    worker_poll_seconds: float = 1.0
    job_max_attempts: int = 3
    job_backoff_base_seconds: float = 2.0
    job_lease_seconds: int = 300  # stale running jobs are re-queued after this
    per_firm_max_running: int = 1  # fairness: one busy firm cannot take every worker slot
    ocr_dpi: int = 220
    tesseract_cmd: str = ""  # explicit path to tesseract(.exe); auto-detected when empty
    ocr_page_timeout_seconds: int = 60
    # Fault injection for the recovery demo: "index:1" fails the first indexing attempt
    # of documents whose filename contains "__transient__". Never enabled by default.
    fault_injection: str = ""

    # --- LLM / vision (optional, OpenAI-compatible endpoint) -------------------------
    # Works with Gemini's OpenAI-compatible endpoint, Groq, OpenRouter, OpenAI, etc.
    llm_base_url: str = ""
    llm_api_key: str = Field(default="", repr=False)
    llm_model: str = ""
    llm_vision_model: str = ""
    llm_timeout_seconds: float = 30.0
    llm_max_calls_per_document: int = 6

    # --- search / cache --------------------------------------------------------------
    search_top_k: int = 8
    cache_ttl_seconds: int = 3600
    cache_max_entries_per_workspace: int = 500
    retrieval_version: str = "r3"  # bump to invalidate every cached answer

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_base_url and self.llm_api_key and self.llm_model)

    @property
    def vision_enabled(self) -> bool:
        return bool(self.llm_base_url and self.llm_api_key and (self.llm_vision_model or self.llm_model))

    @property
    def is_production(self) -> bool:
        return self.env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
