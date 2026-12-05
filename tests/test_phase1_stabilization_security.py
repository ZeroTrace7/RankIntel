"""
Phase 1 Stabilization & Security Regression Tests.

Verifies:
1. Centralized SSRF protection across all outbound HTTP, crawler, sitemap, browser, and TLS fetchers
   (including DNS rebinding and 3xx redirect hop blocking).
2. Disabling unintended external API calls (`McpEngine` strictly opt-in via `enable_external_intelligence`).
3. Rendered vs static DOM preservation (no static overwrite of `on_page_data` on JS-rendered pages,
   while preserving safe static fallback on collapse/no-browser).
4. Image SEO integration (`image_engine` key wired into `SearchSignalEngine`).
5. Health-score formula invariance (`3_engine` / `4_engine` untouched).
"""
from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch

import httpx
import pytest
from click.testing import CliRunner

from rankintel.adapters.geo_optimizer_adapter import GeoOptimizerAdapter
from rankintel.analyzers.host_canonical_analyzer import validate_safe_http_url
from rankintel.cli import main as cli_main
from rankintel.crawler.deep_crawler import AsyncDeepCrawler
from rankintel.engines.accessibility_engine import AccessibilityEngine
from rankintel.engines.bot_matrix_engine import BotMatrixEngine
from rankintel.engines.browser_engine import BrowserEngine
from rankintel.engines.geo_engine import GeoEngine
from rankintel.engines.mcp_engine import McpEngine
from rankintel.engines.performance_engine import PerformanceEngine
from rankintel.engines.security_engine import SecurityEngine
from rankintel.engines.seo_engine import SeoEngine
from rankintel.evidence.collector import EvidenceCollector
from rankintel.intelligence.synthesizer import IntelligenceSynthesizer
from rankintel.models.schema import (
    CrawlConfig,
    CrawlStatus,
    EngineResult,
    ExternalVisibilityStatus,
    GeoAeoEvidence,
    OnPageEvidence,
    PerformanceEvidence,
    RobotsEvidence,
    SchemaEvidence,
    SearchSignalLocation,
    SitemapFetchStatus,
    TlsCertificateDetails,
)
from rankintel.security.ssrf import (
    SSRFBlockedError,
    safe_httpx_async_get,
    safe_httpx_get,
    safe_requests_get,
    validate_safe_host,
    validate_url_for_fetch,
)
from rankintel.sitemaps.config import SitemapConfig
from rankintel.sitemaps.fetcher import SitemapFetcher


PUBLIC_DNS = lambda host, port: ["93.184.216.34"]  # noqa: E731


# ---------------------------------------------------------------------------
# 1. Centralized SSRF Validation Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://127.0.0.1/",
        "http://10.0.0.1/",
        "http://172.16.0.5/",
        "http://192.168.1.10/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://localhost/",
        "http://localhost:8080/admin",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://internal-service.local/",
        "http://example.com:8080/",
        "http://user:pass@example.com/",
        "file:///etc/passwd",
        "ftp://example.com/file",
        "",
    ],
)
def test_ssrf_blocks_forbidden_urls(blocked_url: str):
    with pytest.raises(SSRFBlockedError):
        validate_url_for_fetch(blocked_url, dns_resolver=PUBLIC_DNS)
    with pytest.raises(SSRFBlockedError):
        validate_safe_http_url(blocked_url, dns_resolver=PUBLIC_DNS)


def test_ssrf_blocks_dns_rebinding_to_private_ip():
    with pytest.raises(SSRFBlockedError):
        validate_url_for_fetch(
            "https://rebind-attacker.example/",
            dns_resolver=lambda h, p: ["127.0.0.1"],
        )
    with pytest.raises(SSRFBlockedError):
        validate_url_for_fetch(
            "https://rebind-nat64.example/",
            dns_resolver=lambda h, p: ["64:ff9b::127.0.0.1"],
        )
    scheme, host, _ = validate_url_for_fetch(
        "https://public-nat64.example/",
        dns_resolver=lambda h, p: ["64:ff9b::c689:96e7"],
    )
    assert (scheme, host) == ("https", "public-nat64.example")
    with pytest.raises(SSRFBlockedError):
        validate_safe_host(
            "rebind-attacker.example",
            port=443,
            dns_resolver=lambda h, p: ["10.10.0.4"],
        )


