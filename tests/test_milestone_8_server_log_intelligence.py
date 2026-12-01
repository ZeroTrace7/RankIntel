"""
Comprehensive deterministic tests for RankIntel Milestone 8:
- ServerLogIntelligenceAnalyzer (Apache/Nginx Combined, JSONL, Custom Nginx, streaming .gz)
- Privacy & security guards (IP HMAC pseudonymization, URL/referer redaction, credential blocking, traversal/archive blocking)
- Crawler identity separation (BOT_CLAIMED vs BOT_VERIFIED via user-supplied CIDRs, spoof detection, Browser-Like UA)
- Request & temporal aggregation (UNAVAILABLE latency guardrail, comparable vs asymmetric date windows)
- Crawl/sitemap/indexability correlation & parameter explosion vs legitimate query parameters
- Pipeline integration (Provenance, Synthesizer formula invariance, Markdown/JSON/CLI/MCP parity, no-log NOT_CONFIGURED default).
"""

from __future__ import annotations

import gzip
import json
import sys
import tracemalloc
from pathlib import Path
from typing import Any, Dict

import pytest
from click.testing import CliRunner

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from rankintel.analyzers.server_log_analyzer import (
    ServerLogIntelligenceAnalyzer,
    ServerLogPrivacyFilter,
)
from rankintel.crawler.normalizer import UrlNormalizer
from rankintel.intelligence.synthesizer import IntelligenceSynthesizer
from rankintel.models.schema import (
    CrawlerClientCategory,
    CrawlerIdentityState,
    CrawlRecord,
    CrawlStatus,
    EngineResult,
    GeoAeoEvidence,
    OnPageEvidence,
    PerformanceEvidence,
    RobotsEvidence,
    SchemaEvidence,
    ServerLogFieldMapping,
    ServerLogFormat,
    ServerLogStatus,
    ServerLogThresholds,
    SiteCrawlResult,
    SitemapReconciliationSummary,
    SitemapUrlRecord,
    TrustedProxyConfig,
)
from rankintel.reporters.json_reporter import JsonReporter
from rankintel.reporters.markdown import MarkdownReporter


def _make_crawl_record(
    url: str,
    status_code: int = 200,
    redirect_url: str | None = None,
    raw_html: str | None = None,
    discovered_links: list[str] | None = None,
) -> CrawlRecord:
    norm = UrlNormalizer.normalize_for_crawl(url) or url
    return CrawlRecord(
        url=url,
        normalized_url=norm,
        identity_url=UrlNormalizer.get_url_identity(url) or norm,
        crawl_status=CrawlStatus.REDIRECTED if 300 <= status_code < 400 else CrawlStatus.FETCHED,
        depth=1,
        discovery_source="internal_link",
        status_code=status_code,
        redirect_url=redirect_url,
        discovered_links=discovered_links or [],
        raw_html=raw_html,
    )


# ==============================================================================
# 1. Multi-Format Parsing, Timezones, Compression & Error Handling
# ==============================================================================


