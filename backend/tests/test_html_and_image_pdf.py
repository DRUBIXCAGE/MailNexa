from __future__ import annotations

import io
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import get_app_settings
from app.core.crypto import encrypt_secret
from app.core.database import Base, get_db
from app.main import app as fastapi_app
import app.models  # noqa: F401
from app.models.invoice import Invoice
from app.models.settings import Settings
from app.modules.queue import worker_service
from app.services.smtp_service import SmtpSendResult
from tests.test_stage3_reliability import _create_job

VALID_HTML_TEMPLATE = """<!doctype html>
<html>
<head>
  <style>
    body { font-family: Arial, sans-serif; color: #111827; }
    .brand-banner { background: #1d4ed8; color: #ffffff; padding: 16px; }
    .custom-note { font-style: italic; }
  </style>
</head>
<body>
  <div class="brand-banner">
    <svg width="24" height="24"><circle cx="12" cy="12" r="10" fill="#fff"/></svg>
    <span>{{business_name}}</span>
  </div>
  <h1>Invoice {{invoice_number}}</h1>
  <p>Order: {{order_id}} | Date: {{invoice_date}} | Unknown: {{custom_extra_tag}}</p>
  <p>Customer: {{customer_name}} ({{customer_email}})</p>
  <table>
    <thead><tr><th>Item</th><th>Qty</th><th>Unit</th><th>Total</th></tr></thead>
    <tbody>
      <tr data-mailnexa-row>
        <td>{{item_name}}</td>
        <td>{{item_qty}}</td>
        <td>{{item_unit_price}}</td>
        <td>{{item_total}}</td>
      </tr>
    </tbody>
  </table>
  <p>Subtotal: {{subtotal}} | Tax: {{tax}} | Discount: {{discount}} | Shipping: {{shipping}}</p>
  <p class="custom-note">Exact wording kept intact. Grand Total: {{grand_total}}</p>
</body>
</html>"""