def test_ssrf_blocks_redirect_hop_before_following_requests_get():
    calls = []

    def fake_requests_get(url, **kwargs):
        calls.append(url)
        resp = MagicMock()
        resp.status_code = 302
        resp.headers = {"Location": "http://169.254.169.254/latest/meta-data/"}
        return resp

    with patch("rankintel.security.ssrf.requests.get", side_effect=fake_requests_get):
        with pytest.raises(SSRFBlockedError):
            safe_requests_get("https://public.example/start", dns_resolver=PUBLIC_DNS)

    assert calls == ["https://public.example/start"]


def test_ssrf_blocks_redirect_hop_before_following_httpx_sync_and_async():
    seen_sync = []

    def sync_handler(req: httpx.Request) -> httpx.Response:
        seen_sync.append(str(req.url))
        return httpx.Response(302, headers={"Location": "http://127.0.0.1/secret"})

    with pytest.raises(SSRFBlockedError):
        safe_httpx_get(
            "https://public.example/go",
            transport=httpx.MockTransport(sync_handler),
            dns_resolver=PUBLIC_DNS,
        )
    assert seen_sync == ["https://public.example/go"]

    seen_async = []

    def async_handler(req: httpx.Request) -> httpx.Response:
        seen_async.append(str(req.url))
        return httpx.Response(301, headers={"Location": "http://localhost:8080/internal"})

    with pytest.raises(SSRFBlockedError):
        asyncio.run(
            safe_httpx_async_get(
                "https://public.example/go",
                transport=httpx.MockTransport(async_handler),
                dns_resolver=PUBLIC_DNS,
            )
        )
    assert seen_async == ["https://public.example/go"]


def test_ssrf_blocks_all_engines_and_collector_without_network():
    target = "http://127.0.0.1/"
    with patch("requests.get", side_effect=AssertionError("requests.get must not run")), \
         patch("requests.post", side_effect=AssertionError("requests.post must not run")), \
         patch("socket.create_connection", side_effect=AssertionError("socket must not run")):

        with pytest.raises(SSRFBlockedError):
            SeoEngine().execute(target)
        with pytest.raises(SSRFBlockedError):
            BrowserEngine().execute_sync(target)
        with pytest.raises(SSRFBlockedError):
            GeoEngine().execute(target)
        with pytest.raises(SSRFBlockedError):
            GeoOptimizerAdapter().execute(target)
        with pytest.raises(SSRFBlockedError):
            PerformanceEngine().execute(target)
        with pytest.raises(SSRFBlockedError):
            SecurityEngine().check_tls_certificate("127.0.0.1", 443)
        with pytest.raises(SSRFBlockedError):
            SecurityEngine().audit_url_sync(target)
        with pytest.raises(SSRFBlockedError):
            asyncio.run(AccessibilityEngine.evaluate_async(target, "<html></html>"))
        with pytest.raises(SSRFBlockedError):
            BotMatrixEngine().evaluate_url_sync(target)
        with pytest.raises(SSRFBlockedError):
            McpEngine(api_key="test-key").execute(target)
        with pytest.raises(SSRFBlockedError):
            EvidenceCollector().collect(target)


def test_deep_crawler_blocks_ssrf_seed_and_redirect_hop():
    # Blocked seed URL raises upfront
    with pytest.raises(SSRFBlockedError):
        AsyncDeepCrawler(CrawlConfig(respect_robots_txt=False)).crawl_sync("http://169.254.169.254/")

    # Public seed redirecting to link-local metadata IP never requests metadata target
    requested = []

    def handler(req: httpx.Request) -> httpx.Response:
        requested.append(str(req.url))
        if str(req.url).rstrip("/") == "https://example.com":
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text='<html><body><a href="/bounce">Bounce</a></body></html>',
            )
        if str(req.url) == "https://example.com/bounce":
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
        return httpx.Response(404)

    cfg = CrawlConfig(max_pages=5, max_depth=2, concurrency=1, crawl_delay=0.0, respect_robots_txt=False)
    res = AsyncDeepCrawler(config=cfg, transport=httpx.MockTransport(handler)).crawl_sync("https://example.com")

    assert all("169.254.169.254" not in u for u in requested)
    bounce_recs = [r for r in res.crawl_records if r.normalized_url == "https://example.com/bounce"]
    assert len(bounce_recs) == 1
    assert bounce_recs[0].crawl_status == CrawlStatus.FAILED
    assert "SSRF blocked" in (bounce_recs[0].failure_reason or "")


