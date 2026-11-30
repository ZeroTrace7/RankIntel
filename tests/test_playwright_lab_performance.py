"""
Comprehensive unit and integration tests for Milestone 2:
PlaywrightLabCwvFallback — Browser-Based Lab Performance Measurement.
"""
from __future__ import annotations

import json
import sys
from types import ModuleType
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

from rankintel.engines.performance_engine import (
    PerformanceEngine,
    PlaywrightLabCwvFallback,
    sanitize_url_for_reporting,
)
from rankintel.evidence.collector import EvidenceCollector
from rankintel.intelligence.synthesizer import IntelligenceSynthesizer
from rankintel.mcp.server import rankintel_audit
from rankintel.models.schema import (
    CloudIntelligenceEvidence,
    EngineResult,
    GeoAeoEvidence,
    KeywordIntelligence,
    LabMeasurementStatus,
    OnPageEvidence,
    PerformanceEvidence,
    RobotsEvidence,
    SchemaEvidence,
)
from rankintel.reporters.json_reporter import JsonReporter
from rankintel.reporters.markdown import MarkdownReporter


def _make_fake_playwright_env(
    *,
    status_code: int = 200,
    html: str = "<html><body><h1>Hello</h1></body></html>",
    headers: Optional[Dict[str, str]] = None,
    dom_payload_by_viewport: Optional[Dict[int, Dict[str, Any]]] = None,
    cdp_requests_by_viewport: Optional[Dict[int, List[Dict[str, Any]]]] = None,
    subresource_responses: Optional[List[Dict[str, Any]]] = None,
    failed_requests: Optional[List[Dict[str, Any]]] = None,
    goto_exception: Optional[Exception] = None,
    launch_exception: Optional[Exception] = None,
    browser_version: str = "135.0.0.0",
):
    """Build a realistic async_playwright mock tracking cleanup calls (cdp/page/context/browser)."""
    tracker = {
        "browser_launched": 0,
        "browser_closed": 0,
        "contexts_created": [],
        "contexts_closed": 0,
        "pages_created": 0,
        "pages_closed": 0,
        "cdp_detached": 0,
    }

    class FakeCDPSession:
        def __init__(self, width: int):
            self.width = width
            self.handlers: Dict[str, Any] = {}

        async def send(self, method: str) -> None:
            return None

        def on(self, event: str, fn: Any) -> None:
            self.handlers[event] = fn

        def emit_all(self) -> None:
            reqs = (cdp_requests_by_viewport or {}).get(self.width, [])
            for idx, r in enumerate(reqs):
                rid = f"req-{idx}"
                if "Network.requestWillBeSent" in self.handlers:
                    self.handlers["Network.requestWillBeSent"](
                        {"requestId": rid, "request": {"url": r["url"]}, "type": r.get("type", "Other")}
                    )
                if r.get("failed"):
                    if "Network.loadingFailed" in self.handlers:
                        self.handlers["Network.loadingFailed"](
                            {"requestId": rid, "errorText": r.get("error_text", "net::ERR_FAILED")}
                        )
                else:
                    if "Network.responseReceived" in self.handlers:
                        self.handlers["Network.responseReceived"](
                            {
                                "requestId": rid,
                                "type": r.get("type", "Other"),
                                "response": {"status": r.get("status", 200), "mimeType": r.get("mime", "text/html")},
                            }
                        )
                    if "Network.loadingFinished" in self.handlers:
                        self.handlers["Network.loadingFinished"](
                            {"requestId": rid, "encodedDataLength": r.get("encoded", 0)}
                        )

        async def detach(self) -> None:
            tracker["cdp_detached"] += 1

    class FakePage:
        def __init__(self, width: int, cdp_holder: List[FakeCDPSession]):
            self.width = width
            self.cdp_holder = cdp_holder
            self.handlers: Dict[str, Any] = {}
            self.url = "https://example.com/"

        async def add_init_script(self, script: str) -> None:
            return None

        def on(self, event: str, fn: Any) -> None:
            self.handlers[event] = fn

        async def goto(self, url: str, wait_until: str = "load", timeout: int = 25000):
            self.url = url
            if goto_exception is not None:
                raise goto_exception
            for cdp in self.cdp_holder:
                cdp.emit_all()
            if "response" in self.handlers:
                for sr in subresource_responses or []:
                    resp_mock = MagicMock()
                    resp_mock.url = sr["url"]
                    resp_mock.status = sr["status"]
                    resp_mock.headers = sr.get("headers", {})
                    resp_mock.request = MagicMock(resource_type=sr.get("type", "other"))
                    self.handlers["response"](resp_mock)
            if "requestfailed" in self.handlers:
                for fr in failed_requests or []:
                    req_mock = MagicMock()
                    req_mock.url = fr["url"]
                    req_mock.resource_type = fr.get("type", "other")
                    req_mock.failure = fr.get("reason", "net::ERR_FAILED")
                    self.handlers["requestfailed"](req_mock)
            main_resp = MagicMock()
            main_resp.status = status_code
            main_resp.headers = headers or {"content-type": "text/html"}
            return main_resp

        async def wait_for_load_state(self, state: str, timeout: int = 2500) -> None:
            return None

        async def wait_for_timeout(self, ms: int) -> None:
            return None

        async def content(self) -> str:
            return html

        async def evaluate(self, script: str) -> Dict[str, Any]:
            default_dom = {
                "ttfbMs": 120.0,
                "docTransfer": 18000,
                "fcpMs": 420.0,
                "lcpEntries": [
                    {
                        "startTime": 780.0,
                        "size": 120000,
                        "url": "https://example.com/hero.webp",
                        "elementType": "img",
                        "selector": "img.hero",
                    }
                ],
                "clsValue": 0.015,
                "hasLcpObserver": True,
                "hasLayoutShiftObserver": True,
                "resources": [
                    {
                        "name": "https://example.com/hero.webp",
                        "initiatorType": "img",
                        "transferSize": 85000,
                        "encodedBodySize": 84000,
                        "decodedBodySize": 84000,
                        "duration": 95.0,
                    }
                ],
                "images": [],
                "failedFonts": [],
                "devicePixelRatio": 2.0 if self.width == 375 else 1.0,
                "userAgent": "Mozilla/5.0 FakeChromium",
            }
            if dom_payload_by_viewport and self.width in dom_payload_by_viewport:
                merged = dict(default_dom)
                merged.update(dom_payload_by_viewport[self.width])
                return merged
            return default_dom

        async def close(self) -> None:
            tracker["pages_closed"] += 1

    class FakeContext:
        def __init__(self, kwargs: Dict[str, Any]):
            self.kwargs = kwargs
            self.width = kwargs["viewport"]["width"]
            self.cdp_holder: List[FakeCDPSession] = []

        async def new_page(self) -> FakePage:
            tracker["pages_created"] += 1
            return FakePage(self.width, self.cdp_holder)

        async def new_cdp_session(self, page: FakePage) -> FakeCDPSession:
            cdp = FakeCDPSession(self.width)
            self.cdp_holder.append(cdp)
            return cdp

        async def close(self) -> None:
            tracker["contexts_closed"] += 1

    class FakeBrowser:
        version = browser_version

        async def new_context(self, **kwargs: Any) -> FakeContext:
            tracker["contexts_created"].append(kwargs)
            return FakeContext(kwargs)

        async def close(self) -> None:
            tracker["browser_closed"] += 1

    class FakeChromium:
        async def launch(self, headless: bool = True) -> FakeBrowser:
            tracker["browser_launched"] += 1
            if launch_exception is not None:
                raise launch_exception
            return FakeBrowser()

    class FakePlaywrightCM:
        async def __aenter__(self):
            pw = MagicMock()
            pw.chromium = FakeChromium()
            return pw

        async def __aexit__(self, exc_type, exc, tb):
            return False

    fake_mod = ModuleType("playwright.async_api")
    fake_mod.async_playwright = lambda: FakePlaywrightCM()  # type: ignore[attr-defined]
    fake_pkg = ModuleType("playwright")
    fake_pkg.async_api = fake_mod  # type: ignore[attr-defined]
    return fake_pkg, fake_mod, tracker


