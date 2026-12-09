from __future__ import annotations

import io
import socketserver
import threading
import time
import uuid
from decimal import Decimal
from pathlib import Path

import pypdf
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


class _AcceptSmtpHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        self.wfile.write(b"220 localhost ESMTP OrderMgmtTest\r\n")
        self.wfile.flush()
        in_data = False
        while True:
            line = self.rfile.readline()
            if not line:
                break
            if in_data:
                if line == b".\r\n":
                    in_data = False
                    self.wfile.write(b"250 2.0.0 Ok: queued\r\n")
                    self.wfile.flush()
                continue
            cmd = line.decode("utf-8", errors="replace").strip().upper()
            if cmd.startswith("EHLO") or cmd.startswith("HELO"):
                self.wfile.write(b"250-localhost\r\n250 OK\r\n")
            elif cmd == "DATA":
                in_data = True
                self.wfile.write(b"354 End data with <CR><LF>.<CR><LF>\r\n")
            elif cmd == "QUIT":
                self.wfile.write(b"221 2.0.0 Bye\r\n")
                self.wfile.flush()
                break
            else:
                self.wfile.write(b"250 2.0.0 Ok\r\n")
            self.wfile.flush()


@pytest.fixture()
def om_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "order_mgmt.db"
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

    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _AcceptSmtpHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    client = TestClient(fastapi_app)
    client.put(
        "/api/settings/smtp",
        json={
            "smtp_host": "127.0.0.1",
            "smtp_port": port,
            "security_mode": "NONE",
            "username": "",
            "password": "secret",
            "sender_name": "MailNexa Test",
            "sender_email": "owner@example.com",
        },
    )

    try:
        yield client, temp_dir
    finally:
        server.shutdown()
        server.server_close()
        fastapi_app.dependency_overrides.clear()
        get_app_settings.cache_clear()
        engine.dispose()


def _import_two_orders(client: TestClient) -> list[dict]:
    csv_payload = (
        "customer_name,customer_email,product_name,quantity,unit_price,source_order_reference\n"
        "Alice One,shared@example.com,Widget Alpha,2,25.00,REF-A\n"
        "Alice Two,shared@example.com,Widget Beta,1,40.00,REF-B\n"
    ).encode("utf-8")
    up = client.post("/api/imports/upload", files={"file": ("batch.csv", csv_payload, "text/csv")})
    assert up.status_code == 200
    batch_id = up.json()["batch_id"]
    mapping = {
        "customer_name": "customer_name",
        "customer_email": "customer_email",
        "product_name": "product_name",
        "quantity": "quantity",
        "unit_price": "unit_price",
        "source_order_reference": "source_order_reference",
    }
    assert client.post(f"/api/imports/{batch_id}/validate", json={"column_mapping": mapping}).status_code == 200
    assert client.post(f"/api/imports/{batch_id}/commit").status_code == 200
    orders = client.get("/api/orders").json()
    assert len(orders) == 2
    return sorted(orders, key=lambda o: o["order_number"])


