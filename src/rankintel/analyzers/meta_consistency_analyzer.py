"""
Site-Wide Metadata Consistency Analyzer (Milestone 4 — Objective A).
Evaluates title & meta description presence, emptiness, exact/near duplication,
repeated templates, title-to-H1 alignment, metadata-to-content alignment,
and canonical/indexability context strictly from already-collected crawl evidence.
Zero redundant HTTP requests.
"""
from __future__ import annotations

import re
from collections import defaultdict
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Set, Tuple
from bs4 import BeautifulSoup

from rankintel.analyzers.indexability_engine import IndexabilityEngine
from rankintel.crawler.normalizer import UrlNormalizer
from rankintel.models.schema import (
    CrawlRecord,
    CrawlStatus,
    MetaConsistencyFinding,
    MetaContentAlignment,
    MetaDuplicateCluster,
    MetaIndexabilityCategory,
    MetaPresenceStatus,
    MetaTemplateGroup,
    MetaTitleH1Alignment,
    OnPageEvidence,
    PageMetaConsistencyRecord,
    SiteCrawlResult,
    SiteMetaConsistencyEvidence,
)
from rankintel.references.quality_gates import META_LENGTH_BOUNDS

_META_STOPWORDS: Set[str] = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has",
    "in", "is", "it", "of", "on", "or", "our", "the", "to", "with", "your",
    "we", "you", "that", "this", "across", "all", "into", "over", "under",
}


def normalize_meta_text(text: Optional[str]) -> str:
    """Normalize whitespace, casing, and insignificant punctuation for duplicate comparison."""
    if not text:
        return ""
    lowered = text.lower().strip()
    cleaned = re.sub(r"[^\w\s]", " ", lowered)
    return re.sub(r"\s+", " ", cleaned).strip()


def _meaningful_tokens(text: Optional[str]) -> List[str]:
    norm = normalize_meta_text(text)
    return [t for t in norm.split() if t and t not in _META_STOPWORDS and len(t) >= 2]


def _extract_raw_meta(raw_html: Optional[str], url: str) -> Tuple[Optional[str], MetaPresenceStatus, Optional[str], MetaPresenceStatus, List[str], Optional[str], List[str], List[str]]:
    """
    Extract exact raw title, meta description, H1s, canonical, meta robots, and body text
    without altering original extracted text.
    """
    if not raw_html:
        return None, MetaPresenceStatus.MISSING, None, MetaPresenceStatus.MISSING, [], None, [], []

    soup = BeautifulSoup(raw_html, "html.parser")

    t_tag = soup.find("title")
    if t_tag is None:
        raw_title = None
        title_status = MetaPresenceStatus.MISSING
    else:
        t_text = re.sub(r"\s+", " ", t_tag.get_text()).strip()
        if not t_text:
            raw_title = ""
            title_status = MetaPresenceStatus.EMPTY
        else:
            raw_title = t_text
            title_status = MetaPresenceStatus.PRESENT

    desc_tag = None
    for meta in soup.find_all("meta"):
        name_attr = meta.get("name", "")
        if isinstance(name_attr, str) and name_attr.strip().lower() == "description":
            desc_tag = meta
            break

    if desc_tag is None:
        raw_desc = None
        desc_status = MetaPresenceStatus.MISSING
    else:
        content = desc_tag.get("content")
        if content is None or not str(content).strip():
            raw_desc = ""
            desc_status = MetaPresenceStatus.EMPTY
        else:
            raw_desc = re.sub(r"\s+", " ", str(content)).strip()
            desc_status = MetaPresenceStatus.PRESENT

    h1_texts = [re.sub(r"\s+", " ", h.get_text()).strip() for h in soup.find_all("h1") if h.get_text().strip()]
    canon = IndexabilityEngine.parse_canonical_tag(raw_html, url)
    meta_robots = IndexabilityEngine.parse_meta_robots(raw_html)
    return raw_title, title_status, raw_desc, desc_status, h1_texts, canon, meta_robots, []


