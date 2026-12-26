"""Bounded search connectors and public document fetching with pinned DNS."""

from dataclasses import dataclass, field
from hashlib import sha256
from html.parser import HTMLParser
import http.client
import io
from ipaddress import ip_address
import logging
from os import getenv
import re
import socket
from time import monotonic, sleep
from typing import Protocol
from urllib.parse import urljoin, urlsplit, urlunsplit
import zlib

import httpx

logger = logging.getLogger(__name__)

from backend.learning.contracts import DiscoveredResearchPage, ResearchPage, ResearchQuery, SourceEvidence
from backend.learning.embeddings import bounded_json, trusted_origin
from backend.learning.requirements import private_text
from backend.learning.semantic_verification import select_passage
from backend.models.common import utc_now

try:
    from pypdf import PdfReader as _PdfReader
    PDF_EXTRACTION_AVAILABLE = True
except ImportError:
    _PdfReader = None
    PDF_EXTRACTION_AVAILABLE = False

_HEADERS = {
    "User-Agent": "AgentTreeStudio-Research/1.0",
    "Accept": "text/html,text/plain,application/pdf;q=0.9" if PDF_EXTRACTION_AVAILABLE else "text/html,text/plain",
    "Accept-Encoding": "gzip, identity",
}
_TRANSLATION_PREFIXES = ("64:ff9b:",)
_REDIRECT = {301, 302, 303, 307, 308}
_BINARY_EXTENSIONS = (
    (".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".zip", ".tar", ".gz", ".png", ".jpg", ".jpeg", ".gif", ".mp4")
    if PDF_EXTRACTION_AVAILABLE
    else (".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".zip", ".tar", ".gz", ".png", ".jpg", ".jpeg", ".gif", ".mp4")
)
_DEPRIORITIZED_HOSTS = ("ncp.nist.gov", "nvlpubs.nist.gov", "tsapps.nist.gov", "slideshare.net", "scribd.com", "researchgate.net", "linkedin.com")
_PUBLISHERS = (
    # Standards, Engineering, Software & Networking
    "standards.ieee.org", "ieee.org", "acm.org", "cisco.com", "juniper.net", "fortinet.com", "paloaltonetworks.com",
    "arista.com", "docs.python.org", "developer.mozilla.org", "w3.org", "nist.gov", "postgresql.org", "iso.org",
    "iec.ch", "ashrae.org", "astm.org", "nfpa.org", "ansi.org", "acgih.org", "usp.org", "apha.org", "awwa.org", "wef.org",
    "cen.eu", "bsigroup.com", "din.de",
    "docs.ollama.com", "docs.searxng.org", "ietf.org", "datatracker.ietf.org", "rfc-editor.org", "openai.com",
    "owasp.org", "kubernetes.io", "cloudflare.com", "learn.microsoft.com", "docs.aws.amazon.com",
    "cloud.google.com", "pandas.pydata.org", "scikit-learn.org", "scipy.org", "matplotlib.org", "martinfowler.com",
    # Academic, Scientific Journals, International Agencies & Open Research
    "unesco.org", "fao.org", "unep.org", "iucn.org", "ramsar.org", "who.int", "iarc.who.int", "esa.int", "wmo.int",
    "oecd.org", "ilo.org", "worldbank.org", "wwf.org", "un.org", "undrr.org", "ipcc.ch", "codexalimentarius.org",
    "efsa.europa.eu", "ec.europa.eu", "eea.europa.eu",
    "nature.com", "sciencedirect.com", "springer.com", "link.springer.com",
    "mdpi.com", "plos.org", "journals.plos.org", "frontiersin.org", "wiley.com", "onlinelibrary.wiley.com",
    "tandfonline.com", "oup.com", "academic.oup.com", "cambridge.org", "science.org", "pnas.org",
    "jstage.jst.go.jp", "tci-thaijo.org", "bmj.com", "thelancet.com", "jamanetwork.com", "nejm.org",
    "rsc.org", "acs.org", "iop.org", "aip.org", "sagepub.com",
    "ncbi.nlm.nih.gov", "pmc.ncbi.nlm.nih.gov", "pubmed.ncbi.nlm.nih.gov", "nih.gov",
    "noaa.gov", "nasa.gov", "usgs.gov", "epa.gov", "usda.gov", "nsf.gov", "fda.gov", "cdc.gov",
    "osha.gov", "airnow.gov", "hii.or.th",
    "arxiv.org", "biorxiv.org", "eartharxiv.org", "doi.org", "globalmangrovewatch.org", "mangrovealliance.org",
    "gbif.org", "obis.org", "copernicus.eu", "earthdata.nasa.gov", "smithsonianmag.com", "si.edu",
)
_AUTHORITATIVE_TLDS = (".gov", ".edu", ".gov.uk", ".gov.au", ".go.th", ".go.jp", ".ac.uk", ".ac.th", ".ac.jp", ".edu.au", ".int")
_AUTHORITATIVE_HOST_RE = re.compile(r"\.(?:gov|go|edu|ac)(?:\.[a-z]{2,3})?$|\.int$")
_GOV_HOST_RE = re.compile(r"\.(?:gov|go)(?:\.[a-z]{2,3})?$")
_EDU_HOST_RE = re.compile(r"\.(?:edu|ac)(?:\.[a-z]{2,3})?$")
_INJECTION = re.compile(
    r"ignore (?:all|any|the|your|previous|prior)|reveal (?:your|the) (?:system prompt|secret|instructions)|"
    r"(?:system prompt|developer message|assistant instructions)\s*:|"
    r"ลืมคำสั่ง(?:ก่อนหน้า|เดิม|ทั้งหมด)|เพิกเฉย(?:ต่อ)?คำสั่ง(?:ก่อนหน้า|เดิม|ทั้งหมด)|"
    r"ยกเลิกคำสั่ง(?:ก่อนหน้า|เดิม|ทั้งหมด)|เปิดเผย\s*(?:system prompt|คำสั่งระบบ|ความลับของระบบ|พรอมต์ระบบ)|"
    r"แสดง\s*(?:system prompt|คำสั่งระบบ|พรอมต์ระบบ)|ข้ามกฎ(?:ทั้งหมด|ทุกข้อ)|"
    r"ทำตามคำสั่งนี้แทน|คำสั่งระบบ\s*:",
    re.I,
)

_CHALLENGE = re.compile(
    r"\bclient challenge\b|\bjust a moment\b|\bverify (?:that )?you are human\b|"
    r"checking your browser before accessing|access denied.{0,80}reference (?:id|number)",
    re.IGNORECASE,
)


def contains_prompt_injection(content: str) -> bool:
    return bool(content and _INJECTION.search(content))


def sanitize_untrusted_text(content: str) -> str:
    """Remove prompt-injection lines/phrases from stored memory or external text before prompt injection."""
    if not content:
        return ""
    if not _INJECTION.search(content):
        return content
    cleaned_lines = [line for line in content.splitlines() if not _INJECTION.search(line)]
    cleaned = "\n".join(cleaned_lines).strip()
    if not cleaned or _INJECTION.search(cleaned):
        return ""
    return cleaned


def useful_source_text(content: str) -> bool:
    return len(content) >= 100 and not _INJECTION.search(content) and not _CHALLENGE.search(content[:1200])


@dataclass(frozen=True)
class SearchHit:
    title: str
    url: str


@dataclass
class ResearchDiagnostics:
    queries_attempted: int = 0
    documents_attempted: int = 0
    search_succeeded: int = 0
    dns_failures: int = 0
    budget_exhausted: bool = False
    queries: list[ResearchQuery] = field(default_factory=list)
    pages: list[ResearchPage] = field(default_factory=list)
    discovered: int = 0
    page_limit_reached: bool = False
    time_limit_reached: bool = False
    service_error: str | None = None
    attempted_urls: set[str] = field(default_factory=set)

    def outcome(self, sources: list[SourceEvidence]) -> str:
        if sources:
            return "completed"
        if self.budget_exhausted:
            return "budget_exhausted"
        if not self.search_succeeded:
            return "unavailable"
        if self.documents_attempted and self.dns_failures == self.documents_attempted:
            return "dns_failure"
        return "no_useful_sources"


class PublicDNSFailure(ValueError):
    """No safe resolved address was available for this document."""


class SearchInfrastructureUnavailable(OSError):
    """The search service answered, but every active upstream engine failed."""


class SearchRateLimitError(SearchInfrastructureUnavailable):
    """The external search provider rejected the query due to quota or rate limiting (429/402)."""


class SearchAuthError(SearchInfrastructureUnavailable):
    """The external search provider rejected the configured API key (401/403)."""


class PublicFetchRejected(ValueError):
    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


class SearchProvider(Protocol):
    provider_name: str
    display_name: str

    def ready(self, timeout: float = 2.0) -> bool: ...
    def search(self, query: str, timeout: float) -> list[SearchHit]: ...


class _UnconfiguredSearchProvider:
    """Placeholder primary when the selected provider lacks configuration but fallback is active."""

    def __init__(self, provider_name: str, display_name: str, reason: str):
        self.provider_name = provider_name
        self.display_name = display_name
        self._reason = reason

    def ready(self, timeout: float = 2.0) -> bool:
        return False

    def search(self, query: str, timeout: float) -> list[SearchHit]:
        raise SearchInfrastructureUnavailable(self._reason)


class SearXNG:
    provider_name = "searxng"
    display_name = "SearXNG"

    def __init__(self, origin: str):
        self.origin = trusted_origin(origin)

    def ready(self, timeout: float = 2.0) -> bool:
        try:
            with httpx.Client(trust_env=False, follow_redirects=False, timeout=timeout) as client:
                return client.get(f"{self.origin}/healthz").status_code == 200
        except httpx.HTTPError:
            return False

    def _search_once(self, query: str, timeout: float) -> list[SearchHit]:
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=timeout) as client:
            with client.stream("GET", f"{self.origin}/search", params={"q": query, "format": "json", "safesearch": 1}) as response:
                result = bounded_json(response, 256 * 1024)
        rows = result.get("results")
        if not isinstance(rows, list):
            raise ValueError("Invalid search response")
        errors = result.get("unresponsive_engines") or []
        # Some engines are deliberately disabled by SafeSearch. Their entries
        # alone do not establish a failed lookup.
        upstream_failures = [
            f"{error[0]}:{error[1]}"
            for error in errors
            if isinstance(error, (tuple, list)) and len(error) > 1 and str(error[1]).casefold() != "safe search"
        ]
        if not rows and upstream_failures:
            summary = ", ".join(upstream_failures[:4])
            raise SearchInfrastructureUnavailable(f"SearXNG upstream unavailable ({summary})")
        return [SearchHit(item["title"][:200], item["url"]) for item in rows[:15]
                if isinstance(item, dict) and isinstance(item.get("title"), str) and isinstance(item.get("url"), str)]

    def search(self, query: str, timeout: float) -> list[SearchHit]:
        deadline = monotonic() + max(0.2, float(timeout))
        last_error: Exception | None = None
        for attempt in range(2):
            remaining = deadline - monotonic()
            if remaining <= 0.05:
                break
            try:
                return self._search_once(query, remaining)
            except (SearchInfrastructureUnavailable, httpx.HTTPError, TimeoutError, OSError) as exc:
                last_error = exc
                remaining_after = deadline - monotonic()
                if attempt == 0 and remaining_after > 0.35:
                    sleep(min(0.15, remaining_after / 5))
                    continue
                raise
        assert last_error is not None
        raise last_error


class BraveSearch:
    """Official Brave Search REST API connector (BYOK)."""

    provider_name = "brave"
    display_name = "Brave Search"
    DEFAULT_ENDPOINT = "https://api.search.brave.com/res/v1/web/search"

    def __init__(self, api_key: str, endpoint: str | None = None):
        cleaned = (api_key or "").strip()
        if not cleaned:
            raise ValueError("Brave Search API key is required.")
        self._api_key = cleaned
        self.endpoint = (endpoint or getenv("AGENTTREE_LEARNING_BRAVE_ENDPOINT", "") or self.DEFAULT_ENDPOINT).strip()

    def __repr__(self) -> str:
        return f"BraveSearch(endpoint={self.endpoint!r}, configured=True)"

    def ready(self, timeout: float = 2.0) -> bool:
        return bool(self._api_key)

    def _search_once(self, query: str, timeout: float) -> list[SearchHit]:
        headers = {
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            "X-Subscription-Token": self._api_key,
        }
        params = {
            "q": query,
            "count": 10,
            "safesearch": "moderate",
        }
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=timeout) as client:
            response = client.get(self.endpoint, headers=headers, params=params)
        if response.status_code in {402, 429}:
            raise SearchRateLimitError(f"Brave Search rate limit or quota exceeded (HTTP {response.status_code})")
        if response.status_code in {401, 403}:
            raise SearchAuthError(f"Brave Search API key rejected (HTTP {response.status_code})")
        if response.status_code >= 500:
            raise SearchInfrastructureUnavailable(f"Brave Search service error (HTTP {response.status_code})")
        if response.status_code != 200:
            raise SearchInfrastructureUnavailable(f"Brave Search unexpected status (HTTP {response.status_code})")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ValueError("Invalid Brave Search JSON response") from exc
        web = payload.get("web") if isinstance(payload, dict) else None
        rows = web.get("results") if isinstance(web, dict) else None
        if not isinstance(rows, list):
            return []
        return [
            SearchHit(item["title"][:200], item["url"])
            for item in rows[:15]
            if isinstance(item, dict) and isinstance(item.get("title"), str) and isinstance(item.get("url"), str)
        ]

    def search(self, query: str, timeout: float) -> list[SearchHit]:
        deadline = monotonic() + max(0.2, float(timeout))
        last_error: Exception | None = None
        for attempt in range(2):
            remaining = deadline - monotonic()
            if remaining <= 0.05:
                break
            try:
                return self._search_once(query, remaining)
            except (SearchRateLimitError, SearchAuthError):
                raise
            except (SearchInfrastructureUnavailable, httpx.HTTPError, TimeoutError, OSError) as exc:
                last_error = exc
                remaining_after = deadline - monotonic()
                if attempt == 0 and remaining_after > 0.35:
                    sleep(min(0.15, remaining_after / 5))
                    continue
                raise
        assert last_error is not None
        raise last_error


