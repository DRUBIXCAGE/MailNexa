from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from email_validator import EmailNotValidError, validate_email

from app.services.email_autocorrect import EmailCorrection, suggest_email_correction
from app.services.email_validation import validate_recipient_email

REQUIRED_FIELDS = (
    "customer_email",
    "product_name",
)

OPTIONAL_FIELDS = (
    "customer_name",
    "quantity",
    "unit_price",
    "item_amount",
    "item_details",
    "item_hsn_sac",
    "item_tax_rate",
    "address",
    "currency",
    "tax",
    "discount",
    "shipping",
    "source_order_reference",
    "order_date",
    "invoice_id",
    "due_date",
    "invoice_status",
    "customer_company",
    "customer_gstin",
    "customer_phone",
    "po_number",
    "payment_terms",
    "service_period",
    "place_of_supply",
    "invoice_notes",
    "tax_label",
)

ALL_TARGET_FIELDS = REQUIRED_FIELDS + OPTIONAL_FIELDS

COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "customer_name": ("customer_name", "customer", "client_name", "buyer_name", "full_name", "name"),
    "customer_email": ("customer_email", "email", "email_address", "client_email", "buyer_email"),
    "product_name": (
        "product_name",
        "item_name",
        "item_description",
        "item_desc",
        "product",
        "item",
        "description",
        "sku_name",
        "line_item",
    ),
    "quantity": ("quantity", "item_quantity", "item_qty", "qty", "count", "units"),
    "unit_price": ("unit_price", "item_unit_price", "price", "item_price", "rate", "amount"),
    "item_amount": ("item_amount", "line_total", "item_total"),
    "item_details": ("item_details", "line_details", "details", "item_notes"),
    "item_hsn_sac": ("item_sku", "sku", "item_code", "product_code", "item_hsn_sac", "hsn_sac", "hsn", "sac", "hsn_code", "sac_code"),
    "item_tax_rate": ("item_tax_rate", "tax_rate", "sales_tax_rate", "gst_rate", "vat_rate"),
    "address": ("address", "customer_address", "billing_address", "shipping_address", "street_address"),
    "currency": ("currency", "currency_code", "curr"),
    "tax": ("tax", "tax_total", "sales_tax", "tax_amount", "vat", "gst", "gst_amount"),
    "discount": ("discount", "discount_amount", "promo"),
    "shipping": ("shipping", "shipping_fee", "freight", "delivery"),
    "source_order_reference": (
        "source_order_reference",
        "order_reference",
        "order_ref",
        "reference",
        "ref",
        "external_order_id",
        "source_order_id",
        "order_id",
    ),
    "order_date": ("order_date", "date", "purchase_date", "created_at"),
    "invoice_id": ("invoice_id", "ext_invoice_id", "external_invoice_id", "invoice_ref"),
    "due_date": ("due_date", "payment_due", "payment_due_date"),
    "invoice_status": ("invoice_status", "payment_status"),
    "customer_company": ("customer_company", "company", "company_name", "organization", "org_name"),
    "customer_gstin": ("customer_tax_id", "customer_ein", "ein", "tax_id", "customer_gstin", "gstin", "vat_number"),
    "customer_phone": ("customer_phone", "phone", "phone_number", "mobile", "tel"),
    "po_number": ("po_number", "po", "purchase_order", "po_ref"),
    "payment_terms": ("payment_terms", "terms"),
    "service_period": ("service_period", "billing_period", "period"),
    "place_of_supply": ("state_of_supply", "place_of_supply", "supply_place", "state"),
    "invoice_notes": ("invoice_notes", "notes", "memo", "remarks"),
    "tax_label": ("tax_label", "tax_name", "tax_type"),
}

MONEY_QUANT = Decimal("0.01")
QTY_QUANT = Decimal("0.0001")


