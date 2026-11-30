"""
Focused regression tests for Prerequisite 0: Evidence and Intelligence Reliability Stabilization.
Covers defect groups A-E deterministically offline.
"""
import asyncio
import httpx

from rankintel.analyzers.search_gap_analyzer import SearchGapAnalyzer
from rankintel.analyzers.entity_analyzer import SiteEntityAnalyzer
from rankintel.analyzers.hygiene_detector import UrlHygieneDetector
from rankintel.analyzers.hygiene_engine import UrlHygieneEngine
from rankintel.analyzers.search_signal_analyzer import SiteSearchSignalAnalyzer
from rankintel.analyzers.topic_analyzer import SiteTopicAnalyzer
from rankintel.crawler.deep_crawler import AsyncDeepCrawler, CrawlConfig
from rankintel.engines.claim_grounding_engine import ClaimGroundingEngine
from rankintel.engines.entity_engine import EntityEngine
from rankintel.engines.search_signal_engine import (
    SearchSignalEngine,
    clean_display_term,
    normalize_term,
)
from rankintel.evidence.conflicts import ConflictDetector
from rankintel.models.schema import (
    ContentEvidence,
    CrawlRecord,
    CrawlStatus,
    EngineResult,
    EntityType,
    HeadingSectionDetail,
    HeadingStructureEvidence,
    HygieneAnomalyType,
    OnPageEvidence,
    PageQueryEvidence,
    QueryPageEvidence,
    QueryPageRelationship,
    SiteContentIntelligence,
    SiteCrawlResult,
    SiteQueryPageIntelligence,
    StructuredVisibleAgreementStatus,
    TopicGapType,
)


# ---------------------------------------------------------------------------
# Defect A: SearchGapAnalyzer HeadingStructureEvidence.sections consumption
# ---------------------------------------------------------------------------

def test_defect_a_search_gap_consumes_heading_sections_without_crash():
    """SearchGapAnalyzer must use HeadingStructureEvidence.sections + h2_count cleanly."""
    u1 = "https://example.com/steel-testing-summary"
    u2 = "https://example.com/steel-testing-comprehensive"

    rec1 = CrawlRecord(
        url=u1,
        normalized_url=u1,
        identity_url=u1,
        crawl_status=CrawlStatus.FETCHED,
        depth=1,
        status_code=200,
        raw_html="<html><body><h1>Steel Testing</h1><p>Short intro.</p></body></html>",
    )
    rec2 = CrawlRecord(
        url=u2,
        normalized_url=u2,
        identity_url=u2,
        crawl_status=CrawlStatus.FETCHED,
        depth=1,
        status_code=200,
        raw_html=(
            "<html><body><h1>Steel Testing Guide</h1>"
            "<h2>Tensile Strength IS 1608</h2><p>Details 1.</p>"
            "<h2>Chemical Spectrometry</h2><p>Details 2.</p>"
            "<h2>Bend and Rebend</h2><p>Details 3.</p>"
            "</body></html>"
        ),
    )

    content_intel = SiteContentIntelligence(
        page_content_evidence={
            u1: ContentEvidence(
                url=u1,
                main_content_word_count=120,
                heading_structure=HeadingStructureEvidence(h1_count=1, h2_count=0, sections=[]),
            ),
            u2: ContentEvidence(
                url=u2,
                main_content_word_count=900,
                heading_structure=HeadingStructureEvidence(
                    h1_count=1,
                    h2_count=3,
                    sections=[
                        HeadingSectionDetail(heading_tag="h1", heading_text="Steel Testing Guide", word_count=10),
                        HeadingSectionDetail(heading_tag="h2", heading_text="Tensile Strength IS 1608", word_count=120),
                        HeadingSectionDetail(heading_tag="h2", heading_text="Chemical Spectrometry", word_count=120),
                        HeadingSectionDetail(heading_tag="h2", heading_text="Bend and Rebend", word_count=120),
                    ],
                ),
            ),
        }
    )

    query_intel = SiteQueryPageIntelligence(
        page_query_evidence={
            u1: PageQueryEvidence(url=u1, mapped_concepts=[QueryPageEvidence(concept="Steel Testing", normalized_concept="steel testing")]),
            u2: PageQueryEvidence(url=u2, mapped_concepts=[QueryPageEvidence(concept="Steel Testing", normalized_concept="steel testing")]),
        },
        concept_relationships=[
            QueryPageRelationship(concept="Steel Testing", normalized_concept="steel testing", pages_count=2, page_urls=[u1, u2])
        ],
    )

    sc = SiteCrawlResult(
        completeness_status="CRAWL_COMPLETE",
        crawl_records=[rec1, rec2],
        content_intelligence=content_intel,
        query_page_intelligence=query_intel,
    )

    res = SearchGapAnalyzer.analyze_site(sc)
    assert res.status == "success"
    assert res.error_message is None
    depth_gaps = [g for g in res.observable_topic_gaps if g.gap_type == TopicGapType.CONTENT_DEPTH_ASYMMETRY]
    assert len(depth_gaps) == 1
    assert any("Tensile Strength" in h for h in depth_gaps[0].missing_concepts)


