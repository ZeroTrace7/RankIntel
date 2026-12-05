"""
Intelligence Synthesizer — Reconciles evidence from all engines,
computes holistic health scores, builds prioritized action plans, and generates fixes.
"""
from __future__ import annotations
from datetime import datetime
from urllib.parse import urlparse
from typing import Dict, List, Optional

from rankintel.models.schema import (
    EngineResult,
    ConflictFinding,
    PrioritizedAction,
    SynthesisReport,
    OnPageEvidence,
    RobotsEvidence,
    SchemaEvidence,
    GeoAeoEvidence,
    TrustStackResult,
    PerformanceEvidence,
    CloudIntelligenceEvidence,
    ImageSEOEvidence,
    AccessibilityEvidence,
    SecurityEvidence,
    ContentEvidence,
    EntityEvidence,
    InternalLinkEvidence,
    SearchSignalEvidence,
    PageTopicIntelligence,
    PageQueryEvidence,
    PageIntentEvidence,
    PageCannibalizationEvidence,
    RetrievalReadinessEvidence,
    HostCanonicalMatrixEvidence,
    HostCanonicalStatus,
    HostCanonicalFinding,
    SiteMetaConsistencyEvidence,
    HreflangValidationEvidence,
    CrawlEfficiencyEvidence,
    AssetWasteEvidence,
    ServerLogFieldMapping,
    ServerLogIntelligenceEvidence,
    ServerLogStatus,
    ServerLogThresholds,
    TrustedProxyConfig,
    GscCannibalizationEvidence,
    GscCannibalizationStatus,
    GscQueryCannibalizationClassification,
    GscQueryCannibalizationThresholds,
    GscSearchAnalyticsDataset,
    EvidenceProvenanceTag,
    SiteCrawlResult,
    SecurityStatus,
    WcagStatus,
    SecuritySeverity,
    AccessibilitySeverity
)
from rankintel.evidence.conflicts import ConflictDetector
from rankintel.evidence.provenance import ProvenanceTagger
from rankintel.intelligence.fixer import FixGenerator
from rankintel.intelligence.remediation_engine import RemediationEngine
from rankintel.providers.external import OpenSEOProvider
from rankintel.providers.search_console import SearchConsoleProvider
from rankintel.analyzers.gsc_cannibalization_analyzer import GscQueryCannibalizationAnalyzer
from rankintel.analyzers.server_log_analyzer import ServerLogIntelligenceAnalyzer
from rankintel.references.quality_gates import META_LENGTH_BOUNDS, HEADING_HIERARCHY_RULES
from rankintel.analyzers.trust_evaluator import TrustEvaluator