def _normalize_header(header: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", header.strip().lower()).strip("_")


def auto_detect_mapping(headers: list[str]) -> dict[str, str | None]:
    normalized_lookup = {_normalize_header(h): h for h in headers if h.strip()}
    mapping: dict[str, str | None] = {field: None for field in ALL_TARGET_FIELDS}
    used_headers: set[str] = set()

    for field in ALL_TARGET_FIELDS:
        aliases = COLUMN_ALIASES.get(field, (field,))
        for alias in aliases:
            candidate = normalized_lookup.get(alias)
            if candidate and candidate not in used_headers:
                mapping[field] = candidate
                used_headers.add(candidate)
                break
    return mapping


def parse_csv_upload(content: bytes) -> tuple[list[str], list[dict[str, str]]]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("latin-1")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("The uploaded CSV file does not contain a header row.")

    headers = [h.strip() for h in reader.fieldnames if h is not None and h.strip() != ""]
    if not headers:
        raise ValueError("The uploaded CSV file has empty column headers.")

    rows: list[dict[str, str]] = []
    for raw in reader:
        cleaned = {h: (raw.get(h) or "").strip() for h in headers}
        if any(val != "" for val in cleaned.values()):
            rows.append(cleaned)

    if not rows:
        raise ValueError("The uploaded CSV file contains headers but no data rows.")
    return headers, rows


def _explain_email_error(raw_email: str) -> str:
    outcome = validate_recipient_email(raw_email)
    if outcome.valid:
        return ""
    hint = suggest_email_correction(raw_email)
    if hint is not None and validate_recipient_email(hint.corrected).valid:
        return f"{outcome.reason} Did you mean {hint.corrected}?"
    return outcome.reason


def _parse_decimal(
    raw_value: str,
    field_label: str,
    *,
    required: bool = False,
    allow_zero: bool = True,
    default: Decimal = Decimal("0.00"),
    quant: Decimal = MONEY_QUANT,
) -> tuple[Decimal | None, str | None]:
    cleaned = raw_value.strip()
    if not cleaned:
        if required:
            return None, f"{field_label} is required."
        return default, None

    # Allow common formatting like commas or leading currency symbols (e.g. "$1,200.50")
    normalized = re.sub(r"^[$€£¥₹]\s*", "", cleaned).replace(",", "")
    try:
        value = Decimal(normalized)
    except InvalidOperation:
        return None, f"{field_label} must be a valid number (got '{cleaned}')."

    if value.is_nan() or value.is_infinite():
        return None, f"{field_label} must be a finite number."
    if value < Decimal("0"):
        return None, f"{field_label} cannot be negative."
    if not allow_zero and value <= Decimal("0"):
        return None, f"{field_label} must be greater than zero."

    return value.quantize(quant, rounding=ROUND_HALF_UP), None


def _parse_order_date(raw_value: str) -> tuple[date | None, str | None]:
    cleaned = raw_value.strip()
    if not cleaned:
        return None, None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(cleaned, fmt).date(), None
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(cleaned).date(), None
    except ValueError:
        return None, f"Order date '{cleaned}' is not recognized. Use YYYY-MM-DD (e.g. 2026-12-01)."


@dataclass
class RowValidationResult:
    row_number: int
    raw: dict[str, str]
    mapped: dict[str, str] | None
    errors: list[dict[str, str]]
    is_valid: bool
    email_correction: EmailCorrection | None = None


def validate_csv_row(
    row_number: int,
    raw_row: dict[str, str],
    mapping: dict[str, str | None],
    *,
    autocorrect_email: bool = True,
) -> RowValidationResult:
    def get_val(target: str) -> str:
        col = mapping.get(target)
        if not col:
            return ""
        return (raw_row.get(col) or "").strip()

    errors: list[dict[str, str]] = []

    customer_name = get_val("customer_name") or "Customer"

    raw_email = get_val("customer_email")
    email_correction = suggest_email_correction(raw_email) if autocorrect_email else None
    if email_correction is not None:
        if validate_recipient_email(email_correction.corrected).valid:
            raw_email = email_correction.corrected
        else:
            email_correction = None
    email_err = _explain_email_error(raw_email)
    normalized_email = ""
    if email_err:
        errors.append({"field": "customer_email", "message": email_err})
    else:
        normalized_email = validate_email(raw_email, check_deliverability=False).normalized.lower()

    product_name = get_val("product_name")
    if not product_name:
        errors.append({"field": "product_name", "message": "Product name is required."})

    qty, qty_err = _parse_decimal(
        get_val("quantity"),
        "Quantity",
        required=False,
        allow_zero=False,
        default=Decimal("1"),
        quant=QTY_QUANT,
    )
    if qty_err:
        errors.append({"field": "quantity", "message": qty_err})

    raw_unit_price = get_val("unit_price")
    raw_item_amount = get_val("item_amount")

    unit_price: Decimal | None = Decimal("0.00")
    if raw_unit_price:
        unit_price, price_err = _parse_decimal(
            raw_unit_price,
            "Unit price",
            required=False,
            allow_zero=True,
            default=Decimal("0.00"),
            quant=MONEY_QUANT,
        )
        if price_err:
            errors.append({"field": "unit_price", "message": price_err})

    item_amount: Decimal | None = None
    if raw_item_amount:
        item_amount, amt_err = _parse_decimal(
            raw_item_amount,
            "Item amount",
            required=False,
            allow_zero=True,
            default=Decimal("0.00"),
            quant=MONEY_QUANT,
        )
        if amt_err:
            errors.append({"field": "item_amount", "message": amt_err})

    tax, tax_err = _parse_decimal(get_val("tax"), "Tax", required=False, allow_zero=True)
    if tax_err:
        errors.append({"field": "tax", "message": tax_err})

    discount, disc_err = _parse_decimal(get_val("discount"), "Discount", required=False, allow_zero=True)
    if disc_err:
        errors.append({"field": "discount", "message": disc_err})

    shipping, ship_err = _parse_decimal(get_val("shipping"), "Shipping", required=False, allow_zero=True)
    if ship_err:
        errors.append({"field": "shipping", "message": ship_err})

    parsed_date, date_err = _parse_order_date(get_val("order_date"))
    if date_err:
        errors.append({"field": "order_date", "message": date_err})

    currency = (get_val("currency") or "USD").upper()
    if len(currency) > 10 or not re.fullmatch(r"[A-Z]{3,10}", currency):
        errors.append(
            {"field": "currency", "message": f"Currency '{currency}' should be a 3-letter code like USD or EUR."}
        )

    address = get_val("address") or None
    source_order_reference = get_val("source_order_reference") or None

    if errors:
        return RowValidationResult(
            row_number=row_number,
            raw=raw_row,
            mapped=None,
            errors=errors,
            is_valid=False,
        )

    assert qty is not None
    assert tax is not None and discount is not None and shipping is not None

    if item_amount is not None:
        line_total = item_amount.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
        if not raw_unit_price:
            unit_price = (line_total / qty).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    else:
        assert unit_price is not None
        line_total = (qty * unit_price).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)

    assert unit_price is not None

    mapped = {
        "customer_name": customer_name,
        "customer_email": normalized_email,
        "product_name": product_name,
        "quantity": str(qty),
        "unit_price": str(unit_price),
        "line_total": str(line_total),
        "item_details": get_val("item_details") or None,
        "item_hsn_sac": get_val("item_hsn_sac") or None,
        "item_tax_rate": get_val("item_tax_rate") or None,
        "address": address,
        "currency": currency,
        "tax": str(tax),
        "discount": str(discount),
        "shipping": str(shipping),
        "source_order_reference": source_order_reference,
        "order_date": parsed_date.isoformat() if parsed_date else None,
        "invoice_id": get_val("invoice_id") or None,
        "due_date": get_val("due_date") or None,
        "invoice_status": get_val("invoice_status") or None,
        "customer_company": get_val("customer_company") or None,
        "customer_gstin": get_val("customer_gstin") or None,
        "customer_phone": get_val("customer_phone") or None,
        "po_number": get_val("po_number") or None,
        "payment_terms": get_val("payment_terms") or None,
        "service_period": get_val("service_period") or None,
        "place_of_supply": get_val("place_of_supply") or None,
        "invoice_notes": get_val("invoice_notes") or None,
        "tax_label": get_val("tax_label") or "Tax",
    }
    return RowValidationResult(
        row_number=row_number,
        raw=raw_row,
        mapped=mapped,
        errors=[],
        is_valid=True,
        email_correction=email_correction,
    )


