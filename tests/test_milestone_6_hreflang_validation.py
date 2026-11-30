"""
Comprehensive deterministic synthetic fixture & integration tests for Milestone 6:
HreflangValidationAnalyzer — HTML, HTTP Link headers, XML Sitemaps & Sitemap Indexes,
Language/Region & x-default validation, Pairwise Reciprocal links, Canonical/Indexability conflicts,
and CLI / MCP / JSON / Markdown / Formula Invariance verification.
"""
from __future__ import annotations

import asyncio
import json
from typing import Dict, List, Optional
from unittest.mock import patch

import httpx
from click.testing import CliRunner

from rankintel.analyzers.hreflang_analyzer import (
    HreflangValidationAnalyzer,
    validate_hreflang_code,
    validate_hreflang_url,
)
from rankintel.cli import audit as cli_audit
from rankintel.intelligence.synthesizer import IntelligenceSynthesizer
from rankintel.mcp.server import rankintel_audit
from rankintel.models.schema import (
    CrawlConfig,
    CrawlRecord,
    CrawlStatus,
    EngineResult,
    GeoAeoEvidence,
    HreflangClusterClassification,
    HreflangFindingCode,
    HreflangSourceMethod,
    HreflangValidationStatus,
    OnPageEvidence,
    PerformanceEvidence,
    RedirectChainRecord,
    RedirectChainStatus,
    RobotsEvidence,
    SchemaEvidence,
    SiteCrawlResult,
    SitemapHreflangAnnotation,
    SitemapReconciliationSummary,
    SitemapUrlRecord,
)
from rankintel.crawler.deep_crawler import AsyncDeepCrawler
from rankintel.reporters.json_reporter import JsonReporter
from rankintel.reporters.markdown import MarkdownReporter
from rankintel.sitemaps.fetcher import SitemapFetcher
from rankintel.sitemaps.parser import SitemapParser


def _html(
    *,
    lang: Optional[str] = "en",
    title: str = "Example Page",
    h1: str = "Example Heading",
    canonical: Optional[str] = None,
    meta_robots: Optional[str] = None,
    head_links: Optional[List[str]] = None,
    body_links: Optional[List[str]] = None,
    body_text: str = "Accredited industrial services.",
) -> str:
    lang_attr = f' lang="{lang}"' if lang else ""
    canon_tag = f'<link rel="canonical" href="{canonical}" />' if canonical else ""
    robots_tag = f'<meta name="robots" content="{meta_robots}" />' if meta_robots else ""
    hl_head = "\n".join(head_links or [])
    hl_body = "\n".join(body_links or [])
    return (
        f"<!doctype html><html{lang_attr}><head><title>{title}</title>{canon_tag}{robots_tag}{hl_head}</head>"
        f"<body><main><h1>{h1}</h1><p>{body_text}</p>{hl_body}</main></body></html>"
    )


def _rec(
    url: str,
    *,
    html: str = "",
    status_code: int = 200,
    crawl_status: CrawlStatus = CrawlStatus.FETCHED,
    headers: Optional[Dict] = None,
    redirect_url: Optional[str] = None,
) -> CrawlRecord:
    default_hdrs = {"content-type": "text/html"} if (crawl_status == CrawlStatus.FETCHED and headers is None) else (headers or {})
    return CrawlRecord(
        url=url,
        normalized_url=url.rstrip("/") or url,
        identity_url=url.rstrip("/") or url,
        crawl_status=crawl_status,
        depth=0,
        status_code=status_code,
        raw_html=html,
        response_headers=default_hdrs,
        redirect_url=redirect_url,
    )


# ---------------------------------------------------------------------------
# Language, Region, x-default & URL Syntax Validation
# ---------------------------------------------------------------------------


