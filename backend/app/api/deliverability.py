from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_app_settings
from app.core.crypto import (
    CryptoConfigurationError,
    SecretDecryptionError,
    decrypt_secret,
    encrypt_secret,
)
from app.core.auth import require_superadmin
from app.core.database import get_db
from app.models.deliverability import (
    AuthResult,
    BlocklistCheck,
    BounceMailbox,
    DeliverabilitySignal,
    InboxTest,
    SeedMailbox,
)
from app.models.email_job import EmailJob
from app.models.settings import Settings
from app.models.smtp_account import SmtpAccount
from app.modules.deliverability import (
    ImapConfig,
    assess_deliverability_risk,
    poll_bounce_mailbox,
    run_blocklist_checks,
    run_dns_auth_check,
    run_live_auth_check,
    run_seed_inbox_placement_test,
    test_imap_connection,
)
from app.modules.deliverability.auth_check import evaluate_domain_auth_gate, parse_authentication_results
from app.modules.queue.suppression import add_suppression
from app.schemas.deliverability import (
    ArfComplaintIn,
    AuthGateCheckOut,
    AuthResultOut,
    BlocklistCheckOut,
    BounceMailboxIn,
    BounceMailboxOut,
    BouncePollOut,
    BouncedJobOut,
    DeliverabilitySignalOut,
    DeliverabilitySummaryOut,
    DomainAuthGateItemOut,
    FblSignalIn,
    HookIngestOut,
    ImapTestOut,
    InboxTestOut,
    RiskAssessmentOut,
    RiskSignalOut,
    RunChecksIn,
    RunInboxTestIn,
    SeedMailboxIn,
    SeedMailboxOut,
)
from app.services.send_service import SmtpNotConfiguredError, load_smtp_config

router = APIRouter(prefix="/api/deliverability", tags=["deliverability"])


def _seed_out(row: SeedMailbox) -> SeedMailboxOut:
    return SeedMailboxOut(
        id=row.id,
        provider=row.provider,
        email_address=row.email_address,
        imap_host=row.imap_host,
        imap_port=row.imap_port,
        security_mode=row.security_mode,  # type: ignore[arg-type]
        username=row.username,
        has_password=bool(row.encrypted_password),
        spam_folder=row.spam_folder,
        is_active=row.is_active,
        last_test_status=row.last_test_status,
        last_test_message=row.last_test_message,
        last_tested_at=row.last_tested_at,
    )


def _bounce_out(row: BounceMailbox | None) -> BounceMailboxOut:
    if row is None:
        return BounceMailboxOut(
            is_configured=False,
            email_address="",
            imap_host="",
            imap_port=993,
            security_mode="SSL_TLS",
            username="",
            has_password=False,
            folder="INBOX",
            use_verp=False,
        )
    return BounceMailboxOut(
        is_configured=bool(row.imap_host.strip() and row.username.strip()),
        email_address=row.email_address,
        imap_host=row.imap_host,
        imap_port=row.imap_port,
        security_mode=row.security_mode,  # type: ignore[arg-type]
        username=row.username,
        has_password=bool(row.encrypted_password),
        folder=row.folder,
        use_verp=row.use_verp,
        last_poll_status=row.last_poll_status,
        last_poll_message=row.last_poll_message,
        last_polled_at=row.last_polled_at,
    )


def _auth_out(row: AuthResult | None) -> AuthResultOut | None:
    if row is None:
        return None
    return AuthResultOut(
        id=row.id,
        domain=row.domain,
        dkim_selector=row.dkim_selector,
        spf=row.spf,
        dkim=row.dkim,
        dmarc=row.dmarc,
        spf_aligned=row.spf_aligned,
        dkim_aligned=row.dkim_aligned,
        alignment=row.alignment,
        source=row.source,
        raw=row.raw,
        created_at=row.created_at,
    )


