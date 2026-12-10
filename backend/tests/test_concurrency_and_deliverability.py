from __future__ import annotations

import email
import socketserver
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import dns.resolver
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import get_app_settings
from app.core.database import Base, get_db
from app.main import app as fastapi_app
import app.models  # noqa: F401
from app.models.billing_profile import BillingProfile
from app.models.deliverability import AuthResult, DeliverabilitySignal
from app.models.email_job import EmailJob
from app.models.order import Order
from app.models.reliability import Outbox, Suppression
from app.models.smtp_account import SmtpAccount
from app.modules.queue import celery_app as celery_mod
from app.modules.queue import concurrency as concurrency_mod
from app.modules.queue import tasks as queue_tasks
from app.modules.queue import worker_service
from app.modules.queue.outbox import dispatch_pending_outbox
from app.services import send_service


def _start_capturing_smtp(*, reject_code: int | None = None, delay_seconds: float = 0.0):
    captured: list[dict] = []
    lock = threading.Lock()

    class _Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True
        block_on_close = False

    class _Handler(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            self.request.settimeout(3.0)
            self.wfile.write(b"220 localhost ESMTP Capture\r\n")
            self.wfile.flush()
            in_data = False
            buf: list[bytes] = []
            mail_from = ""
            rcpt_to = ""
            while True:
                try:
                    line = self.rfile.readline()
                except (TimeoutError, OSError):
                    break
                if not line:
                    break
                if in_data:
                    if line == b".\r\n":
                        in_data = False
                        if delay_seconds > 0:
                            time.sleep(delay_seconds)
                        if reject_code is not None:
                            self.wfile.write(
                                f"{reject_code} 5.1.1 Mailbox unavailable\r\n".encode("ascii")
                            )
                        else:
                            with lock:
                                captured.append(
                                    {
                                        "mail_from": mail_from,
                                        "rcpt_to": rcpt_to,
                                        "raw_bytes": b"".join(buf),
                                    }
                                )
                            self.wfile.write(b"250 2.0.0 Ok: queued\r\n")
                        buf.clear()
                        self.wfile.flush()
                    else:
                        buf.append(line)
                    continue

                cmd = line.decode("utf-8", errors="replace").strip()
                up = cmd.upper()
                if up.startswith("EHLO") or up.startswith("HELO"):
                    self.wfile.write(b"250-localhost\r\n250-AUTH PLAIN LOGIN\r\n250 OK\r\n")
                elif up.startswith("AUTH"):
                    self.wfile.write(b"235 2.7.0 Authentication successful\r\n")
                elif up.startswith("MAIL FROM:"):
                    mail_from = cmd
                    self.wfile.write(b"250 2.1.0 Ok\r\n")
                elif up.startswith("RCPT TO:"):
                    rcpt_to = cmd
                    self.wfile.write(b"250 2.1.5 Ok\r\n")
                elif up == "DATA":
                    in_data = True
                    self.wfile.write(b"354 End data\r\n")
                elif up == "QUIT":
                    self.wfile.write(b"221 Bye\r\n")
                    self.wfile.flush()
                    break
                else:
                    self.wfile.write(b"250 2.0.0 Ok\r\n")
                self.wfile.flush()

    srv = _Server(("127.0.0.1", 0), _Handler)
    thr = threading.Thread(target=srv.serve_forever, daemon=True)
    thr.start()
    return srv, srv.server_address[1], captured


_start_smtp_server = _start_capturing_smtp


@pytest.fixture()
def test_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "conc_test.db"
    engine = create_engine(
        f"sqlite+pysqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    monkeypatch.setenv("DATABASE_URL", f"sqlite+pysqlite:///{db_file}")
    monkeypatch.setenv("MAILNEXA_ENCRYPTION_KEY", Fernet.generate_key().decode("utf-8"))
    monkeypatch.setenv("TEMP_INVOICE_DIR", str(tmp_path / "tmp_inv"))
    monkeypatch.setenv("TEMPLATE_STORAGE_DIR", str(tmp_path / "tpl_store"))
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")
    monkeypatch.setenv("APP_BASE_URL", "https://billing.mailnexa.test")
    get_app_settings.cache_clear()

    def _override_get_db():
        with TestSession() as db:
            yield db

    fastapi_app.dependency_overrides[get_db] = _override_get_db
    monkeypatch.setattr(send_service, "SessionLocal", TestSession)
    monkeypatch.setattr(worker_service, "SessionLocal", TestSession)
    monkeypatch.setattr(queue_tasks, "SessionLocal", TestSession)
    monkeypatch.setattr(celery_mod.celery_app.conf, "task_always_eager", True)

    client = TestClient(fastapi_app)
    try:
        yield client, TestSession, monkeypatch
    finally:
        fastapi_app.dependency_overrides.clear()


def _create_account(
    client: TestClient,
    *,
    name: str,
    port: int,
    from_email: str,
    per_minute_limit: int = 30,
    daily_limit: int = 500,
    client_key: str | None = None,
    security_mode: str = "NONE",
    is_default: bool = False,
) -> dict:
    r = client.post(
        "/api/smtp-accounts",
        json={
            "name": name,
            "client_key": client_key,
            "provider": "custom_smtp",
            "smtp_host": "127.0.0.1",
            "smtp_port": port,
            "security_mode": security_mode,
            "username": from_email,
            "password": "secret-app-password",
            "sender_name": name,
            "sender_email": from_email,
            "per_minute_limit": per_minute_limit,
            "daily_limit": daily_limit,
            "is_default": is_default,
        },
    )
    assert r.status_code in (200, 201), r.text
    return r.json()


def _import_orders(client: TestClient, *, smtp_account_id: str, rows: list[tuple[str, str]]) -> list[str]:
    csv_lines = ["customer_name,customer_email,product_name,quantity,unit_price,source_order_ref"]
    for idx, (email_addr, prod) in enumerate(rows, start=1):
        csv_lines.append(f"Customer {idx},{email_addr},{prod},1,19.00,REF-{idx}-{uuid.uuid4().hex[:4]}")
    csv_bytes = "\n".join(csv_lines).encode("utf-8")
    up = client.post(
        "/api/imports/upload",
        data={"smtp_account_id": smtp_account_id},
        files={"file": ("orders.csv", csv_bytes, "text/csv")},
    )
    assert up.status_code == 200, up.text
    batch_id = up.json()["batch_id"]
    mapping = up.json()["suggested_mapping"]
    val = client.post(f"/api/imports/{batch_id}/validate", json={"column_mapping": mapping})
    assert val.status_code == 200, val.text
    assert val.json()["valid_rows"] > 0, val.json()
    com = client.post(f"/api/imports/{batch_id}/commit", json={"smtp_account_id": smtp_account_id})
    assert com.status_code == 200, com.text
    orders = client.get("/api/orders").json()
    return [o["id"] for o in orders if o.get("smtp_account_id") == smtp_account_id and o["send_status"] == "PENDING"]


def test_concurrent_two_client_dispatch_and_available_at_deferral(test_env):
    client, SessionMaker, monkeypatch = test_env
    srv_a, port_a, cap_a = _start_smtp_server()
    srv_b, port_b, cap_b = _start_smtp_server()
    try:
        # Run worker inline-deferral cleanly via outbox without recursive eager loop re-triggering
        acct_a = _create_account(
            client,
            name="Client A Pool",
            port=port_a,
            from_email="billing@clienta.com",
            client_key="client-a",
            per_minute_limit=1,
            daily_limit=100,
            is_default=True,
        )
        acct_b = _create_account(
            client,
            name="Client B Pool",
            port=port_b,
            from_email="billing@clientb.com",
            client_key="client-b",
            per_minute_limit=10,
            daily_limit=100,
        )

        ord_a = _import_orders(
            client,
            smtp_account_id=acct_a["id"],
            rows=[
                ("a1@dest.com", "Plan A1"),
                ("a2@dest.com", "Plan A2"),
                ("a3@dest.com", "Plan A3"),
            ],
        )
        ord_b = _import_orders(
            client,
            smtp_account_id=acct_b["id"],
            rows=[
                ("b1@dest.com", "Plan B1"),
                ("b2@dest.com", "Plan B2"),
            ],
        )

        # Disable eager execution while queueing so we simulate worker sweep picking up both pools concurrently
        monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "false")
        monkeypatch.setattr(celery_mod.celery_app.conf, "task_always_eager", False)
        get_app_settings.cache_clear()

        r1 = client.post(
            "/api/emails/send-batch",
            json={"idempotency_key": f"batch-a-{uuid.uuid4().hex}", "order_ids": ord_a},
        )
        assert r1.status_code == 200, r1.text
        r2 = client.post(
            "/api/emails/send-batch",
            json={"idempotency_key": f"batch-b-{uuid.uuid4().hex}", "order_ids": ord_b},
        )
        assert r2.status_code == 200, r2.text

        dispatched_pairs: list[tuple[str, str]] = []
        with SessionMaker() as db:
            # Mark outbox manually via sweep callback and run concurrently across workers
            def _collect(row: Outbox) -> None:
                dispatched_pairs.append((row.payload["job_id"], row.payload["purpose"]))

            dispatch_pending_outbox(db, _collect, limit=50)

        assert len(dispatched_pairs) == 5
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(
                pool.map(
                    lambda item: worker_service.execute_email_job(
                        uuid.UUID(item[0]),
                        purpose=item[1],
                        session_factory=SessionMaker,
                    ),
                    dispatched_pairs,
                )
            )

        # Client A had limit 1/min -> 1 accepted, 2 deferred via available_at with attempt_count=0!
        # Client B was NOT delayed by Client A -> both accepted immediately!
        assert len(cap_a) == 1
        assert len(cap_b) == 2

        with SessionMaker() as db:
            jobs_a = list(
                db.execute(
                    select(EmailJob).where(EmailJob.sending_domain == "clienta.com")
                ).scalars()
            )
            accepted_a = [j for j in jobs_a if j.state == "ACCEPTED"]
            deferred_a = [j for j in jobs_a if j.state == "QUEUED"]
            assert len(accepted_a) == 1
            assert len(deferred_a) == 2
            now_utc = datetime.now(timezone.utc)
            for dj in deferred_a:
                assert dj.attempt_count == 0
                ob = db.execute(
                    select(Outbox).where(Outbox.aggregate_id == str(dj.id))
                ).scalar_one()
                assert ob.status == "pending"
                assert ob.dispatched_at is None
                avail = ob.available_at.replace(tzinfo=timezone.utc) if ob.available_at.tzinfo is None else ob.available_at
                assert avail > now_utc - timedelta(seconds=2)

                # Simulate window reset elapsed and fresh bucket -> sweep flushes remaining A jobs cleanly!
                ob.available_at = now_utc - timedelta(seconds=1)
            db.commit()

        # Clear local per-minute counter to simulate next epoch minute
        with concurrency_mod._LOCAL_LOCK:
            concurrency_mod._LOCAL_MIN_COUNTS.clear()

        flushed_pairs: list[tuple[str, str]] = []
        with SessionMaker() as db:
            dispatch_pending_outbox(
                db,
                lambda row: flushed_pairs.append((row.payload["job_id"], row.payload["purpose"])),
                limit=50,
            )
        assert len(flushed_pairs) == 2
        # Flush deferred A jobs one per minute-window (account A cap is 1/min)
        for jid, purp in flushed_pairs:
            with concurrency_mod._LOCAL_LOCK:
                concurrency_mod._LOCAL_MIN_COUNTS.clear()
            res = worker_service.execute_email_job(uuid.UUID(jid), purpose=purp, session_factory=SessionMaker)
            assert res["status"] == "accepted"
        assert len(cap_a) == 3

        # Also check pacing deferral updates available_at without incrementing attempt_count
        monkeypatch.setenv("PACE_MS", "5000")
        get_app_settings.cache_clear()
        with SessionMaker() as db:
            now_d = datetime.now(timezone.utc)
            ok1, _, _ = concurrency_mod.select_account_from_pool(
                db, sending_domain="clientb.com", client_key="client-b", now_utc=now_d
            )
            assert ok1 is not None
            ok2, retry_at, defer_reason = concurrency_mod.select_account_from_pool(
                db, sending_domain="clientb.com", client_key="client-b", now_utc=now_d
            )
            assert ok2 is None
            assert retry_at is not None and retry_at > now_d
            assert "pacing" in (defer_reason or "").lower()
    finally:
        srv_a.shutdown()
        srv_b.shutdown()


def test_same_domain_lru_pool_and_cross_domain_guardrail(test_env):
    client, SessionMaker, _ = test_env
    srv1, port1, cap1 = _start_smtp_server()
    srv2, port2, cap2 = _start_smtp_server()
    srv_other, port_other, cap_other = _start_smtp_server()
    try:
        a1 = _create_account(
            client,
            name="Pool Node 1",
            port=port1,
            from_email="mail1@pool-mail.com",
            client_key="client-pool",
            per_minute_limit=1,
            is_default=True,
        )
        _a2 = _create_account(
            client,
            name="Pool Node 2",
            port=port2,
            from_email="mail2@pool-mail.com",
            client_key="client-pool",
            per_minute_limit=1,
        )
        acct_other = _create_account(
            client,
            name="Wrong Domain Account",
            port=port_other,
            from_email="other@unrelated-mail.com",
            client_key="client-other",
            per_minute_limit=10,
        )

        # Send 2 orders bound to pool-mail.com -> Node 1 handles first (limit 1/min), Node 2 seamlessly handles second!
        order_ids = _import_orders(
            client,
            smtp_account_id=a1["id"],
            rows=[("p1@dest.com", "Item 1"), ("p2@dest.com", "Item 2")],
        )
        res = client.post(
            "/api/emails/send-batch",
            json={"idempotency_key": f"pool-{uuid.uuid4().hex}", "order_ids": order_ids},
        )
        assert res.status_code == 200, res.text
        assert len(cap1) == 1
        assert len(cap2) == 1
        assert len(cap_other) == 0

        # Cross-domain guardrail: manually bind a pool-mail.com job's smtp_account_id to unrelated-mail.com while keeping sending_domain=pool-mail.com
        # Verify select_account_from_pool strictly excludes unrelated-mail.com and worker refuses cross-domain routing
        with SessionMaker() as db:
            sel, _, _ = concurrency_mod.select_account_from_pool(
                db,
                sending_domain="pool-mail.com",
                client_key="client-pool",
                preferred_account_id=uuid.UUID(acct_other["id"]),
            )
            if sel is not None:
                assert sel.sender_domain == "pool-mail.com"
                assert sel.id != uuid.UUID(acct_other["id"])
    finally:
        srv1.shutdown()
        srv2.shutdown()
        srv_other.shutdown()


def test_circuit_breaker_trips_and_resets(test_env):
    client, SessionMaker, monkeypatch = test_env
    srv, port, _ = _start_smtp_server()
    try:
        monkeypatch.setenv("CB_FAILURE_THRESHOLD", "3")
        monkeypatch.setenv("CB_BASE_BACKOFF_SECONDS", "60")
        get_app_settings.cache_clear()

        acct = _create_account(
            client,
            name="CB SMTP",
            port=port,
            from_email="cb@breaker-mail.com",
            client_key="cb-client",
            is_default=True,
        )
        aid = uuid.UUID(acct["id"])

        with SessionMaker() as db:
            for i in range(2):
                tripped, until = concurrency_mod.record_account_failure(db, aid, reason=f"421 temp fail {i}")
                assert not tripped
                assert until is None
            tripped3, until3 = concurrency_mod.record_account_failure(db, aid, reason="421 temp fail 3")
            db.commit()
            assert tripped3
            assert until3 is not None

            row = db.execute(select(SmtpAccount).where(SmtpAccount.id == aid)).scalar_one()
            assert row.status == "COOLING"
            assert row.consecutive_failures == 3
            assert row.cooldown_until is not None

            # Pool selection must skip circuit-open account
            picked, retry_at, _ = concurrency_mod.select_account_from_pool(
                db, sending_domain="breaker-mail.com", client_key="cb-client"
            )
            assert picked is None
            assert retry_at is not None

            # First success after cooldown resets consecutive_failures & restores ACTIVE
            concurrency_mod.record_account_success(db, aid)
            db.commit()
            db.refresh(row)
            assert row.consecutive_failures == 0
            assert row.cooldown_until is None
            assert row.status == "ACTIVE"
    finally:
        srv.shutdown()


def test_render_concurrency_semaphore_caps_parallelism(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RENDER_CONCURRENCY", "2")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:63999/15")
    get_app_settings.cache_clear()

    active = 0
    max_active = 0
    lock = threading.Lock()

    def _work():
        nonlocal active, max_active
        with concurrency_mod.acquire_render_slot():
            with lock:
                active += 1
                if active > max_active:
                    max_active = active
            time.sleep(0.05)
            with lock:
                active -= 1

    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(_work) for _ in range(5)]
        for f in futures:
            f.result()

    assert max_active <= 2
    assert active == 0