def test_edit_pending_contact_and_amounts_and_audit_log(om_env) -> None:
    client, _temp_dir = om_env
    order_a, order_b = _import_two_orders(client)

    # Bad email fails validation clearly
    bad = client.patch(
        f"/api/orders/{order_a['id']}/contact",
        json={
            "customer_name": "Alice Fixed",
            "customer_email": "missing-at.example.com",
        },
    )
    assert bad.status_code == 400
    assert "@" in bad.json()["detail"]

    # Valid contact fix keeps same order_number, invoice_number, and version 1,
    # and does not mutate order_b even though they initially shared Customer email
    ok = client.patch(
        f"/api/orders/{order_a['id']}/contact",
        json={
            "customer_name": "Alice Corrected",
            "customer_email": "alice.fixed@example.com",
            "customer_address": "123 Market St",
            "reason": "Typo in CSV email",
        },
    )
    assert ok.status_code == 200
    detail = ok.json()
    assert detail["order_number"] == order_a["order_number"]
    assert detail["invoice_number"] == order_a["invoice_number"]
    assert detail["invoice_version"] == 1
    assert detail["customer_name"] == "Alice Corrected"
    assert detail["customer_email"] == "alice.fixed@example.com"

    # Confirm order_b retained original email
    order_b_detail = client.get(f"/api/orders/{order_b['id']}").json()
    assert order_b_detail["customer_email"] == "shared@example.com"

    # Amount / item edit calculates with Decimal and increments invoice_version -> 2
    amt = client.patch(
        f"/api/orders/{order_a['id']}/amounts",
        json={
            "items": [
                {"product_name": "Widget Alpha", "quantity": "3", "unit_price": "25.10"},
            ],
            "tax": "5.00",
            "discount": "2.50",
            "shipping": "10.00",
            "currency": "USD",
            "reason": "Added 1 unit",
        },
    )
    assert amt.status_code == 200
    amt_detail = amt.json()
    assert amt_detail["order_number"] == order_a["order_number"]
    assert amt_detail["invoice_number"] == order_a["invoice_number"]
    assert amt_detail["invoice_version"] == 2
    assert Decimal(amt_detail["subtotal"]) == Decimal("75.30")
    assert Decimal(amt_detail["grand_total"]) == Decimal("87.80")

    # Preview & PDF reflect new version and totals
    prev = client.get(f"/api/orders/{order_a['id']}/invoice-preview")
    assert prev.status_code == 200
    assert prev.json()["invoice_version"] == 2
    assert Decimal(prev.json()["grand_total"]) == Decimal("87.80")

    pdf_res = client.get(f"/api/orders/{order_a['id']}/invoice-preview.pdf")
    assert pdf_res.status_code == 200
    reader = pypdf.PdfReader(io.BytesIO(pdf_res.content))
    pdf_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "(v2)" in pdf_text

    # Audit log captures contact edit, items/totals edits, and invoice_version bump
    actions_fields = {(log["action"], log["field_name"]) for log in amt_detail["audit_logs"]}
    assert ("EDIT_CONTACT", "customer_email") in actions_fields
    assert ("EDIT_AMOUNTS", "invoice_version") in actions_fields
    assert ("EDIT_AMOUNTS", "grand_total") in actions_fields


