"""
Centralized SSRF Protection & Safe Outbound Fetch Helpers.

Enforces URL, host, IP, DNS, and redirect-hop validation across all RankIntel
HTTP clients, crawlers, Playwright fetchers, and TLS socket checks.
"""
from __future__ import annotations

import ipaddress
import socket
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import httpx
import requests

_BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata.google.internal",
    "metadata",
}

_REDIRECT_STATUS_CODES = {301, 302, 303, 307, 308}
_NAT64_WELL_KNOWN_NET = ipaddress.IPv6Network("64:ff9b::/96")


class SSRFBlockedError(Exception):
    """Raised when a URL, hostname, IP, socket target, or redirect hop violates SSRF safety rules."""


class DnsUnavailableError(OSError):
    """Raised when hostname DNS resolution fails."""


def is_forbidden_ip(ip_str: str) -> bool:
    """Return True if IP address is loopback, private, link-local, multicast, reserved, or unspecified."""
    try:
        clean_ip = str(ip_str).split("%", 1)[0].strip("[]")
        ip_obj = ipaddress.ip_address(clean_ip)
    except ValueError:
        return True

    def _check_obj(obj: ipaddress._BaseAddress) -> bool:
        return bool(
            obj.is_private
            or obj.is_loopback
            or obj.is_link_local
            or obj.is_multicast
            or obj.is_reserved
            or obj.is_unspecified
        )

    # Unwrap RFC 6052 NAT64 prefix (64:ff9b::/96) and enforce SSRF rules on the embedded IPv4 address
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj in _NAT64_WELL_KNOWN_NET:
        embedded_v4 = ipaddress.IPv4Address(int(ip_obj) & 0xFFFFFFFF)
        return _check_obj(embedded_v4)

    if _check_obj(ip_obj):
        return True

    ipv4_mapped = getattr(ip_obj, "ipv4_mapped", None)
    if ipv4_mapped is not None and _check_obj(ipv4_mapped):
        return True

    return False


def default_dns_resolver(hostname: str, port: int) -> List[str]:
    """Resolve hostname to IP address strings via socket.getaddrinfo."""
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        ips: List[str] = []
        for info in infos:
            sockaddr = info[4]
            if sockaddr and len(sockaddr) >= 1:
                ip = str(sockaddr[0])
                if ip not in ips:
                    ips.append(ip)
        if not ips:
            raise DnsUnavailableError(f"No DNS records resolved for {hostname}")
        return ips
    except socket.gaierror as exc:
        raise DnsUnavailableError(f"DNS resolution failed for {hostname}: {exc}") from exc


def validate_safe_host(
    hostname: str,
    port: int = 443,
    dns_resolver: Optional[Callable[[str, int], List[str]]] = None,
    *,
    resolve_dns: bool = True,
    fail_on_dns_error: bool = True,
) -> str:
    """Validate a hostname and port for outbound connections (HTTP/HTTPS or TLS sockets)."""
    clean_host = (hostname or "").strip().lower().rstrip(".").strip("[]")
    if not clean_host:
        raise SSRFBlockedError("Missing hostname in URL")

    if (
        clean_host in _BLOCKED_HOSTNAMES
        or clean_host.endswith(".local")
        or clean_host.endswith(".localhost")
        or clean_host.endswith(".internal")
        or clean_host.endswith(".localdomain")
    ):
        raise SSRFBlockedError(f"Blocked internal/local hostname '{clean_host}'")

    if port not in (80, 443):
        raise SSRFBlockedError(f"Non-standard HTTP port {port} blocked for safety")

    is_ip_literal = False
    try:
        ipaddress.ip_address(clean_host)
        is_ip_literal = True
    except ValueError:
        is_ip_literal = False

    if is_ip_literal:
        if is_forbidden_ip(clean_host):
            raise SSRFBlockedError(f"Blocked non-public IP literal '{clean_host}'")
        return clean_host

    if not resolve_dns:
        return clean_host

    resolver = dns_resolver or default_dns_resolver
    try:
        resolved_ips = resolver(clean_host, port)
    except DnsUnavailableError:
        if fail_on_dns_error:
            raise
        return clean_host

    for ip in resolved_ips:
        if is_forbidden_ip(ip):
            raise SSRFBlockedError(
                f"Hostname '{clean_host}' resolved to blocked non-public IP '{ip}'"
            )

    return clean_host