def _decrypt_mailbox_password(encrypted_password: str) -> str:
    if not encrypted_password:
        return ""
    app_settings = get_app_settings()
    try:
        return decrypt_secret(encrypted_password, app_settings.mailnexa_encryption_key)
    except (CryptoConfigurationError, SecretDecryptionError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


def _build_summary(db: Session) -> DeliverabilitySummaryOut:
    smtp_settings = db.execute(select(Settings)).scalar_one_or_none()
    domain = None
    smtp_host = None
    if smtp_settings and smtp_settings.sender_email and "@" in smtp_settings.sender_email:
        domain = smtp_settings.sender_email.strip().lower().partition("@")[2]
    if smtp_settings and smtp_settings.smtp_host:
        smtp_host = smtp_settings.smtp_host.strip()

    auth_query_dns = select(AuthResult).where(AuthResult.source == "dns")
    auth_query_live = select(AuthResult).where(AuthResult.source == "live")
    if domain:
        auth_query_dns = auth_query_dns.where(AuthResult.domain == domain)
        auth_query_live = auth_query_live.where(AuthResult.domain == domain)

    latest_dns = db.execute(auth_query_dns.order_by(AuthResult.created_at.desc()).limit(1)).scalar_one_or_none()
    latest_live = db.execute(auth_query_live.order_by(AuthResult.created_at.desc()).limit(1)).scalar_one_or_none()

    # Prefer live result over DNS-only guess when available (and not strictly error)
    preferred_auth = latest_live if (latest_live and latest_live.spf != "ERROR") else (latest_dns or latest_live)

    latest_bl_run = db.execute(
        select(BlocklistCheck.run_id).order_by(BlocklistCheck.created_at.desc()).limit(1)
    ).scalar_one_or_none()
    blocklists = (
        list(
            db.execute(
                select(BlocklistCheck)
                .where(BlocklistCheck.run_id == latest_bl_run)
                .order_by(BlocklistCheck.target_type.asc(), BlocklistCheck.list_name.asc())
            ).scalars()
        )
        if latest_bl_run
        else []
    )

    latest_inbox_run = db.execute(
        select(InboxTest.run_id).order_by(InboxTest.created_at.desc()).limit(1)
    ).scalar_one_or_none()
    inbox_tests = (
        list(
            db.execute(
                select(InboxTest)
                .where(InboxTest.run_id == latest_inbox_run)
                .order_by(InboxTest.provider.asc(), InboxTest.created_at.asc())
            ).scalars()
        )
        if latest_inbox_run
        else []
    )

    bounced_jobs = list(
        db.execute(
            select(EmailJob)
            .options(joinedload(EmailJob.order))
            .where(EmailJob.state == "BOUNCED")
            .order_by(EmailJob.bounced_at.desc())
            .limit(25)
        )
        .unique()
        .scalars()
    )
    total_sent_jobs = db.execute(
        select(func.count(EmailJob.id)).where(
            EmailJob.state.in_(("ACCEPTED", "REJECTED", "BOUNCED")),
            EmailJob.is_test_email.is_(False),
        )
    ).scalar_one()

    seeds = list(
        db.execute(select(SeedMailbox).order_by(SeedMailbox.provider.asc(), SeedMailbox.created_at.asc())).scalars()
    )
    bounce_mb = db.execute(select(BounceMailbox)).scalar_one_or_none()

    assessment = assess_deliverability_risk(
        auth_result=(
            {
                "spf": preferred_auth.spf,
                "dkim": preferred_auth.dkim,
                "dmarc": preferred_auth.dmarc,
                "spf_aligned": preferred_auth.spf_aligned,
                "dkim_aligned": preferred_auth.dkim_aligned,
                "alignment": preferred_auth.alignment,
                "source": preferred_auth.source,
                "raw": preferred_auth.raw,
            }
            if preferred_auth
            else None
        ),
        blocklist_checks=[
            {
                "target_type": b.target_type,
                "target": b.target,
                "list_name": b.list_name,
                "listed": b.listed,
                "status": b.status,
            }
            for b in blocklists
        ],
        inbox_tests=[
            {
                "provider": t.provider,
                "placement": t.placement,
            }
            for t in inbox_tests
        ],
        bounced_jobs=[{"bounce_type": j.bounce_type} for j in bounced_jobs],
        total_sent_jobs=total_sent_jobs,
    )

    return DeliverabilitySummaryOut(
        domain=domain,
        smtp_host=smtp_host,
        risk=RiskAssessmentOut(
            level=assessment.level,
            disclaimer=assessment.disclaimer,
            signals=[
                RiskSignalOut(
                    category=s.category,
                    severity=s.severity,
                    observation=s.observation,
                    fix=s.fix,
                )
                for s in assessment.signals
            ],
            evaluated_at=assessment.evaluated_at,
        ),
        preferred_auth=_auth_out(preferred_auth),
        latest_dns_auth=_auth_out(latest_dns),
        latest_live_auth=_auth_out(latest_live),
        blocklists=[
            BlocklistCheckOut(
                id=b.id,
                run_id=b.run_id,
                target_type=b.target_type,
                target=b.target,
                list_name=b.list_name,
                list_zone=b.list_zone,
                listed=b.listed,
                status=b.status,
                response_text=b.response_text,
                created_at=b.created_at,
            )
            for b in blocklists
        ],
        inbox_tests=[
            InboxTestOut(
                id=t.id,
                run_id=t.run_id,
                seed_mailbox_id=t.seed_mailbox_id,
                provider=t.provider,
                seed_address=t.seed_address,
                placement=t.placement,
                folder_found=t.folder_found,
                message_id=t.message_id,
                auth_results_raw=t.auth_results_raw,
                error_detail=t.error_detail,
                created_at=t.created_at,
            )
            for t in inbox_tests
        ],
        recent_bounces=[
            BouncedJobOut(
                id=j.id,
                order_number=j.order.order_number if j.order else None,
                recipient=j.recipient,
                bounce_type=j.bounce_type,
                bounce_code=j.bounce_code,
                bounce_detail=j.bounce_detail,
                bounced_at=j.bounced_at,
            )
            for j in bounced_jobs
        ],
        seed_mailboxes=[_seed_out(s) for s in seeds],
        bounce_mailbox=_bounce_out(bounce_mb),
    )


@router.get("/summary", response_model=DeliverabilitySummaryOut)
def get_deliverability_summary(db: Session = Depends(get_db)) -> DeliverabilitySummaryOut:
    return _build_summary(db)


@router.post("/run-checks", response_model=DeliverabilitySummaryOut)
def run_deliverability_checks(
    payload: RunChecksIn | None = None,
    db: Session = Depends(get_db),
) -> DeliverabilitySummaryOut:
    smtp_settings = db.execute(select(Settings)).scalar_one_or_none()
    if not smtp_settings or not smtp_settings.sender_email or "@" not in smtp_settings.sender_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Configure SMTP sender email in SMTP Settings before running domain checks.",
        )

    domain = smtp_settings.sender_email.strip().lower().partition("@")[2]
    dkim_selector = payload.dkim_selector if payload else None
    run_live = payload.run_live_auth if payload else True
    ip_override = payload.ip_override if payload else None

    # 1. DNS SPF/DKIM/DMARC check
    dns_res = run_dns_auth_check(domain, dkim_selector=dkim_selector)
    db.add(
        AuthResult(
            domain=dns_res["domain"],
            dkim_selector=dns_res["dkim_selector"],
            spf=dns_res["spf"],
            dkim=dns_res["dkim"],
            dmarc=dns_res["dmarc"],
            spf_aligned=dns_res["spf_aligned"],
            dkim_aligned=dns_res["dkim_aligned"],
            alignment=dns_res["alignment"],
            source="dns",
            raw=dns_res["raw"],
        )
    )

    # 2. Live auth check if requested and an active seed mailbox + SMTP config exist
    if run_live:
        seed = db.execute(
            select(SeedMailbox).where(SeedMailbox.is_active.is_(True)).order_by(SeedMailbox.created_at.asc())
        ).scalars().first()
        if seed is not None:
            try:
                smtp_cfg = load_smtp_config(db)
                imap_pw = _decrypt_mailbox_password(seed.encrypted_password)
                imap_cfg = ImapConfig(
                    host=seed.imap_host,
                    port=seed.imap_port,
                    security_mode=seed.security_mode,
                    username=seed.username,
                    password=imap_pw,
                )
                live_res = run_live_auth_check(
                    smtp_cfg,
                    seed_address=seed.email_address,
                    provider=seed.provider,
                    imap_cfg=imap_cfg,
                    spam_folder=seed.spam_folder,
                )
                db.add(
                    AuthResult(
                        domain=live_res["domain"],
                        dkim_selector=dkim_selector,
                        spf=live_res["spf"],
                        dkim=live_res["dkim"],
                        dmarc=live_res["dmarc"],
                        spf_aligned=live_res["spf_aligned"],
                        dkim_aligned=live_res["dkim_aligned"],
                        alignment=live_res["alignment"],
                        source="live",
                        raw=live_res["raw"],
                    )
                )
            except (SmtpNotConfiguredError, CryptoConfigurationError, SecretDecryptionError):
                pass

    # 3. Blocklist checks (domain + SMTP IP / override)
    bl_run_id = uuid.uuid4()
    bl_rows = run_blocklist_checks(
        domain=domain,
        smtp_host=smtp_settings.smtp_host,
        ip_override=ip_override,
    )
    for row in bl_rows:
        db.add(
            BlocklistCheck(
                run_id=bl_run_id,
                target_type=row["target_type"],
                target=row["target"],
                list_name=row["list_name"],
                list_zone=row["list_zone"],
                listed=row["listed"],
                status=row["status"],
                response_text=row["response_text"],
            )
        )

    db.commit()
    return _build_summary(db)


