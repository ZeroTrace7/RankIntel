"""
Milestone 7 - Crawl Efficiency Analyzer (`CrawlEfficiencyAnalyzer`).

Evaluates URL discovery, normalization, duplication, crawl depth & reachability,
orphan detection (strictly gated on crawl completeness), internal-link graph
quality (template vs contextual links, dead ends, disconnected components),
and sitemap-to-crawl reconciliation from already-collected crawl evidence.

Zero additional HTTP requests. Zero website modifications. Formula-invariant.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qsl, urlsplit

import networkx as nx
from bs4 import BeautifulSoup

from rankintel.analyzers.indexability_engine import IndexabilityEngine
from rankintel.analyzers.link_graph_engine import InternalLinkGraphEngine
from rankintel.crawler.normalizer import TRACKING_QUERY_PARAMS, UrlNormalizer
from rankintel.models.schema import (
    CrawlDepthDistribution,
    CrawlEfficiencyEvidence,
    CrawlEfficiencyFinding,
    CrawlEfficiencyThresholds,
    CrawlRecord,
    CrawlStatus,
    CrawlUrlNormalizationEvidence,
    IndexabilityStatus,
    InternalLinkGraphEvidence,
    Milestone7Status,
    OrphanPageEvidence,
    SitemapCrawlReconciliation,
    SiteCrawlResult,
)


class CrawlEfficiencyAnalyzer:
    """Deterministic analyzer for URL discovery, crawl structure, and link graph efficiency."""

    FORMULA_DEFINITIONS: Dict[str, str] = {
        "crawl_completion_rate": "pages_crawled / pages_discovered (0.0 when pages_discovered == 0)",
        "duplicate_discovery_ratio": "duplicate_discovery_encounters / total_raw_discoveries (0.0 when total_raw_discoveries == 0)",
        "internal_link_reachability_rate": "internal_link_reachable_count / total_unique_normalized_urls",
        "confirmed_orphan_rule": "non_homepage AND inbound_internal_links == 0 AND completeness_status in (COMPLETE, CRAWL_COMPLETE) AND remaining_frontier == 0",
        "potential_orphan_rule": "non_homepage AND inbound_internal_links == 0 AND crawl is incomplete/partial/truncated",
        "excessive_depth_rule": "min_observed_depth > thresholds.excessive_depth_threshold (advisory; deep pages are not automatically SEO defects)",
    }

    @classmethod
    def _strip_www(cls, netloc: str) -> str:
        low = (netloc or "").lower().strip()
        return low[4:] if low.startswith("www.") else low

    @classmethod
    def _infer_root_url(cls, site_crawl: SiteCrawlResult) -> Optional[str]:
        if site_crawl.link_graph and site_crawl.link_graph.root_url:
            return site_crawl.link_graph.root_url
        for rec in site_crawl.crawl_records or []:
            if rec.discovery_source == "seed" or rec.depth == 0:
                return rec.url
        if site_crawl.crawl_records:
            return site_crawl.crawl_records[0].url
        if site_crawl.pages:
            return site_crawl.pages[0].url
        return None

    @classmethod
    def _classify_single_url_variants(
        cls,
        raw_url: str,
        norm_url: str,
        tracking_list: List[Dict[str, str]],
        fragment_list: List[Dict[str, str]],
        meaningful_q_set: Set[str],
        seen_raw: Set[str],
    ) -> None:
        if not raw_url or raw_url in seen_raw:
            return
        seen_raw.add(raw_url)
        parsed = urlsplit(raw_url)
        if parsed.fragment:
            fragment_list.append(
                {"raw_url": raw_url, "normalized_url": norm_url, "fragment": f"#{parsed.fragment}"}
            )
        if parsed.query:
            params = parse_qsl(parsed.query, keep_blank_values=True)
            tracking_found = [
                k for k, _ in params
                if k.lower() in TRACKING_QUERY_PARAMS or k.lower().startswith("utm_")
            ]
            non_tracking = [
                k for k, _ in params
                if not (k.lower() in TRACKING_QUERY_PARAMS or k.lower().startswith("utm_"))
            ]
            if tracking_found:
                tracking_list.append(
                    {
                        "raw_url": raw_url,
                        "normalized_url": norm_url,
                        "tracking_params": ",".join(sorted(set(tracking_found))),
                    }
                )
            if non_tracking and norm_url:
                meaningful_q_set.add(norm_url)

    @classmethod
    def _is_crawl_complete(cls, site_crawl: SiteCrawlResult) -> bool:
        comp = str(site_crawl.completeness_status or "").strip().upper()
        if comp not in ("COMPLETE", "COMPLETED", "CRAWL_COMPLETE"):
            return False
        if int(site_crawl.remaining_frontier or 0) > 0:
            return False
        return True

    @classmethod
    def _extract_noindex(cls, rec: CrawlRecord, site_crawl: SiteCrawlResult) -> bool:
        if rec.raw_html:
            meta_robots = IndexabilityEngine.parse_meta_robots(rec.raw_html)
            if any("noindex" in str(d).lower() for d in meta_robots):
                return True
        if rec.response_headers:
            x_robots = IndexabilityEngine.parse_x_robots_tag(rec.response_headers)
            if any("noindex" in str(d).lower() for d in x_robots):
                return True
        norm_u = UrlNormalizer.normalize_for_crawl(rec.url) or rec.url
        elig = (
            (site_crawl.search_eligibility or {}).get(rec.url)
            or (site_crawl.search_eligibility or {}).get(rec.identity_url)
            or (site_crawl.search_eligibility or {}).get(norm_u)
        )
        if elig is not None:
            if getattr(elig, "indexability", None) == IndexabilityStatus.NOINDEX:
                return True
            for d in getattr(elig, "meta_robots_directives", []) or []:
                if "noindex" in str(d).lower():
                    return True
            for d in getattr(elig, "x_robots_tag_directives", []) or []:
                if "noindex" in str(d).lower():
                    return True
        return False

    @classmethod
    def _extract_canonical(cls, rec: CrawlRecord, site_crawl: SiteCrawlResult) -> Optional[str]:
        cc = (
            (site_crawl.canonical_chains or {}).get(rec.url)
            or (site_crawl.canonical_chains or {}).get(rec.identity_url)
            or (site_crawl.canonical_chains or {}).get(rec.normalized_url)
        )
        if cc and (cc.final_canonical or cc.declared_canonical):
            return cc.final_canonical or cc.declared_canonical
        if rec.raw_html:
            return IndexabilityEngine.parse_canonical_tag(rec.raw_html, rec.redirect_url or rec.url)
        return None

    @classmethod
    def _is_blocked_record(cls, rec: CrawlRecord) -> bool:
        if rec.crawl_status == CrawlStatus.BLOCKED:
            return True
        if rec.status_code in (403, 429):
            return True
        if rec.retrieval_readiness and getattr(rec.retrieval_readiness, "waf_challenge_detected", False):
            return True
        return False

    @classmethod
    def analyze_site(
        cls,
        site_crawl: Optional[SiteCrawlResult],
        thresholds: Optional[CrawlEfficiencyThresholds] = None,
    ) -> CrawlEfficiencyEvidence:
        """Analyze complete collected SiteCrawlResult without performing network I/O."""
        cfg = thresholds or CrawlEfficiencyThresholds()

        if site_crawl is None:
            return CrawlEfficiencyEvidence(
                status=Milestone7Status.INSUFFICIENT_EVIDENCE,
                scope="site",
                thresholds=cfg,
                formula_definitions=dict(cls.FORMULA_DEFINITIONS),
                unknowns=["No SiteCrawlResult was provided to CrawlEfficiencyAnalyzer."],
                unavailable_items=["Site crawl records, link graph, and sitemap evidence are unavailable."],
                limitations=["Run a multi-page crawl (--deep-crawl) to populate SiteCrawlResult."],
            )

        records: List[CrawlRecord] = list(site_crawl.crawl_records or [])
        sr_existing = site_crawl.sitemap_reconciliation
        sitemap_url_map = dict(sr_existing.sitemap_urls or {}) if sr_existing else {}
        comp_status = str(site_crawl.completeness_status or "UNKNOWN").upper()
        crawl_complete = cls._is_crawl_complete(site_crawl)

        fetched_success = [
            r for r in records
            if (200 <= int(r.status_code or 0) < 300) and not cls._is_blocked_record(r)
        ]

        if comp_status in ("BLOCKED", "CRAWL_BLOCKED") or (
            records and len(fetched_success) == 0 and any(cls._is_blocked_record(r) for r in records)
        ):
            status = Milestone7Status.BLOCKED
        elif not records and not sitemap_url_map and site_crawl.link_graph is None and not site_crawl.pages:
            return CrawlEfficiencyEvidence(
                status=Milestone7Status.INSUFFICIENT_EVIDENCE,
                scope="site",
                completeness_status=comp_status,
                thresholds=cfg,
                formula_definitions=dict(cls.FORMULA_DEFINITIONS),
                unknowns=["SiteCrawlResult contained no crawl records, sitemap URLs, or link graph."],
                unavailable_items=["Crawl records", "Internal link graph", "Sitemap inventory"],
                limitations=["Deep crawl produced zero inspectable page records."],
            )
        elif crawl_complete:
            status = Milestone7Status.SUCCESS
        else:
            status = Milestone7Status.PARTIAL

        raw_root = cls._infer_root_url(site_crawl)
        homepage_norm = (UrlNormalizer.normalize_for_crawl(raw_root) or raw_root) if raw_root else None

        # ------------------------------------------------------------------
        # A. URL Discovery & Duplication
        # ------------------------------------------------------------------
        tracking_variants: List[Dict[str, str]] = []
        fragment_variants: List[Dict[str, str]] = []
        meaningful_q_urls: Set[str] = set()
        seen_raw_urls: Set[str] = set()
        all_raw_pool: List[str] = []

        def _register_raw(raw_u: Optional[str], parent_u: Optional[str] = None) -> Optional[str]:
            if not raw_u or not isinstance(raw_u, str):
                return None
            norm_u = UrlNormalizer.normalize_for_crawl(raw_u, parent_url=parent_u) or raw_u
            all_raw_pool.append(raw_u)
            cls._classify_single_url_variants(
                raw_u, norm_u, tracking_variants, fragment_variants, meaningful_q_urls, seen_raw_urls
            )
            return norm_u

        norm_to_raw_variants: Dict[str, Set[str]] = defaultdict(set)
        compare_groups: Dict[Tuple[str, str, str], Set[str]] = defaultdict(set)
        proto_groups: Dict[Tuple[str, str, str], Set[str]] = defaultdict(set)
        apex_groups: Dict[Tuple[str, str, str], Set[str]] = defaultdict(set)

        canonical_aliases: List[Dict[str, str]] = []
        redirect_aliases: List[Dict[str, str]] = []
        duplicate_path_query_variants: List[Dict[str, str]] = []
        rec_by_norm: Dict[str, CrawlRecord] = {}

        for rec in records:
            base_u = rec.redirect_url or rec.url
            r_norm = _register_raw(rec.url) or rec.identity_url or rec.normalized_url
            if r_norm:
                rec_by_norm.setdefault(r_norm, rec)
                norm_to_raw_variants[r_norm].add(rec.url)
            if rec.redirect_url:
                fn = _register_raw(rec.redirect_url)
                if fn and fn != r_norm:
                    redirect_aliases.append(
                        {"from_url": rec.url, "to_url": rec.redirect_url, "status_code": str(rec.status_code or "3xx")}
                    )
            can_raw = cls._extract_canonical(rec, site_crawl)
            if can_raw:
                cn = _register_raw(can_raw, parent_u=base_u)
                target_cmp = UrlNormalizer.normalize_for_crawl(base_u) or base_u
                if cn and cn != target_cmp:
                    canonical_aliases.append(
                        {"page_url": rec.url, "canonical_target": can_raw, "normalized_target": cn}
                    )
            if rec.parent_url and rec.parent_url.startswith("http"):
                _register_raw(rec.parent_url)
            for href in rec.discovered_links or []:
                dn = _register_raw(href, parent_u=base_u)
                if dn:
                    norm_to_raw_variants[dn].add(href)

        for sm_key, sm_rec in sitemap_url_map.items():
            sm_u = getattr(sm_rec, "loc", None) or getattr(sm_rec, "url", None) or sm_key
            sn = _register_raw(sm_u)
            if sn:
                norm_to_raw_variants[sn].add(sm_u)
        if sr_existing:
            for u in sr_existing.uncrawled_sitemap_urls or []:
                un = _register_raw(u)
                if un:
                    norm_to_raw_variants[un].add(u)

        for _k, rc in (site_crawl.redirect_chains or {}).items():
            src = getattr(rc, "initial_url", None)
            dst = getattr(rc, "final_url", None)
            if src and dst and UrlNormalizer.normalize_for_crawl(src) != UrlNormalizer.normalize_for_crawl(dst):
                redirect_aliases.append({"from_url": str(src), "to_url": str(dst), "status_code": "3xx"})
        for _k, cc in (site_crawl.canonical_chains or {}).items():
            src = getattr(cc, "source_url", None)
            dst = getattr(cc, "final_canonical", None) or getattr(cc, "declared_canonical", None)
            if src and dst and UrlNormalizer.normalize_for_crawl(src) != UrlNormalizer.normalize_for_crawl(dst):
                canonical_aliases.append(
                    {"page_url": str(src), "canonical_target": str(dst), "normalized_target": UrlNormalizer.normalize_for_crawl(str(dst)) or str(dst)}
                )

        # Also incorporate HygieneAnomalies observed by CrawlFrontier
        for ha in site_crawl.hygiene_anomalies or []:
            _register_raw(ha.primary_url)
            _register_raw(ha.duplicate_url)

        def _dedup_dicts(items: List[Dict[str, str]]) -> List[Dict[str, str]]:
            out: List[Dict[str, str]] = []
            seen: Set[Tuple[Tuple[str, str], ...]] = set()
            for item in items:
                k = tuple(sorted(item.items()))
                if k not in seen:
                    seen.add(k)
                    out.append(item)
            return out

        redirect_aliases = _dedup_dicts(redirect_aliases)
        canonical_aliases = _dedup_dicts(canonical_aliases)

        # Group observed internal URLs across variant dimensions
        for raw_u in sorted(seen_raw_urls):
            if not raw_u.startswith(("http://", "https://")):
                continue
            if homepage_norm and not UrlNormalizer.is_same_domain(raw_u, homepage_norm, allow_subdomains=True):
                continue
            sp = urlsplit(raw_u)
            bare_host = cls._strip_www(sp.netloc)
            scheme = (sp.scheme or "https").lower()
            path = sp.path or "/"
            stripped_path = path.rstrip("/") if path != "/" else "/"
            sorted_q = "&".join(f"{k}={v}" for k, v in sorted(parse_qsl(sp.query, keep_blank_values=True)))

            compare_groups[(scheme, bare_host, sorted_q)].add(raw_u)
            proto_groups[(bare_host, stripped_path, sorted_q)].add(raw_u)
            apex_groups[(bare_host, stripped_path, sorted_q)].add(raw_u)

        trailing_slash_variants: List[Dict[str, str]] = []
        for (_sch, _bh, _sq), urls in compare_groups.items():
            by_stripped: Dict[str, List[str]] = defaultdict(list)
            for u in sorted(urls):
                p = urlsplit(u).path or "/"
                st = p.rstrip("/") if p != "/" else "/"
                by_stripped[st].append(u)
            for _st, grp in by_stripped.items():
                paths = {urlsplit(u).path or "/" for u in grp}
                if len(paths) > 1:
                    trailing_slash_variants.append({"canonical_candidate": grp[0], "variants": ", ".join(grp)})

        http_https_variants: List[Dict[str, str]] = []
        for (_bh, _sp, _sq), urls in proto_groups.items():
            schemes = {(urlsplit(u).scheme or "").lower() for u in urls}
            if len(schemes) > 1:
                sorted_u = sorted(urls)
                http_https_variants.append({"primary": sorted_u[0], "variants": ", ".join(sorted_u)})

        apex_www_variants: List[Dict[str, str]] = []
        for (_sch, _sp, _sq), urls in apex_groups.items():
            hosts = {urlsplit(u).netloc.lower() for u in urls}
            if len(hosts) > 1:
                sorted_u = sorted(urls)
                apex_www_variants.append({"primary": sorted_u[0], "variants": ", ".join(sorted_u)})

        for norm_u, raw_set in sorted(norm_to_raw_variants.items()):
            for r in sorted(raw_set):
                if r == norm_u or urlsplit(r).fragment:
                    continue
                sp_r = urlsplit(r)
                sp_n = urlsplit(norm_u)
                if sp_r.netloc.lower() == sp_n.netloc.lower() and sp_r.scheme.lower() == sp_n.scheme.lower():
                    if sp_r.path.rstrip("/") == sp_n.path.rstrip("/") and sp_r.query != sp_n.query:
                        duplicate_path_query_variants.append({"raw_url": r, "normalized_url": norm_u})
                    elif sp_r.path != sp_n.path and sp_r.path.lower() == sp_n.path.lower():
                        duplicate_path_query_variants.append({"raw_url": r, "normalized_url": norm_u})
        duplicate_path_query_variants = _dedup_dicts(duplicate_path_query_variants)

        sitemap_norm_urls: Set[str] = {
            UrlNormalizer.normalize_for_crawl(getattr(v, "loc", None) or getattr(v, "url", None) or k) or k
            for k, v in sitemap_url_map.items()
        }
        internal_norm_urls: Set[str] = set()
        for u in list(rec_by_norm.keys()) + list(sitemap_norm_urls):
            if u and (not homepage_norm or UrlNormalizer.is_same_domain(u, homepage_norm, allow_subdomains=True)):
                internal_norm_urls.add(u)

        total_unique_norm = max(int(site_crawl.pages_discovered or 0), len(internal_norm_urls))
        total_raw_disc = max(int(site_crawl.raw_link_encounters or 0), len(all_raw_pool), total_unique_norm)
        dup_encounters = max(int(site_crawl.pages_duplicate or 0), max(0, total_raw_disc - total_unique_norm))
        dup_ratio = round(dup_encounters / total_raw_disc, 4) if total_raw_disc > 0 else 0.0

        rejected_excluded: Dict[str, int] = {}
        for label, val in (
            ("blocked_by_robots_or_waf", int(site_crawl.pages_blocked or 0)),
            ("skipped_by_rules", int(site_crawl.pages_skipped or 0)),
            ("non_html_skipped", int(site_crawl.pages_non_html or 0)),
            ("fetch_failed", int(site_crawl.pages_failed or 0)),
            ("remaining_frontier", int(site_crawl.remaining_frontier or 0)),
        ):
            if val > 0:
                rejected_excluded[label] = val

        url_norm_evidence = CrawlUrlNormalizationEvidence(
            total_raw_discoveries=total_raw_disc,
            total_unique_normalized_urls=total_unique_norm,
            duplicate_discovery_encounters=dup_encounters,
            duplicate_discovery_ratio=dup_ratio,
            tracking_parameter_variants=_dedup_dicts(tracking_variants),
            trailing_slash_variants=trailing_slash_variants,
            fragment_only_variants=_dedup_dicts(fragment_variants),
            http_https_variants=http_https_variants,
            apex_www_variants=apex_www_variants,
            canonical_aliases=canonical_aliases,
            redirect_aliases=redirect_aliases,
            duplicate_path_query_variants=duplicate_path_query_variants,
            meaningful_query_param_urls=sorted(meaningful_q_urls),
            rejected_or_excluded_urls=rejected_excluded,
        )

        # ------------------------------------------------------------------
        # B & D. Link Graph & Depth Reachability
        # ------------------------------------------------------------------
        graph: Optional[nx.DiGraph] = None
        lg = site_crawl.link_graph
        if records:
            try:
                graph, root_norm_g, built_lg = InternalLinkGraphEngine.build_graph(
                    records, root_url=raw_root, allow_subdomains=False
                )
                if root_norm_g:
                    homepage_norm = root_norm_g
                if lg is None:
                    lg = built_lg
            except Exception:
                graph = None

        inbound_links: Dict[str, int] = {}
        outbound_links: Dict[str, int] = {}
        click_depths: Dict[str, Optional[int]] = {}
        disconnected_components_count = 0
        total_nodes = 0
        total_unique_edges = 0

        if graph is not None and graph.number_of_nodes() > 0:
            total_nodes = graph.number_of_nodes()
            total_unique_edges = graph.number_of_edges()
            disconnected_components_count = nx.number_weakly_connected_components(graph)
            for node in sorted(graph.nodes()):
                inbound_links[node] = int(graph.in_degree(node))
                outbound_links[node] = int(graph.out_degree(node))
            if homepage_norm and homepage_norm in graph:
                lengths = nx.single_source_shortest_path_length(graph, homepage_norm)
                for node in graph.nodes():
                    click_depths[node] = int(lengths[node]) if node in lengths else None
            elif lg and lg.nodes:
                for node, info in lg.nodes.items():
                    click_depths[node] = info.click_depth
        elif lg is not None:
            total_nodes = int(lg.total_nodes or 0)
            total_unique_edges = int(lg.total_internal_edges or 0)
            disconnected_components_count = int(lg.weakly_connected_components or 0)
            for node, info in (lg.nodes or {}).items():
                inbound_links[node] = int(info.inbound_internal_count)
                outbound_links[node] = int(info.outbound_internal_count)
                click_depths[node] = info.click_depth

        min_depth_by_url: Dict[str, Optional[int]] = {}
        all_depth_urls: Set[str] = set(rec_by_norm.keys()) | set(click_depths.keys())
        for u in sorted(all_depth_urls):
            cd = click_depths.get(u)
            rec = rec_by_norm.get(u)
            rd = rec.depth if rec is not None else None
            if cd is not None:
                min_depth_by_url[u] = cd
            elif rd is not None:
                min_depth_by_url[u] = rd
            else:
                min_depth_by_url[u] = None

        if homepage_norm and homepage_norm in min_depth_by_url and min_depth_by_url[homepage_norm] is None:
            min_depth_by_url[homepage_norm] = 0
        homepage_depth = min_depth_by_url.get(homepage_norm) if homepage_norm else None

        numeric_depths = [d for d in min_depth_by_url.values() if d is not None]
        max_depth = max(numeric_depths) if numeric_depths else None
        avg_depth = round(sum(numeric_depths) / len(numeric_depths), 2) if numeric_depths else None

        pages_by_depth: Dict[str, int] = {}
        for d in min_depth_by_url.values():
            key = str(d) if d is not None else "unreachable"
            pages_by_depth[key] = pages_by_depth.get(key, 0) + 1

        excessive_depth_urls = sorted(
            u for u, d in min_depth_by_url.items()
            if d is not None and d > cfg.excessive_depth_threshold
        )

        internal_reachable: Set[str] = {u for u, d in click_depths.items() if d is not None}
        if not internal_reachable and homepage_norm and homepage_norm in min_depth_by_url:
            for u in rec_by_norm:
                if u == homepage_norm or inbound_links.get(u, 0) > 0:
                    internal_reachable.add(u)

        sitemap_only_set: Set[str] = set()
        for u, rec in rec_by_norm.items():
            if rec.discovery_source == "sitemap" and inbound_links.get(u, 0) == 0:
                sitemap_only_set.add(u)
        if sr_existing:
            for u in sr_existing.uncrawled_sitemap_urls or []:
                nu = UrlNormalizer.normalize_for_crawl(u) or u
                if nu != homepage_norm and inbound_links.get(nu, 0) == 0:
                    sitemap_only_set.add(nu)
        for sm_u in sitemap_norm_urls:
            if sm_u != homepage_norm and inbound_links.get(sm_u, 0) == 0 and total_unique_edges > 0:
                sitemap_only_set.add(sm_u)

        internal_disc_count = max(
            0,
            len([u for u in rec_by_norm if u not in sitemap_only_set]),
        )

        depth_distribution = CrawlDepthDistribution(
            homepage_url=homepage_norm,
            homepage_depth=homepage_depth,
            max_observed_depth=max_depth,
            average_depth=avg_depth,
            excessive_depth_threshold=cfg.excessive_depth_threshold,
            pages_by_depth=pages_by_depth,
            min_depth_by_url=min_depth_by_url,
            internal_link_reachable_count=len(internal_reachable),
            sitemap_only_count=max(int(site_crawl.sitemap_only_urls or 0), len(sitemap_only_set)),
            internal_link_discovered_count=internal_disc_count,
            excessive_depth_urls=excessive_depth_urls,
        )

        # ------------------------------------------------------------------
        # C. Orphan Page Detection (Strict Completeness Gating)
        # ------------------------------------------------------------------
        has_link_graph_evidence = bool(
            total_unique_edges > 0
            or any(v > 0 for v in inbound_links.values())
            or any(rec.discovered_links for rec in records)
        )
        confirmed_orphans: List[str] = []
        potential_orphans_incomplete: List[str] = []
        external_ref_only: List[str] = []
        missing_lg_evidence: List[str] = []

        candidate_pages: Set[str] = set(rec_by_norm.keys()) | sitemap_norm_urls
        if homepage_norm:
            candidate_pages.discard(homepage_norm)

        for u in sorted(candidate_pages):
            rec = rec_by_norm.get(u)
            if rec is not None and rec.status_code is not None and rec.status_code >= 300:
                continue
            if inbound_links.get(u, 0) > 0:
                continue

            if not has_link_graph_evidence and candidate_pages:
                missing_lg_evidence.append(u)
                continue

            if rec is not None and "external" in str(rec.discovery_source or "").lower():
                external_ref_only.append(u)
                continue

            if crawl_complete:
                confirmed_orphans.append(u)
            else:
                potential_orphans_incomplete.append(u)

        if not has_link_graph_evidence and candidate_pages:
            orphan_note = (
                "Link-graph evidence is missing across inspected pages; 0-inlink pages are classified under "
                "missing_link_graph_evidence_urls rather than confirmed orphans."
            )
        elif crawl_complete:
            orphan_note = (
                f"Crawl completeness is {comp_status} with 0 remaining frontier URLs; non-homepage pages with 0 "
                "internal inlinks are classified as confirmed_orphan_urls."
            )
        else:
            orphan_note = (
                f"Crawl completeness is {comp_status} (remaining_frontier={site_crawl.remaining_frontier}); 0-inlink pages "
                "cannot be declared definitively orphaned and are downgraded to potential_orphan_incomplete_crawl_urls."
            )

        orphan_evidence = OrphanPageEvidence(
            crawl_complete=crawl_complete,
            confirmed_orphan_urls=confirmed_orphans,
            potential_orphan_incomplete_crawl_urls=potential_orphans_incomplete,
            sitemap_only_discovery_urls=sorted(sitemap_only_set),
            external_reference_only_urls=external_ref_only,
            missing_link_graph_evidence_urls=missing_lg_evidence,
            classification_note=orphan_note,
        )

        # ------------------------------------------------------------------
        # D. Internal-Link Graph Quality (Template vs Contextual, Dead Ends)
        # ------------------------------------------------------------------
        template_links_count = 0
        contextual_links_count = 0
        target_page_frequency: Dict[str, int] = defaultdict(int)
        html_pages_with_links = 0

        for rec in records:
            if rec.raw_html:
                try:
                    soup = BeautifulSoup(rec.raw_html, "html.parser")
                    for a in soup.find_all("a", href=True):
                        href = (a.get("href") or "").strip()
                        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
                            continue
                        norm_t = UrlNormalizer.normalize_for_crawl(href, parent_url=rec.redirect_url or rec.url)
                        if not norm_t or (homepage_norm and not UrlNormalizer.is_same_domain(norm_t, homepage_norm)):
                            continue
                        if a.find_parent(["nav", "header", "footer"]):
                            template_links_count += 1
                        else:
                            contextual_links_count += 1
                except Exception:
                    pass
            if rec.discovered_links:
                html_pages_with_links += 1
                seen_targets_on_page: Set[str] = set()
                for tgt in rec.discovered_links:
                    nt = UrlNormalizer.normalize_for_crawl(tgt, parent_url=rec.url) or tgt
                    seen_targets_on_page.add(nt)
                for nt in seen_targets_on_page:
                    target_page_frequency[nt] += 1

        if template_links_count == 0 and contextual_links_count == 0 and records and html_pages_with_links >= 3:
            for rec in records:
                for tgt in rec.discovered_links or []:
                    nt = UrlNormalizer.normalize_for_crawl(tgt, parent_url=rec.url) or tgt
                    if target_page_frequency.get(nt, 0) >= max(2, int(0.7 * html_pages_with_links)):
                        template_links_count += 1
                    else:
                        contextual_links_count += 1
        elif template_links_count == 0 and contextual_links_count == 0 and records:
            # Small crawl without raw_html -> count discovered internal links conservatively as contextual unsegmented
            for rec in records:
                for tgt in rec.discovered_links or []:
                    if not homepage_norm or UrlNormalizer.is_same_domain(tgt, homepage_norm):
                        contextual_links_count += 1

        low_inlink_urls = sorted(
            u for u, cnt in inbound_links.items()
            if u != homepage_norm and cnt <= cfg.low_inlink_threshold
            and (u not in rec_by_norm or int(rec_by_norm[u].status_code or 200) < 300)
        )
        high_outlink_urls = sorted(
            u for u, cnt in outbound_links.items()
            if cnt > cfg.high_outlink_threshold
        )
        dead_end_urls = sorted(
            u for u, rec in rec_by_norm.items()
            if int(rec.status_code or 200) == 200
            and outbound_links.get(u, len(rec.discovered_links or [])) == 0
            and has_link_graph_evidence
        )
        sitemap_disconnected_urls = sorted(
            sm_u for sm_u in sitemap_norm_urls
            if sm_u != homepage_norm and inbound_links.get(sm_u, 0) == 0
        )

        link_graph_evidence = InternalLinkGraphEvidence(
            total_nodes=total_nodes,
            total_unique_edges=total_unique_edges,
            disconnected_components_count=disconnected_components_count,
            inbound_links_by_url=inbound_links,
            outbound_links_by_url=outbound_links,
            low_inlink_urls=low_inlink_urls,
            high_outlink_urls=high_outlink_urls,
            dead_end_urls=dead_end_urls,
            sitemap_disconnected_urls=sitemap_disconnected_urls,
            template_repeated_links_count=template_links_count,
            contextual_links_count=contextual_links_count,
            template_vs_contextual_note=(
                "Template/boilerplate links are identified from DOM structural containers (<nav>, <header>, <footer>) "
                "or site-wide repetition (>=70% of crawled pages); remaining internal links are counted as contextual."
            ),
        )

        # ------------------------------------------------------------------
        # E. Sitemap-to-Crawl Reconciliation
        # ------------------------------------------------------------------
        raw_sitemap_list = [getattr(v, "loc", None) or getattr(v, "url", None) or k for k, v in sitemap_url_map.items()]
        sitemap_available = bool(raw_sitemap_list or (sr_existing and sr_existing.total_unique_sitemap_urls > 0))
        sm_seen_norm: Dict[str, str] = {}
        sm_duplicates: List[Dict[str, str]] = []
        sm_inconsistent: List[Dict[str, str]] = []

        for raw_sm in raw_sitemap_list:
            n_sm = UrlNormalizer.normalize_for_crawl(raw_sm) or raw_sm
            if n_sm in sm_seen_norm and sm_seen_norm[n_sm] != raw_sm:
                sm_duplicates.append(
                    {"normalized_url": n_sm, "first_declaration": sm_seen_norm[n_sm], "duplicate_declaration": raw_sm}
                )
            else:
                sm_seen_norm[n_sm] = raw_sm
            if raw_sm != n_sm:
                sp_raw = urlsplit(raw_sm)
                sp_n = urlsplit(n_sm)
                if sp_raw.scheme != sp_n.scheme or sp_raw.netloc != sp_n.netloc or sp_raw.path != sp_n.path:
                    sm_inconsistent.append({"declared_sitemap_url": raw_sm, "normalized_url": n_sm})

        if sr_existing and int(sr_existing.total_sitemap_urls_discovered or 0) > int(sr_existing.total_unique_sitemap_urls or 0):
            sm_duplicates.append(
                {
                    "normalized_url": "aggregate_sitemap_pool",
                    "first_declaration": f"unique={sr_existing.total_unique_sitemap_urls}",
                    "duplicate_declaration": f"discovered={sr_existing.total_sitemap_urls_discovered}",
                }
            )

        sm_redirects: List[str] = []
        sm_noindex: List[str] = []
        sm_blocked_unavail: List[str] = []
        sm_canonical_other: List[str] = []

        for sm_n in sorted(sitemap_norm_urls):
            rec = rec_by_norm.get(sm_n)
            if rec is None:
                continue
            sc = int(rec.status_code or 0)
            final_n = UrlNormalizer.normalize_for_crawl(rec.redirect_url) if rec.redirect_url else sm_n
            if (300 <= sc < 400) or rec.crawl_status == CrawlStatus.REDIRECTED or (final_n and final_n != sm_n):
                sm_redirects.append(sm_n)
            if cls._extract_noindex(rec, site_crawl):
                sm_noindex.append(sm_n)
            if cls._is_blocked_record(rec) or sc >= 400 or sc == 0:
                sm_blocked_unavail.append(sm_n)
            can_raw = cls._extract_canonical(rec, site_crawl)
            if can_raw:
                can_n = UrlNormalizer.normalize_for_crawl(can_raw, parent_url=rec.redirect_url or rec.url)
                if can_n and can_n != (final_n or sm_n):
                    sm_canonical_other.append(sm_n)

        if sr_existing:
            for cfl in sr_existing.conflicts or []:
                c_type = str(getattr(cfl, "conflict_type", "") or "").upper()
                c_url = getattr(cfl, "url", None)
                if not c_url:
                    continue
                if "REDIRECT" in c_type:
                    sm_redirects.append(c_url)
                elif "NOINDEX" in c_type:
                    sm_noindex.append(c_url)
                elif "BLOCKED" in c_type or "404" in c_type or "ERROR" in c_type:
                    sm_blocked_unavail.append(c_url)
                elif "CANONICAL" in c_type:
                    sm_canonical_other.append(c_url)

        indexable_missing_from_sitemap: List[str] = []
        if sitemap_available:
            if sr_existing and sr_existing.internal_urls_missing_from_sitemap:
                indexable_missing_from_sitemap = list(sr_existing.internal_urls_missing_from_sitemap)
            else:
                for u, rec in sorted(rec_by_norm.items()):
                    if int(rec.status_code or 0) != 200 or cls._is_blocked_record(rec):
                        continue
                    if cls._extract_noindex(rec, site_crawl):
                        continue
                    can_raw = cls._extract_canonical(rec, site_crawl)
                    if can_raw:
                        can_n = UrlNormalizer.normalize_for_crawl(can_raw, parent_url=rec.redirect_url or rec.url)
                        if can_n and can_n != u:
                            continue
                    if u not in sitemap_norm_urls:
                        indexable_missing_from_sitemap.append(u)

        sitemap_recon = SitemapCrawlReconciliation(
            sitemap_available=sitemap_available,
            total_sitemap_urls=max(
                len(raw_sitemap_list),
                sr_existing.total_unique_sitemap_urls if sr_existing else 0,
            ),
            sitemap_urls_not_in_internal_links=sitemap_disconnected_urls,
            sitemap_redirect_urls=sorted(set(sm_redirects)),
            sitemap_noindex_urls=sorted(set(sm_noindex)),
            sitemap_blocked_or_unavailable_urls=sorted(set(sm_blocked_unavail)),
            sitemap_canonicalized_elsewhere_urls=sorted(set(sm_canonical_other)),
            indexable_crawled_missing_from_sitemap_urls=sorted(set(indexable_missing_from_sitemap)),
            sitemap_duplicate_declarations=sm_duplicates,
            sitemap_inconsistent_normalized_urls=sm_inconsistent,
        )

        # ------------------------------------------------------------------
        # Findings & Epistemic Separation
        # ------------------------------------------------------------------
        findings: List[CrawlEfficiencyFinding] = []
        facts: List[str] = []
        observed: List[str] = []
        analyses: List[str] = []
        recommendations: List[str] = []
        unknowns: List[str] = []
        unavailable: List[str] = []
        limitations: List[str] = []

        pages_crawled = int(site_crawl.pages_crawled or len(records))
        pages_disc = max(int(site_crawl.pages_discovered or 0), total_unique_norm)
        completion_rate = round(pages_crawled / pages_disc, 4) if pages_disc > 0 else 0.0
        pages_blocked_unavail = int(site_crawl.pages_blocked or 0) + int(site_crawl.pages_failed or 0)

        facts.append(
            f"Crawl completeness is {comp_status}: {pages_crawled} pages crawled out of {pages_disc} unique normalized URLs discovered (completion rate {completion_rate:.1%})."
        )
        observed.append(
            f"Raw link encounters: {total_raw_disc}; unique normalized URLs: {total_unique_norm}; duplicate discovery encounters: {dup_encounters} (ratio {dup_ratio:.1%})."
        )
        if has_link_graph_evidence:
            observed.append(
                f"Internal link graph contains {total_nodes} nodes, {total_unique_edges} unique edges, and {disconnected_components_count} weakly connected component(s)."
            )
        if max_depth is not None:
            observed.append(
                f"Observed crawl depth ranges from {homepage_depth if homepage_depth is not None else 0} to {max_depth} (average {avg_depth})."
            )

        if tracking_variants:
            findings.append(
                CrawlEfficiencyFinding(
                    finding_id="CE-URL-TRACKING-01",
                    code="CE_TRACKING_PARAM_VARIANTS",
                    severity="MEDIUM",
                    confidence="HIGH",
                    evidence_nature="FACT",
                    title="Tracking-parameter URL variants observed in discovery pool",
                    description=f"Observed {len(tracking_variants)} URL discovery(s) containing tracking query parameters (e.g. utm_*, fbclid, gclid).",
                    affected_urls=[v["raw_url"] for v in tracking_variants[:20]],
                    observed_value=len(tracking_variants),
                    crawl_completeness=comp_status,
                    recommended_action="Ensure internal links and sitemaps use clean canonical URLs without campaign tracking parameters.",
                )
            )
            recommendations.append("Strip tracking query parameters from internal anchor links and verify self-referencing canonical tags.")

        if trailing_slash_variants or http_https_variants or apex_www_variants:
            variant_count = len(trailing_slash_variants) + len(http_https_variants) + len(apex_www_variants)
            findings.append(
                CrawlEfficiencyFinding(
                    finding_id="CE-URL-NORM-02",
                    code="CE_HOST_PROTOCOL_SLASH_VARIANTS",
                    severity="MEDIUM",
                    confidence="HIGH",
                    evidence_nature="FACT",
                    title="Multiple URL host, protocol, or trailing-slash representations observed",
                    description=(
                        f"Observed {len(trailing_slash_variants)} trailing-slash, {len(http_https_variants)} HTTP/HTTPS, "
                        f"and {len(apex_www_variants)} apex/www URL variant groups across crawl/sitemap URLs."
                    ),
                    observed_value=variant_count,
                    crawl_completeness=comp_status,
                    recommended_action="Standardize all internal links, canonicals, and sitemap entries on one canonical host, HTTPS protocol, and trailing-slash convention.",
                )
            )

        if canonical_aliases or redirect_aliases:
            findings.append(
                CrawlEfficiencyFinding(
                    finding_id="CE-ALIAS-03",
                    code="CE_CANONICAL_AND_REDIRECT_ALIASES",
                    severity="LOW" if not redirect_aliases else "MEDIUM",
                    confidence="HIGH",
                    evidence_nature="FACT",
                    title="Redirected or non-self-canonical URL aliases encountered",
                    description=f"Encountered {len(redirect_aliases)} redirect alias(es) and {len(canonical_aliases)} canonical alias(es).",
                    affected_urls=sorted(
                        {a.get("from_url") or a.get("page_url", "") for a in (redirect_aliases + canonical_aliases) if (a.get("from_url") or a.get("page_url"))}
                    )[:20],
                    observed_value={"redirects": len(redirect_aliases), "canonical_aliases": len(canonical_aliases)},
                    crawl_completeness=comp_status,
                    recommended_action="Update internal links and XML sitemaps to point directly to final canonical 200 OK destinations.",
                )
            )

        if dup_ratio > cfg.high_duplicate_ratio_threshold:
            analyses.append(
                f"Duplicate discovery ratio ({dup_ratio:.1%}) exceeds {cfg.high_duplicate_ratio_threshold:.0%} threshold; repeated template links or URL variants account for most raw encounters."
            )

        if confirmed_orphans:
            findings.append(
                CrawlEfficiencyFinding(
                    finding_id="CE-ORPHAN-04",
                    code="CE_CONFIRMED_ORPHAN_PAGES",
                    severity="HIGH",
                    confidence="HIGH",
                    evidence_nature="ANALYSIS",
                    title="Confirmed orphan pages without internal inbound links",
                    description=f"{len(confirmed_orphans)} non-homepage page(s) have zero inbound internal links within a complete crawl.",
                    affected_urls=confirmed_orphans[:25],
                    observed_value=len(confirmed_orphans),
                    crawl_completeness=comp_status,
                    recommended_action="Add contextual internal links from relevant hub/service pages to integrate orphan URLs into the site architecture.",
                )
            )
            recommendations.append(f"Add contextual internal links to {len(confirmed_orphans)} confirmed orphan URL(s).")
        elif potential_orphans_incomplete:
            findings.append(
                CrawlEfficiencyFinding(
                    finding_id="CE-ORPHAN-05",
                    code="CE_POTENTIAL_ORPHAN_INCOMPLETE_CRAWL",
                    severity="LOW",
                    confidence="LOW",
                    evidence_nature="ANALYSIS",
                    title="Pages without observed internal inlinks during an incomplete crawl",
                    description=(
                        f"{len(potential_orphans_incomplete)} page(s) had 0 observed inbound internal links, but crawl completeness is "
                        f"{comp_status} (not definitively orphaned)."
                    ),
                    affected_urls=potential_orphans_incomplete[:25],
                    observed_value=len(potential_orphans_incomplete),
                    crawl_completeness=comp_status,
                    limitations=["Incomplete crawl cannot prove absence of internal links on uncrawled pages."],
                    recommended_action="Run a complete crawl without frontier truncation before treating these URLs as confirmed orphans.",
                )
            )
            unknowns.append(
                f"Orphan status is unconfirmed for {len(potential_orphans_incomplete)} URL(s) because crawl completeness is {comp_status}."
            )

        if excessive_depth_urls:
            findings.append(
                CrawlEfficiencyFinding(
                    finding_id="CE-DEPTH-06",
                    code="CE_EXCESSIVE_CRAWL_DEPTH",
                    severity="LOW",
                    confidence="MEDIUM",
                    evidence_nature="OBSERVED_MEASUREMENT",
                    title="Pages exceeding configured click-depth threshold",
                    description=(
                        f"{len(excessive_depth_urls)} page(s) sit at depth > {cfg.excessive_depth_threshold}. "
                        "Depth alone is not an automatic error if the hierarchy is intentional."
                    ),
                    affected_urls=excessive_depth_urls[:25],
                    observed_value=max_depth,
                    threshold=cfg.excessive_depth_threshold,
                    crawl_completeness=comp_status,
                    recommended_action="If these are high-priority commercial/content pages, surface shorter internal link paths from hub pages.",
                )
            )

        if dead_end_urls:
            findings.append(
                CrawlEfficiencyFinding(
                    finding_id="CE-GRAPH-07",
                    code="CE_DEAD_END_PAGES",
                    severity="LOW",
                    confidence="HIGH",
                    evidence_nature="FACT",
                    title="Crawled HTML pages with zero outbound internal links",
                    description=f"{len(dead_end_urls)} crawled HTTP 200 page(s) have 0 outbound internal links in the observed graph.",
                    affected_urls=dead_end_urls[:25],
                    observed_value=len(dead_end_urls),
                    crawl_completeness=comp_status,
                    recommended_action="Add contextual or related-service internal navigation links to prevent crawl and user dead ends.",
                )
            )

        if sm_redirects or sm_noindex or sm_blocked_unavail or sm_canonical_other:
            findings.append(
                CrawlEfficiencyFinding(
                    finding_id="CE-SITEMAP-08",
                    code="CE_SITEMAP_INDEXABILITY_CONFLICTS",
                    severity="HIGH" if (sm_noindex or sm_redirects or sm_blocked_unavail) else "MEDIUM",
                    confidence="HIGH",
                    evidence_nature="FACT",
                    title="XML sitemap contains redirecting, noindex, canonicalized, or unavailable URLs",
                    description=(
                        f"Sitemap audit found {len(sm_redirects)} redirect, {len(sm_noindex)} noindex, "
                        f"{len(sm_blocked_unavail)} blocked/error, and {len(sm_canonical_other)} non-self-canonical URL(s)."
                    ),
                    affected_urls=sorted(set(sm_redirects + sm_noindex + sm_blocked_unavail + sm_canonical_other))[:25],
                    observed_value={
                        "redirects": len(sm_redirects),
                        "noindex": len(sm_noindex),
                        "blocked_or_unavailable": len(sm_blocked_unavail),
                        "canonicalized_elsewhere": len(sm_canonical_other),
                    },
                    crawl_completeness=comp_status,
                    recommended_action="Include only clean HTTP 200 indexable self-canonical destination URLs in XML sitemaps.",
                )
            )
            recommendations.append("Remove redirecting, noindex, 4xx/blocked, and non-self-canonical URLs from XML sitemaps.")

        if indexable_missing_from_sitemap:
            findings.append(
                CrawlEfficiencyFinding(
                    finding_id="CE-SITEMAP-09",
                    code="CE_INDEXABLE_PAGES_MISSING_FROM_SITEMAP",
                    severity="MEDIUM" if crawl_complete else "LOW",
                    confidence="HIGH",
                    evidence_nature="FACT",
                    title="Indexable crawled pages absent from XML sitemap",
                    description=f"{len(indexable_missing_from_sitemap)} HTTP 200 indexable self-canonical page(s) were not listed in the XML sitemap.",
                    affected_urls=indexable_missing_from_sitemap[:25],
                    observed_value=len(indexable_missing_from_sitemap),
                    crawl_completeness=comp_status,
                    recommended_action="Verify whether these indexable URLs should be added to the XML sitemap.",
                )
            )

        if not sitemap_available:
            unavailable.append("XML sitemap inventory was not available for sitemap-to-crawl reconciliation.")
        if not crawl_complete:
            limitations.append(
                f"Crawl completeness is {comp_status}; graph density, orphan counts, and depth extrema reflect only the observed crawl boundary."
            )
        if not has_link_graph_evidence:
            unavailable.append("Internal link-graph edges were unavailable in the supplied crawl evidence.")

        return CrawlEfficiencyEvidence(
            status=status,
            scope="site",
            provenance="crawl_efficiency_analyzer",
            completeness_status=comp_status,
            crawl_completion_rate=completion_rate,
            pages_discovered=pages_disc,
            pages_crawled=pages_crawled,
            pages_fetched_success=len(fetched_success),
            pages_blocked_or_unavailable=pages_blocked_unavail,
            redirect_encounters=len(redirect_aliases),
            thresholds=cfg,
            url_normalization=url_norm_evidence,
            depth_distribution=depth_distribution,
            orphan_evidence=orphan_evidence,
            link_graph_evidence=link_graph_evidence,
            sitemap_reconciliation=sitemap_recon,
            formula_definitions=dict(cls.FORMULA_DEFINITIONS),
            findings=findings,
            facts=facts,
            observed_measurements=observed,
            analyses=analyses,
            recommendations=recommendations,
            unknowns=unknowns,
            unavailable_items=unavailable,
            limitations=limitations,
        )

    @classmethod
    def evaluate_page(
        cls,
        url: str,
        raw_html: Optional[str] = None,
        response_headers: Optional[Dict[str, str]] = None,
        status_code: Optional[int] = None,
        final_url: Optional[str] = None,
        redirect_chain: Optional[List[str]] = None,
        sitemap_urls: Optional[List[str]] = None,
        thresholds: Optional[CrawlEfficiencyThresholds] = None,
    ) -> CrawlEfficiencyEvidence:
        """
        Single-page fallback evaluation when a full SiteCrawlResult is absent.
        Reuses already-fetched HTML/headers (zero extra HTTP requests).
        """
        cfg = thresholds or CrawlEfficiencyThresholds()
        base_url = final_url or url
        norm_url = UrlNormalizer.normalize_for_crawl(url) or url

        if status_code in (403, 429) and not raw_html:
            return CrawlEfficiencyEvidence(
                status=Milestone7Status.BLOCKED,
                scope="single_page",
                completeness_status="SINGLE_PAGE_BLOCKED",
                thresholds=cfg,
                formula_definitions=dict(cls.FORMULA_DEFINITIONS),
                unknowns=[f"Target page {url} returned HTTP {status_code}; crawl structure is blocked."],
                limitations=["Single-page crawl could not inspect blocked HTML body."],
            )

        if not raw_html and not response_headers:
            return CrawlEfficiencyEvidence(
                status=Milestone7Status.INSUFFICIENT_EVIDENCE,
                scope="single_page",
                completeness_status="SINGLE_PAGE_UNAVAILABLE",
                thresholds=cfg,
                formula_definitions=dict(cls.FORMULA_DEFINITIONS),
                unknowns=["Neither raw_html nor response_headers were available for single-page crawl-efficiency inspection."],
                unavailable_items=["Rendered/static HTML anchor graph"],
                limitations=["Enable --deep-crawl for full site-wide crawl-efficiency metrics."],
            )

        tracking_variants: List[Dict[str, str]] = []
        fragment_variants: List[Dict[str, str]] = []
        meaningful_q: Set[str] = set()
        seen_raw: Set[str] = set()
        cls._classify_single_url_variants(url, norm_url, tracking_variants, fragment_variants, meaningful_q, seen_raw)

        template_cnt = 0
        contextual_cnt = 0
        internal_targets: Set[str] = set()
        raw_discovered = 1

        canonical_url: Optional[str] = None
        if raw_html:
            try:
                soup = BeautifulSoup(raw_html, "html.parser")
                canonical_url = IndexabilityEngine.parse_canonical_tag(raw_html, base_url)
                for a in soup.find_all("a", href=True):
                    href = (a.get("href") or "").strip()
                    if not href or href.startswith(("mailto:", "tel:", "javascript:", "data:")):
                        continue
                    raw_discovered += 1
                    n_tgt = UrlNormalizer.normalize_for_crawl(href, parent_url=base_url)
                    if not n_tgt:
                        continue
                    cls._classify_single_url_variants(href, n_tgt, tracking_variants, fragment_variants, meaningful_q, seen_raw)
                    if UrlNormalizer.is_same_domain(n_tgt, base_url, allow_subdomains=False):
                        internal_targets.add(n_tgt)
                        if a.find_parent(["nav", "header", "footer"]):
                            template_cnt += 1
                        else:
                            contextual_cnt += 1
            except Exception:
                pass

        canonical_aliases: List[Dict[str, str]] = []
        if canonical_url:
            can_n = UrlNormalizer.normalize_for_crawl(canonical_url, parent_url=base_url)
            base_n = UrlNormalizer.normalize_for_crawl(base_url) or base_url
            if can_n and can_n != base_n:
                canonical_aliases.append({"page_url": url, "canonical_target": canonical_url, "normalized_target": can_n})

        redirect_aliases: List[Dict[str, str]] = []
        if final_url and UrlNormalizer.normalize_for_crawl(final_url) != norm_url:
            redirect_aliases.append({"from_url": url, "to_url": final_url, "status_code": str(status_code or "3xx")})
        for hop in redirect_chain or []:
            hn = UrlNormalizer.normalize_for_crawl(hop) or hop
            if hn != (UrlNormalizer.normalize_for_crawl(base_url) or base_url):
                redirect_aliases.append({"from_url": hop, "to_url": base_url, "status_code": "3xx"})

        unique_discovered = 1 + len(internal_targets)
        dup_enc = max(0, raw_discovered - unique_discovered)
        dup_ratio = round(dup_enc / raw_discovered, 4) if raw_discovered > 0 else 0.0
        sm_norm = {UrlNormalizer.normalize_for_crawl(s) or s for s in (sitemap_urls or [])}

        return CrawlEfficiencyEvidence(
            status=Milestone7Status.PARTIAL,
            scope="single_page",
            provenance="crawl_efficiency_analyzer",
            completeness_status="SINGLE_PAGE_ONLY",
            crawl_completion_rate=1.0 if raw_html else 0.0,
            pages_discovered=unique_discovered,
            pages_crawled=1 if raw_html else 0,
            pages_fetched_success=1 if (status_code is None or 200 <= status_code < 300) else 0,
            pages_blocked_or_unavailable=0,
            redirect_encounters=len(redirect_aliases),
            thresholds=cfg,
            url_normalization=CrawlUrlNormalizationEvidence(
                total_raw_discoveries=raw_discovered,
                total_unique_normalized_urls=unique_discovered,
                duplicate_discovery_encounters=dup_enc,
                duplicate_discovery_ratio=dup_ratio,
                tracking_parameter_variants=tracking_variants,
                fragment_only_variants=fragment_variants,
                canonical_aliases=canonical_aliases,
                redirect_aliases=redirect_aliases,
                meaningful_query_param_urls=sorted(meaningful_q),
            ),
            link_graph_evidence=InternalLinkGraphEvidence(
                total_nodes=unique_discovered,
                total_unique_edges=len(internal_targets),
                outbound_links_by_url={norm_url: len(internal_targets)},
                template_repeated_links_count=template_cnt,
                contextual_links_count=contextual_cnt,
            ),
            sitemap_reconciliation=SitemapCrawlReconciliation(
                sitemap_available=bool(sm_norm),
                total_sitemap_urls=len(sitemap_urls or []),
            ),
            formula_definitions=dict(cls.FORMULA_DEFINITIONS),
            facts=[
                f"Single-page inspection observed {len(internal_targets)} unique internal outbound link target(s) ({template_cnt} template/nav, {contextual_cnt} contextual)."
            ],
            unknowns=[
                "Site-wide orphan status, inbound link count, maximum click depth, and full sitemap-to-crawl reconciliation require a multi-page crawl (--deep-crawl)."
            ],
            limitations=[
                "Evaluated in single-page scope only; multi-page site crawl was not supplied."
            ],
        )
