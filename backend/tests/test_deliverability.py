from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from email.message import EmailMessage

import dns.resolver
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import get_app_settings
from app.core.database import Base, get_db
from app.main import app as fastapi_app
import app.models  # noqa: F401
from app.models.customer import Customer
from app.models.email_job import EmailJob
from app.models.invoice import Invoice
from app.models.order import Order
from app.modules.deliverability import auth_check, blocklist
from app.modules.deliverability.bounce_capture import match_and_apply_bounce, parse_dsn_message
from app.modules.deliverability.risk_scorer import assess_deliverability_risk


def _make_memory_session():
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)()


def test_parse_authentication_results_and_alignment() -> None:
    hdrs = [
        "mx.google.com; dkim=pass header.i=@mail.example.com header.s=s1 header.d=mail.example.com; "
        "spf=pass smtp.mailfrom=bounces@example.com; dmarc=pass (p=REJECT) header.from=billing.example.com"
    ]
    res = auth_check.parse_authentication_results(hdrs, from_domain="billing.example.com")
    assert res["spf"] == "PASS"
    assert res["dkim"] == "PASS"
    assert res["dmarc"] == "PASS"
    assert res["spf_aligned"] is True
    assert res["dkim_aligned"] is True
    assert res["alignment"] == "ALIGNED"

    unaligned_hdrs = [
        "mx.outlook.com; spf=pass smtp.mailfrom=relay@othervendor.net; "
        "dkim=pass header.d=othervendor.net; dmarc=fail header.from=myshop.com"
    ]
    res2 = auth_check.parse_authentication_results(unaligned_hdrs, from_domain="myshop.com")
    assert res2["spf_aligned"] is False
    assert res2["dkim_aligned"] is False
    assert res2["alignment"] == "UNALIGNED"


def test_dns_auth_check_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_records = {
        "example.com": (["v=spf1 include:_spf.example.com -all"], None),
        "s1._domainkey.example.com": (["v=DKIM1; k=rsa; p=MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8A"], None),
        "_dmarc.example.com": (["v=DMARC1; p=quarantine; rua=mailto:dmarc@example.com"], None),
    }

    def fake_query(qname: str, timeout: float = 5.0):
        return fake_records.get(qname, ([], None))

    monkeypatch.setattr(auth_check, "_query_txt_records", fake_query)
    res = auth_check.run_dns_auth_check("owner@example.com", dkim_selector="s1")
    assert res["spf"] == "PASS"
    assert res["dkim"] == "PASS"
    assert res["dmarc"] == "PASS"
    assert res["source"] == "dns"


def test_blocklist_spamhaus_policy_code_and_private_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeResolver:
        lifetime = 4.0
        timeout = 4.0

        def resolve(self, qname: str, rdtype: str):
            if qname.endswith("zen.spamhaus.org"):
                return ["127.255.255.254"]  # Public resolver refusal, NOT a listing
            if qname.endswith("bl.spamcop.net"):
                return ["127.0.0.2"]  # Genuine listing
            raise dns.resolver.NXDOMAIN()

    monkeypatch.setattr(blocklist.dns.resolver, "Resolver", FakeResolver)

    # Private IP must be SKIPPED
    priv = blocklist.run_blocklist_checks(domain="example.com", ip_override="192.168.1.10")
    ip_rows = [r for r in priv if r["target_type"] == "ip"]
    assert all(r["status"] == "SKIPPED" and r["listed"] is False for r in ip_rows)

    # Public IP checks policy code vs listing
    pub = blocklist.run_blocklist_checks(domain="example.com", ip_override="93.184.216.34")
    by_zone = {r["list_zone"]: r for r in pub}
    assert by_zone["zen.spamhaus.org"]["listed"] is False
    assert by_zone["zen.spamhaus.org"]["status"] == "ERROR"
    assert by_zone["bl.spamcop.net"]["listed"] is True
    assert by_zone["bl.spamcop.net"]["status"] == "LISTED"
    assert by_zone["b.barracudacentral.org"]["listed"] is False
    assert by_zone["b.barracudacentral.org"]["status"] == "NOT_LISTED"