# ---------------------------------------------------------------------------
# Defect B: Entity candidate election & separate multi-address extraction
# ---------------------------------------------------------------------------

def test_defect_b_email_phone_not_org_and_multi_address_split():
    """Emails/phones must not become Organization; Nagpur & Raipur must remain distinct locations."""
    home_html = """
    <!DOCTYPE html>
    <html>
    <head>
        <meta property="og:site_name" content="Sunrise Testing & Calibration Centre">
        <script type="application/ld+json">
        {
          "@context": "https://schema.org",
          "@graph": [
            {
              "@type": "Organization",
              "@id": "https://example.com/#organization",
              "name": "Sunrise Testing & Calibration Centre",
              "url": "https://example.com/",
              "department": [
                {
                  "@type": ["LocalBusiness", "ProfessionalService"],
                  "name": "Sunrise Testing & Calibration Centre - Nagpur Operating Centre",
                  "address": "Plot No. 19, Hill Road, Gandhi Nagar, Nagpur, Maharashtra, 440010, IN"
                },
                {
                  "@type": ["LocalBusiness", "ProfessionalService"],
                  "name": "Sunrise Testing & Calibration Centre - Raipur Operating Centre",
                  "address": "Harshit Jewels Apartment, B-501, Tatibandh, Raipur, Chhattisgarh, 492099, IN"
                }
              ]
            }
          ]
        }
        </script>
    </head>
    <body>
        <h1>Industrial Testing, Calibration &amp; Inspection Services</h1>
        <address class="consultancy-address">
            <span><strong>Nagpur Operating Centre:</strong> Plot No. 19, 2nd Floor, Hill Road, Gandhi Nagar, Nagpur (M.H.) – 440010</span><br/>
            <span><strong>Raipur Operating Centre:</strong> Harshit Jewels Apartment, B-501, Fifth Floor, Tatibandh, Raipur (C.G.) – 492099</span><br/>
            <span><strong>Direct Phone:</strong> +91 70208 48061</span>
        </address>
        <footer>
            <a href="tel:+917020848061">+91 70208 48061</a>
            <a href="mailto:sunqms@gmail.com">sunqms@gmail.com</a>
            <p>&copy; 2026 Sunrise Testing &amp; Calibration Centre.</p>
        </footer>
    </body>
    </html>
    """
    sub_html = """
    <!DOCTYPE html>
    <html>
    <head><meta property="og:site_name" content="Sunrise Testing & Calibration Centre"></head>
    <body>
        <h1>Pressure Gauge Calibration</h1>
        <footer>
            <a href="tel:+917020848061">+91 70208 48061</a>
            <a href="mailto:sunqms@gmail.com">sunqms@gmail.com</a>
        </footer>
    </body>
    </html>
    """

    ent_home = EntityEngine.evaluate(home_html, url="https://example.com/")
    email_ents = [e for e in ent_home.detected_entities if e.email == "sunqms@gmail.com"]
    assert email_ents and all(e.entity_type == EntityType.OTHER for e in email_ents)

    place_ents = [e for e in ent_home.detected_entities if e.entity_type == EntityType.PLACE]
    place_addrs = [e.address or "" for e in place_ents]
    assert any("Nagpur" in a and "Raipur" not in a for a in place_addrs)
    assert any("Raipur" in a and "Nagpur" not in a for a in place_addrs)
    assert not any("+91" in a for a in place_addrs)

    sc = SiteCrawlResult(
        crawl_records=[
            CrawlRecord(url="https://example.com/", normalized_url="https://example.com/", identity_url="https://example.com/", crawl_status=CrawlStatus.FETCHED, depth=0, status_code=200, raw_html=home_html),
            CrawlRecord(url="https://example.com/p1", normalized_url="https://example.com/p1", identity_url="https://example.com/p1", crawl_status=CrawlStatus.FETCHED, depth=1, status_code=200, raw_html=sub_html),
            CrawlRecord(url="https://example.com/p2", normalized_url="https://example.com/p2", identity_url="https://example.com/p2", crawl_status=CrawlStatus.FETCHED, depth=1, status_code=200, raw_html=sub_html),
        ]
    )
    site_ent = SiteEntityAnalyzer.analyze_site(sc)
    assert site_ent.primary_organization_candidate is not None
    assert "Sunrise Testing" in site_ent.primary_organization_candidate.candidate_name
    assert "sunqms" not in site_ent.primary_organization_candidate.candidate_name.lower()
    assert not any(inc.attribute == "address" for inc in site_ent.inconsistencies)


