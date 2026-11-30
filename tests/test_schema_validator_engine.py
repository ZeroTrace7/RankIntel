"""
Milestone 1 — SchemaGraphValidatorEngine Unit & Integration Regression Tests.
Covers all 17 required graph/profile/alignment/boundary cases plus integration,
formula invariance, reporting parity, and zero redundant HTTP guarantees.
"""
from __future__ import annotations

import json
from unittest.mock import patch

from rankintel.engines.schema_validator_engine import SchemaGraphValidatorEngine
from rankintel.intelligence.synthesizer import IntelligenceSynthesizer
from rankintel.models.schema import (
    CrawlRecord,
    CrawlStatus,
    EngineResult,
    GeoAeoEvidence,
    OnPageEvidence,
    PerformanceEvidence,
    RobotsEvidence,
    SchemaEvidence,
    SchemaReferenceResolutionStatus,
    SchemaValidationStatus,
    SiteCrawlResult,
)
from rankintel.reporters.json_reporter import JsonReporter
from rankintel.reporters.markdown import MarkdownReporter


def _html_with_jsonld(blocks: list[str], body: str = "<main><h1>Test Page</h1></main>", title: str = "Test Page", extra_head: str = "") -> str:
    scripts = "\n".join(f'<script type="application/ld+json">{b}</script>' for b in blocks)
    return f"<!doctype html><html><head><title>{title}</title>{extra_head}{scripts}</head><body>{body}</body></html>"


def _make_crawl(records: list[CrawlRecord]) -> SiteCrawlResult:
    return SiteCrawlResult(
        completeness_status="CRAWL_COMPLETE",
        pages_crawled=len(records),
        pages_discovered=len(records),
        crawl_records=records,
    )


def _rec(url: str, html: str, status_code: int = 200, depth: int = 1, headers: dict | None = None) -> CrawlRecord:
    return CrawlRecord(
        url=url,
        normalized_url=url,
        identity_url=url,
        crawl_status=CrawlStatus.FETCHED if status_code == 200 else CrawlStatus.FAILED,
        depth=depth,
        status_code=status_code,
        raw_html=html,
        response_headers=headers or {},
    )


def test_01_valid_multinode_graph():
    graph = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "WebSite",
                "@id": "https://example.com/#website",
                "url": "https://example.com/",
                "name": "Example Corp",
                "publisher": {"@id": "https://example.com/#organization"},
            },
            {
                "@type": "Organization",
                "@id": "https://example.com/#organization",
                "name": "Example Corp",
                "url": "https://example.com/",
                "telephone": "+91 70208 48061",
            },
            {
                "@type": "WebPage",
                "@id": "https://example.com/#webpage",
                "url": "https://example.com/",
                "isPartOf": {"@id": "https://example.com/#website"},
                "about": {"@id": "https://example.com/#organization"},
            },
        ],
    }
    html = _html_with_jsonld(
        [json.dumps(graph)],
        extra_head='<link rel="canonical" href="https://example.com/"><meta property="og:site_name" content="Example Corp">',
    )
    ev = SchemaGraphValidatorEngine.evaluate_page("https://example.com/", html)
    assert ev.status == SchemaValidationStatus.SUCCESS
    assert ev.total_nodes == 3
    assert ev.total_references == 3
    assert len(ev.resolved_references) == 3
    assert len(ev.dangling_id_refs) == 0
    assert len(ev.missing_required_properties) == 0


