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


class _MiniSmtpHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        self.wfile.write(b"220 localhost ESMTP TestSMTP\r\n")
        self.wfile.flush()
        in_data = False
        rcpt_to = ""
        while True:
            line = self.rfile.readline()
            if not line:
                break
            if in_data:
                if line == b".\r\n":
                    in_data = False
                    self.wfile.write(b"250 2.0.0 Ok: queued as TEST123\r\n")
                    self.wfile.flush()
                continue

            cmd = line.decode("utf-8", errors="replace").strip()
            upper = cmd.upper()
            if upper.startswith("EHLO") or upper.startswith("HELO"):
                self.wfile.write(b"250-localhost\r\n250 OK\r\n")
            elif upper.startswith("NOOP"):
                self.wfile.write(b"250 2.0.0 OK\r\n")
            elif upper.startswith("MAIL FROM:"):
                self.wfile.write(b"250 2.1.0 Ok\r\n")
            elif upper.startswith("RCPT TO:"):
                rcpt_to = cmd.lower()
                if "reject@example.com" in rcpt_to:
                    self.wfile.write(b"550 5.1.1 User unknown\r\n")
                else:
                    self.wfile.write(b"250 2.1.5 Ok\r\n")
            elif upper == "DATA":
                in_data = True
                self.wfile.write(b"354 End data with <CR><LF>.<CR><LF>\r\n")
            elif upper == "RSET":
                self.wfile.write(b"250 2.0.0 Ok\r\n")
            elif upper == "QUIT":
                self.wfile.write(b"221 2.0.0 Bye\r\n")
                self.wfile.flush()
                break
            else:
                self.wfile.write(b"250 OK\r\n")
            self.wfile.flush()


@pytest.fixture()
def e2e_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test.db"
    test_engine = create_engine(
        f"sqlite+pysqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(test_engine)
    TestSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False)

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

    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _MiniSmtpHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        yield TestClient(fastapi_app), port, temp_dir
    finally:
        server.shutdown()
        server.server_close()
        fastapi_app.dependency_overrides.clear()
        get_app_settings.cache_clear()
        test_engine.dispose()


def test_full_stage1_workflow_and_idempotency(e2e_env) -> None:
    client, smtp_port, temp_dir = e2e_env

    # 1. Configure SMTP & ensure password is never returned
    res = client.put(
        "/api/settings/smtp",
        json={
            "smtp_host": "127.0.0.1",
            "smtp_port": smtp_port,
            "security_mode": "NONE",
            "username": "",
            "password": "super-secret-password",
            "sender_name": "MailNexa Test",
            "sender_email": "owner@example.com",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["has_password"] is True
    assert "super-secret-password" not in res.text

    # 2. Test SMTP connection
    test_res = client.post("/api/settings/smtp/test", json={})
    assert test_res.status_code == 200
    assert test_res.json()["success"] is True

    # 3. Send test email to myself
    self_res = client.post("/api/emails/send-test", json={})
    assert self_res.status_code == 200
    assert self_res.json()["state"] == "ACCEPTED"
    assert self_res.json()["smtp_code"] == 250

    # 4. Upload CSV with 1 valid accepted recipient + 1 valid rejected recipient + 1 invalid row
    csv_payload = (
        "customer_name,customer_email,product_name,quantity,unit_price,source_order_reference\n"
        "Accept User,accept@example.com,Pro Plan,2,50.00,REF-1\n"
        "Reject User,reject@example.com,Basic Plan,1,20.00,REF-2\n"
        "Broken User,bad-email,Bad Plan,1,10.00,REF-3\n"
    ).encode("utf-8")

    up_res = client.post("/api/imports/upload", files={"file": ("orders.csv", csv_payload, "text/csv")})
    assert up_res.status_code == 200
    batch_id = up_res.json()["batch_id"]
    mapping = up_res.json()["suggested_mapping"]

    val_res = client.post(f"/api/imports/{batch_id}/validate", json={"column_mapping": mapping})
    assert val_res.status_code == 200
    assert val_res.json()["valid_rows"] == 2
    assert val_res.json()["rejected_rows"] == 1

    rej_res = client.get(f"/api/imports/{batch_id}/rejected.csv")
    assert rej_res.status_code == 200
    assert "bad-email" in rej_res.text

    com_res = client.post(f"/api/imports/{batch_id}/commit")
    assert com_res.status_code == 200
    assert com_res.json()["created_orders"] == 2

    # 5. Preview invoice JSON & PDF
    orders = client.get("/api/orders").json()
    assert len(orders) == 2
    first_order_id = orders[0]["id"]
    assert client.get(f"/api/orders/{first_order_id}/invoice-preview").status_code == 200
    pdf_res = client.get(f"/api/orders/{first_order_id}/invoice-preview.pdf")
    assert pdf_res.status_code == 200
    assert pdf_res.content.startswith(b"%PDF")

    # 6. Send batch twice with the same idempotency_key
    idem_key = str(uuid.uuid4())
    send1 = client.post("/api/emails/send-batch", json={"idempotency_key": idem_key})
    assert send1.status_code == 200
    assert send1.json()["already_submitted"] is False
    assert send1.json()["total_jobs"] == 2

    send2 = client.post("/api/emails/send-batch", json={"idempotency_key": idem_key})
    assert send2.status_code == 200
    assert send2.json()["already_submitted"] is True
    assert send2.json()["batch_id"] == send1.json()["batch_id"]

    # Wait briefly for BackgroundTasks to finish
    for _ in range(30):
        hist = client.get("/api/emails/history").json()
        states = [h["state"] for h in hist if not h["is_test_email"]]
        if len(states) == 2 and all(s in ("ACCEPTED", "REJECTED", "FAILED") for s in states):
            break
        time.sleep(0.1)

    hist = client.get("/api/emails/history").json()
    by_rcpt = {h["recipient"]: h for h in hist if not h["is_test_email"]}
    assert by_rcpt["accept@example.com"]["state"] == "ACCEPTED"
    assert by_rcpt["accept@example.com"]["smtp_code"] == 250
    assert "TEST123" in (by_rcpt["accept@example.com"]["smtp_response"] or "")
    assert by_rcpt["reject@example.com"]["state"] == "REJECTED"
    assert by_rcpt["reject@example.com"]["smtp_code"] == 550

    # Ensure temp directory is completely clean after terminal send state
    assert list(temp_dir.iterdir()) == []
