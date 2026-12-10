from __future__ import annotations

import email
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import Message

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models.email_job import EmailJob
from app.modules.deliverability.imap_client import ImapConfig, open_imap_connection
from app.modules.queue.suppression import add_suppression

DSN_STATUS_RE = re.compile(r"\b([245]\.\d{1,3}\.\d{1,3})\b")
SMTP_CODE_RE = re.compile(r"\b([45]\d{2})\b")
TOKEN_RE = re.compile(r"\b(mn-[a-f0-9]{12,32})\b", re.IGNORECASE)
MSG_ID_RE = re.compile(r"<([^<>\s]+@[^<>\s]+)>")


@dataclass(frozen=True)
class ParsedDsnBounce:
    bounce_type: str  # HARD | SOFT
    bounce_code: str | None
    bounce_detail: str
    matched_token: str | None
    matched_message_id: str | None
    recipient: str | None


def classify_bounce_type(status_code: str | None, diagnostic: str) -> str:
    code = (status_code or "").strip()
    diag_low = diagnostic.lower()

    if code.startswith("5"):
        return "HARD"
    if code.startswith("4"):
        return "SOFT"

    soft_phrases = (
        "mailbox full",
        "over quota",
        "quota exceeded",
        "try again later",
        "temporarily deferred",
        "greylist",
        "rate limit",
    )
    if any(p in diag_low for p in soft_phrases):
        return "SOFT"

    hard_phrases = (
        "user unknown",
        "no such user",
        "does not exist",
        "mailbox unavailable",
        "unknown user",
        "invalid recipient",
        "undeliverable",
        "permanent",
    )
    if any(p in diag_low for p in hard_phrases):
        return "HARD"

    return "HARD" if "550" in diag_low or "554" in diag_low else "SOFT"


def _extract_text_parts(msg: Message) -> str:
    chunks: list[str] = []
    for part in msg.walk():
        ctype = part.get_content_type().lower()
        if ctype in ("text/plain", "message/delivery-status", "text/rfc822-headers"):
            payload = part.get_payload(decode=True)
            if isinstance(payload, bytes):
                chunks.append(payload.decode("utf-8", errors="replace"))
            else:
                chunks.append(str(part.get_payload()))
    return "\n".join(chunks)


def parse_dsn_message(msg: Message) -> ParsedDsnBounce | None:
    """Parse an RFC 3464 Delivery Status Notification (or common bounce email)."""
    ctype = msg.get_content_type().lower()
    subject = (msg.get("Subject") or "").lower()
    is_dsn_report = ctype == "multipart/report" and (msg.get_param("report-type") or "").lower() == "delivery-status"
    looks_like_bounce = is_dsn_report or any(
        kw in subject for kw in ("undeliver", "delivery status", "mail delivery failed", "returned mail", "failure notice")
    )

    if not looks_like_bounce:
        return None

    status_code: str | None = None
    diagnostic = ""
    recipient: str | None = None
    matched_token: str | None = None
    matched_message_id: str | None = None

    for part in msg.walk():
        part_type = part.get_content_type().lower()
        if part_type == "message/delivery-status":
            raw_dsn = part.get_payload()
            dsn_text = (
                "\n".join(str(p) for p in raw_dsn)
                if isinstance(raw_dsn, list)
                else str(raw_dsn)
            )
            status_m = re.search(r"^Status:\s*([245]\.\d+\.\d+)", dsn_text, re.IGNORECASE | re.MULTILINE)
            if status_m:
                status_code = status_m.group(1)
            diag_m = re.search(
                r"^Diagnostic-Code:\s*(?:smtp;\s*)?(.+)$",
                dsn_text,
                re.IGNORECASE | re.MULTILINE,
            )
            if diag_m:
                diagnostic = diag_m.group(1).strip()
            rcpt_m = re.search(
                r"^(?:Final|Original)-Recipient:\s*(?:rfc822;\s*)?([^\s]+)",
                dsn_text,
                re.IGNORECASE | re.MULTILINE,
            )
            if rcpt_m:
                recipient = rcpt_m.group(1).strip().lower()
            token_m = TOKEN_RE.search(dsn_text)
            if token_m:
                matched_token = token_m.group(1).lower()

        elif part_type in ("message/rfc822", "text/rfc822-headers"):
            inner_payload = part.get_payload()
            inner_msg: Message | None = None
            if isinstance(inner_payload, list) and inner_payload and isinstance(inner_payload[0], Message):
                inner_msg = inner_payload[0]
            else:
                raw_bytes = part.get_payload(decode=True)
                if isinstance(raw_bytes, bytes):
                    inner_msg = email.message_from_bytes(raw_bytes)
                elif isinstance(inner_payload, str):
                    inner_msg = email.message_from_string(inner_payload)
            if inner_msg is not None:
                if not matched_message_id and inner_msg.get("Message-ID"):
                    matched_message_id = inner_msg.get("Message-ID", "").strip().strip("<>").lower()
                if not matched_token and inner_msg.get("X-MailNexa-Job-Token"):
                    matched_token = inner_msg.get("X-MailNexa-Job-Token", "").strip().lower()

    full_text = _extract_text_parts(msg)
    if not matched_token:
        header_candidates = " ".join(
            [
                msg.get("To") or "",
                msg.get("Delivered-To") or "",
                msg.get("X-Original-To") or "",
                full_text,
            ]
        )
        t_m = TOKEN_RE.search(header_candidates)
        if t_m:
            matched_token = t_m.group(1).lower()

    if not matched_message_id:
        for hdr in (msg.get("In-Reply-To"), msg.get("References")):
            if hdr:
                m_id = MSG_ID_RE.search(hdr)
                if m_id:
                    matched_message_id = m_id.group(1).lower()
                    break
        if not matched_message_id:
            m_orig = re.search(r"Original-Message-ID:\s*<([^<>\s]+@[^<>\s]+)>", full_text, re.IGNORECASE)
            if m_orig:
                matched_message_id = m_orig.group(1).lower()

    if not status_code:
        m_stat = DSN_STATUS_RE.search(full_text)
        if m_stat:
            status_code = m_stat.group(1)
        else:
            m_smtp = SMTP_CODE_RE.search(full_text)
            if m_smtp:
                status_code = m_smtp.group(1)

    if not diagnostic:
        diagnostic = (msg.get("Subject") or "Delivery status notification received").strip()

    bounce_type = classify_bounce_type(status_code, diagnostic)
    return ParsedDsnBounce(
        bounce_type=bounce_type,
        bounce_code=status_code,
        bounce_detail=diagnostic[:1000],
        matched_token=matched_token,
        matched_message_id=matched_message_id,
        recipient=recipient,
    )