def test_01_psi_valid_crux_field_data_no_playwright():
    """1. PSI returns valid CrUX field data and does not invoke Playwright."""
    engine = PerformanceEngine(api_key="test-key")
    fake_psi = {
        "loadingExperience": {
            "metrics": {
                "LARGEST_CONTENTFUL_PAINT_MS": {"percentile": 1950},
                "INTERACTION_TO_NEXT_PAINT": {"percentile": 110},
                "CUMULATIVE_LAYOUT_SHIFT_SCORE": {"percentile": 4},
                "EXPERIMENTAL_TIME_TO_FIRST_BYTE": {"percentile": 380},
            }
        },
        "lighthouseResult": {"categories": {"performance": {"score": 0.92}}},
    }
    mock_resp = MagicMock(status_code=200)
    mock_resp.json.return_value = fake_psi

    with patch("requests.get", return_value=mock_resp) as mock_get, \
         patch.object(engine.playwright_fallback, "measure_sync") as mock_pw:
        res = engine.execute("https://example.com")

    mock_get.assert_called_once()
    mock_pw.assert_not_called()
    perf = res.performance
    assert perf is not None
    assert perf.source == "pagespeed_crux_field"
    assert perf.provenance == "CRUX_REAL_USER_FIELD"
    assert perf.inp_ms == 110.0
    assert perf.inp_status == "CRUX_FIELD_AVAILABLE"
    assert perf.lcp_ms == 1950.0
    assert perf.cls == 0.04
    assert perf.playwright_lab_mobile is None


