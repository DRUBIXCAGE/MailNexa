from __future__ import annotations

import io
from decimal import Decimal
from pathlib import Path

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
from app.modules.templates.html_engine import (
    amount_to_words,
    validate_html_template,
)


NORTHSTAR_GST_HTML = """<!doctype html>
<html>
<head><meta charset="utf-8"><style>body{font-family:Arial,sans-serif;padding:24px}</style></head>
<body>
  <h1>{{business_name}}</h1>
  <p data-mailnexa-optional id="biz-gstin-line">Seller GSTIN: {{business_gstin}}</p>
  <p>Invoice: {{invoice_number}} <span data-mailnexa-optional>| Ref: {{invoice_id}}</span> | Date: {{invoice_date}} <span data-mailnexa-optional>| Due: {{due_date}}</span> <span data-mailnexa-optional>| Status: {{invoice_status}}</span></p>
  <p>Order: {{order_id}} <span data-mailnexa-optional>| PO: {{po_number}}</span> <span data-mailnexa-optional>| Terms: {{payment_terms}}</span></p>
  <p><span data-mailnexa-optional>Period: {{service_period}} | </span><span data-mailnexa-optional>Place of Supply: {{place_of_supply}}</span></p>

  <div>
    <strong>Bill To:</strong> {{customer_name}} ({{customer_email}})
    <div data-mailnexa-optional id="cust-company">Company: {{customer_company}}</div>
    <div data-mailnexa-optional id="cust-gstin">Customer GSTIN: {{customer_gstin}}</div>
    <div data-mailnexa-optional id="cust-phone">Phone: {{customer_phone}}</div>
  </div>

  <table>
    <thead>
      <tr><th>#</th><th>Description</th><th>HSN/SAC</th><th>Qty</th><th>Unit Price</th><th>Tax %</th><th>Amount</th></tr>
    </thead>
    <tbody>
      <tr data-mailnexa-row>
        <td>{{item_index}}</td>
        <td>{{item_description}} <span data-mailnexa-optional>({{item_details}})</span></td>
        <td>{{item_hsn_sac}}</td>
        <td>{{item_quantity}}</td>
        <td>{{item_unit_price}}</td>
        <td>{{item_tax_rate}}</td>
        <td>{{item_amount}}</td>
      </tr>
    </tbody>
  </table>

  <p>Subtotal: {{subtotal}} | {{tax_label}}: {{tax_total}} | Total: {{grand_total}}</p>
  <p>Amount in Words: {{amount_in_words}}</p>

  <div data-mailnexa-optional id="bank-block">
    <h3>Bank &amp; UPI Details</h3>
    <p>Method: {{payment_method}} | Bank: {{bank_name}} | Acct: {{bank_account_number}} | IFSC: {{bank_ifsc}} | UPI: {{upi_id}}</p>
    <p>{{payment_instructions}}</p>
  </div>

  <p data-mailnexa-optional id="notes-block">Notes: {{invoice_notes}}</p>
</body>
</html>
"""


@pytest.fixture()
def ext_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "ext_tokens.db"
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
            "sender_name": "NorthStar Default Sender",
            "sender_email": "billing@northstar.example",
        },
    )
    assert res.status_code == 200
    smtp_account_id = client.get("/api/smtp-accounts").json()[0]["id"]

    try:
        yield client, smtp_account_id
    finally:
        fastapi_app.dependency_overrides.clear()
        get_app_settings.cache_clear()
        engine.dispose()


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join((p.extract_text() or "") for p in reader.pages)


def test_amount_to_words_helper() -> None:
    assert amount_to_words(Decimal("1220.00"), "USD") == "One Thousand Two Hundred Twenty US Dollars Only"
    assert amount_to_words(Decimal("0.00"), "USD") == "Zero US Dollars Only"
    assert amount_to_words(Decimal("125.50"), "INR") == "One Hundred Twenty Five Indian Rupees and Fifty Paise Only"


