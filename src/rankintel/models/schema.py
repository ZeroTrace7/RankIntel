"""
RankIntel Data Models for Multi-Engine Evidence & Synthesis.
"""
from __future__ import annotations
from enum import Enum
from typing import Dict, List, Optional, Any, Tuple
from pydantic import BaseModel, Field, model_validator

class BotCategory(str, Enum):
    SEARCH_ENGINE = "search_engine"
    AI_SEARCH = "ai_search"
    AI_TRAINING = "ai_training"
    PLATFORM = "platform"

class BotAccessStatus(str, Enum):
    ALLOWED = "ALLOWED"
    DISALLOWED = "DISALLOWED"

class BotMatrixEntry(BaseModel):
    bot_name: str
    category: str  # "Search Engine", "AI Search Agent", "AI Model Training", "Platform Bot"
    company_or_engine: str
    status: str  # "ALLOWED", "DISALLOWED"
    rule_source: str  # "explicit", "wildcard", "default_allow"
    business_impact: str
    matched_directive: Optional[str] = None
    line_number: Optional[int] = None
    raw_pattern: Optional[str] = None

class BotMatrixReport(BaseModel):
    url: str = ""
    robots_url: str = ""
    robots_found: bool = True
    total_bots_evaluated: int = 0
    search_allowed_count: int = 0
    ai_search_allowed_count: int = 0
    ai_training_blocked_count: int = 0
    entries: List[BotMatrixEntry] = Field(default_factory=list)
    recommendations: List[str] = Field(default_factory=list)

class BotStatus(BaseModel):
    bot: str
    status: str  # ALLOWED, BLOCKED, MISSING, PARTIAL
    category: str  # search or training
    engine: str = ""
    role_or_purpose: str = ""
    via_wildcard: bool = False

class RobotsEvidence(BaseModel):
    found: bool = False
    robots_url: str = ""
    bot_access: Dict[str, BotStatus] = Field(default_factory=dict)
    sitemaps: List[str] = Field(default_factory=list)
    crawl_delay: Optional[int] = None
    discovered_urls: List[str] = Field(default_factory=list)
    engine_source: str = ""
    bot_matrix: Optional[BotMatrixReport] = None

class OnPageEvidence(BaseModel):
    url: str = ""
    status_code: int = 0
    response_time_sec: float = 0.0
    title: str = ""
    title_length: int = 0
    meta_description: str = ""
    meta_desc_length: int = 0
    h1_count: int = 0
    h1_text: List[str] = Field(default_factory=list)
    h2_count: int = 0
    h2_text: List[str] = Field(default_factory=list)
    h3_count: int = 0
    h3_text: List[str] = Field(default_factory=list)
    total_images: int = 0
    images_with_alt: int = 0
    word_count: int = 0
    canonical_url: Optional[str] = None
    is_redirect: bool = False
    response_headers: Dict[str, str] = Field(default_factory=dict)
    internal_links: List[str] = Field(default_factory=list)
    external_links: List[str] = Field(default_factory=list)
    engine_source: str = ""
    raw_html: Optional[str] = None

class SchemaEvidence(BaseModel):
    detected_types: List[str] = Field(default_factory=list)
    deprecated_types_detected: List[str] = Field(default_factory=list)
    blocks_count: int = 0
    is_injected_via_js: bool = False
    validation_issues: List[str] = Field(default_factory=list)
    sameas_urls: List[str] = Field(default_factory=list)
    has_organization: bool = False
    has_author: bool = False
    engine_source: str = ""

class GeoCitabilityMethod(BaseModel):
    name: str
    label: str
    detected: bool
    score: int
    max_score: int
    impact: str
    details: Dict[str, Any] = Field(default_factory=dict)

class GeoAeoEvidence(BaseModel):
    overall_citability_score: int = 0
    answer_first_ratio: float = 0.0
    passage_density_ratio: float = 0.0
    statistical_density_per_1000: float = 0.0
    outbound_citations_count: int = 0
    authoritative_citations_count: int = 0
    llms_txt_found: bool = False
    llms_txt_warnings: List[str] = Field(default_factory=list)
    llms_full_found: bool = False
    question_h2s: List[str] = Field(default_factory=list)
    methods: List[GeoCitabilityMethod] = Field(default_factory=list)
    engine_source: str = ""

class TrustLayerScore(BaseModel):
    name: str
    label: str
    score: int = 0
    max_score: int = 5
    signals_found: List[str] = Field(default_factory=list)
    signals_missing: List[str] = Field(default_factory=list)


class B2BTrustSignals(BaseModel):
    organization_schema_present: bool = False
    service_or_local_business_schema_present: bool = False
    contact_phone_observed: bool = False
    contact_email_observed: bool = False
    physical_address_or_centre_observed: bool = False
    registration_identifiers_observed: List[str] = Field(default_factory=list)
    operating_capability_signals: List[str] = Field(default_factory=list)
    role_separation_signals: List[str] = Field(default_factory=list)
    role_conflation_risk: bool = False
    verification_status: str = "OBSERVED_WEBSITE_SIGNALS_UNVERIFIED"


class GovernmentDomainObservation(BaseModel):
    url: str
    hostname: str
    matched_rule: str
    relationship: str = "EXTERNAL_REFERENCE_ONLY"


class SocialIdentityObservation(BaseModel):
    url: str
    platform: str
    source: str  # schema_sameas, dom_link
    verification_status: str = "DECLARED_LINK_UNVERIFIED"


class AccreditationClaimObservation(BaseModel):
    claim_text: str
    standard_or_body: str
    context_role: str  # CONSULTANCY_SERVICE_CONTEXT, LABORATORY_CAPABILITY_CLAIM, THIRD_PARTY_PROVIDER_CONTEXT, CERTIFICATION_AUTHORITY_REFERENCE, GENERAL_MENTION
    verification_status: str = "OBSERVED_CLAIM_UNVERIFIED"


class TrustStackResult(BaseModel):
    overall_score: int = 0  # 0-100 normalized
    raw_score: int = 0      # 0-25 sum of 5 layers
    grade: str = "F"        # A, B, C, D, F
    ruleset_version: str = "trust_v2.0_recalibrated"
    layer_weights: Dict[str, float] = Field(default_factory=dict)
    layers: Dict[str, TrustLayerScore] = Field(default_factory=dict)
    summary: str = ""
    b2b_trust_signals: Optional[B2BTrustSignals] = None
    government_domain_observations: List[GovernmentDomainObservation] = Field(default_factory=list)
    social_identity_observations: List[SocialIdentityObservation] = Field(default_factory=list)
    accreditation_claim_observations: List[AccreditationClaimObservation] = Field(default_factory=list)
    calibration_notes: List[str] = Field(default_factory=list)
    limitations: List[str] = Field(default_factory=list)

class PerformanceMetric(BaseModel):
    name: str
    value: float
    unit: str
    status: str  # GOOD, NEEDS_IMPROVEMENT, POOR
    threshold_good: float
    threshold_poor: float


class LabMeasurementStatus(str, Enum):
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"
    ERROR = "ERROR"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    BLOCKED = "BLOCKED"


class LabAssetSummary(BaseModel):
    url: str
    resource_type: str = "other"
    transfer_bytes: Optional[int] = None
    encoded_body_bytes: Optional[int] = None
    decoded_body_bytes: Optional[int] = None
    duration_ms: Optional[float] = None
    status_code: Optional[int] = None
    mime_type: Optional[str] = None
    measurement_method: str = "unknown"
    cache_control: Optional[str] = None
    expires: Optional[str] = None
    etag: Optional[str] = None
    last_modified: Optional[str] = None
    initiator_type: Optional[str] = None
    initiator_url: Optional[str] = None
    render_blocking_status: Optional[str] = None
    request_count: int = 1
    is_critical: bool = False
    content_sha256: Optional[str] = None


class LabFailedResource(BaseModel):
    url: str
    resource_type: str = "other"
    status_code: Optional[int] = None
    failure_reason: str = ""
    is_critical: bool = False


class LabLcpAttribution(BaseModel):
    element_type: Optional[str] = None
    selector: Optional[str] = None
    resource_url: Optional[str] = None
    resource_size_bytes: Optional[int] = None
    observation_timestamp_ms: Optional[float] = None


class LabRunObservation(BaseModel):
    run_index: int
    observed_at: str
    http_status: Optional[int] = None
    ttfb_ms: Optional[float] = None
    fcp_ms: Optional[float] = None
    lcp_ms: Optional[float] = None
    cls: Optional[float] = None
    total_transfer_bytes: Optional[int] = None
    document_transfer_bytes: Optional[int] = None
    resource_count: int = 0
    failed_resource_count: int = 0
    status: LabMeasurementStatus = LabMeasurementStatus.SUCCESS
    notes: List[str] = Field(default_factory=list)


class PlaywrightLabViewportEvidence(BaseModel):
    measurement_source: str = "playwright_lab"
    provenance: str = "LAB_SYNTHETIC_BROWSER"
    status: LabMeasurementStatus = LabMeasurementStatus.UNAVAILABLE
    observed_at: Optional[str] = None
    url: str = ""
    final_url: Optional[str] = None
    http_status: Optional[int] = None
    waf_blocked: bool = False
    waf_provider: Optional[str] = None
    browser_name: str = "chromium"
    browser_version: Optional[str] = None
    viewport_width: int
    viewport_height: int
    device_scale_factor: float = 1.0
    is_mobile: bool = False
    user_agent: Optional[str] = None
    run_count: int = 0
    successful_runs: int = 0
    aggregation_method: str = "median"
    cache_state: str = "cold_fresh_context"
    throttling_profile: str = "none (unthrottled_local_network_and_cpu)"
    ttfb_ms: Optional[float] = None
    fcp_ms: Optional[float] = None
    lcp_ms: Optional[float] = None
    lcp_status: Optional[str] = None
    cls: Optional[float] = None
    cls_status: Optional[str] = None
    lcp_attribution: Optional[LabLcpAttribution] = None
    total_transfer_bytes: Optional[int] = None
    document_transfer_bytes: Optional[int] = None
    resource_count: int = 0
    largest_assets: List[LabAssetSummary] = Field(default_factory=list)
    all_assets: List[LabAssetSummary] = Field(default_factory=list)
    heavy_images_and_fonts: List[LabAssetSummary] = Field(default_factory=list)
    failed_resources: List[LabFailedResource] = Field(default_factory=list)
    critical_asset_issues: List[str] = Field(default_factory=list)
    oversized_image_candidates: List[Dict[str, Any]] = Field(default_factory=list)
    resource_timing_summary: Dict[str, Any] = Field(default_factory=dict)
    runs: List[LabRunObservation] = Field(default_factory=list)
    limitations: List[str] = Field(default_factory=list)
    error_message: Optional[str] = None


class PerformanceFinding(BaseModel):
    code: str
    severity: str  # HIGH, MEDIUM, INFO
    title: str
    description: str
    provenance: str
    viewport: Optional[str] = None
    evidence: Dict[str, Any] = Field(default_factory=dict)


class PerformanceEvidence(BaseModel):
    source: str = "local_probe"  # "pagespeed_crux_field", "pagespeed_lighthouse_lab", "playwright_lab", "local_probe", "unavailable"
    measurement_source: Optional[str] = None
    provenance: Optional[str] = None
    psi_status: Optional[str] = None
    psi_error_reason: Optional[str] = None
    overall_performance_score: int = 0  # 0-100
    ttfb_ms: float = 0.0
    fcp_ms: Optional[float] = None
    lcp_ms: Optional[float] = None
    cls: Optional[float] = None
    inp_ms: Optional[float] = None
    tbt_ms: Optional[float] = None
    inp_status: str = "INP_FIELD_DATA_UNAVAILABLE"
    playwright_lab_mobile: Optional[PlaywrightLabViewportEvidence] = None
    playwright_lab_desktop: Optional[PlaywrightLabViewportEvidence] = None
    metrics: List[PerformanceMetric] = Field(default_factory=list)
    findings: List[PerformanceFinding] = Field(default_factory=list)
    passed_audit: bool = True
    notes: List[str] = Field(default_factory=list)
    limitations: List[str] = Field(default_factory=list)

class SecurityStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    PARTIAL = "PARTIAL"
    UNKNOWN = "UNKNOWN"
    UNAVAILABLE = "UNAVAILABLE"
    NOT_APPLICABLE = "NOT_APPLICABLE"

class SecurityFindingCategory(str, Enum):
    SEO_PROBLEM = "seo_problem"
    SECURITY_VULNERABILITY = "security_vulnerability"
    BEST_PRACTICE = "best_practice"

class SecuritySeverity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFO = "INFO"
    UNKNOWN = "UNKNOWN"

class SecurityFinding(BaseModel):
    code: str
    title: str
    category: SecurityFindingCategory
    severity: SecuritySeverity
    description: str
    recommendation: str
    header_name: Optional[str] = None
    header_value: Optional[str] = None

class TlsCertificateDetails(BaseModel):
    is_valid: bool = False
    issuer: Dict[str, str] = Field(default_factory=dict)
    subject: Dict[str, str] = Field(default_factory=dict)
    expires_at: Optional[str] = None
    days_until_expiration: Optional[int] = None
    protocol_version: Optional[str] = None
    cipher: Optional[str] = None
    error_message: Optional[str] = None
    handshake_status: SecurityStatus = SecurityStatus.UNKNOWN

class CookieSecurityDetails(BaseModel):
    name: str
    secure: bool = False
    httponly: bool = False
    samesite: Optional[str] = None
    issues: List[str] = Field(default_factory=list)

class SecurityEvidence(BaseModel):
    url: str = ""
    engine_source: str = ""
    is_https: bool = True
    overall_status: SecurityStatus = SecurityStatus.UNKNOWN
    total_findings: int = 0
    critical_count: int = 0
    high_count: int = 0
    medium_count: int = 0
    low_count: int = 0
    info_count: int = 0
    headers_evaluated: Dict[str, str] = Field(default_factory=dict)
    hsts_present: bool = False
    hsts_include_subdomains: bool = False
    hsts_preload: bool = False
    hsts_max_age: Optional[int] = None
    csp_present: bool = False
    csp_directives: List[str] = Field(default_factory=list)
    x_frame_options: Optional[str] = None
    x_content_type_options: Optional[str] = None
    referrer_policy: Optional[str] = None
    permissions_policy_present: bool = False
    server_leakage: List[str] = Field(default_factory=list)
    mixed_content_resources: List[str] = Field(default_factory=list)
    tls_details: Optional[TlsCertificateDetails] = None
    cookies: List[CookieSecurityDetails] = Field(default_factory=list)
    findings: List[SecurityFinding] = Field(default_factory=list)
    recommendations: List[str] = Field(default_factory=list)


class ImageFormatEvidence(BaseModel):
    declared_format: str = "UNKNOWN"     # Extracted from URL extension or type attribute
    observed_mime_type: str = "UNKNOWN"  # Populated only if image response was observed
    is_modern_format: bool = False       # True for webp, avif, svg

class ImageDetail(BaseModel):
    src: str
    alt: Optional[str] = None
    alt_status: str = "MISSING"          # "OPTIMAL", "MISSING", "EMPTY_DECORATIVE", "GENERIC_FILENAME"
    has_dimensions: bool = False
    width: Optional[int] = None
    height: Optional[int] = None
    is_responsive: bool = False          # Has srcset, sizes, or nested in <picture>
    is_lazy: bool = False
    is_fetchpriority_high: bool = False
    format_evidence: ImageFormatEvidence = Field(default_factory=ImageFormatEvidence)
    potential_layout_shift_risk: bool = False # Missing dimensions without inline aspect-ratio style
    potential_lcp_risk: bool = False     # Heuristic flag: early/above-fold image is lazy-loaded

class HtmlHeadEvidence(BaseModel):
    viewport_present: bool = False
    viewport_configuration: Optional[str] = None
    responsive_behavior: str = "UNKNOWN" # UNKNOWN unless verified via browser rendering
    lang_present: bool = False
    lang_code: Optional[str] = None
    charset_present: bool = False
    charset_declared: Optional[str] = None
    heading_hierarchy_valid: bool = True
    heading_skips: List[str] = Field(default_factory=list)
    insecure_resource_urls: List[str] = Field(default_factory=list)

class ImageSEOEvidence(BaseModel):
    engine_source: str = ""
    total_images: int = 0
    images_with_alt: int = 0
    missing_alt_count: int = 0
    generic_alt_count: int = 0
    decorative_alt_count: int = 0
    missing_dimensions_count: int = 0
    modern_format_count: int = 0
    legacy_format_count: int = 0
    lazy_loaded_count: int = 0
    early_lazy_lcp_risks_count: int = 0
    images: List[ImageDetail] = Field(default_factory=list)
    head_audit: Optional[HtmlHeadEvidence] = None

class AccessibilitySeverity(str, Enum):
    CRITICAL = "CRITICAL"
    SERIOUS = "SERIOUS"
    MODERATE = "MODERATE"
    MINOR = "MINOR"
    UNKNOWN = "UNKNOWN"

class WcagLevel(str, Enum):
    A = "A"
    AA = "AA"
    AAA = "AAA"
    UNKNOWN = "UNKNOWN"

class WcagStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    PARTIAL = "PARTIAL"
    UNKNOWN = "UNKNOWN"
    UNAVAILABLE = "UNAVAILABLE"
    NOT_APPLICABLE = "NOT_APPLICABLE"

class AccessibilityViolation(BaseModel):
    rule_id: str
    wcag_sc: str = ""
    level: WcagLevel = WcagLevel.UNKNOWN
    severity: AccessibilitySeverity = AccessibilitySeverity.UNKNOWN
    description: str
    help_url: str = ""
    selector: Optional[str] = None
    html_snippet: Optional[str] = None
    failure_summary: str = ""
    tier: str = "static" # "static" or "axe_rendered"

class AccessibilityEvidence(BaseModel):
    url: str = ""
    engine_source: str = "static_ast_auditor" 
    browser_evaluated: bool = False
    wcag_aa_status: WcagStatus = WcagStatus.UNKNOWN
    total_violations: int = 0
    critical_count: int = 0
    serious_count: int = 0
    moderate_count: int = 0
    minor_count: int = 0
    rules_evaluated_count: int = 0
    rules_passed_count: int = 0
    violations: List[AccessibilityViolation] = Field(default_factory=list)
    visual_contrast_status: WcagStatus = WcagStatus.UNKNOWN
    touch_target_status: WcagStatus = WcagStatus.UNKNOWN
    recommendations: List[str] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)

class EvidenceProvenanceTag(BaseModel):
    """Tracks which engine produced a specific finding, with confidence rating."""
    finding: str
    source_file: str
    engine: str
    evidence_snippet: str = ""
    confidence: str = "high"  # high, medium, low
    confirmed_by: List[str] = Field(default_factory=list)
    contradicted_by: List[str] = Field(default_factory=list)

class KeywordIntelligence(BaseModel):
    """Keyword ranking and traffic data from cloud sources."""
    source: str = "openseo_mcp"
    estimated_monthly_traffic: int = 0
    total_keywords: int = 0
    top_keywords: List[Dict[str, Any]] = Field(default_factory=list)
    keyword_gaps: List[Dict[str, Any]] = Field(default_factory=list)

class BacklinkIntelligence(BaseModel):
    """Backlink authority data from cloud sources."""
    source: str = "openseo_mcp"
    referring_domains: int = 0
    total_backlinks: int = 0
    domain_authority_score: int = 0
    top_anchors: List[str] = Field(default_factory=list)

class CloudIntelligenceEvidence(BaseModel):
    """Aggregated cloud intelligence (keyword + backlink + AI visibility)."""
    available: bool = False
    keywords: Optional[KeywordIntelligence] = None
    backlinks: Optional[BacklinkIntelligence] = None
    ai_visibility_score: int = 0
    notes: List[str] = Field(default_factory=list)

class ContentExtractionMethod(str, Enum):
    SEMANTIC_MAIN = "SEMANTIC_MAIN"
    SEMANTIC_ARTICLE = "SEMANTIC_ARTICLE"
    ROLE_MAIN = "ROLE_MAIN"
    HEURISTIC_PRUNED_BODY = "HEURISTIC_PRUNED_BODY"
    RAW_BODY_FALLBACK = "RAW_BODY_FALLBACK"
    UNAVAILABLE = "UNAVAILABLE"

class WordCountTier(str, Enum):
    """Descriptive telemetry measurement buckets (configuration-dependent, not universal SEO value judgments)."""
    EMPTY = "EMPTY"             # 0 words
    VERY_LOW = "VERY_LOW"       # 1 - 99 words
    LOW = "LOW"                 # 100 - 199 words (Screaming Frog default low-content filter is <200)
    MODERATE = "MODERATE"       # 200 - 599 words
    SUBSTANTIVE = "SUBSTANTIVE" # 600+ words measurement bucket
    UNAVAILABLE = "UNAVAILABLE"

class TitleH1AlignmentStatus(str, Enum):
    STRONG_ALIGNMENT = "STRONG_ALIGNMENT"
    MODERATE_ALIGNMENT = "MODERATE_ALIGNMENT"
    WEAK_ALIGNMENT = "WEAK_ALIGNMENT"
    MISALIGNED = "MISALIGNED"
    UNAVAILABLE = "UNAVAILABLE"

class ThinContentEvidence(BaseModel):
    """Factual telemetry regarding main content density and placeholder copy."""
    word_count_tier: WordCountTier = WordCountTier.UNAVAILABLE
    has_substantive_content: bool = False
    is_empty_or_whitespace: bool = False
    placeholder_text_detected: bool = False
    placeholder_snippets: List[str] = Field(default_factory=list)
    boilerplate_dominated: bool = False
    facts: List[str] = Field(default_factory=list)
    recommendations: List[str] = Field(default_factory=list)