def test_02_valid_organization_to_localbusiness_relationship():
    graph = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Organization",
                "@id": "https://example.com/#organization",
                "name": "Sunrise Testing and Calibration Centre",
                "url": "https://example.com/",
                "telephone": "+91 70208 48061",
                "department": [
                    {"@id": "https://example.com/#branch-nagpur"},
                    {"@id": "https://example.com/#branch-raipur"},
                ],
            },
            {
                "@type": ["LocalBusiness", "ProfessionalService"],
                "@id": "https://example.com/#branch-nagpur",
                "name": "Nagpur Operating Centre",
                "parentOrganization": {"@id": "https://example.com/#organization"},
                "telephone": "+91-70208-48061",
                "address": {
                    "@type": "PostalAddress",
                    "streetAddress": "Plot No. 19, Hill Road, Gandhi Nagar",
                    "addressLocality": "Nagpur",
                    "postalCode": "440010",
                    "addressCountry": "IN",
                },
                "geo": {"@type": "GeoCoordinates", "latitude": 21.1396, "longitude": 79.0558},
            },
            {
                "@type": ["LocalBusiness", "ProfessionalService"],
                "@id": "https://example.com/#branch-raipur",
                "name": "Raipur Operating Centre",
                "parentOrganization": {"@id": "https://example.com/#organization"},
                "telephone": "+91-74007-45559",
                "address": {
                    "@type": "PostalAddress",
                    "streetAddress": "B-501, Harshit Jewels, Tatibandh",
                    "addressLocality": "Raipur",
                    "postalCode": "492099",
                    "addressCountry": "IN",
                },
                "geo": {"@type": "GeoCoordinates", "latitude": 21.2584, "longitude": 81.5794},
            },
        ],
    }
    html = _html_with_jsonld(
        [json.dumps(graph)],
        extra_head='<meta property="og:site_name" content="Sunrise Testing and Calibration Centre">',
    )
    ev = SchemaGraphValidatorEngine.evaluate_page("https://example.com/", html)
    assert ev.status == SchemaValidationStatus.SUCCESS
    assert len(ev.resolved_references) == 4
    assert len(ev.dangling_id_refs) == 0
    assert len(ev.id_definition_conflicts) == 0


def test_03_resolved_cross_page_id():
    home_json = json.dumps({
        "@context": "https://schema.org",
        "@type": "Organization",
        "@id": "https://example.com/#organization",
        "name": "Sunrise Testing",
        "url": "https://example.com/",
        "telephone": "+91-70208-48061",
    })
    service_json = json.dumps({
        "@context": "https://schema.org",
        "@type": "Service",
        "@id": "https://example.com/services/calibration#service",
        "name": "Pressure Gauge Calibration",
        "provider": {"@id": "https://example.com/#organization"},
        "areaServed": "India",
    })
    crawl = _make_crawl([
        _rec("https://example.com/", _html_with_jsonld([home_json]), depth=0),
        _rec(
            "https://example.com/services/calibration",
            _html_with_jsonld([service_json], body="<h1>Pressure Gauge Calibration</h1><p>Calibration for India.</p>"),
            depth=1,
        ),
    ])
    ev = SchemaGraphValidatorEngine.evaluate_site(crawl)
    assert ev.status == SchemaValidationStatus.SUCCESS
    assert len(ev.resolved_references) == 1
    assert ev.resolved_references[0].resolution_status == SchemaReferenceResolutionStatus.RESOLVED
    assert "Organization" in ev.resolved_references[0].target_types
    assert len(ev.dangling_id_refs) == 0


def test_04_broken_internal_id():
    service_json = json.dumps({
        "@context": "https://schema.org",
        "@type": "Service",
        "@id": "https://example.com/services/testing#service",
        "name": "Mechanical Testing",
        "provider": {"@id": "https://example.com/#nonexistent-org"},
    })
    crawl = _make_crawl([
        _rec("https://example.com/", _html_with_jsonld([]), depth=0),
        _rec(
            "https://example.com/services/testing",
            _html_with_jsonld([service_json], body="<h1>Mechanical Testing</h1>"),
            depth=1,
        ),
    ])
    ev = SchemaGraphValidatorEngine.evaluate_site(crawl)
    assert len(ev.dangling_id_refs) == 1
    assert ev.dangling_id_refs[0].resolution_status == SchemaReferenceResolutionStatus.DANGLING_INTERNAL_REF
    assert ev.dangling_id_refs[0].resolved_ref == "https://example.com/#nonexistent-org"


def test_05_single_page_unverified_external_and_cross_page_ref():
    service_json = json.dumps({
        "@context": "https://schema.org",
        "@type": "Service",
        "name": "Pressure Calibration",
        "provider": {"@id": "https://example.com/#organization"},
        "about": {"@id": "https://www.wikidata.org/entity/Q12345"},
    })
    html = _html_with_jsonld([service_json], body="<h1>Pressure Calibration</h1>")
    ev = SchemaGraphValidatorEngine.evaluate_page("https://example.com/services/pressure", html)
    assert len(ev.dangling_id_refs) == 0
    assert len(ev.unverified_external_refs) == 2
    assert all(
        r.resolution_status == SchemaReferenceResolutionStatus.EXTERNAL_REF_UNVERIFIED_IN_SINGLE_PAGE
        for r in ev.unverified_external_refs
    )