def test_sitemap_fetcher_blocks_ssrf_child_and_redirect():
    requested = []

    def handler(req: httpx.Request) -> httpx.Response:
        requested.append(str(req.url))
        if str(req.url) == "https://example.com/sitemap_index.xml":
            return httpx.Response(
                200,
                headers={"content-type": "application/xml"},
                text=(
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                    "<sitemap><loc>http://127.0.0.1/internal.xml</loc></sitemap>"
                    "</sitemapindex>"
                ),
            )
        if str(req.url) == "https://example.com/redir.xml":
            return httpx.Response(302, headers={"Location": "http://localhost/secret.xml"})
        return httpx.Response(404)

    fetcher = SitemapFetcher(config=SitemapConfig(respect_robots_txt=False), transport=httpx.MockTransport(handler))
    docs, _ = fetcher.fetch_sitemaps_sync(["https://example.com/sitemap_index.xml", "https://example.com/redir.xml"])

    assert all("127.0.0.1" not in u and "localhost" not in u for u in requested)
    statuses = {d.url: d for d in docs}
    assert statuses["http://127.0.0.1/internal.xml"].status == SitemapFetchStatus.CONNECTION_FAILED
    assert "SSRF blocked" in (statuses["http://127.0.0.1/internal.xml"].error_message or "")
    assert statuses["https://example.com/redir.xml"].status == SitemapFetchStatus.CONNECTION_FAILED
    assert "SSRF blocked" in (statuses["https://example.com/redir.xml"].error_message or "")


# ---------------------------------------------------------------------------
# 2. External API Call Gating (McpEngine)
# ---------------------------------------------------------------------------


def _mock_core_engines(
    collector: EvidenceCollector,
    *,
    seo_on_page: OnPageEvidence,
    seo_html: str,
    browser_res: EngineResult,
):
    seo_res = EngineResult(
        engine_name="advertools_seo",
        status="success" if seo_on_page.status_code == 200 else "error",
        on_page=seo_on_page,
        robots=RobotsEvidence(found=False),
        schema_data=SchemaEvidence(detected_types=["Organization"]),
        raw_html=seo_html,
    )
    geo_res = EngineResult(
        engine_name="rankintel_geo",
        status="success",
        geo_aeo=GeoAeoEvidence(overall_citability_score=65),
    )
    perf_res = EngineResult(
        engine_name="performance_engine",
        status="success",
        performance=PerformanceEvidence(overall_performance_score=80, source="local_probe"),
    )
    return (
        patch.object(collector.seo_engine, "execute", return_value=seo_res),
        patch.object(collector.browser_engine, "execute_sync", return_value=browser_res),
        patch.object(collector.geo_engine, "execute", return_value=geo_res),
        patch.object(collector.performance_engine, "execute", return_value=perf_res),
        patch.object(collector.security_engine, "check_tls_certificate", return_value=TlsCertificateDetails(is_valid=True)),
        patch("rankintel.engines.accessibility_engine.AccessibilityEngine.evaluate_async", return_value=AccessibilityEngine.evaluate_static(browser_res.raw_html or seo_html, seo_on_page.url)),
    )


