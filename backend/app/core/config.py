from __future__ import annotations

import logging
import os
import tempfile
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator, AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), env_file_encoding="utf-8", extra="ignore")

    app_name: str = "MailNexa"
    app_base_url: str = Field(default="http://localhost:3000")
    database_url: str = Field(
        default="postgresql+psycopg://mailnexa:mailnexa_dev_password@localhost:5432/mailnexa"
    )
    redis_url: str = Field(default="redis://localhost:6379/0")
    celery_task_always_eager: bool = Field(default=False)
    mailnexa_encryption_key: str = Field(default="")
    temp_invoice_dir: str = Field(
        default_factory=lambda: str(Path(tempfile.gettempdir()) / "mailnexa_invoices")
    )
    template_storage_dir: str = Field(
        default_factory=lambda: str(Path("./data/templates").resolve())
    )
    invoice_output: str = Field(default="pdf_text")  # pdf_text | pdf_image
    strict_template_validation: bool = Field(default=False)
    temp_file_max_age_seconds: int = Field(default=3600, ge=60)
    worker_lease_seconds: int = Field(default=60, ge=15, le=600)
    # Outbox rows stuck in 'dispatching', or 'dispatched' while the job is still QUEUED/RETRYING,
    # for longer than this are re-queued automatically by the beat sweep (lost task recovery).
    outbox_stale_seconds: int = Field(default=600, ge=60, le=86400)
    default_max_attempts: int = Field(default=4, ge=1, le=10)
    worker_concurrency: int = Field(default=8, ge=1, le=64)
    render_concurrency: int = Field(default=2, ge=1, le=16)
    default_per_minute_limit: int = Field(default=20, ge=1, le=10000)
    default_daily_limit: int = Field(
        default=500,
        ge=1,
        le=1000000,
        validation_alias=AliasChoices("DEFAULT_DAILY_LIMIT", "PER_DAY_LIMIT", "default_daily_limit"),
    )
    smtp_pace_ms: int = Field(
        default=1000,
        ge=0,
        le=60000,
        validation_alias=AliasChoices("PACE_MS", "SMTP_PACE_MS", "smtp_pace_ms"),
    )
    cb_failure_threshold: int = Field(default=5, ge=1, le=50)
    cb_base_backoff_seconds: int = Field(default=60, ge=5, le=3600)
    cb_max_backoff_seconds: int = Field(default=1800, ge=30, le=86400)
    smtp_require_tls: bool = Field(default=True)
    auth_gate_enabled: bool = Field(default=True)
    auth_gate_allow_override: bool = Field(default=True)
    auth_cache_max_age_hours: int = Field(default=24, ge=1, le=168)
    email_check_mx: bool = Field(default=True)
    email_block_role_addresses: bool = Field(default=True)
    cors_origins: str = Field(default="http://localhost:3000,http://127.0.0.1:3000")
    smtp_timeout_seconds: int = Field(default=20, ge=3, le=120)

    # Login / users. The superadmin is created on startup from these when none exists yet.
    superadmin_email: str = Field(default="")
    superadmin_password: str = Field(default="")
    superadmin_name: str = Field(default="Super Admin")
    session_ttl_hours: int = Field(default=168, ge=1, le=24 * 90)
    cookie_secure: bool | None = Field(default=None)  # None = secure when APP_BASE_URL is https
    login_max_failures: int = Field(default=5, ge=1, le=100)
    login_lock_minutes: int = Field(default=15, ge=1, le=1440)

    @field_validator("cookie_secure", mode="before")
    @classmethod
    def _blank_cookie_secure(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @property
    def session_cookie_secure(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.app_base_url.strip().lower().startswith("https://")

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def temp_invoice_path(self) -> Path:
        return Path(os.path.expandvars(self.temp_invoice_dir)).resolve()

    @property
    def template_storage_path(self) -> Path:
        return Path(os.path.expandvars(self.template_storage_dir)).resolve()


@lru_cache(maxsize=1)
def get_app_settings() -> AppSettings:
    return AppSettings()


def configure_app_logging() -> None:
    """Ensure structured INFO logs for app.* appear in uvicorn (api) and celery (worker) logs."""
    app_logger = logging.getLogger("app")
    if not app_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        app_logger.addHandler(handler)
    app_logger.setLevel(logging.INFO)
    app_logger.propagate = False