def test_02_psi_429_triggers_playwright_fallback_single_psi_call():
    """2. PSI HTTP 429 triggers Playwright fallback without retrying PSI."""
    engine = PerformanceEngine(runs_per_viewport=2)
    fake_pkg, fake_mod, tracker = _make_fake_playwright_env(
        cdp_requests_by_viewport={
            375: [{"url": "https://example.com/", "type": "Document", "encoded": 15000}, {"url": "https://example.com/hero.webp", "type": "Image", "encoded": 85000}],
            1440: [{"url": "https://example.com/", "type": "Document", "encoded": 15000}, {"url": "https://example.com/hero.webp", "type": "Image", "encoded": 120000}],
        }
    )
    mock_429 = MagicMock(status_code=429)

    with patch("requests.get", return_value=mock_429) as mock_get, \
         patch.dict(sys.modules, {"playwright": fake_pkg, "playwright.async_api": fake_mod}):
        res = engine.execute("https://example.com")

    assert mock_get.call_count == 1  # Never retries PSI repeatedly on 429
    perf = res.performance
    assert perf is not None
    assert perf.source == "playwright_lab"
    assert perf.psi_status == "HTTP_429"
    assert perf.playwright_lab_mobile is not None
    assert perf.playwright_lab_desktop is not None
    assert perf.playwright_lab_mobile.status == LabMeasurementStatus.SUCCESS
    assert perf.playwright_lab_desktop.status == LabMeasurementStatus.SUCCESS
    assert tracker["browser_closed"] == 1


def test_03_psi_api_failure_and_playwright_success():
    """3. PSI network/API failure triggers Playwright fallback and succeeds."""
    engine = PerformanceEngine(runs_per_viewport=1)
    fake_pkg, fake_mod, _ = _make_fake_playwright_env(
        cdp_requests_by_viewport={
            375: [{"url": "https://example.com/", "type": "Document", "encoded": 20000}],
            1440: [{"url": "https://example.com/", "type": "Document", "encoded": 22000}],
        }
    )
    with patch("requests.get", side_effect=RuntimeError("PSI DNS failure")), \
         patch.dict(sys.modules, {"playwright": fake_pkg, "playwright.async_api": fake_mod}):
        res = engine.execute("https://example.com")

    perf = res.performance
    assert perf is not None
    assert perf.source == "playwright_lab"
    assert perf.psi_status == "API_ERROR"
    assert perf.lcp_ms == 780.0
    assert perf.cls == 0.015


