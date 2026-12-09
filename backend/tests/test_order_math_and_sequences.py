from __future__ import annotations

from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
import app.models  # noqa: F401
from app.services.order_service import create_orders_from_groups
from app.services.sequence_service import next_invoice_number, next_order_number


def _make_memory_session():
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)()


def test_sequences_and_decimal_order_totals() -> None:
    db = _make_memory_session()
    try:
        o1 = next_order_number(db, period="2026")
        o2 = next_order_number(db, period="2026")
        i1 = next_invoice_number(db, period="2026")
        assert o1 == "ORD-2026-000001"
        assert o2 == "ORD-2026-000002"
        assert i1 == "INV-2026-000001"

        orders = create_orders_from_groups(
            db,
            [
                {
                    "customer_name": "Jane Doe",
                    "customer_email": "jane@example.com",
                    "address": "123 Main St",
                    "source_order_reference": "REF-1",
                    "order_date": "2026-12-01",
                    "currency": "EUR",
                    "tax": Decimal("3.33"),
                    "discount": Decimal("1.11"),
                    "shipping": Decimal("4.50"),
                    "items": [
                        {
                            "product_name": "Item 1",
                            "quantity": Decimal("3"),
                            "unit_price": Decimal("10.10"),
                        },
                        {
                            "product_name": "Item 2",
                            "quantity": Decimal("2"),
                            "unit_price": Decimal("5.05"),
                        },
                    ],
                }
            ],
        )
        db.commit()

        order = orders[0]
        assert order.order_number == "ORD-2026-000003"
        assert order.invoice is not None
        assert order.invoice.invoice_number == "INV-2026-000002"
        assert order.subtotal == Decimal("40.40")
        assert order.grand_total == Decimal("47.12")
    finally:
        db.close()