def validate_safe_http_url(
    raw_url: str,
    dns_resolver: Optional[Callable[[str, int], List[str]]] = None,
    *,
    resolve_dns: bool = True,
    fail_on_dns_error: bool = True,
) -> Tuple[str, str, str]:
    """
    Validate that raw_url is a safe public HTTP(S) URL:
    - Rejects non-HTTP(S) schemes
    - Rejects credentials embedded in authority (user:pass@)
    - Rejects localhost / internal hostnames and non-80/443 ports
    - Rejects private / loopback / link-local / multicast / reserved IP literals and DNS resolutions
    Returns (normalized_scheme, hostname, clean_url).
    """
    if not raw_url or not isinstance(raw_url, str):
        raise SSRFBlockedError("Empty or invalid URL")

    stripped = raw_url.strip()
    parsed = urlparse(stripped)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise SSRFBlockedError(f"Unsupported URL scheme '{scheme}'; only http/https permitted")

    if parsed.username is not None or parsed.password is not None or "@" in (parsed.netloc or ""):
        raise SSRFBlockedError("Credentials embedded in URL authority are rejected")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    port = parsed.port or (443 if scheme == "https" else 80)

    clean_host = validate_safe_host(
        hostname,
        port=port,
        dns_resolver=dns_resolver,
        resolve_dns=resolve_dns,
        fail_on_dns_error=fail_on_dns_error,
    )
    return scheme, clean_host, stripped


def validate_url_for_fetch(
    raw_url: str,
    dns_resolver: Optional[Callable[[str, int], List[str]]] = None,
    *,
    resolve_dns: bool = True,
) -> Tuple[str, str, str]:
    """
    Validate an outbound fetch URL.
    Always blocks private/loopback/internal URLs and DNS resolutions pointing to internal IPs;
    allows unresolvable hostnames to propagate cleanly to the underlying transport layer unless
    strict DNS validation is required.
    """
    return validate_safe_http_url(
        raw_url,
        dns_resolver=dns_resolver,
        resolve_dns=resolve_dns,
        fail_on_dns_error=False,
    )


def safe_requests_get(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    params: Optional[Dict[str, Any]] = None,
    timeout: float = 10.0,
    stream: bool = False,
    max_redirects: int = 10,
    dns_resolver: Optional[Callable[[str, int], List[str]]] = None,
    resolve_dns: bool = True,
) -> requests.Response:
    """Perform a requests.get with SSRF validation on the target URL and every redirect hop."""
    current_url = url
    current_params = params

    for hop in range(max_redirects + 1):
        validate_url_for_fetch(current_url, dns_resolver=dns_resolver, resolve_dns=resolve_dns)
        req_kwargs: Dict[str, Any] = {
            "headers": headers,
            "timeout": timeout,
            "allow_redirects": False,
        }
        if current_params is not None:
            req_kwargs["params"] = current_params
        if stream:
            req_kwargs["stream"] = True

        resp = requests.get(current_url, **req_kwargs)
        current_params = None  # Query params apply only to initial request URL

        status_code = getattr(resp, "status_code", None)
        resp_headers = getattr(resp, "headers", None) or {}
        if status_code in _REDIRECT_STATUS_CODES:
            location = resp_headers.get("location") or resp_headers.get("Location")
            if location:
                if hasattr(resp, "close"):
                    try:
                        resp.close()
                    except Exception:
                        pass
                current_url = urljoin(current_url, str(location).strip())
                continue
        if hop > 0:
            try:
                setattr(resp, "_ssrf_redirect_count", hop)
            except Exception:
                pass
        return resp

    raise SSRFBlockedError(f"Exceeded maximum redirect hops ({max_redirects}) safely")


