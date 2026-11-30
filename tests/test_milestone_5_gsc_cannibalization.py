"""
Comprehensive deterministic tests for Milestone 5:
GscQueryCannibalizationAnalyzer, SearchConsoleProvider hardening,
and full CLI / MCP / JSON / Markdown / Synthesizer integration.

NOTE: All GSC datasets in this file are explicitly labelled SYNTHETIC FIXTURES
for deterministic verification and never represent live Sunrise or competitor GSC data.
"""
from __future__ import annotations

import json
from typing import Dict, List, Optional
from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from rankintel.analyzers.gsc_cannibalization_analyzer import (
    GscQueryCannibalizationAnalyzer,
    normalize_gsc_query,
)
from rankintel.cli import audit as cli_audit
from rankintel.intelligence.synthesizer import IntelligenceSynthesizer
from rankintel.mcp.server import rankintel_audit
from rankintel.models.schema import (
    CrawlRecord,
    CrawlStatus,
    EngineResult,
    GeoAeoEvidence,
    GscCannibalizationStatus,
    GscQueryCannibalizationClassification,
    GscQueryCannibalizationThresholds,
    GscQueryPagePerformance,
    GscRetrievalMetadata,
    GscSearchAnalyticsDataset,
    HostCanonicalMatrixEvidence,
    HostCanonicalStatus,
    OnPageEvidence,
    PerformanceEvidence,
    RedirectChainRecord,
    RedirectChainStatus,
    RobotsEvidence,
    SchemaEvidence,
    SiteCrawlResult,
)
from rankintel.providers.search_console import SearchConsoleProvider
from rankintel.reporters.json_reporter import JsonReporter
from rankintel.reporters.markdown import MarkdownReporter


def _make_html(
    *,
    title: str,
    h1: str,
    meta_desc: str = "",
    canonical: Optional[str] = None,
    meta_robots: Optional[str] = None,
    body: str = "Accredited testing and calibration services.",
) -> str:
    canon = f'<link rel="canonical" href="{canonical}" />' if canonical else ""
    robots = f'<meta name="robots" content="{meta_robots}" />' if meta_robots else ""
    desc = f'<meta name="description" content="{meta_desc}" />' if meta_desc else ""
    return (
        f"<!doctype html><html><head><title>{title}</title>{desc}{canon}{robots}</head>"
        f"<body><main><h1>{h1}</h1><p>{body}</p></main></body></html>"
    )


def _make_record(
    url: str,
    *,
    html: str = "",
    status_code: int = 200,
    crawl_status: CrawlStatus = CrawlStatus.FETCHED,
    redirect_url: Optional[str] = None,
) -> CrawlRecord:
    return CrawlRecord(
        url=url,
        normalized_url=url.rstrip("/") or url,
        identity_url=url.rstrip("/") or url,
        crawl_status=crawl_status,
        depth=0,
        status_code=status_code,
        raw_html=html,
        redirect_url=redirect_url,
    )


def _synthetic_dataset(
    rows: List[GscQueryPagePerformance],
    *,
    property_url: str = "https://www.example.com/",
    start_date: str = "2026-10-01",
    end_date: str = "2026-10-28",
    status: GscCannibalizationStatus = GscCannibalizationStatus.AVAILABLE,
    data_state: str = "final",
    search_type: str = "web",
    pagination_completed: bool = True,
    truncated: bool = False,
    prop_summary: Optional[Dict[str, Dict]] = None,
    prop_summary_impressions: int = 0,
) -> GscSearchAnalyticsDataset:
    page_imp = sum(r.impressions for r in rows)
    page_clicks = sum(r.clicks for r in rows)
    cov = round(page_imp / prop_summary_impressions, 4) if prop_summary_impressions > 0 else None
    anon_imp = (prop_summary_impressions - page_imp) if prop_summary_impressions > page_imp else None

    meta = GscRetrievalMetadata(
        property_url=property_url,
        start_date=start_date,
        end_date=end_date,
        search_type=search_type,
        data_state=data_state,
        pages_fetched=1,
        returned_rows=len(rows),
        pagination_completed=pagination_completed,
        response_truncated_or_partial=truncated,
        property_query_summary_rows=len(prop_summary or {}),
        property_query_summary_total_impressions=prop_summary_impressions,
        page_query_total_impressions=page_imp,
        page_query_total_clicks=page_clicks,
        impression_coverage_ratio=cov,
        anonymized_or_unattributed_impressions=anon_imp,
        query_page_detail_completeness=(
            "PARTIAL_OR_TRUNCATED" if truncated else (
                "ANONYMIZED_OR_DIMENSION_LOSS" if (cov is not None and cov < 0.99) else "COMPLETE_WITHIN_API_LIMITS"
            )
        ),
        known_api_limitations=["SYNTHETIC_FIXTURE: GSC privacy anonymization may omit low-volume rows."],
    )
    return GscSearchAnalyticsDataset(
        status=status,
        rows=rows,
        property_query_summary=prop_summary or {},
        retrieval_metadata=meta,
    )


