"""Bulk resend: re-queue many orders at once (from Email History or Orders) with new options.

Any send status can be resent. Per resend you may change the SMTP account (any domain), PDF
format, template choice, email subject and schedule, fix invalid recipient addresses, and
optionally lift suppressions. Queued/retrying attempts for the same order are superseded
(cancelled) so a customer never gets two copies from one resend.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app.models.customer import Customer
from app.models.email_job import EmailJob, SendBatch
from app.models.order import Order
from app.models.reliability import Outbox
from app.models.smtp_account import SmtpAccount
from app.modules.queue.outbox import enqueue_outbox_event
from app.modules.queue.queue_settings import load_effective_queue_settings
from app.modules.queue.suppression import is_suppressed, normalize_email, remove_suppression
from app.services.email_validation import validate_recipient_email
from app.services.order_service import _derive_pool_identity, _record_audit
from app.services.send_service import _generate_unsubscribe_token, load_smtp_config
from app.services.smtp_account_service import load_smtp_config_for_account

ACTIVE_STATES = ("QUEUED", "RETRYING")


@dataclass
class ResendItem:
    order_id: uuid.UUID | None
    order_number: str | None
    recipient: str
    current_state: str
    action: str = "send"  # send | skip
    reason: str | None = None
    issues: list[str] = field(default_factory=list)
    supersedes_job_ids: list[uuid.UUID] = field(default_factory=list)
    new_recipient: str | None = None
    lift_suppression: bool = False
    job_id: uuid.UUID | None = None


@dataclass
class BulkResendResult:
    dry_run: bool
    already_submitted: bool
    batch_id: uuid.UUID | None
    items: list[ResendItem]

    @property
    def will_send(self) -> int:
        return sum(1 for i in self.items if i.action == "send")


def _check_address(raw: str) -> tuple[str | None, str | None]:
    """Return (normalized_email, problem)."""
    try:
        normalized = validate_email(raw.strip(), check_deliverability=False).normalized.lower()
    except EmailNotValidError as exc:
        return None, str(exc)
    verdict = validate_recipient_email(normalized)
    if not verdict.valid:
        return normalized, f"{verdict.category}: {verdict.reason}"
    return normalized, None


def _resolve_orders(
    db: Session, job_ids: list[uuid.UUID] | None, order_ids: list[uuid.UUID] | None
) -> tuple[list[uuid.UUID], list[ResendItem]]:
    ordered: list[uuid.UUID] = []
    skipped: list[ResendItem] = []
    if job_ids:
        jobs = {
            j.id: j
            for j in db.execute(select(EmailJob).where(EmailJob.id.in_(job_ids))).scalars()
        }
        for jid in job_ids:
            job = jobs.get(jid)
            if job is None:
                skipped.append(ResendItem(None, None, "", "MISSING", "skip", "Email history record not found."))
            elif job.is_test_email or job.order_id is None:
                skipped.append(
                    ResendItem(None, None, job.recipient, job.state, "skip", "Test emails cannot be resent.")
                )
            elif job.order_id not in ordered:
                ordered.append(job.order_id)
    for oid in order_ids or []:
        if oid not in ordered:
            ordered.append(oid)
    return ordered, skipped


def plan_bulk_resend(
    db: Session,
    *,
    job_ids: list[uuid.UUID] | None,
    order_ids: list[uuid.UUID] | None,
    smtp_account_id: uuid.UUID | None,
    recipient_overrides: dict[uuid.UUID, str] | None,
    remove_from_suppression: bool,
) -> tuple[list[tuple[ResendItem, Order | None]], SmtpAccount | None]:
    """Read-only: decide per order whether it will be sent and why not."""
    target_acct: SmtpAccount | None = None
    if smtp_account_id is not None:
        target_acct = db.execute(select(SmtpAccount).where(SmtpAccount.id == smtp_account_id)).scalar_one_or_none()
        if target_acct is None:
            raise ValueError("Selected SMTP account not found.")
        if target_acct.status == "PAUSED":
            raise ValueError(
                f"SMTP account '{target_acct.name}' is paused ({target_acct.paused_reason or 'paused'}). Resume it first."
            )
        load_smtp_config_for_account(db, target_acct)  # fails early on bad credentials/encryption

    ids, pre_skipped = _resolve_orders(db, job_ids, order_ids)
    if not ids and not pre_skipped:
        raise ValueError("Select at least one email or order to resend.")

    orders = {
        o.id: o
        for o in db.execute(
            select(Order)
            .options(selectinload(Order.customer), selectinload(Order.invoice))
            .where(Order.id.in_(ids))
        ).scalars()
    }
    active_jobs: dict[uuid.UUID, list[EmailJob]] = {}
    if ids:
        for j in db.execute(
            select(EmailJob).where(EmailJob.order_id.in_(ids), EmailJob.state.in_(ACTIVE_STATES + ("SENDING",)))
        ).scalars():
            active_jobs.setdefault(j.order_id, []).append(j)

    overrides = {k: v for k, v in (recipient_overrides or {}).items() if v and v.strip()}
    plan: list[tuple[ResendItem, Order | None]] = [(i, None) for i in pre_skipped]
    for oid in ids:
        order = orders.get(oid)
        if order is None:
            plan.append((ResendItem(oid, None, "", "MISSING", "skip", "Order not found."), None))
            continue
        state = order.invoice.send_status if order.invoice else order.status
        item = ResendItem(oid, order.order_number, order.customer.email, state)
        plan.append((item, order))

        if order.invoice is None:
            item.action, item.reason = "skip", "Order has no invoice."
            continue
        if order.status.upper() == "CANCELLED" or order.invoice.send_status.upper() == "CANCELLED":
            item.action, item.reason = "skip", "Cancelled order."
            continue
        jobs = active_jobs.get(oid, [])
        if any(j.state == "SENDING" for j in jobs):
            item.action, item.reason = "skip", "Currently being sent; try again in a minute."
            continue
        item.supersedes_job_ids = [j.id for j in jobs if j.state in ACTIVE_STATES]

        address = order.customer.email
        if oid in overrides:
            fixed, problem = _check_address(overrides[oid])
            if problem or fixed is None:
                item.action, item.reason = "skip", f"New address rejected: {problem}"
                item.issues.append("invalid")
                continue
            if fixed != normalize_email(address):
                item.new_recipient = fixed
                address = fixed
        else:
            _norm, problem = _check_address(address)
            if problem:
                item.issues.append("invalid")
                item.action, item.reason = "skip", f"Invalid address ({problem}). Enter a corrected email."
                continue

        sup = is_suppressed(db, address)
        if sup is not None:
            item.issues.append("suppressed")
            if remove_from_suppression:
                item.lift_suppression = True
            else:
                item.action = "skip"
                item.reason = f"Suppressed ({sup.reason}). Tick 'remove from suppression list' to send anyway."
    return plan, target_acct


def _rebind_order_email(db: Session, order: Order, new_email: str) -> None:
    old_email = order.customer.email
    existing = db.execute(select(Customer).where(Customer.email == new_email)).scalar_one_or_none()
    if existing is not None:
        order.customer_id = existing.id
        order.customer = existing
    else:
        shared = db.execute(
            select(Order.id).where(Order.customer_id == order.customer_id, Order.id != order.id).limit(1)
        ).first()
        if shared is None:
            order.customer.email = new_email
        else:
            src = order.customer
            new_cust = Customer(
                name=src.name, email=new_email, address=src.address,
                company=src.company, gstin=src.gstin, phone=src.phone,
            )
            db.add(new_cust)
            db.flush()
            order.customer_id = new_cust.id
            order.customer = new_cust
    _record_audit(
        db,
        order_id=order.id,
        action="EDIT_ORDER_CONTACT",
        field_name="customer_email",
        old_value=old_email,
        new_value=new_email,
        reason="Corrected during bulk resend",
    )


def bulk_resend(
    db: Session,
    *,
    idempotency_key: str,
    job_ids: list[uuid.UUID] | None = None,
    order_ids: list[uuid.UUID] | None = None,
    smtp_account_id: uuid.UUID | None = None,
    invoice_output: str | None = None,
    use_active_template: bool | None = None,
    custom_subject: str | None = None,
    scheduled_at: datetime | None = None,
    recipient_overrides: dict[uuid.UUID, str] | None = None,
    remove_from_suppression: bool = False,
    dry_run: bool = False,
) -> BulkResendResult:
    if not dry_run:
        existing = db.execute(select(SendBatch).where(SendBatch.idempotency_key == idempotency_key)).scalar_one_or_none()
        if existing is not None:
            jobs = list(db.execute(select(EmailJob).where(EmailJob.batch_id == existing.id)).scalars())
            items = [
                ResendItem(j.order_id, None, j.recipient, j.state, job_id=j.id) for j in jobs
            ]
            return BulkResendResult(False, True, existing.id, items)

    plan, target_acct = plan_bulk_resend(
        db,
        job_ids=job_ids,
        order_ids=order_ids,
        smtp_account_id=smtp_account_id,
        recipient_overrides=recipient_overrides,
        remove_from_suppression=remove_from_suppression,
    )
    items = [i for i, _ in plan]
    if dry_run:
        db.rollback()
        return BulkResendResult(True, False, None, items)

    to_send = [(i, o) for i, o in plan if i.action == "send" and o is not None]
    if not to_send:
        raise ValueError("Nothing to resend: every selected item was skipped. See the reasons in the preview.")

    now = datetime.now(timezone.utc)
    sched = scheduled_at.astimezone(timezone.utc) if scheduled_at and scheduled_at.tzinfo else (
        scheduled_at.replace(tzinfo=timezone.utc) if scheduled_at else None
    )
    if sched is not None and sched <= now:
        sched = None
    subject = (custom_subject or "").strip() or None
    eff = load_effective_queue_settings(db)
    default_acct = db.execute(select(SmtpAccount).where(SmtpAccount.is_default.is_(True))).scalar_one_or_none()

    batch = SendBatch(
        idempotency_key=idempotency_key,
        total_jobs=len(to_send),
        invoice_output_override=invoice_output,
        use_active_template=use_active_template,
        smtp_account_id=target_acct.id if target_acct else None,
        custom_subject=subject,
        allow_cross_domain=target_acct is not None,
    )
    db.add(batch)
    db.flush()

    superseded_ids: list[uuid.UUID] = []
    for item, order in to_send:
        if item.new_recipient:
            _rebind_order_email(db, order, item.new_recipient)
            item.recipient = item.new_recipient
        if item.lift_suppression:
            remove_suppression(
                db, address=order.customer.email, actor="owner", detail="Lifted for bulk resend"
            )
        superseded_ids.extend(item.supersedes_job_ids)

        if target_acct is not None and order.smtp_account_id != target_acct.id:
            old = order.smtp_account_id
            old_domain = (order.sending_domain or "").strip().lower()
            order.smtp_account_id = target_acct.id
            order.client_key, dom = _derive_pool_identity(target_acct)
            order.sending_domain = dom or None
            if (dom or "") != old_domain:
                order.cross_domain_rerouted = True
            _record_audit(
                db,
                order_id=order.id,
                action="EDIT_ORDER_SMTP_ACCOUNT",
                field_name="smtp_account_id",
                old_value=str(old) if old else "None",
                new_value=f"{target_acct.name} ({target_acct.sender_email})",
                reason="Re-routed during bulk resend",
            )

        acct_id = order.smtp_account_id or (default_acct.id if default_acct else None)
        acct = db.get(SmtpAccount, acct_id) if acct_id else None
        if acct is not None:
            client_key, sending_domain = _derive_pool_identity(acct)
        else:
            cfg = load_smtp_config(db)
            client_key = ""
            sending_domain = cfg.sender_email.split("@", 1)[1].lower() if "@" in cfg.sender_email else ""

        order.invoice.send_status = "QUEUED"
        order.status = "QUEUED"
        job = EmailJob(
            batch_id=batch.id,
            order_id=order.id,
            invoice_id=order.invoice.id,
            smtp_account_id=acct_id,
            client_key=client_key or order.client_key or "",
            sending_domain=sending_domain or order.sending_domain,
            is_test_email=False,
            recipient=order.customer.email,
            envelope_token=f"mn-{uuid.uuid4().hex[:16]}",
            unsubscribe_token=_generate_unsubscribe_token(),
            max_attempts=eff.max_attempts,
            state="QUEUED",
            next_attempt_at=sched,
        )
        db.add(job)
        db.flush()
        item.job_id = job.id
        item.current_state = "QUEUED"
        enqueue_outbox_event(
            db,
            aggregate="email_job",
            aggregate_id=str(job.id),
            event_type="send_invoice",
            idempotency_key="send_attempt_1",
            payload={"job_id": str(job.id), "purpose": "send_attempt_1"},
            available_at=sched or now,
        )

    if superseded_ids:
        for old_job in db.execute(select(EmailJob).where(EmailJob.id.in_(superseded_ids))).scalars():
            old_job.state = "CANCELLED"
            old_job.completed_at = now
            old_job.error_detail = f"Superseded by bulk resend {batch.id}."
            old_job.lease_owner = None
            old_job.lease_until = None
        db.execute(
            update(Outbox)
            .where(
                Outbox.aggregate_id.in_([str(x) for x in superseded_ids]),
                Outbox.status.in_(("pending", "dispatching")),
            )
            .values(status="cancelled")
            .execution_options(synchronize_session=False)
        )

    db.commit()
    return BulkResendResult(False, False, batch.id, items)
