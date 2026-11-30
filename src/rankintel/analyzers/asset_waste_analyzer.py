"""
Milestone 7 - Asset Waste Analyzer (`AssetWasteAnalyzer`).

Evaluates browser-observed and DOM-observed resource usage using already-collected
Playwright/CDP ResourceTiming evidence, ImageSEO evidence, and crawl HTML records.

Strict rules:
- Zero redundant HTTP requests.
- Reuses existing PlaywrightLabCwvFallback / CDP evidence (no second browser engine).
- Separates wire transfer_bytes, encoded_body_bytes, and decoded_body_bytes.
- Never calls an asset uncached solely because a cold browser context downloaded it.
- Reports UNAVAILABLE_UNUSED_RESOURCE_COVERAGE unless explicit coverage instrumentation exists.
- Never double-counts shared cross-page resources in estimated site-wide savings.
- Formula-invariant (advisory only).
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qsl, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from rankintel.crawler.normalizer import UrlNormalizer
from rankintel.models.schema import (
    AssetResourceEvidence,
    AssetTypeSummary,
    AssetWasteEvidence,
    AssetWasteFinding,
    AssetWasteThresholds,
    CrossPageAssetSummary,
    ImageSEOEvidence,
    LabAssetSummary,
    Milestone7Status,
    PerformanceEvidence,
    PlaywrightLabViewportEvidence,
    SiteCrawlResult,
)


_CACHE_BUST_PARAMS = {
    "v", "ver", "version", "cb", "t", "ts", "timestamp", "hash", "rev", "build", "_"
}


class AssetWasteAnalyzer:
    """Deterministic analyzer for browser resource weight, caching, duplicates, and waste."""

    @staticmethod
    def categorize_resource(
        raw_type: Optional[str],
        mime_type: Optional[str] = None,
        url: Optional[str] = None,
    ) -> str:
        rt = (raw_type or "").strip().lower()
        mt = (mime_type or "").strip().lower()
        path = urlsplit(url or "").path.lower() if url else ""

        if rt in ("document",) or "text/html" in mt:
            return "document"
        if rt in ("stylesheet", "css") or "text/css" in mt or path.endswith(".css"):
            return "css"
        if rt in ("script", "js", "javascript") or "javascript" in mt or "ecmascript" in mt or path.endswith((".js", ".mjs")):
            return "javascript"
        if rt in ("font",) or "font/" in mt or "woff" in mt or path.endswith((".woff2", ".woff", ".ttf", ".otf", ".eot")):
            return "font"
        if rt in ("image", "img") or mt.startswith("image/") or path.endswith(
            (".png", ".jpg", ".jpeg", ".webp", ".avif", ".gif", ".svg", ".ico")
        ):
            return "image"
        return "other"

    @staticmethod
    def classify_cache_status(
        cache_control: Optional[str],
        expires: Optional[str],
        etag: Optional[str],
        last_modified: Optional[str],
        http_status: Optional[int],
        measurement_method: str,
        short_cache_max_age_sec: int = 3600,
    ) -> str:
        cc = (cache_control or "").lower().strip()
        exp = (expires or "").strip()

        if cc:
            if "no-store" in cc or "no-cache" in cc:
                return "NO_CACHE_OR_NO_STORE"
            m = re.search(r"(?:s-maxage|max-age)\s*=\s*(\d+)", cc)
            if m:
                max_age = int(m.group(1))
                if max_age == 0:
                    return "NO_CACHE_OR_NO_STORE"
                if max_age <= short_cache_max_age_sec:
                    return "SHORT_TTL"
                return "CACHEABLE"
            if "immutable" in cc:
                return "CACHEABLE"
            if "public" in cc or "private" in cc:
                # Directive without explicit max-age; check Expires if present
                if exp and not exp.startswith(("0", "-1")):
                    return "CACHEABLE"
                return "SHORT_TTL"

        if exp:
            if exp in ("0", "-1") or "1970" in exp:
                return "NO_CACHE_OR_NO_STORE"
            return "CACHEABLE"

        if etag or last_modified:
            # Revalidation validators exist, but explicit caching TTL headers are missing
            return "MISSING_CACHE_HEADERS"

        # Distinguish genuine missing headers vs unmeasured headers
        header_aware_methods = {
            "cdp_network_transfer",
            "cdp_network_headers",
            "content_length_header",
            "playwright_response_headers",
        }
        if measurement_method in header_aware_methods and http_status is not None and http_status < 400:
            return "MISSING_CACHE_HEADERS"
        return "UNAVAILABLE"

    @staticmethod
    def _strip_cache_bust_key(url: str) -> Optional[str]:
        sp = urlsplit(url)
        if not sp.query:
            return None
        params = parse_qsl(sp.query, keep_blank_values=True)
        # Group if query uses common cache-bust params or any query on static asset extensions
        ext_static = sp.path.lower().endswith(
            (".js", ".mjs", ".css", ".png", ".jpg", ".jpeg", ".webp", ".avif", ".woff2", ".woff", ".svg")
        )
        has_cb = any(k.lower() in _CACHE_BUST_PARAMS for k, _ in params)
        if has_cb or ext_static:
            return urlunsplit((sp.scheme.lower(), sp.netloc.lower(), sp.path, "", ""))
        return None

    @classmethod
    def _select_viewport(cls, performance: PerformanceEvidence) -> Tuple[Optional[PlaywrightLabViewportEvidence], str]:
        mob = getattr(performance, "playwright_lab_mobile", None)
        desk = getattr(performance, "playwright_lab_desktop", None)
        if not mob and not desk:
            # Support legacy or nested attribute if ever attached
            lab = getattr(performance, "playwright_lab", None)
            if lab:
                mob = getattr(lab, "mobile", None)
                desk = getattr(lab, "desktop", None)
        if not mob and not desk:
            return None, "none"
        if mob and mob.status.value in ("SUCCESS", "MEASURED", "PARTIAL"):
            return mob, "playwright_lab_mobile"
        if desk and desk.status.value in ("SUCCESS", "MEASURED", "PARTIAL"):
            return desk, "playwright_lab_desktop"
        if mob and mob.waf_blocked:
            return mob, "playwright_lab_mobile_blocked"
        if desk and desk.waf_blocked:
            return desk, "playwright_lab_desktop_blocked"
        return (mob or desk), "playwright_lab_unavailable"

    @classmethod
    def evaluate_page(
        cls,
        url: str,
        performance: Optional[PerformanceEvidence] = None,
        image_seo: Optional[ImageSEOEvidence] = None,
        raw_html: Optional[str] = None,
        response_headers: Optional[Dict[str, str]] = None,
        thresholds: Optional[AssetWasteThresholds] = None,
        unused_coverage_data: Optional[Dict[str, Any]] = None,
    ) -> AssetWasteEvidence:
        """
        Evaluate single-page resource weight, caching, duplicates, and waste from
        already-collected Playwright/CDP, ImageSEO, and HTML DOM evidence.
        """
        cfg = thresholds or AssetWasteThresholds()
        base_host = urlsplit(url).netloc.lower()
        base_bare = base_host[4:] if base_host.startswith("www.") else base_host

        def _is_third_party(res_url: str) -> bool:
            h = urlsplit(res_url).netloc.lower()
            if not h:
                return False
            hb = h[4:] if h.startswith("www.") else h
            return bool(base_bare and hb != base_bare and not hb.endswith(f".{base_bare}"))

        vp: Optional[PlaywrightLabViewportEvidence] = None
        vp_label = "unavailable"
        if performance is not None:
            vp, vp_label = cls._select_viewport(performance)

        # Handle explicit WAF block on browser measurement
        if vp is not None and vp.waf_blocked and not (vp.all_assets or vp.largest_assets):
            return AssetWasteEvidence(
                status=Milestone7Status.BLOCKED,
                scope="single_page",
                measurement_source=vp_label,
                measurement_conditions=f"cache_state={vp.cache_state}; throttling={vp.throttling_profile}",
                thresholds=cfg,
                unused_resource_coverage_status=(
                    "MEASURED" if unused_coverage_data is not None else "UNAVAILABLE_UNUSED_RESOURCE_COVERAGE"
                ),
                unknowns=[f"Browser resource measurement was blocked by WAF/interstitial on {url}."],
                unavailable_items=["CDP / ResourceTiming asset list blocked"],
                limitations=list(vp.limitations or ["Target returned WAF challenge during browser run."]),
            )

        resources: List[AssetResourceEvidence] = []
        measurement_source = "unavailable"
        measurement_conditions = ""
        lcp_url: Optional[str] = None
        lcp_bytes: Optional[int] = None
        doc_transfer_bytes: Optional[int] = None
        reported_total_transfer: Optional[int] = None

        if vp is not None and (vp.all_assets or vp.largest_assets or vp.failed_resources or vp.total_transfer_bytes is not None):
            measurement_source = vp_label
            measurement_conditions = (
                f"viewport={'mobile' if vp.is_mobile else 'desktop'} ({vp.viewport_width}x{vp.viewport_height}); "
                f"cache_state={vp.cache_state}; throttling={vp.throttling_profile}"
            )
            doc_transfer_bytes = vp.document_transfer_bytes
            reported_total_transfer = vp.total_transfer_bytes
            if vp.lcp_attribution and vp.lcp_attribution.resource_url:
                lcp_url = vp.lcp_attribution.resource_url

            lab_items: List[LabAssetSummary] = list(vp.all_assets or vp.largest_assets or [])
            # Merge heavy_images_and_fonts if largest_assets was used as fallback (legacy fixtures)
            seen_lab_urls: Set[str] = {a.url for a in lab_items}
            for h_item in (vp.heavy_images_and_fonts or []):
                if h_item.url not in seen_lab_urls:
                    lab_items.append(h_item)
                    seen_lab_urls.add(h_item.url)

            for a in lab_items:
                cat = cls.categorize_resource(a.resource_type, a.mime_type, a.url)
                norm_u = UrlNormalizer.normalize_for_crawl(a.url) or a.url
                c_status = cls.classify_cache_status(
                    a.cache_control,
                    a.expires,
                    a.etag,
                    a.last_modified,
                    a.status_code,
                    a.measurement_method,
                    short_cache_max_age_sec=cfg.short_cache_max_age_sec,
                )
                is_lcp = bool(lcp_url and (a.url == lcp_url or norm_u == UrlNormalizer.normalize_for_crawl(lcp_url)))
                if is_lcp and a.transfer_bytes is not None:
                    lcp_bytes = a.transfer_bytes
                is_rb: Optional[bool] = None
                if a.render_blocking_status is not None:
                    is_rb = str(a.render_blocking_status).lower() == "blocking"
                resources.append(
                    AssetResourceEvidence(
                        url=a.url,
                        normalized_url=norm_u,
                        resource_category=cat,
                        raw_resource_type=a.resource_type,
                        transfer_bytes=a.transfer_bytes,
                        encoded_body_bytes=a.encoded_body_bytes,
                        decoded_body_bytes=a.decoded_body_bytes,
                        http_status=a.status_code,
                        content_type=a.mime_type,
                        cache_control=a.cache_control,
                        expires=a.expires,
                        etag=a.etag,
                        last_modified=a.last_modified,
                        cache_status=c_status,
                        duration_ms=a.duration_ms,
                        initiator_type=a.initiator_type,
                        initiator_url=a.initiator_url,
                        is_critical=bool(a.is_critical or cat in ("document", "css", "javascript", "font")),
                        is_render_blocking=is_rb,
                        is_lcp_resource=is_lcp,
                        is_third_party=_is_third_party(a.url),
                        request_count=max(1, int(a.request_count or 1)),
                        failed=bool(a.status_code is not None and a.status_code >= 400),
                        measurement_method=a.measurement_method,
                        content_sha256=a.content_sha256,
                        observed_on_pages=[url],
                    )
                )

            for fr in (vp.failed_resources or []):
                norm_fu = UrlNormalizer.normalize_for_crawl(fr.url) or fr.url
                if any(r.url == fr.url for r in resources):
                    for r in resources:
                        if r.url == fr.url:
                            r.failed = True
                            r.failure_reason = fr.failure_reason
                            r.http_status = r.http_status or fr.status_code
                else:
                    cat = cls.categorize_resource(fr.resource_type, None, fr.url)
                    resources.append(
                        AssetResourceEvidence(
                            url=fr.url,
                            normalized_url=norm_fu,
                            resource_category=cat,
                            raw_resource_type=fr.resource_type,
                            http_status=fr.status_code,
                            cache_status="UNAVAILABLE",
                            is_critical=fr.is_critical,
                            is_third_party=_is_third_party(fr.url),
                            request_count=1,
                            failed=True,
                            failure_reason=fr.failure_reason,
                            measurement_method="playwright_failed_request",
                            observed_on_pages=[url],
                        )
                    )
        elif raw_html or image_seo:
            # Partial static DOM fallback (zero extra network calls)
            measurement_source = "static_html_dom_only"
            measurement_conditions = "static_html_parse_only (no browser/CDP transfer bytes collected)"
            seen_dom: Dict[str, AssetResourceEvidence] = {}

            def _add_dom_asset(raw_ref: str, cat: str, raw_type: str, is_crit: bool, rb: Optional[bool] = None) -> None:
                abs_u = urljoin(url, raw_ref)
                norm_u = UrlNormalizer.normalize_for_crawl(abs_u) or abs_u
                if abs_u in seen_dom:
                    seen_dom[abs_u].request_count += 1
                    return
                seen_dom[abs_u] = AssetResourceEvidence(
                    url=abs_u,
                    normalized_url=norm_u,
                    resource_category=cat,
                    raw_resource_type=raw_type,
                    cache_status="UNAVAILABLE",
                    is_critical=is_crit,
                    is_render_blocking=rb,
                    is_third_party=_is_third_party(abs_u),
                    request_count=1,
                    measurement_method="static_html_dom_only",
                    observed_on_pages=[url],
                )

            if raw_html:
                try:
                    soup = BeautifulSoup(raw_html, "html.parser")
                    for img in soup.find_all("img"):
                        src = (img.get("src") or img.get("data-src") or "").strip()
                        if src and not src.startswith("data:"):
                            _add_dom_asset(src, "image", "image", False)
                    for sc in soup.find_all("script", src=True):
                        src = (sc.get("src") or "").strip()
                        if src:
                            in_head = sc.find_parent("head") is not None
                            is_async_defer = sc.has_attr("async") or sc.has_attr("defer") or str(sc.get("type", "")).lower() == "module"
                            _add_dom_asset(src, "javascript", "script", True, rb=(in_head and not is_async_defer))
                    for lk in soup.find_all("link", href=True):
                        rels = [str(x).lower() for x in (lk.get("rel") or [])]
                        if "stylesheet" in rels:
                            href = (lk.get("href") or "").strip()
                            if href:
                                _add_dom_asset(href, "css", "stylesheet", True, rb=True)
                except Exception:
                    pass

            if image_seo and getattr(image_seo, "images", None):
                for im in image_seo.images:
                    src = getattr(im, "src", None)
                    if src and not str(src).startswith("data:"):
                        _add_dom_asset(str(src), "image", "image", False)

            resources = list(seen_dom.values())

        if not resources and reported_total_transfer is None:
            return AssetWasteEvidence(
                status=Milestone7Status.UNAVAILABLE,
                scope="single_page",
                measurement_source=measurement_source,
                measurement_conditions=measurement_conditions,
                thresholds=cfg,
                unused_resource_coverage_status=(
                    "MEASURED" if unused_coverage_data is not None else "UNAVAILABLE_UNUSED_RESOURCE_COVERAGE"
                ),
                unavailable_items=["Browser CDP / ResourceTiming and static asset DOM evidence were unavailable."],
                limitations=["Run with Playwright browser lab enabled to measure wire transfer sizes and cache headers."],
            )

        is_partial = measurement_source == "static_html_dom_only"
        status = Milestone7Status.PARTIAL if is_partial else Milestone7Status.SUCCESS

        return cls._assemble_evidence(
            url=url,
            scope="single_page",
            status=status,
            measurement_source=measurement_source,
            measurement_conditions=measurement_conditions,
            resources=resources,
            reported_total_transfer=reported_total_transfer,
            doc_transfer_bytes=doc_transfer_bytes,
            lcp_url=lcp_url,
            lcp_bytes=lcp_bytes,
            cfg=cfg,
            unused_coverage_data=unused_coverage_data,
        )

    @classmethod
    def _assemble_evidence(
        cls,
        url: str,
        scope: str,
        status: Milestone7Status,
        measurement_source: str,
        measurement_conditions: str,
        resources: List[AssetResourceEvidence],
        reported_total_transfer: Optional[int],
        doc_transfer_bytes: Optional[int],
        lcp_url: Optional[str],
        lcp_bytes: Optional[int],
        cfg: AssetWasteThresholds,
        unused_coverage_data: Optional[Dict[str, Any]] = None,
        cross_page_summary: Optional[CrossPageAssetSummary] = None,
    ) -> AssetWasteEvidence:
        type_summaries: Dict[str, AssetTypeSummary] = {}
        for cat in ("image", "javascript", "css", "font", "document", "other"):
            type_summaries[cat] = AssetTypeSummary(resource_category=cat)

        total_requests = 0
        failed_cnt = 0
        sum_transfer = 0
        has_any_transfer = False
        sum_encoded = 0
        has_any_encoded = False
        sum_decoded = 0
        has_any_decoded = False

        dup_url_requests: List[Dict[str, Any]] = []
        hash_groups: Dict[str, List[AssetResourceEvidence]] = defaultdict(list)
        variant_groups: Dict[str, List[AssetResourceEvidence]] = defaultdict(list)

        for r in resources:
            total_requests += max(1, r.request_count)
            if r.failed:
                failed_cnt += 1
            bucket = type_summaries.setdefault(r.resource_category, AssetTypeSummary(resource_category=r.resource_category))
            bucket.request_count += max(1, r.request_count)
            bucket.unique_urls_count += 1
            if r.failed:
                bucket.failed_count += 1

            if r.transfer_bytes is not None:
                has_any_transfer = True
                sum_transfer += r.transfer_bytes
                bucket.measured_transfer_count += 1
                bucket.total_transfer_bytes = (bucket.total_transfer_bytes or 0) + r.transfer_bytes
            if r.encoded_body_bytes is not None:
                has_any_encoded = True
                sum_encoded += r.encoded_body_bytes
                bucket.total_encoded_body_bytes = (bucket.total_encoded_body_bytes or 0) + r.encoded_body_bytes
            if r.decoded_body_bytes is not None:
                has_any_decoded = True
                sum_decoded += r.decoded_body_bytes
                bucket.total_decoded_body_bytes = (bucket.total_decoded_body_bytes or 0) + r.decoded_body_bytes

            if r.request_count > 1 and scope == "single_page":
                dup_url_requests.append(
                    {"url": r.url, "request_count": r.request_count, "transfer_bytes": r.transfer_bytes}
                )
            if r.content_sha256:
                hash_groups[r.content_sha256].append(r)

            cb_key = cls._strip_cache_bust_key(r.url)
            if cb_key:
                variant_groups[cb_key].append(r)

        duplicate_content_hash_groups: List[Dict[str, Any]] = []
        for sha, grp in sorted(hash_groups.items()):
            distinct_urls = sorted({g.url for g in grp})
            if len(distinct_urls) > 1:
                duplicate_content_hash_groups.append(
                    {
                        "content_sha256": sha,
                        "urls": distinct_urls,
                        "resource_category": grp[0].resource_category,
                        "single_copy_transfer_bytes": grp[0].transfer_bytes,
                    }
                )

        heuristic_query_variant_groups: List[Dict[str, Any]] = []
        for base_path, grp in sorted(variant_groups.items()):
            distinct_urls = sorted({g.url for g in grp})
            if len(distinct_urls) > 1:
                # Exclude if they have confirmed different hashes across every pair
                hashes = {g.content_sha256 for g in grp if g.content_sha256}
                if len(hashes) == len(distinct_urls) and len(hashes) > 1:
                    continue
                heuristic_query_variant_groups.append(
                    {
                        "base_url": base_path,
                        "variant_urls": distinct_urls,
                        "note": "Heuristic query/version variant candidate only; identical bytes unconfirmed without matching content hashes.",
                    }
                )

        total_transfer = sum_transfer if has_any_transfer else reported_total_transfer
        total_encoded = sum_encoded if has_any_encoded else None
        total_decoded = sum_decoded if has_any_decoded else None

        # Trim empty type summaries for cleaner output? Keep non-zero or standard 6 categories. Let's keep categories with requests > 0 for compactness, or all 6? Keeping categories with unique_urls_count > 0 keeps reports clean while deterministic.
        active_summaries = {k: v for k, v in type_summaries.items() if v.unique_urls_count > 0 or k in ("image", "javascript", "css", "font")}

        findings: List[AssetWasteFinding] = []
        facts: List[str] = []
        observed: List[str] = []
        analyses: List[str] = []
        recommendations: List[str] = []
        unknowns: List[str] = []
        unavailable: List[str] = []
        limitations: List[str] = []

        if total_transfer is not None:
            observed.append(
                f"Observed total wire transfer: {total_transfer:,} bytes across {len(resources)} unique resource(s) ({total_requests} request(s))."
            )
        if total_encoded is not None or total_decoded is not None:
            observed.append(
                f"Payload byte breakdown — encodedBodySize: {total_encoded if total_encoded is not None else 'unmeasured'}, "
                f"decodedBodySize: {total_decoded if total_decoded is not None else 'unmeasured'}."
            )
        if measurement_conditions:
            facts.append(f"Measurement context: {measurement_conditions}.")

        # Oversized page payload
        if total_transfer is not None and total_transfer > cfg.oversized_page_transfer_bytes:
            findings.append(
                AssetWasteFinding(
                    finding_id="AW-TOTAL-01",
                    code="AW_OVERSIZED_PAGE_TRANSFER",
                    severity="HIGH",
                    confidence="HIGH",
                    evidence_nature="OBSERVED_MEASUREMENT",
                    title="Total measured page transfer exceeds threshold",
                    description=f"Measured wire transfer ({total_transfer:,} bytes) exceeds {cfg.oversized_page_transfer_bytes:,} bytes.",
                    affected_urls=[url],
                    observed_value=total_transfer,
                    threshold=cfg.oversized_page_transfer_bytes,
                    measurement_conditions=measurement_conditions,
                    recommended_action="Audit the heaviest images, JavaScript bundles, and fonts to reduce cold-load transfer.",
                )
            )

        # Oversized individual resources per category
        cat_limits = {
            "image": cfg.oversized_image_bytes,
            "javascript": cfg.oversized_js_bytes,
            "css": cfg.oversized_css_bytes,
            "font": cfg.oversized_font_bytes,
        }
        oversized_refs: List[str] = []
        for r in resources:
            limit = cat_limits.get(r.resource_category)
            if limit is None:
                continue
            metric_bytes = r.transfer_bytes if r.transfer_bytes is not None else (r.encoded_body_bytes or r.decoded_body_bytes)
            if metric_bytes is not None and metric_bytes > limit:
                oversized_refs.append(r.url)
        if oversized_refs:
            findings.append(
                AssetWasteFinding(
                    finding_id="AW-HEAVY-02",
                    code="AW_OVERSIZED_INDIVIDUAL_ASSETS",
                    severity="MEDIUM",
                    confidence="HIGH",
                    evidence_nature="OBSERVED_MEASUREMENT",
                    title="Individual resources exceed category byte thresholds",
                    description=f"{len(oversized_refs)} resource(s) exceed configured size limits (image {cfg.oversized_image_bytes//1000}KB, JS {cfg.oversized_js_bytes//1000}KB, CSS {cfg.oversized_css_bytes//1000}KB, font {cfg.oversized_font_bytes//1000}KB).",
                    affected_urls=[url],
                    affected_resources=oversized_refs[:20],
                    observed_value=len(oversized_refs),
                    measurement_conditions=measurement_conditions,
                    recommended_action="Compress/convert oversized images (WebP/AVIF), subset fonts, and code-split large JS/CSS bundles.",
                )
            )
            recommendations.append(f"Optimize or split {len(oversized_refs)} oversized asset(s).")

        # Compression check on text resources (encoded == decoded and large > 20KB)
        uncompressed_text = [
            r.url for r in resources
            if r.resource_category in ("javascript", "css", "document")
            and r.encoded_body_bytes is not None
            and r.decoded_body_bytes is not None
            and r.decoded_body_bytes > 20_000
            and r.encoded_body_bytes >= r.decoded_body_bytes * 0.95
        ]
        if uncompressed_text:
            findings.append(
                AssetWasteFinding(
                    finding_id="AW-COMP-03",
                    code="AW_MISSING_TEXT_COMPRESSION",
                    severity="MEDIUM",
                    confidence="MEDIUM",
                    evidence_nature="OBSERVED_MEASUREMENT",
                    title="Large text resources show encoded size close to decoded size",
                    description=f"{len(uncompressed_text)} large JS/CSS/HTML resource(s) (>20KB decoded) show <=5% compression ratio between encodedBodySize and decodedBodySize.",
                    affected_urls=[url],
                    affected_resources=uncompressed_text[:15],
                    observed_value=len(uncompressed_text),
                    recommended_action="Enable Brotli or Gzip compression at the CDN/origin server for text assets.",
                )
            )

        # Duplicate URL requests / duplicate content hash
        if dup_url_requests:
            findings.append(
                AssetWasteFinding(
                    finding_id="AW-DUP-04",
                    code="AW_DUPLICATE_URL_REQUESTS",
                    severity="MEDIUM",
                    confidence="HIGH",
                    evidence_nature="FACT",
                    title="Same asset URL requested multiple times during a single page load",
                    description=f"{len(dup_url_requests)} asset URL(s) were requested more than once during the measured navigation.",
                    affected_urls=[url],
                    affected_resources=[d["url"] for d in dup_url_requests[:15]],
                    observed_value=dup_url_requests[:10],
                    recommended_action="Consolidate duplicate script/style/image references in templates.",
                )
            )

        if duplicate_content_hash_groups:
            findings.append(
                AssetWasteFinding(
                    finding_id="AW-DUP-05",
                    code="AW_DUPLICATE_CONTENT_HASH_URLS",
                    severity="MEDIUM",
                    confidence="HIGH",
                    evidence_nature="FACT",
                    title="Identical asset content hash served from multiple URLs",
                    description=f"{len(duplicate_content_hash_groups)} group(s) of distinct URLs share identical SHA-256 content hashes.",
                    affected_urls=[url],
                    affected_resources=[u for g in duplicate_content_hash_groups for u in g["urls"]][:20],
                    observed_value=duplicate_content_hash_groups[:10],
                    recommended_action="Consolidate duplicate asset paths to one canonical CDN URL to maximize browser cache hits.",
                )
            )

        # Cache-header issues (based ONLY on response headers, NEVER cold-context download)
        no_cache_assets = [
            r.url for r in resources
            if not r.failed and r.resource_category != "document"
            and r.cache_status in ("NO_CACHE_OR_NO_STORE", "MISSING_CACHE_HEADERS")
        ]
        short_ttl_assets = [
            r.url for r in resources
            if not r.failed and r.resource_category != "document"
            and r.cache_status == "SHORT_TTL"
        ]
        if no_cache_assets or short_ttl_assets:
            findings.append(
                AssetWasteFinding(
                    finding_id="AW-CACHE-06",
                    code="AW_SUBOPTIMAL_STATIC_ASSET_CACHE_HEADERS",
                    severity="MEDIUM" if no_cache_assets else "LOW",
                    confidence="HIGH",
                    evidence_nature="FACT",
                    title="Static subresources have missing, short-TTL, or no-cache response headers",
                    description=(
                        f"Header inspection (independent of cold-context download) found {len(no_cache_assets)} static asset(s) "
                        f"with missing/no-cache directives and {len(short_ttl_assets)} with max-age <= {cfg.short_cache_max_age_sec}s."
                    ),
                    affected_urls=[url],
                    affected_resources=(no_cache_assets + short_ttl_assets)[:20],
                    observed_value={"missing_or_no_cache": len(no_cache_assets), "short_ttl": len(short_ttl_assets)},
                    threshold=cfg.short_cache_max_age_sec,
                    measurement_conditions="Based strictly on HTTP Cache-Control/Expires/ETag headers; cold-context download itself does not imply missing cache.",
                    recommended_action="Configure long-lived Cache-Control (e.g., max-age=31536000, immutable) for versioned static assets.",
                )
            )
            recommendations.append("Set explicit long-lived Cache-Control headers on versioned static JS/CSS/image/font assets.")

        # Failed resources
        failed_list = [r.url for r in resources if r.failed]
        if failed_list:
            findings.append(
                AssetWasteFinding(
                    finding_id="AW-FAIL-07",
                    code="AW_FAILED_SUBRESOURCES",
                    severity="HIGH",
                    confidence="HIGH",
                    evidence_nature="FACT",
                    title="Failed subresource requests observed during page load",
                    description=f"{len(failed_list)} subresource request(s) failed with HTTP >=400 or network errors.",
                    affected_urls=[url],
                    affected_resources=failed_list[:20],
                    observed_value=len(failed_list),
                    recommended_action="Fix or remove broken subresource references to avoid wasted requests and rendering errors.",
                )
            )

        # Render-blocking resources
        blocking_list = [r.url for r in resources if r.is_render_blocking is True]
        if blocking_list:
            findings.append(
                AssetWasteFinding(
                    finding_id="AW-CRIT-08",
                    code="AW_RENDER_BLOCKING_RESOURCES",
                    severity="LOW" if len(blocking_list) <= 2 else "MEDIUM",
                    confidence="HIGH",
                    evidence_nature="OBSERVED_MEASUREMENT",
                    title="Render-blocking CSS or script resources observed",
                    description=f"{len(blocking_list)} resource(s) were reported as render-blocking during navigation.",
                    affected_urls=[url],
                    affected_resources=blocking_list[:15],
                    observed_value=len(blocking_list),
                    recommended_action="Defer non-critical scripts and inline or split critical above-the-fold CSS.",
                )
            )

        unused_status = "MEASURED" if unused_coverage_data is not None else "UNAVAILABLE_UNUSED_RESOURCE_COVERAGE"
        if unused_coverage_data is None:
            unavailable.append(
                "UNAVAILABLE_UNUSED_RESOURCE_COVERAGE: Byte-level unused JS/CSS coverage requires Playwright CDP Coverage instrumentation, which is not enabled by default."
            )
            limitations.append("Unused JS/CSS ratios are reported as UNAVAILABLE rather than estimated from bundle size.")

        if measurement_source == "static_html_dom_only":
            unavailable.append("Wire transfer_bytes, encoded_body_bytes, decoded_body_bytes, and HTTP subresource cache headers are unavailable without Playwright/CDP telemetry.")
            limitations.append("Static HTML fallback identifies linked resources only and does not capture dynamic JS-loaded assets or byte sizes.")

        return AssetWasteEvidence(
            status=status,
            scope=scope,
            provenance="asset_waste_analyzer",
            measurement_source=measurement_source,
            measurement_conditions=measurement_conditions,
            thresholds=cfg,
            total_requests_observed=total_requests,
            unique_resources_count=len(resources),
            failed_resources_count=failed_cnt,
            total_transfer_bytes=total_transfer,
            total_encoded_body_bytes=total_encoded,
            total_decoded_body_bytes=total_decoded,
            document_transfer_bytes=doc_transfer_bytes,
            lcp_resource_url=lcp_url,
            lcp_resource_bytes=lcp_bytes,
            unused_resource_coverage_status=unused_status,
            type_summaries=active_summaries,
            resources=resources,
            duplicate_url_requests=dup_url_requests,
            duplicate_content_hash_groups=duplicate_content_hash_groups,
            heuristic_query_variant_groups=heuristic_query_variant_groups,
            cross_page_summary=cross_page_summary,
            findings=findings,
            facts=facts,
            observed_measurements=observed,
            analyses=analyses,
            recommendations=recommendations,
            unknowns=unknowns,
            unavailable_items=unavailable,
            limitations=limitations,
        )

    @classmethod
    def analyze_site(
        cls,
        site_crawl: Optional[SiteCrawlResult],
        performance_by_url: Optional[Dict[str, PerformanceEvidence]] = None,
        root_performance: Optional[PerformanceEvidence] = None,
        thresholds: Optional[AssetWasteThresholds] = None,
        unused_coverage_by_url: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> AssetWasteEvidence:
        """
        Aggregate single-page and cross-page resource usage across collected crawl and
        Playwright/CDP measurements without redundant HTTP requests or double-counting shared assets.
        """
        cfg = thresholds or AssetWasteThresholds()
        perf_map: Dict[str, PerformanceEvidence] = dict(performance_by_url or {})

        sc_root = None
        if site_crawl is not None:
            if site_crawl.link_graph and site_crawl.link_graph.root_url:
                sc_root = site_crawl.link_graph.root_url
            elif site_crawl.crawl_records:
                sc_root = site_crawl.crawl_records[0].url
            elif site_crawl.pages:
                sc_root = site_crawl.pages[0].url

        if root_performance is not None and sc_root:
            norm_root = UrlNormalizer.normalize_for_crawl(sc_root) or sc_root
            perf_map.setdefault(sc_root, root_performance)
            perf_map.setdefault(norm_root, root_performance)

        if site_crawl is None and not perf_map:
            return AssetWasteEvidence(
                status=Milestone7Status.UNAVAILABLE,
                scope="site",
                thresholds=cfg,
                unused_resource_coverage_status="UNAVAILABLE_UNUSED_RESOURCE_COVERAGE",
                unavailable_items=["Neither SiteCrawlResult nor PerformanceEvidence was supplied to AssetWasteAnalyzer."],
            )

        route_evidences: List[Tuple[str, AssetWasteEvidence]] = []
        handled_urls: Set[str] = set()

        # 1. Inspect every explicit Playwright/Performance route measurement
        for raw_u, perf in perf_map.items():
            norm_u = UrlNormalizer.normalize_for_crawl(raw_u) or raw_u
            if norm_u in handled_urls:
                continue
            handled_urls.add(norm_u)
            cov = (unused_coverage_by_url or {}).get(raw_u) or (unused_coverage_by_url or {}).get(norm_u)
            ev = cls.evaluate_page(
                url=raw_u,
                performance=perf,
                thresholds=cfg,
                unused_coverage_data=cov,
            )
            route_evidences.append((norm_u, ev))

        # 2. Inspect crawled pages that have static raw_html when no Playwright evidence exists for them
        if site_crawl is not None:
            for rec in site_crawl.crawl_records or []:
                norm_u = UrlNormalizer.normalize_for_crawl(rec.url) or rec.url
                if norm_u in handled_urls:
                    continue
                # Also check performance_by_url by normalized key
                perf_match = perf_map.get(rec.url) or perf_map.get(norm_u)
                if perf_match is not None:
                    handled_urls.add(norm_u)
                    ev = cls.evaluate_page(url=rec.url, performance=perf_match, raw_html=rec.raw_html, thresholds=cfg)
                    route_evidences.append((norm_u, ev))
                elif rec.raw_html:
                    handled_urls.add(norm_u)
                    ev = cls.evaluate_page(url=rec.url, raw_html=rec.raw_html, thresholds=cfg)
                    route_evidences.append((norm_u, ev))

        if not route_evidences:
            return AssetWasteEvidence(
                status=Milestone7Status.UNAVAILABLE,
                scope="site",
                thresholds=cfg,
                unused_resource_coverage_status="UNAVAILABLE_UNUSED_RESOURCE_COVERAGE",
                unavailable_items=["No route-level performance or static HTML resource data available."],
            )

        # Combine resource inventory deduplicated by normalized asset URL
        by_res_norm: Dict[str, AssetResourceEvidence] = {}
        pages_per_res: Dict[str, Set[str]] = defaultdict(set)
        route_payloads: List[Dict[str, Any]] = []
        cold_transfer_sum = 0
        routes_with_bytes = 0

        for route_u, rev in route_evidences:
            if rev.total_transfer_bytes is not None:
                routes_with_bytes += 1
                cold_transfer_sum += rev.total_transfer_bytes
            route_payloads.append(
                {
                    "route_url": route_u,
                    "status": rev.status.value,
                    "measurement_source": rev.measurement_source,
                    "total_transfer_bytes": rev.total_transfer_bytes,
                    "unique_resources_count": rev.unique_resources_count,
                }
            )
            for res in rev.resources:
                key = res.normalized_url or res.url
                pages_per_res[key].add(route_u)
                existing = by_res_norm.get(key)
                if existing is None:
                    by_res_norm[key] = res.model_copy(deep=True)
                else:
                    # Prefer Playwright/CDP measured metadata over static HTML placeholder
                    if (existing.transfer_bytes is None and res.transfer_bytes is not None) or (
                        existing.cache_status == "UNAVAILABLE" and res.cache_status != "UNAVAILABLE"
                    ):
                        merged = res.model_copy(deep=True)
                        merged.observed_on_pages = sorted(pages_per_res[key])
                        by_res_norm[key] = merged
                    else:
                        existing.observed_on_pages = sorted(pages_per_res[key])
                        if res.is_lcp_resource:
                            existing.is_lcp_resource = True

        merged_resources = list(by_res_norm.values())
        for res in merged_resources:
            key = res.normalized_url or res.url
            res.observed_on_pages = sorted(pages_per_res[key])

        shared_assets_list: List[Dict[str, Any]] = []
        unique_shared_bytes = 0
        has_shared_bytes = False
        repeat_cacheable_bytes = 0
        has_repeat_cacheable = False

        for res in sorted(merged_resources, key=lambda r: (-(len(r.observed_on_pages)), -(r.transfer_bytes or 0), r.url)):
            n_pages = len(res.observed_on_pages)
            if n_pages >= 2:
                shared_assets_list.append(
                    {
                        "url": res.url,
                        "resource_category": res.resource_category,
                        "route_count": n_pages,
                        "transfer_bytes": res.transfer_bytes,
                        "cache_status": res.cache_status,
                        "routes": res.observed_on_pages[:15],
                    }
                )
                if res.transfer_bytes is not None:
                    has_shared_bytes = True
                    # Deduped: count the resource transfer ONCE, never n_pages * transfer_bytes!
                    unique_shared_bytes += res.transfer_bytes
                    if res.cache_status == "CACHEABLE":
                        has_repeat_cacheable = True
                        repeat_cacheable_bytes += (n_pages - 1) * res.transfer_bytes

        cross_summary = CrossPageAssetSummary(
            routes_evaluated=len(route_evidences),
            routes_with_measured_bytes=routes_with_bytes,
            shared_assets_count=len(shared_assets_list),
            shared_assets=shared_assets_list[:30],
            per_route_payloads=route_payloads,
            unique_shared_download_bytes=unique_shared_bytes if has_shared_bytes else None,
            total_cold_transfer_across_routes_bytes=cold_transfer_sum if routes_with_bytes > 0 else None,
            theoretical_repeat_visit_cacheable_bytes=repeat_cacheable_bytes if has_repeat_cacheable else None,
        )

        # Determine dominant measurement status/source across routes
        measured_routes = [rev for _, rev in route_evidences if rev.status == Milestone7Status.SUCCESS]
        blocked_routes = [rev for _, rev in route_evidences if rev.status == Milestone7Status.BLOCKED]
        if measured_routes:
            site_status = Milestone7Status.SUCCESS if len(measured_routes) == len(route_evidences) else Milestone7Status.PARTIAL
            primary_source = measured_routes[0].measurement_source
            primary_cond = (
                f"{len(measured_routes)} route(s) browser-measured ({measured_routes[0].measurement_conditions}); "
                f"{len(route_evidences) - len(measured_routes)} static/unavailable"
            )
            primary_lcp_url = measured_routes[0].lcp_resource_url
            primary_lcp_bytes = measured_routes[0].lcp_resource_bytes
            primary_doc_bytes = measured_routes[0].document_transfer_bytes
        elif len(blocked_routes) == len(route_evidences):
            site_status = Milestone7Status.BLOCKED
            primary_source = blocked_routes[0].measurement_source
            primary_cond = blocked_routes[0].measurement_conditions
            primary_lcp_url = None
            primary_lcp_bytes = None
            primary_doc_bytes = None
        else:
            site_status = Milestone7Status.PARTIAL
            primary_source = route_evidences[0][1].measurement_source
            primary_cond = route_evidences[0][1].measurement_conditions
            primary_lcp_url = None
            primary_lcp_bytes = None
            primary_doc_bytes = None

        root_label = sc_root or route_evidences[0][0]
        return cls._assemble_evidence(
            url=root_label,
            scope="site",
            status=site_status,
            measurement_source=primary_source,
            measurement_conditions=primary_cond,
            resources=merged_resources,
            reported_total_transfer=cold_transfer_sum if routes_with_bytes > 0 else None,
            doc_transfer_bytes=primary_doc_bytes,
            lcp_url=primary_lcp_url,
            lcp_bytes=primary_lcp_bytes,
            cfg=cfg,
            unused_coverage_data=None if not unused_coverage_by_url else {"routes": len(unused_coverage_by_url)},
            cross_page_summary=cross_summary,
        )