class IntelligenceSynthesizer:
    """Synthesizes multi-engine findings into a single unified intelligence audit."""

    def __init__(self):
        self.conflict_detector = ConflictDetector()

    def synthesize(
        self,
        url: str,
        engine_results: Dict[str, EngineResult],
        external_intelligence: bool = False,
        gsc_property: Optional[str] = None,
        gsc_start_date: Optional[str] = None,
        gsc_end_date: Optional[str] = None,
        gsc_data_state: str = "final",
        gsc_dimensions: Optional[List[str]] = None,
        gsc_scope_property: Optional[str] = None,
        gsc_search_type: str = "web",
        gsc_device: Optional[str] = None,
        gsc_country: Optional[str] = None,
        gsc_compare_start_date: Optional[str] = None,
        gsc_compare_end_date: Optional[str] = None,
        gsc_cannibalization_thresholds: Optional[GscQueryCannibalizationThresholds] = None,
        site_crawl: Optional[SiteCrawlResult] = None,
        server_log_paths: Optional[List[str]] = None,
        server_log_format: str = "auto",
        server_log_field_mapping: Optional[ServerLogFieldMapping] = None,
        server_log_timezone: Optional[str] = None,
        server_log_start_date: Optional[str] = None,
        server_log_end_date: Optional[str] = None,
        server_log_compare_start_date: Optional[str] = None,
        server_log_compare_end_date: Optional[str] = None,
        server_log_trusted_cidrs: Optional[Dict[str, List[str]]] = None,
        server_log_trusted_proxy: Optional[TrustedProxyConfig] = None,
        server_log_thresholds: Optional[ServerLogThresholds] = None,
    ) -> SynthesisReport:
        if not url.startswith("http://") and not url.startswith("https://"):
            url = "https://" + url
        parsed = urlparse(url)
        domain = parsed.netloc
        timestamp = datetime.now().strftime("%Y-%m-%d")

        # Detect conflicts across engines
        conflicts = self.conflict_detector.detect(engine_results)

        # Build evidence provenance chain
        provenance = ProvenanceTagger.tag(engine_results)

        # Reconcile Unified State (Prioritizing Browser DOM if available, otherwise static SEO)
        seo_res = engine_results.get("advertools_seo")
        browser_res = engine_results.get("browser_engine")
        geo_res = engine_results.get("rankintel_geo")
        perf_res = engine_results.get("performance_engine")

        # 1. OnPage Reconciliation
        if browser_res and browser_res.on_page and browser_res.on_page.status_code == 200:
            unified_on_page = browser_res.on_page
            # Merge response headers, links, title, description, and canonical if static SEO had them
            if seo_res and seo_res.on_page:
                if not unified_on_page.title and seo_res.on_page.title:
                    unified_on_page.title = seo_res.on_page.title
                    unified_on_page.title_length = seo_res.on_page.title_length
                if not unified_on_page.meta_description and seo_res.on_page.meta_description:
                    unified_on_page.meta_description = seo_res.on_page.meta_description
                    unified_on_page.meta_desc_length = seo_res.on_page.meta_desc_length
                if not unified_on_page.canonical_url and seo_res.on_page.canonical_url:
                    unified_on_page.canonical_url = seo_res.on_page.canonical_url
                if not unified_on_page.response_headers and seo_res.on_page.response_headers:
                    unified_on_page.response_headers = seo_res.on_page.response_headers
                if not unified_on_page.internal_links and seo_res.on_page.internal_links:
                    unified_on_page.internal_links = seo_res.on_page.internal_links
                if not unified_on_page.external_links and seo_res.on_page.external_links:
                    unified_on_page.external_links = seo_res.on_page.external_links
        elif seo_res and seo_res.on_page:
            unified_on_page = seo_res.on_page
        else:
            unified_on_page = OnPageEvidence(url=url)

        # 2. Robots Reconciliation (advertools is primary authority)
        if seo_res and seo_res.robots:
            unified_robots = seo_res.robots
        else:
            unified_robots = RobotsEvidence()

        # 3. Schema Reconciliation (Union of static + browser)
        all_schemas = set()
        validation_issues = []
        sameas_urls = set()
        has_org = False
        has_author = False
        is_js_injected = False

        if seo_res and seo_res.schema_data:
            all_schemas.update(seo_res.schema_data.detected_types)
            validation_issues.extend(seo_res.schema_data.validation_issues)
            sameas_urls.update(seo_res.schema_data.sameas_urls)
            has_org = has_org or seo_res.schema_data.has_organization
            has_author = has_author or seo_res.schema_data.has_author

        if browser_res and browser_res.schema_data:
            all_schemas.update(browser_res.schema_data.detected_types)
            validation_issues.extend(browser_res.schema_data.validation_issues)
            sameas_urls.update(browser_res.schema_data.sameas_urls)
            has_org = has_org or browser_res.schema_data.has_organization
            has_author = has_author or browser_res.schema_data.has_author
            if any(c.category == "CLIENT_RENDERED_SCHEMA" for c in conflicts):
                is_js_injected = True

        unified_schema = SchemaEvidence(
            detected_types=list(all_schemas),
            deprecated_types_detected=[s for s in all_schemas if s in ["FAQPage", "SpecialAnnouncement"]],
            blocks_count=len(all_schemas),
            is_injected_via_js=is_js_injected,
            validation_issues=list(set(validation_issues)),
            sameas_urls=list(sameas_urls),
            has_organization=has_org,
            has_author=has_author,
            engine_source="triangulated_union"
        )

        # 4. GEO Reconciliation
        if geo_res and geo_res.geo_aeo:
            unified_geo = geo_res.geo_aeo
        else:
            unified_geo = GeoAeoEvidence()

        # 5. Trust Stack Reconciliation — pass raw_html (browser DOM or static HTML fallback)
        browser_res = engine_results.get("browser_engine")
        _raw_html = (
            browser_res.raw_html
            if (browser_res and browser_res.raw_html)
            else (seo_res.raw_html if seo_res else None)
        )
        unified_trust = TrustEvaluator.evaluate(
            url=url,
            on_page=unified_on_page,
            schema=unified_schema,
            geo=unified_geo,
            raw_html=_raw_html,
        )


        # 6. Performance Telemetry Reconciliation
        if perf_res and perf_res.performance:
            unified_performance = perf_res.performance
        else:
            unified_performance = PerformanceEvidence(
                overall_performance_score=0,
                source="unavailable",
                notes=["Performance engine did not execute — score excluded from holistic formula."],
            )


        # 7. Cloud Intelligence Reconciliation (OpenSEO MCP)
        cloud_res = engine_results.get("mcp_cloud")
        cloud_intelligence = (
            cloud_res.cloud_intelligence
            if cloud_res and cloud_res.cloud_intelligence
            else CloudIntelligenceEvidence()
        )

        keyword_score = 0
        if cloud_intelligence.available and cloud_intelligence.keywords:
            traffic = cloud_intelligence.keywords.estimated_monthly_traffic
            if traffic >= 100_000:
                keyword_score = 95
            elif traffic >= 25_000:
                keyword_score = 80
            elif traffic >= 5_000:
                keyword_score = 65
            elif traffic >= 500:
                keyword_score = 50
            else:
                keyword_score = 35

        # Compute Holistic Health Score
        tech_score = self._compute_technical_score(unified_on_page, unified_robots, unified_schema)
        geo_score = (
            unified_geo.overall_citability_score
            if (geo_res and geo_res.status == "success")
            else 40  # Default only when GEO engine didn't execute
        )
        trust_score = unified_trust.overall_score
        perf_score = unified_performance.overall_performance_score
        perf_available = unified_performance.source != "unavailable"

        # Holistic Triangulated Score — formula depends on which engines ran:
        score_availability_states: Dict[str, str] = {
            "overall_health_score": "AVAILABLE",
            "technical_health_score": "AVAILABLE",
            "geo_readiness_score": "AVAILABLE" if (geo_res and geo_res.status == "success") else "FALLBACK_BASELINE",
            "trust_score": "AVAILABLE",
            "performance_score": "AVAILABLE" if perf_available else "UNAVAILABLE",
            "keyword_score": "AVAILABLE" if (cloud_intelligence.available and keyword_score > 0) else "UNAVAILABLE_DISABLED",
            "security_score": "NOT_APPLICABLE_STATUS_ONLY",
            "image_seo_score": "NOT_APPLICABLE_STATUS_ONLY",
            "accessibility_score": "NOT_APPLICABLE_STATUS_ONLY",
            "site_health_score": "UNAVAILABLE_NOT_COMPUTED",
        }
        if cloud_intelligence.available and keyword_score > 0:
            # 5-Engine Formula: Tech 30% | GEO 25% | Trust 20% | Perf 15% | Keyword 10%
            formula_mode = "5_engine"
            if perf_available:
                overall_health = int(round(
                    (tech_score * 0.30) + (geo_score * 0.25) +
                    (trust_score * 0.20) + (perf_score * 0.15) + (keyword_score * 0.10)
                ))
            else:
                # Redistribute perf weight across remaining components
                formula_mode = "4_engine"
                overall_health = int(round(
                    (tech_score * 0.35) + (geo_score * 0.30) +
                    (trust_score * 0.25) + (keyword_score * 0.10)
                ))
        elif perf_available:
            # Standard 4-Engine Formula: Tech 35% | GEO 30% | Trust 20% | Perf 15%
            formula_mode = "4_engine"
            overall_health = int(round(
                (tech_score * 0.35) + (geo_score * 0.30) +
                (trust_score * 0.20) + (perf_score * 0.15)
            ))
        else:
            # 3-Engine Formula (no performance): Tech 44% | GEO 37% | Trust 19%
            formula_mode = "3_engine"
            overall_health = int(round(
                (tech_score * 0.44) + (geo_score * 0.37) + (trust_score * 0.19)
            ))

        # 8. Phase 7 Reconciliations (Image SEO, Accessibility, Security)
        img_res = engine_results.get("image_engine")
        unified_image_seo = (
            img_res.image_seo
            if (img_res and img_res.image_seo)
            else ImageSEOEvidence()
        )

        a11y_res = engine_results.get("accessibility_engine")
        unified_accessibility = (
            a11y_res.accessibility
            if (a11y_res and a11y_res.accessibility)
            else AccessibilityEvidence(url=url, wcag_aa_status=WcagStatus.UNKNOWN)
        )

        sec_res = engine_results.get("security_engine")
        unified_security = (
            sec_res.security
            if (sec_res and sec_res.security)
            else SecurityEvidence(url=url, overall_status=SecurityStatus.UNKNOWN)
        )

        # 9. Content Intelligence Reconciliation (Phase 8.1)
        cnt_res = engine_results.get("content_engine")
        unified_content = (
            cnt_res.content
            if (cnt_res and cnt_res.content)
            else ContentEvidence(url=url)
        )

        # 10. Entity Intelligence Reconciliation (Phase 8.2)
        ent_res = engine_results.get("entity_engine")
        unified_entity = (
            ent_res.entity
            if (ent_res and ent_res.entity)
            else EntityEvidence(url=url)
        )

        # 11. Internal Link Intelligence Reconciliation (Phase 8.3)
        link_res = engine_results.get("internal_link_engine")
        unified_internal_link = (
            link_res.internal_link
            if (link_res and link_res.internal_link)
            else InternalLinkEvidence(url=url)
        )

        # 12. Search Signal Intelligence Reconciliation (Phase 9.1 - Layer A)
        sig_res = engine_results.get("search_signal_engine")
        unified_search_signal = (
            sig_res.search_signal
            if (sig_res and sig_res.search_signal)
            else SearchSignalEvidence(url=url)
        )

        # 13. Topic Intelligence Reconciliation (Phase 9.2 - Layer A)
        topic_res = engine_results.get("topic_intelligence_engine")
        unified_topic = (
            topic_res.topic_intelligence
            if (topic_res and topic_res.topic_intelligence)
            else PageTopicIntelligence(url=url)
        )

        # 14. Query-Page Mapping Reconciliation (Phase 9.3 - Layer A)
        qp_res = engine_results.get("query_page_mapping_engine")
        unified_query_page = (
            qp_res.query_page
            if (qp_res and qp_res.query_page)
            else PageQueryEvidence(url=url)
        )

        # 15. Search Intent Reconciliation (Phase 9.4 - Layer A)
        intent_res = engine_results.get("search_intent_engine")
        unified_search_intent = (
            intent_res.search_intent
            if (intent_res and intent_res.search_intent)
            else PageIntentEvidence(url=url)
        )

        # 16. Cannibalization & Search Gap Reconciliation (Phase 9.5 - Layer A)
        cann_res = engine_results.get("cannibalization_analyzer")
        unified_cannibalization = (
            cann_res.cannibalization
            if (cann_res and cann_res.cannibalization)
            else PageCannibalizationEvidence(url=url)
        )

        # 17. Retrieval Readiness Reconciliation (Phase 10.1)
        retrieval_res = engine_results.get("retrieval_readiness_engine")
        unified_retrieval_readiness = (
            retrieval_res.retrieval_readiness
            if (retrieval_res and retrieval_res.retrieval_readiness)
            else None
        )

        # 18. Answerability & Information Extraction Reconciliation (Phase 10.2)
        ans_res = engine_results.get("answerability_engine")
        unified_answerability = (
            ans_res.answerability
            if (ans_res and ans_res.answerability)
            else None
        )

        # 19. Claim Grounding & Entity Intelligence Reconciliation (Phase 10.3)
        grounding_res = engine_results.get("claim_grounding_engine")
        unified_claim_grounding = (
            grounding_res.claim_grounding
            if (grounding_res and grounding_res.claim_grounding)
            else None
        )

        # 19b. Schema Graph Validation Reconciliation (Milestone 1)
        schema_val_res = engine_results.get("schema_validator_engine")
        unified_schema_validation = (
            schema_val_res.schema_validation
            if (schema_val_res and schema_val_res.schema_validation)
            else None
        )

        # 20. Multimodal & Agent Readiness Reconciliation (Phase 10.4)
        mma_res = engine_results.get("multimodal_agent_engine")
        unified_multimodal_agent = (
            mma_res.multimodal_agent
            if (mma_res and mma_res.multimodal_agent)
            else None
        )

        # 21. Controlled External AI Visibility Reconciliation (Phase 10.5)
        ext_res = engine_results.get("external_visibility_engine")
        unified_external_visibility = (
            ext_res.external_visibility
            if (ext_res and ext_res.external_visibility)
            else None
        )

        # 22. Host Canonical & Staging Mirror Integrity (Milestone 3)
        hc_res = engine_results.get("host_canonical_analyzer")
        unified_host_canonical = (
            hc_res.host_canonical
            if (hc_res and hc_res.host_canonical)
            else None
        )
        effective_scope_prop = gsc_scope_property or gsc_property
        if unified_host_canonical is None and effective_scope_prop:
            from rankintel.analyzers.host_canonical_analyzer import HostCanonicalAndMirrorAnalyzer
            observed_canon = unified_on_page.canonical_url or url
            gsc_scope = HostCanonicalAndMirrorAnalyzer.evaluate_gsc_property_scope(
                effective_scope_prop, observed_canon
            )
            hc_findings: List[HostCanonicalFinding] = []
            if gsc_scope and gsc_scope.gsc_host_mismatch:
                hc_findings.append(
                    HostCanonicalFinding(
                        finding_id="FINDING-GSC-PROPERTY-HOST-MISMATCH",
                        code="PROPERTY_HOST_MISMATCH",
                        severity="HIGH",
                        title="Google Search Console property scope mismatches observed canonical host",
                        description="; ".join(gsc_scope.mismatch_reasons),
                        source_url=gsc_scope.configured_property,
                        affected_host=gsc_scope.observed_canonical_host or domain,
                        observed_status=gsc_scope.scope_status,
                        comparison_basis=f"configured={gsc_scope.configured_property} vs canonical={observed_canon}",
                    )
                )
            unified_host_canonical = HostCanonicalMatrixEvidence(
                status=HostCanonicalStatus.SUCCESS,
                target_url=url,
                canonical_host=gsc_scope.observed_canonical_host if gsc_scope else domain,
                canonical_url=observed_canon,
                http_requests_made=0,
                gsc_property_scope=gsc_scope,
                gsc_host_mismatch=bool(gsc_scope and gsc_scope.gsc_host_mismatch),
                findings=hc_findings,
                limitations=[gsc_scope.ownership_verification_note] if gsc_scope else [],
            )
        elif unified_host_canonical is not None and effective_scope_prop and unified_host_canonical.gsc_property_scope is None:
            from rankintel.analyzers.host_canonical_analyzer import HostCanonicalAndMirrorAnalyzer
            observed_canon = unified_host_canonical.canonical_url or unified_on_page.canonical_url or url
            gsc_scope = HostCanonicalAndMirrorAnalyzer.evaluate_gsc_property_scope(
                effective_scope_prop, observed_canon
            )
            unified_host_canonical.gsc_property_scope = gsc_scope
            unified_host_canonical.gsc_host_mismatch = bool(gsc_scope and gsc_scope.gsc_host_mismatch)
            if gsc_scope and gsc_scope.gsc_host_mismatch:
                unified_host_canonical.findings.append(
                    HostCanonicalFinding(
                        finding_id="FINDING-GSC-PROPERTY-HOST-MISMATCH",
                        code="PROPERTY_HOST_MISMATCH",
                        severity="HIGH",
                        title="Google Search Console property scope mismatches observed canonical host",
                        description="; ".join(gsc_scope.mismatch_reasons),
                        source_url=gsc_scope.configured_property,
                        affected_host=gsc_scope.observed_canonical_host or domain,
                        observed_status=gsc_scope.scope_status,
                        comparison_basis=f"configured={gsc_scope.configured_property} vs canonical={observed_canon}",
                    )
                )

        # 23. Site Meta Consistency Reconciliation (Milestone 4)
        mc_res = engine_results.get("meta_consistency_analyzer")
        unified_meta_consistency = (
            mc_res.meta_consistency
            if (mc_res and mc_res.meta_consistency)
            else None
        )

        # 24. Hreflang Validation Reconciliation (Milestone 6)
        hl_res = engine_results.get("hreflang_validation_analyzer")
        unified_hreflang = (
            hl_res.hreflang_validation
            if (hl_res and hl_res.hreflang_validation)
            else None
        )

        # 25. Crawl Efficiency & Asset Waste Reconciliation (Milestone 7 - Formula-Invariant)
        ce_res = engine_results.get("crawl_efficiency_analyzer")
        unified_crawl_efficiency = (
            ce_res.crawl_efficiency
            if (ce_res and ce_res.crawl_efficiency)
            else None
        )
        aw_res = engine_results.get("asset_waste_analyzer")
        unified_asset_waste = (
            aw_res.asset_waste
            if (aw_res and aw_res.asset_waste)
            else None
        )

        # 26. Server Log Intelligence Reconciliation (Milestone 8 - Formula-Invariant, Explicit Opt-In Only)
        sl_res = engine_results.get("server_log_intelligence_analyzer")
        if sl_res and sl_res.server_log:
            unified_server_log = sl_res.server_log
        elif server_log_paths:
            unified_server_log = ServerLogIntelligenceAnalyzer.analyze_logs(
                log_paths=server_log_paths,
                target_url=url,
                log_format=server_log_format,
                field_mapping=server_log_field_mapping,
                configured_timezone=server_log_timezone,
                start_date=server_log_start_date,
                end_date=server_log_end_date,
                compare_start_date=server_log_compare_start_date,
                compare_end_date=server_log_compare_end_date,
                trusted_crawler_cidrs=server_log_trusted_cidrs,
                trusted_proxy_config=server_log_trusted_proxy,
                thresholds=server_log_thresholds,
                site_crawl=site_crawl,
                crawl_efficiency=unified_crawl_efficiency,
                on_page=unified_on_page,
            )
            provenance.append(self._build_server_log_provenance_tag(unified_server_log))
        else:
            unified_server_log = ServerLogIntelligenceAnalyzer.build_not_configured(target_url=url)

        # Build Prioritized Actions
        actions = self._build_prioritized_actions(
            unified_on_page,
            unified_robots,
            unified_schema,
            unified_geo,
            unified_trust,
            unified_performance,
            conflicts,
            security=unified_security,
            accessibility=unified_accessibility,
            image_seo=unified_image_seo,
            content=unified_content,
            entity=unified_entity,
            internal_link=unified_internal_link,
            host_canonical=unified_host_canonical,
            meta_consistency=unified_meta_consistency,
            hreflang=unified_hreflang,
            crawl_efficiency=unified_crawl_efficiency,
            asset_waste=unified_asset_waste,
            server_log=unified_server_log,
        )

        # Generate Production Fixes — only when genuinely needed
        meta_fixes = FixGenerator.generate_meta_fixes(unified_on_page, domain)
        jsonld_fix = FixGenerator.generate_jsonld_schema(url, domain, unified_on_page, unified_schema)
        llms_fix = FixGenerator.generate_llms_txt(domain, url, unified_on_page, unified_geo)
        robots_fix = FixGenerator.generate_hardened_robots_txt()

        fixes: dict = {**meta_fixes}
        if jsonld_fix:
            fixes["jsonld_schema"] = jsonld_fix
        if llms_fix:
            fixes["llms_txt"] = llms_fix
        if robots_fix:
            fixes["hardened_robots"] = robots_fix

        report = SynthesisReport(
            url=url,
            domain=domain,
            timestamp=timestamp,
            overall_health_score=overall_health,
            geo_readiness_score=geo_score,
            technical_health_score=tech_score,
            trust_score=trust_score,
            performance_score=perf_score,
            keyword_score=keyword_score,
            score_formula_mode=formula_mode,
            score_availability_states=score_availability_states,
            engines_executed=[k for k, v in engine_results.items() if v.status == "success"],
            conflicts_detected=conflicts,
            prioritized_actions=actions,
            provenance=provenance,
            unified_on_page=unified_on_page,
            unified_robots=unified_robots,
            unified_schema=unified_schema,
            unified_geo=unified_geo,
            unified_trust=unified_trust,
            unified_performance=unified_performance,
            unified_image_seo=unified_image_seo,
            unified_accessibility=unified_accessibility,
            unified_security=unified_security,
            unified_content=unified_content,
            unified_entity=unified_entity,
            unified_internal_link=unified_internal_link,
            unified_search_signal=unified_search_signal,
            unified_topic=unified_topic,
            unified_query_page=unified_query_page,
            unified_search_intent=unified_search_intent,
            unified_cannibalization=unified_cannibalization,
            unified_retrieval_readiness=unified_retrieval_readiness,
            unified_answerability=unified_answerability,
            unified_claim_grounding=unified_claim_grounding,
            unified_schema_validation=unified_schema_validation,
            unified_multimodal_agent=unified_multimodal_agent,
            unified_external_visibility=unified_external_visibility,
            unified_host_canonical=unified_host_canonical,
            unified_meta_consistency=unified_meta_consistency,
            unified_hreflang=unified_hreflang,
            unified_crawl_efficiency=unified_crawl_efficiency,
            unified_asset_waste=unified_asset_waste,
            unified_server_log=unified_server_log,
            cloud_intelligence=cloud_intelligence,
            fixes=fixes
        )
        report.remediation_records = RemediationEngine.generate_remediations(report)
        if external_intelligence:
            provider = OpenSEOProvider()
            report.external_intelligence = provider.enrich(url, report.remediation_records)
        
        if gsc_property:
            import datetime as dt
            if not gsc_start_date or not gsc_end_date:
                end_dt = dt.date.today() - dt.timedelta(days=2)
                start_dt = end_dt - dt.timedelta(days=30)
                gsc_end_date = gsc_end_date or end_dt.isoformat()
                gsc_start_date = gsc_start_date or start_dt.isoformat()
                
            gsc_provider = SearchConsoleProvider(
                property_url=gsc_property,
                start_date=gsc_start_date,
                end_date=gsc_end_date,
                data_state=gsc_data_state,
                dimensions=gsc_dimensions,
                search_type=gsc_search_type,
                device_filter=gsc_device,
                country_filter=gsc_country,
            )
            report.search_console_intelligence = gsc_provider.enrich(url, report.remediation_records)

            # Milestone 5: GSC Query-Split Cannibalization Analysis (reuses read-only provider)
            try:
                gsc_dataset = gsc_provider.fetch_cannibalization_dataset(include_property_summary=True)
            except Exception as exc:
                gsc_dataset = None
                report.gsc_cannibalization_intelligence = GscCannibalizationEvidence(
                    status=GscCannibalizationStatus.ERROR,
                    property_url=gsc_property,
                    property_scope=unified_host_canonical.gsc_property_scope if unified_host_canonical else None,
                    error_message=f"GSC query-split dataset retrieval failed: {exc}",
                )

            if isinstance(gsc_dataset, GscSearchAnalyticsDataset):
                comp_dataset = None
                if gsc_compare_start_date and gsc_compare_end_date:
                    try:
                        raw_comp = gsc_provider.fetch_cannibalization_dataset(
                            start_date=gsc_compare_start_date,
                            end_date=gsc_compare_end_date,
                            include_property_summary=False,
                        )
                        if isinstance(raw_comp, GscSearchAnalyticsDataset):
                            comp_dataset = raw_comp
                    except Exception:
                        comp_dataset = None

                gsc_cann = GscQueryCannibalizationAnalyzer.analyze(
                    dataset=gsc_dataset,
                    property_url=gsc_property,
                    target_url=url,
                    site_crawl=site_crawl or report.site_crawl,
                    on_page=unified_on_page,
                    host_canonical=unified_host_canonical,
                    meta_consistency=unified_meta_consistency,
                    raw_html=_raw_html,
                    comparison_dataset=comp_dataset,
                    thresholds=gsc_cannibalization_thresholds,
                )
                report.gsc_cannibalization_intelligence = gsc_cann
                GscQueryCannibalizationAnalyzer.cache_datasets_for_report(report, gsc_dataset, comp_dataset)

                report.provenance.append(EvidenceProvenanceTag(
                    finding=(
                        f"GSC Query-Split Cannibalization ({gsc_cann.status.value}): "
                        f"{gsc_cann.total_queries_evaluated} queries evaluated, "
                        f"{gsc_cann.multi_page_queries_count} multi-page"
                    ),
                    source_file=f"Google Search Console ({gsc_property}, {gsc_start_date}..{gsc_end_date}, type={gsc_search_type}, state={gsc_data_state})",
                    engine="gsc_query_cannibalization_analyzer",
                    evidence_snippet=f"Provenance: FIRST_PARTY_SEARCH_CONSOLE; Classifications: {gsc_cann.classification_counts}",
                    confidence="high" if gsc_cann.status == GscCannibalizationStatus.AVAILABLE else "medium",
                ))

                for qf in gsc_cann.findings:
                    if qf.classification in (
                        GscQueryCannibalizationClassification.LIKELY_INTENT_OVERLAP,
                        GscQueryCannibalizationClassification.POSSIBLE_URL_DOMINANCE_SHIFT,
                    ):
                        report.prioritized_actions.append(PrioritizedAction(
                            level=qf.severity if qf.severity in ("HIGH", "MEDIUM") else "MEDIUM",
                            title=f"Review GSC Query Split ({qf.classification.value}): '{qf.raw_query}'",
                            finding=(
                                f"Query '{qf.raw_query}' received {qf.total_impressions:,} impressions across "
                                f"{qf.distinct_canonical_candidate_pages} canonical candidate page(s): "
                                f"{', '.join(qf.canonical_url_identities[:3])}."
                            ),
                            rationale=qf.analyses[0] if qf.analyses else qf.recommended_next_action,
                            engine_confidence=f"{qf.confidence} (FIRST_PARTY_SEARCH_CONSOLE + RankIntel metadata)",
                        ))
            
        return report

    def _compute_technical_score(
        self, on_page: OnPageEvidence, robots: RobotsEvidence, schema: SchemaEvidence
    ) -> int:
        score = 100

        # Title checks — mutually exclusive: absence OR wrong length, never both
        if not on_page.title:
            score -= 25
        elif on_page.title_length < META_LENGTH_BOUNDS["title_min"] or on_page.title_length > META_LENGTH_BOUNDS["title_max"]:
            score -= 10

        # Description checks — mutually exclusive: absence OR wrong length, never both
        if not on_page.meta_description:
            score -= 20
        elif on_page.meta_desc_length < META_LENGTH_BOUNDS["desc_min"] or on_page.meta_desc_length > META_LENGTH_BOUNDS["desc_max"]:
            score -= 10

        # H1 checks
        if on_page.h1_count != 1:
            score -= 15

        # Image alt checks
        if on_page.total_images > 0:
            alt_ratio = on_page.images_with_alt / on_page.total_images
            if alt_ratio < 0.8:
                score -= 10

        # Schema checks
        if not schema.detected_types:
            score -= 20

        return max(score, 10)


    def _build_prioritized_actions(
        self,
        on_page: OnPageEvidence,
        robots: RobotsEvidence,
        schema: SchemaEvidence,
        geo: GeoAeoEvidence,
        trust: TrustStackResult,
        perf: PerformanceEvidence,
        conflicts: List[ConflictFinding],
        security: Optional[SecurityEvidence] = None,
        accessibility: Optional[AccessibilityEvidence] = None,
        image_seo: Optional[ImageSEOEvidence] = None,
        content: Optional[ContentEvidence] = None,
        entity: Optional[EntityEvidence] = None,
        internal_link: Optional[InternalLinkEvidence] = None,
        host_canonical: Optional[HostCanonicalMatrixEvidence] = None,
        meta_consistency: Optional[SiteMetaConsistencyEvidence] = None,
        hreflang: Optional[HreflangValidationEvidence] = None,
        crawl_efficiency: Optional[CrawlEfficiencyEvidence] = None,
        asset_waste: Optional[AssetWasteEvidence] = None,
        server_log: Optional[ServerLogIntelligenceEvidence] = None,
    ) -> List[PrioritizedAction]:
        actions: List[PrioritizedAction] = []

        # High/Critical Conflicts first
        for c in conflicts:
            if c.severity in ("HIGH", "CRITICAL"):
                actions.append(PrioritizedAction(
                    level="CRITICAL",
                    title=f"Resolve Triangulation Conflict: {c.feature}",
                    finding=c.description,
                    rationale=c.interpretation,
                    engine_confidence="VERY HIGH (Cross-engine divergence)"
                ))

        # Title issues
        if on_page.title_length > 65 or on_page.title_length < 30:
            actions.append(PrioritizedAction(
                level="HIGH",
                title="Optimize Title Tag Length & CTR Hook",
                finding=f"Current title is {on_page.title_length} characters.",
                rationale="Titles over 60 chars are truncated in SERPs with ellipses. Target 50-60 chars with primary keyword front-loaded.",
                engine_confidence="HIGH (Deterministic measurement)"
            ))

        # Description issues
        if on_page.meta_desc_length > 165 or on_page.meta_desc_length < 110:
            actions.append(PrioritizedAction(
                level="HIGH",
                title="Rewrite Meta Description with Active Call-to-Action",
                finding=f"Current description is {on_page.meta_desc_length} characters.",
                rationale="Descriptions over 160 chars are clipped. Overly short descriptions fail to compel searcher clicks.",
                engine_confidence="HIGH (Deterministic measurement)"
            ))

        # H1 tags
        if on_page.h1_count > 1:
            actions.append(PrioritizedAction(
                level="HIGH",
                title="Consolidate Multiple H1 Headings into Single Logical H1",
                finding=f"Found {on_page.h1_count} H1 tags on page.",
                rationale="Multiple H1 tags dilute topical focus. Best practice is a single clear H1 reflecting page intent.",
                engine_confidence="HIGH"
            ))
        elif on_page.h1_count == 0:
            actions.append(PrioritizedAction(
                level="CRITICAL",
                title="Add Missing H1 Heading",
                finding="Zero H1 tags detected.",
                rationale="Search engines depend on H1 for primary topical categorization.",
                engine_confidence="HIGH"
            ))

        # Schema Markup
        if not schema.detected_types:
            actions.append(PrioritizedAction(
                level="CRITICAL",
                title="Deploy JSON-LD Structured Data",
                finding="Zero Schema.org types detected on page.",
                rationale="Structured data is required for rich snippets and assists generative AI models in entity disambiguation.",
                engine_confidence="HIGH (Verified by both static and browser engines)"
            ))

        # Trust Stack: Missing Security Headers
        tech_layer = trust.layers.get("technical")
        if tech_layer and tech_layer.signals_missing:
            actions.append(PrioritizedAction(
                level="HIGH",
                title="Harden Technical Trust & Security Headers",
                finding=", ".join(tech_layer.signals_missing),
                rationale="HSTS and Content-Security-Policy prevent security downgrades and satisfy AI agent reliability gates.",
                engine_confidence="HIGH (Header telemetry)"
            ))

        # Trust Stack: Identity & Organization
        ident_layer = trust.layers.get("identity")
        if ident_layer and not schema.has_organization:
            actions.append(PrioritizedAction(
                level="HIGH",
                title="Add Organization Schema & Entity Anchors",
                finding="No Organization / LocalBusiness entity defined in structured data.",
                rationale="Essential for establishing E-E-A-T and anchoring your entity in Google's Knowledge Graph.",
                engine_confidence="HIGH"
            ))

        # Performance / Latency
        if perf.ttfb_ms > 1200:
            actions.append(PrioritizedAction(
                level="HIGH",
                title="Reduce Server Latency (TTFB)",
                finding=f"Time to First Byte is {perf.ttfb_ms:.0f}ms (threshold is 800ms).",
                rationale="High TTFB delays page hydration, crawler budget efficiency, and hurts user interaction metrics.",
                engine_confidence="HIGH"
            ))

        # Lab Performance Findings (HIGH and MEDIUM only; INFO stays in telemetry/notes)
        for pf in getattr(perf, "findings", []) or []:
            if pf.severity in ("HIGH", "MEDIUM"):
                rationale_map = {
                    "LAB_LCP": "Slow Largest Contentful Paint delays primary content visibility in laboratory loads. Inspect the attributed LCP element, server TTFB, and render-blocking assets.",
                    "LAB_CLS": "Elevated Cumulative Layout Shift indicates unexpected visual movement during loading. Reserve explicit dimensions for images, embeds, and dynamic containers.",
                    "LAB_STYLESHEET": "Failed stylesheet requests can break page layout and block rendering.",
                    "LAB_CRITICAL_RESOURCE": "Consistent critical resource failures degrade rendering completeness and reliability.",
                    "LAB_EXCESSIVE_TRANSFER": "Large measured byte payloads increase load times, especially on constrained connections.",
                    "LAB_OVERSIZED_IMAGE": "Images substantially larger than their rendered dimensions waste transfer bytes and decode time.",
                }
                rationale = next(
                    (msg for prefix, msg in rationale_map.items() if pf.code.startswith(prefix)),
                    "Evidence-backed laboratory performance bottleneck detected during browser measurement.",
                )
                actions.append(PrioritizedAction(
                    level=pf.severity,
                    title=pf.title,
                    finding=pf.description,
                    rationale=rationale,
                    engine_confidence=f"MEDIUM ({pf.provenance} synthetic lab measurement)",
                ))

        # GEO llms.txt
        if not geo.llms_txt_found:
            actions.append(PrioritizedAction(
                level="GEO_WIN",
                title="Publish Standard /llms.txt AI Agent Manifest",
                finding="/llms.txt is missing from root domain.",
                rationale="Provides AI assistants (ChatGPT, Claude, Perplexity) with clean, curated markdown documentation.",
                engine_confidence="HIGH"
            ))

        # GEO Citability
        if geo.answer_first_ratio < 0.3:
            actions.append(PrioritizedAction(
                level="GEO_WIN",
                title="Implement Answer-First H2 Structure",
                finding=f"Only {int(geo.answer_first_ratio * 100)}% of H2 sections open with direct factual answers.",
                rationale="AutoGEO research proves AI models prioritize passages providing concrete numbers/facts in the first 150 characters.",
                engine_confidence="MEDIUM (Heuristic NLP)"
            ))

        # Security Engine deterministic findings (CRITICAL / HIGH only, no UNKNOWN/UNAVAILABLE)
        if security and security.overall_status not in (SecurityStatus.UNKNOWN, SecurityStatus.UNAVAILABLE):
            for f in security.findings:
                if f.severity == SecuritySeverity.CRITICAL and f.recommendation:
                    actions.append(PrioritizedAction(
                        level="CRITICAL",
                        title=f.title,
                        finding=f.description,
                        rationale=f.recommendation,
                        engine_confidence="HIGH (Security engine telemetry)"
                    ))
                elif f.severity == SecuritySeverity.HIGH and f.recommendation:
                    actions.append(PrioritizedAction(
                        level="HIGH",
                        title=f.title,
                        finding=f.description,
                        rationale=f.recommendation,
                        engine_confidence="HIGH (Security engine telemetry)"
                    ))

        # Accessibility Engine deterministic findings (CRITICAL only, no UNKNOWN/UNAVAILABLE)
        if accessibility and accessibility.wcag_aa_status not in (WcagStatus.UNKNOWN, WcagStatus.UNAVAILABLE):
            for v in accessibility.violations:
                if v.severity == AccessibilitySeverity.CRITICAL:
                    actions.append(PrioritizedAction(
                        level="CRITICAL",
                        title=f"Resolve Critical Accessibility Barrier: {v.rule_id}",
                        finding=v.failure_summary or v.description,
                        rationale="Critical WCAG barriers completely block assistive technology users from accessing content or controls.",
                        engine_confidence="HIGH (Deterministic AST/axe check)"
                    ))

        # Content Engine deterministic findings (Empty body on 200 OK or placeholder copy only)
        if content and on_page.status_code == 200:
            if content.thin_content.is_empty_or_whitespace:
                actions.append(PrioritizedAction(
                    level="HIGH",
                    title="Empty Editorial Body Content Detected",
                    finding="Page returned HTTP 200 but contains 0 extracted main content words.",
                    rationale="Search engines indexing an empty content container risk treating the page as a soft 404 or indexation anomaly.",
                    engine_confidence="HIGH (Content engine DOM extraction)"
                ))
            elif content.thin_content.placeholder_text_detected:
                actions.append(PrioritizedAction(
                    level="MEDIUM",
                    title="Placeholder Copy Detected in Body",
                    finding=f"Page body contains placeholder patterns: {', '.join(content.thin_content.placeholder_snippets)}.",
                    rationale="Template placeholder text should be replaced with genuine content prior to search engine indexing.",
                    engine_confidence="HIGH (Content engine pattern matching)"
                ))

        # Entity Engine deterministic findings (Contextual identity divergence suspected)
        if entity and entity.structured_vs_visible:
            for comp in entity.structured_vs_visible:
                if comp.alignment_status.value == "DIVERGENT_IDENTITY_SUSPECTED" and comp.attribute_name == "organization_name":
                    actions.append(PrioritizedAction(
                        level="MEDIUM",
                        title="Review Structured vs Visible Organization Alignment",
                        finding=f"Structured organization '{comp.structured_value}' differs from visible branding '{comp.visible_value}'.",
                        rationale="Significant brand name divergence between structured data and observable page branding may confuse entity disambiguation in search engines. Verify intentionality.",
                        engine_confidence="MEDIUM (Contextual identity comparison)"
                    ))
                    break

        # Internal Link Engine deterministic findings (evidence-gated opportunities)
        if internal_link:
            if internal_link.empty_anchor_count > 0:
                actions.append(PrioritizedAction(
                    level="MEDIUM",
                    title="Descriptive Anchor Text Opportunity",
                    finding=f"Observed {internal_link.empty_anchor_count} internal hyperlink(s) with empty anchor text and no image alt or ARIA label.",
                    rationale="Anchor text provides search crawlers and assistive technologies essential semantic context about target page content. Review whether descriptive text or labels can be added.",
                    engine_confidence="HIGH (Deterministic DOM inspection)"
                ))
            if internal_link.generic_anchor_count >= 5:
                sample_anchors = ", ".join([f"'{g.anchor_text}'" for g in internal_link.generic_anchors[:3]])
                actions.append(PrioritizedAction(
                    level="MEDIUM",
                    title="Generic Anchor Text Optimization Opportunity",
                    finding=f"Observed {internal_link.generic_anchor_count} internal link(s) using generic anchor patterns (e.g. {sample_anchors}).",
                    rationale="Generic anchor usage was observed across multiple internal links. Review whether important navigation links can incorporate more descriptive, topic-specific anchor text.",
                    engine_confidence="HIGH (Deterministic anchor pattern matching)"
                ))

        # Host Canonical & Staging Mirror deterministic findings (CRITICAL / HIGH / MEDIUM only)
        if host_canonical and host_canonical.findings:
            for hcf in host_canonical.findings:
                if hcf.severity in ("CRITICAL", "HIGH", "MEDIUM"):
                    actions.append(PrioritizedAction(
                        level=hcf.severity,
                        title=hcf.title,
                        finding=hcf.description,
                        rationale=f"Cross-host canonical/mirror integrity signal ({hcf.code}; basis: {hcf.comparison_basis}).",
                        engine_confidence="HIGH (Deterministic HTTP & HTML canonical inspection)"
                    ))

        # Site Meta Consistency findings (HIGH / MEDIUM only)
        if meta_consistency and meta_consistency.findings:
            for mf in meta_consistency.findings:
                if mf.severity in ("HIGH", "MEDIUM"):
                    actions.append(PrioritizedAction(
                        level=mf.severity,
                        title=mf.title,
                        finding=mf.description,
                        rationale=f"Observed metadata consistency finding ({mf.code}; confidence: {mf.confidence}).",
                        engine_confidence=f"{mf.confidence.upper()} (Deterministic HTML metadata & canonical/robots inspection)"
                    ))

        # Hreflang Validation findings (HIGH / MEDIUM only; missing hreflang on single-language sites is NEVER flagged)
        if hreflang and hreflang.findings:
            for hf in hreflang.findings[:10]:
                if hf.severity in ("HIGH", "MEDIUM"):
                    actions.append(PrioritizedAction(
                        level=hf.severity,
                        title=hf.title,
                        finding=hf.description,
                        rationale=hf.recommended_action or f"Hreflang validation finding ({hf.code.value}; confidence: {hf.confidence}).",
                        engine_confidence=f"{hf.confidence} (Deterministic HTML, HTTP Link header & XML sitemap inspection)"
                    ))

        # Crawl Efficiency findings (HIGH / MEDIUM only, advisory)
        if crawl_efficiency and crawl_efficiency.findings:
            for cf in crawl_efficiency.findings[:8]:
                if cf.severity in ("HIGH", "MEDIUM"):
                    actions.append(PrioritizedAction(
                        level=cf.severity,
                        title=cf.title,
                        finding=cf.description,
                        rationale=cf.recommended_action or f"Crawl efficiency finding ({cf.code}; confidence: {cf.confidence}).",
                        engine_confidence=f"{cf.confidence} (Deterministic crawl frontier, normalization & link graph analysis)"
                    ))

        # Asset Waste findings (HIGH / MEDIUM only, advisory)
        if asset_waste and asset_waste.findings:
            for af in asset_waste.findings[:8]:
                if af.severity in ("HIGH", "MEDIUM"):
                    actions.append(PrioritizedAction(
                        level=af.severity,
                        title=af.title,
                        finding=af.description,
                        rationale=af.recommended_action or f"Asset waste finding ({af.code}; confidence: {af.confidence}).",
                        engine_confidence=f"{af.confidence} (Browser/CDP & DOM resource observation)"
                    ))

        # Server Log Intelligence findings (HIGH / MEDIUM only, advisory; unverified identity stays INFO)
        actions.extend(self._build_server_log_actions(server_log))

        # Trust role-separation advisory (B2B consultancy vs accredited lab/cert body)
        if trust and getattr(trust, "b2b_trust_signals", None) and trust.b2b_trust_signals.role_conflation_risk:
            actions.append(PrioritizedAction(
                level="MEDIUM",
                title="Clarify Consultancy vs Testing Laboratory / Certification Body Role Separation",
                finding="Observed overlapping regulatory, certification, and testing-laboratory terms without an explicit role disclaimer on this page.",
                rationale="Explicitly distinguishing advisory/liaison services from accredited certification bodies or third-party labs improves E-E-A-T role clarity.",
                engine_confidence="MEDIUM (Recalibrated B2B role-separation heuristic)"
            ))

        return actions

    @staticmethod
    def _build_server_log_provenance_tag(
        server_log: ServerLogIntelligenceEvidence,
    ) -> EvidenceProvenanceTag:
        return EvidenceProvenanceTag(
            finding=(
                f"Server Log Intelligence ({server_log.status.value}): "
                f"{server_log.request_summary.total_accepted_requests} accepted request(s), "
                f"{server_log.request_summary.distinct_normalized_urls} distinct URL(s)"
            ),
            source_file=f"Operator-supplied access log(s): {', '.join(server_log.dataset_metadata.file_names) or 'none'}",
            engine="server_log_intelligence_analyzer",
            evidence_snippet=(
                f"Provenance: {server_log.dataset_metadata.provenance}; "
                f"Window: {server_log.dataset_metadata.observed_start_utc or 'N/A'}..{server_log.dataset_metadata.observed_end_utc or 'N/A'}"
            ),
            confidence="high" if server_log.status == ServerLogStatus.SUCCESS else "medium",
        )

    @staticmethod
    def _build_server_log_actions(
        server_log: Optional[ServerLogIntelligenceEvidence],
    ) -> List[PrioritizedAction]:
        actions: List[PrioritizedAction] = []
        if server_log and server_log.status != ServerLogStatus.NOT_CONFIGURED and server_log.findings:
            for sf in server_log.findings[:8]:
                if sf.severity in ("HIGH", "MEDIUM"):
                    actions.append(PrioritizedAction(
                        level=sf.severity,
                        title=sf.title,
                        finding=sf.description,
                        rationale=sf.recommended_action or f"Server log intelligence finding ({sf.code}; confidence: {sf.confidence}).",
                        engine_confidence=f"{sf.confidence} (OPERATOR_SUPPLIED_SERVER_LOG + RankIntel crawl/sitemap correlation)"
                    ))
        return actions

    def attach_server_log_intelligence(
        self,
        report: SynthesisReport,
        *,
        server_log_paths: Optional[List[str]] = None,
        server_log_format: str = "auto",
        server_log_field_mapping: Optional[ServerLogFieldMapping] = None,
        server_log_timezone: Optional[str] = None,
        server_log_start_date: Optional[str] = None,
        server_log_end_date: Optional[str] = None,
        server_log_compare_start_date: Optional[str] = None,
        server_log_compare_end_date: Optional[str] = None,
        server_log_trusted_cidrs: Optional[Dict[str, List[str]]] = None,
        server_log_trusted_proxy: Optional[TrustedProxyConfig] = None,
        server_log_thresholds: Optional[ServerLogThresholds] = None,
        site_crawl: Optional[SiteCrawlResult] = None,
        crawl_efficiency: Optional[CrawlEfficiencyEvidence] = None,
        on_page: Optional[OnPageEvidence] = None,
    ) -> ServerLogIntelligenceEvidence:
        """
        Single authoritative post-crawl M8 attachment method: parses operator-supplied logs once,
        correlates against site_crawl/crawl_efficiency, and refreshes report provenance & actions.
        """
        sl_ev = ServerLogIntelligenceAnalyzer.analyze_logs(
            log_paths=server_log_paths,
            target_url=report.url,
            log_format=server_log_format,
            field_mapping=server_log_field_mapping,
            configured_timezone=server_log_timezone,
            start_date=server_log_start_date,
            end_date=server_log_end_date,
            compare_start_date=server_log_compare_start_date,
            compare_end_date=server_log_compare_end_date,
            trusted_crawler_cidrs=server_log_trusted_cidrs,
            trusted_proxy_config=server_log_trusted_proxy,
            thresholds=server_log_thresholds,
            site_crawl=site_crawl or report.site_crawl,
            crawl_efficiency=crawl_efficiency or report.unified_crawl_efficiency,
            on_page=on_page or report.unified_on_page,
        )
        report.unified_server_log = sl_ev
        report.provenance = [
            p for p in report.provenance if p.engine != "server_log_intelligence_analyzer"
        ]
        if sl_ev.status != ServerLogStatus.NOT_CONFIGURED:
            report.provenance.append(self._build_server_log_provenance_tag(sl_ev))
        report.prioritized_actions = [
            a
            for a in report.prioritized_actions
            if "OPERATOR_SUPPLIED_SERVER_LOG" not in (a.engine_confidence or "")
        ]
        report.prioritized_actions.extend(self._build_server_log_actions(sl_ev))
        return sl_ev