class TitleH1RelationshipEvidence(BaseModel):
    """Observed relationship between Title, H1, and main content keywords."""
    title_text: Optional[str] = None
    h1_text: Optional[str] = None
    title_h1_exact_match: bool = False
    title_in_h1: bool = False
    h1_in_title: bool = False
    token_overlap_ratio: float = 0.0
    lead_content_keyword_ratio: float = 0.0
    full_content_keyword_ratio: float = 0.0
    alignment_status: TitleH1AlignmentStatus = TitleH1AlignmentStatus.UNAVAILABLE
    notes: List[str] = Field(default_factory=list)

class HeadingSectionDetail(BaseModel):
    heading_tag: str
    heading_text: str
    word_count: int

class HeadingStructureEvidence(BaseModel):
    """Observed heading hierarchy, sequence, and section distribution."""
    total_headings: int = 0
    h1_count: int = 0
    h2_count: int = 0
    h3_count: int = 0
    h4_count: int = 0
    h5_count: int = 0
    h6_count: int = 0
    heading_hierarchy_valid: bool = True
    heading_skips: List[str] = Field(default_factory=list)
    multiple_h1_detected: bool = False
    h1_texts: List[str] = Field(default_factory=list)
    empty_headings_count: int = 0
    empty_headings: List[str] = Field(default_factory=list)
    empty_sections_count: int = 0
    average_words_per_section: float = 0.0
    sections: List[HeadingSectionDetail] = Field(default_factory=list)
    anomalies: List[str] = Field(default_factory=list)

class ContentEvidence(BaseModel):
    """Comprehensive single-page Content Intelligence evidence."""
    url: str = ""
    engine_source: str = "content_engine"
    extraction_method: ContentExtractionMethod = ContentExtractionMethod.UNAVAILABLE
    main_content_text_preview: str = ""
    main_content_word_count: int = 0
    main_content_char_count: int = 0
    total_body_word_count: int = 0
    content_to_boilerplate_ratio: float = 0.0
    paragraph_count: int = 0
    sentence_count: int = 0
    exact_content_hash: str = ""  # SHA-256 of normalized main-content text (exact duplicate main-content detection)
    html_hash: str = ""           # SHA-256 of normalized full body HTML (exact full-page HTML duplicate detection)
    simhash: str = ""             # 64-bit SimHash hex fingerprint of main content
    thin_content: ThinContentEvidence = Field(default_factory=ThinContentEvidence)
    title_h1_relationship: TitleH1RelationshipEvidence = Field(default_factory=TitleH1RelationshipEvidence)
    heading_structure: HeadingStructureEvidence = Field(default_factory=HeadingStructureEvidence)
    facts: List[str] = Field(default_factory=list)

class ExactDuplicateCluster(BaseModel):
    cluster_id: str
    content_hash: str
    word_count: int
    urls: List[str] = Field(default_factory=list)

class NearDuplicatePair(BaseModel):
    url_a: str
    url_b: str
    similarity_percentage: float
    hamming_distance: int
    method: str = "simhash_shingle_jaccard"

class RepeatedBoilerplateBlock(BaseModel):
    text_snippet: str
    word_count: int
    page_count: int
    pages: List[str] = Field(default_factory=list)

class SiteContentIntelligence(BaseModel):
    """Site-wide multi-page content analysis (duplicates, near-duplicates, boilerplate)."""
    total_pages_evaluated: int = 0
    exact_duplicate_clusters_count: int = 0
    exact_duplicate_clusters: List[ExactDuplicateCluster] = Field(default_factory=list)
    near_duplicate_pairs_count: int = 0
    near_duplicate_pairs: List[NearDuplicatePair] = Field(default_factory=list)
    repeated_boilerplate_blocks_count: int = 0
    repeated_boilerplate_blocks: List[RepeatedBoilerplateBlock] = Field(default_factory=list)
    thin_content_urls: List[str] = Field(default_factory=list)
    heading_skip_urls: List[str] = Field(default_factory=list)
    title_h1_mismatch_urls: List[str] = Field(default_factory=list)
    page_content_evidence: Dict[str, ContentEvidence] = Field(default_factory=dict)

class EvidenceNature(str, Enum):
    OBSERVED = "OBSERVED"
    INFERRED = "INFERRED"
    UNAVAILABLE = "UNAVAILABLE"

# ==============================================================================
# Phase 8.2 — Entity Intelligence Models
# ==============================================================================

class EntityType(str, Enum):
    ORGANIZATION = "ORGANIZATION"
    LOCAL_BUSINESS = "LOCAL_BUSINESS"
    PERSON = "PERSON"
    PRODUCT = "PRODUCT"
    SERVICE = "SERVICE"
    PLACE = "PLACE"
    OTHER = "OTHER"

class EntitySource(str, Enum):
    JSON_LD = "JSON_LD"
    META_TAG = "META_TAG"
    VISIBLE_HTML = "VISIBLE_HTML"
    MICRODATA = "MICRODATA"
    UNAVAILABLE = "UNAVAILABLE"

class EntitySignalType(str, Enum):
    STRUCTURED_DATA_DECLARATION = "structured_data_declaration"
    BRAND_OR_SITE_NAME_SIGNAL = "brand_or_site_name_signal"
    CONTACT_SIGNAL = "contact_signal"
    COPYRIGHT_SIGNAL = "copyright_signal"
    AUTHOR_BYLINE_SIGNAL = "author_byline_signal"

class EntityAlignmentStatus(str, Enum):
    EXACT_MATCH = "EXACT_MATCH"
    NORMALIZED_MATCH = "NORMALIZED_MATCH"
    PARTIAL_MATCH = "PARTIAL_MATCH"
    DIVERGENT_IDENTITY_SUSPECTED = "DIVERGENT_IDENTITY_SUSPECTED"
    UNAVAILABLE = "UNAVAILABLE"
    NOT_APPLICABLE = "NOT_APPLICABLE"

class EntityRelationshipType(str, Enum):
    ORGANIZATION_TO_WEBSITE = "organization_to_website"
    ORGANIZATION_TO_LOCATION = "organization_to_location"
    ORGANIZATION_TO_SOCIAL_PROFILE = "organization_to_social_profile"
    PRODUCT_TO_ORGANIZATION = "product_to_organization"
    SERVICE_TO_ORGANIZATION = "service_to_organization"
    PERSON_TO_ORGANIZATION = "person_to_organization"
    OTHER = "other"

class DetectedEntity(BaseModel):
    """Observable entity identified from structured data or visible page signals."""
    entity_type: EntityType = EntityType.OTHER
    name: str
    normalized_name: str = ""
    source: EntitySource = EntitySource.UNAVAILABLE
    signal_type: EntitySignalType = EntitySignalType.STRUCTURED_DATA_DECLARATION
    url: str = ""
    declared_url: Optional[str] = None
    structured_data_type: Optional[str] = None
    description: Optional[str] = None
    telephone: Optional[str] = None
    email: Optional[str] = None
    address: Optional[str] = None
    same_as: List[str] = Field(default_factory=list)
    identifiers: Dict[str, str] = Field(default_factory=dict)
    raw_context: Optional[str] = None
    confidence_nature: EvidenceNature = EvidenceNature.OBSERVED

class EntityRelationship(BaseModel):
    """Simple observable relationship between entities or entity and property."""
    subject_name: str
    subject_type: EntityType
    relation: EntityRelationshipType
    object_name: str
    object_type: str
    source: str = ""
    evidence_text: Optional[str] = None

class VisibleStructuredComparison(BaseModel):
    """Contextual comparison between structured data declarations and visible brand/text signals."""
    entity_type: EntityType
    attribute_name: str  # "name", "address", "telephone", etc.
    structured_value: Optional[str] = None
    visible_value: Optional[str] = None
    alignment_status: EntityAlignmentStatus = EntityAlignmentStatus.UNAVAILABLE
    notes: str = ""

class EntityEvidence(BaseModel):
    """Comprehensive single-page Entity Intelligence evidence."""
    url: str = ""
    engine_source: str = "entity_engine"
    total_entities_detected: int = 0
    detected_entities: List[DetectedEntity] = Field(default_factory=list)
    relationships: List[EntityRelationship] = Field(default_factory=list)
    structured_vs_visible: List[VisibleStructuredComparison] = Field(default_factory=list)
    facts: List[str] = Field(default_factory=list)

class EntityInconsistency(BaseModel):
    """Observable cross-page attribute variation/conflict for an apparent entity."""
    entity_type: EntityType
    entity_name: str
    attribute: str  # "name", "address", "telephone", "url", "sameAs"
    conflicting_values: Dict[str, List[str]] = Field(default_factory=dict)  # value -> list of URLs
    details: str = ""

class PrimaryOrganizationCandidate(BaseModel):
    """Candidate primary organization identified by observable evidence (not definitive identity)."""
    candidate_name: Optional[str] = None
    selection_reasons: List[str] = Field(default_factory=list)
    evidence_sources: List[str] = Field(default_factory=list)
    confidence_nature: EvidenceNature = EvidenceNature.OBSERVED

class SiteEntityIntelligence(BaseModel):
    """Site-wide multi-page entity intelligence and consistency tracking."""
    total_pages_evaluated: int = 0
    total_entities_detected: int = 0
    unique_entities_count: int = 0
    primary_organization_candidate: Optional[PrimaryOrganizationCandidate] = None
    inconsistencies_count: int = 0
    inconsistencies: List[EntityInconsistency] = Field(default_factory=list)
    all_entities: List[DetectedEntity] = Field(default_factory=list)
    all_relationships: List[EntityRelationship] = Field(default_factory=list)
    page_entity_evidence: Dict[str, EntityEvidence] = Field(default_factory=dict)

class CrawlStatus(str, Enum):
    QUEUED = "QUEUED"
    FETCHED = "FETCHED"
    SKIPPED = "SKIPPED"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    REDIRECTED = "REDIRECTED"
    DUPLICATE = "DUPLICATE"

class CrawlabilityStatus(str, Enum):
    ALLOWED = "ALLOWED"
    BLOCKED = "BLOCKED"
    UNKNOWN = "UNKNOWN"

class IndexabilityStatus(str, Enum):
    INDEXABLE = "INDEXABLE"
    NOINDEX = "NOINDEX"
    REDIRECT = "REDIRECT"
    ERROR = "ERROR"
    UNKNOWN = "UNKNOWN"

class CanonicalizationSignal(str, Enum):
    SELF_REFERENCING = "SELF_REFERENCING"
    CANONICALIZED_ELSEWHERE = "CANONICALIZED_ELSEWHERE"
    CROSS_DOMAIN = "CROSS_DOMAIN"
    MISSING = "MISSING"
    INVALID_TARGET = "INVALID_TARGET"

class IndexConfirmationStatus(str, Enum):
    CONFIRMED_INDEXED = "CONFIRMED_INDEXED"
    CONFIRMED_NOT_INDEXED = "CONFIRMED_NOT_INDEXED"
    UNKNOWN = "UNKNOWN"

class SearchEligibilityRecord(BaseModel):
    url: str
    crawlability: CrawlabilityStatus = CrawlabilityStatus.UNKNOWN
    indexability: IndexabilityStatus = IndexabilityStatus.UNKNOWN
    canonicalization: CanonicalizationSignal = CanonicalizationSignal.MISSING
    confirmation: IndexConfirmationStatus = IndexConfirmationStatus.UNKNOWN
    canonical_target: Optional[str] = None
    http_status: int = 0
    meta_robots_directives: List[str] = Field(default_factory=list)
    x_robots_tag_directives: List[str] = Field(default_factory=list)
    in_sitemap: bool = False
    inbound_links_count: int = 0
    requires_js_to_render: bool = False
    evaluation_notes: List[str] = Field(default_factory=list)

class CrawlConfig(BaseModel):
    max_pages: int = Field(default=50, ge=1, le=500)
    max_depth: int = Field(default=3, ge=1, le=10)
    concurrency: int = Field(default=5, ge=1, le=20)
    crawl_delay: float = Field(default=0.1, ge=0.0, le=5.0)
    timeout_sec: float = Field(default=15.0, ge=1.0, le=60.0)
    respect_robots_txt: bool = True
    allowed_subdomains: bool = False
    max_retries: int = Field(default=2, ge=0, le=5)
    retry_backoff_sec: float = Field(default=0.5, ge=0.0, le=10.0)
    strip_tracking_params: bool = True
    enable_sitemap_analysis: bool = False
    enable_browser_rendering: bool = False
    enable_external_visibility: bool = False
    external_visibility_providers: Optional[List[str]] = None
    user_agent: str = "RankIntel/2.0 (+https://github.com/ZeroTrace7/RankIntel)"

    @model_validator(mode="before")
    @classmethod
    def handle_aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "timeout" in data and "timeout_sec" not in data:
                data["timeout_sec"] = data.pop("timeout")
            if "respect_robots" in data and "respect_robots_txt" not in data:
                data["respect_robots_txt"] = data.pop("respect_robots")
        return data

    @property
    def timeout(self) -> float:
        return self.timeout_sec

    @property
    def respect_robots(self) -> bool:
        return self.respect_robots_txt

class RedirectHop(BaseModel):
    url: str
    status_code: int
    location: str
    latency_ms: Optional[float] = None

class RedirectChainStatus(str, Enum):
    RESOLVED = "RESOLVED"
    MULTI_HOP = "MULTI_HOP"
    LOOP = "LOOP"
    BROKEN_TARGET = "BROKEN_TARGET"
    EXCEEDED_MAX_HOPS = "EXCEEDED_MAX_HOPS"
    MISSING_LOCATION = "MISSING_LOCATION"
    UNVERIFIED_TARGET = "UNVERIFIED_TARGET"

class RedirectChainRecord(BaseModel):
    initial_url: str
    final_url: str
    total_hops: int = 0
    hops: List[RedirectHop] = Field(default_factory=list)
    has_loop: bool = False
    status: RedirectChainStatus = RedirectChainStatus.RESOLVED
    total_latency_ms: Optional[float] = None
    notes: List[str] = Field(default_factory=list)

class CanonicalChainStatus(str, Enum):
    SELF_REFERENCING = "SELF_REFERENCING"
    RESOLVED = "RESOLVED"
    CHAIN = "CHAIN"
    LOOP = "LOOP"
    POINTS_TO_REDIRECT = "POINTS_TO_REDIRECT"
    POINTS_TO_DEAD_URL = "POINTS_TO_DEAD_URL"
    UNVERIFIED_TARGET = "UNVERIFIED_TARGET"
    MISSING = "MISSING"
    INVALID_TARGET = "INVALID_TARGET"

class CanonicalChainRecord(BaseModel):
    source_url: str
    declared_canonical: Optional[str] = None
    final_canonical: Optional[str] = None
    total_hops: int = 0
    has_loop: bool = False
    points_to_redirect: bool = False
    points_to_dead_url: bool = False
    status: CanonicalChainStatus = CanonicalChainStatus.RESOLVED
    hops: List[str] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)

class HygieneAnomalyType(str, Enum):
    TRAILING_SLASH = "TRAILING_SLASH"
    PROTOCOL_HTTP_HTTPS = "PROTOCOL_HTTP_HTTPS"
    WWW_SUBDOMAIN = "WWW_SUBDOMAIN"
    PATH_CASING = "PATH_CASING"
    QUERY_PARAM_ORDER = "QUERY_PARAM_ORDER"
    TRACKING_PARAMETERS = "TRACKING_PARAMETERS"
    MULTIPLE_SLASHES = "MULTIPLE_SLASHES"

class HygieneEvidenceType(str, Enum):
    IDENTICAL_EXTRACTED_TEXT = "IDENTICAL_EXTRACTED_TEXT"
    ACTUAL_DUPLICATE_CONTENT = "IDENTICAL_EXTRACTED_TEXT"
    REDIRECT_EQUIVALENT = "REDIRECT_EQUIVALENT"
    CANONICAL_EQUIVALENT = "CANONICAL_EQUIVALENT"
    POTENTIAL_DUPLICATE_REPRESENTATION = "POTENTIAL_DUPLICATE_REPRESENTATION"
    DISTINCT_CONTENT_VARIANT = "DISTINCT_CONTENT_VARIANT"

class HygieneAnomaly(BaseModel):
    anomaly_type: HygieneAnomalyType
    primary_url: str
    duplicate_url: str
    recommendation: str
    evidence_type: HygieneEvidenceType = HygieneEvidenceType.POTENTIAL_DUPLICATE_REPRESENTATION
    evidence_notes: List[str] = Field(default_factory=list)

class CrawlRecord(BaseModel):
    url: str
    normalized_url: str
    identity_url: str
    crawl_status: CrawlStatus
    depth: int
    parent_url: Optional[str] = None
    discovery_source: str = "internal_link"  # seed, internal_link, sitemap
    status_code: int = 0
    content_type: str = ""
    response_bytes: int = 0
    fetch_time_sec: float = 0.0
    retry_count: int = 0
    failure_reason: Optional[str] = None
    raw_html: Optional[str] = None
    discovered_links: List[str] = Field(default_factory=list)
    response_headers: Dict[str, Any] = Field(default_factory=dict)
    redirect_url: Optional[str] = None
    retrieval_readiness: Optional[RetrievalReadinessEvidence] = None
    answerability: Optional[AnswerabilityEvidence] = None
    claim_grounding: Optional[ClaimGroundingEvidence] = None
    schema_validation: Optional[SchemaGraphValidationEvidence] = None
    multimodal_agent: Optional[MultimodalAgentIntelligence] = None


class PageSummary(BaseModel):
    """Summary of a single crawled page for site-wide analysis."""
    url: str
    status_code: int = 200
    title: str = ""
    title_length: int = 0
    meta_desc_length: int = 0
    h1_count: int = 0
    has_canonical: bool = False
    word_count: int = 0
    schema_types: List[str] = Field(default_factory=list)
    issues: List[str] = Field(default_factory=list)

class LinkClassification(str, Enum):
    INTERNAL = "INTERNAL"
    EXTERNAL = "EXTERNAL"
    SPECIAL = "SPECIAL"  # mailto, tel, javascript, data, etc.

class NodeOrphanStatus(str, Enum):
    ROOT = "ROOT"
    CONNECTED = "CONNECTED"
    POTENTIAL_ORPHAN = "POTENTIAL_ORPHAN"

class NodeCrawlState(str, Enum):
    CRAWLED = "CRAWLED"
    DISCOVERED_UNCRAWLED = "DISCOVERED_UNCRAWLED"

class ReachabilityInGraph(str, Enum):
    REACHABLE_FROM_ROOT = "REACHABLE_FROM_ROOT"
    UNREACHABLE_IN_OBSERVED_GRAPH = "UNREACHABLE_IN_OBSERVED_GRAPH"

class LinkGraphNode(BaseModel):
    url: str
    identity_url: str
    crawl_state: NodeCrawlState = NodeCrawlState.CRAWLED
    orphan_status: NodeOrphanStatus = NodeOrphanStatus.CONNECTED
    reachability: ReachabilityInGraph = ReachabilityInGraph.REACHABLE_FROM_ROOT
    status_code: Optional[int] = None
    click_depth: Optional[int] = None           # Shortest path from root; None if unreachable in observed graph
    inbound_internal_count: int = 0             # Unique internal referring pages (excl. self)
    outbound_internal_count: int = 0            # Unique internal target pages (excl. self)
    total_inbound_links: int = 0                # Total observed inbound links (including duplicates)
    total_outbound_links: int = 0               # Total observed outbound links (including duplicates)
    self_links_count: int = 0                   # Observed self-referencing links
    external_outbound_count: int = 0            # Outgoing links to external domains
    internal_equity_score: float = 0.0          # Internal PageRank score (sums to ~1.0)
    equity_percentile: float = 0.0              # 0.0 - 100.0% relative rank in graph
    is_dead_end: bool = False                   # True if outbound_internal_count == 0

class LinkGraphEdge(BaseModel):
    source_url: str
    target_url: str
    link_count: int = 1

class InternalLinkGraphSummary(BaseModel):
    root_url: str
    total_nodes: int = 0
    crawled_nodes_count: int = 0
    discovered_uncrawled_count: int = 0
    total_internal_edges: int = 0
    total_external_links_found: int = 0
    strongly_connected_components: int = 0
    weakly_connected_components: int = 0
    max_click_depth: int = 0
    deep_pages_count: int = 0                   # Click depth > 3
    potential_orphan_count: int = 0
    unreachable_in_observed_graph_count: int = 0
    dead_ends_count: int = 0
    nodes: Dict[str, LinkGraphNode] = Field(default_factory=dict)
    potential_orphans: List[str] = Field(default_factory=list)
    unreachable_in_observed_graph: List[str] = Field(default_factory=list)
    deep_pages: List[str] = Field(default_factory=list)
    dead_ends: List[str] = Field(default_factory=list)
    top_equity_pages: List[str] = Field(default_factory=list)
    lowest_equity_pages: List[str] = Field(default_factory=list)

# ==============================================================================
# Phase 8.3 — Internal-Link Intelligence Models
# ==============================================================================

class DiscoveredLinkItem(BaseModel):
    """Individual link extracted from page DOM with attributes and anchor text."""
    source_url: str
    target_url: str
    target_identity_url: str
    anchor_text: str = ""
    is_empty_anchor: bool = False
    is_image_link: bool = False
    image_alt: Optional[str] = None
    rel_attributes: List[str] = Field(default_factory=list)
    is_nofollow: bool = False
    is_sponsored: bool = False
    is_ugc: bool = False
    target_attribute: Optional[str] = None
    link_classification: LinkClassification = LinkClassification.INTERNAL

class GenericAnchorOccurrence(BaseModel):
    """Occurrence of generic or non-descriptive anchor text."""
    anchor_text: str
    target_url: str
    count: int = 1

