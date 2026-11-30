"""
Comprehensive unit and integration tests for Milestone 3:
HostCanonicalAndMirrorAnalyzer — Cross-Host Canonical, Redirect-Chain,
Staging-Mirror, GSC Property-Scope, and SSRF Safety Validation.
"""
from __future__ import annotations

import json
from typing import Callable, Dict, Tuple
from unittest.mock import MagicMock, patch

import httpx
import pytest

from rankintel.analyzers.host_canonical_analyzer import (
    HostCanonicalAndMirrorAnalyzer,
    SSRFBlockedError,
    validate_safe_http_url,
)
from rankintel.evidence.collector import EvidenceCollector
from rankintel.intelligence.synthesizer import IntelligenceSynthesizer
from rankintel.mcp.server import rankintel_audit
from rankintel.models.schema import (
    CloudIntelligenceEvidence,
    EngineResult,
    GeoAeoEvidence,
    HostCanonicalStatus,
    KeywordIntelligence,
    OnPageEvidence,
    PerformanceEvidence,
    RobotsEvidence,
    SchemaEvidence,
    StagingMirrorClassification,
)
from rankintel.reporters.json_reporter import JsonReporter
from rankintel.reporters.markdown import MarkdownReporter

PUBLIC_DNS = lambda host, port: ["93.184.216.34"]  # noqa: E731


def _html_doc(
    *,
    title: str = "Sunrise Calibration & Testing Lab",
    h1: str = "Industrial Testing & Calibration",
    canonical: str | None = None,
    meta_robots: str | None = None,
    body: str = (
        "Accredited calibration, mechanical testing, chemical testing, and BIS ISI consultancy "
        "services across Nagpur, Raipur, and Central India with ISO/IEC 17025 standards."
    ),
) -> str:
    canon_tag = f'<link rel="canonical" href="{canonical}" />' if canonical else ""
    robots_tag = f'<meta name="robots" content="{meta_robots}" />' if meta_robots else ""
    return (
        f"<!doctype html><html><head><title>{title}</title>{canon_tag}{robots_tag}</head>"
        f"<body><main><h1>{h1}</h1><p>{body}</p></main></body></html>"
    )


def _mock_client(routes: Dict[str, Callable[[httpx.Request], httpx.Response] | Tuple[int, Dict[str, str], str]]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        entry = routes.get(url)
        if entry is None:
            return httpx.Response(404, text="Not Found", headers={"content-type": "text/html"})
        if callable(entry):
            return entry(request)
        status, headers, body = entry
        return httpx.Response(status, headers=headers, text=body)

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def test_01_canonical_convergence_single_hop_redirects():
    """1. All 4 variants converge cleanly onto https://www.example.com/ via 1-hop 301."""
    prod_html = _html_doc(canonical="https://www.example.com/")
    client = _mock_client({
        "http://example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "https://example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "http://www.example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "https://www.example.com/": (200, {"content-type": "text/html"}, prod_html),
    })
    analyzer = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client)
    ev = analyzer.analyze("https://www.example.com/")

    assert ev.status == HostCanonicalStatus.SUCCESS
    assert ev.canonical_host == "www.example.com"
    assert ev.canonical_url == "https://www.example.com/"
    assert not ev.canonical_conflicts
    assert not ev.redirect_loops
    assert ev.redirect_hop_counts["http://example.com/"] == 1
    assert ev.redirect_hop_counts["https://www.example.com/"] == 0
    assert any(f.code == "VALID_CANONICAL_CONVERGENCE" and f.severity == "INFO" for f in ev.findings)