def test_04_playwright_browser_unavailable_retains_local_probe():
    """4. Playwright unavailable retains explicit UNAVAILABLE status and local_probe."""
    engine = PerformanceEngine(runs_per_viewport=1)
    fake_pkg, fake_mod, tracker = _make_fake_playwright_env(
        launch_exception=RuntimeError("Executable doesn't exist")
    )
    mock_429 = MagicMock(status_code=429)
    mock_local = MagicMock()
    mock_local.iter_content.return_value = iter([b"<html>ok</html>"])

    with patch("requests.get", side_effect=[mock_429, mock_local, mock_local]), \
         patch.dict(sys.modules, {"playwright": fake_pkg, "playwright.async_api": fake_mod}):
        res = engine.execute("https://example.com")

    perf = res.performance
    assert perf is not None
    assert perf.source == "local_probe"
    assert perf.psi_status == "HTTP_429"
    assert perf.playwright_lab_mobile is not None
    assert perf.playwright_lab_mobile.status == LabMeasurementStatus.UNAVAILABLE
    assert perf.playwright_lab_desktop.status == LabMeasurementStatus.UNAVAILABLE
    assert perf.ttfb_ms >= 0.0
    assert perf.inp_status == "INP_FIELD_DATA_UNAVAILABLE"
    assert tracker["browser_launched"] == 1


def test_05_waf_403_response_reports_blocked_and_falls_back_to_local_probe():
    """5. WAF/403 response reports BLOCKED with waf_blocked=True and no fabricated metrics."""
    engine = PerformanceEngine(runs_per_viewport=2)
    fake_pkg, fake_mod, tracker = _make_fake_playwright_env(
        status_code=403,
        html="<html><title>Attention Required! | Cloudflare</title></html>",
        headers={"server": "cloudflare", "cf-mitigated": "challenge"},
    )
    mock_429 = MagicMock(status_code=429)
    mock_local = MagicMock()
    mock_local.iter_content.return_value = iter([b"blocked"])

    with patch("requests.get", side_effect=[mock_429, mock_local, mock_local]), \
         patch.dict(sys.modules, {"playwright": fake_pkg, "playwright.async_api": fake_mod}):
        res = engine.execute("https://protected-site.com")

    perf = res.performance
    assert perf is not None
    assert perf.source == "local_probe"
    assert perf.playwright_lab_mobile.status == LabMeasurementStatus.BLOCKED
    assert perf.playwright_lab_mobile.waf_blocked is True
    assert perf.playwright_lab_mobile.lcp_ms is None
    assert perf.playwright_lab_mobile.cls is None
    assert perf.playwright_lab_mobile.run_count == 1  # Stopped immediately on WAF block
    assert tracker["browser_closed"] == 1


def test_06_navigation_timeout_reports_error_and_cleans_up():
    """6. Bounded navigation timeout produces ERROR status, retains local_probe, and cleans up resources."""
    engine = PerformanceEngine(runs_per_viewport=1, navigation_timeout_ms=5000)
    fake_pkg, fake_mod, tracker = _make_fake_playwright_env(
        goto_exception=TimeoutError("Page.goto: Timeout 5000ms exceeded")
    )
    mock_429 = MagicMock(status_code=429)
    mock_local = MagicMock()
    mock_local.iter_content.return_value = iter([b"ok"])

    with patch("requests.get", side_effect=[mock_429, mock_local, mock_local]), \
         patch.dict(sys.modules, {"playwright": fake_pkg, "playwright.async_api": fake_mod}):
        res = engine.execute("https://slow-site.com")

    perf = res.performance
    assert perf is not None
    assert perf.source == "local_probe"
    assert perf.playwright_lab_mobile.status == LabMeasurementStatus.ERROR
    assert "Timeout" in (perf.playwright_lab_mobile.error_message or "")
    assert tracker["pages_closed"] == tracker["pages_created"] == 2
    assert tracker["contexts_closed"] == 2
    assert tracker["browser_closed"] == 1


