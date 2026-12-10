from __future__ import annotations

import io
import shutil
import time
from decimal import Decimal
from pathlib import Path

from PIL import Image, ImageDraw
from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.units import inch
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle

from app.models.invoice import Invoice
from app.models.order import Order


def _format_money(amount: Decimal, currency: str) -> str:
    return f"{currency} {amount:,.2f}"


def _format_qty(qty: Decimal) -> str:
    normalized = qty.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _build_brand_badge() -> ImageReader:
    """Render a minimal crisp badge with Pillow for the PDF invoice header."""
    img = Image.new("RGB", (96, 96), color=(15, 23, 42))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 95, 14], fill=(37, 99, 235))
    draw.rectangle([18, 34, 78, 42], fill=(248, 250, 252))
    draw.rectangle([18, 52, 62, 60], fill=(148, 163, 184))
    draw.rectangle([18, 70, 48, 78], fill=(37, 99, 235))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return ImageReader(buf)


def generate_invoice_pdf_bytes(
    order: Order,
    invoice: Invoice,
    *,
    sender_name: str,
    sender_email: str,
    business_profile: dict[str, str] | None = None,
) -> bytes:
    """Render the clean default invoice PDF strictly in memory, omitting any empty optional fields."""
    buffer = io.BytesIO()
    width, height = LETTER
    c = canvas.Canvas(buffer, pagesize=LETTER)
    c.setTitle(f"Invoice {invoice.invoice_number}")

    margin = 0.7 * inch
    usable_width = width - (2 * margin)
    biz = business_profile or {}

    # Top accent bar
    c.setFillColor(colors.HexColor("#2563EB"))
    c.rect(0, height - 10, width, 10, stroke=0, fill=1)

    # Header: brand badge + optional seller business info on left (omit empty fields)
    badge = _build_brand_badge()
    c.drawImage(badge, margin, height - 1.25 * inch, width=40, height=40, mask="auto")

    biz_name = (biz.get("business_name") or sender_name or "").strip()
    biz_email = (biz.get("business_email") or sender_email or "").strip()
    biz_phone = (biz.get("business_phone") or "").strip()
    biz_tax_id = (biz.get("business_tax_id") or biz.get("business_gstin") or "").strip()
    biz_addr = (biz.get("business_address") or "").strip()

    left_y = height - 0.92 * inch
    if biz_name:
        c.setFillColor(colors.HexColor("#0F172A"))
        c.setFont("Helvetica-Bold", 15)
        c.drawString(margin + 52, left_y, biz_name[:48])
        left_y -= 15

    c.setFillColor(colors.HexColor("#475569"))
    c.setFont("Helvetica", 9.0)
    if biz_email:
        c.drawString(margin + 52, left_y, biz_email[:60])
        left_y -= 12
    if biz_phone:
        c.drawString(margin + 52, left_y, f"Phone: {biz_phone[:45]}")
        left_y -= 12
    if biz_tax_id:
        c.drawString(margin + 52, left_y, f"EIN / Tax ID: {biz_tax_id[:45]}")
        left_y -= 12
    if biz_addr:
        for addr_line in [ln.strip() for ln in biz_addr.splitlines() if ln.strip()][:3]:
            c.drawString(margin + 52, left_y, addr_line[:60])
            left_y -= 12

    c.setFillColor(colors.HexColor("#0F172A"))
    c.setFont("Helvetica-Bold", 22)
    c.drawRightString(width - margin, height - 0.95 * inch, "INVOICE")

    c.setFont("Helvetica", 9.5)
    c.setFillColor(colors.HexColor("#475569"))
    issue_str = invoice.issued_at.strftime("%Y-%m-%d")
    inv_ver = getattr(invoice, "version", 1) or 1
    inv_label = f"{invoice.invoice_number} (v{inv_ver})" if inv_ver > 1 else invoice.invoice_number
    c.drawRightString(width - margin, height - 1.18 * inch, f"Invoice No: {inv_label}")
    c.drawRightString(width - margin, height - 1.35 * inch, f"Order ID: {order.order_number or invoice.invoice_number}")
    c.drawRightString(width - margin, height - 1.52 * inch, f"Issued: {issue_str}")

    divider_y = min(left_y - 8, height - 1.75 * inch)
    # Divider
    c.setStrokeColor(colors.HexColor("#E2E8F0"))
    c.setLineWidth(1)
    c.line(margin, divider_y, width - margin, divider_y)

    # Bill To & Order Details (omit empty fields)
    section_top = divider_y - 22
    c.setFillColor(colors.HexColor("#64748B"))
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(margin, section_top, "BILL TO")
    c.drawString(width / 2 + 10, section_top, "ORDER DETAILS")

    curr = (order.currency or invoice.currency or "USD").strip().upper() or "USD"
    cust = order.customer
    cust_name = ((cust.name if cust else "") or "").strip() or "Customer"
    cust_company = (getattr(order, "customer_company", None) or (getattr(cust, "company", None) if cust else "") or "").strip()
    cust_email = ((cust.email if cust else "") or "").strip()
    cust_phone = (getattr(order, "customer_phone", None) or (getattr(cust, "phone", None) if cust else "") or "").strip()
    cust_tax_id = (getattr(order, "customer_gstin", None) or (getattr(cust, "gstin", None) if cust else "") or "").strip()
    cust_addr = ((cust.address if cust else "") or "").strip()

    bill_y = section_top - 16
    c.setFillColor(colors.HexColor("#0F172A"))
    c.setFont("Helvetica-Bold", 11)
    c.drawString(margin, bill_y, cust_name[:60])
    bill_y -= 14

    c.setFont("Helvetica", 9.5)
    c.setFillColor(colors.HexColor("#334155"))
    if cust_company:
        c.drawString(margin, bill_y, cust_company[:60])
        bill_y -= 13
    if cust_email:
        c.drawString(margin, bill_y, cust_email[:65])
        bill_y -= 13
    if cust_phone:
        c.drawString(margin, bill_y, f"Phone: {cust_phone[:50]}")
        bill_y -= 13
    if cust_tax_id:
        c.drawString(margin, bill_y, f"Tax ID / EIN: {cust_tax_id[:50]}")
        bill_y -= 13
    if cust_addr:
        for line in [ln.strip() for ln in cust_addr.splitlines() if ln.strip()][:4]:
            c.drawString(margin, bill_y, line[:70])
            bill_y -= 13

    details_y = section_top - 16
    detail_pairs: list[tuple[str, str]] = [("Currency", curr)]
    if order.source_order_reference:
        detail_pairs.append(("Reference", order.source_order_reference.strip()[:40]))
    if order.order_date:
        detail_pairs.append(("Order Date", order.order_date.isoformat()))
    if getattr(order, "po_number", None) and str(order.po_number).strip():
        detail_pairs.append(("PO Number", str(order.po_number).strip()[:40]))
    if getattr(order, "payment_terms", None) and str(order.payment_terms).strip():
        detail_pairs.append(("Terms", str(order.payment_terms).strip()[:40]))
    if getattr(order, "due_date", None) and str(order.due_date).strip():
        detail_pairs.append(("Due Date", str(order.due_date).strip()[:30]))
    if getattr(order, "place_of_supply", None) and str(order.place_of_supply).strip():
        detail_pairs.append(("State", str(order.place_of_supply).strip()[:30]))

    for d_label, d_val in detail_pairs:
        c.drawString(width / 2 + 10, details_y, f"{d_label}: {d_val}")
        details_y -= 13

    # Line items table
    table_top = min(bill_y, details_y) - 18
    rows = [["Item", "Qty", "Unit Price", "Line Total"]]
    items_list = list(order.items or [])
    if not items_list:
        rows.append(["Item", "1", _format_money(Decimal("0.00"), curr), _format_money(Decimal("0.00"), curr)])
    else:
        for item in items_list:
            rows.append(
                [
                    ((item.product_name or "").strip() or "Item")[:64],
                    _format_qty(item.quantity if item.quantity is not None else Decimal("1")),
                    _format_money(item.unit_price if item.unit_price is not None else Decimal("0.00"), curr),
                    _format_money(item.line_total if item.line_total is not None else Decimal("0.00"), curr),
                ]
            )

    col_widths = [usable_width * 0.48, usable_width * 0.12, usable_width * 0.20, usable_width * 0.20]
    table = Table(rows, colWidths=col_widths, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F1F5F9")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#0F172A")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 9),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 1), (-1, -1), 9),
                ("TEXTCOLOR", (0, 1), (-1, -1), colors.HexColor("#1E293B")),
                ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                ("ALIGN", (0, 0), (0, -1), "LEFT"),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("LINEBELOW", (0, 0), (-1, 0), 1, colors.HexColor("#CBD5E1")),
                ("LINEBELOW", (0, 1), (-1, -1), 0.5, colors.HexColor("#E2E8F0")),
            ]
        )
    )
    _, table_height = table.wrapOn(c, usable_width, height)
    table_y = table_top - table_height
    table.drawOn(c, margin, table_y)

    # Totals summary aligned right (omit zero Tax / Discount / Shipping)
    summary_y = table_y - 24
    label_x = width - margin - 2.2 * inch
    value_x = width - margin

    eff_tax_label = (
        (getattr(order, "tax_label", None) or "").strip()
        if (getattr(order, "tax_label", None) or "").strip() not in ("", "Tax")
        else (biz.get("default_tax_label") or "").strip() or "Tax"
    )

    summary_lines: list[tuple[str, str]] = [
        ("Subtotal", _format_money(invoice.subtotal, curr)),
    ]
    if (invoice.tax or Decimal("0.00")) > Decimal("0.00"):
        summary_lines.append((eff_tax_label[:24], _format_money(invoice.tax, curr)))
    if (invoice.discount or Decimal("0.00")) > Decimal("0.00"):
        summary_lines.append(("Discount", f"-{_format_money(invoice.discount, curr)}"))
    if (invoice.shipping or Decimal("0.00")) > Decimal("0.00"):
        summary_lines.append(("Shipping", _format_money(invoice.shipping, curr)))

    for label, val in summary_lines:
        c.setFont("Helvetica", 9.5)
        c.setFillColor(colors.HexColor("#475569"))
        c.drawString(label_x, summary_y, label)
        c.setFillColor(colors.HexColor("#0F172A"))
        c.drawRightString(value_x, summary_y, val)
        summary_y -= 16

    c.setStrokeColor(colors.HexColor("#CBD5E1"))
    c.line(label_x, summary_y + 6, value_x, summary_y + 6)
    summary_y -= 8
    c.setFont("Helvetica-Bold", 11.5)
    c.setFillColor(colors.HexColor("#0F172A"))
    c.drawString(label_x, summary_y, "Grand Total")
    c.drawRightString(value_x, summary_y, _format_money(invoice.grand_total, curr))

    # Optional business payment / remittance details (only non-empty fields rendered)
    payment_lines: list[tuple[str, str]] = []
    for p_label, p_val in [
        ("Payment Method", biz.get("payment_method")),
        ("Bank", biz.get("bank_name")),
        ("Routing (ABA)", biz.get("routing_number") or biz.get("bank_routing_number") or biz.get("bank_ifsc")),
        ("Account", biz.get("bank_account_number")),
        ("SWIFT", biz.get("swift_code") or biz.get("bank_swift_code")),
        ("Pay Online", biz.get("payment_link") or biz.get("payment_url") or biz.get("zelle_id") or biz.get("upi_id")),
        ("Notes", biz.get("payment_instructions")),
    ]:
        cleaned = (p_val or "").strip()
        if cleaned:
            payment_lines.append((p_label, cleaned))

    if payment_lines:
        pay_y = max(1.0 * inch + (len(payment_lines) * 12), min(summary_y - 26, table_y - 24))
        if pay_y >= 1.0 * inch:
            c.setFillColor(colors.HexColor("#64748B"))
            c.setFont("Helvetica-Bold", 8.5)
            c.drawString(margin, pay_y, "PAYMENT DETAILS")
            pay_y -= 13
            c.setFont("Helvetica", 8.5)
            c.setFillColor(colors.HexColor("#334155"))
            for p_label, p_val in payment_lines[:6]:
                if pay_y < 0.85 * inch:
                    break
                c.drawString(margin, pay_y, f"{p_label}: {p_val[:72]}")
                pay_y -= 12

    # Footer
    c.setFont("Helvetica", 8.5)
    c.setFillColor(colors.HexColor("#64748B"))
    c.drawString(margin, 0.65 * inch, "Generated by MailNexa (ephemeral invoice — not stored on server).")

    c.showPage()
    c.save()
    return buffer.getvalue()


