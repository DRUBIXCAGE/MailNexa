from __future__ import annotations

import re
import time
from dataclasses import dataclass
from email.message import Message
from email.utils import make_msgid, parseaddr

import dns.exception
import dns.resolver

from app.modules.deliverability.imap_client import (
    ImapConfig,
    find_message_by_id_in_folder,
    open_imap_connection,
    resolve_spam_folders,
)
from app.services.smtp_service import SmtpConfig, send_email_via_smtp

COMMON_DKIM_SELECTORS = ("default", "selector1", "selector2", "google", "mail", "dkim", "s1", "s2")


def _extract_domain(email_or_domain: str) -> str:
    val = email_or_domain.strip().lower()
    if "@" in val:
        return val.partition("@")[2].strip()
    return val


def _organizational_domain(domain: str) -> str:
    """Lightweight organizational domain heuristic (last two labels, or three for common ccTLD SLDs)."""
    parts = [p for p in domain.lower().strip(".").split(".") if p]
    if len(parts) <= 2:
        return ".".join(parts)
    two_part_tlds = {"co.uk", "org.uk", "ac.uk", "com.au", "net.au", "co.nz", "co.jp", "com.br"}
    if ".".join(parts[-2:]) in two_part_tlds and len(parts) >= 3:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def domains_align(domain_a: str | None, domain_b: str | None, *, strict: bool = False) -> bool:
    if not domain_a or not domain_b:
        return False
    a = domain_a.lower().strip(".")
    b = domain_b.lower().strip(".")
    if strict:
        return a == b
    return _organizational_domain(a) == _organizational_domain(b)


def _query_txt_records(qname: str, timeout: float = 5.0) -> tuple[list[str], str | None]:
    resolver = dns.resolver.Resolver()
    resolver.lifetime = timeout
    resolver.timeout = timeout
    try:
        answers = resolver.resolve(qname, "TXT")
        records: list[str] = []
        for rdata in answers:
            # Join multi-chunk TXT strings cleanly
            chunks = [
                s.decode("utf-8", errors="replace") if isinstance(s, bytes) else str(s)
                for s in getattr(rdata, "strings", [str(rdata)])
            ]
            records.append("".join(chunks))
        return records, None
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return [], None
    except dns.exception.DNSException as exc:
        return [], str(exc)


def _check_spf_dns(domain: str) -> tuple[str, dict]:
    txts, err = _query_txt_records(domain)
    if err:
        return "ERROR", {"error": err}
    spf_records = [r for r in txts if r.lower().startswith("v=spf1")]
    if not spf_records:
        return "MISSING", {"records": [], "note": f"No v=spf1 TXT record found on {domain}."}
    if len(spf_records) > 1:
        return "FAIL", {
            "records": spf_records,
            "note": "Multiple v=spf1 records found; RFC 7208 allows only one SPF record.",
        }

    rec = spf_records[0]
    tokens = rec.split()
    has_all = any(t.lower().endswith("all") for t in tokens[1:])
    if "+all" in [t.lower() for t in tokens]:
        return "FAIL", {
            "records": spf_records,
            "note": "SPF record uses '+all', which authorizes the entire internet to spoof your domain.",
        }
    if not has_all:
        return "FAIL", {
            "records": spf_records,
            "note": "SPF record is missing a terminal qualifier (-all or ~all).",
        }
    return "PASS", {
        "records": spf_records,
        "note": f"Valid SPF record found ({tokens[-1]}).",
    }


def _check_dkim_dns(domain: str, selector: str | None) -> tuple[str, str | None, dict]:
    selectors_to_try = [selector.strip()] if selector and selector.strip() else list(COMMON_DKIM_SELECTORS)
    errors: list[str] = []

    for sel in selectors_to_try:
        qname = f"{sel}._domainkey.{domain}"
        txts, err = _query_txt_records(qname)
        if err:
            errors.append(f"{sel}: {err}")
            continue
        if not txts:
            continue
        joined = " ".join(txts)
        if "p=" in joined.lower():
            p_match = re.search(r"p=([^;\s]*)", joined, flags=re.IGNORECASE)
            key_val = p_match.group(1) if p_match else ""
            if not key_val:
                return "FAIL", sel, {
                    "selector": sel,
                    "record": joined,
                    "note": f"DKIM key at {qname} has an empty 'p=' tag (revoked key).",
                }
            return "PASS", sel, {
                "selector": sel,
                "record": joined,
                "note": f"Valid DKIM public key found at {qname}.",
            }
        return "FAIL", sel, {
            "selector": sel,
            "record": joined,
            "note": f"TXT record at {qname} is missing a 'p=' public key.",
        }

    if errors and selector:
        return "ERROR", selector, {"errors": errors, "note": "DNS lookup failed for DKIM selector."}

    note = (
        f"No DKIM record found for selector '{selector}'."
        if selector
        else f"No DKIM record found across common selectors ({', '.join(COMMON_DKIM_SELECTORS)}). Enter your custom selector to check."
    )
    return "MISSING", selector, {"note": note}