def test_02_two_hop_redirect_chain():
    """2. Two-hop redirect chain records every hop, transitions, and MEDIUM finding."""
    prod_html = _html_doc(canonical="https://www.example.com/")
    client = _mock_client({
        "http://example.com/": (301, {"Location": "https://example.com/"}, ""),
        "https://example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "http://www.example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "https://www.example.com/": (200, {"content-type": "text/html"}, prod_html),
    })
    analyzer = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client)
    ev = analyzer.analyze("https://www.example.com/")

    http_apex = next(v for v in ev.variant_chains if v.initial_url == "http://example.com/")
    assert http_apex.total_hops == 2
    assert http_apex.redirect_status == "MULTI_HOP"
    assert http_apex.protocol_transitions == ["http->https"]
    assert http_apex.host_transitions == ["example.com->www.example.com"]
    assert any(f.code == "UNNECESSARY_MULTI_HOP_REDIRECT" and f.severity == "MEDIUM" for f in ev.findings)


def test_03_redirect_loop_detection():
    """3. Redirect loop triggers LOOP status and CRITICAL finding."""
    prod_html = _html_doc(canonical="https://www.example.com/")
    client = _mock_client({
        "http://example.com/": (302, {"Location": "https://example.com/"}, ""),
        "https://example.com/": (302, {"Location": "http://example.com/"}, ""),
        "http://www.example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "https://www.example.com/": (200, {"content-type": "text/html"}, prod_html),
    })
    analyzer = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client)
    ev = analyzer.analyze("https://www.example.com/")

    assert "http://example.com/" in ev.redirect_loops
    assert any(f.code == "REDIRECT_LOOP" and f.severity == "CRITICAL" for f in ev.findings)


def test_04_missing_location_header():
    """4. 301/302 without Location header emits MISSING_LOCATION instead of false success."""
    prod_html = _html_doc(canonical="https://www.example.com/")
    client = _mock_client({
        "http://example.com/": (301, {}, ""),
        "https://example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "http://www.example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "https://www.example.com/": (200, {"content-type": "text/html"}, prod_html),
    })
    analyzer = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client)
    ev = analyzer.analyze("https://www.example.com/")

    http_apex = next(v for v in ev.variant_chains if v.initial_url == "http://example.com/")
    assert http_apex.redirect_status == "MISSING_LOCATION"
    assert any(f.code == "MISSING_LOCATION" and f.severity == "HIGH" for f in ev.findings)


def test_05_unexpected_external_redirect():
    """5. Redirect outside registrable domain stops safely and emits UNEXPECTED_EXTERNAL_REDIRECT."""
    prod_html = _html_doc(canonical="https://www.example.com/")
    client = _mock_client({
        "http://example.com/": (302, {"Location": "https://unrelated-thirdparty.org/landing"}, ""),
        "https://example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "http://www.example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "https://www.example.com/": (200, {"content-type": "text/html"}, prod_html),
    })
    analyzer = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client)
    ev = analyzer.analyze("https://www.example.com/")

    http_apex = next(v for v in ev.variant_chains if v.initial_url == "http://example.com/")
    assert http_apex.redirect_status == "UNEXPECTED_EXTERNAL_REDIRECT"
    assert any(f.code == "UNEXPECTED_EXTERNAL_REDIRECT" and f.severity == "HIGH" for f in ev.findings)


def test_06_redirect_target_http_404():
    """6. Redirect landing on HTTP 404 reports REDIRECT_TARGET_HTTP_ERROR (HIGH)."""
    prod_html = _html_doc(canonical="https://www.example.com/")
    client = _mock_client({
        "http://example.com/": (301, {"Location": "https://www.example.com/missing"}, ""),
        "https://www.example.com/missing": (404, {"content-type": "text/html"}, "<html>404</html>"),
        "https://example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "http://www.example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "https://www.example.com/": (200, {"content-type": "text/html"}, prod_html),
    })
    analyzer = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client)
    ev = analyzer.analyze("https://www.example.com/")

    http_apex = next(v for v in ev.variant_chains if v.initial_url == "http://example.com/")
    assert http_apex.final_status_code == 404
    assert any(f.code == "REDIRECT_TARGET_HTTP_ERROR" and f.severity == "HIGH" for f in ev.findings)


