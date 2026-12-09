from __future__ import annotations

from decimal import Decimal

from app.services.csv_import_service import (
    auto_detect_mapping,
    build_rejected_rows_csv,
    group_valid_rows,
    parse_csv_upload,
    validate_csv_row,
)


def test_auto_detect_and_validate_and_group() -> None:
    csv_bytes = (
        "Customer Name,Email,Product,Qty,Price,Reference,Tax,Discount,Shipping,Currency\n"
        "Alice,alice@example.com,Widget A,2,10.50,ORD-A1,2.00,1.00,5.00,USD\n"
        "Alice,alice@example.com,Widget B,1,15.00,ORD-A1,2.00,1.00,5.00,USD\n"
        "Bob,not-an-email,Widget C,-1,abc,ORD-A2,0,0,0,USD\n"
    ).encode("utf-8")

    headers, rows = parse_csv_upload(csv_bytes)
    mapping = auto_detect_mapping(headers)
    assert mapping["customer_name"] == "Customer Name"
    assert mapping["customer_email"] == "Email"
    assert mapping["product_name"] == "Product"
    assert mapping["quantity"] == "Qty"
    assert mapping["unit_price"] == "Price"
    assert mapping["source_order_reference"] == "Reference"

    valid = []
    rejected = []
    for idx, r in enumerate(rows, start=1):
        res = validate_csv_row(idx, r, mapping)
        if res.is_valid and res.mapped:
            valid.append({"row_number": idx, "mapped": res.mapped})
        else:
            rejected.append({"raw_json": r, "errors_json": res.errors})

    assert len(valid) == 2
    assert len(rejected) == 1
    messages = [e["message"] for e in rejected[0]["errors_json"]]
    assert any("@" in m for m in messages)
    assert any("cannot be negative" in m for m in messages)
    assert any("valid number" in m for m in messages)

    grouped = group_valid_rows(valid)
    assert len(grouped) == 1
    order = grouped[0]
    assert len(order["items"]) == 2
    # 2 * 10.50 + 1 * 15.00 = 36.00 subtotal; + 2.00 tax - 1.00 discount + 5.00 shipping = 42.00
    assert order["subtotal"] == Decimal("36.00")
    assert order["grand_total"] == Decimal("42.00")

    rejected_csv = build_rejected_rows_csv(headers, rejected)
    assert "validation_errors" in rejected_csv
    assert "not-an-email" in rejected_csv
