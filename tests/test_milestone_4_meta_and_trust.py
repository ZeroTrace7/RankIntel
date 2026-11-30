"""
Comprehensive test suite for Milestone 4:
- Objective A: SiteMetaConsistencyAnalyzer (site-wide & single-page metadata consistency)
- Objective B: TrustEvaluator recalibration (trust_v2.0_recalibrated)
- Integration: Collector (zero extra HTTP), Synthesizer (formula invariance), Provenance, Markdown, JSON, CLI, MCP
"""
from __future__ import annotations

import json
from unittest.mock import patch

from bs4 import BeautifulSoup

from rankintel.analyzers.meta_consistency_analyzer import (
    SiteMetaConsistencyAnalyzer,
    normalize_meta_text,
)
from rankintel.analyzers.trust_evaluator import TrustEvaluator
from rankintel.evidence.collector import EvidenceCollector
from rankintel.evidence.provenance import ProvenanceTagger
from rankintel.intelligence.synthesizer import IntelligenceSynthesizer
from rankintel.mcp.server import rankintel_audit
from rankintel.models.schema import (
    CrawlRecord,
    CrawlStatus,
    EngineResult,
    GeoAeoEvidence,
    MetaIndexabilityCategory,
    MetaPresenceStatus,
    OnPageEvidence,
    PerformanceEvidence,
    RobotsEvidence,
    SchemaEvidence,
    SiteCrawlResult,
)
from rankintel.reporters.json_reporter import JsonReporter
from rankintel.reporters.markdown import MarkdownReporter


def _make_crawl_record(
    url: str,
    title: str | None = None,
    desc: str | None = None,
    h1: str | None = None,
    canonical: str | None = None,
    meta_robots: str | None = None,
    status_code: int = 200,
    headers: dict | None = None,
    body_paragraphs: str = "",
) -> CrawlRecord:
    title_tag = f"<title>{title}</title>" if title is not None else ""
    desc_tag = f'<meta name="description" content="{desc}">' if desc is not None else ""
    canon_tag = f'<link rel="canonical" href="{canonical}">' if canonical is not None else ""
    robots_tag = f'<meta name="robots" content="{meta_robots}">' if meta_robots is not None else ""
    h1_tag = f"<h1>{h1}</h1>" if h1 is not None else ""
    html = (
        f"<!doctype html><html><head>{title_tag}{desc_tag}{canon_tag}{robots_tag}</head>"
        f"<body>{h1_tag}<main><p>{body_paragraphs}</p></main></body></html>"
    )
    return CrawlRecord(
        url=url,
        normalized_url=url.lower(),
        identity_url=url.lower(),
        crawl_status=CrawlStatus.FETCHED if status_code < 400 else CrawlStatus.FAILED,
        depth=1,
        status_code=status_code,
        response_headers=headers or {},
        raw_html=html,
    )


def test_01_missing_and_empty_titles_and_descriptions():
    rec_missing = _make_crawl_record(
        "https://example.com/missing",
        title=None,
        desc=None,
        h1="Certification Advisory",
        canonical="https://example.com/missing",
        body_paragraphs="BIS CRS regulatory advisory for electronic imports.",
    )
    rec_empty = _make_crawl_record(
        "https://example.com/empty",
        title="   ",
        desc="",
        h1="Empty Tags Page",
        canonical="https://example.com/empty",
        body_paragraphs="Testing equipment calibration services and laboratory liaison.",
    )
    crawl = SiteCrawlResult(pages_crawled=2, crawl_records=[rec_missing, rec_empty])
    ev = SiteMetaConsistencyAnalyzer.analyze_site(crawl)

    assert ev.status == "success"
    assert ev.indexable_pages_count == 2
    assert "https://example.com/missing" in ev.missing_title_urls
    assert "https://example.com/empty" in ev.empty_title_urls
    assert "https://example.com/missing" in ev.missing_description_urls
    assert "https://example.com/empty" in ev.empty_description_urls

    # Missing meta description must never be labeled a direct ranking penalty
    desc_findings = [f for f in ev.findings if "DESCRIPTION" in f.code]
    assert desc_findings, "Expected missing/empty meta description finding"
    for f in desc_findings:
        combined = f"{f.title} {f.description}".lower()
        assert "not a direct ranking penalty" in combined or "not a confirmed direct ranking factor" in combined