@router.post("/inbox-test", response_model=DeliverabilitySummaryOut)
def run_inbox_placement_test_endpoint(
    payload: RunInboxTestIn | None = None,
    db: Session = Depends(get_db),
) -> DeliverabilitySummaryOut:
    try:
        smtp_cfg = load_smtp_config(db)
    except (SmtpNotConfiguredError, CryptoConfigurationError, SecretDecryptionError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    seeds = list(
        db.execute(select(SeedMailbox).where(SeedMailbox.is_active.is_(True)).order_by(SeedMailbox.provider.asc())).scalars()
    )
    if not seeds:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Register at least one active seed mailbox (Gmail, Outlook, Yahoo) before running an inbox test.",
        )

    seed_payloads: list[dict] = []
    for s in seeds:
        pw = _decrypt_mailbox_password(s.encrypted_password)
        seed_payloads.append(
            {
                "id": s.id,
                "provider": s.provider,
                "email_address": s.email_address,
                "spam_folder": s.spam_folder,
                "imap_cfg": ImapConfig(
                    host=s.imap_host,
                    port=s.imap_port,
                    security_mode=s.security_mode,
                    username=s.username,
                    password=pw,
                ),
            }
        )

    app_settings = get_app_settings()
    app_settings.temp_invoice_path.mkdir(parents=True, exist_ok=True)
    wait_seconds = payload.wait_seconds if payload else 20

    results = run_seed_inbox_placement_test(
        smtp_cfg,
        seed_payloads,
        temp_dir=app_settings.temp_invoice_path,
        wait_seconds=wait_seconds,
    )

    run_id = uuid.uuid4()
    from_domain = smtp_cfg.sender_email.strip().lower().partition("@")[2]
    live_auth_recorded = False

    for res in results:
        db.add(
            InboxTest(
                run_id=run_id,
                seed_mailbox_id=res["id"],
                provider=res["provider"],
                seed_address=res["email_address"],
                placement=res["placement"],
                folder_found=res.get("folder_found"),
                message_id=res.get("message_id"),
                auth_results_raw=res.get("auth_results_raw"),
                error_detail=res.get("error_detail"),
            )
        )
        # Opportunistically record a live AuthResult from the delivered seed invoice email
        if not live_auth_recorded and res.get("auth_results_raw"):
            parsed = parse_authentication_results([res["auth_results_raw"]], from_domain)
            parsed["provider"] = res["provider"]
            parsed["message_id"] = res.get("message_id")
            db.add(
                AuthResult(
                    domain=from_domain,
                    dkim_selector=None,
                    spf=parsed["spf"],
                    dkim=parsed["dkim"],
                    dmarc=parsed["dmarc"],
                    spf_aligned=parsed["spf_aligned"],
                    dkim_aligned=parsed["dkim_aligned"],
                    alignment=parsed["alignment"],
                    source="live",
                    raw=parsed,
                )
            )
            live_auth_recorded = True

    db.commit()
    return _build_summary(db)


