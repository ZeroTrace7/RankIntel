"""
RankIntel Security Package — Centralized URL safety and SSRF protection utilities.
"""
from rankintel.security.ssrf import (
    DnsUnavailableError,
    SSRFBlockedError,
    default_dns_resolver,
    is_forbidden_ip,
    safe_httpx_async_get,
    safe_httpx_get,
    safe_requests_get,
    validate_safe_host,
    validate_safe_http_url,
    validate_url_for_fetch,
    install_playwright_ssrf_guard,
)

__all__ = [
    "SSRFBlockedError",
    "DnsUnavailableError",
    "default_dns_resolver",
    "is_forbidden_ip",
    "validate_safe_http_url",
    "validate_url_for_fetch",
    "validate_safe_host",
    "safe_requests_get",
    "safe_httpx_get",
    "safe_httpx_async_get",
    "install_playwright_ssrf_guard",
]