def test_02_exact_duplicate_titles_and_descriptions_with_normalization_and_raw_preservation():
    rec1 = _make_crawl_record(
        "https://example.com/bis-crs",
        title="  BIS CRS Registration  |  Sunrise India! ",
        desc="Complete BIS CRS registration guide for electronics manufacturers in India.",
        h1="BIS CRS Registration Services",
        canonical="https://example.com/bis-crs",
        body_paragraphs="BIS CRS registration guide electronics manufacturers India.",
    )
    rec2 = _make_crawl_record(
        "https://example.com/bis-crs-copy",
        title="bis crs registration | sunrise india",
        desc="complete bis crs registration guide for electronics manufacturers in india",
        h1="BIS CRS Registration Copy",
        canonical="https://example.com/bis-crs-copy",
        body_paragraphs="BIS CRS registration electronics manufacturers India.",
    )
    crawl = SiteCrawlResult(pages_crawled=2, crawl_records=[rec1, rec2])
    ev = SiteMetaConsistencyAnalyzer.analyze_site(crawl)

    assert len(ev.exact_duplicate_title_clusters) == 1
    assert len(ev.exact_duplicate_description_clusters) == 1

    # Original raw title strings must be preserved untouched alongside normalized key
    by_url = {r.url: r for r in ev.page_records}
    assert by_url["https://example.com/bis-crs"].raw_title == "BIS CRS Registration | Sunrise India!"
    assert by_url["https://example.com/bis-crs-copy"].raw_title == "bis crs registration | sunrise india"
    assert normalize_meta_text(by_url["https://example.com/bis-crs"].raw_title) == normalize_meta_text(
        by_url["https://example.com/bis-crs-copy"].raw_title
    )


def test_03_near_duplicate_detection_vs_distinct_titles():
    rec1 = _make_crawl_record(
        "https://example.com/bis-isi-steel",
        title="BIS ISI Mark Certification Consultant for Steel Products in India",
        desc="Expert BIS ISI Mark certification consultant for steel products across India.",
        h1="BIS ISI Mark Certification for Steel Products",
        canonical="https://example.com/bis-isi-steel",
        body_paragraphs="BIS ISI Mark certification consultant steel products India.",
    )
    rec2 = _make_crawl_record(
        "https://example.com/bis-isi-metals",
        title="BIS ISI Mark Certification Consultant for Metal Products in India",
        desc="Expert BIS ISI Mark certification consultant for metal products across India.",
        h1="BIS ISI Mark Certification for Metal Products",
        canonical="https://example.com/bis-isi-metals",
        body_paragraphs="BIS ISI Mark certification consultant metal products India.",
    )
    rec3 = _make_crawl_record(
        "https://example.com/contact",
        title="Contact Our Testing Laboratory Liaison Desk",
        desc="Reach our New Delhi compliance office by telephone or email.",
        h1="Contact Us",
        canonical="https://example.com/contact",
        body_paragraphs="Contact New Delhi compliance office telephone email.",
    )
    crawl = SiteCrawlResult(pages_crawled=3, crawl_records=[rec1, rec2, rec3])
    ev = SiteMetaConsistencyAnalyzer.analyze_site(crawl)

    assert len(ev.exact_duplicate_title_clusters) == 0
    assert len(ev.near_duplicate_title_clusters) >= 1
    near_urls = ev.near_duplicate_title_clusters[0].affected_urls
    assert "https://example.com/bis-isi-steel" in near_urls
    assert "https://example.com/bis-isi-metals" in near_urls
    assert "https://example.com/contact" not in near_urls


def test_04_repeated_title_and_description_templates():
    recs = [
        _make_crawl_record(
            f"https://example.com/services/{slug}",
            title=f"{label} Compliance Certification | Acme Advisory Group India",
            desc=f"Get end-to-end {label} compliance certification consulting in India with Acme Advisory Group.",
            h1=f"{label} Certification",
            canonical=f"https://example.com/services/{slug}",
            body_paragraphs=f"{label} compliance certification consulting India Acme Advisory Group.",
        )
        for slug, label in [
            ("wpc", "WPC ETA"),
            ("tec", "TEC MTCTE"),
            ("epr", "EPR E-Waste"),
            ("bee", "BEE Star Rating"),
        ]
    ]
    crawl = SiteCrawlResult(pages_crawled=len(recs), crawl_records=recs)
    ev = SiteMetaConsistencyAnalyzer.analyze_site(crawl)

    assert len(ev.title_template_groups) >= 1 or len(ev.description_template_groups) >= 1
    all_tpl_urls = {
        u
        for grp in (ev.title_template_groups + ev.description_template_groups)
        for u in grp.sample_urls
    }
    assert len(all_tpl_urls) >= 3