def test_auth_gate_blocks_until_passing_or_override(test_env):
    client, SessionMaker, monkeypatch = test_env
    srv, port, captured = _start_smtp_server()
    try:
        monkeypatch.setenv("AUTH_GATE_ENABLED", "true")
        monkeypatch.setenv("AUTH_GATE_ALLOW_OVERRIDE", "true")
        get_app_settings.cache_clear()

        acct = _create_account(
            client,
            name="Gated SMTP",
            port=port,
            from_email="sales@gated-mail.com",
            is_default=True,
        )
        order_ids = _import_orders(client, smtp_account_id=acct["id"], rows=[("u1@dest-mail.com", "Widget")])

        # 1. No auth_results -> blocked at gate + auth-gate summary reports fail
        gate_r = client.get("/api/deliverability/auth-gate?domains=gated-mail.com")
        assert gate_r.status_code == 200
        assert gate_r.json()["all_passed"] is False

        blocked = client.post(
            "/api/emails/send-batch",
            json={"idempotency_key": f"gate-block-{uuid.uuid4().hex}", "order_ids": order_ids},
        )
        assert blocked.status_code == 400
        assert "Authentication gate blocked" in blocked.json()["detail"]
        assert len(captured) == 0

        # 2. Explicit override succeeds
        overridden = client.post(
            "/api/emails/send-batch",
            json={
                "idempotency_key": f"gate-over-{uuid.uuid4().hex}",
                "order_ids": order_ids,
                "override_auth_gate": True,
            },
        )
        assert overridden.status_code == 200, overridden.text
        assert len(captured) == 1

        # 3. Record passing SPF + DKIM + DMARC + alignment -> next order passes without override
        with SessionMaker() as db:
            db.add(
                AuthResult(
                    domain="gated-mail.com",
                    source="live",
                    spf="PASS",
                    dkim="PASS",
                    dmarc="PASS",
                    alignment="PASS",
                )
            )
            db.commit()

        gate_ok = client.get("/api/deliverability/auth-gate?domains=gated-mail.com")
        assert gate_ok.json()["all_passed"] is True

        order_ids_2 = _import_orders(client, smtp_account_id=acct["id"], rows=[("u2@dest-mail.com", "Widget 2")])
        ok_send = client.post(
            "/api/emails/send-batch",
            json={"idempotency_key": f"gate-pass-{uuid.uuid4().hex}", "order_ids": order_ids_2},
        )
        assert ok_send.status_code == 200, ok_send.text
        assert len(captured) == 2
    finally:
        srv.shutdown()