def group_valid_rows(valid_rows: list[dict]) -> list[dict]:
    """Group multiple CSV rows into orders by (customer_email, source_order_reference).

    Rows without a source_order_reference are kept as individual orders so distinct
    unreferenced orders for the same customer are not merged unintentionally.
    """
    groups: dict[tuple[str, str], dict] = {}

    for item in valid_rows:
        row_number = item["row_number"]
        mapped = item["mapped"]
        email = mapped["customer_email"]
        ref = mapped.get("source_order_reference")
        group_key = (email, ref if ref else f"__single_row_{row_number}")

        qty = Decimal(mapped["quantity"])
        unit_price = Decimal(mapped["unit_price"])
        line_total = (
            Decimal(mapped["line_total"]).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
            if mapped.get("line_total")
            else (qty * unit_price).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
        )

        if group_key not in groups:
            groups[group_key] = {
                "customer_name": mapped["customer_name"],
                "customer_email": email,
                "address": mapped.get("address"),
                "source_order_reference": ref,
                "order_date": mapped.get("order_date"),
                "currency": mapped.get("currency") or "USD",
                "tax": Decimal(mapped.get("tax") or "0.00"),
                "discount": Decimal(mapped.get("discount") or "0.00"),
                "shipping": Decimal(mapped.get("shipping") or "0.00"),
                "invoice_id": mapped.get("invoice_id"),
                "due_date": mapped.get("due_date"),
                "invoice_status": mapped.get("invoice_status"),
                "customer_company": mapped.get("customer_company"),
                "customer_gstin": mapped.get("customer_gstin"),
                "customer_phone": mapped.get("customer_phone"),
                "po_number": mapped.get("po_number"),
                "payment_terms": mapped.get("payment_terms"),
                "service_period": mapped.get("service_period"),
                "place_of_supply": mapped.get("place_of_supply"),
                "invoice_notes": mapped.get("invoice_notes"),
                "tax_label": mapped.get("tax_label") or "Tax",
                "items": [],
            }
        else:
            group = groups[group_key]
            if not group["address"] and mapped.get("address"):
                group["address"] = mapped["address"]
            if not group["order_date"] and mapped.get("order_date"):
                group["order_date"] = mapped["order_date"]
            for opt_key in (
                "invoice_id",
                "due_date",
                "invoice_status",
                "customer_company",
                "customer_gstin",
                "customer_phone",
                "po_number",
                "payment_terms",
                "service_period",
                "place_of_supply",
                "invoice_notes",
            ):
                if not group.get(opt_key) and mapped.get(opt_key):
                    group[opt_key] = mapped[opt_key]
            if group.get("tax_label", "Tax") == "Tax" and mapped.get("tax_label"):
                group["tax_label"] = mapped["tax_label"]
            # If order-level adjustments appear only on a subsequent line, adopt first non-zero value.
            if group["tax"] == Decimal("0.00") and Decimal(mapped.get("tax") or "0.00") > Decimal("0.00"):
                group["tax"] = Decimal(mapped["tax"])
            if group["discount"] == Decimal("0.00") and Decimal(mapped.get("discount") or "0.00") > Decimal("0.00"):
                group["discount"] = Decimal(mapped["discount"])
            if group["shipping"] == Decimal("0.00") and Decimal(mapped.get("shipping") or "0.00") > Decimal("0.00"):
                group["shipping"] = Decimal(mapped["shipping"])

        groups[group_key]["items"].append(
            {
                "product_name": mapped["product_name"],
                "quantity": qty,
                "unit_price": unit_price,
                "line_total": line_total,
                "item_details": mapped.get("item_details"),
                "item_hsn_sac": mapped.get("item_hsn_sac"),
                "item_tax_rate": mapped.get("item_tax_rate"),
            }
        )

    grouped_orders: list[dict] = []
    for group in groups.values():
        subtotal = sum((item["line_total"] for item in group["items"]), Decimal("0.00")).quantize(
            MONEY_QUANT, rounding=ROUND_HALF_UP
        )
        grand_total = (subtotal + group["tax"] - group["discount"] + group["shipping"]).quantize(
            MONEY_QUANT, rounding=ROUND_HALF_UP
        )
        if grand_total < Decimal("0.00"):
            grand_total = Decimal("0.00")
        group["subtotal"] = subtotal
        group["grand_total"] = grand_total
        grouped_orders.append(group)

    return grouped_orders


def build_rejected_rows_csv(headers: list[str], rejected_rows: list[dict]) -> str:
    output = io.StringIO()
    fieldnames = [*headers, "validation_errors"]
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for row in rejected_rows:
        raw = dict(row["raw_json"])
        messages = "; ".join(err["message"] for err in row["errors_json"])
        raw["validation_errors"] = messages
        writer.writerow({k: raw.get(k, "") for k in fieldnames})
    return output.getvalue()