def test_05_legitimate_title_h1_brand_suffix_alignment_vs_true_divergence():
    rec_aligned = _make_crawl_record(
        "https://example.com/wpc",
        title="WPC ETA Import License Consultant | Sunrise Certifications",
        desc="WPC ETA wireless import approval advisory.",
        h1="WPC ETA Wireless Import Approval",
        canonical="https://example.com/wpc",
        body_paragraphs=(
            "WPC ETA wireless equipment type approval import license India regulatory guidance "
            "covers Bluetooth and Wi-Fi devices seeking authorization before customs clearance."
        ),
    )
    unrelated_body = " ".join([
        "Executive directors board governance committees company charter history",
        "shareholder annual meetings fiduciary bylaws internal secretarial audits",
        "quarterly treasury filings corporate social responsibility minutes archives",
        "regional administrative branches human resources handbook policies onboarding",
        "holiday calendars payroll schedules facilities maintenance cafeterias travel reimbursements",
        "annual general shareholder proxy voting resolutions executive compensation disclosures",
        "internal audit committee compliance charters whistleblower hotline procedures archive",
    ])
    rec_divergent = _make_crawl_record(
        "https://example.com/pricing",
        title="Laboratory Acoustic Emission Testing Pricing Plans",
        desc="Thermographic ultrasonic vibration spectroscopy laboratory quotation packages.",
        h1="Leadership Team & Board of Directors",
        canonical="https://example.com/pricing",
        body_paragraphs=unrelated_body,
    )
    crawl = SiteCrawlResult(pages_crawled=2, crawl_records=[rec_aligned, rec_divergent])
    ev = SiteMetaConsistencyAnalyzer.analyze_site(crawl)

    assert "https://example.com/wpc" not in ev.title_h1_divergent_urls
    assert "https://example.com/pricing" in ev.title_h1_divergent_urls
    assert "https://example.com/pricing" in ev.low_content_alignment_urls
    assert ev.limitations, "Heuristic alignment limitations and confidence notes must be present"


def test_06_canonical_groups_and_noindex_redirect_blocked_exclusions():
    # Two URLs with same title, but one canonicalizes to the primary URL -> NOT a duplicate indexable pair
    rec_primary = _make_crawl_record(
        "https://example.com/bis",
        title="BIS Registration Guide",
        desc="Primary guide for BIS registration.",
        h1="BIS Registration Guide",
        canonical="https://example.com/bis",
        body_paragraphs="Primary guide for BIS registration.",
    )
    rec_canon_alias = _make_crawl_record(
        "https://example.com/bis?utm_source=nav",
        title="BIS Registration Guide",
        desc="Primary guide for BIS registration.",
        h1="BIS Registration Guide",
        canonical="https://example.com/bis",
        body_paragraphs="Primary guide for BIS registration.",
    )
    rec_noindex = _make_crawl_record(
        "https://example.com/thank-you",
        title="BIS Registration Guide",
        desc="Primary guide for BIS registration.",
        h1="Thank You",
        canonical="https://example.com/thank-you",
        meta_robots="noindex, follow",
    )
    rec_redirect = _make_crawl_record(
        "https://example.com/old-bis",
        title="BIS Registration Guide",
        status_code=301,
    )
    rec_blocked = _make_crawl_record(
        "https://example.com/private",
        title="BIS Registration Guide",
        status_code=403,
    )
    rec_unavailable = _make_crawl_record(
        "https://example.com/down",
        title=None,
        status_code=503,
    )
    crawl = SiteCrawlResult(
        pages_crawled=6,
        crawl_records=[rec_primary, rec_canon_alias, rec_noindex, rec_redirect, rec_blocked, rec_unavailable],
    )
    ev = SiteMetaConsistencyAnalyzer.analyze_site(crawl)

    assert ev.total_pages_inspected == 6
    assert ev.indexable_pages_count == 1
    assert ev.canonicalized_elsewhere_count == 1
    assert ev.noindex_pages_count == 1
    assert ev.redirected_pages_count == 1
    assert ev.blocked_pages_count == 1
    assert ev.unavailable_pages_count == 1
    # Because only 1 page is independently indexable, exact duplicates must be 0
    assert len(ev.exact_duplicate_title_clusters) == 0
    assert len(ev.exact_duplicate_description_clusters) == 0