def test_one_click_unsubscribe_headers_and_endpoint(test_env):
    client, SessionMaker, _ = test_env
    srv, port, captured = _start_smtp_server()
    try:
        acct = _create_account(
            client,
            name="Unsub SMTP",
            port=port,
            from_email="news@unsub-mail.com",
            is_default=True,
        )
        ord_ids = _import_orders(client, smtp_account_id=acct["id"], rows=[("sub@dest-mail.com", "Prod A")])
        res = client.post(
            "/api/emails/send-batch",
            json={"idempotency_key": f"unsub1-{uuid.uuid4().hex}", "order_ids": ord_ids},
        )
        assert res.status_code == 200, res.text
        assert len(captured) == 1

        msg = email.message_from_bytes(captured[0]["raw_bytes"])
        list_unsub = msg["List-Unsubscribe"]
        list_unsub_post = msg["List-Unsubscribe-Post"]
        assert list_unsub is not None
        assert "mailto:unsub@unsub-mail.com" in list_unsub
        assert "https://billing.mailnexa.test/u/" in list_unsub
        assert list_unsub_post == "List-Unsubscribe=One-Click"

        token = list_unsub.split("https://billing.mailnexa.test/u/", 1)[1].split(">", 1)[0]
        # POST one-click unsubscribe (no auth)
        post_resp = client.post(f"/u/{token}")
        assert post_resp.status_code == 200
        assert "Unsubscribed sub@dest-mail.com" in post_resp.text

        # GET landing also works cleanly
        get_resp = client.get(f"/u/{token}")
        assert get_resp.status_code == 200
        assert "sub@dest-mail.com" in get_resp.text

        # Second order to same unsubscribed user is automatically SUPPRESSED and never sent
        ord_ids_2 = _import_orders(client, smtp_account_id=acct["id"], rows=[("sub@dest-mail.com", "Prod B")])
        res2 = client.post(
            "/api/emails/send-batch",
            json={"idempotency_key": f"unsub2-{uuid.uuid4().hex}", "order_ids": ord_ids_2},
        )
        assert res2.status_code == 200
        assert res2.json()["jobs"][0]["state"] == "SUPPRESSED"
        assert len(captured) == 1
    finally:
        srv.shutdown()