def _row(
    query: str,
    page: str,
    *,
    clicks: int = 0,
    impressions: int = 0,
    position: Optional[float] = 5.0,
    ctr: Optional[float] = None,
) -> GscQueryPagePerformance:
    eff_ctr = ctr if ctr is not None else (clicks / impressions if impressions > 0 else 0.0)
    return GscQueryPagePerformance(
        raw_query=query,
        normalized_query=normalize_gsc_query(query),
        raw_page_url=page,
        normalized_page_url=page,
        clicks=clicks,
        impressions=impressions,
        ctr=eff_ctr,
        position=position,
        date_range_start="2026-10-01",
        date_range_end="2026-10-28",
        search_type="web",
        data_state="final",
    )


# ---------------------------------------------------------------------------
# 1-11: Core Classification & Normalization Synthetic Fixture Tests
# ---------------------------------------------------------------------------


def test_01_single_query_single_url():
    """Synthetic fixture 1: One query and one URL -> SINGLE_CANONICAL_PAGE."""
    ds = _synthetic_dataset([_row("nabl calibration lab", "https://www.example.com/calibration", clicks=12, impressions=120, position=2.1)])
    crawl = SiteCrawlResult(crawl_records=[
        _make_record("https://www.example.com/calibration", html=_make_html(title="NABL Calibration Lab", h1="NABL Calibration Lab"))
    ])
    ev = GscQueryCannibalizationAnalyzer.analyze(ds, site_crawl=crawl, target_url="https://www.example.com/")
    assert ev.status == GscCannibalizationStatus.AVAILABLE
    assert ev.total_queries_evaluated == 1
    assert ev.multi_page_queries_count == 0
    assert ev.findings[0].classification == GscQueryCannibalizationClassification.SINGLE_CANONICAL_PAGE
    assert ev.findings[0].distinct_canonical_candidate_pages == 1
    assert ev.findings[0].temporal_comparison.temporal_resolution_status == "INSUFFICIENT_EVIDENCE"


def test_02_legitimate_regional_urls_not_cannibalization():
    """Synthetic fixture 2: Nagpur vs Raipur calibration pages sharing broad query -> NORMAL_MULTI_PAGE_VISIBILITY."""
    ds = _synthetic_dataset([
        _row("calibration services", "https://www.example.com/calibration-nagpur", clicks=15, impressions=110, position=4.2),
        _row("calibration services", "https://www.example.com/calibration-raipur", clicks=12, impressions=95, position=4.8),
    ])
    crawl = SiteCrawlResult(crawl_records=[
        _make_record(
            "https://www.example.com/calibration-nagpur",
            html=_make_html(
                title="Calibration Services in Nagpur | ISO/IEC 17025 Lab",
                h1="NABL Calibration Services in Nagpur",
                body="Industrial thermal and pressure calibration services in Nagpur, Maharashtra.",
            ),
        ),
        _make_record(
            "https://www.example.com/calibration-raipur",
            html=_make_html(
                title="Calibration Services in Raipur | ISO/IEC 17025 Lab",
                h1="NABL Calibration Services in Raipur",
                body="Industrial thermal and pressure calibration services in Raipur, Chhattisgarh.",
            ),
        ),
    ])
    ev = GscQueryCannibalizationAnalyzer.analyze(ds, site_crawl=crawl, target_url="https://www.example.com/")
    f = ev.findings[0]
    assert f.classification == GscQueryCannibalizationClassification.NORMAL_MULTI_PAGE_VISIBILITY
    assert f.supporting_metadata_evidence["distinct_regional_positioning"] is True
    assert f.distinct_canonical_candidate_pages == 2