def test_dsn_bounce_parsing_and_job_matching() -> None:
    db = _make_memory_session()
    try:
        cust = Customer(id=uuid.uuid4(), name="Bob", email="bob@example.com")
        order = Order(
            id=uuid.uuid4(),
            order_number="ORD-2026-000010",
            customer_id=cust.id,
            currency="USD",
            subtotal=Decimal("10.00"),
            tax=Decimal("0.00"),
            discount=Decimal("0.00"),
            shipping=Decimal("0.00"),
            grand_total=Decimal("10.00"),
            status="SENT",
        )
        inv = Invoice(
            id=uuid.uuid4(),
            invoice_number="INV-2026-000010",
            order_id=order.id,
            currency="USD",
            subtotal=Decimal("10.00"),
            tax=Decimal("0.00"),
            discount=Decimal("0.00"),
            shipping=Decimal("0.00"),
            grand_total=Decimal("10.00"),
            generation_status="GENERATED",
            send_status="ACCEPTED",
        )
        job = EmailJob(
            id=uuid.uuid4(),
            order_id=order.id,
            invoice_id=inv.id,
            recipient="bob@example.com",
            state="ACCEPTED",
            message_id="<msg-123@sender.example>",
            envelope_token="mn-abcdef1234567890",
        )
        db.add_all([cust, order, inv, job])
        db.commit()

        # Build RFC 3464 multipart/report DSN
        dsn = EmailMessage()
        dsn["Subject"] = "Undelivered Mail Returned to Sender"
        dsn["From"] = "MAILER-DAEMON@mx.example.com"
        dsn["To"] = "bounces+mn-abcdef1234567890@sender.example"
        dsn.make_mixed()
        dsn.replace_header("Content-Type", 'multipart/report; report-type="delivery-status"; boundary="b1"')

        part_text = EmailMessage()
        part_text.set_content("Your message could not be delivered.")
        dsn.attach(part_text)

        part_status = EmailMessage()
        part_status.set_content(
            "Final-Recipient: rfc822; bob@example.com\n"
            "Action: failed\n"
            "Status: 5.1.1\n"
            "Diagnostic-Code: smtp; 550 5.1.1 User unknown\n"
        )
        part_status.replace_header("Content-Type", "message/delivery-status")
        dsn.attach(part_status)

        part_orig = EmailMessage()
        part_orig.set_content("Message-ID: <msg-123@sender.example>\nX-MailNexa-Job-Token: mn-abcdef1234567890\n")
        part_orig.replace_header("Content-Type", "text/rfc822-headers")
        dsn.attach(part_orig)

        parsed = parse_dsn_message(dsn)
        assert parsed is not None
        assert parsed.bounce_type == "HARD"
        assert parsed.bounce_code == "5.1.1"
        assert parsed.matched_token == "mn-abcdef1234567890"

        matched_job = match_and_apply_bounce(db, parsed)
        db.commit()
        assert matched_job is not None
        assert matched_job.state == "BOUNCED"
        assert matched_job.bounce_type == "HARD"
        assert matched_job.invoice is not None
        assert matched_job.invoice.send_status == "BOUNCED"
    finally:
        db.close()


def test_risk_scorer_explainability() -> None:
    low = assess_deliverability_risk(
        auth_result={
            "spf": "PASS",
            "dkim": "PASS",
            "dmarc": "PASS",
            "spf_aligned": True,
            "dkim_aligned": True,
            "alignment": "ALIGNED",
            "source": "live",
            "raw": {"dmarc": {"policy": "reject"}},
        },
        blocklist_checks=[{"target_type": "domain", "target": "ex.com", "list_name": "DBL", "listed": False, "status": "NOT_LISTED"}],
        inbox_tests=[{"provider": "GMAIL", "placement": "INBOX"}],
        bounced_jobs=[],
        total_sent_jobs=10,
    )
    assert low.level == "LOW"
    assert "never a guarantee" in low.disclaimer.lower()

    crit = assess_deliverability_risk(
        auth_result=None,
        blocklist_checks=[{"target_type": "ip", "target": "1.2.3.4", "list_name": "Spamhaus ZEN", "listed": True, "status": "LISTED"}],
        inbox_tests=[],
        bounced_jobs=[],
        total_sent_jobs=0,
    )
    assert crit.level == "CRITICAL"
    assert any(s.category == "BLOCKLIST" for s in crit.signals)


def test_deliverability_credentials_never_returned(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "stage2.db"
    test_engine = create_engine(
        f"sqlite+pysqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(test_engine)
    TestSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False)

    monkeypatch.setenv("MAILNEXA_ENCRYPTION_KEY", Fernet.generate_key().decode("utf-8"))
    get_app_settings.cache_clear()

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    fastapi_app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(fastapi_app)
        seed_res = client.post(
            "/api/deliverability/seeds",
            json={
                "provider": "GMAIL",
                "email_address": "seed@gmail.com",
                "imap_host": "imap.gmail.com",
                "imap_port": 993,
                "security_mode": "SSL_TLS",
                "username": "seed@gmail.com",
                "password": "secret-gmail-app-password",
            },
        )
        assert seed_res.status_code == 201
        assert seed_res.json()["has_password"] is True
        assert "secret-gmail-app-password" not in seed_res.text

        bounce_res = client.put(
            "/api/deliverability/bounce-mailbox",
            json={
                "email_address": "bounces@example.com",
                "imap_host": "imap.example.com",
                "imap_port": 993,
                "security_mode": "SSL_TLS",
                "username": "bounces@example.com",
                "password": "secret-bounce-password",
                "folder": "INBOX",
                "use_verp": True,
            },
        )
        assert bounce_res.status_code == 200
        assert bounce_res.json()["has_password"] is True
        assert "secret-bounce-password" not in bounce_res.text

        summary = client.get("/api/deliverability/summary")
        assert summary.status_code == 200
        assert "secret-gmail-app-password" not in summary.text
        assert "secret-bounce-password" not in summary.text
        assert summary.json()["risk"]["level"] == "MODERATE"
    finally:
        fastapi_app.dependency_overrides.clear()
        get_app_settings.cache_clear()
        test_engine.dispose()