class SiteMetaConsistencyAnalyzer:
    """
    Deterministic site-wide and single-page metadata consistency analyzer.
    Operates strictly in-memory on collected crawl/page evidence.
    """

    @classmethod
    def evaluate_page(
        cls,
        url: str,
        raw_html: Optional[str],
        on_page: Optional[OnPageEvidence] = None,
        status_code: Optional[int] = None,
        response_headers: Optional[Dict[str, Any]] = None,
    ) -> SiteMetaConsistencyEvidence:
        """Evaluate metadata consistency for a single page audit."""
        eff_status = status_code if status_code is not None else (on_page.status_code if on_page else 200)
        eff_headers = response_headers if response_headers is not None else (on_page.response_headers if on_page else {})
        rec = CrawlRecord(
            url=url,
            normalized_url=UrlNormalizer.normalize_for_crawl(url),
            identity_url=UrlNormalizer.get_url_identity(url),
            crawl_status=CrawlStatus.FETCHED if eff_status < 400 else CrawlStatus.FAILED,
            depth=0,
            status_code=eff_status,
            raw_html=raw_html or "",
            response_headers=eff_headers or {},
        )
        synthetic_crawl = SiteCrawlResult(pages_crawled=1, crawl_records=[rec])
        ev = cls.analyze_site(synthetic_crawl, assign_to_crawl=False)
        ev.scope = "single_page"
        ev.limitations.append(
            "Single-page scope: cross-page duplicate and template detection require multi-page crawl evidence (--deep-crawl)."
        )
        return ev

    @classmethod
    def analyze_site(
        cls,
        site_crawl: SiteCrawlResult,
        assign_to_crawl: bool = True,
    ) -> SiteMetaConsistencyEvidence:
        """Analyze metadata consistency across all records in SiteCrawlResult without network calls."""
        records = site_crawl.crawl_records or []
        if not records:
            ev = SiteMetaConsistencyEvidence(
                status="insufficient_evidence",
                scope="site",
                limitations=["No crawl records available for metadata consistency analysis."],
            )
            if assign_to_crawl:
                site_crawl.meta_consistency_intelligence = ev
            return ev

        from rankintel.engines.content_engine import ContentEngine

        page_records: List[PageMetaConsistencyRecord] = []
        indexable_records: List[PageMetaConsistencyRecord] = []
        missing_title_urls: List[str] = []
        empty_title_urls: List[str] = []
        missing_desc_urls: List[str] = []
        empty_desc_urls: List[str] = []
        divergent_th1_urls: List[str] = []
        low_content_urls: List[str] = []

        cat_counts: Dict[MetaIndexabilityCategory, int] = defaultdict(int)

        for rec in records:
            raw_title, title_status, raw_desc, desc_status, h1s, canon_url, meta_robots, _ = _extract_raw_meta(
                rec.raw_html, rec.url
            )
            x_robots = IndexabilityEngine.parse_x_robots_tag(rec.response_headers)
            category, canon_group = cls._classify_record_indexability(
                rec=rec,
                canon_url=canon_url,
                meta_robots=meta_robots,
                x_robots=x_robots,
                eligibility_map=site_crawl.search_eligibility,
            )
            cat_counts[category] += 1

            norm_title = normalize_meta_text(raw_title)
            norm_desc = normalize_meta_text(raw_desc)

            main_text = ""
            if rec.raw_html and rec.status_code == 200:
                soup = BeautifulSoup(rec.raw_html, "html.parser")
                main_text, _, _ = ContentEngine.extract_main_content(soup)

            th1_status, th1_note = cls._evaluate_title_h1_alignment(raw_title, h1s, main_text)
            mc_status, mc_ratio = cls._evaluate_meta_content_alignment(raw_title, raw_desc, main_text)

            advisory_notes: List[str] = []
            if title_status == MetaPresenceStatus.PRESENT and raw_title is not None:
                if len(raw_title) < META_LENGTH_BOUNDS["title_min"]:
                    advisory_notes.append(
                        f"Advisory display length: title is {len(raw_title)} chars (<{META_LENGTH_BOUNDS['title_min']} chars advisory guideline; not a direct ranking rule)."
                    )
                elif len(raw_title) > META_LENGTH_BOUNDS["title_max"]:
                    advisory_notes.append(
                        f"Advisory display length: title is {len(raw_title)} chars (>{META_LENGTH_BOUNDS['title_max']} chars may truncate in SERPs; not a direct ranking rule)."
                    )
            if desc_status == MetaPresenceStatus.PRESENT and raw_desc is not None:
                if len(raw_desc) < META_LENGTH_BOUNDS["desc_min"]:
                    advisory_notes.append(
                        f"Advisory display length: meta description is {len(raw_desc)} chars (<{META_LENGTH_BOUNDS['desc_min']} chars advisory guideline; not a direct ranking rule)."
                    )
                elif len(raw_desc) > META_LENGTH_BOUNDS["desc_max"]:
                    advisory_notes.append(
                        f"Advisory display length: meta description is {len(raw_desc)} chars (>{META_LENGTH_BOUNDS['desc_max']} chars may truncate in SERPs; not a direct ranking rule)."
                    )

            pm_rec = PageMetaConsistencyRecord(
                url=rec.url,
                http_status=rec.status_code,
                indexability_category=category,
                canonical_url=canon_url,
                canonical_group_target=canon_group,
                raw_title=raw_title,
                normalized_title=norm_title,
                title_status=title_status,
                title_length=len(raw_title) if raw_title is not None else 0,
                raw_meta_description=raw_desc,
                normalized_meta_description=norm_desc,
                meta_description_status=desc_status,
                meta_description_length=len(raw_desc) if raw_desc is not None else 0,
                h1_texts=h1s,
                title_h1_alignment=th1_status,
                title_h1_note=th1_note,
                metadata_content_alignment=mc_status,
                metadata_content_overlap_ratio=mc_ratio,
                advisory_length_notes=advisory_notes,
            )
            page_records.append(pm_rec)

            if category == MetaIndexabilityCategory.INDEXABLE_CANONICAL_CANDIDATE:
                indexable_records.append(pm_rec)
                if title_status == MetaPresenceStatus.MISSING:
                    missing_title_urls.append(rec.url)
                elif title_status == MetaPresenceStatus.EMPTY:
                    empty_title_urls.append(rec.url)
                if desc_status == MetaPresenceStatus.MISSING:
                    missing_desc_urls.append(rec.url)
                elif desc_status == MetaPresenceStatus.EMPTY:
                    empty_desc_urls.append(rec.url)
                if th1_status == MetaTitleH1Alignment.WEAK_OR_DIVERGENT:
                    divergent_th1_urls.append(rec.url)
                if mc_status == MetaContentAlignment.LOW_OVERLAP:
                    low_content_urls.append(rec.url)

        # Cross-page duplicate, near-duplicate, and template detection ONLY on indexable primary pages
        exact_title_clusters, near_title_clusters, title_templates = cls._cluster_metadata_field(
            indexable_records, field="title"
        )
        exact_desc_clusters, near_desc_clusters, desc_templates = cls._cluster_metadata_field(
            indexable_records, field="meta_description"
        )

        findings = cls._build_findings(
            total_inspected=len(page_records),
            indexable_count=len(indexable_records),
            cat_counts=cat_counts,
            missing_title_urls=missing_title_urls,
            empty_title_urls=empty_title_urls,
            missing_desc_urls=missing_desc_urls,
            empty_desc_urls=empty_desc_urls,
            exact_title_clusters=exact_title_clusters,
            near_title_clusters=near_title_clusters,
            exact_desc_clusters=exact_desc_clusters,
            near_desc_clusters=near_desc_clusters,
            title_templates=title_templates,
            desc_templates=desc_templates,
            divergent_th1_urls=divergent_th1_urls,
            low_content_urls=low_content_urls,
        )

        facts = [
            f"Inspected {len(page_records)} crawl record(s): {len(indexable_records)} indexable primary candidate(s), "
            f"{cat_counts[MetaIndexabilityCategory.CANONICALIZED_ELSEWHERE]} canonicalized elsewhere, "
            f"{cat_counts[MetaIndexabilityCategory.NOINDEX]} noindex, "
            f"{cat_counts[MetaIndexabilityCategory.REDIRECTED]} redirected, "
            f"{cat_counts[MetaIndexabilityCategory.BLOCKED]} blocked, "
            f"{cat_counts[MetaIndexabilityCategory.UNAVAILABLE_OR_ERROR]} unavailable/error.",
            f"Indexable title completeness: {len(missing_title_urls)} missing, {len(empty_title_urls)} empty.",
            f"Indexable meta description completeness: {len(missing_desc_urls)} missing, {len(empty_desc_urls)} empty.",
        ]
        observed_measurements = [
            f"Exact duplicate titles: {len(exact_title_clusters)} cluster(s); Near-duplicate titles: {len(near_title_clusters)} cluster(s); Title templates: {len(title_templates)} group(s).",
            f"Exact duplicate descriptions: {len(exact_desc_clusters)} cluster(s); Near-duplicate descriptions: {len(near_desc_clusters)} cluster(s); Description templates: {len(desc_templates)} group(s).",
            f"Title-to-H1 divergent indexable pages: {len(divergent_th1_urls)}; Low metadata-to-content overlap pages: {len(low_content_urls)}.",
        ]

        analyses: List[str] = []
        recommendations: List[str] = []
        if exact_title_clusters or near_title_clusters:
            analyses.append(
                f"Observed {len(exact_title_clusters)} exact and {len(near_title_clusters)} near-duplicate title group(s) among indexable canonical candidates."
            )
            recommendations.append(
                "Differentiate duplicate/near-duplicate <title> tags across distinct indexable pages to reflect each page's unique primary intent."
            )
        if exact_desc_clusters or near_desc_clusters:
            analyses.append(
                f"Observed {len(exact_desc_clusters)} exact and {len(near_desc_clusters)} near-duplicate meta description group(s) among indexable pages."
            )
            recommendations.append(
                "Write unique page-specific meta descriptions for duplicated pages to improve SERP snippet clarity."
            )
        if missing_desc_urls or empty_desc_urls:
            analyses.append(
                f"{len(missing_desc_urls) + len(empty_desc_urls)} indexable page(s) lack a non-empty meta description; search engines will generate snippets dynamically (not a direct ranking penalty)."
            )
            recommendations.append(
                "Consider adding descriptive meta descriptions on priority landing pages lacking them to guide SERP snippet rendering."
            )
        if divergent_th1_urls or low_content_urls:
            analyses.append(
                f"Heuristic lexical inspection observed {len(divergent_th1_urls)} Title-to-H1 divergence(s) and {len(low_content_urls)} low metadata-to-content overlap page(s)."
            )
            recommendations.append(
                "Review flagged pages where titles, H1s, and body copy show minimal shared terms to confirm semantic alignment."
            )
        if not analyses:
            analyses.append("Indexable pages exhibit distinct metadata with no critical duplication or title/H1 divergence observed.")

        limitations = [
            "Title-to-H1 and metadata-to-content alignment use deterministic lexical overlap heuristics; semantic equivalence using synonyms cannot be verified lexically.",
            "Character length notes are advisory SERP display observations and do not represent universal ranking thresholds.",
            "Static crawl HTML was inspected; client-side metadata mutations are reflected only when rendered HTML was captured.",
        ]

        ev = SiteMetaConsistencyEvidence(
            status="success" if indexable_records else ("partial" if page_records else "insufficient_evidence"),
            scope="site",
            total_pages_inspected=len(page_records),
            indexable_pages_count=len(indexable_records),
            canonicalized_elsewhere_count=cat_counts[MetaIndexabilityCategory.CANONICALIZED_ELSEWHERE],
            noindex_pages_count=cat_counts[MetaIndexabilityCategory.NOINDEX],
            redirected_pages_count=cat_counts[MetaIndexabilityCategory.REDIRECTED],
            blocked_pages_count=cat_counts[MetaIndexabilityCategory.BLOCKED],
            unavailable_pages_count=cat_counts[MetaIndexabilityCategory.UNAVAILABLE_OR_ERROR],
            missing_title_urls=missing_title_urls,
            empty_title_urls=empty_title_urls,
            missing_description_urls=missing_desc_urls,
            empty_description_urls=empty_desc_urls,
            exact_duplicate_title_clusters=exact_title_clusters,
            near_duplicate_title_clusters=near_title_clusters,
            exact_duplicate_description_clusters=exact_desc_clusters,
            near_duplicate_description_clusters=near_desc_clusters,
            title_template_groups=title_templates,
            description_template_groups=desc_templates,
            title_h1_divergent_urls=divergent_th1_urls,
            low_content_alignment_urls=low_content_urls,
            page_records=page_records,
            findings=findings,
            facts=facts,
            observed_measurements=observed_measurements,
            analyses=analyses,
            recommendations=recommendations,
            limitations=limitations,
        )
        if assign_to_crawl:
            site_crawl.meta_consistency_intelligence = ev
        return ev

    @staticmethod
    def _classify_record_indexability(
        rec: CrawlRecord,
        canon_url: Optional[str],
        meta_robots: List[str],
        x_robots: List[str],
        eligibility_map: Optional[Dict[str, Any]],
    ) -> Tuple[MetaIndexabilityCategory, Optional[str]]:
        if rec.crawl_status == CrawlStatus.BLOCKED or rec.status_code in (401, 403, 429):
            return MetaIndexabilityCategory.BLOCKED, None
        if rec.crawl_status == CrawlStatus.REDIRECTED or (300 <= rec.status_code <= 399):
            return MetaIndexabilityCategory.REDIRECTED, None
        if (
            rec.crawl_status in (CrawlStatus.FAILED, CrawlStatus.SKIPPED, CrawlStatus.QUEUED)
            or rec.status_code >= 400
            or not rec.raw_html
        ):
            return MetaIndexabilityCategory.UNAVAILABLE_OR_ERROR, None

        elig = (eligibility_map or {}).get(rec.url)
        if elig is not None and getattr(elig, "indexability", None):
            idx_val = elig.indexability.value if hasattr(elig.indexability, "value") else str(elig.indexability)
            if idx_val == "NOINDEX":
                return MetaIndexabilityCategory.NOINDEX, None

        if any(d in IndexabilityEngine.NOINDEX_DIRECTIVES for d in meta_robots + x_robots):
            return MetaIndexabilityCategory.NOINDEX, None

        if canon_url:
            rec_ident = UrlNormalizer.get_url_identity(rec.url)
            canon_ident = UrlNormalizer.get_url_identity(canon_url)
            if rec_ident != canon_ident:
                return MetaIndexabilityCategory.CANONICALIZED_ELSEWHERE, canon_url

        return MetaIndexabilityCategory.INDEXABLE_CANONICAL_CANDIDATE, canon_url or rec.url

    @staticmethod
    def _evaluate_title_h1_alignment(
        raw_title: Optional[str],
        h1s: List[str],
        main_text: str,
    ) -> Tuple[MetaTitleH1Alignment, str]:
        if not raw_title or not h1s:
            return MetaTitleH1Alignment.UNAVAILABLE, "Title or H1 unavailable for alignment check."

        primary_h1 = h1s[0]
        norm_t = normalize_meta_text(raw_title)
        norm_h = normalize_meta_text(primary_h1)
        if norm_t == norm_h:
            return MetaTitleH1Alignment.EXACT_MATCH, "Normalized title and primary H1 match identically."

        t_tokens = set(_meaningful_tokens(raw_title))
        h_tokens = set(_meaningful_tokens(primary_h1))
        if not t_tokens or not h_tokens:
            return MetaTitleH1Alignment.UNAVAILABLE, "Insufficient non-stopword tokens in title or H1."

        shared = t_tokens & h_tokens
        min_len = min(len(t_tokens), len(h_tokens))
        overlap_ratio = len(shared) / min_len if min_len > 0 else 0.0

        if overlap_ratio >= 0.50:
            return MetaTitleH1Alignment.STRONG_OVERLAP, f"Strong lexical overlap ({len(shared)} shared token(s): {', '.join(sorted(shared)[:4])})."

        if shared:
            return (
                MetaTitleH1Alignment.LEGITIMATE_COMPLEMENTARY,
                f"Complementary title/H1 framing sharing {len(shared)} core token(s): {', '.join(sorted(shared)[:4])}.",
            )

        # Zero direct title/H1 token overlap: check if title tokens are actually grounded in page main content
        if main_text and len(main_text.split()) >= 30:
            body_tokens = set(_meaningful_tokens(main_text))
            title_in_body = t_tokens & body_tokens
            if len(title_in_body) >= max(1, len(t_tokens) // 2):
                return (
                    MetaTitleH1Alignment.LEGITIMATE_COMPLEMENTARY,
                    "Title and H1 use distinct phrasing, but title terms align with visible main page copy.",
                )
            return (
                MetaTitleH1Alignment.WEAK_OR_DIVERGENT,
                "Zero non-stopword overlap between title and H1, and title terms are sparse in main body copy.",
            )

        return (
            MetaTitleH1Alignment.LEGITIMATE_COMPLEMENTARY,
            "Title and H1 differ lexically; insufficient main-body evidence to confirm semantic mismatch.",
        )

    @staticmethod
    def _evaluate_meta_content_alignment(
        raw_title: Optional[str],
        raw_desc: Optional[str],
        main_text: str,
    ) -> Tuple[MetaContentAlignment, Optional[float]]:
        if not main_text or len(main_text.split()) < 30:
            return MetaContentAlignment.INSUFFICIENT_EVIDENCE, None

        meta_tokens = set(_meaningful_tokens(raw_title) + _meaningful_tokens(raw_desc))
        if not meta_tokens:
            return MetaContentAlignment.UNAVAILABLE, None

        body_tokens = set(_meaningful_tokens(main_text))
        if not body_tokens:
            return MetaContentAlignment.INSUFFICIENT_EVIDENCE, None

        overlap = len(meta_tokens & body_tokens) / len(meta_tokens)
        overlap_r = round(overlap, 3)
        if overlap >= 0.50:
            return MetaContentAlignment.ALIGNED, overlap_r
        if overlap >= 0.25:
            return MetaContentAlignment.PARTIAL_ALIGNMENT, overlap_r
        if len(main_text.split()) >= 50:
            return MetaContentAlignment.LOW_OVERLAP, overlap_r
        return MetaContentAlignment.INSUFFICIENT_EVIDENCE, overlap_r

    @classmethod
    def _cluster_metadata_field(
        cls,
        records: List[PageMetaConsistencyRecord],
        field: str,
    ) -> Tuple[List[MetaDuplicateCluster], List[MetaDuplicateCluster], List[MetaTemplateGroup]]:
        """Identify exact duplicates, near-duplicates, and repeated templates across indexable records."""
        norm_attr = "normalized_title" if field == "title" else "normalized_meta_description"
        raw_attr = "raw_title" if field == "title" else "raw_meta_description"

        by_norm: Dict[str, List[PageMetaConsistencyRecord]] = defaultdict(list)
        for rec in records:
            n_val = getattr(rec, norm_attr)
            if n_val:
                by_norm[n_val].append(rec)

        exact_clusters: List[MetaDuplicateCluster] = []
        unique_norms: List[Tuple[str, List[PageMetaConsistencyRecord]]] = []

        idx_ex = 1
        for norm_val, group in sorted(by_norm.items()):
            if len(group) > 1:
                canon_groups = {UrlNormalizer.get_url_identity(g.canonical_group_target or g.url) for g in group}
                exact_clusters.append(
                    MetaDuplicateCluster(
                        cluster_id=f"{field}_exact_{idx_ex}",
                        field=field,
                        match_type="EXACT_DUPLICATE",
                        normalized_value=norm_val,
                        raw_samples=list(dict.fromkeys(getattr(g, raw_attr) or "" for g in group))[:5],
                        similarity_score=1.0,
                        affected_urls=[g.url for g in group],
                        canonical_groups_count=len(canon_groups),
                    )
                )
                idx_ex += 1
            unique_norms.append((norm_val, group))

        # Template detection
        templates = cls._detect_templates(records, field=field, raw_attr=raw_attr)
        template_stripped_map: Dict[str, str] = {}
        for rec in records:
            raw_v = getattr(rec, raw_attr) or ""
            stripped = cls._strip_common_suffix(raw_v)
            template_stripped_map[rec.url] = normalize_meta_text(stripped)

        # Near-duplicate clustering across distinct normalized values (>= 4 tokens)
        near_clusters: List[MetaDuplicateCluster] = []
        used_norms: Set[str] = set()
        idx_near = 1
        for i in range(len(unique_norms)):
            norm_a, grp_a = unique_norms[i]
            if norm_a in used_norms or len(norm_a.split()) < 4:
                continue
            cluster_urls = [g.url for g in grp_a]
            raw_samples = [getattr(grp_a[0], raw_attr) or ""]
            matched_norms = [norm_a]
            best_sim = 0.0

            for j in range(i + 1, len(unique_norms)):
                norm_b, grp_b = unique_norms[j]
                if norm_b in used_norms or len(norm_b.split()) < 4:
                    continue
                # Avoid classifying shared brand suffix templates with distinct core page subjects as near-duplicates
                core_a = template_stripped_map.get(grp_a[0].url, norm_a)
                core_b = template_stripped_map.get(grp_b[0].url, norm_b)
                if field == "title" and core_a and core_b and core_a != core_b:
                    core_sim = SequenceMatcher(None, core_a, core_b).ratio()
                    if core_sim < 0.72:
                        continue
                sim = SequenceMatcher(None, norm_a, norm_b).ratio()
                tok_a = set(norm_a.split())
                tok_b = set(norm_b.split())
                jac = len(tok_a & tok_b) / len(tok_a | tok_b) if (tok_a | tok_b) else 0.0
                if sim >= 0.85 or jac >= 0.82:
                    matched_norms.append(norm_b)
                    cluster_urls.extend(g.url for g in grp_b)
                    raw_samples.append(getattr(grp_b[0], raw_attr) or "")
                    best_sim = max(best_sim, round(max(sim, jac), 3))

            if len(matched_norms) > 1:
                used_norms.update(matched_norms)
                near_clusters.append(
                    MetaDuplicateCluster(
                        cluster_id=f"{field}_near_{idx_near}",
                        field=field,
                        match_type="NEAR_DUPLICATE",
                        normalized_value=norm_a,
                        raw_samples=list(dict.fromkeys(raw_samples))[:5],
                        similarity_score=best_sim,
                        affected_urls=cluster_urls,
                        canonical_groups_count=len(cluster_urls),
                    )
                )
                idx_near += 1

        return exact_clusters, near_clusters, templates

    @staticmethod
    def _strip_common_suffix(raw_val: str) -> str:
        for sep in (" | ", " — ", " – ", " - "):
            if sep in raw_val:
                return raw_val.split(sep, 1)[0].strip()
        return raw_val

    @classmethod
    def _detect_templates(
        cls,
        records: List[PageMetaConsistencyRecord],
        field: str,
        raw_attr: str,
    ) -> List[MetaTemplateGroup]:
        templates: List[MetaTemplateGroup] = []
        non_empty = [(r.url, (getattr(r, raw_attr) or "").strip()) for r in records if getattr(r, raw_attr)]
        if len(non_empty) < 3:
            return templates

        # 1. Delimiter suffix pattern (e.g. "{Page} | Brand")
        suffix_buckets: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
        for u, val in non_empty:
            for sep in (" | ", " — ", " – ", " - "):
                if sep in val:
                    prefix, suffix = val.rsplit(sep, 1)
                    if suffix.strip() and prefix.strip():
                        suffix_buckets[f"{{page}}{sep}{suffix.strip()}"].append((u, val))
                    break

        t_idx = 1
        for pat, items in sorted(suffix_buckets.items(), key=lambda kv: len(kv[1]), reverse=True):
            if len(items) >= 3:
                templates.append(
                    MetaTemplateGroup(
                        template_id=f"{field}_tpl_{t_idx}",
                        field=field,
                        template_pattern=pat,
                        page_count=len(items),
                        sample_urls=[u for u, _ in items[:5]],
                        sample_raw_values=[v for _, v in items[:5]],
                    )
                )
                t_idx += 1

        # 2. Shared leading boilerplate prefix (4+ leading words)
        prefix_buckets: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
        for u, val in non_empty:
            words = val.split()
            if len(words) >= 6:
                lead = " ".join(words[:4])
                prefix_buckets[f"{lead} ..."].append((u, val))

        for pat, items in sorted(prefix_buckets.items(), key=lambda kv: len(kv[1]), reverse=True):
            if len(items) >= 3 and len({v for _, v in items}) > 1:
                templates.append(
                    MetaTemplateGroup(
                        template_id=f"{field}_tpl_{t_idx}",
                        field=field,
                        template_pattern=pat,
                        page_count=len(items),
                        sample_urls=[u for u, _ in items[:5]],
                        sample_raw_values=[v for _, v in items[:5]],
                    )
                )
                t_idx += 1

        return templates[:10]

    @staticmethod
    def _build_findings(
        *,
        total_inspected: int,
        indexable_count: int,
        cat_counts: Dict[MetaIndexabilityCategory, int],
        missing_title_urls: List[str],
        empty_title_urls: List[str],
        missing_desc_urls: List[str],
        empty_desc_urls: List[str],
        exact_title_clusters: List[MetaDuplicateCluster],
        near_title_clusters: List[MetaDuplicateCluster],
        exact_desc_clusters: List[MetaDuplicateCluster],
        near_desc_clusters: List[MetaDuplicateCluster],
        title_templates: List[MetaTemplateGroup],
        desc_templates: List[MetaTemplateGroup],
        divergent_th1_urls: List[str],
        low_content_urls: List[str],
    ) -> List[MetaConsistencyFinding]:
        findings: List[MetaConsistencyFinding] = []

        if missing_title_urls or empty_title_urls:
            bad = missing_title_urls + empty_title_urls
            findings.append(
                MetaConsistencyFinding(
                    finding_id="META-TITLE-MISSING-OR-EMPTY",
                    code="MISSING_OR_EMPTY_TITLE",
                    severity="HIGH",
                    evidence_nature="FACT",
                    title=f"{len(bad)} indexable page(s) missing or empty <title> tag",
                    description=f"Observed {len(missing_title_urls)} missing and {len(empty_title_urls)} empty <title> tag(s) across {indexable_count} indexable pages.",
                    affected_urls=bad[:20],
                    supporting_evidence={"missing": len(missing_title_urls), "empty": len(empty_title_urls)},
                    confidence="HIGH",
                )
            )

        if exact_title_clusters:
            affected = [u for c in exact_title_clusters for u in c.affected_urls]
            findings.append(
                MetaConsistencyFinding(
                    finding_id="META-TITLE-EXACT-DUP",
                    code="EXACT_DUPLICATE_TITLES",
                    severity="HIGH",
                    evidence_nature="FACT",
                    title=f"{len(exact_title_clusters)} exact duplicate <title> cluster(s) across indexable pages",
                    description=f"Found {len(exact_title_clusters)} identical normalized title(s) shared across {len(affected)} indexable canonical-candidate URL(s).",
                    affected_urls=affected[:20],
                    supporting_evidence={"clusters": [c.model_dump() for c in exact_title_clusters[:5]]},
                    confidence="HIGH",
                )
            )

        if near_title_clusters:
            affected = [u for c in near_title_clusters for u in c.affected_urls]
            findings.append(
                MetaConsistencyFinding(
                    finding_id="META-TITLE-NEAR-DUP",
                    code="NEAR_DUPLICATE_TITLES",
                    severity="MEDIUM",
                    evidence_nature="OBSERVED_MEASUREMENT",
                    title=f"{len(near_title_clusters)} near-duplicate <title> cluster(s) across indexable pages",
                    description=f"Detected {len(near_title_clusters)} near-duplicate title group(s) (similarity >= 0.82) across {len(affected)} indexable page(s).",
                    affected_urls=affected[:20],
                    supporting_evidence={"clusters": [c.model_dump() for c in near_title_clusters[:5]]},
                    confidence="MEDIUM",
                    limitations=["Near-duplicate detection uses lexical similarity; inspect whether subtle differentiators (e.g. model/location) are intentionally sufficient."],
                )
            )

        if exact_desc_clusters:
            affected = [u for c in exact_desc_clusters for u in c.affected_urls]
            findings.append(
                MetaConsistencyFinding(
                    finding_id="META-DESC-EXACT-DUP",
                    code="EXACT_DUPLICATE_DESCRIPTIONS",
                    severity="MEDIUM",
                    evidence_nature="FACT",
                    title=f"{len(exact_desc_clusters)} exact duplicate meta description cluster(s)",
                    description=f"Found {len(exact_desc_clusters)} identical normalized meta description(s) shared across {len(affected)} indexable page(s).",
                    affected_urls=affected[:20],
                    supporting_evidence={"clusters": [c.model_dump() for c in exact_desc_clusters[:5]]},
                    confidence="HIGH",
                )
            )

        if near_desc_clusters:
            affected = [u for c in near_desc_clusters for u in c.affected_urls]
            findings.append(
                MetaConsistencyFinding(
                    finding_id="META-DESC-NEAR-DUP",
                    code="NEAR_DUPLICATE_DESCRIPTIONS",
                    severity="MEDIUM",
                    evidence_nature="OBSERVED_MEASUREMENT",
                    title=f"{len(near_desc_clusters)} near-duplicate meta description cluster(s)",
                    description=f"Detected {len(near_desc_clusters)} near-duplicate meta description group(s) across {len(affected)} indexable page(s).",
                    affected_urls=affected[:20],
                    supporting_evidence={"clusters": [c.model_dump() for c in near_desc_clusters[:5]]},
                    confidence="MEDIUM",
                )
            )

        if missing_desc_urls or empty_desc_urls:
            bad = missing_desc_urls + empty_desc_urls
            findings.append(
                MetaConsistencyFinding(
                    finding_id="META-DESC-MISSING-OR-EMPTY",
                    code="MISSING_OR_EMPTY_META_DESCRIPTION",
                    severity="LOW",
                    evidence_nature="FACT",
                    title=f"{len(bad)} indexable page(s) without a non-empty meta description",
                    description="Meta descriptions are missing or empty on these indexable pages. Search engines will generate snippets automatically; this is a snippet-control observation, not a direct ranking penalty.",
                    affected_urls=bad[:20],
                    supporting_evidence={"missing": len(missing_desc_urls), "empty": len(empty_desc_urls)},
                    confidence="HIGH",
                )
            )

        if title_templates or desc_templates:
            findings.append(
                MetaConsistencyFinding(
                    finding_id="META-TEMPLATES-OBSERVED",
                    code="META_TEMPLATE_PATTERN_OBSERVED",
                    severity="INFO",
                    evidence_nature="OBSERVED_MEASUREMENT",
                    title=f"Repeated metadata templates observed ({len(title_templates)} title, {len(desc_templates)} description)",
                    description="Shared title suffixes or boilerplate description prefixes are consistent with programmatic/CMS templates; distinct page slots remain differentiated.",
                    affected_urls=[],
                    supporting_evidence={
                        "title_templates": [t.template_pattern for t in title_templates[:5]],
                        "description_templates": [t.template_pattern for t in desc_templates[:5]],
                    },
                    confidence="HIGH",
                )
            )

        if divergent_th1_urls:
            findings.append(
                MetaConsistencyFinding(
                    finding_id="META-TITLE-H1-DIVERGENCE",
                    code="TITLE_H1_DIVERGENT",
                    severity="LOW",
                    evidence_nature="ANALYSIS",
                    title=f"{len(divergent_th1_urls)} page(s) show divergent title vs H1 and sparse body grounding",
                    description="Title and primary H1 share zero non-stopword terms and title terms were sparse in main body copy.",
                    affected_urls=divergent_th1_urls[:20],
                    confidence="MEDIUM",
                    limitations=["Lexical token comparison cannot detect synonym-based semantic equivalence."],
                )
            )

        if low_content_urls:
            findings.append(
                MetaConsistencyFinding(
                    finding_id="META-CONTENT-LOW-OVERLAP",
                    code="META_CONTENT_LOW_OVERLAP",
                    severity="LOW",
                    evidence_nature="ANALYSIS",
                    title=f"{len(low_content_urls)} page(s) show low lexical overlap between metadata and visible body copy",
                    description="Fewer than 25% of meaningful title/description tokens appeared in extracted main content.",
                    affected_urls=low_content_urls[:20],
                    confidence="LOW",
                    limitations=["Static body extraction may miss client-rendered copy or synonymous terminology."],
                )
            )

        non_indexable = (
            cat_counts[MetaIndexabilityCategory.CANONICALIZED_ELSEWHERE]
            + cat_counts[MetaIndexabilityCategory.NOINDEX]
            + cat_counts[MetaIndexabilityCategory.REDIRECTED]
            + cat_counts[MetaIndexabilityCategory.BLOCKED]
            + cat_counts[MetaIndexabilityCategory.UNAVAILABLE_OR_ERROR]
        )
        if non_indexable > 0:
            findings.append(
                MetaConsistencyFinding(
                    finding_id="META-EXCLUDED-CONTEXT",
                    code="NON_INDEXABLE_PAGES_SEPARATED",
                    severity="INFO",
                    evidence_nature="FACT",
                    title=f"Separated {non_indexable} non-primary/non-indexable URL(s) from duplicate metadata checks",
                    description=(
                        f"Excluded {cat_counts[MetaIndexabilityCategory.CANONICALIZED_ELSEWHERE]} canonicalized-elsewhere, "
                        f"{cat_counts[MetaIndexabilityCategory.NOINDEX]} noindex, "
                        f"{cat_counts[MetaIndexabilityCategory.REDIRECTED]} redirected, "
                        f"{cat_counts[MetaIndexabilityCategory.BLOCKED]} blocked, and "
                        f"{cat_counts[MetaIndexabilityCategory.UNAVAILABLE_OR_ERROR]} unavailable/error URL(s) from indexable duplicate clustering."
                    ),
                    affected_urls=[],
                    confidence="HIGH",
                )
            )

        return findings
