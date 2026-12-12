"""Prepaid sending credits.

* 1 credit per mail that the SMTP server accepted (failed/rejected mail is free).
* The superadmin is unlimited.
* Prepaid: a user can't queue more mail than (balance - mail already waiting to be sent).
* At 0 credits, the worker holds a user's waiting mail until the superadmin tops up.
* No online payment: users contact the superadmin (Telegram / WhatsApp) to buy credits.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import event, func, insert, select, update
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session

from app.models.email_job import EmailJob
from app.models.user import CREDIT_DEDUCT, CREDIT_SEND, CREDIT_TOPUP, ROLE_SUPERADMIN, CreditLedger, User

logger = logging.getLogger(__name__)

OUT_OF_CREDITS = "Out of credits"
WAITING_STATES = ("QUEUED", "RETRYING", "SENDING")
_INSTALLED = False


class InsufficientCredits(ValueError):
    pass


@dataclass(frozen=True)
class CreditStatus:
    unlimited: bool
    balance: int
    reserved: int  # mail waiting to be sent (not charged yet)

    @property
    def available(self) -> int:
        return self.balance - self.reserved


def _owner(db: Session, owner_id: uuid.UUID | None) -> User | None:
    return db.get(User, owner_id) if owner_id is not None else None


def credit_status(db: Session, owner_id: uuid.UUID | None) -> CreditStatus:
    user = _owner(db, owner_id)
    if user is None or user.role == ROLE_SUPERADMIN:
        return CreditStatus(True, 0, 0)
    reserved = db.execute(
        select(func.count())
        .select_from(EmailJob)
        .where(EmailJob.owner_id == user.id, EmailJob.state.in_(WAITING_STATES))
    ).scalar_one()
    db.refresh(user, attribute_names=["credit_balance"])
    return CreditStatus(False, int(user.credit_balance), int(reserved))


def contact_hint(db: Session) -> str:
    from app.modules.queue.queue_settings import get_queue_settings_row

    row = get_queue_settings_row(db)
    ways = []
    if row is not None and (row.contact_telegram or "").strip():
        ways.append(f"Telegram {row.contact_telegram.strip()}")
    if row is not None and (row.contact_whatsapp or "").strip():
        ways.append(f"WhatsApp {row.contact_whatsapp.strip()}")
    return f"Contact the admin to buy credits ({' or '.join(ways)})." if ways else "Contact the admin to buy credits."


def require_credits(db: Session, owner_id: uuid.UUID | None, needed: int) -> None:
    """Prepaid check before queueing `needed` new mails (counting mail already waiting)."""
    if needed <= 0:
        return
    st = credit_status(db, owner_id)
    if st.unlimited or st.available >= needed:
        return
    waiting = f", {st.reserved} already waiting to send" if st.reserved else ""
    raise InsufficientCredits(
        f"Not enough credits: this needs {needed}, you have {max(st.available, 0)} available "
        f"(balance {st.balance}{waiting}). {contact_hint(db)}"
    )


def adjust_credits(
    db: Session, user: User, delta: int, *, note: str | None, by: User | None
) -> CreditLedger:
    """Superadmin top-up (delta > 0) or correction (delta < 0, never below 0)."""
    if delta == 0:
        raise ValueError("Enter a number of credits other than 0.")
    if user.role == ROLE_SUPERADMIN:
        raise ValueError("The superadmin has unlimited credits.")
    locked = db.execute(select(User).where(User.id == user.id).with_for_update()).scalar_one()
    if delta < 0 and locked.credit_balance + delta < 0:
        raise ValueError(f"Can't deduct {-delta}: the balance is only {locked.credit_balance}.")
    locked.credit_balance = locked.credit_balance + delta
    entry = CreditLedger(
        user_id=locked.id,
        delta=delta,
        balance_after=locked.credit_balance,
        kind=CREDIT_TOPUP if delta > 0 else CREDIT_DEDUCT,
        note=(note or "").strip()[:500] or None,
        created_by_id=by.id if by else None,
    )
    db.add(entry)
    return entry


def install() -> None:
    """Charge 1 credit whenever a mail job becomes ACCEPTED, in the same transaction, once per job."""
    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True

    @event.listens_for(Session, "before_flush")
    def _charge_accepted(session: Session, _ctx, _instances) -> None:
        for obj in list(session.new) + list(session.dirty):
            if not isinstance(obj, EmailJob) or obj.state != "ACCEPTED" or obj.owner_id is None:
                continue
            changed = sa_inspect(obj).attrs.state.history
            if obj in session.dirty and not changed.has_changes():
                continue
            _charge(session, obj)


def _charge(session: Session, job: EmailJob) -> None:
    conn = session.connection()
    role = conn.execute(select(User.role).where(User.id == job.owner_id)).scalar_one_or_none()
    if role is None or role == ROLE_SUPERADMIN:
        return
    if job.id is not None:
        already = conn.execute(
            select(CreditLedger.id).where(CreditLedger.email_job_id == job.id)
        ).scalar_one_or_none()
        if already is not None:
            return
    if job.id is None:
        job.id = uuid.uuid4()
    new_balance = conn.execute(
        update(User)
        .where(User.id == job.owner_id)
        .values(credit_balance=User.credit_balance - 1)
        .returning(User.credit_balance)
    ).scalar_one()
    conn.execute(
        insert(CreditLedger).values(
            id=uuid.uuid4(),
            user_id=job.owner_id,
            delta=-1,
            balance_after=new_balance,
            kind=CREDIT_SEND,
            note=f"Sent to {job.recipient}",
            email_job_id=job.id,
        )
    )
    logger.info("credit_charged owner_id=%s job_id=%s balance_after=%s", job.owner_id, job.id, new_balance)
