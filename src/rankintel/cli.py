"""
RankIntel CLI — Autonomous Search & Intelligence Triangulation Engine.
"""
from __future__ import annotations
import sys
import click
from urllib.parse import urlparse

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from rich.console import Console
from rich.table import Table
from rich.panel import Panel

from rankintel.evidence.collector import EvidenceCollector
from rankintel.intelligence.synthesizer import IntelligenceSynthesizer
from rankintel.intelligence.comparer import IntelligenceComparer
from rankintel.reporters.markdown import MarkdownReporter
from rankintel.reporters.gap_reporter import GapReporter
from rankintel.reporters.json_reporter import JsonReporter
from rankintel.models.schema import CIPolicyConfig
from rankintel.intelligence.ci_evaluator import CIEvaluator

console = Console(highlight=False)

@click.group()
def main():
    """RankIntel — Multi-Engine SEO, GEO & AI Search Triangulation Platform."""
    pass

@main.command()
@click.argument("url")
@click.option("--output-dir", default="audits", help="Directory to save audit report")
@click.option("--format", "output_format", default="markdown", type=click.Choice(["markdown", "json"], case_sensitive=False), help="Output format: 'markdown' (default) or 'json'")
@click.option("--deep-crawl", is_flag=True, default=False, help="Crawl internal pages for site-wide hygiene issues")
@click.option("--max-pages", default=25, help="Maximum pages to crawl in deep mode")
@click.option("--external-ai", is_flag=True, default=False, help="Enable controlled external AI visibility observations (Phase 10.5 opt-in)")
@click.option("--external-providers", default=None, help="Comma-separated external visibility providers (e.g. 'gemini', 'mock')")
@click.option("--ci", is_flag=True, default=False, help="Enable CI policy evaluation mode")
@click.option("--ci-fail-on", default=None, help="Comma-separated remediation classifications to fail on (e.g. HUMAN_REVIEW)")
@click.option("--ci-max-remediations", type=int, default=None, help="Maximum number of remediations allowed before failing")
@click.option("--external-intelligence", is_flag=True, default=False, help="Enable Phase 12.3 controlled OpenSEO external intelligence enrichment")
@click.option("--search-console", is_flag=True, default=False, help="Explicit opt-in to fetch first-party intelligence from Google Search Console")
@click.option("--gsc-property", default=None, help="Google Search Console property URL (e.g. https://sunrisecertifications.com/)")
@click.option("--gsc-start-date", default=None, help="GSC start date (YYYY-MM-DD)")
@click.option("--gsc-end-date", default=None, help="GSC end date (YYYY-MM-DD)")
@click.option("--gsc-data-state", default="final", help="GSC data state ('final' or 'all')")
@click.option("--gsc-dimensions", default="query,page", help="Comma-separated GSC dimensions")
@click.option("--gsc-search-type", default="web", help="GSC search type (default: 'web')")
@click.option("--gsc-device", default=None, help="Optional GSC device filter (e.g. DESKTOP, MOBILE, TABLET)")
@click.option("--gsc-country", default=None, help="Optional GSC country filter (ISO-3166-1 alpha-3, e.g. ind, usa)")
@click.option("--gsc-compare-start-date", default=None, help="Optional baseline GSC start date (YYYY-MM-DD) for temporal comparison")
@click.option("--gsc-compare-end-date", default=None, help="Optional baseline GSC end date (YYYY-MM-DD) for temporal comparison")
@click.option("--no-browser", is_flag=True, default=False, help="Disable headless browser rendering and Playwright lab fallback")
@click.option("--check-host-variants", is_flag=True, default=False, help="Inspect http/https x apex/www host canonical convergence and redirect chains")
@click.option("--staging-mirror", multiple=True, help="Explicit staging mirror URL(s) to compare against production canonical")
@click.option("--server-log", multiple=True, help="Explicit local web-server/CDN access-log file path(s)")
@click.option("--log-format", default="auto", type=click.Choice(["auto", "combined", "jsonl", "custom_nginx"], case_sensitive=False), help="Access log format: auto, combined, jsonl, or custom_nginx")
@click.option("--log-timezone", default=None, help="IANA timezone name for log timestamps lacking offsets (e.g. UTC, Asia/Kolkata)")
@click.option("--log-start-date", default=None, help="Filter log records >= YYYY-MM-DD (UTC)")
@click.option("--log-end-date", default=None, help="Filter log records <= YYYY-MM-DD (UTC)")
@click.option("--log-compare-start-date", default=None, help="Baseline comparison window start date (YYYY-MM-DD)")
@click.option("--log-compare-end-date", default=None, help="Baseline comparison window end date (YYYY-MM-DD)")
@click.option("--log-max-records", default=250000, type=int, help="Maximum accepted log records per audit")
@click.option("--log-mapping-json", default=None, help="Optional JSON string specifying ServerLogFieldMapping for JSONL/custom_nginx")
@click.option("--log-trusted-cidrs-json", default=None, help="Optional JSON mapping crawler family to trusted CIDR list")
def audit(url: str, output_dir: str, output_format: str, deep_crawl: bool, max_pages: int, external_ai: bool, external_providers: Optional[str] = None, ci: bool = False, ci_fail_on: Optional[str] = None, ci_max_remediations: Optional[int] = None, external_intelligence: bool = False, search_console: bool = False, gsc_property: Optional[str] = None, gsc_start_date: Optional[str] = None, gsc_end_date: Optional[str] = None, gsc_data_state: str = "final", gsc_dimensions: str = "query,page", gsc_search_type: str = "web", gsc_device: Optional[str] = None, gsc_country: Optional[str] = None, gsc_compare_start_date: Optional[str] = None, gsc_compare_end_date: Optional[str] = None, no_browser: bool = False, check_host_variants: bool = False, staging_mirror: tuple = (), server_log: tuple = (), log_format: str = "auto", log_timezone: Optional[str] = None, log_start_date: Optional[str] = None, log_end_date: Optional[str] = None, log_compare_start_date: Optional[str] = None, log_compare_end_date: Optional[str] = None, log_max_records: int = 250000, log_mapping_json: Optional[str] = None, log_trusted_cidrs_json: Optional[str] = None):
    """Run full multi-engine SEO, GEO, browser, and performance triangulation audit."""
    if not url.startswith("http://") and not url.startswith("https://"):
        url = "https://" + url

    if output_format == "markdown":
        console.print(Panel.fit(
            f"[bold cyan]RankIntel Intelligence Engine v3.0[/bold cyan]\n"
            f"[dim]Triangulating:[/dim] [yellow]advertools (SEO)[/yellow] + [green]crawl4ai (Browser)[/green] + [magenta]RankIntel (GEO/AEO)[/magenta] + [blue]CWV/CrUX[/blue] + [cyan]OpenSEO MCP[/cyan]\n"
            f"[bold white]Target:[/bold white] [underline]{url}[/underline]",
            border_style="cyan"
        ))

    # Phase 1: Collect Evidence
    providers_list = [p.strip() for p in external_providers.split(",")] if external_providers else None
    staging_list = [item.strip() for raw in staging_mirror for item in str(raw).split(",") if item.strip()]
    with console.status("[bold green]Executing multi-engine audit pass...[/bold green]", spinner="dots"):
        collector = EvidenceCollector(
            enable_external_visibility=external_ai,
            external_providers=providers_list,
            no_browser=no_browser,
            check_host_variants=check_host_variants,
            staging_mirrors=staging_list,
            gsc_property=gsc_property,
            enable_external_intelligence=external_intelligence,
        )
        engine_results = collector.collect(url)

    # Phase 2: Synthesize Intelligence
    with console.status("[bold cyan]Reconciling evidence, provenance, and detecting cross-engine conflicts...[/bold cyan]", spinner="dots"):
        synthesizer = IntelligenceSynthesizer()
        gsc_kwargs = {}
        if search_console and gsc_property:
            gsc_kwargs = {
                "gsc_property": gsc_property,
                "gsc_start_date": gsc_start_date,
                "gsc_end_date": gsc_end_date,
                "gsc_data_state": gsc_data_state,
                "gsc_dimensions": [d.strip() for d in gsc_dimensions.split(",")] if gsc_dimensions else None,
                "gsc_search_type": gsc_search_type,
                "gsc_device": gsc_device,
                "gsc_country": gsc_country,
                "gsc_compare_start_date": gsc_compare_start_date,
                "gsc_compare_end_date": gsc_compare_end_date,
            }
        elif gsc_property:
            gsc_kwargs = {"gsc_scope_property": gsc_property}
        server_log_list = [str(p).strip() for p in server_log if str(p).strip()]
        sl_kwargs = {}
        if server_log_list:
            import json as _json
            from rankintel.models.schema import ServerLogFieldMapping, ServerLogThresholds
            sl_mapping = ServerLogFieldMapping(**_json.loads(log_mapping_json)) if log_mapping_json else None
            sl_cidrs = _json.loads(log_trusted_cidrs_json) if log_trusted_cidrs_json else None
            sl_thresholds = ServerLogThresholds(max_records=max(1, int(log_max_records)))
            sl_kwargs = {
                "server_log_paths": server_log_list,
                "server_log_format": log_format,
                "server_log_field_mapping": sl_mapping,
                "server_log_timezone": log_timezone,
                "server_log_start_date": log_start_date,
                "server_log_end_date": log_end_date,
                "server_log_compare_start_date": log_compare_start_date,
                "server_log_compare_end_date": log_compare_end_date,
                "server_log_trusted_cidrs": sl_cidrs,
                "server_log_thresholds": sl_thresholds,
            }
        report = synthesizer.synthesize(url, engine_results, external_intelligence=external_intelligence, **gsc_kwargs, **sl_kwargs)

    # Optional: Deep Multi-Page Crawling
    if deep_crawl:
        with console.status(f"[bold blue]Deep crawling up to {max_pages} pages for site hygiene...[/bold blue]", spinner="dots"):
            site_crawl = collector.seo_engine.crawl_site(url, max_pages=max_pages)
            report.site_crawl = site_crawl
            if site_crawl and getattr(site_crawl, "meta_consistency_intelligence", None):
                report.unified_meta_consistency = site_crawl.meta_consistency_intelligence
            if site_crawl:
                if not getattr(site_crawl, "hreflang_intelligence", None):
                    from rankintel.analyzers.hreflang_analyzer import HreflangValidationAnalyzer
                    HreflangValidationAnalyzer.analyze_site(site_crawl)
                if getattr(site_crawl, "hreflang_intelligence", None):
                    report.unified_hreflang = site_crawl.hreflang_intelligence
                if not getattr(site_crawl, "crawl_efficiency_intelligence", None):
                    from rankintel.analyzers.crawl_efficiency_analyzer import CrawlEfficiencyAnalyzer
                    site_crawl.crawl_efficiency_intelligence = CrawlEfficiencyAnalyzer.analyze_site(site_crawl)
                report.unified_crawl_efficiency = site_crawl.crawl_efficiency_intelligence
                from rankintel.analyzers.asset_waste_analyzer import AssetWasteAnalyzer
                site_crawl.asset_waste_intelligence = AssetWasteAnalyzer.analyze_site(
                    site_crawl,
                    root_performance=report.unified_performance,
                )
                report.unified_asset_waste = site_crawl.asset_waste_intelligence
                if server_log_list:
                    from rankintel.analyzers.server_log_analyzer import ServerLogIntelligenceAnalyzer
                    report.unified_server_log = ServerLogIntelligenceAnalyzer.analyze_logs(
                        log_paths=server_log_list,
                        target_url=url,
                        log_format=log_format,
                        field_mapping=sl_kwargs.get("server_log_field_mapping"),
                        configured_timezone=log_timezone,
                        start_date=log_start_date,
                        end_date=log_end_date,
                        compare_start_date=log_compare_start_date,
                        compare_end_date=log_compare_end_date,
                        trusted_crawler_cidrs=sl_kwargs.get("server_log_trusted_cidrs"),
                        thresholds=sl_kwargs.get("server_log_thresholds"),
                        site_crawl=site_crawl,
                        crawl_efficiency=report.unified_crawl_efficiency,
                        on_page=report.unified_on_page,
                    )
            if site_crawl and getattr(report, "gsc_cannibalization_intelligence", None):
                from rankintel.analyzers.gsc_cannibalization_analyzer import GscQueryCannibalizationAnalyzer
                GscQueryCannibalizationAnalyzer.enrich_report_with_site_crawl(report, site_crawl)

    # Evaluate CI Policy if requested
    ci_mode = ci or ci_fail_on is not None or ci_max_remediations is not None
    if ci_mode:
        fail_list = [c.strip() for c in ci_fail_on.split(",")] if ci_fail_on else []
        ci_policy = CIPolicyConfig(
            enabled=True,
            fail_on_classifications=fail_list,
            max_remediations=ci_max_remediations
        )
        with console.status("[bold magenta]Evaluating CI policy...[/bold magenta]", spinner="dots"):
            ci_result = CIEvaluator.evaluate(report, ci_policy)
            report.ci_policy_result = ci_result

    # Phase 3: Persist Audit Report
    if output_format == "json":
        report_file = JsonReporter.save_audit(report, output_dir=output_dir)
        click.echo(JsonReporter.render_audit(report))
        sys.stderr.write(f"\nReport saved to: {report_file}\n")
        if ci_mode and not report.ci_policy_result.passed:
            sys.exit(1)
        return

    report_file = MarkdownReporter.save(report, output_dir=output_dir)

    if ci_mode:
        if report.ci_policy_result.passed:
            console.print("\n[bold green][SUCCESS] CI Policy Passed![/bold green]\n")
        else:
            console.print("\n[bold red][FAILURE] CI Policy Failed![/bold red]")
            for reason in report.ci_policy_result.failure_reasons:
                console.print(f"  ? [red]{reason}[/red]")
            console.print("")
    else:
        console.print("\n[bold green][SUCCESS] Multi-Engine Triangulation Completed Successfully![/bold green]\n")


    table = Table(title="Executive Audit Scorecard", show_header=True, header_style="bold magenta")
    table.add_column("Telemetry Category", style="cyan")
    table.add_column("Score / Status", justify="center")
    table.add_column("Engine Agreement", style="dim")

    table.add_row(
        "Overall Search Health",
        f"[bold green]{report.overall_health_score}/100[/bold green]" if report.overall_health_score >= 70 else f"[bold yellow]{report.overall_health_score}/100[/bold yellow]",
        f"Consensus across {len(report.engines_executed)} engines"
    )
    table.add_row(
        "Technical SEO Foundation",
        f"{report.technical_health_score}/100",
        "advertools + browser DOM"
    )
    table.add_row(
        "GEO / AI Citability Score",
        f"{report.geo_readiness_score}/100",
        "Princeton GEO metrics"
    )
    table.add_row(
        "Trust Stack (E-E-A-T) Grade",
        f"[bold cyan]{report.unified_trust.grade}[/bold cyan] ({report.trust_score}/100)",
        "5-layer trust aggregation"
    )
    table.add_row(
        "Server Latency (TTFB)",
        f"{report.unified_performance.ttfb_ms:.0f}ms",
        report.unified_performance.source
    )
    perf_ev = report.unified_performance
    if perf_ev.source == "playwright_lab":
        mob = perf_ev.playwright_lab_mobile
        desk = perf_ev.playwright_lab_desktop
        mob_str = f"Mob LCP {mob.lcp_ms:.0f}ms / CLS {mob.cls:.3f}" if (mob and mob.lcp_ms is not None and mob.cls is not None) else f"Mob {mob.status.value if mob else 'N/A'}"
        desk_str = f"Desk LCP {desk.lcp_ms:.0f}ms / CLS {desk.cls:.3f}" if (desk and desk.lcp_ms is not None and desk.cls is not None) else f"Desk {desk.status.value if desk else 'N/A'}"
        table.add_row(
            "Core Web Vitals (Playwright Lab)",
            f"{mob_str} | {desk_str}",
            f"playwright_lab ({perf_ev.inp_status})"
        )
    elif perf_ev.source in ("pagespeed_crux_field", "pagespeed_lighthouse_lab"):
        lcp_s = f"{perf_ev.lcp_ms:.0f}ms" if perf_ev.lcp_ms is not None else "N/A"
        cls_s = f"{perf_ev.cls:.3f}" if perf_ev.cls is not None else "N/A"
        extra_s = f"INP {perf_ev.inp_ms:.0f}ms" if perf_ev.inp_ms is not None else (f"TBT {perf_ev.tbt_ms:.0f}ms" if perf_ev.tbt_ms is not None else perf_ev.inp_status)
        table.add_row(
            f"Core Web Vitals ({perf_ev.source})",
            f"LCP {lcp_s} | CLS {cls_s} | {extra_s}",
            perf_ev.provenance or perf_ev.source
        )
    table.add_row(
        "AI Search Bot Status",
        f"{len([b for b in report.unified_robots.bot_access.values() if b.status == 'ALLOWED' and b.category == 'search'])} Search Bots Allowed",
        "RFC robots parser"
    )
    table.add_row(
        "Machine-Readable /llms.txt",
        "Present" if report.unified_geo.llms_txt_found else "Missing",
        "llmstxt.org v2 check"
    )
    if report.cloud_intelligence.available:
        traf = report.cloud_intelligence.keywords.estimated_monthly_traffic if report.cloud_intelligence.keywords else 0
        table.add_row(
            "Organic Search Traffic",
            f"{traf:,} visits/mo",
            "OpenSEO MCP"
        )
    if report.site_crawl:
        table.add_row(
            "Site-Wide Multi-Page Scope",
            f"{report.site_crawl.pages_crawled} pages audited ({report.site_crawl.pages_with_issues} issues)",
            "advertools multi-page spider"
        )
    if report.unified_security and (report.unified_security.overall_status.value not in ("UNKNOWN", "UNAVAILABLE") or report.unified_security.total_findings > 0):
        sec = report.unified_security
        sec_color = "green" if sec.overall_status.value == "PASS" else ("yellow" if sec.overall_status.value == "PARTIAL" else "red")
        table.add_row(
            "Transport & Web Security",
            f"[{sec_color}]{sec.overall_status.value}[/{sec_color}] ({sec.total_findings} findings)",
            "TLS + headers + mixed content"
        )
    if report.unified_image_seo and report.unified_image_seo.total_images > 0:
        img = report.unified_image_seo
        dim_declared = max(0, img.total_images - img.missing_dimensions_count)
        table.add_row(
            "Image SEO & Layout Stability",
            f"{img.total_images} images ({dim_declared} dims, {img.modern_format_count} modern)",
            f"{img.missing_dimensions_count} shift risks (unrendered; not measured CLS)"
        )
    if report.unified_accessibility and (report.unified_accessibility.total_violations > 0 or report.unified_accessibility.wcag_aa_status.value not in ("UNKNOWN", "UNAVAILABLE")):
        a11y = report.unified_accessibility
        a11y_color = "green" if a11y.wcag_aa_status.value == "PASS" else ("yellow" if a11y.wcag_aa_status.value == "PARTIAL" else "red")
        table.add_row(
            "Automated Accessibility",
            f"[{a11y_color}]{a11y.wcag_aa_status.value}[/{a11y_color}] ({a11y.total_violations} issues)",
            f"{a11y.engine_source} (automated WCAG 2.1/2.2 AA)"
        )
    if report.unified_search_signal and report.unified_search_signal.total_signals_detected > 0:
        sig = report.unified_search_signal
        table.add_row(
            "Search Signal Intelligence",
            f"{sig.total_signals_detected} evidenced terms ({len(sig.title_terms)} title, {len(sig.heading_terms)} headings)",
            "on-site structural triangulation (Layer A)"
        )
    if report.unified_topic and report.unified_topic.total_topics_derived > 0:
        top_intel = report.unified_topic
        top_names = [t.topic_name for t in top_intel.topics[:2]]
        sample_str = f" ({', '.join(top_names)})" if top_names else ""
        table.add_row(
            "Topic Intelligence",
            f"{top_intel.total_topics_derived} derived concepts{sample_str}",
            "deterministic concept grouping (Layer A)"
        )
    if report.unified_query_page and report.unified_query_page.total_concepts_mapped > 0:
        qp = report.unified_query_page
        table.add_row(
            "Query–Page Concept Mapping",
            f"{qp.total_concepts_mapped} concepts mapped ({qp.direct_concepts_count} direct, {qp.supported_concepts_count} supported)",
            "deterministic on-site triangulation (Layer A)"
        )
    elif report.site_crawl and report.site_crawl.query_page_intelligence and report.site_crawl.query_page_intelligence.total_concepts_mapped > 0:
        qpi = report.site_crawl.query_page_intelligence
        table.add_row(
            "Query–Page Concept Mapping",
            f"{qpi.total_concepts_mapped} site concepts ({qpi.multi_page_overlap_count} overlaps)",
            "deterministic on-site triangulation (Layer A)"
        )
    if report.unified_search_intent and report.unified_search_intent.evidence_items:
        s_int = report.unified_search_intent
        pri_name = (
            s_int.primary_observed_intent_signal.value
            if hasattr(s_int.primary_observed_intent_signal, "value")
            else str(s_int.primary_observed_intent_signal)
        )
        table.add_row(
            "Search Intent Signals",
            f"Primary: {pri_name.upper()} ({len(s_int.evidence_items)} evidence items)",
            "on-site structural heuristics (Layer A)"
        )
    elif report.site_crawl and report.site_crawl.topic_coverage_intelligence and report.site_crawl.topic_coverage_intelligence.total_topics_covered > 0:
        cov = report.site_crawl.topic_coverage_intelligence
        table.add_row(
            "Search Intent & Coverage",
            f"{cov.total_topics_covered} topics covered ({len(cov.multi_intent_topics)} multi-intent)",
            "deterministic on-site aggregation (Layer A)"
        )

    crawl_cann = report.site_crawl.cannibalization_intelligence if (report.site_crawl and report.site_crawl.cannibalization_intelligence) else None
    cann_ev = getattr(report, "unified_cannibalization", None)
    signals_count = len(crawl_cann.potential_cannibalization_signals) if crawl_cann else (len(cann_ev.potential_signals) if cann_ev else 0)
    gaps_count = len(crawl_cann.observable_topic_gaps) if crawl_cann else (len(cann_ev.observable_gaps) if cann_ev else 0)

    if signals_count > 0 or gaps_count > 0:
        table.add_row(
            "Cannibalization & Search Gaps",
            f"{signals_count} potential signal(s), {gaps_count} gap(s)",
            "on-site multi-dimensional gate (Layer A)"
        )

    if getattr(report, "unified_retrieval_readiness", None):
        rr = report.unified_retrieval_readiness
        snip_str = "snippets allowed" if not rr.snippet_controls.has_nosnippet else "nosnippet active"
        table.add_row(
            "AI Retrieval Readiness",
            f"{rr.search_index_allowed_count} search indexers permitted ({snip_str})",
            "robots + headers + directives (Phase 10.1)"
        )
    elif report.site_crawl and getattr(report.site_crawl, "retrieval_readiness_intelligence", None):
        rri = report.site_crawl.retrieval_readiness_intelligence
        table.add_row(
            "Site AI Retrieval Scope",
            f"{rri.total_pages_evaluated} pages ({len(rri.pages_with_waf_challenge)} blocked, {len(rri.pages_with_nosnippet)} nosnippet)",
            "site-wide retrieval triangulation"
        )

    if getattr(report, "unified_answerability", None):
        ans = report.unified_answerability
        table.add_row(
            "AI Answerability & Extraction",
            f"{ans.total_units_detected} unit(s) ({ans.explained_topics_count} topic(s) explained)",
            "structured units + clarity + topic linkage (Phase 10.2)"
        )
    elif report.site_crawl and getattr(report.site_crawl, "answerability_intelligence", None):
        ai = report.site_crawl.answerability_intelligence
        table.add_row(
            "Site AI Answerability Scope",
            f"{ai.total_site_units_detected} units across {ai.total_pages_evaluated} pages ({len(ai.pages_with_faq)} FAQ pages)",
            "site-wide information answerability"
        )

    if getattr(report, "unified_claim_grounding", None):
        cg = report.unified_claim_grounding
        table.add_row(
            "Claim Grounding & Consistency",
            f"{cg.total_claims_detected} claim(s) ({cg.supported_claims_count} supported, {cg.agreement_count} agree, {cg.disagreement_count} conflict)",
            "on-site grounding + multi-surface alignment (Phase 10.3)"
        )
    elif report.site_crawl and getattr(report.site_crawl, "claim_grounding_intelligence", None):
        cgi = report.site_crawl.claim_grounding_intelligence
        table.add_row(
            "Site Claim Grounding Scope",
            f"{cgi.total_site_claims_detected} claims across {cgi.total_pages_evaluated} pages ({cgi.supported_claims_count} supported, {len(cgi.disagreement_items)} disagreements)",
            "site-wide claim grounding & entity consistency"
        )

    if report.site_crawl and getattr(report.site_crawl, "schema_validation_intelligence", None):
        svi = report.site_crawl.schema_validation_intelligence
        table.add_row(
            "Site Schema Graph Validation",
            f"{svi.total_nodes} nodes, {len(svi.resolved_references)}/{svi.total_references} refs resolved ({len(svi.dangling_id_refs)} dangling, {len(svi.id_definition_conflicts)} conflicts)",
            "cross-page @id integrity + profiles + DOM alignment"
        )
    elif getattr(report, "unified_schema_validation", None):
        sv = report.unified_schema_validation
        table.add_row(
            "Schema Graph Validation",
            f"{sv.total_nodes} nodes, {len(sv.resolved_references)}/{sv.total_references} refs resolved ({len(sv.dangling_id_refs)} dangling, {len(sv.unverified_external_refs)} unverified)",
            "JSON-LD graph integrity + profiles + DOM alignment"
        )

    if getattr(report, "unified_multimodal_agent", None):
        mma = report.unified_multimodal_agent
        table.add_row(
            "Multimodal & Agent Readiness",
            f"{mma.multimodal.total_visual_assets} asset(s) ({mma.multimodal.alt_represented_count} alt-repr), {mma.agent_readiness.total_forms_detected} form(s), {len(mma.access_paths)} path(s)",
            "visual representations + forms/controls + access paths (Phase 10.4)"
        )
    elif report.site_crawl and getattr(report.site_crawl, "multimodal_agent_intelligence", None):
        mmi = report.site_crawl.multimodal_agent_intelligence
        table.add_row(
            "Site Multimodal & Agent Scope",
            f"{mmi.total_site_visual_assets} visual assets, {mmi.total_site_forms} forms across {mmi.total_pages_evaluated} pages ({mmi.total_visual_only_gaps} visual gaps)",
            "site-wide multimodal & agent interaction surfaces"
        )

    if getattr(report, "unified_external_visibility", None) and report.unified_external_visibility.status.value != "DISABLED":
        evi = report.unified_external_visibility
        evi_color = "green" if evi.target_domain_cited_count > 0 else ("yellow" if evi.successful_observations_count > 0 else "red")
        table.add_row(
            "External AI Visibility",
            f"[{evi_color}]{evi.successful_observations_count}/{evi.queries_executed_count} obs[/{evi_color}] ({evi.target_domain_cited_count} cited, {evi.target_domain_mention_count} mentioned)",
            "controlled provider observations (Phase 10.5)"
        )
    elif report.site_crawl and getattr(report.site_crawl, "external_visibility_intelligence", None) and report.site_crawl.external_visibility_intelligence.status != "disabled":
        sevi = report.site_crawl.external_visibility_intelligence
        table.add_row(
            "Site External AI Visibility",
            f"{sevi.total_observations_completed}/{sevi.total_queries_planned} queries ({sevi.total_target_citations} cited, {sevi.total_target_domain_mentions} mentions)",
            "site-wide controlled provider observations"
        )

    if getattr(report, "unified_host_canonical", None):
        hc = report.unified_host_canonical
        table.add_row(
            "Host Canonical & Mirrors",
            f"{hc.status.value} ({len(hc.variant_chains)} variants, {len(hc.staging_mirror_results)} mirrors, {len(hc.canonical_conflicts)} conflicts)",
            f"canonical={hc.canonical_host or 'N/A'}" + (f" | GSC={hc.gsc_property_scope.scope_status}" if hc.gsc_property_scope else "")
        )

    mc_ev = (
        report.site_crawl.meta_consistency_intelligence
        if (report.site_crawl and getattr(report.site_crawl, "meta_consistency_intelligence", None))
        else getattr(report, "unified_meta_consistency", None)
    )
    if mc_ev is not None:
        table.add_row(
            "Metadata Consistency",
            f"{mc_ev.status} ({mc_ev.indexable_pages_count}/{mc_ev.total_pages_inspected} indexable, {len(mc_ev.exact_duplicate_title_clusters)} dup-titles)",
            f"scope={mc_ev.scope} | findings={len(mc_ev.findings)}"
        )

    hl_ev = (
        report.site_crawl.hreflang_intelligence
        if (report.site_crawl and getattr(report.site_crawl, "hreflang_intelligence", None))
        else getattr(report, "unified_hreflang", None)
    )
    if hl_ev is not None:
        table.add_row(
            "Hreflang Validation",
            f"{hl_ev.status.value} ({hl_ev.classification.value}, {hl_ev.total_annotations_found} annotations)",
            f"scope={hl_ev.scope} | mutual={hl_ev.valid_mutual_pairs_count}, missing={hl_ev.missing_return_links_count}, findings={len(hl_ev.findings)}"
        )

    ce_ev = (
        report.site_crawl.crawl_efficiency_intelligence
        if (report.site_crawl and getattr(report.site_crawl, "crawl_efficiency_intelligence", None))
        else getattr(report, "unified_crawl_efficiency", None)
    )
    if ce_ev is not None:
        table.add_row(
            "Crawl Efficiency",
            f"{ce_ev.status.value} ({ce_ev.pages_crawled}/{ce_ev.pages_discovered} crawled, max_depth={ce_ev.depth_distribution.max_observed_depth})",
            f"scope={ce_ev.scope} | orphans={len(ce_ev.orphan_evidence.confirmed_orphan_urls)}, dup_ratio={ce_ev.url_normalization.duplicate_discovery_ratio:.1%}, findings={len(ce_ev.findings)}"
        )

    aw_ev = (
        report.site_crawl.asset_waste_intelligence
        if (report.site_crawl and getattr(report.site_crawl, "asset_waste_intelligence", None))
        else getattr(report, "unified_asset_waste", None)
    )
    if aw_ev is not None:
        tb_disp = f"{aw_ev.total_transfer_bytes:,}B" if aw_ev.total_transfer_bytes is not None else "unmeasured"
        table.add_row(
            "Asset Waste",
            f"{aw_ev.status.value} ({aw_ev.unique_resources_count} assets, {tb_disp})",
            f"scope={aw_ev.scope} | src={aw_ev.measurement_source}, failed={aw_ev.failed_resources_count}, findings={len(aw_ev.findings)}"
        )

    sl_ev = getattr(report, "unified_server_log", None)
    if sl_ev is not None and sl_ev.status.value != "NOT_CONFIGURED":
        table.add_row(
            "Server Log Intelligence",
            f"{sl_ev.status.value} ({sl_ev.request_summary.total_accepted_requests} reqs, {sl_ev.request_summary.distinct_normalized_urls} URLs)",
            f"verified={sl_ev.request_summary.requests_by_verification_state.get('BOT_VERIFIED', 0)} | claimed={sl_ev.request_summary.requests_by_verification_state.get('BOT_CLAIMED', 0)} | findings={len(sl_ev.findings)}"
        )

    if getattr(report, "gsc_cannibalization_intelligence", None):
        gc = report.gsc_cannibalization_intelligence
        table.add_row(
            "GSC Query-Split Cannibalization",
            f"{gc.status.value} ({gc.total_queries_evaluated} queries, {gc.multi_page_queries_count} multi-page)",
            f"overlap={gc.classification_counts.get('LIKELY_INTENT_OVERLAP', 0)} | shift={gc.classification_counts.get('POSSIBLE_URL_DOMINANCE_SHIFT', 0)}"
        )

    console.print(table)

    if report.search_console_intelligence and report.search_console_intelligence.status.value == "AVAILABLE":
        obs = report.search_console_intelligence.observations
        if obs:
            gsc_table = Table(title="Google Search Console — First-Party Search Performance", show_header=True, header_style="bold green")
            gsc_table.add_column("Metric / Dimension", style="cyan")
            gsc_table.add_column("Value", justify="right")
            
            total_clicks = sum(o.result.get("clicks", 0) for o in obs)
            total_imp = sum(o.result.get("impressions", 0) for o in obs)
            avg_ctr = (total_clicks / total_imp * 100) if total_imp > 0 else 0.0
            
            # Simple average position (weighted by impressions is better, but simple is fine for summary if not calculated exactly, we'll do weighted)
            weighted_pos = sum(o.result.get("position", 0.0) * o.result.get("impressions", 0) for o in obs)
            avg_pos = (weighted_pos / total_imp) if total_imp > 0 else 0.0
            
            gsc_table.add_row("Total Clicks", f"{total_clicks:,}")
            gsc_table.add_row("Total Impressions", f"{total_imp:,}")
            gsc_table.add_row("Average CTR", f"{avg_ctr:.2f}%")
            gsc_table.add_row("Average Position", f"{avg_pos:.1f}")
            
            console.print("\n")
            console.print(gsc_table)
            
            # Top Queries
            queries = [o for o in obs if o.result.get("query") and o.result.get("query") != "UNKNOWN"]
            if queries:
                q_table = Table(title="Top Queries", show_header=True)
                q_table.add_column("Query", style="cyan")
                q_table.add_column("Clicks", justify="right")
                q_table.add_column("Impressions", justify="right")
                q_table.add_column("Position", justify="right")
                for q in sorted(queries, key=lambda x: x.result.get("clicks", 0), reverse=True)[:5]:
                    q_table.add_row(q.result.get("query"), str(q.result.get("clicks", 0)), str(q.result.get("impressions", 0)), f"{q.result.get('position', 0):.1f}")
                console.print(q_table)


    if report.conflicts_detected:
        console.print("\n[bold yellow]Triangulation Insights & Engine Conflicts Detected:[/bold yellow]")
        for c in report.conflicts_detected:
            console.print(f"  • [bold red][{c.severity}][/bold red] [bold]{c.feature}:[/bold] {c.description}")
            console.print(f"    [dim]Interpretation:[/dim] {c.interpretation}\n")

    console.print(f"[bold green]Report saved to:[/bold green] [underline cyan]{report_file}[/underline cyan]")

    if ci_mode and not report.ci_policy_result.passed:
        sys.exit(1)