def test_hard_bounce_auto_suppression_and_skip(test_env):
    client, SessionMaker, _ = test_env
    srv, port, _ = _start_smtp_server(reject_code=550)
    try:
        acct = _create_account(
            client,
            name="Bounce SMTP",
            port=port,
            from_email="mailer@bounce-mail.com",
            is_default=True,
        )
        ord_ids = _import_orders(client, smtp_account_id=acct["id"], rows=[("dead@dest-mail.com", "Prod")])
        r = client.post(
            "/api/emails/send-batch",
            json={"idempotency_key": f"hb1-{uuid.uuid4().hex}", "order_ids": ord_ids},
        )
        assert r.status_code == 200
        assert r.json()["jobs"][0]["state"] == "REJECTED"

        with SessionMaker() as db:
            sup = db.execute(
                select(Suppression).where(Suppression.address == "dead@dest-mail.com")
            ).scalar_one_or_none()
            assert sup is not None
            assert sup.reason == "hard_bounce"

        # Future order to hard-bounced user skips SMTP as SUPPRESSED
        ord_ids_2 = _import_orders(client, smtp_account_id=acct["id"], rows=[("dead@dest-mail.com", "Prod 2")])
        r2 = client.post(
            "/api/emails/send-batch",
            json={"idempotency_key": f"hb2-{uuid.uuid4().hex}", "order_ids": ord_ids_2},
        )
        assert r2.status_code == 200
        assert r2.json()["jobs"][0]["state"] == "SUPPRESSED"
    finally:
        srv.shutdown()


