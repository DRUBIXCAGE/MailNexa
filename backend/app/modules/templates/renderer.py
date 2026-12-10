from __future__ import annotations

import io
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_app_settings
from app.models.invoice import Invoice
from app.models.order import Order
from app.models.settings import Settings
from app.models.templates import InvoiceTemplate, TemplateFieldMapping, TemplateVersion
from app.modules.templates.html_engine import TemplateRenderError

DEFAULT_PAGE_WIDTH = 612.0
DEFAULT_PAGE_HEIGHT = 792.0

STANDARD_FONTS = {
    "Helvetica",
    "Helvetica-Bold",
    "Helvetica-Oblique",
    "Times-Roman",
    "Times-Bold",
    "Courier",
    "Courier-Bold",
}

AVAILABLE_DYNAMIC_FIELDS: tuple[dict, ...] = (
    {"key": "business_name", "label": "Business Name", "is_item_column": False},
    {"key": "business_email", "label": "Business Email", "is_item_column": False},
    {"key": "business_phone", "label": "Business Phone", "is_item_column": False},
    {"key": "business_address", "label": "Business Address", "is_item_column": False},
    {"key": "business_tax_id", "label": "Business EIN / Tax ID", "is_item_column": False},
    {"key": "invoice_number", "label": "Invoice Number", "is_item_column": False},
    {"key": "invoice_version", "label": "Invoice Version", "is_item_column": False},
    {"key": "order_number", "label": "Order ID", "is_item_column": False},
    {"key": "issued_date", "label": "Invoice Date", "is_item_column": False},
    {"key": "order_date", "label": "Order Date", "is_item_column": False},
    {"key": "customer_name", "label": "Customer Name", "is_item_column": False},
    {"key": "customer_company", "label": "Customer Company", "is_item_column": False},
    {"key": "customer_email", "label": "Customer Email", "is_item_column": False},
    {"key": "customer_phone", "label": "Customer Phone", "is_item_column": False},
    {"key": "customer_address", "label": "Customer Address", "is_item_column": False},
    {"key": "subtotal", "label": "Subtotal", "is_item_column": False},
    {"key": "tax", "label": "Tax", "is_item_column": False},
    {"key": "discount", "label": "Discount", "is_item_column": False},
    {"key": "shipping", "label": "Shipping", "is_item_column": False},
    {"key": "grand_total", "label": "Grand Total", "is_item_column": False},
    {"key": "product_name", "label": "Item: Product", "is_item_column": True},
    {"key": "quantity", "label": "Item: Qty", "is_item_column": True},
    {"key": "unit_price", "label": "Item: Unit Price", "is_item_column": True},
    {"key": "line_total", "label": "Item: Line Total", "is_item_column": True},
)


