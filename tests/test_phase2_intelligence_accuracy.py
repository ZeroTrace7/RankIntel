"""
Phase 2 — Intelligence Accuracy & Integration Regression Tests.

Verifies:
A. RemediationEngine Checks 3 (Image SEO missing vs EMPTY_DECORATIVE), 8 (Security HSTS/CSP),
   and 9 (Internal Link empty anchor) with real engine outputs and unavailable guards.
B. Single-pass M8 server-log execution when `--deep-crawl` + `--server-log` are combined
   in both `cli.py` and `audit_engine.py`, including idempotent provenance & action attachment.
C. MCP server-log Option C2 CLI-only enforcement (`execution_scope == "cli_only"`, no fs params).
D. Legacy zero-valued score fields preserved (`== 0`) alongside accurate `score_availability_states`
   and unchanged `3_engine` / `4_engine` health-score formulas.
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Any, Dict
from unittest.mock import patch

import pytest
from click.testing import CliRunner

import audit_engine as audit_script
from rankintel import cli as rankintel_cli
from rankintel.analyzers.server_log_analyzer import ServerLogIntelligenceAnalyzer
from rankintel.engines.image_engine import ImageEngine
from rankintel.engines.internal_link_engine import InternalLinkEngine
from rankintel.engines.security_engine import SecurityEngine
from rankintel.intelligence.remediation_engine import RemediationEngine
from rankintel.intelligence.synthesizer import IntelligenceSynthesizer
from rankintel.mcp import server as mcp_server
from rankintel.models.schema import (
    CrawlStatus,
    EngineResult,
    GeoAeoEvidence,
    ImageDetail,
    ImageSEOEvidence,
    InternalLinkEvidence,
    OnPageEvidence,
    PerformanceEvidence,
    RobotsEvidence,
    SchemaEvidence,
    SecurityEvidence,
    SiteCrawlResult,
    SynthesisReport,
)
from rankintel.reporters.json_reporter import JsonReporter


def _base_engine_results(url: str = "https://example.com/") -> Dict[str, EngineResult]:
    return {
        "advertools_seo": EngineResult(
            engine_name="advertools_seo",
            status="success",
            on_page=OnPageEvidence(
                url=url,
                status_code=200,
                title="Accredited Testing & Calibration Services",
                title_length=42,
                meta_description="Accredited mechanical and calibration laboratory serving industrial quality assurance needs.",
                meta_desc_length=90,
                h1_count=1,
                h1_text=["Accredited Testing & Calibration Services"],
                canonical_url=url,
                engine_source="advertools_static_http",
            ),
            robots=RobotsEvidence(found=True, engine_source="advertools_rfc"),
            schema_data=SchemaEvidence(has_organization=True, detected_types=["Organization"]),
        ),
        "rankintel_geo": EngineResult(
            engine_name="rankintel_geo",
            status="success",
            geo_aeo=GeoAeoEvidence(overall_citability_score=72),
        ),
        "performance_engine": EngineResult(
            engine_name="performance_engine",
            status="success",
            performance=PerformanceEvidence(overall_performance_score=84, source="local_probe"),
        ),
    }


# ---------------------------------------------------------------------------
# Issue A — Image SEO, Security Headers & Internal Link Remediation Logic
# ---------------------------------------------------------------------------


def test_image_seo_remediation_flags_missing_and_ignores_decorative_alt():
    html = """
    <html><body>
      <img src="/missing.webp" width="100" height="100" />
      <img src="/decor.webp" alt="" width="16" height="16" />
      <a href="/target"><img src="/link-empty.webp" alt="" /></a>
      <img src="/ok.webp" alt="Industrial Calibration Probe" width="200" height="200" />
    </body></html>
    """
    url = "https://example.com/"
    img_ev = ImageEngine.evaluate(html, url)
    assert img_ev.engine_source == "image_engine"

    results = _base_engine_results(url)
    results["image_engine"] = EngineResult(
        engine_name="image_engine",
        status="success",
        image_seo=img_ev,
    )

    report = IntelligenceSynthesizer().synthesize(url, results)
    img_rems = [r for r in report.remediation_records if r.finding_id == "FINDING-IMAGE-MISSING-ALT"]
    assert len(img_rems) == 1
    rem = img_rems[0]
    assert rem.supporting_evidence["missing_alt_count"] == 2
    assert "/missing.webp" in rem.supporting_evidence["sample_images"]
    assert "/link-empty.webp" in rem.supporting_evidence["sample_images"]
    assert "/decor.webp" not in rem.supporting_evidence["sample_images"]
    assert rem.evidence_provenance == "image_engine"


def test_image_remediation_does_not_flag_unattributed_or_bare_decorative_detail():
    # Even if a synthetic caller omits alt_status="EMPTY_DECORATIVE" on alt="", treat alt="" as decorative
    report = SynthesisReport(
        url="https://example.com/",
        domain="example.com",
        timestamp="2026-12-05",
        unified_image_seo=ImageSEOEvidence(
            engine_source="image_engine",
            images=[ImageDetail(src="/decor.png", alt="")],
        ),
    )
    rems = RemediationEngine.generate_remediations(report)
    assert not any(r.finding_id == "FINDING-IMAGE-MISSING-ALT" for r in rems)


def test_security_remediations_match_real_security_engine_outputs():
    url = "https://example.com/"
    sec_ev = SecurityEngine().audit_headers_and_html(
        url=url,
        headers={"content-type": "text/html"},
        raw_html="<html><body>Hello</body></html>",
    )
    assert sec_ev.engine_source == "security_engine"

    results = _base_engine_results(url)
    results["security_engine"] = EngineResult(
        engine_name="security_engine",
        status="success",
        security=sec_ev,
    )

    report = IntelligenceSynthesizer().synthesize(url, results)
    finding_ids = {r.finding_id for r in report.remediation_records}
    assert "FINDING-SEC-CSP-MISSING" in finding_ids
    assert "FINDING-SEC-HSTS-MISSING" in finding_ids


def test_internal_link_remediation_triggers_with_real_engine_output():
    url = "https://example.com/"
    html = '<html><body><a href="/about"></a><a href="/services">Services</a></body></html>'
    link_ev = InternalLinkEngine.evaluate(html, url)
    assert link_ev.engine_source == "internal_link_engine"
    assert link_ev.empty_anchor_count == 1

    results = _base_engine_results(url)
    results["internal_link_engine"] = EngineResult(
        engine_name="internal_link_engine",
        status="success",
        internal_link=link_ev,
    )

    report = IntelligenceSynthesizer().synthesize(url, results)
    link_rems = [r for r in report.remediation_records if r.finding_id == "FINDING-LINK-EMPTY-ANCHOR"]
    assert len(link_rems) == 1
    assert link_rems[0].supporting_evidence["empty_anchor_count"] == 1
    assert link_rems[0].evidence_provenance == "internal_link_engine"


def test_default_unmeasured_evidence_produces_zero_false_remediations():
    report = SynthesisReport(
        url="https://example.com/",
        domain="example.com",
        timestamp="2026-12-05",
        unified_image_seo=ImageSEOEvidence(images=[ImageDetail(src="/a.png", alt=None)]),
        unified_internal_link=InternalLinkEvidence(empty_anchor_count=3),
        unified_security=SecurityEvidence(),
    )
    rems = RemediationEngine.generate_remediations(report)
    assert rems == []


# ---------------------------------------------------------------------------
# Issue B — Single-Pass M8 Server-Log Processing on Deep Crawl
# ---------------------------------------------------------------------------


def test_cli_deep_crawl_with_server_log_runs_analyzer_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    log_path = tmp_path / "access.log"
    log_path.write_text(
        "\n".join([
            '66.249.66.1 - - [01/Dec/2026:10:00:00 +0000] "GET / HTTP/1.1" 200 1000 "-" "Googlebot/2.1"',
            '66.249.66.1 - - [01/Dec/2026:10:01:00 +0000] "GET /missing HTTP/1.1" 404 100 "-" "Googlebot/2.1"',
            '66.249.66.1 - - [01/Dec/2026:10:02:00 +0000] "GET /missing HTTP/1.1" 404 100 "-" "Googlebot/2.1"',
            '66.249.66.1 - - [01/Dec/2026:10:03:00 +0000] "GET /missing HTTP/1.1" 404 100 "-" "Googlebot/2.1"',
        ]) + "\n",
        encoding="utf-8",
    )

    fake_site_crawl = SiteCrawlResult(pages_crawled=1, pages_discovered=1)

    class _FakeSeo:
        def crawl_site(self, url: str, max_pages: int = 25) -> SiteCrawlResult:
            return fake_site_crawl

    class _FakeCollector:
        def __init__(self, **kw: Any) -> None:
            self.seo_engine = _FakeSeo()

        def collect(self, url: str, **kwargs: Any) -> Dict[str, EngineResult]:
            return _base_engine_results(url)

    monkeypatch.setattr(rankintel_cli, "EvidenceCollector", _FakeCollector)
    out_dir = tmp_path / "cli_audits"
    runner = CliRunner()

    with patch.object(
        ServerLogIntelligenceAnalyzer,
        "analyze_logs",
        wraps=ServerLogIntelligenceAnalyzer.analyze_logs,
    ) as spy_analyze:
        res = runner.invoke(
            rankintel_cli.main,
            [
                "audit",
                "https://example.com/",
                "--deep-crawl",
                "--max-pages",
                "2",
                "--format",
                "json",
                "--output-dir",
                str(out_dir),
                "--server-log",
                str(log_path),
            ],
        )

    assert res.exit_code == 0, res.output
    assert spy_analyze.call_count == 1
    assert spy_analyze.call_args.kwargs["site_crawl"] is fake_site_crawl
    assert spy_analyze.call_args.kwargs["crawl_efficiency"] is fake_site_crawl.crawl_efficiency_intelligence

    payload = json.loads(res.output.split("\nReport saved to:")[0].strip())
    assert payload["unified_server_log"]["status"] == "SUCCESS"
    sl_prov = [p for p in payload["provenance"] if p["engine"] == "server_log_intelligence_analyzer"]
    assert len(sl_prov) == 1


def test_audit_engine_deep_crawl_with_server_log_runs_analyzer_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    log_path = tmp_path / "access.log"
    log_path.write_text(
        '66.249.66.1 - - [01/Dec/2026:10:00:00 +0000] "GET / HTTP/1.1" 200 1000 "-" "Googlebot/2.1"\n',
        encoding="utf-8",
    )

    fake_site_crawl = SiteCrawlResult(pages_crawled=1, pages_discovered=1)

    class _FakeSeo:
        def crawl_site(self, url: str, max_pages: int = 25) -> SiteCrawlResult:
            return fake_site_crawl

    class _FakeCollector:
        def __init__(self, **kw: Any) -> None:
            self.seo_engine = _FakeSeo()

        def collect(self, url: str, **kwargs: Any) -> Dict[str, EngineResult]:
            return _base_engine_results(url)

    monkeypatch.setattr(audit_script, "EvidenceCollector", _FakeCollector)
    out_dir = tmp_path / "script_audits"

    with patch.object(
        ServerLogIntelligenceAnalyzer,
        "analyze_logs",
        wraps=ServerLogIntelligenceAnalyzer.analyze_logs,
    ) as spy_analyze:
        report_path = audit_script.run_audit(
            "https://example.com/",
            output_dir=str(out_dir),
            output_format="json",
            deep_crawl=True,
            max_pages=2,
            server_logs=[str(log_path)],
        )

    assert spy_analyze.call_count == 1
    assert spy_analyze.call_args.kwargs["site_crawl"] is fake_site_crawl
    saved = json.loads(Path(report_path).read_text(encoding="utf-8"))
    assert saved["unified_server_log"]["status"] == "SUCCESS"


def test_attach_server_log_intelligence_is_idempotent(tmp_path: Path):
    log_path = tmp_path / "access.log"
    log_path.write_text(
        "\n".join([
            '66.249.66.1 - - [01/Dec/2026:10:00:00 +0000] "GET / HTTP/1.1" 200 1000 "-" "Googlebot/2.1"',
            '66.249.66.1 - - [01/Dec/2026:10:01:00 +0000] "GET /missing HTTP/1.1" 404 100 "-" "Googlebot/2.1"',
            '66.249.66.1 - - [01/Dec/2026:10:02:00 +0000] "GET /missing HTTP/1.1" 404 100 "-" "Googlebot/2.1"',
            '66.249.66.1 - - [01/Dec/2026:10:03:00 +0000] "GET /missing HTTP/1.1" 404 100 "-" "Googlebot/2.1"',
        ]) + "\n",
        encoding="utf-8",
    )

    synth = IntelligenceSynthesizer()
    report = synth.synthesize("https://example.com/", _base_engine_results(), server_log_paths=[str(log_path)])
    initial_actions = len(report.prioritized_actions)

    synth.attach_server_log_intelligence(
        report,
        server_log_paths=[str(log_path)],
        site_crawl=SiteCrawlResult(pages_crawled=1),
    )
    assert len([p for p in report.provenance if p.engine == "server_log_intelligence_analyzer"]) == 1
    assert len(report.prioritized_actions) == initial_actions


# ---------------------------------------------------------------------------
# Issue C — MCP Remains Intentionally CLI-Only (Option C2)
# ---------------------------------------------------------------------------


def test_mcp_rankintel_audit_remains_cli_only_for_server_logs(monkeypatch: pytest.MonkeyPatch):
    sig = inspect.signature(mcp_server.rankintel_audit)
    assert "server_logs" not in sig.parameters
    assert "server_log" not in sig.parameters

    class _FakeCollector:
        def __init__(self, **kw: Any) -> None:
            pass

        def collect(self, url: str, **kwargs: Any) -> Dict[str, EngineResult]:
            return _base_engine_results(url)

    monkeypatch.setattr(mcp_server, "EvidenceCollector", _FakeCollector)
    out = mcp_server.rankintel_audit("https://example.com/", deep_crawl=False)

    assert out["server_log_summary"]["status"] == "NOT_CONFIGURED"
    assert out["server_log_summary"]["execution_scope"] == "cli_only"
    assert "CLI-only" in out["server_log_summary"]["note"]


# ---------------------------------------------------------------------------
# Issue D — Always-Zero Score Placeholders & Availability Metadata
# ---------------------------------------------------------------------------


def test_legacy_zero_scores_preserved_with_explicit_availability_states(monkeypatch: pytest.MonkeyPatch):
    results_4 = _base_engine_results()
    synth = IntelligenceSynthesizer()
    rep_4 = synth.synthesize("https://example.com/", results_4)

    # Zero placeholders intact for backward compatibility & formula invariance
    assert rep_4.security_score == 0
    assert rep_4.image_seo_score == 0
    assert rep_4.accessibility_score == 0
    assert rep_4.site_health_score == 0
    assert rep_4.score_formula_mode == "4_engine"
    expected_4 = round(
        rep_4.technical_health_score * 0.35
        + rep_4.geo_readiness_score * 0.30
        + rep_4.trust_score * 0.20
        + rep_4.performance_score * 0.15
    )
    assert rep_4.overall_health_score == expected_4

    states = rep_4.score_availability_states
    assert states["security_score"] == "NOT_APPLICABLE_STATUS_ONLY"
    assert states["image_seo_score"] == "NOT_APPLICABLE_STATUS_ONLY"
    assert states["accessibility_score"] == "NOT_APPLICABLE_STATUS_ONLY"
    assert states["site_health_score"] == "UNAVAILABLE_NOT_COMPUTED"
    assert states["performance_score"] == "AVAILABLE"
    assert states["keyword_score"] == "UNAVAILABLE_DISABLED"

    # JSON & MCP parity
    dumped = json.loads(JsonReporter.render_audit(rep_4))
    assert dumped["score_availability_states"] == states

    results_3 = _base_engine_results()
    results_3.pop("performance_engine")
    rep_3 = synth.synthesize("https://example.com/", results_3)
    assert rep_3.score_formula_mode == "3_engine"
    assert rep_3.score_availability_states["performance_score"] == "UNAVAILABLE"

    class _FakeCollector:
        def __init__(self, **kw: Any) -> None:
            pass

        def collect(self, url: str, **kwargs: Any) -> Dict[str, EngineResult]:
            return _base_engine_results(url)

    monkeypatch.setattr(mcp_server, "EvidenceCollector", _FakeCollector)
    mcp_out = mcp_server.rankintel_audit("https://example.com/")
    assert mcp_out["score_availability_states"]["security_score"] == "NOT_APPLICABLE_STATUS_ONLY"
    assert mcp_out["score_availability_states"]["site_health_score"] == "UNAVAILABLE_NOT_COMPUTED"