def test_03_overlapping_intent_urls_flagged():
    """Synthetic fixture 3: Multiple URLs with genuinely overlapping intent -> LIKELY_INTENT_OVERLAP."""
    ds = _synthetic_dataset([
        _row("bis isi certification consultancy", "https://www.example.com/bis-certification", clicks=10, impressions=140, position=6.2),
        _row("bis isi certification consultancy", "https://www.example.com/isi-bis-consultancy", clicks=9, impressions=130, position=6.5),
    ])
    crawl = SiteCrawlResult(crawl_records=[
        _make_record(
            "https://www.example.com/bis-certification",
            html=_make_html(
                title="BIS ISI Certification Consultancy Services",
                h1="BIS ISI Certification Consultancy",
                meta_desc="End-to-end BIS ISI certification consultancy for manufacturers.",
                body="We provide BIS ISI certification consultancy, product testing coordination, and licensing documentation.",
            ),
        ),
        _make_record(
            "https://www.example.com/isi-bis-consultancy",
            html=_make_html(
                title="ISI BIS Certification Consultancy Experts",
                h1="BIS ISI Certification Consultancy",
                meta_desc="Complete BIS ISI certification consultancy for factory licensing.",
                body="We provide BIS ISI certification consultancy, product testing coordination, and licensing support.",
            ),
        ),
    ])
    ev = GscQueryCannibalizationAnalyzer.analyze(ds, site_crawl=crawl, target_url="https://www.example.com/")
    f = ev.findings[0]
    assert f.classification == GscQueryCannibalizationClassification.LIKELY_INTENT_OVERLAP
    assert f.severity == "HIGH"
    assert f.supporting_metadata_evidence["strong_intent_overlap"] is True


def test_04_one_dominant_page_and_secondary_page():
    """Synthetic fixture 4: One dominant page (90%) + minor secondary page (10%) -> NORMAL_MULTI_PAGE_VISIBILITY."""
    ds = _synthetic_dataset([
        _row("mechanical testing laboratory", "https://www.example.com/mechanical-testing", clicks=45, impressions=450, position=2.0),
        _row("mechanical testing laboratory", "https://www.example.com/about-equipment", clicks=2, impressions=50, position=9.4),
    ])
    crawl = SiteCrawlResult(crawl_records=[
        _make_record("https://www.example.com/mechanical-testing", html=_make_html(title="Mechanical Testing Laboratory", h1="Mechanical Testing")),
        _make_record("https://www.example.com/about-equipment", html=_make_html(title="Lab Equipment Overview", h1="Testing Equipment")),
    ])
    ev = GscQueryCannibalizationAnalyzer.analyze(ds, site_crawl=crawl, target_url="https://www.example.com/")
    f = ev.findings[0]
    assert f.classification == GscQueryCannibalizationClassification.NORMAL_MULTI_PAGE_VISIBILITY
    assert f.dominant_page == "https://www.example.com/mechanical-testing"


def test_05_balanced_impressions_without_metadata_is_potential_competition():
    """Synthetic fixture 5: Balanced impressions across 2 URLs without crawled metadata -> POTENTIAL_QUERY_COMPETITION."""
    ds = _synthetic_dataset([
        _row("chemical testing services", "https://www.example.com/chem-a", clicks=10, impressions=105, position=5.1),
        _row("chemical testing services", "https://www.example.com/chem-b", clicks=9, impressions=95, position=5.3),
    ])
    ev = GscQueryCannibalizationAnalyzer.analyze(ds, target_url="https://www.example.com/")
    f = ev.findings[0]
    assert f.classification == GscQueryCannibalizationClassification.POTENTIAL_QUERY_COMPETITION
    assert f.dominant_page is None
    assert f.unknowns  # Discloses missing on-page metadata


def test_06_temporal_url_dominance_shift():
    """Synthetic fixture 6: Period A dominant URL shifts in Period B -> POSSIBLE_URL_DOMINANCE_SHIFT."""
    period_a = _synthetic_dataset(
        [
            _row("soil testing services", "https://www.example.com/soil-old", clicks=20, impressions=200, position=3.1),
            _row("soil testing services", "https://www.example.com/soil-new", clicks=3, impressions=40, position=8.2),
        ],
        start_date="2026-09-01",
        end_date="2026-09-28",
    )
    period_b = _synthetic_dataset(
        [
            _row("soil testing services", "https://www.example.com/soil-old", clicks=4, impressions=45, position=7.9),
            _row("soil testing services", "https://www.example.com/soil-new", clicks=25, impressions=220, position=2.8),
        ],
        start_date="2026-10-01",
        end_date="2026-10-28",
    )
    ev = GscQueryCannibalizationAnalyzer.analyze(
        period_b,
        comparison_dataset=period_a,
        target_url="https://www.example.com/",
    )
    f = ev.findings[0]
    assert f.classification == GscQueryCannibalizationClassification.POSSIBLE_URL_DOMINANCE_SHIFT
    assert f.temporal_comparison is not None
    assert f.temporal_comparison.temporal_resolution_status == "COMPARED"
    assert f.temporal_comparison.dominant_page_shifted is True
    assert f.temporal_comparison.period_a_dominant_url == "https://www.example.com/soil-old"
    assert f.temporal_comparison.period_b_dominant_url == "https://www.example.com/soil-new"
    assert f.temporal_comparison.persistence_classification == "TEMPORARY_OR_SHIFTING"


