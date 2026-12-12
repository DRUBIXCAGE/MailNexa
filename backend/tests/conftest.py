from __future__ import annotations

import uuid

import pytest

from app.core.auth import get_current_user, owner_scope
from app.core.config import get_app_settings
from app.main import app as fastapi_app
from app.models.user import ROLE_SUPERADMIN, User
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


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "real_auth: run without the logged-in test user override")


@pytest.fixture(autouse=True)
def _logged_in_test_user(request: pytest.FixtureRequest):
    """Most tests exercise app features, not login: act as a logged-in superadmin.

    Tests marked @pytest.mark.real_auth go through the real cookie/session flow.
    """
    if request.node.get_closest_marker("real_auth"):
        fastapi_app.dependency_overrides.pop(get_current_user, None)
        fastapi_app.dependency_overrides.pop(owner_scope, None)
        yield
        return
    fake = User(
        id=uuid.uuid4(), email="tests@mailnexa.test", name="Test Admin", password_hash="x",
        role=ROLE_SUPERADMIN, is_active=True, must_change_password=False,
    )
    fastapi_app.dependency_overrides[get_current_user] = lambda: fake
    # Feature tests predate multi-user data: run them without per-owner filtering.
    fastapi_app.dependency_overrides[owner_scope] = lambda: fake
    yield
    fastapi_app.dependency_overrides.pop(get_current_user, None)
    fastapi_app.dependency_overrides.pop(owner_scope, None)