class AnchorAmbiguityFinding(BaseModel):
    """Identical anchor text pointing to multiple distinct internal destinations."""
    anchor_text: str
    target_urls: List[str] = Field(default_factory=list)
    source_pages: List[str] = Field(default_factory=list)
    total_occurrences: int = 0
    observation: str = ""

class BrokenInternalLinkItem(BaseModel):
    """Internal link pointing to a failed or HTTP 4xx/5xx destination observed in crawl records."""
    source_url: str
    target_url: str
    anchor_text: str = ""
    status_code: Optional[int] = None
    failure_reason: Optional[str] = None

class LinkStructuralFindingType(str, Enum):
    NO_DISCOVERED_INCOMING_LINKS = "NO_DISCOVERED_INCOMING_LINKS"
    LIMITED_CONNECTIVITY = "LIMITED_CONNECTIVITY"
    ZERO_OUTLINKS = "ZERO_OUTLINKS"
    DEEP_CLICK_DEPTH = "DEEP_CLICK_DEPTH"
    BROKEN_TARGET = "BROKEN_TARGET"
    GENERIC_ANCHOR_USAGE = "GENERIC_ANCHOR_USAGE"
    AMBIGUOUS_ANCHOR = "AMBIGUOUS_ANCHOR"

class LinkStructuralFinding(BaseModel):
    """Evidence-backed structural finding or opportunity."""
    finding_type: LinkStructuralFindingType
    affected_url: str
    evidence: str
    observation: str
    recommendation: str

class LinkConcentrationTelemetry(BaseModel):
    """Link distribution and equity concentration telemetry."""
    total_internal_links: int = 0
    unique_internal_edges: int = 0
    top_linked_pages: List[Tuple[str, int]] = Field(default_factory=list)
    top_5_concentration_pct: float = 0.0

class SiteAnchorIntelligence(BaseModel):
    """Site-wide anchor text statistics and anomalies."""
    total_anchors_observed: int = 0
    unique_anchor_texts_count: int = 0
    empty_anchors_count: int = 0
    empty_anchor_sources: List[str] = Field(default_factory=list)
    generic_anchors_count: int = 0
    generic_anchor_occurrences: List[GenericAnchorOccurrence] = Field(default_factory=list)
    conflicting_anchors_count: int = 0
    conflicting_anchors: List[AnchorAmbiguityFinding] = Field(default_factory=list)
    top_anchor_texts: List[Tuple[str, int]] = Field(default_factory=list)

class InternalLinkEvidence(BaseModel):
    """Single-page internal link evidence."""
    url: str = ""
    engine_source: str = ""
    status: EvidenceNature = EvidenceNature.OBSERVED
    total_links_found: int = 0
    internal_links_count: int = 0
    external_links_count: int = 0
    special_links_count: int = 0
    unique_internal_outlinks_count: int = 0
    unique_external_outlinks_count: int = 0
    nofollow_links_count: int = 0
    empty_anchor_count: int = 0
    generic_anchor_count: int = 0
    generic_anchors: List[GenericAnchorOccurrence] = Field(default_factory=list)
    sample_internal_links: List[DiscoveredLinkItem] = Field(default_factory=list)
    sample_external_links: List[DiscoveredLinkItem] = Field(default_factory=list)
    crawl_depth: Optional[int] = None
    inbound_internal_count: Optional[int] = None
    facts: List[str] = Field(default_factory=list)
    observations: List[str] = Field(default_factory=list)

class OutlinkDiscoveryStatus(str, Enum):
    NO_DISCOVERED_OUTLINKS = "NO_DISCOVERED_OUTLINKS"
    HAS_DISCOVERED_OUTLINKS = "HAS_DISCOVERED_OUTLINKS"
    UNVERIFIED = "UNVERIFIED"

class PageLinkAnalysisRecord(BaseModel):
    """Normalized observable link data per page for benchmarking & link analysis comparison.
    Aligned with overlapping observable dimensions commonly benchmarked in link-analysis audits:
    crawl_depth, inlinks_count, unique_inlinks_count, outlinks_count, unique_outlinks_count,
    outlink_discovery_status, sample_inlink_sources, sample_outlink_targets, sample_inlink_anchors.
    Preserves strict partial-crawl semantics (NO_DISCOVERED_OUTLINKS vs HAS_DISCOVERED_OUTLINKS vs UNVERIFIED).
    """
    url: str
    crawl_depth: Optional[int] = None
    inlinks_count: int = 0
    unique_inlinks_count: int = 0
    outlinks_count: int = 0
    unique_outlinks_count: int = 0
    outlink_discovery_status: OutlinkDiscoveryStatus = OutlinkDiscoveryStatus.UNVERIFIED
    sample_inlink_sources: List[str] = Field(default_factory=list)
    sample_outlink_targets: List[str] = Field(default_factory=list)
    sample_inlink_anchors: List[str] = Field(default_factory=list)

class SiteInternalLinkIntelligence(BaseModel):
    """Site-wide multi-page internal link intelligence."""
    total_pages_evaluated: int = 0
    total_internal_links_discovered: int = 0
    total_unique_internal_edges: int = 0
    pages_with_zero_inlinks: List[str] = Field(default_factory=list)
    pages_with_weak_inlinks: List[str] = Field(default_factory=list)
    dead_end_pages: List[str] = Field(default_factory=list)
    deep_pages: List[str] = Field(default_factory=list)
    broken_internal_links_count: int = 0
    broken_internal_links: List[BrokenInternalLinkItem] = Field(default_factory=list)
    anchor_intelligence: SiteAnchorIntelligence = Field(default_factory=SiteAnchorIntelligence)
    link_concentration: LinkConcentrationTelemetry = Field(default_factory=LinkConcentrationTelemetry)
    structural_findings: List[LinkStructuralFinding] = Field(default_factory=list)
    inlink_sources_by_page: Dict[str, List[str]] = Field(default_factory=dict)
    outlink_targets_by_page: Dict[str, List[str]] = Field(default_factory=dict)
    inlink_counts_by_page: Dict[str, int] = Field(default_factory=dict)
    outlink_counts_by_page: Dict[str, int] = Field(default_factory=dict)
    crawl_depth_by_page: Dict[str, Optional[int]] = Field(default_factory=dict)
    page_internal_link_evidence: Dict[str, InternalLinkEvidence] = Field(default_factory=dict)
    page_link_records: Dict[str, PageLinkAnalysisRecord] = Field(default_factory=dict)


class SitemapFormat(str, Enum):
    URLSET = "URLSET"
    SITEMAPINDEX = "SITEMAPINDEX"
    MALFORMED = "MALFORMED"
    HTML_ERROR_PAGE = "HTML_ERROR_PAGE"
    UNKNOWN = "UNKNOWN"

class SitemapFetchStatus(str, Enum):
    SUCCESS = "SUCCESS"
    HTTP_ERROR = "HTTP_ERROR"
    CONNECTION_FAILED = "CONNECTION_FAILED"
    MALFORMED_CONTENT = "MALFORMED_CONTENT"
    LOOP_DETECTED = "LOOP_DETECTED"
    MAX_DEPTH_EXCEEDED = "MAX_DEPTH_EXCEEDED"
    MAX_SIZE_EXCEEDED = "MAX_SIZE_EXCEEDED"
    BLOCKED_BY_ROBOTS = "BLOCKED_BY_ROBOTS"

class SitemapDocumentRecord(BaseModel):
    url: str
    status: SitemapFetchStatus
    format: SitemapFormat = SitemapFormat.UNKNOWN
    status_code: Optional[int] = None
    fetch_time_sec: float = 0.0
    urls_found_count: int = 0
    child_sitemaps_count: int = 0
    child_sitemaps: List[str] = Field(default_factory=list)
    error_message: Optional[str] = None
    depth: int = 0

class SitemapHreflangAnnotation(BaseModel):
    rel: str = "alternate"
    hreflang: str = ""
    href: str = ""
    raw_tag: str = ""


class SitemapUrlRecord(BaseModel):
    loc: str
    identity_url: str
    source_sitemap: str
    lastmod: Optional[str] = None
    changefreq: Optional[str] = None
    priority: Optional[float] = None
    hreflang_links: List[SitemapHreflangAnnotation] = Field(default_factory=list)

class CrossSignalConflictType(str, Enum):
    SITEMAP_ROBOTS_BLOCKED = "SITEMAP_ROBOTS_BLOCKED"
    SITEMAP_NOINDEX_CONFLICT = "SITEMAP_NOINDEX_CONFLICT"
    SITEMAP_REDIRECT_CONFLICT = "SITEMAP_REDIRECT_CONFLICT"
    SITEMAP_ERROR_CONFLICT = "SITEMAP_ERROR_CONFLICT"
    SITEMAP_CANONICAL_ELSEWHERE = "SITEMAP_CANONICAL_ELSEWHERE"
    CANONICAL_TARGET_REDIRECT = "CANONICAL_TARGET_REDIRECT"
    CANONICAL_TARGET_DEAD = "CANONICAL_TARGET_DEAD"
    SITEMAP_ORPHAN_CANDIDATE = "SITEMAP_ORPHAN_CANDIDATE"
    SITEMAP_URL_UNCRAWLED = "SITEMAP_URL_UNCRAWLED"
    INTERNAL_URL_NOT_IN_SITEMAP = "INTERNAL_URL_NOT_IN_SITEMAP"

class CrossSignalConflictSeverity(str, Enum):
    """RankIntel diagnostic investigation priority (not an industry-standard penalty)."""
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFO = "INFO"

class CrossSignalConflictRecord(BaseModel):
    url: str
    conflict_type: CrossSignalConflictType
    severity: CrossSignalConflictSeverity
    signal_a_source: str
    signal_a_state: str
    signal_b_source: str
    signal_b_state: str
    evidence_nature: EvidenceNature = EvidenceNature.OBSERVED
    summary: str
    recommended_reconciliation: str

class SitemapReconciliationSummary(BaseModel):
    total_sitemaps_discovered: int = 0
    total_sitemaps_parsed: int = 0
    total_sitemap_urls_discovered: int = 0
    total_unique_sitemap_urls: int = 0
    crawled_sitemap_urls_count: int = 0
    uncrawled_sitemap_urls_count: int = 0
    internal_urls_missing_from_sitemap_count: int = 0
    conflicts_count_by_type: Dict[str, int] = Field(default_factory=dict)
    conflicts_count_by_severity: Dict[str, int] = Field(default_factory=dict)
    sitemap_documents: List[SitemapDocumentRecord] = Field(default_factory=list)
    sitemap_urls: Dict[str, SitemapUrlRecord] = Field(default_factory=dict)
    conflicts: List[CrossSignalConflictRecord] = Field(default_factory=list)
    uncrawled_sitemap_urls: List[str] = Field(default_factory=list)
    internal_urls_missing_from_sitemap: List[str] = Field(default_factory=list)

# ==============================================================================
# Phase 9.1 - Search Signal Intelligence Models (Layer A: On-Site Evidenced Signals)
# ==============================================================================

class SearchSignalStatementType(str, Enum):
    FACT = "FACT"
    ANALYSIS = "ANALYSIS"

class SearchSignalConfidence(str, Enum):
    DIRECT = "DIRECT"        # Directly observed in primary structural elements (Title, H1, Meta, Schema, Entity)
    SUPPORTED = "SUPPORTED"  # Observed across multiple structural locations or repeated in main editorial content
    WEAK = "WEAK"            # Isolated peripheral mention (e.g. single occurrence in URL or alt text only)

class SearchSignalLocation(str, Enum):
    TITLE = "TITLE"
    META_DESCRIPTION = "META_DESCRIPTION"
    H1 = "H1"
    H2 = "H2"
    H3 = "H3"
    MAIN_CONTENT = "MAIN_CONTENT"
    URL_PATH = "URL_PATH"
    IMAGE_ALT = "IMAGE_ALT"
    STRUCTURED_DATA = "STRUCTURED_DATA"
    ENTITY = "ENTITY"

class SearchSignalOccurrence(BaseModel):
    location: SearchSignalLocation
    raw_text: str
    count: int = 1
    attribute_or_tag: Optional[str] = None

class SearchSignalItem(BaseModel):
    term: str
    raw_term: str
    signal_type: SearchSignalStatementType = SearchSignalStatementType.FACT
    category: str
    locations: List[SearchSignalLocation] = Field(default_factory=list)
    occurrences: List[SearchSignalOccurrence] = Field(default_factory=list)
    total_occurrences: int = 1
    prominence_locations: List[str] = Field(default_factory=list)
    is_entity: bool = False
    entity_type: Optional[str] = None
    confidence: SearchSignalConfidence = SearchSignalConfidence.SUPPORTED
    provenance: str = "search_signal_engine"

class SearchSignalEvidence(BaseModel):
    """Comprehensive single-page Search Signal Intelligence evidence (Layer A)."""
    url: str = ""
    engine_source: str = "search_signal_engine"
    status: str = "success"
    total_signals_detected: int = 0
    unique_terms_count: int = 0
    signals: List[SearchSignalItem] = Field(default_factory=list)
    title_terms: List[str] = Field(default_factory=list)
    meta_description_terms: List[str] = Field(default_factory=list)
    heading_terms: List[str] = Field(default_factory=list)
    main_content_top_terms: List[Dict[str, Any]] = Field(default_factory=list)
    entity_terms: List[Dict[str, Any]] = Field(default_factory=list)
    url_path_terms: List[str] = Field(default_factory=list)
    image_alt_terms: List[str] = Field(default_factory=list)
    structured_data_terms: List[str] = Field(default_factory=list)
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

class RecurringConceptItem(BaseModel):
    """Site-wide recurring concept observed across crawled pages."""
    concept: str
    normalized_concept: str
    pages_count: int = 0
    page_urls: List[str] = Field(default_factory=list)
    prominent_pages: List[str] = Field(default_factory=list)
    total_occurrences: int = 0
    observed_locations: List[str] = Field(default_factory=list)
    is_entity: bool = False
    entity_type: Optional[str] = None
    signal_nature: SearchSignalStatementType = SearchSignalStatementType.ANALYSIS

class SiteSearchSignalIntelligence(BaseModel):
    """Site-wide search signal intelligence aggregating recurring evidenced concepts."""
    total_pages_evaluated: int = 0
    total_unique_concepts: int = 0
    recurring_concepts_count: int = 0
    recurring_concepts: List[RecurringConceptItem] = Field(default_factory=list)
    site_top_evidenced_terms: List[Dict[str, Any]] = Field(default_factory=list)
    page_signal_evidence: Dict[str, SearchSignalEvidence] = Field(default_factory=dict)
    terminology_nature: str = "OBSERVED_WEBSITE_TERMINOLOGY"
    external_query_data_status: str = "NOT_AVAILABLE_LAYER_A"
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

# ==============================================================================
# Phase 9.2 - Keyword & Topic Intelligence Models (Layer A: On-Site Concept Grouping)
# ==============================================================================

class TopicMembershipType(str, Enum):
    EXACT = "EXACT"
    PHRASE_CONTAINMENT = "PHRASE_CONTAINMENT"
    TOKEN_OVERLAP = "TOKEN_OVERLAP"
    STRUCTURAL_CO_OCCURRENCE = "STRUCTURAL_CO_OCCURRENCE"
    ENTITY_MEMBER = "ENTITY_MEMBER"

class TopicRelationshipType(str, Enum):
    LEXICAL_OVERLAP = "LEXICAL_OVERLAP"
    CO_OCCURRENCE = "CO_OCCURRENCE"
    SHARED_ENTITY = "SHARED_ENTITY"
    SUBTOPIC_OF = "SUBTOPIC_OF"

class TopicTermMembership(BaseModel):
    """Association between an observed term and a derived concept topic."""
    term: str
    normalized_term: str
    membership_type: TopicMembershipType = TopicMembershipType.EXACT
    occurrences_count: int = 1
    structural_locations: List[str] = Field(default_factory=list)
    confidence: str = "SUPPORTED"
    provenance: str = "search_signal_engine"

class TopicRelationship(BaseModel):
    """Deterministic relationship between two derived concept topics."""
    topic_a: str
    topic_b: str
    relationship_type: TopicRelationshipType = TopicRelationshipType.LEXICAL_OVERLAP
    evidence_nature: str = "ANALYSIS"
    co_occurrence_pages_count: int = 0
    supporting_evidence: List[str] = Field(default_factory=list)

class TopicEvidence(BaseModel):
    """Deterministic derived concept topic supported by observable on-site terms and telemetry."""
    topic_name: str
    normalized_name: str
    topic_nature: str = "DERIVED_CONCEPT_GROUP"
    evidence_nature: str = "ANALYSIS"
    supporting_terms: List[TopicTermMembership] = Field(default_factory=list)
    pages_count: int = 1
    page_urls: List[str] = Field(default_factory=list)
    occurrences_count: int = 0
    structural_presence_count: int = 0
    title_or_h1_presence: bool = False
    observed_locations: List[str] = Field(default_factory=list)
    associated_entities: List[str] = Field(default_factory=list)
    provenance: str = "topic_intelligence_engine"

class PageTopicIntelligence(BaseModel):
    """Page-level Topic Intelligence containing derived concepts, memberships, and relationships."""
    url: str = ""
    engine_source: str = "topic_intelligence_engine"
    status: str = "success"  # success, error, skipped, unavailable
    error_message: Optional[str] = None
    total_topics_derived: int = 0
    total_terms_mapped: int = 0
    topics: List[TopicEvidence] = Field(default_factory=list)
    relationships: List[TopicRelationship] = Field(default_factory=list)
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

class SiteTopicIntelligence(BaseModel):
    """Site-wide Topic Intelligence aggregating recurring observed concepts across crawled pages."""
    status: str = "success"  # success, error, partial
    error_message: Optional[str] = None
    total_pages_evaluated: int = 0
    is_partial_crawl: bool = False
    completeness_disclaimer: str = ""
    total_topics_count: int = 0
    recurring_topics_count: int = 0
    topics: List[TopicEvidence] = Field(default_factory=list)
    relationships: List[TopicRelationship] = Field(default_factory=list)
    page_topic_intelligence: Dict[str, PageTopicIntelligence] = Field(default_factory=dict)
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

# ==============================================================================
# Phase 9.3 - Query-Page Mapping Models (Layer A: On-Site Concept to Page Mapping)
# ==============================================================================

class QueryPageEvidence(BaseModel):
    """Deterministic single-page mapping for an observed on-site concept or evidenced topic."""
    concept: str
    normalized_concept: str
    concept_nature: str = "OBSERVED_CONCEPT"  # "OBSERVED_CONCEPT" or "EVIDENCED_TOPIC"
    url: str = ""
    evidence_strength: SearchSignalConfidence = SearchSignalConfidence.SUPPORTED  # DIRECT, SUPPORTED, WEAK
    evidence_locations: List[str] = Field(default_factory=list)  # TITLE, H1, H2, H3, MAIN_CONTENT, URL_PATH, STRUCTURED_DATA, ENTITY
    occurrences_count: int = 1
    has_title_or_h1: bool = False
    is_exact_term_match: bool = False
    is_topic_membership: bool = False
    associated_entities: List[str] = Field(default_factory=list)
    structured_data_types: List[str] = Field(default_factory=list)
    url_path_match: bool = False
    supporting_snippets: List[str] = Field(default_factory=list)  # Bounded to max 5 snippets
    provenance: str = "query_page_mapping_engine"

class PageQueryEvidence(BaseModel):
    """Aggregated deterministic concept-to-page mappings for a single crawled page."""
    url: str = ""
    engine_source: str = "query_page_mapping_engine"
    status: str = "success"  # success, error, skipped
    error_message: Optional[str] = None
    total_concepts_mapped: int = 0
    direct_concepts_count: int = 0
    supported_concepts_count: int = 0
    weak_concepts_count: int = 0
    mapped_concepts: List[QueryPageEvidence] = Field(default_factory=list)
    primary_concepts: List[str] = Field(default_factory=list)
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

class QueryPageRelationship(BaseModel):
    """Deterministic inverse mapping from an observed concept to its supporting crawled pages."""
    concept: str
    normalized_concept: str
    concept_nature: str = "OBSERVED_CONCEPT"
    pages_count: int = 0
    page_urls: List[str] = Field(default_factory=list)
    direct_pages: List[str] = Field(default_factory=list)
    supported_pages: List[str] = Field(default_factory=list)
    weak_pages: List[str] = Field(default_factory=list)
    evidence_locations: List[str] = Field(default_factory=list)
    total_occurrences: int = 0
    title_or_h1_pages: List[str] = Field(default_factory=list)
    associated_entities: List[str] = Field(default_factory=list)
    supporting_pages: List[QueryPageEvidence] = Field(default_factory=list)  # Bounded to top 10 pages
    overlap_status: Optional[str] = None  # "POTENTIAL_MULTI_PAGE_TOPIC_OVERLAP" if >=2 strong pages
    overlap_rationale: Optional[str] = None
    provenance: str = "query_page_mapping_engine"

class SiteQueryPageIntelligence(BaseModel):
    """Site-wide query-page intelligence aggregating concept-to-page and page-to-concept mappings."""
    status: str = "success"  # success, error, partial
    error_message: Optional[str] = None
    total_pages_evaluated: int = 0
    is_partial_crawl: bool = False
    completeness_disclaimer: str = ""
    total_concepts_mapped: int = 0
    multi_page_overlap_count: int = 0
    concept_relationships: List[QueryPageRelationship] = Field(default_factory=list)
    page_query_evidence: Dict[str, PageQueryEvidence] = Field(default_factory=dict)
    overlaps: List[QueryPageRelationship] = Field(default_factory=list)
    terminology_nature: str = "OBSERVED_WEBSITE_EVIDENCE"
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

