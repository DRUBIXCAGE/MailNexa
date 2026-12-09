from __future__ import annotations

import email
import io
import socketserver
import threading
import time
import uuid
from email import policy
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

SAMPLE_HTML_A = """<!doctype html>
<html>
<head><meta charset="utf-8"><style>body{font-family:sans-serif;padding:24px}</style></head>
<body>
  <h1>TEMPLATE_A_MARKER</h1>
  <p>Order {{order_id}} / Invoice {{invoice_number}} for {{customer_name}}</p>
  <table>
    <tr data-mailnexa-row>
      <td>{{item_name}}</td><td>{{item_qty}}</td><td>{{item_unit_price}}</td><td>{{item_total}}</td>
    </tr>
  </table>
  <p>Total: {{grand_total}}</p>
</body>
</html>
"""

SAMPLE_HTML_B = """<!doctype html>
<html>
<head><meta charset="utf-8"><style>body{font-family:sans-serif;padding:24px}</style></head>
<body>
  <h1>TEMPLATE_B_ACTIVE_NEW</h1>
  <p>Order {{order_id}} / Invoice {{invoice_number}} for {{customer_name}}</p>
  <table>
    <tr data-mailnexa-row>
      <td>{{item_name}}</td><td>{{item_qty}}</td><td>{{item_unit_price}}</td><td>{{item_total}}</td>
    </tr>
  </table>
  <p>Grand Total: {{grand_total}}</p>
</body>
</html>
"""