def test_html_template_validation_pdf_text_and_pdf_image_and_custom_email(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "html_tpl.db"
    engine = create_engine(
        f"sqlite+pysqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    tpl_dir = tmp_path / "templates"
    temp_inv_dir = tmp_path / "tmp_invoices"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    temp_inv_dir.mkdir(parents=True, exist_ok=True)

    key = Fernet.generate_key().decode("utf-8")
    monkeypatch.setenv("MAILNEXA_ENCRYPTION_KEY", key)
    monkeypatch.setenv("TEMPLATE_STORAGE_DIR", str(tpl_dir))
    monkeypatch.setenv("TEMP_INVOICE_DIR", str(temp_inv_dir))
    get_app_settings.cache_clear()

    with TestSession() as db:
        db.add(
            Settings(
                smtp_host="smtp.example.com",
                smtp_port=587,
                security_mode="STARTTLS",
                username="mailer",
                encrypted_password=encrypt_secret("pw", key),
                sender_name="Acme Studio",
                sender_email="billing@acme.example",
                default_invoice_output="pdf_text",
            )
        )
        db.commit()

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    fastapi_app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(fastapi_app)

        # 1a. Missing required tokens warn without blocking when STRICT_TEMPLATE_VALIDATION is false (default)
        lenient_res = client.post(
            "/api/templates",
            data={"name": "Lenient HTML"},
            files={"file": ("lenient.html", b"<html><body>Hello {{customer_name}}</body></html>", "text/html")},
        )
        assert lenient_res.status_code == 201
        assert len(lenient_res.json()["warnings"]) >= 1
        assert any("order_id" in w for w in lenient_res.json()["warnings"])

        # 1b. With STRICT_TEMPLATE_VALIDATION=true, missing required tokens fail validation (400)
        monkeypatch.setenv("STRICT_TEMPLATE_VALIDATION", "true")
        get_app_settings.cache_clear()
        try:
            bad_res = client.post(
                "/api/templates",
                data={"name": "Broken HTML"},
                files={"file": ("broken.html", b"<html><body>Hello {{customer_name}}</body></html>", "text/html")},
            )
            assert bad_res.status_code == 400
            assert "order_id" in bad_res.text
        finally:
            monkeypatch.setenv("STRICT_TEMPLATE_VALIDATION", "false")
            get_app_settings.cache_clear()

        # 2. Valid HTML with an unknown token warns without blocking
        good_res = client.post(
            "/api/templates",
            data={"name": "My Custom HTML", "output_format": "pdf_text"},
            files={"file": ("my_invoice.html", VALID_HTML_TEMPLATE.encode("utf-8"), "text/html")},
        )
        assert good_res.status_code == 201
        tpl = good_res.json()
        tpl_id = tpl["id"]
        v1 = tpl["versions"][0]
        assert v1["template_format"] == "html"
        assert any("custom_extra_tag" in w for w in v1["validation_warnings"])

        # 3. Preview as pdf_text -> selectable text present
        text_pdf = client.get(f"/api/templates/versions/{v1['id']}/preview.pdf?items_count=3&output_format=pdf_text")
        assert text_pdf.status_code == 200
        assert text_pdf.content.startswith(b"%PDF")
        extracted_text = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(text_pdf.content)).pages)
        assert "INV-2026-000001" in extracted_text
        assert "Exact wording kept intact." in extracted_text
        assert "Sample Line Item #3" in extracted_text

        # 4. Preview as pdf_image (200 DPI rasterized image-only PDF) -> ZERO extractable text!
        img_pdf = client.get(f"/api/templates/versions/{v1['id']}/preview.pdf?items_count=20&output_format=pdf_image")
        assert img_pdf.status_code == 200
        assert img_pdf.content.startswith(b"%PDF")
        img_reader = PdfReader(io.BytesIO(img_pdf.content))
        assert len(img_reader.pages) >= 1
        for page in img_reader.pages:
            assert (page.extract_text() or "").strip() == ""

        # 5. Also confirm Default (Blank Details Canvas) supports pdf_image with zero extractable text
        with TestSession() as db:
            job = _create_job(db, "buyer@example.com", "ORD-2026-000500", "INV-2026-000500")
            order_id = str(job.order_id)
            job_id = job.id

        default_img_pdf = client.get(f"/api/orders/{order_id}/invoice-preview.pdf?output_format=pdf_image")
        assert default_img_pdf.status_code == 200
        for page in PdfReader(io.BytesIO(default_img_pdf.content)).pages:
            assert (page.extract_text() or "").strip() == ""

        # 6. Activate HTML template as v2 with output_format=pdf_image + configure custom HTML email body + inline image
        v2_res = client.post(
            f"/api/templates/{tpl_id}/versions",
            json={
                "output_format": "pdf_image",
                "html_content": VALID_HTML_TEMPLATE,
            },
        )
        assert v2_res.status_code == 201
        v2_id = v2_res.json()["id"]
        assert client.post(f"/api/templates/{tpl_id}/activate?version_id={v2_id}").status_code == 200

        email_cfg = client.put(
            "/api/templates/email-body",
            json={
                "default_invoice_output": "pdf_text",
                "custom_email_subject": "Your Invoice {{invoice_number}} ({{order_id}})",
                "custom_email_html": "<div class='custom-mail'>Hi {{customer_name}}, total is <b>{{grand_total}}</b>. {{mystery}}</div>",
                "embed_invoice_image": True,
            },
        )
        assert email_cfg.status_code == 200
        assert any("mystery" in w for w in email_cfg.json()["warnings"])

        captured_messages = []

        def fake_send(cfg, msg, mid, *, envelope_from=None):
            captured_messages.append(msg)
            return SmtpSendResult(state="ACCEPTED", smtp_code=250, smtp_response="250 OK", message_id=mid)

        monkeypatch.setattr(worker_service, "send_email_via_smtp", fake_send)
        res = worker_service.execute_email_job(job_id, purpose="send_attempt_1", session_factory=TestSession)
        assert res["status"] == "accepted"

        assert len(captured_messages) == 1
        sent_msg = captured_messages[0]
        assert sent_msg["Subject"] == "Your Invoice INV-2026-000500 (ORD-2026-000500)"

        # Verify multipart plain text + custom HTML + inline PNG + non-text PDF attachment
        plain_part = sent_msg.get_body(preferencelist=("plain",))
        html_part = sent_msg.get_body(preferencelist=("html",))
        assert plain_part is not None and "INV-2026-000500" in plain_part.get_content()
        assert html_part is not None
        html_str = html_part.get_content()
        assert "class='custom-mail'" in html_str
        assert "cid:invoice-INV-2026-000500@" in html_str

        attachments = list(sent_msg.iter_attachments())
        assert any(a.get_content_type() == "application/pdf" for a in attachments)
        pdf_att = next(a for a in attachments if a.get_content_type() == "application/pdf")
        for p in PdfReader(io.BytesIO(pdf_att.get_payload(decode=True))).pages:
            assert (p.extract_text() or "").strip() == ""

        # Verify invoice recorded template_version_id and output_format, and temp dir is clean
        with TestSession() as db:
            inv = db.execute(select(Invoice).where(Invoice.invoice_number == "INV-2026-000500")).scalar_one()
            assert str(inv.template_version_id) == v2_id
            assert inv.output_format == "pdf_image"

        assert list(temp_inv_dir.iterdir()) == []
    finally:
        fastapi_app.dependency_overrides.clear()
        get_app_settings.cache_clear()
        engine.dispose()