def test_06_duplicate_id_definitions_identical_data():
    org_obj = {
        "@context": "https://schema.org",
        "@type": "Organization",
        "@id": "https://example.com/#organization",
        "name": "Example Labs",
        "url": "https://example.com/",
        "telephone": "+91-70208-48061",
    }
    crawl = _make_crawl([
        _rec("https://example.com/", _html_with_jsonld([json.dumps(org_obj)]), depth=0),
        _rec("https://example.com/about", _html_with_jsonld([json.dumps(org_obj)]), depth=1),
    ])
    ev = SchemaGraphValidatorEngine.evaluate_site(crawl)
    assert len(ev.duplicate_node_definitions) == 1
    assert ev.duplicate_node_definitions[0]["identical_across_all_occurrences"] is True
    assert len(ev.id_definition_conflicts) == 0


def test_07_duplicate_id_definitions_conflicting_telephone():
    org_a = {
        "@context": "https://schema.org",
        "@type": "Organization",
        "@id": "https://example.com/#organization",
        "name": "Example Labs",
        "url": "https://example.com/",
        "telephone": "+91-70208-48061",
    }
    org_b = {
        "@context": "https://schema.org",
        "@type": "Organization",
        "@id": "https://example.com/#organization",
        "name": "Example Labs",
        "url": "https://example.com/",
        "telephone": "+91-99999-11111",
    }
    crawl = _make_crawl([
        _rec("https://example.com/", _html_with_jsonld([json.dumps(org_a)]), depth=0),
        _rec("https://example.com/about", _html_with_jsonld([json.dumps(org_b)]), depth=1),
    ])
    ev = SchemaGraphValidatorEngine.evaluate_site(crawl)
    assert len(ev.duplicate_node_definitions) == 1
    assert ev.duplicate_node_definitions[0]["identical_across_all_occurrences"] is False
    tel_conflicts = [c for c in ev.id_definition_conflicts if c.attribute_name == "telephone"]
    assert len(tel_conflicts) == 1
    assert tel_conflicts[0].classification == "GENUINE_CONFLICT"


def test_08_conflicting_postal_codes():
    lb_a = {
        "@context": "https://schema.org",
        "@type": "LocalBusiness",
        "@id": "https://example.com/#branch-nagpur",
        "name": "Nagpur Operating Centre",
        "telephone": "+91-70208-48061",
        "address": {
            "@type": "PostalAddress",
            "streetAddress": "Hill Road, Gandhi Nagar",
            "addressLocality": "Nagpur",
            "postalCode": "440010",
            "addressCountry": "IN",
        },
    }
    lb_b = {
        "@context": "https://schema.org",
        "@type": "LocalBusiness",
        "@id": "https://example.com/#branch-nagpur",
        "name": "Nagpur Operating Centre",
        "telephone": "+91-70208-48061",
        "address": {
            "@type": "PostalAddress",
            "streetAddress": "Hill Road, Gandhi Nagar",
            "addressLocality": "Nagpur",
            "postalCode": "440099",
            "addressCountry": "IN",
        },
    }
    crawl = _make_crawl([
        _rec("https://example.com/", _html_with_jsonld([json.dumps(lb_a)]), depth=0),
        _rec("https://example.com/locations/nagpur", _html_with_jsonld([json.dumps(lb_b)]), depth=1),
    ])
    ev = SchemaGraphValidatorEngine.evaluate_site(crawl)
    pin_conflicts = [c for c in ev.id_definition_conflicts if c.attribute_name == "postalCode"]
    assert len(pin_conflicts) == 1
    assert pin_conflicts[0].classification == "GENUINE_CONFLICT"


def test_09_malformed_jsonld():
    bad_html = _html_with_jsonld(['{"@context": "https://schema.org", "@type": "Organization", "name": '])
    ev = SchemaGraphValidatorEngine.evaluate_page("https://example.com/", bad_html)
    assert ev.status == SchemaValidationStatus.ERROR
    assert len(ev.malformed_jsonld_errors) == 1
    assert ev.malformed_jsonld_errors[0].rule_id == "JSONLD_MALFORMED"


