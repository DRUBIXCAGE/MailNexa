from __future__ import annotations

import logging
import os
import tempfile
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), env_file_encoding="utf-8", extra="ignore")

    app_name: str = "MailNexa"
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
    default_max_attempts: int = Field(default=4, ge=1, le=10)
    cors_origins: str = Field(default="http://localhost:3000,http://127.0.0.1:3000")
    smtp_timeout_seconds: int = Field(default=20, ge=3, le=120)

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
