"""
RankIntel FastMCP Server — Exposes multi-engine SEO, GEO, and competitive intelligence tools.
Can be invoked by Claude, Cursor, Antigravity, or any standard MCP client.
"""
from __future__ import annotations
from typing import Dict, Any, List, Optional
try:
    from fastmcp import FastMCP
except ImportError:
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError:
        class FastMCP:  # type: ignore
            def __init__(self, name: str = "rankintel", *args, **kwargs):
                self.name = name

            def tool(self, func=None):
                if func is None:
                    return lambda f: f
                return func

            def run(self, *args, **kwargs):
                pass

from rankintel.evidence.collector import EvidenceCollector
from rankintel.intelligence.synthesizer import IntelligenceSynthesizer
from rankintel.intelligence.comparer import IntelligenceComparer

mcp = FastMCP("rankintel", instructions="RankIntel Multi-Engine Search Intelligence & GEO Server")

@mcp.tool
def rankintel_audit(
    url: str,
    deep_crawl: bool = False,
    max_pages: int = 25,
    external_ai: bool = False,
    external_providers: Optional[str] = None,
    gsc_property: Optional[str] = None,
    no_browser: bool = False,
    check_host_variants: bool = False,
    staging_mirrors: Optional[List[str]] = None,
    gsc_scope_only: bool = True,
    gsc_start_date: Optional[str] = None,
    gsc_end_date: Optional[str] = None,
    gsc_data_state: str = "final",
    gsc_search_type: str = "web",
    gsc_device: Optional[str] = None,
    gsc_country: Optional[str] = None,
    gsc_compare_start_date: Optional[str] = None,
    gsc_compare_end_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Run full multi-engine SEO, GEO citability, Trust Stack, and CWV performance audit on a URL.
    Optionally crawls internal site pages for site-wide issues.
    Optionally enables controlled external AI visibility observations via external_ai=True.
    Optionally validates cross-host canonical variants, explicit staging mirrors, and offline GSC property scope.
    Server-log ingestion remains intentionally CLI-only (--server-log) to prevent MCP arbitrary filesystem exposure.
    """
    if not url.startswith("http"):
        url = "https://" + url

    providers_list = [p.strip() for p in external_providers.split(",")] if external_providers else None

    collector = EvidenceCollector(
        enable_external_visibility=external_ai,
        external_providers=providers_list,
        no_browser=no_browser,
        check_host_variants=check_host_variants,
        staging_mirrors=staging_mirrors,
        gsc_property=gsc_property,
    )
    results = collector.collect(
        url,
        enable_external_visibility=external_ai,
        external_providers=providers_list,
    )

    synthesizer = IntelligenceSynthesizer()
    synth_kwargs: Dict[str, Any] = {}
    if gsc_property:
        if gsc_scope_only:
            synth_kwargs["gsc_scope_property"] = gsc_property
        else:
            synth_kwargs["gsc_property"] = gsc_property
            synth_kwargs["gsc_start_date"] = gsc_start_date
            synth_kwargs["gsc_end_date"] = gsc_end_date
            synth_kwargs["gsc_data_state"] = gsc_data_state
            synth_kwargs["gsc_search_type"] = gsc_search_type
            synth_kwargs["gsc_device"] = gsc_device
            synth_kwargs["gsc_country"] = gsc_country
            synth_kwargs["gsc_compare_start_date"] = gsc_compare_start_date
            synth_kwargs["gsc_compare_end_date"] = gsc_compare_end_date
    report = synthesizer.synthesize(url, results, **synth_kwargs)

    if deep_crawl:
        report.site_crawl = collector.seo_engine.crawl_site(url, max_pages=max_pages)
        if report.site_crawl and getattr(report.site_crawl, "meta_consistency_intelligence", None):
            report.unified_meta_consistency = report.site_crawl.meta_consistency_intelligence
        if report.site_crawl:
            if not getattr(report.site_crawl, "hreflang_intelligence", None):
                from rankintel.analyzers.hreflang_analyzer import HreflangValidationAnalyzer
                HreflangValidationAnalyzer.analyze_site(report.site_crawl)
            if getattr(report.site_crawl, "hreflang_intelligence", None):
                report.unified_hreflang = report.site_crawl.hreflang_intelligence
            if not getattr(report.site_crawl, "crawl_efficiency_intelligence", None):
                from rankintel.analyzers.crawl_efficiency_analyzer import CrawlEfficiencyAnalyzer
                report.site_crawl.crawl_efficiency_intelligence = CrawlEfficiencyAnalyzer.analyze_site(report.site_crawl)
            report.unified_crawl_efficiency = report.site_crawl.crawl_efficiency_intelligence
            from rankintel.analyzers.asset_waste_analyzer import AssetWasteAnalyzer
            report.site_crawl.asset_waste_intelligence = AssetWasteAnalyzer.analyze_site(
                report.site_crawl,
                root_performance=report.unified_performance,
            )
            report.unified_asset_waste = report.site_crawl.asset_waste_intelligence
        if report.site_crawl and getattr(report, "gsc_cannibalization_intelligence", None):
            from rankintel.analyzers.gsc_cannibalization_analyzer import GscQueryCannibalizationAnalyzer
            GscQueryCannibalizationAnalyzer.enrich_report_with_site_crawl(report, report.site_crawl)

    return {
        "url": report.url,
        "domain": report.domain,
        "timestamp": report.timestamp,
        "overall_health_score": report.overall_health_score,
        "technical_health_score": report.technical_health_score,
        "geo_readiness_score": report.geo_readiness_score,
        "trust_score": report.trust_score,
        "trust_grade": report.unified_trust.grade,
        "performance_score": report.performance_score,
        "score_availability_states": dict(getattr(report, "score_availability_states", {})),
        "performance_source": report.unified_performance.source,
        "performance_provenance": report.unified_performance.provenance,
        "psi_status": report.unified_performance.psi_status,
        "ttfb_ms": report.unified_performance.ttfb_ms,
        "fcp_ms": report.unified_performance.fcp_ms,
        "lcp_ms": report.unified_performance.lcp_ms,
        "cls": report.unified_performance.cls,
        "inp_ms": report.unified_performance.inp_ms,
        "tbt_ms": report.unified_performance.tbt_ms,
        "inp_status": report.unified_performance.inp_status,
        "playwright_lab_mobile": report.unified_performance.playwright_lab_mobile.model_dump() if report.unified_performance.playwright_lab_mobile else None,
        "playwright_lab_desktop": report.unified_performance.playwright_lab_desktop.model_dump() if report.unified_performance.playwright_lab_desktop else None,
        "performance_findings": [f.model_dump() for f in getattr(report.unified_performance, "findings", [])],
        "llms_txt_present": report.unified_geo.llms_txt_found,
        "engines_executed": report.engines_executed,
        "conflicts_detected": [c.model_dump() for c in report.conflicts_detected],
        "top_prioritized_actions": [a.model_dump() for a in report.prioritized_actions[:5]],
        "provenance_chain": [p.model_dump() for p in report.provenance],
        "production_fixes": report.fixes,
        "site_crawl_summary": report.site_crawl.model_dump() if report.site_crawl else None,
        "security_status": report.unified_security.overall_status.value if report.unified_security else "UNKNOWN",
        "security_findings_count": report.unified_security.total_findings if report.unified_security else 0,
        "accessibility_status": report.unified_accessibility.wcag_aa_status.value if report.unified_accessibility else "UNKNOWN",
        "accessibility_violations_count": report.unified_accessibility.total_violations if report.unified_accessibility else 0,
        "image_seo_total_images": report.unified_image_seo.total_images if report.unified_image_seo else 0,
        "image_seo_missing_alt": report.unified_image_seo.missing_alt_count if report.unified_image_seo else 0,
        "content_main_word_count": report.unified_content.main_content_word_count if report.unified_content else 0,
        "entities_detected_count": report.unified_entity.total_entities_detected if report.unified_entity else 0,
        "internal_links_total": report.unified_internal_link.internal_links_count if report.unified_internal_link else 0,
        "internal_links_unique": report.unified_internal_link.unique_internal_outlinks_count if report.unified_internal_link else 0,
        "internal_links_empty_anchors": report.unified_internal_link.empty_anchor_count if report.unified_internal_link else 0,
        "internal_links_generic_anchors": report.unified_internal_link.generic_anchor_count if report.unified_internal_link else 0,
        "search_signals_total": report.unified_search_signal.total_signals_detected if report.unified_search_signal else 0,
        "search_signal_top_terms": [s.term for s in report.unified_search_signal.signals[:5]] if (report.unified_search_signal and report.unified_search_signal.signals) else [],
        "site_recurring_concepts_count": report.site_crawl.search_signal_intelligence.recurring_concepts_count if (report.site_crawl and report.site_crawl.search_signal_intelligence) else 0,
        "topics_derived_count": report.unified_topic.total_topics_derived if report.unified_topic else 0,
        "top_topics": [t.topic_name for t in report.unified_topic.topics[:5]] if (report.unified_topic and report.unified_topic.topics) else [],
        "site_recurring_topics_count": report.site_crawl.topic_intelligence.recurring_topics_count if (report.site_crawl and report.site_crawl.topic_intelligence) else 0,
        "query_page_concepts_mapped_count": report.unified_query_page.total_concepts_mapped if report.unified_query_page else 0,
        "query_page_direct_concepts_count": report.unified_query_page.direct_concepts_count if report.unified_query_page else 0,
        "site_multi_page_overlaps_count": report.site_crawl.query_page_intelligence.multi_page_overlap_count if (report.site_crawl and report.site_crawl.query_page_intelligence) else 0,
        "search_intent_primary": report.unified_search_intent.primary_observed_intent_signal.value if report.unified_search_intent else "unspecified",
        "search_intent_signals_count": len(report.unified_search_intent.evidence_items) if report.unified_search_intent else 0,
        "site_topics_covered_count": report.site_crawl.topic_coverage_intelligence.total_topics_covered if (report.site_crawl and report.site_crawl.topic_coverage_intelligence) else 0,
        "potential_cannibalization_signals_count": len(report.site_crawl.cannibalization_intelligence.potential_cannibalization_signals) if (report.site_crawl and report.site_crawl.cannibalization_intelligence) else (len(report.unified_cannibalization.potential_signals) if report.unified_cannibalization else 0),
        "observable_topic_gaps_count": len(report.site_crawl.cannibalization_intelligence.observable_topic_gaps) if (report.site_crawl and report.site_crawl.cannibalization_intelligence) else (len(report.unified_cannibalization.observable_gaps) if report.unified_cannibalization else 0),
        "retrieval_search_indexers_allowed": report.unified_retrieval_readiness.search_index_allowed_count if report.unified_retrieval_readiness else 0,
        "retrieval_training_scrapers_allowed": report.unified_retrieval_readiness.ai_training_allowed_count if report.unified_retrieval_readiness else 0,
        "retrieval_user_fetchers_allowed": report.unified_retrieval_readiness.user_fetch_allowed_count if report.unified_retrieval_readiness else 0,
        "retrieval_waf_blocked": report.unified_retrieval_readiness.waf_challenge.is_blocked if report.unified_retrieval_readiness else False,
        "retrieval_snippet_status": report.unified_retrieval_readiness.snippet_controls.status.value if report.unified_retrieval_readiness else "ALLOWED",
        "answerability_units_detected": report.unified_answerability.total_units_detected if report.unified_answerability else 0,
        "answerability_units_by_type": report.unified_answerability.units_by_type if report.unified_answerability else {},
        "answerability_explained_topics_count": report.unified_answerability.explained_topics_count if report.unified_answerability else 0,
        "answerability_clarity_qa_status": report.unified_answerability.clarity_assessment.question_answer_patterns.value if report.unified_answerability else "UNAVAILABLE",
        "answerability_clarity_definitions_status": report.unified_answerability.clarity_assessment.definition_patterns.value if report.unified_answerability else "UNAVAILABLE",
        "claim_grounding_total_claims": report.unified_claim_grounding.total_claims_detected if report.unified_claim_grounding else 0,
        "claim_grounding_supported_count": report.unified_claim_grounding.supported_claims_count if report.unified_claim_grounding else 0,
        "claim_grounding_partially_supported_count": report.unified_claim_grounding.partially_supported_count if report.unified_claim_grounding else 0,
        "claim_grounding_uncorroborated_count": report.unified_claim_grounding.uncorroborated_count if report.unified_claim_grounding else 0,
        "claim_grounding_contradicted_count": report.unified_claim_grounding.contradicted_count if report.unified_claim_grounding else 0,
        "claim_grounding_agreements_count": report.unified_claim_grounding.agreement_count if report.unified_claim_grounding else 0,
        "claim_grounding_disagreements_count": report.unified_claim_grounding.disagreement_count if report.unified_claim_grounding else 0,
        "claim_grounding_entity_candidates_count": len(report.unified_claim_grounding.entity_grounding) if report.unified_claim_grounding else 0,
        "schema_validation_status": report.unified_schema_validation.status.value if report.unified_schema_validation else "UNAVAILABLE",
        "schema_graph_nodes_count": report.unified_schema_validation.total_nodes if report.unified_schema_validation else 0,
        "schema_graph_references_count": report.unified_schema_validation.total_references if report.unified_schema_validation else 0,
        "schema_resolved_references_count": len(report.unified_schema_validation.resolved_references) if report.unified_schema_validation else 0,
        "schema_dangling_id_refs_count": len(report.unified_schema_validation.dangling_id_refs) if report.unified_schema_validation else 0,
        "schema_unverified_external_refs_count": len(report.unified_schema_validation.unverified_external_refs) if report.unified_schema_validation else 0,
        "schema_id_conflicts_count": len(report.unified_schema_validation.id_definition_conflicts) if report.unified_schema_validation else 0,
        "schema_missing_required_count": len(report.unified_schema_validation.missing_required_properties) if report.unified_schema_validation else 0,
        "schema_faq_dom_mismatches_count": len(report.unified_schema_validation.faq_schema_dom_mismatches) if report.unified_schema_validation else 0,
        "site_schema_graph_nodes_count": report.site_crawl.schema_validation_intelligence.total_nodes if (report.site_crawl and report.site_crawl.schema_validation_intelligence) else 0,
        "site_schema_dangling_id_refs_count": len(report.site_crawl.schema_validation_intelligence.dangling_id_refs) if (report.site_crawl and report.site_crawl.schema_validation_intelligence) else 0,
        "multimodal_total_assets": report.unified_multimodal_agent.multimodal.total_visual_assets if report.unified_multimodal_agent else 0,
        "multimodal_informational_count": report.unified_multimodal_agent.multimodal.informational_assets_count if report.unified_multimodal_agent else 0,
        "multimodal_alt_represented_count": report.unified_multimodal_agent.multimodal.alt_represented_count if report.unified_multimodal_agent else 0,
        "multimodal_caption_represented_count": report.unified_multimodal_agent.multimodal.caption_represented_count if report.unified_multimodal_agent else 0,
        "multimodal_visual_only_gaps": report.unified_multimodal_agent.multimodal.visual_only_observed_count if report.unified_multimodal_agent else 0,
        "agent_total_forms": report.unified_multimodal_agent.agent_readiness.total_forms_detected if report.unified_multimodal_agent else 0,
        "agent_labeled_forms_count": report.unified_multimodal_agent.agent_readiness.labeled_forms_count if report.unified_multimodal_agent else 0,
        "agent_action_buttons_count": report.unified_multimodal_agent.agent_readiness.action_buttons_detected if report.unified_multimodal_agent else 0,
        "agent_schema_actions_count": report.unified_multimodal_agent.agent_readiness.schema_actions_detected if report.unified_multimodal_agent else 0,
        "agent_webmcp_declarations_count": report.unified_multimodal_agent.agent_readiness.webmcp_declarations_detected if report.unified_multimodal_agent else 0,
        "access_paths_total_count": len(report.unified_multimodal_agent.access_paths) if report.unified_multimodal_agent else 0,
        "access_paths_structured_sample": [p.model_dump() for p in report.unified_multimodal_agent.access_paths[:5]] if report.unified_multimodal_agent else [],
        "agent_interaction_surfaces_sample": [s.model_dump() for s in report.unified_multimodal_agent.agent_readiness.surfaces[:5]] if report.unified_multimodal_agent else [],
        "external_visibility_status": report.unified_external_visibility.status.value if report.unified_external_visibility else "DISABLED",
        "external_observations_completed": report.unified_external_visibility.successful_observations_count if report.unified_external_visibility else 0,
        "external_target_domain_cited_count": report.unified_external_visibility.target_domain_cited_count if report.unified_external_visibility else 0,
        "external_target_domain_mentioned_count": report.unified_external_visibility.target_domain_mention_count if report.unified_external_visibility else 0,
        "external_observations_sample": [o.model_dump() for o in report.unified_external_visibility.observations[:3]] if report.unified_external_visibility else [],
        "remediation_records": [r.model_dump() for r in getattr(report, "remediation_records", [])],
        "search_console_intelligence": report.search_console_intelligence.model_dump() if getattr(report, "search_console_intelligence", None) else None,
        "host_canonical_matrix": report.unified_host_canonical.model_dump() if getattr(report, "unified_host_canonical", None) else None,
        "host_canonical_status": report.unified_host_canonical.status.value if getattr(report, "unified_host_canonical", None) else None,
        "host_canonical_gsc_mismatch": report.unified_host_canonical.gsc_host_mismatch if getattr(report, "unified_host_canonical", None) else False,
        "host_canonical_indexable_mirrors": report.unified_host_canonical.indexable_mirror_hosts if getattr(report, "unified_host_canonical", None) else [],
        "trust_ruleset_version": report.unified_trust.ruleset_version if report.unified_trust else None,
        "trust_b2b_signals": report.unified_trust.b2b_trust_signals.model_dump() if (report.unified_trust and report.unified_trust.b2b_trust_signals) else None,
        "trust_government_domain_observations": [g.model_dump() for g in report.unified_trust.government_domain_observations] if report.unified_trust else [],
        "trust_social_identity_observations": [s.model_dump() for s in report.unified_trust.social_identity_observations] if report.unified_trust else [],
        "trust_accreditation_claims": [a.model_dump() for a in report.unified_trust.accreditation_claim_observations] if report.unified_trust else [],
        "meta_consistency_summary": {
            "scope": report.unified_meta_consistency.scope,
            "status": report.unified_meta_consistency.status,
            "indexable_pages": report.unified_meta_consistency.indexable_pages_count,
            "missing_titles": len(report.unified_meta_consistency.missing_title_urls),
            "missing_descriptions": len(report.unified_meta_consistency.missing_description_urls),
            "exact_duplicate_title_clusters": len(report.unified_meta_consistency.exact_duplicate_title_clusters),
            "exact_duplicate_description_clusters": len(report.unified_meta_consistency.exact_duplicate_description_clusters),
            "findings_count": len(report.unified_meta_consistency.findings),
        } if getattr(report, "unified_meta_consistency", None) else None,
        "meta_consistency_intelligence": report.unified_meta_consistency.model_dump() if getattr(report, "unified_meta_consistency", None) else None,
        "gsc_cannibalization_summary": {
            "status": report.gsc_cannibalization_intelligence.status.value,
            "property_url": report.gsc_cannibalization_intelligence.property_url,
            "total_queries_evaluated": report.gsc_cannibalization_intelligence.total_queries_evaluated,
            "multi_page_queries_count": report.gsc_cannibalization_intelligence.multi_page_queries_count,
            "classification_counts": report.gsc_cannibalization_intelligence.classification_counts,
            "is_partial_evidence": report.gsc_cannibalization_intelligence.is_partial_evidence,
            "operator_action_required": report.gsc_cannibalization_intelligence.operator_action_required,
        } if getattr(report, "gsc_cannibalization_intelligence", None) else None,
        "gsc_cannibalization_intelligence": report.gsc_cannibalization_intelligence.model_dump() if getattr(report, "gsc_cannibalization_intelligence", None) else None,
        "hreflang_summary": {
            "status": report.unified_hreflang.status.value,
            "scope": report.unified_hreflang.scope,
            "classification": report.unified_hreflang.classification.value,
            "pages_inspected": report.unified_hreflang.pages_inspected,
            "pages_with_hreflang": report.unified_hreflang.pages_with_hreflang,
            "total_annotations_found": report.unified_hreflang.total_annotations_found,
            "methods_observed": [m.value for m in report.unified_hreflang.methods_observed],
            "locales_observed": report.unified_hreflang.locales_observed,
            "has_x_default": report.unified_hreflang.has_x_default,
            "valid_mutual_pairs_count": report.unified_hreflang.valid_mutual_pairs_count,
            "missing_return_links_count": report.unified_hreflang.missing_return_links_count,
            "unverified_targets_count": report.unified_hreflang.unverified_targets_count,
            "findings_count": len(report.unified_hreflang.findings),
        } if getattr(report, "unified_hreflang", None) else None,
        "hreflang_validation": report.unified_hreflang.model_dump() if getattr(report, "unified_hreflang", None) else None,
        "crawl_efficiency_summary": {
            "status": report.unified_crawl_efficiency.status.value,
            "scope": report.unified_crawl_efficiency.scope,
            "completeness_status": report.unified_crawl_efficiency.completeness_status,
            "pages_discovered": report.unified_crawl_efficiency.pages_discovered,
            "pages_crawled": report.unified_crawl_efficiency.pages_crawled,
            "duplicate_discovery_ratio": report.unified_crawl_efficiency.url_normalization.duplicate_discovery_ratio,
            "max_observed_depth": report.unified_crawl_efficiency.depth_distribution.max_observed_depth,
            "confirmed_orphans": len(report.unified_crawl_efficiency.orphan_evidence.confirmed_orphan_urls),
            "potential_orphans_incomplete": len(report.unified_crawl_efficiency.orphan_evidence.potential_orphan_incomplete_crawl_urls),
            "findings_count": len(report.unified_crawl_efficiency.findings),
        } if getattr(report, "unified_crawl_efficiency", None) else None,
        "crawl_efficiency_intelligence": report.unified_crawl_efficiency.model_dump() if getattr(report, "unified_crawl_efficiency", None) else None,
        "asset_waste_summary": {
            "status": report.unified_asset_waste.status.value,
            "scope": report.unified_asset_waste.scope,
            "measurement_source": report.unified_asset_waste.measurement_source,
            "unique_resources_count": report.unified_asset_waste.unique_resources_count,
            "total_requests_observed": report.unified_asset_waste.total_requests_observed,
            "total_transfer_bytes": report.unified_asset_waste.total_transfer_bytes,
            "total_encoded_body_bytes": report.unified_asset_waste.total_encoded_body_bytes,
            "total_decoded_body_bytes": report.unified_asset_waste.total_decoded_body_bytes,
            "failed_resources_count": report.unified_asset_waste.failed_resources_count,
            "unused_resource_coverage_status": report.unified_asset_waste.unused_resource_coverage_status,
            "findings_count": len(report.unified_asset_waste.findings),
        } if getattr(report, "unified_asset_waste", None) else None,
        "asset_waste_intelligence": report.unified_asset_waste.model_dump() if getattr(report, "unified_asset_waste", None) else None,
        "server_log_summary": {
            "status": report.unified_server_log.status.value,
            "execution_scope": "cli_only",
            "note": (
                "Server-log ingestion is CLI-only (--server-log) to prevent MCP arbitrary filesystem exposure."
                if report.unified_server_log.status.value == "NOT_CONFIGURED"
                else None
            ),
            "provenance": report.unified_server_log.dataset_metadata.provenance,
            "file_count": report.unified_server_log.dataset_metadata.file_count,
            "total_accepted_requests": report.unified_server_log.request_summary.total_accepted_requests,
            "distinct_normalized_urls": report.unified_server_log.request_summary.distinct_normalized_urls,
            "verification_states": report.unified_server_log.request_summary.requests_by_verification_state,
            "findings_count": len(report.unified_server_log.findings),
        } if getattr(report, "unified_server_log", None) else None,
        "server_log_intelligence": report.unified_server_log.model_dump() if getattr(report, "unified_server_log", None) else None,
    }

@mcp.tool
def rankintel_compare(url_a: str, url_b: str) -> Dict[str, Any]:
    """
    Run competitive gap analysis benchmarking two websites head-to-head.
    Identifies competitive advantage, category score deltas, and strategic remediation steps.
    """
    comparer = IntelligenceComparer()
    comparison = comparer.compare(url_a, url_b)

    return {
        "target_a_url": comparison.target_a_url,
        "target_b_url": comparison.target_b_url,
        "winner_url": comparison.winner_url,
        "score_gap": comparison.score_gap,
        "target_a_score": comparison.target_a_report.overall_health_score,
        "target_b_score": comparison.target_b_report.overall_health_score,
        "category_deltas": [d.model_dump() for d in comparison.category_deltas],
        "action_plan": [a.model_dump() for a in comparison.action_plan]
    }

@mcp.tool
def rankintel_generate_fixes(url: str) -> Dict[str, str]:
    """
    Generate drop-in production code fixes for a URL:
    optimized Title/Meta Description, JSON-LD @graph structured data, /llms.txt, and hardened robots.txt.
    """
    if not url.startswith("http"):
        url = "https://" + url

    collector = EvidenceCollector()
    results = collector.collect(url)
    synthesizer = IntelligenceSynthesizer()
    report = synthesizer.synthesize(url, results)

    return report.fixes

def run_server():
    """Run MCP server via stdio transport."""
    mcp.run()

if __name__ == "__main__":
    run_server()
