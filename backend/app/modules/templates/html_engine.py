from __future__ import annotations

import html as html_lib
import io
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pypdfium2 as pdfium
from playwright.sync_api import sync_playwright
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from app.core.config import get_app_settings
from app.models.invoice import Invoice
from app.models.order import Order

TOKEN_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}")
UNRESOLVED_TOKEN_RE = re.compile(r"\{\{\s*[\w.]+\s*\}\}")
ROW_BLOCK_RE = re.compile(
    r"<(?P<tag>[a-zA-Z0-9]+)(?P<attrs>[^>]*\bdata-mailnexa-row\b[^>]*)>(?P<inner>[\s\S]*?)</(?P=tag)>",
    re.IGNORECASE,
)

TOP_LEVEL_TOKENS = {
    "order_id",
    "order_number",
    "invoice_number",
    "invoice_id",
    "invoice_version",
    "invoice_date",
    "issued_date",
    "order_date",
    "due_date",
    "invoice_status",
    "customer_name",
    "customer_email",
    "customer_address",
    "customer_company",
    "customer_tax_id",
    "customer_ein",
    "customer_gstin",
    "customer_phone",
    "business_name",
    "business_email",
    "business_phone",
    "business_address",
    "business_tax_id",
    "business_ein",
    "business_gstin",
    "payment_method",
    "bank_name",
    "bank_account_number",
    "routing_number",
    "bank_routing_number",
    "bank_ifsc",
    "swift_code",
    "bank_swift_code",
    "payment_link",
    "payment_url",
    "zelle_id",
    "upi_id",
    "payment_instructions",
    "po_number",
    "payment_terms",
    "service_period",
    "state_of_supply",
    "place_of_supply",
    "invoice_notes",
    "tax_label",
    "subtotal",
    "tax",
    "tax_total",
    "discount",
    "shipping",
    "grand_total",
    "amount_in_words",
    "currency",
    "source_order_reference",
}

ITEM_TOKENS = {
    "item_index",
    "item_name",
    "product_name",
    "item_description",
    "item_details",
    "item_sku",
    "item_code",
    "item_hsn_sac",
    "item_tax_rate",
    "item_qty",
    "quantity",
    "item_quantity",
    "item_unit_price",
    "unit_price",
    "item_total",
    "line_total",
    "item_amount",
}

ALL_KNOWN_TOKENS = TOP_LEVEL_TOKENS | ITEM_TOKENS

TOKEN_DEFAULTS: dict[str, str] = {
    "order_id": "",
    "order_number": "",
    "invoice_number": "",
    "invoice_id": "",
    "invoice_version": "v1",
    "invoice_date": "",
    "issued_date": "",
    "order_date": "",
    "due_date": "",
    "invoice_status": "",
    "customer_name": "Customer",
    "customer_email": "",
    "customer_address": "",
    "customer_company": "",
    "customer_tax_id": "",
    "customer_ein": "",
    "customer_gstin": "",
    "customer_phone": "",
    "business_name": "",
    "business_email": "",
    "business_phone": "",
    "business_address": "",
    "business_tax_id": "",
    "business_ein": "",
    "business_gstin": "",
    "payment_method": "",
    "bank_name": "",
    "bank_account_number": "",
    "routing_number": "",
    "bank_routing_number": "",
    "bank_ifsc": "",
    "swift_code": "",
    "bank_swift_code": "",
    "payment_link": "",
    "payment_url": "",
    "zelle_id": "",
    "upi_id": "",
    "payment_instructions": "",
    "po_number": "",
    "payment_terms": "",
    "service_period": "",
    "state_of_supply": "",
    "place_of_supply": "",
    "invoice_notes": "",
    "tax_label": "Tax",
    "subtotal": "0.00",
    "tax": "0.00",
    "tax_total": "0.00",
    "discount": "0.00",
    "shipping": "0.00",
    "grand_total": "0.00",
    "amount_in_words": "",
    "currency": "USD",
    "source_order_reference": "",
    "item_index": "1",
    "item_name": "Item",
    "product_name": "Item",
    "item_description": "Item",
    "item_details": "",
    "item_sku": "",
    "item_code": "",
    "item_hsn_sac": "",
    "item_tax_rate": "",
    "item_qty": "1",
    "quantity": "1",
    "item_quantity": "1",
    "item_unit_price": "0.00",
    "unit_price": "0.00",
    "item_total": "0.00",
    "line_total": "0.00",
    "item_amount": "0.00",
}


class TemplateRenderError(RuntimeError):
    """Raised when HTML->PDF or image-PDF rendering fails (never silently fall back)."""


_RENDERER_HEALTH_CACHE: dict | None = None

