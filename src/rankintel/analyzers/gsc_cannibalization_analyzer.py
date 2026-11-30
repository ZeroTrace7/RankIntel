"""
GSC Query-Split Cannibalization Analyzer (Milestone 5).

Deterministically combines first-party Google Search Console Search Analytics
evidence with RankIntel's crawl, metadata, canonical, and indexability evidence
to classify query/page visibility without conflating multi-page visibility
with true keyword cannibalization.

Zero extra HTTP requests. Strictly read-only and advisory.
"""
from __future__ import annotations

import re
import unicodedata
import weakref
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse, urlunsplit

from bs4 import BeautifulSoup

from rankintel.analyzers.host_canonical_analyzer import HostCanonicalAndMirrorAnalyzer
from rankintel.analyzers.indexability_engine import IndexabilityEngine
from rankintel.crawler.normalizer import UrlNormalizer
from rankintel.models.schema import (
    CrawlRecord,
    CrawlStatus,
    GscCannibalizationEvidence,
    GscCannibalizationStatus,
    GscPropertyScopeResult,
    GscQueryCannibalizationClassification,
    GscQueryCannibalizationThresholds,
    GscQueryPagePerformance,
    GscRetrievalMetadata,
    GscSearchAnalyticsDataset,
    HostCanonicalMatrixEvidence,
    MetaIndexabilityCategory,
    OnPageEvidence,
    QueryCannibalizationFinding,
    QueryPageDistribution,
    QueryTemporalComparison,
    SiteCrawlResult,
    SiteMetaConsistencyEvidence,
    SynthesisReport,
)

_STOPWORDS: Set[str] = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has",
    "in", "is", "it", "of", "on", "or", "our", "the", "to", "with", "your",
    "we", "you", "that", "this", "all", "best", "top", "near", "me", "services",
    "service", "company", "india", "page", "home", "index", "html", "php",
}

_KNOWN_REGIONS: Set[str] = {
    "nagpur", "raipur", "pune", "mumbai", "delhi", "ncr", "noida", "gurgaon",
    "gurugram", "bengaluru", "bangalore", "hyderabad", "chennai", "kolkata",
    "ahmedabad", "surat", "vadodara", "indore", "bhopal", "jaipur", "lucknow",
    "kanpur", "chandigarh", "ludhiana", "coimbatore", "kochi", "visakhapatnam",
    "bhubaneswar", "patna", "ranchi", "guwahati", "nashik", "aurangabad",
    "jabalpur", "gwalior", "bilaspur", "bhilai", "korba", "durg", "vidarbha",
    "chhattisgarh", "maharashtra", "gujarat", "rajasthan", "karnataka",
    "tamilnadu", "telangana", "kerala", "odisha", "bihar", "jharkhand",
    "assam", "punjab", "haryana", "uttarakhand", "goa", "thane", "navi",
    "faridabad", "ghaziabad", "meerut", "varanasi", "agra", "rajkot",
    "udaipur", "jodhpur", "mysuru", "mysore", "madurai", "trichy", "salem",
    "vijayawada", "guntur", "tirupati", "warangal", "hubli", "mangalore",
    "usa", "uk", "uae", "dubai", "singapore", "europe", "germany",
}

_SERVICE_CATEGORY_TERMS: Set[str] = {
    "calibration", "testing", "inspection", "certification", "consultancy",
    "consulting", "audit", "auditing", "lab", "laboratory", "bis", "isi",
    "nabl", "iso", "fssai", "ce", "rohs", "tec", "wpc", "epr", "cdsco",
    "mechanical", "chemical", "electrical", "thermal", "dimensional",
    "pressure", "mass", "temperature", "acoustics", "metallurgical", "ndt",
    "environmental", "soil", "water", "material", "metrology", "compliance",
    "registration", "licensing", "training", "validation", "verification",
}

_INFORMATIONAL_CUES: Set[str] = {
    "guide", "what", "how", "why", "blog", "article", "faq", "faqs",
    "overview", "explained", "checklist", "requirements", "process", "steps",
    "difference", "benefits", "standards", "definition", "meaning",
}

_TRANSACTIONAL_CUES: Set[str] = {
    "services", "service", "pricing", "cost", "quote", "contact", "hire",
    "agency", "consultant", "consultants", "provider", "company", "lab",
    "laboratory", "book", "apply", "online", "registration", "certification",
}


def normalize_gsc_query(query: str) -> str:
    """
    Conservative query normalization:
    - Unicode NFKC normalization
    - Whitespace collapse
    - Lowercasing
    Never stems, strips words, or merges distinct queries.
    """
    if not query:
        return ""
    norm = unicodedata.normalize("NFKC", query)
    return re.sub(r"\s+", " ", norm).strip().lower()


def _tokenize_meaningful(text: Optional[str]) -> List[str]:
    if not text:
        return []
    norm = unicodedata.normalize("NFKC", text).lower()
    tokens = re.findall(r"[a-z0-9]+", norm)
    return [t for t in tokens if len(t) >= 2 and t not in _STOPWORDS]


