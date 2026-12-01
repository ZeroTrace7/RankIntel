"""
Evidence Collector — Orchestrates the specialized engines:
1. SEO Engine (advertools / RFC robots / sitemaps)
2. Browser Engine (crawl4ai AsyncWebCrawler / httpx fallback)
3. GEO Engine (geo-optimizer-skill adapter; raw_html passed from browser engine)
4. Performance Engine (PageSpeed API / Core Web Vitals / TTFB)
5. MCP Cloud Engine (OpenSEO / DataForSEO — silent fallback)
"""
from __future__ import annotations
from typing import Dict
from rankintel.engines.seo_engine import SeoEngine
from rankintel.adapters.geo_optimizer_adapter import GeoOptimizerAdapter
from rankintel.engines.browser_engine import BrowserEngine
from rankintel.engines.performance_engine import PerformanceEngine
from rankintel.engines.mcp_engine import McpEngine
from rankintel.engines.image_engine import ImageEngine
from rankintel.engines.accessibility_engine import AccessibilityEngine
from rankintel.engines.security_engine import SecurityEngine
from rankintel.engines.content_engine import ContentEngine
from rankintel.engines.entity_engine import EntityEngine
from rankintel.engines.internal_link_engine import InternalLinkEngine
from rankintel.engines.search_signal_engine import SearchSignalEngine
from rankintel.engines.topic_intelligence_engine import TopicIntelligenceEngine
from rankintel.engines.query_page_mapping_engine import QueryPageMappingEngine
from rankintel.engines.search_intent_engine import SearchIntentEngine
from rankintel.engines.retrieval_readiness_engine import RetrievalReadinessEngine
from rankintel.engines.answerability_engine import AnswerabilityEngine
from rankintel.engines.claim_grounding_engine import ClaimGroundingEngine
from rankintel.engines.schema_validator_engine import SchemaGraphValidatorEngine
from rankintel.engines.multimodal_agent_engine import MultimodalAgentEngine
from rankintel.engines.external_visibility_engine import ExternalVisibilityEngine
from rankintel.analyzers.cannibalization_analyzer import CannibalizationAnalyzer
from rankintel.analyzers.host_canonical_analyzer import HostCanonicalAndMirrorAnalyzer
from rankintel.analyzers.meta_consistency_analyzer import SiteMetaConsistencyAnalyzer
from rankintel.analyzers.hreflang_analyzer import HreflangValidationAnalyzer
from rankintel.analyzers.crawl_efficiency_analyzer import CrawlEfficiencyAnalyzer
from rankintel.analyzers.asset_waste_analyzer import AssetWasteAnalyzer
from rankintel.models.schema import (
    EngineResult,
    CloudIntelligenceEvidence,
    SecurityStatus,
    WcagStatus,
    SecurityEvidence,
    AccessibilityEvidence,
    ImageSEOEvidence,
    ContentEvidence,
    EntityEvidence,
    InternalLinkEvidence,
    SearchSignalEvidence,
    PageTopicIntelligence,
    PageQueryEvidence,
    PageIntentEvidence,
    PageCannibalizationEvidence,
    RetrievalReadinessEvidence,
    AnswerabilityEvidence,
    ClaimGroundingEvidence,
    SchemaGraphValidationEvidence,
    SchemaValidationStatus,
    MultimodalAgentIntelligence,
    ExternalVisibilityEvidence,
    ExternalVisibilityStatus,
    HostCanonicalMatrixEvidence,
    HostCanonicalStatus,
    SiteMetaConsistencyEvidence,
    HreflangValidationEvidence,
    HreflangValidationStatus,
    CrawlEfficiencyEvidence,
    AssetWasteEvidence,
    Milestone7Status,
)
from rankintel.security.ssrf import validate_url_for_fetch
import asyncio
import concurrent.futures
import os
from urllib.parse import urlparse