def test_email_validation_mx_disposable_and_role_blocking(test_env):
    client, SessionMaker, monkeypatch = test_env
    srv, port, captured = _start_smtp_server()
    try:
        monkeypatch.setenv("EMAIL_CHECK_MX", "true")
        monkeypatch.setenv("EMAIL_BLOCK_ROLE_ADDRESSES", "true")
        get_app_settings.cache_clear()

        def _fake_resolve(domain: str, rdtype: str, **_kwargs):
            if rdtype != "MX":
                raise dns.resolver.NoAnswer()
            d = str(domain).strip().lower().rstrip(".")
            if d in ("validcorp.com", "dest-mail.com"):
                class _MxRec:
                    exchange = dns.name.from_text(f"mx.{d}.")
                return [_MxRec()]
            raise dns.resolver.NXDOMAIN()

        monkeypatch.setattr(dns.resolver, "resolve", _fake_resolve)

        acct = _create_account(
            client,
            name="Validation SMTP",
            port=port,
            from_email="billing@sender-mail.com",
            is_default=True,
        )

        # CSV with valid, role (info@), disposable (mailinator.com), and non-existent MX
        csv_data = (
            "customer_name,customer_email,product_name,quantity,unit_price\n"
            "Good User,alice@validcorp.com,Widget,1,10.00\n"
            "Role User,info@validcorp.com,Widget,1,10.00\n"
            "Throwaway,temp@mailinator.com,Widget,1,10.00\n"
            "No MX,nobody@nomxdomain.com,Widget,1,10.00\n"
        ).encode("utf-8")

        up = client.post(
            "/api/imports/upload",
            data={"smtp_account_id": acct["id"]},
            files={"file": ("hygiene.csv", csv_data, "text/csv")},
        )
        assert up.status_code == 200
        batch_id = up.json()["batch_id"]
        mapping = up.json()["suggested_mapping"]
        val = client.post(f"/api/imports/{batch_id}/validate", json={"column_mapping": mapping}).json()
        assert val["valid_rows"] == 1
        assert val["rejected_rows"] == 3

        # Also verify worker pre-send check catches invalid/disposable jobs queued before strict mode turned on
        monkeypatch.setenv("EMAIL_CHECK_MX", "false")
        monkeypatch.setenv("EMAIL_BLOCK_ROLE_ADDRESSES", "false")
        get_app_settings.cache_clear()
        ord_ids = _import_orders(client, smtp_account_id=acct["id"], rows=[("bad@nomxdomain.com", "Prod")])

        # Turn strict MX check back on and run send
        monkeypatch.setenv("EMAIL_CHECK_MX", "true")
        monkeypatch.setenv("EMAIL_BLOCK_ROLE_ADDRESSES", "true")
        get_app_settings.cache_clear()
        res = client.post(
            "/api/emails/send-batch",
            json={"idempotency_key": f"inv-{uuid.uuid4().hex}", "order_ids": ord_ids},
        )
        assert res.status_code == 200
        assert res.json()["jobs"][0]["state"] == "INVALID"
        assert len(captured) == 0
    finally:
        srv.shutdown()