def test_07_apex_www_split_self_canonicals():
    """7. Apex and www both serving 200 OK with conflicting self-canonicals emits CRITICAL."""
    client = _mock_client({
        "http://example.com/": (301, {"Location": "https://example.com/"}, ""),
        "https://example.com/": (200, {"content-type": "text/html"}, _html_doc(canonical="https://example.com/")),
        "http://www.example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "https://www.example.com/": (200, {"content-type": "text/html"}, _html_doc(canonical="https://www.example.com/")),
    })
    analyzer = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client)
    ev = analyzer.analyze("https://www.example.com/")

    assert any(f.code == "APEX_WWW_SPLIT_CANONICAL" and f.severity == "CRITICAL" for f in ev.findings)


def test_08_http_https_canonical_mismatch():
    """8. HTTP and HTTPS on same host both serving 200 with mismatched canonicals emits MEDIUM."""
    client = _mock_client({
        "http://example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "https://example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "http://www.example.com/": (200, {"content-type": "text/html"}, _html_doc(canonical="http://www.example.com/")),
        "https://www.example.com/": (200, {"content-type": "text/html"}, _html_doc(canonical="https://www.example.com/")),
    })
    analyzer = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client)
    ev = analyzer.analyze("https://www.example.com/")

    assert any(f.code == "HTTP_HTTPS_CANONICAL_MISMATCH" and f.severity == "MEDIUM" for f in ev.findings)


def test_09_and_10_staging_200_with_meta_or_x_robots_noindex():
    """9 & 10. Staging 200 with either <meta robots=noindex> OR X-Robots-Tag: noindex classifies SAME_CONTENT_NOINDEX."""
    prod_html = _html_doc(canonical="https://www.example.com/")
    # Case 9: meta robots noindex
    client_meta = _mock_client({
        "https://www.example.com/": (200, {"content-type": "text/html"}, prod_html),
        "https://staging.vercel.app/robots.txt": (404, {}, ""),
        "https://staging.vercel.app/": (200, {"content-type": "text/html"}, _html_doc(canonical="https://staging.vercel.app/", meta_robots="noindex, nofollow")),
    })
    ev_meta = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client_meta).analyze(
        "https://www.example.com/", staging_mirrors=["https://staging.vercel.app/"], check_variants=False
    )
    assert ev_meta.staging_mirror_results[0].classification == StagingMirrorClassification.SAME_CONTENT_NOINDEX
    assert ev_meta.staging_mirror_results[0].effective_noindex is True
    assert not ev_meta.indexable_mirror_hosts

    # Case 10: X-Robots-Tag noindex (without meta robots)
    client_hdr = _mock_client({
        "https://www.example.com/": (200, {"content-type": "text/html"}, prod_html),
        "https://staging.vercel.app/robots.txt": (404, {}, ""),
        "https://staging.vercel.app/": (200, {"content-type": "text/html", "X-Robots-Tag": "noindex"}, _html_doc(canonical="https://staging.vercel.app/")),
    })
    ev_hdr = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client_hdr).analyze(
        "https://www.example.com/", staging_mirrors=["https://staging.vercel.app/"], check_variants=False
    )
    assert ev_hdr.staging_mirror_results[0].classification == StagingMirrorClassification.SAME_CONTENT_NOINDEX
    assert ev_hdr.staging_mirror_results[0].effective_noindex is True