class TestServerLogParsing:
    def test_combined_apache_nginx_and_gzip_streaming(self, tmp_path: Path) -> None:
        log_plain = tmp_path / "access.log"
        log_plain.write_text(
            "\n".join([
                '198.51.100.10 - - [01/Dec/2026:10:00:00 +0000] "GET / HTTP/1.1" 200 4500 "-" "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)" 0.045',
                '198.51.100.11 - - [01/Dec/2026:10:05:00 +0530] "HEAD /services/calibration HTTP/1.1" 200 - "https://example.com/" "Mozilla/5.0 (compatible; bingbot/2.0)"',
            ]) + "\n",
            encoding="utf-8",
        )
        log_gz = tmp_path / "access_extra.log.gz"
        with gzip.open(log_gz, "wt", encoding="utf-8") as gz:
            gz.write(
                '203.0.113.5 - - [01/Dec/2026:11:00:00 +0000] "GET /about HTTP/1.1" 301 0 "-" "PerplexityBot/1.0" 0.012\n'
            )

        ev = ServerLogIntelligenceAnalyzer.analyze_logs(
            log_paths=[log_plain, log_gz],
            target_url="https://example.com/",
        )
        assert ev.status == ServerLogStatus.SUCCESS
        assert ev.dataset_metadata.file_count == 2
        assert ev.dataset_metadata.file_names == ["access.log", "access_extra.log.gz"]
        assert ev.parse_evidence.total_accepted_records == 3
        assert ev.parse_evidence.total_rejected_or_malformed == 0
        assert ev.request_summary.requests_by_method == {"GET": 2, "HEAD": 1}
        assert ev.request_summary.total_response_bytes == 4500
        assert ev.request_summary.bytes_measured_requests == 2
        assert ev.request_summary.bytes_missing_requests == 1
        assert ev.request_summary.response_time_status == "AVAILABLE"
        assert ev.request_summary.avg_response_time_ms == 28.5
        # Verify UTC conversion of +05:30 -> 04:35:00Z earliest timestamp!
        assert ev.dataset_metadata.observed_start_utc == "2026-12-01T04:35:00Z"

    def test_jsonl_with_configurable_mapping_and_custom_nginx(self, tmp_path: Path) -> None:
        jsonl_file = tmp_path / "nginx.jsonl"
        jsonl_file.write_text(
            "\n".join([
                json.dumps({
                    "ts": "2026-12-01T08:00:00Z",
                    "client_ip": "192.0.2.44",
                    "verb": "GET",
                    "uri": "/consultancy/bis",
                    "code": 200,
                    "bytes": 1200,
                    "ua": "OAI-SearchBot/1.0",
                    "ref": "https://example.com/",
                    "dur_ms": 25.0,
                }),
                "{broken-json",
                json.dumps({"ts": "not-a-timestamp", "verb": "GET", "uri": "/bad", "code": 200}),
                json.dumps({"verb": "GET", "uri": "/missing-fields"}),
            ]) + "\n",
            encoding="utf-8",
        )
        mapping = ServerLogFieldMapping(
            timestamp="ts",
            remote_addr="client_ip",
            method="verb",
            url="uri",
            status="code",
            response_bytes="bytes",
            user_agent="ua",
            referer="ref",
            duration="dur_ms",
            duration_unit="ms",
        )
        ev = ServerLogIntelligenceAnalyzer.analyze_logs(
            log_paths=[jsonl_file],
            target_url="https://example.com/",
            log_format=ServerLogFormat.JSONL,
            field_mapping=mapping,
        )
        assert ev.status == ServerLogStatus.PARTIAL
        assert ev.parse_evidence.total_accepted_records == 1
        assert ev.parse_evidence.total_rejected_or_malformed == 3
        assert ev.parse_evidence.malformed_json_count == 1
        assert ev.parse_evidence.malformed_timestamp_count == 1
        assert ev.request_summary.avg_response_time_ms == 25.0

        # Custom Nginx regex pattern
        custom_file = tmp_path / "custom_nginx.log"
        custom_file.write_text(
            "2026-12-01T09:00:00 | 198.51.100.77 | GET | /iso-9001 | 200 | 980 | Claude-SearchBot/1.0 | 0.050\n",
            encoding="utf-8",
        )
        custom_mapping = ServerLogFieldMapping(
            custom_pattern=r"^(?P<timestamp>[^|]+)\s*\|\s*(?P<remote_addr>[^|]+)\s*\|\s*(?P<request_method>\S+)\s*\|\s*(?P<request_uri>\S+)\s*\|\s*(?P<status>\d+)\s*\|\s*(?P<body_bytes_sent>\d+)\s*\|\s*(?P<http_user_agent>[^|]+)\s*\|\s*(?P<request_time>\S+)$"
        )
        ev_c = ServerLogIntelligenceAnalyzer.analyze_logs(
            log_paths=[custom_file],
            target_url="https://example.com/",
            log_format=ServerLogFormat.CUSTOM_NGINX,
            field_mapping=custom_mapping,
            configured_timezone="Asia/Kolkata",
        )
        assert ev_c.status == ServerLogStatus.SUCCESS
        assert ev_c.dataset_metadata.timestamp_timezone_uncertain is False
        # 09:00 Asia/Kolkata (+05:30) == 03:30 UTC
        assert ev_c.dataset_metadata.observed_start_utc == "2026-12-01T03:30:00Z"

    def test_missing_timezone_marks_uncertainty(self, tmp_path: Path) -> None:
        log_file = tmp_path / "naive.log"
        log_file.write_text(
            '198.51.100.5 - - [01/Dec/2026:12:00:00] "GET / HTTP/1.1" 200 100 "-" "Googlebot/2.1"\n',
            encoding="utf-8",
        )
        ev = ServerLogIntelligenceAnalyzer.analyze_logs(log_paths=[log_file], target_url="https://example.com/")
        assert ev.status == ServerLogStatus.PARTIAL
        assert ev.parse_evidence.missing_timezone_count == 1
        assert ev.dataset_metadata.timestamp_timezone_uncertain is True
        assert any("timezone" in lim.lower() for lim in ev.limitations)

    def test_streaming_memory_bounded_and_oversized_line_rejected(self, tmp_path: Path) -> None:
        big_log = tmp_path / "large.log"
        line = '198.51.100.1 - - [01/Dec/2026:12:00:00 +0000] "GET /services/page HTTP/1.1" 200 500 "-" "Googlebot/2.1"\n'
        with open(big_log, "w", encoding="utf-8") as fh:
            for i in range(15_000):
                fh.write(line.replace("/page", f"/page-{i % 50}"))
            # Append 1 oversized line
            fh.write('198.51.100.1 - - [01/Dec/2026:12:00:00 +0000] "GET /' + ("a" * 5000) + ' HTTP/1.1" 200 10 "-" "Googlebot/2.1"\n')

        tracemalloc.start()
        ev = ServerLogIntelligenceAnalyzer.analyze_logs(
            log_paths=[big_log],
            target_url="https://example.com/",
            thresholds=ServerLogThresholds(max_line_bytes=2048, max_records=10_000),
        )
        _cur, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        assert ev.dataset_metadata.truncated_by_limit is True
        assert ev.parse_evidence.total_accepted_records == 10_000
        # Bounded streaming peak memory well under 25 MB for 10k records
        assert peak < 25 * 1024 * 1024