def test_10_nested_provider_object():
    svc = {
        "@context": "https://schema.org",
        "@type": "Service",
        "@id": "https://example.com/services/testing#service",
        "name": "Steel Tensile Testing",
        "provider": {
            "@type": "Organization",
            "@id": "https://example.com/#organization",
            "name": "Sunrise Testing & Calibration Centre",
            "url": "https://example.com/",
            "telephone": "+91-70208-48061",
        },
    }
    html = _html_with_jsonld([json.dumps(svc)], body="<h1>Steel Tensile Testing</h1><p>IS 1608 tensile tests.</p>")
    ev = SchemaGraphValidatorEngine.evaluate_page("https://example.com/services/testing", html)
    assert ev.status == SchemaValidationStatus.SUCCESS
    assert ev.total_nodes == 2
    assert len(ev.resolved_references) == 1
    assert len(ev.missing_required_properties) == 0


def test_11_valid_breadcrumblist_sequence():
    bc = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": "https://example.com/"},
            {"@type": "ListItem", "position": 2, "name": "Services", "item": "https://example.com/services"},
            {"@type": "ListItem", "position": 3, "name": "Calibration"},
        ],
    }
    html = _html_with_jsonld([json.dumps(bc)])
    ev = SchemaGraphValidatorEngine.evaluate_page("https://example.com/services/calibration", html)
    assert len([f for f in ev.missing_required_properties if f.schema_type == "BreadcrumbList"]) == 0


def test_12_invalid_breadcrumblist_positions():
    bc = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": "https://example.com/"},
            {"@type": "ListItem", "position": 3, "name": "Calibration", "item": "https://example.com/services/calibration"},
        ],
    }
    html = _html_with_jsonld([json.dumps(bc)])
    ev = SchemaGraphValidatorEngine.evaluate_page("https://example.com/services/calibration", html)
    rules = [f.rule_id for f in ev.missing_required_properties]
    assert "BREADCRUMB_POSITION_SEQUENCE_INVALID" in rules


def test_13_faqpage_vs_visible_dom_mismatch():
    faq_schema = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": "Do you calibrate pressure gauges onsite?",
                "acceptedAnswer": {"@type": "Answer", "text": "Yes, onsite calibration is coordinated."},
            },
            {
                "@type": "Question",
                "name": "What is your Turnaround Time for ISO 9001 audit?",
                "acceptedAnswer": {"@type": "Answer", "text": "Depends on organizational scope."},
            },
        ],
    }
    body = """
    <section id="faq">
      <div class="faq-item">
        <button class="faq-question">Do you calibrate pressure gauges onsite?</button>
        <div class="faq-answer-inner"><p>Yes, onsite calibration is coordinated.</p></div>
      </div>
    </section>
    """
    html = _html_with_jsonld([json.dumps(faq_schema)], body=body)
    ev = SchemaGraphValidatorEngine.evaluate_page("https://example.com/", html)
    assert len(ev.faq_schema_dom_mismatches) == 1
    assert ev.faq_schema_dom_mismatches[0].mismatch_type == "MISSING_VISIBLE_QUESTIONS"
    assert any("Turnaround Time" in q for q in ev.faq_schema_dom_mismatches[0].unmatched_schema_questions)
    # Google boundary notice for FAQPage kept distinct in google_rich_result_notices
    assert any(n.schema_type == "FAQPage" and n.eligibility_status == "RESTRICTED_OR_DEPRECATED" for n in ev.google_rich_result_notices)


def test_14_valid_service_schema():
    svc = {
        "@context": "https://schema.org",
        "@type": "Service",
        "@id": "https://example.com/services/calibration#service",
        "name": "Dimensional Instrument Calibration",
        "provider": {"@type": "Organization", "@id": "https://example.com/#org", "name": "Sunrise Testing", "url": "https://example.com/"},
        "areaServed": {"@type": "Country", "name": "IN"},
    }
    html = _html_with_jsonld(
        [json.dumps(svc)],
        body="<h1>Dimensional Instrument Calibration</h1><p>Precision micrometer and caliper calibration.</p>",
    )
    ev = SchemaGraphValidatorEngine.evaluate_page("https://example.com/services/calibration", html)
    assert len(ev.missing_required_properties) == 0
    assert any(n.schema_type == "Service" and n.eligibility_status == "NOT_APPLICABLE_FOR_RICH_RESULT" for n in ev.google_rich_result_notices)


