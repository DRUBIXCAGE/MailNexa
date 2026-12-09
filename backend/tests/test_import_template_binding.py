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

TEMPLATE_A_HTML = """<!doctype html>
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

TEMPLATE_B_HTML = """<!doctype html>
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

CSV_MAPPING = {
    "customer_name": "customer_name",
    "customer_email": "customer_email",
    "product_name": "product_name",
    "quantity": "quantity",
    "unit_price": "unit_price",
    "source_order_reference": "source_order_reference",
}


@pytest.fixture()
def batch_tpl_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "batch_tpl_binding.db"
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
    res = client.put(
        "/api/settings/smtp",
        json={
            "smtp_host": "127.0.0.1",
            "smtp_port": port,
            "security_mode": "NONE",
            "username": "",
            "password": "secret",
            "sender_name": "MailNexa Store A",
            "sender_email": "owner@example.com",
        },
    )
    assert res.status_code == 200
    accounts = client.get("/api/smtp-accounts").json()
    smtp_account_id = accounts[0]["id"]

    try:
        yield client, smtp_account_id, captured_messages
    finally:
        server.shutdown()
        server.server_close()
        fastapi_app.dependency_overrides.clear()
        get_app_settings.cache_clear()
        engine.dispose()


def _upload_and_activate_html(
    client: TestClient, *, name: str, html_text: str, output_format: str
) -> tuple[str, str]:
    up = client.post(
        "/api/templates",
        data={"name": name, "description": "test", "output_format": output_format},
        files={"file": (f"{name}.html", html_text.encode("utf-8"), "text/html")},
    )
    assert up.status_code == 201, up.text
    tpl = up.json()
    tpl_id = tpl["id"]
    ver_id = tpl["active_version_id"]
    act = client.post(f"/api/templates/{tpl_id}/activate")
    assert act.status_code == 200, act.text
    return tpl_id, ver_id


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def _extract_pdf_attachment(raw_email: bytes) -> bytes:
    msg = email.message_from_bytes(raw_email, policy=policy.default)
    for part in msg.walk():
        if part.get_content_type() == "application/pdf":
            return part.get_payload(decode=True)
    raise AssertionError("No PDF attachment found in captured email")


def _wait_for_sent(client: TestClient, expected_count: int) -> list[dict]:
    deadline = time.time() + 10.0
    while time.time() < deadline:
        hist = client.get("/api/emails/history").json()
        if len(hist) >= expected_count and all(h["state"] in ("ACCEPTED", "REJECTED", "FAILED") for h in hist):
            return hist
        time.sleep(0.1)
    return client.get("/api/emails/history").json()