# ==============================================================================
# 2. Privacy & Security Protections
# ==============================================================================


class TestServerLogPrivacyAndSecurity:
    def test_no_raw_ip_sensitive_params_referer_or_credentials_leak(self, tmp_path: Path) -> None:
        raw_ip = "203.0.113.199"
        secret_tok = "super_secret_token_9988"
        email_val = "alice@privatecorp.com"
        phone_val = "9876543210"
        cookie_val = "session=secretcookievalue123"

        jsonl = tmp_path / "sensitive.jsonl"
        jsonl.write_text(
            json.dumps({
                "timestamp": "2026-12-01T10:00:00Z",
                "remote_addr": raw_ip,
                "method": "GET",
                "request_uri": f"https://user:pw@example.com/reset?token={secret_tok}&email={email_val}&phone={phone_val}&page=2",
                "status": 200,
                "body_bytes_sent": 400,
                "http_referer": f"https://login.example.com/callback?code=994411&auth={secret_tok}&ok=1",
                "http_user_agent": "Mozilla/5.0 Chrome/120.0",
                "cookie": cookie_val,
                "authorization": "Bearer secretbearerxyz",
                "request_body": "password=mysecretpassword",
            }) + "\n",
            encoding="utf-8",
        )
        ev = ServerLogIntelligenceAnalyzer.analyze_logs(
            log_paths=[jsonl],
            target_url="https://example.com/",
            capture_sample_records=5,
        )
        assert ev.parse_evidence.sensitive_params_redacted_count >= 3
        assert ev.parse_evidence.sensitive_referers_redacted_count == 1

        dumped = ev.model_dump_json()
        for sensitive in (raw_ip, secret_tok, email_val, phone_val, cookie_val, "secretbearerxyz", "mysecretpassword", "994411"):
            assert sensitive not in dumped
        # Safe param name preserved
        assert "page=2" in dumped

    def test_untrusted_vs_trusted_proxy_headers_and_unsafe_paths(self, tmp_path: Path) -> None:
        # Path traversal, archive, nonexistent, and directory rejection
        zip_path = tmp_path / "logs.zip"
        zip_path.write_bytes(b"PK\x03\x04dummy")
        sub_dir = tmp_path / "subdir"
        sub_dir.mkdir()

        ev_bad = ServerLogIntelligenceAnalyzer.analyze_logs(
            log_paths=[tmp_path / ".." / "escape.log", zip_path, sub_dir, tmp_path / "missing.log"],
            target_url="https://example.com/",
        )
        assert ev_bad.status == ServerLogStatus.ERROR
        assert len(ev_bad.parse_evidence.rejected_file_errors) == 4

        # Untrusted proxy ignores XFF; trusted proxy CIDR accepts XFF for verification only
        proxy_log = tmp_path / "proxy.jsonl"
        proxy_log.write_text(
            json.dumps({
                "timestamp": "2026-12-01T10:00:00Z",
                "remote_addr": "10.0.0.5",
                "http_x_forwarded_for": "66.249.66.10, 10.0.0.5",
                "method": "GET",
                "request_uri": "/",
                "status": 200,
                "http_user_agent": "Googlebot/2.1",
            }) + "\n",
            encoding="utf-8",
        )
        # Without trusted proxy -> remote_addr 10.0.0.5 is checked against Google CIDR -> fails!
        ev_untrusted = ServerLogIntelligenceAnalyzer.analyze_logs(
            log_paths=[proxy_log],
            trusted_crawler_cidrs={"Googlebot": ["66.249.64.0/19"]},
        )
        assert ev_untrusted.parse_evidence.forwarded_headers_ignored_count == 1
        assert ev_untrusted.request_summary.spoofed_ua_suspected_requests == 1

        # With trusted proxy CIDR 10.0.0.0/8 -> XFF first IP 66.249.66.10 is verified!
        ev_trusted = ServerLogIntelligenceAnalyzer.analyze_logs(
            log_paths=[proxy_log],
            trusted_crawler_cidrs={"Googlebot": ["66.249.64.0/19"]},
            trusted_proxy_config=TrustedProxyConfig(
                trust_x_forwarded_for=True,
                trusted_proxy_cidrs=["10.0.0.0/8"],
            ),
        )
        assert ev_trusted.parse_evidence.forwarded_headers_ignored_count == 0
        assert ev_trusted.request_summary.requests_by_verification_state.get("BOT_VERIFIED") == 1
        assert "66.249.66.10" not in ev_trusted.model_dump_json()