def test_07_low_impression_evidence_and_configurable_thresholds():
    """Synthetic fixture 7: Low-impression query -> INSUFFICIENT_EVIDENCE; configurable threshold updates classification."""
    ds = _synthetic_dataset([
        _row("rare specialty calibration", "https://www.example.com/p1", clicks=0, impressions=4, position=14.0),
        _row("rare specialty calibration", "https://www.example.com/p2", clicks=0, impressions=4, position=15.0),
    ])
    ev_default = GscQueryCannibalizationAnalyzer.analyze(ds, target_url="https://www.example.com/")
    assert ev_default.findings[0].classification == GscQueryCannibalizationClassification.INSUFFICIENT_EVIDENCE

    custom_thresh = GscQueryCannibalizationThresholds(min_query_impressions=5)
    ev_custom = GscQueryCannibalizationAnalyzer.analyze(ds, target_url="https://www.example.com/", thresholds=custom_thresh)
    assert ev_custom.findings[0].classification == GscQueryCannibalizationClassification.POTENTIAL_QUERY_COMPETITION


def test_08_zero_click_and_09_missing_position_values():
    """Synthetic fixtures 8 & 9: Zero-click queries and missing position values handled cleanly."""
    ds = _synthetic_dataset([
        _row("ndt testing inspection", "https://www.example.com/ndt-1", clicks=0, impressions=60, position=None),
        _row("ndt testing inspection", "https://www.example.com/ndt-2", clicks=0, impressions=40, position=None),
    ])
    ev = GscQueryCannibalizationAnalyzer.analyze(ds, target_url="https://www.example.com/")
    f = ev.findings[0]
    assert f.total_clicks == 0
    assert f.overall_ctr == 0.0
    assert f.weighted_average_position is None
    assert all(d.click_share == 0.0 and d.average_position is None for d in f.page_distributions)


def test_10_canonical_and_host_aliases_collapsed():
    """Synthetic fixture 10: HTTP/HTTPS, apex/www, and canonicalized aliases collapse to 1 canonical page."""
    ds = _synthetic_dataset([
        _row("water testing lab", "http://example.com/water-testing", clicks=3, impressions=30, position=4.0),
        _row("water testing lab", "https://www.example.com/water-testing/", clicks=10, impressions=100, position=3.2),
        _row("water testing lab", "https://www.example.com/water-testing?utm_source=test", clicks=1, impressions=15, position=3.5),
        _row("water testing lab", "https://www.example.com/water-alias", clicks=2, impressions=25, position=4.8),
    ])
    crawl = SiteCrawlResult(crawl_records=[
        _make_record(
            "https://www.example.com/water-testing",
            html=_make_html(title="Water Testing Lab", h1="Water Testing", canonical="https://www.example.com/water-testing"),
        ),
        _make_record(
            "https://www.example.com/water-alias",
            html=_make_html(title="Water Testing Alias", h1="Water Testing", canonical="https://www.example.com/water-testing"),
        ),
    ])
    hc = HostCanonicalMatrixEvidence(
        status=HostCanonicalStatus.SUCCESS,
        canonical_host="www.example.com",
        canonical_url="https://www.example.com/",
    )
    ev = GscQueryCannibalizationAnalyzer.analyze(
        ds,
        target_url="https://www.example.com/",
        site_crawl=crawl,
        host_canonical=hc,
    )
    f = ev.findings[0]
    assert f.distinct_canonical_candidate_pages == 1
    assert f.classification == GscQueryCannibalizationClassification.SINGLE_CANONICAL_PAGE
    assert len(f.affected_urls) == 4
    assert len(f.excluded_non_competing_urls) == 1  # /water-alias canonicalized elsewhere