def test_batch_pinned_template_preserved_after_global_template_change(batch_tpl_env):
    client, smtp_account_id, captured_messages = batch_tpl_env

    _, tpl_a_ver = _upload_and_activate_html(
        client, name="Template A", html_text=TEMPLATE_A_HTML, output_format="pdf_text"
    )

    csv_bytes = (
        "customer_name,customer_email,product_name,quantity,unit_price,source_order_reference\n"
        "Alice Pinned,alice@example.com,Widget Alpha,2,25.00,REF-BATCH-1\n"
        "Bob Sibling,bob@example.com,Widget Beta,1,40.00,REF-BATCH-2\n"
    ).encode("utf-8")

    up = client.post(
        "/api/imports/upload",
        data={
            "smtp_account_id": smtp_account_id,
            "template_version_id": tpl_a_ver,
            "output_format": "pdf_text",
            "pin_template": "true",
        },
        files={"file": ("batch1.csv", csv_bytes, "text/csv")},
    )
    assert up.status_code == 200, up.text
    up_json = up.json()
    batch_id = up_json["batch_id"]
    assert up_json["template_version_id"] == tpl_a_ver
    assert up_json["output_format"] == "pdf_text"
    assert up_json["effective_output_format"] == "pdf_text"
    assert up_json["template_pinned"] is True

    val = client.post(f"/api/imports/{batch_id}/validate", json={"column_mapping": CSV_MAPPING})
    assert val.status_code == 200, val.text
    commit = client.post(
        f"/api/imports/{batch_id}/commit",
        json={
            "smtp_account_id": smtp_account_id,
            "template_version_id": tpl_a_ver,
            "output_format": "pdf_text",
            "pin_template": True,
        },
    )
    assert commit.status_code == 200, commit.text
    commit_json = commit.json()
    assert commit_json["template_version_id"] == tpl_a_ver
    assert commit_json["template_pinned"] is True

    # Now switch the global active template to Template B (pdf_image).
    _, tpl_b_ver = _upload_and_activate_html(
        client, name="Template B", html_text=TEMPLATE_B_HTML, output_format="pdf_image"
    )

    orders = client.get("/api/orders").json()
    alice = next(o for o in orders if o["customer_name"] == "Alice Pinned")
    bob = next(o for o in orders if o["customer_name"] == "Bob Sibling")

    # Both orders stay bound to Template A (pdf_text), NOT global Template B.
    assert alice["use_active_template"] is False
    assert "Template A" in alice["effective_template_label"]
    assert alice["effective_output_format"] == "pdf_text"
    assert "Template A" in bob["effective_template_label"]
    assert bob["effective_output_format"] == "pdf_text"

    # Regenerate preview for Alice must keep batch-bound Template A + pdf_text.
    regen = client.post(f"/api/orders/{alice['id']}/regenerate-preview")
    assert regen.status_code == 200, regen.text
    regen_json = regen.json()
    assert regen_json["preview_uses_active_template"] is False
    assert "Template A" in regen_json["template_label"]
    assert regen_json["output_format"] == "pdf_text"

    pdf_res = client.get(f"/api/orders/{alice['id']}/invoice-preview.pdf")
    assert pdf_res.status_code == 200
    alice_preview_text = _extract_pdf_text(pdf_res.content)
    assert "TEMPLATE_A_MARKER" in alice_preview_text
    assert "TEMPLATE_B_ACTIVE_NEW" not in alice_preview_text

    # Override ONLY Bob to use the global active template (Template B, pdf_image).
    toggle = client.patch(
        f"/api/orders/{bob['id']}/render-preference",
        json={"use_active_template": True},
    )
    assert toggle.status_code == 200, toggle.text
    bob_detail = toggle.json()
    assert bob_detail["use_active_template"] is True
    assert "Template B" in bob_detail["effective_template_label"]
    assert bob_detail["effective_output_format"] == "pdf_image"

    bob_regen = client.post(f"/api/orders/{bob['id']}/regenerate-preview")
    assert bob_regen.status_code == 200
    assert bob_regen.json()["preview_uses_active_template"] is True
    assert bob_regen.json()["output_format"] == "pdf_image"

    bob_pdf = client.get(f"/api/orders/{bob['id']}/invoice-preview.pdf")
    assert bob_pdf.status_code == 200
    # pdf_image has no selectable text layer.
    assert _extract_pdf_text(bob_pdf.content).strip() == ""

    # Sibling Alice is untouched and still uses Template A (pdf_text).
    alice_after = client.get(f"/api/orders/{alice['id']}").json()
    assert alice_after["use_active_template"] is False
    assert "Template A" in alice_after["effective_template_label"]
    assert alice_after["effective_output_format"] == "pdf_text"

    # Send both orders without forcing global active override.
    send_res = client.post(
        "/api/emails/send-batch",
        json={
            "idempotency_key": f"batch-tpl-{uuid.uuid4().hex}",
            "order_ids": [alice["id"], bob["id"]],
        },
    )
    assert send_res.status_code == 200, send_res.text

    history = _wait_for_sent(client, expected_count=2)
    assert len(captured_messages) == 2

    hist_by_recipient = {h["recipient"]: h for h in history}
    assert hist_by_recipient["alice@example.com"]["template_version_id"] == tpl_a_ver
    assert hist_by_recipient["alice@example.com"]["output_format"] == "pdf_text"
    assert hist_by_recipient["bob@example.com"]["template_version_id"] == tpl_b_ver
    assert hist_by_recipient["bob@example.com"]["output_format"] == "pdf_image"

    # Inspect actual attached PDFs in MIME capture.
    attached_texts = []
    for raw in captured_messages:
        msg = email.message_from_bytes(raw, policy=policy.default)
        to_hdr = msg.get("To", "")
        pdf_bytes = _extract_pdf_attachment(raw)
        attached_texts.append((to_hdr, _extract_pdf_text(pdf_bytes)))

    alice_text = next(txt for to_hdr, txt in attached_texts if "alice@example.com" in to_hdr)
    bob_text = next(txt for to_hdr, txt in attached_texts if "bob@example.com" in to_hdr)
    assert "TEMPLATE_A_MARKER" in alice_text
    assert "TEMPLATE_B_ACTIVE_NEW" not in alice_text
    assert bob_text.strip() == ""