# ==============================================================================
# 3. Crawler Identity & Temporal / Coverage Intelligence
# ==============================================================================


class TestCrawlerIdentityAndCoverage:
    def test_claimed_vs_verified_spoofed_and_browser_like_classification(self, tmp_path: Path) -> None:
        log_file = tmp_path / "bots.log"
        log_file.write_text(
            "\n".join([
                '66.249.66.1 - - [01/Dec/2026:10:00:00 +0000] "GET / HTTP/1.1" 200 100 "-" "Mozilla/5.0 (compatible; Googlebot/2.1)"',
                '198.51.100.99 - - [01/Dec/2026:10:01:00 +0000] "GET / HTTP/1.1" 200 100 "-" "Mozilla/5.0 (compatible; Googlebot/2.1)"',
                '157.55.39.1 - - [01/Dec/2026:10:02:00 +0000] "GET / HTTP/1.1" 200 100 "-" "Mozilla/5.0 (compatible; bingbot/2.0)"',
                '203.0.113.5 - - [01/Dec/2026:10:03:00 +0000] "GET / HTTP/1.1" 200 100 "-" "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0 Safari/537.36"',
                '203.0.113.6 - - [01/Dec/2026:10:04:00 +0000] "GET / HTTP/1.1" 200 100 "-" "MyUnknownScraperCrawler/0.1"',
            ]) + "\n",
            encoding="utf-8",
        )
        # Verify ONLY with explicit Googlebot CIDR; Bingbot has NO CIDRs supplied -> remains BOT_CLAIMED!
        ev = ServerLogIntelligenceAnalyzer.analyze_logs(
            log_paths=[log_file],
            target_url="https://example.com/",
            trusted_crawler_cidrs={"Googlebot": ["66.249.64.0/19"]},
        )
        assert ev.request_summary.requests_by_verification_state["BOT_VERIFIED"] == 1
        assert ev.request_summary.requests_by_verification_state["BOT_CLAIMED"] == 3  # spoofed Googlebot + Bingbot + MyUnknownScraperCrawler
        assert ev.request_summary.requests_by_verification_state["NON_BOT_OR_UNKNOWN"] == 1
        assert ev.request_summary.spoofed_ua_suspected_requests == 1
        assert ev.request_summary.response_time_status == "UNAVAILABLE"
        assert ev.request_summary.avg_response_time_ms is None
        codes = {f.code for f in ev.findings}
        assert "LOG_SUSPECTED_SPOOFED_CRAWLER_UA" in codes

    def test_crawl_sitemap_correlation_errors_and_parameter_explosion(self, tmp_path: Path) -> None:
        lines = []
        # Observed sitemap page + redirect + repeated 404 + 5xx + non-canonical + noindex + param explosion
        for _ in range(3):
            lines.append('198.51.100.1 - - [01/Dec/2026:10:00:00 +0000] "GET / HTTP/1.1" 200 1000 "-" "Googlebot/2.1"')
            lines.append('198.51.100.1 - - [01/Dec/2026:10:01:00 +0000] "GET /old-alias HTTP/1.1" 301 0 "-" "Googlebot/2.1"')
            lines.append('198.51.100.1 - - [01/Dec/2026:10:02:00 +0000] "GET /missing-page HTTP/1.1" 404 200 "-" "Googlebot/2.1"')
            lines.append('198.51.100.1 - - [01/Dec/2026:10:03:00 +0000] "GET /private-page HTTP/1.1" 200 500 "-" "Googlebot/2.1"')
            lines.append('198.51.100.1 - - [01/Dec/2026:10:04:00 +0000] "GET /dup-canon HTTP/1.1" 200 500 "-" "Googlebot/2.1"')
            lines.append('198.51.100.1 - - [01/Dec/2026:10:05:00 +0000] "GET /services?utm_source=ads HTTP/1.1" 200 500 "-" "Googlebot/2.1"')
        for _ in range(2):
            lines.append('198.51.100.1 - - [01/Dec/2026:10:06:00 +0000] "GET /api/unstable HTTP/1.1" 500 120 "-" "Googlebot/2.1"')
        # Parameter explosion: 12 distinct filter combinations on /catalog
        for i in range(12):
            lines.append(f'198.51.100.1 - - [01/Dec/2026:10:07:00 +0000] "GET /catalog?color=c{i}&sort=asc HTTP/1.1" 200 300 "-" "Googlebot/2.1"')

        log_path = tmp_path / "corr.log"
        log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        sc = SiteCrawlResult(
            completeness_status="CRAWL_COMPLETE",
            pages_discovered=5,
            pages_crawled=5,
            crawl_records=[
                _make_crawl_record("https://example.com/"),
                _make_crawl_record("https://example.com/old-alias", status_code=301, redirect_url="https://example.com/"),
                _make_crawl_record("https://example.com/private-page", raw_html='<html><head><meta name="robots" content="noindex" /></head></html>'),
                _make_crawl_record("https://example.com/dup-canon", raw_html='<html><head><link rel="canonical" href="https://example.com/" /></head></html>'),
                _make_crawl_record("https://example.com/sitemap-unseen"),
            ],
            sitemap_reconciliation=SitemapReconciliationSummary(
                total_unique_sitemap_urls=2,
                sitemap_urls={
                    "https://example.com/": SitemapUrlRecord(loc="https://example.com/", identity_url="https://example.com/", source_sitemap="https://example.com/sitemap.xml"),
                    "https://example.com/sitemap-unseen": SitemapUrlRecord(loc="https://example.com/sitemap-unseen", identity_url="https://example.com/sitemap-unseen", source_sitemap="https://example.com/sitemap.xml"),
                },
            ),
        )
        ev = ServerLogIntelligenceAnalyzer.analyze_logs(
            log_paths=[log_path],
            target_url="https://example.com/",
            site_crawl=sc,
        )
        cov = ev.crawl_coverage
        assert "https://example.com/" in cov.sitemap_urls_with_observed_requests
        assert "https://example.com/sitemap-unseen" in cov.sitemap_urls_not_observed_in_log_window
        assert "https://example.com/missing-page" in cov.log_only_urls_not_in_crawl
        assert len(cov.redirect_alias_requests) >= 1
        assert len(cov.non_canonical_url_requests) >= 1
        assert len(cov.noindex_url_requests) >= 1
        assert len(ev.parameter_explosion_groups) == 1

        codes = {f.code for f in ev.findings}
        assert "LOG_REPEATED_404_CRAWLER_REQUESTS" in codes
        assert "LOG_REPEATED_5XX_ERRORS" in codes
        assert "LOG_REPEATED_REDIRECT_REQUESTS" in codes
        assert "LOG_TRACKING_PARAMETER_REQUESTS" in codes
        assert "LOG_PARAMETER_URL_EXPLOSION" in codes
        assert "LOG_NON_CANONICAL_OR_NOINDEX_CRAWLING" in codes
        assert any("NOT_OBSERVED_IN_SUPPLIED_LOG_WINDOW" in a for a in ev.analyses)

    def test_temporal_asymmetric_window_disclosure(self, tmp_path: Path) -> None:
        log_path = tmp_path / "temporal.log"
        log_path.write_text(
            "\n".join([
                '198.51.100.1 - - [01/Nov/2026:10:00:00 +0000] "GET / HTTP/1.1" 200 100 "-" "Googlebot/2.1"',
                '198.51.100.1 - - [01/Dec/2026:10:00:00 +0000] "GET / HTTP/1.1" 200 100 "-" "Googlebot/2.1"',
                '198.51.100.1 - - [02/Dec/2026:10:00:00 +0000] "GET /about HTTP/1.1" 200 100 "-" "Googlebot/2.1"',
            ]) + "\n",
            encoding="utf-8",
        )
        ev = ServerLogIntelligenceAnalyzer.analyze_logs(
            log_paths=[log_path],
            target_url="https://example.com/",
            start_date="2026-12-01",
            end_date="2026-12-05",
            compare_start_date="2026-11-01",
            compare_end_date="2026-11-05",
        )
        pc = ev.temporal_summary.period_comparison
        assert pc is not None
        assert pc["baseline_active_days"] == 1
        assert pc["current_active_days"] == 2
        assert pc["comparable_coverage"] is False
        assert "Asymmetric or small sample coverage" in pc["coverage_disclosure"]