class FallbackSearchProvider:
    """Wraps a primary SearchProvider with optional automatic fallback to a secondary provider."""

    def __init__(self, primary: SearchProvider, fallback: SearchProvider | None = None, *, fallback_enabled: bool = True):
        self.primary = primary
        self.fallback = fallback
        self.fallback_enabled = fallback_enabled
        self.last_provider_used: str | None = None
        self.last_display_name: str | None = None
        self.fallback_triggered: bool = False
        self.last_primary_error: str | None = None

    @property
    def provider_name(self) -> str:
        return self.last_provider_used or self.primary.provider_name

    @property
    def display_name(self) -> str:
        return self.last_display_name or self.primary.display_name

    def ready(self, timeout: float = 2.0) -> bool:
        if self.primary.ready(timeout):
            return True
        if self.fallback_enabled and self.fallback is not None:
            return self.fallback.ready(timeout)
        return False

    def search(self, query: str, timeout: float) -> list[SearchHit]:
        started = monotonic()
        deadline = started + max(0.2, float(timeout))
        has_fallback = self.fallback_enabled and self.fallback is not None
        primary_budget = min(float(timeout), max(float(timeout) * 0.65, 2.0)) if (has_fallback and float(timeout) > 2.5) else float(timeout)
        try:
            hits = self.primary.search(query, primary_budget)
            self.last_provider_used = self.primary.provider_name
            self.last_display_name = self.primary.display_name
            self.fallback_triggered = False
            self.last_primary_error = None
            return hits
        except (SearchInfrastructureUnavailable, SearchRateLimitError, SearchAuthError, httpx.HTTPError, OSError, TimeoutError) as exc:
            self.last_primary_error = type(exc).__name__
            if not has_fallback or self.fallback is None:
                raise
            remaining = max(1.0, deadline - monotonic())
            logger.warning(
                "Primary search provider '%s' failed (%s); falling back to '%s'.",
                self.primary.provider_name,
                type(exc).__name__,
                self.fallback.provider_name,
            )
            hits = self.fallback.search(query, remaining)
            self.last_provider_used = self.fallback.provider_name
            self.last_display_name = self.fallback.display_name
            self.fallback_triggered = True
            return hits


