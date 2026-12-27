"""Shared SSRF, private-network, and DNS-rebinding guards for outbound Tool URLs."""

from __future__ import annotations

from ipaddress import ip_address, ip_network
import os
import socket
from typing import Any
from urllib.parse import urlsplit, urlunsplit

_CGNAT_V4 = ip_network("100.64.0.0/10")
_NAT64_PREFIXES = ("64:ff9b:",)

_BLOCKED_HOSTNAMES = frozenset({
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata",
    "metadata.google.internal",
    "metadata.goog",
    "host.docker.internal",
    "gateway.docker.internal",
})
_BLOCKED_HOSTNAME_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".localdomain",
    ".home.arpa",
)


def allow_private_network_tools() -> bool:
    """Explicit opt-in escape hatch for local dev/test harnesses only (default fail-closed)."""
    return os.getenv("AGENTTREE_ALLOW_PRIVATE_NETWORK_TOOLS", "").strip().lower() in {
        "1", "true", "yes",
    }


def is_public_ip(raw_ip: str) -> bool:
    """Return True iff raw_ip is a globally routable, non-private, non-metadata IP."""
    try:
        addr = ip_address(raw_ip)
    except ValueError:
        return False
    if addr.version == 6:
        if (
            addr.scope_id
            or addr.sixtofour
            or addr.teredo
            or addr.compressed.startswith(_NAT64_PREFIXES)
        ):
            return False
        if addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
    if (
        addr.is_loopback
        or addr.is_private
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or not addr.is_global
    ):
        return False
    if addr.version == 4 and addr in _CGNAT_V4:
        return False
    return True


def is_blocked_hostname(hostname: str) -> bool:
    normalized = hostname.strip().rstrip(".").casefold()
    if not normalized:
        return True
    if normalized in _BLOCKED_HOSTNAMES:
        return True
    return any(normalized.endswith(suffix) for suffix in _BLOCKED_HOSTNAME_SUFFIXES)


def validate_outbound_url(
    url: Any,
    *,
    allow_private_network: bool | None = None,
    require_dns: bool = False,
    require_https: bool = False,
    label: str = "URL",
) -> str:
    """Validate an outbound HTTP(S) URL against SSRF, private IPs, and DNS rebinding.

    Raises ValueError on any syntax error, forbidden scheme, embedded credential,
    private/loopback/link-local/metadata IP, internal hostname, or DNS resolution
    to a non-public IP address.
    """
    if not isinstance(url, str) or not url or any(
        character.isspace() or ord(character) < 32 for character in url
    ):
        raise ValueError(f"{label} is invalid")
    try:
        parsed = urlsplit(url)
        allowed_schemes = {"https"} if require_https else {"http", "https"}
        valid = (
            parsed.scheme in allowed_schemes
            and bool(parsed.hostname)
            and not parsed.username
            and not parsed.password
            and not parsed.fragment
        )
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as error:
        raise ValueError(f"{label} is invalid") from error
    if not valid:
        scheme_msg = "HTTPS" if require_https else "HTTP(S)"
        raise ValueError(f"{label} must be {scheme_msg} without credentials or fragment")

    allow_private = (
        bool(allow_private_network)
        if allow_private_network is not None
        else allow_private_network_tools()
    )
    if allow_private:
        return url

    host = (parsed.hostname or "").strip("[]")
    try:
        ip_address(host)
    except ValueError:
        is_literal_ip = False
    else:
        is_literal_ip = True

    if is_literal_ip:
        if not is_public_ip(host):
            raise ValueError(
                f"{label} targets a blocked private, loopback, or internal IP address"
            )
        return url

    if is_blocked_hostname(host):
        raise ValueError(f"{label} targets a blocked local or internal hostname")

    try:
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as error:
        if require_dns:
            raise ValueError(f"{label} DNS resolution failed") from error
        return url
    except OSError as error:
        if require_dns:
            raise ValueError(f"{label} network resolution failed") from error
        return url

    if not records:
        if require_dns:
            raise ValueError(f"{label} DNS returned no addresses")
        return url

    for record in records:
        resolved_ip = record[4][0]
        if not is_public_ip(resolved_ip):
            raise ValueError(
                f"{label} resolves to a blocked private, loopback, or internal IP address"
            )
    return url


def normalize_url_key(url: str) -> str:
    """Normalize an HTTP(S) URL for idempotent deduplication (scheme, lowercase host, trimmed path)."""
    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        return url.strip().casefold()
    scheme = parsed.scheme.casefold()
    host = (parsed.hostname or "").casefold()
    port = parsed.port
    default_port = 443 if scheme == "https" else 80
    netloc = host if (port is None or port == default_port) else f"{host}:{port}"
    path = parsed.path.rstrip("/") or "/"
    return urlunsplit((scheme, netloc, path, parsed.query, ""))