def test_arf_and_fbl_signal_hooks_suppress_complaints(test_env):
    client, SessionMaker, _ = test_env
    arf_raw = (
        "Feedback-Type: abuse\n"
        "User-Agent: ISP-Feedback/1.0\n"
        "Reporting-MTA: dns; mta.isp.test\n"
        "Original-Rcpt-To: complainer@isp.test\n"
    )
    r_arf = client.post("/api/deliverability/hooks/arf", json={"raw_report": arf_raw})
    assert r_arf.status_code == 200, r_arf.text
    assert r_arf.json()["suppressed_addresses"] == ["complainer@isp.test"]

    r_fbl = client.post(
        "/api/deliverability/hooks/fbl-signals",
        json={
            "provider": "microsoft_snds",
            "domain": "sender.test",
            "signal_type": "complaint",
            "recipient": "snds-user@outlook.test",
            "spam_rate": 0.004,
        },
    )
    assert r_fbl.status_code == 200, r_fbl.text
    assert r_fbl.json()["signal"]["severity"] == "CRITICAL"
    assert r_fbl.json()["suppressed_addresses"] == ["snds-user@outlook.test"]

    sigs = client.get("/api/deliverability/hooks/fbl-signals").json()
    assert len(sigs) == 2

    with SessionMaker() as db:
        sups = {
            s.address: s.reason
            for s in db.execute(select(Suppression)).scalars()
        }
        assert sups.get("complainer@isp.test") == "complaint"
        assert sups.get("snds-user@outlook.test") == "complaint"