BROWSER_CANDIDATE_PATHS = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
)


def _safe_decimal(value: object, default: Decimal) -> Decimal:
    if value is None:
        return default
    if isinstance(value, str) and not value.strip():
        return default
    try:
        return Decimal(str(value))
    except Exception:
        return default


def _format_money(amount: Decimal, currency: str) -> str:
    curr = (currency or "").strip().upper() or TOKEN_DEFAULTS["currency"]
    return f"{curr} {amount:,.2f}"


def _format_qty(qty: Decimal) -> str:
    text = format(qty.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _non_empty_str(value: object, fallback: str) -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    return text if text else fallback


def validate_html_template(
    html_text: str,
    *,
    require_invoice_fields: bool = True,
    strict: bool | None = None,
) -> tuple[list[str], list[str]]:
    """Return (blocking_errors, non_blocking_warnings).

    When STRICT_TEMPLATE_VALIDATION is false (default), missing tokens or
    missing repeatable row blocks are downgraded to warnings so uploads succeed.
    """
    is_strict = get_app_settings().strict_template_validation if strict is None else bool(strict)
    found_tokens = set(TOKEN_RE.findall(html_text))
    missing_errors: list[str] = []
    warnings: list[str] = []

    if require_invoice_fields:
        def _record(strict_msg: str, warn_msg: str) -> None:
            if is_strict:
                missing_errors.append(strict_msg)
            else:
                warnings.append(warn_msg)

        if not ({"order_id", "order_number"} & found_tokens):
            _record(
                "Missing required token {{order_id}} (or {{order_number}}).",
                "{{order_id}} / {{order_number}} not found — order ID will not appear on the invoice.",
            )
        if "invoice_number" not in found_tokens:
            _record(
                "Missing required token {{invoice_number}}.",
                "{{invoice_number}} not found — invoice number will not appear on the invoice.",
            )
        if "customer_name" not in found_tokens:
            _record(
                "Missing required token {{customer_name}}.",
                "{{customer_name}} not found — customer name will not appear on the invoice.",
            )
        if "grand_total" not in found_tokens:
            _record(
                "Missing required token {{grand_total}}.",
                "{{grand_total}} not found — this value will not appear on the invoice.",
            )

        row_match = ROW_BLOCK_RE.search(html_text)
        if row_match is None:
            _record(
                "Missing repeatable line-item block: add data-mailnexa-row to the item row element (e.g. <tr data-mailnexa-row>...</tr>).",
                "Repeatable line-item block (<tr data-mailnexa-row>) not found — invoice will render without a line-item loop.",
            )
        else:
            row_tokens = set(TOKEN_RE.findall(row_match.group(0)))
            if not ({"item_name", "product_name", "item_description"} & row_tokens):
                _record(
                    "Repeatable row is missing {{item_name}} (or {{product_name}} / {{item_description}}).",
                    "Repeatable row is missing {{item_name}} (or {{product_name}} / {{item_description}}) — item names will not appear.",
                )
            if not ({"item_qty", "quantity", "item_quantity"} & row_tokens):
                _record(
                    "Repeatable row is missing {{item_qty}} (or {{quantity}} / {{item_quantity}}).",
                    "Repeatable row is missing {{item_qty}} (or {{quantity}} / {{item_quantity}}) — quantities will not appear.",
                )
            if not ({"item_unit_price", "unit_price"} & row_tokens):
                _record(
                    "Repeatable row is missing {{item_unit_price}} (or {{unit_price}}).",
                    "Repeatable row is missing {{item_unit_price}} (or {{unit_price}}) — unit prices will not appear.",
                )
            if not ({"item_total", "line_total", "item_amount"} & row_tokens):
                _record(
                    "Repeatable row is missing {{item_total}} (or {{line_total}} / {{item_amount}}).",
                    "Repeatable row is missing {{item_total}} (or {{line_total}} / {{item_amount}}) — line totals will not appear.",
                )

    for tok in sorted(found_tokens - ALL_KNOWN_TOKENS):
        warnings.append(
            f"Unknown placeholder '{{{{{tok}}}}}' is not a MailNexa field and will be stripped at render time."
        )

    return missing_errors, warnings


_ONES = (
    "",
    "One",
    "Two",
    "Three",
    "Four",
    "Five",
    "Six",
    "Seven",
    "Eight",
    "Nine",
    "Ten",
    "Eleven",
    "Twelve",
    "Thirteen",
    "Fourteen",
    "Fifteen",
    "Sixteen",
    "Seventeen",
    "Eighteen",
    "Nineteen",
)
_TENS = ("", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety")
_SCALES = ("", "Thousand", "Million", "Billion", "Trillion")

_CURRENCY_WORD_NAMES: dict[str, tuple[str, str, str, str]] = {
    "USD": ("US Dollar", "US Dollars", "Cent", "Cents"),
    "INR": ("Indian Rupee", "Indian Rupees", "Paise", "Paise"),
    "EUR": ("Euro", "Euros", "Cent", "Cents"),
    "GBP": ("Pound Sterling", "Pounds Sterling", "Pence", "Pence"),
    "CAD": ("Canadian Dollar", "Canadian Dollars", "Cent", "Cents"),
    "AUD": ("Australian Dollar", "Australian Dollars", "Cent", "Cents"),
    "SGD": ("Singapore Dollar", "Singapore Dollars", "Cent", "Cents"),
    "AED": ("UAE Dirham", "UAE Dirhams", "Fils", "Fils"),
}


def _int_to_words(n: int) -> str:
    if n == 0:
        return "Zero"

    def _chunk_to_words(chunk: int) -> str:
        parts: list[str] = []
        hundreds = chunk // 100
        rem = chunk % 100
        if hundreds:
            parts.append(f"{_ONES[hundreds]} Hundred")
        if rem >= 20:
            tens = rem // 10
            ones = rem % 10
            parts.append(_TENS[tens] + (f" {_ONES[ones]}" if ones else ""))
        elif rem > 0:
            parts.append(_ONES[rem])
        return " ".join(parts)

    groups: list[str] = []
    scale_idx = 0
    while n > 0 and scale_idx < len(_SCALES):
        chunk = n % 1000
        if chunk:
            words = _chunk_to_words(chunk)
            scale = _SCALES[scale_idx]
            groups.append(f"{words} {scale}".strip() if scale else words)
        n //= 1000
        scale_idx += 1
    return " ".join(reversed(groups))


def amount_to_words(amount: Decimal, currency: str) -> str:
    """Convert a monetary Decimal + currency code into English title-case words."""
    curr = (currency or "").strip().upper() or "USD"
    sing_major, plur_major, sing_minor, plur_minor = _CURRENCY_WORD_NAMES.get(
        curr, (curr, curr, "Cent", "Cents")
    )
    quantized = max(Decimal("0.00"), amount).quantize(Decimal("0.01"))
    whole = int(quantized)
    cents = int((quantized - Decimal(whole)) * 100)

    major_unit = sing_major if whole == 1 else plur_major
    result = f"{_int_to_words(whole)} {major_unit}"
    if cents > 0:
        minor_unit = sing_minor if cents == 1 else plur_minor
        result = f"{result} and {_int_to_words(cents)} {minor_unit}"
    return f"{result} Only"


def business_profile_from_settings(settings_row: object | None) -> dict[str, str]:
    """Extract US Business/Billing Profile fields from a BillingProfile, Settings ORM instance, or dict."""
    if settings_row is None:
        return {}
    if isinstance(settings_row, dict):
        return {k: str(v or "").strip() for k, v in settings_row.items()}

    tax_val = str(
        getattr(settings_row, "tax_id", None)
        or getattr(settings_row, "business_tax_id", None)
        or getattr(settings_row, "business_gstin", "")
        or ""
    ).strip()
    route_val = str(
        getattr(settings_row, "routing_number", None)
        or getattr(settings_row, "bank_ifsc", "")
        or ""
    ).strip()
    swift_val = str(getattr(settings_row, "swift_code", "") or "").strip()
    link_val = str(
        getattr(settings_row, "payment_link", None)
        or getattr(settings_row, "upi_id", "")
        or ""
    ).strip()

    return {
        "business_name": str(getattr(settings_row, "business_name", "") or "").strip(),
        "business_email": str(getattr(settings_row, "business_email", "") or "").strip(),
        "business_phone": str(getattr(settings_row, "business_phone", "") or "").strip(),
        "business_address": str(getattr(settings_row, "business_address", "") or "").strip(),
        "business_tax_id": tax_val,
        "business_gstin": tax_val,
        "payment_method": str(getattr(settings_row, "payment_method", "") or "").strip(),
        "bank_name": str(getattr(settings_row, "bank_name", "") or "").strip(),
        "bank_account_number": str(getattr(settings_row, "bank_account_number", "") or "").strip(),
        "routing_number": route_val,
        "bank_ifsc": route_val,
        "swift_code": swift_val,
        "payment_link": link_val,
        "upi_id": link_val,
        "payment_instructions": str(getattr(settings_row, "payment_instructions", "") or "").strip(),
        "default_tax_label": str(getattr(settings_row, "default_tax_label", "") or "").strip(),
    }


def resolve_business_profile(
    db: object,
    *,
    order: Order | None = None,
    settings_row: object | None = None,
    billing_profile_id: object | None = None,
) -> dict[str, str]:
    """Resolve effective US billing profile: explicit -> order override -> SMTP-connected -> default profile -> Settings."""
    from sqlalchemy import select
    from app.models.billing_profile import BillingProfile
    from app.models.smtp_account import SmtpAccount

    chosen: BillingProfile | None = None

    if billing_profile_id is not None:
        chosen = db.execute(select(BillingProfile).where(BillingProfile.id == billing_profile_id)).scalar_one_or_none()  # type: ignore[attr-defined]

    if chosen is None and order is not None:
        order_bp_id = getattr(order, "billing_profile_id", None)
        if order_bp_id is not None:
            chosen = getattr(order, "billing_profile", None) or db.execute(  # type: ignore[attr-defined]
                select(BillingProfile).where(BillingProfile.id == order_bp_id)
            ).scalar_one_or_none()

    if chosen is None and order is not None:
        smtp_acct = getattr(order, "smtp_account", None)
        smtp_acct_id = getattr(order, "smtp_account_id", None)
        if smtp_acct is None and smtp_acct_id is not None:
            smtp_acct = db.execute(select(SmtpAccount).where(SmtpAccount.id == smtp_acct_id)).scalar_one_or_none()  # type: ignore[attr-defined]
        if smtp_acct is not None and getattr(smtp_acct, "billing_profile_id", None) is not None:
            chosen = getattr(smtp_acct, "billing_profile", None) or db.execute(  # type: ignore[attr-defined]
                select(BillingProfile).where(BillingProfile.id == smtp_acct.billing_profile_id)
            ).scalar_one_or_none()

    if chosen is None:
        chosen = db.execute(  # type: ignore[attr-defined]
            select(BillingProfile).where(BillingProfile.is_default.is_(True))
        ).scalars().first()

    if chosen is not None:
        return business_profile_from_settings(chosen)

    return business_profile_from_settings(settings_row)


def build_token_values(
    order: Order,
    invoice: Invoice,
    *,
    sender_name: str | None = None,
    sender_email: str | None = None,
    business_profile: dict[str, str] | None = None,
) -> dict[str, str]:
    biz = business_profile or {}
    currency = _non_empty_str(
        getattr(invoice, "currency", None) or getattr(order, "currency", None),
        TOKEN_DEFAULTS["currency"],
    ).upper()
    invoice_number = _non_empty_str(getattr(invoice, "invoice_number", None), TOKEN_DEFAULTS["invoice_number"])
    order_number = _non_empty_str(getattr(order, "order_number", None), invoice_number)
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    issued_at = getattr(invoice, "issued_at", None)
    issued = issued_at.strftime("%Y-%m-%d") if issued_at else today_str
    order_date_val = getattr(order, "order_date", None)
    order_date = order_date_val.isoformat() if order_date_val else TOKEN_DEFAULTS["order_date"]

    cust = getattr(order, "customer", None)
    cust_name = _non_empty_str(getattr(cust, "name", None) if cust else None, TOKEN_DEFAULTS["customer_name"])
    cust_email = _non_empty_str(getattr(cust, "email", None) if cust else None, TOKEN_DEFAULTS["customer_email"])
    cust_addr = _non_empty_str(getattr(cust, "address", None) if cust else None, TOKEN_DEFAULTS["customer_address"])
    cust_company = _non_empty_str(
        getattr(order, "customer_company", None) or (getattr(cust, "company", None) if cust else None),
        TOKEN_DEFAULTS["customer_company"],
    )
    cust_gstin = _non_empty_str(
        getattr(order, "customer_gstin", None) or (getattr(cust, "gstin", None) if cust else None),
        TOKEN_DEFAULTS["customer_gstin"],
    )
    cust_phone = _non_empty_str(
        getattr(order, "customer_phone", None) or (getattr(cust, "phone", None) if cust else None),
        TOKEN_DEFAULTS["customer_phone"],
    )

    subtotal_amt = _safe_decimal(getattr(invoice, "subtotal", None), Decimal("0.00"))
    tax_amt = _safe_decimal(getattr(invoice, "tax", None), Decimal("0.00"))
    discount_amt = _safe_decimal(getattr(invoice, "discount", None), Decimal("0.00"))
    shipping_amt = _safe_decimal(getattr(invoice, "shipping", None), Decimal("0.00"))
    grand_total_amt = _safe_decimal(getattr(invoice, "grand_total", None), Decimal("0.00"))

    tax_formatted = _format_money(tax_amt, currency)
    discount_str = (
        f"-{_format_money(discount_amt, currency)}"
        if discount_amt > Decimal("0.00")
        else _format_money(Decimal("0.00"), currency)
    )

    tax_id_val = _non_empty_str(
        biz.get("business_tax_id") or biz.get("business_gstin"),
        TOKEN_DEFAULTS["business_tax_id"],
    )
    route_val = _non_empty_str(
        biz.get("routing_number") or biz.get("bank_routing_number") or biz.get("bank_ifsc"),
        TOKEN_DEFAULTS["routing_number"],
    )
    swift_val = _non_empty_str(
        biz.get("swift_code") or biz.get("bank_swift_code"),
        TOKEN_DEFAULTS["swift_code"],
    )
    pay_link_val = _non_empty_str(
        biz.get("payment_link") or biz.get("payment_url") or biz.get("zelle_id") or biz.get("upi_id"),
        TOKEN_DEFAULTS["payment_link"],
    )
    place_val = _non_empty_str(
        getattr(order, "place_of_supply", None), TOKEN_DEFAULTS["place_of_supply"]
    )
    order_tax_label = (getattr(order, "tax_label", None) or "").strip()
    if order_tax_label and order_tax_label != "Tax":
        eff_tax_label = order_tax_label
    elif biz.get("default_tax_label"):
        eff_tax_label = biz["default_tax_label"]
    else:
        eff_tax_label = order_tax_label or TOKEN_DEFAULTS["tax_label"]

    return {
        "order_id": order_number,
        "order_number": order_number,
        "invoice_number": invoice_number,
        "invoice_id": _non_empty_str(
            getattr(order, "external_invoice_id", None), TOKEN_DEFAULTS["invoice_id"]
        ),
        "invoice_version": f"v{getattr(invoice, 'version', 1) or 1}",
        "invoice_date": issued,
        "issued_date": issued,
        "order_date": order_date,
        "due_date": _non_empty_str(getattr(order, "due_date", None), TOKEN_DEFAULTS["due_date"]),
        "invoice_status": _non_empty_str(
            getattr(order, "invoice_status", None), TOKEN_DEFAULTS["invoice_status"]
        ),
        "customer_name": cust_name,
        "customer_email": cust_email,
        "customer_address": cust_addr,
        "customer_company": cust_company,
        "customer_tax_id": cust_gstin,
        "customer_ein": cust_gstin,
        "customer_gstin": cust_gstin,
        "customer_phone": cust_phone,
        "business_name": _non_empty_str(biz.get("business_name") or sender_name, TOKEN_DEFAULTS["business_name"]),
        "business_email": _non_empty_str(biz.get("business_email") or sender_email, TOKEN_DEFAULTS["business_email"]),
        "business_phone": _non_empty_str(biz.get("business_phone"), TOKEN_DEFAULTS["business_phone"]),
        "business_address": _non_empty_str(biz.get("business_address"), TOKEN_DEFAULTS["business_address"]),
        "business_tax_id": tax_id_val,
        "business_ein": tax_id_val,
        "business_gstin": tax_id_val,
        "payment_method": _non_empty_str(biz.get("payment_method"), TOKEN_DEFAULTS["payment_method"]),
        "bank_name": _non_empty_str(biz.get("bank_name"), TOKEN_DEFAULTS["bank_name"]),
        "bank_account_number": _non_empty_str(
            biz.get("bank_account_number"), TOKEN_DEFAULTS["bank_account_number"]
        ),
        "routing_number": route_val,
        "bank_routing_number": route_val,
        "bank_ifsc": route_val,
        "swift_code": swift_val,
        "bank_swift_code": swift_val,
        "payment_link": pay_link_val,
        "payment_url": pay_link_val,
        "zelle_id": pay_link_val,
        "upi_id": pay_link_val,
        "payment_instructions": _non_empty_str(
            biz.get("payment_instructions"), TOKEN_DEFAULTS["payment_instructions"]
        ),
        "po_number": _non_empty_str(getattr(order, "po_number", None), TOKEN_DEFAULTS["po_number"]),
        "payment_terms": _non_empty_str(
            getattr(order, "payment_terms", None), TOKEN_DEFAULTS["payment_terms"]
        ),
        "service_period": _non_empty_str(
            getattr(order, "service_period", None), TOKEN_DEFAULTS["service_period"]
        ),
        "state_of_supply": place_val,
        "place_of_supply": place_val,
        "invoice_notes": _non_empty_str(
            getattr(order, "invoice_notes", None), TOKEN_DEFAULTS["invoice_notes"]
        ),
        "tax_label": eff_tax_label,
        "subtotal": _format_money(subtotal_amt, currency),
        "tax": tax_formatted,
        "tax_total": tax_formatted,
        "discount": discount_str,
        "shipping": _format_money(shipping_amt, currency),
        "grand_total": _format_money(grand_total_amt, currency),
        "amount_in_words": amount_to_words(grand_total_amt, currency),
        "currency": currency,
        "source_order_reference": _non_empty_str(
            getattr(order, "source_order_reference", None), TOKEN_DEFAULTS["source_order_reference"]
        ),
    }


def _replace_tokens(text: str, values: dict[str, str], *, escape_html: bool) -> str:
    def _sub(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            return match.group(0)
        val = values[key]
        if not escape_html:
            return val
        escaped = html_lib.escape(val, quote=True)
        if key in ("customer_address", "business_address", "invoice_notes", "payment_instructions"):
            escaped = escaped.replace("\n", "<br>")
        return escaped

    return TOKEN_RE.sub(_sub, text)


def _strip_unresolved_placeholders(text: str) -> str:
    return UNRESOLVED_TOKEN_RE.sub("", text)


_TAG_SCAN_RE = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9:-]*)([^>]*)>")
_OPTIONAL_ATTR_RE = re.compile(r"\bdata-mailnexa-optional\b", re.IGNORECASE)
_VOID_HTML_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}