def test_07_insufficient_evidence_empty_crawl_records():
    crawl = SiteCrawlResult(pages_crawled=0, crawl_records=[])
    ev = SiteMetaConsistencyAnalyzer.analyze_site(crawl)
    assert ev.status == "insufficient_evidence"
    assert ev.limitations


def test_08_trust_b2b_signals_and_role_separation():
    html = """
    <html>
      <head><title>Acme Compliance Consultants</title></head>
      <body>
        <header>Acme Compliance Advisory Pvt Ltd | GSTIN: 07AABCA1234D1Z5</header>
        <main>
          <h1>BIS CRS & WPC ETA Regulatory Consultancy</h1>
          <p>
            We provide independent regulatory consultancy and advisory liaison services for manufacturers.
            We coordinate third-party sample testing with NABL-accredited testing laboratories.
            We are not a government certification authority; final certificates are issued by BIS or WPC.
          </p>
          <p>ISO/IEC 17025 and ISO 9001:2015 processes followed by partner laboratories.</p>
          <p>Visit our New Delhi Head Office: Plot 42, Okhla Industrial Area, Phase III, New Delhi - 110020.</p>
          <a href="tel:+91-9811001122">+91-9811001122</a>
          <a href="mailto:compliance@acmeadvisory.example">compliance@acmeadvisory.example</a>
          <a href="https://www.bis.gov.in/">Bureau of Indian Standards (BIS)</a>
        </main>
        <footer><a href="/privacy-policy">Privacy Policy</a> <a href="/contact">Contact Us</a></footer>
      </body>
    </html>
    """
    on_page = OnPageEvidence(
        url="https://acmeadvisory.example/",
        status_code=200,
        title="Acme Compliance Consultants",
        word_count=650,
        internal_links=["/privacy-policy", "/contact"],
        external_links=["/consultancy/bis", "https://www.bis.gov.in/"],
    )
    schema = SchemaEvidence(
        detected_types=["Organization", "LocalBusiness", "Service"],
        has_organization=True,
        sameas_urls=["https://www.linkedin.com/company/acme-advisory"],
    )
    geo = GeoAeoEvidence(word_count=650, passage_density_ratio=0.45, stat_density=0.0)

    trust = TrustEvaluator.evaluate(
        url="https://acmeadvisory.example/",
        on_page=on_page,
        schema=schema,
        geo=geo,
        raw_html=html,
    )

    assert trust.ruleset_version == "trust_v2.0_recalibrated"
    assert abs(sum(trust.layer_weights.values()) - 1.0) < 1e-6
    assert trust.b2b_trust_signals is not None
    b2b = trust.b2b_trust_signals
    assert b2b.organization_schema_present is True
    assert b2b.service_or_local_business_schema_present is True
    assert b2b.contact_phone_observed is True
    assert b2b.contact_email_observed is True
    assert b2b.physical_address_or_centre_observed is True
    assert any("GSTIN" in r for r in b2b.registration_identifiers_observed)
    assert b2b.role_conflation_risk is False
    assert b2b.verification_status == "OBSERVED_WEBSITE_SIGNALS_UNVERIFIED"

    # Relative path '/consultancy/bis' MUST NOT count as an external citation
    acad = trust.layers["academic"]
    assert not any("110" in s or "External Source Citations" in s for s in acad.signals_found)
    # Zero statistics must NOT trigger "Data-Rich Content"
    assert not any("Data-Rich Content" in s for s in acad.signals_found)

    # Accreditation claims must remain explicitly UNVERIFIED
    assert trust.accreditation_claim_observations
    assert all(a.verification_status == "OBSERVED_CLAIM_UNVERIFIED" for a in trust.accreditation_claim_observations)