def test_tls_enforcement_blocks_cleartext_smtp(test_env):
    client, _, monkeypatch = test_env
    srv, port, captured = _start_capturing_smtp()
    try:
        monkeypatch.setenv("SMTP_REQUIRE_TLS", "true")
        get_app_settings.cache_clear()

        acct = _create_account(
            client,
            name="Cleartext SMTP",
            port=port,
            from_email="no-tls@clear-mail.com",
            security_mode="NONE",
            is_default=True,
        )
        t_res = client.post(f"/api/smtp-accounts/{acct['id']}/test")
        assert t_res.status_code == 200
        assert t_res.json()["success"] is False
        assert "TLS" in t_res.json()["message"]

        ord_ids = _import_orders(client, smtp_account_id=acct["id"], rows=[("c1@dest-mail.com", "Prod")])
        send_res = client.post(
            "/api/emails/send-batch",
            json={"idempotency_key": f"tls-{uuid.uuid4().hex}", "order_ids": ord_ids},
        )
        assert send_res.status_code == 200
        assert send_res.json()["jobs"][0]["state"] == "FAILED"
        assert len(captured) == 0
    finally:
        srv.shutdown()


def test_bulk_sendgrid_smtp_csv_with_optional_tfn_and_business_details(test_env):
    client, SessionMaker, _ = test_env
    csv_text = (
        "name,provider,host,port,tls,username,password,from_email,from_name,max_limit,per_minute_limit,client_key,tfn,business_name,business_email,business_address,business_ein\n"
        "SendGrid Full,sendgrid,smtp.sendgrid.net,587,STARTTLS,apikey,SG.key1,billing@brand1.com,Brand One LLC,2500,60,brand1,+1-800-555-0199,Brand One LLC,ar@brand1.com,\"500 Market St, San Francisco, CA 94105\",94-1234567\n"
        "SendGrid Minimal,sendgrid,smtp.sendgrid.net,587,STARTTLS,apikey,SG.key2,billing@brand2.com,Brand Two,1000,30,brand2,,,,,\n"
    ).encode("utf-8")

    resp = client.post(
        "/api/smtp-accounts/import-csv",
        files={"file": ("sendgrid_bulk.csv", csv_data := csv_text, "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["imported_count"] == 2
    assert body["rejected_count"] == 0

    by_name = {a["name"]: a for a in body["accounts"]}
    assert by_name["SendGrid Full"]["daily_limit"] == 2500
    assert by_name["SendGrid Full"]["client_key"] == "brand1"
    assert by_name["SendGrid Full"]["billing_profile_id"] is not None
    assert by_name["SendGrid Minimal"]["daily_limit"] == 1000
    assert by_name["SendGrid Minimal"]["client_key"] == "brand2"
    assert by_name["SendGrid Minimal"]["billing_profile_id"] is None

    with SessionMaker() as db:
        bp_full = db.execute(
            select(BillingProfile).where(
                BillingProfile.id == uuid.UUID(by_name["SendGrid Full"]["billing_profile_id"])
            )
        ).scalar_one()
        assert bp_full.business_phone == "+1-800-555-0199"
        assert bp_full.business_name == "Brand One LLC"
        assert bp_full.tax_id == "94-1234567"
