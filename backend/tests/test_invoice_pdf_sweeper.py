from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from app.models.customer import Customer
from app.models.invoice import Invoice
from app.models.order import Order, OrderItem
from app.services.invoice_pdf_service import (
    cleanup_job_temp_dir,
    generate_invoice_pdf_to_temp,
    sweep_stale_temp_invoices,
)


def _sample_order_and_invoice() -> tuple[Order, Invoice]:
    customer = Customer(id=uuid.uuid4(), name="Alice", email="alice@example.com", address="1 Road")
    order = Order(
        id=uuid.uuid4(),
        order_number="ORD-2026-000001",
        customer_id=customer.id,
        currency="USD",
        subtotal=Decimal("50.00"),
        tax=Decimal("5.00"),
        discount=Decimal("0.00"),
        shipping=Decimal("0.00"),
        grand_total=Decimal("55.00"),
        status="CREATED",
        customer=customer,
        items=[
            OrderItem(
                id=uuid.uuid4(),
                product_name="Test Product",
                quantity=Decimal("2"),
                unit_price=Decimal("25.00"),
                line_total=Decimal("50.00"),
                position=0,
            )
        ],
    )
    invoice = Invoice(
        id=uuid.uuid4(),
        invoice_number="INV-2026-000001",
        order_id=order.id,
        currency="USD",
        subtotal=Decimal("50.00"),
        tax=Decimal("5.00"),
        discount=Decimal("0.00"),
        shipping=Decimal("0.00"),
        grand_total=Decimal("55.00"),
        generation_status="READY",
        send_status="PENDING",
        issued_at=datetime.now(timezone.utc),
    )
    return order, invoice


def test_pdf_generate_and_delete_and_sweeper(tmp_path: Path) -> None:
    order, invoice = _sample_order_and_invoice()
    job_dir, pdf_path = generate_invoice_pdf_to_temp(
        order,
        invoice,
        sender_name="Sender Co",
        sender_email="billing@sender.example",
        base_temp_dir=tmp_path,
        job_id="job-123",
    )
    assert pdf_path.exists()
    assert pdf_path.read_bytes().startswith(b"%PDF")

    cleanup_job_temp_dir(job_dir)
    assert not pdf_path.exists()
    assert not job_dir.exists()

    # Verify sweeper deletes stale files (> max_age_seconds) and keeps fresh ones
    stale_dir = tmp_path / "stale-job"
    stale_dir.mkdir()
    stale_file = stale_dir / "old.pdf"
    stale_file.write_bytes(b"%PDF-1.4")
    old_ts = time.time() - 7200
    os.utime(stale_file, (old_ts, old_ts))
    os.utime(stale_dir, (old_ts, old_ts))

    fresh_dir = tmp_path / "fresh-job"
    fresh_dir.mkdir()

    removed = sweep_stale_temp_invoices(tmp_path, max_age_seconds=3600, wipe_all=False)
    assert removed == 1
    assert not stale_dir.exists()
    assert fresh_dir.exists()

    removed_all = sweep_stale_temp_invoices(tmp_path, wipe_all=True)
    assert removed_all == 1
    assert not fresh_dir.exists()
