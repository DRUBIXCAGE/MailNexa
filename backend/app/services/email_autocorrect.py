"""Conservative typo correction for recipient email addresses.

Only fixes mistakes we can be sure about:
  * junk around the address (spaces, "mailto:", trailing dots/commas, "<...>")
  * an ending that is not a real top-level domain but is one slip away
    from ".com" (".con", ".cmo", ".comm", ".vom", ",com", ".co,", ...)
  * well-known mailbox providers misspelled by one character
    ("gmial.com", "gmail.co", "yaho.com", "hotmial.com", "rediffmial.com")

Anything else is left untouched: a wrong guess would send an invoice to a
stranger, which is worse than not sending it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Endings that are not real TLDs and are clearly a mistyped ".com".
_COM_TYPOS: frozenset[str] = frozenset(
    {
        "con", "cmo", "cpm", "cim", "vom", "xom", "ocm", "comm", "coom", "conm",
        "comn", "colm", "cpom", "cokm", "c0m", "co0m", "comk", "cojm", "coml",
        "dom", "fom", "clm", "ckm", "cok", "copm", "comj", "come", "coim",
    }
)

# Popular mailbox providers. A domain one edit away from one of these (and not
# itself on the list) is treated as a typo of it.
KNOWN_PROVIDER_DOMAINS: tuple[str, ...] = (
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "yahoo.co.in",
    "yahoo.in",
    "yahoo.co.uk",
    "ymail.com",
    "rocketmail.com",
    "hotmail.com",
    "hotmail.co.uk",
    "outlook.com",
    "outlook.in",
    "live.com",
    "msn.com",
    "icloud.com",
    "me.com",
    "aol.com",
    "rediffmail.com",
    "protonmail.com",
    "proton.me",
    "zoho.com",
    "zohomail.in",
    "gmx.com",
    "mail.com",
    "yandex.com",
)
_KNOWN_SET = frozenset(KNOWN_PROVIDER_DOMAINS)

# Fuzzy matching on very short names ("me.com", "msn.com") is too risky.
_MIN_FUZZY_LEN = 8


@dataclass(frozen=True)
class EmailCorrection:
    original: str
    corrected: str
    reason: str


def _edit_distance_le1(a: str, b: str) -> bool:
    """True when a and b differ by at most one insert/delete/substitute/adjacent swap."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        diffs = [i for i in range(la) if a[i] != b[i]]
        if len(diffs) == 1:
            return True
        if len(diffs) == 2:
            i, j = diffs
            return j == i + 1 and a[i] == b[j] and a[j] == b[i]
        return False
    if la > lb:
        a, b = b, a
    # b is one longer than a: try deleting each char of b.
    for i in range(len(b)):
        if b[:i] + b[i + 1 :] == a:
            return True
    return False


def _clean_junk(value: str) -> str:
    s = value.strip()
    m = re.search(r"<([^<>]+@[^<>]+)>", s)
    if m:
        s = m.group(1)
    s = re.sub(r"^mailto:", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", "", s)
    s = s.strip("\"'`;:,.")
    s = re.sub(r"@+", "@", s)
    return s


def _fix_domain(domain: str) -> tuple[str, list[str]]:
    reasons: list[str] = []
    d = domain.lower()

    fixed = d.replace(",", ".")
    fixed = re.sub(r"\.{2,}", ".", fixed).strip(".")
    if fixed != d:
        reasons.append("fixed punctuation in domain")
        d = fixed

    labels = d.split(".")
    if len(labels) >= 2 and labels[-1] in _COM_TYPOS:
        labels[-1] = "com"
        d = ".".join(labels)
        reasons.append("fixed '.com' ending")
    elif len(labels) == 1 and labels[0].endswith("com") and len(labels[0]) > 3:
        # "gmailcom" -> "gmail.com" only when it lands on a known provider.
        candidate = labels[0][:-3] + ".com"
        if candidate in _KNOWN_SET:
            d = candidate
            reasons.append("added missing dot before 'com'")

    if d not in _KNOWN_SET and len(d) >= _MIN_FUZZY_LEN:
        matches = [p for p in KNOWN_PROVIDER_DOMAINS if len(p) >= _MIN_FUZZY_LEN and _edit_distance_le1(d, p)]
        if len(matches) == 1:
            reasons.append(f"fixed misspelled provider '{d}'")
            d = matches[0]
    return d, reasons


def suggest_email_correction(raw_email: str | None) -> EmailCorrection | None:
    """Return a corrected address when a known typo is found, else None."""
    if not raw_email:
        return None
    original = raw_email.strip()
    cleaned = _clean_junk(original)
    if cleaned.count("@") != 1:
        return None
    local, _, domain = cleaned.partition("@")
    if not local or not domain:
        return None

    reasons: list[str] = []
    if cleaned != original:
        reasons.append("removed stray characters")

    new_domain, domain_reasons = _fix_domain(domain)
    reasons.extend(domain_reasons)
    corrected = f"{local}@{new_domain}"

    if corrected.lower() == original.lower() or not reasons:
        return None
    return EmailCorrection(original=original, corrected=corrected, reason="; ".join(reasons))