def _find_optional_element_spans(html_text: str) -> list[tuple[int, int]]:
    """Find balanced [start, end) spans for elements bearing data-mailnexa-optional."""
    spans: list[tuple[int, int]] = []
    tags = list(_TAG_SCAN_RE.finditer(html_text))
    for i, m in enumerate(tags):
        is_close = bool(m.group(1))
        tag_name = m.group(2).lower()
        attrs = m.group(3)
        if is_close or not _OPTIONAL_ATTR_RE.search(attrs):
            continue
        if attrs.rstrip().endswith("/") or tag_name in _VOID_HTML_TAGS:
            spans.append((m.start(), m.end()))
            continue
        depth = 1
        end_pos: int | None = None
        for j in range(i + 1, len(tags)):
            m2 = tags[j]
            if m2.group(2).lower() != tag_name:
                continue
            if m2.group(1):
                depth -= 1
                if depth == 0:
                    end_pos = m2.end()
                    break
            elif not m2.group(3).rstrip().endswith("/"):
                depth += 1
        if end_pos is not None:
            spans.append((m.start(), end_pos))
    return spans


def _collapse_optional_blocks(html_text: str, values: dict[str, str]) -> str:
    """Remove elements with data-mailnexa-optional when every {{token}} inside resolves empty."""
    if not _OPTIONAL_ATTR_RE.search(html_text):
        return html_text

    current = html_text
    # Iterate innermost-first so nested optional lines collapse cleanly before parent optional blocks.
    for _ in range(32):
        spans = _find_optional_element_spans(current)
        if not spans:
            break
        removable: tuple[int, int] | None = None
        # Smallest span first evaluates innermost nested optional elements before outer containers.
        for start, end in sorted(spans, key=lambda pair: (pair[1] - pair[0], pair[0])):
            snippet = current[start:end]
            tokens = TOKEN_RE.findall(snippet)
            if tokens and all(not (values.get(tok, "") or "").strip() for tok in tokens):
                removable = (start, end)
                break
        if removable is None:
            break
        start, end = removable
        current = current[:start] + current[end:]
    return current