def test_11_and_12_staging_identical_production_canonical_vs_self_canonical():
    """11 & 12. Identical staging with production canonical (LOW) vs self-canonical indexable (HIGH)."""
    prod_html = _html_doc(canonical="https://www.example.com/")

    # 11. Points canonical to production
    client_prod_canon = _mock_client({
        "https://www.example.com/": (200, {"content-type": "text/html"}, prod_html),
        "https://staging.vercel.app/robots.txt": (404, {}, ""),
        "https://staging.vercel.app/": (200, {"content-type": "text/html"}, _html_doc(canonical="https://www.example.com/")),
    })
    ev_prod_canon = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client_prod_canon).analyze(
        "https://www.example.com/", staging_mirrors=["https://staging.vercel.app/"], check_variants=False
    )
    assert ev_prod_canon.staging_mirror_results[0].classification == StagingMirrorClassification.SAME_CONTENT_CANONICAL_TO_PRODUCTION
    assert not any(f.severity == "HIGH" for f in ev_prod_canon.findings)

    # 12. Self-canonical + indexable + robots.txt disallow (must NOT treat robots.txt disallow as noindex)
    client_self_canon = _mock_client({
        "https://www.example.com/": (200, {"content-type": "text/html"}, prod_html),
        "https://staging.vercel.app/robots.txt": (200, {"content-type": "text/plain"}, "User-agent: *\nDisallow: /"),
        "https://staging.vercel.app/": (200, {"content-type": "text/html"}, _html_doc(canonical="https://staging.vercel.app/")),
    })
    ev_self_canon = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client_self_canon).analyze(
        "https://www.example.com/", staging_mirrors=["https://staging.vercel.app/"], check_variants=False
    )
    sm = ev_self_canon.staging_mirror_results[0]
    assert sm.classification == StagingMirrorClassification.SAME_CONTENT_SELF_CANONICAL_INDEXABLE
    assert sm.robots_txt_disallows_crawl is True
    assert sm.effective_noindex is False
    assert "staging.vercel.app" in ev_self_canon.indexable_mirror_hosts
    assert any(f.code == "STAGING_INDEXABLE_DUPLICATE_MIRROR" and f.severity == "HIGH" for f in ev_self_canon.findings)


def test_13_14_15_content_comparison_safety():
    """13, 14, 15. Distinct preview content, same ETag + different body, matching title + different main text."""
    prod_html = _html_doc(title="Calibration Services", h1="Calibration Services", canonical="https://www.example.com/")
    diff_body_text = (
        "Upcoming Q4 experimental UI redesign preview featuring redesigned navigation, "
        "interactive calculators, customer portal onboarding documentation, and beta release notes."
    )

    # 13 & 14: Same ETag + Different body -> NOT duplicate
    client_etag = _mock_client({
        "https://www.example.com/": (200, {"content-type": "text/html", "ETag": '"v1-shared"'}, prod_html),
        "https://preview.vercel.app/robots.txt": (404, {}, ""),
        "https://preview.vercel.app/": (
            200,
            {"content-type": "text/html", "ETag": '"v1-shared"'},
            _html_doc(title="Beta Preview", h1="Beta Portal", canonical="https://preview.vercel.app/", body=diff_body_text),
        ),
    })
    ev_etag = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client_etag).analyze(
        "https://www.example.com/", staging_mirrors=["https://preview.vercel.app/"], check_variants=False
    )
    sm_etag = ev_etag.staging_mirror_results[0]
    assert sm_etag.classification == StagingMirrorClassification.DIFFERENT_CONTENT_PREVIEW
    assert sm_etag.content_comparison.etag_match is True
    assert sm_etag.content_comparison.substantially_identical is False

    # 15: Matching Title + Different main content -> NOT duplicate
    client_title = _mock_client({
        "https://www.example.com/": (200, {"content-type": "text/html"}, prod_html),
        "https://preview.vercel.app/robots.txt": (404, {}, ""),
        "https://preview.vercel.app/": (
            200,
            {"content-type": "text/html"},
            _html_doc(title="Calibration Services", h1="Beta Preview Sandbox", canonical="https://preview.vercel.app/", body=diff_body_text),
        ),
    })
    ev_title = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client_title).analyze(
        "https://www.example.com/", staging_mirrors=["https://preview.vercel.app/"], check_variants=False
    )
    sm_title = ev_title.staging_mirror_results[0]
    assert sm_title.classification == StagingMirrorClassification.DIFFERENT_CONTENT_PREVIEW
    assert sm_title.content_comparison.title_match is True
    assert sm_title.content_comparison.substantially_identical is False