def test_01_language_region_and_x_default_validation():
    """Validate ISO 639-1, ISO 3166-1 Alpha-2, case-insensitivity, and error detection."""
    assert validate_hreflang_code("en")[:4] == (True, "en", "en", None)
    assert validate_hreflang_code("EN-in")[:4] == (True, "en-IN", "en", "IN")
    assert validate_hreflang_code("de-DE")[:4] == (True, "de-DE", "de", "DE")
    assert validate_hreflang_code("hi")[:4] == (True, "hi", "hi", None)
    assert validate_hreflang_code("zh-Hans")[:4] == (True, "zh-Hans", "zh", None)
    assert validate_hreflang_code("X-DEFAULT")[:5] == (True, "x-default", None, None, True)

    # Invalid language code
    ok, _, _, _, _, code, _ = validate_hreflang_code("xx")
    assert not ok and code == HreflangFindingCode.INVALID_LANGUAGE_CODE

    # Invalid region code (UK instead of GB, ZZ)
    ok, _, _, _, _, code, _ = validate_hreflang_code("en-UK")
    assert not ok and code == HreflangFindingCode.INVALID_REGION_CODE
    ok, _, _, _, _, code, _ = validate_hreflang_code("en-ZZ")
    assert not ok and code == HreflangFindingCode.INVALID_REGION_CODE

    # Region without language
    ok, _, _, _, _, code, _ = validate_hreflang_code("-US")
    assert not ok and code == HreflangFindingCode.MALFORMED_LOCALE_SYNTAX
    ok, _, _, _, _, code, _ = validate_hreflang_code("US")
    assert not ok and code == HreflangFindingCode.INVALID_LANGUAGE_CODE

    # Malformed separators
    ok, _, _, _, _, code, _ = validate_hreflang_code("en_US")
    assert not ok and code == HreflangFindingCode.MALFORMED_LOCALE_SYNTAX

    # Invalid x-default variants
    ok, _, _, _, _, code, _ = validate_hreflang_code("x-default-US")
    assert not ok and code == HreflangFindingCode.INVALID_X_DEFAULT


def test_02_url_syntax_relative_protocol_relative_and_absolute():
    """Validate fully qualified URL requirement vs relative/protocol-relative URLs."""
    ok, res, _, _ = validate_hreflang_url("https://example.com/hi", "https://example.com/en")
    assert ok and res == "https://example.com/hi"

    ok, res, _, err = validate_hreflang_url("/hi", "https://example.com/en")
    assert not ok and res == "https://example.com/hi" and "Relative" in (err or "")

    ok, res, _, err = validate_hreflang_url("//example.com/hi", "https://example.com/en")
    assert not ok and res == "https://example.com/hi" and "Protocol-relative" in (err or "")


# ---------------------------------------------------------------------------
# Clusters: Single-language, Multilingual, Regional English, Cross-Domain
# ---------------------------------------------------------------------------