def test_15_informational_page_with_no_service_schema():
    article = {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "@id": "https://example.com/resources/calibration-intervals-guide#webpage",
        "url": "https://example.com/resources/calibration-intervals-guide",
        "name": "Calibration Intervals Guide",
        "datePublished": "2026-10-01",
        "dateModified": "2026-11-15",
    }
    html = _html_with_jsonld(
        [json.dumps(article)],
        body="<h1>Understanding Calibration Intervals</h1><p>Educational resource guide.</p>",
        title="Calibration Intervals Guide",
    )
    ev = SchemaGraphValidatorEngine.evaluate_page("https://example.com/resources/calibration-intervals-guide", html)
    assert "educational_resource" in ev.coverage_by_page_type
    assert ev.coverage_by_page_type["educational_resource"].pages_missing_expected_service_schema == 0
    assert not any(f.rule_id == "SERVICE_SCHEMA_RECOMMENDED_FOR_SERVICE_PAGE" for f in ev.missing_recommended_properties)
    assert len(ev.geo_date_findings) == 0


def test_16_noindex_and_error_page_exclusion():
    good_html = _html_with_jsonld([json.dumps({"@context": "https://schema.org", "@type": "WebSite", "name": "Ex", "url": "https://example.com/"})])
    noindex_html = _html_with_jsonld(
        [json.dumps({"@context": "https://schema.org", "@type": "Service", "name": "Hidden"})],
        extra_head='<meta name="robots" content="noindex, nofollow">',
    )
    err_html = "<html><body><h1>404 Not Found</h1></body></html>"
    crawl = _make_crawl([
        _rec("https://example.com/", good_html, status_code=200, depth=0),
        _rec("https://example.com/services/internal-draft", noindex_html, status_code=200, depth=1),
        _rec("https://example.com/services/broken", err_html, status_code=404, depth=1),
    ])
    ev = SchemaGraphValidatorEngine.evaluate_site(crawl)
    assert ev.total_pages_evaluated == 1
    assert "https://example.com/services/internal-draft" in ev.excluded_noindex_pages
    assert "https://example.com/services/broken" in ev.excluded_error_pages
    assert ev.total_nodes == 1


def test_17_nationwide_areaserved_vs_local_operating_centre_separation():
    graph = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Organization",
                "@id": "https://example.com/#organization",
                "name": "Sunrise Testing & Calibration Centre",
                "url": "https://example.com/",
                "areaServed": [{"@type": "Country", "name": "India"}, "Maharashtra", "Chhattisgarh"],
                "department": [
                    {"@id": "https://example.com/#branch-nagpur"},
                    {"@id": "https://example.com/#branch-raipur"},
                ],
            },
            {
                "@type": "LocalBusiness",
                "@id": "https://example.com/#branch-nagpur",
                "name": "Nagpur Operating Centre",
                "parentOrganization": {"@id": "https://example.com/#organization"},
                "address": {"@type": "PostalAddress", "streetAddress": "Gandhi Nagar", "addressLocality": "Nagpur", "postalCode": "440010", "addressCountry": "IN"},
                "geo": {"@type": "GeoCoordinates", "latitude": 21.1396, "longitude": 79.0558},
                "telephone": "+91-70208-48061",
            },
            {
                "@type": "LocalBusiness",
                "@id": "https://example.com/#branch-raipur",
                "name": "Raipur Operating Centre",
                "parentOrganization": {"@id": "https://example.com/#organization"},
                "address": {"@type": "PostalAddress", "streetAddress": "Tatibandh", "addressLocality": "Raipur", "postalCode": "492099", "addressCountry": "IN"},
                "geo": {"@type": "GeoCoordinates", "latitude": 21.2584, "longitude": 81.5794},
                "telephone": "+91-74007-45559",
            },
        ],
    }
    html = _html_with_jsonld([json.dumps(graph)])
    ev = SchemaGraphValidatorEngine.evaluate_page("https://example.com/", html)
    assert len(ev.id_definition_conflicts) == 0
    assert len(ev.geo_date_findings) == 0
    assert len(ev.dangling_id_refs) == 0