def _item_row_values(
    item: object | None,
    top_values: dict[str, str],
    currency: str,
    *,
    index: int = 1,
) -> dict[str, str]:
    if item is None:
        item_name = TOKEN_DEFAULTS["item_name"]
        qty = Decimal("1")
        unit_price = Decimal("0.00")
        line_total = Decimal("0.00")
        item_details = ""
        item_hsn_sac = ""
        item_tax_rate = ""
    else:
        item_name = _non_empty_str(getattr(item, "product_name", None), TOKEN_DEFAULTS["item_name"])
        qty = _safe_decimal(getattr(item, "quantity", None), Decimal("1"))
        unit_price = _safe_decimal(getattr(item, "unit_price", None), Decimal("0.00"))
        line_total_raw = getattr(item, "line_total", None)
        if line_total_raw is None or (isinstance(line_total_raw, str) and not line_total_raw.strip()):
            line_total = (qty * unit_price).quantize(Decimal("0.01"))
        else:
            line_total = _safe_decimal(line_total_raw, Decimal("0.00"))
        item_details = _non_empty_str(getattr(item, "item_details", None), TOKEN_DEFAULTS["item_details"])
        item_hsn_sac = _non_empty_str(getattr(item, "item_hsn_sac", None), TOKEN_DEFAULTS["item_hsn_sac"])
        item_tax_rate = _non_empty_str(getattr(item, "item_tax_rate", None), TOKEN_DEFAULTS["item_tax_rate"])

    qty_str = _format_qty(qty)
    unit_str = _format_money(unit_price, currency)
    total_str = _format_money(line_total, currency)

    return {
        **top_values,
        "item_index": str(index),
        "item_name": item_name,
        "product_name": item_name,
        "item_description": item_name,
        "item_details": item_details,
        "item_sku": item_hsn_sac,
        "item_code": item_hsn_sac,
        "item_hsn_sac": item_hsn_sac,
        "item_tax_rate": item_tax_rate,
        "item_qty": qty_str,
        "quantity": qty_str,
        "item_quantity": qty_str,
        "item_unit_price": unit_str,
        "unit_price": unit_str,
        "item_total": total_str,
        "line_total": total_str,
        "item_amount": total_str,
    }