def test_09_government_domain_strict_matching_and_reference_vs_ownership():
    html = """
    <html><body>
      <a href="https://www.bis.gov.in/crs">BIS Portal</a>
      <a href="https://mybis-consultant.com/">Commercial Domain</a>
      <a href="https://org-example.net/">Non-gov</a>
    </body></html>
    """
    on_page = OnPageEvidence(
        url="https://commercial-site.example/",
        status_code=200,
        external_links=[
            "https://www.bis.gov.in/crs",
            "https://mybis-consultant.com/",
            "https://org-example.net/",
        ],
    )
    trust = TrustEvaluator.evaluate(
        url="https://commercial-site.example/",
        on_page=on_page,
        schema=SchemaEvidence(),
        raw_html=html,
    )

    # Only bis.gov.in matches strictly; naive substring matches like mybis-consultant.com must be excluded
    assert len(trust.government_domain_observations) == 1
    gov = trust.government_domain_observations[0]
    assert gov.hostname == "bis.gov.in"
    assert gov.relationship == "EXTERNAL_REFERENCE_ONLY"

    # First-party .gov.in host should be noted distinctly in identity layer
    gov_own = TrustEvaluator.evaluate(
        url="https://crsbis.gov.in/",
        on_page=OnPageEvidence(url="https://crsbis.gov.in/", status_code=200),
        schema=SchemaEvidence(),
        raw_html="<html><body><p>Official Portal</p></body></html>",
    )
    assert any("First-Party Government Domain" in s for s in gov_own.layers["identity"].signals_found)


def test_10_social_declared_unverified_and_recalibrated_b2b_vs_social_weight():
    # Site A: strong B2B first-party signals + HTTPS + policy/contact, zero social links
    b2b_html = """
    <html><body>
      <h1>Industrial Testing Consultancy</h1>
      <p>Address: Sector 62, Noida - 201301. Phone: +91-120-4001234. Email: info@lab.example</p>
      <p>We act strictly as compliance consultants; testing is conducted by partner NABL laboratories.</p>
      <a href="/privacy-policy">Privacy Policy</a><a href="/contact">Contact</a>
    </body></html>
    """
    site_a = TrustEvaluator.evaluate(
        url="https://strong-b2b.example/",
        on_page=OnPageEvidence(
            url="https://strong-b2b.example/",
            status_code=200,
            title="Industrial Testing Consultancy",
            canonical_url="https://strong-b2b.example/",
            response_headers={"Strict-Transport-Security": "max-age=31536000", "X-Frame-Options": "SAMEORIGIN"},
            internal_links=["/privacy-policy", "/contact"],
        ),
        schema=SchemaEvidence(detected_types=["Organization", "LocalBusiness"], has_organization=True),
        raw_html=b2b_html,
    )

    # Site B: weak HTTP site with missing B2B details, but 4 unverified social links
    site_b = TrustEvaluator.evaluate(
        url="http://social-heavy.example/",
        on_page=OnPageEvidence(url="http://social-heavy.example/", status_code=200),
        schema=SchemaEvidence(
            sameas_urls=[
                "https://linkedin.com/company/x",
                "https://facebook.com/x",
                "https://twitter.com/x",
                "https://instagram.com/x",
            ]
        ),
        raw_html="<html><body><p>Hello world</p></body></html>",
    )

    assert site_a.overall_score > site_b.overall_score
    assert site_a.layer_weights["identity"] == 0.30
    assert site_a.layer_weights["social"] == 0.08
    assert site_b.social_identity_observations
    assert all(s.verification_status == "DECLARED_LINK_UNVERIFIED" for s in site_b.social_identity_observations)
    assert any("DECLARED_LINK_UNVERIFIED" in s or "Declared" in s for s in site_b.layers["social"].signals_found)


def test_11_role_conflation_risk_and_accreditation_boundary():
    conflated_html = """
    <html><body>
      <p>We offer BIS CRS consultancy and are an accredited NABL ISO/IEC 17025 calibration laboratory and certification body.</p>
    </body></html>
    """
    res = TrustEvaluator.evaluate(
        url="https://mixed-claims.example/",
        on_page=OnPageEvidence(url="https://mixed-claims.example/", status_code=200),
        schema=SchemaEvidence(),
        raw_html=conflated_html,
    )
    assert res.b2b_trust_signals is not None
    assert res.b2b_trust_signals.role_conflation_risk is True
    assert any("17025" in a.standard_or_body or "BIS" in a.standard_or_body for a in res.accreditation_claim_observations)
    assert all(a.verification_status == "OBSERVED_CLAIM_UNVERIFIED" for a in res.accreditation_claim_observations)


