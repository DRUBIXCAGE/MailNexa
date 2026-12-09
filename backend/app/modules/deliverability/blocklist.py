from __future__ import annotations

import ipaddress

import dns.exception
import dns.resolver

IP_BLOCKLISTS: tuple[tuple[str, str], ...] = (
    ("Spamhaus ZEN", "zen.spamhaus.org"),
    ("Barracuda BRBL", "b.barracudacentral.org"),
    ("SpamCop", "bl.spamcop.net"),
)

DOMAIN_BLOCKLISTS: tuple[tuple[str, str], ...] = (
    ("Spamhaus DBL", "dbl.spamhaus.org"),
    ("SURBL Multi", "multi.surbl.org"),
)


def _reverse_ipv4(ip_str: str) -> str:
    return ".".join(reversed(ip_str.split(".")))


def _resolve_ipv4_for_host(host: str) -> str | None:
    cleaned = (host or "").strip()
    if not cleaned:
        return None
    try:
        ip_obj = ipaddress.ip_address(cleaned)
        if isinstance(ip_obj, ipaddress.IPv4Address):
            return str(ip_obj)
        return None
    except ValueError:
        pass

    resolver = dns.resolver.Resolver()
    resolver.lifetime = 4.0
    resolver.timeout = 4.0
    try:
        answers = resolver.resolve(cleaned, "A")
        for rdata in answers:
            return str(rdata)
    except dns.exception.DNSException:
        return None
    return None


def _query_dnsbl(qname: str, zone: str) -> tuple[bool, str, str | None]:
    """Query a single DNSBL zone and respect Spamhaus policy error codes."""
    resolver = dns.resolver.Resolver()
    resolver.lifetime = 4.0
    resolver.timeout = 4.0
    try:
        answers = resolver.resolve(qname, "A")
        codes = [str(r) for r in answers]
        joined = ", ".join(codes)

        # Spamhaus returns 127.255.255.* when a public/open DNS resolver is blocked by policy
        if "spamhaus" in zone and any(c.startswith("127.255.255.") for c in codes):
            return (
                False,
                "ERROR",
                f"Query refused by Spamhaus ({joined}): public/shared DNS resolvers cannot query Spamhaus directly.",
            )

        if any(c.startswith("127.") for c in codes):
            return True, "LISTED", f"Listed (return code: {joined})"
        return False, "NOT_LISTED", f"Unexpected non-listing response: {joined}"
    except dns.resolver.NXDOMAIN:
        return False, "NOT_LISTED", "Not listed (NXDOMAIN)"
    except dns.resolver.NoAnswer:
        return False, "NOT_LISTED", "Not listed (No A record)"
    except dns.exception.DNSException as exc:
        return False, "ERROR", f"DNS lookup failed: {exc}"


def run_blocklist_checks(
    *,
    domain: str,
    smtp_host: str | None = None,
    ip_override: str | None = None,
) -> list[dict]:
    results: list[dict] = []
    clean_domain = (domain or "").strip().lower()

    if clean_domain:
        for list_name, zone in DOMAIN_BLOCKLISTS:
            qname = f"{clean_domain}.{zone}"
            listed, status, resp = _query_dnsbl(qname, zone)
            results.append(
                {
                    "target_type": "domain",
                    "target": clean_domain,
                    "list_name": list_name,
                    "list_zone": zone,
                    "listed": listed,
                    "status": status,
                    "response_text": resp,
                }
            )

    target_ip = (ip_override or "").strip() or _resolve_ipv4_for_host(smtp_host or "")
    if target_ip:
        try:
            ip_obj = ipaddress.ip_address(target_ip)
            is_non_public = (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_reserved
                or ip_obj.is_multicast
                or ip_obj.is_link_local
            )
            if not isinstance(ip_obj, ipaddress.IPv4Address) or is_non_public:
                for list_name, zone in IP_BLOCKLISTS:
                    results.append(
                        {
                            "target_type": "ip",
                            "target": target_ip,
                            "list_name": list_name,
                            "list_zone": zone,
                            "listed": False,
                            "status": "SKIPPED",
                            "response_text": "Private or non-public IPv4 addresses cannot be queried on public DNSBLs.",
                        }
                    )
            else:
                rev = _reverse_ipv4(target_ip)
                for list_name, zone in IP_BLOCKLISTS:
                    qname = f"{rev}.{zone}"
                    listed, status, resp = _query_dnsbl(qname, zone)
                    results.append(
                        {
                            "target_type": "ip",
                            "target": target_ip,
                            "list_name": list_name,
                            "list_zone": zone,
                            "listed": listed,
                            "status": status,
                            "response_text": resp,
                        }
                    )
        except ValueError:
            results.append(
                {
                    "target_type": "ip",
                    "target": target_ip,
                    "list_name": "IP validation",
                    "list_zone": "",
                    "listed": False,
                    "status": "ERROR",
                    "response_text": f"'{target_ip}' is not a valid IPv4 address.",
                }
            )
    else:
        for list_name, zone in IP_BLOCKLISTS:
            results.append(
                {
                    "target_type": "ip",
                    "target": smtp_host or "unconfigured",
                    "list_name": list_name,
                    "list_zone": zone,
                    "listed": False,
                    "status": "SKIPPED",
                    "response_text": "No public IPv4 address could be resolved for the SMTP host; enter an IP override to check.",
                }
            )

    return results
