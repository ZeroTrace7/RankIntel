"""
Performance Engine — Core Web Vitals & Server Latency Telemetry.
Integrates with Google PageSpeed Insights API with PlaywrightLabCwvFallback
and local network latency fallback.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import statistics
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests

from rankintel.models.schema import (
    EngineResult,
    LabAssetSummary,
    LabFailedResource,
    LabLcpAttribution,
    LabMeasurementStatus,
    LabRunObservation,
    PerformanceEvidence,
    PerformanceFinding,
    PerformanceMetric,
    PlaywrightLabViewportEvidence,
)
from rankintel.references.cwv_thresholds import CWV_THRESHOLDS
from rankintel.security.ssrf import (
    SSRFBlockedError,
    install_playwright_ssrf_guard,
    safe_requests_get,
    validate_url_for_fetch,
)

logger = logging.getLogger(__name__)

_SENSITIVE_PARAM_TOKENS = (
    "token",
    "key",
    "api_key",
    "apikey",
    "secret",
    "password",
    "passwd",
    "pwd",
    "auth",
    "authorization",
    "jwt",
    "session",
    "sid",
    "cookie",
    "sig",
    "signature",
    "access_token",
    "refresh_token",
    "id_token",
    "client_secret",
    "credential",
    "private",
    "bearer",
)

_CRITICAL_RESOURCE_TYPES = {"document", "stylesheet", "script", "font"}

_EXCESSIVE_TRANSFER_BYTES = 3_000_000  # 3.0 MB measured wire transfer threshold
_HEAVY_MEDIA_MIN_BYTES = 50_000  # 50 KB threshold for image/font attribution list
_OVERSIZED_IMAGE_MIN_BYTES = 100_000  # 100 KB minimum to avoid flagging small UI icons

_PERF_INIT_JS = r"""
(() => {
  if (window.__rankintelPerf) return;
  const state = {
    lcpEntries: [],
    clsValue: 0,
    fcpMs: null,
    hasLcpObserver: false,
    hasLayoutShiftObserver: false,
    hasPaintObserver: false,
  };
  window.__rankintelPerf = state;

  if (typeof PerformanceObserver === 'undefined') return;
  const supported = PerformanceObserver.supportedEntryTypes || [];

  try {
    if (supported.includes('largest-contentful-paint')) {
      state.hasLcpObserver = true;
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          let elType = null;
          let selector = null;
          if (entry.element) {
            elType = entry.element.tagName ? entry.element.tagName.toLowerCase() : null;
            const id = entry.element.id ? `#${entry.element.id}` : '';
            const cls = (typeof entry.element.className === 'string' && entry.element.className.trim())
              ? '.' + entry.element.className.trim().split(/\s+/).slice(0, 2).join('.')
              : '';
            selector = `${elType || 'el'}${id}${cls}`.slice(0, 120);
          }
          state.lcpEntries.push({
            startTime: entry.startTime,
            size: entry.size || 0,
            url: entry.url || null,
            elementType: elType,
            selector: selector,
          });
        }
      }).observe({ type: 'largest-contentful-paint', buffered: true });
    }
  } catch (e) {}

  try {
    if (supported.includes('layout-shift')) {
      state.hasLayoutShiftObserver = true;
      let sessionValue = 0;
      let sessionEntries = [];
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          if (!entry.hadRecentInput) {
            const first = sessionEntries[0];
            const last = sessionEntries[sessionEntries.length - 1];
            if (
              sessionValue &&
              last &&
              entry.startTime - last.startTime < 1000 &&
              entry.startTime - first.startTime < 5000
            ) {
              sessionValue += entry.value;
              sessionEntries.push(entry);
            } else {
              sessionValue = entry.value;
              sessionEntries = [entry];
            }
            if (sessionValue > state.clsValue) {
              state.clsValue = sessionValue;
            }
          }
        }
      }).observe({ type: 'layout-shift', buffered: true });
    }
  } catch (e) {}

  try {
    if (supported.includes('paint')) {
      state.hasPaintObserver = true;
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          if (entry.name === 'first-contentful-paint' && state.fcpMs === null) {
            state.fcpMs = entry.startTime;
          }
        }
      }).observe({ type: 'paint', buffered: true });
    }
  } catch (e) {}
})();
"""

_DOM_TELEMETRY_JS = r"""
() => {
  const nav = performance.getEntriesByType('navigation')[0] || null;
  const paintEntries = performance.getEntriesByName('first-contentful-paint');
  const fcpEntry = paintEntries && paintEntries.length ? paintEntries[0] : null;
  const perfState = window.__rankintelPerf || {};

  const resources = performance.getEntriesByType('resource').map((r) => ({
    name: r.name,
    initiatorType: r.initiatorType || 'other',
    transferSize: typeof r.transferSize === 'number' ? r.transferSize : 0,
    encodedBodySize: typeof r.encodedBodySize === 'number' ? r.encodedBodySize : 0,
    decodedBodySize: typeof r.decodedBodySize === 'number' ? r.decodedBodySize : 0,
    duration: typeof r.duration === 'number' ? r.duration : 0,
    renderBlockingStatus: r.renderBlockingStatus || null,
  }));

  const images = Array.from(document.querySelectorAll('img')).slice(0, 60).map((img) => ({
    src: img.currentSrc || img.getAttribute('src') || '',
    naturalWidth: img.naturalWidth || 0,
    naturalHeight: img.naturalHeight || 0,
    clientWidth: img.clientWidth || 0,
    clientHeight: img.clientHeight || 0,
    complete: !!img.complete,
  }));

  const failedFonts = [];
  if (document.fonts && typeof document.fonts.forEach === 'function') {
    document.fonts.forEach((f) => {
      if (f.status === 'error') {
        failedFonts.push(`${f.family || 'unknown'} (${f.weight || 'normal'})`);
      }
    });
  }

  let ttfbMs = null;
  let docTransfer = null;
  if (nav) {
    if (typeof nav.responseStart === 'number' && nav.responseStart >= 0) {
      ttfbMs = Math.max(0, nav.responseStart - (nav.activationStart || 0));
    }
    if (typeof nav.transferSize === 'number' && nav.transferSize > 0) {
      docTransfer = nav.transferSize;
    }
  }

  const fcpMs = (fcpEntry && typeof fcpEntry.startTime === 'number')
    ? fcpEntry.startTime
    : (typeof perfState.fcpMs === 'number' ? perfState.fcpMs : null);

  return {
    ttfbMs,
    docTransfer,
    fcpMs,
    lcpEntries: Array.isArray(perfState.lcpEntries) ? perfState.lcpEntries : [],
    clsValue: perfState.hasLayoutShiftObserver ? perfState.clsValue : null,
    hasLcpObserver: !!perfState.hasLcpObserver,
    hasLayoutShiftObserver: !!perfState.hasLayoutShiftObserver,
    resources,
    images,
    failedFonts,
    devicePixelRatio: window.devicePixelRatio || 1,
    userAgent: navigator.userAgent || null,
  };
}
"""


def sanitize_url_for_reporting(raw_url: Optional[str]) -> str:
    """Redact credentials, tokens, and sensitive query parameters from reported URLs."""
    if not raw_url:
        return ""
    text = str(raw_url).strip()
    if text.lower().startswith("data:"):
        if len(text) > 80:
            prefix = text.split(",", 1)[0][:48]
            return f"{prefix},[truncated:{len(text)} chars]"
        return text

    try:
        parsed = urlparse(text)
        netloc = parsed.netloc
        if "@" in netloc:
            _, host = netloc.rsplit("@", 1)
            netloc = f"[REDACTED]@{host}"

        if parsed.query:
            redacted_pairs: List[Tuple[str, str]] = []
            for k, v in parse_qsl(parsed.query, keep_blank_values=True):
                k_low = k.lower()
                if any(tok in k_low for tok in _SENSITIVE_PARAM_TOKENS):
                    redacted_pairs.append((k, "[REDACTED]"))
                else:
                    redacted_pairs.append((k, v))
            query = urlencode(redacted_pairs)
        else:
            query = ""

        return urlunparse((parsed.scheme, netloc, parsed.path, parsed.params, query, ""))
    except Exception:
        return text[:200]


def _median_or_none(values: List[float]) -> Optional[float]:
    clean = [v for v in values if v is not None]
    if not clean:
        return None
    return float(statistics.median(clean))


def _evaluate_cwv_status(metric_name: str, value: Optional[float]) -> Optional[str]:
    """Evaluate a metric value (LCP/TTFB in ms, CLS in unitless score) using CWV_THRESHOLDS."""
    if value is None:
        return None
    spec = CWV_THRESHOLDS.get(metric_name)
    if not spec:
        return None
    val_for_spec = value / 1000.0 if spec.get("unit") == "s" else value
    if val_for_spec <= spec["good"]:
        return "GOOD"
    if val_for_spec <= spec["needs_improvement"]:
        return "NEEDS_IMPROVEMENT"
    return "POOR"


def _detect_waf_block(status_code: Optional[int], headers: Dict[str, str], html: str) -> Tuple[bool, Optional[str], List[str]]:
    """Reuse RetrievalReadinessEngine WAF detection conservatively."""
    try:
        from rankintel.engines.retrieval_readiness_engine import RetrievalReadinessEngine

        waf = RetrievalReadinessEngine.detect_waf_and_challenges(
            status_code=status_code or 0,
            response_headers=headers or {},
            raw_html=html or "",
        )
        return waf.is_blocked, waf.waf_provider, list(waf.challenge_indicators)
    except Exception:
        is_blocked = status_code in (403, 429, 503)
        return is_blocked, None, ([f"HTTP {status_code}"] if is_blocked else [])


class PlaywrightLabCwvFallback:
    """
    Browser-based laboratory performance measurement fallback.
    Captures mobile (375x812) and desktop (1440x900) lab observations via Playwright Chromium.
    Never claims CrUX real-user field status or unapplied network/CPU throttling.
    """

    VIEWPORTS: Dict[str, Dict[str, Any]] = {
        "mobile": {
            "width": 375,
            "height": 812,
            "device_scale_factor": 2.0,
            "is_mobile": True,
            "has_touch": True,
        },
        "desktop": {
            "width": 1440,
            "height": 900,
            "device_scale_factor": 1.0,
            "is_mobile": False,
            "has_touch": False,
        },
    }

    def __init__(self, runs_per_viewport: int = 2, navigation_timeout_ms: int = 25000):
        self.runs_per_viewport = max(1, runs_per_viewport)
        self.navigation_timeout_ms = max(3000, navigation_timeout_ms)

    def measure_sync(self, url: str) -> Tuple[PlaywrightLabViewportEvidence, PlaywrightLabViewportEvidence]:
        """Run dual-viewport Playwright lab measurements synchronously."""
        coro = self.measure_async(url)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, coro).result()
        return asyncio.run(coro)

    async def measure_async(self, url: str) -> Tuple[PlaywrightLabViewportEvidence, PlaywrightLabViewportEvidence]:
        """Launch Chromium once and measure both mobile and desktop viewports safely."""
        validate_url_for_fetch(url)
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            msg = f"Playwright package unavailable: {exc}"
            return (
                self._make_unavailable("mobile", msg),
                self._make_unavailable("desktop", msg),
            )

        browser = None
        try:
            async with async_playwright() as p:
                try:
                    browser = await p.chromium.launch(headless=True)
                except Exception as exc:
                    msg = f"Chromium browser launch failed: {exc}"
                    logger.warning("PlaywrightLabCwvFallback unavailable: %s", msg)
                    return (
                        self._make_unavailable("mobile", msg),
                        self._make_unavailable("desktop", msg),
                    )

                browser_version = getattr(browser, "version", None)
                mobile_ev = await self._measure_viewport(browser, browser_version, url, "mobile")
                desktop_ev = await self._measure_viewport(browser, browser_version, url, "desktop")
                return mobile_ev, desktop_ev
        except SSRFBlockedError:
            raise
        except Exception as exc:
            msg = f"Playwright execution failed: {exc}"
            logger.warning("PlaywrightLabCwvFallback error: %s", msg)
            return (
                self._make_error("mobile", msg),
                self._make_error("desktop", msg),
            )
        finally:
            if browser is not None:
                try:
                    await browser.close()
                except Exception:
                    pass

    def _make_unavailable(self, vp_name: str, reason: str) -> PlaywrightLabViewportEvidence:
        spec = self.VIEWPORTS[vp_name]
        return PlaywrightLabViewportEvidence(
            status=LabMeasurementStatus.UNAVAILABLE,
            observed_at=datetime.now(timezone.utc).isoformat(),
            viewport_width=spec["width"],
            viewport_height=spec["height"],
            device_scale_factor=spec["device_scale_factor"],
            is_mobile=spec["is_mobile"],
            error_message=reason,
            limitations=[reason],
        )

    def _make_error(self, vp_name: str, reason: str) -> PlaywrightLabViewportEvidence:
        spec = self.VIEWPORTS[vp_name]
        return PlaywrightLabViewportEvidence(
            status=LabMeasurementStatus.ERROR,
            observed_at=datetime.now(timezone.utc).isoformat(),
            viewport_width=spec["width"],
            viewport_height=spec["height"],
            device_scale_factor=spec["device_scale_factor"],
            is_mobile=spec["is_mobile"],
            error_message=reason,
            limitations=[reason],
        )

    async def _measure_viewport(
        self,
        browser: Any,
        browser_version: Optional[str],
        url: str,
        vp_name: str,
    ) -> PlaywrightLabViewportEvidence:
        spec = self.VIEWPORTS[vp_name]
        runs: List[LabRunObservation] = []
        run_payloads: List[Dict[str, Any]] = []
        waf_blocked = False
        waf_provider: Optional[str] = None
        last_error: Optional[str] = None

        for run_idx in range(1, self.runs_per_viewport + 1):
            obs, payload = await self._run_single_navigation(browser, url, spec, run_idx)
            runs.append(obs)
            run_payloads.append(payload)
            if payload.get("waf_blocked"):
                waf_blocked = True
                waf_provider = payload.get("waf_provider")
                last_error = payload.get("error_message")
                break
            if payload.get("error_message"):
                last_error = payload.get("error_message")

        successful_payloads = [p for p in run_payloads if p.get("succeeded")]
        observed_at = datetime.now(timezone.utc).isoformat()
        base_limitations = [
            "Laboratory browser measurement using viewport emulation only; does not simulate real mobile CPU or cellular network conditions.",
            "Unthrottled local network and CPU (no synthetic network/CPU throttling applied).",
            "INP_FIELD_DATA_UNAVAILABLE: Interaction to Next Paint (INP) is a field Core Web Vital and is not measured by Playwright lab runs.",
        ]

        if waf_blocked:
            return PlaywrightLabViewportEvidence(
                status=LabMeasurementStatus.BLOCKED,
                observed_at=observed_at,
                url=sanitize_url_for_reporting(url),
                http_status=run_payloads[-1].get("http_status") if run_payloads else None,
                waf_blocked=True,
                waf_provider=waf_provider,
                browser_name="chromium",
                browser_version=browser_version,
                viewport_width=spec["width"],
                viewport_height=spec["height"],
                device_scale_factor=spec["device_scale_factor"],
                is_mobile=spec["is_mobile"],
                run_count=len(runs),
                successful_runs=0,
                runs=runs,
                error_message=last_error or "Target blocked browser navigation (WAF/challenge).",
                limitations=base_limitations + [f"Navigation blocked by WAF/interstitial ({waf_provider or 'HTTP block'})."],
            )

        if not successful_payloads:
            return PlaywrightLabViewportEvidence(
                status=LabMeasurementStatus.ERROR,
                observed_at=observed_at,
                url=sanitize_url_for_reporting(url),
                http_status=run_payloads[-1].get("http_status") if run_payloads else None,
                browser_name="chromium",
                browser_version=browser_version,
                viewport_width=spec["width"],
                viewport_height=spec["height"],
                device_scale_factor=spec["device_scale_factor"],
                is_mobile=spec["is_mobile"],
                run_count=len(runs),
                successful_runs=0,
                runs=runs,
                error_message=last_error or "All navigation runs failed.",
                limitations=base_limitations + [last_error or "Navigation failed across all runs."],
            )

        ttfb_med = _median_or_none([p["ttfb_ms"] for p in successful_payloads if p.get("ttfb_ms") is not None])
        fcp_med = _median_or_none([p["fcp_ms"] for p in successful_payloads if p.get("fcp_ms") is not None])
        lcp_med = _median_or_none([p["lcp_ms"] for p in successful_payloads if p.get("lcp_ms") is not None])
        cls_med = _median_or_none([p["cls"] for p in successful_payloads if p.get("cls") is not None])
        total_bytes_med = _median_or_none([p["total_transfer_bytes"] for p in successful_payloads if p.get("total_transfer_bytes") is not None])
        doc_bytes_med = _median_or_none([p["document_transfer_bytes"] for p in successful_payloads if p.get("document_transfer_bytes") is not None])
        res_count_med = _median_or_none([p["resource_count"] for p in successful_payloads if p.get("resource_count") is not None])

        # Select representative run closest to median LCP (or last successful run)
        rep = successful_payloads[-1]
        if lcp_med is not None:
            lcp_candidates = [p for p in successful_payloads if p.get("lcp_ms") is not None]
            if lcp_candidates:
                rep = min(lcp_candidates, key=lambda p: abs(p["lcp_ms"] - lcp_med))

        # Aggregate failed resources across runs to detect consistent failures
        failed_map: Dict[Tuple[str, Optional[int], str], Tuple[LabFailedResource, int]] = {}
        for p in successful_payloads:
            seen_in_run = set()
            for fr in p.get("failed_resources", []):
                key = (fr.url, fr.status_code, fr.failure_reason)
                if key not in seen_in_run:
                    seen_in_run.add(key)
                    if key in failed_map:
                        existing_fr, cnt = failed_map[key]
                        failed_map[key] = (existing_fr, cnt + 1)
                    else:
                        failed_map[key] = (fr, 1)

        aggregated_failed = [fr for fr, _ in failed_map.values()]
        critical_issues = list(dict.fromkeys(
            issue for p in successful_payloads for issue in p.get("critical_asset_issues", [])
        ))

        core_present = sum(1 for v in (ttfb_med, fcp_med, lcp_med, cls_med) if v is not None)
        limitations = list(base_limitations)
        if core_present < 2:
            status = LabMeasurementStatus.INSUFFICIENT_EVIDENCE
            limitations.append("Insufficient core Web Vitals metrics captured from browser run.")
        elif (
            len(successful_payloads) < len(runs)
            or core_present < 4
            or total_bytes_med is None
        ):
            status = LabMeasurementStatus.PARTIAL
            missing_names = [
                n for n, v in [
                    ("TTFB", ttfb_med),
                    ("FCP", fcp_med),
                    ("LCP", lcp_med),
                    ("CLS", cls_med),
                    ("total_transfer_bytes", total_bytes_med),
                ]
                if v is None
            ]
            if missing_names:
                limitations.append(f"Partial measurement: missing {', '.join(missing_names)}.")
            if len(successful_payloads) < len(runs):
                limitations.append(f"Only {len(successful_payloads)}/{len(runs)} navigation runs succeeded.")
        else:
            status = LabMeasurementStatus.SUCCESS

        if lcp_med is not None:
            lcp_med = round(lcp_med, 1)
        if fcp_med is not None:
            fcp_med = round(fcp_med, 1)
        if ttfb_med is not None:
            ttfb_med = round(ttfb_med, 1)
        if cls_med is not None:
            cls_med = round(cls_med, 4)

        return PlaywrightLabViewportEvidence(
            status=status,
            observed_at=observed_at,
            url=sanitize_url_for_reporting(url),
            final_url=rep.get("final_url"),
            http_status=rep.get("http_status"),
            waf_blocked=False,
            browser_name="chromium",
            browser_version=browser_version,
            viewport_width=spec["width"],
            viewport_height=spec["height"],
            device_scale_factor=spec["device_scale_factor"],
            is_mobile=spec["is_mobile"],
            user_agent=rep.get("user_agent"),
            run_count=len(runs),
            successful_runs=len(successful_payloads),
            aggregation_method="median" if len(successful_payloads) > 1 else "single_run",
            cache_state="cold_fresh_context",
            throttling_profile="none (unthrottled_local_network_and_cpu)",
            ttfb_ms=ttfb_med,
            fcp_ms=fcp_med,
            lcp_ms=lcp_med,
            lcp_status=_evaluate_cwv_status("LCP", lcp_med),
            cls=cls_med,
            cls_status=_evaluate_cwv_status("CLS", cls_med),
            lcp_attribution=rep.get("lcp_attribution"),
            total_transfer_bytes=int(round(total_bytes_med)) if total_bytes_med is not None else None,
            document_transfer_bytes=int(round(doc_bytes_med)) if doc_bytes_med is not None else None,
            resource_count=int(round(res_count_med)) if res_count_med is not None else 0,
            largest_assets=rep.get("largest_assets", []),
            all_assets=rep.get("all_assets", []),
            heavy_images_and_fonts=rep.get("heavy_images_and_fonts", []),
            failed_resources=aggregated_failed,
            critical_asset_issues=critical_issues,
            oversized_image_candidates=rep.get("oversized_image_candidates", []),
            resource_timing_summary=rep.get("resource_timing_summary", {}),
            runs=runs,
            limitations=limitations,
        )

    async def _run_single_navigation(
        self,
        browser: Any,
        url: str,
        spec: Dict[str, Any],
        run_idx: int,
    ) -> Tuple[LabRunObservation, Dict[str, Any]]:
        context = None
        page = None
        cdp = None
        observed_at = datetime.now(timezone.utc).isoformat()
        cdp_requests: Dict[str, Dict[str, Any]] = {}
        failed_resources: List[LabFailedResource] = []
        response_meta: Dict[str, Dict[str, Any]] = {}

        try:
            context = await browser.new_context(
                viewport={"width": spec["width"], "height": spec["height"]},
                device_scale_factor=spec["device_scale_factor"],
                is_mobile=spec["is_mobile"],
                has_touch=spec["has_touch"],
            )
            page = await context.new_page()
            await install_playwright_ssrf_guard(page)
            await page.add_init_script(_PERF_INIT_JS)

            # Attach CDP session for accurate wire transfer bytes (including cross-origin)
            try:
                cdp = await context.new_cdp_session(page)
                await cdp.send("Network.enable")

                def _on_cdp_req(ev: Dict[str, Any]) -> None:
                    req_id = ev.get("requestId")
                    if not req_id:
                        return
                    req = ev.get("request", {})
                    init = ev.get("initiator", {}) or {}
                    cdp_requests[req_id] = {
                        "url": req.get("url", ""),
                        "type": str(ev.get("type", "Other")).lower(),
                        "initiator_type": init.get("type"),
                        "initiator_url": init.get("url"),
                        "status": None,
                        "mime": None,
                        "headers": {},
                        "encoded": 0,
                        "failed": False,
                        "error_text": None,
                    }

                def _on_cdp_resp(ev: Dict[str, Any]) -> None:
                    req_id = ev.get("requestId")
                    rec = cdp_requests.get(req_id)
                    if not rec:
                        return
                    resp_obj = ev.get("response", {})
                    rec["status"] = resp_obj.get("status")
                    rec["mime"] = resp_obj.get("mimeType")
                    raw_hdrs = resp_obj.get("headers") or {}
                    if isinstance(raw_hdrs, dict):
                        rec["headers"] = {str(k).lower(): str(v) for k, v in raw_hdrs.items()}
                    if ev.get("type"):
                        rec["type"] = str(ev.get("type")).lower()

                def _on_cdp_fin(ev: Dict[str, Any]) -> None:
                    req_id = ev.get("requestId")
                    rec = cdp_requests.get(req_id)
                    if rec:
                        rec["encoded"] = int(ev.get("encodedDataLength") or 0)

                def _on_cdp_fail(ev: Dict[str, Any]) -> None:
                    req_id = ev.get("requestId")
                    rec = cdp_requests.get(req_id)
                    if rec:
                        rec["failed"] = True
                        rec["error_text"] = ev.get("errorText") or ev.get("blockedReason") or "network_failure"

                cdp.on("Network.requestWillBeSent", _on_cdp_req)
                cdp.on("Network.responseReceived", _on_cdp_resp)
                cdp.on("Network.loadingFinished", _on_cdp_fin)
                cdp.on("Network.loadingFailed", _on_cdp_fail)
            except Exception:
                cdp = None

            def _on_pw_response(resp: Any) -> None:
                try:
                    r_url = resp.url
                    r_status = resp.status
                    r_type = resp.request.resource_type if resp.request else "other"
                    headers = {str(k).lower(): str(v) for k, v in (resp.headers or {}).items()}
                    clen = headers.get("content-length")
                    response_meta[r_url] = {
                        "status": r_status,
                        "type": r_type,
                        "mime": headers.get("content-type", "").split(";")[0].strip(),
                        "content_length": int(clen) if (clen and str(clen).isdigit()) else None,
                        "cache_control": headers.get("cache-control"),
                        "expires": headers.get("expires"),
                        "etag": headers.get("etag"),
                        "last_modified": headers.get("last-modified"),
                    }
                    if r_status >= 400 and r_type != "document":
                        failed_resources.append(
                            LabFailedResource(
                                url=sanitize_url_for_reporting(r_url),
                                resource_type=r_type,
                                status_code=r_status,
                                failure_reason=f"HTTP {r_status}",
                                is_critical=r_type in _CRITICAL_RESOURCE_TYPES,
                            )
                        )
                except Exception:
                    pass

            def _on_pw_req_failed(req: Any) -> None:
                try:
                    r_type = req.resource_type or "other"
                    if r_type == "document":
                        return
                    failure = req.failure
                    reason = failure if isinstance(failure, str) else (getattr(failure, "error_text", None) or "request_failed")
                    failed_resources.append(
                        LabFailedResource(
                            url=sanitize_url_for_reporting(req.url),
                            resource_type=r_type,
                            status_code=None,
                            failure_reason=str(reason),
                            is_critical=r_type in _CRITICAL_RESOURCE_TYPES,
                        )
                    )
                except Exception:
                    pass

            page.on("response", _on_pw_response)
            page.on("requestfailed", _on_pw_req_failed)

            response = await page.goto(url, wait_until="load", timeout=self.navigation_timeout_ms)
            try:
                await page.wait_for_load_state("networkidle", timeout=2500)
            except Exception:
                pass
            await page.wait_for_timeout(1200)

            status_code = response.status if response else None
            resp_headers = dict(response.headers) if response and getattr(response, "headers", None) else {}
            html = ""
            try:
                html = await page.content()
            except Exception:
                html = ""

            waf_blocked, waf_provider, waf_indicators = _detect_waf_block(status_code, resp_headers, html)
            if waf_blocked:
                err_msg = f"WAF/Challenge block detected (HTTP {status_code or 'unknown'}, provider={waf_provider or 'unknown'})"
                obs = LabRunObservation(
                    run_index=run_idx,
                    observed_at=observed_at,
                    http_status=status_code,
                    status=LabMeasurementStatus.BLOCKED,
                    notes=waf_indicators or [err_msg],
                )
                return obs, {
                    "succeeded": False,
                    "waf_blocked": True,
                    "waf_provider": waf_provider,
                    "http_status": status_code,
                    "error_message": err_msg,
                }

            if response is None or (status_code is not None and status_code >= 400):
                err_msg = f"Target returned HTTP {status_code}" if status_code is not None else "No HTTP response received"
                obs = LabRunObservation(
                    run_index=run_idx,
                    observed_at=observed_at,
                    http_status=status_code,
                    status=LabMeasurementStatus.ERROR,
                    notes=[err_msg],
                )
                return obs, {
                    "succeeded": False,
                    "http_status": status_code,
                    "error_message": err_msg,
                }

            dom_data = await page.evaluate(_DOM_TELEMETRY_JS)
            final_url = sanitize_url_for_reporting(getattr(page, "url", url))

            ttfb_ms = dom_data.get("ttfbMs")
            fcp_ms = dom_data.get("fcpMs")
            cls_val = dom_data.get("clsValue")
            lcp_entries = dom_data.get("lcpEntries") or []
            lcp_last = lcp_entries[-1] if lcp_entries else None
            lcp_ms = float(lcp_last["startTime"]) if lcp_last and lcp_last.get("startTime") is not None else None

            # Merge asset metrics from CDP and Resource Timing
            assets, total_transfer_bytes, doc_transfer_bytes, rt_summary = self._build_asset_telemetry(
                cdp_requests=cdp_requests,
                rt_resources=dom_data.get("resources") or [],
                response_meta=response_meta,
                dom_doc_transfer=dom_data.get("docTransfer"),
                final_url=getattr(page, "url", url),
            )

            # Deduplicate failed_resources (include any CDP failures not already captured)
            seen_fail_keys = {(f.url, f.status_code, f.failure_reason) for f in failed_resources}
            for rec in cdp_requests.values():
                if rec.get("failed") and rec.get("type") != "document":
                    s_url = sanitize_url_for_reporting(rec.get("url"))
                    reason = str(rec.get("error_text") or "cdp_loading_failed")
                    r_type = rec.get("type", "other")
                    key = (s_url, None, reason)
                    if key not in seen_fail_keys:
                        seen_fail_keys.add(key)
                        failed_resources.append(
                            LabFailedResource(
                                url=s_url,
                                resource_type=r_type,
                                status_code=None,
                                failure_reason=reason,
                                is_critical=r_type in _CRITICAL_RESOURCE_TYPES,
                            )
                        )

            # LCP Attribution
            lcp_attr: Optional[LabLcpAttribution] = None
            if lcp_last:
                lcp_raw_url = lcp_last.get("url")
                lcp_clean_url = sanitize_url_for_reporting(lcp_raw_url) if lcp_raw_url else None
                lcp_bytes = None
                if lcp_clean_url:
                    for asset in assets:
                        if asset.url == lcp_clean_url:
                            lcp_bytes = asset.transfer_bytes or asset.encoded_body_bytes
                            break
                lcp_attr = LabLcpAttribution(
                    element_type=lcp_last.get("elementType"),
                    selector=lcp_last.get("selector"),
                    resource_url=lcp_clean_url,
                    resource_size_bytes=lcp_bytes,
                    observation_timestamp_ms=round(float(lcp_last["startTime"]), 1)
                    if lcp_last.get("startTime") is not None
                    else None,
                )

            largest_assets = sorted(
                [a for a in assets if (a.transfer_bytes or 0) > 0],
                key=lambda a: a.transfer_bytes or 0,
                reverse=True,
            )[:10]

            heavy_images_and_fonts = [
                a
                for a in sorted(assets, key=lambda x: x.transfer_bytes or 0, reverse=True)
                if a.resource_type in ("image", "img", "font")
                and (a.transfer_bytes or 0) >= _HEAVY_MEDIA_MIN_BYTES
            ][:10]

            # Critical CSS / font loading problems
            critical_issues: List[str] = []
            for fr in failed_resources:
                if fr.is_critical:
                    critical_issues.append(f"Critical {fr.resource_type} failed ({fr.failure_reason}): {fr.url}")
            for font_err in dom_data.get("failedFonts") or []:
                critical_issues.append(f"Web font failed to load: {font_err}")
            for a in assets:
                if a.resource_type in ("stylesheet", "font") and (a.duration_ms or 0) > 1500:
                    critical_issues.append(
                        f"Slow critical {a.resource_type} ({a.duration_ms:.0f}ms): {a.url}"
                    )

            # Oversized images relative to rendered CSS dimensions
            oversized_candidates: List[Dict[str, Any]] = []
            dpr = float(dom_data.get("devicePixelRatio") or 1.0)
            asset_by_url = {a.url: a for a in assets}
            for img in dom_data.get("images") or []:
                if not img.get("complete"):
                    continue
                nat_w = int(img.get("naturalWidth") or 0)
                nat_h = int(img.get("naturalHeight") or 0)
                cli_w = int(img.get("clientWidth") or 0)
                cli_h = int(img.get("clientHeight") or 0)
                if nat_w <= 0 or cli_w <= 0 or cli_h <= 0:
                    continue
                clean_src = sanitize_url_for_reporting(img.get("src"))
                matched_asset = asset_by_url.get(clean_src)
                t_bytes = matched_asset.transfer_bytes if matched_asset else None
                if t_bytes is None or t_bytes < _OVERSIZED_IMAGE_MIN_BYTES:
                    continue
                budget_w = cli_w * dpr
                if nat_w > budget_w * 2.0:
                    oversized_candidates.append(
                        {
                            "url": clean_src,
                            "transfer_bytes": t_bytes,
                            "natural_width": nat_w,
                            "natural_height": nat_h,
                            "displayed_width": cli_w,
                            "displayed_height": cli_h,
                            "device_pixel_ratio": dpr,
                        }
                    )

            run_obs = LabRunObservation(
                run_index=run_idx,
                observed_at=observed_at,
                http_status=status_code,
                ttfb_ms=round(ttfb_ms, 1) if ttfb_ms is not None else None,
                fcp_ms=round(fcp_ms, 1) if fcp_ms is not None else None,
                lcp_ms=round(lcp_ms, 1) if lcp_ms is not None else None,
                cls=round(float(cls_val), 4) if cls_val is not None else None,
                total_transfer_bytes=total_transfer_bytes,
                document_transfer_bytes=doc_transfer_bytes,
                resource_count=len(assets),
                failed_resource_count=len(failed_resources),
                status=(
                    LabMeasurementStatus.SUCCESS
                    if all(v is not None for v in (ttfb_ms, fcp_ms, lcp_ms, cls_val, total_transfer_bytes))
                    else LabMeasurementStatus.PARTIAL
                ),
            )

            payload = {
                "succeeded": True,
                "http_status": status_code,
                "final_url": final_url,
                "user_agent": dom_data.get("userAgent"),
                "ttfb_ms": ttfb_ms,
                "fcp_ms": fcp_ms,
                "lcp_ms": lcp_ms,
                "cls": cls_val,
                "lcp_attribution": lcp_attr,
                "total_transfer_bytes": total_transfer_bytes,
                "document_transfer_bytes": doc_transfer_bytes,
                "resource_count": len(assets),
                "largest_assets": largest_assets,
                "all_assets": assets,
                "heavy_images_and_fonts": heavy_images_and_fonts,
                "failed_resources": failed_resources,
                "critical_asset_issues": critical_issues,
                "oversized_image_candidates": oversized_candidates,
                "resource_timing_summary": rt_summary,
            }
            return run_obs, payload

        except Exception as exc:
            err_msg = f"Navigation run {run_idx} error: {exc}"
            obs = LabRunObservation(
                run_index=run_idx,
                observed_at=observed_at,
                status=LabMeasurementStatus.ERROR,
                notes=[err_msg],
            )
            return obs, {
                "succeeded": False,
                "error_message": err_msg,
            }
        finally:
            if cdp is not None:
                try:
                    await cdp.detach()
                except Exception:
                    pass
            if page is not None:
                try:
                    await page.close()
                except Exception:
                    pass
            if context is not None:
                try:
                    await context.close()
                except Exception:
                    pass

    @staticmethod
    def _build_asset_telemetry(
        cdp_requests: Dict[str, Dict[str, Any]],
        rt_resources: List[Dict[str, Any]],
        response_meta: Dict[str, Dict[str, Any]],
        dom_doc_transfer: Optional[int],
        final_url: str,
    ) -> Tuple[List[LabAssetSummary], Optional[int], Optional[int], Dict[str, Any]]:
        """Combine CDP wire bytes with Resource Timing durations and response metadata."""
        rt_by_url: Dict[str, Dict[str, Any]] = {}
        for r in rt_resources:
            u = r.get("name")
            if u and u not in rt_by_url:
                rt_by_url[u] = r

        assets_by_url: Dict[str, LabAssetSummary] = {}
        request_counts: Dict[str, int] = {}
        doc_transfer: Optional[int] = int(dom_doc_transfer) if dom_doc_transfer else None
        has_cdp_bytes = any((rec.get("encoded") or 0) > 0 for rec in cdp_requests.values())

        if cdp_requests:
            for rec in cdp_requests.values():
                if rec.get("failed"):
                    continue
                raw_u = rec.get("url") or ""
                clean_u = sanitize_url_for_reporting(raw_u)
                if not clean_u:
                    continue
                request_counts[clean_u] = request_counts.get(clean_u, 0) + 1
                rt = rt_by_url.get(raw_u, {})
                meta = response_meta.get(raw_u, {})
                cdp_hdrs = rec.get("headers") or {}
                r_type = rec.get("type") or meta.get("type") or rt.get("initiatorType") or "other"
                encoded_bytes = int(rec.get("encoded") or 0)
                rt_transfer = int(rt.get("transferSize") or 0)
                clen = meta.get("content_length")

                if encoded_bytes > 0:
                    transfer = encoded_bytes
                    method = "cdp_network_transfer"
                elif rt_transfer > 0:
                    transfer = rt_transfer
                    method = "resource_timing_transferSize"
                elif clen is not None:
                    transfer = clen
                    method = "content_length_header"
                else:
                    transfer = None
                    method = "unmeasured"

                if r_type == "document" and doc_transfer is None and transfer is not None:
                    doc_transfer = transfer

                dur = rt.get("duration")
                summary = LabAssetSummary(
                    url=clean_u,
                    resource_type=r_type,
                    transfer_bytes=transfer,
                    encoded_body_bytes=int(rt.get("encodedBodySize") or 0) or None,
                    decoded_body_bytes=int(rt.get("decodedBodySize") or 0) or None,
                    duration_ms=round(float(dur), 1) if dur is not None else None,
                    status_code=rec.get("status") or meta.get("status"),
                    mime_type=rec.get("mime") or meta.get("mime"),
                    measurement_method=method,
                    cache_control=cdp_hdrs.get("cache-control") or meta.get("cache_control"),
                    expires=cdp_hdrs.get("expires") or meta.get("expires"),
                    etag=cdp_hdrs.get("etag") or meta.get("etag"),
                    last_modified=cdp_hdrs.get("last-modified") or meta.get("last_modified"),
                    initiator_type=rec.get("initiator_type") or rt.get("initiatorType"),
                    initiator_url=sanitize_url_for_reporting(rec["initiator_url"]) if rec.get("initiator_url") else None,
                    render_blocking_status=rt.get("renderBlockingStatus"),
                    request_count=request_counts[clean_u],
                    is_critical=(r_type in _CRITICAL_RESOURCE_TYPES),
                )
                if clean_u not in assets_by_url or (transfer or 0) > (assets_by_url[clean_u].transfer_bytes or 0):
                    assets_by_url[clean_u] = summary
                else:
                    assets_by_url[clean_u].request_count = request_counts[clean_u]
        else:
            # Fallback to Resource Timing + Playwright response metadata when CDP is unavailable
            for r in rt_resources:
                raw_u = r.get("name") or ""
                clean_u = sanitize_url_for_reporting(raw_u)
                if not clean_u:
                    continue
                request_counts[clean_u] = request_counts.get(clean_u, 0) + 1
                meta = response_meta.get(raw_u, {})
                rt_transfer = int(r.get("transferSize") or 0)
                clen = meta.get("content_length")
                if rt_transfer > 0:
                    transfer = rt_transfer
                    method = "resource_timing_transferSize"
                elif clen is not None:
                    transfer = clen
                    method = "content_length_header"
                else:
                    transfer = None
                    method = "unmeasured"

                r_type = meta.get("type") or r.get("initiatorType") or "other"
                dur = r.get("duration")
                assets_by_url[clean_u] = LabAssetSummary(
                    url=clean_u,
                    resource_type=r_type,
                    transfer_bytes=transfer,
                    encoded_body_bytes=int(r.get("encodedBodySize") or 0) or None,
                    decoded_body_bytes=int(r.get("decodedBodySize") or 0) or None,
                    duration_ms=round(float(dur), 1) if dur is not None else None,
                    status_code=meta.get("status"),
                    mime_type=meta.get("mime"),
                    measurement_method=method,
                    cache_control=meta.get("cache_control"),
                    expires=meta.get("expires"),
                    etag=meta.get("etag"),
                    last_modified=meta.get("last_modified"),
                    initiator_type=r.get("initiatorType"),
                    render_blocking_status=r.get("renderBlockingStatus"),
                    request_count=request_counts[clean_u],
                    is_critical=(r_type in _CRITICAL_RESOURCE_TYPES),
                )

            if doc_transfer is None:
                clean_final = sanitize_url_for_reporting(final_url)
                final_meta = response_meta.get(final_url, {})
                if final_meta.get("content_length") is not None:
                    doc_transfer = final_meta["content_length"]
                elif clean_final in assets_by_url and assets_by_url[clean_final].transfer_bytes is not None:
                    doc_transfer = assets_by_url[clean_final].transfer_bytes

        assets = list(assets_by_url.values())
        measured_transfers = [a.transfer_bytes for a in assets if a.transfer_bytes is not None]
        if has_cdp_bytes:
            total_transfer = sum(int(rec.get("encoded") or 0) for rec in cdp_requests.values() if not rec.get("failed"))
        elif measured_transfers:
            total_transfer = sum(measured_transfers) + (doc_transfer or 0 if not any(a.resource_type == "document" for a in assets) else 0)
        elif doc_transfer is not None:
            total_transfer = doc_transfer
        else:
            total_transfer = None

        by_type: Dict[str, Dict[str, int]] = {}
        durations = [a.duration_ms for a in assets if a.duration_ms is not None]
        for a in assets:
            bucket = by_type.setdefault(a.resource_type, {"count": 0, "transfer_bytes": 0})
            bucket["count"] += 1
            if a.transfer_bytes:
                bucket["transfer_bytes"] += a.transfer_bytes

        rt_summary = {
            "total_resources": len(assets),
            "measured_transfer_resources": len(measured_transfers),
            "by_type": by_type,
            "avg_duration_ms": round(sum(durations) / len(durations), 1) if durations else None,
            "max_duration_ms": round(max(durations), 1) if durations else None,
        }
        return assets, total_transfer, doc_transfer, rt_summary


class PerformanceEngine:
    """Evaluates Core Web Vitals (LCP, CLS, TBT, INP field, TTFB) using PageSpeed API, Playwright lab fallback, or local probes."""

    PAGESPEED_API_ENDPOINT = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"

    def __init__(
        self,
        api_key: Optional[str] = None,
        no_browser: Optional[bool] = None,
        runs_per_viewport: int = 2,
        navigation_timeout_ms: int = 25000,
    ):
        self.api_key = api_key or os.getenv("PAGESPEED_API_KEY")
        if no_browser is None:
            self.no_browser = os.getenv("RANKINTEL_NO_BROWSER", "").lower() in ("1", "true", "yes")
        else:
            self.no_browser = bool(no_browser)
        self.runs_per_viewport = runs_per_viewport
        self.navigation_timeout_ms = navigation_timeout_ms
        self.playwright_fallback = PlaywrightLabCwvFallback(
            runs_per_viewport=runs_per_viewport,
            navigation_timeout_ms=navigation_timeout_ms,
        )

    def execute(self, url: str, no_browser: Optional[bool] = None) -> EngineResult:
        """Run performance audit pass with strict provenance order: PSI -> Playwright lab -> local_probe."""
        validate_url_for_fetch(url)
        t0 = time.time()
        disable_browser = self.no_browser if no_browser is None else bool(no_browser)

        # 1. Try PageSpeed Insights once (never retry repeatedly to bypass quota limits)
        psi_evidence, psi_status, psi_error = self._query_pagespeed_api_with_status(url)
        if psi_evidence is not None:
            return EngineResult(
                engine_name="performance_engine",
                status="success",
                execution_time_sec=round(time.time() - t0, 2),
                performance=psi_evidence,
            )

        # 2. PSI unavailable / 429 / error -> PlaywrightLabCwvFallback (unless no_browser)
        if disable_browser:
            disabled_reason = "Playwright lab fallback skipped: browser execution disabled via no-browser control."
            mobile_vp = self.playwright_fallback._make_unavailable("mobile", disabled_reason)
            desktop_vp = self.playwright_fallback._make_unavailable("desktop", disabled_reason)
            local_ev = self._measure_local_performance(url)
            local_ev.psi_status = psi_status
            local_ev.psi_error_reason = psi_error
            local_ev.playwright_lab_mobile = mobile_vp
            local_ev.playwright_lab_desktop = desktop_vp
            local_ev.inp_status = "INP_FIELD_DATA_UNAVAILABLE"
            local_ev.limitations.append(disabled_reason)
            local_ev.findings.extend(
                self._build_info_findings(psi_status, psi_error, used_playwright=False, has_crux=False)
            )
            return EngineResult(
                engine_name="performance_engine",
                status="success",
                execution_time_sec=round(time.time() - t0, 2),
                performance=local_ev,
            )

        mobile_vp, desktop_vp = self.playwright_fallback.measure_sync(url)
        has_usable_lab = any(
            vp.status in (LabMeasurementStatus.SUCCESS, LabMeasurementStatus.PARTIAL)
            for vp in (mobile_vp, desktop_vp)
        )

        if has_usable_lab:
            evidence = self._build_playwright_evidence(
                mobile_vp=mobile_vp,
                desktop_vp=desktop_vp,
                psi_status=psi_status,
                psi_error=psi_error,
            )
        else:
            # 3. Playwright unavailable / blocked / timed out / failed -> retain explicit statuses + local_probe
            evidence = self._measure_local_performance(url)
            evidence.psi_status = psi_status
            evidence.psi_error_reason = psi_error
            evidence.playwright_lab_mobile = mobile_vp
            evidence.playwright_lab_desktop = desktop_vp
            evidence.inp_status = "INP_FIELD_DATA_UNAVAILABLE"
            if mobile_vp.error_message:
                evidence.limitations.append(f"Mobile Playwright lab: {mobile_vp.error_message}")
            if desktop_vp.error_message and desktop_vp.error_message != mobile_vp.error_message:
                evidence.limitations.append(f"Desktop Playwright lab: {desktop_vp.error_message}")
            evidence.findings.extend(
                self._build_info_findings(psi_status, psi_error, used_playwright=False, has_crux=False)
            )
            if mobile_vp.waf_blocked or desktop_vp.waf_blocked:
                evidence.notes.append("Playwright lab navigation blocked by WAF/interstitial.")

        return EngineResult(
            engine_name="performance_engine",
            status="success",
            execution_time_sec=round(time.time() - t0, 2),
            performance=evidence,
        )

    def _query_pagespeed_api(self, url: str) -> Optional[PerformanceEvidence]:
        """Backward-compatible helper returning PerformanceEvidence or None."""
        evidence, _, _ = self._query_pagespeed_api_with_status(url)
        return evidence

    def _query_pagespeed_api_with_status(
        self, url: str
    ) -> Tuple[Optional[PerformanceEvidence], str, Optional[str]]:
        """Fetch Core Web Vitals from Google PageSpeed Insights API with explicit status/error reporting."""
        validate_url_for_fetch(url)
        params = {
            "url": url,
            "strategy": "mobile",
        }
        if self.api_key:
            params["key"] = self.api_key

        try:
            resp = requests.get(self.PAGESPEED_API_ENDPOINT, params=params, timeout=12)
            if resp.status_code == 429:
                return None, "HTTP_429", "PageSpeed Insights API returned HTTP 429 (rate limited / quota exhausted)."
            if resp.status_code != 200:
                return None, f"HTTP_{resp.status_code}", f"PageSpeed Insights API returned HTTP {resp.status_code}."

            data = resp.json()
            if isinstance(data, dict) and "error" in data:
                err_obj = data.get("error") or {}
                err_msg = err_obj.get("message") or str(err_obj)
                err_code = err_obj.get("code")
                status_tag = "QUOTA_EXHAUSTED" if err_code == 429 or "quota" in str(err_msg).lower() else "API_ERROR"
                return None, status_tag, f"PageSpeed Insights API error: {err_msg}"

            lighthouse = data.get("lighthouseResult", {}) or {}
            categories = lighthouse.get("categories", {}) or {}
            perf_cat = categories.get("performance", {}) or {}
            raw_score = perf_cat.get("score")

            # Check for CrUX field data first (loadingExperience)
            loading_exp = data.get("loadingExperience", {}) or {}
            crux_metrics = loading_exp.get("metrics", {}) or {}
            has_crux = bool(crux_metrics and "LARGEST_CONTENTFUL_PAINT_MS" in crux_metrics)

            if has_crux:
                score = int((raw_score if raw_score is not None else 0.5) * 100)
                lcp_entry = crux_metrics.get("LARGEST_CONTENTFUL_PAINT_MS", {})
                inp_entry = crux_metrics.get("INTERACTION_TO_NEXT_PAINT", {})
                cls_entry = crux_metrics.get("CUMULATIVE_LAYOUT_SHIFT_SCORE", {})
                ttfb_entry = crux_metrics.get("EXPERIMENTAL_TIME_TO_FIRST_BYTE", {})

                crux_lcp_ms = float(lcp_entry["percentile"]) if "percentile" in lcp_entry else None
                crux_inp_ms = float(inp_entry["percentile"]) if "percentile" in inp_entry else None
                crux_cls_val = (float(cls_entry["percentile"]) / 100.0) if "percentile" in cls_entry else None
                crux_ttfb_ms = float(ttfb_entry["percentile"]) if "percentile" in ttfb_entry else None

                metrics: List[PerformanceMetric] = []
                if crux_lcp_ms is not None:
                    metrics.append(self._evaluate_metric("LCP", crux_lcp_ms / 1000.0))
                if crux_cls_val is not None:
                    metrics.append(self._evaluate_metric("CLS", crux_cls_val))
                if crux_inp_ms is not None:
                    metrics.append(self._evaluate_metric("INP", crux_inp_ms))
                if crux_ttfb_ms is not None:
                    metrics.append(self._evaluate_metric("TTFB", crux_ttfb_ms / 1000.0))

                inp_status = "CRUX_FIELD_AVAILABLE" if crux_inp_ms is not None else "INP_FIELD_DATA_UNAVAILABLE"

                ev = PerformanceEvidence(
                    source="pagespeed_crux_field",
                    measurement_source="pagespeed_crux_field",
                    provenance="CRUX_REAL_USER_FIELD",
                    psi_status="SUCCESS",
                    overall_performance_score=score,
                    ttfb_ms=round(crux_ttfb_ms, 1) if crux_ttfb_ms is not None else 0.0,
                    lcp_ms=round(crux_lcp_ms, 1) if crux_lcp_ms is not None else None,
                    cls=round(crux_cls_val, 3) if crux_cls_val is not None else None,
                    inp_ms=round(crux_inp_ms, 1) if crux_inp_ms is not None else None,
                    tbt_ms=None,
                    inp_status=inp_status,
                    metrics=metrics,
                    passed_audit=score >= 90,
                    notes=[
                        "CrUX field data (75th percentile of real Google users).",
                        "RankIntel performance bands: 90–100=Pass, 50–89=Needs Improvement, <50=Poor (based on Lighthouse scale).",
                    ],
                )
                return ev, "SUCCESS", None

            # Fallback to Lighthouse lab data when actually present in PSI response
            audits = lighthouse.get("audits", {}) or {}
            has_lh_metrics = any(
                k in audits and "numericValue" in (audits.get(k) or {})
                for k in ("largest-contentful-paint", "first-contentful-paint", "cumulative-layout-shift")
            )
            if not has_lh_metrics:
                return None, "NO_DATA", "PageSpeed Insights response contained neither CrUX field metrics nor Lighthouse lab metrics."

            score = int((raw_score if raw_score is not None else 0.5) * 100)
            lcp_raw = audits.get("largest-contentful-paint", {}).get("numericValue")
            cls_raw = audits.get("cumulative-layout-shift", {}).get("numericValue")
            fcp_raw = audits.get("first-contentful-paint", {}).get("numericValue")
            ttfb_raw = audits.get("server-response-time", {}).get("numericValue")
            tbt_raw = audits.get("total-blocking-time", {}).get("numericValue")

            lcp_sec = float(lcp_raw) / 1000.0 if lcp_raw is not None else None
            cls_val = float(cls_raw) if cls_raw is not None else None
            fcp_ms = float(fcp_raw) if fcp_raw is not None else None
            ttfb_sec = float(ttfb_raw) / 1000.0 if ttfb_raw is not None else None
            tbt_ms = float(tbt_raw) if tbt_raw is not None else None

            metrics = []
            if lcp_sec is not None:
                metrics.append(self._evaluate_metric("LCP", lcp_sec))
            if cls_val is not None:
                metrics.append(self._evaluate_metric("CLS", cls_val))
            if ttfb_sec is not None:
                metrics.append(self._evaluate_metric("TTFB", ttfb_sec))

            findings = self._build_info_findings(
                psi_status="SUCCESS",
                psi_error=None,
                used_playwright=False,
                has_crux=False,
                is_lighthouse_lab=True,
            )

            ev = PerformanceEvidence(
                source="pagespeed_lighthouse_lab",
                measurement_source="pagespeed_lighthouse_lab",
                provenance="LIGHTHOUSE_LAB_SIMULATION",
                psi_status="SUCCESS",
                overall_performance_score=score,
                ttfb_ms=round(ttfb_sec * 1000.0, 1) if ttfb_sec is not None else 0.0,
                fcp_ms=round(fcp_ms, 1) if fcp_ms is not None else None,
                lcp_ms=round(lcp_sec * 1000.0, 1) if lcp_sec is not None else None,
                cls=round(cls_val, 3) if cls_val is not None else None,
                inp_ms=None,
                tbt_ms=round(tbt_ms, 1) if tbt_ms is not None else None,
                inp_status="INP_FIELD_DATA_UNAVAILABLE",
                metrics=metrics,
                findings=findings,
                passed_audit=score >= 90,
                notes=[
                    "Lighthouse lab simulation (insufficient CrUX field traffic).",
                    "Total Blocking Time (TBT) reported explicitly as TBT; INP_FIELD_DATA_UNAVAILABLE.",
                    "RankIntel performance bands: 90–100=Pass, 50–89=Needs Improvement, <50=Poor (based on Lighthouse scale).",
                ],
            )
            return ev, "SUCCESS", None

        except requests.Timeout:
            return None, "TIMEOUT", "PageSpeed Insights API request timed out."
        except Exception as exc:
            return None, "API_ERROR", f"PageSpeed Insights API request failed: {exc}"

    def _build_playwright_evidence(
        self,
        mobile_vp: PlaywrightLabViewportEvidence,
        desktop_vp: PlaywrightLabViewportEvidence,
        psi_status: str,
        psi_error: Optional[str],
    ) -> PerformanceEvidence:
        """Assemble PerformanceEvidence from Playwright lab observations without blending sources."""
        mobile_usable = mobile_vp.status in (LabMeasurementStatus.SUCCESS, LabMeasurementStatus.PARTIAL)
        primary_vp = mobile_vp if mobile_usable else desktop_vp
        primary_label = "mobile (375x812)" if mobile_usable else "desktop (1440x900)"

        ttfb_ms = primary_vp.ttfb_ms
        fcp_ms = primary_vp.fcp_ms
        lcp_ms = primary_vp.lcp_ms
        cls_val = primary_vp.cls

        metrics: List[PerformanceMetric] = []
        if lcp_ms is not None:
            metrics.append(self._evaluate_metric("LCP", lcp_ms / 1000.0))
        if cls_val is not None:
            metrics.append(self._evaluate_metric("CLS", cls_val))
        if ttfb_ms is not None:
            metrics.append(self._evaluate_metric("TTFB", ttfb_ms / 1000.0))

        # Preserve RankIntel's existing latency-band heuristic for the legacy overall_performance_score
        # so 3_engine/4_engine/5_engine holistic formulas remain invariant and no custom CWV score is invented.
        if ttfb_ms is not None and ttfb_ms > 0:
            avg_ttfb_sec = ttfb_ms / 1000.0
            if avg_ttfb_sec <= 0.8:
                score = 85
            elif avg_ttfb_sec <= 1.8:
                score = 65
            else:
                score = 35
        else:
            score = 0

        findings = self._build_info_findings(psi_status, psi_error, used_playwright=True, has_crux=False)
        findings.extend(self._classify_lab_findings(mobile_vp, "mobile"))
        findings.extend(self._classify_lab_findings(desktop_vp, "desktop"))

        limitations = list(dict.fromkeys(
            (mobile_vp.limitations or []) + (desktop_vp.limitations or [])
        ))

        notes = [
            f"Playwright lab fallback executed (primary summary reflects {primary_label}; both mobile and desktop recorded separately).",
            "Playwright metrics are laboratory observations, NOT real-user CrUX field data.",
            "INP_FIELD_DATA_UNAVAILABLE: Interaction to Next Paint (INP) requires real-user field telemetry.",
            "overall_performance_score retains RankIntel performance bands from measured TTFB latency (not a Google Lighthouse score).",
        ]

        return PerformanceEvidence(
            source="playwright_lab",
            measurement_source="playwright_lab",
            provenance="PLAYWRIGHT_LAB_BROWSER",
            psi_status=psi_status,
            psi_error_reason=psi_error,
            overall_performance_score=score,
            ttfb_ms=round(ttfb_ms, 1) if ttfb_ms is not None else 0.0,
            fcp_ms=round(fcp_ms, 1) if fcp_ms is not None else None,
            lcp_ms=round(lcp_ms, 1) if lcp_ms is not None else None,
            cls=round(cls_val, 4) if cls_val is not None else None,
            inp_ms=None,
            tbt_ms=None,
            inp_status="INP_FIELD_DATA_UNAVAILABLE",
            playwright_lab_mobile=mobile_vp,
            playwright_lab_desktop=desktop_vp,
            metrics=metrics,
            findings=findings,
            passed_audit=score >= 90,
            notes=notes,
            limitations=limitations,
        )

    @staticmethod
    def _build_info_findings(
        psi_status: str,
        psi_error: Optional[str],
        used_playwright: bool,
        has_crux: bool,
        is_lighthouse_lab: bool = False,
    ) -> List[PerformanceFinding]:
        findings: List[PerformanceFinding] = []
        if not has_crux:
            findings.append(
                PerformanceFinding(
                    code="INFO_CRUX_FIELD_UNAVAILABLE",
                    severity="INFO",
                    title="CrUX real-user field data unavailable",
                    description=psi_error or "Google CrUX real-user field telemetry is unavailable for this URL; INP_FIELD_DATA_UNAVAILABLE.",
                    provenance="pagespeed_insights",
                    evidence={"psi_status": psi_status},
                )
            )
        if used_playwright:
            findings.append(
                PerformanceFinding(
                    code="INFO_PLAYWRIGHT_LAB_FALLBACK_USED",
                    severity="INFO",
                    title="Playwright laboratory fallback measurement used",
                    description="Playwright Chromium lab telemetry collected for mobile (375x812) and desktop (1440x900) after PSI unavailability.",
                    provenance="playwright_lab",
                    evidence={"psi_status": psi_status},
                )
            )
            findings.append(
                PerformanceFinding(
                    code="INFO_LAB_FIELD_PROVENANCE_DISTINCTION",
                    severity="INFO",
                    title="Lab and field measurements have distinct provenance",
                    description="Playwright lab metrics reflect unthrottled synthetic browser loads and are not directly comparable to CrUX 75th-percentile real-user field metrics.",
                    provenance="playwright_lab",
                )
            )
        elif is_lighthouse_lab:
            findings.append(
                PerformanceFinding(
                    code="INFO_LAB_FIELD_PROVENANCE_DISTINCTION",
                    severity="INFO",
                    title="Lab simulation provenance (not real-user CrUX)",
                    description="Metrics originate from Lighthouse lab simulation; INP_FIELD_DATA_UNAVAILABLE (TBT reported separately).",
                    provenance="pagespeed_lighthouse_lab",
                )
            )
        return findings

    @staticmethod
    def _classify_lab_findings(
        vp: PlaywrightLabViewportEvidence,
        vp_label: str,
    ) -> List[PerformanceFinding]:
        """Classify evidence-backed HIGH and MEDIUM findings for a viewport."""
        findings: List[PerformanceFinding] = []
        if vp.status not in (LabMeasurementStatus.SUCCESS, LabMeasurementStatus.PARTIAL):
            return findings

        # LCP thresholds (4000ms HIGH, 2500ms MEDIUM)
        if vp.lcp_ms is not None:
            if vp.lcp_ms > 4000.0:
                findings.append(
                    PerformanceFinding(
                        code=f"LAB_LCP_POOR_{vp_label.upper()}",
                        severity="HIGH",
                        title=f"Poor Lab LCP on {vp_label} ({vp.lcp_ms:.0f} ms)",
                        description=f"Playwright lab LCP on {vp_label} ({vp.viewport_width}x{vp.viewport_height}) measured {vp.lcp_ms:.1f} ms (> 4000 ms POOR threshold).",
                        provenance="playwright_lab",
                        viewport=vp_label,
                        evidence={"lcp_ms": vp.lcp_ms, "threshold_ms": 4000},
                    )
                )
            elif vp.lcp_ms > 2500.0:
                findings.append(
                    PerformanceFinding(
                        code=f"LAB_LCP_NEEDS_IMPROVEMENT_{vp_label.upper()}",
                        severity="MEDIUM",
                        title=f"Slow Lab LCP on {vp_label} ({vp.lcp_ms:.0f} ms)",
                        description=f"Playwright lab LCP on {vp_label} ({vp.viewport_width}x{vp.viewport_height}) measured {vp.lcp_ms:.1f} ms (> 2500 ms NEEDS_IMPROVEMENT threshold).",
                        provenance="playwright_lab",
                        viewport=vp_label,
                        evidence={"lcp_ms": vp.lcp_ms, "threshold_ms": 2500},
                    )
                )

        # CLS thresholds (0.25 HIGH, 0.1 MEDIUM)
        if vp.cls is not None:
            if vp.cls > 0.25:
                findings.append(
                    PerformanceFinding(
                        code=f"LAB_CLS_POOR_{vp_label.upper()}",
                        severity="HIGH",
                        title=f"Poor Lab CLS on {vp_label} ({vp.cls:.3f})",
                        description=f"Playwright lab CLS on {vp_label} ({vp.viewport_width}x{vp.viewport_height}) measured {vp.cls:.4f} (> 0.25 POOR threshold).",
                        provenance="playwright_lab",
                        viewport=vp_label,
                        evidence={"cls": vp.cls, "threshold": 0.25},
                    )
                )
            elif vp.cls > 0.1:
                findings.append(
                    PerformanceFinding(
                        code=f"LAB_CLS_NEEDS_IMPROVEMENT_{vp_label.upper()}",
                        severity="MEDIUM",
                        title=f"Elevated Lab CLS on {vp_label} ({vp.cls:.3f})",
                        description=f"Playwright lab CLS on {vp_label} ({vp.viewport_width}x{vp.viewport_height}) measured {vp.cls:.4f} (> 0.10 NEEDS_IMPROVEMENT threshold).",
                        provenance="playwright_lab",
                        viewport=vp_label,
                        evidence={"cls": vp.cls, "threshold": 0.1},
                    )
                )

        # Critical resource failures (HIGH)
        critical_failures = [fr for fr in vp.failed_resources if fr.is_critical]
        if critical_failures:
            stylesheet_failures = [fr for fr in critical_failures if fr.resource_type == "stylesheet"]
            if stylesheet_failures:
                findings.append(
                    PerformanceFinding(
                        code=f"LAB_STYLESHEET_FAILURE_{vp_label.upper()}",
                        severity="HIGH",
                        title=f"Stylesheet loading failure on {vp_label}",
                        description=f"{len(stylesheet_failures)} stylesheet request(s) failed to load during {vp_label} lab measurement ({stylesheet_failures[0].failure_reason}).",
                        provenance="playwright_lab",
                        viewport=vp_label,
                        evidence={"failed_stylesheets": [f.url for f in stylesheet_failures[:5]]},
                    )
                )
            else:
                findings.append(
                    PerformanceFinding(
                        code=f"LAB_CRITICAL_RESOURCE_FAILURE_{vp_label.upper()}",
                        severity="HIGH",
                        title=f"Critical resource failure on {vp_label}",
                        description=f"{len(critical_failures)} critical resource(s) (script/font/document) failed during {vp_label} lab measurement.",
                        provenance="playwright_lab",
                        viewport=vp_label,
                        evidence={"failed_resources": [f.url for f in critical_failures[:5]]},
                    )
                )

        # Excessive measured transfer weight (MEDIUM)
        if vp.total_transfer_bytes is not None and vp.total_transfer_bytes > _EXCESSIVE_TRANSFER_BYTES:
            mb = vp.total_transfer_bytes / (1024 * 1024)
            top_asset = vp.largest_assets[0].url if vp.largest_assets else "n/a"
            findings.append(
                PerformanceFinding(
                    code=f"LAB_EXCESSIVE_TRANSFER_{vp_label.upper()}",
                    severity="MEDIUM",
                    title=f"Excessive measured page transfer on {vp_label} ({mb:.2f} MB)",
                    description=f"Measured {vp.total_transfer_bytes:,} bytes ({mb:.2f} MB) across {vp.resource_count} resources on {vp_label}; largest asset: {top_asset}.",
                    provenance="playwright_lab",
                    viewport=vp_label,
                    evidence={"total_transfer_bytes": vp.total_transfer_bytes, "resource_count": vp.resource_count},
                )
            )

        # Significantly oversized assets relative to displayed dimensions (MEDIUM)
        if vp.oversized_image_candidates:
            sample = vp.oversized_image_candidates[0]
            findings.append(
                PerformanceFinding(
                    code=f"LAB_OVERSIZED_IMAGE_{vp_label.upper()}",
                    severity="MEDIUM",
                    title=f"Oversized image asset(s) relative to rendered size on {vp_label}",
                    description=(
                        f"{len(vp.oversized_image_candidates)} image(s) exceed 2x displayed pixel budget and 100 KB "
                        f"(e.g. {sample['url']} is {sample['natural_width']}x{sample['natural_height']}px natural vs "
                        f"{sample['displayed_width']}x{sample['displayed_height']}px displayed, {sample['transfer_bytes']:,} bytes)."
                    ),
                    provenance="playwright_lab",
                    viewport=vp_label,
                    evidence={"candidates": vp.oversized_image_candidates[:5]},
                )
            )

        return findings

    def _measure_local_performance(self, url: str) -> PerformanceEvidence:
        """Measure server latency locally with high precision."""
        validate_url_for_fetch(url)
        notes = []
        timings = []

        # Run 2 sequential probe requests to measure TTFB reliably
        for _ in range(2):
            try:
                start = time.perf_counter()
                resp = safe_requests_get(
                    url,
                    headers={"User-Agent": "RankIntel/2.0 (Performance Probe)"},
                    timeout=8,
                    stream=True,
                )
                # Read initial chunk to capture true TTFB
                _ = next(resp.iter_content(chunk_size=1024), b"")
                elapsed = time.perf_counter() - start
                timings.append(elapsed)
            except SSRFBlockedError:
                raise
            except Exception as e:
                notes.append(f"Network probe warning: {e}")

        if not timings:
            return PerformanceEvidence(
                source="unavailable",
                measurement_source="unavailable",
                provenance="UNAVAILABLE",
                overall_performance_score=0,
                ttfb_ms=0.0,
                lcp_ms=None,
                cls=None,
                inp_ms=None,
                tbt_ms=None,
                inp_status="INP_FIELD_DATA_UNAVAILABLE",
                metrics=[],
                passed_audit=False,
                notes=notes + ["Local TTFB probe failed — score excluded from holistic formula."],
            )

        avg_ttfb_sec = sum(timings) / len(timings)
        ttfb_ms = avg_ttfb_sec * 1000.0

        # Heuristic scoring based on official Google thresholds
        if avg_ttfb_sec <= 0.8:
            score = 85
        elif avg_ttfb_sec <= 1.8:
            score = 65
        else:
            score = 35

        ttfb_metric = self._evaluate_metric("TTFB", avg_ttfb_sec)

        return PerformanceEvidence(
            source="local_probe",
            measurement_source="local_probe",
            provenance="LOCAL_HTTP_TTFB_PROBE",
            overall_performance_score=score,
            ttfb_ms=round(ttfb_ms, 1),
            lcp_ms=None,
            cls=None,
            inp_ms=None,
            tbt_ms=None,
            inp_status="INP_FIELD_DATA_UNAVAILABLE",
            metrics=[ttfb_metric],
            passed_audit=score >= 90,
            notes=[
                "Local high-precision TTFB probe (set PAGESPEED_API_KEY for CrUX real-user telemetry).",
                "RankIntel performance bands: 90–100=Pass, 50–89=Needs Improvement, <50=Poor (based on Lighthouse scale).",
            ],
        )

    def _evaluate_metric(self, name: str, val: float) -> PerformanceMetric:
        """Evaluate a metric against CWV_THRESHOLDS."""
        spec = CWV_THRESHOLDS.get(name, {})
        good_th = spec.get("good", 1.0)
        needs_th = spec.get("needs_improvement", 2.0)
        unit = spec.get("unit", "")

        if val <= good_th:
            status = "GOOD"
        elif val <= needs_th:
            status = "NEEDS_IMPROVEMENT"
        else:
            status = "POOR"

        return PerformanceMetric(
            name=name,
            value=round(val, 3),
            unit=unit,
            status=status,
            threshold_good=good_th,
            threshold_poor=needs_th,
        )