# ---------------------------------------------------------------------------
# Defect C: Organization.name vs service H1 must not create false CRITICAL
# ---------------------------------------------------------------------------

def test_defect_c_no_false_org_vs_service_h1_conflict_and_preserves_genuine_conflict():
    """Service-page H1 is not Organization.name; genuine brand mismatch still fires."""
    service_html = """
    <html>
    <head>
        <meta property="og:site_name" content="Sunrise Testing & Calibration Centre">
        <script type="application/ld+json">
        {"@context": "https://schema.org", "@type": "Organization", "name": "Sunrise Testing & Calibration Centre", "address": "Plot No. 19, Hill Road, Gandhi Nagar, Nagpur, Maharashtra, 440010, IN"}
        </script>
    </head>
    <body>
        <h1>Industrial Testing, Calibration &amp; Inspection Services</h1>
        <address>
            <span><strong>Nagpur Operating Centre:</strong> Plot No. 19, 2nd Floor, Hill Road, Gandhi Nagar, Nagpur (M.H.) – 440010</span><br/>
            <span><strong>Raipur Operating Centre:</strong> Harshit Jewels Apartment, B-501, Tatibandh, Raipur (C.G.) – 492099</span>
        </address>
    </body>
    </html>
    """
    ev = ClaimGroundingEngine.evaluate_page(
        url="https://example.com/",
        raw_html=service_html,
        on_page=OnPageEvidence(url="https://example.com/", h1_text=["Industrial Testing, Calibration & Inspection Services"]),
    )
    org_agr = next(a for a in ev.structured_agreements if a.field_name == "organization_name")
    addr_agr = next(a for a in ev.structured_agreements if a.field_name == "address")
    assert org_agr.status in (StructuredVisibleAgreementStatus.AGREEMENT, StructuredVisibleAgreementStatus.PARTIAL_AGREEMENT)
    assert addr_agr.status != StructuredVisibleAgreementStatus.DISAGREEMENT

    conflicts = ConflictDetector().detect({"claim_grounding_engine": EngineResult(engine_name="claim_grounding_engine", status="success", claim_grounding=ev)})
    assert not any(c.category == "STRUCTURED_VISIBLE_DIVERGENCE" for c in conflicts)

    # Without explicit brand signals, a descriptive service H1 becomes MISSING_VISIBLE, not DISAGREEMENT
    no_brand_html = """
    <html>
    <head>
        <script type="application/ld+json">
        {"@context": "https://schema.org", "@type": "Organization", "name": "Sunrise Testing & Calibration Centre"}
        </script>
    </head>
    <body><h1>Industrial Calibration Coordination Services</h1></body>
    </html>
    """
    ev_no_brand = ClaimGroundingEngine.evaluate_page(
        url="https://example.com/services/cal",
        raw_html=no_brand_html,
        on_page=OnPageEvidence(url="https://example.com/services/cal", h1_text=["Industrial Calibration Coordination Services"]),
    )
    nb_org_agr = next(a for a in ev_no_brand.structured_agreements if a.field_name == "organization_name")
    assert nb_org_agr.status == StructuredVisibleAgreementStatus.MISSING_VISIBLE

    # Genuine entity conflict (Alpha Corp vs Beta Industries) still triggers DISAGREEMENT
    genuine_conflict_html = """
    <html>
    <head>
        <meta property="og:site_name" content="Beta Industries">
        <script type="application/ld+json">
        {"@context": "https://schema.org", "@type": "Organization", "name": "Alpha Testing Corp"}
        </script>
    </head>
    <body><h1>Welcome</h1><footer>&copy; 2026 Beta Industries.</footer></body>
    </html>
    """
    ev_bad = ClaimGroundingEngine.evaluate_page(url="https://example.com/", raw_html=genuine_conflict_html)
    bad_org = next(a for a in ev_bad.structured_agreements if a.field_name == "organization_name")
    assert bad_org.status == StructuredVisibleAgreementStatus.DISAGREEMENT


# ---------------------------------------------------------------------------
# Defect D: External links excluded from internal hygiene_anomalies
# ---------------------------------------------------------------------------