def test_12_formula_invariance_zero_http_and_reporting_parity():
    html = """
    <html>
      <head>
        <title>BIS CRS Compliance Guide | Example Corp</title>
        <meta name="description" content="Step-by-step regulatory compliance guide for BIS CRS electronics in India.">
        <link rel="canonical" href="https://example.com/guide">
      </head>
      <body>
        <h1>BIS CRS Compliance Guide</h1>
        <p>Regulatory compliance guide BIS CRS electronics India Phone: +91-9811122233 Email: help@example.com.</p>
        <a href="https://www.bis.gov.in/">BIS Reference</a>
        <a href="/about">About</a>
      </body>
    </html>
    """
    on_page = OnPageEvidence(
        url="https://example.com/guide",
        status_code=200,
        title="BIS CRS Compliance Guide | Example Corp",
        title_length=37,
        meta_description="Step-by-step regulatory compliance guide for BIS CRS electronics in India.",
        meta_desc_length=74,
        h1_count=1,
        h1_text=["BIS CRS Compliance Guide"],
        canonical_url="https://example.com/guide",
        word_count=450,
        total_images=1,
        images_with_alt=1,
        internal_links=["/about"],
        external_links=["https://www.bis.gov.in/"],
    )
    schema = SchemaEvidence(detected_types=["Organization", "Service"], has_organization=True)
    geo = GeoAeoEvidence(overall_citability_score=60, word_count=450, stat_density=6.0)
    perf = PerformanceEvidence(overall_performance_score=80, source="playwright_lab", ttfb_ms=150.0)
    mc_ev = SiteMetaConsistencyAnalyzer.evaluate_page(
        url="https://example.com/guide", raw_html=html, on_page=on_page
    )

    engine_results = {
        "advertools_seo": EngineResult(
            engine_name="advertools_seo",
            status="success",
            on_page=on_page,
            robots=RobotsEvidence(),
            schema_data=schema,
            raw_html=html,
        ),
        "browser_engine": EngineResult(
            engine_name="browser_engine",
            status="success",
            on_page=on_page,
            schema_data=schema,
            raw_html=html,
        ),
        "rankintel_geo": EngineResult(engine_name="rankintel_geo", status="success", geo_aeo=geo),
        "performance_engine": EngineResult(engine_name="performance_engine", status="success", performance=perf),
        "meta_consistency_analyzer": EngineResult(
            engine_name="meta_consistency_analyzer", status="success", meta_consistency=mc_ev
        ),
    }

    with patch("httpx.get") as mock_get, patch("httpx.AsyncClient") as mock_async:
        synthesizer = IntelligenceSynthesizer()
        report = synthesizer.synthesize("https://example.com/guide", engine_results)
        assert mock_get.call_count == 0
        assert mock_async.call_count == 0

    # Verify exact 4-engine formula invariance (Tech 35% | GEO 30% | Trust 20% | Perf 15%)
    expected_health = int(round(
        (report.technical_health_score * 0.35)
        + (report.geo_readiness_score * 0.30)
        + (report.trust_score * 0.20)
        + (report.performance_score * 0.15)
    ))
    assert report.score_formula_mode == "4_engine"
    assert report.overall_health_score == expected_health
    assert report.unified_meta_consistency is not None

    # Provenance check
    engines_in_prov = {p.engine for p in report.provenance}
    assert "meta_consistency_analyzer" in engines_in_prov

    # Markdown & JSON parity
    md = MarkdownReporter.render(report)
    assert "TRUST STACK & E-E-A-T AUDIT" in md
    assert "trust_v2.0_recalibrated" in md
    assert "SITE-WIDE METADATA CONSISTENCY & ALIGNMENT" in md

    parsed_json = json.loads(JsonReporter.render_audit(report))
    assert parsed_json["unified_trust"]["ruleset_version"] == "trust_v2.0_recalibrated"
    assert parsed_json["unified_meta_consistency"]["scope"] == "single_page"

    # MCP serialization parity
    with patch("rankintel.mcp.server.EvidenceCollector") as mock_col_cls, patch(
        "rankintel.mcp.server.IntelligenceSynthesizer"
    ) as mock_syn_cls:
        mock_col_cls.return_value.collect.return_value = engine_results
        mock_syn_cls.return_value.synthesize.return_value = report
        mcp_out = rankintel_audit("https://example.com/guide")
        assert mcp_out["trust_ruleset_version"] == "trust_v2.0_recalibrated"
        assert mcp_out["meta_consistency_summary"] is not None
        assert mcp_out["meta_consistency_intelligence"] is not None