class EvidenceCollector:
    """Coordinates evidence collection across all specialized intelligence engines."""

    def __init__(
        self,
        enable_external_visibility: bool = False,
        external_providers: Optional[List[str]] = None,
        no_browser: Optional[bool] = None,
        check_host_variants: bool = False,
        staging_mirrors: Optional[List[str]] = None,
        gsc_property: Optional[str] = None,
        enable_external_intelligence: bool = False,
    ):
        if no_browser is None:
            self.no_browser = os.getenv("RANKINTEL_NO_BROWSER", "").lower() in ("1", "true", "yes")
        else:
            self.no_browser = bool(no_browser)
        self.check_host_variants = bool(check_host_variants)
        self.staging_mirrors = list(staging_mirrors or [])
        self.gsc_property = gsc_property
        self.enable_external_intelligence = bool(enable_external_intelligence)
        self.seo_engine = SeoEngine()
        self.geo_engine = GeoOptimizerAdapter()  # wraps geo-optimizer-skill
        self.browser_engine = BrowserEngine()
        self.performance_engine = PerformanceEngine(no_browser=self.no_browser)
        self.host_canonical_analyzer = HostCanonicalAndMirrorAnalyzer()
        self.mcp_engine = McpEngine()
        self.image_engine = ImageEngine()
        self.accessibility_engine = AccessibilityEngine()
        self.security_engine = SecurityEngine()
        self.content_engine = ContentEngine()
        self.entity_engine = EntityEngine()
        self.internal_link_engine = InternalLinkEngine()
        self.search_signal_engine = SearchSignalEngine()
        self.topic_intelligence_engine = TopicIntelligenceEngine()
        self.query_page_mapping_engine = QueryPageMappingEngine()
        self.search_intent_engine = SearchIntentEngine()
        self.retrieval_readiness_engine = RetrievalReadinessEngine()
        self.answerability_engine = AnswerabilityEngine()
        self.claim_grounding_engine = ClaimGroundingEngine()
        self.schema_validator_engine = SchemaGraphValidatorEngine()
        self.multimodal_agent_engine = MultimodalAgentEngine()
        self.external_visibility_engine = ExternalVisibilityEngine(
            enable_external_visibility=enable_external_visibility,
            providers=external_providers,
        )

    def _run_async(self, coro):
        """Helper to run async coroutines safely from synchronous context."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, coro).result()
        else:
            return asyncio.run(coro)

    def collect(
        self,
        url: str,
        enable_external_visibility: Optional[bool] = None,
        external_providers: Optional[List[str]] = None,
        no_browser: Optional[bool] = None,
        check_host_variants: Optional[bool] = None,
        staging_mirrors: Optional[List[str]] = None,
        gsc_property: Optional[str] = None,
        enable_external_intelligence: Optional[bool] = None,
    ) -> Dict[str, EngineResult]:
        """Run all engines on the target URL and collect raw evidence."""
        validate_url_for_fetch(url)
        if enable_external_visibility is not None:
            self.external_visibility_engine.enabled = enable_external_visibility
        if external_providers is not None:
            self.external_visibility_engine.provider_names = external_providers
        effective_no_browser = self.no_browser if no_browser is None else bool(no_browser)
        effective_external_intelligence = (
            self.enable_external_intelligence
            if enable_external_intelligence is None
            else bool(enable_external_intelligence)
        )
        if hasattr(self.performance_engine, "no_browser"):
            self.performance_engine.no_browser = effective_no_browser
        results: Dict[str, EngineResult] = {}

        # 1. SEO Engine (advertools — robots, sitemap, static HTML)
        try:
            results["advertools_seo"] = self.seo_engine.execute(url)
        except Exception as e:
            results["advertools_seo"] = EngineResult(
                engine_name="advertools_seo",
                status="error",
                error_message=f"SEO engine failed: {e}",
            )

        # 2. Browser Engine (crawl4ai AsyncWebCrawler — post-JS DOM + raw_html, or static fallback if no_browser)
        try:
            if effective_no_browser:
                results["browser_engine"] = self.browser_engine._execute_httpx_fallback(url)
            else:
                results["browser_engine"] = self.browser_engine.execute_sync(url)
        except Exception as e:
            results["browser_engine"] = EngineResult(
                engine_name="browser_engine",
                status="error",
                error_message=f"Browser engine failed: {e}",
            )

        # 3. GEO Engine — pass raw_html from browser engine to avoid a second HTTP request
        seo_res = results.get("advertools_seo")
        browser_res = results.get("browser_engine") or results.get("crawl4ai_browser")

        static_html = (
            seo_res.raw_html
            if (seo_res and seo_res.raw_html)
            else (getattr(seo_res.on_page, "raw_html", None) if (seo_res and seo_res.on_page) else None)
        )

        browser_is_fallback = (
            browser_res is not None
            and (
                browser_res.status == "fallback"
                or (browser_res.on_page is not None and browser_res.on_page.engine_source == "httpx_static_fallback")
            )
        )
        browser_rendered = (
            browser_res is not None
            and browser_res.status == "success"
            and not browser_is_fallback
            and bool(browser_res.raw_html)
        )
        rendered_dom = browser_res.raw_html if browser_rendered else None

        if not static_html and browser_is_fallback and browser_res and browser_res.raw_html:
            static_html = browser_res.raw_html

        # GAP-RETRIEVAL-003: Safe static HTML fallback
        is_browser_failed = False
        if browser_rendered and rendered_dom and static_html:
            explicit_failure = False
            if browser_res and browser_res.error_message:
                if any(x in browser_res.error_message.lower() for x in ["timeout", "failed", "error", "collapse"]):
                    explicit_failure = True
            
            is_suspiciously_small = len(rendered_dom) < 1500 and len(static_html) > 3000
            if explicit_failure or is_suspiciously_small:
                is_browser_failed = True

        usable_rendered_dom = rendered_dom if not is_browser_failed else None

        # Primary HTML & On-Page Evidence for DOM analysis across downstream single-DOM engines:
        # Preserve JS-rendered on_page when browser rendering succeeded; keep static_on_page separately.
        primary_html = usable_rendered_dom or static_html or (browser_res.raw_html if browser_res else None)
        browser_html = primary_html
        static_on_page = seo_res.on_page if (seo_res and seo_res.on_page) else None
        rendered_on_page = (
            browser_res.on_page
            if (usable_rendered_dom and browser_res and browser_res.on_page)
            else None
        )
        fallback_on_page = (
            browser_res.on_page
            if (not is_browser_failed and browser_res and browser_res.on_page)
            else None
        )
        on_page_data = rendered_on_page or fallback_on_page or static_on_page

        try:
            results["rankintel_geo"] = self.geo_engine.execute(url, raw_html=browser_html)
        except Exception as e:
            results["rankintel_geo"] = EngineResult(
                engine_name="rankintel_geo",
                status="error",
                error_message=f"GEO engine failed: {e}",
            )

        # 4. Performance Engine (PSI API / CrUX / TTFB probe)
        try:
            results["performance_engine"] = self.performance_engine.execute(url)
        except Exception as e:
            results["performance_engine"] = EngineResult(
                engine_name="performance_engine",
                status="error",
                error_message=f"Performance engine failed: {e}",
            )

        # 5. MCP Cloud Engine (OpenSEO / DataForSEO — strictly opt-in via --external-intelligence)
        if effective_external_intelligence:
            try:
                results["mcp_cloud"] = self.mcp_engine.execute(url)
            except Exception as e:
                results["mcp_cloud"] = EngineResult(
                    engine_name="mcp_cloud",
                    status="skipped",
                    error_message=f"Cloud intelligence skipped: {e}",
                )
        else:
            results["mcp_cloud"] = EngineResult(
                engine_name="mcp_cloud",
                status="skipped",
                error_message="External cloud intelligence disabled (opt-in via --external-intelligence).",
                cloud_intelligence=CloudIntelligenceEvidence(available=False),
            )

        # 6. Image Engine (Phase 7.1) — Reuses already-observed raw_html (zero extra HTTP requests)
        try:
            if browser_html:
                img_evidence = ImageEngine.evaluate(browser_html, url)
                results["image_engine"] = EngineResult(
                    engine_name="image_engine",
                    status="success",
                    image_seo=img_evidence,
                )
            else:
                results["image_engine"] = EngineResult(
                    engine_name="image_engine",
                    status="skipped",
                    error_message="No HTML available for image analysis",
                    image_seo=ImageSEOEvidence(),
                )
        except Exception as e:
            results["image_engine"] = EngineResult(
                engine_name="image_engine",
                status="error",
                error_message=f"Image engine failed: {e}",
            )

        # 7. Accessibility Engine (Phase 7.2) — Preserves both static AST and axe/browser tiers
        try:
            if browser_html:
                # If browser engine performed full browser rendering, invoke axe/browser evaluation tier
                browser_rendered = (
                    browser_res is not None
                    and browser_res.on_page is not None
                    and browser_res.on_page.engine_source == "crawl4ai_browser_dom"
                )
                if browser_rendered:
                    try:
                        a11y_evidence = self._run_async(
                            AccessibilityEngine.evaluate_async(url, browser_html)
                        )
                    except Exception:
                        a11y_evidence = AccessibilityEngine.evaluate_static(browser_html, url)
                else:
                    a11y_evidence = AccessibilityEngine.evaluate_static(browser_html, url)

                results["accessibility_engine"] = EngineResult(
                    engine_name="accessibility_engine",
                    status="success",
                    accessibility=a11y_evidence,
                )
            else:
                a11y_evidence = AccessibilityEvidence(
                    url=url,
                    wcag_aa_status=WcagStatus.UNAVAILABLE,
                    notes=["No HTML available for accessibility analysis."],
                )
                results["accessibility_engine"] = EngineResult(
                    engine_name="accessibility_engine",
                    status="skipped",
                    error_message="No HTML available for accessibility analysis",
                    accessibility=a11y_evidence,
                )
        except Exception as e:
            results["accessibility_engine"] = EngineResult(
                engine_name="accessibility_engine",
                status="error",
                error_message=f"Accessibility engine failed: {e}",
            )

        # 8. Security Engine (Phase 7.3) — Reuses response headers & raw_html (zero duplicate HTTP page requests)
        try:
            seo_res = results.get("advertools_seo")
            headers = seo_res.on_page.response_headers if (seo_res and seo_res.on_page) else {}
            parsed_u = urlparse(url)
            is_https = parsed_u.scheme.lower() == "https"

            tls_details = None
            if is_https and parsed_u.hostname:
                try:
                    tls_details = self.security_engine.check_tls_certificate(
                        parsed_u.hostname, parsed_u.port or 443
                    )
                except Exception:
                    pass

            if headers:
                sec_evidence = self.security_engine.audit_headers_and_html(
                    url=url,
                    headers=headers,
                    raw_html=browser_html,
                    tls_details=tls_details,
                )
                results["security_engine"] = EngineResult(
                    engine_name="security_engine",
                    status="success",
                    security=sec_evidence,
                )
            else:
                # Do NOT trigger an extra HTTP page request if headers are unavailable; preserve UNAVAILABLE semantics
                sec_evidence = SecurityEvidence(
                    url=url,
                    is_https=is_https,
                    overall_status=SecurityStatus.UNAVAILABLE,
                    tls_details=tls_details,
                    recommendations=["Response headers were unavailable from collection pass."],
                )
                results["security_engine"] = EngineResult(
                    engine_name="security_engine",
                    status="skipped",
                    error_message="Response headers unavailable from collection pass",
                    security=sec_evidence,
                )
        except Exception as e:
            results["security_engine"] = EngineResult(
                engine_name="security_engine",
                status="error",
                error_message=f"Security engine failed: {e}",
            )

        # 9. Content Engine (Phase 8.1) — Reuses already-observed raw_html (zero duplicate HTTP requests)
        try:
            seo_res = results.get("advertools_seo")
            title = None
            h1_list = None
            if browser_res and browser_res.on_page:
                title = browser_res.on_page.title
                h1_list = browser_res.on_page.h1_text
            elif seo_res and seo_res.on_page:
                title = seo_res.on_page.title
                h1_list = seo_res.on_page.h1_text

            if browser_html:
                content_ev = self.content_engine.evaluate(
                    raw_html=browser_html,
                    url=url,
                    title=title,
                    h1_list=h1_list,
                )
                results["content_engine"] = EngineResult(
                    engine_name="content_engine",
                    status="success",
                    content=content_ev,
                )
            else:
                content_ev = self.content_engine.evaluate(
                    raw_html=None,
                    url=url,
                    title=title,
                    h1_list=h1_list,
                )
                results["content_engine"] = EngineResult(
                    engine_name="content_engine",
                    status="skipped",
                    error_message="No HTML available for content analysis",
                    content=content_ev,
                )
        except Exception as e:
            results["content_engine"] = EngineResult(
                engine_name="content_engine",
                status="error",
                error_message=f"Content engine failed: {e}",
            )

        # 10. Entity Engine (Phase 8.2) — Reuses already-observed raw_html & rendered/fallback on_page (zero duplicate HTTP requests)
        try:
            if browser_html:
                entity_ev = self.entity_engine.evaluate(
                    raw_html=browser_html,
                    url=url,
                    on_page=on_page_data,
                )
                results["entity_engine"] = EngineResult(
                    engine_name="entity_engine",
                    status="success",
                    entity=entity_ev,
                )
            else:
                entity_ev = self.entity_engine.evaluate(
                    raw_html=None,
                    url=url,
                    on_page=on_page_data,
                )
                results["entity_engine"] = EngineResult(
                    engine_name="entity_engine",
                    status="skipped",
                    error_message="No HTML available for entity analysis",
                    entity=entity_ev,
                )
        except Exception as e:
            results["entity_engine"] = EngineResult(
                engine_name="entity_engine",
                status="error",
                error_message=f"Entity engine failed: {e}",
            )

        # 11. Internal Link Engine (Phase 8.3) — Reuses already-observed raw_html (zero duplicate HTTP requests)
        try:
            if browser_html:
                link_ev = self.internal_link_engine.evaluate(
                    raw_html=browser_html,
                    url=url,
                )
                results["internal_link_engine"] = EngineResult(
                    engine_name="internal_link_engine",
                    status="success",
                    internal_link=link_ev,
                )
            else:
                link_ev = self.internal_link_engine.evaluate(
                    raw_html=None,
                    url=url,
                )
                results["internal_link_engine"] = EngineResult(
                    engine_name="internal_link_engine",
                    status="skipped",
                    error_message="No HTML available for internal link analysis",
                    internal_link=link_ev,
                )
        except Exception as e:
            results["internal_link_engine"] = EngineResult(
                engine_name="internal_link_engine",
                status="error",
                error_message=f"Internal link engine failed: {e}",
            )

        # 12. Search Signal Engine (Phase 9.1 - Layer A) — Reuses already-observed raw_html & evidence (zero duplicate HTTP requests)
        try:
            content_ev_res = results.get("content_engine")
            entity_ev_res = results.get("entity_engine")
            img_ev_res = results.get("image_engine")

            cnt_data = content_ev_res.content if (content_ev_res and content_ev_res.content) else None
            ent_data = entity_ev_res.entity if (entity_ev_res and entity_ev_res.entity) else None
            img_data = img_ev_res.image_seo if (img_ev_res and img_ev_res.image_seo) else None

            if browser_html:
                sig_ev = self.search_signal_engine.evaluate(
                    raw_html=browser_html,
                    url=url,
                    on_page=on_page_data,
                    content_ev=cnt_data,
                    entity_ev=ent_data,
                    image_seo_ev=img_data,
                )
                results["search_signal_engine"] = EngineResult(
                    engine_name="search_signal_engine",
                    status="success",
                    search_signal=sig_ev,
                )
            else:
                sig_ev = self.search_signal_engine.evaluate(
                    raw_html=None,
                    url=url,
                    on_page=on_page_data,
                    content_ev=cnt_data,
                    entity_ev=ent_data,
                    image_seo_ev=img_data,
                )
                results["search_signal_engine"] = EngineResult(
                    engine_name="search_signal_engine",
                    status="skipped",
                    error_message="No HTML available for search signal analysis",
                    search_signal=sig_ev,
                )
        except Exception as e:
            results["search_signal_engine"] = EngineResult(
                engine_name="search_signal_engine",
                status="error",
                error_message=f"Search signal engine failed: {e}",
            )

        # 13. Topic Intelligence Engine (Phase 9.2 - Layer A) — Reuses already-observed evidence (zero duplicate HTTP requests)
        try:
            sig_ev_res = results.get("search_signal_engine")
            content_ev_res = results.get("content_engine")
            entity_ev_res = results.get("entity_engine")

            sig_data = sig_ev_res.search_signal if (sig_ev_res and sig_ev_res.search_signal) else None
            cnt_data = content_ev_res.content if (content_ev_res and content_ev_res.content) else None
            ent_data = entity_ev_res.entity if (entity_ev_res and entity_ev_res.entity) else None

            topic_ev = self.topic_intelligence_engine.evaluate(
                search_signal_ev=sig_data,
                content_ev=cnt_data,
                entity_ev=ent_data,
                url=url,
            )

            status = "success" if (browser_html and sig_data and sig_data.signals) else "skipped"
            err_msg = None if browser_html else "No HTML available for topic intelligence"

            results["topic_intelligence_engine"] = EngineResult(
                engine_name="topic_intelligence_engine",
                status=status,
                error_message=err_msg,
                topic_intelligence=topic_ev,
            )
        except Exception as e:
            results["topic_intelligence_engine"] = EngineResult(
                engine_name="topic_intelligence_engine",
                status="error",
                error_message=f"Topic intelligence engine failed: {e}",
                topic_intelligence=PageTopicIntelligence(
                    url=url,
                    engine_source="topic_intelligence_engine",
                    status="error",
                    error_message=str(e),
                ),
            )

        # 14. Query-Page Mapping Engine (Phase 9.3 - Layer A) — Reuses already-observed evidence (zero duplicate HTTP requests)
        try:
            sig_ev_res = results.get("search_signal_engine")
            topic_ev_res = results.get("topic_intelligence_engine")
            cnt_ev_res = results.get("content_engine")
            ent_ev_res = results.get("entity_engine")
            seo_res = results.get("advertools_seo")

            sig_data = sig_ev_res.search_signal if (sig_ev_res and sig_ev_res.search_signal) else None
            topic_data = topic_ev_res.topic_intelligence if (topic_ev_res and topic_ev_res.topic_intelligence) else None
            cnt_data = cnt_ev_res.content if (cnt_ev_res and cnt_ev_res.content) else None
            ent_data = ent_ev_res.entity if (ent_ev_res and ent_ev_res.entity) else None

            qp_ev = self.query_page_mapping_engine.evaluate(
                url=url,
                on_page=on_page_data,
                search_signal_ev=sig_data,
                topic_intel_ev=topic_data,
                content_ev=cnt_data,
                entity_ev=ent_data,
            )

            status = "success" if (browser_html and qp_ev.total_concepts_mapped > 0) else ("skipped" if not browser_html else "success")
            err_msg = None if browser_html else "No HTML available for query-page mapping"

            results["query_page_mapping_engine"] = EngineResult(
                engine_name="query_page_mapping_engine",
                status=status,
                error_message=err_msg,
                query_page=qp_ev,
            )
        except Exception as e:
            results["query_page_mapping_engine"] = EngineResult(
                engine_name="query_page_mapping_engine",
                status="error",
                error_message=f"Query-page mapping engine failed: {e}",
                query_page=PageQueryEvidence(
                    url=url,
                    engine_source="query_page_mapping_engine",
                    status="error",
                    error_message=str(e),
                ),
            )

        # 15. Search Intent Engine (Phase 9.4 - Layer A) — Reuses already-observed evidence (zero duplicate HTTP requests)
        try:
            browser_res = results.get("browser_engine") or results.get("crawl4ai_browser")
            schema_data = browser_res.schema_data if (browser_res and browser_res.schema_data) else None

            intent_ev = self.search_intent_engine.evaluate(
                url=url,
                raw_html=browser_html,
                on_page=on_page_data,
                search_signal_ev=sig_data,
                topic_intel_ev=topic_data,
                query_page_ev=qp_ev if 'qp_ev' in locals() else None,
                content_ev=cnt_data,
                entity_ev=ent_data,
                schema_ev=schema_data,
            )

            status = "success" if browser_html else "skipped"
            err_msg = None if browser_html else "No HTML available for search intent analysis"

            results["search_intent_engine"] = EngineResult(
                engine_name="search_intent_engine",
                status=status,
                error_message=err_msg,
                search_intent=intent_ev,
            )
        except Exception as e:
            results["search_intent_engine"] = EngineResult(
                engine_name="search_intent_engine",
                status="error",
                error_message=f"Search intent engine failed: {e}",
                search_intent=PageIntentEvidence(
                    url=url,
                    engine_source="search_intent_engine",
                    status="error",
                    error_message=str(e),
                ),
            )

        # 16. Cannibalization & Search Gap Analyzer (Phase 9.5 - Layer A) — Single-page baseline (zero duplicate HTTP requests)
        try:
            cann_ev = CannibalizationAnalyzer.evaluate_page(
                url=url,
                query_page_ev=qp_ev if 'qp_ev' in locals() else None,
                intent_ev=intent_ev if 'intent_ev' in locals() else None,
            )
            results["cannibalization_analyzer"] = EngineResult(
                engine_name="cannibalization_analyzer",
                status="success",
                cannibalization=cann_ev,
            )
        except Exception as e:
            results["cannibalization_analyzer"] = EngineResult(
                engine_name="cannibalization_analyzer",
                status="error",
                error_message=f"Cannibalization analyzer failed: {e}",
            )
        # 17. AI Access & Retrieval Readiness Engine (Phase 10.1) — Reuses static HTML, browser DOM, headers, robots (zero extra HTTP requests)
        try:
            status_code = seo_res.on_page.status_code if (seo_res and seo_res.on_page) else (200 if primary_html else 0)
            bot_matrix_rep = seo_res.robots.bot_matrix if (seo_res and seo_res.robots) else None
            robots_found = seo_res.robots.found if (seo_res and seo_res.robots) else False

            retrieval_ev = self.retrieval_readiness_engine.evaluate_page(
                url=url,
                status_code=status_code,
                raw_html=static_html or primary_html,
                rendered_html=usable_rendered_dom,
                response_headers=headers if 'headers' in locals() else {},
                robots_found=robots_found,
                bot_matrix=bot_matrix_rep,
                core_bots_only=True,
            )
            results["retrieval_readiness_engine"] = EngineResult(
                engine_name="retrieval_readiness_engine",
                status="success",
                retrieval_readiness=retrieval_ev,
            )
        except Exception as e:
            results["retrieval_readiness_engine"] = EngineResult(
                engine_name="retrieval_readiness_engine",
                status="error",
                error_message=f"Retrieval readiness engine failed: {e}",
                retrieval_readiness=RetrievalReadinessEvidence(
                    url=url,
                    engine_source="retrieval_readiness_engine",
                    facts=[f"Evaluation failed: {e}"],
                ),
            )

        # 18. AI Answerability & Information Extraction Engine (Phase 10.2) — Reuses already-observed evidence (zero extra HTTP requests)
        try:
            cnt_res = results.get("content_engine")
            ent_res = results.get("entity_engine")
            topic_res = results.get("topic_intelligence_engine")
            qp_res = results.get("query_page_mapping_engine")
            sig_res = results.get("search_signal_engine")
            rr_res = results.get("retrieval_readiness_engine")

            cnt_data = cnt_res.content if (cnt_res and cnt_res.content) else None
            ent_data = ent_res.entity if (ent_res and ent_res.entity) else None
            topic_data = topic_res.topic_intelligence if (topic_res and topic_res.topic_intelligence) else None
            qp_data = qp_res.query_page if (qp_res and qp_res.query_page) else None
            sig_data = sig_res.search_signal if (sig_res and sig_res.search_signal) else None
            rr_data = rr_res.retrieval_readiness if (rr_res and rr_res.retrieval_readiness) else None
            schema_data = seo_res.schema_data if (seo_res and seo_res.schema_data) else (browser_res.schema_data if (browser_res and browser_res.schema_data) else None)

            answerability_ev = self.answerability_engine.evaluate_page(
                url=url,
                raw_html=static_html or primary_html,
                rendered_html=usable_rendered_dom,
                content_ev=cnt_data,
                entity_ev=ent_data,
                topic_ev=topic_data,
                query_page_ev=qp_data,
                search_signal_ev=sig_data,
                schema_ev=schema_data,
                retrieval_readiness_ev=rr_data,
            )
            results["answerability_engine"] = EngineResult(
                engine_name="answerability_engine",
                status="success",
                answerability=answerability_ev,
            )
        except Exception as e:
            results["answerability_engine"] = EngineResult(
                engine_name="answerability_engine",
                status="error",
                error_message=f"Answerability engine failed: {e}",
                answerability=AnswerabilityEvidence(
                    url=url,
                    engine_source="answerability_engine",
                    facts=[f"Evaluation failed: {e}"],
                ),
            )

        # 19. Claim Grounding & Entity Intelligence (Phase 10.3) — Reuses already-observed evidence (zero extra HTTP requests)
        try:
            grounding_ev = self.claim_grounding_engine.evaluate_page(
                url=url,
                raw_html=static_html or primary_html,
                rendered_html=usable_rendered_dom,
                on_page=on_page_data if 'on_page_data' in locals() else None,
                content_ev=cnt_data if 'cnt_data' in locals() else None,
                entity_ev=ent_data if 'ent_data' in locals() else None,
                topic_ev=topic_data if 'topic_data' in locals() else None,
                query_page_ev=qp_data if 'qp_data' in locals() else None,
                search_signal_ev=sig_data if 'sig_data' in locals() else None,
                schema_ev=schema_data if 'schema_data' in locals() else None,
                retrieval_readiness_ev=rr_data if 'rr_data' in locals() else None,
                answerability_ev=answerability_ev if 'answerability_ev' in locals() else None,
            )
            results["claim_grounding_engine"] = EngineResult(
                engine_name="claim_grounding_engine",
                status="success",
                claim_grounding=grounding_ev,
            )
        except Exception as e:
            results["claim_grounding_engine"] = EngineResult(
                engine_name="claim_grounding_engine",
                status="error",
                error_message=f"Claim grounding engine failed: {e}",
                claim_grounding=ClaimGroundingEvidence(
                    url=url,
                    engine_source="claim_grounding_engine",
                    facts=[f"Evaluation failed: {e}"],
                ),
            )

        # 19b. Cross-Page / Single-Page Schema Graph Validator (Milestone 1) — Reuses already-fetched HTML (zero extra HTTP requests)
        try:
            schema_val_ev = self.schema_validator_engine.evaluate_page(
                url=url,
                raw_html=static_html or primary_html,
                rendered_html=usable_rendered_dom,
                on_page=on_page_data if 'on_page_data' in locals() else None,
                content_ev=cnt_data if 'cnt_data' in locals() else None,
                entity_ev=ent_data if 'ent_data' in locals() else None,
                answerability_ev=answerability_ev if 'answerability_ev' in locals() else None,
                schema_ev=schema_data if 'schema_data' in locals() else None,
            )
            results["schema_validator_engine"] = EngineResult(
                engine_name="schema_validator_engine",
                status="success" if schema_val_ev.status == SchemaValidationStatus.SUCCESS else schema_val_ev.status.value.lower(),
                error_message=schema_val_ev.error_message,
                schema_validation=schema_val_ev,
            )
        except Exception as e:
            results["schema_validator_engine"] = EngineResult(
                engine_name="schema_validator_engine",
                status="error",
                error_message=f"Schema validator engine failed: {e}",
                schema_validation=SchemaGraphValidationEvidence(
                    status=SchemaValidationStatus.ERROR,
                    scope="single_page",
                    error_message=f"Evaluation failed: {e}",
                    facts=[f"Evaluation failed: {e}"],
                ),
            )

        # 20. Multimodal & Agent Readiness Engine (Phase 10.4) — Reuses already-observed evidence (zero extra HTTP requests)
        try:
            img_res = results.get("image_engine")
            img_ev_data = img_res.image_seo if (img_res and img_res.image_seo) else None
            cg_res = results.get("claim_grounding_engine")
            cg_data = cg_res.claim_grounding if (cg_res and cg_res.claim_grounding) else None

            multimodal_agent_ev = self.multimodal_agent_engine.evaluate_page(
                url=url,
                raw_html=static_html or primary_html,
                rendered_html=usable_rendered_dom,
                image_seo_ev=img_ev_data,
                answerability_ev=answerability_ev if 'answerability_ev' in locals() else None,
                claim_grounding_ev=cg_data,
                entity_ev=ent_data if 'ent_data' in locals() else None,
                schema_ev=schema_data if 'schema_data' in locals() else None,
                on_page=on_page_data if 'on_page_data' in locals() else None,
            )
            results["multimodal_agent_engine"] = EngineResult(
                engine_name="multimodal_agent_engine",
                status="success",
                multimodal_agent=multimodal_agent_ev,
            )
        except Exception as e:
            results["multimodal_agent_engine"] = EngineResult(
                engine_name="multimodal_agent_engine",
                status="error",
                error_message=f"Multimodal agent engine failed: {e}",
                multimodal_agent=MultimodalAgentIntelligence(
                    url=url,
                    engine_source="multimodal_agent_engine",
                    facts=[f"Evaluation failed: {e}"],
                ),
            )

        # 21. Controlled External AI Visibility Engine (Phase 10.5) — Strictly opt-in; zero network calls if disabled
        if self.external_visibility_engine.enabled:
            try:
                top_ev = results.get("topic_intelligence_engine")
                top_data = top_ev.topic_intelligence if (top_ev and top_ev.topic_intelligence) else None
                ans_ev = results.get("answerability_engine")
                ans_data = ans_ev.answerability if (ans_ev and ans_ev.answerability) else None
                cg_ev = results.get("claim_grounding_engine")
                cg_data = cg_ev.claim_grounding if (cg_ev and cg_ev.claim_grounding) else None
                ent_ev = results.get("entity_engine")
                ent_data = ent_ev.entity if (ent_ev and ent_ev.entity) else None

                ext_vis_ev = self.external_visibility_engine.evaluate_page(
                    url=url,
                    on_page=on_page_data if 'on_page_data' in locals() else None,
                    entity_evidence=ent_data,
                    topic_evidence=top_data,
                    answerability_evidence=ans_data,
                    claim_evidence=cg_data,
                )
                results["external_visibility_engine"] = EngineResult(
                    engine_name="external_visibility_engine",
                    status="success" if ext_vis_ev.successful_observations_count > 0 else "skipped",
                    external_visibility=ext_vis_ev,
                )
            except Exception as e:
                results["external_visibility_engine"] = EngineResult(
                    engine_name="external_visibility_engine",
                    status="error",
                    error_message=f"External visibility engine failed: {e}",
                    external_visibility=ExternalVisibilityEvidence(
                        url=url,
                        engine_source="external_visibility_engine",
                        status=ExternalVisibilityStatus.ERROR,
                        facts=[f"Evaluation failed: {e}"],
                    ),
                )
        else:
            results["external_visibility_engine"] = EngineResult(
                engine_name="external_visibility_engine",
                status="skipped",
                external_visibility=ExternalVisibilityEvidence(
                    url=url,
                    engine_source="external_visibility_engine",
                    status=ExternalVisibilityStatus.DISABLED,
                    facts=["External AI visibility measurement is disabled (opt-in via --external-ai)."],
                ),
            )

        # 22. Host Canonical & Staging Mirror Integrity (Milestone 3) — Optional host-variant pass; zero extra HTTP during ordinary single-origin audits
        eff_check_variants = self.check_host_variants if check_host_variants is None else bool(check_host_variants)
        eff_staging = self.staging_mirrors if staging_mirrors is None else list(staging_mirrors)
        eff_gsc = self.gsc_property if gsc_property is None else gsc_property
        if eff_check_variants or eff_staging:
            try:
                prefetched: Dict[str, Dict[str, Any]] = {}
                if seo_res and seo_res.on_page and seo_res.on_page.status_code == 200 and seo_res.raw_html:
                    prefetched[url] = {
                        "status_code": 200,
                        "headers": dict(seo_res.on_page.response_headers or {}),
                        "raw_html": seo_res.raw_html,
                    }
                hc_ev = self.host_canonical_analyzer.analyze(
                    target_url=url,
                    staging_mirrors=eff_staging,
                    gsc_property=eff_gsc,
                    prefetched_responses=prefetched,
                    check_variants=eff_check_variants,
                )
                results["host_canonical_analyzer"] = EngineResult(
                    engine_name="host_canonical_analyzer",
                    status="success" if hc_ev.status in (HostCanonicalStatus.SUCCESS, HostCanonicalStatus.PARTIAL) else hc_ev.status.value.lower(),
                    host_canonical=hc_ev,
                )
            except Exception as e:
                results["host_canonical_analyzer"] = EngineResult(
                    engine_name="host_canonical_analyzer",
                    status="error",
                    error_message=f"Host canonical analyzer failed: {e}",
                    host_canonical=HostCanonicalMatrixEvidence(
                        status=HostCanonicalStatus.ERROR,
                        target_url=url,
                        limitations=[f"Evaluation failed: {e}"],
                    ),
                )

        # 23. Site Meta Consistency Evaluation (Milestone 4) — Reuses collected HTML & On-Page signals (zero extra HTTP requests)
        try:
            mc_ev = SiteMetaConsistencyAnalyzer.evaluate_page(
                url=url,
                raw_html=static_html or primary_html,
                on_page=on_page_data if 'on_page_data' in locals() else None,
            )
            results["meta_consistency_analyzer"] = EngineResult(
                engine_name="meta_consistency_analyzer",
                status="success" if mc_ev.status == "success" else mc_ev.status,
                meta_consistency=mc_ev,
            )
        except Exception as e:
            results["meta_consistency_analyzer"] = EngineResult(
                engine_name="meta_consistency_analyzer",
                status="error",
                error_message=f"Meta consistency analyzer failed: {e}",
                meta_consistency=SiteMetaConsistencyEvidence(
                    status="error",
                    scope="single_page",
                    limitations=[f"Evaluation failed: {e}"],
                ),
            )

        # 24. Hreflang Validation Evaluation (Milestone 6) — Reuses collected HTML & response headers (zero extra HTTP requests)
        try:
            hl_ev = HreflangValidationAnalyzer.evaluate_page(
                url=url,
                raw_html=static_html or primary_html,
                on_page=on_page_data if 'on_page_data' in locals() else None,
                response_headers=headers if 'headers' in locals() else None,
            )
            results["hreflang_validation_analyzer"] = EngineResult(
                engine_name="hreflang_validation_analyzer",
                status="success" if hl_ev.status != HreflangValidationStatus.ERROR else "error",
                hreflang_validation=hl_ev,
            )
        except Exception as e:
            results["hreflang_validation_analyzer"] = EngineResult(
                engine_name="hreflang_validation_analyzer",
                status="error",
                error_message=f"Hreflang validation analyzer failed: {e}",
                hreflang_validation=HreflangValidationEvidence(
                    status=HreflangValidationStatus.ERROR,
                    scope="single_page",
                    limitations=[f"Evaluation failed: {e}"],
                ),
            )

        # 25. Crawl Efficiency Evaluation (Milestone 7 - Single-Page Fallback, zero extra HTTP)
        try:
            http_on_page = static_on_page or on_page_data
            ce_ev = CrawlEfficiencyAnalyzer.evaluate_page(
                url=url,
                raw_html=static_html or primary_html,
                response_headers=headers if 'headers' in locals() else None,
                status_code=http_on_page.status_code if http_on_page else None,
                final_url=http_on_page.final_url if http_on_page else None,
            )
            results["crawl_efficiency_analyzer"] = EngineResult(
                engine_name="crawl_efficiency_analyzer",
                status="success" if ce_ev.status != Milestone7Status.ERROR else "error",
                crawl_efficiency=ce_ev,
            )
        except Exception as e:
            results["crawl_efficiency_analyzer"] = EngineResult(
                engine_name="crawl_efficiency_analyzer",
                status="error",
                error_message=f"Crawl efficiency analyzer failed: {e}",
                crawl_efficiency=CrawlEfficiencyEvidence(
                    status=Milestone7Status.ERROR,
                    scope="single_page",
                    limitations=[f"Evaluation failed: {e}"],
                ),
            )

        # 26. Asset Waste Evaluation (Milestone 7, reuses Playwright/CDP + ImageSEO + DOM)
        try:
            aw_ev = AssetWasteAnalyzer.evaluate_page(
                url=url,
                performance=perf_res.performance if (perf_res and perf_res.performance) else None,
                image_seo=img_res.image_seo if ('img_res' in locals() and img_res and img_res.image_seo) else None,
                raw_html=primary_html or static_html,
                response_headers=headers if 'headers' in locals() else None,
            )
            results["asset_waste_analyzer"] = EngineResult(
                engine_name="asset_waste_analyzer",
                status="success" if aw_ev.status != Milestone7Status.ERROR else "error",
                asset_waste=aw_ev,
            )
        except Exception as e:
            results["asset_waste_analyzer"] = EngineResult(
                engine_name="asset_waste_analyzer",
                status="error",
                error_message=f"Asset waste analyzer failed: {e}",
                asset_waste=AssetWasteEvidence(
                    status=Milestone7Status.ERROR,
                    scope="single_page",
                    limitations=[f"Evaluation failed: {e}"],
                ),
            )

        return results