# ==============================================================================
# Phase 9.4 - Search Intent & Topic Coverage Models (Layer A: On-Site Intent Signals)
# ==============================================================================

class SearchIntentCategory(str, Enum):
    INFORMATIONAL = "informational"
    INFORMATIONAL_REFERENCE = "informational_reference"  # Directory / DB lookup
    COMMERCIAL = "commercial"
    TRANSACTIONAL = "transactional"  # Keep for backwards compatibility
    TRANSACTIONAL_ECOMMERCE = "transactional_ecommerce"    # Add to cart / Buy
    TRANSACTIONAL_LEAD_GEN = "transactional_lead_gen"      # B2B Quote / Contact
    NAVIGATIONAL = "navigational"
    LOCAL = "local"
    LOCAL_SERVICE = "local_service"
    MIXED = "mixed"
    UNSPECIFIED = "unspecified"

class IntentEvidenceItem(BaseModel):
    """Observable structural or textual evidence item supporting an intent hypothesis."""
    intent_category: SearchIntentCategory
    signal_type: str  # e.g. "EXPLANATORY_HEADING", "FAQ_STRUCTURE", "PRICING_TABLE", "CALL_TO_ACTION", "TRANSACTION_FORM", "POSTAL_ADDRESS", "LOCAL_PHONE"
    evidence_term: str
    evidence_location: str  # e.g. "TITLE", "H1", "H2", "H3", "CTA_ELEMENT", "SCHEMA", "URL_PATH", "BODY_CONTENT", "FOOTER"
    supporting_snippet: str
    confidence: SearchSignalConfidence = SearchSignalConfidence.SUPPORTED
    provenance: str = "search_intent_engine"

class PageIntentEvidence(BaseModel):
    """Inferred search intent signals supported by observable on-site single-page content."""
    url: str = ""
    engine_source: str = "search_intent_engine"
    status: str = "success"  # success, error, skipped
    error_message: Optional[str] = None
    primary_observed_intent_signal: SearchIntentCategory = SearchIntentCategory.UNSPECIFIED
    secondary_observed_intent_signals: List[SearchIntentCategory] = Field(default_factory=list)
    intent_counts: Dict[str, int] = Field(default_factory=dict)
    evidence_items: List[IntentEvidenceItem] = Field(default_factory=list)
    associated_topics: List[str] = Field(default_factory=list)
    corroboration_notes: List[str] = Field(default_factory=list)
    terminology_nature: str = "INFERRED_FROM_ON_SITE_EVIDENCE"
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

class TopicCoverageEvidence(BaseModel):
    """Deterministic topic coverage aggregated across crawled pages with intent alignment."""
    topic_name: str
    normalized_name: str
    coverage_nature: str = "OBSERVED_TOPIC_COVERAGE"
    pages_count: int = 0
    page_urls: List[str] = Field(default_factory=list)
    primary_pages: List[str] = Field(default_factory=list)
    intent_breakdown: Dict[str, int] = Field(default_factory=dict)
    observed_dominant_intent: SearchIntentCategory = SearchIntentCategory.UNSPECIFIED
    associated_entities: List[str] = Field(default_factory=list)
    supporting_evidence: List[str] = Field(default_factory=list)
    provenance: str = "site_topic_coverage_analyzer"

class SiteTopicCoverageIntelligence(BaseModel):
    """Site-wide topic coverage intelligence across crawled pages."""
    status: str = "success"  # success, error, partial
    error_message: Optional[str] = None
    total_pages_evaluated: int = 0
    is_partial_crawl: bool = False
    completeness_disclaimer: str = ""
    total_topics_covered: int = 0
    covered_topics: List[TopicCoverageEvidence] = Field(default_factory=list)
    intent_distribution: Dict[str, int] = Field(default_factory=dict)
    page_intent_evidence: Dict[str, PageIntentEvidence] = Field(default_factory=dict)
    multi_intent_topics: List[str] = Field(default_factory=list)
    terminology_nature: str = "OBSERVED_WEBSITE_EVIDENCE"
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

# ==============================================================================
# Phase 9.5 - Cannibalization & Search Gaps Models (Layer A: On-Site Overlap & Gap Intelligence)
# ==============================================================================

class CannibalizationSignalType(str, Enum):
    POTENTIAL_CANNIBALIZATION_SIGNAL = "POTENTIAL_CANNIBALIZATION_SIGNAL"
    OBSERVED_TOPIC_OVERLAP = "OBSERVED_TOPIC_OVERLAP"
    OBSERVED_INTENT_OVERLAP = "OBSERVED_INTENT_OVERLAP"

class TopicGapType(str, Enum):
    OBSERVED_TOPIC_GAP = "OBSERVED_TOPIC_GAP"
    CONTENT_DEPTH_ASYMMETRY = "CONTENT_DEPTH_ASYMMETRY"
    STRUCTURAL_HEADING_GAP = "STRUCTURAL_HEADING_GAP"

class PotentialCannibalizationItem(BaseModel):
    """Observable on-site multi-page competition signal supported by multiple independent evidence dimensions."""
    topic: str
    normalized_topic: str
    competing_urls: List[str] = Field(default_factory=list)  # >= 2 pages
    signal_type: CannibalizationSignalType = CannibalizationSignalType.POTENTIAL_CANNIBALIZATION_SIGNAL
    evidence_strength: SearchSignalConfidence = SearchSignalConfidence.SUPPORTED
    shared_intent: SearchIntentCategory = SearchIntentCategory.UNSPECIFIED
    title_overlap_ratio: float = 0.0
    h1_overlap_ratio: float = 0.0
    shared_concepts: List[str] = Field(default_factory=list)  # Bounded to max 8
    title_h1_snippets: Dict[str, str] = Field(default_factory=dict)  # url -> title/H1 summary
    rationale: str = ""
    recommendation: str = ""  # Explicitly includes REQUIRES_EXTERNAL_SEARCH_VALIDATION
    provenance: str = "cannibalization_analyzer"

class ObservableTopicGapItem(BaseModel):
    """Deterministic on-site coverage or structural asymmetry between related pages or topics."""
    topic: str
    normalized_topic: str
    source_url: str = ""
    related_url: str = ""
    gap_type: TopicGapType = TopicGapType.OBSERVED_TOPIC_GAP
    covered_concepts: List[str] = Field(default_factory=list)  # Bounded to max 6
    missing_concepts: List[str] = Field(default_factory=list)  # Bounded to max 6
    gap_nature: str = "OBSERVED_TOPIC_GAP"
    rationale: str = ""
    recommendation: str = ""  # Explicitly includes REQUIRES_EXTERNAL_SEARCH_VALIDATION
    provenance: str = "search_gap_analyzer"

class PageCannibalizationEvidence(BaseModel):
    """Observable cannibalization signals and topic gaps relevant to a single page."""
    url: str = ""
    engine_source: str = "cannibalization_analyzer"
    status: str = "success"  # success, error, skipped
    error_message: Optional[str] = None
    potential_signals: List[PotentialCannibalizationItem] = Field(default_factory=list)
    observable_gaps: List[ObservableTopicGapItem] = Field(default_factory=list)
    terminology_nature: str = "OBSERVED_WEBSITE_EVIDENCE"
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)
    recommendations: List[str] = Field(default_factory=list)

class SiteCannibalizationIntelligence(BaseModel):
    """Site-wide cannibalization and search gap intelligence across crawled pages."""
    status: str = "success"  # success, error, partial
    error_message: Optional[str] = None
    total_pages_evaluated: int = 0
    is_partial_crawl: bool = False
    completeness_disclaimer: str = ""
    potential_cannibalization_signals: List[PotentialCannibalizationItem] = Field(default_factory=list)
    observable_topic_gaps: List[ObservableTopicGapItem] = Field(default_factory=list)
    competing_topics_count: int = 0
    total_gaps_identified: int = 0
    terminology_nature: str = "OBSERVED_WEBSITE_EVIDENCE"
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)
    recommendations: List[str] = Field(default_factory=list)

    @property
    def potential_signals(self) -> List[PotentialCannibalizationItem]:
        return self.potential_cannibalization_signals

# ==============================================================================
# Phase 10.1 — AI Access & Retrieval Readiness Models
# ==============================================================================

class RetrievalReadinessStatus(str, Enum):
    ALLOWED = "ALLOWED"
    DISALLOWED = "DISALLOWED"
    BLOCKED = "BLOCKED"
    UNKNOWN = "UNKNOWN"
    UNAVAILABLE = "UNAVAILABLE"
    NOT_APPLICABLE = "NOT_APPLICABLE"

class BotPurpose(str, Enum):
    SEARCH_INDEX = "search_index"
    AI_TRAINING = "ai_training"
    USER_FETCH = "user_fetch"
    RESEARCH_PREVIEW = "research_preview"

class SnippetControlStatus(str, Enum):
    ALLOWED = "ALLOWED"
    NOSNIPPET = "NOSNIPPET"
    MAX_SNIPPET = "MAX_SNIPPET"
    NOT_APPLICABLE = "NOT_APPLICABLE"

class SnippetControlEvidence(BaseModel):
    status: SnippetControlStatus = SnippetControlStatus.ALLOWED
    has_nosnippet: bool = False
    nosnippet_sources: List[str] = Field(default_factory=list)
    max_snippet: Optional[int] = None
    max_snippet_source: Optional[str] = None
    max_image_preview: Optional[str] = None
    max_video_preview: Optional[int] = None
    has_data_nosnippet: bool = False
    data_nosnippet_count: int = 0
    data_nosnippet_sample_selectors: List[str] = Field(default_factory=list)

class IndexabilityInteractionEvidence(BaseModel):
    indexability_status: IndexabilityStatus = IndexabilityStatus.INDEXABLE
    has_noindex: bool = False
    noindex_sources: List[str] = Field(default_factory=list)
    has_nofollow: bool = False
    canonical_url: Optional[str] = None
    canonical_signal: str = "MISSING"
    canonical_conflict: bool = False
    interaction_summary: str = ""

class ContentAvailabilityEvidence(BaseModel):
    raw_html_available: bool = False
    rendered_html_available: bool = False
    raw_word_count: int = 0
    rendered_word_count: int = 0
    word_count_delta: int = 0
    significant_content_difference: bool = False
    js_rendering_impact: str = ""

class WafChallengeEvidence(BaseModel):
    is_blocked: bool = False
    status_code: int = 0
    status: RetrievalReadinessStatus = RetrievalReadinessStatus.ALLOWED
    barrier_type: Optional[str] = None
    waf_or_challenge_detected: bool = False
    waf_provider: Optional[str] = None
    challenge_detected: bool = False
    challenge_indicators: List[str] = Field(default_factory=list)

class BotRetrievalAccessRecord(BaseModel):
    bot_name: str
    company: str
    purpose: BotPurpose
    category_label: str
    robots_access: RetrievalReadinessStatus = RetrievalReadinessStatus.UNKNOWN
    indexability: IndexabilityStatus = IndexabilityStatus.UNKNOWN
    snippet_control: SnippetControlStatus = SnippetControlStatus.NOT_APPLICABLE
    waf_network_status: RetrievalReadinessStatus = RetrievalReadinessStatus.ALLOWED
    effective_status: RetrievalReadinessStatus = RetrievalReadinessStatus.UNKNOWN
    rule_source: str = "unknown"
    matched_directive: Optional[str] = None
    line_number: Optional[int] = None
    raw_pattern: Optional[str] = None
    notes: List[str] = Field(default_factory=list)

class RetrievalReadinessEvidence(BaseModel):
    url: str = ""
    engine_source: str = "retrieval_readiness_engine"
    http_status: int = 0
    content_availability: ContentAvailabilityEvidence = Field(default_factory=ContentAvailabilityEvidence)
    waf_challenge: WafChallengeEvidence = Field(default_factory=WafChallengeEvidence)
    snippet_controls: SnippetControlEvidence = Field(default_factory=SnippetControlEvidence)
    indexability_interaction: IndexabilityInteractionEvidence = Field(default_factory=IndexabilityInteractionEvidence)
    bot_access_records: Dict[str, BotRetrievalAccessRecord] = Field(default_factory=dict)
    total_bots_evaluated: int = 0
    search_index_allowed_count: int = 0
    ai_training_allowed_count: int = 0
    user_fetch_allowed_count: int = 0
    blocked_by_waf_count: int = 0
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

class SiteRetrievalReadinessIntelligence(BaseModel):
    status: str = "success"
    total_pages_evaluated: int = 0
    is_partial_crawl: bool = False
    completeness_disclaimer: str = ""
    pages_with_waf_challenge: List[str] = Field(default_factory=list)
    pages_requiring_js: List[str] = Field(default_factory=list)
    pages_with_nosnippet: List[str] = Field(default_factory=list)
    pages_with_data_nosnippet: List[str] = Field(default_factory=list)
    pages_with_noindex: List[str] = Field(default_factory=list)
    pages_with_canonical_conflicts: List[str] = Field(default_factory=list)
    bot_disallowed_counts: Dict[str, int] = Field(default_factory=dict)
    page_readiness_evidence: Dict[str, RetrievalReadinessEvidence] = Field(default_factory=dict)
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

class AnswerableUnitType(str, Enum):
    DEFINITION = "DEFINITION"
    DIRECT_ANSWER = "DIRECT_ANSWER"
    SERVICE_DESCRIPTION = "SERVICE_DESCRIPTION"
    PROCEDURE_STEPS = "PROCEDURE_STEPS"
    SPECIFICATION = "SPECIFICATION"
    REQUIREMENTS_ELIGIBILITY = "REQUIREMENTS_ELIGIBILITY"
    FAQ = "FAQ"
    LIST = "LIST"
    TABLE = "TABLE"
    COMPARISON = "COMPARISON"
    LOCATION_CONTACT = "LOCATION_CONTACT"
    DATE_POLICY = "DATE_POLICY"
    FACTUAL_STATEMENT = "FACTUAL_STATEMENT"
    EXAMPLE = "EXAMPLE"

class ClarityStatus(str, Enum):
    OBSERVED = "OBSERVED"
    PRESENT = "PRESENT"
    ABSENT = "ABSENT"
    PARTIAL = "PARTIAL"
    UNKNOWN = "UNKNOWN"
    UNAVAILABLE = "UNAVAILABLE"

class TopicExplanationStatus(str, Enum):
    EXPLAINED = "EXPLAINED"
    MENTIONED_ONLY = "MENTIONED_ONLY"
    UNSUPPORTED_HEADING = "UNSUPPORTED_HEADING"
    ABSENT = "ABSENT"

class AnswerableInformationUnit(BaseModel):
    unit_id: str
    unit_type: AnswerableUnitType
    secondary_types: List[AnswerableUnitType] = Field(default_factory=list)
    topic: Optional[str] = None
    section_heading: Optional[str] = None
    heading_level: Optional[str] = None
    snippet: str
    content_location: str
    structural_type: str
    supporting_context: Optional[str] = None
    is_explicit: bool = True
    source: str = "raw_html"
    extraction_method: str = "dom_structure"
    bounded_evidence: str = ""
    confidence: str = "high"

class InformationClarityAssessment(BaseModel):
    heading_content_relationship: ClarityStatus = ClarityStatus.UNAVAILABLE
    heading_content_notes: List[str] = Field(default_factory=list)
    question_answer_patterns: ClarityStatus = ClarityStatus.UNAVAILABLE
    question_answer_notes: List[str] = Field(default_factory=list)
    definition_patterns: ClarityStatus = ClarityStatus.UNAVAILABLE
    definition_notes: List[str] = Field(default_factory=list)
    step_list_structure: ClarityStatus = ClarityStatus.UNAVAILABLE
    step_list_notes: List[str] = Field(default_factory=list)
    table_availability: ClarityStatus = ClarityStatus.UNAVAILABLE
    table_notes: List[str] = Field(default_factory=list)
    unsupported_concepts: List[str] = Field(default_factory=list)
    buried_facts: List[str] = Field(default_factory=list)
    obscured_or_fragmented_items: List[str] = Field(default_factory=list)

class TopicAnswerabilityLink(BaseModel):
    topic_name: str
    status: TopicExplanationStatus = TopicExplanationStatus.MENTIONED_ONLY
    section_heading: Optional[str] = None
    associated_unit_ids: List[str] = Field(default_factory=list)
    unit_types: List[AnswerableUnitType] = Field(default_factory=list)
    explanation_snippet: Optional[str] = None
    is_explicit: bool = False
    evidence_notes: List[str] = Field(default_factory=list)

class AnswerabilityEvidence(BaseModel):
    url: str = ""
    engine_source: str = "answerability_engine"
    total_units_detected: int = 0
    units_by_type: Dict[str, int] = Field(default_factory=dict)
    units: List[AnswerableInformationUnit] = Field(default_factory=list)
    clarity_assessment: InformationClarityAssessment = Field(default_factory=InformationClarityAssessment)
    topic_links: List[TopicAnswerabilityLink] = Field(default_factory=list)
    explained_topics_count: int = 0
    mentioned_only_topics_count: int = 0
    unsupported_heading_topics_count: int = 0
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

class SiteAnswerabilityIntelligence(BaseModel):
    status: str = "success"
    total_pages_evaluated: int = 0
    is_partial_crawl: bool = False
    completeness_disclaimer: str = ""
    total_site_units_detected: int = 0
    site_units_by_type: Dict[str, int] = Field(default_factory=dict)
    pages_with_faq: List[str] = Field(default_factory=list)
    pages_with_definitions: List[str] = Field(default_factory=list)
    pages_with_steps: List[str] = Field(default_factory=list)
    pages_with_tables: List[str] = Field(default_factory=list)
    pages_with_unsupported_concepts: List[str] = Field(default_factory=list)
    page_answerability_evidence: Dict[str, AnswerabilityEvidence] = Field(default_factory=dict)
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

# ==============================================================================
# Phase 10.3 — Entity + Claim + Grounding Intelligence Models
# ==============================================================================

class ClaimSupportStatus(str, Enum):
    SUPPORTED_ON_SITE = "SUPPORTED_ON_SITE"
    PARTIALLY_SUPPORTED = "PARTIALLY_SUPPORTED"
    UNCORROBORATED_ON_SITE = "UNCORROBORATED_ON_SITE"
    CONTRADICTED_ON_SITE = "CONTRADICTED_ON_SITE"
    UNKNOWN = "UNKNOWN"
    UNAVAILABLE = "UNAVAILABLE"

class EntityConsistencyStatus(str, Enum):
    CONSISTENT = "CONSISTENT"
    PARTIALLY_CONSISTENT = "PARTIALLY_CONSISTENT"
    INCONSISTENT = "INCONSISTENT"
    UNKNOWN = "UNKNOWN"
    UNAVAILABLE = "UNAVAILABLE"

class StructuredVisibleAgreementStatus(str, Enum):
    AGREEMENT = "AGREEMENT"
    PARTIAL_AGREEMENT = "PARTIAL_AGREEMENT"
    DISAGREEMENT = "DISAGREEMENT"
    MISSING_STRUCTURED = "MISSING_STRUCTURED"
    MISSING_VISIBLE = "MISSING_VISIBLE"
    UNAVAILABLE = "UNAVAILABLE"

class StructuredVisibleAgreement(BaseModel):
    field_name: str
    context_label: str = "primary"
    url: str = ""
    structured_value: Optional[str] = None
    visible_value: Optional[str] = None
    status: StructuredVisibleAgreementStatus = StructuredVisibleAgreementStatus.UNAVAILABLE
    bounded_snippet: str = ""
    source_location: str = ""
    source_type: str = "jsonld_and_dom"
    extraction_method: str = "structured_visible_alignment"
    provenance: str = "claim_grounding_engine"
    evidence_snippet: Optional[str] = None
    notes: List[str] = Field(default_factory=list)

class ClaimEvidence(BaseModel):
    claim_id: str
    url: str = ""
    claim_text: str
    claim_type: str = "factual_statement"
    source_location: str = ""
    source_type: str = "visible_body"
    extraction_method: str = "m10_2_unit_reuse"
    bounded_snippet: str = ""
    related_entity: Optional[str] = None
    related_topic: Optional[str] = None
    related_unit_id: Optional[str] = None
    support_status: ClaimSupportStatus = ClaimSupportStatus.UNKNOWN
    supporting_snippets: List[str] = Field(default_factory=list)
    supporting_locations: List[str] = Field(default_factory=list)
    supporting_urls: List[str] = Field(default_factory=list)
    contradicting_snippets: List[str] = Field(default_factory=list)
    contradicting_urls: List[str] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)
    provenance: str = "claim_grounding_engine"

class EntityGroundingEvidence(BaseModel):
    entity_name: str
    entity_type: str = "ORGANIZATION"
    url: str = ""
    bounded_snippet: str = ""
    source_location: str = ""
    source_type: str = "multi_surface"
    extraction_method: str = "phase8_entity_reuse"
    consistency_status: EntityConsistencyStatus = EntityConsistencyStatus.UNKNOWN
    observed_in_visible_body: bool = False
    observed_in_headings: bool = False
    observed_in_title_meta: bool = False
    observed_in_json_ld: bool = False
    observed_in_contact_info: bool = False
    observed_in_answerable_units: bool = False
    visible_mentions: List[str] = Field(default_factory=list)
    heading_mentions: List[str] = Field(default_factory=list)
    meta_mentions: List[str] = Field(default_factory=list)
    schema_types: List[str] = Field(default_factory=list)
    associated_units: List[str] = Field(default_factory=list)
    discrepancies: List[str] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)
    provenance: str = "claim_grounding_engine"

class ClaimGroundingEvidence(BaseModel):
    url: str = ""
    engine_source: str = "claim_grounding_engine"
    total_claims_detected: int = 0
    supported_claims_count: int = 0
    partially_supported_count: int = 0
    uncorroborated_count: int = 0
    contradicted_count: int = 0
    claims: List[ClaimEvidence] = Field(default_factory=list)
    entity_grounding: List[EntityGroundingEvidence] = Field(default_factory=list)
    structured_agreements: List[StructuredVisibleAgreement] = Field(default_factory=list)
    agreement_count: int = 0
    disagreement_count: int = 0
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

class SiteClaimGroundingIntelligence(BaseModel):
    status: str = "success"
    total_pages_evaluated: int = 0
    is_partial_crawl: bool = False
    completeness_disclaimer: str = ""
    total_site_claims_detected: int = 0
    supported_claims_count: int = 0
    partially_supported_count: int = 0
    uncorroborated_count: int = 0
    contradicted_count: int = 0
    entity_consistency_summary: Dict[str, str] = Field(default_factory=dict)
    disagreement_items: List[StructuredVisibleAgreement] = Field(default_factory=list)
    page_grounding_evidence: Dict[str, ClaimGroundingEvidence] = Field(default_factory=dict)
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

# ==============================================================================
# Phase 10.4 — Multimodal + Agent Readiness Intelligence Models
# ==============================================================================

class MultimodalRepresentationStatus(str, Enum):
    TEXT_REPRESENTED = "TEXT_REPRESENTED"
    ALT_REPRESENTED = "ALT_REPRESENTED"
    CAPTION_REPRESENTED = "CAPTION_REPRESENTED"
    STRUCTURED_CONTEXT_AVAILABLE = "STRUCTURED_CONTEXT_AVAILABLE"
    VISUAL_ONLY_OBSERVED = "VISUAL_ONLY_OBSERVED"
    UNLABELED_UNKNOWN = "UNLABELED_UNKNOWN"
    UNAVAILABLE = "UNAVAILABLE"

class AgentInteractionSignal(str, Enum):
    FORM_CONTROL = "FORM_CONTROL"
    SEARCH_FORM = "SEARCH_FORM"
    CONTACT_INQUIRY_FORM = "CONTACT_INQUIRY_FORM"
    LOGIN_ACCOUNT_SURFACE = "LOGIN_ACCOUNT_SURFACE"
    ACTION_BUTTON = "ACTION_BUTTON"
    DESCRIPTIVE_NAVIGATION = "DESCRIPTIVE_NAVIGATION"
    STRUCTURED_ACTION_URL = "STRUCTURED_ACTION_URL"
    SEMANTIC_CONTROL = "SEMANTIC_CONTROL"
    ARIA_INTERACTION_SURFACE = "ARIA_INTERACTION_SURFACE"
    SCHEMA_POTENTIAL_ACTION = "SCHEMA_POTENTIAL_ACTION"
    WEBMCP_DECLARATION = "WEBMCP_DECLARATION"

class AgentInteractionStatus(str, Enum):
    LABELED = "LABELED"
    PARTIALLY_LABELED = "PARTIALLY_LABELED"
    UNLABELED = "UNLABELED"
    AMBIGUOUS = "AMBIGUOUS"
    EXPLICIT = "EXPLICIT"
    OBSERVED = "OBSERVED"
    UNKNOWN = "UNKNOWN"
    UNAVAILABLE = "UNAVAILABLE"

class MultimodalAssetItem(BaseModel):
    asset_id: str
    asset_type: str = "image"  # image, figure, picture, svg, canvas
    src_or_id: str = ""
    representation_status: MultimodalRepresentationStatus = MultimodalRepresentationStatus.UNLABELED_UNKNOWN
    is_informational: Optional[bool] = None
    alt_text: Optional[str] = None
    caption_text: Optional[str] = None
    is_responsive_or_picture: bool = False
    is_linked_action: bool = False
    link_href: Optional[str] = None
    link_has_text: bool = False
    associated_heading: Optional[str] = None
    related_unit_id: Optional[str] = None
    visual_only_reason: Optional[str] = None
    bounded_snippet: str = ""
    source_location: str = ""
    source_type: str = "raw_html"
    extraction_method: str = "dom_multimodal_inspection"
    provenance: str = "multimodal_agent_engine"

class MultimodalInformationEvidence(BaseModel):
    url: str = ""
    engine_source: str = "multimodal_agent_engine"
    total_visual_assets: int = 0
    informational_assets_count: int = 0
    decorative_assets_count: int = 0
    text_represented_count: int = 0
    alt_represented_count: int = 0
    caption_represented_count: int = 0
    structured_context_count: int = 0
    visual_only_observed_count: int = 0
    responsive_picture_count: int = 0
    svg_assets_count: int = 0
    canvas_assets_count: int = 0
    image_link_actions_count: int = 0
    assets: List[MultimodalAssetItem] = Field(default_factory=list)
    limitations_recorded: List[str] = Field(default_factory=list)
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

class AgentInteractionSurfaceItem(BaseModel):
    surface_id: str
    signal_type: AgentInteractionSignal = AgentInteractionSignal.FORM_CONTROL
    surface_name: str = ""
    form_action: Optional[str] = None
    form_method: Optional[str] = None
    input_types: List[str] = Field(default_factory=list)
    control_count: int = 0
    labeled_control_count: int = 0
    status: AgentInteractionStatus = AgentInteractionStatus.UNKNOWN
    accessible_name: Optional[str] = None
    aria_role: Optional[str] = None
    aria_label: Optional[str] = None
    is_machine_readable: bool = False
    structured_action_target: Optional[str] = None
    bounded_snippet: str = ""
    source_location: str = ""
    source_type: str = "raw_html"
    extraction_method: str = "agent_surface_inspection"
    provenance: str = "multimodal_agent_engine"

class AgentReadinessEvidence(BaseModel):
    url: str = ""
    engine_source: str = "multimodal_agent_engine"
    total_forms_detected: int = 0
    labeled_forms_count: int = 0
    search_forms_count: int = 0
    contact_inquiry_forms_count: int = 0
    login_account_forms_count: int = 0
    action_buttons_detected: int = 0
    meaningful_accessible_buttons_count: int = 0
    descriptive_navigation_links_count: int = 0
    ambiguous_navigation_links_count: int = 0
    aria_interaction_surfaces_count: int = 0
    schema_actions_detected: int = 0
    webmcp_declarations_detected: int = 0
    surfaces: List[AgentInteractionSurfaceItem] = Field(default_factory=list)
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

class InformationAccessPathEvidence(BaseModel):
    path_id: str
    url: str = ""
    path_type: str = ""
    related_concept: str = ""
    textual_representation_present: bool = False
    multimodal_representation_present: bool = False
    agent_action_surface_present: bool = False
    representation_status: MultimodalRepresentationStatus = MultimodalRepresentationStatus.UNLABELED_UNKNOWN
    interaction_status: AgentInteractionStatus = AgentInteractionStatus.UNKNOWN
    linked_unit_id: Optional[str] = None
    linked_claim_id: Optional[str] = None
    linked_entity_name: Optional[str] = None
    description: str = ""
    evidence_gap_identified: bool = False
    gap_description: Optional[str] = None
    bounded_snippet: str = ""
    source_location: str = ""
    source_type: str = "triangulation"
    extraction_method: str = "access_path_analysis"
    provenance: str = "multimodal_agent_engine"

class MultimodalAgentIntelligence(BaseModel):
    url: str = ""
    engine_source: str = "multimodal_agent_engine"
    multimodal: MultimodalInformationEvidence = Field(default_factory=MultimodalInformationEvidence)
    agent_readiness: AgentReadinessEvidence = Field(default_factory=AgentReadinessEvidence)
    access_paths: List[InformationAccessPathEvidence] = Field(default_factory=list)
    visual_only_gaps_count: int = 0
    action_surface_gaps_count: int = 0
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

class SiteMultimodalAgentIntelligence(BaseModel):
    status: str = "success"
    total_pages_evaluated: int = 0
    is_partial_crawl: bool = False
    completeness_disclaimer: str = ""
    total_site_visual_assets: int = 0
    total_informational_images: int = 0
    total_meaningful_alt_images: int = 0
    total_visual_only_gaps: int = 0
    total_site_forms: int = 0
    total_labeled_controls: int = 0
    total_action_buttons: int = 0
    total_schema_actions: int = 0
    total_webmcp_declarations: int = 0
    total_access_paths_observed: int = 0
    total_path_gaps_identified: int = 0
    page_multimodal_agent_intelligence: Dict[str, MultimodalAgentIntelligence] = Field(default_factory=dict)
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

# ==============================================================================
# Phase 10.5 — Controlled External AI Visibility Intelligence Models
# ==============================================================================

class ExternalVisibilityProvider(str, Enum):
    GEMINI = "gemini"
    PERPLEXITY = "perplexity"
    TAVILY = "tavily"
    OPENAI = "openai"
    MOCK = "mock"
    CUSTOM = "custom"

class ExternalVisibilityProviderType(str, Enum):
    AI_GROUNDED_ANSWER = "AI_GROUNDED_ANSWER"      # e.g. Gemini with Google Search Grounding, Perplexity
    SEARCH_RETRIEVAL_API = "SEARCH_RETRIEVAL_API"  # e.g. Tavily, raw web search APIs
    MOCK_PROVIDER = "MOCK_PROVIDER"

class ExternalVisibilityStatus(str, Enum):
    SUCCESS = "SUCCESS"
    UNAVAILABLE = "UNAVAILABLE"
    TIMEOUT = "TIMEOUT"
    RATE_LIMITED = "RATE_LIMITED"
    ERROR = "ERROR"
    DISABLED = "DISABLED"

class CitationRelationship(str, Enum):
    TARGET_DOMAIN_CITED = "TARGET_DOMAIN_CITED"
    TARGET_PAGE_CITED = "TARGET_PAGE_CITED"
    RELATED_PAGE_CITED = "RELATED_PAGE_CITED"
    NO_TARGET_CITATION = "NO_TARGET_CITATION"
    CITATION_UNAVAILABLE = "CITATION_UNAVAILABLE"
    PROVIDER_DID_NOT_RETURN_CITATIONS = "PROVIDER_DID_NOT_RETURN_CITATIONS"

class CitationContentMatchStatus(str, Enum):
    MATCHES_PAGE_EVIDENCE = "MATCHES_PAGE_EVIDENCE"
    PARTIALLY_MATCHES = "PARTIALLY_MATCHES"
    MISMATCH = "MISMATCH"                          # strictly: crawled evidence materially conflicts with cited claim
    UNABLE_TO_DETERMINE = "UNABLE_TO_DETERMINE"

class QueryInformationNeedCategory(str, Enum):
    ENTITY_IDENTIFICATION = "entity_identification"
    SERVICE_DISCOVERY = "service_discovery"
    SERVICE_EXPLANATION = "service_explanation"
    CERTIFICATION_STANDARD = "certification_standard"
    LOCATION_CONTACT = "location_contact"
    PROCEDURE_HOWTO = "procedure_howto"
    REQUIREMENT_ELIGIBILITY = "requirement_eligibility"
    COMPARISON_DECISION = "comparison_decision"
    TOPIC_SPECIFIC_PHASE9 = "topic_specific_phase9"
    CLAIM_SPECIFIC_M10_3 = "claim_specific_m10_3"

class ControlledVisibilityQuery(BaseModel):
    query_id: str
    query_text: str
    category: QueryInformationNeedCategory
    target_domain: str
    target_url: str
    derived_from_entity: Optional[str] = None
    derived_from_topic: Optional[str] = None
    derived_from_unit_id: Optional[str] = None
    derived_from_claim_id: Optional[str] = None
    expected_facts: List[str] = Field(default_factory=list)
    trial_index: int = 1

class ExternalCitationObservation(BaseModel):
    citation_url: str
    title: Optional[str] = None
    snippet: Optional[str] = None
    position: int = 0
    relationship: CitationRelationship = CitationRelationship.CITATION_UNAVAILABLE
    is_target_domain: bool = False
    is_target_page: bool = False
    content_match_status: CitationContentMatchStatus = CitationContentMatchStatus.UNABLE_TO_DETERMINE
    match_notes: List[str] = Field(default_factory=list)
    raw_citation_data: Dict[str, Any] = Field(default_factory=dict)

class ExternalMentionObservation(BaseModel):
    target_mentioned: bool = False
    mention_strings_found: List[str] = Field(default_factory=list)
    mention_contexts: List[str] = Field(default_factory=list)
    mention_positions: List[int] = Field(default_factory=list)
    entity_names_checked: List[str] = Field(default_factory=list)
    domain_names_checked: List[str] = Field(default_factory=list)

class ExternalAnswerEvidence(BaseModel):
    answer_text: str = ""
    answer_char_count: int = 0
    answer_word_count: int = 0
    appears_to_answer_topic: bool = False
    corresponding_claims_found: List[str] = Field(default_factory=list)
    corresponding_units_found: List[str] = Field(default_factory=list)
    bounded_excerpt: str = ""

class ExternalAIObservation(BaseModel):
    observation_id: str
    provider: ExternalVisibilityProvider
    provider_type: ExternalVisibilityProviderType = ExternalVisibilityProviderType.AI_GROUNDED_ANSWER
    model_version: Optional[str] = None
    query: ControlledVisibilityQuery
    target_domain: str
    target_url: str
    timestamp: str  # ISO 8601
    request_config: Dict[str, Any] = Field(default_factory=dict)
    status: ExternalVisibilityStatus = ExternalVisibilityStatus.UNAVAILABLE
    latency_ms: Optional[float] = None
    answer_evidence: Optional[ExternalAnswerEvidence] = None
    citations: List[ExternalCitationObservation] = Field(default_factory=list)
    target_domain_cited: bool = False
    target_page_cited: bool = False
    target_domain_citations_count: int = 0
    cited_target_urls: List[str] = Field(default_factory=list)
    mention_observation: Optional[ExternalMentionObservation] = None
    provider_specific_evidence: Dict[str, Any] = Field(default_factory=dict)
    provenance: str = "external_visibility_engine"
    failure_reason: Optional[str] = None
    trial_index: int = 1

class ExternalVisibilityEvidence(BaseModel):
    url: str = ""
    domain: str = ""
    engine_source: str = "external_visibility_engine"
    status: ExternalVisibilityStatus = ExternalVisibilityStatus.UNAVAILABLE
    providers_evaluated: List[str] = Field(default_factory=list)
    queries_executed_count: int = 0
    successful_observations_count: int = 0
    unavailable_observations_count: int = 0
    failed_observations_count: int = 0
    target_domain_mention_count: int = 0
    target_domain_cited_count: int = 0
    target_page_cited_count: int = 0
    total_external_citations_returned: int = 0
    observations: List[ExternalAIObservation] = Field(default_factory=list)
    queries: List[ControlledVisibilityQuery] = Field(default_factory=list)
    evidence_linkages: List[Dict[str, Any]] = Field(default_factory=list)
    limitations_and_disclaimers: List[str] = Field(default_factory=list)
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)

class SiteExternalVisibilityIntelligence(BaseModel):
    status: str = "success"
    total_queries_planned: int = 0
    total_observations_completed: int = 0
    total_observations_unavailable: int = 0
    total_target_domain_mentions: int = 0
    total_target_citations: int = 0
    citation_consistency_observations: Dict[str, Any] = Field(default_factory=dict)
    providers_tested: List[str] = Field(default_factory=list)
    observations: List[ExternalAIObservation] = Field(default_factory=list)
    evidence_linkages: List[Dict[str, Any]] = Field(default_factory=list)
    limitations_and_disclaimers: List[str] = Field(default_factory=list)
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)


# ==============================================================================
# Milestone 1 — Cross-Page Schema.org Integrity & Knowledge-Graph Validation
# ==============================================================================

class SchemaValidationStatus(str, Enum):
    SUCCESS = "SUCCESS"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    UNAVAILABLE = "UNAVAILABLE"
    ERROR = "ERROR"


class SchemaValidationSeverity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    WARNING = "WARNING"
    INFO = "INFO"


class SchemaReferenceResolutionStatus(str, Enum):
    RESOLVED = "RESOLVED"
    DANGLING_INTERNAL_REF = "DANGLING_INTERNAL_REF"
    EXTERNAL_REF_UNVERIFIED = "EXTERNAL_REF_UNVERIFIED"
    EXTERNAL_REF_UNVERIFIED_IN_SINGLE_PAGE = "EXTERNAL_REF_UNVERIFIED_IN_SINGLE_PAGE"
    INDETERMINATE = "INDETERMINATE"


class SchemaNodeRecord(BaseModel):
    node_id: Optional[str] = None
    original_id: Optional[str] = None
    schema_types: List[str] = Field(default_factory=list)
    source_url: str
    canonical_url: Optional[str] = None
    property_path: str = "$"
    evidence_source: str = "json_ld_static"
    name: Optional[str] = None
    summary_properties: Dict[str, Any] = Field(default_factory=dict)


class SchemaReferenceRecord(BaseModel):
    source_url: str
    source_node_id: Optional[str] = None
    schema_type: str = ""
    property_path: str
    original_ref: str
    resolved_ref: str
    target_types: List[str] = Field(default_factory=list)
    resolution_status: SchemaReferenceResolutionStatus
    evidence_source: str = "json_ld_static"
    note: str = ""


class SchemaValidationFinding(BaseModel):
    finding_id: str
    rule_id: str
    dimension: str  # SCHEMA_ORG_STRUCTURE | SCHEMA_GRAPH_INTEGRITY | ENTITY_CONSISTENCY | GEO_DATE_VALIDATION | VISIBLE_ALIGNMENT
    severity: SchemaValidationSeverity
    url: str
    schema_type: str = ""
    property_path: str = "$"
    node_id: Optional[str] = None
    message: str
    evidence: Dict[str, Any] = Field(default_factory=dict)
    provenance: str = "schema_validator_engine"


class SchemaIdConflictFinding(BaseModel):
    resolved_id: str
    schema_types: List[str] = Field(default_factory=list)
    schema_type: str = ""
    property_path: str = ""
    attribute_name: str
    severity: SchemaValidationSeverity
    classification: str  # GENUINE_CONFLICT | PARTIAL_AGREEMENT | FORMATTING_VARIATION | MISSING_EVIDENCE
    distinct_values: List[Dict[str, str]] = Field(default_factory=list)
    affected_urls: List[str] = Field(default_factory=list)
    url: str = ""
    message: str
    evidence: Dict[str, Any] = Field(default_factory=dict)
    provenance: str = "schema_validator_engine"


class FaqDomMismatchFinding(BaseModel):
    url: str
    schema_type: str = "FAQPage"
    property_path: str = "mainEntity"
    mismatch_type: str  # MISSING_VISIBLE_QUESTIONS | UNMARKED_VISIBLE_FAQ | QUESTION_COUNT_MISMATCH | ANSWER_TEXT_MISMATCH
    severity: SchemaValidationSeverity
    schema_questions_count: int = 0
    visible_questions_count: int = 0
    unmatched_schema_questions: List[str] = Field(default_factory=list)
    unmatched_visible_questions: List[str] = Field(default_factory=list)
    evidence: Dict[str, Any] = Field(default_factory=dict)
    provenance: str = "schema_validator_engine"


class PageTypeSchemaCoverage(BaseModel):
    page_archetype: str
    total_pages: int = 0
    pages_with_schema: int = 0
    pages_with_service_schema: int = 0
    pages_missing_expected_service_schema: int = 0
    schema_types_observed: Dict[str, int] = Field(default_factory=dict)
    missing_expected_service_urls: List[str] = Field(default_factory=list)
    urls: List[str] = Field(default_factory=list)


class GoogleRichResultNotice(BaseModel):
    rule_set_version: str = "google-structured-data-2026-11"
    url: str
    schema_type: str
    eligibility_status: str  # ELIGIBLE | ELIGIBLE_WITH_WARNINGS | RESTRICTED_OR_DEPRECATED | MISSING_RECOMMENDED_FOR_RICH_RESULT | NOT_APPLICABLE_FOR_RICH_RESULT
    severity: SchemaValidationSeverity = SchemaValidationSeverity.INFO
    property_path: str = "$"
    message: str
    evidence: Dict[str, Any] = Field(default_factory=dict)
    provenance: str = "schema_validator_engine"


class SchemaGraphValidationEvidence(BaseModel):
    status: SchemaValidationStatus = SchemaValidationStatus.SUCCESS
    scope: str = "site"  # "site" | "single_page"
    ruleset_version: str = "schemaorg-graph-v1+google-sd-2026-11"
    error_message: Optional[str] = None
    total_pages_evaluated: int = 0
    excluded_noindex_pages: List[str] = Field(default_factory=list)
    excluded_error_pages: List[str] = Field(default_factory=list)
    malformed_jsonld_errors: List[SchemaValidationFinding] = Field(default_factory=list)
    total_nodes: int = 0
    total_references: int = 0
    resolved_references: List[SchemaReferenceRecord] = Field(default_factory=list)
    dangling_id_refs: List[SchemaReferenceRecord] = Field(default_factory=list)
    unverified_external_refs: List[SchemaReferenceRecord] = Field(default_factory=list)
    indeterminate_refs: List[SchemaReferenceRecord] = Field(default_factory=list)
    duplicate_node_definitions: List[Dict[str, Any]] = Field(default_factory=list)
    id_definition_conflicts: List[SchemaIdConflictFinding] = Field(default_factory=list)
    missing_required_properties: List[SchemaValidationFinding] = Field(default_factory=list)
    missing_recommended_properties: List[SchemaValidationFinding] = Field(default_factory=list)
    faq_schema_dom_mismatches: List[FaqDomMismatchFinding] = Field(default_factory=list)
    geo_date_findings: List[SchemaValidationFinding] = Field(default_factory=list)
    visible_alignment_findings: List[SchemaValidationFinding] = Field(default_factory=list)
    google_rich_result_notices: List[GoogleRichResultNotice] = Field(default_factory=list)
    coverage_by_page_type: Dict[str, PageTypeSchemaCoverage] = Field(default_factory=dict)
    schema_type_counts: Dict[str, int] = Field(default_factory=dict)
    nodes: List[SchemaNodeRecord] = Field(default_factory=list)
    provenance: str = "schema_validator_engine"
    facts: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)


class SiteCrawlResult(BaseModel):
    """Aggregated multi-page crawl intelligence."""
    completeness_status: str = "CRAWL_COMPLETE"
    pages_crawled: int = 0
    pages_discovered: int = 0
    raw_link_encounters: int = 0
    pages_queued: int = 0
    pages_blocked: int = 0
    pages_skipped: int = 0
    pages_failed: int = 0
    pages_non_html: int = 0
    pages_duplicate: int = 0
    remaining_frontier: int = 0
    sitemap_only_urls: int = 0
    rendered_only_urls: int = 0
    navigation_only_urls: int = 0
    
    pages_with_issues: int = 0
    crawl_depth: int = 2
    crawl_duration_sec: float = 0.0
    status_counts: Dict[str, int] = Field(default_factory=dict)
    crawl_records: List[CrawlRecord] = Field(default_factory=list)
    pages: List[PageSummary] = Field(default_factory=list)
    site_wide_issues: List[str] = Field(default_factory=list)
    orphan_pages: List[str] = Field(default_factory=list)
    broken_links: List[str] = Field(default_factory=list)
    duplicate_titles: List[str] = Field(default_factory=list)
    missing_h1_pages: List[str] = Field(default_factory=list)
    thin_content_pages: List[str] = Field(default_factory=list)
    pages_without_meta_desc: List[str] = Field(default_factory=list)
    search_eligibility: Dict[str, SearchEligibilityRecord] = Field(default_factory=dict)
    redirect_chains: Dict[str, RedirectChainRecord] = Field(default_factory=dict)
    canonical_chains: Dict[str, CanonicalChainRecord] = Field(default_factory=dict)
    hygiene_anomalies: List[HygieneAnomaly] = Field(default_factory=list)
    external_link_observations: List[HygieneAnomaly] = Field(default_factory=list)
    link_graph: Optional[InternalLinkGraphSummary] = None
    sitemap_reconciliation: Optional[SitemapReconciliationSummary] = None
    bot_matrix: Optional[BotMatrixReport] = None
    content_intelligence: Optional[SiteContentIntelligence] = None
    entity_intelligence: Optional[SiteEntityIntelligence] = None
    internal_link_intelligence: Optional[SiteInternalLinkIntelligence] = None
    search_signal_intelligence: Optional[SiteSearchSignalIntelligence] = None
    topic_intelligence: Optional[SiteTopicIntelligence] = None
    query_page_intelligence: Optional[SiteQueryPageIntelligence] = None
    topic_coverage_intelligence: Optional[SiteTopicCoverageIntelligence] = None
    cannibalization_intelligence: Optional[SiteCannibalizationIntelligence] = None
    retrieval_readiness_intelligence: Optional[SiteRetrievalReadinessIntelligence] = None
    answerability_intelligence: Optional[SiteAnswerabilityIntelligence] = None
    claim_grounding_intelligence: Optional[SiteClaimGroundingIntelligence] = None
    schema_validation_intelligence: Optional[SchemaGraphValidationEvidence] = None
    multimodal_agent_intelligence: Optional[SiteMultimodalAgentIntelligence] = None
    external_visibility_intelligence: Optional[SiteExternalVisibilityIntelligence] = None
    meta_consistency_intelligence: Optional[SiteMetaConsistencyEvidence] = None
    hreflang_intelligence: Optional["HreflangValidationEvidence"] = None
    crawl_efficiency_intelligence: Optional["CrawlEfficiencyEvidence"] = None
    asset_waste_intelligence: Optional["AssetWasteEvidence"] = None


class HostCanonicalStatus(str, Enum):
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"
    BLOCKED = "BLOCKED"
    ERROR = "ERROR"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class StagingMirrorClassification(str, Enum):
    REDIRECTED_TO_PRODUCTION = "REDIRECTED_TO_PRODUCTION"
    SAME_CONTENT_NOINDEX = "SAME_CONTENT_NOINDEX"
    SAME_CONTENT_CANONICAL_TO_PRODUCTION = "SAME_CONTENT_CANONICAL_TO_PRODUCTION"
    SAME_CONTENT_SELF_CANONICAL_INDEXABLE = "SAME_CONTENT_SELF_CANONICAL_INDEXABLE"
    DIFFERENT_CONTENT_PREVIEW = "DIFFERENT_CONTENT_PREVIEW"
    BLOCKED_OR_UNAVAILABLE = "BLOCKED_OR_UNAVAILABLE"
    UNABLE_TO_CLASSIFY = "UNABLE_TO_CLASSIFY"


class HostVariantHop(BaseModel):
    hop_index: int
    url: str
    status_code: int
    location_raw: Optional[str] = None
    location_resolved: Optional[str] = None
    protocol_transition: Optional[str] = None
    host_transition: Optional[str] = None
    latency_ms: Optional[float] = None


class HostVariantChainResult(BaseModel):
    variant_label: str = ""
    initial_url: str
    initial_scheme: str = ""
    initial_host: str = ""
    hops: List[HostVariantHop] = Field(default_factory=list)
    total_hops: int = 0
    final_url: Optional[str] = None
    final_scheme: Optional[str] = None
    final_host: Optional[str] = None
    final_status_code: Optional[int] = None
    protocol_transitions: List[str] = Field(default_factory=list)
    host_transitions: List[str] = Field(default_factory=list)
    has_loop: bool = False
    redirect_status: str = "RESOLVED"  # RESOLVED, MULTI_HOP, LOOP, MISSING_LOCATION, INVALID_LOCATION, UNEXPECTED_EXTERNAL_REDIRECT, EXCEEDED_MAX_HOPS, SSRF_BLOCKED, WAF_BLOCKED, TIMEOUT, TLS_ERROR, ERROR, UNAVAILABLE
    waf_blocked: bool = False
    waf_provider: Optional[str] = None
    error_message: Optional[str] = None
    # HTML / SEO Signals on terminal response
    canonical_url: Optional[str] = None
    canonical_host: Optional[str] = None
    canonical_signal: Optional[str] = None
    meta_robots_directives: List[str] = Field(default_factory=list)
    x_robots_tag_directives: List[str] = Field(default_factory=list)
    effective_noindex: Optional[bool] = None
    indexability_status: Optional[str] = None
    title: Optional[str] = None
    h1: Optional[str] = None
    etag: Optional[str] = None
    content_length: Optional[int] = None
    raw_body_sha256: Optional[str] = None
    normalized_text_sha256: Optional[str] = None
    simhash: Optional[str] = None
    word_count: int = 0
    sitemap_canonical_references: List[str] = Field(default_factory=list)


class ContentComparisonEvidence(BaseModel):
    production_url: str
    mirror_url: str
    comparison_method: str = "multi_signal_normalized_text_and_structure"
    raw_body_hash_match: bool = False
    normalized_text_hash_match: bool = False
    shingle_jaccard_similarity: float = 0.0
    simhash_hamming_distance: int = 64
    title_match: bool = False
    h1_match: bool = False
    etag_match: bool = False
    production_word_count: int = 0
    mirror_word_count: int = 0
    substantially_identical: bool = False
    signals_agreed: List[str] = Field(default_factory=list)
    signals_diverged: List[str] = Field(default_factory=list)
    uncertainty_notes: List[str] = Field(default_factory=list)


class StagingMirrorResult(BaseModel):
    mirror_url: str
    mirror_host: str = ""
    status: HostCanonicalStatus = HostCanonicalStatus.UNAVAILABLE
    classification: StagingMirrorClassification = StagingMirrorClassification.UNABLE_TO_CLASSIFY
    chain: Optional[HostVariantChainResult] = None
    robots_txt_fetched: Optional[bool] = None
    robots_txt_disallows_crawl: Optional[bool] = None
    meta_robots_directives: List[str] = Field(default_factory=list)
    x_robots_tag_directives: List[str] = Field(default_factory=list)
    effective_noindex: Optional[bool] = None
    noindex_inspection_note: str = ""
    sitemap_references: List[str] = Field(default_factory=list)
    content_comparison: Optional[ContentComparisonEvidence] = None
    limitations: List[str] = Field(default_factory=list)


class GscPropertyScopeResult(BaseModel):
    configured_property: str
    property_type: str  # URL_PREFIX, DOMAIN_PROPERTY, INVALID
    property_scheme: Optional[str] = None
    property_host: Optional[str] = None
    property_path: Optional[str] = None
    observed_canonical_url: Optional[str] = None
    observed_canonical_host: Optional[str] = None
    scope_status: str = "INSUFFICIENT_EVIDENCE"  # MATCH, PROPERTY_HOST_MISMATCH, INSUFFICIENT_EVIDENCE, INVALID_PROPERTY
    gsc_host_mismatch: bool = False
    mismatch_reasons: List[str] = Field(default_factory=list)
    ownership_verification_note: str = "String scope validation checks configuration consistency only; it does not verify Google Search Console ownership or initiate OAuth/API calls."


class HostCanonicalFinding(BaseModel):
    finding_id: str
    code: str
    severity: str  # CRITICAL, HIGH, MEDIUM, LOW, INFO
    title: str
    description: str
    source_url: str
    affected_host: str
    observed_status: str
    comparison_basis: str
    provenance: str = "host_canonical_analyzer"
    evidence: Dict[str, Any] = Field(default_factory=dict)


class HostCanonicalMatrixEvidence(BaseModel):
    status: HostCanonicalStatus = HostCanonicalStatus.INSUFFICIENT_EVIDENCE
    provenance: str = "HOST_CANONICAL_AND_MIRROR_ANALYZER"
    target_url: str = ""
    canonical_host: Optional[str] = None
    canonical_url: Optional[str] = None
    http_requests_made: int = 0
    variant_chains: List[HostVariantChainResult] = Field(default_factory=list)
    redirect_hop_counts: Dict[str, int] = Field(default_factory=dict)
    redirect_loops: List[str] = Field(default_factory=list)
    alternate_host_results: List[HostVariantChainResult] = Field(default_factory=list)
    staging_mirror_results: List[StagingMirrorResult] = Field(default_factory=list)
    indexable_mirror_hosts: List[str] = Field(default_factory=list)
    content_comparison: List[ContentComparisonEvidence] = Field(default_factory=list)
    robots_directive_evidence: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    canonical_conflicts: List[str] = Field(default_factory=list)
    sitemap_canonical_references: List[str] = Field(default_factory=list)
    gsc_property_scope: Optional[GscPropertyScopeResult] = None
    gsc_host_mismatch: bool = False
    findings: List[HostCanonicalFinding] = Field(default_factory=list)
    limitations: List[str] = Field(default_factory=list)


class MetaPresenceStatus(str, Enum):
    PRESENT = "PRESENT"
    MISSING = "MISSING"
    EMPTY = "EMPTY"


class MetaIndexabilityCategory(str, Enum):
    INDEXABLE_CANONICAL_CANDIDATE = "INDEXABLE_CANONICAL_CANDIDATE"
    CANONICALIZED_ELSEWHERE = "CANONICALIZED_ELSEWHERE"
    NOINDEX = "NOINDEX"
    REDIRECTED = "REDIRECTED"
    BLOCKED = "BLOCKED"
    UNAVAILABLE_OR_ERROR = "UNAVAILABLE_OR_ERROR"


class MetaTitleH1Alignment(str, Enum):
    EXACT_MATCH = "EXACT_MATCH"
    STRONG_OVERLAP = "STRONG_OVERLAP"
    LEGITIMATE_COMPLEMENTARY = "LEGITIMATE_COMPLEMENTARY"
    WEAK_OR_DIVERGENT = "WEAK_OR_DIVERGENT"
    UNAVAILABLE = "UNAVAILABLE"


class MetaContentAlignment(str, Enum):
    ALIGNED = "ALIGNED"
    PARTIAL_ALIGNMENT = "PARTIAL_ALIGNMENT"
    LOW_OVERLAP = "LOW_OVERLAP"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    UNAVAILABLE = "UNAVAILABLE"


class PageMetaConsistencyRecord(BaseModel):
    url: str
    http_status: int = 0
    indexability_category: MetaIndexabilityCategory = MetaIndexabilityCategory.UNAVAILABLE_OR_ERROR
    canonical_url: Optional[str] = None
    canonical_group_target: Optional[str] = None
    raw_title: Optional[str] = None
    normalized_title: str = ""
    title_status: MetaPresenceStatus = MetaPresenceStatus.MISSING
    title_length: int = 0
    raw_meta_description: Optional[str] = None
    normalized_meta_description: str = ""
    meta_description_status: MetaPresenceStatus = MetaPresenceStatus.MISSING
    meta_description_length: int = 0
    h1_texts: List[str] = Field(default_factory=list)
    title_h1_alignment: MetaTitleH1Alignment = MetaTitleH1Alignment.UNAVAILABLE
    title_h1_note: str = ""
    metadata_content_alignment: MetaContentAlignment = MetaContentAlignment.INSUFFICIENT_EVIDENCE
    metadata_content_overlap_ratio: Optional[float] = None
    advisory_length_notes: List[str] = Field(default_factory=list)


class MetaDuplicateCluster(BaseModel):
    cluster_id: str
    field: str  # "title" or "meta_description"
    match_type: str  # "EXACT_DUPLICATE" or "NEAR_DUPLICATE"
    normalized_value: str
    raw_samples: List[str] = Field(default_factory=list)
    similarity_score: float = 1.0
    affected_urls: List[str] = Field(default_factory=list)
    canonical_groups_count: int = 0


class MetaTemplateGroup(BaseModel):
    template_id: str
    field: str  # "title" or "meta_description"
    template_pattern: str
    page_count: int = 0
    sample_urls: List[str] = Field(default_factory=list)
    sample_raw_values: List[str] = Field(default_factory=list)


class MetaConsistencyFinding(BaseModel):
    finding_id: str
    code: str
    severity: str  # HIGH, MEDIUM, LOW, INFO
    evidence_nature: str  # FACT, OBSERVED_MEASUREMENT, ANALYSIS, UNKNOWN
    title: str
    description: str
    affected_urls: List[str] = Field(default_factory=list)
    supporting_evidence: Dict[str, Any] = Field(default_factory=dict)
    confidence: str = "HIGH"
    limitations: List[str] = Field(default_factory=list)


class SiteMetaConsistencyEvidence(BaseModel):
    status: str = "success"  # success, partial, insufficient_evidence, error
    scope: str = "site"  # site, single_page
    ruleset_version: str = "meta_consistency_v1.0"
    total_pages_inspected: int = 0
    indexable_pages_count: int = 0
    canonicalized_elsewhere_count: int = 0
    noindex_pages_count: int = 0
    redirected_pages_count: int = 0
    blocked_pages_count: int = 0
    unavailable_pages_count: int = 0
    missing_title_urls: List[str] = Field(default_factory=list)
    empty_title_urls: List[str] = Field(default_factory=list)
    missing_description_urls: List[str] = Field(default_factory=list)
    empty_description_urls: List[str] = Field(default_factory=list)
    exact_duplicate_title_clusters: List[MetaDuplicateCluster] = Field(default_factory=list)
    near_duplicate_title_clusters: List[MetaDuplicateCluster] = Field(default_factory=list)
    exact_duplicate_description_clusters: List[MetaDuplicateCluster] = Field(default_factory=list)
    near_duplicate_description_clusters: List[MetaDuplicateCluster] = Field(default_factory=list)
    title_template_groups: List[MetaTemplateGroup] = Field(default_factory=list)
    description_template_groups: List[MetaTemplateGroup] = Field(default_factory=list)
    title_h1_divergent_urls: List[str] = Field(default_factory=list)
    low_content_alignment_urls: List[str] = Field(default_factory=list)
    page_records: List[PageMetaConsistencyRecord] = Field(default_factory=list)
    findings: List[MetaConsistencyFinding] = Field(default_factory=list)
    facts: List[str] = Field(default_factory=list)
    observed_measurements: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)
    recommendations: List[str] = Field(default_factory=list)
    limitations: List[str] = Field(default_factory=list)


# ==============================================================================
# Milestone 5 - GSC Query-Split Cannibalization Intelligence Models
# ==============================================================================


class GscCannibalizationStatus(str, Enum):
    NOT_REQUESTED = "NOT_REQUESTED"
    AVAILABLE = "AVAILABLE"
    PARTIAL = "PARTIAL"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    UNAVAILABLE = "UNAVAILABLE"
    AUTHORIZATION_REQUIRED = "AUTHORIZATION_REQUIRED"
    PROPERTY_INACCESSIBLE = "PROPERTY_INACCESSIBLE"
    QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
    ERROR = "ERROR"


class GscQueryCannibalizationClassification(str, Enum):
    SINGLE_CANONICAL_PAGE = "SINGLE_CANONICAL_PAGE"
    NORMAL_MULTI_PAGE_VISIBILITY = "NORMAL_MULTI_PAGE_VISIBILITY"
    POTENTIAL_QUERY_COMPETITION = "POTENTIAL_QUERY_COMPETITION"
    LIKELY_INTENT_OVERLAP = "LIKELY_INTENT_OVERLAP"
    POSSIBLE_URL_DOMINANCE_SHIFT = "POSSIBLE_URL_DOMINANCE_SHIFT"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    UNAVAILABLE_GSC_DATA = "UNAVAILABLE_GSC_DATA"


class GscQueryCannibalizationThresholds(BaseModel):
    """Explicit, configurable thresholds for GSC query-split cannibalization detection."""
    min_query_impressions: int = 10
    min_secondary_url_impressions: int = 3
    min_secondary_impression_share: float = 0.15
    dominant_page_min_share: float = 0.70
    intent_overlap_similarity_threshold: float = 0.35
    dominance_shift_min_share_delta: float = 0.25
    dominance_shift_min_period_impressions: int = 10


class GscQueryPagePerformance(BaseModel):
    """Single Search Console query/page performance row with normalized & canonical mapping."""
    raw_query: str
    normalized_query: str = ""
    raw_page_url: str
    normalized_page_url: str = ""
    canonical_url_identity: Optional[str] = None
    clicks: int = 0
    impressions: int = 0
    ctr: float = 0.0
    position: Optional[float] = None
    date_range_start: str = ""
    date_range_end: str = ""
    search_type: str = "web"
    data_state: str = "final"
    device: Optional[str] = None
    country: Optional[str] = None
    indexability_status: str = "UNKNOWN"
    excluded_from_competing_count: bool = False
    exclusion_reason: Optional[str] = None


class GscRetrievalMetadata(BaseModel):
    """Metadata describing Search Console API retrieval, pagination, and completeness."""
    property_url: str = ""
    start_date: str = ""
    end_date: str = ""
    search_type: str = "web"
    data_state: str = "final"
    dimensions_requested: List[str] = Field(default_factory=lambda: ["query", "page"])
    device_filter: Optional[str] = None
    country_filter: Optional[str] = None
    row_limit: int = 25000
    pages_fetched: int = 0
    returned_rows: int = 0
    pagination_completed: bool = False
    response_truncated_or_partial: bool = False
    property_query_summary_rows: int = 0
    property_query_summary_total_impressions: int = 0
    property_query_summary_total_clicks: int = 0
    page_query_total_impressions: int = 0
    page_query_total_clicks: int = 0
    impression_coverage_ratio: Optional[float] = None
    anonymized_or_unattributed_impressions: Optional[int] = None
    query_page_detail_completeness: str = "UNAVAILABLE"
    known_api_limitations: List[str] = Field(default_factory=list)
    provenance: str = "FIRST_PARTY_SEARCH_CONSOLE"
    retrieval_timestamp: str = ""


class GscSearchAnalyticsDataset(BaseModel):
    """Structured raw retrieval result from SearchConsoleProvider before cannibalization analysis."""
    status: GscCannibalizationStatus = GscCannibalizationStatus.UNAVAILABLE
    provenance: str = "FIRST_PARTY_SEARCH_CONSOLE"
    rows: List[GscQueryPagePerformance] = Field(default_factory=list)
    property_query_summary: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    retrieval_metadata: GscRetrievalMetadata = Field(default_factory=GscRetrievalMetadata)
    error_message: Optional[str] = None
    operator_action_required: Optional[str] = None


class QueryPageDistribution(BaseModel):
    """Per-canonical-candidate-page performance distribution for a query."""
    canonical_url_identity: str
    representative_url: str
    raw_reported_urls: List[str] = Field(default_factory=list)
    clicks: int = 0
    impressions: int = 0
    ctr: float = 0.0
    average_position: Optional[float] = None
    impression_share: float = 0.0
    click_share: float = 0.0
    is_dominant: bool = False
    indexability_status: str = "UNKNOWN"
    page_title: Optional[str] = None
    h1_text: Optional[str] = None
    meta_description: Optional[str] = None
    service_category: Optional[str] = None
    regional_tokens: List[str] = Field(default_factory=list)
    intent_category: Optional[str] = None


class QueryTemporalComparison(BaseModel):
    """Temporal comparison across two equivalent GSC date windows for one query."""
    period_a_start: str = ""
    period_a_end: str = ""
    period_b_start: str = ""
    period_b_end: str = ""
    temporal_resolution_status: str = "INSUFFICIENT_EVIDENCE"
    period_a_dominant_url: Optional[str] = None
    period_b_dominant_url: Optional[str] = None
    dominant_page_shifted: bool = False
    persistence_classification: str = "INSUFFICIENT_EVIDENCE"
    url_deltas: List[Dict[str, Any]] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)


class QueryCannibalizationFinding(BaseModel):
    """Explainable per-query GSC cannibalization finding with epistemic partitioning."""
    finding_id: str
    raw_query: str
    normalized_query: str
    raw_query_variants: List[str] = Field(default_factory=list)
    classification: GscQueryCannibalizationClassification
    affected_urls: List[str] = Field(default_factory=list)
    canonical_url_identities: List[str] = Field(default_factory=list)
    excluded_non_competing_urls: List[Dict[str, str]] = Field(default_factory=list)
    distinct_canonical_candidate_pages: int = 0
    total_clicks: int = 0
    total_impressions: int = 0
    overall_ctr: float = 0.0
    weighted_average_position: Optional[float] = None
    dominant_page: Optional[str] = None
    page_distributions: List[QueryPageDistribution] = Field(default_factory=list)
    date_range_start: str = ""
    date_range_end: str = ""
    search_type: str = "web"
    data_state: str = "final"
    supporting_metadata_evidence: Dict[str, Any] = Field(default_factory=dict)
    temporal_comparison: Optional[QueryTemporalComparison] = None
    confidence: str = "LOW"
    severity: str = "INFO"
    data_completeness: str = "PARTIAL"
    limitations: List[str] = Field(default_factory=list)
    facts: List[str] = Field(default_factory=list)
    observed_measurements: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)
    unknowns: List[str] = Field(default_factory=list)
    recommended_next_action: str = ""
    provenance: str = "FIRST_PARTY_SEARCH_CONSOLE"


class GscCannibalizationEvidence(BaseModel):
    """Top-level Milestone 5 GSC query-split cannibalization assessment."""
    status: GscCannibalizationStatus = GscCannibalizationStatus.NOT_REQUESTED
    provenance: str = "FIRST_PARTY_SEARCH_CONSOLE"
    property_url: Optional[str] = None
    property_scope: Optional[GscPropertyScopeResult] = None
    retrieval_metadata: Optional[GscRetrievalMetadata] = None
    temporal_retrieval_metadata: Optional[GscRetrievalMetadata] = None
    thresholds: GscQueryCannibalizationThresholds = Field(default_factory=GscQueryCannibalizationThresholds)
    total_queries_evaluated: int = 0
    multi_page_queries_count: int = 0
    classification_counts: Dict[str, int] = Field(default_factory=dict)
    findings: List[QueryCannibalizationFinding] = Field(default_factory=list)
    excluded_alias_or_non_indexable_rows: int = 0
    is_partial_evidence: bool = True
    completeness_disclosures: List[str] = Field(default_factory=list)
    operator_action_required: Optional[str] = None
    error_message: Optional[str] = None
    facts: List[str] = Field(default_factory=list)
    observed_measurements: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)
    recommendations: List[str] = Field(default_factory=list)
    unknowns: List[str] = Field(default_factory=list)
    unavailable_items: List[str] = Field(default_factory=list)


# ==============================================================================
# Milestone 6 - Hreflang Validation Engine Models
# ==============================================================================


class HreflangValidationStatus(str, Enum):
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"
    BLOCKED = "BLOCKED"
    ERROR = "ERROR"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class HreflangSourceMethod(str, Enum):
    HTML_HEAD = "HTML_HEAD"
    HTTP_HEADER = "HTTP_HEADER"
    XML_SITEMAP = "XML_SITEMAP"


class HreflangClusterClassification(str, Enum):
    CONFIRMED_HREFLANG_CLUSTER = "CONFIRMED_HREFLANG_CLUSTER"
    POTENTIAL_LOCALIZED_VARIANT_CLUSTER = "POTENTIAL_LOCALIZED_VARIANT_CLUSTER"
    SINGLE_LANGUAGE_SITE = "SINGLE_LANGUAGE_SITE"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class HreflangFindingCode(str, Enum):
    INVALID_LANGUAGE_CODE = "INVALID_LANGUAGE_CODE"
    INVALID_REGION_CODE = "INVALID_REGION_CODE"
    MALFORMED_LOCALE_SYNTAX = "MALFORMED_LOCALE_SYNTAX"
    MISSING_SELF_REFERENCE = "MISSING_SELF_REFERENCE"
    MISSING_RETURN_LINK = "MISSING_RETURN_LINK"
    INVALID_ALTERNATE_URL = "INVALID_ALTERNATE_URL"
    DUPLICATE_LOCALE = "DUPLICATE_LOCALE"
    CONFLICTING_ALTERNATE_MAPPING = "CONFLICTING_ALTERNATE_MAPPING"
    ALTERNATE_REDIRECT = "ALTERNATE_REDIRECT"
    ALTERNATE_NOINDEX = "ALTERNATE_NOINDEX"
    CANONICAL_LANGUAGE_CONFLICT = "CANONICAL_LANGUAGE_CONFLICT"
    SITEMAP_HTML_DISAGREEMENT = "SITEMAP_HTML_DISAGREEMENT"
    HTTP_HTML_DISAGREEMENT = "HTTP_HTML_DISAGREEMENT"
    INVALID_X_DEFAULT = "INVALID_X_DEFAULT"
    UNVERIFIED_ALTERNATE_TARGET = "UNVERIFIED_ALTERNATE_TARGET"
    POTENTIAL_LOCALIZED_CLUSTER_WITHOUT_HREFLANG = "POTENTIAL_LOCALIZED_CLUSTER_WITHOUT_HREFLANG"
    ANNOTATION_OUTSIDE_HEAD = "ANNOTATION_OUTSIDE_HEAD"


class HreflangAnnotation(BaseModel):
    source_url: str
    source_method: HreflangSourceMethod
    raw_hreflang: str
    normalized_hreflang: str = ""
    language_code: Optional[str] = None
    region_code: Optional[str] = None
    is_x_default: bool = False
    raw_href: str = ""
    resolved_href: Optional[str] = None
    canonical_identity_href: Optional[str] = None
    is_valid_locale: bool = True
    locale_validation_error: Optional[str] = None
    is_valid_url: bool = True
    url_validation_error: Optional[str] = None
    is_self_reference: bool = False
    in_head: Optional[bool] = None
    raw_source_snippet: str = ""
    source_document: Optional[str] = None


class HreflangAlternateTarget(BaseModel):
    raw_href: str
    resolved_url: Optional[str] = None
    canonical_identity: Optional[str] = None
    hreflang: str
    is_cross_domain: bool = False
    discovered_in_crawl: bool = False
    reachability_status: str = "UNVERIFIED"  # REACHABLE_200, REDIRECTED, ERROR_4XX_5XX, BLOCKED, UNAVAILABLE, UNVERIFIED
    http_status: Optional[int] = None
    redirects_to: Optional[str] = None
    is_noindex: Optional[bool] = None
    indexability_status: str = "UNVERIFIED"
    declared_canonical: Optional[str] = None
    canonical_conflict: bool = False
    canonical_conflict_note: Optional[str] = None
    declared_html_lang: Optional[str] = None
    language_agreement_status: str = "UNVERIFIED"
    reciprocal_verified: Optional[bool] = None
    source_methods: List[HreflangSourceMethod] = Field(default_factory=list)


class HreflangPageEvidence(BaseModel):
    url: str
    canonical_identity: str
    html_lang_attr: Optional[str] = None
    indexability_status: str = "UNKNOWN"
    declared_canonical: Optional[str] = None
    headers_collected: bool = False
    methods_observed: List[HreflangSourceMethod] = Field(default_factory=list)
    annotations: List[HreflangAnnotation] = Field(default_factory=list)
    has_self_reference: Optional[bool] = None
    x_default_target: Optional[str] = None
    targets: List[HreflangAlternateTarget] = Field(default_factory=list)
    method_disagreements: List[str] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)


class HreflangPairwiseLinkStatus(BaseModel):
    source_url: str
    source_hreflang: Optional[str] = None
    target_url: str
    target_hreflang: str
    status: str  # MUTUAL_VALID, MISSING_RETURN_LINK, CONFLICTING_RETURN_LOCALE, TARGET_UNVERIFIED, TARGET_BLOCKED_OR_UNAVAILABLE
    detail: str = ""


class HreflangClusterEvidence(BaseModel):
    cluster_id: str
    classification: HreflangClusterClassification
    pages: List[str] = Field(default_factory=list)
    locales_observed: List[str] = Field(default_factory=list)
    methods_observed: List[HreflangSourceMethod] = Field(default_factory=list)
    x_default_url: Optional[str] = None
    self_reference_complete: bool = False
    reciprocal_complete: bool = False
    valid_mutual_pairs_count: int = 0
    missing_return_links_count: int = 0
    unverified_pairs_count: int = 0
    pairwise_relationships: List[HreflangPairwiseLinkStatus] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)


class HreflangFinding(BaseModel):
    finding_id: str
    code: HreflangFindingCode
    severity: str  # HIGH, MEDIUM, LOW, INFO
    confidence: str  # HIGH, MEDIUM, LOW
    evidence_nature: str  # FACT, OBSERVED_MEASUREMENT, ANALYSIS, UNKNOWN, UNAVAILABLE
    title: str
    description: str
    affected_urls: List[str] = Field(default_factory=list)
    source_methods: List[HreflangSourceMethod] = Field(default_factory=list)
    source_evidence: Dict[str, Any] = Field(default_factory=dict)
    limitations: List[str] = Field(default_factory=list)
    recommended_action: str = ""


class HreflangValidationEvidence(BaseModel):
    status: HreflangValidationStatus = HreflangValidationStatus.NOT_APPLICABLE
    scope: str = "single_page"  # single_page, site
    classification: HreflangClusterClassification = HreflangClusterClassification.NOT_APPLICABLE
    provenance: str = "hreflang_validation_analyzer"
    pages_inspected: int = 0
    pages_with_hreflang: int = 0
    pages_with_headers_unavailable: int = 0
    total_annotations_found: int = 0
    methods_observed: List[HreflangSourceMethod] = Field(default_factory=list)
    locales_observed: List[str] = Field(default_factory=list)
    has_x_default: bool = False
    x_default_urls: List[str] = Field(default_factory=list)
    valid_mutual_pairs_count: int = 0
    missing_return_links_count: int = 0
    unverified_targets_count: int = 0
    page_evidences: List[HreflangPageEvidence] = Field(default_factory=list)
    clusters: List[HreflangClusterEvidence] = Field(default_factory=list)
    findings: List[HreflangFinding] = Field(default_factory=list)
    facts: List[str] = Field(default_factory=list)
    observed_measurements: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)
    recommendations: List[str] = Field(default_factory=list)
    unknowns: List[str] = Field(default_factory=list)
    unavailable_items: List[str] = Field(default_factory=list)
    limitations: List[str] = Field(default_factory=list)


# ==============================================================================
# Milestone 7 - Crawl Efficiency & Asset Waste Intelligence Models
# ==============================================================================


class Milestone7Status(str, Enum):
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"
    BLOCKED = "BLOCKED"
    ERROR = "ERROR"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class CrawlEfficiencyThresholds(BaseModel):
    excessive_depth_threshold: int = 4
    low_inlink_threshold: int = 1
    high_outlink_threshold: int = 100
    high_duplicate_ratio_threshold: float = 0.25


class CrawlEfficiencyFinding(BaseModel):
    finding_id: str
    code: str
    severity: str  # HIGH, MEDIUM, LOW, INFO
    confidence: str  # HIGH, MEDIUM, LOW
    evidence_nature: str  # FACT, OBSERVED_MEASUREMENT, ANALYSIS, UNKNOWN, UNAVAILABLE
    title: str
    description: str
    affected_urls: List[str] = Field(default_factory=list)
    evidence_source: str = "crawl_frontier_and_link_graph"
    observed_value: Any = None
    threshold: Any = None
    crawl_completeness: str = "UNKNOWN"
    limitations: List[str] = Field(default_factory=list)
    recommended_action: str = ""


class CrawlUrlNormalizationEvidence(BaseModel):
    total_raw_discoveries: int = 0
    total_unique_normalized_urls: int = 0
    duplicate_discovery_encounters: int = 0
    duplicate_discovery_ratio: float = 0.0
    tracking_parameter_variants: List[Dict[str, str]] = Field(default_factory=list)
    trailing_slash_variants: List[Dict[str, str]] = Field(default_factory=list)
    fragment_only_variants: List[Dict[str, str]] = Field(default_factory=list)
    http_https_variants: List[Dict[str, str]] = Field(default_factory=list)
    apex_www_variants: List[Dict[str, str]] = Field(default_factory=list)
    canonical_aliases: List[Dict[str, str]] = Field(default_factory=list)
    redirect_aliases: List[Dict[str, str]] = Field(default_factory=list)
    duplicate_path_query_variants: List[Dict[str, str]] = Field(default_factory=list)
    meaningful_query_param_urls: List[str] = Field(default_factory=list)
    rejected_or_excluded_urls: Dict[str, int] = Field(default_factory=dict)


class CrawlDepthDistribution(BaseModel):
    homepage_url: Optional[str] = None
    homepage_depth: Optional[int] = None
    max_observed_depth: Optional[int] = None
    average_depth: Optional[float] = None
    excessive_depth_threshold: int = 4
    pages_by_depth: Dict[str, int] = Field(default_factory=dict)
    min_depth_by_url: Dict[str, Optional[int]] = Field(default_factory=dict)
    internal_link_reachable_count: int = 0
    sitemap_only_count: int = 0
    internal_link_discovered_count: int = 0
    excessive_depth_urls: List[str] = Field(default_factory=list)


class OrphanPageEvidence(BaseModel):
    crawl_complete: bool = False
    confirmed_orphan_urls: List[str] = Field(default_factory=list)
    potential_orphan_incomplete_crawl_urls: List[str] = Field(default_factory=list)
    sitemap_only_discovery_urls: List[str] = Field(default_factory=list)
    external_reference_only_urls: List[str] = Field(default_factory=list)
    missing_link_graph_evidence_urls: List[str] = Field(default_factory=list)
    classification_note: str = ""


class InternalLinkGraphEvidence(BaseModel):
    total_nodes: int = 0
    total_unique_edges: int = 0
    disconnected_components_count: int = 0
    inbound_links_by_url: Dict[str, int] = Field(default_factory=dict)
    outbound_links_by_url: Dict[str, int] = Field(default_factory=dict)
    low_inlink_urls: List[str] = Field(default_factory=list)
    high_outlink_urls: List[str] = Field(default_factory=list)
    dead_end_urls: List[str] = Field(default_factory=list)
    sitemap_disconnected_urls: List[str] = Field(default_factory=list)
    template_repeated_links_count: int = 0
    contextual_links_count: int = 0
    template_vs_contextual_note: str = ""


class SitemapCrawlReconciliation(BaseModel):
    sitemap_available: bool = False
    total_sitemap_urls: int = 0
    sitemap_urls_not_in_internal_links: List[str] = Field(default_factory=list)
    sitemap_redirect_urls: List[str] = Field(default_factory=list)
    sitemap_noindex_urls: List[str] = Field(default_factory=list)
    sitemap_blocked_or_unavailable_urls: List[str] = Field(default_factory=list)
    sitemap_canonicalized_elsewhere_urls: List[str] = Field(default_factory=list)
    indexable_crawled_missing_from_sitemap_urls: List[str] = Field(default_factory=list)
    sitemap_duplicate_declarations: List[Dict[str, str]] = Field(default_factory=list)
    sitemap_inconsistent_normalized_urls: List[Dict[str, str]] = Field(default_factory=list)


class CrawlEfficiencyEvidence(BaseModel):
    status: Milestone7Status = Milestone7Status.INSUFFICIENT_EVIDENCE
    scope: str = "site"  # single_page, site
    provenance: str = "crawl_efficiency_analyzer"
    completeness_status: str = "UNKNOWN"
    crawl_completion_rate: float = 0.0
    pages_discovered: int = 0
    pages_crawled: int = 0
    pages_fetched_success: int = 0
    pages_blocked_or_unavailable: int = 0
    redirect_encounters: int = 0
    thresholds: CrawlEfficiencyThresholds = Field(default_factory=CrawlEfficiencyThresholds)
    url_normalization: CrawlUrlNormalizationEvidence = Field(default_factory=CrawlUrlNormalizationEvidence)
    depth_distribution: CrawlDepthDistribution = Field(default_factory=CrawlDepthDistribution)
    orphan_evidence: OrphanPageEvidence = Field(default_factory=OrphanPageEvidence)
    link_graph_evidence: InternalLinkGraphEvidence = Field(default_factory=InternalLinkGraphEvidence)
    sitemap_reconciliation: SitemapCrawlReconciliation = Field(default_factory=SitemapCrawlReconciliation)
    formula_definitions: Dict[str, str] = Field(default_factory=dict)
    findings: List[CrawlEfficiencyFinding] = Field(default_factory=list)
    facts: List[str] = Field(default_factory=list)
    observed_measurements: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)
    recommendations: List[str] = Field(default_factory=list)
    unknowns: List[str] = Field(default_factory=list)
    unavailable_items: List[str] = Field(default_factory=list)
    limitations: List[str] = Field(default_factory=list)


class AssetWasteThresholds(BaseModel):
    oversized_image_bytes: int = 250_000
    oversized_js_bytes: int = 250_000
    oversized_css_bytes: int = 100_000
    oversized_font_bytes: int = 150_000
    oversized_page_transfer_bytes: int = 3_000_000
    short_cache_max_age_sec: int = 3600


class AssetResourceEvidence(BaseModel):
    url: str
    normalized_url: str = ""
    resource_category: str = "other"  # image, javascript, css, font, document, other
    raw_resource_type: str = "other"
    transfer_bytes: Optional[int] = None
    encoded_body_bytes: Optional[int] = None
    decoded_body_bytes: Optional[int] = None
    http_status: Optional[int] = None
    content_type: Optional[str] = None
    cache_control: Optional[str] = None
    expires: Optional[str] = None
    etag: Optional[str] = None
    last_modified: Optional[str] = None
    cache_status: str = "UNAVAILABLE"  # CACHEABLE, SHORT_TTL, NO_CACHE_OR_NO_STORE, MISSING_CACHE_HEADERS, UNAVAILABLE
    duration_ms: Optional[float] = None
    initiator_type: Optional[str] = None
    initiator_url: Optional[str] = None
    is_critical: bool = False
    is_render_blocking: Optional[bool] = None
    is_lcp_resource: bool = False
    is_third_party: bool = False
    request_count: int = 1
    failed: bool = False
    failure_reason: Optional[str] = None
    measurement_method: str = "unknown"
    content_sha256: Optional[str] = None
    observed_on_pages: List[str] = Field(default_factory=list)


class AssetTypeSummary(BaseModel):
    resource_category: str
    request_count: int = 0
    unique_urls_count: int = 0
    measured_transfer_count: int = 0
    total_transfer_bytes: Optional[int] = None
    total_encoded_body_bytes: Optional[int] = None
    total_decoded_body_bytes: Optional[int] = None
    failed_count: int = 0


class AssetWasteFinding(BaseModel):
    finding_id: str
    code: str
    severity: str  # HIGH, MEDIUM, LOW, INFO
    confidence: str  # HIGH, MEDIUM, LOW
    evidence_nature: str  # FACT, OBSERVED_MEASUREMENT, ANALYSIS, UNKNOWN, UNAVAILABLE
    title: str
    description: str
    affected_urls: List[str] = Field(default_factory=list)
    affected_resources: List[str] = Field(default_factory=list)
    evidence_source: str = "playwright_cdp_and_dom"
    observed_value: Any = None
    threshold: Any = None
    measurement_conditions: str = ""
    limitations: List[str] = Field(default_factory=list)
    recommended_action: str = ""


class CrossPageAssetSummary(BaseModel):
    routes_evaluated: int = 0
    routes_with_measured_bytes: int = 0
    shared_assets_count: int = 0
    shared_assets: List[Dict[str, Any]] = Field(default_factory=list)
    per_route_payloads: List[Dict[str, Any]] = Field(default_factory=list)
    unique_shared_download_bytes: Optional[int] = None
    total_cold_transfer_across_routes_bytes: Optional[int] = None
    theoretical_repeat_visit_cacheable_bytes: Optional[int] = None
    savings_methodology_note: str = (
        "Unique shared resource bytes are deduplicated across routes (never summed repeatedly as one-time savings). "
        "Repeat-visit cacheability represents theoretical browser-cache reuse across visited routes, not production bandwidth."
    )


class AssetWasteEvidence(BaseModel):
    status: Milestone7Status = Milestone7Status.UNAVAILABLE
    scope: str = "single_page"  # single_page, site
    provenance: str = "asset_waste_analyzer"
    measurement_source: str = "unavailable"
    measurement_conditions: str = ""
    thresholds: AssetWasteThresholds = Field(default_factory=AssetWasteThresholds)
    total_requests_observed: int = 0
    unique_resources_count: int = 0
    failed_resources_count: int = 0
    total_transfer_bytes: Optional[int] = None
    total_encoded_body_bytes: Optional[int] = None
    total_decoded_body_bytes: Optional[int] = None
    document_transfer_bytes: Optional[int] = None
    lcp_resource_url: Optional[str] = None
    lcp_resource_bytes: Optional[int] = None
    unused_resource_coverage_status: str = "UNAVAILABLE_UNUSED_RESOURCE_COVERAGE"
    type_summaries: Dict[str, AssetTypeSummary] = Field(default_factory=dict)
    resources: List[AssetResourceEvidence] = Field(default_factory=list)
    duplicate_url_requests: List[Dict[str, Any]] = Field(default_factory=list)
    duplicate_content_hash_groups: List[Dict[str, Any]] = Field(default_factory=list)
    heuristic_query_variant_groups: List[Dict[str, Any]] = Field(default_factory=list)
    cross_page_summary: Optional[CrossPageAssetSummary] = None
    findings: List[AssetWasteFinding] = Field(default_factory=list)
    facts: List[str] = Field(default_factory=list)
    observed_measurements: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)
    recommendations: List[str] = Field(default_factory=list)
    unknowns: List[str] = Field(default_factory=list)
    unavailable_items: List[str] = Field(default_factory=list)
    limitations: List[str] = Field(default_factory=list)


# ==============================================================================
# Milestone 8 - Server Log Intelligence Models
# ==============================================================================


class ServerLogStatus(str, Enum):
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"
    BLOCKED = "BLOCKED"
    ERROR = "ERROR"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    NOT_CONFIGURED = "NOT_CONFIGURED"


class ServerLogFormat(str, Enum):
    AUTO = "auto"
    COMBINED = "combined"
    JSONL = "jsonl"
    CUSTOM_NGINX = "custom_nginx"


class CrawlerIdentityState(str, Enum):
    BOT_CLAIMED = "BOT_CLAIMED"
    BOT_VERIFIED = "BOT_VERIFIED"
    NON_BOT_OR_UNKNOWN = "NON_BOT_OR_UNKNOWN"
    IDENTITY_UNVERIFIED = "IDENTITY_UNVERIFIED"


class CrawlerClientCategory(str, Enum):
    SEARCH_CRAWLER = "SEARCH_CRAWLER"
    AI_CRAWLER = "AI_CRAWLER"
    OTHER_BOT = "OTHER_BOT"
    BROWSER_LIKE = "BROWSER_LIKE"
    UNKNOWN_CLIENT = "UNKNOWN_CLIENT"


class ServerLogFieldMapping(BaseModel):
    timestamp: str = "timestamp"
    remote_addr: str = "remote_addr"
    method: str = "request_method"
    url: str = "request_uri"
    status: str = "status"
    response_bytes: str = "body_bytes_sent"
    user_agent: str = "http_user_agent"
    referer: str = "http_referer"
    duration: str = "request_time"
    duration_unit: str = "seconds"  # seconds or ms
    protocol: str = "server_protocol"
    forwarded_for: str = "http_x_forwarded_for"
    custom_pattern: Optional[str] = None
    field_order: Optional[List[str]] = None
    delimiter: str = " "


class TrustedProxyConfig(BaseModel):
    trust_x_forwarded_for: bool = False
    trusted_proxy_cidrs: List[str] = Field(default_factory=list)


class ServerLogThresholds(BaseModel):
    max_file_size_bytes: int = 100 * 1024 * 1024
    max_line_bytes: int = 65_536
    max_records: int = 250_000
    repeated_request_min_count: int = 3
    repeated_404_min_count: int = 3
    repeated_5xx_min_count: int = 2
    repeated_redirect_min_count: int = 3
    parameter_explosion_distinct_urls_threshold: int = 10
    low_value_path_excess_requests_threshold: int = 20
    spike_multiplier_threshold: float = 2.5
    min_days_for_trend_comparison: int = 2


class ServerLogCrawlerIdentity(BaseModel):
    crawler_family: str = "Unknown"
    client_category: CrawlerClientCategory = CrawlerClientCategory.UNKNOWN_CLIENT
    verification_state: CrawlerIdentityState = CrawlerIdentityState.NON_BOT_OR_UNKNOWN
    verification_method: Optional[str] = None
    spoofed_ua_suspected: bool = False


class ServerLogDatasetMetadata(BaseModel):
    provenance: str = "OPERATOR_SUPPLIED_SERVER_LOG"
    file_names: List[str] = Field(default_factory=list)
    file_count: int = 0
    format_detected: str = "auto"
    configured_timezone: Optional[str] = None
    timestamp_timezone_uncertain: bool = False
    observed_start_utc: Optional[str] = None
    observed_end_utc: Optional[str] = None
    requested_start_date: Optional[str] = None
    requested_end_date: Optional[str] = None
    compare_start_date: Optional[str] = None
    compare_end_date: Optional[str] = None
    record_limit_applied: int = 250_000
    truncated_by_limit: bool = False
    max_file_size_bytes: int = 100 * 1024 * 1024
    ephemeral_hash_salt_used: bool = True
    trusted_cidrs_configured_for: List[str] = Field(default_factory=list)
    trusted_proxy_enabled: bool = False


class ServerLogRecord(BaseModel):
    timestamp_utc: Optional[str] = None
    original_timezone: Optional[str] = None
    timezone_uncertain: bool = False
    client_pseudonym_id: str = ""
    client_network_prefix: Optional[str] = None
    forwarded_header_ignored: bool = False
    method: str = "GET"
    sanitized_url: str = ""
    normalized_url: str = ""
    identity_url: str = ""
    url_path: str = "/"
    has_query_params: bool = False
    query_param_names: List[str] = Field(default_factory=list)
    status_code: int = 0
    status_family: str = "other"
    response_bytes: Optional[int] = None
    duration_ms: Optional[float] = None
    sanitized_referer: Optional[str] = None
    user_agent: str = ""
    crawler_identity: ServerLogCrawlerIdentity = Field(default_factory=ServerLogCrawlerIdentity)
    source_file_label: str = ""


class ServerLogParseEvidence(BaseModel):
    total_lines_read: int = 0
    total_parsed_records: int = 0
    total_accepted_records: int = 0
    total_rejected_or_malformed: int = 0
    filtered_out_by_date_window: int = 0
    oversized_lines_rejected: int = 0
    malformed_timestamp_count: int = 0
    malformed_json_count: int = 0
    missing_timezone_count: int = 0
    sensitive_params_redacted_count: int = 0
    sensitive_referers_redacted_count: int = 0
    forwarded_headers_ignored_count: int = 0
    parse_errors_summary: Dict[str, int] = Field(default_factory=dict)
    rejected_file_errors: List[str] = Field(default_factory=list)


class ServerLogRequestSummary(BaseModel):
    total_accepted_requests: int = 0
    distinct_normalized_urls: int = 0
    requests_by_crawler_family: Dict[str, int] = Field(default_factory=dict)
    requests_by_verification_state: Dict[str, int] = Field(default_factory=dict)
    requests_by_client_category: Dict[str, int] = Field(default_factory=dict)
    requests_by_status_family: Dict[str, int] = Field(default_factory=dict)
    requests_by_status_code: Dict[str, int] = Field(default_factory=dict)
    requests_by_method: Dict[str, int] = Field(default_factory=dict)
    total_response_bytes: Optional[int] = None
    bytes_measured_requests: int = 0
    bytes_missing_requests: int = 0
    response_time_status: str = "UNAVAILABLE"
    avg_response_time_ms: Optional[float] = None
    p50_response_time_ms: Optional[float] = None
    p95_response_time_ms: Optional[float] = None
    duration_measured_requests: int = 0
    redirect_requests_count: int = 0
    error_4xx_count: int = 0
    error_5xx_count: int = 0
    query_parameter_requests_count: int = 0
    repeated_url_requests_count: int = 0
    spoofed_ua_suspected_requests: int = 0


class ServerLogUrlSummary(BaseModel):
    normalized_url: str
    url_path: str = "/"
    content_category: str = "unknown"
    total_requests: int = 0
    crawler_claimed_or_verified_requests: int = 0
    verified_crawler_requests: int = 0
    status_counts: Dict[str, int] = Field(default_factory=dict)
    crawler_families: Dict[str, int] = Field(default_factory=dict)
    total_response_bytes: Optional[int] = None
    avg_response_time_ms: Optional[float] = None
    is_query_variant: bool = False
    in_sitemap: Optional[bool] = None
    in_site_crawl: Optional[bool] = None
    crawl_status_label: Optional[str] = None


class ServerLogTemporalSummary(BaseModel):
    requests_by_day: Dict[str, int] = Field(default_factory=dict)
    crawler_requests_by_day: Dict[str, int] = Field(default_factory=dict)
    errors_4xx_5xx_by_day: Dict[str, int] = Field(default_factory=dict)
    requests_by_hour_utc: Dict[str, int] = Field(default_factory=dict)
    spike_days: List[Dict[str, Any]] = Field(default_factory=list)
    period_comparison: Optional[Dict[str, Any]] = None


class ServerLogCrawlCoverageEvidence(BaseModel):
    crawl_evidence_available: bool = False
    sitemap_evidence_available: bool = False
    sitemap_urls_with_observed_requests: List[str] = Field(default_factory=list)
    sitemap_urls_not_observed_in_log_window: List[str] = Field(default_factory=list)
    crawled_urls_with_observed_requests: List[str] = Field(default_factory=list)
    crawled_urls_not_observed_in_log_window: List[str] = Field(default_factory=list)
    log_only_urls_not_in_crawl: List[str] = Field(default_factory=list)
    log_urls_not_in_sitemap: List[str] = Field(default_factory=list)
    redirect_alias_requests: List[Dict[str, Any]] = Field(default_factory=list)
    non_canonical_url_requests: List[Dict[str, Any]] = Field(default_factory=list)
    noindex_url_requests: List[Dict[str, Any]] = Field(default_factory=list)
    parameterized_url_requests: List[Dict[str, Any]] = Field(default_factory=list)
    important_page_coverage: List[Dict[str, Any]] = Field(default_factory=list)


class ServerLogFinding(BaseModel):
    finding_id: str
    code: str
    evidence_nature: str  # FACT, OBSERVED_MEASUREMENT, ANALYSIS, UNKNOWN, UNAVAILABLE
    severity: str  # HIGH, MEDIUM, LOW, INFO
    confidence: str  # HIGH, MEDIUM, LOW
    title: str
    description: str
    evidence_source: str = "operator_supplied_server_log"
    observation_window: str = "UNSPECIFIED"
    affected_urls: List[str] = Field(default_factory=list)
    affected_url_group: Optional[str] = None
    request_count: int = 0
    http_response_distribution: Dict[str, int] = Field(default_factory=dict)
    crawler_classification: str = "MIXED"
    verification_state: str = "IDENTITY_UNVERIFIED"
    threshold: Any = None
    observed_value: Any = None
    data_completeness: str = "PARTIAL"
    limitations: List[str] = Field(default_factory=list)
    recommended_action: str = ""


class ServerLogIntelligenceEvidence(BaseModel):
    status: ServerLogStatus = ServerLogStatus.NOT_CONFIGURED
    provenance: str = "server_log_intelligence_analyzer"
    dataset_metadata: ServerLogDatasetMetadata = Field(default_factory=ServerLogDatasetMetadata)
    parse_evidence: ServerLogParseEvidence = Field(default_factory=ServerLogParseEvidence)
    request_summary: ServerLogRequestSummary = Field(default_factory=ServerLogRequestSummary)
    top_requested_urls: List[ServerLogUrlSummary] = Field(default_factory=list)
    top_crawler_urls: List[ServerLogUrlSummary] = Field(default_factory=list)
    error_urls: List[ServerLogUrlSummary] = Field(default_factory=list)
    parameter_explosion_groups: List[Dict[str, Any]] = Field(default_factory=list)
    temporal_summary: ServerLogTemporalSummary = Field(default_factory=ServerLogTemporalSummary)
    crawl_coverage: ServerLogCrawlCoverageEvidence = Field(default_factory=ServerLogCrawlCoverageEvidence)
    formula_definitions: Dict[str, str] = Field(default_factory=dict)
    findings: List[ServerLogFinding] = Field(default_factory=list)
    facts: List[str] = Field(default_factory=list)
    observed_measurements: List[str] = Field(default_factory=list)
    analyses: List[str] = Field(default_factory=list)
    recommendations: List[str] = Field(default_factory=list)
    unknowns: List[str] = Field(default_factory=list)
    unavailable_items: List[str] = Field(default_factory=list)
    limitations: List[str] = Field(default_factory=list)
    expected_format_guide: Optional[str] = None


class EngineResult(BaseModel):
    engine_name: str
    status: str = "success"  # success, error, skipped
    execution_time_sec: float = 0.0
    error_message: Optional[str] = None
    on_page: Optional[OnPageEvidence] = None
    robots: Optional[RobotsEvidence] = None
    schema_data: Optional[SchemaEvidence] = None
    geo_aeo: Optional[GeoAeoEvidence] = None
    trust_stack: Optional[TrustStackResult] = None
    performance: Optional[PerformanceEvidence] = None
    security: Optional[SecurityEvidence] = None
    image_seo: Optional[ImageSEOEvidence] = None
    accessibility: Optional[AccessibilityEvidence] = None
    content: Optional[ContentEvidence] = None
    entity: Optional[EntityEvidence] = None
    internal_link: Optional[InternalLinkEvidence] = None
    search_signal: Optional[SearchSignalEvidence] = None
    topic_intelligence: Optional[PageTopicIntelligence] = None
    query_page: Optional[PageQueryEvidence] = None
    search_intent: Optional[PageIntentEvidence] = None
    cannibalization: Optional[PageCannibalizationEvidence] = None
    cloud_intelligence: Optional[CloudIntelligenceEvidence] = None
    retrieval_readiness: Optional[RetrievalReadinessEvidence] = None
    answerability: Optional[AnswerabilityEvidence] = None
    claim_grounding: Optional[ClaimGroundingEvidence] = None
    schema_validation: Optional[SchemaGraphValidationEvidence] = None
    multimodal_agent: Optional[MultimodalAgentIntelligence] = None
    external_visibility: Optional[ExternalVisibilityEvidence] = None
    host_canonical: Optional[HostCanonicalMatrixEvidence] = None
    meta_consistency: Optional[SiteMetaConsistencyEvidence] = None
    gsc_cannibalization: Optional[GscCannibalizationEvidence] = None
    hreflang_validation: Optional[HreflangValidationEvidence] = None
    crawl_efficiency: Optional[CrawlEfficiencyEvidence] = None
    asset_waste: Optional[AssetWasteEvidence] = None
    server_log: Optional[ServerLogIntelligenceEvidence] = None

    raw_html: Optional[str] = None  # Post-JS rendered HTML from crawl4ai; used by TrustEvaluator and GeoEngine

class ConflictFinding(BaseModel):
    category: str
    feature: str
    description: str
    engine_a_finding: str
    engine_b_finding: str
    interpretation: str
    severity: str  # HIGH, MEDIUM, LOW

class RemediationClassification(str, Enum):
    AUTO_SAFE = "AUTO_SAFE"
    HUMAN_REVIEW = "HUMAN_REVIEW"
    REQUIRES_EXTERNAL_VALIDATION = "REQUIRES_EXTERNAL_VALIDATION"
    NOT_ACTIONABLE = "NOT_ACTIONABLE"

class RemediationRecord(BaseModel):
    remediation_id: str
    finding_id: str
    category: str
    problem: str
    why_it_matters: str
    recommended_action: str
    affected_urls: List[str] = Field(default_factory=list)
    supporting_evidence: Dict[str, Any] = Field(default_factory=dict)
    evidence_provenance: str
    confidence_status: str
    classification: RemediationClassification
    implementation_notes: Optional[str] = None
    limitation_uncertainty: Optional[str] = None

class PrioritizedAction(BaseModel):
    level: str  # CRITICAL, HIGH, MEDIUM, GEO_WIN
    title: str
    finding: str
    rationale: str
    engine_confidence: str
    fix_snippet: Optional[str] = None

class CIPolicyConfig(BaseModel):
    enabled: bool = False
    fail_on_classifications: List[str] = Field(default_factory=list)
    max_remediations: Optional[int] = None

class CIPolicyResult(BaseModel):
    passed: bool = True
    remediation_count: int = 0
    failed_classifications_found: List[str] = Field(default_factory=list)
    failure_reasons: List[str] = Field(default_factory=list)

class ExternalValidationState(str, Enum):
    NOT_REQUESTED = "NOT_REQUESTED"
    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"
    AUTHORIZATION_REQUIRED = "AUTHORIZATION_REQUIRED"
    ERROR = "ERROR"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"

class ExternalIntelligenceObservation(BaseModel):
    provider: str
    observation_id: str
    query: str
    result: Any
    timestamp: str
    provenance: str = "EXTERNAL_OBSERVATION"
    status: ExternalValidationState
    error: Optional[str] = None
    raw_metadata: Optional[Dict[str, Any]] = None

class ExternalIntelligenceResult(BaseModel):
    provider: str
    status: ExternalValidationState
    observations: List[ExternalIntelligenceObservation] = Field(default_factory=list)
    provenance: str = "EXTERNAL_OBSERVATION"
    errors: List[str] = Field(default_factory=list)


class SynthesisReport(BaseModel):
    url: str
    domain: str
    timestamp: str
    overall_health_score: int = 0
    geo_readiness_score: int = 0
    technical_health_score: int = 0
    ci_policy_result: Optional[CIPolicyResult] = None
    trust_score: int = 0
    performance_score: int = 0
    security_score: int = Field(
        default=0,
        description="Deprecated legacy placeholder fixed at 0 per Phase 7 non-numeric security policy; inspect unified_security.overall_status and score_availability_states.",
    )
    image_seo_score: int = Field(
        default=0,
        description="Deprecated legacy placeholder fixed at 0 per Phase 7 non-numeric image policy; inspect unified_image_seo and score_availability_states.",
    )
    accessibility_score: int = Field(
        default=0,
        description="Deprecated legacy placeholder fixed at 0 per Phase 7 non-numeric accessibility policy; inspect unified_accessibility.wcag_aa_status and score_availability_states.",
    )
    keyword_score: int = 0
    site_health_score: int = Field(
        default=0,
        description="Deprecated uncomputed legacy placeholder fixed at 0; overall score is reported in overall_health_score and availability in score_availability_states.",
    )
    score_formula_mode: str = "4_engine"  # "3_engine", "4_engine", "5_engine"
    score_availability_states: Dict[str, str] = Field(default_factory=dict)
    engines_executed: List[str] = Field(default_factory=list)
    conflicts_detected: List[ConflictFinding] = Field(default_factory=list)
    prioritized_actions: List[PrioritizedAction] = Field(default_factory=list)
    remediation_records: List[RemediationRecord] = Field(default_factory=list)
    provenance: List[EvidenceProvenanceTag] = Field(default_factory=list)
    
    external_intelligence: Optional[ExternalIntelligenceResult] = None
    search_console_intelligence: Optional[ExternalIntelligenceResult] = None
    gsc_cannibalization_intelligence: Optional[GscCannibalizationEvidence] = None
    # Unified reconciled states
    unified_on_page: OnPageEvidence = Field(default_factory=OnPageEvidence)
    unified_robots: RobotsEvidence = Field(default_factory=RobotsEvidence)
    unified_schema: SchemaEvidence = Field(default_factory=SchemaEvidence)
    unified_geo: GeoAeoEvidence = Field(default_factory=GeoAeoEvidence)
    unified_trust: TrustStackResult = Field(default_factory=TrustStackResult)
    unified_performance: PerformanceEvidence = Field(default_factory=PerformanceEvidence)
    unified_security: SecurityEvidence = Field(default_factory=SecurityEvidence)
    unified_image_seo: ImageSEOEvidence = Field(default_factory=ImageSEOEvidence)
    unified_accessibility: AccessibilityEvidence = Field(default_factory=AccessibilityEvidence)
    unified_content: ContentEvidence = Field(default_factory=ContentEvidence)
    unified_entity: EntityEvidence = Field(default_factory=EntityEvidence)
    unified_internal_link: InternalLinkEvidence = Field(default_factory=InternalLinkEvidence)
    unified_search_signal: SearchSignalEvidence = Field(default_factory=SearchSignalEvidence)
    unified_topic: PageTopicIntelligence = Field(default_factory=PageTopicIntelligence)
    unified_query_page: PageQueryEvidence = Field(default_factory=PageQueryEvidence)
    unified_search_intent: PageIntentEvidence = Field(default_factory=PageIntentEvidence)
    unified_cannibalization: PageCannibalizationEvidence = Field(default_factory=PageCannibalizationEvidence)
    cloud_intelligence: CloudIntelligenceEvidence = Field(default_factory=CloudIntelligenceEvidence)
    unified_retrieval_readiness: Optional[RetrievalReadinessEvidence] = None
    unified_answerability: Optional[AnswerabilityEvidence] = None
    unified_claim_grounding: Optional[ClaimGroundingEvidence] = None
    unified_schema_validation: Optional[SchemaGraphValidationEvidence] = None
    unified_multimodal_agent: Optional[MultimodalAgentIntelligence] = None
    unified_external_visibility: Optional[ExternalVisibilityEvidence] = None
    unified_host_canonical: Optional[HostCanonicalMatrixEvidence] = None
    unified_meta_consistency: Optional[SiteMetaConsistencyEvidence] = None
    unified_hreflang: Optional[HreflangValidationEvidence] = None
    unified_crawl_efficiency: Optional[CrawlEfficiencyEvidence] = None
    unified_asset_waste: Optional[AssetWasteEvidence] = None
    unified_server_log: Optional[ServerLogIntelligenceEvidence] = None

    site_crawl: Optional[SiteCrawlResult] = None
    
    # Generated fixes
    fixes: Dict[str, str] = Field(default_factory=dict)

class GapAction(BaseModel):
    category: str
    title: str
    rationale: str
    impact_points: int
    priority: str  # HIGH, MEDIUM, LOW
    winning_advantage: str
    remediation_suggestion: str

class GapDelta(BaseModel):
    category: str
    target_a_val: Any
    target_b_val: Any
    winner: str  # url1, url2, or TIE
    impact: str

class ComparisonReport(BaseModel):
    target_a_url: str
    target_b_url: str
    timestamp: str
    target_a_report: SynthesisReport
    target_b_report: SynthesisReport
    winner_url: str
    score_gap: int
    category_deltas: List[GapDelta] = Field(default_factory=list)
    action_plan: List[GapAction] = Field(default_factory=list)