def test_03_valid_multilingual_and_regional_english_clusters():
    """Valid multilingual cluster (en, hi, de + x-default) & regional English variants pass cleanly."""
    links_ml = [
        '<link rel="alternate" hreflang="en" href="https://example.com/en" />',
        '<link rel="alternate" hreflang="hi" href="https://example.com/hi" />',
        '<link rel="alternate" hreflang="de" href="https://example.com/de" />',
        '<link rel="alternate" hreflang="x-default" href="https://example.com/en" />',
        '<link rel="alternate" type="application/rss+xml" href="https://example.com/feed.xml" />',  # Must NOT be mistaken for hreflang
    ]
    crawl_ml = SiteCrawlResult(crawl_records=[
        _rec("https://example.com/en", html=_html(lang="en", canonical="https://example.com/en", head_links=links_ml)),
        _rec("https://example.com/hi", html=_html(lang="hi", canonical="https://example.com/hi", head_links=links_ml)),
        _rec("https://example.com/de", html=_html(lang="de", canonical="https://example.com/de", head_links=links_ml)),
    ])
    ev_ml = HreflangValidationAnalyzer.analyze_site(crawl_ml)
    assert ev_ml.status == HreflangValidationStatus.SUCCESS
    assert ev_ml.classification == HreflangClusterClassification.CONFIRMED_HREFLANG_CLUSTER
    assert ev_ml.has_x_default is True
    assert ev_ml.missing_return_links_count == 0
    assert ev_ml.valid_mutual_pairs_count == 6
    assert len(ev_ml.findings) == 0

    # Regional English variants (en-US, en-GB, en-IN)
    links_reg = [
        '<link rel="alternate" hreflang="en-US" href="https://example.com/us" />',
        '<link rel="alternate" hreflang="en-GB" href="https://example.com/uk" />',
        '<link rel="alternate" hreflang="en-IN" href="https://example.com/in" />',
    ]
    crawl_reg = SiteCrawlResult(crawl_records=[
        _rec("https://example.com/us", html=_html(lang="en-US", canonical="https://example.com/us", head_links=links_reg)),
        _rec("https://example.com/uk", html=_html(lang="en-GB", canonical="https://example.com/uk", head_links=links_reg)),
        _rec("https://example.com/in", html=_html(lang="en-IN", canonical="https://example.com/in", head_links=links_reg)),
    ])
    ev_reg = HreflangValidationAnalyzer.analyze_site(crawl_reg)
    assert ev_reg.status == HreflangValidationStatus.SUCCESS
    assert set(ev_reg.locales_observed) == {"en-GB", "en-IN", "en-US"}
    assert len(ev_reg.findings) == 0


def test_04_valid_cross_domain_and_uncrawled_external_alternates():
    """Cross-domain alternates: valid when crawled mutually; UNVERIFIED (not error) when external is uncrawled."""
    links_xdom = [
        '<link rel="alternate" hreflang="en" href="https://example.com/" />',
        '<link rel="alternate" hreflang="de-DE" href="https://example.de/" />',
    ]
    # Both crawled
    crawl_both = SiteCrawlResult(crawl_records=[
        _rec("https://example.com/", html=_html(lang="en", head_links=links_xdom)),
        _rec("https://example.de/", html=_html(lang="de", head_links=links_xdom)),
    ])
    ev_both = HreflangValidationAnalyzer.analyze_site(crawl_both)
    assert ev_both.status == HreflangValidationStatus.SUCCESS
    assert ev_both.valid_mutual_pairs_count == 2
    assert len(ev_both.findings) == 0

    # External uncrawled
    crawl_one = SiteCrawlResult(crawl_records=[
        _rec("https://example.com/", html=_html(lang="en", head_links=links_xdom)),
    ])
    ev_one = HreflangValidationAnalyzer.analyze_site(crawl_one)
    assert ev_one.status == HreflangValidationStatus.PARTIAL
    assert ev_one.unverified_targets_count == 1
    assert any(f.code == HreflangFindingCode.UNVERIFIED_ALTERNATE_TARGET and f.severity == "INFO" for f in ev_one.findings)
    assert not any(f.severity == "HIGH" for f in ev_one.findings)


# ---------------------------------------------------------------------------
# Self-reference, Pairwise Reciprocal, Duplicates, Conflicts, Outside Head
# ---------------------------------------------------------------------------