def test_18_formula_invariance_reporting_and_zero_http():
    html = _html_with_jsonld([json.dumps({"@context": "https://schema.org", "@type": "Organization", "@id": "https://example.com/#org", "name": "Sunrise", "url": "https://example.com/"})])
    base_results = {
        "advertools_seo": EngineResult(
            engine_name="advertools_seo",
            status="success",
            on_page=OnPageEvidence(url="https://example.com/", status_code=200, title="Sunrise", title_length=7, meta_description="Desc", meta_desc_length=4, h1_count=1, h1_text=["Sunrise"], canonical_url="https://example.com/", word_count=400),
            robots=RobotsEvidence(found=True),
            schema_data=SchemaEvidence(detected_types=["Organization"], blocks_count=1, has_organization=True),
            raw_html=html,
        ),
        "browser_engine": EngineResult(engine_name="browser_engine", status="success", raw_html=html),
        "rankintel_geo": EngineResult(engine_name="rankintel_geo", status="success", geo_aeo=GeoAeoEvidence(overall_citability_score=65)),
        "performance_engine": EngineResult(engine_name="performance_engine", status="success", performance=PerformanceEvidence(overall_performance_score=90, source="pagespeed")),
    }
    synth = IntelligenceSynthesizer()
    report_without = synth.synthesize("https://example.com/", dict(base_results))

    # Zero HTTP guarantee check
    with patch("requests.get", side_effect=AssertionError("Must not call requests.get")), patch(
        "requests.request", side_effect=AssertionError("Must not call requests.request")
    ):
        sv_ev = SchemaGraphValidatorEngine.evaluate_page("https://example.com/", html)

    results_with = dict(base_results)
    results_with["schema_validator_engine"] = EngineResult(
        engine_name="schema_validator_engine",
        status="success",
        schema_validation=sv_ev,
    )
    report_with = synth.synthesize("https://example.com/", results_with)

    # Strict formula invariance
    assert report_with.overall_health_score == report_without.overall_health_score
    assert report_with.technical_health_score == report_without.technical_health_score
    assert report_with.geo_readiness_score == report_without.geo_readiness_score
    assert report_with.trust_score == report_without.trust_score
    assert report_with.performance_score == report_without.performance_score
    assert report_with.score_formula_mode == report_without.score_formula_mode

    # Reporting serialization checks
    assert report_with.unified_schema_validation is not None
    md = MarkdownReporter.render(report_with)
    assert "SCHEMA.ORG GRAPH & REFERENCE VALIDATION" in md
    j_str = JsonReporter.render_audit(report_with)
    assert '"unified_schema_validation"' in j_str


def test_19_faq_numbered_badge_and_catalog_service_inheritance():
    graph = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Organization",
                "@id": "https://example.com/#organization",
                "name": "Sunrise Testing & Calibration Centre",
                "url": "https://example.com/",
                "department": [
                    {
                        "@type": "Organization",
                        "@id": "https://example.com/#sun-associates",
                        "name": "Sun Associates — Compliance Division",
                    }
                ],
                "hasOfferCatalog": {
                    "@type": "OfferCatalog",
                    "itemListElement": [
                        {
                            "@type": "Offer",
                            "itemOffered": {
                                "@type": "Service",
                                "name": "Pressure Gauge Calibration",
                            },
                        }
                    ],
                },
            },
            {
                "@type": "FAQPage",
                "mainEntity": [
                    {
                        "@type": "Question",
                        "name": "Do you calibrate pressure gauges onsite?",
                        "acceptedAnswer": {"@type": "Answer", "text": "Yes, onsite calibration is coordinated."},
                    }
                ],
            },
        ],
    }
    body = """
    <main>
      <h1>Pressure Gauge Calibration</h1>
      <p>Sun Associates handles BIS and ISO consultancy alongside Pressure Gauge Calibration.</p>
      <section id="faq">
        <div class="faq-item">
          <button class="faq-question" aria-controls="faq-panel-1">
            <span class="faq-index">01</span>
            <span class="faq-question-text">Do you calibrate pressure gauges onsite?</span>
          </button>
          <div id="faq-panel-1" class="faq-answer-inner"><p>Yes, onsite calibration is coordinated.</p></div>
        </div>
      </section>
    </main>
    """
    html = _html_with_jsonld(
        [json.dumps(graph)],
        body=body,
        extra_head='<meta property="og:site_name" content="Sunrise Testing & Calibration Centre">',
    )
    ev = SchemaGraphValidatorEngine.evaluate_page("https://example.com/", html)
    assert len(ev.faq_schema_dom_mismatches) == 0
    assert len(ev.missing_required_properties) == 0
    assert len(ev.visible_alignment_findings) == 0