def default_field_mappings() -> list[dict]:
    return [
        {"field_key": "business_name", "label": "Business Name", "x": 48, "y": 54, "width": 240, "height": 22, "font_family": "Helvetica-Bold", "font_size": 14, "color_hex": "#0F172A", "align": "left", "is_item_column": False},
        {"field_key": "business_email", "label": "Business Email", "x": 48, "y": 74, "width": 240, "height": 16, "font_family": "Helvetica", "font_size": 9.5, "color_hex": "#475569", "align": "left", "is_item_column": False},
        {"field_key": "invoice_number", "label": "Invoice Number", "x": 370, "y": 54, "width": 190, "height": 20, "font_family": "Helvetica-Bold", "font_size": 12, "color_hex": "#0F172A", "align": "right", "is_item_column": False},
        {"field_key": "order_number", "label": "Order ID", "x": 370, "y": 74, "width": 190, "height": 16, "font_family": "Helvetica", "font_size": 9.5, "color_hex": "#475569", "align": "right", "is_item_column": False},
        {"field_key": "issued_date", "label": "Invoice Date", "x": 370, "y": 90, "width": 190, "height": 16, "font_family": "Helvetica", "font_size": 9.5, "color_hex": "#475569", "align": "right", "is_item_column": False},
        {"field_key": "customer_name", "label": "Customer Name", "x": 48, "y": 145, "width": 250, "height": 18, "font_family": "Helvetica-Bold", "font_size": 11, "color_hex": "#0F172A", "align": "left", "is_item_column": False},
        {"field_key": "customer_email", "label": "Customer Email", "x": 48, "y": 163, "width": 250, "height": 16, "font_family": "Helvetica", "font_size": 9.5, "color_hex": "#334155", "align": "left", "is_item_column": False},
        {"field_key": "customer_address", "label": "Customer Address", "x": 48, "y": 181, "width": 250, "height": 36, "font_family": "Helvetica", "font_size": 9.5, "color_hex": "#334155", "align": "left", "is_item_column": False},
        {"field_key": "product_name", "label": "Product", "x": 48, "y": 270, "width": 240, "height": 18, "font_family": "Helvetica", "font_size": 9.5, "color_hex": "#0F172A", "align": "left", "is_item_column": True},
        {"field_key": "quantity", "label": "Qty", "x": 300, "y": 270, "width": 55, "height": 18, "font_family": "Helvetica", "font_size": 9.5, "color_hex": "#0F172A", "align": "right", "is_item_column": True},
        {"field_key": "unit_price", "label": "Unit Price", "x": 365, "y": 270, "width": 95, "height": 18, "font_family": "Helvetica", "font_size": 9.5, "color_hex": "#0F172A", "align": "right", "is_item_column": True},
        {"field_key": "line_total", "label": "Line Total", "x": 470, "y": 270, "width": 90, "height": 18, "font_family": "Helvetica", "font_size": 9.5, "color_hex": "#0F172A", "align": "right", "is_item_column": True},
        {"field_key": "subtotal", "label": "Subtotal", "x": 410, "y": 560, "width": 150, "height": 16, "font_family": "Helvetica", "font_size": 10, "color_hex": "#334155", "align": "right", "is_item_column": False},
        {"field_key": "tax", "label": "Tax", "x": 410, "y": 578, "width": 150, "height": 16, "font_family": "Helvetica", "font_size": 10, "color_hex": "#334155", "align": "right", "is_item_column": False},
        {"field_key": "discount", "label": "Discount", "x": 410, "y": 596, "width": 150, "height": 16, "font_family": "Helvetica", "font_size": 10, "color_hex": "#334155", "align": "right", "is_item_column": False},
        {"field_key": "shipping", "label": "Shipping", "x": 410, "y": 614, "width": 150, "height": 16, "font_family": "Helvetica", "font_size": 10, "color_hex": "#334155", "align": "right", "is_item_column": False},
        {"field_key": "grand_total", "label": "Grand Total", "x": 410, "y": 640, "width": 150, "height": 22, "font_family": "Helvetica-Bold", "font_size": 12, "color_hex": "#0F172A", "align": "right", "is_item_column": False},
    ]


def default_items_region() -> dict:
    return {
        "y_start": 270.0,
        "row_height": 22.0,
        "max_rows": 10,
        "overflow_to_continuation": True,
    }


def detect_design_dimensions(file_bytes: bytes, mime_type: str) -> tuple[float, float]:
    low = mime_type.lower()
    if "pdf" in low:
        reader = PdfReader(io.BytesIO(file_bytes))
        if not reader.pages:
            raise ValueError("Uploaded PDF template has no pages.")
        box = reader.pages[0].mediabox
        return float(box.width), float(box.height)

    with Image.open(io.BytesIO(file_bytes)) as img:
        w_px, h_px = img.size
        if w_px <= 0 or h_px <= 0:
            raise ValueError("Uploaded image has invalid dimensions.")
        # Normalize width to standard Letter width (612 pt) while preserving aspect ratio
        page_w = DEFAULT_PAGE_WIDTH
        page_h = round(DEFAULT_PAGE_WIDTH * (h_px / w_px), 2)
        return page_w, page_h


def _format_money(amount: Decimal, currency: str) -> str:
    return f"{currency} {amount:,.2f}"


def _format_qty(qty: Decimal) -> str:
    text = format(qty.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _resolve_color(color_hex: str):
    try:
        return colors.HexColor(color_hex)
    except Exception:
        return colors.HexColor("#0F172A")


def _resolve_font(font_family: str, custom_fonts: dict[str, Path] | None = None) -> str:
    if font_family in STANDARD_FONTS:
        return font_family
    if custom_fonts and font_family in custom_fonts:
        if font_family not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(font_family, str(custom_fonts[font_family])))
        return font_family
    return "Helvetica"


def _draw_aligned_text(
    c: canvas.Canvas,
    text: str,
    *,
    x: float,
    y_from_top: float,
    width: float,
    page_height: float,
    font_name: str,
    font_size: float,
    color_hex: str,
    align: str,
) -> None:
    c.setFont(font_name, font_size)
    c.setFillColor(_resolve_color(color_hex))

    lines = text.splitlines() or [""]
    line_step = max(font_size * 1.25, 11.0)
    for idx, line in enumerate(lines[:4]):
        baseline_y = page_height - y_from_top - font_size - (idx * line_step)
        if baseline_y < 12:
            break
        if align == "right":
            c.drawRightString(x + width, baseline_y, line)
        elif align == "center":
            c.drawCentredString(x + (width / 2.0), baseline_y, line)
        else:
            c.drawString(x, baseline_y, line)