# ==============================================================================
# 4. Integration, CLI/MCP/Reporting Parity & Formula Invariance
# ==============================================================================


class TestMilestone8IntegrationAndInvariance:
    def test_default_not_configured_and_sunrise_missing_log_guidance(self) -> None:
        ev = ServerLogIntelligenceAnalyzer.build_not_configured(target_url="https://www.sunrisecertifications.com/")
        assert ev.status == ServerLogStatus.NOT_CONFIGURED
        assert ev.dataset_metadata.file_count == 0
        assert ev.expected_format_guide is not None
        assert "Combined" in ev.expected_format_guide and "JSON Lines" in ev.expected_format_guide
        assert "NOT_CONFIGURED" in ev.limitations[0]

    def test_synthesizer_formula_invariance_and_markdown_json_parity(self, tmp_path: Path) -> None:
        log_path = tmp_path / "site.log"
        log_path.write_text(
            "\n".join([
                '66.249.66.1 - - [01/Dec/2026:10:00:00 +0000] "GET / HTTP/1.1" 200 1200 "-" "Googlebot/2.1" 0.04',
                '66.249.66.1 - - [01/Dec/2026:10:01:00 +0000] "GET /broken HTTP/1.1" 404 100 "-" "Googlebot/2.1" 0.02',
                '66.249.66.1 - - [01/Dec/2026:10:02:00 +0000] "GET /broken HTTP/1.1" 404 100 "-" "Googlebot/2.1" 0.02',
                '66.249.66.1 - - [01/Dec/2026:10:03:00 +0000] "GET /broken HTTP/1.1" 404 100 "-" "Googlebot/2.1" 0.02',
            ]) + "\n",
            encoding="utf-8",
        )
        base_engines: Dict[str, EngineResult] = {
            "advertools_seo": EngineResult(
                engine_name="advertools_seo",
                on_page=OnPageEvidence(
                    url="https://www.sunrisecertifications.com/",
                    status_code=200,
                    title="Sunrise Certifications",
                    title_length=22,
                    meta_description="Trusted BIS ISI consultancy.",
                    meta_desc_length=28,
                    h1_count=1,
                    canonical_url="https://www.sunrisecertifications.com/",
                ),
                robots=RobotsEvidence(robots_txt_exists=True, allows_googlebot=True),
                schema_data=SchemaEvidence(has_organization=True, detected_types=["Organization"]),
            ),
            "rankintel_geo": EngineResult(engine_name="rankintel_geo", geo_aeo=GeoAeoEvidence(overall_citability_score=74)),
            "performance_engine": EngineResult(engine_name="performance_engine", performance=PerformanceEvidence(overall_performance_score=88, source="local_probe")),
        }

        synth = IntelligenceSynthesizer()
        baseline = synth.synthesize("https://www.sunrisecertifications.com/", base_engines)
        assert baseline.unified_server_log is not None
        assert baseline.unified_server_log.status == ServerLogStatus.NOT_CONFIGURED

        enriched = synth.synthesize(
            "https://www.sunrisecertifications.com/",
            base_engines,
            server_log_paths=[str(log_path)],
            server_log_trusted_cidrs={"Googlebot": ["66.249.64.0/19"]},
        )
        # Strict Delta == 0 invariance
        assert enriched.overall_health_score == baseline.overall_health_score
        assert enriched.technical_health_score == baseline.technical_health_score
        assert enriched.geo_readiness_score == baseline.geo_readiness_score
        assert enriched.trust_score == baseline.trust_score
        assert enriched.performance_score == baseline.performance_score
        assert enriched.score_formula_mode == baseline.score_formula_mode

        assert enriched.unified_server_log is not None
        assert enriched.unified_server_log.status == ServerLogStatus.SUCCESS
        assert "server_log_intelligence_analyzer" in {t.engine for t in enriched.provenance}

        md = MarkdownReporter.render(enriched)
        assert "## 📜 SERVER LOG INTELLIGENCE" in md
        assert "66.249.66.1" not in md

        js = json.loads(JsonReporter.render_audit(enriched))
        assert js["unified_server_log"]["status"] == "SUCCESS"
        assert "66.249.66.1" not in json.dumps(js)

    def test_mcp_and_cli_integration_without_arbitrary_fs_exposure(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        from rankintel import cli as rankintel_cli
        from rankintel.mcp import server as mcp_server

        class _FakeCollector:
            def __init__(self, **kw: Any) -> None:
                pass

            def collect(self, url: str, **kwargs: Any) -> Dict[str, EngineResult]:
                return {
                    "advertools_seo": EngineResult(
                        engine_name="advertools_seo",
                        on_page=OnPageEvidence(url=url, status_code=200, title="Example Title", canonical_url=url),
                        robots=RobotsEvidence(robots_txt_exists=True, allows_googlebot=True),
                        schema_data=SchemaEvidence(),
                    ),
                    "rankintel_geo": EngineResult(engine_name="rankintel_geo", geo_aeo=GeoAeoEvidence(overall_citability_score=60)),
                    "performance_engine": EngineResult(engine_name="performance_engine", performance=PerformanceEvidence(overall_performance_score=90, source="local_probe")),
                }

        # 1. MCP default does NOT accept filesystem paths and reports NOT_CONFIGURED cleanly
        monkeypatch.setattr(mcp_server, "EvidenceCollector", _FakeCollector)
        mcp_out = mcp_server.rankintel_audit("https://example.com/", deep_crawl=False)
        assert mcp_out["server_log_summary"]["status"] == "NOT_CONFIGURED"
        assert mcp_out["server_log_intelligence"]["status"] == "NOT_CONFIGURED"

        # 2. CLI `--server-log` workflow with synthetic log
        monkeypatch.setattr(rankintel_cli, "EvidenceCollector", _FakeCollector)
        log_path = tmp_path / "cli_access.log"
        log_path.write_text(
            '198.51.100.7 - - [01/Dec/2026:12:00:00 +0000] "GET / HTTP/1.1" 200 500 "-" "Bingbot/2.0"\n',
            encoding="utf-8",
        )
        out_dir = tmp_path / "cli_audits"
        runner = CliRunner()
        res = runner.invoke(
            rankintel_cli.main,
            ["audit", "https://example.com/", "--format", "json", "--output-dir", str(out_dir), "--server-log", str(log_path)],
        )
        assert res.exit_code == 0, res.output
        json_text = res.output.split("\nReport saved to:")[0].strip()
        payload = json.loads(json_text)
        assert payload["unified_server_log"]["status"] == "SUCCESS"
        assert payload["unified_server_log"]["request_summary"]["total_accepted_requests"] == 1
        assert "198.51.100.7" not in res.output