def test_16_and_17_waf_403_and_timeout_not_classified_as_defects():
    """16 & 17. WAF/403 block and timeout produce BLOCKED/UNAVAILABLE, never fabricated results or HIGH defects."""
    def waf_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(403, headers={"server": "cloudflare", "cf-mitigated": "challenge"}, text="Attention Required! | Cloudflare")

    def timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    client = _mock_client({
        "http://example.com/": timeout_handler,
        "https://example.com/": waf_handler,
        "http://www.example.com/": timeout_handler,
        "https://www.example.com/": waf_handler,
    })
    ev = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client).analyze("https://www.example.com/")
    assert ev.status == HostCanonicalStatus.BLOCKED
    assert any(v.redirect_status == "WAF_BLOCKED" and v.waf_blocked for v in ev.variant_chains)
    assert any(v.redirect_status == "TIMEOUT" for v in ev.variant_chains)
    assert not any(f.severity in ("CRITICAL", "HIGH") for f in ev.findings)


def test_18_and_19_gsc_url_prefix_mismatch_and_domain_property_scope():
    """18 & 19. Offline GSC scope validates URL-prefix mismatches and sc-domain coverage with zero OAuth/API calls."""
    scope_mismatch = HostCanonicalAndMirrorAnalyzer.evaluate_gsc_property_scope(
        "https://sunrisecertifications.com/",
        "https://www.sunrisecertifications.com/",
    )
    assert scope_mismatch is not None
    assert scope_mismatch.property_type == "URL_PREFIX"
    assert scope_mismatch.scope_status == "PROPERTY_HOST_MISMATCH"
    assert scope_mismatch.gsc_host_mismatch is True

    scope_domain = HostCanonicalAndMirrorAnalyzer.evaluate_gsc_property_scope(
        "sc-domain:sunrisecertifications.com",
        "https://www.sunrisecertifications.com/",
    )
    assert scope_domain is not None
    assert scope_domain.property_type == "DOMAIN_PROPERTY"
    assert scope_domain.scope_status == "MATCH"
    assert scope_domain.gsc_host_mismatch is False


def test_20_ssrf_protections():
    """20. Reject embedded credentials, private/loopback/link-local IPs, and SSRF redirects."""
    with pytest.raises(SSRFBlockedError):
        validate_safe_http_url("https://user:pass@example.com/", dns_resolver=PUBLIC_DNS)
    with pytest.raises(SSRFBlockedError):
        validate_safe_http_url("http://127.0.0.1/", dns_resolver=PUBLIC_DNS)
    with pytest.raises(SSRFBlockedError):
        validate_safe_http_url("http://169.254.169.254/latest/meta-data/", dns_resolver=PUBLIC_DNS)
    with pytest.raises(SSRFBlockedError):
        validate_safe_http_url("http://localhost:8080/", dns_resolver=PUBLIC_DNS)
    with pytest.raises(SSRFBlockedError):
        validate_safe_http_url("https://rebind.example.com/", dns_resolver=lambda h, p: ["10.0.0.5"])

    # Redirect into metadata IP must be blocked before fetching destination
    client = _mock_client({
        "http://example.com/": (302, {"Location": "http://169.254.169.254/latest/meta-data/"}, ""),
        "https://example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "http://www.example.com/": (301, {"Location": "https://www.example.com/"}, ""),
        "https://www.example.com/": (200, {"content-type": "text/html"}, _html_doc(canonical="https://www.example.com/")),
    })
    ev = HostCanonicalAndMirrorAnalyzer(dns_resolver=PUBLIC_DNS, http_client=client).analyze("https://www.example.com/")
    http_apex = next(v for v in ev.variant_chains if v.initial_url == "http://example.com/")
    assert http_apex.redirect_status == "SSRF_BLOCKED"


