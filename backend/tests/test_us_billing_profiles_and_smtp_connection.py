from __future__ import annotations

import io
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
from app.modules.templates.html_engine import validate_html_template

US_INVOICE_HTML = """<!doctype html>
<html>
<head><meta charset="utf-8"><style>body{font-family:Arial,sans-serif;padding:24px}</style></head>
<body>
  <h1>{{business_name}}</h1>
  <p>{{business_address}}</p>
  <p data-mailnexa-optional>Phone: {{business_phone}} | Email: {{business_email}}</p>
  <p data-mailnexa-optional>Federal EIN: {{business_tax_id}}</p>
  <p>Invoice {{invoice_number}} · Order {{order_id}} · PO: {{po_number}} · Terms: {{payment_terms}}</p>
  <div>
    <strong>Bill To:</strong> {{customer_name}} ({{customer_email}})
    <div data-mailnexa-optional>Company: {{customer_company}} | Tax ID: {{customer_tax_id}}</div>
    <div data-mailnexa-optional>State: {{state_of_supply}}</div>
  </div>
  <table>
    <tbody>
      <tr data-mailnexa-row>
        <td>{{item_index}}</td>
        <td>{{item_description}}</td>
        <td>{{item_sku}}</td>
        <td>{{item_quantity}}</td>
        <td>{{item_unit_price}}</td>
        <td>{{item_amount}}</td>
      </tr>
    </tbody>
  </table>
  <p>{{tax_label}}: {{tax}} | Total: {{grand_total}}</p>
  <p>{{amount_in_words}}</p>
  <div data-mailnexa-optional>
    <strong>Remit Payment ({{payment_method}})</strong>
    <p>Bank: {{bank_name}} | ABA Routing: {{routing_number}} | Account: {{bank_account_number}} | SWIFT: {{swift_code}}</p>
    <p>Pay Online: {{payment_link}}</p>
    <p>{{payment_instructions}}</p>
  </div>
</body>
</html>
"""


@pytest.fixture()
def us_billing_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "us_billing.db"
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

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    fastapi_app.dependency_overrides[get_db] = override_get_db
    client = TestClient(fastapi_app)
    try:
        yield client
    finally:
        fastapi_app.dependency_overrides.clear()
        get_app_settings.cache_clear()
        engine.dispose()


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join((p.extract_text() or "") for p in reader.pages)