def test_11_redirected_and_noindex_pages_excluded():
    """Synthetic fixture 11: Redirected and noindex URLs excluded from competing-page counts."""
    ds = _synthetic_dataset([
        _row("steel testing", "https://www.example.com/steel-testing", clicks=20, impressions=150, position=2.5),
        _row("steel testing", "https://www.example.com/old-steel-page", clicks=5, impressions=60, position=4.1),
        _row("steel testing", "https://www.example.com/draft-steel", clicks=2, impressions=40, position=7.2),
    ])
    crawl = SiteCrawlResult(
        crawl_records=[
            _make_record("https://www.example.com/steel-testing", html=_make_html(title="Steel Testing", h1="Steel Testing")),
            _make_record("https://www.example.com/old-steel-page", status_code=301, crawl_status=CrawlStatus.REDIRECTED, redirect_url="https://www.example.com/steel-testing"),
            _make_record("https://www.example.com/draft-steel", html=_make_html(title="Draft Steel", h1="Draft", meta_robots="noindex, follow")),
        ],
        redirect_chains={
            "https://www.example.com/old-steel-page": RedirectChainRecord(
                initial_url="https://www.example.com/old-steel-page",
                final_url="https://www.example.com/steel-testing",
                total_hops=1,
                status=RedirectChainStatus.RESOLVED,
            )
        },
    )
    ev = GscQueryCannibalizationAnalyzer.analyze(ds, site_crawl=crawl, target_url="https://www.example.com/")
    f = ev.findings[0]
    assert f.distinct_canonical_candidate_pages == 1
    assert len(f.excluded_non_competing_urls) == 2
    assert f.classification == GscQueryCannibalizationClassification.SINGLE_CANONICAL_PAGE


def test_query_normalization_never_merges_distinct_queries():
    """Verify conservative query normalization keeps distinct queries separate."""
    assert normalize_gsc_query("  BIS   Certification  ") == "bis certification"
    ds = _synthetic_dataset([
        _row("Calibration Lab Nagpur", "https://www.example.com/nagpur", clicks=5, impressions=50),
        _row("  calibration  lab   nagpur ", "https://www.example.com/nagpur", clicks=3, impressions=30),
        _row("Calibration Lab Raipur", "https://www.example.com/raipur", clicks=4, impressions=40),
    ])
    ev = GscQueryCannibalizationAnalyzer.analyze(ds, target_url="https://www.example.com/")
    assert ev.total_queries_evaluated == 2
    norm_queries = {f.normalized_query for f in ev.findings}
    assert norm_queries == {"calibration lab nagpur", "calibration lab raipur"}


# ---------------------------------------------------------------------------
# 12-17: API Pagination, Partial/Anonymized Data, Auth, Empty & Quota Tests
# ---------------------------------------------------------------------------


def test_12_and_13_partial_and_anonymized_query_data():
    """Synthetic fixtures 12 & 13: Truncated/anonymized data explicitly disclosed as partial."""
    ds = _synthetic_dataset(
        [_row("testing lab", "https://www.example.com/a", clicks=10, impressions=300),
         _row("testing lab", "https://www.example.com/b", clicks=10, impressions=300)],
        status=GscCannibalizationStatus.PARTIAL,
        pagination_completed=False,
        truncated=True,
        prop_summary={"testing lab": {"impressions": 1000, "clicks": 30}},
        prop_summary_impressions=1000,
    )
    ev = GscQueryCannibalizationAnalyzer.analyze(ds, target_url="https://www.example.com/")
    assert ev.status == GscCannibalizationStatus.PARTIAL
    assert ev.is_partial_evidence is True
    assert any("truncated" in d.lower() for d in ev.completeness_disclosures)
    assert any("anonymized/unattributed" in d.lower() for d in ev.completeness_disclosures)
    assert ev.findings[0].data_completeness == "PARTIAL"