def render_html_template(
    html_text: str,
    order: Order,
    invoice: Invoice,
    *,
    sender_name: str = "",
    sender_email: str = "",
    business_profile: dict[str, str] | None = None,
    escape_html: bool = True,
) -> str:
    """Fill dynamic tokens, collapse empty data-mailnexa-optional blocks, and strip unresolved placeholders."""
    top_values = build_token_values(
        order,
        invoice,
        sender_name=sender_name,
        sender_email=sender_email,
        business_profile=business_profile,
    )
    currency = top_values["currency"]
    items = list(getattr(order, "items", None) or [])

    def _expand_row_block(match: re.Match[str]) -> str:
        block_template = match.group(0)
        row_items: list[object | None] = list(items) if items else [None]
        rendered_rows: list[str] = []
        for idx, item in enumerate(row_items, start=1):
            row_vals = _item_row_values(item, top_values, currency, index=idx)
            collapsed_row = _collapse_optional_blocks(block_template, row_vals)
            rendered_rows.append(_replace_tokens(collapsed_row, row_vals, escape_html=escape_html))
        return "\n".join(rendered_rows)

    expanded = ROW_BLOCK_RE.sub(_expand_row_block, html_text)
    collapsed = _collapse_optional_blocks(expanded, top_values)
    rendered = _replace_tokens(collapsed, top_values, escape_html=escape_html)
    return _strip_unresolved_placeholders(rendered)