def _check_dmarc_dns(domain: str) -> tuple[str, dict]:
    qname = f"_dmarc.{domain}"
    txts, err = _query_txt_records(qname)
    if err:
        return "ERROR", {"error": err}
    dmarc_records = [r for r in txts if r.lower().startswith("v=dmarc1")]
    if not dmarc_records:
        return "MISSING", {"records": [], "note": f"No v=DMARC1 TXT record found at {qname}."}

    rec = dmarc_records[0]
    p_match = re.search(r"(?:^|[;\s])p=([a-zA-Z]+)", rec)
    policy = p_match.group(1).lower() if p_match else ""
    if policy not in ("none", "quarantine", "reject"):
        return "FAIL", {
            "records": dmarc_records,
            "policy": policy or None,
            "note": "DMARC record is missing a valid policy (p=none, p=quarantine, or p=reject).",
        }

    aspf_match = re.search(r"(?:^|[;\s])aspf=([rs])", rec, flags=re.IGNORECASE)
    adkim_match = re.search(r"(?:^|[;\s])adkim=([rs])", rec, flags=re.IGNORECASE)
    return "PASS", {
        "records": dmarc_records,
        "policy": policy,
        "aspf": aspf_match.group(1).lower() if aspf_match else "r",
        "adkim": adkim_match.group(1).lower() if adkim_match else "r",
        "note": f"DMARC record found with policy p={policy}.",
    }


def run_dns_auth_check(domain: str, dkim_selector: str | None = None) -> dict:
    clean_domain = _extract_domain(domain)
    spf_status, spf_raw = _check_spf_dns(clean_domain)
    dkim_status, resolved_selector, dkim_raw = _check_dkim_dns(clean_domain, dkim_selector)
    dmarc_status, dmarc_raw = _check_dmarc_dns(clean_domain)

    # DNS alone cannot prove live mail alignment, only record presence/validity
    spf_aligned = None
    dkim_aligned = None
    alignment = "UNKNOWN"

    return {
        "domain": clean_domain,
        "dkim_selector": resolved_selector,
        "spf": spf_status,
        "dkim": dkim_status,
        "dmarc": dmarc_status,
        "spf_aligned": spf_aligned,
        "dkim_aligned": dkim_aligned,
        "alignment": alignment,
        "source": "dns",
        "raw": {
            "spf": spf_raw,
            "dkim": dkim_raw,
            "dmarc": dmarc_raw,
        },
    }


def parse_authentication_results(headers: list[str], from_domain: str) -> dict:
    """Parse one or more Authentication-Results headers for SPF, DKIM, DMARC, and alignment."""
    combined = " ; ".join(h.replace("\r\n", " ").replace("\n", " ") for h in headers if h)
    low = combined.lower()

    def _extract_result(proto: str) -> str:
        m = re.search(rf"\b{proto}=([a-z0-9_-]+)", low)
        if not m:
            return "MISSING"
        val = m.group(1)
        if val == "pass":
            return "PASS"
        if val in ("none", "neutral"):
            return "MISSING"
        return "FAIL"

    spf_status = _extract_result("spf")
    dkim_status = _extract_result("dkim")
    dmarc_status = _extract_result("dmarc")

    mailfrom_match = re.search(r"smtp\.mailfrom=([^\s;]+)", low)
    mailfrom_domain = _extract_domain(mailfrom_match.group(1)) if mailfrom_match else None

    dkim_d_match = re.search(r"header\.d=([^\s;]+)", low)
    dkim_domain = _extract_domain(dkim_d_match.group(1)) if dkim_d_match else None

    header_from_match = re.search(r"header\.from=([^\s;]+)", low)
    effective_from = _extract_domain(header_from_match.group(1)) if header_from_match else _extract_domain(from_domain)

    spf_aligned = (
        domains_align(mailfrom_domain, effective_from) if (spf_status == "PASS" and mailfrom_domain) else False
    )
    dkim_aligned = (
        domains_align(dkim_domain, effective_from) if (dkim_status == "PASS" and dkim_domain) else False
    )

    if spf_aligned and dkim_aligned:
        alignment = "ALIGNED"
    elif spf_aligned or dkim_aligned:
        alignment = "PARTIAL"
    else:
        alignment = "UNALIGNED"

    return {
        "spf": spf_status,
        "dkim": dkim_status,
        "dmarc": dmarc_status,
        "spf_aligned": spf_aligned,
        "dkim_aligned": dkim_aligned,
        "alignment": alignment,
        "raw_headers": headers,
        "mailfrom_domain": mailfrom_domain,
        "dkim_domain": dkim_domain,
        "from_domain": effective_from,
    }