def _field_value_map(
    order: Order,
    invoice: Invoice,
    *,
    sender_name: str,
    sender_email: str,
    business_profile: dict[str, str] | None = None,
) -> dict[str, str]:
    from app.modules.templates.html_engine import build_token_values

    return build_token_values(
        order,
        invoice,
        sender_name=sender_name,
        sender_email=sender_email,
        business_profile=business_profile,
    )


def render_custom_template_pdf_bytes(
    order: Order,
    invoice: Invoice,
    *,
    version: TemplateVersion,
    sender_name: str,
    sender_email: str,
    business_profile: dict[str, str] | None = None,
    custom_fonts: dict[str, Path] | None = None,
) -> bytes:
    page_w = float(version.page_width or DEFAULT_PAGE_WIDTH)
    page_h = float(version.page_height or DEFAULT_PAGE_HEIGHT)
    bg_path = Path(version.background_storage_path)
    is_pdf_bg = "pdf" in (version.background_mime or "").lower() or bg_path.suffix.lower() == ".pdf"

    region = version.items_region_json or default_items_region()
    y_start = float(region.get("y_start", 270.0))
    row_height = max(12.0, float(region.get("row_height", 22.0)))
    max_rows = max(1, int(region.get("max_rows", 10)))
    overflow_cont = bool(region.get("overflow_to_continuation", True))

    items = list(order.items or [])
    if not items:
        chunks = [[]]
    elif overflow_cont:
        chunks = [items[i : i + max_rows] for i in range(0, len(items), max_rows)]
    else:
        chunks = [items[:max_rows]]

    values = _field_value_map(
        order,
        invoice,
        sender_name=sender_name,
        sender_email=sender_email,
        business_profile=business_profile,
    )
    static_fields = [m for m in version.field_mappings if not m.is_item_column]
    item_fields = [m for m in version.field_mappings if m.is_item_column]

    overlay_buf = io.BytesIO()
    c = canvas.Canvas(overlay_buf, pagesize=(page_w, page_h))
    c.setTitle(f"Invoice {invoice.invoice_number}")

    if not bg_path.exists():
        raise TemplateRenderError(f"Template design file is missing on disk: {bg_path}")

    img_reader = None
    if not is_pdf_bg:
        img_reader = ImageReader(str(bg_path))

    total_pages = len(chunks)
    for page_idx, chunk in enumerate(chunks):
        if img_reader is not None:
            c.drawImage(img_reader, 0, 0, width=page_w, height=page_h, preserveAspectRatio=False)

        # Draw static fields on page 1, and identifier/totals cleanly
        for m in static_fields:
            if page_idx > 0 and m.field_key not in ("business_name", "invoice_number", "order_number", "grand_total"):
                continue
            val = values.get(m.field_key, "")
            if not val:
                continue
            font_name = _resolve_font(m.font_family, custom_fonts)
            _draw_aligned_text(
                c,
                val,
                x=m.x,
                y_from_top=m.y,
                width=m.width,
                page_height=page_h,
                font_name=font_name,
                font_size=m.font_size,
                color_hex=m.color_hex,
                align=m.align,
            )

        if total_pages > 1:
            _draw_aligned_text(
                c,
                f"Page {page_idx + 1} of {total_pages}",
                x=page_w - 140,
                y_from_top=page_h - 24,
                width=110,
                page_height=page_h,
                font_name="Helvetica",
                font_size=8.5,
                color_hex="#64748B",
                align="right",
            )

        for row_idx, item in enumerate(chunk):
            from app.modules.templates.html_engine import _item_row_values

            row_y = y_start + (row_idx * row_height)
            row_map = _item_row_values(item, values, values["currency"], index=row_idx + 1)
            for col in item_fields:
                cell_val = row_map.get(col.field_key, "")
                font_name = _resolve_font(col.font_family, custom_fonts)
                _draw_aligned_text(
                    c,
                    cell_val,
                    x=col.x,
                    y_from_top=row_y,
                    width=col.width,
                    page_height=page_h,
                    font_name=font_name,
                    font_size=col.font_size,
                    color_hex=col.color_hex,
                    align=col.align,
                )

        c.showPage()

    c.save()
    overlay_bytes = overlay_buf.getvalue()

    if is_pdf_bg:
        bg_bytes = bg_path.read_bytes()
        overlay_reader = PdfReader(io.BytesIO(overlay_bytes))
        writer = PdfWriter()
        for overlay_page in overlay_reader.pages:
            bg_reader = PdfReader(io.BytesIO(bg_bytes))
            base_page = bg_reader.pages[0]
            base_page.merge_page(overlay_page)
            writer.add_page(base_page)
        out_buf = io.BytesIO()
        writer.write(out_buf)
        return out_buf.getvalue()

    return overlay_bytes