@patch("rankintel.providers.search_console.build")
def test_14_api_pagination_and_property_summary(mock_build):
    """Synthetic fixture 14: Pagination with rowLimit & startRow + separate property-level summary query."""
    mock_service = MagicMock()
    page_1 = {"rows": [{"keys": [f"q{i}", f"https://www.example.com/p{i}"], "clicks": 1, "impressions": 10, "ctr": 0.1, "position": 3.0} for i in range(5)]}
    page_2 = {"rows": [{"keys": ["q_last", "https://www.example.com/p_last"], "clicks": 2, "impressions": 20, "ctr": 0.1, "position": 2.0}]}
    summary_page = {"rows": [{"keys": ["q0"], "clicks": 5, "impressions": 100, "ctr": 0.05, "position": 3.0}]}

    mock_service.searchanalytics.return_value.query.return_value.execute.side_effect = [page_1, page_2, summary_page]
    mock_build.return_value = mock_service

    provider = SearchConsoleProvider(
        "https://www.example.com/",
        "2026-10-01",
        "2026-10-28",
        row_limit=5,
        search_type="web",
        device_filter="mobile",
        country_filter="ind",
    )
    provider._authenticate = MagicMock(return_value=MagicMock())

    ds = provider.fetch_cannibalization_dataset(include_property_summary=True)
    assert ds.retrieval_metadata.pages_fetched == 2
    assert ds.retrieval_metadata.returned_rows == 6
    assert ds.retrieval_metadata.pagination_completed is True
    assert ds.retrieval_metadata.search_type == "web"
    assert ds.retrieval_metadata.device_filter == "MOBILE"
    assert ds.retrieval_metadata.country_filter == "ind"
    assert ds.retrieval_metadata.property_query_summary_total_impressions == 100
    assert ds.status == GscCannibalizationStatus.PARTIAL  # 70 / 100 coverage -> ANONYMIZED_OR_DIMENSION_LOSS

    calls = mock_service.searchanalytics.return_value.query.call_args_list
    assert len(calls) == 3
    assert calls[0].kwargs["body"]["startRow"] == 0
    assert calls[1].kwargs["body"]["startRow"] == 5
    assert calls[0].kwargs["body"]["type"] == "web"
    assert calls[2].kwargs["body"]["dimensions"] == ["query"]


@patch("rankintel.providers.search_console.InstalledAppFlow")
@patch("rankintel.providers.search_console.Credentials")
@patch("rankintel.providers.search_console.os.path.exists", return_value=True)
def test_15_expired_auth_invalid_grant_no_browser_no_retry(mock_exists, mock_creds_cls, mock_flow):
    """Synthetic fixture 15: invalid_grant returns AUTHORIZATION_REQUIRED without browser OAuth or retries."""
    mock_creds = MagicMock()
    mock_creds.valid = False
    mock_creds.expired = True
    mock_creds.refresh_token = "1//dummy-refresh-token"
    mock_creds.refresh.side_effect = Exception('invalid_grant: Token has been expired or revoked. {"access_token": "ya29.secret"}')
    mock_creds_cls.from_authorized_user_file.return_value = mock_creds

    provider = SearchConsoleProvider("https://www.sunrisecertifications.com/", "2026-10-01", "2026-10-28")
    ds = provider.fetch_cannibalization_dataset()

    assert ds.status == GscCannibalizationStatus.AUTHORIZATION_REQUIRED
    assert mock_creds.refresh.call_count == 1  # Never retried!
    mock_flow.from_client_secrets_file.assert_not_called()  # Never initiates browser OAuth!
    assert ds.operator_action_required is not None
    assert "invalid_grant" in (ds.error_message or "")
    assert "ya29.secret" not in (ds.error_message or "")  # Secrets redacted

    ev = GscQueryCannibalizationAnalyzer.analyze(ds, target_url="https://www.sunrisecertifications.com/")
    assert ev.status == GscCannibalizationStatus.AUTHORIZATION_REQUIRED
    assert ev.total_queries_evaluated == 0
    assert ev.findings == []


@patch("rankintel.providers.search_console.build")
def test_16_empty_data_distinct_from_api_error(mock_build):
    """Synthetic fixture 16: Empty HTTP 200 GSC response -> INSUFFICIENT_EVIDENCE (not ERROR)."""
    mock_service = MagicMock()
    mock_service.searchanalytics.return_value.query.return_value.execute.return_value = {}
    mock_build.return_value = mock_service

    provider = SearchConsoleProvider("https://www.example.com/", "2026-10-01", "2026-10-28")
    provider._authenticate = MagicMock(return_value=MagicMock())
    ds = provider.fetch_cannibalization_dataset()

    assert ds.status == GscCannibalizationStatus.INSUFFICIENT_EVIDENCE
    assert ds.retrieval_metadata.query_page_detail_completeness == "EMPTY"

    ev = GscQueryCannibalizationAnalyzer.analyze(ds, target_url="https://www.example.com/")
    assert ev.status == GscCannibalizationStatus.INSUFFICIENT_EVIDENCE
    assert ev.findings == []