def test_patch_batch_template_and_blank_canvas_pdf_image_pin(batch_tpl_env):
    client, smtp_account_id, _ = batch_tpl_env

    # Activate an HTML template globally first.
    _, tpl_a_ver = _upload_and_activate_html(
        client, name="Active HTML", html_text=TEMPLATE_A_HTML, output_format="pdf_text"
    )

    csv_bytes = (
        "customer_name,customer_email,product_name,quantity,unit_price,source_order_reference\n"
        "Charlie Canvas,charlie@example.com,Service Pack,3,15.00,REF-CANVAS-1\n"
    ).encode("utf-8")

    # Upload pinned to Blank Details Canvas (template_version_id omitted/null) + pdf_image.
    up = client.post(
        "/api/imports/upload",
        data={
            "smtp_account_id": smtp_account_id,
            "output_format": "pdf_image",
            "pin_template": "true",
        },
        files={"file": ("canvas.csv", csv_bytes, "text/csv")},
    )
    assert up.status_code == 200, up.text
    batch_id = up.json()["batch_id"]
    assert up.json()["template_version_id"] is None
    assert up.json()["output_format"] == "pdf_image"
    assert "Blank Details Canvas" in up.json()["template_label"]

    assert client.post(f"/api/imports/{batch_id}/validate", json={"column_mapping": CSV_MAPPING}).status_code == 200
    assert (
        client.post(
            f"/api/imports/{batch_id}/commit",
            json={
                "smtp_account_id": smtp_account_id,
                "template_version_id": None,
                "output_format": "pdf_image",
                "pin_template": True,
            },
        ).status_code
        == 200
    )

    charlie = next(o for o in client.get("/api/orders").json() if o["customer_name"] == "Charlie Canvas")
    assert charlie["use_active_template"] is False
    assert "Blank Details Canvas" in charlie["effective_template_label"]
    assert charlie["effective_output_format"] == "pdf_image"

    # Update the committed pending batch template via PATCH /api/imports/{batch_id}/template.
    patch_res = client.patch(
        f"/api/imports/{batch_id}/template",
        json={"template_version_id": tpl_a_ver, "output_format": "pdf_text"},
    )
    assert patch_res.status_code == 200, patch_res.text
    patch_json = patch_res.json()
    assert patch_json["template_version_id"] == tpl_a_ver
    assert patch_json["output_format"] == "pdf_text"
    assert patch_json["template_pinned"] is True

    charlie_after = client.get(f"/api/orders/{charlie['id']}").json()
    assert charlie_after["use_active_template"] is False
    assert charlie_after["recorded_template_version_id"] == tpl_a_ver
    assert charlie_after["effective_output_format"] == "pdf_text"
    assert "Active HTML" in charlie_after["effective_template_label"]
