from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderPreset:
    key: str
    label: str
    default_host: str
    default_port: int
    default_security_mode: str  # STARTTLS | SSL_TLS | NONE
    username_hint: str
    hint: str
    requires_region: bool = False
    default_username: str = ""


PROVIDER_CATALOG: tuple[ProviderPreset, ...] = (
    ProviderPreset(
        key="custom_smtp",
        label="Custom SMTP",
        default_host="",
        default_port=587,
        default_security_mode="STARTTLS",
        username_hint="SMTP username",
        hint="Enter your custom mail server hostname, port, and credentials.",
    ),
    ProviderPreset(
        key="gmail",
        label="Gmail (App Password)",
        default_host="smtp.gmail.com",
        default_port=587,
        default_security_mode="STARTTLS",
        username_hint="Your full @gmail.com address",
        hint="Enable 2-Step Verification and enter a 16-character Google App Password.",
    ),
    ProviderPreset(
        key="google_workspace_relay",
        label="Google Workspace Relay",
        default_host="smtp-relay.gmail.com",
        default_port=587,
        default_security_mode="STARTTLS",
        username_hint="Workspace email (optional if IP-allowlisted)",
        hint="Requires SMTP relay service configuration in Google Admin Console.",
    ),
    ProviderPreset(
        key="amazon_ses",
        label="Amazon SES",
        default_host="email-smtp.us-east-1.amazonaws.com",
        default_port=587,
        default_security_mode="STARTTLS",
        username_hint="SES SMTP username (IAM SMTP credential)",
        hint="Choose your AWS region to fill email-smtp.<region>.amazonaws.com.",
        requires_region=True,
    ),
    ProviderPreset(
        key="sendgrid",
        label="SendGrid",
        default_host="smtp.sendgrid.net",
        default_port=587,
        default_security_mode="STARTTLS",
        username_hint="apikey (literal string)",
        hint="Use username 'apikey' and paste your SendGrid API key as the password.",
        default_username="apikey",
    ),
    ProviderPreset(
        key="mailgun",
        label="Mailgun",
        default_host="smtp.mailgun.org",
        default_port=587,
        default_security_mode="STARTTLS",
        username_hint="postmaster@mg.yourdomain.com",
        hint="Use your Mailgun SMTP login (postmaster@...) and SMTP password.",
    ),
    ProviderPreset(
        key="postmark",
        label="Postmark",
        default_host="smtp.postmarkapp.com",
        default_port=587,
        default_security_mode="STARTTLS",
        username_hint="Postmark Server API Token",
        hint="Use your Postmark Server API Token for BOTH username and password.",
    ),
    ProviderPreset(
        key="brevo",
        label="Brevo",
        default_host="smtp-relay.brevo.com",
        default_port=587,
        default_security_mode="STARTTLS",
        username_hint="Brevo account / SMTP login email",
        hint="Use your Brevo SMTP login and SMTP key from Transactional > Settings.",
    ),
    ProviderPreset(
        key="smtp2go",
        label="SMTP2GO",
        default_host="mail.smtp2go.com",
        default_port=587,
        default_security_mode="STARTTLS",
        username_hint="SMTP2GO SMTP username",
        hint="Use your SMTP2GO Sending > SMTP Users credentials.",
    ),
    ProviderPreset(
        key="mailjet",
        label="Mailjet",
        default_host="in-v3.mailjet.com",
        default_port=587,
        default_security_mode="STARTTLS",
        username_hint="Mailjet API Key",
        hint="Use your Mailjet API Key as username and Secret Key as password.",
    ),
    ProviderPreset(
        key="other",
        label="Other",
        default_host="",
        default_port=587,
        default_security_mode="STARTTLS",
        username_hint="SMTP username",
        hint="Configure any standard SMTP-compatible relay or MTA.",
    ),
)

_PRESETS_BY_KEY = {p.key: p for p in PROVIDER_CATALOG}


def get_provider_preset(key: str | None) -> ProviderPreset:
    clean = (key or "custom_smtp").strip().lower()
    return _PRESETS_BY_KEY.get(clean, _PRESETS_BY_KEY["custom_smtp"])