def _jaccard(tokens_a: List[str], tokens_b: List[str]) -> float:
    sa, sb = set(tokens_a), set(tokens_b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _extract_regional_tokens(url: str, title: Optional[str], h1: Optional[str], meta_desc: Optional[str]) -> List[str]:
    found: Set[str] = set()
    parsed = urlparse(url)
    path_tokens = re.findall(r"[a-z0-9]+", (parsed.path or "").lower())
    text_blob = " ".join(filter(None, [title or "", h1 or "", meta_desc or ""]))
    text_tokens = re.findall(r"[a-z0-9]+", text_blob.lower())

    for tok in path_tokens + text_tokens:
        if tok in _KNOWN_REGIONS:
            found.add(tok)

    # Also capture explicit "in <City>" or "at <City>" patterns from title/H1 (2+ chars, alpha)
    for src in (title or "", h1 or ""):
        for match in re.finditer(r"\b(?:in|at|for)\s+([A-Z][a-z]{2,20})\b", src):
            candidate = match.group(1).lower()
            if candidate not in _STOPWORDS and candidate not in _SERVICE_CATEGORY_TERMS:
                found.add(candidate)

    return sorted(found)


def _extract_service_tokens(url: str, title: Optional[str], h1: Optional[str]) -> List[str]:
    parsed = urlparse(url)
    tokens = _tokenize_meaningful(f"{parsed.path} {title or ''} {h1 or ''}")
    return sorted({t for t in tokens if t in _SERVICE_CATEGORY_TERMS})


def _infer_intent_category(url: str, title: Optional[str], h1: Optional[str], explicit_intent: Optional[str]) -> str:
    if explicit_intent and explicit_intent.lower() not in ("unspecified", "unknown", ""):
        return explicit_intent.lower()
    tokens = set(re.findall(r"[a-z0-9]+", f"{urlparse(url).path} {title or ''} {h1 or ''}".lower()))
    has_info = bool(tokens & _INFORMATIONAL_CUES)
    has_trans = bool(tokens & _TRANSACTIONAL_CUES)
    if has_info and not has_trans:
        return "informational"
    if has_trans and not has_info:
        return "commercial"
    if has_info and has_trans:
        return "mixed"
    return "unspecified"


def _strip_www(host: str) -> str:
    h = (host or "").lower().strip(".")
    return h[4:] if h.startswith("www.") else h


@dataclass
class _PageMetaInfo:
    url: str
    normalized_url: str
    canonical_identity: str
    indexability_status: str = "UNKNOWN"  # INDEXABLE, REDIRECTED, NOINDEX, CANONICALIZED_ELSEWHERE, UNKNOWN
    redirect_target: Optional[str] = None
    canonical_target: Optional[str] = None
    title: Optional[str] = None
    h1: Optional[str] = None
    meta_description: Optional[str] = None
    main_content_tokens: List[str] = field(default_factory=list)
    service_tokens: List[str] = field(default_factory=list)
    regional_tokens: List[str] = field(default_factory=list)
    intent_category: str = "unspecified"
    has_metadata: bool = False


class _PageMetadataIndex:
    """Unified read-only lookup index built from existing RankIntel crawl/on-page evidence."""

    def __init__(
        self,
        target_url: Optional[str] = None,
        site_crawl: Optional[SiteCrawlResult] = None,
        on_page: Optional[OnPageEvidence] = None,
        host_canonical: Optional[HostCanonicalMatrixEvidence] = None,
        meta_consistency: Optional[SiteMetaConsistencyEvidence] = None,
        raw_html: Optional[str] = None,
    ):
        self.records_by_norm: Dict[str, _PageMetaInfo] = {}
        self.preferred_scheme: str = "https"
        self.preferred_host: Optional[str] = None
        self.apex_host: Optional[str] = None
        self.host_variant_redirects: Dict[str, str] = {}

        if host_canonical and host_canonical.canonical_url:
            p = urlparse(host_canonical.canonical_url)
            if p.scheme:
                self.preferred_scheme = p.scheme.lower()
            if p.hostname:
                self.preferred_host = p.hostname.lower()
        elif host_canonical and host_canonical.canonical_host:
            self.preferred_host = host_canonical.canonical_host.lower()
        elif target_url:
            p = urlparse(target_url)
            if p.scheme:
                self.preferred_scheme = p.scheme.lower()
            if p.hostname:
                self.preferred_host = p.hostname.lower()

        if self.preferred_host:
            self.apex_host = _strip_www(self.preferred_host)

        if host_canonical and host_canonical.variant_chains:
            for vc in host_canonical.variant_chains:
                if vc.initial_url and vc.final_url and vc.total_hops > 0:
                    self.host_variant_redirects[UrlNormalizer.get_url_identity(vc.initial_url)] = UrlNormalizer.get_url_identity(vc.final_url)

        self._ingest_site_crawl(site_crawl)
        self._ingest_meta_consistency(meta_consistency)
        if target_url and (on_page or raw_html):
            self._ingest_single_page(target_url, on_page, raw_html)

    def _canonicalize_host_alias(self, url: str) -> Tuple[str, bool]:
        """Collapse http/https and apex/www variants of the target apex domain to preferred host/scheme."""
        norm = UrlNormalizer.normalize_for_crawl(url)
        parsed = urlparse(norm)
        host = (parsed.hostname or "").lower()
        if not host or not self.preferred_host or not self.apex_host:
            return norm, False

        if _strip_www(host) == self.apex_host and (host != self.preferred_host or parsed.scheme.lower() != self.preferred_scheme):
            # Preserve exact port if non-default, replace scheme + host with canonical host
            aliased = urlunsplit((self.preferred_scheme, self.preferred_host, parsed.path or "/", parsed.query, ""))
            return aliased, True
        return norm, False

    def _ingest_html(self, html: Optional[str]) -> Tuple[Optional[str], Optional[str], Optional[str], List[str]]:
        if not html:
            return None, None, None, []
        try:
            soup = BeautifulSoup(html, "html.parser")
            t_raw = soup.title.get_text() if soup.title else ""
            title = re.sub(r"\s+", " ", t_raw).strip() or None
            h1_el = soup.find("h1")
            h1 = re.sub(r"\s+", " ", h1_el.get_text()).strip() if h1_el and h1_el.get_text().strip() else None
            meta_desc = None
            for m in soup.find_all("meta"):
                if isinstance(m.get("name"), str) and m.get("name").strip().lower() == "description":
                    c = m.get("content")
                    if c and str(c).strip():
                        meta_desc = re.sub(r"\s+", " ", str(c)).strip()
                    break
            for tag in soup(["script", "style", "noscript"]):
                tag.decompose()
            main_el = soup.find("main") or soup.find("article") or soup.body or soup
            content_text = main_el.get_text(separator=" ", strip=True) if main_el else ""
            content_tokens = _tokenize_meaningful(content_text)[:150]
            return title, h1, meta_desc, content_tokens
        except Exception:
            return None, None, None, []

    def _ingest_single_page(self, url: str, on_page: Optional[OnPageEvidence], raw_html: Optional[str]) -> None:
        norm = UrlNormalizer.get_url_identity(url)
        title = on_page.title if on_page and on_page.title else None
        h1 = (on_page.h1_text[0] if (on_page and on_page.h1_text) else None)
        meta_desc = on_page.meta_description if on_page and on_page.meta_description else None
        canon = on_page.canonical_url if on_page and on_page.canonical_url else None
        status_code = on_page.status_code if on_page else 200
        headers = on_page.response_headers if on_page else {}

        h_title, h_h1, h_desc, content_tokens = self._ingest_html(raw_html)
        title = title or h_title
        h1 = h1 or h_h1
        meta_desc = meta_desc or h_desc
        if not canon and raw_html:
            canon = IndexabilityEngine.parse_canonical_tag(raw_html, url)

        meta_robots = IndexabilityEngine.parse_meta_robots(raw_html) if raw_html else []
        x_robots = IndexabilityEngine.parse_x_robots_tag(headers)
        directives = set(meta_robots) | set(x_robots)

        idx_status = "INDEXABLE"
        canon_target = None
        if 300 <= status_code <= 399:
            idx_status = "REDIRECTED"
        elif directives & IndexabilityEngine.NOINDEX_DIRECTIVES:
            idx_status = "NOINDEX"
        elif canon:
            canon_norm = UrlNormalizer.get_url_identity(canon)
            if canon_norm != norm:
                idx_status = "CANONICALIZED_ELSEWHERE"
                canon_target = canon_norm

        canon_id = canon_target or self._canonicalize_host_alias(url)[0]
        if norm not in self.records_by_norm:
            self.records_by_norm[norm] = _PageMetaInfo(
                url=url,
                normalized_url=norm,
                canonical_identity=canon_id,
                indexability_status=idx_status,
                canonical_target=canon_target,
                title=title,
                h1=h1,
                meta_description=meta_desc,
                main_content_tokens=content_tokens,
                service_tokens=_extract_service_tokens(url, title, h1),
                regional_tokens=_extract_regional_tokens(url, title, h1, meta_desc),
                intent_category=_infer_intent_category(url, title, h1, None),
                has_metadata=bool(title or h1 or meta_desc or content_tokens),
            )

    def _ingest_site_crawl(self, site_crawl: Optional[SiteCrawlResult]) -> None:
        if not site_crawl:
            return

        # Pre-map intent categories from topic_coverage_intelligence if available
        intent_lookup: Dict[str, str] = {}
        if site_crawl.topic_coverage_intelligence and site_crawl.topic_coverage_intelligence.page_intent_evidence:
            for u, pev in site_crawl.topic_coverage_intelligence.page_intent_evidence.items():
                cat = pev.primary_observed_intent_signal
                intent_lookup[UrlNormalizer.get_url_identity(u)] = cat.value if hasattr(cat, "value") else str(cat)

        # Ingest CrawlRecords
        for rec in site_crawl.crawl_records:
            norm = UrlNormalizer.get_url_identity(rec.url)
            title, h1, meta_desc, content_tokens = self._ingest_html(rec.raw_html)
            if getattr(rec, "title", None) and not title:
                title = rec.title
            if getattr(rec, "h1_tags", None) and not h1:
                h1 = rec.h1_tags[0]

            idx_status = "INDEXABLE"
            redir_target: Optional[str] = None
            canon_target: Optional[str] = None

            # Check redirect_chains
            r_chain = site_crawl.redirect_chains.get(rec.url) or site_crawl.redirect_chains.get(norm)
            if (
                rec.crawl_status == CrawlStatus.REDIRECTED
                or (rec.status_code is not None and 300 <= rec.status_code <= 399)
                or (r_chain and r_chain.total_hops > 0 and r_chain.final_url and UrlNormalizer.get_url_identity(r_chain.final_url) != norm)
            ):
                idx_status = "REDIRECTED"
                if r_chain and r_chain.final_url:
                    redir_target = UrlNormalizer.get_url_identity(r_chain.final_url)
                elif rec.redirect_url:
                    redir_target = UrlNormalizer.get_url_identity(rec.redirect_url)

            # Check search_eligibility and directives
            elig = site_crawl.search_eligibility.get(rec.url) or site_crawl.search_eligibility.get(norm)
            meta_robots = IndexabilityEngine.parse_meta_robots(rec.raw_html)
            x_robots = IndexabilityEngine.parse_x_robots_tag(rec.response_headers)
            directives = set(meta_robots) | set(x_robots)
            if idx_status != "REDIRECTED":
                if (directives & IndexabilityEngine.NOINDEX_DIRECTIVES) or (
                    elig and getattr(elig.indexability_status, "value", str(elig.indexability_status)) == "NOINDEX"
                ):
                    idx_status = "NOINDEX"

            # Check canonical_chains or <link rel="canonical">
            c_chain = site_crawl.canonical_chains.get(rec.url) or site_crawl.canonical_chains.get(norm)
            declared_canon = None
            if c_chain and c_chain.final_canonical:
                declared_canon = c_chain.final_canonical
            elif c_chain and c_chain.declared_canonical:
                declared_canon = c_chain.declared_canonical
            elif rec.raw_html:
                declared_canon = IndexabilityEngine.parse_canonical_tag(rec.raw_html, rec.url)

            if idx_status == "INDEXABLE" and declared_canon:
                c_norm = UrlNormalizer.get_url_identity(declared_canon)
                if c_norm != norm:
                    idx_status = "CANONICALIZED_ELSEWHERE"
                    canon_target = c_norm

            if rec.status_code is not None and rec.status_code >= 400:
                idx_status = "UNAVAILABLE_OR_ERROR"

            canon_id = canon_target or self._canonicalize_host_alias(rec.url)[0]
            self.records_by_norm[norm] = _PageMetaInfo(
                url=rec.url,
                normalized_url=norm,
                canonical_identity=canon_id,
                indexability_status=idx_status,
                redirect_target=redir_target,
                canonical_target=canon_target,
                title=title,
                h1=h1,
                meta_description=meta_desc,
                main_content_tokens=content_tokens,
                service_tokens=_extract_service_tokens(rec.url, title, h1),
                regional_tokens=_extract_regional_tokens(rec.url, title, h1, meta_desc),
                intent_category=_infer_intent_category(rec.url, title, h1, intent_lookup.get(norm)),
                has_metadata=bool(title or h1 or meta_desc or content_tokens),
            )

        # Also ingest PageSummary entries if crawl_records were absent (e.g., advertools crawl_site fallback)
        for p in site_crawl.pages:
            norm = UrlNormalizer.get_url_identity(p.url)
            if norm in self.records_by_norm:
                continue
            idx_status = "REDIRECTED" if 300 <= p.status_code <= 399 else ("INDEXABLE" if p.status_code == 200 else "UNAVAILABLE_OR_ERROR")
            canon_id = self._canonicalize_host_alias(p.url)[0]
            self.records_by_norm[norm] = _PageMetaInfo(
                url=p.url,
                normalized_url=norm,
                canonical_identity=canon_id,
                indexability_status=idx_status,
                title=p.title or None,
                service_tokens=_extract_service_tokens(p.url, p.title, None),
                regional_tokens=_extract_regional_tokens(p.url, p.title, None, None),
                intent_category=_infer_intent_category(p.url, p.title, None, intent_lookup.get(norm)),
                has_metadata=bool(p.title),
            )

    def _ingest_meta_consistency(self, meta_consistency: Optional[SiteMetaConsistencyEvidence]) -> None:
        if not meta_consistency or not meta_consistency.page_records:
            return
        for pr in meta_consistency.page_records:
            norm = UrlNormalizer.get_url_identity(pr.url)
            existing = self.records_by_norm.get(norm)
            idx_map = {
                MetaIndexabilityCategory.INDEXABLE_CANONICAL_CANDIDATE: "INDEXABLE",
                MetaIndexabilityCategory.CANONICALIZED_ELSEWHERE: "CANONICALIZED_ELSEWHERE",
                MetaIndexabilityCategory.NOINDEX: "NOINDEX",
                MetaIndexabilityCategory.REDIRECTED: "REDIRECTED",
                MetaIndexabilityCategory.BLOCKED: "BLOCKED",
                MetaIndexabilityCategory.UNAVAILABLE_OR_ERROR: "UNAVAILABLE_OR_ERROR",
            }
            mapped_idx = idx_map.get(pr.indexability_category, "UNKNOWN")
            canon_target = UrlNormalizer.get_url_identity(pr.canonical_group_target) if (
                pr.canonical_group_target and pr.indexability_category == MetaIndexabilityCategory.CANONICALIZED_ELSEWHERE
            ) else None

            if existing:
                if existing.indexability_status == "UNKNOWN":
                    existing.indexability_status = mapped_idx
                if not existing.title and pr.raw_title:
                    existing.title = pr.raw_title
                if not existing.meta_description and pr.raw_meta_description:
                    existing.meta_description = pr.raw_meta_description
                if not existing.h1 and pr.h1_texts:
                    existing.h1 = pr.h1_texts[0]
                if canon_target and not existing.canonical_target:
                    existing.canonical_target = canon_target
                    existing.canonical_identity = canon_target
                existing.has_metadata = existing.has_metadata or bool(existing.title or existing.h1 or existing.meta_description)
            else:
                title = pr.raw_title
                h1 = pr.h1_texts[0] if pr.h1_texts else None
                desc = pr.raw_meta_description
                canon_id = canon_target or self._canonicalize_host_alias(pr.url)[0]
                self.records_by_norm[norm] = _PageMetaInfo(
                    url=pr.url,
                    normalized_url=norm,
                    canonical_identity=canon_id,
                    indexability_status=mapped_idx,
                    canonical_target=canon_target,
                    title=title,
                    h1=h1,
                    meta_description=desc,
                    service_tokens=_extract_service_tokens(pr.url, title, h1),
                    regional_tokens=_extract_regional_tokens(pr.url, title, h1, desc),
                    intent_category=_infer_intent_category(pr.url, title, h1, None),
                    has_metadata=bool(title or h1 or desc),
                )

    def resolve_gsc_page(self, raw_page_url: str) -> Tuple[str, str, str, bool, Optional[str], Optional[_PageMetaInfo]]:
        """
        Resolve a raw GSC page URL into:
        (normalized_page_url, canonical_url_identity, indexability_status, excluded_from_competing_count, exclusion_reason, meta_info)
        """
        norm = UrlNormalizer.normalize_for_crawl(raw_page_url)
        ident = UrlNormalizer.get_url_identity(raw_page_url)
        aliased_norm, was_host_aliased = self._canonicalize_host_alias(raw_page_url)

        # Look up exact or aliased crawl record
        meta = (
            self.records_by_norm.get(ident)
            or self.records_by_norm.get(norm)
            or self.records_by_norm.get(aliased_norm)
        )

        # Check explicit host-variant redirect chains
        if ident in self.host_variant_redirects and (meta is None or meta.indexability_status == "UNKNOWN"):
            target = self.host_variant_redirects[ident]
            target_meta = self.records_by_norm.get(target)
            return norm, target, "REDIRECTED", True, f"REDIRECTED_TO:{target}", target_meta

        if meta is not None:
            idx = meta.indexability_status
            if idx == "REDIRECTED":
                canon_dest = meta.redirect_target or aliased_norm
                return norm, canon_dest, "REDIRECTED", True, f"REDIRECTED_TO:{canon_dest}", meta
            if idx == "NOINDEX":
                return norm, meta.canonical_identity, "NOINDEX", True, "NOINDEX_EXCLUDED", meta
            if idx == "CANONICALIZED_ELSEWHERE":
                canon_dest = meta.canonical_target or meta.canonical_identity
                return norm, canon_dest, "CANONICALIZED_ELSEWHERE", True, f"CANONICALIZED_TO:{canon_dest}", meta
            if idx == "UNAVAILABLE_OR_ERROR":
                return norm, meta.canonical_identity, "UNAVAILABLE_OR_ERROR", True, "HTTP_ERROR_EXCLUDED", meta
            return norm, meta.canonical_identity, idx, False, None, meta

        # If no crawl record exists, still collapse HTTP/HTTPS & apex/www aliases onto preferred canonical host
        if was_host_aliased:
            return norm, aliased_norm, "UNKNOWN", False, "HOST_ALIAS_NORMALIZED", None

        return norm, aliased_norm, "UNKNOWN", False, None, None


class GscQueryCannibalizationAnalyzer:
    """
    Deterministic, evidence-based GSC Query-Split Cannibalization Analyzer (Milestone 5).
    Connects first-party Google Search Console performance rows with RankIntel crawl,
    metadata, canonical, and indexability evidence.
    """

    _dataset_cache: Dict[int, Tuple[GscSearchAnalyticsDataset, Optional[GscSearchAnalyticsDataset]]] = {}

    @classmethod
    def cache_datasets_for_report(
        cls,
        report: SynthesisReport,
        dataset: GscSearchAnalyticsDataset,
        comparison_dataset: Optional[GscSearchAnalyticsDataset] = None,
    ) -> None:
        rid = id(report)
        cls._dataset_cache[rid] = (dataset, comparison_dataset)
        try:
            weakref.finalize(report, cls._dataset_cache.pop, rid, None)
        except Exception:
            pass

    @classmethod
    def analyze(
        cls,
        dataset: GscSearchAnalyticsDataset,
        *,
        property_url: Optional[str] = None,
        target_url: Optional[str] = None,
        site_crawl: Optional[SiteCrawlResult] = None,
        on_page: Optional[OnPageEvidence] = None,
        host_canonical: Optional[HostCanonicalMatrixEvidence] = None,
        meta_consistency: Optional[SiteMetaConsistencyEvidence] = None,
        raw_html: Optional[str] = None,
        comparison_dataset: Optional[GscSearchAnalyticsDataset] = None,
        thresholds: Optional[GscQueryCannibalizationThresholds] = None,
    ) -> GscCannibalizationEvidence:
        cfg = thresholds or GscQueryCannibalizationThresholds()
        eff_prop = property_url or dataset.retrieval_metadata.property_url or None
        observed_canon = (
            (host_canonical.canonical_url if host_canonical else None)
            or (on_page.canonical_url if on_page else None)
            or target_url
        )
        prop_scope: Optional[GscPropertyScopeResult] = (
            HostCanonicalAndMirrorAnalyzer.evaluate_gsc_property_scope(eff_prop, observed_canon)
            if eff_prop
            else None
        )

        # Handle non-available GSC dataset states explicitly (never fabricate query findings)
        if dataset.status in (
            GscCannibalizationStatus.AUTHORIZATION_REQUIRED,
            GscCannibalizationStatus.PROPERTY_INACCESSIBLE,
            GscCannibalizationStatus.QUOTA_EXCEEDED,
            GscCannibalizationStatus.UNAVAILABLE,
            GscCannibalizationStatus.ERROR,
            GscCannibalizationStatus.NOT_REQUESTED,
        ):
            unknowns = ["GSC query/page performance could not be evaluated because Search Console data was not retrieved."]
            unavailable_items = [dataset.error_message or f"GSC status: {dataset.status.value}"]
            facts = [f"GSC retrieval terminated with status '{dataset.status.value}' for property '{eff_prop or 'N/A'}'."]
            if prop_scope and prop_scope.gsc_host_mismatch:
                facts.append(f"GSC property scope mismatch detected: {'; '.join(prop_scope.mismatch_reasons)}")
            recs = [dataset.operator_action_required] if dataset.operator_action_required else []
            return GscCannibalizationEvidence(
                status=dataset.status,
                provenance="FIRST_PARTY_SEARCH_CONSOLE",
                property_url=eff_prop,
                property_scope=prop_scope,
                retrieval_metadata=dataset.retrieval_metadata,
                temporal_retrieval_metadata=comparison_dataset.retrieval_metadata if comparison_dataset else None,
                thresholds=cfg,
                is_partial_evidence=True,
                completeness_disclosures=list(dataset.retrieval_metadata.known_api_limitations),
                operator_action_required=dataset.operator_action_required,
                error_message=dataset.error_message,
                facts=facts,
                unknowns=unknowns,
                unavailable_items=unavailable_items,
                recommendations=recs,
            )

        if dataset.status == GscCannibalizationStatus.INSUFFICIENT_EVIDENCE or not dataset.rows:
            disclosures = list(dataset.retrieval_metadata.known_api_limitations)
            disclosures.append(
                "GSC returned zero query/page rows (empty dataset). Empty results are not treated as an API failure and do not prove absence of search competition."
            )
            return GscCannibalizationEvidence(
                status=GscCannibalizationStatus.INSUFFICIENT_EVIDENCE,
                provenance="FIRST_PARTY_SEARCH_CONSOLE",
                property_url=eff_prop,
                property_scope=prop_scope,
                retrieval_metadata=dataset.retrieval_metadata,
                temporal_retrieval_metadata=comparison_dataset.retrieval_metadata if comparison_dataset else None,
                thresholds=cfg,
                is_partial_evidence=True,
                completeness_disclosures=disclosures,
                error_message=dataset.error_message,
                facts=[f"GSC API query succeeded with 0 rows returned for property '{eff_prop or 'N/A'}'."],
                unknowns=["No query/page observations were available in the requested date range and filters."],
            )

        meta_index = _PageMetadataIndex(
            target_url=target_url,
            site_crawl=site_crawl,
            on_page=on_page,
            host_canonical=host_canonical,
            meta_consistency=meta_consistency,
            raw_html=raw_html,
        )

        # Group primary rows by normalized query
        rows_by_query: Dict[str, List[GscQueryPagePerformance]] = defaultdict(list)
        excluded_rows_count = 0

        for raw_row in dataset.rows:
            norm_q = normalize_gsc_query(raw_row.raw_query)
            if not norm_q:
                continue
            norm_p, canon_id, idx_status, excluded, excl_reason, _ = meta_index.resolve_gsc_page(raw_row.raw_page_url)
            if excluded:
                excluded_rows_count += 1
            enriched_row = raw_row.model_copy(update={
                "normalized_query": norm_q,
                "normalized_page_url": norm_p,
                "canonical_url_identity": canon_id,
                "indexability_status": idx_status,
                "excluded_from_competing_count": excluded,
                "exclusion_reason": excl_reason,
            })
            rows_by_query[norm_q].append(enriched_row)

        # Optional comparison window rows (Period A = baseline/earlier)
        comp_rows_by_query: Dict[str, List[GscQueryPagePerformance]] = defaultdict(list)
        has_valid_comparison = (
            comparison_dataset is not None
            and comparison_dataset.status in (GscCannibalizationStatus.AVAILABLE, GscCannibalizationStatus.PARTIAL)
            and bool(comparison_dataset.rows)
        )
        if has_valid_comparison and comparison_dataset is not None:
            for raw_row in comparison_dataset.rows:
                norm_q = normalize_gsc_query(raw_row.raw_query)
                if not norm_q:
                    continue
                norm_p, canon_id, idx_status, excluded, excl_reason, _ = meta_index.resolve_gsc_page(raw_row.raw_page_url)
                comp_rows_by_query[norm_q].append(raw_row.model_copy(update={
                    "normalized_query": norm_q,
                    "normalized_page_url": norm_p,
                    "canonical_url_identity": canon_id,
                    "indexability_status": idx_status,
                    "excluded_from_competing_count": excluded,
                    "exclusion_reason": excl_reason,
                }))

        # Retrieval completeness & disclosures
        ret_meta = dataset.retrieval_metadata
        is_partial = (
            dataset.status == GscCannibalizationStatus.PARTIAL
            or ret_meta.response_truncated_or_partial
            or not ret_meta.pagination_completed
            or ret_meta.data_state == "all"
            or (ret_meta.impression_coverage_ratio is not None and ret_meta.impression_coverage_ratio < 0.99)
            or bool(ret_meta.known_api_limitations)
        )
        disclosures = list(ret_meta.known_api_limitations)
        if ret_meta.response_truncated_or_partial or not ret_meta.pagination_completed:
            disclosures.append("GSC query/page response was truncated or reached pagination limits; unobserved rows may exist.")
        if ret_meta.anonymized_or_unattributed_impressions and ret_meta.anonymized_or_unattributed_impressions > 0:
            disclosures.append(
                f"Property-level summary reported {ret_meta.property_query_summary_total_impressions:,} impressions vs "
                f"{ret_meta.page_query_total_impressions:,} across detailed query/page rows "
                f"({ret_meta.anonymized_or_unattributed_impressions:,} anonymized/unattributed impressions; coverage={ret_meta.impression_coverage_ratio:.1%})."
            )
        if prop_scope and prop_scope.gsc_host_mismatch:
            disclosures.append(
                f"GSC property scope mismatch: '{prop_scope.configured_property}' vs observed canonical '{prop_scope.observed_canonical_url}'. "
                f"URL-prefix property data may exclude canonical host traffic."
            )

        findings: List[QueryCannibalizationFinding] = []
        classification_counts: Dict[str, int] = defaultdict(int)
        multi_page_queries = 0

        # Evaluate each normalized query deterministically
        sorted_queries = sorted(
            rows_by_query.keys(),
            key=lambda q: (-sum(r.impressions for r in rows_by_query[q]), q),
        )

        for idx, norm_q in enumerate(sorted_queries, start=1):
            q_rows = rows_by_query[norm_q]
            comp_q_rows = comp_rows_by_query.get(norm_q, []) if has_valid_comparison else []

            finding = cls._evaluate_query(
                finding_index=idx,
                norm_query=norm_q,
                q_rows=q_rows,
                comp_q_rows=comp_q_rows,
                comparison_meta=comparison_dataset.retrieval_metadata if (has_valid_comparison and comparison_dataset) else None,
                retrieval_meta=ret_meta,
                meta_index=meta_index,
                thresholds=cfg,
                is_partial_dataset=is_partial,
                prop_summary_entry=dataset.property_query_summary.get(norm_q),
            )
            findings.append(finding)
            classification_counts[finding.classification.value] += 1
            if finding.distinct_canonical_candidate_pages >= 2:
                multi_page_queries += 1

        # Top-level summary statements (strict epistemic separation)
        overall_status = GscCannibalizationStatus.PARTIAL if (
            dataset.status == GscCannibalizationStatus.PARTIAL
            or ret_meta.response_truncated_or_partial
            or not ret_meta.pagination_completed
        ) else GscCannibalizationStatus.AVAILABLE

        facts = [
            f"Evaluated {len(findings)} normalized GSC query group(s) across {ret_meta.returned_rows} detailed query/page row(s) for property '{eff_prop or 'N/A'}'.",
            f"Date range: {ret_meta.start_date} to {ret_meta.end_date} | search_type={ret_meta.search_type} | data_state={ret_meta.data_state}.",
            f"Excluded {excluded_rows_count} row(s) belonging to redirected, noindex, or canonicalized-elsewhere URLs from independent competing-page counts.",
        ]
        if prop_scope:
            facts.append(f"GSC property scope check: {prop_scope.scope_status} ({prop_scope.configured_property}).")

        observed_measurements = [
            f"Page/query breakdown totals: {ret_meta.page_query_total_impressions:,} impressions, {ret_meta.page_query_total_clicks:,} clicks.",
        ]
        if ret_meta.property_query_summary_rows > 0:
            cov_str = f"{ret_meta.impression_coverage_ratio:.1%}" if ret_meta.impression_coverage_ratio is not None else "N/A"
            observed_measurements.append(
                f"Property-level query summary totals: {ret_meta.property_query_summary_total_impressions:,} impressions, "
                f"{ret_meta.property_query_summary_total_clicks:,} clicks across {ret_meta.property_query_summary_rows} queries (detail coverage={cov_str})."
            )

        analyses: List[str] = []
        overlap_cnt = classification_counts.get(GscQueryCannibalizationClassification.LIKELY_INTENT_OVERLAP.value, 0)
        shift_cnt = classification_counts.get(GscQueryCannibalizationClassification.POSSIBLE_URL_DOMINANCE_SHIFT.value, 0)
        comp_cnt = classification_counts.get(GscQueryCannibalizationClassification.POTENTIAL_QUERY_COMPETITION.value, 0)
        normal_cnt = classification_counts.get(GscQueryCannibalizationClassification.NORMAL_MULTI_PAGE_VISIBILITY.value, 0)
        single_cnt = classification_counts.get(GscQueryCannibalizationClassification.SINGLE_CANONICAL_PAGE.value, 0)
        insuff_cnt = classification_counts.get(GscQueryCannibalizationClassification.INSUFFICIENT_EVIDENCE.value, 0)

        analyses.append(
            f"Query classification breakdown: LIKELY_INTENT_OVERLAP={overlap_cnt}, POSSIBLE_URL_DOMINANCE_SHIFT={shift_cnt}, "
            f"POTENTIAL_QUERY_COMPETITION={comp_cnt}, NORMAL_MULTI_PAGE_VISIBILITY={normal_cnt}, "
            f"SINGLE_CANONICAL_PAGE={single_cnt}, INSUFFICIENT_EVIDENCE={insuff_cnt}."
        )
        if multi_page_queries > 0 and overlap_cnt == 0 and shift_cnt == 0:
            analyses.append(
                f"{multi_page_queries} query/queries appeared on multiple canonical URLs without confirmed intent overlap or dominance shift."
            )

        recommendations: List[str] = []
        if overlap_cnt > 0 or shift_cnt > 0:
            recommendations.append(
                "Advisory: Review queries classified as LIKELY_INTENT_OVERLAP or POSSIBLE_URL_DOMINANCE_SHIFT to decide whether to differentiate page intent/titles, strengthen internal anchor targeting, or consolidate genuinely redundant pages."
            )
        if comp_cnt > 0:
            recommendations.append(
                "Advisory: Inspect POTENTIAL_QUERY_COMPETITION queries with full site crawl metadata (--deep-crawl) to verify whether competing URLs target distinct services/regions or overlapping intent."
            )
        if prop_scope and prop_scope.gsc_host_mismatch:
            recommendations.append(
                f"Advisory: Configured GSC property '{prop_scope.configured_property}' mismatches observed canonical host '{prop_scope.observed_canonical_host}'. Verify the canonical property is explicitly configured before drawing site-wide conclusions."
            )

        unknowns: List[str] = []
        if not has_valid_comparison:
            unknowns.append("Temporal dominance shifts could not be evaluated because only a single aggregated date range was retrieved.")
        if site_crawl is None or (not site_crawl.crawl_records and not site_crawl.pages):
            unknowns.append("Multi-page on-site crawl metadata was not supplied for all candidate URLs; intent overlap relies only on available page evidence.")

        return GscCannibalizationEvidence(
            status=overall_status,
            provenance="FIRST_PARTY_SEARCH_CONSOLE",
            property_url=eff_prop,
            property_scope=prop_scope,
            retrieval_metadata=ret_meta,
            temporal_retrieval_metadata=comparison_dataset.retrieval_metadata if (has_valid_comparison and comparison_dataset) else None,
            thresholds=cfg,
            total_queries_evaluated=len(findings),
            multi_page_queries_count=multi_page_queries,
            classification_counts=dict(classification_counts),
            findings=findings,
            excluded_alias_or_non_indexable_rows=excluded_rows_count,
            is_partial_evidence=is_partial,
            completeness_disclosures=disclosures,
            facts=facts,
            observed_measurements=observed_measurements,
            analyses=analyses,
            recommendations=recommendations,
            unknowns=unknowns,
        )

    @classmethod
    def _evaluate_query(
        cls,
        *,
        finding_index: int,
        norm_query: str,
        q_rows: List[GscQueryPagePerformance],
        comp_q_rows: List[GscQueryPagePerformance],
        comparison_meta: Optional[GscRetrievalMetadata],
        retrieval_meta: GscRetrievalMetadata,
        meta_index: _PageMetadataIndex,
        thresholds: GscQueryCannibalizationThresholds,
        is_partial_dataset: bool,
        prop_summary_entry: Optional[Dict[str, Any]] = None,
    ) -> QueryCannibalizationFinding:
        # Raw query variants sorted by impressions descending
        raw_imp_by_variant: Dict[str, int] = defaultdict(int)
        for r in q_rows:
            raw_imp_by_variant[r.raw_query] += r.impressions
        raw_variants = sorted(raw_imp_by_variant.keys(), key=lambda v: (-raw_imp_by_variant[v], v))
        primary_raw_query = raw_variants[0]

        all_affected_urls = sorted({r.raw_page_url for r in q_rows})

        # Separate indexable/candidate canonical pages vs excluded non-competing URLs (redirected/noindex/canonicalized)
        excluded_records: List[Dict[str, str]] = []
        candidate_groups: Dict[str, List[GscQueryPagePerformance]] = defaultdict(list)

        for r in q_rows:
            if r.excluded_from_competing_count:
                excluded_records.append({
                    "raw_url": r.raw_page_url,
                    "canonical_target": r.canonical_url_identity or "",
                    "indexability_status": r.indexability_status,
                    "reason": r.exclusion_reason or r.indexability_status,
                    "impressions": str(r.impressions),
                    "clicks": str(r.clicks),
                })
                # Note: If a page is CANONICALIZED_ELSEWHERE to a known indexable target,
                # do NOT count it as an independent competing page. If that target isn't already
                # in candidate_groups, do not synthesize fake impressions unless needed—keep it excluded
                # from independent competing counts while preserving traceability.
                continue
            canon_key = r.canonical_url_identity or r.normalized_page_url
            candidate_groups[canon_key].append(r)

        total_clicks_all = sum(r.clicks for r in q_rows)
        total_imp_all = sum(r.impressions for r in q_rows)
        overall_ctr = round(total_clicks_all / total_imp_all, 6) if total_imp_all > 0 else 0.0

        pos_weighted_sum = sum((r.position or 0.0) * r.impressions for r in q_rows if r.position is not None and r.impressions > 0)
        pos_imp_sum = sum(r.impressions for r in q_rows if r.position is not None and r.impressions > 0)
        weighted_avg_pos = round(pos_weighted_sum / pos_imp_sum, 2) if pos_imp_sum > 0 else None

        # Candidate totals for distribution share
        cand_total_imp = sum(r.impressions for grp in candidate_groups.values() for r in grp)
        cand_total_clicks = sum(r.clicks for grp in candidate_groups.values() for r in grp)

        distributions: List[QueryPageDistribution] = []
        meta_by_canon: Dict[str, Optional[_PageMetaInfo]] = {}

        for canon_id, grp in candidate_groups.items():
            g_clicks = sum(r.clicks for r in grp)
            g_imp = sum(r.impressions for r in grp)
            g_ctr = round(g_clicks / g_imp, 6) if g_imp > 0 else 0.0
            g_pos_sum = sum((r.position or 0.0) * r.impressions for r in grp if r.position is not None and r.impressions > 0)
            g_pos_imp = sum(r.impressions for r in grp if r.position is not None and r.impressions > 0)
            g_avg_pos = round(g_pos_sum / g_pos_imp, 2) if g_pos_imp > 0 else None

            imp_share = round(g_imp / cand_total_imp, 4) if cand_total_imp > 0 else 0.0
            click_share = round(g_clicks / cand_total_clicks, 4) if cand_total_clicks > 0 else 0.0

            raw_urls = sorted({r.raw_page_url for r in grp})
            rep_url = canon_id if canon_id.startswith("http") else raw_urls[0]
            _, _, _, _, _, p_meta = meta_index.resolve_gsc_page(rep_url)
            if p_meta is None:
                for ru in raw_urls:
                    _, _, _, _, _, candidate_meta = meta_index.resolve_gsc_page(ru)
                    if candidate_meta is not None:
                        p_meta = candidate_meta
                        break
            meta_by_canon[canon_id] = p_meta

            idx_status = p_meta.indexability_status if p_meta else grp[0].indexability_status
            distributions.append(QueryPageDistribution(
                canonical_url_identity=canon_id,
                representative_url=p_meta.url if p_meta else rep_url,
                raw_reported_urls=raw_urls,
                clicks=g_clicks,
                impressions=g_imp,
                ctr=g_ctr,
                average_position=g_avg_pos,
                impression_share=imp_share,
                click_share=click_share,
                is_dominant=False,
                indexability_status=idx_status,
                page_title=p_meta.title if p_meta else None,
                h1_text=p_meta.h1 if p_meta else None,
                meta_description=p_meta.meta_description if p_meta else None,
                service_category=(", ".join(p_meta.service_tokens) if (p_meta and p_meta.service_tokens) else None),
                regional_tokens=list(p_meta.regional_tokens) if p_meta else [],
                intent_category=p_meta.intent_category if p_meta else None,
            ))

        distributions.sort(key=lambda d: (-d.impressions, -d.clicks, d.canonical_url_identity))

        dominant_page: Optional[str] = None
        if len(distributions) == 1 and distributions[0].impressions > 0:
            distributions[0].is_dominant = True
            dominant_page = distributions[0].canonical_url_identity
        elif len(distributions) >= 2:
            top = distributions[0]
            runner_up = distributions[1]
            if top.impression_share >= thresholds.dominant_page_min_share and (top.impression_share - runner_up.impression_share) >= 0.25:
                top.is_dominant = True
                dominant_page = top.canonical_url_identity

        # Temporal analysis
        temporal_comp = cls._evaluate_temporal_comparison(
            q_rows=q_rows,
            comp_q_rows=comp_q_rows,
            retrieval_meta=retrieval_meta,
            comparison_meta=comparison_meta,
            thresholds=thresholds,
        )

        # Metadata / Intent overlap evidence across top canonical candidates
        metadata_evidence: Dict[str, Any] = {
            "candidate_pages_with_crawl_metadata": sum(1 for d in distributions if meta_by_canon.get(d.canonical_url_identity) and meta_by_canon[d.canonical_url_identity].has_metadata),
            "total_candidate_pages": len(distributions),
            "pairwise_comparisons": [],
            "distinct_regional_positioning": False,
            "distinct_funnel_intents": False,
            "distinct_service_categories": False,
            "strong_intent_overlap": False,
        }

        has_all_top2_metadata = False
        if len(distributions) >= 2:
            m1 = meta_by_canon.get(distributions[0].canonical_url_identity)
            m2 = meta_by_canon.get(distributions[1].canonical_url_identity)
            has_all_top2_metadata = bool(m1 and m1.has_metadata and m2 and m2.has_metadata)
            if has_all_top2_metadata and m1 and m2:
                pair_info = cls._compare_page_intent_overlap(m1, m2, thresholds)
                metadata_evidence["pairwise_comparisons"].append(pair_info)
                metadata_evidence["distinct_regional_positioning"] = pair_info["distinct_regional_positioning"]
                metadata_evidence["distinct_funnel_intents"] = pair_info["distinct_funnel_intents"]
                metadata_evidence["distinct_service_categories"] = pair_info["distinct_service_categories"]
                metadata_evidence["strong_intent_overlap"] = pair_info["strong_intent_overlap"]

        # Deterministic classification
        classification, confidence, severity, rationale, rec_action, unknowns = cls._classify_query(
            distributions=distributions,
            excluded_records=excluded_records,
            total_impressions=total_imp_all,
            total_clicks=total_clicks_all,
            dominant_page=dominant_page,
            temporal_comp=temporal_comp,
            metadata_evidence=metadata_evidence,
            has_top2_metadata=has_all_top2_metadata,
            thresholds=thresholds,
            primary_raw_query=primary_raw_query,
        )

        # Limitations & data completeness
        limitations: List[str] = []
        if is_partial_dataset:
            limitations.append(
                f"Dataset completeness is '{retrieval_meta.query_page_detail_completeness}' (dataState={retrieval_meta.data_state}); GSC privacy anonymization or truncation may omit low-volume rows."
            )
        if weighted_avg_pos is None:
            limitations.append("Average position was missing/omitted in returned GSC row(s).")
        if prop_summary_entry and prop_summary_entry.get("impressions", 0) > total_imp_all:
            limitations.append(
                f"Property-level summary for this query recorded {prop_summary_entry['impressions']:,} impressions vs {total_imp_all:,} in page breakdown (anonymized/unattributed page impressions)."
            )
        if len(distributions) >= 2 and not has_all_top2_metadata:
            limitations.append("On-page metadata/content evidence unavailable for one or more competing URLs; crawl all candidate URLs (--deep-crawl) for full intent-overlap verification.")

        data_completeness = "PARTIAL" if (is_partial_dataset or (len(distributions) >= 2 and not has_all_top2_metadata)) else "COMPLETE_WITHIN_API_LIMITS"
        if total_imp_all < thresholds.min_query_impressions or len(distributions) == 0:
            data_completeness = "INSUFFICIENT"

        facts = [
            f"Raw query '{primary_raw_query}' (normalized: '{norm_query}') observed across {len(all_affected_urls)} raw GSC URL(s) and {len(distributions)} distinct canonical candidate page(s).",
            f"Date range: {retrieval_meta.start_date} to {retrieval_meta.end_date} | search_type={retrieval_meta.search_type} | data_state={retrieval_meta.data_state}.",
        ]
        if excluded_records:
            facts.append(
                f"Excluded {len(excluded_records)} non-competing/alias URL row(s) (redirected/noindex/canonicalized) from competing-page counts."
            )

        observed_measurements = [
            f"Total impressions={total_imp_all:,}, total clicks={total_clicks_all:,}, overall CTR={overall_ctr:.2%}, weighted avg position={weighted_avg_pos if weighted_avg_pos is not None else 'UNAVAILABLE'}.",
        ]
        for d in distributions[:5]:
            pos_str = f"{d.average_position:.1f}" if d.average_position is not None else "N/A"
            observed_measurements.append(
                f"Candidate '{d.canonical_url_identity}': {d.impressions:,} imp ({d.impression_share:.1%}), {d.clicks:,} clicks ({d.click_share:.1%}), CTR={d.ctr:.2%}, pos={pos_str}."
            )

        return QueryCannibalizationFinding(
            finding_id=f"GSC-Q-{finding_index:04d}",
            raw_query=primary_raw_query,
            normalized_query=norm_query,
            raw_query_variants=raw_variants,
            classification=classification,
            affected_urls=all_affected_urls,
            canonical_url_identities=[d.canonical_url_identity for d in distributions],
            excluded_non_competing_urls=excluded_records,
            distinct_canonical_candidate_pages=len(distributions),
            total_clicks=total_clicks_all,
            total_impressions=total_imp_all,
            overall_ctr=overall_ctr,
            weighted_average_position=weighted_avg_pos,
            dominant_page=dominant_page,
            page_distributions=distributions,
            date_range_start=retrieval_meta.start_date,
            date_range_end=retrieval_meta.end_date,
            search_type=retrieval_meta.search_type,
            data_state=retrieval_meta.data_state,
            supporting_metadata_evidence=metadata_evidence,
            temporal_comparison=temporal_comp,
            confidence=confidence,
            severity=severity,
            data_completeness=data_completeness,
            limitations=limitations,
            facts=facts,
            observed_measurements=observed_measurements,
            analyses=[rationale],
            unknowns=unknowns,
            recommended_next_action=rec_action,
            provenance="FIRST_PARTY_SEARCH_CONSOLE",
        )

    @classmethod
    def _compare_page_intent_overlap(
        cls,
        m1: _PageMetaInfo,
        m2: _PageMetaInfo,
        thresholds: GscQueryCannibalizationThresholds,
    ) -> Dict[str, Any]:
        t1 = _tokenize_meaningful(m1.title)
        t2 = _tokenize_meaningful(m2.title)
        h1_1 = _tokenize_meaningful(m1.h1)
        h1_2 = _tokenize_meaningful(m2.h1)
        d1 = _tokenize_meaningful(m1.meta_description)
        d2 = _tokenize_meaningful(m2.meta_description)
        u1 = _tokenize_meaningful(urlparse(m1.url).path)
        u2 = _tokenize_meaningful(urlparse(m2.url).path)

        title_sim = round(_jaccard(t1, t2), 3)
        h1_sim = round(_jaccard(h1_1, h1_2), 3)
        meta_sim = round(_jaccard(d1, d2), 3)
        url_sim = round(_jaccard(u1, u2), 3)
        content_sim = round(_jaccard(m1.main_content_tokens, m2.main_content_tokens), 3)

        reg1 = set(m1.regional_tokens)
        reg2 = set(m2.regional_tokens)
        distinct_regional = bool(reg1 and reg2 and reg1.isdisjoint(reg2)) or (
            bool(reg1 ^ reg2) and (len(reg1) > 0 and len(reg2) > 0)
        )

        # Distinct funnel intents (e.g. informational vs commercial/transactional)
        distinct_funnel = (
            m1.intent_category != "unspecified"
            and m2.intent_category != "unspecified"
            and m1.intent_category != "mixed"
            and m2.intent_category != "mixed"
            and {m1.intent_category, m2.intent_category} in (
                {"informational", "commercial"},
                {"informational", "transactional"},
                {"navigational", "informational"},
            )
        )

        svc1 = set(m1.service_tokens)
        svc2 = set(m2.service_tokens)
        distinct_service = bool(svc1 and svc2 and svc1.isdisjoint(svc2))

        max_struct_sim = max(title_sim, h1_sim, content_sim)
        strong_overlap = (
            not distinct_regional
            and not distinct_funnel
            and not distinct_service
            and (
                max_struct_sim >= thresholds.intent_overlap_similarity_threshold
                or (title_sim >= 0.25 and (h1_sim >= 0.25 or meta_sim >= 0.25 or content_sim >= 0.25))
            )
        )

        return {
            "url_a": m1.url,
            "url_b": m2.url,
            "title_similarity": title_sim,
            "h1_similarity": h1_sim,
            "meta_description_similarity": meta_sim,
            "url_structure_similarity": url_sim,
            "main_content_similarity": content_sim,
            "regional_tokens_a": sorted(reg1),
            "regional_tokens_b": sorted(reg2),
            "distinct_regional_positioning": distinct_regional,
            "service_tokens_a": sorted(svc1),
            "service_tokens_b": sorted(svc2),
            "distinct_service_categories": distinct_service,
            "intent_a": m1.intent_category,
            "intent_b": m2.intent_category,
            "distinct_funnel_intents": distinct_funnel,
            "strong_intent_overlap": strong_overlap,
        }

    @classmethod
    def _evaluate_temporal_comparison(
        cls,
        *,
        q_rows: List[GscQueryPagePerformance],
        comp_q_rows: List[GscQueryPagePerformance],
        retrieval_meta: GscRetrievalMetadata,
        comparison_meta: Optional[GscRetrievalMetadata],
        thresholds: GscQueryCannibalizationThresholds,
    ) -> QueryTemporalComparison:
        if comparison_meta is None:
            return QueryTemporalComparison(
                period_b_start=retrieval_meta.start_date,
                period_b_end=retrieval_meta.end_date,
                temporal_resolution_status="INSUFFICIENT_EVIDENCE",
                persistence_classification="INSUFFICIENT_EVIDENCE",
                notes=[
                    "Only a single aggregated date window was queried; alternating rankings or dominance shifts cannot be inferred without an equivalent comparison window."
                ],
            )

        def _agg(rows: List[GscQueryPagePerformance]) -> Tuple[int, Dict[str, Dict[str, Any]]]:
            by_canon: Dict[str, Dict[str, Any]] = {}
            tot_imp = 0
            for r in rows:
                if r.excluded_from_competing_count:
                    continue
                c = r.canonical_url_identity or r.normalized_page_url
                tot_imp += r.impressions
                entry = by_canon.setdefault(c, {"clicks": 0, "impressions": 0, "pos_sum": 0.0, "pos_imp": 0})
                entry["clicks"] += r.clicks
                entry["impressions"] += r.impressions
                if r.position is not None and r.impressions > 0:
                    entry["pos_sum"] += r.position * r.impressions
                    entry["pos_imp"] += r.impressions
            for entry in by_canon.values():
                imp = entry["impressions"]
                entry["share"] = (imp / tot_imp) if tot_imp > 0 else 0.0
                entry["ctr"] = (entry["clicks"] / imp) if imp > 0 else 0.0
                entry["position"] = round(entry["pos_sum"] / entry["pos_imp"], 2) if entry["pos_imp"] > 0 else None
            return tot_imp, by_canon

        imp_a, agg_a = _agg(comp_q_rows)
        imp_b, agg_b = _agg(q_rows)

        if imp_a < thresholds.dominance_shift_min_period_impressions or imp_b < thresholds.dominance_shift_min_period_impressions:
            return QueryTemporalComparison(
                period_a_start=comparison_meta.start_date,
                period_a_end=comparison_meta.end_date,
                period_b_start=retrieval_meta.start_date,
                period_b_end=retrieval_meta.end_date,
                temporal_resolution_status="INSUFFICIENT_EVIDENCE",
                persistence_classification="INSUFFICIENT_EVIDENCE",
                notes=[
                    f"Insufficient impressions across comparison windows (Period A={imp_a}, Period B={imp_b}; min={thresholds.dominance_shift_min_period_impressions})."
                ],
            )

        def _pick_dominant(agg: Dict[str, Dict[str, Any]]) -> Optional[str]:
            ranked = sorted(agg.items(), key=lambda kv: (-kv[1]["share"], -kv[1]["impressions"], kv[0]))
            if not ranked:
                return None
            if len(ranked) == 1:
                return ranked[0][0]
            top_u, top_d = ranked[0]
            _, sec_d = ranked[1]
            if top_d["share"] >= 0.55 and (top_d["share"] - sec_d["share"]) >= 0.15:
                return top_u
            return None

        dom_a = _pick_dominant(agg_a)
        dom_b = _pick_dominant(agg_b)

        all_urls = sorted(set(agg_a.keys()) | set(agg_b.keys()))
        url_deltas: List[Dict[str, Any]] = []
        for u in all_urls:
            da = agg_a.get(u, {"clicks": 0, "impressions": 0, "share": 0.0, "ctr": 0.0, "position": None})
            db = agg_b.get(u, {"clicks": 0, "impressions": 0, "share": 0.0, "ctr": 0.0, "position": None})
            pos_delta = round(db["position"] - da["position"], 2) if (da["position"] is not None and db["position"] is not None) else None
            url_deltas.append({
                "canonical_url": u,
                "period_a_impressions": da["impressions"],
                "period_b_impressions": db["impressions"],
                "impression_delta": db["impressions"] - da["impressions"],
                "period_a_clicks": da["clicks"],
                "period_b_clicks": db["clicks"],
                "click_delta": db["clicks"] - da["clicks"],
                "period_a_share": round(da["share"], 4),
                "period_b_share": round(db["share"], 4),
                "share_delta": round(db["share"] - da["share"], 4),
                "period_a_ctr": round(da["ctr"], 6),
                "period_b_ctr": round(db["ctr"], 6),
                "period_a_position": da["position"],
                "period_b_position": db["position"],
                "position_delta": pos_delta,
            })

        shifted = False
        if dom_a and dom_b and dom_a != dom_b:
            new_leader_delta = next((d["share_delta"] for d in url_deltas if d["canonical_url"] == dom_b), 0.0)
            if new_leader_delta >= thresholds.dominance_shift_min_share_delta:
                shifted = True

        multi_a = sum(1 for d in agg_a.values() if d["share"] >= thresholds.min_secondary_impression_share and d["impressions"] >= thresholds.min_secondary_url_impressions) >= 2
        multi_b = sum(1 for d in agg_b.values() if d["share"] >= thresholds.min_secondary_impression_share and d["impressions"] >= thresholds.min_secondary_url_impressions) >= 2

        if shifted:
            persistence = "TEMPORARY_OR_SHIFTING"
        elif multi_a and multi_b:
            persistence = "PERSISTENT_COMPETITION"
        elif multi_a or multi_b:
            persistence = "SINGLE_PERIOD_ONLY"
        else:
            persistence = "STABLE_DOMINANCE"

        notes = [
            f"Compared Period A ({comparison_meta.start_date}..{comparison_meta.end_date}, {imp_a} imp) vs Period B ({retrieval_meta.start_date}..{retrieval_meta.end_date}, {imp_b} imp)."
        ]
        if shifted:
            notes.append(f"Dominant URL shifted from '{dom_a}' to '{dom_b}'.")

        return QueryTemporalComparison(
            period_a_start=comparison_meta.start_date,
            period_a_end=comparison_meta.end_date,
            period_b_start=retrieval_meta.start_date,
            period_b_end=retrieval_meta.end_date,
            temporal_resolution_status="COMPARED",
            period_a_dominant_url=dom_a,
            period_b_dominant_url=dom_b,
            dominant_page_shifted=shifted,
            persistence_classification=persistence,
            url_deltas=url_deltas,
            notes=notes,
        )

    @classmethod
    def _classify_query(
        cls,
        *,
        distributions: List[QueryPageDistribution],
        excluded_records: List[Dict[str, str]],
        total_impressions: int,
        total_clicks: int,
        dominant_page: Optional[str],
        temporal_comp: QueryTemporalComparison,
        metadata_evidence: Dict[str, Any],
        has_top2_metadata: bool,
        thresholds: GscQueryCannibalizationThresholds,
        primary_raw_query: str,
    ) -> Tuple[GscQueryCannibalizationClassification, str, str, str, str, List[str]]:
        unknowns: List[str] = []

        if len(distributions) == 0:
            return (
                GscQueryCannibalizationClassification.INSUFFICIENT_EVIDENCE,
                "INSUFFICIENT",
                "INFO",
                f"Query '{primary_raw_query}' had {len(excluded_records)} non-indexable/redirected/canonicalized row(s) and 0 indexable canonical candidate pages.",
                "Verify canonical and indexability directives on the reported URLs; no independent competing canonical pages remain.",
                ["No indexable canonical candidate URLs observed for this query."],
            )

        if total_impressions < thresholds.min_query_impressions:
            return (
                GscQueryCannibalizationClassification.INSUFFICIENT_EVIDENCE,
                "LOW",
                "INFO",
                f"Low impression volume ({total_impressions} < minimum threshold {thresholds.min_query_impressions}); query split cannot be reliably distinguished from noise.",
                "Monitor query over a longer date window before drawing conclusions.",
                ["Impression count is below the configured minimum threshold for cannibalization classification."],
            )

        if len(distributions) == 1:
            only = distributions[0]
            alias_note = (
                f" ({len(excluded_records)} redirected/noindex/canonicalized alias row(s) were excluded from competing counts.)"
                if excluded_records
                else ""
            )
            return (
                GscQueryCannibalizationClassification.SINGLE_CANONICAL_PAGE,
                "HIGH",
                "INFO",
                f"Query '{primary_raw_query}' resolves to a single canonical candidate page '{only.canonical_url_identity}'.{alias_note}",
                "No cannibalization action needed; continue monitoring primary canonical page performance.",
                [],
            )

        # >= 2 distinct canonical candidate pages
        # 1. Temporal dominance shift
        if temporal_comp.temporal_resolution_status == "COMPARED" and temporal_comp.dominant_page_shifted:
            sev = "HIGH" if metadata_evidence.get("strong_intent_overlap") else "MEDIUM"
            conf = "HIGH" if has_top2_metadata else "MEDIUM"
            if not has_top2_metadata:
                unknowns.append("On-page metadata was not available for all competing URLs to confirm intent overlap alongside the dominance shift.")
            return (
                GscQueryCannibalizationClassification.POSSIBLE_URL_DOMINANCE_SHIFT,
                conf,
                sev,
                (
                    f"Dominant URL for '{primary_raw_query}' shifted from '{temporal_comp.period_a_dominant_url}' "
                    f"to '{temporal_comp.period_b_dominant_url}' across compared date windows."
                ),
                (
                    "Advisory: Inspect why Google shifted preference between these URLs (recent content edits, internal links, or overlapping intent) "
                    "and ensure canonical/internal-link signals consistently reinforce the intended landing page."
                ),
                unknowns,
            )

        # 2. Legitimate multi-page separation (regional, service category, or funnel intent)
        if metadata_evidence.get("distinct_regional_positioning"):
            return (
                GscQueryCannibalizationClassification.NORMAL_MULTI_PAGE_VISIBILITY,
                "HIGH",
                "INFO",
                (
                    f"Multiple canonical URLs share '{primary_raw_query}', but RankIntel metadata shows distinct regional/location targeting "
                    f"(e.g. {metadata_evidence['pairwise_comparisons'][0]['regional_tokens_a']} vs {metadata_evidence['pairwise_comparisons'][0]['regional_tokens_b']})."
                ),
                "No consolidation needed; maintain distinct regional targeting, localized proof, and internal cross-linking.",
                [],
            )

        if metadata_evidence.get("distinct_funnel_intents"):
            return (
                GscQueryCannibalizationClassification.NORMAL_MULTI_PAGE_VISIBILITY,
                "HIGH",
                "INFO",
                "Multiple canonical URLs appear for this query with distinct search-intent roles (e.g. informational guide vs commercial service page).",
                "Normal funnel multi-page visibility; maintain clear intent separation and contextual internal links from guide to service page.",
                [],
            )

        if metadata_evidence.get("distinct_service_categories"):
            return (
                GscQueryCannibalizationClassification.NORMAL_MULTI_PAGE_VISIBILITY,
                "MEDIUM",
                "INFO",
                "Multiple canonical URLs appear for a broad query while targeting distinct service categories in titles/H1s/URLs.",
                "Monitor query specificity; ensure each service page retains distinct primary keyword focus.",
                [],
            )

        # 3. Check distribution balance (dominant page with negligible secondary vs meaningful competition)
        runner_up = distributions[1]
        meaningful_secondary = (
            runner_up.impressions >= thresholds.min_secondary_url_impressions
            and runner_up.impression_share >= thresholds.min_secondary_impression_share
        )

        if dominant_page is not None and not meaningful_secondary:
            return (
                GscQueryCannibalizationClassification.NORMAL_MULTI_PAGE_VISIBILITY,
                "HIGH",
                "INFO",
                (
                    f"'{dominant_page}' holds dominant impression share ({distributions[0].impression_share:.1%}) "
                    f"while secondary URLs remain below competition thresholds ({runner_up.impression_share:.1%}, {runner_up.impressions} imp)."
                ),
                "Normal multi-page visibility with a clear primary URL; no consolidation required.",
                [],
            )

        # Meaningful impression split across >= 2 canonical URLs
        if metadata_evidence.get("strong_intent_overlap"):
            pair = metadata_evidence["pairwise_comparisons"][0]
            sev = "HIGH" if dominant_page is None else "MEDIUM"
            return (
                GscQueryCannibalizationClassification.LIKELY_INTENT_OVERLAP,
                "HIGH",
                sev,
                (
                    f"Strong evidence of competing pages for '{primary_raw_query}': {len(distributions)} canonical URLs split impressions "
                    f"({distributions[0].impression_share:.1%} vs {runner_up.impression_share:.1%}) with overlapping metadata/content "
                    f"(title_sim={pair['title_similarity']}, h1_sim={pair['h1_similarity']}, content_sim={pair['main_content_similarity']})."
                ),
                (
                    "Advisory: Review whether these pages target the same search intent; consider differentiating title/H1/content focus, "
                    "clarifying internal anchor text toward the primary URL, or consolidating genuinely redundant content."
                ),
                [],
            )

        if not has_top2_metadata:
            unknowns.append("On-page metadata/content was not crawled for one or more candidate URLs; intent overlap remains unverified.")

        return (
            GscQueryCannibalizationClassification.POTENTIAL_QUERY_COMPETITION,
            "MEDIUM" if has_top2_metadata else "LOW",
            "MEDIUM",
            (
                f"Multiple canonical URLs receive meaningful impressions for '{primary_raw_query}' "
                f"({distributions[0].impression_share:.1%} vs {runner_up.impression_share:.1%}), "
                + (
                    "with partial/ambiguous on-site metadata similarity."
                    if has_top2_metadata
                    else "without full on-page metadata evidence to confirm or rule out intent overlap."
                )
            ),
            (
                "Advisory: Inspect the competing URLs' titles, H1s, and content depth (run with `--deep-crawl` if uncrawled) "
                "to confirm whether each URL serves a distinct user intent or needs clearer targeting."
            ),
            unknowns,
        )

    @classmethod
    def enrich_report_with_site_crawl(
        cls,
        report: SynthesisReport,
        site_crawl: Optional[SiteCrawlResult],
        raw_dataset: Optional[GscSearchAnalyticsDataset] = None,
        comparison_dataset: Optional[GscSearchAnalyticsDataset] = None,
    ) -> Optional[GscCannibalizationEvidence]:
        """
        Re-evaluate already-retrieved GSC dataset using newly attached SiteCrawlResult
        without issuing any additional GSC API calls.
        """
        existing = getattr(report, "gsc_cannibalization_intelligence", None)
        if existing is None or site_crawl is None:
            return existing

        cached = cls._dataset_cache.get(id(report))
        dataset = raw_dataset or (cached[0] if cached else None)
        if dataset is None:
            return existing

        comp_ds = comparison_dataset or (cached[1] if cached else None)
        updated = cls.analyze(
            dataset=dataset,
            property_url=existing.property_url,
            target_url=report.url,
            site_crawl=site_crawl,
            on_page=report.unified_on_page,
            host_canonical=report.unified_host_canonical,
            meta_consistency=report.unified_meta_consistency,
            comparison_dataset=comp_ds,
            thresholds=existing.thresholds,
        )
        report.gsc_cannibalization_intelligence = updated
        return updated