def test_select_orders_post_send_lock_and_new_invoice_version(om_env) -> None:
    client, _temp_dir = om_env
    order_a, order_b = _import_two_orders(client)

    # Empty selection rejected
    empty_send = client.post(
        "/api/emails/send-batch",
        json={"idempotency_key": str(uuid.uuid4()), "order_ids": []},
    )
    assert empty_send.status_code == 400

    # Send ONLY order_a
    send_res = client.post(
        "/api/emails/send-batch",
        json={"idempotency_key": str(uuid.uuid4()), "order_ids": [order_a["id"]]},
    )
    assert send_res.status_code == 200
    assert send_res.json()["total_jobs"] == 1

    # Wait briefly for eager send state update
    for _ in range(15):
        a_state = client.get(f"/api/orders/{order_a['id']}").json()["send_status"]
        if a_state == "ACCEPTED":
            break
        time.sleep(0.05)

    assert client.get(f"/api/orders/{order_a['id']}").json()["send_status"] == "ACCEPTED"
    assert client.get(f"/api/orders/{order_b['id']}").json()["send_status"] == "PENDING"

    # Inline editing & cancelling blocked once sent
    assert (
        client.patch(
            f"/api/orders/{order_a['id']}/contact",
            json={"customer_name": "Blocked", "customer_email": "blocked@example.com"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/orders/{order_a['id']}/cancel",
            json={"reason": "Too late"},
        ).status_code
        == 400
    )

    # Create new invoice version unlocks re-sending with incremented version
    ver_res = client.post(
        f"/api/orders/{order_a['id']}/new-invoice-version",
        json={
            "customer_name": "Alice Revised",
            "customer_email": "alice.revised@example.com",
            "reason": "Resend corrected invoice",
        },
    )
    assert ver_res.status_code == 200
    ver_json = ver_res.json()
    assert ver_json["invoice_version"] == 2
    assert ver_json["send_status"] == "PENDING"
    assert ver_json["invoice_number"] == order_a["invoice_number"]
    assert any(l["action"] == "CREATE_INVOICE_VERSION" for l in ver_json["audit_logs"])


def test_cancel_pending_order_preserves_records_and_reconciles_cleanly(om_env) -> None:
    client, _temp_dir = om_env
    order_a, order_b = _import_two_orders(client)

    # Cancel requires non-empty reason
    no_reason = client.post(f"/api/orders/{order_a['id']}/cancel", json={"reason": " "})
    assert no_reason.status_code in (400, 422)
    blank_reason = client.post(f"/api/orders/{order_a['id']}/cancel", json={"reason": "   "})
    assert blank_reason.status_code == 400

    cancel_res = client.post(
        f"/api/orders/{order_a['id']}/cancel",
        json={"reason": "Duplicate customer order"},
    )
    assert cancel_res.status_code == 200
    cancelled = cancel_res.json()
    assert cancelled["order_status"] == "CANCELLED"
    assert cancelled["send_status"] == "CANCELLED"
    assert cancelled["cancel_reason"] == "Duplicate customer order"
    assert cancelled["cancelled_at"] is not None
    assert cancelled["order_number"] == order_a["order_number"]
    assert cancelled["invoice_number"] == order_a["invoice_number"]

    # Dashboard ready_to_send excludes cancelled, tracks cancelled_orders
    dash = client.get("/api/dashboard").json()
    assert dash["total_orders"] == 2
    assert dash["ready_to_send"] == 1
    assert dash["cancelled_orders"] == 1

    # Batch send without order_ids only sends the remaining PENDING order_b, never cancelled order_a
    send_res = client.post(
        "/api/emails/send-batch",
        json={"idempotency_key": str(uuid.uuid4())},
    )
    assert send_res.status_code == 200
    assert send_res.json()["total_jobs"] == 1
    assert send_res.json()["jobs"][0]["order_id"] == order_b["id"]

    # Sending specifically the cancelled order_a fails cleanly
    send_cancelled = client.post(
        "/api/emails/send-batch",
        json={"idempotency_key": str(uuid.uuid4()), "order_ids": [order_a["id"]]},
    )
    assert send_cancelled.status_code == 400

    # New import must never reuse cancelled order/invoice numbers
    extra_csv = (
        "customer_name,customer_email,product_name,quantity,unit_price,source_order_reference\n"
        "Charlie Three,charlie@example.com,Widget Gamma,1,15.00,REF-C\n"
    ).encode("utf-8")
    up = client.post("/api/imports/upload", files={"file": ("extra.csv", extra_csv, "text/csv")})
    bid = up.json()["batch_id"]
    assert (
        client.post(
            f"/api/imports/{bid}/validate",
            json={
                "column_mapping": {
                    "customer_name": "customer_name",
                    "customer_email": "customer_email",
                    "product_name": "product_name",
                    "quantity": "quantity",
                    "unit_price": "unit_price",
                    "source_order_reference": "source_order_reference",
                }
            },
        ).status_code
        == 200
    )
    commit_res = client.post(f"/api/imports/{bid}/commit")
    assert commit_res.status_code == 200
    assert commit_res.json()["created_orders"] == 1
    new_ord = next(o for o in client.get("/api/orders").json() if o["customer_email"] == "charlie@example.com")
    assert new_ord["order_number"] != order_a["order_number"]
    assert new_ord["invoice_number"] != order_a["invoice_number"]

    # Reconciliation counts CANCELLED cleanly without flagging stuck/missing/dead-letter
    rec = client.post("/api/automation/reconcile").json()
    assert rec["cancelled_count"] == 1
    assert rec["stuck_count"] == 0
    assert rec["missing_invoice_count"] == 0
    assert rec["details_json"].get("flagged_orders", []) == []