def test_defect_d_external_urls_excluded_from_internal_hygiene():
    """External wa.me / gov.in variations must not pollute internal hygiene_anomalies."""
    rec_root = CrawlRecord(
        url="https://www.example.com/",
        normalized_url="https://www.example.com/",
        identity_url="https://www.example.com/",
        crawl_status=CrawlStatus.FETCHED,
        depth=0,
        status_code=200,
        discovered_links=[
            "https://wa.me/917020848061?text=ISO%209001:2026",
            "https://wa.me/917020848061?text=ISO%209001%3A2026",
            "https://manakonline.in/",
            "https://www.manakonline.in/",
            "https://www.example.com/about",
            "https://example.com/about/",
        ],
    )
    sc = SiteCrawlResult(pages_crawled=1, crawl_records=[rec_root])
    UrlHygieneEngine.evaluate_site(sc)

    assert len(sc.hygiene_anomalies) == 1
    assert "example.com/about" in sc.hygiene_anomalies[0].primary_url
    assert not any("wa.me" in a.primary_url or "manakonline.in" in a.primary_url for a in sc.hygiene_anomalies)
    assert len(sc.external_link_observations) == 2


# ---------------------------------------------------------------------------
# Defect E: Token punctuation normalization & unique pages_discovered
# ---------------------------------------------------------------------------

def test_defect_e_token_normalization_preserves_technical_identifiers():
    """Strip sentence-ending punctuation without damaging IS codes, decimals, or hyphens."""
    assert clean_display_term("calibration.") == "calibration"
    assert clean_display_term("Centre.") == "Centre"
    assert clean_display_term("India.") == "India"
    assert clean_display_term("IS 1786:2008.") == "IS 1786:2008"
    assert clean_display_term("ISO/IEC 17025") == "ISO/IEC 17025"
    assert clean_display_term("0.5%") == "0.5%"
    assert clean_display_term("Durg-Bhilai") == "Durg-Bhilai"
    assert normalize_term("IS 1786:2008.") == "is 1786:2008"

    html1 = """
    <html>
    <head><title>Calibration. Central India.</title><meta name="description" content="Precision calibration. Reliable centre. Traceable IS 1786:2008 and ISO/IEC 17025." /></head>
    <body><main><h1>Industrial Calibration in Durg-Bhilai.</h1><p>Precision calibration. Traceable centre. Across India.</p></main></body>
    </html>
    """
    html2 = """
    <html>
    <head><title>Testing &amp; Calibration Centre</title><meta name="description" content="Industrial calibration centre in India for IS 1786:2008." /></head>
    <body><main><h1>Material Testing &amp; Calibration</h1><p>Precision calibration for India.</p></main></body>
    </html>
    """
    sc = SiteCrawlResult(
        crawl_records=[
            CrawlRecord(url="https://example.com/a", normalized_url="https://example.com/a", identity_url="https://example.com/a", crawl_status=CrawlStatus.FETCHED, depth=0, status_code=200, raw_html=html1),
            CrawlRecord(url="https://example.com/b", normalized_url="https://example.com/b", identity_url="https://example.com/b", crawl_status=CrawlStatus.FETCHED, depth=1, status_code=200, raw_html=html2),
        ]
    )
    sig_intel = SiteSearchSignalAnalyzer.analyze_site(sc)
    top_intel = SiteTopicAnalyzer.analyze_site(sc)
    sig_names = [it.concept for it in sig_intel.recurring_concepts]
    top_names = [t.topic_name for t in top_intel.topics]
    assert all(not name.endswith(".") for name in sig_names + top_names)
    page_a_terms = {s.term for s in sig_intel.page_signal_evidence["https://example.com/a"].signals}
    assert "1786:2008" in page_a_terms
    assert "durg-bhilai" in page_a_terms
    assert any(it.normalized_concept == "1786:2008" for it in sig_intel.recurring_concepts)


def test_defect_e_pages_discovered_counts_unique_in_scope_urls_only():
    """Repeated internal links and external/asset URLs must not inflate pages_discovered."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/":
            links = "".join(['<a href="/services">S</a>' for _ in range(15)])
            links += '<a href="/about">A</a><a href="/about#top">A2</a>'
            links += '<a href="https://wa.me/12345">WA</a><a href="/logo.png">IMG</a>'
            return httpx.Response(200, text=f"<html><body><h1>Home</h1>{links}</body></html>", headers={"content-type": "text/html"})
        return httpx.Response(200, text="<html><body><h1>Subpage</h1><a href='/'>Home</a></body></html>", headers={"content-type": "text/html"})

    async def _run():
        crawler = AsyncDeepCrawler(
            config=CrawlConfig(max_pages=20, max_depth=2, concurrency=2, crawl_delay=0.0, respect_robots_txt=False),
            transport=httpx.MockTransport(handler),
        )
        res = await crawler.crawl("https://example.com/")
        assert res.pages_crawled == 3
        assert res.pages_discovered == 3
        assert res.raw_link_encounters > 15

    asyncio.run(_run())
