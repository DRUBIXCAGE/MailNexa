"""Orders & email history are paginated (100/page default) with X-Total-Count and local-day filters."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from app.models.email_job import EmailJob
from app.models.order import Order

from tests.test_concurrency_and_deliverability import (  # noqa: F401  (fixture import)
    _create_account,
    _import_orders,
    _start_smtp_server,
    test_env,
)


def test_orders_and_history_paginate_with_total_header(test_env):
    client, SessionMaker, _ = test_env
    srv, port, _captured = _start_smtp_server()
    try:
        acct = _create_account(client, name="Main", port=port, from_email="billing@main.com", is_default=True)
        order_ids = _import_orders(
            client,
            smtp_account_id=acct["id"],
            rows=[(f"c{i}@dest.com", f"P{i}") for i in range(5)],
        )
        assert len(order_ids) == 5

        r = client.get("/api/orders", params={"limit": 2, "offset": 0})
        assert r.status_code == 200
        assert r.headers["X-Total-Count"] == "5"
        first = [o["id"] for o in r.json()]
        assert len(first) == 2
        r2 = client.get("/api/orders", params={"limit": 2, "offset": 4})
        assert [len(r2.json()), r2.headers["X-Total-Count"]] == [1, "5"]
        all_ids = [o["id"] for o in client.get("/api/orders").json()]
        assert all_ids[:2] == first and len(set(all_ids)) == 5

        assert client.get("/api/orders", params={"limit": 0}).status_code == 422
        assert client.get("/api/orders", params={"limit": 1001}).status_code == 422

        r = client.post("/api/emails/send-batch", json={"idempotency_key": "key-paging-1", "order_ids": order_ids})
        assert r.status_code == 200, r.text
        h = client.get("/api/emails/history", params={"limit": 3})
        assert h.headers["X-Total-Count"] == "5"
        assert len(h.json()) == 3
    finally:
        srv.shutdown()


def test_today_filter_uses_browser_timezone(test_env):
    client, SessionMaker, _ = test_env
    srv, port, _captured = _start_smtp_server()
    try:
        acct = _create_account(client, name="Main", port=port, from_email="billing@main.com", is_default=True)
        order_ids = _import_orders(client, smtp_account_id=acct["id"], rows=[("t1@dest.com", "P1")])
        r = client.post("/api/emails/send-batch", json={"idempotency_key": "key-timezone-1", "order_ids": order_ids})
        assert r.status_code == 200, r.text

        # 2026-12-11 20:00 UTC == 2026-12-12 01:30 in India: "today" there is the 12th, in UTC the 11th.
        moment = datetime(2026, 12, 11, 20, 0, tzinfo=timezone.utc)
        with SessionMaker() as db:
            for job in db.execute(select(EmailJob)).scalars():
                job.queued_at = moment
            for order in db.execute(select(Order)).scalars():
                order.created_at = moment
                order.order_date = None
            db.commit()

        ist_today = {"date_from": "2026-12-12", "date_to": "2026-12-12", "tz": "Asia/Kolkata"}
        utc_today = {"date_from": "2026-12-12", "date_to": "2026-12-12"}
        for path in ("/api/emails/history", "/api/orders"):
            assert client.get(path, params=ist_today).headers["X-Total-Count"] == "1", path
            assert client.get(path, params=utc_today).headers["X-Total-Count"] == "0", path
        # Unknown tz falls back to UTC instead of erroring.
        bad = dict(ist_today, tz="Not/AZone")
        assert client.get("/api/orders", params=bad).headers["X-Total-Count"] == "0"
    finally:
        srv.shutdown()