@main.command()
@click.argument("target_a")
@click.argument("args", nargs=-1, required=True)
@click.option("--output-dir", default="reports", help="Directory to save comparison report")
@click.option("--format", "output_format", default="markdown", type=click.Choice(["markdown", "json"], case_sensitive=False), help="Output format: 'markdown' (default) or 'json'")
def compare(target_a: str, args: tuple, output_dir: str, output_format: str):
    """Run competitive gap analysis between two URLs (e.g. `rankintel compare url1 vs url2`)."""
    if len(args) == 0:
        console.print("[bold red]Error: Please specify the second URL to compare against.[/bold red]")
        sys.exit(1)

    if args[0].lower() == "vs":
        if len(args) < 2:
            console.print("[bold red]Error: Please specify the second URL after 'vs'.[/bold red]")
            sys.exit(1)
        target_b = args[1]
    else:
        target_b = args[0]

    if not target_a.startswith("http://") and not target_a.startswith("https://"):
        target_a = "https://" + target_a
    if not target_b.startswith("http://") and not target_b.startswith("https://"):
        target_b = "https://" + target_b

    dom_a = urlparse(target_a).netloc
    dom_b = urlparse(target_b).netloc

    if output_format == "markdown":
        console.print(Panel.fit(
            f"[bold cyan]RankIntel Competitive Intelligence Engine[/bold cyan]\n"
            f"[dim]Benchmarking:[/dim] [yellow]{dom_a}[/yellow] vs [green]{dom_b}[/green]\n"
            f"[dim]Triangulating technical SEO, Princeton GEO, 5-layer Trust Stack, and CWV[/dim]",
            border_style="cyan"
        ))

    with console.status(f"[bold green]Auditing {dom_a} and {dom_b} across all engines...[/bold green]", spinner="dots"):
        comparer = IntelligenceComparer()
        comparison = comparer.compare(target_a, target_b)

    # Save and output report
    if output_format == "json":
        report_file = JsonReporter.save_comparison(comparison, output_dir=output_dir)
        click.echo(JsonReporter.render_comparison(comparison))
        sys.stderr.write(f"\nDetailed gap report saved to: {report_file}\n")
        return

    report_file = GapReporter.save(comparison, output_dir=output_dir)

    console.print("\n[bold green][SUCCESS] Competitive Gap Analysis Completed![/bold green]\n")

    # Display comparison table
    winner_dom = urlparse(comparison.winner_url).netloc if comparison.winner_url != "TIE" else "Statistical Tie"
    comp_table = Table(title=f"Head-to-Head Comparison: {dom_a} vs {dom_b}", show_header=True, header_style="bold magenta")
    comp_table.add_column("Telemetry Category", style="cyan")
    comp_table.add_column(dom_a, justify="center")
    comp_table.add_column(dom_b, justify="center")
    comp_table.add_column("Advantage", style="bold")

    for d in comparison.category_deltas:
        w_dom = urlparse(d.winner).netloc if d.winner not in ("TIE", "") else "TIE"
        if w_dom == dom_a:
            adv_str = f"[green]{dom_a}[/green]"
        elif w_dom == dom_b:
            adv_str = f"[cyan]{dom_b}[/cyan]"
        else:
            adv_str = "[dim]Tie[/dim]"
        comp_table.add_row(d.category, str(d.target_a_val), str(d.target_b_val), adv_str)

    console.print(comp_table)

    console.print(f"\n[bold yellow]Overall Leader:[/bold yellow] [bold green]{winner_dom}[/bold green] (Gap: {comparison.score_gap} pts)")

    if comparison.action_plan:
        console.print("\n[bold cyan]Top Competitive Remediation Actions:[/bold cyan]")
        for idx, act in enumerate(comparison.action_plan[:4], 1):
            console.print(f"  {idx}. [bold red][+{act.impact_points} pts][/bold red] [bold]{act.title}[/bold]")
            console.print(f"     [dim]Advantage:[/dim] {act.winning_advantage}\n")

    console.print(f"[bold green]Detailed gap report saved to:[/bold green] [underline cyan]{report_file}[/underline cyan]")

if __name__ == "__main__":
    main()