@patch("rankintel.providers.search_console.build")
def test_17_api_quota_and_403_errors(mock_build):
    """Synthetic fixture 17: Quota error (429) -> QUOTA_EXCEEDED; 403 -> PROPERTY_INACCESSIBLE."""
    mock_service = MagicMock()
    mock_service.searchanalytics.return_value.query.return_value.execute.side_effect = Exception("HttpError 429: quotaExceeded")
    mock_build.return_value = mock_service

    provider = SearchConsoleProvider("https://www.example.com/", "2026-10-01", "2026-10-28")
    provider._authenticate = MagicMock(return_value=MagicMock())
    ds_quota = provider.fetch_cannibalization_dataset()
    assert ds_quota.status == GscCannibalizationStatus.QUOTA_EXCEEDED

    mock_service.searchanalytics.return_value.query.return_value.execute.side_effect = Exception("HttpError 403: User does not have sufficient permission")
    ds_403 = provider.fetch_cannibalization_dataset()
    assert ds_403.status == GscCannibalizationStatus.PROPERTY_INACCESSIBLE


# ---------------------------------------------------------------------------
# Integration Parity: Synthesizer, Markdown, JSON, CLI, MCP, Formula Invariance
# ---------------------------------------------------------------------------


def _base_engine_results(url: str = "https://www.example.com/") -> Dict[str, EngineResult]:
    return {
        "advertools_seo": EngineResult(
            engine_name="advertools_seo",
            status="success",
            on_page=OnPageEvidence(url=url, status_code=200, title="Example Testing Lab", title_length=19, h1_count=1, h1_text=["Example Testing Lab"], meta_description="Accredited testing services.", meta_desc_length=28),
            robots=RobotsEvidence(found=True),
            schema_data=SchemaEvidence(detected_types=["Organization"], has_organization=True),
        ),
        "rankintel_geo": EngineResult(
            engine_name="rankintel_geo",
            status="success",
            geo_aeo=GeoAeoEvidence(overall_citability_score=65, llms_txt_found=True),
        ),
        "performance_engine": EngineResult(
            engine_name="performance_engine",
            status="success",
            performance=PerformanceEvidence(overall_performance_score=80, source="local_probe", ttfb_ms=250.0),
        ),
    }


