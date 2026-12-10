from __future__ import annotations

import pytest

from app.core.config import get_app_settings
from app.modules.queue import concurrency as concurrency_mod
from app.services import email_validation as validation_mod


def _reset_local_state() -> None:
    with concurrency_mod._LOCAL_LOCK:
        concurrency_mod._LOCAL_MIN_COUNTS.clear()
        concurrency_mod._LOCAL_DAY_COUNTS.clear()
        concurrency_mod._LOCAL_PACE_UNTIL.clear()
        concurrency_mod._LOCAL_CB_FAILURES.clear()
        concurrency_mod._LOCAL_CB_OPEN_UNTIL.clear()
        concurrency_mod._LOCAL_RENDER_SEMS.clear()
    with validation_mod._MX_CACHE_LOCK:
        validation_mod._MX_CACHE.clear()


@pytest.fixture(autouse=True)
def _default_test_guardrails(monkeypatch: pytest.MonkeyPatch):
    """Preserve legacy plaintext mock-SMTP tests while keeping prod defaults strict."""
    monkeypatch.setenv("SMTP_REQUIRE_TLS", "false")
    monkeypatch.setenv("AUTH_GATE_ENABLED", "false")
    monkeypatch.setenv("EMAIL_CHECK_MX", "false")
    monkeypatch.setenv("EMAIL_BLOCK_ROLE_ADDRESSES", "false")
    monkeypatch.setenv("PACE_MS", "0")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:63999/15")
    get_app_settings.cache_clear()
    _reset_local_state()
    yield
    get_app_settings.cache_clear()
    _reset_local_state()