def test_mcp_engine_disabled_by_default_even_with_env_key(monkeypatch):
    monkeypatch.setenv("OPENSEO_API_KEY", "live-key-should-not-fire")
    collector = EvidenceCollector()  # default: enable_external_intelligence=False

    static_html = "<html><head><title>Example Static</title></head><body><h1>Example</h1></body></html>"
    on_page = OnPageEvidence(url="https://example.com", status_code=200, title="Example Static", response_headers={"content-type": "text/html"})
    browser_res = EngineResult(engine_name="browser_engine", status="success", on_page=on_page, raw_html=static_html)

    p1, p2, p3, p4, p5, p6 = _mock_core_engines(collector, seo_on_page=on_page, seo_html=static_html, browser_res=browser_res)
    with p1, p2, p3, p4, p5, p6, \
         patch.object(collector.mcp_engine, "execute", side_effect=AssertionError("McpEngine must not run by default")), \
         patch("requests.post", side_effect=AssertionError("External POST must not fire")):
        results = collector.collect("https://example.com")

    assert results["mcp_cloud"].status == "skipped"
    assert results["mcp_cloud"].cloud_intelligence is not None
    assert results["mcp_cloud"].cloud_intelligence.available is False
    assert results["external_visibility_engine"].external_visibility.status == ExternalVisibilityStatus.DISABLED


def test_mcp_engine_runs_only_when_explicitly_opted_in():
    collector = EvidenceCollector(enable_external_intelligence=True)
    html = "<html><head><title>Example</title></head><body><h1>Example</h1></body></html>"
    on_page = OnPageEvidence(url="https://example.com", status_code=200, title="Example", response_headers={"content-type": "text/html"})
    browser_res = EngineResult(engine_name="browser_engine", status="success", on_page=on_page, raw_html=html)

    p1, p2, p3, p4, p5, p6 = _mock_core_engines(collector, seo_on_page=on_page, seo_html=html, browser_res=browser_res)
    with p1, p2, p3, p4, p5, p6, \
         patch.object(collector.mcp_engine, "execute", return_value=EngineResult(engine_name="mcp_cloud", status="skipped")) as mock_mcp:
        results = collector.collect("https://example.com")

    mock_mcp.assert_called_once_with("https://example.com")
    assert results["mcp_cloud"].engine_name == "mcp_cloud"