def test_07_and_08_mobile_and_desktop_viewport_configurations():
    """7 & 8. Verify explicit Mobile (375x812) and Desktop (1440x900) viewport evidence & environment."""
    engine = PerformanceEngine(runs_per_viewport=2)
    fake_pkg, fake_mod, tracker = _make_fake_playwright_env(
        cdp_requests_by_viewport={
            375: [{"url": "https://example.com/", "type": "Document", "encoded": 12000}],
            1440: [{"url": "https://example.com/", "type": "Document", "encoded": 14000}],
        }
    )
    mock_429 = MagicMock(status_code=429)

    with patch("requests.get", return_value=mock_429), \
         patch.dict(sys.modules, {"playwright": fake_pkg, "playwright.async_api": fake_mod}):
        res = engine.execute("https://example.com")

    perf = res.performance
    mob = perf.playwright_lab_mobile
    desk = perf.playwright_lab_desktop
    assert mob.viewport_width == 375 and mob.viewport_height == 812
    assert mob.is_mobile is True and mob.device_scale_factor == 2.0
    assert mob.run_count == 2 and mob.successful_runs == 2
    assert mob.cache_state == "cold_fresh_context"
    assert "none" in mob.throttling_profile

    assert desk.viewport_width == 1440 and desk.viewport_height == 900
    assert desk.is_mobile is False and desk.device_scale_factor == 1.0
    assert desk.run_count == 2 and desk.successful_runs == 2
    assert len(tracker["contexts_created"]) == 4


def test_09_10_11_lcp_cls_fcp_ttfb_and_findings_thresholds():
    """9, 10, 11. Capture LCP (+attribution), CLS, FCP, TTFB and classify HIGH/MEDIUM findings."""
    engine = PerformanceEngine(runs_per_viewport=1)
    fake_pkg, fake_mod, _ = _make_fake_playwright_env(
        dom_payload_by_viewport={
            375: {
                "ttfbMs": 620.0,
                "fcpMs": 1450.0,
                "lcpEntries": [
                    {
                        "startTime": 4300.0,
                        "size": 250000,
                        "url": "https://example.com/banner.jpg?token=secret123",
                        "elementType": "img",
                        "selector": "img#hero",
                    }
                ],
                "clsValue": 0.31,
            },
            1440: {
                "ttfbMs": 310.0,
                "fcpMs": 950.0,
                "lcpEntries": [
                    {
                        "startTime": 2900.0,
                        "size": 300000,
                        "url": "https://example.com/banner.jpg",
                        "elementType": "img",
                        "selector": "img#hero",
                    }
                ],
                "clsValue": 0.14,
            },
        },
        cdp_requests_by_viewport={
            375: [{"url": "https://example.com/banner.jpg?token=secret123", "type": "Image", "encoded": 240000}],
            1440: [{"url": "https://example.com/banner.jpg", "type": "Image", "encoded": 240000}],
        },
    )
    mock_429 = MagicMock(status_code=429)

    with patch("requests.get", return_value=mock_429), \
         patch.dict(sys.modules, {"playwright": fake_pkg, "playwright.async_api": fake_mod}):
        res = engine.execute("https://example.com")

    perf = res.performance
    assert perf.ttfb_ms == 620.0
    assert perf.fcp_ms == 1450.0
    assert perf.lcp_ms == 4300.0
    assert perf.cls == 0.31
    assert perf.playwright_lab_mobile.lcp_status == "POOR"
    assert perf.playwright_lab_mobile.cls_status == "POOR"
    assert perf.playwright_lab_desktop.lcp_status == "NEEDS_IMPROVEMENT"
    assert perf.playwright_lab_desktop.cls_status == "NEEDS_IMPROVEMENT"

    # LCP attribution preserved and token redacted
    attr = perf.playwright_lab_mobile.lcp_attribution
    assert attr is not None
    assert attr.element_type == "img"
    assert attr.selector == "img#hero"
    assert "secret123" not in (attr.resource_url or "")
    assert "token=%5BREDACTED%5D" in (attr.resource_url or "") or "[REDACTED]" in (attr.resource_url or "")
    assert attr.resource_size_bytes == 240000

    codes = {f.code: f.severity for f in perf.findings}
    assert codes["LAB_LCP_POOR_MOBILE"] == "HIGH"
    assert codes["LAB_CLS_POOR_MOBILE"] == "HIGH"
    assert codes["LAB_LCP_NEEDS_IMPROVEMENT_DESKTOP"] == "MEDIUM"
    assert codes["LAB_CLS_NEEDS_IMPROVEMENT_DESKTOP"] == "MEDIUM"