def _build_live_auth_probe_message(sender_name: str, sender_email: str, seed_address: str) -> tuple[Message, str]:
    from email.message import EmailMessage
    from email.utils import formataddr

    domain = _extract_domain(sender_email) or "localhost"
    message_id = make_msgid(domain=domain)
    msg = EmailMessage()
    msg["From"] = formataddr((sender_name, sender_email)) if sender_name else sender_email
    msg["To"] = seed_address
    msg["Subject"] = "MailNexa Live Auth Check"
    msg["Message-ID"] = message_id
    msg.set_content(
        "Automated SPF/DKIM/DMARC live verification email sent by MailNexa.\n"
        f"Message-ID: {message_id}\n"
    )
    return msg, message_id


def run_live_auth_check(
    smtp_cfg: SmtpConfig,
    *,
    seed_address: str,
    provider: str,
    imap_cfg: ImapConfig,
    spam_folder: str | None = None,
    wait_seconds: int = 18,
) -> dict:
    from_domain = _extract_domain(smtp_cfg.sender_email)
    msg, message_id = _build_live_auth_probe_message(
        smtp_cfg.sender_name, smtp_cfg.sender_email, seed_address
    )
    send_res = send_email_via_smtp(smtp_cfg, msg, message_id)  # type: ignore[arg-type]
    if send_res.state != "ACCEPTED":
        return {
            "domain": from_domain,
            "spf": "ERROR",
            "dkim": "ERROR",
            "dmarc": "ERROR",
            "spf_aligned": None,
            "dkim_aligned": None,
            "alignment": "UNKNOWN",
            "source": "live",
            "raw": {
                "error": send_res.error_detail or send_res.smtp_response or "SMTP failed to send live auth probe.",
                "message_id": message_id,
            },
        }

    deadline = time.monotonic() + wait_seconds
    found_msg: Message | None = None
    found_folder: str | None = None
    last_error: str | None = None

    while time.monotonic() < deadline:
        try:
            client = open_imap_connection(imap_cfg)
            try:
                folders = ["INBOX"] + resolve_spam_folders(client, provider, spam_folder)
                for folder in folders:
                    found_msg = find_message_by_id_in_folder(client, folder, message_id)
                    if found_msg is not None:
                        found_folder = folder
                        break
            finally:
                try:
                    client.logout()
                except Exception:
                    pass
        except Exception as exc:
            last_error = str(exc)

        if found_msg is not None:
            break
        time.sleep(3)

    if found_msg is None:
        return {
            "domain": from_domain,
            "spf": "ERROR",
            "dkim": "ERROR",
            "dmarc": "ERROR",
            "spf_aligned": None,
            "dkim_aligned": None,
            "alignment": "UNKNOWN",
            "source": "live",
            "raw": {
                "error": last_error or "Probe email was sent via SMTP but did not appear in seed mailbox within the wait window.",
                "message_id": message_id,
            },
        }

    auth_headers = found_msg.get_all("Authentication-Results") or []
    parsed = parse_authentication_results(auth_headers, from_domain)
    parsed["folder_found"] = found_folder
    parsed["message_id"] = message_id

    return {
        "domain": from_domain,
        "dkim_selector": None,
        "spf": parsed["spf"],
        "dkim": parsed["dkim"],
        "dmarc": parsed["dmarc"],
        "spf_aligned": parsed["spf_aligned"],
        "dkim_aligned": parsed["dkim_aligned"],
        "alignment": parsed["alignment"],
        "source": "live",
        "raw": parsed,
    }