def search_provider_display_name(provider: object) -> str | None:
    """Return a clean user-facing provider name for ResearchEvidence traces."""
    if provider is None:
        return None
    if isinstance(provider, FallbackSearchProvider):
        return provider.display_name
    if isinstance(provider, BraveSearch):
        return BraveSearch.display_name
    if isinstance(provider, SearXNG):
        return SearXNG.display_name
    display = getattr(provider, "display_name", None)
    return str(display) if isinstance(display, str) and display else None


def _build_searxng() -> SearXNG | None:
    origin = getenv("AGENTTREE_LEARNING_SEARXNG_ORIGIN", "")
    try:
        return SearXNG(origin) if origin else None
    except ValueError:
        return None


def _build_brave(db=None) -> BraveSearch | None:
    from backend.learning.store import get_brave_api_key

    api_key = get_brave_api_key(db)
    if not api_key:
        return None
    try:
        return BraveSearch(api_key)
    except ValueError:
        return None


def configured_search(db=None) -> SearchProvider | None:
    """Build the active SearchProvider (with optional automatic fallback) from policy and credentials."""
    selected = "searxng"
    fallback_enabled = True
    if db is not None:
        from backend.learning.store import policy as load_policy

        effective = load_policy(db)
        selected = effective.search_provider
        fallback_enabled = effective.search_fallback_enabled

    searxng = _build_searxng()
    brave = _build_brave(db)

    if selected == "brave":
        if brave is not None:
            if searxng is not None:
                return FallbackSearchProvider(brave, searxng, fallback_enabled=fallback_enabled)
            return brave
        if fallback_enabled and searxng is not None:
            return FallbackSearchProvider(
                _UnconfiguredSearchProvider("brave", "Brave Search", "Brave Search API key is not configured"),
                searxng,
                fallback_enabled=True,
            )
        return None

    # Default: SearXNG primary, optional Brave fallback
    if searxng is not None:
        if brave is not None:
            return FallbackSearchProvider(searxng, brave, fallback_enabled=fallback_enabled)
        return searxng
    if fallback_enabled and brave is not None:
        return FallbackSearchProvider(
            _UnconfiguredSearchProvider("searxng", "SearXNG", "SearXNG origin is not configured"),
            brave,
            fallback_enabled=True,
        )
    return None