def test_us_billing_profiles_edit_and_smtp_connection(us_billing_env: TestClient) -> None:
    client = us_billing_env

    # Validate US tokens cleanly without warnings
    errs, warns = validate_html_template(US_INVOICE_HTML, require_invoice_fields=True, strict=True)
    assert errs == []
    assert warns == []

    # 1. Create two SMTP accounts
    smtp_a = client.post(
        "/api/smtp-accounts",
        json={
            "name": "US Store Alpha",
            "provider": "custom_smtp",
            "smtp_host": "127.0.0.1",
            "smtp_port": 1025,
            "security_mode": "NONE",
            "username": "",
            "sender_name": "Alpha Sender",
            "sender_email": "billing@alpha-us.com",
            "per_minute_limit": 20,
            "daily_limit": 500,
            "is_default": True,
        },
    ).json()
    smtp_b = client.post(
        "/api/smtp-accounts",
        json={
            "name": "US Store Beta",
            "provider": "custom_smtp",
            "smtp_host": "127.0.0.1",
            "smtp_port": 1025,
            "security_mode": "NONE",
            "username": "",
            "sender_name": "Beta Sender",
            "sender_email": "billing@beta-us.com",
            "per_minute_limit": 20,
            "daily_limit": 500,
        },
    ).json()

    # 2. Create two US Billing Profiles and connect each to its SMTP account
    bp_a = client.post(
        "/api/billing-profiles",
        json={
            "profile_name": "Alpha LLC Billing",
            "business_name": "Alpha Cloud LLC",
            "business_email": "ar@alpha-us.com",
            "business_phone": "+1 (415) 555-0100",
            "business_address": "548 Market St\nSan Francisco, CA 94104",
            "tax_id": "84-1111111",
            "payment_method": "ACH / Wire",
            "bank_name": "Chase Bank",
            "bank_account_number": "9900112233",
            "routing_number": "021000021",
            "swift_code": "CHASUS33",
            "payment_link": "https://pay.alpha-us.com",
            "payment_instructions": "Make checks payable to Alpha Cloud LLC.",
            "default_tax_label": "Sales Tax",
            "is_default": True,
            "smtp_account_ids": [smtp_a["id"]],
        },
    )
    assert bp_a.status_code == 201, bp_a.text
    bp_a_id = bp_a.json()["id"]
    assert bp_a.json()["smtp_account_ids"] == [smtp_a["id"]]

    bp_b = client.post(
        "/api/billing-profiles",
        json={
            "profile_name": "Beta Corp Billing",
            "business_name": "Beta Services Inc.",
            "business_email": "billing@beta-us.com",
            "business_phone": "+1 (212) 555-0199",
            "business_address": "350 Fifth Ave\nNew York, NY 10118",
            "tax_id": "84-2222222",
            "payment_method": "ACH / Check",
            "bank_name": "Mercury Bank",
            "bank_account_number": "7788990011",
            "routing_number": "021000089",
            "swift_code": "",
            "payment_link": "https://pay.beta-us.com",
            "payment_instructions": "Include invoice number on wire memo.",
            "default_tax_label": "NY Sales Tax",
            "is_default": False,
        },
    )
    assert bp_b.status_code == 201, bp_b.text
    bp_b_id = bp_b.json()["id"]

    # Also test connecting Billing Profile B from the SMTP Account PUT endpoint
    upd_smtp_b = client.put(
        f"/api/smtp-accounts/{smtp_b['id']}",
        json={
            "name": "US Store Beta",
            "provider": "custom_smtp",
            "smtp_host": "127.0.0.1",
            "smtp_port": 1025,
            "security_mode": "NONE",
            "username": "",
            "sender_name": "Beta Sender",
            "sender_email": "billing@beta-us.com",
            "per_minute_limit": 20,
            "daily_limit": 500,
            "billing_profile_id": bp_b_id,
        },
    )
    assert upd_smtp_b.status_code == 200, upd_smtp_b.text
    assert upd_smtp_b.json()["billing_profile_id"] == bp_b_id
    assert upd_smtp_b.json()["billing_profile_name"] == "Beta Corp Billing"

    # 3. Upload US template
    tpl = client.post(
        "/api/templates",
        data={"name": "US Enterprise Invoice", "output_format": "pdf_text"},
        files={"file": ("us_invoice.html", US_INVOICE_HTML.encode("utf-8"), "text/html")},
    ).json()
    ver_id = tpl["active_version_id"]

    # 4. Import one order for SMTP A and one for SMTP B using US CSV headers (customer_tax_id, item_sku, state_of_supply)
    def _import_one(smtp_id: str, email: str, item_desc: str, sku: str, state: str) -> str:
        csv_bytes = (
            "customer_name,customer_email,customer_company,customer_tax_id,state_of_supply,"
            "po_number,payment_terms,item_description,item_sku,item_quantity,item_amount,tax,currency\n"
            f"John Carter,{email},Acme US Inc.,91-7654321,{state},PO-US-10,Net 30,{item_desc},{sku},1,500.00,40.00,USD\n"
        ).encode("utf-8")
        up = client.post(
            "/api/imports/upload",
            data={
                "smtp_account_id": smtp_id,
                "template_version_id": ver_id,
                "output_format": "pdf_text",
                "pin_template": "true",
            },
            files={"file": ("us.csv", csv_bytes, "text/csv")},
        ).json()
        assert client.post(
            f"/api/imports/{up['batch_id']}/validate",
            json={"column_mapping": up["suggested_mapping"]},
        ).status_code == 200
        assert client.post(
            f"/api/imports/{up['batch_id']}/commit",
            json={
                "smtp_account_id": smtp_id,
                "template_version_id": ver_id,
                "output_format": "pdf_text",
                "pin_template": True,
            },
        ).status_code == 200
        orders = client.get("/api/orders").json()
        return next(o["id"] for o in orders if o["customer_email"] == email)

    ord_a_id = _import_one(smtp_a["id"], "john.a@acme-us.com", "Cloud Tier A", "SKU-CLD-A", "California")
    ord_b_id = _import_one(smtp_b["id"], "john.b@acme-us.com", "Cloud Tier B", "SKU-CLD-B", "New York")

    pdf_a_text = _extract_pdf_text(client.get(f"/api/orders/{ord_a_id}/invoice-preview.pdf").content)
    pdf_b_text = _extract_pdf_text(client.get(f"/api/orders/{ord_b_id}/invoice-preview.pdf").content)

    assert "Alpha Cloud LLC" in pdf_a_text
    assert "Chase Bank" in pdf_a_text
    assert "021000021" in pdf_a_text
    assert "84-1111111" in pdf_a_text
    assert "Sales Tax: USD 40.00" in pdf_a_text
    assert "SKU-CLD-A" in pdf_a_text
    assert "Five Hundred Forty US Dollars Only" in pdf_a_text

    assert "Beta Services Inc." in pdf_b_text
    assert "Mercury Bank" in pdf_b_text
    assert "021000089" in pdf_b_text
    assert "84-2222222" in pdf_b_text
    assert "NY Sales Tax: USD 40.00" in pdf_b_text
    assert "SKU-CLD-B" in pdf_b_text

    # 5. Edit Billing Profile A and confirm Order A picks up updated bank/routing
    edit_bp = client.put(
        f"/api/billing-profiles/{bp_a_id}",
        json={
            "profile_name": "Alpha LLC Updated",
            "business_name": "Alpha Cloud LLC",
            "business_email": "ar@alpha-us.com",
            "business_phone": "+1 (415) 555-0100",
            "business_address": "548 Market St\nSan Francisco, CA 94104",
            "tax_id": "84-1111111",
            "payment_method": "ACH",
            "bank_name": "Bank of America",
            "bank_account_number": "4455667788",
            "routing_number": "026009593",
            "swift_code": "BOFAUS3N",
            "payment_link": "https://pay.alpha-us.com",
            "payment_instructions": "Updated wire instructions.",
            "default_tax_label": "CA Sales Tax",
            "is_default": True,
            "smtp_account_ids": [smtp_a["id"]],
        },
    )
    assert edit_bp.status_code == 200, edit_bp.text
    pdf_a_updated = _extract_pdf_text(client.get(f"/api/orders/{ord_a_id}/invoice-preview.pdf").content)
    assert "Bank of America" in pdf_a_updated
    assert "026009593" in pdf_a_updated
    assert "CA Sales Tax: USD 40.00" in pdf_a_updated

    # 6. Edit Order B contact & US billing details inline
    patch_ord = client.patch(
        f"/api/orders/{ord_b_id}/contact",
        json={
            "customer_name": "John Carter Jr.",
            "customer_email": "john.b@acme-us.com",
            "customer_company": "Acme North America LLC",
            "customer_tax_id": "99-8877665",
            "po_number": "PO-UPDATED-77",
            "payment_terms": "Net 45",
            "tax_label": "State Tax",
            "billing_profile_id": bp_a_id,
        },
    )
    assert patch_ord.status_code == 200, patch_ord.text
    assert patch_ord.json()["billing_profile_id"] == bp_a_id

    pdf_b_edited = _extract_pdf_text(client.get(f"/api/orders/{ord_b_id}/invoice-preview.pdf").content)
    assert "John Carter Jr." in pdf_b_edited
    assert "99-8877665" in pdf_b_edited
    assert "PO-UPDATED-77" in pdf_b_edited
    assert "Net 45" in pdf_b_edited
    assert "State Tax: USD 40.00" in pdf_b_edited
    # Overridden to Billing Profile A
    assert "Bank of America" in pdf_b_edited

    # 7. Delete Billing Profile B cleanly without deleting SMTP Account B
    del_res = client.delete(f"/api/billing-profiles/{bp_b_id}")
    assert del_res.status_code == 204
    accts_after = {a["id"]: a for a in client.get("/api/smtp-accounts").json()}
    assert smtp_b["id"] in accts_after
    assert accts_after[smtp_b["id"]]["billing_profile_id"] is None

    # 8. Everything optional + phone number only + empty fields omitted on Blank Canvas PDF
    empty_bp = client.post("/api/billing-profiles", json={})
    assert empty_bp.status_code == 201, empty_bp.text
    assert empty_bp.json()["profile_name"] == "Billing Profile"

    phone_only_bp = client.post(
        "/api/billing-profiles",
        json={
            "business_phone": "+1 (305) 555-0144",
            "smtp_account_ids": [smtp_b["id"]],
        },
    )
    assert phone_only_bp.status_code == 201, phone_only_bp.text

    # Import a new order pinned to Blank Details Canvas (template_version_id=None) with customer phone only
    blank_csv = (
        "customer_name,customer_email,customer_phone,product_name,quantity,unit_price\n"
        "Minimal Customer,minimal@acme-us.com,+1 (305) 555-0188,Consulting,1,100.00\n"
    ).encode("utf-8")
    up_blank = client.post(
        "/api/imports/upload",
        data={"smtp_account_id": smtp_b["id"], "pin_template": "true"},
        files={"file": ("blank.csv", blank_csv, "text/csv")},
    )
    assert up_blank.status_code == 200, up_blank.text
    b_blank_id = up_blank.json()["batch_id"]
    val_blank = client.post(
        f"/api/imports/{b_blank_id}/validate",
        json={"column_mapping": up_blank.json()["suggested_mapping"]},
    )
    assert val_blank.status_code == 200, val_blank.text
    com_blank = client.post(
        f"/api/imports/{b_blank_id}/commit",
        json={"smtp_account_id": smtp_b["id"], "template_version_id": None, "pin_template": True},
    )
    assert com_blank.status_code == 200, com_blank.text

    orders_latest = client.get("/api/orders").json()
    ord_blank_id = next(o["id"] for o in orders_latest if o["customer_email"] == "minimal@acme-us.com")

    blank_pdf = client.get(f"/api/orders/{ord_blank_id}/invoice-preview.pdf?use_active=false").content
    blank_text = _extract_pdf_text(blank_pdf)
    assert "Phone: +1 (305) 555-0144" in blank_text
    assert "Phone: +1 (305) 555-0188" in blank_text
    assert "EIN / Tax ID:" not in blank_text
    assert "PAYMENT DETAILS" not in blank_text
    assert "Bank:" not in blank_text
    assert "Routing (ABA):" not in blank_text
    assert "Discount" not in blank_text
    assert "Shipping" not in blank_text