def _find_browser_executable() -> str | None:
    env_path = os.getenv("MAILNEXA_CHROMIUM_PATH", "").strip()
    if env_path and Path(env_path).exists():
        return env_path
    for cand in BROWSER_CANDIDATE_PATHS:
        if Path(cand).exists():
            return cand
    return None


def _launch_chromium(p):
    launch_kwargs: dict = {
        "headless": True,
        "args": [
            "--no-sandbox",
            "--disable-setuid-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
        ],
    }
    try:
        return p.chromium.launch(**launch_kwargs), "playwright-chromium"
    except Exception as primary_exc:
        exe = _find_browser_executable()
        if not exe:
            raise TemplateRenderError(
                f"Headless Chromium renderer is unavailable ({primary_exc}). "
                "Install Chromium via `playwright install --with-deps chromium` or set MAILNEXA_CHROMIUM_PATH."
            ) from primary_exc
        try:
            return p.chromium.launch(executable_path=exe, **launch_kwargs), exe
        except Exception as fallback_exc:
            raise TemplateRenderError(
                f"Failed to launch Chromium executable at {exe}: {fallback_exc}"
            ) from fallback_exc


def _render_html_sync_in_thread(html_content: str) -> bytes:
    with sync_playwright() as p:
        browser, _ = _launch_chromium(p)
        try:
            page = browser.new_page()
            page.set_content(html_content, wait_until="load", timeout=15000)
            pdf_bytes = page.pdf(format="Letter", print_background=True)
            if not pdf_bytes or not pdf_bytes.startswith(b"%PDF"):
                raise TemplateRenderError("Headless Chromium returned empty or invalid PDF bytes.")
            return pdf_bytes
        except TemplateRenderError:
            raise
        except Exception as exc:
            raise TemplateRenderError(f"HTML-to-PDF rendering failed: {exc}") from exc
        finally:
            browser.close()