def test_12_and_13_resource_transfer_redaction_and_failed_resources():
    """12 & 13. Resource transfer bytes, largest assets, URL redaction, and critical failed resources."""
    sanitized = sanitize_url_for_reporting("https://user:pass123@cdn.example.com/app.js?api_key=abc999&v=2")
    assert "pass123" not in sanitized
    assert "abc999" not in sanitized
    assert "v=2" in sanitized

    engine = PerformanceEngine(runs_per_viewport=1)
    fake_pkg, fake_mod, _ = _make_fake_playwright_env(
        cdp_requests_by_viewport={
            375: [
                {"url": "https://example.com/", "type": "Document", "encoded": 25000},
                {"url": "https://example.com/hero.webp?sig=xyz", "type": "Image", "encoded": 180000},
                {"url": "https://example.com/font.woff2", "type": "Font", "encoded": 90000},
            ],
            1440: [
                {"url": "https://example.com/", "type": "Document", "encoded": 25000},
            ],
        },
        subresource_responses=[
            {"url": "https://example.com/styles.css", "status": 500, "type": "stylesheet"},
            {"url": "https://example.com/favicon.ico", "status": 404, "type": "image"},
        ],
    )
    mock_429 = MagicMock(status_code=429)

    with patch("requests.get", return_value=mock_429), \
         patch.dict(sys.modules, {"playwright": fake_pkg, "playwright.async_api": fake_mod}):
        res = engine.execute("https://example.com")

    mob = res.performance.playwright_lab_mobile
    assert mob.total_transfer_bytes == 295000
    assert mob.document_transfer_bytes == 18000
    assert mob.resource_count == 3
    assert len(mob.largest_assets) == 3
    assert mob.largest_assets[0].url.startswith("https://example.com/hero.webp")
    assert "xyz" not in mob.largest_assets[0].url
    assert len(mob.heavy_images_and_fonts) == 2
    assert any(fr.resource_type == "stylesheet" and fr.is_critical for fr in mob.failed_resources)
    assert any(f.code == "LAB_STYLESHEET_FAILURE_MOBILE" and f.severity == "HIGH" for f in res.performance.findings)


def test_14_and_15_inp_field_only_and_tbt_never_reported_as_inp():
    """14 & 15. INP remains field-data-only; Lighthouse TBT is reported as tbt_ms, never INP."""
    engine = PerformanceEngine()
    fake_lh = {
        "lighthouseResult": {
            "categories": {"performance": {"score": 0.78}},
            "audits": {
                "largest-contentful-paint": {"numericValue": 2800},
                "cumulative-layout-shift": {"numericValue": 0.04},
                "first-contentful-paint": {"numericValue": 1200},
                "server-response-time": {"numericValue": 350},
                "total-blocking-time": {"numericValue": 240},
            },
        }
    }
    mock_resp = MagicMock(status_code=200)
    mock_resp.json.return_value = fake_lh

    with patch("requests.get", return_value=mock_resp):
        res = engine.execute("https://small-site.com")

    perf = res.performance
    assert perf.source == "pagespeed_lighthouse_lab"
    assert perf.tbt_ms == 240.0
    assert perf.inp_ms is None
    assert perf.inp_status == "INP_FIELD_DATA_UNAVAILABLE"
    assert all(m.name != "INP" for m in perf.metrics)


