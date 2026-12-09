from __future__ import annotations

import shutil
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

from app.models.customer import Customer
from app.models.invoice import Invoice
from app.models.order import Order, OrderItem
from app.modules.deliverability.imap_client import (
    ImapConfig,
    find_message_by_id_in_folder,
    open_imap_connection,
    resolve_spam_folders,
)
from app.services.invoice_pdf_service import generate_invoice_pdf_bytes
from app.services.smtp_service import SmtpConfig, send_email_via_smtp


def _build_seed_invoice_email(
    *,
    sender_name: str,
    sender_email: str,
    seed_address: str,
    temp_dir: Path,
) -> tuple[EmailMessage, str, Path]:
    job_dir = (temp_dir / f"seed-{uuid.uuid4().hex[:12]}").resolve()
    job_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = job_dir / "INV-TEST-000001.pdf"

    now = datetime.now(timezone.utc)
    customer = Customer(id=uuid.uuid4(), name="Seed Inbox Recipient", email=seed_address)
    order = Order(
        id=uuid.uuid4(),
        order_number="ORD-TEST-000001",
        customer_id=customer.id,
        currency="USD",
        subtotal=Decimal("49.00"),
        tax=Decimal("0.00"),
        discount=Decimal("0.00"),
        shipping=Decimal("0.00"),
        grand_total=Decimal("49.00"),
        status="CREATED",
        customer=customer,
        items=[
            OrderItem(
                id=uuid.uuid4(),
                product_name="MailNexa Deliverability Seed Invoice",
                quantity=Decimal("1"),
                unit_price=Decimal("49.00"),
                line_total=Decimal("49.00"),
                position=0,
            )
        ],
    )
    invoice = Invoice(
        id=uuid.uuid4(),
        invoice_number="INV-TEST-000001",
        order_id=order.id,
        currency="USD",
        subtotal=Decimal("49.00"),
        tax=Decimal("0.00"),
        discount=Decimal("0.00"),
        shipping=Decimal("0.00"),
        grand_total=Decimal("49.00"),
        generation_status="GENERATED",
        send_status="PENDING",
        issued_at=now,
    )

    pdf_bytes = generate_invoice_pdf_bytes(
        order,
        invoice,
        sender_name=sender_name,
        sender_email=sender_email,
    )
    pdf_path.write_bytes(pdf_bytes)

    domain = sender_email.partition("@")[2] or "localhost"
    message_id = make_msgid(domain=domain)

    msg = EmailMessage()
    msg["From"] = formataddr((sender_name, sender_email)) if sender_name else sender_email
    msg["To"] = seed_address
    msg["Subject"] = f"Invoice {invoice.invoice_number} for Order {order.order_number}"
    msg["Message-ID"] = message_id

    msg.set_content(
        f"Hello,\n\nPlease find your seed test invoice attached.\n"
        f"Order ID: {order.order_number}\nInvoice Number: {invoice.invoice_number}\nTotal: USD 49.00\n"
    )
    msg.add_alternative(
        f"""<!doctype html>
<html>
  <body style="font-family:Arial,Helvetica,sans-serif;color:#0f172a;">
    <div style="max-width:520px;margin:0 auto;padding:20px;border:1px solid #e2e8f0;border-radius:8px;">
      <h2 style="margin:0 0 8px 0;font-size:18px;">Invoice {invoice.invoice_number}</h2>
      <p style="margin:0 0 12px 0;">Seed inbox placement check for Order {order.order_number} (USD 49.00).</p>
    </div>
  </body>
</html>""",
        subtype="html",
    )
    msg.add_attachment(
        pdf_path.read_bytes(),
        maintype="application",
        subtype="pdf",
        filename=f"{invoice.invoice_number}.pdf",
    )
    return msg, message_id, job_dir


def run_seed_inbox_placement_test(
    smtp_cfg: SmtpConfig,
    seeds: list[dict],
    *,
    temp_dir: Path,
    wait_seconds: int = 20,
) -> list[dict]:
    """Send a test invoice to each seed mailbox and inspect INBOX vs Spam/Junk over IMAP.

    `seeds` is a list of dicts: {id, provider, email_address, imap_cfg, spam_folder}.
    """
    sent_items: list[dict] = []

    for seed in seeds:
        job_dir: Path | None = None
        try:
            msg, message_id, job_dir = _build_seed_invoice_email(
                sender_name=smtp_cfg.sender_name,
                sender_email=smtp_cfg.sender_email,
                seed_address=seed["email_address"],
                temp_dir=temp_dir,
            )
            send_res = send_email_via_smtp(smtp_cfg, msg, message_id)
            sent_items.append(
                {
                    **seed,
                    "message_id": message_id,
                    "send_res": send_res,
                    "placement": None if send_res.state == "ACCEPTED" else "ERROR",
                    "folder_found": None,
                    "auth_results_raw": None,
                    "error_detail": None if send_res.state == "ACCEPTED" else (send_res.error_detail or send_res.smtp_response),
                }
            )
        finally:
            if job_dir is not None and job_dir.exists():
                shutil.rmtree(job_dir, ignore_errors=True)

    deadline = time.monotonic() + max(wait_seconds, 1)
    pending = [item for item in sent_items if item["placement"] is None]

    while pending and time.monotonic() < deadline:
        for item in pending:
            if item["placement"] is not None:
                continue
            imap_cfg: ImapConfig = item["imap_cfg"]
            try:
                client = open_imap_connection(imap_cfg)
                try:
                    msg_in_inbox = find_message_by_id_in_folder(client, "INBOX", item["message_id"])
                    if msg_in_inbox is not None:
                        item["placement"] = "INBOX"
                        item["folder_found"] = "INBOX"
                        auth_hdrs = msg_in_inbox.get_all("Authentication-Results") or []
                        item["auth_results_raw"] = "\n".join(auth_hdrs) if auth_hdrs else None
                        continue

                    for spam_folder in resolve_spam_folders(client, item["provider"], item.get("spam_folder")):
                        msg_in_spam = find_message_by_id_in_folder(client, spam_folder, item["message_id"])
                        if msg_in_spam is not None:
                            item["placement"] = "SPAM"
                            item["folder_found"] = spam_folder
                            auth_hdrs = msg_in_spam.get_all("Authentication-Results") or []
                            item["auth_results_raw"] = "\n".join(auth_hdrs) if auth_hdrs else None
                            break
                finally:
                    try:
                        client.logout()
                    except Exception:
                        pass
            except Exception as exc:
                item["error_detail"] = f"IMAP error: {exc}"

        pending = [item for item in sent_items if item["placement"] is None]
        if pending and time.monotonic() < deadline:
            time.sleep(3)

    for item in sent_items:
        if item["placement"] is None:
            item["placement"] = "ERROR" if item.get("error_detail") else "NOT_FOUND"

    return sent_items