@router.get("/seeds", response_model=list[SeedMailboxOut])
def list_seed_mailboxes(db: Session = Depends(get_db)) -> list[SeedMailboxOut]:
    rows = list(db.execute(select(SeedMailbox).order_by(SeedMailbox.provider.asc())).scalars())
    return [_seed_out(r) for r in rows]


@router.post("/seeds", response_model=SeedMailboxOut, status_code=status.HTTP_201_CREATED)
def add_seed_mailbox(payload: SeedMailboxIn, db: Session = Depends(get_db)) -> SeedMailboxOut:
    app_settings = get_app_settings()
    if not payload.password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="IMAP password or app password is required for a new seed mailbox.",
        )
    try:
        encrypted = encrypt_secret(payload.password, app_settings.mailnexa_encryption_key)
    except CryptoConfigurationError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc

    row = SeedMailbox(
        provider=payload.provider,
        email_address=str(payload.email_address).strip().lower(),
        imap_host=payload.imap_host.strip(),
        imap_port=payload.imap_port,
        security_mode=payload.security_mode,
        username=payload.username.strip(),
        encrypted_password=encrypted,
        spam_folder=payload.spam_folder.strip() if payload.spam_folder else None,
        is_active=payload.is_active,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _seed_out(row)


@router.delete("/seeds/{seed_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_seed_mailbox(seed_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    row = db.execute(select(SeedMailbox).where(SeedMailbox.id == seed_id)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Seed mailbox not found.")
    db.delete(row)
    db.commit()


@router.post("/seeds/{seed_id}/test", response_model=ImapTestOut)
def test_seed_mailbox(seed_id: uuid.UUID, db: Session = Depends(get_db)) -> ImapTestOut:
    row = db.execute(select(SeedMailbox).where(SeedMailbox.id == seed_id)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Seed mailbox not found.")

    pw = _decrypt_mailbox_password(row.encrypted_password)
    ok, msg = test_imap_connection(
        ImapConfig(
            host=row.imap_host,
            port=row.imap_port,
            security_mode=row.security_mode,
            username=row.username,
            password=pw,
        )
    )
    now = datetime.now(timezone.utc)
    row.last_test_status = "SUCCESS" if ok else "FAILED"
    row.last_test_message = msg
    row.last_tested_at = now
    db.commit()
    return ImapTestOut(success=ok, message=msg, tested_at=now)


@router.get("/bounce-mailbox", response_model=BounceMailboxOut)
def get_bounce_mailbox(db: Session = Depends(get_db)) -> BounceMailboxOut:
    row = db.execute(select(BounceMailbox)).scalar_one_or_none()
    return _bounce_out(row)


@router.put("/bounce-mailbox", response_model=BounceMailboxOut)
def save_bounce_mailbox(payload: BounceMailboxIn, db: Session = Depends(get_db)) -> BounceMailboxOut:
    app_settings = get_app_settings()
    row = db.execute(select(BounceMailbox)).scalar_one_or_none()
    if row is None:
        row = BounceMailbox()
        db.add(row)

    row.email_address = str(payload.email_address).strip().lower()
    row.imap_host = payload.imap_host.strip()
    row.imap_port = payload.imap_port
    row.security_mode = payload.security_mode
    row.username = payload.username.strip()
    row.folder = payload.folder.strip() or "INBOX"
    row.use_verp = payload.use_verp

    if payload.password is not None and payload.password != "":
        try:
            row.encrypted_password = encrypt_secret(payload.password, app_settings.mailnexa_encryption_key)
        except CryptoConfigurationError as exc:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc

    db.commit()
    db.refresh(row)
    return _bounce_out(row)


@router.post("/bounce-mailbox/test", response_model=ImapTestOut)
def test_bounce_mailbox(db: Session = Depends(get_db)) -> ImapTestOut:
    row = db.execute(select(BounceMailbox)).scalar_one_or_none()
    if row is None or not row.imap_host.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Bounce mailbox is not configured yet.",
        )
    pw = _decrypt_mailbox_password(row.encrypted_password)
    ok, msg = test_imap_connection(
        ImapConfig(
            host=row.imap_host,
            port=row.imap_port,
            security_mode=row.security_mode,
            username=row.username,
            password=pw,
        )
    )
    now = datetime.now(timezone.utc)
    row.last_poll_status = "SUCCESS" if ok else "FAILED"
    row.last_poll_message = msg
    row.last_polled_at = now
    db.commit()
    return ImapTestOut(success=ok, message=msg, tested_at=now)


@router.post("/bounces/poll", response_model=BouncePollOut)
def poll_bounces_now(db: Session = Depends(get_db)) -> BouncePollOut:
    row = db.execute(select(BounceMailbox)).scalar_one_or_none()
    if row is None or not row.imap_host.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Configure a bounce mailbox before polling for bounces.",
        )
    pw = _decrypt_mailbox_password(row.encrypted_password)
    imap_cfg = ImapConfig(
        host=row.imap_host,
        port=row.imap_port,
        security_mode=row.security_mode,
        username=row.username,
        password=pw,
    )
    now = datetime.now(timezone.utc)
    try:
        res = poll_bounce_mailbox(db, imap_cfg, folder=row.folder)
        row.last_poll_status = "SUCCESS"
        row.last_poll_message = f"Scanned {res['scanned']} message(s), matched {res['matched']} bounce(s)."
        row.last_polled_at = now
        db.commit()
        return BouncePollOut(
            scanned=res["scanned"],
            matched=res["matched"],
            matched_job_ids=res["matched_job_ids"],
            polled_at=now,
        )
    except Exception as exc:
        row.last_poll_status = "FAILED"
        row.last_poll_message = str(exc)
        row.last_polled_at = now
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