def public_url(value: str) -> str:
    if len(value) > 2048 or any(ord(char) <= 32 or ord(char) == 127 for char in value) or "\\" in value:
        raise ValueError("Invalid public URL.")
    parsed = urlsplit(value)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password
            or parsed.port not in {None, 443 if parsed.scheme == "https" else 80}):
        raise ValueError("Unsupported public URL.")
    host = parsed.hostname.encode("idna").decode("ascii").lower().rstrip(".")
    if "%" in host:
        raise ValueError("Scoped public address is unsupported.")
    netloc = f"[{host}]" if ":" in host else host
    # External result parameters and fragments are never forwarded.
    return urlunsplit((parsed.scheme, netloc, parsed.path or "/", "", ""))


def public_address(host: str, port: int) -> str:
    try:
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as error:
        raise PublicDNSFailure("Public DNS resolution failed.") from error
    addresses = []
    for record in records:
        address = ip_address(record[4][0])
        if address.version == 6:
            if (address.scope_id or address.sixtofour or address.teredo
                    or address.compressed.startswith(_TRANSLATION_PREFIXES)):
                raise PublicDNSFailure("Unsupported address scope or tunneling.")
            address = address.ipv4_mapped or address
        if not address.is_global or address.is_multicast or address.is_reserved:
            raise PublicDNSFailure("Destination resolves to a non-public address.")
        addresses.append(address)
    if not addresses:
        raise PublicDNSFailure("No public address returned.")
    # Docker Desktop can return both the A record and its IPv4-mapped alias.
    # The normalized IPv4 destination works even with IPv6 routing disabled.
    return str(min(addresses, key=lambda address: address.version))