@pytest.fixture()
def active_tpl_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "active_rerender.db"
    engine = create_engine(
        f"sqlite+pysqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    fernet_key = Fernet.generate_key().decode("utf-8")
    temp_dir = tmp_path / "temp_invoices"
    tpl_dir = tmp_path / "templates"
    temp_dir.mkdir(parents=True, exist_ok=True)
    tpl_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("MAILNEXA_ENCRYPTION_KEY", fernet_key)
    monkeypatch.setenv("TEMP_INVOICE_DIR", str(temp_dir))
    monkeypatch.setenv("TEMPLATE_STORAGE_DIR", str(tpl_dir))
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

    captured_messages: list[bytes] = []

    class _CaptureSmtpHandler(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            self.wfile.write(b"220 localhost ESMTP Capture\r\n")
            self.wfile.flush()
            in_data = False
            buf = bytearray()
            while True:
                line = self.rfile.readline()
                if not line:
                    break
                if in_data:
                    if line == b".\r\n":
                        in_data = False
                        captured_messages.append(bytes(buf))
                        buf.clear()
                        self.wfile.write(b"250 2.0.0 Ok: queued\r\n")
                        self.wfile.flush()
                    else:
                        buf.extend(line)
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

    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _CaptureSmtpHandler)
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
        yield client, captured_messages, tpl_dir
    finally:
        server.shutdown()
        server.server_close()
        fastapi_app.dependency_overrides.clear()
        get_app_settings.cache_clear()
        engine.dispose()


def _create_single_order(client: TestClient, *, name: str = "Old Order Buyer", ref: str = "REF-OLD") -> dict:
    csv_payload = (
        "customer_name,customer_email,product_name,quantity,unit_price,source_order_reference\n"
        f"{name},buyer@example.com,Widget Pro,2,35.00,{ref}\n"
    ).encode("utf-8")
    up = client.post("/api/imports/upload", files={"file": ("one.csv", csv_payload, "text/csv")})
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
    assert client.post(f"/api/imports/{bid}/commit").status_code == 200
    orders = client.get("/api/orders").json()
    return next(o for o in orders if o["customer_name"] == name)


def _upload_and_activate_html(
    client: TestClient, *, name: str, html_text: str, output_format: str
) -> tuple[str, str]:
    up = client.post(
        "/api/templates",
        data={"name": name, "description": "test", "output_format": output_format},
        files={"file": (f"{name}.html", html_text.encode("utf-8"), "text/html")},
    )
    assert up.status_code == 201
    tpl = up.json()
    tpl_id = tpl["id"]
    ver_id = tpl["active_version_id"]
    act = client.post(f"/api/templates/{tpl_id}/activate")
    assert act.status_code == 200
    return tpl_id, ver_id


def _extract_first_pdf_attachment(raw_email: bytes) -> bytes:
    msg = email.message_from_bytes(raw_email, policy=policy.default)
    for part in msg.iter_attachments():
        if part.get_content_type() == "application/pdf":
            return part.get_payload(decode=True)
    raise AssertionError("No PDF attachment found in sent email")


def test_old_order_rerenders_with_active_html_pdf_image_and_records_actual_usage(active_tpl_env) -> None:
    client, captured, _tpl_dir = active_tpl_env

    # 1. Create an OLD order while default template (pdf_text) is active
    old_order = _create_single_order(client, name="Legacy Buyer", ref="OLD-001")
    assert old_order["recorded_template_version_id"] is None
    assert old_order["recorded_output_format"] == "pdf_text"
    assert old_order["use_active_template"] is True
    assert old_order["template_differs_from_active"] is False

    # 2. Upload & activate new HTML template with pdf_image (200 DPI image-based PDF)
    _tpl_id, new_ver_id = _upload_and_activate_html(
        client, name="Modern Image Invoice", html_text=SAMPLE_HTML_B, output_format="pdf_image"
    )

    # 3. Old order now shows template_differs_from_active=True and defaults to use_active_template=True
    refreshed = client.get(f"/api/orders/{old_order['id']}").json()
    assert refreshed["template_differs_from_active"] is True
    assert refreshed["use_active_template"] is True
    assert refreshed["recorded_template_version_id"] is None
    assert refreshed["active_template_version_id"] == new_ver_id
    assert refreshed["active_output_format"] == "pdf_image"

    # 4. Regenerate preview uses active template & format, keeps exact Order ID & Invoice No.
    regen = client.post(f"/api/orders/{old_order['id']}/regenerate-preview")
    assert regen.status_code == 200
    regen_json = regen.json()
    assert regen_json["order_number"] == old_order["order_number"]
    assert regen_json["invoice_number"] == old_order["invoice_number"]
    assert regen_json["preview_uses_active_template"] is True
    assert regen_json["output_format"] == "pdf_image"
    assert "Modern Image Invoice" in regen_json["template_label"]

    preview_pdf = client.get(f"/api/orders/{old_order['id']}/invoice-preview.pdf?use_active=true")
    assert preview_pdf.status_code == 200
    assert preview_pdf.content.startswith(b"%PDF")
    preview_reader = pypdf.PdfReader(io.BytesIO(preview_pdf.content))
    preview_text = "".join(page.extract_text() or "" for page in preview_reader.pages).strip()
    assert preview_text == ""  # 200 DPI image PDF has no extractable text layer

    # 5. Send batch with use_active_template=True -> attachment matches active pdf_image & audit/history record it
    send_res = client.post(
        "/api/emails/send-batch",
        json={
            "idempotency_key": str(uuid.uuid4()),
            "order_ids": [old_order["id"]],
            "use_active_template": True,
        },
    )
    assert send_res.status_code == 200

    for _ in range(20):
        hist = client.get("/api/emails/history").json()
        if hist and hist[0]["state"] == "ACCEPTED":
            break
        time.sleep(0.05)

    assert len(captured) == 1
    sent_pdf = _extract_first_pdf_attachment(captured[0])
    sent_reader = pypdf.PdfReader(io.BytesIO(sent_pdf))
    assert "".join(p.extract_text() or "" for p in sent_reader.pages).strip() == ""

    post_detail = client.get(f"/api/orders/{old_order['id']}").json()
    assert post_detail["order_number"] == old_order["order_number"]
    assert post_detail["invoice_number"] == old_order["invoice_number"]
    assert post_detail["recorded_template_version_id"] == new_ver_id
    assert post_detail["recorded_output_format"] == "pdf_image"
    assert post_detail["template_differs_from_active"] is False
    assert any(
        log["action"] == "INVOICE_RENDERED_FOR_SEND" and "pdf_image" in (log["new_value"] or "")
        for log in post_detail["audit_logs"]
    )

    hist_job = client.get("/api/emails/history").json()[0]
    assert hist_job["template_version_id"] == new_ver_id
    assert hist_job["output_format"] == "pdf_image"
    assert "Modern Image Invoice" in (hist_job["template_label"] or "")


def test_per_order_opt_out_uses_recorded_template_instead_of_active(active_tpl_env) -> None:
    client, captured, _tpl_dir = active_tpl_env

    # Activate Template A (pdf_text HTML) before creating order
    _, ver_a = _upload_and_activate_html(
        client, name="TemplateA", html_text=SAMPLE_HTML_A, output_format="pdf_text"
    )
    ord1 = _create_single_order(client, name="Pinned Buyer", ref="PIN-1")
    assert ord1["recorded_template_version_id"] == ver_a

    # Activate Template B (pdf_image HTML)
    _, ver_b = _upload_and_activate_html(
        client, name="TemplateB", html_text=SAMPLE_HTML_B, output_format="pdf_image"
    )

    # Toggle order to keep its originally recorded template instead of active B
    pref = client.patch(
        f"/api/orders/{ord1['id']}/render-preference",
        json={"use_active_template": False},
    )
    assert pref.status_code == 200
    assert pref.json()["use_active_template"] is False

    # Batch send without overriding use_active_template respects per-order False -> uses Template A pdf_text
    send_res = client.post(
        "/api/emails/send-batch",
        json={"idempotency_key": str(uuid.uuid4()), "order_ids": [ord1["id"]]},
    )
    assert send_res.status_code == 200

    for _ in range(20):
        hist = client.get("/api/emails/history").json()
        if hist and hist[0]["state"] == "ACCEPTED":
            break
        time.sleep(0.05)

    assert len(captured) == 1
    sent_pdf = _extract_first_pdf_attachment(captured[0])
    extracted = "\n".join(p.extract_text() or "" for p in pypdf.PdfReader(io.BytesIO(sent_pdf)).pages)
    assert "TEMPLATE_A_MARKER" in extracted
    assert "TEMPLATE_B_ACTIVE_NEW" not in extracted

    hist_job = client.get("/api/emails/history").json()[0]
    assert hist_job["template_version_id"] == ver_a
    assert hist_job["output_format"] == "pdf_text"
    assert ver_b != ver_a


def test_renderer_health_and_no_silent_fallback_on_render_failure(active_tpl_env) -> None:
    client, captured, _tpl_dir = active_tpl_env

    # Startup & on-demand renderer health endpoints confirm HTML->PDF & pdf_image work
    h = client.get("/api/health").json()
    assert h["renderer"]["available"] is True
    assert h["renderer"]["html_pdf_ok"] is True
    assert h["renderer"]["pdf_image_ok"] is True

    recheck = client.post("/api/health/renderer")
    assert recheck.status_code == 200
    assert recheck.json()["available"] is True

    dash = client.get("/api/dashboard").json()
    assert dash["renderer_available"] is True

    # Upload & activate HTML template, create order, then delete HTML asset to force render failure
    _upload_and_activate_html(
        client, name="BrokenAssetTpl", html_text=SAMPLE_HTML_B, output_format="pdf_text"
    )
    ord_fail = _create_single_order(client, name="Fail Render Buyer", ref="FAIL-1")

    html_files = list(_tpl_dir.rglob("*.html"))
    assert len(html_files) == 1
    html_files[0].unlink()

    # Regenerate preview & PDF must return 422 with real error (no silent blank fallback)
    regen_fail = client.post(f"/api/orders/{ord_fail['id']}/regenerate-preview")
    assert regen_fail.status_code == 422
    assert "missing" in regen_fail.json()["detail"].lower()

    pdf_fail = client.get(f"/api/orders/{ord_fail['id']}/invoice-preview.pdf?use_active=true")
    assert pdf_fail.status_code == 422

    # Send must FAIL the job immediately with real error and send ZERO emails
    send_res = client.post(
        "/api/emails/send-batch",
        json={"idempotency_key": str(uuid.uuid4()), "order_ids": [ord_fail["id"]]},
    )
    assert send_res.status_code == 200

    for _ in range(10):
        hist = client.get("/api/emails/history").json()
        if hist and hist[0]["state"] == "FAILED":
            break
        time.sleep(0.05)

    assert len(captured) == 0  # Nothing sent!
    hist_job = client.get("/api/emails/history").json()[0]
    assert hist_job["state"] == "FAILED"
    assert "missing" in (hist_job["error_detail"] or "").lower()

    detail = client.get(f"/api/orders/{ord_fail['id']}").json()
    assert detail["send_status"] == "FAILED"
    assert detail["generation_status"] == "FAILED"
    assert any(log["action"] == "INVOICE_RENDER_FAILED" for log in detail["audit_logs"])
