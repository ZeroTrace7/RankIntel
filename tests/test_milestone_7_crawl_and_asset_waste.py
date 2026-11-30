"""
Comprehensive deterministic tests for RankIntel Milestone 7:
- CrawlEfficiencyAnalyzer
- AssetWasteAnalyzer
- PlaywrightLabCwvFallback all_assets / cache header / initiator telemetry
- Pipeline integration (CrawlFrontier, ProvenanceTagger, IntelligenceSynthesizer,
  MarkdownReporter, JsonReporter, MCP server, and strict formula invariance).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from rankintel.analyzers.asset_waste_analyzer import AssetWasteAnalyzer
from rankintel.analyzers.crawl_efficiency_analyzer import CrawlEfficiencyAnalyzer
from rankintel.crawler.frontier import CrawlFrontier
from rankintel.crawler.normalizer import UrlNormalizer
from rankintel.evidence.provenance import ProvenanceTagger
from rankintel.intelligence.synthesizer import IntelligenceSynthesizer
from rankintel.models.schema import (
    AssetWasteThresholds,
    CanonicalChainRecord,
    CanonicalChainStatus,
    CrawlConfig,
    CrawlEfficiencyThresholds,
    CrawlRecord,
    CrawlStatus,
    EngineResult,
    GeoAeoEvidence,
    LabAssetSummary,
    LabLcpAttribution,
    LabMeasurementStatus,
    Milestone7Status,
    OnPageEvidence,
    PerformanceEvidence,
    PlaywrightLabViewportEvidence,
    RedirectChainRecord,
    RobotsEvidence,
    SchemaEvidence,
    SiteCrawlResult,
    SitemapReconciliationSummary,
    SitemapUrlRecord,
)
from rankintel.reporters.json_reporter import JsonReporter
from rankintel.reporters.markdown import MarkdownReporter


def _make_record(
    url: str,
    status_code: int = 200,
    depth: int = 0,
    canonical_url: str | None = None,
    redirect_url: str | None = None,
    meta_robots: str | None = None,
    discovered_links: List[str] | None = None,
    discovery_source: str = "internal_link",
    raw_html: str | None = None,
    crawl_status: CrawlStatus | None = None,
) -> CrawlRecord:
    norm_u = UrlNormalizer.normalize_for_crawl(url) or url
    id_u = UrlNormalizer.get_url_identity(url) or norm_u
    c_status = crawl_status or (
        CrawlStatus.BLOCKED
        if status_code in (403, 429)
        else (CrawlStatus.REDIRECTED if 300 <= status_code < 400 else CrawlStatus.FETCHED)
    )
    html = raw_html
    if html is None and (canonical_url or meta_robots or discovered_links):
        head_bits: List[str] = []
        if canonical_url:
            head_bits.append(f'<link rel="canonical" href="{canonical_url}" />')
        if meta_robots:
            head_bits.append(f'<meta name="robots" content="{meta_robots}" />')
        body_bits = [f'<a href="{lnk}">{lnk}</a>' for lnk in (discovered_links or [])]
        html = f"<html><head>{''.join(head_bits)}</head><body>{''.join(body_bits)}</body></html>"
    return CrawlRecord(
        url=url,
        normalized_url=norm_u,
        identity_url=id_u,
        crawl_status=c_status,
        depth=depth,
        discovery_source=discovery_source,
        status_code=status_code,
        redirect_url=redirect_url,
        discovered_links=discovered_links or [],
        raw_html=html,
    )


def _make_perf_evidence(
    url: str,
    assets: List[LabAssetSummary],
    total_bytes: int | None = None,
    lcp_url: str | None = None,
    waf_blocked: bool = False,
    status: LabMeasurementStatus = LabMeasurementStatus.SUCCESS,
) -> PerformanceEvidence:
    vp = PlaywrightLabViewportEvidence(
        status=status,
        observed_at="2026-12-01T00:00:00Z",
        url=url,
        final_url=url,
        http_status=403 if waf_blocked else 200,
        waf_blocked=waf_blocked,
        is_mobile=True,
        viewport_width=390,
        viewport_height=844,
        cache_state="cold_fresh_context",
        throttling_profile="none (unthrottled_local_network_and_cpu)",
        total_transfer_bytes=total_bytes,
        document_transfer_bytes=20_000 if not waf_blocked else None,
        resource_count=len(assets),
        largest_assets=assets[:10],
        all_assets=assets,
        lcp_attribution=LabLcpAttribution(resource_url=lcp_url) if lcp_url else None,
        limitations=["WAF blocked"] if waf_blocked else [],
    )
    return PerformanceEvidence(
        overall_performance_score=85,
        source="playwright_lab",
        playwright_lab_mobile=vp,
    )


# ==============================================================================
# Objective A: CrawlEfficiencyAnalyzer Tests
# ==============================================================================


class TestCrawlEfficiencyAnalyzer:
    def test_none_and_empty_site_crawl_returns_insufficient_evidence(self) -> None:
        ev_none = CrawlEfficiencyAnalyzer.analyze_site(None)
        assert ev_none.status == Milestone7Status.INSUFFICIENT_EVIDENCE
        assert ev_none.unknowns

        empty = SiteCrawlResult(completeness_status="UNKNOWN")
        ev_empty = CrawlEfficiencyAnalyzer.analyze_site(empty)
        assert ev_empty.status == Milestone7Status.INSUFFICIENT_EVIDENCE

    def test_blocked_crawl_returns_blocked_status(self) -> None:
        sc = SiteCrawlResult(
            completeness_status="BLOCKED",
            pages_discovered=1,
            pages_crawled=1,
            pages_blocked=1,
            crawl_records=[
                _make_record("https://example.com/", status_code=403, discovery_source="seed")
            ],
        )
        ev = CrawlEfficiencyAnalyzer.analyze_site(sc)
        assert ev.status == Milestone7Status.BLOCKED
        assert ev.pages_fetched_success == 0
        assert ev.pages_blocked_or_unavailable == 1

    def test_url_normalization_variants_and_meaningful_query_params(self) -> None:
        links = [
            "https://example.com/services/?utm_source=google&fbclid=abc",
            "https://example.com/services",
            "https://example.com/services/#pricing",
            "http://example.com/about",
            "https://www.example.com/about",
            "https://example.com/catalog?page=2",
            "https://example.com/catalog?page=3",
        ]
        sc = SiteCrawlResult(
            completeness_status="CRAWL_COMPLETE",
            pages_discovered=5,
            pages_crawled=5,
            raw_link_encounters=12,
            pages_duplicate=4,
            crawl_records=[
                _make_record("https://example.com/", depth=0, discovery_source="seed", discovered_links=links),
                _make_record(
                    "https://example.com/services/",
                    depth=1,
                    canonical_url="https://example.com/services-canonical/",
                ),
                _make_record(
                    "https://example.com/old-page",
                    status_code=301,
                    depth=1,
                    redirect_url="https://example.com/services/",
                ),
                _make_record("https://example.com/catalog?page=2", depth=1),
                _make_record("https://example.com/catalog?page=3", depth=1),
            ],
            redirect_chains={
                "https://example.com/old-page": RedirectChainRecord(
                    initial_url="https://example.com/old-page",
                    final_url="https://example.com/services/",
                    total_hops=1,
                )
            },
            canonical_chains={
                "https://example.com/services/": CanonicalChainRecord(
                    source_url="https://example.com/services/",
                    declared_canonical="https://example.com/services-canonical/",
                    final_canonical="https://example.com/services-canonical/",
                    status=CanonicalChainStatus.RESOLVED,
                )
            },
        )
        ev = CrawlEfficiencyAnalyzer.analyze_site(sc)
        un = ev.url_normalization
        assert un.tracking_parameter_variants
        assert un.trailing_slash_variants
        assert un.fragment_only_variants
        assert un.http_https_variants
        assert un.apex_www_variants
        assert un.canonical_aliases
        assert un.redirect_aliases
        # Meaningful pagination params MUST stay distinct and never be stripped
        assert "https://example.com/catalog?page=2" in un.meaningful_query_param_urls
        assert "https://example.com/catalog?page=3" in un.meaningful_query_param_urls
        assert un.duplicate_discovery_ratio > 0

    def test_orphan_detection_gated_on_crawl_completeness(self) -> None:
        recs = [
            _make_record("https://example.com/", depth=0, discovery_source="seed", discovered_links=["https://example.com/a"]),
            _make_record("https://example.com/a", depth=1, discovered_links=["https://example.com/"]),
            _make_record("https://example.com/orphan-page", depth=1, discovery_source="sitemap"),
        ]
        # Incomplete crawl -> NEVER confirmed orphan
        incomplete = SiteCrawlResult(
            completeness_status="PARTIAL",
            pages_discovered=4,
            pages_crawled=3,
            remaining_frontier=1,
            sitemap_only_urls=1,
            crawl_records=recs,
            sitemap_reconciliation=SitemapReconciliationSummary(
                total_unique_sitemap_urls=1,
                sitemap_urls={
                    "https://example.com/orphan-page": SitemapUrlRecord(
                        loc="https://example.com/orphan-page",
                        identity_url="https://example.com/orphan-page",
                        source_sitemap="https://example.com/sitemap.xml",
                    )
                },
            ),
        )
        ev_inc = CrawlEfficiencyAnalyzer.analyze_site(incomplete)
        assert ev_inc.status == Milestone7Status.PARTIAL
        assert ev_inc.orphan_evidence.crawl_complete is False
        assert ev_inc.orphan_evidence.confirmed_orphan_urls == []
        assert "https://example.com/orphan-page" in ev_inc.orphan_evidence.potential_orphan_incomplete_crawl_urls
        assert any(f.code == "CE_POTENTIAL_ORPHAN_INCOMPLETE_CRAWL" for f in ev_inc.findings)

        # Complete crawl -> confirmed orphan
        complete = incomplete.model_copy(deep=True)
        complete.completeness_status = "CRAWL_COMPLETE"
        complete.remaining_frontier = 0
        complete.pages_discovered = 3
        ev_comp = CrawlEfficiencyAnalyzer.analyze_site(complete)
        assert ev_comp.status == Milestone7Status.SUCCESS
        assert ev_comp.orphan_evidence.crawl_complete is True
        assert "https://example.com/orphan-page" in ev_comp.orphan_evidence.confirmed_orphan_urls
        assert any(f.code == "CE_CONFIRMED_ORPHAN_PAGES" for f in ev_comp.findings)

    def test_depth_dead_ends_template_vs_contextual_and_sitemap_reconciliation(self) -> None:
        recs = [
            _make_record(
                "https://example.com/",
                depth=0,
                discovery_source="seed",
                raw_html='<header><a href="/services">S</a></header><main><a href="/guide">G</a></main>',
                discovered_links=["https://example.com/services", "https://example.com/guide"],
            ),
            _make_record(
                "https://example.com/services",
                depth=1,
                discovered_links=["https://example.com/services/sub1"],
            ),
            _make_record(
                "https://example.com/services/sub1",
                depth=2,
                discovered_links=["https://example.com/services/sub2"],
            ),
            _make_record(
                "https://example.com/services/sub2",
                depth=3,
                discovered_links=[],  # Dead end page
            ),
            _make_record(
                "https://example.com/guide",
                depth=1,
                meta_robots="noindex, follow",
                discovered_links=[],
            ),
        ]
        sc = SiteCrawlResult(
            completeness_status="CRAWL_COMPLETE",
            pages_discovered=5,
            pages_crawled=5,
            crawl_records=recs,
            sitemap_reconciliation=SitemapReconciliationSummary(
                total_sitemap_urls_discovered=3,
                total_unique_sitemap_urls=2,
                sitemap_urls={
                    "https://example.com/": SitemapUrlRecord(
                        loc="https://example.com/",
                        identity_url="https://example.com/",
                        source_sitemap="https://example.com/sitemap.xml",
                    ),
                    "https://example.com/guide": SitemapUrlRecord(
                        loc="https://example.com/guide",
                        identity_url="https://example.com/guide",
                        source_sitemap="https://example.com/sitemap.xml",
                    ),
                },
            ),
        )
        thresholds = CrawlEfficiencyThresholds(excessive_depth_threshold=2)
        ev = CrawlEfficiencyAnalyzer.analyze_site(sc, thresholds=thresholds)
        assert ev.depth_distribution.homepage_depth == 0
        assert ev.depth_distribution.max_observed_depth == 3
        assert "https://example.com/services/sub2" in ev.depth_distribution.excessive_depth_urls
        assert "https://example.com/services/sub2" in ev.link_graph_evidence.dead_end_urls
        assert ev.link_graph_evidence.template_repeated_links_count >= 1
        assert ev.link_graph_evidence.contextual_links_count >= 1
        assert "https://example.com/guide" in ev.sitemap_reconciliation.sitemap_noindex_urls
        assert ev.sitemap_reconciliation.sitemap_duplicate_declarations
        assert "https://example.com/services" in ev.sitemap_reconciliation.indexable_crawled_missing_from_sitemap_urls
        assert "crawl_completion_rate" in ev.formula_definitions

    def test_single_page_fallback_scope_and_limitations(self) -> None:
        html = """
        <html><head><link rel="canonical" href="https://example.com/services" /></head>
        <body>
            <nav><a href="/about">About</a></nav>
            <main><a href="/pricing?utm_source=nav#top">Pricing</a><a href="/catalog?page=2">Page 2</a></main>
        </body></html>
        """
        ev = CrawlEfficiencyAnalyzer.evaluate_page("https://example.com/services?utm_medium=cpc", raw_html=html)
        assert ev.status == Milestone7Status.PARTIAL
        assert ev.scope == "single_page"
        assert ev.link_graph_evidence.template_repeated_links_count == 1
        assert ev.link_graph_evidence.contextual_links_count == 2
        assert ev.url_normalization.tracking_parameter_variants
        assert "https://example.com/catalog?page=2" in ev.url_normalization.meaningful_query_param_urls
        assert ev.unknowns


# ==============================================================================
# Objective B: AssetWasteAnalyzer Tests
# ==============================================================================


class TestAssetWasteAnalyzer:
    def test_unavailable_and_waf_blocked_states(self) -> None:
        unav = AssetWasteAnalyzer.evaluate_page("https://example.com/")
        assert unav.status == Milestone7Status.UNAVAILABLE
        assert unav.unused_resource_coverage_status == "UNAVAILABLE_UNUSED_RESOURCE_COVERAGE"

        blocked_perf = _make_perf_evidence("https://example.com/", [], waf_blocked=True, status=LabMeasurementStatus.BLOCKED)
        blocked = AssetWasteAnalyzer.evaluate_page("https://example.com/", performance=blocked_perf)
        assert blocked.status == Milestone7Status.BLOCKED

    def test_separates_wire_encoded_decoded_bytes_and_detects_waste(self) -> None:
        assets = [
            LabAssetSummary(
                url="https://example.com/",
                resource_type="document",
                transfer_bytes=12_000,
                encoded_body_bytes=11_500,
                decoded_body_bytes=45_000,
                status_code=200,
                mime_type="text/html",
                measurement_method="cdp_network_transfer",
                cache_control="no-cache",
            ),
            LabAssetSummary(
                url="https://example.com/hero.jpg",
                resource_type="image",
                transfer_bytes=420_000,
                encoded_body_bytes=419_500,
                decoded_body_bytes=419_500,
                status_code=200,
                mime_type="image/jpeg",
                measurement_method="cdp_network_transfer",
                cache_control="public, max-age=600",
            ),
            LabAssetSummary(
                url="https://example.com/app.js",
                resource_type="script",
                transfer_bytes=310_000,
                encoded_body_bytes=309_500,
                decoded_body_bytes=310_000,  # Uncompressed!
                status_code=200,
                mime_type="application/javascript",
                measurement_method="cdp_network_transfer",
                render_blocking_status="blocking",
                request_count=2,  # Duplicate request!
                is_critical=True,
            ),
            LabAssetSummary(
                url="https://example.com/missing.css",
                resource_type="stylesheet",
                transfer_bytes=500,
                status_code=404,
                mime_type="text/html",
                measurement_method="cdp_network_transfer",
            ),
        ]
        perf = _make_perf_evidence("https://example.com/", assets, total_bytes=742_500, lcp_url="https://example.com/hero.jpg")
        ev = AssetWasteAnalyzer.evaluate_page("https://example.com/", performance=perf)
        assert ev.status == Milestone7Status.SUCCESS
        assert ev.total_transfer_bytes == 742_500
        assert ev.total_encoded_body_bytes == 740_500
        assert ev.total_decoded_body_bytes == 774_500
        assert ev.lcp_resource_url == "https://example.com/hero.jpg"
        assert ev.lcp_resource_bytes == 420_000
        assert ev.unused_resource_coverage_status == "UNAVAILABLE_UNUSED_RESOURCE_COVERAGE"

        codes = {f.code for f in ev.findings}
        assert "AW_OVERSIZED_INDIVIDUAL_ASSETS" in codes
        assert "AW_MISSING_TEXT_COMPRESSION" in codes
        assert "AW_DUPLICATE_URL_REQUESTS" in codes
        assert "AW_SUBOPTIMAL_STATIC_ASSET_CACHE_HEADERS" in codes
        assert "AW_FAILED_SUBRESOURCES" in codes
        assert "AW_RENDER_BLOCKING_RESOURCES" in codes

        app_res = next(r for r in ev.resources if r.url.endswith("/app.js"))
        assert app_res.cache_status == "MISSING_CACHE_HEADERS"
        hero_res = next(r for r in ev.resources if r.url.endswith("/hero.jpg"))
        assert hero_res.cache_status == "SHORT_TTL"
        assert "cold_fresh_context" in ev.measurement_conditions

    def test_content_hash_vs_filename_only_duplicate_guardrail(self) -> None:
        assets = [
            LabAssetSummary(
                url="https://example.com/a/logo.png",
                resource_type="image",
                transfer_bytes=20_000,
                status_code=200,
                measurement_method="cdp_network_transfer",
                cache_control="max-age=31536000",
                content_sha256="sha-identical-111",
            ),
            LabAssetSummary(
                url="https://example.com/b/logo.png",
                resource_type="image",
                transfer_bytes=20_000,
                status_code=200,
                measurement_method="cdp_network_transfer",
                cache_control="max-age=31536000",
                content_sha256="sha-identical-111",
            ),
            LabAssetSummary(
                url="https://example.com/v1/bundle.js?v=1",
                resource_type="script",
                transfer_bytes=50_000,
                status_code=200,
                measurement_method="cdp_network_transfer",
                cache_control="max-age=31536000",
                content_sha256="sha-v1-aaa",
            ),
            LabAssetSummary(
                url="https://example.com/v1/bundle.js?v=2",
                resource_type="script",
                transfer_bytes=55_000,
                status_code=200,
                measurement_method="cdp_network_transfer",
                cache_control="max-age=31536000",
                content_sha256="sha-v2-bbb",
            ),
        ]
        perf = _make_perf_evidence("https://example.com/", assets, total_bytes=145_000)
        ev = AssetWasteAnalyzer.evaluate_page("https://example.com/", performance=perf)
        assert len(ev.duplicate_content_hash_groups) == 1
        assert ev.duplicate_content_hash_groups[0]["content_sha256"] == "sha-identical-111"
        assert ev.heuristic_query_variant_groups == []

    def test_static_html_dom_fallback_is_partial_and_never_fabricates_bytes(self) -> None:
        html = """
        <html><head>
            <link rel="stylesheet" href="/styles.css" />
            <script src="/blocking.js"></script>
            <script src="/async.js" defer></script>
        </head><body>
            <img src="/banner.jpg" />
        </body></html>
        """
        ev = AssetWasteAnalyzer.evaluate_page("https://example.com/", raw_html=html)
        assert ev.status == Milestone7Status.PARTIAL
        assert ev.measurement_source == "static_html_dom_only"
        assert ev.total_transfer_bytes is None
        assert ev.unique_resources_count == 4
        assert any(r.url.endswith("/blocking.js") and r.is_render_blocking is True for r in ev.resources)
        assert any(r.url.endswith("/async.js") and r.is_render_blocking is False for r in ev.resources)

    def test_cross_page_aggregation_never_double_counts_shared_assets(self) -> None:
        shared_js = LabAssetSummary(
            url="https://example.com/_next/static/shared.js",
            resource_type="script",
            transfer_bytes=120_000,
            encoded_body_bytes=120_000,
            decoded_body_bytes=380_000,
            status_code=200,
            measurement_method="cdp_network_transfer",
            cache_control="public, max-age=31536000, immutable",
        )
        uncacheable_css = LabAssetSummary(
            url="https://example.com/shared.css",
            resource_type="stylesheet",
            transfer_bytes=30_000,
            status_code=200,
            measurement_method="cdp_network_transfer",
            cache_control="no-store",
        )
        p1 = _make_perf_evidence("https://example.com/", [shared_js, uncacheable_css], total_bytes=150_000)
        p2 = _make_perf_evidence("https://example.com/about", [shared_js, uncacheable_css], total_bytes=150_000)
        p3 = _make_perf_evidence("https://example.com/services", [shared_js, uncacheable_css], total_bytes=150_000)

        sc = SiteCrawlResult(
            completeness_status="CRAWL_COMPLETE",
            pages_discovered=3,
            pages_crawled=3,
            crawl_records=[
                _make_record("https://example.com/", depth=0, discovery_source="seed"),
                _make_record("https://example.com/about", depth=1),
                _make_record("https://example.com/services", depth=1),
            ],
        )
        ev = AssetWasteAnalyzer.analyze_site(
            sc,
            performance_by_url={
                "https://example.com/": p1,
                "https://example.com/about": p2,
                "https://example.com/services": p3,
            },
        )
        assert ev.scope == "site"
        assert ev.cross_page_summary is not None
        cps = ev.cross_page_summary
        assert cps.routes_evaluated == 3
        assert cps.shared_assets_count == 2
        assert cps.unique_shared_download_bytes == 150_000
        assert cps.theoretical_repeat_visit_cacheable_bytes == 240_000


# ==============================================================================
# Pipeline Integration, Reporting & Formula Invariance Tests
# ==============================================================================


class TestMilestone7IntegrationAndInvariance:
    def test_crawl_frontier_build_result_populates_milestone_7(self) -> None:
        frontier = CrawlFrontier(base_url="https://example.com/", config=CrawlConfig(max_pages=10, enable_sitemap_analysis=False))
        rec_root = _make_record(
            "https://example.com/",
            depth=0,
            discovery_source="seed",
            discovered_links=["https://example.com/about"],
            raw_html='<html><body><script src="/app.js"></script><a href="/about">About</a></body></html>',
        )
        rec_about = _make_record(
            "https://example.com/about",
            depth=1,
            discovered_links=["https://example.com/"],
            raw_html='<html><body><script src="/app.js"></script><a href="/">Home</a></body></html>',
        )
        frontier.records[rec_root.identity_url] = rec_root
        frontier.records[rec_about.identity_url] = rec_about
        sc = frontier.build_result(duration_sec=0.2)
        assert sc.crawl_efficiency_intelligence is not None
        assert sc.crawl_efficiency_intelligence.status == Milestone7Status.SUCCESS
        assert sc.asset_waste_intelligence is not None
        assert sc.asset_waste_intelligence.cross_page_summary is not None
        assert sc.asset_waste_intelligence.cross_page_summary.shared_assets_count == 1

    def test_sunrise_representative_fixture_and_formula_invariance(self) -> None:
        sunrise_assets = [
            LabAssetSummary(
                url="https://www.sunrisecertifications.com/",
                resource_type="document",
                transfer_bytes=18_242,
                encoded_body_bytes=18_000,
                decoded_body_bytes=82_000,
                status_code=200,
                mime_type="text/html",
                measurement_method="cdp_network_transfer",
                cache_control="public, max-age=0, must-revalidate",
            ),
            LabAssetSummary(
                url="https://www.sunrisecertifications.com/_next/static/chunks/framework.js",
                resource_type="script",
                transfer_bytes=146_000,
                encoded_body_bytes=146_000,
                decoded_body_bytes=450_000,
                status_code=200,
                mime_type="application/javascript",
                measurement_method="cdp_network_transfer",
                cache_control="public, max-age=31536000, immutable",
            ),
            LabAssetSummary(
                url="https://www.sunrisecertifications.com/images/hero-cert.webp",
                resource_type="image",
                transfer_bytes=460_000,
                encoded_body_bytes=460_000,
                decoded_body_bytes=460_000,
                status_code=200,
                mime_type="image/webp",
                measurement_method="cdp_network_transfer",
                cache_control="public, max-age=86400",
            ),
        ]
        perf = _make_perf_evidence(
            "https://www.sunrisecertifications.com/",
            sunrise_assets,
            total_bytes=624_242,
            lcp_url="https://www.sunrisecertifications.com/images/hero-cert.webp",
        )
        base_engines: Dict[str, EngineResult] = {
            "seo_engine": EngineResult(
                engine_name="seo_engine",
                on_page=OnPageEvidence(
                    url="https://www.sunrisecertifications.com/",
                    status_code=200,
                    title="BIS, ISI, TEC & WPC Certification Consultants in India | Sunrise Certifications",
                    title_length=77,
                    meta_description="Trusted compliance consulting.",
                    meta_desc_length=30,
                    h1_count=1,
                    canonical_url="https://www.sunrisecertifications.com/",
                    word_count=900,
                ),
                robots=RobotsEvidence(robots_txt_exists=True, allows_googlebot=True),
                schema_data=SchemaEvidence(has_organization=True, detected_types=["Organization"]),
            ),
            "geo_engine": EngineResult(
                engine_name="geo_engine",
                geo_aeo=GeoAeoEvidence(geo_score=78, citations_found=3, stats_found=5),
            ),
            "performance_engine": EngineResult(
                engine_name="performance_engine",
                performance=perf,
            ),
        }

        synthesizer = IntelligenceSynthesizer()
        baseline = synthesizer.synthesize("https://www.sunrisecertifications.com/", base_engines)

        sc = SiteCrawlResult(
            completeness_status="CRAWL_COMPLETE",
            pages_discovered=3,
            pages_crawled=3,
            crawl_records=[
                _make_record(
                    "https://www.sunrisecertifications.com/",
                    depth=0,
                    discovery_source="seed",
                    discovered_links=[
                        "https://www.sunrisecertifications.com/services/calibration",
                        "https://www.sunrisecertifications.com/consultancy/bis-isi-certification",
                    ],
                ),
                _make_record(
                    "https://www.sunrisecertifications.com/services/calibration",
                    depth=1,
                    raw_html='<html><body><script src="/_next/static/chunks/framework.js"></script><a href="/">Home</a></body></html>',
                    discovered_links=["https://www.sunrisecertifications.com/"],
                ),
                _make_record(
                    "https://www.sunrisecertifications.com/consultancy/bis-isi-certification",
                    depth=1,
                    raw_html='<html><body><script src="/_next/static/chunks/framework.js"></script><a href="/">Home</a></body></html>',
                    discovered_links=["https://www.sunrisecertifications.com/"],
                ),
            ],
        )

        ce_ev = CrawlEfficiencyAnalyzer.analyze_site(sc)
        aw_ev = AssetWasteAnalyzer.analyze_site(sc, root_performance=perf)

        enriched_engines = dict(base_engines)
        enriched_engines["crawl_efficiency_analyzer"] = EngineResult(
            engine_name="crawl_efficiency_analyzer",
            crawl_efficiency=ce_ev,
        )
        enriched_engines["asset_waste_analyzer"] = EngineResult(
            engine_name="asset_waste_analyzer",
            asset_waste=aw_ev,
        )
        enriched = synthesizer.synthesize("https://www.sunrisecertifications.com/", enriched_engines)
        enriched.site_crawl = sc

        assert enriched.overall_health_score == baseline.overall_health_score
        assert enriched.technical_health_score == baseline.technical_health_score
        assert enriched.geo_readiness_score == baseline.geo_readiness_score
        assert enriched.trust_score == baseline.trust_score
        assert enriched.performance_score == baseline.performance_score
        assert enriched.score_formula_mode == baseline.score_formula_mode

        prov_engines = {t.engine for t in enriched.provenance}
        assert "crawl_efficiency_analyzer" in prov_engines
        assert "asset_waste_analyzer" in prov_engines

        assert aw_ev.cross_page_summary is not None
        assert aw_ev.cross_page_summary.routes_evaluated == 3
        assert aw_ev.cross_page_summary.shared_assets_count >= 1
        assert ce_ev.orphan_evidence.confirmed_orphan_urls == []

        md = MarkdownReporter.render(enriched)
        assert "## 🕸️ CRAWL EFFICIENCY INTELLIGENCE" in md
        assert "## 📦 ASSET WASTE INTELLIGENCE" in md
        assert "UNAVAILABLE_UNUSED_RESOURCE_COVERAGE" in md

        js = json.loads(JsonReporter.render_audit(enriched))
        assert js["unified_crawl_efficiency"]["status"] == "SUCCESS"
        assert js["unified_asset_waste"]["scope"] == "site"

    def test_mcp_audit_includes_milestone_7_fields(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from rankintel.mcp import server as mcp_server

        assets = [
            LabAssetSummary(
                url="https://example.com/app.js",
                resource_type="script",
                transfer_bytes=50_000,
                status_code=200,
                measurement_method="cdp_network_transfer",
                cache_control="max-age=3600",
            )
        ]
        perf = _make_perf_evidence("https://example.com/", assets, total_bytes=50_000)

        class _FakeCollector:
            def collect(self, url: str, **kwargs: Any) -> Dict[str, EngineResult]:
                return {
                    "seo_engine": EngineResult(
                        engine_name="seo_engine",
                        on_page=OnPageEvidence(url=url, status_code=200, title="Example Title", canonical_url=url),
                        robots=RobotsEvidence(robots_txt_exists=True, allows_googlebot=True),
                        schema_data=SchemaEvidence(),
                    ),
                    "geo_engine": EngineResult(engine_name="geo_engine", geo_aeo=GeoAeoEvidence(geo_score=50)),
                    "performance_engine": EngineResult(engine_name="performance_engine", performance=perf),
                    "crawl_efficiency_analyzer": EngineResult(
                        engine_name="crawl_efficiency_analyzer",
                        crawl_efficiency=CrawlEfficiencyAnalyzer.evaluate_page(url, raw_html="<html><body><a href='/a'>A</a></body></html>"),
                    ),
                    "asset_waste_analyzer": EngineResult(
                        engine_name="asset_waste_analyzer",
                        asset_waste=AssetWasteAnalyzer.evaluate_page(url, performance=perf),
                    ),
                }

        monkeypatch.setattr(mcp_server, "EvidenceCollector", lambda **kw: _FakeCollector())
        out = mcp_server.rankintel_audit("https://example.com/", deep_crawl=False)
        assert out["crawl_efficiency_summary"] is not None
        assert out["crawl_efficiency_summary"]["scope"] == "single_page"
        assert out["asset_waste_summary"] is not None
        assert out["asset_waste_summary"]["total_transfer_bytes"] == 50_000
        assert out["crawl_efficiency_intelligence"] is not None
        assert out["asset_waste_intelligence"] is not None