def generate_invoice_pdf_to_temp(
    order: Order,
    invoice: Invoice,
    *,
    sender_name: str,
    sender_email: str,
    base_temp_dir: Path,
    job_id: str,
) -> tuple[Path, Path]:
    """Generate PDF into a temporary per-job directory. Returns (job_dir, pdf_path)."""
    job_dir = (base_temp_dir / job_id).resolve()
    job_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = job_dir / f"{invoice.invoice_number}.pdf"
    pdf_bytes = generate_invoice_pdf_bytes(
        order,
        invoice,
        sender_name=sender_name,
        sender_email=sender_email,
    )
    pdf_path.write_bytes(pdf_bytes)
    return job_dir, pdf_path


def cleanup_job_temp_dir(job_dir: Path | None) -> None:
    if job_dir is None:
        return
    try:
        if job_dir.exists():
            shutil.rmtree(job_dir, ignore_errors=True)
    except OSError:
        pass


def sweep_stale_temp_invoices(
    base_temp_dir: Path,
    *,
    max_age_seconds: int = 3600,
    wipe_all: bool = False,
) -> int:
    """Remove leftover temp invoice files/directories on startup or older than max_age_seconds."""
    if not base_temp_dir.exists():
        return 0
    now = time.time()
    removed = 0
    for entry in base_temp_dir.iterdir():
        try:
            age = now - entry.stat().st_mtime
            if wipe_all or age >= max_age_seconds:
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed
