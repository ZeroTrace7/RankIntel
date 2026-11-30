"""
Crawl Frontier for RankIntel Deep Asynchronous Crawling.
Maintains the queue, visited sets, depth constraints, page ceilings, and CrawlState tracking.
"""
from __future__ import annotations
import asyncio
from typing import Dict, List, Optional, Set, Tuple, Any
from urllib.parse import urlparse
from rankintel.models.schema import (
    CrawlStatus,
    CrawlConfig,
    CrawlRecord,
    PageSummary,
    SiteCrawlResult,
)
from rankintel.crawler.normalizer import UrlNormalizer


class CrawlFrontier:
    """Thread-safe, depth-aware crawl frontier for async multi-page spidering."""

    def __init__(
        self,
        base_url: str,
        config: Optional[CrawlConfig] = None,
        transport: Optional[Any] = None,
    ):
        self.base_url = base_url
        self.config = config or CrawlConfig()
        self.transport = transport
        self.visited: Set[str] = set()
        self.enqueued: Set[str] = set()
        self.queue: asyncio.Queue[Tuple[str, int, Optional[str], str]] = asyncio.Queue()
        self.records: Dict[str, CrawlRecord] = {}
        self.fetched_count: int = 0
        self.duplicate_count: int = 0
        self.non_html_count: int = 0
        self.out_of_domain_count: int = 0
        self.raw_link_encounters: int = 0
        self.discovered_in_scope_urls: Set[str] = set()
        self.pages_discovered: int = 0
        self.sitemap_documents: Optional[List[Any]] = None
        self.sitemap_urls: Optional[Dict[str, Any]] = None

    def add_url(
        self,
        url: str,
        depth: int,
        parent_url: Optional[str] = None,
        discovery_source: str = "internal_link"
    ) -> bool:
        """
        Evaluate and enqueue a discovered URL.
        Returns True if enqueued, False if rejected by boundary/depth/deduplication rules.
        """
        if not url:
            return False

        self.raw_link_encounters += 1

        # Reject non-HTML mime types (images, pdfs, archives)
        if not UrlNormalizer.is_crawlable_mime(url):
            self.non_html_count += 1
            return False

        # Reject out-of-domain targets
        if not UrlNormalizer.is_same_domain(url, self.base_url, self.config.allowed_subdomains):
            self.out_of_domain_count += 1
            return False

        # Normalization before counting unique in-scope discovery
        norm_url = UrlNormalizer.normalize_for_crawl(url, parent_url)
        identity_url = UrlNormalizer.get_url_identity(url, parent_url)
        self.discovered_in_scope_urls.add(norm_url)
        self.pages_discovered = len(self.discovered_in_scope_urls)

        # Depth ceiling
        if depth > self.config.max_depth:
            return False

        # Deduplication
        if norm_url in self.enqueued or norm_url in self.visited:
            self.duplicate_count += 1
            return False

        # Crawl-trap protection: Limit max URLs per path (e.g., infinite faceted nav)
        parsed_norm = urlparse(norm_url)
        path_only = parsed_norm.path
        if not hasattr(self, "path_counts"):
            self.path_counts: Dict[str, int] = {}
        
        # Allow at most 20 distinct query variations per path
        if parsed_norm.query:
            current_count = self.path_counts.get(path_only, 0)
            if current_count >= 20:
                return False
            self.path_counts[path_only] = current_count + 1

        # Stop enqueueing if we have already far exceeded the crawl page budget
        if self.fetched_count >= self.config.max_pages:
            return False

        self.enqueued.add(norm_url)
        record = CrawlRecord(
            url=url,
            normalized_url=norm_url,
            identity_url=identity_url,
            crawl_status=CrawlStatus.QUEUED,
            depth=depth,
            parent_url=parent_url,
            discovery_source=discovery_source,
        )
        self.records[norm_url] = record
        self.queue.put_nowait((norm_url, depth, parent_url, discovery_source))
        return True

    def mark_fetched(
        self,
        norm_url: str,
        status_code: int,
        content_type: str,
        response_bytes: int,
        fetch_time_sec: float,
        discovered_links: List[str],
        raw_html: Optional[str] = None,
        retry_count: int = 0,
        response_headers: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Record successful or finalized HTTP response."""
        self.visited.add(norm_url)
        self.fetched_count += 1
        record = self.records.get(norm_url)
        if record:
            record.crawl_status = CrawlStatus.FETCHED
            record.status_code = status_code
            record.content_type = content_type
            record.response_bytes = response_bytes
            record.fetch_time_sec = round(fetch_time_sec, 3)
            record.discovered_links = discovered_links
            record.raw_html = raw_html
            record.retry_count = retry_count
            if response_headers:
                record.response_headers = response_headers

    def mark_blocked(self, norm_url: str, reason: str = "robots.txt disallow") -> None:
        """Record URL blocked by robots.txt."""
        self.visited.add(norm_url)
        record = self.records.get(norm_url)
        if record:
            record.crawl_status = CrawlStatus.BLOCKED
            record.failure_reason = reason

    def mark_failed(
        self,
        norm_url: str,
        error: str,
        status_code: int = 0,
        retry_count: int = 0,
        response_headers: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Record URL network failure or exception."""
        self.visited.add(norm_url)
        record = self.records.get(norm_url)
        if record:
            record.crawl_status = CrawlStatus.FAILED
            record.status_code = status_code
            record.failure_reason = error
            record.retry_count = retry_count
            if response_headers:
                record.response_headers = response_headers

    def mark_skipped(self, norm_url: str, reason: str) -> None:
        """Record URL skipped due to policy or limit."""
        self.visited.add(norm_url)
        record = self.records.get(norm_url)
        if record:
            record.crawl_status = CrawlStatus.SKIPPED
            record.failure_reason = reason

    def mark_redirected(
        self,
        norm_url: str,
        status_code: int,
        location: str,
        response_headers: Optional[Dict[str, Any]] = None,
        fetch_time_sec: float = 0.0,
    ) -> None:
        """Record URL returned a redirect."""
        self.visited.add(norm_url)
        self.fetched_count += 1
        record = self.records.get(norm_url)
        if record:
            record.crawl_status = CrawlStatus.REDIRECTED
            record.status_code = status_code
            record.failure_reason = f"Redirected to {location}"
            record.redirect_url = location
            record.fetch_time_sec = round(fetch_time_sec, 3)
            if response_headers:
                record.response_headers = response_headers

    def can_fetch_more(self) -> bool:
        """Check whether page limit budget has not been exceeded."""
        return self.fetched_count < self.config.max_pages

    def has_work(self) -> bool:
        """Check whether there are enqueued URLs waiting and crawl budget is remaining."""
        return not self.queue.empty() and self.fetched_count < self.config.max_pages

    def build_result(self, duration_sec: float) -> SiteCrawlResult:
        """Build structured SiteCrawlResult from all crawl records."""
        status_counts: Dict[str, int] = {}
        pages: List[PageSummary] = []
        broken_links: List[str] = []
        thin_content: List[str] = []
        missing_h1: List[str] = []
        no_meta_desc: List[str] = []
        title_counts: Dict[str, int] = {}

        rendered_only = 0
        sitemap_only = 0
        navigation_only = 0

        for rec in self.records.values():
            s_name = rec.crawl_status.value
            status_counts[s_name] = status_counts.get(s_name, 0) + 1
            
            if rec.discovery_source == "rendered_dom_link":
                rendered_only += 1
            elif rec.discovery_source == "sitemap":
                sitemap_only += 1
            elif rec.discovery_source in ("internal_link", "seed"):
                navigation_only += 1

            if rec.status_code >= 400 or rec.crawl_status == CrawlStatus.FAILED:
                broken_links.append(rec.url)

            # Build PageSummary if HTML was fetched
            if rec.crawl_status in (CrawlStatus.FETCHED, CrawlStatus.REDIRECTED) and rec.status_code:
                issues: List[str] = []
                if rec.status_code >= 400:
                    issues.append(f"HTTP_{rec.status_code}")

                # Quick HTML checks if raw_html exists
                title = ""
                meta_desc = ""
                h1_count = 0
                has_canonical = False
                word_count = 0

                if rec.raw_html:
                    from bs4 import BeautifulSoup
                    soup = BeautifulSoup(rec.raw_html, "html.parser")
                    t_tag = soup.find("title")
                    if t_tag:
                        title = t_tag.get_text().strip()
                        if title:
                            title_counts[title] = title_counts.get(title, 0) + 1

                    m_tag = soup.find("meta", attrs={"name": "description"})
                    if m_tag and m_tag.get("content"):
                        meta_desc = m_tag["content"].strip()
                    else:
                        if rec.status_code == 200:
                            no_meta_desc.append(rec.url)
                            issues.append("NO_META_DESC")

                    h1_tags = soup.find_all("h1")
                    h1_count = len(h1_tags)
                    if h1_count == 0 and rec.status_code == 200:
                        missing_h1.append(rec.url)
                        issues.append("MISSING_H1")

                    c_tag = soup.find("link", attrs={"rel": "canonical"})
                    has_canonical = bool(c_tag and c_tag.get("href"))

                    # Word count
                    for s in soup(["script", "style", "nav", "footer"]):
                        s.extract()
                    words = soup.get_text(separator=" ").split()
                    word_count = len(words)
                    if word_count < 300 and rec.status_code == 200:
                        thin_content.append(rec.url)
                        issues.append("THIN_CONTENT")

                pages.append(PageSummary(
                    url=rec.url,
                    status_code=rec.status_code or 200,
                    title=title,
                    title_length=len(title),
                    meta_desc_length=len(meta_desc),
                    h1_count=h1_count,
                    has_canonical=has_canonical,
                    word_count=word_count,
                    issues=issues,
                ))

        if self.duplicate_count > 0:
            status_counts[CrawlStatus.DUPLICATE.value] = self.duplicate_count

        duplicate_titles = [t for t, c in title_counts.items() if c > 1 and t]

        site_wide_issues: List[str] = []
        if broken_links:
            site_wide_issues.append(f"{len(broken_links)} broken response URLs (HTTP 4xx/5xx or failed)")
        if missing_h1:
            site_wide_issues.append(f"{len(missing_h1)} pages missing an H1 tag")
        if thin_content:
            site_wide_issues.append(f"{len(thin_content)} pages with thin content (<300 words)")
        if duplicate_titles:
            site_wide_issues.append(f"{len(duplicate_titles)} duplicate title tags detected across pages")
        if no_meta_desc:
            site_wide_issues.append(f"{len(no_meta_desc)} pages without a meta description")

        completeness = "CRAWL_COMPLETE"
        if not self.queue.empty():
            completeness = "CRAWL_LIMIT_REACHED"
        elif status_counts.get("FAILED", 0) > 0 and self.fetched_count == 0:
            completeness = "CRAWL_FAILED"

        result = SiteCrawlResult(
            completeness_status=completeness,
            pages_crawled=self.fetched_count,
            pages_discovered=self.pages_discovered,
            raw_link_encounters=self.raw_link_encounters,
            pages_queued=status_counts.get("QUEUED", 0),
            pages_blocked=status_counts.get("BLOCKED", 0),
            pages_skipped=status_counts.get("SKIPPED", 0),
            pages_failed=status_counts.get("FAILED", 0),
            pages_non_html=self.non_html_count,
            pages_duplicate=self.duplicate_count,
            remaining_frontier=self.queue.qsize(),
            sitemap_only_urls=sitemap_only,
            rendered_only_urls=rendered_only,
            navigation_only_urls=navigation_only,
            pages_with_issues=len([p for p in pages if p.issues]),
            crawl_depth=self.config.max_depth,
            crawl_duration_sec=round(duration_sec, 2),
            status_counts=status_counts,
            crawl_records=list(self.records.values()),
            pages=pages,
            site_wide_issues=site_wide_issues,
            broken_links=broken_links,
            duplicate_titles=duplicate_titles,
            missing_h1_pages=missing_h1,
            thin_content_pages=thin_content,
            pages_without_meta_desc=no_meta_desc,
        )

        try:
            from rankintel.analyzers.indexability_engine import IndexabilityEngine
            IndexabilityEngine.evaluate_site(result)
        except Exception:
            pass

        try:
            from rankintel.analyzers.hygiene_engine import UrlHygieneEngine
            UrlHygieneEngine.evaluate_site(result)
        except Exception:
            pass

        try:
            from rankintel.analyzers.link_graph_engine import InternalLinkGraphEngine
            InternalLinkGraphEngine.analyze_site(
                result,
                root_url=self.base_url,
                allow_subdomains=self.config.allowed_subdomains,
            )
        except Exception:
            pass

        try:
            from rankintel.analyzers.content_analyzer import SiteContentAnalyzer
            SiteContentAnalyzer.analyze_site(result)
        except Exception:
            pass

        try:
            from rankintel.analyzers.meta_consistency_analyzer import SiteMetaConsistencyAnalyzer
            SiteMetaConsistencyAnalyzer.analyze_site(result)
        except Exception:
            pass

        try:
            from rankintel.analyzers.entity_analyzer import SiteEntityAnalyzer
            SiteEntityAnalyzer.analyze_site(result)
        except Exception:
            pass

        try:
            from rankintel.analyzers.internal_link_analyzer import SiteInternalLinkAnalyzer
            SiteInternalLinkAnalyzer.analyze_site(
                result,
                root_url=self.base_url,
                allow_subdomains=self.config.allowed_subdomains,
            )
        except Exception:
            pass

        try:
            from rankintel.analyzers.search_signal_analyzer import SiteSearchSignalAnalyzer
            SiteSearchSignalAnalyzer.analyze_site(result)
        except Exception:
            pass

        try:
            from rankintel.analyzers.topic_analyzer import SiteTopicAnalyzer
            SiteTopicAnalyzer.analyze_site(result)
        except Exception as e:
            from rankintel.models.schema import SiteTopicIntelligence
            result.topic_intelligence = SiteTopicIntelligence(
                status="error",
                error_message=f"Site topic analysis failed during crawl aggregation: {e}",
                completeness_disclaimer="Topic intelligence unavailable due to an aggregation error.",
                analyses=[f"Site topic analyzer encountered an error: {e}"],
            )

        try:
            from rankintel.analyzers.query_page_analyzer import SiteQueryPageAnalyzer
            SiteQueryPageAnalyzer.analyze_site(result)
        except Exception as e:
            from rankintel.models.schema import SiteQueryPageIntelligence
            result.query_page_intelligence = SiteQueryPageIntelligence(
                status="error",
                error_message=f"Site query-page analysis failed during crawl aggregation: {e}",
                completeness_disclaimer="Query-page intelligence unavailable due to an aggregation error.",
                analyses=[f"Site query-page analyzer encountered an error: {e}"],
            )

        try:
            from rankintel.analyzers.topic_coverage_analyzer import SiteTopicCoverageAnalyzer
            SiteTopicCoverageAnalyzer.analyze_site(result)
        except Exception as e:
            from rankintel.models.schema import SiteTopicCoverageIntelligence
            result.topic_coverage_intelligence = SiteTopicCoverageIntelligence(
                status="error",
                error_message=f"Site topic coverage analysis failed during crawl aggregation: {e}",
                completeness_disclaimer="Topic coverage intelligence unavailable due to an aggregation error.",
                analyses=[f"Site topic coverage analyzer encountered an error: {e}"],
            )

        try:
            from rankintel.analyzers.cannibalization_analyzer import CannibalizationAnalyzer
            from rankintel.analyzers.search_gap_analyzer import SearchGapAnalyzer
            CannibalizationAnalyzer.analyze_site(result)
            SearchGapAnalyzer.analyze_site(result)
        except Exception as e:
            from rankintel.models.schema import SiteCannibalizationIntelligence
            result.cannibalization_intelligence = SiteCannibalizationIntelligence(
                status="error",
                error_message=f"Site cannibalization and search gap analysis failed during crawl aggregation: {e}",
                completeness_disclaimer="Cannibalization and search gap intelligence unavailable due to an aggregation error.",
                facts=[f"Error during crawl aggregation: {e}"],
                analyses=[f"Cannibalization and search gap analyzer encountered an error: {e}"],
                recommendations=["Check crawl telemetry and record validity."],
            )

        try:
            from rankintel.engines.retrieval_readiness_engine import RetrievalReadinessEngine
            RetrievalReadinessEngine.evaluate_site(result)
        except Exception as e:
            from rankintel.models.schema import SiteRetrievalReadinessIntelligence
            result.retrieval_readiness_intelligence = SiteRetrievalReadinessIntelligence(
                status="error",
                completeness_disclaimer=f"Retrieval readiness analysis failed during crawl aggregation: {e}",
                facts=[f"Error during crawl aggregation: {e}"],
                analyses=[f"Retrieval readiness analyzer encountered an error: {e}"],
            )

        try:
            from rankintel.engines.answerability_engine import AnswerabilityEngine
            AnswerabilityEngine.evaluate_site(result)
        except Exception as e:
            from rankintel.models.schema import SiteAnswerabilityIntelligence
            result.answerability_intelligence = SiteAnswerabilityIntelligence(
                status="error",
                completeness_disclaimer=f"Answerability analysis failed during crawl aggregation: {e}",
                facts=[f"Error during crawl aggregation: {e}"],
                analyses=[f"Answerability engine encountered an error: {e}"],
            )

        try:
            from rankintel.engines.claim_grounding_engine import ClaimGroundingEngine
            ClaimGroundingEngine.evaluate_site(result)
        except Exception as e:
            from rankintel.models.schema import SiteClaimGroundingIntelligence
            result.claim_grounding_intelligence = SiteClaimGroundingIntelligence(
                status="error",
                completeness_disclaimer=f"Claim grounding analysis failed during crawl aggregation: {e}",
                facts=[f"Error during crawl aggregation: {e}"],
                analyses=[f"Claim grounding engine encountered an error: {e}"],
            )

        try:
            from rankintel.engines.schema_validator_engine import SchemaGraphValidatorEngine
            SchemaGraphValidatorEngine.evaluate_site(result)
        except Exception as e:
            from rankintel.models.schema import SchemaGraphValidationEvidence, SchemaValidationStatus
            result.schema_validation_intelligence = SchemaGraphValidationEvidence(
                status=SchemaValidationStatus.ERROR,
                scope="site",
                error_message=f"Schema graph validation failed during crawl aggregation: {e}",
                facts=[f"Error during crawl aggregation: {e}"],
                analyses=[f"SchemaGraphValidatorEngine encountered an error: {e}"],
            )

        try:
            from rankintel.engines.multimodal_agent_engine import MultimodalAgentEngine
            MultimodalAgentEngine.evaluate_site(result)
        except Exception as e:
            from rankintel.models.schema import SiteMultimodalAgentIntelligence
            result.multimodal_agent_intelligence = SiteMultimodalAgentIntelligence(
                status="error",
                completeness_disclaimer=f"Multimodal and agent readiness analysis failed during crawl aggregation: {e}",
                facts=[f"Error during crawl aggregation: {e}"],
                analyses=[f"Multimodal agent engine encountered an error: {e}"],
            )

        try:
            from rankintel.engines.external_visibility_engine import ExternalVisibilityEngine
            ExternalVisibilityEngine.evaluate_site(result, config=self.config)
        except Exception as e:
            from rankintel.models.schema import SiteExternalVisibilityIntelligence
            result.external_visibility_intelligence = SiteExternalVisibilityIntelligence(
                status="error",
                limitations_and_disclaimers=[f"External visibility analysis failed during crawl aggregation: {e}"],
                facts=[f"Error during crawl aggregation: {e}"],
                analyses=[f"External visibility engine encountered an error: {e}"],
            )

        if getattr(self.config, "enable_sitemap_analysis", False):
            try:
                from rankintel.sitemaps.discovery import SitemapDiscovery
                from rankintel.sitemaps.fetcher import SitemapFetcher
                from rankintel.analyzers.sitemap_reconciler import SitemapReconciler

                if self.sitemap_documents is not None or self.sitemap_urls is not None:
                    docs = self.sitemap_documents or []
                    urls = self.sitemap_urls or {}
                else:
                    sitemap_candidates = SitemapDiscovery.discover_sitemap_urls(
                        base_url=self.base_url,
                        fallback_to_standard_paths=True,
                    )
                    docs, urls = ([], {})
                    if sitemap_candidates:
                        fetcher = SitemapFetcher(transport=self.transport)
                        docs, urls = fetcher.fetch_sitemaps_sync(sitemap_candidates)

                if docs or urls:
                    SitemapReconciler.reconcile(
                        site_crawl=result,
                        sitemap_documents=docs,
                        sitemap_urls=urls,
                        user_agent=self.config.user_agent,
                    )
            except Exception:
                pass

        try:
            from rankintel.analyzers.hreflang_analyzer import HreflangValidationAnalyzer
            HreflangValidationAnalyzer.analyze_site(result)
        except Exception as e:
            from rankintel.models.schema import HreflangValidationEvidence, HreflangValidationStatus
            result.hreflang_intelligence = HreflangValidationEvidence(
                status=HreflangValidationStatus.ERROR,
                scope="site",
                analyses=[f"Hreflang validation failed during crawl aggregation: {e}"],
            )

        try:
            from rankintel.analyzers.crawl_efficiency_analyzer import CrawlEfficiencyAnalyzer
            result.crawl_efficiency_intelligence = CrawlEfficiencyAnalyzer.analyze_site(result)
        except Exception as e:
            from rankintel.models.schema import CrawlEfficiencyEvidence, Milestone7Status
            result.crawl_efficiency_intelligence = CrawlEfficiencyEvidence(
                status=Milestone7Status.ERROR,
                scope="site",
                analyses=[f"Crawl efficiency analysis failed during crawl aggregation: {e}"],
            )

        try:
            from rankintel.analyzers.asset_waste_analyzer import AssetWasteAnalyzer
            result.asset_waste_intelligence = AssetWasteAnalyzer.analyze_site(result)
        except Exception as e:
            from rankintel.models.schema import AssetWasteEvidence, Milestone7Status
            result.asset_waste_intelligence = AssetWasteEvidence(
                status=Milestone7Status.ERROR,
                scope="site",
                analyses=[f"Asset waste analysis failed during crawl aggregation: {e}"],
            )

        return result