def test_05_missing_self_ref_missing_return_and_partial_cluster_preservation():
    """Missing self-ref, missing return link on C, while preserving valid mutual pair A<->B."""
    links_a = [
        '<link rel="alternate" hreflang="en" href="https://example.com/a" />',
        '<link rel="alternate" hreflang="hi" href="https://example.com/b" />',
        '<link rel="alternate" hreflang="fr" href="https://example.com/c" />',
    ]
    links_b = [
        '<link rel="alternate" hreflang="en" href="https://example.com/a" />',
        '<link rel="alternate" hreflang="hi" href="https://example.com/b" />',
    ]
    links_c = [
        # Missing self-ref to /c and missing return link to /a
        '<link rel="alternate" hreflang="hi" href="https://example.com/b" />',
    ]
    crawl = SiteCrawlResult(crawl_records=[
        _rec("https://example.com/a", html=_html(lang="en", head_links=links_a)),
        _rec("https://example.com/b", html=_html(lang="hi", head_links=links_b)),
        _rec("https://example.com/c", html=_html(lang="fr", head_links=links_c)),
    ])
    ev = HreflangValidationAnalyzer.analyze_site(crawl)
    assert ev.valid_mutual_pairs_count == 2  # A->B and B->A preserved!
    assert ev.missing_return_links_count == 2  # A->C and C->B missing returns
    codes = {f.code for f in ev.findings}
    assert HreflangFindingCode.MISSING_SELF_REFERENCE in codes
    assert HreflangFindingCode.MISSING_RETURN_LINK in codes


def test_06_duplicate_conflicting_outside_head_and_relative_url():
    """Detect duplicate locale, conflicting mapping, outside-<head> placement, and relative URL."""
    bad_links = [
        '<link rel="alternate" hreflang="en" href="https://example.com/en" />',
        '<link rel="alternate" hreflang="en" href="https://example.com/en" />',  # duplicate
        '<link rel="alternate" hreflang="hi" href="https://example.com/hi-1" />',
        '<link rel="alternate" hreflang="hi" href="https://example.com/hi-2" />',  # conflicting
        '<link rel="alternate" hreflang="fr" href="/fr" />',  # relative
    ]
    body_hl = ['<link rel="alternate" hreflang="de" href="https://example.com/de" />']
    crawl = SiteCrawlResult(crawl_records=[
        _rec("https://example.com/en", html=_html(lang="en", head_links=bad_links, body_links=body_hl)),
    ])
    ev = HreflangValidationAnalyzer.analyze_site(crawl)
    codes = {f.code for f in ev.findings}
    assert HreflangFindingCode.DUPLICATE_LOCALE in codes
    assert HreflangFindingCode.CONFLICTING_ALTERNATE_MAPPING in codes
    assert HreflangFindingCode.INVALID_ALTERNATE_URL in codes
    assert HreflangFindingCode.ANNOTATION_OUTSIDE_HEAD in codes


# ---------------------------------------------------------------------------
# Alternate Integrity: Redirect, Noindex, Blocked, Canonical Language Conflict
# ---------------------------------------------------------------------------


def test_07_redirect_noindex_blocked_and_canonical_language_conflict():
    """Detect redirecting, noindex, blocked alternates and cross-language canonical conflicts."""
    links_en = [
        '<link rel="alternate" hreflang="en" href="https://example.com/en" />',
        '<link rel="alternate" hreflang="hi" href="https://example.com/hi-old" />',
        '<link rel="alternate" hreflang="fr" href="https://example.com/fr" />',
        '<link rel="alternate" hreflang="de" href="https://example.com/de" />',
        '<link rel="alternate" hreflang="es" href="https://example.com/es" />',
    ]
    crawl = SiteCrawlResult(
        crawl_records=[
            _rec("https://example.com/en", html=_html(lang="en", canonical="https://example.com/en", head_links=links_en)),
            _rec("https://example.com/hi-old", status_code=301, crawl_status=CrawlStatus.REDIRECTED, redirect_url="https://example.com/hi"),
            _rec("https://example.com/fr", html=_html(lang="fr", meta_robots="noindex", head_links=links_en)),
            _rec("https://example.com/de", status_code=0, crawl_status=CrawlStatus.BLOCKED, headers={}),
            # /es canonicalizes to English page /en -> CANONICAL_LANGUAGE_CONFLICT
            _rec("https://example.com/es", html=_html(lang="es", canonical="https://example.com/en", head_links=links_en)),
        ],
        redirect_chains={
            "https://example.com/hi-old": RedirectChainRecord(
                initial_url="https://example.com/hi-old",
                final_url="https://example.com/hi",
                total_hops=1,
                status=RedirectChainStatus.RESOLVED,
            )
        },
    )
    ev = HreflangValidationAnalyzer.analyze_site(crawl)
    codes = {f.code for f in ev.findings}
    assert HreflangFindingCode.ALTERNATE_REDIRECT in codes
    assert HreflangFindingCode.ALTERNATE_NOINDEX in codes
    assert HreflangFindingCode.CANONICAL_LANGUAGE_CONFLICT in codes
    en_pe = next(p for p in ev.page_evidences if p.url == "https://example.com/en")
    de_target = next(t for t in en_pe.targets if t.hreflang == "de")
    assert de_target.reachability_status == "BLOCKED"


