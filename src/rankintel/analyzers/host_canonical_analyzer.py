"""
Host Canonical & Mirror Integrity Analyzer (Milestone 3).
Validates cross-host canonical convergence (http/https x apex/www),
hop-by-hop redirect chains (bounded max 6 hops with SSRF protections),
explicit staging mirror indexability & content duplication,
and offline Google Search Console property-host scope consistency.
"""
from __future__ import annotations

import hashlib
import ipaddress
import logging
import re
import socket
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup, Comment

from rankintel.analyzers.indexability_engine import IndexabilityEngine
from rankintel.crawler.normalizer import UrlNormalizer
from rankintel.models.schema import (
    ContentComparisonEvidence,
    GscPropertyScopeResult,
    HostCanonicalFinding,
    HostCanonicalMatrixEvidence,
    HostCanonicalStatus,
    HostVariantChainResult,
    HostVariantHop,
    SiteCrawlResult,
    StagingMirrorClassification,
    StagingMirrorResult,
)

logger = logging.getLogger(__name__)

_REDIRECT_STATUS_CODES: Set[int] = {301, 302, 303, 307, 308}

_MULTI_TENANT_PLATFORM_SUFFIXES = (
    ".vercel.app",
    ".netlify.app",
    ".github.io",
    ".pages.dev",
    ".herokuapp.com",
    ".appspot.com",
    ".web.app",
    ".firebaseapp.com",
)

_SECOND_LEVEL_TLDS = {
    "co.uk", "org.uk", "ac.uk", "gov.uk",
    "co.in", "org.in", "net.in", "ac.in", "gov.in", "gen.in", "ind.in",
    "com.au", "net.au", "org.au", "edu.au",
    "co.jp", "ne.jp", "or.jp",
    "co.nz", "co.za", "com.br", "com.sg", "com.my",
}

_BLOCKED_HOSTNAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}


class SSRFBlockedError(Exception):
    """Raised when a URL or redirect destination violates SSRF safety rules."""


class DnsUnavailableError(OSError):
    """Raised when hostname DNS resolution fails."""


def _registrable_domain(hostname: str) -> str:
    """Extract conservative registrable domain (eTLD+1 approximation)."""
    host = (hostname or "").strip().lower().rstrip(".")
    parts = [p for p in host.split(".") if p]
    if len(parts) <= 2:
        return host
    last_two = ".".join(parts[-2:])
    if last_two in _SECOND_LEVEL_TLDS and len(parts) >= 3:
        return ".".join(parts[-3:])
    return last_two


def _is_forbidden_ip(ip_str: str) -> bool:
    """Return True if IP address is loopback, private, link-local, multicast, reserved, or unspecified."""
    try:
        # Strip IPv6 zone ID if present
        clean_ip = ip_str.split("%", 1)[0]
        ip_obj = ipaddress.ip_address(clean_ip)
    except ValueError:
        return True
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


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


