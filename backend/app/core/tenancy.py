"""Per-user data isolation, applied centrally on the database session.

A session that carries ``session.info["owner_id"]`` sees only rows of that owner in every
ORM query (selects, relationship loads, ORM updates/deletes) on tables with an ``owner_id``
column, and new rows get that owner automatically. A session without it (system tasks,
superadmin-only global screens) is unfiltered.

Set the owner with ``set_owner_scope(db, owner_id)``: the API does it per request
(``app.core.auth.owner_scope``) and the worker does it per mail job.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Iterator

from sqlalchemy import event
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria

_INSTALLED = False
OWNER_KEY = "owner_id"
SUPERADMIN_KEY = "owner_is_superadmin"


def owned_models() -> list[type]:
    from app.core.database import Base

    return [m.class_ for m in Base.registry.mappers if "owner_id" in m.columns]


def set_owner_scope(db: Session, owner_id: uuid.UUID | None, *, is_superadmin: bool = False) -> None:
    db.info[OWNER_KEY] = owner_id
    db.info[SUPERADMIN_KEY] = bool(is_superadmin)


def current_owner(db: Session) -> uuid.UUID | None:
    return db.info.get(OWNER_KEY)


@contextlib.contextmanager
def unscoped(db: Session) -> Iterator[Session]:
    """Temporarily see every owner's rows (system-wide counts, superadmin-only screens)."""
    saved = db.info.get(OWNER_KEY)
    db.info[OWNER_KEY] = None
    try:
        yield db
    finally:
        db.info[OWNER_KEY] = saved


def install() -> None:
    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True

    @event.listens_for(Session, "do_orm_execute")
    def _scope_queries(state: ORMExecuteState) -> None:
        owner = state.session.info.get(OWNER_KEY)
        if owner is None:
            return
        if not (state.is_select or state.is_update or state.is_delete):
            return
        if state.is_column_load:
            return
        opts = [
            with_loader_criteria(model, lambda cls: cls.owner_id == owner, include_aliases=True)
            for model in owned_models()
        ]
        opts.extend(_child_criteria(owner))
        state.statement = state.statement.options(*opts)

    @event.listens_for(Session, "before_flush")
    def _stamp_owner(session: Session, _ctx, _instances) -> None:
        owner = session.info.get(OWNER_KEY)
        for obj in session.new:
            if not hasattr(obj, "owner_id") or getattr(obj, "owner_id", None) is not None:
                continue
            inferred = owner or _infer_owner(obj)
            if inferred is not None:
                obj.owner_id = inferred


def _child_criteria(owner: uuid.UUID) -> list:
    """Child tables without their own owner column are visible only through an owned parent."""
    from sqlalchemy import select

    from app.models.import_batch import ImportBatch, ImportRow
    from app.models.order import Order, OrderAuditLog, OrderItem
    from app.models.smtp_account import AccountAuditLog, SmtpAccount
    from app.models.templates import InvoiceTemplate, TemplateFieldMapping, TemplateVersion

    own_templates = select(InvoiceTemplate.id).where(InvoiceTemplate.owner_id == owner)
    own_versions = select(TemplateVersion.id).where(TemplateVersion.template_id.in_(own_templates))
    own_orders = select(Order.id).where(Order.owner_id == owner)
    own_batches = select(ImportBatch.id).where(ImportBatch.owner_id == owner)
    own_accounts = select(SmtpAccount.id).where(SmtpAccount.owner_id == owner)
    return [
        with_loader_criteria(TemplateVersion, TemplateVersion.template_id.in_(own_templates)),
        with_loader_criteria(TemplateFieldMapping, TemplateFieldMapping.version_id.in_(own_versions)),
        with_loader_criteria(OrderItem, OrderItem.order_id.in_(own_orders)),
        with_loader_criteria(OrderAuditLog, OrderAuditLog.order_id.in_(own_orders)),
        with_loader_criteria(ImportRow, ImportRow.batch_id.in_(own_batches)),
        with_loader_criteria(AccountAuditLog, AccountAuditLog.account_id.in_(own_accounts)),
    ]


def _infer_owner(obj: object) -> uuid.UUID | None:
    """Owner from a parent row, for objects created outside a scoped session."""
    for attr in ("order", "batch", "smtp_account", "account"):
        parent = getattr(obj, attr, None)
        if parent is not None and getattr(parent, "owner_id", None) is not None:
            return parent.owner_id
    return None