def match_and_apply_bounce(db: Session, parsed: ParsedDsnBounce) -> EmailJob | None:
    job: EmailJob | None = None

    if parsed.matched_token:
        job = (
            db.execute(
                select(EmailJob)
                .options(joinedload(EmailJob.invoice), joinedload(EmailJob.order))
                .where(EmailJob.envelope_token == parsed.matched_token)
            )
            .unique()
            .scalar_one_or_none()
        )

    if job is None and parsed.matched_message_id:
        candidates = [parsed.matched_message_id, f"<{parsed.matched_message_id}>"]
        job = (
            db.execute(
                select(EmailJob)
                .options(joinedload(EmailJob.invoice), joinedload(EmailJob.order))
                .where(EmailJob.message_id.in_(candidates))
            )
            .unique()
            .scalar_one_or_none()
        )

    if job is None:
        return None

    job.state = "BOUNCED"
    job.bounce_type = parsed.bounce_type
    job.bounce_code = parsed.bounce_code
    job.bounce_detail = parsed.bounce_detail
    job.bounced_at = datetime.now(timezone.utc)
    if not job.error_detail:
        job.error_detail = parsed.bounce_detail

    if job.invoice is not None:
        job.invoice.send_status = "BOUNCED"
    if job.order is not None:
        job.order.status = "BOUNCED"

    # Stage 3 automatic suppression on hard bounce
    if parsed.bounce_type == "HARD":
        add_suppression(
            db,
            address=job.recipient,
            reason="hard_bounce",
            actor="system",
            detail=f"Auto-suppressed on HARD bounce ({parsed.bounce_code or '5xx'}): {parsed.bounce_detail[:250]}",
        )

    db.flush()
    return job


def poll_bounce_mailbox(
    db: Session,
    imap_cfg: ImapConfig,
    *,
    folder: str = "INBOX",
    scan_limit: int = 50,
) -> dict:
    scanned = 0
    matched = 0
    matched_job_ids: list[str] = []

    client = open_imap_connection(imap_cfg)
    try:
        quoted = f'"{folder}"' if " " in folder else folder
        typ, _ = client.select(quoted, readonly=False)
        if typ != "OK":
            raise RuntimeError(f"Could not select IMAP folder '{folder}'.")

        typ, search_data = client.search(None, "UNSEEN")
        msg_nums: list[bytes] = []
        if typ == "OK" and search_data and search_data[0]:
            msg_nums = search_data[0].split()[-scan_limit:]
        else:
            typ, all_data = client.search(None, "ALL")
            if typ == "OK" and all_data and all_data[0]:
                msg_nums = all_data[0].split()[-scan_limit:]

        for num in msg_nums:
            typ, fetched = client.fetch(num, "(RFC822)")
            if typ != "OK" or not fetched:
                continue
            raw_bytes = None
            for part in fetched:
                if isinstance(part, tuple) and len(part) >= 2:
                    raw_bytes = part[1]
                    break
            if not raw_bytes:
                continue
            scanned += 1
            msg = email.message_from_bytes(raw_bytes)
            parsed = parse_dsn_message(msg)
            if parsed is None:
                continue
            job = match_and_apply_bounce(db, parsed)
            if job is not None:
                matched += 1
                matched_job_ids.append(str(job.id))
                try:
                    client.store(num, "+FLAGS", "\\Seen")
                except Exception:
                    pass
    finally:
        try:
            client.logout()
        except Exception:
            pass

    db.commit()
    return {
        "scanned": scanned,
        "matched": matched,
        "matched_job_ids": matched_job_ids,
    }