def validate_safe_http_url(
    raw_url: str,
    dns_resolver: Optional[Callable[[str, int], List[str]]] = None,
) -> Tuple[str, str, str]:
    """
    Validate that raw_url is a safe public HTTP(S) URL:
    - Rejects non-HTTP(S) schemes
    - Rejects credentials embedded in authority (user:pass@)
    - Rejects localhost / internal hostnames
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
    if not hostname:
        raise SSRFBlockedError("Missing hostname in URL")

    if (
        hostname in _BLOCKED_HOSTNAMES
        or hostname.endswith(".local")
        or hostname.endswith(".localhost")
        or hostname.endswith(".internal")
        or hostname.endswith(".localdomain")
    ):
        raise SSRFBlockedError(f"Blocked internal/local hostname '{hostname}'")

    port = parsed.port or (443 if scheme == "https" else 80)
    if port not in (80, 443):
        raise SSRFBlockedError(f"Non-standard HTTP port {port} blocked for safety")

    # Literal IP check
    is_ip_literal = False
    try:
        ipaddress.ip_address(hostname)
        is_ip_literal = True
    except ValueError:
        is_ip_literal = False
    if is_ip_literal:
        if _is_forbidden_ip(hostname):
            raise SSRFBlockedError(f"Blocked non-public IP literal '{hostname}'")
        return scheme, hostname, stripped

    # DNS resolution check
    resolver = dns_resolver or default_dns_resolver
    resolved_ips = resolver(hostname, port)
    for ip in resolved_ips:
        if _is_forbidden_ip(ip):
            raise SSRFBlockedError(f"Hostname '{hostname}' resolved to blocked non-public IP '{ip}'")

    return scheme, hostname, stripped


def _extract_visible_text_and_hashes(raw_html: str) -> Tuple[Optional[str], Optional[str], str, str, int, Optional[str], Optional[str]]:
    """
    Extract normalized title, H1, visible main text, raw body hash, normalized text hash,
    and SimHash while stripping volatile script/style/comment tokens.
    """
    if not raw_html:
        return None, None, "", "", 0, None, None

    raw_body_sha256 = hashlib.sha256(raw_html.encode("utf-8", errors="replace")).hexdigest()
    soup = BeautifulSoup(raw_html, "html.parser")

    title_tag = soup.find("title")
    title = re.sub(r"\s+", " ", title_tag.get_text()).strip() if title_tag else None
    if title == "":
        title = None

    h1_tag = soup.find("h1")
    h1 = re.sub(r"\s+", " ", h1_tag.get_text()).strip() if h1_tag else None
    if h1 == "":
        h1 = None

    # Remove volatile tags and HTML comments before extracting visible text
    for comment in soup.find_all(string=lambda text: isinstance(text, Comment)):
        comment.extract()
    for tag in soup(["script", "style", "noscript", "template", "svg"]):
        tag.extract()

    from rankintel.engines.content_engine import ContentEngine

    main_text, _, _ = ContentEngine.extract_main_content(soup)
    if not main_text.strip():
        body = soup.find("body") or soup
        main_text = re.sub(r"\s+", " ", body.get_text(separator=" ")).strip()

    words = [w for w in main_text.split() if w]
    norm_text_sha256 = ContentEngine.compute_exact_hash(main_text) if words else None
    simhash = ContentEngine.compute_simhash(main_text) if words else None
    return title, h1, main_text, raw_body_sha256, len(words), norm_text_sha256, simhash


class HostCanonicalAndMirrorAnalyzer:
    """
    Cross-host canonical, redirect-chain, staging-mirror, and GSC property-scope validator.
    Read-only checker using GET/HEAD only, bounded hops (max 6), bounded reads, and strict SSRF protections.
    """

    MAX_HOPS: int = 6
    DEFAULT_TIMEOUT_SEC: float = 10.0
    DEFAULT_MAX_BODY_BYTES: int = 512 * 1024  # 512 KB

    def __init__(
        self,
        timeout_sec: float = DEFAULT_TIMEOUT_SEC,
        max_hops: int = MAX_HOPS,
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
        dns_resolver: Optional[Callable[[str, int], List[str]]] = None,
        http_client: Optional[httpx.Client] = None,
    ):
        self.timeout_sec = max(1.0, min(timeout_sec, 30.0))
        self.max_hops = max(1, min(max_hops, self.MAX_HOPS))
        self.max_body_bytes = max(4096, max_body_bytes)
        self.dns_resolver = dns_resolver
        self._external_client = http_client

    @staticmethod
    def build_host_variants(target_url: str) -> List[Tuple[str, str]]:
        """
        Build the 4 standard host/protocol variants for a canonical-domain candidate:
        (http://apex/, https://apex/, http://www/, https://www/).
        For multi-tenant platform subdomains (e.g., *.vercel.app), does not invent bogus www subdomains.
        """
        url = target_url.strip()
        if not url.startswith("http://") and not url.startswith("https://"):
            url = "https://" + url
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        if not host:
            return []

        if host.startswith("www."):
            www_host = host
            apex_host = host[4:]
            return [
                ("http_apex", f"http://{apex_host}/"),
                ("https_apex", f"https://{apex_host}/"),
                ("http_www", f"http://{www_host}/"),
                ("https_www", f"https://{www_host}/"),
            ]

        if any(host.endswith(suffix) for suffix in _MULTI_TENANT_PLATFORM_SUFFIXES):
            return [
                ("http_host", f"http://{host}/"),
                ("https_host", f"https://{host}/"),
            ]

        apex_host = host
        www_host = f"www.{host}"
        return [
            ("http_apex", f"http://{apex_host}/"),
            ("https_apex", f"https://{apex_host}/"),
            ("http_www", f"http://{www_host}/"),
            ("https_www", f"https://{www_host}/"),
        ]

    @staticmethod
    def evaluate_gsc_property_scope(
        gsc_property: Optional[str],
        observed_canonical_url: Optional[str],
    ) -> Optional[GscPropertyScopeResult]:
        """
        Deterministic, offline GSC property-scope comparison.
        Supports URL-prefix properties and sc-domain: Domain properties.
        Does NOT initiate OAuth, refresh tokens, or call any Google API.
        """
        if not gsc_property or not gsc_property.strip():
            return None

        prop = gsc_property.strip()
        canon_url = observed_canonical_url.strip() if observed_canonical_url else None
        canon_parsed = urlparse(canon_url) if canon_url else None
        canon_scheme = (canon_parsed.scheme or "").lower() if canon_parsed else None
        canon_host = (canon_parsed.hostname or "").lower().rstrip(".") if canon_parsed else None
        canon_path = (canon_parsed.path or "/") if canon_parsed else None

        # 1. Domain property: sc-domain:example.com
        if prop.lower().startswith("sc-domain:"):
            domain_val = prop.split(":", 1)[1].strip().lower().rstrip("/")
            if not domain_val or "." not in domain_val:
                return GscPropertyScopeResult(
                    configured_property=prop,
                    property_type="INVALID",
                    observed_canonical_url=canon_url,
                    observed_canonical_host=canon_host,
                    scope_status="INVALID_PROPERTY",
                    gsc_host_mismatch=True,
                    mismatch_reasons=[f"Malformed sc-domain property '{prop}'."],
                )
            if not canon_host:
                return GscPropertyScopeResult(
                    configured_property=prop,
                    property_type="DOMAIN_PROPERTY",
                    property_host=domain_val,
                    scope_status="INSUFFICIENT_EVIDENCE",
                    gsc_host_mismatch=False,
                    mismatch_reasons=["Observed canonical host unavailable for GSC domain property comparison."],
                )

            covered = (canon_host == domain_val) or canon_host.endswith("." + domain_val)
            return GscPropertyScopeResult(
                configured_property=prop,
                property_type="DOMAIN_PROPERTY",
                property_host=domain_val,
                observed_canonical_url=canon_url,
                observed_canonical_host=canon_host,
                scope_status="MATCH" if covered else "PROPERTY_HOST_MISMATCH",
                gsc_host_mismatch=not covered,
                mismatch_reasons=(
                    []
                    if covered
                    else [f"Observed canonical host '{canon_host}' falls outside sc-domain:{domain_val}."]
                ),
            )

        # 2. URL-prefix property: http(s)://...
        p_prop = urlparse(prop)
        prop_scheme = (p_prop.scheme or "").lower()
        prop_host = (p_prop.hostname or "").lower().rstrip(".")
        prop_path = p_prop.path or "/"

        if prop_scheme not in ("http", "https") or not prop_host:
            return GscPropertyScopeResult(
                configured_property=prop,
                property_type="INVALID",
                observed_canonical_url=canon_url,
                observed_canonical_host=canon_host,
                scope_status="INVALID_PROPERTY",
                gsc_host_mismatch=True,
                mismatch_reasons=[f"Unrecognized GSC property format '{prop}'."],
            )

        if not canon_url or not canon_host:
            return GscPropertyScopeResult(
                configured_property=prop,
                property_type="URL_PREFIX",
                property_scheme=prop_scheme,
                property_host=prop_host,
                property_path=prop_path,
                scope_status="INSUFFICIENT_EVIDENCE",
                gsc_host_mismatch=False,
                mismatch_reasons=["Observed canonical URL unavailable for GSC URL-prefix comparison."],
            )

        reasons: List[str] = []
        if prop_scheme != canon_scheme:
            reasons.append(f"Scheme mismatch: GSC property uses '{prop_scheme}://' while canonical uses '{canon_scheme}://'.")
        if prop_host != canon_host:
            reasons.append(f"Host mismatch: GSC URL-prefix property uses '{prop_host}' while observed canonical host is '{canon_host}'.")

        norm_prop_path = prop_path if prop_path.endswith("/") else prop_path + "/"
        norm_canon_path = canon_path if canon_path.endswith("/") else canon_path + "/"
        if prop_path != "/" and not norm_canon_path.startswith(norm_prop_path):
            reasons.append(f"Path prefix mismatch: GSC property '{prop_path}' does not cover canonical path '{canon_path}'.")

        mismatch = bool(reasons)
        return GscPropertyScopeResult(
            configured_property=prop,
            property_type="URL_PREFIX",
            property_scheme=prop_scheme,
            property_host=prop_host,
            property_path=prop_path,
            observed_canonical_url=canon_url,
            observed_canonical_host=canon_host,
            scope_status="PROPERTY_HOST_MISMATCH" if mismatch else "MATCH",
            gsc_host_mismatch=mismatch,
            mismatch_reasons=reasons,
        )

    def analyze(
        self,
        target_url: str,
        staging_mirrors: Optional[List[str]] = None,
        gsc_property: Optional[str] = None,
        site_crawl: Optional[SiteCrawlResult] = None,
        prefetched_responses: Optional[Dict[str, Dict[str, Any]]] = None,
        check_variants: bool = True,
    ) -> HostCanonicalMatrixEvidence:
        """
        Execute bounded host-variant, redirect-chain, staging-mirror, and GSC property-scope analysis.
        """
        if not target_url.startswith("http://") and not target_url.startswith("https://"):
            target_url = "https://" + target_url

        parsed_target = urlparse(target_url)
        target_host = (parsed_target.hostname or "").lower().rstrip(".")
        target_reg_domain = _registrable_domain(target_host)

        clean_staging: List[str] = []
        approved_staging_hosts: Set[str] = set()
        for sm in staging_mirrors or []:
            s_clean = sm.strip()
            if not s_clean:
                continue
            if not s_clean.startswith("http://") and not s_clean.startswith("https://"):
                s_clean = "https://" + s_clean
            if s_clean not in clean_staging:
                clean_staging.append(s_clean)
            s_host = (urlparse(s_clean).hostname or "").lower().rstrip(".")
            if s_host:
                approved_staging_hosts.add(s_host)

        http_counter = {"count": 0}
        # Map of url -> cached HTTP hop outcome or parsed response to avoid duplicate requests
        prefetched = prefetched_responses or {}
        findings: List[HostCanonicalFinding] = []
        limitations: List[str] = []
        variant_chains: List[HostVariantChainResult] = []
        parsed_pages_by_url: Dict[str, Dict[str, Any]] = {}

        client_cm = None
        if self._external_client is None:
            client_cm = httpx.Client(
                follow_redirects=False,
                timeout=self.timeout_sec,
                headers={"User-Agent": "RankIntel/2.0 (HostCanonicalAnalyzer)"},
            )
            client = client_cm
        else:
            client = self._external_client

        try:
            # 1. Inspect the 4 scheme/host variants (or just target_url if check_variants=False)
            variants = self.build_host_variants(target_url) if check_variants else [("target", target_url)]
            for label, v_url in variants:
                v_chain, v_page = self._trace_url(
                    client=client,
                    initial_url=v_url,
                    variant_label=label,
                    allowed_reg_domains={target_reg_domain},
                    allowed_exact_hosts=approved_staging_hosts,
                    http_counter=http_counter,
                    prefetched=prefetched,
                )
                variant_chains.append(v_chain)
                if v_page:
                    parsed_pages_by_url[v_url] = v_page
                    if v_chain.final_url:
                        parsed_pages_by_url[v_chain.final_url] = v_page

            # 2. Identify observed preferred canonical host/URL
            canonical_url, canonical_host, prod_page = self._determine_observed_canonical(
                target_url=target_url,
                variant_chains=variant_chains,
                parsed_pages_by_url=parsed_pages_by_url,
            )

            # Check if declared canonical points to a redirect or error (using already-fetched or bounded single check)
            if canonical_url:
                self._check_canonical_target_health(
                    client=client,
                    canonical_url=canonical_url,
                    variant_chains=variant_chains,
                    allowed_reg_domains={target_reg_domain},
                    allowed_exact_hosts=approved_staging_hosts,
                    http_counter=http_counter,
                    prefetched=prefetched,
                    findings=findings,
                )

            # 3. Extract sitemap canonical references from existing SiteCrawlResult (zero extra HTTP)
            sitemap_refs: List[str] = []
            if site_crawl and site_crawl.sitemap_reconciliation:
                sr = site_crawl.sitemap_reconciliation
                sample_urls = list(sr.uncrawled_sitemap_urls[:20]) + [
                    r.url for r in site_crawl.crawl_records if r.discovery_source == "sitemap"
                ][:20]
                seen_sm_hosts: Set[str] = set()
                for s_u in sample_urls:
                    s_h = (urlparse(s_u).hostname or "").lower()
                    s_sch = (urlparse(s_u).scheme or "").lower()
                    key = f"{s_sch}://{s_h}"
                    if s_h and key not in seen_sm_hosts:
                        seen_sm_hosts.add(key)
                        sitemap_refs.append(key)
                        for vc in variant_chains:
                            if vc.final_host == s_h and key not in vc.sitemap_canonical_references:
                                vc.sitemap_canonical_references.append(key)

            # 4. Evaluate cross-host canonical & redirect consistency
            canonical_conflicts, redirect_loops, hop_counts, alternate_results = self._analyze_variant_matrix(
                variant_chains=variant_chains,
                observed_canonical_url=canonical_url,
                observed_canonical_host=canonical_host,
                sitemap_refs=sitemap_refs,
                findings=findings,
            )

            # 5. Evaluate explicit staging mirrors
            staging_results: List[StagingMirrorResult] = []
            content_comparisons: List[ContentComparisonEvidence] = []
            indexable_mirrors: List[str] = []
            robots_evidence: Dict[str, Dict[str, Any]] = {}

            for vc in variant_chains:
                robots_evidence[vc.initial_url] = {
                    "meta_robots": vc.meta_robots_directives,
                    "x_robots_tag": vc.x_robots_tag_directives,
                    "effective_noindex": vc.effective_noindex,
                    "indexability_status": vc.indexability_status,
                }

            for sm_url in clean_staging:
                sm_res = self._inspect_staging_mirror(
                    client=client,
                    mirror_url=sm_url,
                    prod_url=canonical_url or target_url,
                    prod_host=canonical_host or target_host,
                    prod_page=prod_page,
                    allowed_reg_domains={target_reg_domain, _registrable_domain(urlparse(sm_url).hostname or "")},
                    allowed_exact_hosts=approved_staging_hosts,
                    http_counter=http_counter,
                    prefetched=prefetched,
                    findings=findings,
                )
                staging_results.append(sm_res)
                if sm_res.content_comparison:
                    content_comparisons.append(sm_res.content_comparison)
                if sm_res.classification == StagingMirrorClassification.SAME_CONTENT_SELF_CANONICAL_INDEXABLE:
                    indexable_mirrors.append(sm_res.mirror_host)
                robots_evidence[sm_url] = {
                    "robots_txt_fetched": sm_res.robots_txt_fetched,
                    "robots_txt_disallows_crawl": sm_res.robots_txt_disallows_crawl,
                    "meta_robots": sm_res.meta_robots_directives,
                    "x_robots_tag": sm_res.x_robots_tag_directives,
                    "effective_noindex": sm_res.effective_noindex,
                    "noindex_inspection_note": sm_res.noindex_inspection_note,
                }

            # 6. Offline GSC property-scope validation
            gsc_scope = self.evaluate_gsc_property_scope(gsc_property, canonical_url or target_url)
            gsc_mismatch = bool(gsc_scope and gsc_scope.gsc_host_mismatch)
            if gsc_scope and gsc_scope.gsc_host_mismatch:
                findings.append(
                    HostCanonicalFinding(
                        finding_id="FINDING-GSC-PROPERTY-HOST-MISMATCH",
                        code="PROPERTY_HOST_MISMATCH",
                        severity="HIGH",
                        title="Google Search Console property scope mismatches observed canonical host",
                        description="; ".join(gsc_scope.mismatch_reasons),
                        source_url=gsc_scope.configured_property,
                        affected_host=canonical_host or target_host,
                        observed_status=gsc_scope.scope_status,
                        comparison_basis=f"configured={gsc_scope.configured_property} vs canonical={canonical_url}",
                        evidence={
                            "property_type": gsc_scope.property_type,
                            "configured_property": gsc_scope.configured_property,
                            "observed_canonical_url": canonical_url,
                        },
                    )
                )
            elif gsc_scope and gsc_scope.scope_status == "MATCH":
                findings.append(
                    HostCanonicalFinding(
                        finding_id="FINDING-GSC-PROPERTY-SCOPE-MATCH",
                        code="GSC_PROPERTY_SCOPE_MATCH",
                        severity="INFO",
                        title="Google Search Console property scope covers observed canonical",
                        description=f"Configured property '{gsc_scope.configured_property}' ({gsc_scope.property_type}) covers '{canonical_url}'.",
                        source_url=gsc_scope.configured_property,
                        affected_host=canonical_host or target_host,
                        observed_status="MATCH",
                        comparison_basis=f"configured={gsc_scope.configured_property} vs canonical={canonical_url}",
                    )
                )

            # 7. Overall Matrix Status
            overall_status = self._determine_overall_status(variant_chains, staging_results, gsc_scope)
            limitations.append(
                "Observations reflect observed HTTP/HTML technical signals only; RankIntel does not claim to know Google's internally selected canonical."
            )
            if gsc_scope:
                limitations.append(gsc_scope.ownership_verification_note)

            return HostCanonicalMatrixEvidence(
                status=overall_status,
                target_url=target_url,
                canonical_host=canonical_host,
                canonical_url=canonical_url,
                http_requests_made=http_counter["count"],
                variant_chains=variant_chains,
                redirect_hop_counts=hop_counts,
                redirect_loops=redirect_loops,
                alternate_host_results=alternate_results,
                staging_mirror_results=staging_results,
                indexable_mirror_hosts=indexable_mirrors,
                content_comparison=content_comparisons,
                robots_directive_evidence=robots_evidence,
                canonical_conflicts=canonical_conflicts,
                sitemap_canonical_references=sitemap_refs,
                gsc_property_scope=gsc_scope,
                gsc_host_mismatch=gsc_mismatch,
                findings=findings,
                limitations=limitations,
            )
        finally:
            if client_cm is not None:
                try:
                    client_cm.close()
                except Exception:
                    pass

    def _trace_url(
        self,
        client: httpx.Client,
        initial_url: str,
        variant_label: str,
        allowed_reg_domains: Set[str],
        allowed_exact_hosts: Set[str],
        http_counter: Dict[str, int],
        prefetched: Dict[str, Dict[str, Any]],
    ) -> Tuple[HostVariantChainResult, Optional[Dict[str, Any]]]:
        """Follow redirects one hop at a time (max 6 hops) with SSRF and host-boundary checks."""
        p_init = urlparse(initial_url)
        init_scheme = (p_init.scheme or "").lower()
        init_host = (p_init.hostname or "").lower().rstrip(".")

        hops: List[HostVariantHop] = []
        visited: Set[str] = {UrlNormalizer.get_url_identity(initial_url)}
        current_url = initial_url
        protocol_transitions: List[str] = []
        host_transitions: List[str] = []
        has_loop = False
        redirect_status = "RESOLVED"
        error_msg: Optional[str] = None
        final_status: Optional[int] = None
        waf_blocked = False
        waf_provider: Optional[str] = None
        terminal_page: Optional[Dict[str, Any]] = None

        for hop_idx in range(1, self.max_hops + 2):
            # Validate current URL safety before making request
            try:
                curr_scheme, curr_host, clean_curr = validate_safe_http_url(
                    current_url, dns_resolver=self.dns_resolver
                )
            except SSRFBlockedError as exc:
                redirect_status = "SSRF_BLOCKED"
                error_msg = str(exc)
                break
            except DnsUnavailableError as exc:
                redirect_status = "UNAVAILABLE"
                error_msg = str(exc)
                break

            # Check prefetched response (for initial 200 OK page reuse without duplicate download)
            pre = prefetched.get(clean_curr) or prefetched.get(UrlNormalizer.get_url_identity(clean_curr))
            if pre and pre.get("status_code") and int(pre["status_code"]) == 200 and pre.get("raw_html") is not None:
                status_code = int(pre["status_code"])
                headers = dict(pre.get("headers") or {})
                raw_html = str(pre.get("raw_html") or "")
                latency_ms = 0.0
            else:
                req_res = self._bounded_get(client, clean_curr, http_counter)
                if req_res.get("error_kind"):
                    redirect_status = req_res["error_kind"]
                    error_msg = req_res.get("error_message")
                    break
                status_code = int(req_res["status_code"])
                headers = req_res["headers"]
                raw_html = req_res["raw_html"]
                latency_ms = req_res["latency_ms"]

            final_status = status_code

            if status_code in _REDIRECT_STATUS_CODES:
                raw_loc = self._extract_location(headers)
                if not raw_loc:
                    redirect_status = "MISSING_LOCATION"
                    error_msg = f"HTTP {status_code} redirect missing Location header"
                    hops.append(
                        HostVariantHop(
                            hop_index=hop_idx,
                            url=clean_curr,
                            status_code=status_code,
                            location_raw=None,
                            location_resolved=None,
                            latency_ms=latency_ms,
                        )
                    )
                    break

                resolved_loc = urljoin(clean_curr, raw_loc)
                p_next = urlparse(resolved_loc)
                next_scheme = (p_next.scheme or "").lower()
                next_host = (p_next.hostname or "").lower().rstrip(".")

                if next_scheme not in ("http", "https") or not next_host:
                    redirect_status = "INVALID_LOCATION"
                    error_msg = f"Invalid redirect Location '{raw_loc}'"
                    hops.append(
                        HostVariantHop(
                            hop_index=hop_idx,
                            url=clean_curr,
                            status_code=status_code,
                            location_raw=raw_loc,
                            location_resolved=resolved_loc,
                            latency_ms=latency_ms,
                        )
                    )
                    break

                # Revalidate redirect target with full SSRF protections
                try:
                    validate_safe_http_url(resolved_loc, dns_resolver=self.dns_resolver)
                except SSRFBlockedError as exc:
                    redirect_status = "SSRF_BLOCKED"
                    error_msg = f"Redirect destination blocked by SSRF policy: {exc}"
                    hops.append(
                        HostVariantHop(
                            hop_index=hop_idx,
                            url=clean_curr,
                            status_code=status_code,
                            location_raw=raw_loc,
                            location_resolved=resolved_loc,
                            latency_ms=latency_ms,
                        )
                    )
                    break
                except DnsUnavailableError as exc:
                    redirect_status = "UNAVAILABLE"
                    error_msg = str(exc)
                    hops.append(
                        HostVariantHop(
                            hop_index=hop_idx,
                            url=clean_curr,
                            status_code=status_code,
                            location_raw=raw_loc,
                            location_resolved=resolved_loc,
                            latency_ms=latency_ms,
                        )
                    )
                    break

                prot_trans = f"{curr_scheme}->{next_scheme}" if curr_scheme != next_scheme else None
                host_trans = f"{curr_host}->{next_host}" if curr_host != next_host else None
                if prot_trans:
                    protocol_transitions.append(prot_trans)
                if host_trans:
                    host_transitions.append(host_trans)

                hops.append(
                    HostVariantHop(
                        hop_index=hop_idx,
                        url=clean_curr,
                        status_code=status_code,
                        location_raw=raw_loc,
                        location_resolved=resolved_loc,
                        protocol_transition=prot_trans,
                        host_transition=host_trans,
                        latency_ms=latency_ms,
                    )
                )

                # Host boundary check: disallow unexpected external redirects outside registrable domain or approved hosts
                next_reg = _registrable_domain(next_host)
                if next_reg not in allowed_reg_domains and next_host not in allowed_exact_hosts:
                    redirect_status = "UNEXPECTED_EXTERNAL_REDIRECT"
                    error_msg = f"Unexpected external redirect target '{next_host}' outside approved host scope"
                    current_url = resolved_loc
                    break

                next_ident = UrlNormalizer.get_url_identity(resolved_loc)
                if next_ident in visited:
                    has_loop = True
                    redirect_status = "LOOP"
                    error_msg = f"Redirect loop detected returning to '{resolved_loc}'"
                    current_url = resolved_loc
                    break

                if hop_idx >= self.max_hops:
                    redirect_status = "EXCEEDED_MAX_HOPS"
                    error_msg = f"Redirect chain exceeded maximum of {self.max_hops} hops"
                    current_url = resolved_loc
                    break

                visited.add(next_ident)
                current_url = resolved_loc
                continue

            # Terminal non-3xx response
            from rankintel.engines.retrieval_readiness_engine import RetrievalReadinessEngine

            waf = RetrievalReadinessEngine.detect_waf_and_challenges(
                status_code=status_code,
                response_headers=headers,
                raw_html=raw_html,
            )
            if waf.is_blocked:
                waf_blocked = True
                waf_provider = waf.waf_provider
                redirect_status = "WAF_BLOCKED"
                error_msg = f"WAF/Challenge block (HTTP {status_code}, provider={waf.waf_provider or 'unknown'})"
                break

            if status_code >= 400:
                redirect_status = "HTTP_ERROR"
                error_msg = f"Terminal response returned HTTP {status_code}"
                # Still inspect headers/HTML for directives if present
                terminal_page = self._parse_terminal_page(clean_curr, status_code, headers, raw_html)
                break

            redirect_status = "MULTI_HOP" if len(hops) > 1 else "RESOLVED"
            terminal_page = self._parse_terminal_page(clean_curr, status_code, headers, raw_html)
            break

        p_fin = urlparse(current_url)
        fin_scheme = (p_fin.scheme or "").lower() if current_url else None
        fin_host = (p_fin.hostname or "").lower().rstrip(".") if current_url else None

        chain = HostVariantChainResult(
            variant_label=variant_label,
            initial_url=initial_url,
            initial_scheme=init_scheme,
            initial_host=init_host,
            hops=hops,
            total_hops=len(hops),
            final_url=current_url if (terminal_page or hops or final_status is not None) else None,
            final_scheme=fin_scheme,
            final_host=fin_host,
            final_status_code=final_status,
            protocol_transitions=protocol_transitions,
            host_transitions=host_transitions,
            has_loop=has_loop,
            redirect_status=redirect_status,
            waf_blocked=waf_blocked,
            waf_provider=waf_provider,
            error_message=error_msg,
        )

        if terminal_page:
            chain.canonical_url = terminal_page.get("canonical_url")
            chain.canonical_host = terminal_page.get("canonical_host")
            chain.canonical_signal = terminal_page.get("canonical_signal")
            chain.meta_robots_directives = terminal_page.get("meta_robots", [])
            chain.x_robots_tag_directives = terminal_page.get("x_robots_tag", [])
            chain.effective_noindex = terminal_page.get("effective_noindex")
            chain.indexability_status = terminal_page.get("indexability_status")
            chain.title = terminal_page.get("title")
            chain.h1 = terminal_page.get("h1")
            chain.etag = terminal_page.get("etag")
            chain.content_length = terminal_page.get("content_length")
            chain.raw_body_sha256 = terminal_page.get("raw_body_sha256")
            chain.normalized_text_sha256 = terminal_page.get("normalized_text_sha256")
            chain.simhash = terminal_page.get("simhash")
            chain.word_count = terminal_page.get("word_count", 0)

        return chain, terminal_page

    def _bounded_get(
        self,
        client: httpx.Client,
        url: str,
        http_counter: Dict[str, int],
    ) -> Dict[str, Any]:
        """Execute a single read-only GET request with bounded timeout and body size."""
        http_counter["count"] += 1
        t0 = time.perf_counter()
        try:
            with client.stream("GET", url) as resp:
                status_code = resp.status_code
                headers = {k.lower(): v for k, v in resp.headers.items()}
                raw_html = ""
                if status_code not in _REDIRECT_STATUS_CODES:
                    ctype = headers.get("content-type", "").lower()
                    if not ctype or "html" in ctype or "text" in ctype or "xml" in ctype:
                        chunks: List[bytes] = []
                        total = 0
                        for chunk in resp.iter_bytes():
                            if not chunk:
                                continue
                            remaining = self.max_body_bytes - total
                            if remaining <= 0:
                                break
                            chunks.append(chunk[:remaining])
                            total += min(len(chunk), remaining)
                            if total >= self.max_body_bytes:
                                break
                        raw_bytes = b"".join(chunks)
                        encoding = resp.encoding or "utf-8"
                        raw_html = raw_bytes.decode(encoding, errors="replace")
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                return {
                    "status_code": status_code,
                    "headers": headers,
                    "raw_html": raw_html,
                    "latency_ms": latency_ms,
                }
        except httpx.TimeoutException as exc:
            return {"error_kind": "TIMEOUT", "error_message": f"HTTP timeout fetching {url}: {exc}"}
        except httpx.ConnectError as exc:
            msg = str(exc)
            low = msg.lower()
            if "ssl" in low or "tls" in low or "certificate" in low:
                return {"error_kind": "TLS_ERROR", "error_message": f"TLS failure fetching {url}: {msg}"}
            return {"error_kind": "UNAVAILABLE", "error_message": f"Connection failed for {url}: {msg}"}
        except Exception as exc:
            msg = str(exc)
            low = msg.lower()
            if "ssl" in low or "tls" in low or "certificate" in low:
                return {"error_kind": "TLS_ERROR", "error_message": f"TLS failure fetching {url}: {msg}"}
            if "timeout" in low:
                return {"error_kind": "TIMEOUT", "error_message": f"Request timeout for {url}: {msg}"}
            return {"error_kind": "ERROR", "error_message": f"Request error for {url}: {msg}"}

    @staticmethod
    def _extract_location(headers: Dict[str, str]) -> Optional[str]:
        for k, v in (headers or {}).items():
            if str(k).strip().lower() == "location" and v:
                return str(v).strip()
        return None

    @staticmethod
    def _parse_terminal_page(
        page_url: str,
        status_code: int,
        headers: Dict[str, str],
        raw_html: str,
    ) -> Dict[str, Any]:
        """Parse canonical, meta robots, X-Robots-Tag, title, H1, and normalized fingerprints."""
        canon_url = IndexabilityEngine.parse_canonical_tag(raw_html, page_url)
        canon_host = (urlparse(canon_url).hostname or "").lower().rstrip(".") if canon_url else None
        canon_signal, _ = IndexabilityEngine.evaluate_canonicalization(page_url, canon_url)

        meta_robots = IndexabilityEngine.parse_meta_robots(raw_html)
        x_robots = IndexabilityEngine.parse_x_robots_tag(headers)
        idx_status, _ = IndexabilityEngine.evaluate_indexability(
            http_status=status_code,
            meta_directives=meta_robots,
            x_robots_directives=x_robots,
            has_content=bool(raw_html.strip()),
        )
        effective_noindex = (idx_status.value == "NOINDEX")

        title, h1, main_text, raw_sha, word_count, norm_sha, simhash = _extract_visible_text_and_hashes(raw_html)

        etag = headers.get("etag")
        clen_raw = headers.get("content-length")
        clen = int(clen_raw) if (clen_raw and str(clen_raw).isdigit()) else None

        return {
            "url": page_url,
            "status_code": status_code,
            "canonical_url": canon_url,
            "canonical_host": canon_host,
            "canonical_signal": canon_signal.value,
            "meta_robots": meta_robots,
            "x_robots_tag": x_robots,
            "effective_noindex": effective_noindex,
            "indexability_status": idx_status.value,
            "title": title,
            "h1": h1,
            "main_text": main_text,
            "etag": etag,
            "content_length": clen,
            "raw_body_sha256": raw_sha,
            "normalized_text_sha256": norm_sha,
            "simhash": simhash,
            "word_count": word_count,
        }

    @staticmethod
    def _determine_observed_canonical(
        target_url: str,
        variant_chains: List[HostVariantChainResult],
        parsed_pages_by_url: Dict[str, Dict[str, Any]],
    ) -> Tuple[Optional[str], Optional[str], Optional[Dict[str, Any]]]:
        """Select observed production canonical URL/host and representative page data."""
        # Prefer the variant matching target_url if it returned 200
        target_ident = UrlNormalizer.get_url_identity(target_url)
        preferred_chain = next(
            (c for c in variant_chains if UrlNormalizer.get_url_identity(c.initial_url) == target_ident and c.final_status_code == 200),
            None,
        )
        if preferred_chain is None:
            # Prefer an https variant that resolved to 200
            preferred_chain = next(
                (c for c in variant_chains if c.final_status_code == 200 and c.final_scheme == "https"),
                None,
            )
        if preferred_chain is None:
            preferred_chain = next((c for c in variant_chains if c.final_status_code == 200), None)

        if preferred_chain is None:
            return None, None, None

        canon_url = preferred_chain.canonical_url or preferred_chain.final_url
        canon_host = (urlparse(canon_url).hostname or "").lower().rstrip(".") if canon_url else preferred_chain.final_host
        prod_page = (
            parsed_pages_by_url.get(preferred_chain.final_url or "")
            or parsed_pages_by_url.get(preferred_chain.initial_url)
        )
        return canon_url, canon_host, prod_page

    def _check_canonical_target_health(
        self,
        client: httpx.Client,
        canonical_url: str,
        variant_chains: List[HostVariantChainResult],
        allowed_reg_domains: Set[str],
        allowed_exact_hosts: Set[str],
        http_counter: Dict[str, int],
        prefetched: Dict[str, Dict[str, Any]],
        findings: List[HostCanonicalFinding],
    ) -> None:
        """Verify whether the declared canonical URL itself redirects or errors (reusing observed chains when matched)."""
        canon_ident = UrlNormalizer.get_url_identity(canonical_url)
        for vc in variant_chains:
            if UrlNormalizer.get_url_identity(vc.initial_url) == canon_ident or (vc.final_url and UrlNormalizer.get_url_identity(vc.final_url) == canon_ident):
                if vc.total_hops > 0 and UrlNormalizer.get_url_identity(vc.initial_url) == canon_ident:
                    findings.append(
                        HostCanonicalFinding(
                            finding_id=f"FINDING-CANON-REDIRECT-{len(findings)+1}",
                            code="CANONICAL_POINTS_TO_REDIRECT",
                            severity="MEDIUM",
                            title="Declared canonical URL resolves via HTTP redirect",
                            description=f"Declared canonical '{canonical_url}' responded with {vc.total_hops} redirect hop(s) to '{vc.final_url}'.",
                            source_url=vc.initial_url,
                            affected_host=vc.initial_host,
                            observed_status=vc.redirect_status,
                            comparison_basis=f"canonical={canonical_url} -> final={vc.final_url}",
                        )
                    )
                elif vc.final_status_code is not None and vc.final_status_code >= 400:
                    findings.append(
                        HostCanonicalFinding(
                            finding_id=f"FINDING-CANON-ERROR-{len(findings)+1}",
                            code="CANONICAL_POINTS_TO_ERROR",
                            severity="HIGH",
                            title="Declared canonical URL returns HTTP error",
                            description=f"Declared canonical '{canonical_url}' returned HTTP {vc.final_status_code}.",
                            source_url=vc.initial_url,
                            affected_host=vc.initial_host,
                            observed_status=f"HTTP_{vc.final_status_code}",
                            comparison_basis=f"canonical={canonical_url}",
                        )
                    )
                return

        # Canonical points to a URL not yet traced (e.g. a different path/host) — check in 1 bounded hop trace
        canon_chain, _ = self._trace_url(
            client=client,
            initial_url=canonical_url,
            variant_label="declared_canonical_check",
            allowed_reg_domains=allowed_reg_domains,
            allowed_exact_hosts=allowed_exact_hosts,
            http_counter=http_counter,
            prefetched=prefetched,
        )
        if canon_chain.total_hops > 0 and canon_chain.redirect_status in ("RESOLVED", "MULTI_HOP"):
            findings.append(
                HostCanonicalFinding(
                    finding_id=f"FINDING-CANON-REDIRECT-{len(findings)+1}",
                    code="CANONICAL_POINTS_TO_REDIRECT",
                    severity="MEDIUM",
                    title="Declared canonical URL resolves via HTTP redirect",
                    description=f"Declared canonical '{canonical_url}' redirected ({canon_chain.total_hops} hop(s)) to '{canon_chain.final_url}'.",
                    source_url=canonical_url,
                    affected_host=canon_chain.initial_host,
                    observed_status=canon_chain.redirect_status,
                    comparison_basis=f"canonical={canonical_url} -> final={canon_chain.final_url}",
                )
            )
        elif (canon_chain.final_status_code is not None and canon_chain.final_status_code >= 400) or canon_chain.redirect_status in ("UNEXPECTED_EXTERNAL_REDIRECT",):
            findings.append(
                HostCanonicalFinding(
                    finding_id=f"FINDING-CANON-ERROR-{len(findings)+1}",
                    code="CANONICAL_POINTS_TO_ERROR",
                    severity="HIGH",
                    title="Declared canonical URL points to error or unrelated destination",
                    description=canon_chain.error_message or f"Declared canonical '{canonical_url}' returned HTTP {canon_chain.final_status_code}.",
                    source_url=canonical_url,
                    affected_host=canon_chain.initial_host,
                    observed_status=canon_chain.redirect_status,
                    comparison_basis=f"canonical={canonical_url}",
                )
            )

    def _analyze_variant_matrix(
        self,
        variant_chains: List[HostVariantChainResult],
        observed_canonical_url: Optional[str],
        observed_canonical_host: Optional[str],
        sitemap_refs: List[str],
        findings: List[HostCanonicalFinding],
    ) -> Tuple[List[str], List[str], Dict[str, int], List[HostVariantChainResult]]:
        """Analyze redirect chains, loops, split-host canonical conflicts, and convergence."""
        conflicts: List[str] = []
        loops: List[str] = []
        hop_counts: Dict[str, int] = {c.initial_url: c.total_hops for c in variant_chains}

        # Redirect loops & terminal chain defects
        for vc in variant_chains:
            if vc.has_loop or vc.redirect_status == "LOOP":
                loops.append(vc.initial_url)
                conflicts.append(f"Redirect loop detected starting at {vc.initial_url}")
                findings.append(
                    HostCanonicalFinding(
                        finding_id=f"FINDING-REDIRECT-LOOP-{len(findings)+1}",
                        code="REDIRECT_LOOP",
                        severity="CRITICAL",
                        title=f"Redirect loop detected on {vc.initial_url}",
                        description=vc.error_message or f"Redirect chain from {vc.initial_url} entered a cycle.",
                        source_url=vc.initial_url,
                        affected_host=vc.initial_host,
                        observed_status="LOOP",
                        comparison_basis=f"hops={vc.total_hops}",
                    )
                )
            elif vc.redirect_status in ("MISSING_LOCATION", "INVALID_LOCATION", "EXCEEDED_MAX_HOPS", "SSRF_BLOCKED", "UNEXPECTED_EXTERNAL_REDIRECT"):
                conflicts.append(f"{vc.initial_url}: {vc.redirect_status} ({vc.error_message})")
                findings.append(
                    HostCanonicalFinding(
                        finding_id=f"FINDING-REDIRECT-DEFECT-{len(findings)+1}",
                        code=vc.redirect_status,
                        severity="HIGH" if vc.redirect_status in ("UNEXPECTED_EXTERNAL_REDIRECT", "MISSING_LOCATION", "EXCEEDED_MAX_HOPS") else "MEDIUM",
                        title=f"Redirect chain issue on {vc.initial_url}: {vc.redirect_status}",
                        description=vc.error_message or f"Redirect terminated with {vc.redirect_status}.",
                        source_url=vc.initial_url,
                        affected_host=vc.initial_host,
                        observed_status=vc.redirect_status,
                        comparison_basis=f"hops={vc.total_hops}",
                    )
                )
            elif vc.redirect_status == "HTTP_ERROR" and vc.total_hops > 0:
                conflicts.append(f"{vc.initial_url} redirected to HTTP {vc.final_status_code}")
                findings.append(
                    HostCanonicalFinding(
                        finding_id=f"FINDING-REDIRECT-BROKEN-TARGET-{len(findings)+1}",
                        code="REDIRECT_TARGET_HTTP_ERROR",
                        severity="HIGH",
                        title=f"Redirect target returned HTTP {vc.final_status_code}",
                        description=f"{vc.initial_url} redirected to {vc.final_url} which returned HTTP {vc.final_status_code}.",
                        source_url=vc.initial_url,
                        affected_host=vc.final_host or vc.initial_host,
                        observed_status=f"HTTP_{vc.final_status_code}",
                        comparison_basis=f"final_url={vc.final_url}",
                    )
                )
            elif vc.total_hops > 1 and vc.redirect_status == "MULTI_HOP":
                findings.append(
                    HostCanonicalFinding(
                        finding_id=f"FINDING-MULTI-HOP-{len(findings)+1}",
                        code="UNNECESSARY_MULTI_HOP_REDIRECT",
                        severity="MEDIUM",
                        title=f"Multi-hop redirect chain ({vc.total_hops} hops) on {vc.initial_url}",
                        description=f"{vc.initial_url} required {vc.total_hops} hops to reach {vc.final_url} ({' -> '.join(h.location_resolved or '' for h in vc.hops)}).",
                        source_url=vc.initial_url,
                        affected_host=vc.initial_host,
                        observed_status=f"MULTI_HOP_{vc.total_hops}",
                        comparison_basis=f"initial={vc.initial_url} -> final={vc.final_url}",
                        evidence={"hops": [h.model_dump() for h in vc.hops]},
                    )
                )

        # Direct 200 endpoints (hosts that serve content directly without redirecting)
        direct_200_chains = [
            vc for vc in variant_chains
            if vc.final_status_code == 200 and vc.total_hops == 0 and vc.indexability_status != "NOINDEX"
        ]
        unique_direct_hosts = sorted({vc.final_host for vc in direct_200_chains if vc.final_host})
        unique_direct_schemes_by_host: Dict[str, Set[str]] = {}
        for vc in direct_200_chains:
            if vc.final_host and vc.final_scheme:
                unique_direct_schemes_by_host.setdefault(vc.final_host, set()).add(vc.final_scheme)

        # Check Apex/www split-host self-canonical or multiple indexable hosts
        if len(unique_direct_hosts) > 1:
            declared_canons = {
                vc.final_host: vc.canonical_url
                for vc in direct_200_chains
                if vc.final_host
            }
            canon_hosts = {
                (urlparse(cu).hostname or "").lower().rstrip(".")
                for cu in declared_canons.values()
                if cu
            }
            if len(canon_hosts) > 1:
                conflicts.append(f"Split-host self-canonicals across {', '.join(unique_direct_hosts)}: {declared_canons}")
                findings.append(
                    HostCanonicalFinding(
                        finding_id=f"FINDING-SPLIT-HOST-CANONICAL-{len(findings)+1}",
                        code="APEX_WWW_SPLIT_CANONICAL",
                        severity="CRITICAL",
                        title="Multiple hostnames independently serve indexable copies with conflicting canonicals",
                        description=f"Hosts {', '.join(unique_direct_hosts)} all serve HTTP 200 directly with conflicting canonical declarations: {declared_canons}.",
                        source_url=", ".join(vc.initial_url for vc in direct_200_chains),
                        affected_host=", ".join(unique_direct_hosts),
                        observed_status="SPLIT_HOST_CONFLICT",
                        comparison_basis="apex vs www 200 OK canonical comparison",
                        evidence={"declared_canonicals": declared_canons},
                    )
                )
            else:
                conflicts.append(f"Multiple hosts independently serve HTTP 200 without redirecting: {', '.join(unique_direct_hosts)}")
                findings.append(
                    HostCanonicalFinding(
                        finding_id=f"FINDING-MULTI-HOST-INDEXABLE-{len(findings)+1}",
                        code="MULTIPLE_HOSTS_SERVING_200",
                        severity="MEDIUM",
                        title="Alternate host serves duplicate 200 OK content instead of redirecting",
                        description=f"Hosts {', '.join(unique_direct_hosts)} serve HTTP 200 directly without 301/308 host convergence.",
                        source_url=", ".join(vc.initial_url for vc in direct_200_chains),
                        affected_host=", ".join(unique_direct_hosts),
                        observed_status="MULTIPLE_INDEXABLE_HOSTS",
                        comparison_basis="host variant HTTP 200 convergence check",
                    )
                )

        # Check HTTP/HTTPS disagreement on same host
        for host, schemes in unique_direct_schemes_by_host.items():
            if "http" in schemes and "https" in schemes:
                http_vc = next((vc for vc in direct_200_chains if vc.final_host == host and vc.final_scheme == "http"), None)
                https_vc = next((vc for vc in direct_200_chains if vc.final_host == host and vc.final_scheme == "https"), None)
                if http_vc and https_vc and http_vc.canonical_url != https_vc.canonical_url:
                    conflicts.append(f"HTTP/HTTPS canonical mismatch on {host}: http='{http_vc.canonical_url}' vs https='{https_vc.canonical_url}'")
                    findings.append(
                        HostCanonicalFinding(
                            finding_id=f"FINDING-HTTP-HTTPS-CANONICAL-{len(findings)+1}",
                            code="HTTP_HTTPS_CANONICAL_MISMATCH",
                            severity="MEDIUM",
                            title=f"HTTP/HTTPS canonical disagreement on {host}",
                            description=f"http://{host}/ serves 200 with canonical '{http_vc.canonical_url}' while https://{host}/ declares '{https_vc.canonical_url}'.",
                            source_url=http_vc.initial_url,
                            affected_host=host,
                            observed_status="PROTOCOL_CANONICAL_MISMATCH",
                            comparison_basis="http vs https canonical comparison",
                        )
                    )
                else:
                    conflicts.append(f"HTTP variant serves 200 directly without HTTPS redirect on {host}")
                    findings.append(
                        HostCanonicalFinding(
                            finding_id=f"FINDING-HTTP-NO-REDIRECT-{len(findings)+1}",
                            code="HTTP_SERVES_200_WITHOUT_HTTPS_REDIRECT",
                            severity="MEDIUM",
                            title=f"Plain HTTP serves 200 OK without redirecting to HTTPS on {host}",
                            description=f"http://{host}/ returned HTTP 200 directly rather than redirecting to https://{host}/.",
                            source_url=f"http://{host}/",
                            affected_host=host,
                            observed_status="HTTP_200_NO_REDIRECT",
                            comparison_basis="http vs https redirect check",
                        )
                    )

        # Redirect destination vs declared canonical disagreement
        for vc in variant_chains:
            if vc.final_status_code == 200 and vc.canonical_url and vc.final_url:
                final_ident = UrlNormalizer.get_url_identity(vc.final_url)
                canon_ident = UrlNormalizer.get_url_identity(vc.canonical_url)
                if vc.total_hops > 0 and final_ident != canon_ident:
                    conflicts.append(f"Redirect vs canonical disagreement on {vc.initial_url}: final='{vc.final_url}' vs canonical='{vc.canonical_url}'")
                    findings.append(
                        HostCanonicalFinding(
                            finding_id=f"FINDING-REDIRECT-CANON-MISMATCH-{len(findings)+1}",
                            code="REDIRECT_VS_CANONICAL_DISAGREEMENT",
                            severity="MEDIUM",
                            title=f"Redirect destination conflicts with declared canonical for {vc.initial_url}",
                            description=f"Variant redirected to '{vc.final_url}', but that page declares canonical '{vc.canonical_url}'.",
                            source_url=vc.initial_url,
                            affected_host=vc.final_host or vc.initial_host,
                            observed_status="REDIRECT_CANONICAL_CONFLICT",
                            comparison_basis=f"final={vc.final_url} vs canonical={vc.canonical_url}",
                        )
                    )

        # Sitemap host reference mismatch (if sitemap already parsed)
        if sitemap_refs and observed_canonical_host:
            for sm_origin in sitemap_refs:
                sm_host = (urlparse(sm_origin).hostname or "").lower()
                if sm_host and sm_host != observed_canonical_host:
                    conflicts.append(f"Sitemap references '{sm_origin}' while observed canonical host is '{observed_canonical_host}'")
                    findings.append(
                        HostCanonicalFinding(
                            finding_id=f"FINDING-SITEMAP-HOST-MISMATCH-{len(findings)+1}",
                            code="SITEMAP_HOST_MISMATCH",
                            severity="MEDIUM",
                            title="Sitemap URLs reference non-canonical host",
                            description=f"Observed sitemap entries use origin '{sm_origin}', differing from observed canonical host '{observed_canonical_host}'.",
                            source_url=sm_origin,
                            affected_host=sm_host,
                            observed_status="SITEMAP_HOST_MISMATCH",
                            comparison_basis=f"sitemap={sm_origin} vs canonical_host={observed_canonical_host}",
                        )
                    )

        # Check clean convergence across accessible 200-resolving variants
        resolved_200 = [vc for vc in variant_chains if vc.final_status_code == 200]
        if resolved_200 and not conflicts:
            final_idents = {UrlNormalizer.get_url_identity(vc.final_url or "") for vc in resolved_200}
            if len(final_idents) == 1 and observed_canonical_url:
                findings.append(
                    HostCanonicalFinding(
                        finding_id="FINDING-CANONICAL-CONVERGENCE",
                        code="VALID_CANONICAL_CONVERGENCE",
                        severity="INFO",
                        title="Accessible host variants converge on a single canonical URL",
                        description=f"All {len(resolved_200)} accessible variant(s) converge on '{observed_canonical_url}' with consistent technical signals.",
                        source_url=observed_canonical_url,
                        affected_host=observed_canonical_host or "",
                        observed_status="CONVERGED",
                        comparison_basis=f"variants_checked={len(variant_chains)}, accessible={len(resolved_200)}",
                    )
                )

        alternate_results = [
            vc for vc in variant_chains
            if observed_canonical_host and vc.initial_host != observed_canonical_host
        ]
        return conflicts, loops, hop_counts, alternate_results

    def _inspect_staging_mirror(
        self,
        client: httpx.Client,
        mirror_url: str,
        prod_url: str,
        prod_host: str,
        prod_page: Optional[Dict[str, Any]],
        allowed_reg_domains: Set[str],
        allowed_exact_hosts: Set[str],
        http_counter: Dict[str, int],
        prefetched: Dict[str, Dict[str, Any]],
        findings: List[HostCanonicalFinding],
    ) -> StagingMirrorResult:
        """Inspect an explicit staging mirror for redirects, noindex directives, robots.txt, and content parity."""
        p_mir = urlparse(mirror_url)
        mirror_host = (p_mir.hostname or "").lower().rstrip(".")
        mirror_origin = f"{p_mir.scheme}://{p_mir.netloc}"

        # 1. Check robots.txt on staging mirror origin (to distinguish robots disallow vs noindex)
        robots_fetched = False
        robots_disallows: Optional[bool] = None
        robots_note = ""
        try:
            validate_safe_http_url(f"{mirror_origin}/robots.txt", dns_resolver=self.dns_resolver)
            r_res = self._bounded_get(client, f"{mirror_origin}/robots.txt", http_counter)
            if not r_res.get("error_kind") and r_res.get("status_code") == 200:
                robots_fetched = True
                rp = RobotFileParser()
                rp.parse((r_res.get("raw_html") or "").splitlines())
                robots_disallows = not rp.can_fetch("*", mirror_url)
                if robots_disallows:
                    robots_note = "robots.txt disallows crawling on staging origin (note: robots.txt disallow does not prevent indexing if linked externally and is not a canonicalization substitute)."
            elif not r_res.get("error_kind"):
                robots_fetched = True
                robots_disallows = False
        except (SSRFBlockedError, DnsUnavailableError) as exc:
            robots_note = f"robots.txt check skipped ({exc})"

        # 2. Trace staging mirror URL
        chain, mirror_page = self._trace_url(
            client=client,
            initial_url=mirror_url,
            variant_label="staging_mirror",
            allowed_reg_domains=allowed_reg_domains,
            allowed_exact_hosts=allowed_exact_hosts,
            http_counter=http_counter,
            prefetched=prefetched,
        )

        # Case A: Redirects to production canonical
        if chain.total_hops > 0 and chain.final_host == prod_host and chain.final_status_code == 200:
            findings.append(
                HostCanonicalFinding(
                    finding_id=f"FINDING-STAGING-REDIRECT-{mirror_host}",
                    code="STAGING_REDIRECTS_TO_PRODUCTION",
                    severity="INFO",
                    title=f"Staging mirror {mirror_host} redirects to production",
                    description=f"{mirror_url} redirects ({chain.total_hops} hop(s)) to {chain.final_url}.",
                    source_url=mirror_url,
                    affected_host=mirror_host,
                    observed_status="REDIRECTED_TO_PRODUCTION",
                    comparison_basis=f"final_host={chain.final_host} == prod_host={prod_host}",
                )
            )
            return StagingMirrorResult(
                mirror_url=mirror_url,
                mirror_host=mirror_host,
                status=HostCanonicalStatus.SUCCESS,
                classification=StagingMirrorClassification.REDIRECTED_TO_PRODUCTION,
                chain=chain,
                robots_txt_fetched=robots_fetched,
                robots_txt_disallows_crawl=robots_disallows,
                noindex_inspection_note="Staging URL redirects to production; noindex inspection on staging document not needed.",
            )

        # Case B: Blocked or Unavailable
        if chain.waf_blocked or chain.redirect_status in ("WAF_BLOCKED", "UNAVAILABLE", "TIMEOUT", "TLS_ERROR", "SSRF_BLOCKED", "ERROR", "HTTP_ERROR") or not mirror_page:
            no_idx_note = (
                "Cannot inspect <meta name=\"robots\"> or X-Robots-Tag because staging host was blocked/unavailable"
                + (" (robots.txt also disallows crawl)." if robots_disallows else ".")
            )
            overall_st = HostCanonicalStatus.BLOCKED if chain.waf_blocked else HostCanonicalStatus.UNAVAILABLE
            findings.append(
                HostCanonicalFinding(
                    finding_id=f"FINDING-STAGING-UNAVAILABLE-{mirror_host}",
                    code="STAGING_BLOCKED_OR_UNAVAILABLE",
                    severity="INFO",
                    title=f"Staging mirror {mirror_host} inaccessible ({chain.redirect_status})",
                    description=chain.error_message or f"Staging mirror returned {chain.redirect_status}.",
                    source_url=mirror_url,
                    affected_host=mirror_host,
                    observed_status=chain.redirect_status,
                    comparison_basis="staging availability check",
                )
            )
            return StagingMirrorResult(
                mirror_url=mirror_url,
                mirror_host=mirror_host,
                status=overall_st,
                classification=StagingMirrorClassification.BLOCKED_OR_UNAVAILABLE,
                chain=chain,
                robots_txt_fetched=robots_fetched,
                robots_txt_disallows_crawl=robots_disallows,
                noindex_inspection_note=no_idx_note,
                limitations=[chain.error_message or "Staging response unavailable"],
            )

        # Case C: Accessible HTML page -> compare content + check effective noindex + canonical
        comparison = self._compare_pages(prod_url, prod_page, mirror_url, mirror_page)
        eff_noindex = bool(chain.effective_noindex)
        if eff_noindex:
            sources = []
            if any(d in IndexabilityEngine.NOINDEX_DIRECTIVES for d in chain.meta_robots_directives):
                sources.append("<meta name=\"robots\">")
            if any(d in IndexabilityEngine.NOINDEX_DIRECTIVES for d in chain.x_robots_tag_directives):
                sources.append("X-Robots-Tag")
            no_idx_note = f"Explicit noindex directive observed via {' and '.join(sources)}."
        else:
            no_idx_note = "No noindex directive found in <meta name=\"robots\"> or X-Robots-Tag."
            if robots_disallows:
                no_idx_note += " " + robots_note

        if comparison is None:
            return StagingMirrorResult(
                mirror_url=mirror_url,
                mirror_host=mirror_host,
                status=HostCanonicalStatus.PARTIAL,
                classification=StagingMirrorClassification.UNABLE_TO_CLASSIFY,
                chain=chain,
                robots_txt_fetched=robots_fetched,
                robots_txt_disallows_crawl=robots_disallows,
                meta_robots_directives=chain.meta_robots_directives,
                x_robots_tag_directives=chain.x_robots_tag_directives,
                effective_noindex=eff_noindex,
                noindex_inspection_note=no_idx_note,
                limitations=["Production page content unavailable for multi-signal comparison."],
            )

        if not comparison.substantially_identical:
            findings.append(
                HostCanonicalFinding(
                    finding_id=f"FINDING-STAGING-DIFFERENT-{mirror_host}",
                    code="STAGING_DIFFERENT_CONTENT_PREVIEW",
                    severity="INFO",
                    title=f"Staging mirror {mirror_host} serves distinct preview content",
                    description=f"Multi-signal content comparison indicates distinct content vs production (Jaccard={comparison.shingle_jaccard_similarity}, Hamming={comparison.simhash_hamming_distance}).",
                    source_url=mirror_url,
                    affected_host=mirror_host,
                    observed_status="DIFFERENT_CONTENT_PREVIEW",
                    comparison_basis=comparison.comparison_method,
                    evidence=comparison.model_dump(),
                )
            )
            return StagingMirrorResult(
                mirror_url=mirror_url,
                mirror_host=mirror_host,
                status=HostCanonicalStatus.SUCCESS,
                classification=StagingMirrorClassification.DIFFERENT_CONTENT_PREVIEW,
                chain=chain,
                robots_txt_fetched=robots_fetched,
                robots_txt_disallows_crawl=robots_disallows,
                meta_robots_directives=chain.meta_robots_directives,
                x_robots_tag_directives=chain.x_robots_tag_directives,
                effective_noindex=eff_noindex,
                noindex_inspection_note=no_idx_note,
                content_comparison=comparison,
            )

        # Content IS substantially identical to production
        if eff_noindex:
            findings.append(
                HostCanonicalFinding(
                    finding_id=f"FINDING-STAGING-NOINDEX-{mirror_host}",
                    code="STAGING_DUPLICATE_WITH_NOINDEX",
                    severity="INFO",
                    title=f"Staging mirror {mirror_host} serves duplicate content but is explicitly noindex",
                    description=f"{mirror_url} matches production content, and carries an explicit noindex directive ({no_idx_note}).",
                    source_url=mirror_url,
                    affected_host=mirror_host,
                    observed_status="SAME_CONTENT_NOINDEX",
                    comparison_basis=comparison.comparison_method,
                )
            )
            return StagingMirrorResult(
                mirror_url=mirror_url,
                mirror_host=mirror_host,
                status=HostCanonicalStatus.SUCCESS,
                classification=StagingMirrorClassification.SAME_CONTENT_NOINDEX,
                chain=chain,
                robots_txt_fetched=robots_fetched,
                robots_txt_disallows_crawl=robots_disallows,
                meta_robots_directives=chain.meta_robots_directives,
                x_robots_tag_directives=chain.x_robots_tag_directives,
                effective_noindex=True,
                noindex_inspection_note=no_idx_note,
                content_comparison=comparison,
            )

        # Indexable (no noindex) + substantially identical content -> check canonical target
        canon_points_to_prod = bool(chain.canonical_host and chain.canonical_host == prod_host)
        if canon_points_to_prod:
            findings.append(
                HostCanonicalFinding(
                    finding_id=f"FINDING-STAGING-CANON-PROD-{mirror_host}",
                    code="STAGING_SAME_CONTENT_CANONICAL_TO_PROD",
                    severity="LOW",
                    title=f"Staging mirror {mirror_host} serves production content with canonical pointing to production",
                    description=f"{mirror_url} is HTTP 200 without noindex, but declares <link rel=\"canonical\" href=\"{chain.canonical_url}\"> pointing to production host '{prod_host}'.",
                    source_url=mirror_url,
                    affected_host=mirror_host,
                    observed_status="SAME_CONTENT_CANONICAL_TO_PRODUCTION",
                    comparison_basis=comparison.comparison_method,
                )
            )
            return StagingMirrorResult(
                mirror_url=mirror_url,
                mirror_host=mirror_host,
                status=HostCanonicalStatus.SUCCESS,
                classification=StagingMirrorClassification.SAME_CONTENT_CANONICAL_TO_PRODUCTION,
                chain=chain,
                robots_txt_fetched=robots_fetched,
                robots_txt_disallows_crawl=robots_disallows,
                meta_robots_directives=chain.meta_robots_directives,
                x_robots_tag_directives=chain.x_robots_tag_directives,
                effective_noindex=False,
                noindex_inspection_note=no_idx_note,
                content_comparison=comparison,
            )

        # Indexable + same content + self-canonical or missing canonical -> HIGH duplicate mirror risk!
        canon_desc = f"self-canonical '{chain.canonical_url}'" if chain.canonical_url else "no canonical link"
        findings.append(
            HostCanonicalFinding(
                finding_id=f"FINDING-STAGING-INDEXABLE-MIRROR-{mirror_host}",
                code="STAGING_INDEXABLE_DUPLICATE_MIRROR",
                severity="HIGH",
                title=f"Indexable staging mirror {mirror_host} duplicates production content without noindex",
                description=(
                    f"{mirror_url} returned HTTP {chain.final_status_code} with no noindex directive, "
                    f"declares {canon_desc}, and matches production content ({', '.join(comparison.signals_agreed)})."
                ),
                source_url=mirror_url,
                affected_host=mirror_host,
                observed_status="SAME_CONTENT_SELF_CANONICAL_INDEXABLE",
                comparison_basis=comparison.comparison_method,
                evidence={
                    "mirror_canonical": chain.canonical_url,
                    "production_canonical": prod_url,
                    "robots_txt_disallows_crawl": robots_disallows,
                    "comparison": comparison.model_dump(),
                },
            )
        )
        return StagingMirrorResult(
            mirror_url=mirror_url,
            mirror_host=mirror_host,
            status=HostCanonicalStatus.SUCCESS,
            classification=StagingMirrorClassification.SAME_CONTENT_SELF_CANONICAL_INDEXABLE,
            chain=chain,
            robots_txt_fetched=robots_fetched,
            robots_txt_disallows_crawl=robots_disallows,
            meta_robots_directives=chain.meta_robots_directives,
            x_robots_tag_directives=chain.x_robots_tag_directives,
            effective_noindex=False,
            noindex_inspection_note=no_idx_note,
            content_comparison=comparison,
        )

    @staticmethod
    def _compare_pages(
        prod_url: str,
        prod_page: Optional[Dict[str, Any]],
        mirror_url: str,
        mirror_page: Optional[Dict[str, Any]],
    ) -> Optional[ContentComparisonEvidence]:
        """Multi-signal content comparison avoiding single-signal false positives (ETag-only or Title-only)."""
        if not prod_page or not mirror_page:
            return None

        from rankintel.engines.content_engine import ContentEngine

        prod_raw_sha = prod_page.get("raw_body_sha256")
        mir_raw_sha = mirror_page.get("raw_body_sha256")
        raw_match = bool(prod_raw_sha and mir_raw_sha and prod_raw_sha == mir_raw_sha)

        prod_norm_sha = prod_page.get("normalized_text_sha256")
        mir_norm_sha = mirror_page.get("normalized_text_sha256")
        norm_match = bool(prod_norm_sha and mir_norm_sha and prod_norm_sha == mir_norm_sha)

        prod_text = prod_page.get("main_text") or ""
        mir_text = mirror_page.get("main_text") or ""
        jaccard = ContentEngine.calculate_shingle_jaccard(prod_text, mir_text, k=3) if (prod_text and mir_text) else 0.0

        prod_sim = prod_page.get("simhash") or "0" * 16
        mir_sim = mirror_page.get("simhash") or "0" * 16
        hamming = ContentEngine.calculate_simhash_hamming(prod_sim, mir_sim) if (prod_text and mir_text) else 64

        prod_title = (prod_page.get("title") or "").strip().lower()
        mir_title = (mirror_page.get("title") or "").strip().lower()
        title_match = bool(prod_title and mir_title and prod_title == mir_title)

        prod_h1 = (prod_page.get("h1") or "").strip().lower()
        mir_h1 = (mirror_page.get("h1") or "").strip().lower()
        h1_match = bool(prod_h1 and mir_h1 and prod_h1 == mir_h1)

        prod_etag = prod_page.get("etag")
        mir_etag = mirror_page.get("etag")
        etag_match = bool(prod_etag and mir_etag and prod_etag == mir_etag)

        prod_wc = int(prod_page.get("word_count") or 0)
        mir_wc = int(mirror_page.get("word_count") or 0)

        signals_agreed: List[str] = []
        signals_diverged: List[str] = []
        uncertainty_notes: List[str] = []

        if raw_match:
            signals_agreed.append("raw_body_sha256")
        else:
            signals_diverged.append("raw_body_sha256")
        if norm_match:
            signals_agreed.append("normalized_text_sha256")
        else:
            signals_diverged.append("normalized_text_sha256")
        if jaccard >= 0.75:
            signals_agreed.append(f"shingle_jaccard({jaccard})")
        else:
            signals_diverged.append(f"shingle_jaccard({jaccard})")
        if hamming <= 8:
            signals_agreed.append(f"simhash_hamming({hamming})")
        else:
            signals_diverged.append(f"simhash_hamming({hamming})")
        if title_match:
            signals_agreed.append("title")
        else:
            signals_diverged.append("title")
        if h1_match:
            signals_agreed.append("h1")
        else:
            signals_diverged.append("h1")
        if etag_match:
            signals_agreed.append("etag")

        # Require multiple independent signals; never classify solely on ETag or solely on Title
        if etag_match and not norm_match and jaccard < 0.75:
            uncertainty_notes.append("ETag headers matched despite differing body/visible text; rejected ETag-only duplicate classification.")
        if title_match and not norm_match and jaccard < 0.75:
            uncertainty_notes.append("Title tags matched while main visible content differed; rejected title-only duplicate classification.")

        has_non_trivial_text = min(prod_wc, mir_wc) >= 15
        substantially_identical = bool(
            (norm_match and (title_match or h1_match or has_non_trivial_text))
            or (has_non_trivial_text and jaccard >= 0.75 and (hamming <= 8 or title_match or h1_match))
        )

        if min(prod_wc, mir_wc) < 15:
            uncertainty_notes.append(f"Short visible text extracted (prod={prod_wc}w, mirror={mir_wc}w); may reflect JS-rendered content or thin page.")

        return ContentComparisonEvidence(
            production_url=prod_url,
            mirror_url=mirror_url,
            raw_body_hash_match=raw_match,
            normalized_text_hash_match=norm_match,
            shingle_jaccard_similarity=jaccard,
            simhash_hamming_distance=hamming,
            title_match=title_match,
            h1_match=h1_match,
            etag_match=etag_match,
            production_word_count=prod_wc,
            mirror_word_count=mir_wc,
            substantially_identical=substantially_identical,
            signals_agreed=signals_agreed,
            signals_diverged=signals_diverged,
            uncertainty_notes=uncertainty_notes,
        )

    @staticmethod
    def _determine_overall_status(
        variant_chains: List[HostVariantChainResult],
        staging_results: List[StagingMirrorResult],
        gsc_scope: Optional[GscPropertyScopeResult],
    ) -> HostCanonicalStatus:
        if not variant_chains:
            return HostCanonicalStatus.SUCCESS if gsc_scope else HostCanonicalStatus.INSUFFICIENT_EVIDENCE
        ok_variants = [c for c in variant_chains if c.final_status_code is not None and not c.waf_blocked]
        blocked_variants = [c for c in variant_chains if c.waf_blocked]
        if not ok_variants:
            if blocked_variants:
                return HostCanonicalStatus.BLOCKED
            return HostCanonicalStatus.UNAVAILABLE
        if len(ok_variants) < len(variant_chains) or any(s.status in (HostCanonicalStatus.UNAVAILABLE, HostCanonicalStatus.BLOCKED) for s in staging_results):
            return HostCanonicalStatus.PARTIAL
        return HostCanonicalStatus.SUCCESS
