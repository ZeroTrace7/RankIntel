"""
Cross-Page Schema.org Integrity & Knowledge-Graph Reference Validation Engine (Milestone 1).

Deterministic, zero-network validator operating strictly on previously fetched DOM/HTML
and SiteCrawlResult records. Reuses existing EntityEngine and IndexabilityEngine helpers
and separates Schema.org structural/graph validation from Google rich-result eligibility.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlsplit, urlunsplit
from uuid import uuid4

from bs4 import BeautifulSoup

from rankintel.analyzers.indexability_engine import IndexabilityEngine
from rankintel.crawler.normalizer import UrlNormalizer
from rankintel.engines.entity_engine import (
    COPYRIGHT_REGEX,
    normalize_entity_name,
    normalize_phone_number,
)
from rankintel.models.schema import (
    AnswerabilityEvidence,
    CrawlRecord,
    CrawlStatus,
    EntityEvidence,
    EntitySignalType,
    EntitySource,
    FaqDomMismatchFinding,
    GoogleRichResultNotice,
    IndexabilityStatus,
    OnPageEvidence,
    PageTypeSchemaCoverage,
    SchemaEvidence,
    SchemaGraphValidationEvidence,
    SchemaIdConflictFinding,
    SchemaNodeRecord,
    SchemaReferenceRecord,
    SchemaReferenceResolutionStatus,
    SchemaValidationFinding,
    SchemaValidationSeverity,
    SchemaValidationStatus,
    SiteCrawlResult,
)
from rankintel.references.schema_registry import (
    ACTIVE_RICH_RESULT_SCHEMAS,
    DEPRECATED_OR_RESTRICTED_SCHEMAS,
)

# Official ISO 3166-1 alpha-2 country codes (249 entries)
ISO_3166_ALPHA2_CODES: Set[str] = {
    "AD", "AE", "AF", "AG", "AI", "AL", "AM", "AO", "AQ", "AR", "AS", "AT",
    "AU", "AW", "AX", "AZ", "BA", "BB", "BD", "BE", "BF", "BG", "BH", "BI",
    "BJ", "BL", "BM", "BN", "BO", "BQ", "BR", "BS", "BT", "BV", "BW", "BY",
    "BZ", "CA", "CC", "CD", "CF", "CG", "CH", "CI", "CK", "CL", "CM", "CN",
    "CO", "CR", "CU", "CV", "CW", "CX", "CY", "CZ", "DE", "DJ", "DK", "DM",
    "DO", "DZ", "EC", "EE", "EG", "EH", "ER", "ES", "ET", "FI", "FJ", "FK",
    "FM", "FO", "FR", "GA", "GB", "GD", "GE", "GF", "GG", "GH", "GI", "GL",
    "GM", "GN", "GP", "GQ", "GR", "GS", "GT", "GU", "GW", "GY", "HK", "HM",
    "HN", "HR", "HT", "HU", "ID", "IE", "IL", "IM", "IN", "IO", "IQ", "IR",
    "IS", "IT", "JE", "JM", "JO", "JP", "KE", "KG", "KH", "KI", "KM", "KN",
    "KP", "KR", "KW", "KY", "KZ", "LA", "LB", "LC", "LI", "LK", "LR", "LS",
    "LT", "LU", "LV", "LY", "MA", "MC", "MD", "ME", "MF", "MG", "MH", "MK",
    "ML", "MM", "MN", "MO", "MP", "MQ", "MR", "MS", "MT", "MU", "MV", "MW",
    "MX", "MY", "MZ", "NA", "NC", "NE", "NF", "NG", "NI", "NL", "NO", "NP",
    "NR", "NU", "NZ", "OM", "PA", "PE", "PF", "PG", "PH", "PK", "PL", "PM",
    "PN", "PR", "PS", "PT", "PW", "PY", "QA", "RE", "RO", "RS", "RU", "RW",
    "SA", "SB", "SC", "SD", "SE", "SG", "SH", "SI", "SJ", "SK", "SL", "SM",
    "SN", "SO", "SR", "SS", "ST", "SV", "SX", "SY", "SZ", "TC", "TD", "TF",
    "TG", "TH", "TJ", "TK", "TL", "TM", "TN", "TO", "TR", "TT", "TV", "TW",
    "TZ", "UA", "UG", "UM", "US", "UY", "UZ", "VA", "VC", "VE", "VG", "VI",
    "VN", "VU", "WF", "WS", "YE", "YT", "ZA", "ZM", "ZW",
}

COMMON_COUNTRY_NAME_MAP: Dict[str, str] = {
    "india": "IN",
    "united states": "US",
    "united states of america": "US",
    "usa": "US",
    "united kingdom": "GB",
    "uk": "GB",
    "great britain": "GB",
    "canada": "CA",
    "australia": "AU",
    "germany": "DE",
    "france": "FR",
    "singapore": "SG",
    "united arab emirates": "AE",
    "uae": "AE",
    "japan": "JP",
    "china": "CN",
}

# Properties that commonly express graph edges via @id references or embedded objects
GRAPH_REFERENCE_PROPERTIES: Set[str] = {
    "provider",
    "parentOrganization",
    "subOrganization",
    "department",
    "isPartOf",
    "publisher",
    "mainEntity",
    "mainEntityOfPage",
    "author",
    "creator",
    "about",
    "brand",
    "manufacturer",
    "worksFor",
    "memberOf",
    "acceptedAnswer",
    "breadcrumb",
    "subjectOf",
    "offers",
    "areaServed",
}

# LocalBusiness subtypes in Schema.org
LOCAL_BUSINESS_TYPES: Set[str] = {
    "LocalBusiness",
    "ProfessionalService",
    "Store",
    "Restaurant",
    "MedicalBusiness",
    "FinancialService",
    "LegalService",
    "AutomotiveBusiness",
    "AutoRepair",
    "Hotel",
    "LodgingBusiness",
    "HealthAndBeautyBusiness",
    "FoodEstablishment",
    "HomeAndConstructionBusiness",
    "SportsActivityLocation",
}

ORGANIZATION_TYPES: Set[str] = {
    "Organization",
    "Corporation",
    "EducationalOrganization",
    "CollegeOrUniversity",
    "GovernmentOrganization",
    "NGO",
    "NewsMediaOrganization",
    "OnlineBusiness",
    "PerformingGroup",
    "SportsOrganization",
    "Airline",
    "Consortium",
    "FundingScheme",
    "MedicalOrganization",
    "ResearchOrganization",
}

WEBPAGE_TYPES: Set[str] = {
    "WebPage",
    "AboutPage",
    "ContactPage",
    "CollectionPage",
    "ItemPage",
    "CheckoutPage",
    "SearchResultsPage",
    "ProfilePage",
    "FAQPage",
    "QAPage",
}

SERVICE_TYPES: Set[str] = {
    "Service",
    "GovernmentService",
    "FinancialProduct",
    "BroadcastService",
    "FoodService",
    "TaxiService",
    "WebAPI",
}

ISO_DATE_REGEX = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)

STOP_CONTENT_TOKENS: Set[str] = {
    "the", "and", "for", "with", "from", "into", "across", "india", "central",
    "services", "service", "solutions", "support", "process", "overview", "home",
    "page", "website", "sunrise", "sun", "associates", "centre", "center",
}


def _strip_schema_prefix(raw_type: Any) -> str:
    """Strip schema.org namespace URI prefix from @type values."""
    val = str(raw_type or "").strip()
    for prefix in ("https://schema.org/", "http://schema.org/", "schema:"):
        if val.startswith(prefix):
            return val[len(prefix):]
    return val


def _extract_types(item: Dict[str, Any]) -> List[str]:
    """Extract normalized @type strings from a JSON-LD dict."""
    raw = item.get("@type")
    if not raw:
        return []
    seq = raw if isinstance(raw, list) else [raw]
    out: List[str] = []
    for entry in seq:
        t = _strip_schema_prefix(entry)
        if t and t not in out:
            out.append(t)
    return out


def _normalize_id_uri(raw_ref: str, base_url: str) -> str:
    """Resolve relative or fragment @id references against canonical base_url deterministically."""
    cleaned = (raw_ref or "").strip()
    if not cleaned:
        return ""
    resolved = urljoin(base_url, cleaned)
    parts = urlsplit(resolved)
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    if scheme == "http" and netloc.endswith(":80"):
        netloc = netloc[:-3]
    elif scheme == "https" and netloc.endswith(":443"):
        netloc = netloc[:-4]
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, parts.query, parts.fragment))


def _strip_www(host: str) -> str:
    h = (host or "").lower().strip()
    return h[4:] if h.startswith("www.") else h


def _same_site_origin(uri_a: str, uri_b: str) -> bool:
    pa = urlsplit(uri_a)
    pb = urlsplit(uri_b)
    if not pa.netloc or not pb.netloc:
        return False
    return _strip_www(pa.netloc) == _strip_www(pb.netloc)


def _www_neutral_key(uri: str) -> str:
    parts = urlsplit(uri)
    return urlunsplit((parts.scheme.lower(), _strip_www(parts.netloc), parts.path or "/", parts.query, parts.fragment))


def _without_fragment(uri: str) -> str:
    parts = urlsplit(uri)
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))


def _as_str(val: Any) -> Optional[str]:
    if isinstance(val, str):
        s = val.strip()
        return s if s else None
    if isinstance(val, dict):
        for k in ("@value", "name", "text", "url", "@id"):
            v = val.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    return None


def _clean_question_text(q: str) -> str:
    s = re.sub(r"^\s*(?:Q\s*\d*[:.)\-]?|\d{1,2}(?:\s*[.)\-:]|\s+))\s*", "", q or "", flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s.rstrip("?.! ")


def _token_set(text: str) -> Set[str]:
    tokens = {
        tok
        for tok in re.findall(r"[a-z0-9]{3,}", (text or "").lower())
        if tok not in STOP_CONTENT_TOKENS
    }
    return tokens


def _make_finding_id(rule_id: str) -> str:
    return f"{rule_id}-{uuid4().hex[:8]}"


class SchemaGraphValidatorEngine:
    """
    Cross-Page Schema.org Integrity & Knowledge-Graph Reference Validation Engine.

    Strictly offline/deterministic over provided crawl or page DOM records:
    - Zero additional HTTP requests.
    - Separates Schema.org graph/structural rules from Google rich-result eligibility.
    - Respects single-page vs multi-page observability boundaries.
    """

    RULESET_VERSION = "schemaorg-graph-v1+google-sd-2026-11"
    GOOGLE_RULESET_VERSION = "google-structured-data-2026-11"

    # -------------------------------------------------------------------------
    # Public Entry Points
    # -------------------------------------------------------------------------

    @classmethod
    def evaluate_page(
        cls,
        url: str,
        raw_html: Optional[str],
        rendered_html: Optional[str] = None,
        on_page: Optional[OnPageEvidence] = None,
        content_ev: Optional[Any] = None,
        entity_ev: Optional[EntityEvidence] = None,
        answerability_ev: Optional[AnswerabilityEvidence] = None,
        schema_ev: Optional[SchemaEvidence] = None,
    ) -> SchemaGraphValidationEvidence:
        """Validate structured-data graph for a single page audit."""
        if on_page and getattr(on_page, "status_code", 200) >= 400:
            return SchemaGraphValidationEvidence(
                status=SchemaValidationStatus.UNAVAILABLE,
                scope="single_page",
                ruleset_version=cls.RULESET_VERSION,
                error_message=f"Target page returned HTTP {on_page.status_code}; schema validation excluded error page.",
                excluded_error_pages=[url],
                facts=[f"Page {url} excluded due to HTTP status {on_page.status_code}."],
            )

        primary_html = rendered_html or raw_html
        if not primary_html or not primary_html.strip():
            return SchemaGraphValidationEvidence(
                status=SchemaValidationStatus.UNAVAILABLE,
                scope="single_page",
                ruleset_version=cls.RULESET_VERSION,
                error_message="No HTML content available for schema graph validation.",
                facts=["Schema graph validation unavailable because HTML payload was empty."],
            )

        # Check noindex on single-page audit
        headers = getattr(on_page, "response_headers", None) if on_page else None
        meta_robots = IndexabilityEngine.parse_meta_robots(primary_html)
        x_robots = IndexabilityEngine.parse_x_robots_tag(headers)
        if any(d in IndexabilityEngine.NOINDEX_DIRECTIVES for d in meta_robots + x_robots):
            return SchemaGraphValidationEvidence(
                status=SchemaValidationStatus.INSUFFICIENT_EVIDENCE,
                scope="single_page",
                ruleset_version=cls.RULESET_VERSION,
                excluded_noindex_pages=[url],
                facts=[f"Page {url} declares noindex directive and is excluded from indexable schema expectations."],
            )

        page_inputs = [
            {
                "url": url,
                "normalized_url": UrlNormalizer.normalize_for_crawl(url) or url,
                "raw_html": raw_html or primary_html,
                "rendered_html": rendered_html,
                "on_page": on_page,
                "entity_ev": entity_ev,
            }
        ]
        return cls._validate_corpus(
            site_base_url=url,
            page_inputs=page_inputs,
            scope="single_page",
            excluded_noindex=[],
            excluded_error=[],
            crawled_urls={_without_fragment(_normalize_id_uri(url, url))},
            crawl_incomplete=False,
        )

    @classmethod
    def evaluate_site(cls, site_crawl: SiteCrawlResult) -> SchemaGraphValidationEvidence:
        """Validate cross-page Schema.org graph across an entire SiteCrawlResult."""
        if not site_crawl or not site_crawl.crawl_records:
            ev = SchemaGraphValidationEvidence(
                status=SchemaValidationStatus.UNAVAILABLE,
                scope="site",
                ruleset_version=cls.RULESET_VERSION,
                error_message="No crawl records available for site-wide schema validation.",
                facts=["Site crawl contained 0 crawl records."],
            )
            if site_crawl is not None:
                site_crawl.schema_validation_intelligence = ev
            return ev

        eligibility_map = getattr(site_crawl, "search_eligibility", None) or {}
        excluded_noindex: List[str] = []
        excluded_error: List[str] = []
        page_inputs: List[Dict[str, Any]] = []
        crawled_urls: Set[str] = set()
        seed_url = ""

        for rec in site_crawl.crawl_records:
            if not seed_url and rec.depth == 0:
                seed_url = rec.url

            # Error / non-200 / skipped / empty HTML exclusion
            is_failed_status = (
                rec.crawl_status in (CrawlStatus.FAILED, CrawlStatus.BLOCKED, CrawlStatus.SKIPPED)
                or rec.status_code != 200
                or not rec.raw_html
                or not rec.raw_html.strip()
            )
            if is_failed_status:
                excluded_error.append(rec.url)
                continue

            # Noindex exclusion (check SiteCrawlResult.search_eligibility first, then direct HTML/header fallback)
            elig_rec = eligibility_map.get(rec.normalized_url) or eligibility_map.get(rec.url)
            is_noindex = False
            if elig_rec is not None:
                if getattr(elig_rec, "indexability_status", None) == IndexabilityStatus.NOINDEX:
                    is_noindex = True
                else:
                    directives = list(getattr(elig_rec, "meta_robots_directives", []) or []) + list(
                        getattr(elig_rec, "x_robots_directives", []) or []
                    )
                    if any(str(d).lower() in IndexabilityEngine.NOINDEX_DIRECTIVES for d in directives):
                        is_noindex = True
            else:
                meta_r = IndexabilityEngine.parse_meta_robots(rec.raw_html)
                x_r = IndexabilityEngine.parse_x_robots_tag(rec.response_headers)
                if any(d in IndexabilityEngine.NOINDEX_DIRECTIVES for d in meta_r + x_r):
                    is_noindex = True

            if is_noindex:
                excluded_noindex.append(rec.url)
                continue

            norm_page_base = _without_fragment(_normalize_id_uri(rec.url, rec.url))
            crawled_urls.add(norm_page_base)
            page_inputs.append(
                {
                    "url": rec.url,
                    "normalized_url": rec.normalized_url or rec.url,
                    "raw_html": rec.raw_html,
                    "rendered_html": None,
                    "on_page": None,
                    "entity_ev": None,
                }
            )

        if not seed_url:
            seed_url = page_inputs[0]["url"] if page_inputs else site_crawl.crawl_records[0].url

        if not page_inputs:
            ev = SchemaGraphValidationEvidence(
                status=SchemaValidationStatus.INSUFFICIENT_EVIDENCE,
                scope="site",
                ruleset_version=cls.RULESET_VERSION,
                total_pages_evaluated=0,
                excluded_noindex_pages=excluded_noindex,
                excluded_error_pages=excluded_error,
                facts=[
                    f"0 indexable HTTP 200 pages available for schema validation "
                    f"({len(excluded_noindex)} noindex excluded, {len(excluded_error)} error/non-200 excluded)."
                ],
            )
            site_crawl.schema_validation_intelligence = ev
            return ev

        crawl_incomplete = (
            getattr(site_crawl, "remaining_frontier", 0) > 0
            or getattr(site_crawl, "completeness_status", "CRAWL_COMPLETE") != "CRAWL_COMPLETE"
        )

        ev = cls._validate_corpus(
            site_base_url=seed_url,
            page_inputs=page_inputs,
            scope="site",
            excluded_noindex=excluded_noindex,
            excluded_error=excluded_error,
            crawled_urls=crawled_urls,
            crawl_incomplete=crawl_incomplete,
        )
        site_crawl.schema_validation_intelligence = ev
        return ev

    # -------------------------------------------------------------------------
    # Core Corpus Graph Validation Pipeline
    # -------------------------------------------------------------------------

    @classmethod
    def _validate_corpus(
        cls,
        site_base_url: str,
        page_inputs: List[Dict[str, Any]],
        scope: str,
        excluded_noindex: List[str],
        excluded_error: List[str],
        crawled_urls: Set[str],
        crawl_incomplete: bool,
    ) -> SchemaGraphValidationEvidence:
        all_nodes: List[SchemaNodeRecord] = []
        raw_node_dicts: List[Tuple[SchemaNodeRecord, Dict[str, Any], str]] = []  # (node_rec, raw_dict, page_canonical)
        raw_refs: List[Tuple[SchemaReferenceRecord, str]] = []  # (ref_rec, page_canonical)
        malformed_errors: List[SchemaValidationFinding] = []
        missing_required: List[SchemaValidationFinding] = []
        missing_recommended: List[SchemaValidationFinding] = []
        faq_mismatches: List[FaqDomMismatchFinding] = []
        geo_date_findings: List[SchemaValidationFinding] = []
        visible_alignment_findings: List[SchemaValidationFinding] = []
        google_notices: List[GoogleRichResultNotice] = []
        schema_type_counts: Dict[str, int] = defaultdict(int)
        coverage_map: Dict[str, PageTypeSchemaCoverage] = {}
        page_soups: Dict[str, BeautifulSoup] = {}
        page_canonicals: Dict[str, str] = {}
        canonical_url_pool: Set[str] = set(crawled_urls)

        for pinfo in page_inputs:
            page_url = pinfo["url"]
            raw_html = pinfo.get("raw_html") or ""
            rendered_html = pinfo.get("rendered_html")
            on_page = pinfo.get("on_page")
            entity_ev = pinfo.get("entity_ev")

            primary_html = rendered_html or raw_html
            soup = BeautifulSoup(primary_html, "html.parser")
            page_soups[page_url] = soup

            page_canonical = cls._extract_page_canonical(soup, page_url, on_page)
            page_canonicals[page_url] = page_canonical
            canonical_url_pool.add(_without_fragment(_normalize_id_uri(page_canonical, page_canonical)))

            # Parse JSON-LD from static (and rendered if extra non-identical blocks exist)
            blocks_with_src = cls._extract_jsonld_blocks_for_page(raw_html, rendered_html, page_url, malformed_errors)

            page_node_dicts: List[Tuple[SchemaNodeRecord, Dict[str, Any]]] = []
            for block_idx, ev_source, parsed_root in blocks_with_src:
                cls._walk_jsonld_value(
                    value=parsed_root,
                    page_url=page_url,
                    page_canonical=page_canonical,
                    evidence_source=ev_source,
                    property_path=f"script[{block_idx}]",
                    parent_node_id=None,
                    parent_types=[],
                    is_ref_property=False,
                    nodes_out=page_node_dicts,
                    refs_out=raw_refs,
                    inherited_provider=False,
                )

            page_types_set: Set[str] = set()
            page_faq_nodes: List[Tuple[SchemaNodeRecord, Dict[str, Any]]] = []

            for nrec, ndict in page_node_dicts:
                all_nodes.append(nrec)
                raw_node_dicts.append((nrec, ndict, page_canonical))
                for t in nrec.schema_types:
                    schema_type_counts[t] += 1
                    page_types_set.add(t)
                if "FAQPage" in nrec.schema_types:
                    page_faq_nodes.append((nrec, ndict))

                # Profile + geo + date validation for declared node
                cls._validate_node_profile(
                    nrec=nrec,
                    ndict=ndict,
                    page_url=page_url,
                    page_canonical=page_canonical,
                    missing_required=missing_required,
                    missing_recommended=missing_recommended,
                    geo_date_findings=geo_date_findings,
                    visible_alignment_findings=visible_alignment_findings,
                    google_notices=google_notices,
                )

            # Visible vs structured alignment per page (FAQPage DOM, Brand Name, Service purpose)
            cls._validate_visible_alignment_for_page(
                page_url=page_url,
                soup=soup,
                on_page=on_page,
                entity_ev=entity_ev,
                page_node_dicts=page_node_dicts,
                page_faq_nodes=page_faq_nodes,
                faq_mismatches=faq_mismatches,
                visible_alignment_findings=visible_alignment_findings,
            )

            # Archetype coverage tracking
            archetype = cls._classify_page_archetype(page_url, soup)
            cov = coverage_map.get(archetype)
            if cov is None:
                cov = PageTypeSchemaCoverage(page_archetype=archetype)
                coverage_map[archetype] = cov
            cov.total_pages += 1
            cov.urls.append(page_url)
            if page_types_set:
                cov.pages_with_schema += 1
            for st in page_types_set:
                cov.schema_types_observed[st] = cov.schema_types_observed.get(st, 0) + 1

            has_service_type = any(t in SERVICE_TYPES or t == "ProfessionalService" for t in page_types_set)
            if has_service_type:
                cov.pages_with_service_schema += 1
            elif archetype in ("service", "consultancy") and not cls._is_hub_index_page(page_url):
                cov.pages_missing_expected_service_schema += 1
                cov.missing_expected_service_urls.append(page_url)
                missing_recommended.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("MISSING_SERVICE"),
                        rule_id="SERVICE_SCHEMA_RECOMMENDED_FOR_SERVICE_PAGE",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.MEDIUM,
                        url=page_url,
                        schema_type="Service",
                        property_path="$",
                        message=(
                            f"Page classified as '{archetype}' lacks a Service or ProfessionalService schema declaration. "
                            "Note: Service schema improves machine entity modeling; it does not directly produce a Google rich result."
                        ),
                        evidence={"page_archetype": archetype, "detected_types": sorted(page_types_set)},
                    )
                )

        # Build declared node lookup index by resolved @id (exact and www-normalized)
        nodes_by_id: Dict[str, List[Tuple[SchemaNodeRecord, Dict[str, Any]]]] = defaultdict(list)
        nodes_by_www_neutral: Dict[str, List[Tuple[SchemaNodeRecord, Dict[str, Any]]]] = defaultdict(list)
        for nrec, ndict, _ in raw_node_dicts:
            if nrec.node_id:
                nodes_by_id[nrec.node_id].append((nrec, ndict))
                nodes_by_www_neutral[_www_neutral_key(nrec.node_id)].append((nrec, ndict))

        # Cross-page @id resolution
        resolved_refs: List[SchemaReferenceRecord] = []
        dangling_refs: List[SchemaReferenceRecord] = []
        unverified_external_refs: List[SchemaReferenceRecord] = []
        indeterminate_refs: List[SchemaReferenceRecord] = []

        for rrec, page_canonical in raw_refs:
            cls._classify_reference(
                ref=rrec,
                page_canonical=page_canonical,
                site_base_url=site_base_url,
                scope=scope,
                nodes_by_id=nodes_by_id,
                nodes_by_www_neutral=nodes_by_www_neutral,
                crawled_urls=canonical_url_pool,
                crawl_incomplete=crawl_incomplete,
                resolved_out=resolved_refs,
                dangling_out=dangling_refs,
                unverified_external_out=unverified_external_refs,
                indeterminate_out=indeterminate_refs,
            )

        # Duplicate @id declarations & Cross-page @id consistency conflicts
        duplicate_defs, id_conflicts = cls._analyze_id_consistency(nodes_by_id)

        total_refs = len(resolved_refs) + len(dangling_refs) + len(unverified_external_refs) + len(indeterminate_refs)

        status = SchemaValidationStatus.SUCCESS
        if not all_nodes and malformed_errors:
            status = SchemaValidationStatus.ERROR

        facts = [
            f"Evaluated {len(page_inputs)} indexable HTTP 200 page(s) in '{scope}' mode "
            f"({len(excluded_noindex)} noindex excluded, {len(excluded_error)} error/non-200 excluded).",
            f"Constructed schema graph with {len(all_nodes)} declared node(s) across {len(schema_type_counts)} schema type(s) "
            f"and {total_refs} graph reference(s).",
            f"Reference resolution: {len(resolved_refs)} resolved, {len(dangling_refs)} dangling internal, "
            f"{len(unverified_external_refs)} unverified external/single-page, {len(indeterminate_refs)} indeterminate.",
            f"Repeated @id nodes: {len(duplicate_defs)} shared @id group(s), {len(id_conflicts)} attribute conflict/variation item(s).",
            f"Structural validation: {len(missing_required)} missing required issue(s), {len(missing_recommended)} missing recommended item(s), "
            f"{len(faq_mismatches)} FAQ DOM alignment issue(s), {len(malformed_errors)} malformed JSON-LD error(s).",
        ]

        analyses: List[str] = []
        if malformed_errors:
            analyses.append(f"{len(malformed_errors)} malformed JSON-LD script block(s) failed JSON parsing.")
        if dangling_refs:
            analyses.append(f"{len(dangling_refs)} internal @id reference(s) did not resolve to any declared graph node on the crawled site.")
        genuine_conflicts = [c for c in id_conflicts if c.classification == "GENUINE_CONFLICT"]
        if genuine_conflicts:
            analyses.append(f"{len(genuine_conflicts)} genuine cross-page entity conflict(s) detected on shared @id nodes.")
        if faq_mismatches:
            analyses.append(f"{len(faq_mismatches)} FAQPage schema vs visible DOM alignment mismatch(es) detected.")
        if unverified_external_refs and scope == "single_page":
            analyses.append(
                f"{len(unverified_external_refs)} reference(s) target external or cross-page @id URIs that cannot be verified in a single-page audit."
            )

        return SchemaGraphValidationEvidence(
            status=status,
            scope=scope,
            ruleset_version=cls.RULESET_VERSION,
            total_pages_evaluated=len(page_inputs),
            excluded_noindex_pages=excluded_noindex,
            excluded_error_pages=excluded_error,
            malformed_jsonld_errors=malformed_errors,
            total_nodes=len(all_nodes),
            total_references=total_refs,
            resolved_references=resolved_refs,
            dangling_id_refs=dangling_refs,
            unverified_external_refs=unverified_external_refs,
            indeterminate_refs=indeterminate_refs,
            duplicate_node_definitions=duplicate_defs,
            id_definition_conflicts=id_conflicts,
            missing_required_properties=missing_required,
            missing_recommended_properties=missing_recommended,
            faq_schema_dom_mismatches=faq_mismatches,
            geo_date_findings=geo_date_findings,
            visible_alignment_findings=visible_alignment_findings,
            google_rich_result_notices=google_notices,
            coverage_by_page_type=coverage_map,
            schema_type_counts=dict(sorted(schema_type_counts.items())),
            nodes=all_nodes,
            provenance="schema_validator_engine",
            facts=facts,
            analyses=analyses,
        )

    # -------------------------------------------------------------------------
    # JSON-LD Parsing & Graph Extraction
    # -------------------------------------------------------------------------

    @classmethod
    def _extract_page_canonical(
        cls,
        soup: BeautifulSoup,
        page_url: str,
        on_page: Optional[OnPageEvidence],
    ) -> str:
        raw_canon: Optional[str] = None
        if on_page and getattr(on_page, "canonical_url", None):
            raw_canon = on_page.canonical_url.strip()
        if not raw_canon and soup:
            c_tag = soup.find(
                "link",
                attrs={"rel": lambda v: v and "canonical" in (v if isinstance(v, list) else [str(v).lower()])},
            )
            if c_tag and c_tag.get("href"):
                raw_canon = str(c_tag["href"]).strip()
        if raw_canon:
            joined = urljoin(page_url, raw_canon)
            if joined.startswith(("http://", "https://")) and _same_site_origin(joined, page_url):
                return _without_fragment(_normalize_id_uri(joined, joined))
        return _without_fragment(_normalize_id_uri(page_url, page_url))

    @classmethod
    def _parse_scripts_from_html(
        cls,
        html: str,
        page_url: str,
        ev_source: str,
        malformed_out: List[SchemaValidationFinding],
    ) -> List[Tuple[int, str, str, Any]]:
        soup = BeautifulSoup(html, "html.parser")
        scripts = soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)})
        parsed: List[Tuple[int, str, str, Any]] = []
        for idx, tag in enumerate(scripts):
            raw_txt = (tag.string if tag.string is not None else tag.get_text()) or ""
            stripped = raw_txt.strip()
            if not stripped:
                malformed_out.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("JSONLD_EMPTY"),
                        rule_id="JSONLD_EMPTY_BLOCK",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.MEDIUM,
                        url=page_url,
                        schema_type="",
                        property_path=f"script[type='application/ld+json'][{idx}]",
                        message="Empty <script type='application/ld+json'> block encountered.",
                        evidence={"script_index": idx, "evidence_source": ev_source},
                    )
                )
                continue
            try:
                data = json.loads(stripped, strict=False)
            except Exception as exc:
                malformed_out.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("JSONLD_MALFORMED"),
                        rule_id="JSONLD_MALFORMED",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.CRITICAL,
                        url=page_url,
                        schema_type="",
                        property_path=f"script[type='application/ld+json'][{idx}]",
                        message=f"Malformed JSON-LD script block could not be parsed: {exc}",
                        evidence={
                            "script_index": idx,
                            "evidence_source": ev_source,
                            "error": str(exc),
                            "snippet": stripped[:240],
                        },
                    )
                )
                continue

            if not isinstance(data, (dict, list)):
                malformed_out.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("JSONLD_INVALID_ROOT"),
                        rule_id="JSONLD_INVALID_ROOT_TYPE",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.HIGH,
                        url=page_url,
                        schema_type="",
                        property_path=f"script[type='application/ld+json'][{idx}]",
                        message=f"JSON-LD block root must be a JSON object or array, got {type(data).__name__}.",
                        evidence={"script_index": idx, "evidence_source": ev_source},
                    )
                )
                continue

            compact_sig = json.dumps(data, sort_keys=True, ensure_ascii=False)
            parsed.append((idx, ev_source, compact_sig, data))
        return parsed

    @classmethod
    def _extract_jsonld_blocks_for_page(
        cls,
        raw_html: str,
        rendered_html: Optional[str],
        page_url: str,
        malformed_out: List[SchemaValidationFinding],
    ) -> List[Tuple[int, str, Any]]:
        static_blocks = cls._parse_scripts_from_html(raw_html, page_url, "json_ld_static", malformed_out)
        seen_sigs = {b[2] for b in static_blocks}
        combined: List[Tuple[int, str, Any]] = [(b[0], b[1], b[3]) for b in static_blocks]

        if rendered_html and rendered_html.strip() and rendered_html != raw_html:
            rendered_malformed: List[SchemaValidationFinding] = []
            rendered_blocks = cls._parse_scripts_from_html(rendered_html, page_url, "json_ld_rendered", rendered_malformed)
            for idx, ev_src, sig, data in rendered_blocks:
                if sig not in seen_sigs:
                    seen_sigs.add(sig)
                    combined.append((idx, ev_src, data))
            # Only append malformed rendered errors if not already recorded statically
            existing_snippets = {f.evidence.get("snippet") for f in malformed_out}
            for mf in rendered_malformed:
                if mf.evidence.get("snippet") not in existing_snippets:
                    malformed_out.append(mf)

        return combined

    @classmethod
    def _is_reference_stub(cls, obj: Dict[str, Any]) -> bool:
        """
        Return True when a dict acts strictly as an @id reference pointer
        (e.g. {"@id": "https://example.com/#org"}) rather than an entity declaration.
        """
        if "@id" not in obj or "@type" in obj:
            return False
        meaningful_keys = {k for k in obj.keys() if k not in ("@id", "@context")}
        return len(meaningful_keys) == 0

    @classmethod
    def _summarize_node_properties(cls, ndict: Dict[str, Any]) -> Dict[str, Any]:
        summary: Dict[str, Any] = {}
        for key in ("name", "legalName", "url", "telephone", "email", "taxID", "datePublished", "dateModified", "foundingDate"):
            val = _as_str(ndict.get(key))
            if val:
                summary[key] = val

        # Extract GSTIN / Udyam / identifiers
        ident = ndict.get("identifier")
        if ident:
            ident_vals: List[str] = []
            for item in (ident if isinstance(ident, list) else [ident]):
                if isinstance(item, dict):
                    label = _as_str(item.get("propertyID") or item.get("name"))
                    val = _as_str(item.get("value"))
                    if val:
                        ident_vals.append(f"{label}:{val}" if label else val)
                else:
                    val = _as_str(item)
                    if val:
                        ident_vals.append(val)
            if ident_vals:
                summary["identifiers"] = ident_vals

        addr = ndict.get("address")
        if isinstance(addr, dict):
            for ak in ("streetAddress", "addressLocality", "addressRegion", "postalCode", "addressCountry"):
                av = _as_str(addr.get(ak))
                if av:
                    summary[ak] = av
        elif isinstance(addr, str) and addr.strip():
            summary["streetAddress"] = addr.strip()

        geo = ndict.get("geo")
        if isinstance(geo, dict):
            if geo.get("latitude") is not None:
                summary["latitude"] = str(geo.get("latitude")).strip()
            if geo.get("longitude") is not None:
                summary["longitude"] = str(geo.get("longitude")).strip()

        po = ndict.get("parentOrganization")
        if isinstance(po, dict) and po.get("@id"):
            summary["parentOrganization"] = str(po["@id"]).strip()
        elif isinstance(po, str) and po.strip():
            summary["parentOrganization"] = po.strip()

        if ndict.get("areaServed") is not None:
            summary["areaServed"] = cls._summarize_area_served(ndict["areaServed"])

        return summary

    @classmethod
    def _summarize_area_served(cls, val: Any) -> List[str]:
        items = val if isinstance(val, list) else [val]
        out: List[str] = []
        for entry in items:
            s = _as_str(entry)
            if s:
                out.append(s)
        return out

    @classmethod
    def _walk_jsonld_value(
        cls,
        value: Any,
        page_url: str,
        page_canonical: str,
        evidence_source: str,
        property_path: str,
        parent_node_id: Optional[str],
        parent_types: List[str],
        is_ref_property: bool,
        nodes_out: List[Tuple[SchemaNodeRecord, Dict[str, Any]]],
        refs_out: List[Tuple[SchemaReferenceRecord, str]],
        inherited_provider: bool = False,
    ) -> None:
        if isinstance(value, list):
            for idx, item in enumerate(value):
                cls._walk_jsonld_value(
                    value=item,
                    page_url=page_url,
                    page_canonical=page_canonical,
                    evidence_source=evidence_source,
                    property_path=f"{property_path}[{idx}]",
                    parent_node_id=parent_node_id,
                    parent_types=parent_types,
                    is_ref_property=is_ref_property,
                    nodes_out=nodes_out,
                    refs_out=refs_out,
                    inherited_provider=inherited_provider,
                )
            return

        if isinstance(value, str):
            s = value.strip()
            if is_ref_property and s and (s.startswith("#") or s.startswith("/") or s.startswith("http://") or s.startswith("https://")):
                # String @id reference on explicit ref edge properties (e.g. mainEntityOfPage / provider: "#org")
                prop_name = property_path.split(".")[-1].split("[")[0]
                if prop_name in ("provider", "parentOrganization", "subOrganization", "department", "isPartOf", "publisher", "mainEntity", "mainEntityOfPage") and (
                    s.startswith("#") or "#" in s or prop_name == "mainEntityOfPage"
                ):
                    resolved = _normalize_id_uri(s, page_canonical)
                    refs_out.append((
                        SchemaReferenceRecord(
                            source_url=page_url,
                            source_node_id=parent_node_id,
                            schema_type=parent_types[0] if parent_types else "",
                            property_path=property_path,
                            original_ref=s,
                            resolved_ref=resolved,
                            resolution_status=SchemaReferenceResolutionStatus.INDETERMINATE,
                            evidence_source=evidence_source,
                        ),
                        page_canonical,
                    ))
            return

        if not isinstance(value, dict):
            return

        # Handle top-level @graph wrapper without @type
        if "@graph" in value and isinstance(value["@graph"], list) and "@type" not in value:
            for g_idx, g_item in enumerate(value["@graph"]):
                cls._walk_jsonld_value(
                    value=g_item,
                    page_url=page_url,
                    page_canonical=page_canonical,
                    evidence_source=evidence_source,
                    property_path=f"{property_path}.@graph[{g_idx}]",
                    parent_node_id=parent_node_id,
                    parent_types=parent_types,
                    is_ref_property=False,
                    nodes_out=nodes_out,
                    refs_out=refs_out,
                )
            return

        # Case 1: Reference stub dict {"@id": "..."} inside a property
        if cls._is_reference_stub(value):
            orig = str(value["@id"]).strip()
            if orig:
                resolved = _normalize_id_uri(orig, page_canonical)
                refs_out.append((
                    SchemaReferenceRecord(
                        source_url=page_url,
                        source_node_id=parent_node_id,
                        schema_type=parent_types[0] if parent_types else "",
                        property_path=property_path,
                        original_ref=orig,
                        resolved_ref=resolved,
                        resolution_status=SchemaReferenceResolutionStatus.INDETERMINATE,
                        evidence_source=evidence_source,
                    ),
                    page_canonical,
                ))
            return

        # Case 2: Entity declaration node (has @type, or defining properties with @id)
        node_types = _extract_types(value)
        orig_id = value.get("@id")
        orig_id_str = str(orig_id).strip() if isinstance(orig_id, str) and orig_id.strip() else None
        resolved_id = _normalize_id_uri(orig_id_str, page_canonical) if orig_id_str else None

        # If embedded inside a parent's reference property AND also declares an @id + @type, record the edge too
        if is_ref_property and resolved_id and parent_node_id != resolved_id:
            refs_out.append((
                SchemaReferenceRecord(
                    source_url=page_url,
                    source_node_id=parent_node_id,
                    schema_type=parent_types[0] if parent_types else "",
                    property_path=property_path,
                    original_ref=orig_id_str or resolved_id,
                    resolved_ref=resolved_id,
                    resolution_status=SchemaReferenceResolutionStatus.INDETERMINATE,
                    evidence_source=evidence_source,
                ),
                page_canonical,
            ))

        current_parent_id = parent_node_id
        current_parent_types = parent_types
        provides_to_children = inherited_provider or bool(value.get("provider")) or any(
            t in ORGANIZATION_TYPES or t in LOCAL_BUSINESS_TYPES for t in node_types
        )
        if node_types or resolved_id:
            summ = cls._summarize_node_properties(value)
            if inherited_provider:
                summ["inherited_provider"] = True
            nrec = SchemaNodeRecord(
                node_id=resolved_id,
                original_id=orig_id_str,
                schema_types=node_types,
                source_url=page_url,
                canonical_url=page_canonical,
                property_path=property_path,
                evidence_source=evidence_source,
                name=_as_str(value.get("name") or value.get("legalName")),
                summary_properties=summ,
            )
            nodes_out.append((nrec, value))
            current_parent_id = resolved_id or parent_node_id
            current_parent_types = node_types or parent_types

        # Recurse into child properties
        for key, child_val in value.items():
            if key in ("@context", "@id", "@type"):
                continue
            child_path = f"{property_path}.{key}"
            is_child_ref = key in GRAPH_REFERENCE_PROPERTIES or key in ("itemListElement", "hasPart")
            child_inherited = inherited_provider or (
                provides_to_children and key in ("hasOfferCatalog", "makesOffer", "offers", "itemOffered", "itemListElement")
            )
            if isinstance(child_val, (dict, list, str)):
                cls._walk_jsonld_value(
                    value=child_val,
                    page_url=page_url,
                    page_canonical=page_canonical,
                    evidence_source=evidence_source,
                    property_path=child_path,
                    parent_node_id=current_parent_id,
                    parent_types=current_parent_types,
                    is_ref_property=is_child_ref,
                    nodes_out=nodes_out,
                    refs_out=refs_out,
                    inherited_provider=child_inherited,
                )

    # -------------------------------------------------------------------------
    # Reference Resolution
    # -------------------------------------------------------------------------

    @classmethod
    def _classify_reference(
        cls,
        ref: SchemaReferenceRecord,
        page_canonical: str,
        site_base_url: str,
        scope: str,
        nodes_by_id: Dict[str, List[Tuple[SchemaNodeRecord, Dict[str, Any]]]],
        nodes_by_www_neutral: Dict[str, List[Tuple[SchemaNodeRecord, Dict[str, Any]]]],
        crawled_urls: Set[str],
        crawl_incomplete: bool,
        resolved_out: List[SchemaReferenceRecord],
        dangling_out: List[SchemaReferenceRecord],
        unverified_external_out: List[SchemaReferenceRecord],
        indeterminate_out: List[SchemaReferenceRecord],
    ) -> None:
        target = ref.resolved_ref
        if not target:
            ref.resolution_status = SchemaReferenceResolutionStatus.INDETERMINATE
            ref.note = "Reference target could not be normalized to a URI."
            indeterminate_out.append(ref)
            return

        # 1. Exact @id match in declared graph nodes
        matched = nodes_by_id.get(target)
        if matched:
            ref.resolution_status = SchemaReferenceResolutionStatus.RESOLVED
            ref.target_types = sorted({t for n, _ in matched for t in n.schema_types})
            ref.note = f"Resolved to declared node across {len({n.source_url for n, _ in matched})} page(s)."
            resolved_out.append(ref)
            return

        # 2. www/non-www variant match on same origin
        matched_neutral = nodes_by_www_neutral.get(_www_neutral_key(target))
        if matched_neutral:
            ref.resolution_status = SchemaReferenceResolutionStatus.RESOLVED
            ref.target_types = sorted({t for n, _ in matched_neutral for t in n.schema_types})
            ref.note = "Resolved via host www-normalized @id lookup."
            resolved_out.append(ref)
            return

        # 3. Bare page canonical URL without #fragment on mainEntityOfPage matching a crawled 200 page
        parsed_target = urlsplit(target)
        if not parsed_target.fragment:
            base_target = _without_fragment(target)
            if base_target in crawled_urls or _www_neutral_key(base_target) in {_www_neutral_key(u) for u in crawled_urls}:
                ref.resolution_status = SchemaReferenceResolutionStatus.RESOLVED
                ref.note = "Resolved to crawled HTTP 200 page URL."
                resolved_out.append(ref)
                return

        # 4. Unmatched target: separate external domain vs single-page cross-page vs internal dangling
        is_internal = _same_site_origin(target, site_base_url)
        if not is_internal:
            if scope == "single_page":
                ref.resolution_status = SchemaReferenceResolutionStatus.EXTERNAL_REF_UNVERIFIED_IN_SINGLE_PAGE
                ref.note = "External @id reference cannot be fetched or verified in single-page audit."
            else:
                ref.resolution_status = SchemaReferenceResolutionStatus.EXTERNAL_REF_UNVERIFIED
                ref.note = "Reference targets external domain outside crawled site scope."
            unverified_external_out.append(ref)
            return

        # Internal reference that did not match any declared @id
        target_doc = _without_fragment(target)
        current_doc = _without_fragment(page_canonical)

        if scope == "single_page":
            # In single-page mode, only same-document fragment refs can be definitively known as dangling;
            # references targeting other internal pages (e.g. homepage #organization from a service page)
            # MUST remain unverified rather than falsely marked dangling.
            if _www_neutral_key(target_doc) != _www_neutral_key(current_doc):
                ref.resolution_status = SchemaReferenceResolutionStatus.EXTERNAL_REF_UNVERIFIED_IN_SINGLE_PAGE
                ref.note = (
                    "Cross-page internal @id points to another site URL not fetched in single-page mode "
                    "(EXTERNAL_REF_UNVERIFIED_IN_SINGLE_PAGE)."
                )
                unverified_external_out.append(ref)
            else:
                ref.resolution_status = SchemaReferenceResolutionStatus.DANGLING_INTERNAL_REF
                ref.note = f"No node declaring @id '{target}' was found on {page_canonical}."
                dangling_out.append(ref)
            return

        # Site-crawl mode: if target document itself wasn't crawled AND crawl was truncated, mark indeterminate
        crawled_neutral = {_www_neutral_key(u) for u in crawled_urls}
        if crawl_incomplete and _www_neutral_key(target_doc) not in crawled_neutral:
            ref.resolution_status = SchemaReferenceResolutionStatus.INDETERMINATE
            ref.note = f"Target internal document {target_doc} was not crawled before crawl limit; resolution indeterminate."
            indeterminate_out.append(ref)
            return

        ref.resolution_status = SchemaReferenceResolutionStatus.DANGLING_INTERNAL_REF
        ref.note = f"Internal @id '{target}' does not resolve to any declared Schema.org node across {len(crawled_urls)} crawled page(s)."
        dangling_out.append(ref)

    # -------------------------------------------------------------------------
    # Node Profile, Geo, Date, and Google Rich-Result Validation
    # -------------------------------------------------------------------------

    @classmethod
    def _validate_node_profile(
        cls,
        nrec: SchemaNodeRecord,
        ndict: Dict[str, Any],
        page_url: str,
        page_canonical: str,
        missing_required: List[SchemaValidationFinding],
        missing_recommended: List[SchemaValidationFinding],
        geo_date_findings: List[SchemaValidationFinding],
        visible_alignment_findings: List[SchemaValidationFinding],
        google_notices: List[GoogleRichResultNotice],
    ) -> None:
        types = nrec.schema_types
        if not types:
            return
        primary_type = types[0]
        base_path = nrec.property_path

        # 1. Google structured-data boundary notices (kept separate from Schema.org validity)
        for t in types:
            if t in DEPRECATED_OR_RESTRICTED_SCHEMAS:
                google_notices.append(
                    GoogleRichResultNotice(
                        rule_set_version=cls.GOOGLE_RULESET_VERSION,
                        url=page_url,
                        schema_type=t,
                        eligibility_status="RESTRICTED_OR_DEPRECATED",
                        severity=SchemaValidationSeverity.INFO,
                        property_path=base_path,
                        message=f"Google Rich Results Notice ({t}): {DEPRECATED_OR_RESTRICTED_SCHEMAS[t]}",
                        evidence={"ruleset_version": cls.GOOGLE_RULESET_VERSION},
                    )
                )
            elif t in ACTIVE_RICH_RESULT_SCHEMAS:
                google_notices.append(
                    GoogleRichResultNotice(
                        rule_set_version=cls.GOOGLE_RULESET_VERSION,
                        url=page_url,
                        schema_type=t,
                        eligibility_status="ELIGIBLE",
                        severity=SchemaValidationSeverity.INFO,
                        property_path=base_path,
                        message=f"Schema type '{t}' belongs to supported Google Search structured data ({ACTIVE_RICH_RESULT_SCHEMAS[t]}).",
                        evidence={"ruleset_version": cls.GOOGLE_RULESET_VERSION},
                    )
                )
            elif t in SERVICE_TYPES:
                google_notices.append(
                    GoogleRichResultNotice(
                        rule_set_version=cls.GOOGLE_RULESET_VERSION,
                        url=page_url,
                        schema_type=t,
                        eligibility_status="NOT_APPLICABLE_FOR_RICH_RESULT",
                        severity=SchemaValidationSeverity.INFO,
                        property_path=base_path,
                        message="Schema.org 'Service' provides semantic clarity but does not unlock a dedicated Google rich result.",
                        evidence={"ruleset_version": cls.GOOGLE_RULESET_VERSION},
                    )
                )

        # 2. Organization checks
        if any(t in ORGANIZATION_TYPES for t in types) and not any(t in LOCAL_BUSINESS_TYPES for t in types):
            if not _as_str(ndict.get("name") or ndict.get("legalName")):
                missing_required.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("ORG_NAME"),
                        rule_id="ORG_MISSING_NAME",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.HIGH,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=f"{base_path}.name",
                        node_id=nrec.node_id,
                        message="Organization schema node is missing a 'name' (or 'legalName') property.",
                        evidence={"node_id": nrec.node_id},
                    )
                )
            if not _as_str(ndict.get("url")):
                missing_recommended.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("ORG_URL"),
                        rule_id="ORG_RECOMMENDED_URL",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.LOW,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=f"{base_path}.url",
                        node_id=nrec.node_id,
                        message="Organization schema recommends specifying canonical 'url'.",
                        evidence={"node_id": nrec.node_id},
                    )
                )
            if not nrec.node_id:
                missing_recommended.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("ORG_ID"),
                        rule_id="ORG_RECOMMENDED_ID",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.LOW,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=f"{base_path}.@id",
                        node_id=None,
                        message="Organization schema recommends an explicit '@id' URI for cross-page graph linking.",
                        evidence={"name": nrec.name},
                    )
                )
            if not (ndict.get("telephone") or ndict.get("email") or ndict.get("contactPoint")):
                missing_recommended.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("ORG_CONTACT"),
                        rule_id="ORG_RECOMMENDED_CONTACT",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.LOW,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=f"{base_path}.contactPoint",
                        node_id=nrec.node_id,
                        message="Organization schema recommends telephone, email, or contactPoint.",
                        evidence={"node_id": nrec.node_id},
                    )
                )

        # 3. LocalBusiness checks
        if any(t in LOCAL_BUSINESS_TYPES for t in types):
            if not _as_str(ndict.get("name") or ndict.get("legalName")):
                missing_required.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("LB_NAME"),
                        rule_id="LOCAL_BUSINESS_MISSING_NAME",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.HIGH,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=f"{base_path}.name",
                        node_id=nrec.node_id,
                        message=f"{primary_type} schema node is missing required 'name'.",
                        evidence={"node_id": nrec.node_id},
                    )
                )
            addr = ndict.get("address")
            if not addr:
                missing_required.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("LB_ADDR"),
                        rule_id="LOCAL_BUSINESS_MISSING_ADDRESS",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.HIGH,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=f"{base_path}.address",
                        node_id=nrec.node_id,
                        message=f"{primary_type} schema node is missing 'address'.",
                        evidence={"node_id": nrec.node_id},
                    )
                )
            elif isinstance(addr, dict):
                if not (_as_str(addr.get("streetAddress")) or _as_str(addr.get("addressLocality"))):
                    missing_required.append(
                        SchemaValidationFinding(
                            finding_id=_make_finding_id("LB_ADDR_FIELDS"),
                            rule_id="POSTAL_ADDRESS_INCOMPLETE",
                            dimension="SCHEMA_ORG_STRUCTURE",
                            severity=SchemaValidationSeverity.MEDIUM,
                            url=page_url,
                            schema_type=primary_type,
                            property_path=f"{base_path}.address",
                            node_id=nrec.node_id,
                            message="PostalAddress lacks both streetAddress and addressLocality.",
                            evidence={"address": addr},
                        )
                    )
                if not _as_str(addr.get("addressCountry")):
                    missing_recommended.append(
                        SchemaValidationFinding(
                            finding_id=_make_finding_id("LB_COUNTRY"),
                            rule_id="POSTAL_ADDRESS_RECOMMENDED_COUNTRY",
                            dimension="SCHEMA_ORG_STRUCTURE",
                            severity=SchemaValidationSeverity.LOW,
                            url=page_url,
                            schema_type=primary_type,
                            property_path=f"{base_path}.address.addressCountry",
                            node_id=nrec.node_id,
                            message="PostalAddress recommends specifying ISO-3166-1 alpha-2 'addressCountry'.",
                            evidence={},
                        )
                    )
            if not _as_str(ndict.get("telephone")):
                missing_recommended.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("LB_TEL"),
                        rule_id="LOCAL_BUSINESS_RECOMMENDED_TELEPHONE",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.LOW,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=f"{base_path}.telephone",
                        node_id=nrec.node_id,
                        message=f"{primary_type} schema recommends specifying 'telephone'.",
                        evidence={"node_id": nrec.node_id},
                    )
                )
            if not ndict.get("geo"):
                missing_recommended.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("LB_GEO"),
                        rule_id="LOCAL_BUSINESS_RECOMMENDED_GEO",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.LOW,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=f"{base_path}.geo",
                        node_id=nrec.node_id,
                        message=f"{primary_type} schema recommends GeoCoordinates ('geo').",
                        evidence={"node_id": nrec.node_id},
                    )
                )

        # 4. Service checks
        if any(t in SERVICE_TYPES for t in types):
            if not _as_str(ndict.get("name") or ndict.get("serviceType")):
                missing_required.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("SVC_NAME"),
                        rule_id="SERVICE_MISSING_NAME",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.HIGH,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=f"{base_path}.name",
                        node_id=nrec.node_id,
                        message="Service schema node is missing 'name' (or 'serviceType').",
                        evidence={"node_id": nrec.node_id},
                    )
                )
            has_provider = bool(ndict.get("provider") or nrec.summary_properties.get("inherited_provider"))
            if not has_provider:
                missing_required.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("SVC_PROVIDER"),
                        rule_id="SERVICE_MISSING_PROVIDER",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.HIGH,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=f"{base_path}.provider",
                        node_id=nrec.node_id,
                        message="Service schema node is missing 'provider' linking to Organization/LocalBusiness.",
                        evidence={"name": _as_str(ndict.get("name"))},
                    )
                )
            if not ndict.get("areaServed") and not nrec.summary_properties.get("inherited_provider"):
                missing_recommended.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("SVC_AREA"),
                        rule_id="SERVICE_RECOMMENDED_AREA_SERVED",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.LOW,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=f"{base_path}.areaServed",
                        node_id=nrec.node_id,
                        message="Service schema recommends declaring 'areaServed' scope.",
                        evidence={"name": _as_str(ndict.get("name"))},
                    )
                )

        # 5. BreadcrumbList checks
        if "BreadcrumbList" in types:
            cls._validate_breadcrumb(ndict, page_url, base_path, nrec.node_id, missing_required)

        # 6. FAQPage checks
        if "FAQPage" in types:
            cls._validate_faqpage_structure(ndict, page_url, base_path, nrec.node_id, missing_required)

        # 7. Person checks
        if "Person" in types:
            has_person_name = bool(
                _as_str(ndict.get("name"))
                or (_as_str(ndict.get("givenName")) or _as_str(ndict.get("familyName")))
            )
            if not has_person_name:
                missing_required.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("PERSON_NAME"),
                        rule_id="PERSON_MISSING_NAME",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.HIGH,
                        url=page_url,
                        schema_type="Person",
                        property_path=f"{base_path}.name",
                        node_id=nrec.node_id,
                        message="Person schema node is missing 'name'.",
                        evidence={},
                    )
                )
            if not (_as_str(ndict.get("url")) or ndict.get("sameAs")):
                missing_recommended.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("PERSON_URL"),
                        rule_id="PERSON_RECOMMENDED_URL_OR_SAMEAS",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.INFO,
                        url=page_url,
                        schema_type="Person",
                        property_path=f"{base_path}.url",
                        node_id=nrec.node_id,
                        message="Person schema recommends 'url' or verified 'sameAs' profile when applicable.",
                        evidence={},
                    )
                )

        # 8. WebPage URL vs Canonical alignment check
        if any(t in WEBPAGE_TYPES for t in types):
            wp_url = _as_str(ndict.get("url"))
            if wp_url and wp_url.startswith(("http://", "https://")):
                norm_wp = _without_fragment(_normalize_id_uri(wp_url, page_canonical))
                if _www_neutral_key(norm_wp) != _www_neutral_key(page_canonical):
                    visible_alignment_findings.append(
                        SchemaValidationFinding(
                            finding_id=_make_finding_id("WEBPAGE_URL"),
                            rule_id="WEBPAGE_URL_CANONICAL_MISMATCH",
                            dimension="VISIBLE_ALIGNMENT",
                            severity=SchemaValidationSeverity.MEDIUM,
                            url=page_url,
                            schema_type=primary_type,
                            property_path=f"{base_path}.url",
                            node_id=nrec.node_id,
                            message=f"{primary_type}.url '{norm_wp}' differs from page canonical URL '{page_canonical}'.",
                            evidence={"schema_url": norm_wp, "canonical_url": page_canonical},
                        )
                    )

        # 9. Geo coordinates, ISO country codes, and ISO-8601 date validation
        cls._validate_geo_and_dates(ndict, primary_type, page_url, base_path, nrec.node_id, geo_date_findings)

    @classmethod
    def _validate_breadcrumb(
        cls,
        ndict: Dict[str, Any],
        page_url: str,
        base_path: str,
        node_id: Optional[str],
        missing_required: List[SchemaValidationFinding],
    ) -> None:
        raw_items = ndict.get("itemListElement")
        items = raw_items if isinstance(raw_items, list) else ([raw_items] if isinstance(raw_items, dict) else [])
        if not items:
            missing_required.append(
                SchemaValidationFinding(
                    finding_id=_make_finding_id("BC_EMPTY"),
                    rule_id="BREADCRUMB_EMPTY_LIST",
                    dimension="SCHEMA_ORG_STRUCTURE",
                    severity=SchemaValidationSeverity.HIGH,
                    url=page_url,
                    schema_type="BreadcrumbList",
                    property_path=f"{base_path}.itemListElement",
                    node_id=node_id,
                    message="BreadcrumbList declares empty or missing 'itemListElement'.",
                    evidence={},
                )
            )
            return

        positions: List[int] = []
        for idx, entry in enumerate(items):
            if not isinstance(entry, dict):
                missing_required.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("BC_ITEM"),
                        rule_id="BREADCRUMB_INVALID_LIST_ITEM",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.HIGH,
                        url=page_url,
                        schema_type="BreadcrumbList",
                        property_path=f"{base_path}.itemListElement[{idx}]",
                        node_id=node_id,
                        message=f"BreadcrumbList element at index {idx} is not a ListItem object.",
                        evidence={"index": idx},
                    )
                )
                continue

            raw_pos = entry.get("position")
            if raw_pos is None or (isinstance(raw_pos, str) and not raw_pos.strip()):
                missing_required.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("BC_POS_MISS"),
                        rule_id="BREADCRUMB_POSITION_MISSING",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.HIGH,
                        url=page_url,
                        schema_type="BreadcrumbList",
                        property_path=f"{base_path}.itemListElement[{idx}].position",
                        node_id=node_id,
                        message=f"BreadcrumbList item at index {idx} is missing 'position'.",
                        evidence={"index": idx},
                    )
                )
            else:
                try:
                    pos_int = int(raw_pos)
                    positions.append(pos_int)
                except (TypeError, ValueError):
                    missing_required.append(
                        SchemaValidationFinding(
                            finding_id=_make_finding_id("BC_POS_INT"),
                            rule_id="BREADCRUMB_POSITION_NOT_INTEGER",
                            dimension="SCHEMA_ORG_STRUCTURE",
                            severity=SchemaValidationSeverity.HIGH,
                            url=page_url,
                            schema_type="BreadcrumbList",
                            property_path=f"{base_path}.itemListElement[{idx}].position",
                            node_id=node_id,
                            message=f"BreadcrumbList position '{raw_pos}' is not a valid integer.",
                            evidence={"index": idx, "position": raw_pos},
                        )
                    )

            # Check item URL (optional on final breadcrumb item per Google/Schema.org spec)
            is_last = idx == len(items) - 1
            item_val = entry.get("item")
            item_url: Optional[str] = None
            if isinstance(item_val, str):
                item_url = item_val.strip()
            elif isinstance(item_val, dict):
                item_url = _as_str(item_val.get("@id") or item_val.get("url"))

            if not item_url and not is_last:
                missing_required.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("BC_ITEM_URL"),
                        rule_id="BREADCRUMB_ITEM_URL_MISSING",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.HIGH,
                        url=page_url,
                        schema_type="BreadcrumbList",
                        property_path=f"{base_path}.itemListElement[{idx}].item",
                        node_id=node_id,
                        message=f"Non-terminal BreadcrumbList item at index {idx} lacks an 'item' URL.",
                        evidence={"index": idx, "name": entry.get("name")},
                    )
                )
            elif item_url and not item_url.startswith(("http://", "https://", "/")):
                missing_required.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("BC_ITEM_BAD_URL"),
                        rule_id="BREADCRUMB_ITEM_URL_INVALID",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.HIGH,
                        url=page_url,
                        schema_type="BreadcrumbList",
                        property_path=f"{base_path}.itemListElement[{idx}].item",
                        node_id=node_id,
                        message=f"BreadcrumbList item URL '{item_url}' is not a valid HTTP(S) or root-relative URL.",
                        evidence={"index": idx, "item_url": item_url},
                    )
                )

            if not _as_str(entry.get("name")) and not (isinstance(item_val, dict) and _as_str(item_val.get("name"))):
                missing_required.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("BC_NAME"),
                        rule_id="BREADCRUMB_ITEM_NAME_MISSING",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.MEDIUM,
                        url=page_url,
                        schema_type="BreadcrumbList",
                        property_path=f"{base_path}.itemListElement[{idx}].name",
                        node_id=node_id,
                        message=f"BreadcrumbList item at index {idx} lacks a 'name'.",
                        evidence={"index": idx},
                    )
                )

        if positions:
            expected = list(range(1, len(items) + 1))
            if positions != expected:
                missing_required.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("BC_SEQ"),
                        rule_id="BREADCRUMB_POSITION_SEQUENCE_INVALID",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.HIGH,
                        url=page_url,
                        schema_type="BreadcrumbList",
                        property_path=f"{base_path}.itemListElement[*].position",
                        node_id=node_id,
                        message=f"BreadcrumbList positions {positions} are not sequential 1-based integers {expected}.",
                        evidence={"observed_positions": positions, "expected_positions": expected},
                    )
                )

    @classmethod
    def _validate_faqpage_structure(
        cls,
        ndict: Dict[str, Any],
        page_url: str,
        base_path: str,
        node_id: Optional[str],
        missing_required: List[SchemaValidationFinding],
    ) -> None:
        raw_q = ndict.get("mainEntity")
        q_list = raw_q if isinstance(raw_q, list) else ([raw_q] if isinstance(raw_q, dict) else [])
        if not q_list:
            missing_required.append(
                SchemaValidationFinding(
                    finding_id=_make_finding_id("FAQ_EMPTY"),
                    rule_id="FAQPAGE_EMPTY_MAIN_ENTITY",
                    dimension="SCHEMA_ORG_STRUCTURE",
                    severity=SchemaValidationSeverity.HIGH,
                    url=page_url,
                    schema_type="FAQPage",
                    property_path=f"{base_path}.mainEntity",
                    node_id=node_id,
                    message="FAQPage schema declares empty or missing 'mainEntity' Questions.",
                    evidence={},
                )
            )
            return

        for idx, q in enumerate(q_list):
            if not isinstance(q, dict):
                continue
            q_name = _as_str(q.get("name"))
            ans = q.get("acceptedAnswer")
            ans_text = _as_str(ans.get("text")) if isinstance(ans, dict) else _as_str(ans)
            if not q_name:
                missing_required.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("FAQ_QNAME"),
                        rule_id="FAQ_QUESTION_MISSING_NAME",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.HIGH,
                        url=page_url,
                        schema_type="FAQPage",
                        property_path=f"{base_path}.mainEntity[{idx}].name",
                        node_id=node_id,
                        message=f"FAQPage Question at index {idx} is missing question text ('name').",
                        evidence={"index": idx},
                    )
                )
            if not ans or not ans_text:
                missing_required.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("FAQ_ANS"),
                        rule_id="FAQ_QUESTION_MISSING_ANSWER",
                        dimension="SCHEMA_ORG_STRUCTURE",
                        severity=SchemaValidationSeverity.HIGH,
                        url=page_url,
                        schema_type="FAQPage",
                        property_path=f"{base_path}.mainEntity[{idx}].acceptedAnswer",
                        node_id=node_id,
                        message=f"FAQPage Question '{(q_name or '')[:60]}' lacks acceptedAnswer.text.",
                        evidence={"index": idx, "question": q_name},
                    )
                )

    @classmethod
    def _validate_geo_and_dates(
        cls,
        ndict: Dict[str, Any],
        primary_type: str,
        page_url: str,
        base_path: str,
        node_id: Optional[str],
        geo_date_findings: List[SchemaValidationFinding],
    ) -> None:
        # 1. GeoCoordinates validation
        geo = ndict.get("geo") if "geo" in ndict else (ndict if "GeoCoordinates" in _extract_types(ndict) else None)
        if isinstance(geo, dict):
            lat_raw = geo.get("latitude")
            lon_raw = geo.get("longitude")
            geo_path = base_path if "GeoCoordinates" in _extract_types(ndict) else f"{base_path}.geo"
            if lat_raw is not None or lon_raw is not None:
                try:
                    lat_f = float(lat_raw)
                    lon_f = float(lon_raw)
                    if not (-90.0 <= lat_f <= 90.0) or not (-180.0 <= lon_f <= 180.0):
                        geo_date_findings.append(
                            SchemaValidationFinding(
                                finding_id=_make_finding_id("GEO_BOUNDS"),
                                rule_id="GEO_COORDINATES_OUT_OF_RANGE",
                                dimension="GEO_DATE_VALIDATION",
                                severity=SchemaValidationSeverity.HIGH,
                                url=page_url,
                                schema_type=primary_type,
                                property_path=geo_path,
                                node_id=node_id,
                                message=f"GeoCoordinates out of valid WGS84 range (lat={lat_raw}, lon={lon_raw}).",
                                evidence={"latitude": lat_raw, "longitude": lon_raw},
                            )
                        )
                except (TypeError, ValueError):
                    geo_date_findings.append(
                        SchemaValidationFinding(
                            finding_id=_make_finding_id("GEO_PARSE"),
                            rule_id="GEO_COORDINATES_INVALID",
                            dimension="GEO_DATE_VALIDATION",
                            severity=SchemaValidationSeverity.HIGH,
                            url=page_url,
                            schema_type=primary_type,
                            property_path=geo_path,
                            node_id=node_id,
                            message=f"GeoCoordinates are not numeric (lat={lat_raw!r}, lon={lon_raw!r}).",
                            evidence={"latitude": str(lat_raw), "longitude": str(lon_raw)},
                        )
                    )

        # 2. Country validation on PostalAddress.addressCountry or Country nodes
        country_checks: List[Tuple[str, Any]] = []
        addr = ndict.get("address")
        if isinstance(addr, dict) and addr.get("addressCountry") is not None:
            country_checks.append((f"{base_path}.address.addressCountry", addr.get("addressCountry")))
        if ndict.get("addressCountry") is not None:
            country_checks.append((f"{base_path}.addressCountry", ndict.get("addressCountry")))

        for cpath, cval in country_checks:
            cstr = _as_str(cval)
            if not cstr:
                continue
            if cstr in ISO_3166_ALPHA2_CODES:
                continue
            if len(cstr) == 2 and cstr.upper() in ISO_3166_ALPHA2_CODES:
                geo_date_findings.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("COUNTRY_CASE"),
                        rule_id="COUNTRY_CODE_LOWERCASE",
                        dimension="GEO_DATE_VALIDATION",
                        severity=SchemaValidationSeverity.WARNING,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=cpath,
                        node_id=node_id,
                        message=f"addressCountry '{cstr}' should use uppercase ISO 3166-1 alpha-2 format ('{cstr.upper()}').",
                        evidence={"value": cstr, "recommended": cstr.upper()},
                    )
                )
            elif cstr.lower() in COMMON_COUNTRY_NAME_MAP:
                geo_date_findings.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("COUNTRY_ISO"),
                        rule_id="COUNTRY_CODE_NON_ISO_ALPHA2",
                        dimension="GEO_DATE_VALIDATION",
                        severity=SchemaValidationSeverity.INFO,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=cpath,
                        node_id=node_id,
                        message=f"addressCountry '{cstr}' uses country name; ISO 3166-1 alpha-2 code '{COMMON_COUNTRY_NAME_MAP[cstr.lower()]}' is preferred.",
                        evidence={"value": cstr, "recommended": COMMON_COUNTRY_NAME_MAP[cstr.lower()]},
                    )
                )
            else:
                geo_date_findings.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("COUNTRY_BAD"),
                        rule_id="INVALID_COUNTRY_CODE",
                        dimension="GEO_DATE_VALIDATION",
                        severity=SchemaValidationSeverity.HIGH,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=cpath,
                        node_id=node_id,
                        message=f"addressCountry '{cstr}' is not a valid ISO 3166-1 alpha-2 code or recognized country name.",
                        evidence={"value": cstr},
                    )
                )

        # 3. ISO-8601 date validation (never fabricate dates; check only declared values)
        parsed_dates: Dict[str, datetime] = {}
        for dfld in ("datePublished", "dateModified"):
            raw_d = ndict.get(dfld)
            if raw_d is None:
                continue
            dstr = _as_str(raw_d)
            if not dstr or not ISO_DATE_REGEX.match(dstr):
                geo_date_findings.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("DATE_FMT"),
                        rule_id="ISO8601_DATE_INVALID",
                        dimension="GEO_DATE_VALIDATION",
                        severity=SchemaValidationSeverity.MEDIUM,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=f"{base_path}.{dfld}",
                        node_id=node_id,
                        message=f"Property '{dfld}' value '{raw_d}' is not a valid ISO-8601 date/datetime.",
                        evidence={"field": dfld, "value": str(raw_d)},
                    )
                )
                continue
            try:
                normalized_iso = dstr[:-1] + "+00:00" if dstr.endswith("Z") else dstr
                parsed_dates[dfld] = datetime.fromisoformat(normalized_iso)
            except ValueError:
                geo_date_findings.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("DATE_VAL"),
                        rule_id="ISO8601_DATE_INVALID",
                        dimension="GEO_DATE_VALIDATION",
                        severity=SchemaValidationSeverity.MEDIUM,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=f"{base_path}.{dfld}",
                        node_id=node_id,
                        message=f"Property '{dfld}' value '{dstr}' failed calendar date parsing.",
                        evidence={"field": dfld, "value": dstr},
                    )
                )

        if "datePublished" in parsed_dates and "dateModified" in parsed_dates:
            dp = parsed_dates["datePublished"]
            dm = parsed_dates["dateModified"]
            # Compare naive dates if tz awareness differs
            dp_cmp = dp.replace(tzinfo=None)
            dm_cmp = dm.replace(tzinfo=None)
            if dm_cmp < dp_cmp:
                geo_date_findings.append(
                    SchemaValidationFinding(
                        finding_id=_make_finding_id("DATE_ORD"),
                        rule_id="DATE_MODIFIED_BEFORE_PUBLISHED",
                        dimension="GEO_DATE_VALIDATION",
                        severity=SchemaValidationSeverity.MEDIUM,
                        url=page_url,
                        schema_type=primary_type,
                        property_path=f"{base_path}.dateModified",
                        node_id=node_id,
                        message=f"dateModified ({ndict.get('dateModified')}) is earlier than datePublished ({ndict.get('datePublished')}).",
                        evidence={"datePublished": str(ndict.get("datePublished")), "dateModified": str(ndict.get("dateModified"))},
                    )
                )

    # -------------------------------------------------------------------------
    # Visible DOM vs Structured-Data Alignment
    # -------------------------------------------------------------------------

    @classmethod
    def _extract_visible_faqs(cls, soup: BeautifulSoup) -> List[Tuple[str, str]]:
        """Extract visible FAQ (question, answer_text) pairs deterministically."""
        faqs: List[Tuple[str, str]] = []
        seen_q: Set[str] = set()

        # 1. Explicit FAQ items/containers (.faq-item, <details>, aria-expanded buttons)
        for item in soup.find_all(class_=re.compile(r"\bfaq[-_]?(item|card|row)\b", re.I)):
            q_el = (
                item.find(class_=re.compile(r"\bfaq[-_]?(question|title|trigger|header)\b", re.I))
                or item.find("button")
                or item.find(["h2", "h3", "h4", "summary"])
            )
            if not q_el:
                continue
            q_txt_el = q_el.find(class_=re.compile(r"question-text|title", re.I)) or q_el
            q_txt = " ".join(q_txt_el.get_text(" ", strip=True).split())
            q_clean = _clean_question_text(q_txt)
            if not q_clean or len(q_clean) < 8 or q_clean in seen_q:
                continue
            ans_el = item.find(class_=re.compile(r"\bfaq[-_]?(answer|panel|body|content)\b", re.I))
            ans_txt = " ".join(ans_el.get_text(" ", strip=True).split()) if ans_el else " ".join(item.get_text(" ", strip=True).split())
            seen_q.add(q_clean)
            faqs.append((q_txt, ans_txt))

        # 2. <details><summary> blocks
        for det in soup.find_all("details"):
            summ = det.find("summary")
            if not summ:
                continue
            q_txt = " ".join(summ.get_text(" ", strip=True).split())
            q_clean = _clean_question_text(q_txt)
            if q_clean and len(q_clean) >= 8 and q_clean not in seen_q:
                body_parts = [el.get_text(" ", strip=True) for el in det.find_all(["p", "div", "li"]) if el != summ]
                ans_txt = " ".join(" ".join(body_parts).split())
                seen_q.add(q_clean)
                faqs.append((q_txt, ans_txt))

        # 3. Accordion buttons (aria-controls) or question headings inside #faq / faq sections
        faq_sections = soup.find_all(id=re.compile(r"faq", re.I)) + soup.find_all(class_=re.compile(r"\bfaq\b", re.I))
        for sec in faq_sections:
            if sec.find_parent(["header", "nav", "footer"]):
                continue
            for btn in sec.find_all(["button", "h2", "h3", "h4"]):
                if btn.find_parent(["header", "nav", "footer"]) or btn.find_parent(class_=re.compile(r"\bfaq[-_]?(item|card|row)\b", re.I)) or btn.find_parent("details"):
                    continue
                q_txt_el = btn.find(class_=re.compile(r"question-text|title", re.I)) or btn
                q_txt = " ".join(q_txt_el.get_text(" ", strip=True).split())
                q_clean = _clean_question_text(q_txt)
                if not q_clean or len(q_clean) < 8 or q_clean in seen_q:
                    continue
                btn_classes = " ".join(btn.get("class") or []).lower()
                looks_like_question = (
                    "?" in q_txt
                    or "faq" in btn_classes
                    or bool(re.match(r"^(?:Q\s*\d*[:.)\-]|\d{1,2}[.):\s])", q_txt, re.I))
                )
                if looks_like_question and ("?" in q_txt or btn.get("aria-controls") or btn.get("aria-expanded") is not None):
                    panel_id = btn.get("aria-controls")
                    panel = soup.find(id=panel_id) if panel_id else btn.find_next_sibling()
                    ans_txt = " ".join(panel.get_text(" ", strip=True).split()) if panel else ""
                    seen_q.add(q_clean)
                    faqs.append((q_txt, ans_txt))

        return faqs

    @classmethod
    def _questions_match(cls, q1: str, q2: str) -> bool:
        c1 = _clean_question_text(q1)
        c2 = _clean_question_text(q2)
        if not c1 or not c2:
            return False
        if c1 == c2 or c1 in c2 or c2 in c1:
            return True
        t1 = _token_set(c1)
        t2 = _token_set(c2)
        if not t1 or not t2:
            return False
        jaccard = len(t1 & t2) / len(t1 | t2)
        return jaccard >= 0.65

    @classmethod
    def _validate_visible_alignment_for_page(
        cls,
        page_url: str,
        soup: BeautifulSoup,
        on_page: Optional[OnPageEvidence],
        entity_ev: Optional[EntityEvidence],
        page_node_dicts: List[Tuple[SchemaNodeRecord, Dict[str, Any]]],
        page_faq_nodes: List[Tuple[SchemaNodeRecord, Dict[str, Any]]],
        faq_mismatches: List[FaqDomMismatchFinding],
        visible_alignment_findings: List[SchemaValidationFinding],
    ) -> None:
        # Prepare full visible body text without script/style tags
        visible_soup = BeautifulSoup(str(soup), "html.parser")
        for s in visible_soup(["script", "style", "noscript"]):
            s.decompose()
        visible_text = " ".join(visible_soup.get_text(" ", strip=True).split())
        visible_text_lower = visible_text.lower()
        visible_tokens = _token_set(visible_text)

        title_text = (on_page.title if (on_page and on_page.title) else "") or (
            visible_soup.title.get_text(" ", strip=True) if visible_soup.title else ""
        )
        title_tokens = _token_set(title_text)
        h1_text = " ".join(on_page.h1_text) if (on_page and on_page.h1_text) else " ".join(
            h.get_text(" ", strip=True) for h in visible_soup.find_all("h1")
        )
        combined_visible_tokens = visible_tokens | title_tokens | _token_set(h1_text)

        # A. FAQPage JSON-LD vs Visible DOM FAQ items
        visible_faqs = cls._extract_visible_faqs(visible_soup)
        if page_faq_nodes:
            schema_questions: List[Tuple[str, str]] = []
            for _, ndict in page_faq_nodes:
                raw_q = ndict.get("mainEntity")
                q_list = raw_q if isinstance(raw_q, list) else ([raw_q] if isinstance(raw_q, dict) else [])
                for q in q_list:
                    if isinstance(q, dict):
                        qn = _as_str(q.get("name"))
                        ans = q.get("acceptedAnswer")
                        at = _as_str(ans.get("text")) if isinstance(ans, dict) else _as_str(ans)
                        if qn:
                            schema_questions.append((qn, at or ""))

            unmatched_schema: List[str] = []
            matched_vis_indices: Set[int] = set()
            for sq, _sa in schema_questions:
                found_idx = next(
                    (idx for idx, (vq, _va) in enumerate(visible_faqs) if cls._questions_match(sq, vq)),
                    None,
                )
                if found_idx is None:
                    # Also check raw visible text as fallback if headings weren't wrapped in .faq-item
                    sq_clean = _clean_question_text(sq)
                    sq_tokens = _token_set(sq)
                    if sq_clean and (
                        sq_clean in visible_text_lower
                        or (len(sq_tokens) >= 3 and len(sq_tokens & visible_tokens) / len(sq_tokens) >= 0.8)
                    ):
                        continue
                    unmatched_schema.append(sq)
                else:
                    matched_vis_indices.add(found_idx)

            unmatched_vis = [vq for idx, (vq, _) in enumerate(visible_faqs) if idx not in matched_vis_indices]

            if unmatched_schema:
                faq_mismatches.append(
                    FaqDomMismatchFinding(
                        url=page_url,
                        schema_type="FAQPage",
                        property_path="mainEntity",
                        mismatch_type="MISSING_VISIBLE_QUESTIONS",
                        severity=SchemaValidationSeverity.HIGH,
                        schema_questions_count=len(schema_questions),
                        visible_questions_count=len(visible_faqs),
                        unmatched_schema_questions=unmatched_schema[:10],
                        unmatched_visible_questions=unmatched_vis[:10],
                        evidence={
                            "schema_questions_count": len(schema_questions),
                            "visible_questions_count": len(visible_faqs),
                        },
                    )
                )
            elif visible_faqs and unmatched_vis:
                faq_mismatches.append(
                    FaqDomMismatchFinding(
                        url=page_url,
                        schema_type="FAQPage",
                        property_path="mainEntity",
                        mismatch_type="QUESTION_COUNT_MISMATCH",
                        severity=SchemaValidationSeverity.MEDIUM,
                        schema_questions_count=len(schema_questions),
                        visible_questions_count=len(visible_faqs),
                        unmatched_schema_questions=[],
                        unmatched_visible_questions=unmatched_vis[:10],
                        evidence={
                            "schema_questions_count": len(schema_questions),
                            "visible_questions_count": len(visible_faqs),
                        },
                    )
                )

        # B. Explicit Brand / Organization support (without treating service H1 as Organization name)
        brand_surfaces: List[str] = []
        og_site = soup.find("meta", property="og:site_name")
        if og_site and og_site.get("content") and str(og_site["content"]).strip():
            brand_surfaces.append(str(og_site["content"]).strip())
        ftr = visible_soup.find("footer") or visible_soup.find(class_=re.compile(r"footer", re.I))
        if ftr:
            c_match = COPYRIGHT_REGEX.search(ftr.get_text(" ", strip=True))
            if c_match:
                brand_surfaces.append(c_match.group(1).strip())
        if entity_ev and entity_ev.detected_entities:
            for ent in entity_ev.detected_entities:
                if ent.source in (EntitySource.META_TAG, EntitySource.VISIBLE_HTML) and ent.signal_type in (
                    EntitySignalType.BRAND_OR_SITE_NAME_SIGNAL,
                    EntitySignalType.COPYRIGHT_SIGNAL,
                ):
                    if ent.name and ent.name.strip():
                        brand_surfaces.append(ent.name.strip())

        for nrec, ndict in page_node_dicts:
            types = nrec.schema_types
            # Organization explicit brand support check
            if any(t in ORGANIZATION_TYPES for t in types) and nrec.name:
                norm_org = normalize_entity_name(nrec.name)
                is_sub_division = ".department[" in nrec.property_path or ".subOrganization[" in nrec.property_path
                if is_sub_division:
                    div_stem = normalize_entity_name(re.split(r"[—–|:]", nrec.name)[0])
                    div_tokens = _token_set(nrec.name)
                    if not (
                        (div_stem and div_stem in visible_text_lower)
                        or (norm_org and norm_org in visible_text_lower)
                        or (div_tokens and (div_tokens & combined_visible_tokens))
                    ):
                        visible_alignment_findings.append(
                            SchemaValidationFinding(
                                finding_id=_make_finding_id("ORG_DIV"),
                                rule_id="DEPARTMENT_ABSENT_FROM_VISIBLE_CONTENT",
                                dimension="VISIBLE_ALIGNMENT",
                                severity=SchemaValidationSeverity.HIGH,
                                url=page_url,
                                schema_type=types[0],
                                property_path=f"{nrec.property_path}.name",
                                node_id=nrec.node_id,
                                message=f"Department/subOrganization schema name '{nrec.name}' is unsupported in visible page content.",
                                evidence={"schema_name": nrec.name},
                            )
                        )
                elif brand_surfaces:
                    supported = any(
                        norm_org in normalize_entity_name(bs)
                        or normalize_entity_name(bs) in norm_org
                        or len(_token_set(nrec.name) & _token_set(bs)) >= 2
                        for bs in brand_surfaces
                    )
                    if not supported:
                        visible_alignment_findings.append(
                            SchemaValidationFinding(
                                finding_id=_make_finding_id("ORG_BRAND"),
                                rule_id="ORG_NAME_BRAND_SURFACE_MISMATCH",
                                dimension="VISIBLE_ALIGNMENT",
                                severity=SchemaValidationSeverity.HIGH,
                                url=page_url,
                                schema_type=types[0],
                                property_path=f"{nrec.property_path}.name",
                                node_id=nrec.node_id,
                                message=f"Organization schema name '{nrec.name}' does not match explicit brand surfaces {brand_surfaces[:3]}.",
                                evidence={"schema_name": nrec.name, "brand_surfaces": brand_surfaces[:3]},
                            )
                        )

            # Service visibility grounding check
            if any(t in SERVICE_TYPES for t in types):
                svc_name = _as_str(ndict.get("name") or ndict.get("serviceType"))
                if svc_name:
                    svc_tokens = _token_set(svc_name)
                    if svc_tokens and len(svc_tokens & combined_visible_tokens) == 0:
                        visible_alignment_findings.append(
                            SchemaValidationFinding(
                                finding_id=_make_finding_id("SVC_DOM"),
                                rule_id="SERVICE_ABSENT_FROM_VISIBLE_CONTENT",
                                dimension="VISIBLE_ALIGNMENT",
                                severity=SchemaValidationSeverity.HIGH,
                                url=page_url,
                                schema_type=types[0],
                                property_path=f"{nrec.property_path}.name",
                                node_id=nrec.node_id,
                                message=f"Declared Service '{svc_name}' is unsupported in visible page title, headings, or body content.",
                                evidence={"service_name": svc_name, "service_tokens": sorted(svc_tokens)},
                            )
                        )

    # -------------------------------------------------------------------------
    # Cross-Page Repeated @id Consistency Analysis
    # -------------------------------------------------------------------------

    @classmethod
    def _analyze_id_consistency(
        cls,
        nodes_by_id: Dict[str, List[Tuple[SchemaNodeRecord, Dict[str, Any]]]],
    ) -> Tuple[List[Dict[str, Any]], List[SchemaIdConflictFinding]]:
        duplicate_defs: List[Dict[str, Any]] = []
        id_conflicts: List[SchemaIdConflictFinding] = []

        for resolved_id, occurrences in sorted(nodes_by_id.items()):
            if len(occurrences) <= 1:
                continue

            # Compare canonical signatures across repeated declarations sharing the same @id
            types_union = sorted({t for n, _ in occurrences for t in n.schema_types})
            sigs = {json.dumps(ndict, sort_keys=True, ensure_ascii=False) for _, ndict in occurrences}
            is_identical = len(sigs) == 1

            duplicate_defs.append(
                {
                    "resolved_id": resolved_id,
                    "schema_types": types_union,
                    "occurrence_count": len(occurrences),
                    "affected_urls": sorted({n.source_url for n, _ in occurrences}),
                    "identical_across_all_occurrences": is_identical,
                    "declarations": [
                        {
                            "url": n.source_url,
                            "schema_type": n.schema_types[0] if n.schema_types else "",
                            "property_path": n.property_path,
                            "evidence_source": n.evidence_source,
                        }
                        for n, _ in occurrences
                    ],
                }
            )

            if is_identical:
                continue

            # Attribute-by-attribute consistency checks for shared @id
            cls._compare_shared_id_attribute(resolved_id, types_union, occurrences, "name", id_conflicts)
            cls._compare_shared_id_attribute(resolved_id, types_union, occurrences, "telephone", id_conflicts)
            cls._compare_shared_id_attribute(resolved_id, types_union, occurrences, "postalCode", id_conflicts)
            cls._compare_shared_id_attribute(resolved_id, types_union, occurrences, "streetAddress", id_conflicts)
            cls._compare_shared_id_attribute(resolved_id, types_union, occurrences, "identifiers", id_conflicts)
            cls._compare_shared_id_attribute(resolved_id, types_union, occurrences, "geo", id_conflicts)
            cls._compare_shared_id_attribute(resolved_id, types_union, occurrences, "branch_identity", id_conflicts)

        return duplicate_defs, id_conflicts

    @classmethod
    def _compare_shared_id_attribute(
        cls,
        resolved_id: str,
        types_union: List[str],
        occurrences: List[Tuple[SchemaNodeRecord, Dict[str, Any]]],
        attr: str,
        conflicts_out: List[SchemaIdConflictFinding],
    ) -> None:
        observed: List[Tuple[str, str, Any]] = []  # (url, prop_path, raw_val)
        for nrec, ndict in occurrences:
            sp = nrec.summary_properties
            if attr == "name":
                v = sp.get("name") or sp.get("legalName")
                if v:
                    observed.append((nrec.source_url, f"{nrec.property_path}.name", v))
            elif attr == "telephone":
                v = sp.get("telephone")
                if v:
                    observed.append((nrec.source_url, f"{nrec.property_path}.telephone", v))
            elif attr == "postalCode":
                v = sp.get("postalCode")
                if v:
                    observed.append((nrec.source_url, f"{nrec.property_path}.address.postalCode", v))
            elif attr == "streetAddress":
                v = sp.get("streetAddress")
                if v:
                    observed.append((nrec.source_url, f"{nrec.property_path}.address.streetAddress", v))
            elif attr == "identifiers":
                tax_id = sp.get("taxID")
                idents = list(sp.get("identifiers") or [])
                if tax_id:
                    idents.append(f"taxID:{tax_id}")
                if idents:
                    observed.append((nrec.source_url, f"{nrec.property_path}.identifier", " | ".join(sorted(set(idents)))))
            elif attr == "geo":
                if sp.get("latitude") and sp.get("longitude"):
                    observed.append((nrec.source_url, f"{nrec.property_path}.geo", f"{sp['latitude']},{sp['longitude']}"))
            elif attr == "branch_identity":
                tkey = ",".join(sorted(nrec.schema_types))
                pkey = _normalize_id_uri(sp["parentOrganization"], nrec.canonical_url or nrec.source_url) if sp.get("parentOrganization") else ""
                if tkey or pkey:
                    observed.append((nrec.source_url, nrec.property_path, f"types=[{tkey}] parent={pkey}"))

        if len(observed) < 2:
            return

        distinct_raw = {str(v) for _, _, v in observed}
        if len(distinct_raw) <= 1:
            return

        schema_type_lbl = types_union[0] if types_union else ""
        affected_urls = sorted({u for u, _, _ in observed})
        distinct_records = [{"url": u, "property_path": p, "value": str(v)} for u, p, v in observed]

        # Classify nuance: GENUINE_CONFLICT vs FORMATTING_VARIATION vs PARTIAL_AGREEMENT
        classification = "GENUINE_CONFLICT"
        severity = SchemaValidationSeverity.HIGH

        if attr == "telephone":
            norm_digits = {re.sub(r"^\+?91", "", normalize_phone_number(str(v)).lstrip("0")) for _, _, v in observed}
            if len(norm_digits) <= 1:
                classification = "FORMATTING_VARIATION"
                severity = SchemaValidationSeverity.INFO
            else:
                classification = "GENUINE_CONFLICT"
                severity = SchemaValidationSeverity.HIGH
        elif attr == "postalCode":
            norm_pins = {re.sub(r"[\s\-]+", "", str(v)).upper() for _, _, v in observed}
            if len(norm_pins) <= 1:
                classification = "FORMATTING_VARIATION"
                severity = SchemaValidationSeverity.INFO
            else:
                classification = "GENUINE_CONFLICT"
                severity = SchemaValidationSeverity.HIGH
        elif attr == "name":
            norm_names = {normalize_entity_name(str(v)) for _, _, v in observed}
            if len(norm_names) <= 1:
                classification = "FORMATTING_VARIATION"
                severity = SchemaValidationSeverity.INFO
            elif any(a in b or b in a for a in norm_names for b in norm_names if a != b):
                classification = "PARTIAL_AGREEMENT"
                severity = SchemaValidationSeverity.WARNING
            else:
                classification = "GENUINE_CONFLICT"
                severity = SchemaValidationSeverity.HIGH
        elif attr == "streetAddress":
            toks_list = [_token_set(str(v)) for _, _, v in observed]
            norm_strs = {re.sub(r"[^\w\s]", "", str(v).lower()).strip() for _, _, v in observed}
            if len(norm_strs) <= 1:
                classification = "FORMATTING_VARIATION"
                severity = SchemaValidationSeverity.INFO
            elif all(t1 & t2 for t1 in toks_list for t2 in toks_list):
                classification = "PARTIAL_AGREEMENT"
                severity = SchemaValidationSeverity.MEDIUM
            else:
                classification = "GENUINE_CONFLICT"
                severity = SchemaValidationSeverity.HIGH
        elif attr == "geo":
            coords: List[Tuple[float, float]] = []
            for _, _, v in observed:
                try:
                    la, lo = str(v).split(",", 1)
                    coords.append((float(la), float(lo)))
                except Exception:
                    pass
            if len(coords) == len(observed):
                max_lat_diff = max(abs(a[0] - b[0]) for a in coords for b in coords)
                max_lon_diff = max(abs(a[1] - b[1]) for a in coords for b in coords)
                if max_lat_diff <= 0.001 and max_lon_diff <= 0.001:
                    classification = "FORMATTING_VARIATION"
                    severity = SchemaValidationSeverity.INFO
                else:
                    classification = "GENUINE_CONFLICT"
                    severity = SchemaValidationSeverity.HIGH

        conflicts_out.append(
            SchemaIdConflictFinding(
                resolved_id=resolved_id,
                schema_types=types_union,
                schema_type=schema_type_lbl,
                property_path=observed[0][1],
                attribute_name=attr,
                severity=severity,
                classification=classification,
                distinct_values=distinct_records[:10],
                affected_urls=affected_urls,
                url=affected_urls[0] if affected_urls else "",
                message=f"Shared @id '{resolved_id}' has {classification} for '{attr}': {sorted(distinct_raw)}",
                evidence={"values": distinct_records[:10]},
            )
        )

    # -------------------------------------------------------------------------
    # Page Archetype Helpers
    # -------------------------------------------------------------------------

    @classmethod
    def _classify_page_archetype(cls, url: str, soup: BeautifulSoup) -> str:
        path = (urlsplit(url).path or "/").lower().strip()
        if path in ("/", ""):
            return "homepage"
        if any(seg in path for seg in ("/resources", "/guides", "/blog", "/articles", "/knowledge")):
            return "educational_resource"
        if any(seg in path for seg in ("/about", "/quality-policy", "/privacy", "/terms", "/legal", "/disclaimer")):
            return "corporate_trust"
        if any(seg in path for seg in ("/contact",)):
            return "contact"
        if any(seg in path for seg in ("/locations/", "/locations")):
            return "location"
        if any(seg in path for seg in ("/consultancy/", "/consultancy")):
            return "consultancy"
        if any(seg in path for seg in ("/services/", "/services", "/testing/", "/calibration/", "/inspection/")):
            return "service"
        if any(seg in path for seg in ("/industries/", "/industries")):
            return "industry"
        # Check <title> or <h1> hint for FAQ/guides
        title_txt = soup.title.get_text(" ", strip=True).lower() if soup.title else ""
        if any(w in title_txt for w in ("guide", "checklist", "requirements guide", "faq")):
            return "educational_resource"
        return "other"

    @classmethod
    def _is_hub_index_page(cls, url: str) -> bool:
        path = (urlsplit(url).path or "/").rstrip("/").lower()
        return path in ("/services", "/consultancy", "/locations", "/industries", "/resources")