def evaluate_domain_auth_gate(db, domain: str, *, max_age_hours: int | None = None) -> dict:
    """Evaluate cached SPF + DKIM + DMARC authentication status for a sending domain.

    Returns {allowed, domain, spf, dkim, dmarc, source, checked_at, stale, reason}.
    """
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from app.core.config import get_app_settings
    from app.models.deliverability import AuthResult

    norm = (domain or "").strip().lower()
    if not norm:
        return {
            "allowed": False,
            "domain": "",
            "spf": "MISSING",
            "dkim": "MISSING",
            "dmarc": "MISSING",
            "source": "none",
            "checked_at": None,
            "stale": True,
            "reason": "Sending domain is missing; cannot verify SPF/DKIM/DMARC.",
        }

    app_settings = get_app_settings()
    age_h = max_age_hours if max_age_hours is not None else app_settings.auth_cache_max_age_hours
    cutoff = datetime.now(timezone.utc) - timedelta(hours=age_h)

    rows = list(
        db.execute(
            select(AuthResult)
            .where(AuthResult.domain == norm)
            .order_by(AuthResult.created_at.desc())
            .limit(10)
        ).scalars()
    )
    if not rows:
        return {
            "allowed": False,
            "domain": norm,
            "spf": "MISSING",
            "dkim": "MISSING",
            "dmarc": "MISSING",
            "source": "none",
            "checked_at": None,
            "stale": True,
            "reason": (
                f"Auth gate blocked batch for '{norm}': no passing SPF/DKIM/DMARC check is cached yet. "
                "Run Deliverability checks first or enable explicit override."
            ),
        }

    # Prefer fresh live result over fresh DNS result; fallback to latest row
    def _is_fresh(r: AuthResult) -> bool:
        ts = r.created_at
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts >= cutoff

    fresh_live = next((r for r in rows if r.source == "live" and _is_fresh(r)), None)
    fresh_dns = next((r for r in rows if _is_fresh(r)), None)
    chosen = fresh_live or fresh_dns or rows[0]
    stale = not _is_fresh(chosen)

    spf = (chosen.spf or "MISSING").upper()
    dkim = (chosen.dkim or "MISSING").upper()
    dmarc = (chosen.dmarc or "MISSING").upper()
    passing = spf == "PASS" and dkim == "PASS" and dmarc == "PASS" and not stale

    reason = ""
    if not passing:
        bad = []
        if spf != "PASS":
            bad.append(f"SPF={spf}")
        if dkim != "PASS":
            bad.append(f"DKIM={dkim}")
        if dmarc != "PASS":
            bad.append(f"DMARC={dmarc}")
        if stale:
            bad.append(f"cached check older than {age_h}h")
        reason = (
            f"Auth gate blocked send for '{norm}' ({', '.join(bad)}). "
            "Verify SPF, DKIM, and DMARC on Deliverability or pass explicit override."
        )

    return {
        "allowed": passing,
        "domain": norm,
        "spf": spf,
        "dkim": dkim,
        "dmarc": dmarc,
        "source": chosen.source,
        "checked_at": chosen.created_at.isoformat() if chosen.created_at else None,
        "stale": stale,
        "reason": reason,
    }


def refresh_all_domain_auth_caches(db) -> list[dict]:
    """Scheduled refresh: inspect active sending domains via DNS and persist cached AuthResult rows."""
    from sqlalchemy import select
    from app.models.deliverability import AuthResult
    from app.models.smtp_account import SmtpAccount

    domains = sorted(
        {
            (d or "").strip().lower()
            for d in db.execute(select(SmtpAccount.sender_domain)).scalars()
            if (d or "").strip()
        }
    )
    results = []
    for dom in domains:
        try:
            dns_res = check_domain_auth_dns(dom)
            rec = AuthResult(
                domain=dom,
                dkim_selector=dns_res.get("dkim_selector"),
                spf=dns_res["spf"],
                dkim=dns_res["dkim"],
                dmarc=dns_res["dmarc"],
                alignment=dns_res.get("alignment", "UNKNOWN"),
                source="dns",
                raw=dns_res.get("raw", {}),
            )
            db.add(rec)
            results.append({"domain": dom, "spf": rec.spf, "dkim": rec.dkim, "dmarc": rec.dmarc})
        except Exception as exc:
            results.append({"domain": dom, "error": str(exc)})
    if domains:
        db.commit()
    return results