# ---------------------------------------------------------------------------
# HTTP Link Headers, XML Sitemap, Sitemap Index & Cross-Method Disagreements
# ---------------------------------------------------------------------------


def test_08_http_link_header_parsing_and_unavailable_headers():
    """Parse multiple HTTP Link header entries and preserve UNAVAILABLE when headers missing."""
    hdrs_en = {
        "content-type": "text/html",
        "Link": '<https://example.com/en>; rel="alternate"; hreflang="en", <https://example.com/hi>; rel="alternate"; hreflang="hi"',
    }
    hdrs_hi = {
        "content-type": "text/html",
        "link": [
            '<https://example.com/en>; rel="alternate"; hreflang="en"',
            '<https://example.com/hi>; rel="alternate"; hreflang="hi"',
        ],
    }
    crawl = SiteCrawlResult(crawl_records=[
        _rec("https://example.com/en", html=_html(lang="en"), headers=hdrs_en),
        _rec("https://example.com/hi", html=_html(lang="hi"), headers=hdrs_hi),
    ])
    ev = HreflangValidationAnalyzer.analyze_site(crawl)
    assert ev.status == HreflangValidationStatus.SUCCESS
    assert HreflangSourceMethod.HTTP_HEADER in ev.methods_observed
    assert ev.valid_mutual_pairs_count == 2

    # Headers unavailable on single-page evaluation
    ev_unav = HreflangValidationAnalyzer.evaluate_page(
        "https://example.com/en",
        raw_html=_html(lang="en"),
        response_headers={},
    )
    assert ev_unav.pages_with_headers_unavailable == 1
    assert ev_unav.unavailable_items


def test_09_xml_sitemap_and_sitemap_index_with_xhtml_links():
    """Parse xhtml:link hreflang from XML sitemaps and sitemap indexes via AsyncDeepCrawler."""
    index_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <sitemap><loc>https://example.com/sitemap-en.xml</loc></sitemap>
    </sitemapindex>"""
    urlset_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
            xmlns:xhtml="http://www.w3.org/1999/xhtml">
      <url>
        <loc>https://example.com/en</loc>
        <xhtml:link rel="alternate" hreflang="en" href="https://example.com/en" />
        <xhtml:link rel="alternate" hreflang="hi" href="https://example.com/hi" />
      </url>
      <url>
        <loc>https://example.com/hi</loc>
        <xhtml:link rel="alternate" hreflang="en" href="https://example.com/en" />
        <xhtml:link rel="alternate" hreflang="hi" href="https://example.com/hi" />
      </url>
    </urlset>"""

    def handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if u == "https://example.com/sitemap.xml":
            return httpx.Response(200, content=index_xml, headers={"content-type": "application/xml"})
        if u == "https://example.com/sitemap-en.xml":
            return httpx.Response(200, content=urlset_xml, headers={"content-type": "application/xml"})
        if u in ("https://example.com/en", "https://example.com/hi"):
            return httpx.Response(200, text=_html(lang="en" if u.endswith("/en") else "hi"), headers={"content-type": "text/html"})
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(handler)
    fetcher = SitemapFetcher(transport=transport)
    docs, s_urls = fetcher.fetch_sitemaps_sync(["https://example.com/sitemap.xml"])
    assert len(docs) == 2
    assert len(s_urls["https://example.com/en"].hreflang_links) == 2

    cfg = CrawlConfig(max_pages=5, enable_sitemap_analysis=True, respect_robots_txt=False, enable_browser_rendering=False)
    crawler = AsyncDeepCrawler(config=cfg, transport=transport)
    crawl_res = asyncio.run(crawler.crawl("https://example.com/en"))
    assert crawl_res.hreflang_intelligence is not None
    assert crawl_res.hreflang_intelligence.status == HreflangValidationStatus.SUCCESS
    assert HreflangSourceMethod.XML_SITEMAP in crawl_res.hreflang_intelligence.methods_observed
    assert crawl_res.hreflang_intelligence.valid_mutual_pairs_count == 2


