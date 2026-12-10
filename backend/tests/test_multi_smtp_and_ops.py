from __future__ import annotations

import socketserver
import threading
import time
import uuid
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import get_app_settings
from app.core.database import Base, get_db
from app.main import app as fastapi_app
import app.models  # noqa: F401
from app.modules.queue import celery_app as celery_mod
from app.modules.queue import tasks as queue_tasks
from app.modules.queue import worker_service
from app.services import send_service


def _start_smtp_server(*, fail_auth: bool = False):
    received: list[str] = []

    class _StoreMockSmtpServer(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True
        block_on_close = False

    class _Handler(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            self.request.settimeout(2.0)
            self.wfile.write(b"220 localhost ESMTP StoreServer\r\n")
            self.wfile.flush()
            in_data = False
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
                        self.wfile.write(b"250 2.0.0 Ok: queued\r\n")
                        self.wfile.flush()
                    continue
                cmd = line.decode("utf-8", errors="replace").strip()
                up = cmd.upper()
                if up.startswith("EHLO") or up.startswith("HELO"):
                    self.wfile.write(b"250-localhost\r\n250-AUTH PLAIN LOGIN\r\n250 OK\r\n")
                elif up.startswith("AUTH") or (fail_auth and up.startswith("MAIL FROM")):
                    if fail_auth:
                        self.wfile.write(b"535 5.7.8 Authentication credentials invalid\r\n")
                    else:
                        self.wfile.write(b"235 2.7.0 Authentication successful\r\n")
                elif up.startswith("MAIL FROM:"):
                    received.append(cmd)
                    self.wfile.write(b"250 2.1.0 Ok\r\n")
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

    srv = _StoreMockSmtpServer(("127.0.0.1", 0), _Handler)
    thr = threading.Thread(target=srv.serve_forever, daemon=True)
    thr.start()
    return srv, srv.server_address[1], received


@pytest.fixture()
def multi_smtp_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "multi_smtp.db"
    engine = create_engine(
        f"sqlite+pysqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    fernet_key = Fernet.generate_key().decode("utf-8")
    temp_dir = tmp_path / "temp_invoices"
    temp_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("MAILNEXA_ENCRYPTION_KEY", fernet_key)
    monkeypatch.setenv("TEMP_INVOICE_DIR", str(temp_dir))
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")
    get_app_settings.cache_clear()
    celery_mod.celery_app.conf.task_always_eager = True

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(send_service, "SessionLocal", TestSession)
    monkeypatch.setattr(worker_service, "SessionLocal", TestSession)
    monkeypatch.setattr(queue_tasks, "SessionLocal", TestSession)
    fastapi_app.dependency_overrides[get_db] = override_get_db

    srv_a, port_a, recv_a = _start_smtp_server(fail_auth=False)
    srv_b, port_b, recv_b = _start_smtp_server(fail_auth=False)
    srv_bad, port_bad, _ = _start_smtp_server(fail_auth=True)

    try:
        yield TestClient(fastapi_app), {
            "port_a": port_a,
            "recv_a": recv_a,
            "port_b": port_b,
            "recv_b": recv_b,
            "port_bad": port_bad,
        }
    finally:
        srv_a.shutdown()
        srv_a.server_close()
        srv_b.shutdown()
        srv_b.server_close()
        srv_bad.shutdown()
        srv_bad.server_close()
        fastapi_app.dependency_overrides.clear()
        get_app_settings.cache_clear()
        engine.dispose()


def test_provider_presets_no_shopify_and_multi_smtp_crud_masking_csv(multi_smtp_env) -> None:
    client, ctx = multi_smtp_env

    # 1. Provider catalog includes Amazon SES, SendGrid, Postmark, etc. and NEVER Shopify
    providers = client.get("/api/smtp-accounts/providers").json()
    keys = {p["key"] for p in providers}
    assert "amazon_ses" in keys
    assert "sendgrid" in keys
    assert "postmark" in keys
    assert "gmail" in keys
    assert "shopify" not in keys

    # Shopify rejected if submitted directly
    bad_prov = client.post(
        "/api/smtp-accounts",
        json={
            "name": "Wrong Store",
            "provider": "shopify",
            "smtp_host": "smtp.example.com",
            "smtp_port": 587,
            "security_mode": "STARTTLS",
            "sender_email": "billing@store.com",
        },
    )
    assert bad_prov.status_code == 422

    # 2. Amazon SES auto-builds host from region; password stored encrypted & masked
    ses_res = client.post(
        "/api/smtp-accounts",
        json={
            "name": "SES Store West",
            "provider": "amazon_ses",
            "aws_region": "us-west-2",
            "smtp_host": "",
            "smtp_port": 587,
            "security_mode": "STARTTLS",
            "username": "AKIAEXAMPLE",
            "password": "my-top-secret-password",
            "sender_name": "West Store",
            "sender_email": "invoices@weststore.com",
            "per_minute_limit": 15,
            "daily_limit": 400,
        },
    )
    assert ses_res.status_code == 201
    ses = ses_res.json()
    assert ses["smtp_host"] == "email-smtp.us-west-2.amazonaws.com"
    assert ses["has_password"] is True
    assert ses["masked_password"] == "••••••"
    assert "my-top-secret-password" not in ses_res.text
    assert ses["sender_domain"] == "weststore.com"

    # 3. Edit leaving password blank preserves existing saved password
    edit_res = client.put(
        f"/api/smtp-accounts/{ses['id']}",
        json={
            "name": "Local Relay A",
            "provider": "custom_smtp",
            "smtp_host": "127.0.0.1",
            "smtp_port": ctx["port_a"],
            "security_mode": "NONE",
            "username": "",
            "password": "",
            "sender_name": "West Store Updated",
            "sender_email": "invoices@weststore.com",
            "per_minute_limit": 25,
            "daily_limit": 600,
        },
    )
    assert edit_res.status_code == 200
    assert edit_res.json()["has_password"] is True
    assert edit_res.json()["masked_password"] == "••••••"

    # Test connection per account works
    test_res = client.post(f"/api/smtp-accounts/{ses['id']}/test", json={})
    assert test_res.status_code == 200
    assert test_res.json()["success"] is True

    # 4. Upload SMTP accounts CSV with 1 valid Mailgun + 1 rejected row (bad email + shopify)
    csv_bytes = (
        "name,provider,host,port,tls,username,password,from_email,from_name,daily_limit,per_minute_limit\n"
        "Mailgun Shop,mailgun,smtp.mailgun.org,587,STARTTLS,postmaster@mg.shop.com,secret1,billing@shop.com,Shop Billing,1000,30\n"
        "Bad Shop,shopify,smtp.bad.com,587,STARTTLS,user,secret2,not-an-email,Bad,0,10\n"
    ).encode("utf-8")
    imp_res = client.post(
        "/api/smtp-accounts/import-csv",
        files={"file": ("accounts.csv", csv_bytes, "text/csv")},
    )
    assert imp_res.status_code == 200
    imp_json = imp_res.json()
    assert imp_json["imported_count"] == 1
    assert imp_json["rejected_count"] == 1
    assert "secret1" not in imp_res.text

    rej_csv = client.get(f"/api/smtp-accounts/imports/{imp_json['import_batch_id']}/rejected.csv")
    assert rej_csv.status_code == 200
    assert "not-an-email" in rej_csv.text

    # Audit log tracks account lifecycle
    logs = client.get("/api/smtp-accounts/audit-logs").json()
    actions = {l["action"] for l in logs}
    assert {"CREATE_ACCOUNT", "UPDATE_ACCOUNT", "TEST_ACCOUNT", "CSV_IMPORT_ACCOUNT"} <= actions


def _import_store_csv(client: TestClient, *, smtp_account_id: str | None, rows: list[tuple[str, str, str]]) -> list[dict]:
    lines = ["customer_name,customer_email,product_name,quantity,unit_price,source_order_reference"]
    for cname, cemail, ref in rows:
        lines.append(f"{cname},{cemail},Product X,1,20.00,{ref}")
    payload = "\n".join(lines).encode("utf-8")

    form_data = {"smtp_account_id": smtp_account_id} if smtp_account_id else {}
    up = client.post(
        "/api/imports/upload",
        data=form_data,
        files={"file": ("store.csv", payload, "text/csv")},
    )
    assert up.status_code == 200
    bid = up.json()["batch_id"]
    mapping = {
        "customer_name": "customer_name",
        "customer_email": "customer_email",
        "product_name": "product_name",
        "quantity": "quantity",
        "unit_price": "unit_price",
        "source_order_reference": "source_order_reference",
    }
    assert client.post(f"/api/imports/{bid}/validate", json={"column_mapping": mapping}).status_code == 200
    commit = client.post(f"/api/imports/{bid}/commit", json={"smtp_account_id": smtp_account_id} if smtp_account_id else {})
    return commit


def test_store_binding_domain_alignment_hard_caps_cooling_and_auto_pause(multi_smtp_env) -> None:
    client, ctx = multi_smtp_env

    # Create Store A (limit 1/min) and Store B (limit 5/min) on distinct domains
    acct_a = client.post(
        "/api/smtp-accounts",
        json={
            "name": "Store A Sender",
            "provider": "custom_smtp",
            "smtp_host": "127.0.0.1",
            "smtp_port": ctx["port_a"],
            "security_mode": "NONE",
            "username": "",
            "sender_name": "Store A",
            "sender_email": "billing@storea.com",
            "per_minute_limit": 1,
            "daily_limit": 100,
        },
    ).json()
    acct_b = client.post(
        "/api/smtp-accounts",
        json={
            "name": "Store B Sender",
            "provider": "custom_smtp",
            "smtp_host": "127.0.0.1",
            "smtp_port": ctx["port_b"],
            "security_mode": "NONE",
            "username": "",
            "sender_name": "Store B",
            "sender_email": "billing@storeb.com",
            "per_minute_limit": 5,
            "daily_limit": 100,
        },
    ).json()

    # Committing without selecting an SMTP account when 2+ exist fails cleanly
    unbound = _import_store_csv(client, smtp_account_id=None, rows=[("U1", "u1@example.com", "UNBOUND-1")])
    assert unbound.status_code == 400

    # Import 2 orders for Store A, 1 order for Store B
    assert _import_store_csv(
        client,
        smtp_account_id=acct_a["id"],
        rows=[("A1", "a1@example.com", "REF-A1"), ("A2", "a2@example.com", "REF-A2")],
    ).status_code == 200
    assert _import_store_csv(
        client,
        smtp_account_id=acct_b["id"],
        rows=[("B1", "b1@example.com", "REF-B1")],
    ).status_code == 200

    orders = client.get("/api/orders").json()
    ord_a1 = next(o for o in orders if o["customer_email"] == "a1@example.com")
    ord_a2 = next(o for o in orders if o["customer_email"] == "a2@example.com")
    ord_b1 = next(o for o in orders if o["customer_email"] == "b1@example.com")

    # Reassigning ord_a2 to Store B (mismatched domain vs batch A) is blocked at send time
    assert (
        client.patch(
            f"/api/orders/{ord_a2['id']}/smtp-account",
            json={"smtp_account_id": acct_b["id"]},
        ).status_code
        == 200
    )
    mismatch = client.post(
        "/api/emails/send-batch",
        json={"idempotency_key": str(uuid.uuid4()), "order_ids": [ord_a2["id"]]},
    )
    assert mismatch.status_code == 400
    assert "domain mismatch" in mismatch.json()["detail"].lower()

    # Restore ord_a2 back to Store A
    assert (
        client.patch(
            f"/api/orders/{ord_a2['id']}/smtp-account",
            json={"smtp_account_id": acct_a["id"]},
        ).status_code
        == 200
    )

    # Send Store A's 2 orders AND Store B's 1 order:
    # Store A hits per_minute_limit=1 (A1 sends, A2 cools without rotating to B!), while Store B sends B1!
    send_res = client.post(
        "/api/emails/send-batch",
        json={
            "idempotency_key": str(uuid.uuid4()),
            "order_ids": [ord_a1["id"], ord_a2["id"], ord_b1["id"]],
        },
    )
    assert send_res.status_code == 200

    time.sleep(0.2)
    a1_detail = client.get(f"/api/orders/{ord_a1['id']}").json()
    a2_detail = client.get(f"/api/orders/{ord_a2['id']}").json()
    b1_detail = client.get(f"/api/orders/{ord_b1['id']}").json()

    assert a1_detail["send_status"] == "ACCEPTED"
    assert a2_detail["send_status"] == "QUEUED"  # paused/cooling, NEVER sent via Store B
    assert b1_detail["send_status"] == "ACCEPTED"  # Store B proceeded concurrently!

    # Confirm Store A account transitioned to COOLING with 1/1 per_minute usage, and B sent through B
    accts_now = {a["id"]: a for a in client.get("/api/smtp-accounts").json()}
    assert accts_now[acct_a["id"]]["status"] == "COOLING"
    assert accts_now[acct_a["id"]]["sent_last_minute"] == 1
    assert len(ctx["recv_a"]) == 1
    assert len(ctx["recv_b"]) == 1

    # Auth error pauses account automatically without rotating
    acct_bad = client.post(
        "/api/smtp-accounts",
        json={
            "name": "Bad Auth Store",
            "provider": "custom_smtp",
            "smtp_host": "127.0.0.1",
            "smtp_port": ctx["port_bad"],
            "security_mode": "NONE",
            "username": "bad",
            "password": "bad",
            "sender_name": "Bad Store",
            "sender_email": "billing@badstore.com",
            "per_minute_limit": 10,
            "daily_limit": 100,
        },
    ).json()
    assert _import_store_csv(
        client,
        smtp_account_id=acct_bad["id"],
        rows=[("F1", "f1@example.com", "REF-F1")],
    ).status_code == 200
    ord_f1 = next(o for o in client.get("/api/orders").json() if o["customer_email"] == "f1@example.com")
    client.post(
        "/api/emails/send-batch",
        json={"idempotency_key": str(uuid.uuid4()), "order_ids": [ord_f1["id"]]},
    )
    time.sleep(0.2)
    accts_after = {a["id"]: a for a in client.get("/api/smtp-accounts").json()}
    assert accts_after[acct_bad["id"]]["status"] == "PAUSED"
    assert any(
        l["action"] == "AUTO_PAUSE_ACCOUNT"
        for l in client.get("/api/smtp-accounts/audit-logs").json()
    )


def test_bulk_cancel_filters_exports_resend_from_history_and_health(multi_smtp_env) -> None:
    client, ctx = multi_smtp_env

    acct_a = client.post(
        "/api/smtp-accounts",
        json={
            "name": "Primary Store",
            "provider": "sendgrid",
            "smtp_host": "127.0.0.1",
            "smtp_port": ctx["port_a"],
            "security_mode": "NONE",
            "username": "apikey",
            "sender_name": "Primary",
            "sender_email": "billing@primary.com",
            "per_minute_limit": 20,
            "daily_limit": 500,
            "is_default": True,
        },
    ).json()
    acct_b = client.post(
        "/api/smtp-accounts",
        json={
            "name": "Secondary Store",
            "provider": "mailgun",
            "smtp_host": "127.0.0.1",
            "smtp_port": ctx["port_b"],
            "security_mode": "NONE",
            "username": "postmaster",
            "sender_name": "Secondary",
            "sender_email": "billing@secondary.com",
            "per_minute_limit": 20,
            "daily_limit": 500,
        },
    ).json()

    assert _import_store_csv(
        client,
        smtp_account_id=acct_a["id"],
        rows=[("Buyer One", "one@example.com", "R1")],
    ).status_code == 200
    assert _import_store_csv(
        client,
        smtp_account_id=acct_b["id"],
        rows=[
            ("Buyer Two", "two@example.com", "R2"),
            ("Buyer Three", "three@example.com", "R3"),
        ],
    ).status_code == 200

    all_orders = client.get("/api/orders").json()
    o1 = next(o for o in all_orders if o["customer_email"] == "one@example.com")
    o2 = next(o for o in all_orders if o["customer_email"] == "two@example.com")
    o3 = next(o for o in all_orders if o["customer_email"] == "three@example.com")

    # Send o1 -> ACCEPTED
    client.post(
        "/api/emails/send-batch",
        json={"idempotency_key": str(uuid.uuid4()), "order_ids": [o1["id"]]},
    )
    time.sleep(0.15)

    # Bulk cancel o1 (already sent -> skipped) and o2 & o3 (pending -> cancelled)
    bulk = client.post(
        "/api/orders/bulk-cancel",
        json={"order_ids": [o1["id"], o2["id"], o3["id"]], "reason": "Bulk wrong list"},
    )
    assert bulk.status_code == 200
    bj = bulk.json()
    assert bj["cancelled_count"] == 2
    assert bj["skipped_count"] == 1
    assert o1["order_number"] in bj["skipped_order_numbers"]
    assert {o2["order_number"], o3["order_number"]} == set(bj["cancelled_order_numbers"])

    # Orders filters + CSV export respecting active filters
    cancelled_list = client.get("/api/orders?status=CANCELLED").json()
    assert len(cancelled_list) == 2

    filtered_search = client.get(f"/api/orders?search=one@example.com&smtp_account_id={acct_a['id']}").json()
    assert len(filtered_search) == 1
    assert filtered_search[0]["id"] == o1["id"]

    exp_orders = client.get("/api/orders/export.csv?status=CANCELLED")
    assert exp_orders.status_code == 200
    assert "two@example.com" in exp_orders.text
    assert "one@example.com" not in exp_orders.text

    # Resend from Email History uses SAME order & invoice through order's assigned SMTP
    hist = client.get(f"/api/emails/history?status=ACCEPTED&provider=sendgrid&smtp_account_id={acct_a['id']}").json()
    assert len(hist) == 1
    orig_job = hist[0]

    resend = client.post(f"/api/emails/{orig_job['id']}/resend", json={})
    assert resend.status_code == 200
    time.sleep(0.15)

    hist_after = client.get(f"/api/emails/history?search={o1['order_number']}").json()
    assert len(hist_after) == 2
    assert hist_after[0]["order_number"] == o1["order_number"]
    assert hist_after[0]["invoice_number"] == o1["invoice_number"]
    assert hist_after[0]["state"] == "ACCEPTED"

    # CSV export for history respects filters
    exp_hist = client.get(f"/api/emails/history/export.csv?provider=sendgrid")
    assert exp_hist.status_code == 200
    assert "one@example.com" in exp_hist.text

    # Health check & Dashboard report API, Worker, Redis, Renderer statuses
    h = client.get("/api/health").json()
    assert h["api"]["status"] == "up"
    assert h["worker"]["status"] == "up"
    assert "redis" in h
    assert h["renderer"]["available"] is True

    dash = client.get("/api/dashboard").json()
    assert dash["api_status"] == "up"
    assert dash["worker_status"] == "up"
    assert dash["renderer_available"] is True

    # Each SMTP account reports accurate sendout counts on both Dashboard & SMTP Accounts endpoints
    sendout_by_id = {row["id"]: row for row in dash["smtp_sendouts"]}
    assert sendout_by_id[acct_a["id"]]["sent_total"] == 2
    assert sendout_by_id[acct_a["id"]]["accepted_total"] == 2
    assert sendout_by_id[acct_a["id"]]["failed_total"] == 0
    assert sendout_by_id[acct_b["id"]]["sent_total"] == 0

    acct_list = {row["id"]: row for row in client.get("/api/smtp-accounts").json()}
    assert acct_list[acct_a["id"]]["sent_total"] == 2
    assert acct_list[acct_a["id"]]["accepted_total"] == 2
    assert acct_list[acct_b["id"]]["sent_total"] == 0