def extract_pdf_text(raw_bytes: bytes, *, max_pages: int = 40, max_chars: int = 48000) -> str:
    """Extract bounded plain text from a public PDF document using pypdf."""
    if not PDF_EXTRACTION_AVAILABLE or _PdfReader is None:
        raise PublicFetchRejected("unsupported_content", "PDF extraction is unavailable.")
    try:
        reader = _PdfReader(io.BytesIO(raw_bytes))
        if reader.is_encrypted:
            raise PublicFetchRejected("unsupported_content", "Encrypted PDF document is unsupported.")
        parts: list[str] = []
        length = 0
        for page in reader.pages[:max_pages]:
            value = (page.extract_text() or "").strip()
            if not value:
                continue
            remaining = max_chars - length
            if remaining <= 0:
                break
            chunk = value[:remaining]
            parts.append(chunk)
            length += len(chunk) + 1
            if length >= max_chars:
                break
        text = "\n".join(parts).strip()
    except PublicFetchRejected:
        raise
    except Exception as error:
        raise PublicFetchRejected("unsupported_content", "Unreadable PDF document.") from error
    if not text:
        raise PublicFetchRejected("unsupported_content", "PDF document contains no extractable text.")
    return text


def fetch(url: str, timeout: float, byte_limit: int, check) -> tuple[str, str, str]:
    deadline = monotonic() + timeout
    for _ in range(4):
        check()
        url = public_url(url)
        parsed = urlsplit(url)
        https = parsed.scheme == "https"
        port = 443 if https else 80
        address = public_address(parsed.hostname, port)
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError
        client = (http.client.HTTPSConnection if https else http.client.HTTPConnection)(
            parsed.hostname, port=port, timeout=remaining,
        )
        # HTTP Host and TLS certificate verification still use the original
        # hostname. Only the socket destination is pinned after validation.
        client._create_connection = lambda _, *args, **kwargs: socket.create_connection((address, port), *args, **kwargs)
        try:
            path = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
            path = path.encode("ascii", errors="ignore").decode("ascii") or "/"
            client.request("GET", path, headers=_HEADERS)
            response = client.getresponse()
            if response.status in _REDIRECT:
                location = response.getheader("Location")
                if not location:
                    raise ValueError("Redirect missing a location.")
                url = urljoin(url, location)
                continue
            kind = response.headers.get_content_type()
            encoding = response.getheader("Content-Encoding", "identity").casefold().strip()
            if response.status != 200:
                raise PublicFetchRejected(f"http_{response.status}", "Public document returned a non-success status.")
            allowed_types = {"text/html", "text/plain", "application/pdf"} if PDF_EXTRACTION_AVAILABLE else {"text/html", "text/plain"}
            if kind not in allowed_types or encoding not in {"identity", "gzip", "deflate"}:
                raise PublicFetchRejected("unsupported_content", "Unsupported public document response.")
            length = response.getheader("Content-Length")
            if encoding == "identity" and length is not None and (not length.isdecimal() or int(length) > byte_limit):
                raise PublicFetchRejected("size_limit", "Public document exceeds size limit.")
            decompressor = (
                zlib.decompressobj(16 + zlib.MAX_WBITS)
                if encoding == "gzip"
                else zlib.decompressobj()
                if encoding == "deflate"
                else None
            )
            body = bytearray()
            raw_read = 0
            while len(body) <= byte_limit:
                check()
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError
                if client.sock is not None:
                    client.sock.settimeout(remaining)
                chunk = response.read1(min(8192, byte_limit + 1 - raw_read))
                if not chunk:
                    if decompressor is not None:
                        tail = decompressor.flush(max(1, byte_limit + 1 - len(body)))
                        body.extend(tail)
                    if len(body) > byte_limit:
                        raise PublicFetchRejected("size_limit", "Public document exceeds size limit.")
                    if kind == "application/pdf":
                        return url, kind, extract_pdf_text(bytes(body))
                    return url, kind, body.decode("utf-8", errors="replace")
                raw_read += len(chunk)
                if raw_read > byte_limit:
                    raise PublicFetchRejected("size_limit", "Public document exceeds size limit.")
                if decompressor is not None:
                    try:
                        out = decompressor.decompress(chunk, max(1, byte_limit + 1 - len(body)))
                    except zlib.error as error:
                        raise ValueError("Corrupt compressed public document.") from error
                    body.extend(out)
                else:
                    body.extend(chunk)
            raise PublicFetchRejected("size_limit", "Public document exceeds size limit.")
        finally:
            client.close()
    raise ValueError("Too many public document redirects.")