def test_16_and_17_json_and_markdown_provenance_rendering():
    """16 & 17. JSON serialization and Markdown provenance distinction render cleanly."""
    engine = PerformanceEngine(runs_per_viewport=1)
    fake_pkg, fake_mod, _ = _make_fake_playwright_env(
        cdp_requests_by_viewport={
            375: [{"url": "https://example.com/", "type": "Document", "encoded": 20000}],
            1440: [{"url": "https://example.com/", "type": "Document", "encoded": 22000}],
        }
    )
    mock_429 = MagicMock(status_code=429)
    with patch("requests.get", return_value=mock_429), \
         patch.dict(sys.modules, {"playwright": fake_pkg, "playwright.async_api": fake_mod}):
        perf_res = engine.execute("https://example.com")

    synthesizer = IntelligenceSynthesizer()
    report = synthesizer.synthesize(
        "https://example.com",
        {
            "advertools_seo": EngineResult(
                engine_name="advertools_seo",
                status="success",
                on_page=OnPageEvidence(url="https://example.com", title="Example Title", status_code=200),
                robots=RobotsEvidence(found=True),
                schema_data=SchemaEvidence(detected_types=["Organization"], has_organization=True),
            ),
            "browser_engine": EngineResult(
                engine_name="browser_engine",
                status="success",
                on_page=OnPageEvidence(url="https://example.com", title="Example Title", status_code=200),
            ),
            "rankintel_geo": EngineResult(
                engine_name="rankintel_geo",
                status="success",
                geo_aeo=GeoAeoEvidence(overall_citability_score=70),
            ),
            "performance_engine": perf_res,
        },
    )

    # JSON round-trip
    raw_json = JsonReporter.render_audit(report)
    parsed = json.loads(raw_json)
    up = parsed["unified_performance"]
    assert up["source"] == "playwright_lab"
    assert up["inp_status"] == "INP_FIELD_DATA_UNAVAILABLE"
    assert up["playwright_lab_mobile"]["viewport_width"] == 375
    assert up["playwright_lab_desktop"]["viewport_width"] == 1440

    # Markdown provenance checks
    md = MarkdownReporter.render(report)
    assert "Playwright lab data" in md
    assert "Mobile (375×812)" in md
    assert "Desktop (1440×900)" in md
    assert "INP_FIELD_DATA_UNAVAILABLE" in md
    assert "HTTP_429" in md


def test_18_no_browser_mode_skips_playwright():
    """18. No-browser mode skips Playwright fallback and falls back to local_probe."""
    engine = PerformanceEngine(no_browser=True)
    mock_429 = MagicMock(status_code=429)
    mock_local = MagicMock()
    mock_local.iter_content.return_value = iter([b"<html>ok</html>"])

    with patch("requests.get", side_effect=[mock_429, mock_local, mock_local]), \
         patch.object(engine.playwright_fallback, "measure_sync") as mock_pw:
        res = engine.execute("https://example.com")

    mock_pw.assert_not_called()
    perf = res.performance
    assert perf.source == "local_probe"
    assert perf.playwright_lab_mobile.status == LabMeasurementStatus.UNAVAILABLE
    assert "no-browser" in (perf.playwright_lab_mobile.error_message or "").lower()

    # Also test EvidenceCollector(no_browser=True)
    collector = EvidenceCollector(no_browser=True)
    assert collector.no_browser is True
    assert collector.performance_engine.no_browser is True