def _to_signal_out(sig: DeliverabilitySignal) -> DeliverabilitySignalOut:
    return DeliverabilitySignalOut(
        id=sig.id,
        provider=sig.provider,
        domain=sig.domain_or_ip,
        signal_type=sig.signal_type,
        recipient=sig.recipient,
        severity=sig.status,
        summary=sig.detail,
        raw_payload=sig.raw or {},
        created_at=sig.created_at,
    )


def _extract_arf_fields(raw_report: str) -> dict:
    """Parse RFC 5965 Abuse Reporting Format (ARF) key-value lines and target addresses."""
    fields: dict[str, str] = {}
    recipients: list[str] = []
    for line in raw_report.splitlines():
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        key = k.strip().lower()
        val = v.strip()
        if not val:
            continue
        if key in ("feedback-type", "reporting-mta", "source-ip", "arrival-date", "user-agent"):
            fields.setdefault(key, val)
        if key in ("original-rcpt-to", "final-recipient", "x-original-to", "to"):
            cleaned = val.replace("rfc822;", "").strip()
            for match in re.findall(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", cleaned):
                low = match.lower()
                if low not in recipients:
                    recipients.append(low)
    return {"fields": fields, "recipients": recipients}


@router.get("/auth-gate", response_model=AuthGateCheckOut)
def get_auth_gate_status(
    domains: str | None = Query(default=None, description="Comma-separated list of sending domains to check."),
    db: Session = Depends(get_db),
) -> AuthGateCheckOut:
    """Return SPF+DKIM+DMARC auth-gate status per sending domain for pre-send enforcement and UI warnings."""
    app_settings = get_app_settings()
    domain_list: list[str] = []
    if domains and domains.strip():
        for raw_d in domains.split(","):
            d = raw_d.strip().lower()
            if d and d not in domain_list:
                domain_list.append(d)
    else:
        acct_domains = db.execute(select(SmtpAccount.sender_domain)).scalars().all()
        for d in acct_domains:
            clean = (d or "").strip().lower()
            if clean and clean not in domain_list:
                domain_list.append(clean)
        if not domain_list:
            settings_row = db.execute(select(Settings)).scalar_one_or_none()
            if settings_row and settings_row.sender_email and "@" in settings_row.sender_email:
                domain_list.append(settings_row.sender_email.split("@", 1)[1].strip().lower())

    items: list[DomainAuthGateItemOut] = []
    all_passed = True
    for domain in domain_list:
        gate = evaluate_domain_auth_gate(db, domain)
        passed = bool(gate.get("allowed"))
        if not passed:
            all_passed = False
        reason_str = (gate.get("reason") or "").strip()
        items.append(
            DomainAuthGateItemOut(
                domain=gate.get("domain") or domain,
                passed=passed,
                override_allowed=bool(app_settings.auth_gate_allow_override),
                spf_status=gate.get("spf") or "MISSING",
                dkim_status=gate.get("dkim") or "MISSING",
                dmarc_status=gate.get("dmarc") or "MISSING",
                alignment_status="PASS" if passed else "UNKNOWN",
                source=gate.get("source"),
                stale=bool(gate.get("stale")),
                checked_at=gate.get("checked_at"),
                reasons=[reason_str] if reason_str else [],
                recommended_fix=(
                    None
                    if passed
                    else f"Verify SPF, DKIM, and DMARC TXT records for {domain} on Deliverability."
                ),
            )
        )

    return AuthGateCheckOut(
        auth_gate_enabled=bool(app_settings.auth_gate_enabled),
        override_allowed=bool(app_settings.auth_gate_allow_override),
        all_passed=all_passed,
        domains=items,
    )


@router.post("/hooks/arf", response_model=HookIngestOut, dependencies=[Depends(require_superadmin)])
def ingest_arf_complaint(payload: ArfComplaintIn, db: Session = Depends(get_db)) -> HookIngestOut:
    """Parse RFC 5965 ARF feedback reports (or JSON complaint events) and auto-suppress complainers."""
    parsed = _extract_arf_fields(payload.raw_report) if payload.raw_report else {"fields": {}, "recipients": []}
    fields = parsed["fields"]

    candidates: list[str] = []
    for addr in ([payload.recipient] if payload.recipient else []) + list(payload.recipients) + list(parsed["recipients"]):
        if addr:
            for match in re.findall(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", addr):
                low = match.lower()
                if low not in candidates:
                    candidates.append(low)

    feedback_type = (fields.get("feedback-type") or payload.feedback_type or "abuse").strip().lower()
    domain = (payload.domain or "").strip().lower()
    if not domain and candidates:
        domain = candidates[0].split("@", 1)[1].lower()
    domain = domain or "unknown"

    suppressed: list[str] = []
    should_suppress = feedback_type in ("abuse", "complaint", "fraud", "opt-out", "unsubscribe", "not-spam")
    for addr in candidates:
        if should_suppress and feedback_type != "not-spam":
            add_suppression(
                db,
                address=addr,
                reason="complaint",
                actor="arf_hook",
                detail=f"ARF feedback-type={feedback_type}" + (f" mta={fields.get('reporting-mta') or payload.reporting_mta}" if (fields.get("reporting-mta") or payload.reporting_mta) else ""),
            )
            suppressed.append(addr)

    summary = (
        payload.summary
        or f"ARF {feedback_type} report for {', '.join(candidates) if candidates else 'unknown recipient'}"
    )
    sig = DeliverabilitySignal(
        provider="arf",
        signal_type=feedback_type,
        domain_or_ip=domain,
        recipient=candidates[0] if candidates else None,
        status="HIGH" if suppressed else "INFO",
        detail=summary[:1000],
        raw={
            "feedback_type": feedback_type,
            "fields": fields,
            "recipients": candidates,
            "source_ip": fields.get("source-ip") or payload.source_ip,
            "reporting_mta": fields.get("reporting-mta") or payload.reporting_mta,
        },
    )
    db.add(sig)
    db.commit()
    db.refresh(sig)
    return HookIngestOut(suppressed_addresses=suppressed, signal=_to_signal_out(sig))


@router.post("/hooks/fbl-signals", response_model=HookIngestOut, dependencies=[Depends(require_superadmin)])
def ingest_fbl_signal(payload: FblSignalIn, db: Session = Depends(get_db)) -> HookIngestOut:
    """Ingest Google Postmaster / Microsoft SNDS / FBL reputation & complaint signals."""
    candidates: list[str] = []
    for addr in ([payload.recipient] if payload.recipient else []) + list(payload.recipients):
        if addr and "@" in addr:
            low = addr.strip().lower()
            if low not in candidates:
                candidates.append(low)

    sig_type = payload.signal_type.strip().lower()
    provider = payload.provider.strip().lower()
    suppressed: list[str] = []
    for addr in candidates:
        add_suppression(
            db,
            address=addr,
            reason="complaint",
            actor=f"fbl:{provider}",
            detail=payload.summary or f"{provider} {sig_type} signal",
        )
        suppressed.append(addr)

    severity = payload.severity.strip().upper()
    if payload.spam_rate is not None and payload.spam_rate >= 0.003 and severity in ("INFO", "WARN"):
        severity = "CRITICAL"
    elif payload.spam_rate is not None and payload.spam_rate >= 0.001 and severity == "INFO":
        severity = "WARN"

    summary = payload.summary
    if not summary:
        rate_part = f" spam_rate={payload.spam_rate:.4%}" if payload.spam_rate is not None else ""
        summary = f"{provider} {sig_type} ({severity}){rate_part}"

    sig = DeliverabilitySignal(
        provider=provider,
        signal_type=sig_type,
        domain_or_ip=payload.domain.strip().lower(),
        recipient=candidates[0] if candidates else None,
        spam_rate=f"{payload.spam_rate:.6g}" if payload.spam_rate is not None else None,
        status=severity,
        detail=summary[:1000],
        raw={
            **(payload.raw_payload or {}),
            **({"spam_rate": payload.spam_rate} if payload.spam_rate is not None else {}),
            **({"recipients": candidates} if candidates else {}),
        },
    )
    db.add(sig)
    db.commit()
    db.refresh(sig)
    return HookIngestOut(suppressed_addresses=suppressed, signal=_to_signal_out(sig))


@router.get("/hooks/fbl-signals", response_model=list[DeliverabilitySignalOut], dependencies=[Depends(require_superadmin)])
def list_fbl_signals(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[DeliverabilitySignalOut]:
    rows = list(
        db.execute(
            select(DeliverabilitySignal).order_by(DeliverabilitySignal.created_at.desc()).limit(limit)
        ).scalars()
    )
    return [_to_signal_out(r) for r in rows]
