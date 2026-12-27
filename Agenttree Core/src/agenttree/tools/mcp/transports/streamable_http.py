"""Optional Streamable HTTP MCP client with explicit endpoint configuration and SSRF protection."""

from contextlib import asynccontextmanager
from ipaddress import ip_address, ip_network
import os
import re
import socket
from typing import Any, AsyncIterator, Mapping
from urllib.parse import urlsplit

from agenttree.tools.mcp.exceptions import MCPConfigurationError, MCPConnectionError
from agenttree.tools.mcp.transports._sync import _SyncMCPClient, dependency, nonempty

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


def _allow_private_network_env() -> bool:
    return os.getenv("AGENTTREE_ALLOW_PRIVATE_NETWORK_TOOLS", "").strip().lower() in {
        "1", "true", "yes",
    }


def _is_public_ip(raw_ip: str) -> bool:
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


def _is_blocked_hostname(hostname: str) -> bool:
    normalized = hostname.strip().rstrip(".").casefold()
    if not normalized:
        return True
    if normalized in _BLOCKED_HOSTNAMES:
        return True
    return any(normalized.endswith(suffix) for suffix in _BLOCKED_HOSTNAME_SUFFIXES)


def validate_http_endpoint_url(
    url: str,
    *,
    allow_private_network: bool = False,
    require_dns: bool = False,
) -> None:
    """Validate an HTTP(S) MCP endpoint against SSRF, private networks, and DNS rebinding."""
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as error:
        raise MCPConfigurationError("Invalid MCP endpoint URL") from error
    if not host or parsed.scheme not in ("http", "https"):
        raise MCPConfigurationError("url must be an HTTP(S) endpoint without credentials or fragment")
    if allow_private_network:
        return

    # 1. Literal IP check
    stripped_host = host.strip("[]")
    try:
        ip_address(stripped_host)
    except ValueError:
        is_literal_ip = False
    else:
        is_literal_ip = True

    if is_literal_ip:
        if not _is_public_ip(stripped_host):
            raise MCPConfigurationError(
                "MCP endpoint targets a blocked private, loopback, or internal IP address"
            )
        return

    # 2. Hostname denylist check
    if _is_blocked_hostname(stripped_host):
        raise MCPConfigurationError(
            "MCP endpoint targets a blocked local or internal hostname"
        )

    # 3. DNS resolution check (guards against internal DNS names and DNS rebinding)
    try:
        records = socket.getaddrinfo(stripped_host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as error:
        if require_dns:
            raise MCPConnectionError("MCP endpoint DNS resolution failed") from error
        return
    except OSError as error:
        if require_dns:
            raise MCPConnectionError("MCP endpoint network lookup failed") from error
        return

    if not records:
        if require_dns:
            raise MCPConnectionError("MCP endpoint DNS returned no addresses")
        return

    for record in records:
        resolved_ip = record[4][0]
        if not _is_public_ip(resolved_ip):
            raise MCPConfigurationError(
                "MCP endpoint resolves to a blocked private, loopback, or internal IP address"
            )


class StreamableHttpMCPClient(_SyncMCPClient):
    """Connect to a developer-supplied HTTP(S) endpoint and optional headers.

    Headers are copied, never placed in repr/trace metadata, and only sent to
    the configured endpoint. Redirects and environment proxy discovery are
    disabled. Private/loopback/link-local/metadata IP targets and DNS rebinding
    are blocked by default (fail-closed) unless ``allow_private_network=True``
    is explicitly opted in for local dev/test harnesses.
    """

    _transport_name = "streamable_http"

    def __init__(
        self, *, server_id: str, url: str,
        headers: Mapping[str, str] | None = None, timeout: float = 30.0,
        allow_private_network: bool | None = None,
    ) -> None:
        nonempty(url, "url")
        if any(character.isspace() or ord(character) < 32 for character in url):
            raise MCPConfigurationError("url must not contain whitespace or control characters")
        try:
            parsed = urlsplit(url)
            valid = (parsed.scheme in ("http", "https") and parsed.hostname
                     and not parsed.username and not parsed.password and not parsed.fragment)
            parsed.port
        except ValueError as error:
            raise MCPConfigurationError("Invalid MCP endpoint URL") from error
        if not valid:
            raise MCPConfigurationError("url must be an HTTP(S) endpoint without credentials or fragment")
        if headers is not None and (not isinstance(headers, Mapping) or any(
            not isinstance(k, str) or re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", k) is None
            or not isinstance(v, str) or not v.isascii()
            or any(c in k + v for c in "\r\n\0") for k, v in headers.items()
        )):
            raise MCPConfigurationError("headers must map valid names to text values")
        self._url = url
        self._headers = dict(headers or {})
        self._allow_private_network = (
            bool(allow_private_network)
            if allow_private_network is not None
            else _allow_private_network_env()
        )
        super().__init__(server_id=server_id, timeout=timeout)
        self._http = dependency("httpx")
        self._http_transport = dependency("mcp.client.streamable_http")
        validate_http_endpoint_url(
            self._url,
            allow_private_network=self._allow_private_network,
            require_dns=False,
        )

    async def _guard_request(self, request: Any) -> None:
        validate_http_endpoint_url(
            str(request.url),
            allow_private_network=self._allow_private_network,
            require_dns=True,
        )

    @asynccontextmanager
    async def _transport(self) -> AsyncIterator[Any]:
        validate_http_endpoint_url(
            self._url,
            allow_private_network=self._allow_private_network,
            require_dns=True,
        )
        async with self._http.AsyncClient(
            headers=self._headers,
            timeout=self._timeout,
            follow_redirects=False,
            trust_env=False,
            event_hooks={"request": [self._guard_request]},
        ) as client:
            async with self._http_transport.streamable_http_client(
                self._url, http_client=client, terminate_on_close=True,
            ) as streams:
                yield streams