def test_21_and_22_formula_invariance_zero_redundant_http_and_reporting():
    """21 & 22. Formula invariance, zero HTTP during ordinary audits, and JSON/Markdown/MCP integration."""
    synthesizer = IntelligenceSynthesizer()
    base_results = {
        "advertools_seo": EngineResult(
            engine_name="advertools_seo",
            status="success",
            on_page=OnPageEvidence(
                url="https://www.example.com/",
                title="Accredited Testing & Calibration Services",
                title_length=42,
                meta_description="Comprehensive calibration and testing services across India.",
                meta_desc_length=58,
                canonical_url="https://www.example.com/",
                h1_count=1,
                status_code=200,
            ),
            robots=RobotsEvidence(found=True),
            schema_data=SchemaEvidence(detected_types=["Organization"], has_organization=True),
        ),
        "browser_engine": EngineResult(
            engine_name="browser_engine",
            status="success",
            on_page=OnPageEvidence(url="https://www.example.com/", status_code=200),
        ),
        "rankintel_geo": EngineResult(
            engine_name="rankintel_geo",
            status="success",
            geo_aeo=GeoAeoEvidence(overall_citability_score=72),
        ),
        "performance_engine": EngineResult(
            engine_name="performance_engine",
            status="success",
            performance=PerformanceEvidence(source="local_probe", overall_performance_score=85, ttfb_ms=150.0),
        ),
    }

    rep_plain = synthesizer.synthesize("https://www.example.com/", dict(base_results))
    rep_with_gsc_scope = synthesizer.synthesize(
        "https://www.example.com/",
        dict(base_results),
        gsc_scope_property="https://example.com/",
    )

    # Formula invariance (Delta = 0)
    assert rep_with_gsc_scope.score_formula_mode == rep_plain.score_formula_mode == "4_engine"
    assert rep_with_gsc_scope.overall_health_score == rep_plain.overall_health_score
    assert rep_with_gsc_scope.unified_host_canonical is not None
    assert rep_with_gsc_scope.unified_host_canonical.http_requests_made == 0
    assert rep_with_gsc_scope.unified_host_canonical.gsc_host_mismatch is True

    # JSON & Markdown rendering
    parsed_json = json.loads(JsonReporter.render_audit(rep_with_gsc_scope))
    assert parsed_json["unified_host_canonical"]["gsc_host_mismatch"] is True
    md = MarkdownReporter.render(rep_with_gsc_scope)
    assert "HOST CANONICAL, REDIRECT CHAINS & STAGING MIRROR INTEGRITY" in md
    assert "PROPERTY_HOST_MISMATCH" in md

    # Ordinary EvidenceCollector.collect() makes zero host-variant/mirror calls
    collector = EvidenceCollector(no_browser=True)
    with patch.object(collector.seo_engine, "execute", return_value=base_results["advertools_seo"]), \
         patch.object(collector.browser_engine, "_execute_httpx_fallback", return_value=base_results["browser_engine"]), \
         patch.object(collector.geo_engine, "execute", return_value=base_results["rankintel_geo"]), \
         patch.object(collector.performance_engine, "execute", return_value=base_results["performance_engine"]), \
         patch.object(collector.host_canonical_analyzer, "analyze") as mock_hc:
        ord_res = collector.collect("https://www.example.com/")
    mock_hc.assert_not_called()
    assert "host_canonical_analyzer" not in ord_res

    # MCP output exposes host canonical summary fields
    with patch("rankintel.mcp.server.EvidenceCollector"), \
         patch("rankintel.mcp.server.IntelligenceSynthesizer") as mock_synth_cls:
        mock_synth_cls.return_value.synthesize.return_value = rep_with_gsc_scope
        mcp_out = rankintel_audit("https://www.example.com/", gsc_property="https://example.com/")
    assert mcp_out["host_canonical_gsc_mismatch"] is True
    assert mcp_out["host_canonical_status"] == "SUCCESS"