def test_19_formula_invariance():
    """19. Existing 3_engine, 4_engine, 5_engine health score formulas remain invariant."""
    synthesizer = IntelligenceSynthesizer()
    base_results = {
        "advertools_seo": EngineResult(
            engine_name="advertools_seo",
            status="success",
            on_page=OnPageEvidence(
                url="https://example.com",
                title="Enterprise Calibration Lab Services Overview",
                title_length=44,
                meta_description="Accredited calibration and testing services across India with ISO 17025 certified laboratories.",
                meta_desc_length=95,
                h1_count=1,
                status_code=200,
            ),
            robots=RobotsEvidence(found=True),
            schema_data=SchemaEvidence(detected_types=["Organization"], has_organization=True),
        ),
        "browser_engine": EngineResult(
            engine_name="browser_engine",
            status="success",
            on_page=OnPageEvidence(url="https://example.com", status_code=200),
        ),
        "rankintel_geo": EngineResult(
            engine_name="rankintel_geo",
            status="success",
            geo_aeo=GeoAeoEvidence(overall_citability_score=80),
        ),
    }

    rep_3 = synthesizer.synthesize("https://example.com", dict(base_results))
    assert rep_3.score_formula_mode == "3_engine"

    # Compare local_probe (ttfb 200ms -> perf_score=85) vs playwright_lab (ttfb 200ms -> perf_score=85)
    local_results = dict(base_results)
    local_results["performance_engine"] = EngineResult(
        engine_name="performance_engine",
        status="success",
        performance=PerformanceEvidence(source="local_probe", overall_performance_score=85, ttfb_ms=200.0),
    )
    pw_results = dict(base_results)
    pw_results["performance_engine"] = EngineResult(
        engine_name="performance_engine",
        status="success",
        performance=PerformanceEvidence(source="playwright_lab", overall_performance_score=85, ttfb_ms=200.0, lcp_ms=700.0, cls=0.01),
    )

    rep_local = synthesizer.synthesize("https://example.com", local_results)
    rep_pw = synthesizer.synthesize("https://example.com", pw_results)
    assert rep_local.score_formula_mode == "4_engine"
    assert rep_pw.score_formula_mode == "4_engine"
    assert rep_pw.overall_health_score == rep_local.overall_health_score

    # 5_engine invariance
    results_5_local = dict(local_results)
    results_5_pw = dict(pw_results)
    cloud_ev = CloudIntelligenceEvidence(
        available=True,
        keywords=KeywordIntelligence(estimated_monthly_traffic=10_000, total_keywords=50),
    )
    results_5_local["mcp_cloud"] = EngineResult(engine_name="mcp_cloud", status="success", cloud_intelligence=cloud_ev)
    results_5_pw["mcp_cloud"] = EngineResult(engine_name="mcp_cloud", status="success", cloud_intelligence=cloud_ev)
    rep_5_local = synthesizer.synthesize("https://example.com", results_5_local)
    rep_5_pw = synthesizer.synthesize("https://example.com", results_5_pw)
    assert rep_5_local.score_formula_mode == "5_engine"
    assert rep_5_pw.overall_health_score == rep_5_local.overall_health_score


def test_20_browser_resource_cleanup_and_partial_status_and_mcp_output():
    """20. Verify browser/context/page/cdp cleanup, PARTIAL status when metrics missing, and MCP output."""
    engine = PerformanceEngine(runs_per_viewport=2)
    fake_pkg, fake_mod, tracker = _make_fake_playwright_env(
        dom_payload_by_viewport={
            375: {"clsValue": None, "lcpEntries": []},  # missing CLS and LCP -> PARTIAL
            1440: {"clsValue": 0.01},
        },
        cdp_requests_by_viewport={
            375: [{"url": "https://example.com/", "type": "Document", "encoded": 15000}],
            1440: [{"url": "https://example.com/", "type": "Document", "encoded": 15000}],
        },
    )
    mock_429 = MagicMock(status_code=429)

    with patch("requests.get", return_value=mock_429), \
         patch.dict(sys.modules, {"playwright": fake_pkg, "playwright.async_api": fake_mod}):
        res = engine.execute("https://example.com")

    assert res.performance.playwright_lab_mobile.status == LabMeasurementStatus.PARTIAL
    assert res.performance.playwright_lab_desktop.status == LabMeasurementStatus.SUCCESS
    assert tracker["cdp_detached"] == 4
    assert tracker["pages_closed"] == 4
    assert tracker["contexts_closed"] == 4
    assert tracker["browser_closed"] == 1

    # Verify MCP output exposes new fields cleanly
    synthesizer = IntelligenceSynthesizer()
    report = synthesizer.synthesize(
        "https://example.com",
        {
            "advertools_seo": EngineResult(engine_name="advertools_seo", status="success", on_page=OnPageEvidence(title="Test", status_code=200)),
            "rankintel_geo": EngineResult(engine_name="rankintel_geo", status="success", geo_aeo=GeoAeoEvidence(overall_citability_score=60)),
            "performance_engine": res,
        },
    )
    with patch("rankintel.mcp.server.EvidenceCollector"), \
         patch("rankintel.mcp.server.IntelligenceSynthesizer") as mock_synth_cls:
        mock_synth_cls.return_value.synthesize.return_value = report
        mcp_out = rankintel_audit("https://example.com")

    assert mcp_out["performance_source"] == "playwright_lab"
    assert mcp_out["inp_status"] == "INP_FIELD_DATA_UNAVAILABLE"
    assert mcp_out["playwright_lab_mobile"]["viewport_width"] == 375
    assert mcp_out["playwright_lab_desktop"]["viewport_width"] == 1440