def safe_httpx_get(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 10.0,
    client: Optional[httpx.Client] = None,
    transport: Optional[httpx.BaseTransport] = None,
    max_redirects: int = 10,
    dns_resolver: Optional[Callable[[str, int], List[str]]] = None,
    resolve_dns: Optional[bool] = None,
) -> httpx.Response:
    """Perform a synchronous httpx GET with SSRF validation on target URL and all redirect hops."""
    eff_resolve = (
        resolve_dns
        if resolve_dns is not None
        else ((client is None and transport is None) or (dns_resolver is not None))
    )
    current_url = url

    def _run_with(c: httpx.Client) -> httpx.Response:
        nonlocal current_url
        for _ in range(max_redirects + 1):
            validate_url_for_fetch(
                current_url, dns_resolver=dns_resolver, resolve_dns=eff_resolve
            )
            resp = c.get(current_url, timeout=timeout, follow_redirects=False)
            if resp.status_code in _REDIRECT_STATUS_CODES:
                location = resp.headers.get("location")
                if location:
                    current_url = urljoin(current_url, location.strip())
                    continue
            return resp
        raise SSRFBlockedError(f"Exceeded maximum redirect hops ({max_redirects}) safely")

    if client is not None:
        return _run_with(client)

    with httpx.Client(
        headers=headers,
        timeout=timeout,
        follow_redirects=False,
        transport=transport,
    ) as local_client:
        return _run_with(local_client)


async def safe_httpx_async_get(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 10.0,
    client: Optional[httpx.AsyncClient] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    max_redirects: int = 10,
    dns_resolver: Optional[Callable[[str, int], List[str]]] = None,
    resolve_dns: Optional[bool] = None,
) -> httpx.Response:
    """Perform an async httpx GET with SSRF validation on target URL and all redirect hops."""
    eff_resolve = (
        resolve_dns
        if resolve_dns is not None
        else ((client is None and transport is None) or (dns_resolver is not None))
    )
    current_url = url

    async def _run_with(c: httpx.AsyncClient) -> httpx.Response:
        nonlocal current_url
        for _ in range(max_redirects + 1):
            validate_url_for_fetch(
                current_url, dns_resolver=dns_resolver, resolve_dns=eff_resolve
            )
            resp = await c.get(current_url, timeout=timeout, follow_redirects=False)
            if resp.status_code in _REDIRECT_STATUS_CODES:
                location = resp.headers.get("location")
                if location:
                    current_url = urljoin(current_url, location.strip())
                    continue
            return resp
        raise SSRFBlockedError(f"Exceeded maximum redirect hops ({max_redirects}) safely")

    if client is not None:
        return await _run_with(client)

    async with httpx.AsyncClient(
        headers=headers,
        timeout=timeout,
        follow_redirects=False,
        transport=transport,
    ) as local_client:
        return await _run_with(local_client)


async def install_playwright_ssrf_guard(page: Any) -> None:
    """
    Attach a Playwright route handler blocking outbound http(s) requests targeting private,
    loopback, link-local, or internal hosts/IPs (including redirects and subresources).
    """
    import inspect

    route_fn = getattr(page, "route", None)
    if not callable(route_fn) or not inspect.iscoroutinefunction(route_fn):
        return

    async def _route_handler(route: Any) -> None:
        req = getattr(route, "request", None)
        req_url = getattr(req, "url", "") if req is not None else ""
        parsed = urlparse(req_url)
        scheme = (parsed.scheme or "").lower()
        # Allow harmless in-page data/blob/about URLs; validate all network requests
        if scheme in ("data", "blob", "about", "javascript"):
            await route.continue_()
            return
        try:
            validate_url_for_fetch(req_url)
        except SSRFBlockedError:
            await route.abort("blockedbyclient")
            return
        await route.continue_()

    await route_fn("**/*", _route_handler)
