from __future__ import annotations

import email
import imaplib
import re
import ssl
from dataclasses import dataclass
from email.message import Message

PROVIDER_SPAM_CANDIDATES: dict[str, tuple[str, ...]] = {
    "GMAIL": ("[Gmail]/Spam", "[Google Mail]/Spam", "Spam", "Junk"),
    "OUTLOOK": ("Junk", "Junk Email", "Junk E-mail", "Spam"),
    "YAHOO": ("Bulk", "Bulk Mail", "Spam", "Junk"),
    "OTHER": ("Spam", "Junk", "Junk Email", "Bulk", "Bulk Mail", "[Gmail]/Spam"),
}


@dataclass(frozen=True)
class ImapConfig:
    host: str
    port: int
    security_mode: str  # SSL_TLS | STARTTLS | NONE
    username: str
    password: str
    timeout_seconds: int = 20


def open_imap_connection(cfg: ImapConfig) -> imaplib.IMAP4:
    mode = (cfg.security_mode or "SSL_TLS").upper()
    ctx = ssl.create_default_context()

    if mode == "SSL_TLS":
        client: imaplib.IMAP4 = imaplib.IMAP4_SSL(
            host=cfg.host,
            port=cfg.port,
            ssl_context=ctx,
            timeout=cfg.timeout_seconds,
        )
    else:
        client = imaplib.IMAP4(
            host=cfg.host,
            port=cfg.port,
            timeout=cfg.timeout_seconds,
        )
        if mode == "STARTTLS":
            client.starttls(ssl_context=ctx)

    client.login(cfg.username, cfg.password)
    return client


def test_imap_connection(cfg: ImapConfig) -> tuple[bool, str]:
    if not cfg.host.strip() or not cfg.username.strip():
        return False, "IMAP host and username are required."
    try:
        client = open_imap_connection(cfg)
        try:
            typ, _ = client.noop()
            if typ != "OK":
                return False, f"IMAP server returned unexpected NOOP status: {typ}"
            return True, f"Connected to {cfg.host}:{cfg.port} ({cfg.security_mode}) as {cfg.username}."
        finally:
            try:
                client.logout()
            except Exception:
                pass
    except imaplib.IMAP4.error as exc:
        return False, f"IMAP authentication or protocol error: {exc}"
    except (ssl.SSLError, OSError) as exc:
        return False, f"Could not connect to IMAP server {cfg.host}:{cfg.port}: {exc}"


def list_imap_folders(client: imaplib.IMAP4) -> list[str]:
    typ, data = client.list()
    if typ != "OK" or not data:
        return []
    folders: list[str] = []
    for raw_line in data:
        if not raw_line:
            continue
        text = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else str(raw_line)
        # Format: (\HasNoChildren \Junk) "/" "[Gmail]/Spam"  OR  (\HasNoChildren) "." INBOX
        match = re.search(r'\)\s+"[^"]*"\s+(.+)$', text)
        if match:
            name = match.group(1).strip()
            if name.startswith('"') and name.endswith('"'):
                name = name[1:-1]
            folders.append(name)
    return folders


def resolve_spam_folders(client: imaplib.IMAP4, provider: str, custom_spam_folder: str | None = None) -> list[str]:
    available = list_imap_folders(client)
    available_lower = {f.lower(): f for f in available}

    candidates: list[str] = []
    if custom_spam_folder and custom_spam_folder.strip():
        candidates.append(custom_spam_folder.strip())
    candidates.extend(PROVIDER_SPAM_CANDIDATES.get(provider.upper(), PROVIDER_SPAM_CANDIDATES["OTHER"]))

    resolved: list[str] = []
    for cand in candidates:
        actual = available_lower.get(cand.lower())
        if actual and actual not in resolved:
            resolved.append(actual)

    # Also detect any folder containing spam/junk/bulk if not already matched
    if not resolved:
        for folder in available:
            low = folder.lower()
            if any(token in low for token in ("spam", "junk", "bulk")) and folder not in resolved:
                resolved.append(folder)

    return resolved


def _quote_folder(folder: str) -> str:
    if " " in folder or "[" in folder or "]" in folder:
        if not (folder.startswith('"') and folder.endswith('"')):
            return f'"{folder}"'
    return folder


def _normalize_message_id(mid: str | None) -> str:
    if not mid:
        return ""
    return mid.strip().strip("<>").lower()


def find_message_by_id_in_folder(
    client: imaplib.IMAP4,
    folder: str,
    target_message_id: str,
    *,
    scan_recent: int = 20,
) -> Message | None:
    target_norm = _normalize_message_id(target_message_id)
    if not target_norm:
        return None

    typ, _ = client.select(_quote_folder(folder), readonly=True)
    if typ != "OK":
        return None

    # 1. Try IMAP HEADER Message-ID search first
    typ, search_data = client.search(None, "HEADER", "Message-ID", f"<{target_norm}>")
    uids: list[bytes] = []
    if typ == "OK" and search_data and search_data[0]:
        uids = search_data[0].split()

    # 2. Fallback: scan most recent N messages in folder (some providers index Message-ID slowly)
    if not uids:
        typ, all_data = client.search(None, "ALL")
        if typ == "OK" and all_data and all_data[0]:
            all_ids = all_data[0].split()
            uids = list(reversed(all_ids[-scan_recent:]))

    for msg_num in uids:
        typ, fetched = client.fetch(msg_num, "(BODY.PEEK[HEADER])")
        if typ != "OK" or not fetched:
            continue
        raw_bytes = None
        for part in fetched:
            if isinstance(part, tuple) and len(part) >= 2:
                raw_bytes = part[1]
                break
        if not raw_bytes:
            continue
        parsed = email.message_from_bytes(raw_bytes)
        if _normalize_message_id(parsed.get("Message-ID")) == target_norm:
            return parsed

    return None
