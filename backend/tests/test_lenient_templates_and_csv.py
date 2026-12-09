from __future__ import annotations

import io
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import uuid

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import get_app_settings
from app.core.database import Base, get_db
from app.main import app as fastapi_app
import app.models  # noqa: F401
from app.models.customer import Customer
from app.models.invoice import Invoice
from app.models.order import Order
from app.modules.templates.html_engine import (
    TOKEN_DEFAULTS,
    render_html_template,
    validate_html_template,
)


DEMO_HTML_NO_TOKENS = """<!doctype html>
<html>
<head><meta charset="utf-8"><style>body{font-family:Arial,sans-serif;padding:24px}</style></head>
<body>
  <h1>MailNexa Demo Invoice</h1>
  <p>Static header without order_id, invoice_number, customer_name, grand_total, or item row loop.</p>
  <p>Note: {{some_custom_note}} {{customer.custom_field}}</p>
</body>
</html>
"""

ALL_TOKENS_WITH_EXTRA_HTML = """<!doctype html>
<html>
<head><meta charset="utf-8"><style>body{font-family:Arial,sans-serif;padding:24px}</style></head>
<body>
  <h1>Invoice {{invoice_number}} (Order {{order_id}})</h1>
  <p>Date: {{invoice_date}} | Business: [{{business_name}}]</p>
  <p>Customer: {{customer_name}} ({{customer_email}}) Addr: {{customer_address}}</p>
  <table>
    <tbody>
      <tr data-mailnexa-row>
        <td>{{item_name}}</td>
        <td>{{item_qty}}</td>
        <td>{{item_unit_price}}</td>
        <td>{{item_total}}</td>
      </tr>
    </tbody>
  </table>
  <p>Subtotal: {{subtotal}} | Tax: {{tax}} | Discount: {{discount}} | Shipping: {{shipping}} | Total: {{grand_total}}</p>
  <p>Stripped tags: [{{unknown_foo}}] [{{nested.bar}}]</p>
</body>
</html>
"""


@pytest.fixture()
def lenient_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "lenient.db"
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
    monkeypatch.delenv("STRICT_TEMPLATE_VALIDATION", raising=False)
    get_app_settings.cache_clear()

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    fastapi_app.dependency_overrides[get_db] = override_get_db
    client = TestClient(fastapi_app)
    res = client.put(
        "/api/settings/smtp",
        json={
            "smtp_host": "127.0.0.1",
            "smtp_port": 1025,
            "security_mode": "NONE",
            "username": "",
            "password": "secret",
            "sender_name": "",
            "sender_email": "billing@example.com",
        },
    )
    assert res.status_code == 200
    smtp_account_id = client.get("/api/smtp-accounts").json()[0]["id"]

    try:
        yield client, smtp_account_id, TestSession
    finally:
        fastapi_app.dependency_overrides.clear()
        get_app_settings.cache_clear()
        engine.dispose()


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join((p.extract_text() or "") for p in reader.pages)