@dataclass
class ResolvedRenderTarget:
    version: TemplateVersion | None
    template_label: str
    output_format: str
    uses_active_template: bool
    active_version: TemplateVersion | None
    active_template_label: str
    active_output_format: str
    recorded_version: TemplateVersion | None
    recorded_template_label: str
    recorded_output_format: str
    differs_from_active: bool


def format_template_label(
    version: TemplateVersion | None,
    template_name: str | None = None,
) -> str:
    if version is None:
        return "Default (Blank Details Canvas)"
    name = template_name or (version.template.name if getattr(version, "template", None) else "Custom Template")
    return f"{name} v{version.version_number} ({version.template_format})"


def _load_template_version_by_id(db: Session, version_id: uuid.UUID) -> TemplateVersion | None:
    return (
        db.execute(
            select(TemplateVersion)
            .options(joinedload(TemplateVersion.field_mappings), joinedload(TemplateVersion.template))
            .where(TemplateVersion.id == version_id)
        )
        .unique()
        .scalar_one_or_none()
    )


def resolve_render_target(
    db: Session,
    invoice: Invoice,
    *,
    use_active_template: bool | None = None,
    output_format_override: str | None = None,
) -> ResolvedRenderTarget:
    """Resolve active vs recorded template version + output format identically for preview & send."""
    settings = db.execute(select(Settings)).scalar_one_or_none()
    app_default_out = (
        (settings.default_invoice_output if settings and settings.default_invoice_output else None)
        or get_app_settings().invoice_output
        or "pdf_text"
    )

    active_tpl = db.execute(
        select(InvoiceTemplate).where(InvoiceTemplate.is_active.is_(True))
    ).scalar_one_or_none()
    active_ver: TemplateVersion | None = None
    if active_tpl and active_tpl.active_version_id:
        active_ver = _load_template_version_by_id(db, active_tpl.active_version_id)

    active_label = format_template_label(active_ver, active_tpl.name if active_tpl else None)
    active_output = (
        (active_ver.output_format if active_ver and active_ver.output_format else None)
        or app_default_out
    )

    recorded_ver: TemplateVersion | None = None
    if invoice.template_version_id is not None:
        recorded_ver = _load_template_version_by_id(db, invoice.template_version_id)
    recorded_label = (
        format_template_label(recorded_ver)
        if recorded_ver is not None
        else (
            f"Missing template ({invoice.template_version_id})"
            if invoice.template_version_id is not None
            else "Default (Blank Details Canvas)"
        )
    )
    recorded_output = (
        invoice.output_format
        or (recorded_ver.output_format if recorded_ver and recorded_ver.output_format else None)
        or app_default_out
    )

    active_ver_id = active_ver.id if active_ver else None
    differs = (invoice.template_version_id != active_ver_id) or (recorded_output != active_output)

    should_use_active = (
        use_active_template
        if use_active_template is not None
        else getattr(invoice, "use_active_template", True)
    )

    if should_use_active:
        target_ver = active_ver
        target_label = active_label
        target_output = output_format_override or active_output
    else:
        if invoice.template_version_id is not None and recorded_ver is None:
            raise TemplateRenderError(
                f"Recorded template version {invoice.template_version_id} is no longer available. "
                "Enable 'Use currently active template & format' to re-render."
            )
        target_ver = recorded_ver
        target_label = recorded_label
        target_output = output_format_override or recorded_output

    if target_output not in ("pdf_text", "pdf_image"):
        target_output = "pdf_text"

    return ResolvedRenderTarget(
        version=target_ver,
        template_label=target_label,
        output_format=target_output,
        uses_active_template=bool(should_use_active),
        active_version=active_ver,
        active_template_label=active_label,
        active_output_format=active_output,
        recorded_version=recorded_ver,
        recorded_template_label=recorded_label,
        recorded_output_format=recorded_output,
        differs_from_active=differs,
    )