def test_10_html_sitemap_and_http_header_disagreements():
    """Detect conflicts between HTML vs XML Sitemap and HTTP Link header vs HTML."""
    html_links = [
        '<link rel="alternate" hreflang="en" href="https://example.com/en" />',
        '<link rel="alternate" hreflang="hi" href="https://example.com/hi-html" />',
    ]
    hdrs = {
        "content-type": "text/html",
        "Link": '<https://example.com/en>; rel="alternate"; hreflang="en", <https://example.com/hi-hdr>; rel="alternate"; hreflang="hi"',
    }
    sm_summary = SitemapReconciliationSummary(
        sitemap_urls={
            "https://example.com/en": SitemapUrlRecord(
                loc="https://example.com/en",
                identity_url="https://example.com/en",
                source_sitemap="https://example.com/sitemap.xml",
                hreflang_links=[
                    SitemapHreflangAnnotation(hreflang="en", href="https://example.com/en"),
                    SitemapHreflangAnnotation(hreflang="hi", href="https://example.com/hi-sitemap"),
                ],
            )
        }
    )
    crawl = SiteCrawlResult(
        crawl_records=[_rec("https://example.com/en", html=_html(lang="en", head_links=html_links), headers=hdrs)],
        sitemap_reconciliation=sm_summary,
    )
    ev = HreflangValidationAnalyzer.analyze_site(crawl)
    codes = {f.code for f in ev.findings}
    assert HreflangFindingCode.SITEMAP_HTML_DISAGREEMENT in codes
    assert HreflangFindingCode.HTTP_HTML_DISAGREEMENT in codes


# ---------------------------------------------------------------------------
# Regional City Pages Distinction, Single-Language Site, Insufficient Evidence
# ---------------------------------------------------------------------------


def test_11_city_pages_not_grouped_and_single_language_site_not_applicable():
    """Nagpur & Raipur same-language city pages must NOT trigger hreflang defects."""
    crawl = SiteCrawlResult(crawl_records=[
        _rec("https://www.sunrisecertifications.com/", html=_html(lang="en", title="Sunrise Testing")),
        _rec("https://www.sunrisecertifications.com/locations/nagpur", html=_html(lang="en", title="Calibration Lab in Nagpur")),
        _rec("https://www.sunrisecertifications.com/locations/raipur", html=_html(lang="en", title="Calibration Lab in Raipur")),
    ])
    ev = HreflangValidationAnalyzer.analyze_site(crawl)
    assert ev.status == HreflangValidationStatus.NOT_APPLICABLE
    assert ev.classification == HreflangClusterClassification.SINGLE_LANGUAGE_SITE
    assert len(ev.findings) == 0


def test_12_insufficient_evidence_when_no_html_or_records():
    """Empty crawl or missing HTML returns INSUFFICIENT_EVIDENCE without crashing."""
    ev_page = HreflangValidationAnalyzer.evaluate_page("https://example.com/", raw_html=None, response_headers=None)
    assert ev_page.status == HreflangValidationStatus.INSUFFICIENT_EVIDENCE

    ev_site = HreflangValidationAnalyzer.analyze_site(SiteCrawlResult())
    assert ev_site.status == HreflangValidationStatus.INSUFFICIENT_EVIDENCE