def test_cli_without_external_intelligence_does_not_call_mcp(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENSEO_API_KEY", "should-stay-unused")
    html = "<html><head><title>CLI Safety Check</title><meta name='description' content='Safe test page description with sufficient length for scoring.'></head><body><h1>CLI Safety</h1></body></html>"
    on_page = OnPageEvidence(
        url="https://example.com",
        status_code=200,
        title="CLI Safety Check",
        title_length=16,
        meta_description="Safe test page description with sufficient length for scoring.",
        meta_desc_length=62,
        h1_count=1,
        h1_text=["CLI Safety"],
        response_headers={"content-type": "text/html"},
    )
    browser_res = EngineResult(engine_name="browser_engine", status="success", on_page=on_page, raw_html=html)

    runner = CliRunner()
    with patch("rankintel.engines.seo_engine.SeoEngine.execute", return_value=EngineResult(engine_name="advertools_seo", status="success", on_page=on_page, robots=RobotsEvidence(found=False), schema_data=SchemaEvidence(detected_types=["Organization"]), raw_html=html)), \
         patch("rankintel.engines.browser_engine.BrowserEngine.execute_sync", return_value=browser_res), \
         patch("rankintel.adapters.geo_optimizer_adapter.GeoOptimizerAdapter.execute", return_value=EngineResult(engine_name="rankintel_geo", status="success", geo_aeo=GeoAeoEvidence(overall_citability_score=65))), \
         patch("rankintel.engines.performance_engine.PerformanceEngine.execute", return_value=EngineResult(engine_name="performance_engine", status="success", performance=PerformanceEvidence(overall_performance_score=80, source="local_probe"))), \
         patch("rankintel.engines.security_engine.SecurityEngine.check_tls_certificate", return_value=TlsCertificateDetails(is_valid=True)), \
         patch("rankintel.engines.accessibility_engine.AccessibilityEngine.evaluate_async", return_value=AccessibilityEngine.evaluate_static(html, "https://example.com")), \
         patch("rankintel.engines.mcp_engine.McpEngine.execute", side_effect=AssertionError("CLI must not trigger McpEngine without --external-intelligence")), \
         patch("requests.post", side_effect=AssertionError("External POST must not run")):
        res = runner.invoke(cli_main, ["audit", "https://example.com", "--format", "json", "--output-dir", str(tmp_path)])

    assert res.exit_code == 0, res.output


# ---------------------------------------------------------------------------
# 3 & 4. Rendered vs Static DOM + Image SEO Engine Wiring
# ---------------------------------------------------------------------------


def test_collector_preserves_rendered_on_page_and_wires_image_engine():
    collector = EvidenceCollector()

    static_html = "<html><head><title>App Shell</title></head><body><div id='root'></div></body></html>"
    rendered_html = (
        "<html><head>"
        "<title>Apex Metrology — ISO 17025 Calibration Services</title>"
        "<meta name='description' content='ISO 17025 accredited calibration laboratory providing dimensional metrology and torque calibration services.' />"
        "</head><body>"
        "<main>"
        "<h1>ISO 17025 Calibration Services</h1>"
        "<p>Apex Metrology offers traceable dimensional calibration and torque wrench certification across India.</p>"
        "<img src='/assets/cmm-probe.webp' alt='Coordinate Measuring Machine Calibration Probe' width='640' height='480' />"
        "</main></body></html>"
    )

    static_on_page = OnPageEvidence(
        url="https://example.com/calibration",
        final_url="https://example.com/calibration",
        status_code=200,
        title="App Shell",
        title_length=9,
        h1_count=0,
        h1_text=[],
        word_count=0,
        response_headers={"content-type": "text/html"},
        engine_source="advertools_static_http",
    )
    rendered_on_page = OnPageEvidence(
        url="https://example.com/calibration",
        status_code=200,
        title="Apex Metrology — ISO 17025 Calibration Services",
        title_length=47,
        meta_description="ISO 17025 accredited calibration laboratory providing dimensional metrology and torque calibration services.",
        meta_desc_length=106,
        h1_count=1,
        h1_text=["ISO 17025 Calibration Services"],
        word_count=14,
        total_images=1,
        images_with_alt=1,
        engine_source="crawl4ai_browser_dom",
    )
    browser_res = EngineResult(
        engine_name="browser_engine",
        status="success",
        on_page=rendered_on_page,
        schema_data=SchemaEvidence(detected_types=["Organization"], engine_source="crawl4ai_browser_dom", is_injected_via_js=True),
        raw_html=rendered_html,
    )

    p1, p2, p3, p4, p5, p6 = _mock_core_engines(collector, seo_on_page=static_on_page, seo_html=static_html, browser_res=browser_res)
    with p1, p2, p3, p4, p5, p6, \
         patch.object(collector.query_page_mapping_engine, "evaluate", wraps=collector.query_page_mapping_engine.evaluate) as spy_qp, \
         patch.object(collector.search_intent_engine, "evaluate", wraps=collector.search_intent_engine.evaluate) as spy_intent, \
         patch.object(collector.claim_grounding_engine, "evaluate_page", wraps=collector.claim_grounding_engine.evaluate_page) as spy_cg, \
         patch.object(collector.schema_validator_engine, "evaluate_page", wraps=collector.schema_validator_engine.evaluate_page) as spy_sv, \
         patch.object(collector.multimodal_agent_engine, "evaluate_page", wraps=collector.multimodal_agent_engine.evaluate_page) as spy_mm, \
         patch.object(collector.search_signal_engine, "evaluate", wraps=collector.search_signal_engine.evaluate) as spy_sig:
        results = collector.collect("https://example.com/calibration")

    # Priority 3 assertion: Downstream engines receive rendered_on_page, NOT static App Shell!
    for spy in (spy_qp, spy_intent, spy_cg, spy_sv, spy_mm):
        passed_on_page = spy.call_args.kwargs["on_page"]
        assert passed_on_page is rendered_on_page
        assert passed_on_page.engine_source == "crawl4ai_browser_dom"
        assert passed_on_page.title == "Apex Metrology — ISO 17025 Calibration Services"

    # Priority 4 assertion: SearchSignalEngine received ImageSEOEvidence from results["image_engine"]!
    assert results["image_engine"].image_seo.total_images == 1
    sig_call_img = spy_sig.call_args.kwargs["image_seo_ev"]
    assert sig_call_img is not None
    assert sig_call_img.total_images == 1
    assert any(
        any(occ.location == SearchSignalLocation.IMAGE_ALT for occ in item.occurrences)
        for item in results["search_signal_engine"].search_signal.signals
    )


def test_collector_falls_back_to_static_on_page_when_browser_collapses():
    collector = EvidenceCollector()

    static_html = "<html><head><title>Real Static Page</title></head><body><main><h1>Real Static Page</h1><p>" + ("content " * 500) + "</p></main></body></html>"
    collapsed_dom = "<html><head><title>Just a moment...</title></head><body>Blocked</body></html>"

    static_on_page = OnPageEvidence(
        url="https://example.com/",
        status_code=200,
        title="Real Static Page",
        title_length=16,
        h1_count=1,
        h1_text=["Real Static Page"],
        word_count=503,
        response_headers={"content-type": "text/html"},
        engine_source="advertools_static_http",
    )
    collapsed_on_page = OnPageEvidence(
        url="https://example.com/",
        status_code=200,
        title="Just a moment...",
        engine_source="crawl4ai_browser_dom",
    )
    browser_res = EngineResult(
        engine_name="browser_engine",
        status="success",
        on_page=collapsed_on_page,
        raw_html=collapsed_dom,
    )

    p1, p2, p3, p4, p5, p6 = _mock_core_engines(collector, seo_on_page=static_on_page, seo_html=static_html, browser_res=browser_res)
    with p1, p2, p3, p4, p5, p6, \
         patch.object(collector.query_page_mapping_engine, "evaluate", wraps=collector.query_page_mapping_engine.evaluate) as spy_qp:
        collector.collect("https://example.com/")

    # When browser DOM collapses (<1500 vs static >3000), collector falls back to static_on_page
    qp_call_on_page = spy_qp.call_args.kwargs["on_page"]
    assert qp_call_on_page is static_on_page
    assert qp_call_on_page.title == "Real Static Page"


# ---------------------------------------------------------------------------
# 5. Scoring Formula Invariance
# ---------------------------------------------------------------------------


def test_phase1_preserves_3_and_4_engine_scoring_formulas():
    collector = EvidenceCollector()
    html = (
        "<html><head>"
        "<title>Precision Calibration Services — Accredited Testing Lab</title>"
        "<meta name='description' content='NABL and ISO/IEC 17025 accredited calibration and mechanical testing services across India with certified accuracy.' />"
        "</head><body><h1>Precision Calibration Services</h1>"
        "<img src='/probe.webp' alt='Calibration Probe' /></body></html>"
    )
    on_page = OnPageEvidence(
        url="https://example.com/",
        status_code=200,
        title="Precision Calibration Services — Accredited Testing Lab",
        title_length=55,
        meta_description="NABL and ISO/IEC 17025 accredited calibration and mechanical testing services across India with certified accuracy.",
        meta_desc_length=115,
        h1_count=1,
        h1_text=["Precision Calibration Services"],
        total_images=1,
        images_with_alt=1,
        response_headers={"content-type": "text/html"},
        engine_source="crawl4ai_browser_dom",
    )
    browser_res = EngineResult(
        engine_name="browser_engine",
        status="success",
        on_page=on_page,
        schema_data=SchemaEvidence(detected_types=["Organization"]),
        raw_html=html,
    )
    p1, p2, p3, p4, p5, p6 = _mock_core_engines(collector, seo_on_page=on_page, seo_html=html, browser_res=browser_res)
    with p1, p2, p3, p4, p5, p6:
        results = collector.collect("https://example.com/")

    synth = IntelligenceSynthesizer()
    report_4 = synth.synthesize("https://example.com/", results)
    assert report_4.score_formula_mode == "4_engine"
    expected_4 = round(
        report_4.technical_health_score * 0.35
        + report_4.geo_readiness_score * 0.30
        + report_4.trust_score * 0.20
        + report_4.performance_score * 0.15
    )
    assert report_4.overall_health_score == expected_4

    results["performance_engine"] = EngineResult(
        engine_name="performance_engine",
        status="success",
        performance=PerformanceEvidence(source="unavailable", overall_performance_score=0),
    )
    report_3 = synth.synthesize("https://example.com/", results)
    assert report_3.score_formula_mode == "3_engine"
    expected_3 = round(
        report_3.technical_health_score * 0.44
        + report_3.geo_readiness_score * 0.37
        + report_3.trust_score * 0.19
    )
    assert report_3.overall_health_score == expected_3