def render_invoice_pdf_bytes_for_order(
    order: Order,
    invoice: Invoice,
    *,
    version: TemplateVersion | None,
    sender_name: str,
    sender_email: str,
    business_profile: dict[str, str] | None = None,
    output_format_override: str | None = None,
    default_output_format: str = "pdf_text",
    custom_fonts: dict[str, Path] | None = None,
) -> tuple[bytes, str | None, str]:
    """Render an order's invoice using active custom template (HTML or overlay) or default canvas.

    Applies `pdf_image` (200 DPI rasterized image-PDF) when selected.
    Never falls back silently on template error; raises TemplateRenderError instead.
    Returns (pdf_bytes, template_version_id_str_or_none, resolved_output_format).
    """
    from app.modules.templates.html_engine import (
        html_to_pdf_bytes,
        pdf_bytes_to_image_pdf_bytes,
        render_html_template,
    )
    from app.services.invoice_pdf_service import generate_invoice_pdf_bytes

    resolved_output = (
        output_format_override
        or (version.output_format if version and version.output_format else None)
        or default_output_format
        or "pdf_text"
    )
    if resolved_output not in ("pdf_text", "pdf_image"):
        resolved_output = "pdf_text"

    if version is None:
        pdf_bytes = generate_invoice_pdf_bytes(
            order,
            invoice,
            sender_name=sender_name,
            sender_email=sender_email,
            business_profile=business_profile,
        )
        tpl_ver_id = None
    elif (version.template_format or "overlay") == "html":
        html_path = Path(version.background_storage_path)
        if not html_path.exists():
            raise TemplateRenderError(f"HTML template file is missing on disk: {html_path}")
        try:
            raw_html = html_path.read_text(encoding="utf-8")
            filled_html = render_html_template(
                raw_html,
                order,
                invoice,
                sender_name=sender_name,
                sender_email=sender_email,
                business_profile=business_profile,
                escape_html=True,
            )
        except Exception as exc:
            raise TemplateRenderError(f"Failed to prepare HTML invoice template: {exc}") from exc
        pdf_bytes = html_to_pdf_bytes(filled_html)
        tpl_ver_id = str(version.id)
    else:
        try:
            pdf_bytes = render_custom_template_pdf_bytes(
                order,
                invoice,
                version=version,
                sender_name=sender_name,
                sender_email=sender_email,
                business_profile=business_profile,
                custom_fonts=custom_fonts,
            )
        except TemplateRenderError:
            raise
        except Exception as exc:
            raise TemplateRenderError(f"Failed to render custom overlay PDF template: {exc}") from exc
        tpl_ver_id = str(version.id)

    if resolved_output == "pdf_image":
        pdf_bytes = pdf_bytes_to_image_pdf_bytes(pdf_bytes, dpi=200)

    if not pdf_bytes or not pdf_bytes.startswith(b"%PDF"):
        raise TemplateRenderError("Invoice PDF generation produced empty or corrupted output.")

    return pdf_bytes, tpl_ver_id, resolved_output


def render_invoice_pdf_to_temp_for_order(
    order: Order,
    invoice: Invoice,
    *,
    version: TemplateVersion | None,
    sender_name: str,
    sender_email: str,
    base_temp_dir: Path,
    job_id: str,
    business_profile: dict[str, str] | None = None,
    output_format_override: str | None = None,
    default_output_format: str = "pdf_text",
    custom_fonts: dict[str, Path] | None = None,
) -> tuple[Path, Path, bytes, str | None, str]:
    pdf_bytes, tpl_ver_id, resolved_output = render_invoice_pdf_bytes_for_order(
        order,
        invoice,
        version=version,
        sender_name=sender_name,
        sender_email=sender_email,
        business_profile=business_profile,
        output_format_override=output_format_override,
        default_output_format=default_output_format,
        custom_fonts=custom_fonts,
    )
    job_dir = (base_temp_dir / job_id).resolve()
    job_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = job_dir / f"{invoice.invoice_number}.pdf"
    pdf_path.write_bytes(pdf_bytes)
    return job_dir, pdf_path, pdf_bytes, tpl_ver_id, resolved_output


def render_custom_template_pdf_to_temp(
    order: Order,
    invoice: Invoice,
    *,
    version: TemplateVersion,
    sender_name: str,
    sender_email: str,
    base_temp_dir: Path,
    job_id: str,
    custom_fonts: dict[str, Path] | None = None,
) -> tuple[Path, Path]:
    job_dir = (base_temp_dir / job_id).resolve()
    job_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = job_dir / f"{invoice.invoice_number}.pdf"
    pdf_bytes = render_custom_template_pdf_bytes(
        order,
        invoice,
        version=version,
        sender_name=sender_name,
        sender_email=sender_email,
        custom_fonts=custom_fonts,
    )
    pdf_path.write_bytes(pdf_bytes)
    return job_dir, pdf_path
