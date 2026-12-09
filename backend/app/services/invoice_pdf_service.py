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
) -> bytes:
    """Render the clean Stage 1 invoice PDF strictly in memory."""
    buffer = io.BytesIO()
    width, height = LETTER
    c = canvas.Canvas(buffer, pagesize=LETTER)
    c.setTitle(f"Invoice {invoice.invoice_number}")

    margin = 0.7 * inch
    usable_width = width - (2 * margin)

    # Top accent bar
    c.setFillColor(colors.HexColor("#2563EB"))
    c.rect(0, height - 10, width, 10, stroke=0, fill=1)

    # Header: brand badge + sender info on left, INVOICE title on right
    badge = _build_brand_badge()
    c.drawImage(badge, margin, height - 1.25 * inch, width=40, height=40, mask="auto")

    c.setFillColor(colors.HexColor("#0F172A"))
    c.setFont("Helvetica-Bold", 15)
    c.drawString(margin + 52, height - 0.92 * inch, (sender_name or "")[:48])
    c.setFillColor(colors.HexColor("#475569"))
    c.setFont("Helvetica", 9.5)
    c.drawString(margin + 52, height - 1.12 * inch, sender_email or "")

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

    # Divider
    c.setStrokeColor(colors.HexColor("#E2E8F0"))
    c.setLineWidth(1)
    c.line(margin, height - 1.75 * inch, width - margin, height - 1.75 * inch)

    # Bill To & Order Details
    y_cursor = height - 2.05 * inch
    c.setFillColor(colors.HexColor("#64748B"))
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(margin, y_cursor, "BILL TO")
    c.drawString(width / 2 + 10, y_cursor, "ORDER DETAILS")

    y_cursor -= 16
    curr = (order.currency or invoice.currency or "USD").strip().upper() or "USD"
    cust_name = (order.customer.name or "").strip() if order.customer else ""
    cust_name = cust_name or "Customer"
    cust_email = (order.customer.email or "").strip() if order.customer else ""
    c.setFillColor(colors.HexColor("#0F172A"))
    c.setFont("Helvetica-Bold", 11)
    c.drawString(margin, y_cursor, cust_name[:60])

    c.setFont("Helvetica", 9.5)
    c.setFillColor(colors.HexColor("#334155"))
    c.drawString(width / 2 + 10, y_cursor, f"Currency: {curr}")

    y_cursor -= 14
    c.drawString(margin, y_cursor, cust_email[:65])
    if order.source_order_reference:
        c.drawString(width / 2 + 10, y_cursor, f"Reference: {order.source_order_reference[:40]}")

    y_cursor -= 14
    if order.order_date:
        c.drawString(width / 2 + 10, y_cursor, f"Order Date: {order.order_date.isoformat()}")

    if order.customer and order.customer.address:
        addr_lines = [line.strip() for line in order.customer.address.splitlines() if line.strip()]
        for line in addr_lines[:4]:
            c.drawString(margin, y_cursor, line[:70])
            y_cursor -= 13

    # Line items table
    table_top = min(y_cursor - 24, height - 3.3 * inch)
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

    # Totals summary aligned right
    summary_y = table_y - 24
    label_x = width - margin - 2.2 * inch
    value_x = width - margin

    summary_lines = [
        ("Subtotal", _format_money(invoice.subtotal, invoice.currency), False),
        ("Tax", _format_money(invoice.tax, invoice.currency), False),
        ("Discount", f"-{_format_money(invoice.discount, invoice.currency)}", False),
        ("Shipping", _format_money(invoice.shipping, invoice.currency), False),
    ]
    for label, val, _ in summary_lines:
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
    c.drawRightString(value_x, summary_y, _format_money(invoice.grand_total, invoice.currency))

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