def html_to_pdf_bytes(html_content: str) -> bytes:
    """Render an HTML string to PDF bytes via headless Chromium without modifying the markup."""
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(_render_html_sync_in_thread, html_content).result()
    except TemplateRenderError:
        raise
    except Exception as exc:
        raise TemplateRenderError(f"HTML-to-PDF renderer failed: {exc}") from exc


def pdf_bytes_to_image_pdf_bytes(pdf_bytes: bytes, *, dpi: int = 200) -> bytes:
    """Rasterize every page of a PDF to 200 DPI images and wrap into a non-selectable image PDF."""
    if not pdf_bytes or not pdf_bytes.startswith(b"%PDF"):
        raise TemplateRenderError("Cannot rasterize to pdf_image: input is not a valid PDF.")
    try:
        doc = pdfium.PdfDocument(pdf_bytes)
    except Exception as exc:
        raise TemplateRenderError(f"Failed to open PDF for 200 DPI rasterization: {exc}") from exc

    out_buf = io.BytesIO()
    c = canvas.Canvas(out_buf)
    scale = dpi / 72.0

    try:
        if len(doc) == 0:
            raise TemplateRenderError("Cannot rasterize an empty PDF document.")
        for idx in range(len(doc)):
            page = doc[idx]
            w_pt, h_pt = page.get_size()
            bitmap = page.render(scale=scale)
            pil_img = bitmap.to_pil().convert("RGB")

            img_buf = io.BytesIO()
            pil_img.save(img_buf, format="PNG")
            img_buf.seek(0)

            c.setPageSize((w_pt, h_pt))
            c.drawImage(ImageReader(img_buf), 0, 0, width=w_pt, height=h_pt)
            c.showPage()
    except TemplateRenderError:
        raise
    except Exception as exc:
        raise TemplateRenderError(f"200 DPI pdf_image rasterization failed: {exc}") from exc
    finally:
        doc.close()

    c.save()
    result = out_buf.getvalue()
    if not result.startswith(b"%PDF"):
        raise TemplateRenderError("Rasterized pdf_image output was invalid.")
    return result


def render_pdf_first_page_png(pdf_bytes: bytes, *, dpi: int = 150) -> bytes:
    """Render page 1 of a PDF to PNG bytes for optional inline email embedding."""
    try:
        doc = pdfium.PdfDocument(pdf_bytes)
    except Exception as exc:
        raise TemplateRenderError(f"Failed to open PDF for inline PNG preview: {exc}") from exc
    try:
        if len(doc) == 0:
            raise TemplateRenderError("PDF has no pages.")
        page = doc[0]
        bitmap = page.render(scale=dpi / 72.0)
        pil_img = bitmap.to_pil().convert("RGB")
        buf = io.BytesIO()
        pil_img.save(buf, format="PNG")
        return buf.getvalue()
    finally:
        doc.close()


def _probe_renderer_once() -> dict:
    checked_at = datetime.now(timezone.utc)
    browser_path = _find_browser_executable()
    html_ok = False
    image_ok = False
    detail_parts: list[str] = []

    def _run_probe() -> tuple[str, bytes]:
        with sync_playwright() as p:
            browser, used_engine = _launch_chromium(p)
            try:
                page = browser.new_page()
                page.set_content(
                    "<!doctype html><html><body><p>MailNexa renderer check</p></body></html>",
                    wait_until="load",
                    timeout=15000,
                )
                return used_engine, page.pdf(format="Letter", print_background=True)
            finally:
                browser.close()

    used_engine = browser_path or "playwright-chromium"
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            used_engine, sample_pdf = pool.submit(_run_probe).result()
        if sample_pdf.startswith(b"%PDF") and len(sample_pdf) > 100:
            html_ok = True
            detail_parts.append(f"HTML->PDF ready ({used_engine})")
        else:
            detail_parts.append("HTML->PDF returned empty/invalid output")
    except Exception as exc:
        detail_parts.append(f"HTML->PDF error: {exc}")
        sample_pdf = b""

    if html_ok:
        try:
            img_pdf = pdf_bytes_to_image_pdf_bytes(sample_pdf, dpi=200)
            if img_pdf.startswith(b"%PDF") and len(img_pdf) > 100:
                image_ok = True
                detail_parts.append("pdf_image (200 DPI) ready")
            else:
                detail_parts.append("pdf_image rasterization returned invalid output")
        except Exception as exc:
            detail_parts.append(f"pdf_image error: {exc}")

    return {
        "available": bool(html_ok and image_ok),
        "html_pdf_ok": html_ok,
        "pdf_image_ok": image_ok,
        "engine": str(used_engine),
        "detail": "; ".join(detail_parts),
        "checked_at": checked_at,
    }


def check_renderer_health(*, force: bool = False) -> dict:
    """Verify HTML->PDF Chromium + 200 DPI pdf_image renderer availability (cached unless forced)."""
    global _RENDERER_HEALTH_CACHE
    if force or _RENDERER_HEALTH_CACHE is None:
        _RENDERER_HEALTH_CACHE = _probe_renderer_once()
    return dict(_RENDERER_HEALTH_CACHE)