def test_upload_template_missing_all_tokens_warns_not_errors_and_strict_mode_rejects(
    lenient_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _, _ = lenient_env

    # 1. Default STRICT_TEMPLATE_VALIDATION=false accepts MailNexa_Demo_Invoice.html missing all 4 tokens + row block
    res = client.post(
        "/api/templates",
        data={"name": "MailNexa Demo Invoice", "output_format": "pdf_text"},
        files={"file": ("MailNexa_Demo_Invoice.html", DEMO_HTML_NO_TOKENS.encode("utf-8"), "text/html")},
    )
    assert res.status_code == 201, res.text
    tpl = res.json()
    warnings = tpl["warnings"]
    assert len(warnings) >= 5
    assert any("order_id" in w for w in warnings)
    assert any("invoice_number" in w for w in warnings)
    assert any("customer_name" in w for w in warnings)
    assert any("grand_total" in w for w in warnings)
    assert any("data-mailnexa-row" in w for w in warnings)
    assert any("some_custom_note" in w for w in warnings)
    assert any("customer.custom_field" in w for w in warnings)

    # Render preview of template missing all tokens and row block -> succeeds cleanly and strips {{...}}
    ver_id = tpl["active_version_id"]
    prev = client.get(f"/api/templates/versions/{ver_id}/preview.pdf?output_format=pdf_text")
    assert prev.status_code == 200
    text = _extract_pdf_text(prev.content)
    assert "MailNexa Demo Invoice" in text
    assert "{{" not in text
    assert "}}" not in text

    # Corrupt / empty HTML still returns 400
    corrupt = client.post(
        "/api/templates",
        data={"name": "Corrupt HTML"},
        files={"file": ("corrupt.html", b"\x00\x01binary-garbage", "text/html")},
    )
    assert corrupt.status_code == 400

    # 2. STRICT_TEMPLATE_VALIDATION=true restores 400 hard rejection
    monkeypatch.setenv("STRICT_TEMPLATE_VALIDATION", "true")
    get_app_settings.cache_clear()
    strict_res = client.post(
        "/api/templates",
        data={"name": "Strict Reject"},
        files={"file": ("MailNexa_Demo_Invoice.html", DEMO_HTML_NO_TOKENS.encode("utf-8"), "text/html")},
    )
    assert strict_res.status_code == 400
    assert "grand_total" in strict_res.text


def test_render_time_token_defaults_empty_items_and_strips_placeholders() -> None:
    cust = Customer(id=uuid.uuid4(), name="", email="", address=None)
    order = Order(
        id=uuid.uuid4(),
        order_number="",
        customer_id=cust.id,
        currency="",
        subtotal=None,  # type: ignore[arg-type]
        tax=None,  # type: ignore[arg-type]
        discount=None,  # type: ignore[arg-type]
        shipping=None,  # type: ignore[arg-type]
        grand_total=None,  # type: ignore[arg-type]
        status="CREATED",
        customer=cust,
        items=[],
    )
    inv = Invoice(
        id=uuid.uuid4(),
        invoice_number="INV-2026-999999",
        order_id=order.id,
        currency="",
        subtotal=None,  # type: ignore[arg-type]
        tax=None,  # type: ignore[arg-type]
        discount=None,  # type: ignore[arg-type]
        shipping=None,  # type: ignore[arg-type]
        grand_total=None,  # type: ignore[arg-type]
        generation_status="READY",
        send_status="PENDING",
        issued_at=None,  # type: ignore[arg-type]
    )

    rendered = render_html_template(ALL_TOKENS_WITH_EXTRA_HTML, order, inv, sender_name="", sender_email="")
    assert TOKEN_DEFAULTS["customer_name"] == "Customer"
    assert "Customer: Customer ()" in rendered
    assert "Order INV-2026-999999" in rendered
    assert "<td>Item</td>" in rendered
    assert "<td>1</td>" in rendered
    assert "Subtotal: USD 0.00 | Tax: USD 0.00 | Discount: USD 0.00 | Shipping: USD 0.00 | Total: USD 0.00" in rendered
    assert "{{" not in rendered
    assert "}}" not in rendered

    missing_strict, _ = validate_html_template(DEMO_HTML_NO_TOKENS, strict=True)
    assert len(missing_strict) >= 5
    missing_lenient, warns_lenient = validate_html_template(DEMO_HTML_NO_TOKENS, strict=False)
    assert missing_lenient == []
    assert len(warns_lenient) >= 5


def test_csv_import_minimal_columns_defaults_and_pdf_has_no_braces(lenient_env) -> None:
    client, smtp_account_id, _ = lenient_env

    # Upload and activate template with all tokens + unknown tokens
    tpl_res = client.post(
        "/api/templates",
        data={"name": "Full + Unknown HTML", "output_format": "pdf_text"},
        files={"file": ("full.html", ALL_TOKENS_WITH_EXTRA_HTML.encode("utf-8"), "text/html")},
    )
    assert tpl_res.status_code == 201
    tpl = tpl_res.json()
    ver_id = tpl["active_version_id"]
    assert client.post(f"/api/templates/{tpl['id']}/activate").status_code == 200

    # CSV omits customer_name, tax, discount, shipping, currency, order_date completely
    minimal_csv = (
        "customer_email,product_name,quantity,unit_price\n"
        "minimal@example.com,Starter Widget,2,12.50\n"
    ).encode("utf-8")

    up = client.post(
        "/api/imports/upload",
        data={
            "smtp_account_id": smtp_account_id,
            "template_version_id": ver_id,
            "output_format": "pdf_text",
            "pin_template": "true",
        },
        files={"file": ("minimal.csv", minimal_csv, "text/csv")},
    )
    assert up.status_code == 200, up.text
    batch_id = up.json()["batch_id"]

    val = client.post(
        f"/api/imports/{batch_id}/validate",
        json={
            "column_mapping": {
                "customer_email": "customer_email",
                "product_name": "product_name",
                "quantity": "quantity",
                "unit_price": "unit_price",
            }
        },
    )
    assert val.status_code == 200, val.text
    val_json = val.json()
    assert val_json["missing_required_fields"] == []
    assert val_json["valid_rows"] == 1
    assert val_json["rejected_rows"] == 0
    assert val_json["grouped_orders"][0]["customer_name"] == "Customer"
    assert val_json["grouped_orders"][0]["currency"] == "USD"
    assert Decimal(val_json["grouped_orders"][0]["tax"]) == Decimal("0.00")
    assert Decimal(val_json["grouped_orders"][0]["discount"]) == Decimal("0.00")

    commit = client.post(
        f"/api/imports/{batch_id}/commit",
        json={
            "smtp_account_id": smtp_account_id,
            "template_version_id": ver_id,
            "output_format": "pdf_text",
            "pin_template": True,
        },
    )
    assert commit.status_code == 200, commit.text

    orders = client.get("/api/orders").json()
    order_id = orders[0]["id"]
    assert orders[0]["customer_name"] == "Customer"

    # Text PDF renders 0.00 for omitted tax/discount and strips unresolved {{...}}
    pdf_text_res = client.get(f"/api/orders/{order_id}/invoice-preview.pdf?output_format=pdf_text")
    assert pdf_text_res.status_code == 200
    extracted = _extract_pdf_text(pdf_text_res.content)
    assert "Customer" in extracted
    assert "Tax: USD 0.00" in extracted
    assert "Discount: USD 0.00" in extracted
    assert "Total: USD 25.00" in extracted
    assert "{{" not in extracted
    assert "}}" not in extracted

    # Image PDF mode also renders cleanly with zero extractable text / zero {{...}}
    pdf_img_res = client.get(f"/api/orders/{order_id}/invoice-preview.pdf?output_format=pdf_image")
    assert pdf_img_res.status_code == 200
    assert pdf_img_res.content.startswith(b"%PDF")
    assert _extract_pdf_text(pdf_img_res.content).strip() == ""