def test_northstar_template_full_gst_business_profile_and_aliases(ext_env) -> None:
    client, smtp_account_id = ext_env

    # 1. Confirm ZERO unknown placeholder warnings for all extended NorthStar tokens
    errs, warns = validate_html_template(NORTHSTAR_GST_HTML, require_invoice_fields=True, strict=True)
    assert errs == []
    assert warns == []

    # 2. Save Business Profile (bank + UPI + GSTIN)
    bp = client.put(
        "/api/settings/business-profile",
        json={
            "business_name": "NorthStar Cloud Pvt Ltd",
            "business_email": "accounts@northstar.example",
            "business_gstin": "29ABCDE1234F1Z5",
            "payment_method": "NEFT / UPI",
            "bank_name": "HDFC Bank",
            "bank_account_number": "50200099887766",
            "bank_ifsc": "HDFC0000123",
            "upi_id": "northstar@okhdfcbank",
            "payment_instructions": "Quote invoice number on transfer.",
        },
    )
    assert bp.status_code == 200, bp.text
    assert client.get("/api/settings/business-profile").json()["bank_ifsc"] == "HDFC0000123"

    # 3. Upload & activate NorthStar template
    tpl_res = client.post(
        "/api/templates",
        data={"name": "NorthStar GST", "output_format": "pdf_text"},
        files={"file": ("northstar.html", NORTHSTAR_GST_HTML.encode("utf-8"), "text/html")},
    )
    assert tpl_res.status_code == 201, tpl_res.text
    tpl = tpl_res.json()
    assert tpl["warnings"] == []
    ver_id = tpl["active_version_id"]
    assert client.post(f"/api/templates/{tpl['id']}/activate").status_code == 200

    # 4. Upload CSV using line-item & extended aliases (no product_name / unit_price headers)
    csv_bytes = (
        "customer_name,customer_email,customer_company,customer_gstin,customer_phone,"
        "invoice_id,due_date,invoice_status,po_number,payment_terms,service_period,place_of_supply,invoice_notes,"
        "tax_label,tax_total,currency,item_description,item_details,item_hsn_sac,item_tax_rate,item_quantity,item_amount\n"
        "Rohan Mehta,rohan@acmecorp.in,Acme Corp India,27AABCU9603R1ZM,+91-9820012345,"
        "NS-EXT-77,2026-12-31,Unpaid,PO-901,Net 15,Dec 2026,Karnataka,Thank you for your business!,"
        "GST 18%,220.00,USD,Managed Kubernetes Cluster,Production multi-zone,998314,18%,2,1000.00\n"
    ).encode("utf-8")

    up = client.post(
        "/api/imports/upload",
        data={
            "smtp_account_id": smtp_account_id,
            "template_version_id": ver_id,
            "output_format": "pdf_text",
            "pin_template": "true",
        },
        files={"file": ("northstar.csv", csv_bytes, "text/csv")},
    )
    assert up.status_code == 200, up.text
    batch_id = up.json()["batch_id"]
    suggested = up.json()["suggested_mapping"]
    assert suggested["product_name"] == "item_description"
    assert suggested["quantity"] == "item_quantity"
    assert suggested["item_amount"] == "item_amount"
    assert suggested["tax"] == "tax_total"
    assert suggested["customer_gstin"] == "customer_gstin"

    val = client.post(f"/api/imports/{batch_id}/validate", json={"column_mapping": suggested})
    assert val.status_code == 200, val.text
    assert val.json()["missing_required_fields"] == []
    assert val.json()["valid_rows"] == 1
    assert val.json()["rejected_rows"] == 0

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

    pdf_res = client.get(f"/api/orders/{order_id}/invoice-preview.pdf")
    assert pdf_res.status_code == 200
    text = _extract_pdf_text(pdf_res.content)

    assert "NorthStar Cloud Pvt Ltd" in text
    assert "29ABCDE1234F1Z5" in text
    assert "HDFC Bank" in text
    assert "HDFC0000123" in text
    assert "northstar@okhdfcbank" in text
    assert "27AABCU9603R1ZM" in text
    assert "+91-9820012345" in text
    assert "Acme Corp India" in text
    assert "Managed Kubernetes Cluster" in text
    assert "998314" in text
    assert "18%" in text
    assert "GST 18%: USD 220.00" in text
    assert "Total: USD 1,220.00" in text
    assert "One Thousand Two Hundred Twenty US Dollars Only" in text
    assert "{{" not in text
    assert "}}" not in text


def test_minimal_two_column_csv_and_optional_block_collapse(ext_env) -> None:
    client, smtp_account_id = ext_env

    # Leave Business Profile completely blank
    tpl_res = client.post(
        "/api/templates",
        data={"name": "NorthStar Minimal", "output_format": "pdf_text"},
        files={"file": ("northstar.html", NORTHSTAR_GST_HTML.encode("utf-8"), "text/html")},
    )
    assert tpl_res.status_code == 201
    ver_id = tpl_res.json()["active_version_id"]

    # CSV with ONLY customer_email + one line item (no qty, price, tax, gstin, bank)
    csv_bytes = (
        "customer_email,item_description\n"
        "lessinfo@example.com,Consulting Session\n"
    ).encode("utf-8")

    up = client.post(
        "/api/imports/upload",
        data={
            "smtp_account_id": smtp_account_id,
            "template_version_id": ver_id,
            "output_format": "pdf_text",
            "pin_template": "true",
        },
        files={"file": ("lessinfo.csv", csv_bytes, "text/csv")},
    )
    assert up.status_code == 200, up.text
    batch_id = up.json()["batch_id"]
    suggested = up.json()["suggested_mapping"]

    val = client.post(f"/api/imports/{batch_id}/validate", json={"column_mapping": suggested})
    assert val.status_code == 200, val.text
    val_json = val.json()
    assert val_json["missing_required_fields"] == []
    assert val_json["valid_rows"] == 1
    assert val_json["rejected_rows"] == 0
    assert val_json["grouped_orders"][0]["customer_name"] == "Customer"

    commit = client.post(
        f"/api/imports/{batch_id}/commit",
        json={
            "smtp_account_id": smtp_account_id,
            "template_version_id": ver_id,
            "output_format": "pdf_text",
            "pin_template": True,
        },
    )
    assert commit.status_code == 200

    order_id = client.get("/api/orders").json()[0]["id"]
    pdf_res = client.get(f"/api/orders/{order_id}/invoice-preview.pdf")
    assert pdf_res.status_code == 200
    text = _extract_pdf_text(pdf_res.content)

    # Defaults applied cleanly
    assert "Customer" in text
    assert "Consulting Session" in text
    assert "Tax: USD 0.00" in text
    assert "Total: USD 0.00" in text
    assert "Zero US Dollars Only" in text

    # Empty data-mailnexa-optional blocks collapsed (no dangling labels!)
    assert "Seller GSTIN:" not in text
    assert "Customer GSTIN:" not in text
    assert "Company:" not in text
    assert "Phone:" not in text
    assert "Bank & UPI Details" not in text
    assert "Notes:" not in text
    assert "{{" not in text
    assert "}}" not in text
