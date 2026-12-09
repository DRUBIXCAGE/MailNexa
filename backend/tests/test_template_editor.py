from __future__ import annotations

import io
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader
from reportlab.pdfgen import canvas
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


def _make_png_bytes() -> bytes:
    img = Image.new("RGB", (612, 792), color=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_pdf_bytes() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(612, 792))
    c.drawString(50, 750, "Background Design")
    c.showPage()
    c.save()
    return buf.getvalue()


def test_template_upload_versioning_continuation_and_send_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "tpl.db"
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
                sender_name="MailNexa",
                sender_email="billing@example.com",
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

        # 1. Upload PNG template -> creates v1
        up = client.post(
            "/api/templates",
            data={"name": "Clean Brand Template", "description": "Stage 3 custom"},
            files={"file": ("bg.png", _make_png_bytes(), "image/png")},
        )
        assert up.status_code == 201
        tpl = up.json()
        tpl_id = tpl["id"]
        v1 = tpl["versions"][0]
        assert v1["version_number"] == 1
        assert Path(tpl_dir / tpl_id).exists()

        # 2. Save v2 with max_rows=2 and overflow_to_continuation=True
        mappings = [
            {
                "field_key": m["field_key"],
                "label": m["label"],
                "x": m["x"],
                "y": m["y"],
                "width": m["width"],
                "height": m["height"],
                "font_family": m["font_family"],
                "font_size": m["font_size"],
                "color_hex": "#1D4ED8" if m["field_key"] == "grand_total" else m["color_hex"],
                "align": m["align"],
                "is_item_column": m["is_item_column"],
            }
            for m in v1["field_mappings"]
        ]
        v2_res = client.post(
            f"/api/templates/{tpl_id}/versions",
            json={
                "items_region": {
                    "y_start": 270.0,
                    "row_height": 22.0,
                    "max_rows": 2,
                    "overflow_to_continuation": True,
                },
                "field_mappings": mappings,
            },
        )
        assert v2_res.status_code == 201
        v2 = v2_res.json()
        assert v2["version_number"] == 2

        # 3. Preview v2 with 5 items -> 3 pages (2 + 2 + 1)
        prev = client.get(f"/api/templates/versions/{v2['id']}/preview.pdf?items_count=5")
        assert prev.status_code == 200
        assert prev.content.startswith(b"%PDF")
        reader = PdfReader(io.BytesIO(prev.content))
        assert len(reader.pages) == 3

        # 4. Also test PDF background upload + merge
        up_pdf = client.post(
            "/api/templates",
            data={"name": "PDF Overlay Template"},
            files={"file": ("letterhead.pdf", _make_pdf_bytes(), "application/pdf")},
        )
        assert up_pdf.status_code == 201
        pdf_v1_id = up_pdf.json()["versions"][0]["id"]
        prev_pdf_bg = client.get(f"/api/templates/versions/{pdf_v1_id}/preview.pdf?items_count=1")
        assert prev_pdf_bg.status_code == 200
        assert prev_pdf_bg.content.startswith(b"%PDF")

        # 5. Activate Clean Brand Template v2 and execute a send job -> verify template_version_id persisted & temp deleted
        act = client.post(f"/api/templates/{tpl_id}/activate?version_id={v2['id']}")
        assert act.status_code == 200
        assert act.json()["is_active"] is True

        with TestSession() as db:
            job = _create_job(db, "cust@example.com", "ORD-2026-000099", "INV-2026-000099")
            job_id = job.id

        monkeypatch.setattr(
            worker_service,
            "send_email_via_smtp",
            lambda cfg, msg, mid, envelope_from=None: SmtpSendResult(
                state="ACCEPTED", smtp_code=250, smtp_response="250 OK", message_id=mid
            ),
        )
        res = worker_service.execute_email_job(job_id, purpose="send_attempt_1", session_factory=TestSession)
        assert res["status"] == "accepted"

        with TestSession() as db:
            inv = db.execute(select(Invoice).where(Invoice.invoice_number == "INV-2026-000099")).scalar_one()
            assert str(inv.template_version_id) == v2["id"]

        # Generated invoice PDF still deleted immediately
        assert list(temp_inv_dir.iterdir()) == []
    finally:
        fastapi_app.dependency_overrides.clear()
        get_app_settings.cache_clear()
        engine.dispose()