# ---------------------------------------------------------------------------
# JSON, Markdown, CLI, MCP Parity & Formula Invariance
# ---------------------------------------------------------------------------


def test_13_json_markdown_cli_mcp_parity_and_formula_invariance(tmp_path):
    """Verify full output parity and zero score alteration across all reporters and entrypoints."""
    bad_links = [
        '<link rel="alternate" hreflang="en" href="https://example.com/" />',
        '<link rel="alternate" hreflang="en-UK" href="https://example.com/uk" />',
    ]
    base_engines = {
        "advertools_seo": EngineResult(
            engine_name="advertools_seo",
            status="success",
            on_page=OnPageEvidence(url="https://example.com/", status_code=200, title="Example", title_length=7, h1_count=1, h1_text=["Example"], meta_description="Valid meta description text.", meta_desc_length=28, response_headers={"content-type": "text/html"}),
            robots=RobotsEvidence(found=True),
            schema_data=SchemaEvidence(detected_types=["Organization"], has_organization=True),
            raw_html=_html(lang="en", head_links=bad_links),
        ),
        "rankintel_geo": EngineResult(engine_name="rankintel_geo", status="success", geo_aeo=GeoAeoEvidence(overall_citability_score=60, llms_txt_found=True)),
        "performance_engine": EngineResult(engine_name="performance_engine", status="success", performance=PerformanceEvidence(overall_performance_score=80, source="local_probe", ttfb_ms=200.0)),
    }
    with_hl = dict(base_engines)
    with_hl["hreflang_validation_analyzer"] = EngineResult(
        engine_name="hreflang_validation_analyzer",
        status="success",
        hreflang_validation=HreflangValidationAnalyzer.evaluate_page(
            "https://example.com/",
            raw_html=_html(lang="en", head_links=bad_links),
            response_headers={"content-type": "text/html"},
        ),
    )

    synth = IntelligenceSynthesizer()
    r_base = synth.synthesize("https://example.com/", base_engines)
    r_hl = synth.synthesize("https://example.com/", with_hl)

    # Strict formula invariance
    assert r_hl.overall_health_score == r_base.overall_health_score
    assert r_hl.technical_health_score == r_base.technical_health_score
    assert r_hl.geo_readiness_score == r_base.geo_readiness_score
    assert r_hl.trust_score == r_base.trust_score
    assert r_hl.performance_score == r_base.performance_score

    md = MarkdownReporter.render(r_hl)
    assert "HREFLANG & INTERNATIONALIZATION VALIDATION" in md
    assert "INVALID_REGION_CODE" in md

    js = json.loads(JsonReporter.render_audit(r_hl))
    assert js["unified_hreflang"]["status"] == "PARTIAL"
    assert any(f["code"] == "INVALID_REGION_CODE" for f in js["unified_hreflang"]["findings"])

    # MCP parity
    with patch("rankintel.mcp.server.EvidenceCollector") as mock_col_cls:
        mock_col = mock_col_cls.return_value
        mock_col.collect.return_value = with_hl
        mcp_out = rankintel_audit("https://example.com/")
        assert mcp_out["hreflang_summary"]["status"] == "PARTIAL"
        assert mcp_out["hreflang_summary"]["findings_count"] >= 1

    # CLI parity
    runner = CliRunner()
    with patch("rankintel.cli.EvidenceCollector") as mock_cli_col_cls:
        mock_cli_col = mock_cli_col_cls.return_value
        mock_cli_col.collect.return_value = with_hl
        res = runner.invoke(cli_audit, ["https://example.com/", "--output-dir", str(tmp_path), "--format", "json"])
        assert res.exit_code == 0
        cli_json, _ = json.JSONDecoder().raw_decode(res.output.lstrip())
        assert cli_json["unified_hreflang"]["status"] == "PARTIAL"