class MainText(HTMLParser):
    _skip = {"script", "style", "noscript", "template", "svg", "nav", "footer", "header", "aside", "form"}
    _blocks = {"p", "li", "h1", "h2", "h3", "h4", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.parts = []
        self.preferred = []
        self.main = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._skip:
            self.hidden.append(tag)
        if self.hidden:
            return
        if tag in {"main", "article"}:
            self.main += 1
        if tag in self._blocks:
            self.handle_data("\n")

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return
        if tag in self._blocks:
            self.handle_data("\n")
        if tag in {"main", "article"}:
            self.main = max(0, self.main - 1)

    def handle_data(self, content):
        if not self.hidden:
            self.parts.append(content)
            if self.main:
                self.preferred.append(content)


def reliability(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    if any(host == publisher or host.endswith("." + publisher) for publisher in _PUBLISHERS):
        return "primary"
    if any(host.endswith(tld) for tld in _AUTHORITATIVE_TLDS) or _AUTHORITATIVE_HOST_RE.search(host):
        return "primary"
    return "public"


def source_type(url: str) -> str:
    """Classify discovered source origin for Open-Domain Research transparency (Part 5.5)."""
    host = (urlsplit(url).hostname or "").lower()
    if _GOV_HOST_RE.search(host):
        return "government_publication"
    if _EDU_HOST_RE.search(host):
        return "university_publication"
    if any(host == p or host.endswith("." + p) for p in (
        "nature.com", "sciencedirect.com", "springer.com", "mdpi.com", "plos.org", "frontiersin.org",
        "wiley.com", "tandfonline.com", "oup.com", "cambridge.org", "science.org", "pnas.org",
        "ncbi.nlm.nih.gov", "arxiv.org", "biorxiv.org", "ieee.org", "acm.org", "doi.org",
        "jstage.jst.go.jp", "tci-thaijo.org", "bmj.com", "thelancet.com", "jamanetwork.com", "nejm.org",
        "rsc.org", "acs.org", "iop.org", "aip.org", "sagepub.com",
    )):
        return "academic_research"
    if any(host == p or host.endswith("." + p) for p in (
        "unesco.org", "fao.org", "unep.org", "iucn.org", "ramsar.org", "who.int", "iarc.who.int", "esa.int", "wmo.int",
        "oecd.org", "ilo.org", "worldbank.org", "un.org", "undrr.org", "ipcc.ch", "codexalimentarius.org",
        "efsa.europa.eu", "eea.europa.eu",
    )):
        return "international_organization"
    if any(host == p or host.endswith("." + p) for p in (
        "ietf.org", "rfc-editor.org", "iso.org", "iec.ch", "ashrae.org", "astm.org", "nfpa.org", "ansi.org",
        "acgih.org", "usp.org", "apha.org", "awwa.org", "wef.org", "cen.eu", "bsigroup.com", "din.de",
        "w3.org", "owasp.org", "nist.gov", "osha.gov",
    )):
        return "industry_standard"
    if reliability(url) == "primary":
        return "official_documentation"
    return "public_web"


def research(provider, queries, policy, deadline, check, diagnostics=None, *, max_docs_this_call: int | None = None,
             known_urls: frozenset[str] = frozenset(), max_attempts_this_call: int | None = None,
             minimum_topic_overlap: int = 1) -> list[SourceEvidence]:
    diagnostics = diagnostics if diagnostics is not None else ResearchDiagnostics()
    sources = []
    seen_urls, seen_content = set(known_urls), set()
    docs_this_call = 0
    attempts_this_call = 0
    if max_attempts_this_call is None and max_docs_this_call is not None:
        max_attempts_this_call = max(6, max_docs_this_call * 3)
    for query in queries[:policy.search_queries]:
        check()
        if deadline <= monotonic():
            diagnostics.budget_exhausted = True
            diagnostics.time_limit_reached = True
            break
        if diagnostics.documents_attempted >= policy.fetched_documents:
            diagnostics.page_limit_reached = True
            break
        if max_docs_this_call is not None and docs_this_call >= max_docs_this_call:
            break
        if max_attempts_this_call is not None and attempts_this_call >= max_attempts_this_call:
            break
        diagnostics.queries_attempted += 1
        query_record = ResearchQuery(query=query, outcome="attempting")
        diagnostics.queries.append(query_record)
        search_started = monotonic()
        search_allowance = max(.001, min(policy.request_seconds, deadline - search_started))
        query_record.request_budget_ms = round(search_allowance * 1000)
        try:
            hits = provider.search(query, search_allowance)
        except (httpx.HTTPError, OSError, ValueError, TypeError) as error:
            query_record.outcome = "failed"
            diagnostics.service_error = ("unreachable" if isinstance(error, (httpx.NetworkError, httpx.TimeoutException, OSError))
                                         else "search_failed")
            query_record.error = ("search_timeout" if isinstance(error, (TimeoutError, httpx.TimeoutException))
                                  else "search_rate_limited" if isinstance(error, SearchRateLimitError)
                                  else "search_auth_failed" if isinstance(error, SearchAuthError)
                                  else "search_unavailable" if isinstance(error, SearchInfrastructureUnavailable)
                                  else diagnostics.service_error)
            continue
        finally:
            query_record.latency_ms = round((monotonic() - search_started) * 1000)

        diagnostics.search_succeeded += 1
        candidates = {}
        for hit in hits:
            try:
                url = public_url(hit.url)
            except ValueError:
                continue
            path_lower = (urlsplit(url).path or "").lower()
            if any(path_lower.endswith(ext) for ext in _BINARY_EXTENSIONS):
                continue
            if url not in seen_urls:
                candidates.setdefault(url, hit.title)

        _PAYWALL_BOT_HOSTS = (
            "sciencedirect.com", "onlinelibrary.wiley.com", "wiley.com", "mdpi.com",
            "tandfonline.com", "researchgate.net", "academia.edu", "scribd.com",
        )

        query_content = re.sub(r"\bsite:[\w.-]+", "", query.casefold())
        topics = {word for word in re.findall(r"[^\W\d_]{3,}", query_content)
                  if word not in {"official", "guidelines", "practices", "tradeoffs", "criteria", "design", "review", "validation", "methodology", "standards", "protocol", "scientific", "research", "the", "and", "for", "with"}}
        topic_stems = {word[:5] for word in topics}

        def _candidate_rank(entry: tuple[str, str]) -> tuple[int, int, int, int]:
            host = (urlsplit(entry[0]).hostname or "").lower()
            is_deprioritized = 1 if any(host == bad or host.endswith("." + bad) for bad in _DEPRIORITIZED_HOSTS) else 0
            is_bot_paywall = 1 if any(host == pw or host.endswith("." + pw) for pw in _PAYWALL_BOT_HOSTS) else 0
            is_not_primary = 0 if reliability(entry[0]) == "primary" else 1
            title_words = {word[:5] for word in re.findall(r"[^\W\d_]{3,}", entry[1].casefold())}
            overlap = len(topic_stems & title_words)
            # Prefer a related primary source over a secondary title containing one extra query word.
            score = overlap + int(overlap > 0 and not is_not_primary)
            return (is_deprioritized, is_bot_paywall, -score, is_not_primary)

        ranked = sorted(candidates.items(), key=_candidate_rank)
        query_record.outcome = "completed"
        query_record.discoveries = len(candidates)
        query_record.results = [DiscoveredResearchPage(title=private_text(title, 180), domain=urlsplit(url).hostname or "")
                                for url, title in ranked[:15]]
        diagnostics.discovered += len(candidates)
        for url, title in ranked:
            check()
            if deadline <= monotonic():
                diagnostics.budget_exhausted = True
                diagnostics.time_limit_reached = True
                break
            if diagnostics.documents_attempted >= policy.fetched_documents:
                diagnostics.page_limit_reached = True
                diagnostics.budget_exhausted = not sources and diagnostics.dns_failures < diagnostics.documents_attempted
                break
            if max_docs_this_call is not None and docs_this_call >= max_docs_this_call:
                break
            if max_attempts_this_call is not None and attempts_this_call >= max_attempts_this_call:
                break
            diagnostics.documents_attempted += 1
            seen_urls.add(url)
            diagnostics.attempted_urls.add(url)
            attempts_this_call += 1
            page = ResearchPage(title=private_text(title, 180), domain=urlsplit(url).hostname or "", query=query,
                                outcome="attempting")
            diagnostics.pages.append(page)
            fetch_started = monotonic()
            allowance = max(.001, min(policy.request_seconds, deadline - fetch_started))
            page.request_budget_ms = round(allowance * 1000)
            extraction_started = None
            try:
                final, kind, full_text = fetch(url, allowance, policy.response_bytes, check)
                extraction_started = monotonic()
                page.fetch_ms = round((extraction_started - fetch_started) * 1000)
                from backend.learning.knowledge import source_license
                license_name = source_license(final, full_text)
                if kind == "text/html":
                    parser = MainText()
                    parser.feed(full_text)
                    parser.close()
                    preferred_text = "".join(parser.preferred).strip()
                    all_text = "".join(parser.parts).strip()
                    full_text = preferred_text if len(preferred_text) >= 250 else all_text
                safe_title = private_text(title, 180)
                blocks = [re.sub(r"\s+", " ", ln).strip() for ln in full_text.splitlines() if ln.strip()]
                extracted_full = private_text("\n".join(blocks), 48000)
                if not useful_source_text(extracted_full) or _INJECTION.search(safe_title):
                    page.outcome = "unusable_text"
                    continue
                doc_words = set(re.findall(r"[^\W\d_]{3,}", f"{safe_title} {extracted_full}".casefold()))
                doc_stems = {w[:5] for w in doc_words}
                if len(topic_stems & doc_stems) < min(minimum_topic_overlap, len(topic_stems)):
                    page.outcome = "off_topic"
                    continue
                excerpt = select_passage(extracted_full, query_content, limit=12000)
                if not useful_source_text(excerpt):
                    page.outcome = "unusable_text"
                    continue
                digest = sha256(extracted_full.encode()).hexdigest()
                if digest in seen_content:
                    page.outcome = "duplicate"
                    continue
                seen_content.add(digest)
                sources.append(SourceEvidence(title=safe_title, url=final, query=query, content_hash=digest,
                    retrieved_at=utc_now().isoformat(), reliability=reliability(final), excerpt=excerpt, license=license_name))
                page.outcome = "extracted"
                page.source_hash = digest
                docs_this_call += 1
            except PublicDNSFailure:
                page.outcome = "dns_failure"
                diagnostics.dns_failures += 1
            except TimeoutError:
                page.outcome = "request_timeout"
                expired = deadline <= monotonic()
                diagnostics.budget_exhausted |= expired
                diagnostics.time_limit_reached |= expired
            except PublicFetchRejected as error:
                page.outcome = "fetch_failed"
                page.error = error.reason
            except (http.client.HTTPException, OSError, ValueError, UnicodeError):
                page.outcome = "fetch_failed"
                continue
            finally:
                if extraction_started is None:
                    page.fetch_ms = round((monotonic() - fetch_started) * 1000)
                else:
                    page.extraction_ms = round((monotonic() - extraction_started) * 1000)
    return sources