def test_synthesizer_markdown_json_mcp_cli_parity_and_formula_invariance(tmp_path):
    """Verify full pipeline parity across Synthesizer, Markdown, JSON, MCP, CLI, and score invariance."""
    ds = _synthetic_dataset([
        _row("bis certification services", "https://www.example.com/bis-1", clicks=10, impressions=120, position=4.5),
        _row("bis certification services", "https://www.example.com/bis-2", clicks=9, impressions=115, position=4.8),
    ])
    crawl = SiteCrawlResult(crawl_records=[
        _make_record("https://www.example.com/bis-1", html=_make_html(title="BIS Certification Services", h1="BIS Certification Services", body="BIS certification services and testing.")),
        _make_record("https://www.example.com/bis-2", html=_make_html(title="BIS Certification Services Guide", h1="BIS Certification Services", body="BIS certification services and testing.")),
    ])

    synth = IntelligenceSynthesizer()
    base_engines = _base_engine_results()
    baseline_report = synth.synthesize("https://www.example.com/", base_engines)

    with patch("rankintel.intelligence.synthesizer.SearchConsoleProvider") as mock_p_cls:
        inst = MagicMock()
        inst.enrich.return_value = MagicMock(
            provider="GoogleSearchConsole",
            status="AVAILABLE",
            observations=[],
            provenance="FIRST_PARTY_SEARCH_CONSOLE",
            errors=[],
            model_dump=lambda: {"status": "AVAILABLE"},
        )
        # Need real ExternalIntelligenceResult for Pydantic SynthesisReport
        from rankintel.models.schema import ExternalIntelligenceResult, ExternalValidationState
        inst.enrich.return_value = ExternalIntelligenceResult(
            provider="GoogleSearchConsole",
            status=ExternalValidationState.AVAILABLE,
            observations=[],
            provenance="FIRST_PARTY_SEARCH_CONSOLE",
        )
        inst.fetch_cannibalization_dataset.return_value = ds
        mock_p_cls.return_value = inst

        gsc_report = synth.synthesize(
            "https://www.example.com/",
            base_engines,
            gsc_property="https://www.example.com/",
            gsc_start_date="2026-10-01",
            gsc_end_date="2026-10-28",
        )

    # Formula invariance
    assert gsc_report.overall_health_score == baseline_report.overall_health_score
    assert gsc_report.technical_health_score == baseline_report.technical_health_score
    assert gsc_report.geo_readiness_score == baseline_report.geo_readiness_score
    assert gsc_report.trust_score == baseline_report.trust_score
    assert gsc_report.performance_score == baseline_report.performance_score
    assert gsc_report.score_formula_mode == baseline_report.score_formula_mode

    # Before deep_crawl metadata enrichment -> POTENTIAL_QUERY_COMPETITION
    assert gsc_report.gsc_cannibalization_intelligence is not None
    assert gsc_report.gsc_cannibalization_intelligence.findings[0].classification == GscQueryCannibalizationClassification.POTENTIAL_QUERY_COMPETITION

    # Enrich with site_crawl WITHOUT extra GSC API calls -> LIKELY_INTENT_OVERLAP
    GscQueryCannibalizationAnalyzer.enrich_report_with_site_crawl(gsc_report, crawl)
    assert gsc_report.gsc_cannibalization_intelligence.findings[0].classification == GscQueryCannibalizationClassification.LIKELY_INTENT_OVERLAP

    # Markdown & JSON parity
    md = MarkdownReporter.render(gsc_report)
    assert "GSC QUERY-SPLIT CANNIBALIZATION INTELLIGENCE" in md
    assert "LIKELY_INTENT_OVERLAP" in md
    assert "FIRST_PARTY_SEARCH_CONSOLE" in md

    parsed_json = json.loads(JsonReporter.render_audit(gsc_report))
    assert parsed_json["gsc_cannibalization_intelligence"]["status"] == "AVAILABLE"
    assert parsed_json["gsc_cannibalization_intelligence"]["findings"][0]["classification"] == "LIKELY_INTENT_OVERLAP"

    # MCP parity
    with patch("rankintel.mcp.server.EvidenceCollector") as mock_col_cls, \
         patch("rankintel.intelligence.synthesizer.SearchConsoleProvider") as mock_mcp_gsc:
        mock_col = mock_col_cls.return_value
        mock_col.collect.return_value = base_engines
        mock_col.seo_engine.crawl_site.return_value = crawl
        mock_mcp_gsc.return_value = inst

        mcp_out = rankintel_audit(
            "https://www.example.com/",
            deep_crawl=True,
            gsc_property="https://www.example.com/",
            gsc_scope_only=False,
            gsc_start_date="2026-10-01",
            gsc_end_date="2026-10-28",
        )
        assert mcp_out["gsc_cannibalization_summary"]["status"] == "AVAILABLE"
        assert mcp_out["gsc_cannibalization_intelligence"]["findings"][0]["classification"] == "LIKELY_INTENT_OVERLAP"

    # CLI parity
    runner = CliRunner()
    with patch("rankintel.cli.EvidenceCollector") as mock_cli_col_cls, \
         patch("rankintel.intelligence.synthesizer.SearchConsoleProvider") as mock_cli_gsc:
        mock_cli_col = mock_cli_col_cls.return_value
        mock_cli_col.collect.return_value = base_engines
        mock_cli_col.seo_engine.crawl_site.return_value = crawl
        mock_cli_gsc.return_value = inst

        res = runner.invoke(cli_audit, [
            "https://www.example.com/",
            "--output-dir", str(tmp_path),
            "--format", "json",
            "--deep-crawl",
            "--search-console",
            "--gsc-property", "https://www.example.com/",
            "--gsc-start-date", "2026-10-01",
            "--gsc-end-date", "2026-10-28",
        ])
        assert res.exit_code == 0
        cli_json, _ = json.JSONDecoder().raw_decode(res.output.lstrip())
        assert cli_json["gsc_cannibalization_intelligence"]["findings"][0]["classification"] == "LIKELY_INTENT_OVERLAP"
        saved_files = list(tmp_path.glob("*.json"))
        assert len(saved_files) == 1
        saved_json = json.loads(saved_files[0].read_text(encoding="utf-8"))
        assert saved_json["gsc_cannibalization_intelligence"]["findings"][0]["classification"] == "LIKELY_INTENT_OVERLAP"
