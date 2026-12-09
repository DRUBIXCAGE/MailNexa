from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

RISK_DISCLAIMER = (
    "Estimate based on observable DNS/live auth, blocklist, seed-inbox, and bounce signals. "
    "It is an operational indicator, never a guarantee of inbox placement for real recipients."
)


@dataclass(frozen=True)
class RiskSignal:
    category: str  # AUTH | BLOCKLIST | INBOX_TEST | BOUNCE
    severity: str  # LOW | MODERATE | HIGH | CRITICAL
    observation: str
    fix: str


@dataclass(frozen=True)
class RiskAssessment:
    level: str  # LOW | MODERATE | HIGH | CRITICAL
    disclaimer: str
    signals: list[RiskSignal]
    evaluated_at: datetime


_SEVERITY_ORDER = {"LOW": 0, "MODERATE": 1, "HIGH": 2, "CRITICAL": 3}


def _max_level(current: str, candidate: str) -> str:
    return candidate if _SEVERITY_ORDER[candidate] > _SEVERITY_ORDER[current] else current


def assess_deliverability_risk(
    *,
    auth_result: dict | None,
    blocklist_checks: list[dict],
    inbox_tests: list[dict],
    bounced_jobs: list[dict],
    total_sent_jobs: int,
) -> RiskAssessment:
    level = "LOW"
    signals: list[RiskSignal] = []

    # 1. Blocklist signals (highest impact)
    listed_hits = [c for c in blocklist_checks if c.get("listed")]
    if listed_hits:
        level = _max_level(level, "CRITICAL")
        for hit in listed_hits:
            signals.append(
                RiskSignal(
                    category="BLOCKLIST",
                    severity="CRITICAL",
                    observation=f"{hit['target']} ({hit['target_type']}) is listed on {hit['list_name']}.",
                    fix=f"Investigate compromised/unauthenticated sending and submit a delisting request to {hit['list_name']}.",
                )
            )
    elif blocklist_checks:
        not_listed_count = sum(1 for c in blocklist_checks if c.get("status") == "NOT_LISTED")
        if not_listed_count > 0:
            signals.append(
                RiskSignal(
                    category="BLOCKLIST",
                    severity="LOW",
                    observation=f"Checked {not_listed_count} blocklist target(s) with zero listings found.",
                    fix="No action needed.",
                )
            )

    # 2. Authentication signals (preferring live over DNS-only)
    if auth_result is None:
        level = _max_level(level, "MODERATE")
        signals.append(
            RiskSignal(
                category="AUTH",
                severity="MODERATE",
                observation="No SPF, DKIM, or DMARC check has been run yet for your sending domain.",
                fix="Click 'Run checks' to inspect DNS records and live Authentication-Results headers.",
            )
        )
    else:
        src_label = "live IMAP check" if auth_result.get("source") == "live" else "DNS check"
        spf = auth_result.get("spf", "MISSING")
        dkim = auth_result.get("dkim", "MISSING")
        dmarc = auth_result.get("dmarc", "MISSING")
        alignment = auth_result.get("alignment", "UNKNOWN")
        raw = auth_result.get("raw") or {}
        dmarc_policy = (raw.get("dmarc") or {}).get("policy")

        fail_count = sum(1 for s in (spf, dkim, dmarc) if s in ("FAIL", "MISSING"))
        if spf == "FAIL" and dkim == "FAIL":
            level = _max_level(level, "CRITICAL")
            signals.append(
                RiskSignal(
                    category="AUTH",
                    severity="CRITICAL",
                    observation=f"Both SPF ({spf}) and DKIM ({dkim}) failed in the latest {src_label}.",
                    fix="Verify your SMTP server IP is authorized in your SPF TXT record and enable DKIM signing for your sending domain.",
                )
            )
        else:
            if spf in ("FAIL", "MISSING"):
                sev = "HIGH"
                level = _max_level(level, sev)
                signals.append(
                    RiskSignal(
                        category="AUTH",
                        severity=sev,
                        observation=f"SPF status is {spf} ({src_label}).",
                        fix="Publish or update your domain's v=spf1 TXT record to authorize your SMTP server and end with ~all or -all.",
                    )
                )
            if dkim in ("FAIL", "MISSING"):
                sev = "HIGH"
                level = _max_level(level, sev)
                signals.append(
                    RiskSignal(
                        category="AUTH",
                        severity=sev,
                        observation=f"DKIM status is {dkim} ({src_label}).",
                        fix="Enable DKIM signing in your SMTP provider and publish the selector's TXT key at <selector>._domainkey.<domain>.",
                    )
                )
            if dmarc in ("FAIL", "MISSING"):
                sev = "HIGH"
                level = _max_level(level, sev)
                signals.append(
                    RiskSignal(
                        category="AUTH",
                        severity=sev,
                        observation=f"DMARC status is {dmarc} ({src_label}).",
                        fix="Add a _dmarc.<domain> TXT record (start with v=DMARC1; p=quarantine; rua=mailto:...) so receivers can verify alignment.",
                    )
                )

        if dmarc == "PASS" and dmarc_policy == "none":
            level = _max_level(level, "MODERATE")
            signals.append(
                RiskSignal(
                    category="AUTH",
                    severity="MODERATE",
                    observation="DMARC record exists with p=none (monitoring only, no enforcement).",
                    fix="Once SPF and DKIM consistently pass and align, upgrade DMARC from p=none to p=quarantine or p=reject.",
                )
            )

        if auth_result.get("source") == "live":
            if alignment in ("PARTIAL", "UNALIGNED"):
                level = _max_level(level, "MODERATE")
                signals.append(
                    RiskSignal(
                        category="AUTH",
                        severity="MODERATE",
                        observation=f"Live alignment status is {alignment} (SPF aligned: {auth_result.get('spf_aligned')}, DKIM aligned: {auth_result.get('dkim_aligned')}).",
                        fix="Ensure the Return-Path (smtp.mailfrom) and DKIM signing domain (d=) match your From header domain.",
                    )
                )
            elif alignment == "ALIGNED" and fail_count == 0:
                signals.append(
                    RiskSignal(
                        category="AUTH",
                        severity="LOW",
                        observation="Live SPF, DKIM, and DMARC all passed and aligned with your From domain.",
                        fix="No action needed.",
                    )
                )
        elif fail_count == 0:
            level = _max_level(level, "MODERATE")
            signals.append(
                RiskSignal(
                    category="AUTH",
                    severity="MODERATE",
                    observation="DNS records for SPF, DKIM, and DMARC look valid, but live mail alignment has not been verified over IMAP yet.",
                    fix="Register a seed mailbox and click 'Run checks' to confirm live Authentication-Results and alignment.",
                )
            )

    # 3. Seed inbox placement signals
    spam_hits = [t for t in inbox_tests if t.get("placement") == "SPAM"]
    not_found_hits = [t for t in inbox_tests if t.get("placement") == "NOT_FOUND"]
    inbox_hits = [t for t in inbox_tests if t.get("placement") == "INBOX"]

    if len(spam_hits) >= 2:
        level = _max_level(level, "CRITICAL")
        providers = ", ".join(t["provider"] for t in spam_hits)
        signals.append(
            RiskSignal(
                category="INBOX_TEST",
                severity="CRITICAL",
                observation=f"Seed test invoice landed in Spam/Junk at {len(spam_hits)} providers ({providers}).",
                fix="Fix any SPF/DKIM/DMARC alignment or blocklist issues, avoid spam-like phrasing, and re-test seed placement.",
            )
        )
    elif len(spam_hits) == 1:
        level = _max_level(level, "HIGH")
        signals.append(
            RiskSignal(
                category="INBOX_TEST",
                severity="HIGH",
                observation=f"Seed test invoice landed in Spam/Junk at {spam_hits[0]['provider']}.",
                fix="Check Authentication-Results on the received seed message and align From/DKIM/Return-Path domains.",
            )
        )

    if not_found_hits:
        level = _max_level(level, "MODERATE")
        providers = ", ".join(t["provider"] for t in not_found_hits)
        signals.append(
            RiskSignal(
                category="INBOX_TEST",
                severity="MODERATE",
                observation=f"Seed test invoice was not found within the poll window at: {providers}.",
                fix="Verify the seed email wasn't delayed or silently dropped, and re-run the inbox test after a minute.",
            )
        )

    if inbox_hits and not spam_hits:
        providers = ", ".join(t["provider"] for t in inbox_hits)
        signals.append(
            RiskSignal(
                category="INBOX_TEST",
                severity="LOW",
                observation=f"Seed test invoice landed in Inbox at: {providers} (indication only).",
                fix="No action needed.",
            )
        )

    # 4. Bounce signals
    hard_bounces = [b for b in bounced_jobs if (b.get("bounce_type") or "").upper() == "HARD"]
    soft_bounces = [b for b in bounced_jobs if (b.get("bounce_type") or "").upper() == "SOFT"]

    if total_sent_jobs >= 3 and len(hard_bounces) / total_sent_jobs >= 0.2:
        level = _max_level(level, "CRITICAL")
        signals.append(
            RiskSignal(
                category="BOUNCE",
                severity="CRITICAL",
                observation=f"High hard-bounce rate detected ({len(hard_bounces)} of {total_sent_jobs} sent emails bounced permanently).",
                fix="Remove invalid recipient addresses before re-sending to protect sender reputation.",
            )
        )
    elif hard_bounces:
        level = _max_level(level, "HIGH")
        signals.append(
            RiskSignal(
                category="BOUNCE",
                severity="HIGH",
                observation=f"{len(hard_bounces)} hard bounce(s) captured via bounce mailbox.",
                fix="Inspect bounced recipients in Bounces / Email History and correct or remove undeliverable addresses.",
            )
        )

    if soft_bounces:
        level = _max_level(level, "MODERATE")
        signals.append(
            RiskSignal(
                category="BOUNCE",
                severity="MODERATE",
                observation=f"{len(soft_bounces)} soft (temporary) bounce(s) captured.",
                fix="Temporary rejections (mailbox full / rate limit) can be retried later once recipient issues clear.",
            )
        )

    return RiskAssessment(
        level=level,
        disclaimer=RISK_DISCLAIMER,
        signals=signals,
        evaluated_at=datetime.now(timezone.utc),
    )
