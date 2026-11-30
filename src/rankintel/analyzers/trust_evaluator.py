"""
Trust Evaluator — Recalibrated 5-Layer E-E-A-T & B2B Trust Signal Aggregation (trust_v2.0_recalibrated).
Evaluates observable technical, B2B identity, social, authoritative-reference, and compliance signals
without additional HTTP requests, keeping observed claims distinct from independent verification.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse
from bs4 import BeautifulSoup

from rankintel.models.schema import (
    AccreditationClaimObservation,
    B2BTrustSignals,
    GeoAeoEvidence,
    GovernmentDomainObservation,
    OnPageEvidence,
    SchemaEvidence,
    SocialIdentityObservation,
    TrustLayerScore,
    TrustStackResult,
)
from rankintel.references.authority_domains import (
    AUTHORITATIVE_DOMAINS,
    AUTHORITATIVE_TLDS,
    SOCIAL_DOMAINS,
)

AUTHORITATIVE_DOMAINS = list(AUTHORITATIVE_DOMAINS)

STATISTICS_PATTERN = re.compile(
    r"\d+[\.,]?\d*\s*(?:%|percent(?:age)?)"
    r"|(?:\d{2,}[\.,]?\d*)\s+(?:study|studies|research|survey|report|data)\b"
    r"|(?:according\s+to\s+(?:(?:a|the)\s+)?(?:study|research|survey|report|source))\b",
    re.IGNORECASE,
)

REFERENCES_HEADING_PATTERNS = [
    "references", "sources", "bibliography", "citations", "further reading", "fonti", "riferimenti"
]

_REGISTRATION_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("CIN", re.compile(r"\bCIN\s*[:#-]?\s*[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}\b", re.I)),
    ("GSTIN", re.compile(r"\bGST(?:IN)?\s*[:#-]?\s*\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b", re.I)),
    ("UDYAM", re.compile(r"\bUDYAM-[A-Z]{2}-\d{2}-\d{7}\b", re.I)),
    ("LLPIN", re.compile(r"\bLLPIN\s*[:#-]?\s*[A-Z]{3}-\d{4}\b", re.I)),
]

_ACCREDITATION_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("ISO/IEC 17025", re.compile(r"ISO\s*/?\s*IEC\s*17025(?::\d{4})?", re.I)),
    ("ISO 9001", re.compile(r"ISO\s*9001(?::\d{4})?", re.I)),
    ("ISO 14001", re.compile(r"ISO\s*14001(?::\d{4})?", re.I)),
    ("ISO 45001", re.compile(r"ISO\s*45001(?::\d{4})?", re.I)),
    ("NABL", re.compile(r"\bNABL\b", re.I)),
    ("BIS / ISI", re.compile(r"\b(?:BIS|ISI\s+Mark|Bureau\s+of\s+Indian\s+Standards)\b", re.I)),
]

_GOV_TLDS = (".gov.in", ".nic.in", ".gov", ".mil", ".edu", ".ac.in", ".edu.in")


def _clean_host(raw_url: str) -> str:
    try:
        host = (urlparse(raw_url).hostname or "").lower().strip(".")
        if host.startswith("www."):
            return host[4:]
        return host
    except Exception:
        return ""


def _filter_external_http_links(
    page_url: str,
    raw_links: List[str],
    soup: Optional[BeautifulSoup],
) -> List[str]:
    """Return deduplicated truly external http(s) URLs whose host differs from page_url."""
    page_base_host = _clean_host(page_url)
    candidates = list(raw_links or [])
    if soup is not None:
        for a in soup.find_all("a", href=True):
            href = str(a.get("href") or "").strip()
            if href.startswith("http://") or href.startswith("https://"):
                candidates.append(href)

    ext: List[str] = []
    seen: Set[str] = set()
    for link in candidates:
        if not isinstance(link, str):
            continue
        s = link.strip()
        if not (s.startswith("http://") or s.startswith("https://")):
            continue
        l_host = _clean_host(s)
        if not l_host or (page_base_host and l_host == page_base_host):
            continue
        if s not in seen:
            seen.add(s)
            ext.append(s)
    return ext


def _match_authoritative_host(hostname: str) -> Optional[str]:
    """Match hostname strictly by domain suffix or authoritative TLD (never naive substring)."""
    if not hostname:
        return None
    for ad in AUTHORITATIVE_DOMAINS:
        ad_l = ad.lower()
        if hostname == ad_l or hostname.endswith("." + ad_l):
            return ad_l
    for tld in AUTHORITATIVE_TLDS:
        tld_l = tld.lower()
        if tld_l != ".org" and (hostname.endswith(tld_l)):
            return tld_l
    return None


def _match_social_platform(url_or_host: str) -> Optional[str]:
    host = _clean_host(url_or_host)
    if not host:
        return None
    for s_dom in SOCIAL_DOMAINS:
        s_l = s_dom.lower()
        if host == s_l or host.endswith("." + s_l):
            return s_l
    return None


class TrustEvaluator:
    """
    Evaluates recalibrated 5-layer trust stack and B2B E-E-A-T credibility signals.

    Ruleset: trust_v2.0_recalibrated
    Weights:
      - identity (Entity & First-Party Business Identity): 30% (up from 20%)
      - technical (Technical & Infrastructure Trust): 25% (up from 20%)
      - consistency (Consistency & Compliance Trust): 25% (up from 20%)
      - academic (Authoritative References & Evidence Density): 12% (down from 20%)
      - social (Declared Social & Reputation Signals): 8% (down from 20%)
    """

    RULESET_VERSION = "trust_v2.0_recalibrated"
    LAYER_WEIGHTS: Dict[str, float] = {
        "technical": 0.25,
        "identity": 0.30,
        "consistency": 0.25,
        "academic": 0.12,
        "social": 0.08,
    }

    @classmethod
    def evaluate(
        cls,
        url: str,
        on_page: OnPageEvidence,
        schema: SchemaEvidence,
        geo: Optional[GeoAeoEvidence] = None,
        raw_html: Optional[str] = None,
        html_soup: Optional[BeautifulSoup] = None,  # kept for backward compatibility
    ) -> TrustStackResult:
        soup: Optional[BeautifulSoup] = None
        if raw_html:
            soup = BeautifulSoup(raw_html, "html.parser")
        elif html_soup is not None:
            soup = html_soup

        visible_text = cls._extract_visible_text(soup)
        truly_external_links = _filter_external_http_links(url, on_page.external_links, soup)

        b2b_signals = cls._extract_b2b_trust_signals(url, on_page, schema, soup, visible_text)
        gov_obs = cls._inspect_government_domains(truly_external_links)
        social_obs = cls._collect_social_observations(schema, truly_external_links)
        accred_obs = cls._inspect_accreditation_claims(visible_text)

        layers: Dict[str, TrustLayerScore] = {}
        layers["technical"] = cls._evaluate_technical_trust(url, on_page.response_headers)
        layers["identity"] = cls._evaluate_identity_trust(url, on_page, schema, soup, b2b_signals)
        layers["social"] = cls._evaluate_social_trust(schema, truly_external_links, soup, social_obs)
        layers["academic"] = cls._evaluate_academic_trust(
            on_page, geo, soup, truly_external_links, gov_obs, visible_text
        )
        layers["consistency"] = cls._evaluate_consistency_trust(on_page, schema, soup)

        raw_score = sum(layer.score for layer in layers.values())
        overall_score = int(
            round(
                sum(
                    (layers[k].score / float(layers[k].max_score or 5)) * (w * 100.0)
                    for k, w in cls.LAYER_WEIGHTS.items()
                )
            )
        )

        if overall_score >= 80:
            grade = "A"
        elif overall_score >= 65:
            grade = "B"
        elif overall_score >= 50:
            grade = "C"
        elif overall_score >= 35:
            grade = "D"
        else:
            grade = "F"

        summary = (
            f"Trust Grade: {grade} ({overall_score}/100, Raw {raw_score}/25, Ruleset {cls.RULESET_VERSION}). "
            f"Strongest layer: {max(layers.values(), key=lambda l: l.score).label}. "
            f"Weakest layer: {min(layers.values(), key=lambda l: l.score).label}."
        )

        calibration_notes = [
            "Ruleset trust_v2.0_recalibrated weights first-party Identity (30%), Technical Security (25%), and Compliance Consistency (25%) above Academic/Citation signals (12%) and unverified Social links (8%).",
            "B2B business contact/operating-centre evidence satisfies first-party identity alongside author attribution.",
            "External links are strictly filtered by scheme and non-self hostname to prevent internal links from inflating citation counts.",
            "Social sameAs/profile links and accreditation mentions are classified strictly as unverified declared signals/claims.",
        ]
        limitations = [
            "Automated DOM/schema inspection observes website-declared trust signals only; it does not independently verify corporate registration, social account ownership, or active accreditation certificates.",
            "External links to .gov/.gov.in or standards bodies indicate outbound references only, never government ownership or endorsement.",
        ]

        return TrustStackResult(
            overall_score=overall_score,
            raw_score=raw_score,
            grade=grade,
            ruleset_version=cls.RULESET_VERSION,
            layer_weights=dict(cls.LAYER_WEIGHTS),
            layers=layers,
            summary=summary,
            b2b_trust_signals=b2b_signals,
            government_domain_observations=gov_obs,
            social_identity_observations=social_obs,
            accreditation_claim_observations=accred_obs,
            calibration_notes=calibration_notes,
            limitations=limitations,
        )

    @staticmethod
    def _extract_visible_text(soup: Optional[BeautifulSoup]) -> str:
        if soup is None:
            return ""
        clone = BeautifulSoup(str(soup), "html.parser")
        for tag in clone(["script", "style", "noscript"]):
            tag.extract()
        body = clone.body or clone
        return re.sub(r"\s+", " ", body.get_text(separator=" ", strip=True))

    @classmethod
    def _extract_b2b_trust_signals(
        cls,
        url: str,
        on_page: OnPageEvidence,
        schema: SchemaEvidence,
        soup: Optional[BeautifulSoup],
        visible_text: str,
    ) -> B2BTrustSignals:
        has_org = schema.has_organization or any(
            o in t for t in schema.detected_types for o in ("Organization", "Corporation", "LocalBusiness", "ProfessionalService")
        )
        has_service_or_lb = any(
            o in t for t in schema.detected_types for o in ("LocalBusiness", "ProfessionalService", "Service", "OfferCatalog")
        )

        has_phone = False
        has_email = False
        has_address = False
        reg_ids: List[str] = []
        cap_signals: List[str] = []
        role_signals: List[str] = []

        if soup is not None:
            if soup.find("a", href=re.compile(r"^tel:", re.I)):
                has_phone = True
            if soup.find("a", href=re.compile(r"^mailto:", re.I)):
                has_email = True
            raw_str = str(soup)
            if any(k in raw_str for k in ('"PostalAddress"', '"streetAddress"', '"GeoCoordinates"')):
                has_address = True
            if '"telephone"' in raw_str:
                has_phone = True
            if '"email"' in raw_str:
                has_email = True
            if '"OpeningHoursSpecification"' in raw_str:
                cap_signals.append("Operating hours declared in structured data")

        if visible_text:
            if not has_phone and re.search(r"(?:\+91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}|\b\d{3,4}[-\s]\d{6,8}\b", visible_text):
                has_phone = True
            if not has_email and re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", visible_text):
                has_email = True
            if not has_address and re.search(
                r"\b(?:plot\s*no|floor|industrial\s+(?:area|estate)|pin\s*code|nagpur|raipur|delhi|mumbai|road|nagar)\b",
                visible_text,
                re.I,
            ):
                has_address = True

            for label, pat in _REGISTRATION_PATTERNS:
                for m in pat.findall(visible_text):
                    entry = f"{label}: {m} (observed claim; unverified)"
                    if entry not in reg_ids:
                        reg_ids.append(entry)

            low = visible_text.lower()
            if any(k in low for k in ("operating centre", "operating center", "laboratory", "calibration lab", "testing lab")):
                cap_signals.append("Physical laboratory/operating-centre capability described")
            if any(k in low for k in ("consultancy", "consulting", "advisory", "compliance division")):
                role_signals.append("Consultancy/advisory role explicitly identified")
            if any(k in low for k in ("third-party", "partner lab", "accredited partner", "external lab")):
                role_signals.append("Third-party laboratory/provider boundary stated")
            if any(k in low for k in ("bureau of indian standards", "certification body", "certification authority")):
                role_signals.append("Certification authority referenced distinctly")

        all_links = (on_page.internal_links or []) + (on_page.external_links or [])
        if any(any(p in l.lower() for p in ("quality-policy", "trust-evidence", "accreditation-standards")) for l in all_links):
            cap_signals.append("Dedicated quality/trust/standards posture page linked")

        # Detect potential role conflation if claiming to directly act as a certification/accreditation authority
        # (unless negated, e.g. "not a government certification authority")
        role_conflation = False
        if visible_text:
            positive_claim = re.search(
                r"\b(?:we\s+are|are\s+an?|act\s+as)\s+(?:the\s+|an?\s+)?(?:official\s+)?(?:(?:bis|iso|nabl|accredited|government)\s+){0,3}(?:certification\s+body|accreditation\s+body|regulatory\s+authority)\b",
                visible_text,
                re.I,
            )
            negated_disclaimer = re.search(
                r"\bnot\s+(?:a|an|the)\s+(?:government\s+)?(?:certification\s+(?:body|authority)|accreditation\s+body)\b",
                visible_text,
                re.I,
            )
            if positive_claim and not negated_disclaimer:
                role_conflation = True
            elif visible_text and re.search(
                r"\bconsultancy\b.{0,120}\bcertification\s+body\b",
                visible_text,
                re.I | re.S,
            ) and not negated_disclaimer:
                role_conflation = True

        return B2BTrustSignals(
            organization_schema_present=has_org,
            service_or_local_business_schema_present=has_service_or_lb,
            contact_phone_observed=has_phone,
            contact_email_observed=has_email,
            physical_address_or_centre_observed=has_address,
            registration_identifiers_observed=reg_ids[:10],
            operating_capability_signals=cap_signals,
            role_separation_signals=role_signals,
            role_conflation_risk=role_conflation,
            verification_status="OBSERVED_WEBSITE_SIGNALS_UNVERIFIED",
        )

    @staticmethod
    def _inspect_government_domains(external_http_links: List[str]) -> List[GovernmentDomainObservation]:
        observations: List[GovernmentDomainObservation] = []
        seen_hosts: Set[str] = set()
        for link in external_http_links:
            host = _clean_host(link)
            if not host or host in seen_hosts:
                continue
            matched = _match_authoritative_host(host)
            if matched and (
                any(host.endswith(gt) for gt in _GOV_TLDS)
                or matched in ("bis.gov.in", "iso.org", "who.int", "cdc.gov")
            ):
                seen_hosts.add(host)
                observations.append(
                    GovernmentDomainObservation(
                        url=link,
                        hostname=host,
                        matched_rule=matched,
                        relationship="EXTERNAL_REFERENCE_ONLY",
                    )
                )
        return observations

    @staticmethod
    def _collect_social_observations(
        schema: SchemaEvidence,
        external_http_links: List[str],
    ) -> List[SocialIdentityObservation]:
        obs: List[SocialIdentityObservation] = []
        seen: Set[Tuple[str, str]] = set()
        for u in schema.sameas_urls or []:
            plat = _match_social_platform(u) or _clean_host(u) or "other"
            key = (u, "schema_sameas")
            if key not in seen:
                seen.add(key)
                obs.append(SocialIdentityObservation(url=u, platform=plat, source="schema_sameas"))
        for u in external_http_links:
            plat = _match_social_platform(u)
            if plat:
                key = (u, "dom_link")
                if key not in seen:
                    seen.add(key)
                    obs.append(SocialIdentityObservation(url=u, platform=plat, source="dom_link"))
        return obs[:20]

    @staticmethod
    def _inspect_accreditation_claims(visible_text: str) -> List[AccreditationClaimObservation]:
        if not visible_text:
            return []
        claims: List[AccreditationClaimObservation] = []
        seen_pairs: Set[Tuple[str, str]] = set()
        for std_name, pat in _ACCREDITATION_PATTERNS:
            for m in pat.finditer(visible_text):
                start = max(0, m.start() - 80)
                end = min(len(visible_text), m.end() + 80)
                snippet = visible_text[start:end].strip()
                low = snippet.lower()
                if any(k in low for k in ("third-party", "partner lab", "accredited lab", "through nabl")):
                    role = "THIRD_PARTY_PROVIDER_CONTEXT"
                elif any(k in low for k in ("consultancy", "consulting", "advisory", "documentation", "assistance", "certification support")):
                    role = "CONSULTANCY_SERVICE_CONTEXT"
                elif any(k in low for k in ("bureau of indian standards", "regulatory", "authority", "standard body")):
                    role = "CERTIFICATION_AUTHORITY_REFERENCE"
                elif any(k in low for k in ("calibration", "testing", "laboratory", "scope", "in-house")):
                    role = "LABORATORY_CAPABILITY_CLAIM"
                else:
                    role = "GENERAL_MENTION"
                key = (std_name, role)
                if key not in seen_pairs:
                    seen_pairs.add(key)
                    claims.append(
                        AccreditationClaimObservation(
                            claim_text=snippet,
                            standard_or_body=std_name,
                            context_role=role,
                            verification_status="OBSERVED_CLAIM_UNVERIFIED",
                        )
                    )
        return claims[:15]

    @classmethod
    def _evaluate_technical_trust(cls, url: str, headers: Dict[str, str]) -> TrustLayerScore:
        score = 0
        found = []
        missing = []
        lower_headers = {k.lower(): v for k, v in headers.items()}

        if url.lower().startswith("https://"):
            score += 2
            found.append("HTTPS Protocol Active (+2)")
        else:
            missing.append("HTTPS Not Enabled (Insecure HTTP)")

        if "strict-transport-security" in lower_headers:
            score += 1
            found.append("Strict-Transport-Security (HSTS)")
        else:
            missing.append("HSTS Header Missing")

        if "content-security-policy" in lower_headers:
            score += 1
            found.append("Content-Security-Policy (CSP)")
        else:
            missing.append("Content-Security-Policy Header Missing")

        csp_val = lower_headers.get("content-security-policy", "")
        if "x-frame-options" in lower_headers or "frame-ancestors" in csp_val.lower():
            score += 1
            found.append("Clickjacking Protection (X-Frame-Options/frame-ancestors)")
        else:
            missing.append("X-Frame-Options Header Missing")

        return TrustLayerScore(
            name="technical",
            label="Technical & Infrastructure Trust",
            score=min(score, 5),
            max_score=5,
            signals_found=found,
            signals_missing=missing,
        )

    @classmethod
    def _evaluate_identity_trust(
        cls,
        url: str,
        on_page: OnPageEvidence,
        schema: SchemaEvidence,
        soup: Optional[BeautifulSoup],
        b2b_signals: B2BTrustSignals,
    ) -> TrustLayerScore:
        score = 0
        found = []
        missing = []

        # 1. Organization Schema (+1)
        if b2b_signals.organization_schema_present:
            score += 1
            found.append("Organization / LocalBusiness Structured Data")
        else:
            missing.append("No Organization/Business Schema in JSON-LD")

        # 2. First-Party Business Contact / Operating-Centre Details OR Author/Person Attribution (+1)
        has_author = schema.has_author or any("Person" in t or "Author" in t for t in schema.detected_types)
        if not has_author and soup:
            author_meta = soup.find("meta", attrs={"name": re.compile(r"author", re.I)})
            if author_meta and author_meta.get("content"):
                has_author = True
        has_b2b_contact_or_centre = (
            b2b_signals.physical_address_or_centre_observed
            and (b2b_signals.contact_phone_observed or b2b_signals.contact_email_observed)
        )
        if has_b2b_contact_or_centre:
            score += 1
            found.append("First-Party Contact & Physical Operating-Centre Details (declared; unverified)")
        elif has_author:
            score += 1
            found.append("Identified Author / Person Entity")
        elif b2b_signals.contact_phone_observed or b2b_signals.contact_email_observed:
            missing.append("Direct phone/email observed, but physical operating-centre address and author entity were not clearly detected")
        else:
            missing.append("No Physical Operating-Centre, Business Contact, or Author Attribution Detected")

        # 3. About / Company / Trust-Evidence page link (+1)
        all_links = (on_page.internal_links or []) + (on_page.external_links or [])
        has_about = any(
            re.search(r"/(about|chi-siamo|who-we-are|company|trust-evidence)", link.lower())
            for link in all_links
        )
        if not has_about and soup:
            has_about = bool(soup.find("a", href=re.compile(r"(about|company|chi-siamo|trust-evidence)", re.I)))

        if has_about:
            score += 1
            found.append("About / Company Information Page Link")
        else:
            missing.append("No Clear 'About' Page Link Found")

        # 4. Contact page link (+1)
        has_contact = any(re.search(r"/(contact|contatti|support|help)", link.lower()) for link in all_links)
        if not has_contact and soup:
            has_contact = bool(soup.find("a", href=re.compile(r"(contact|contatti|support)", re.I)))

        if has_contact:
            score += 1
            found.append("Contact / Support Page Link")
        else:
            missing.append("No Contact Page Link Found")

        # 5. Brand consistency (+1) & first-party government domain context note (non-scoring contextual observation)
        title = on_page.title.lower()
        h1s = " ".join(on_page.h1_text).lower()
        parsed = urlparse(url)
        clean_host = _clean_host(url)
        if clean_host and any(clean_host.endswith(gt) for gt in _GOV_TLDS):
            found.append(f"First-Party Government Domain Observed ({clean_host}; subject to DNS/registry ownership context)")
        brand_hint = parsed.netloc.split(".")[0].lower()
        if brand_hint == "www" and len(parsed.netloc.split(".")) > 1:
            brand_hint = parsed.netloc.split(".")[1].lower()

        if (brand_hint and brand_hint in title) or (on_page.h1_text and any(word in h1s for word in title.split()[:2])):
            score += 1
            found.append("Consistent Brand Identity across Title/H1")
        else:
            missing.append("Weak or Inconsistent Brand Signature")

        return TrustLayerScore(
            name="identity",
            label="Entity & Identity Trust",
            score=min(score, 5),
            max_score=5,
            signals_found=found,
            signals_missing=missing,
        )

    @classmethod
    def _evaluate_social_trust(
        cls,
        schema: SchemaEvidence,
        truly_external_links: List[str],
        soup: Optional[BeautifulSoup],
        social_obs: List[SocialIdentityObservation],
    ) -> TrustLayerScore:
        score = 0
        found = []
        missing = []

        sameas_urls = list(schema.sameas_urls or [])
        # 1. Declared sameAs in Schema (+1)
        if sameas_urls:
            score += 1
            found.append(f"Declared sameAs Profile Links ({len(sameas_urls)} linked; unverified)")
        else:
            missing.append("No sameAs Links in Schema.org")

        # 2. Multiple distinct sameAs profile hosts (3+) (+1) — explicitly NOT claimed as verified ownership
        distinct_sameas_hosts = {_clean_host(u) for u in sameas_urls if _clean_host(u)}
        if len(distinct_sameas_hosts) >= 3:
            score += 1
            found.append(f"Multiple Declared sameAs Hosts ({len(distinct_sameas_hosts)} distinct domains; unverified)")
        else:
            missing.append("Fewer than 3 declared sameAs profile domains")

        # 3. Social Media Links in DOM (+1)
        detected_social = sorted({o.platform for o in social_obs if o.source == "dom_link"})
        if detected_social:
            score += 1
            found.append(f"Linked Social Profiles ({', '.join(detected_social[:3])}; ownership unverified)")
        else:
            missing.append("No Outbound Social Media Profile Links")

        # 4. Reviews / Testimonials (+1)
        has_reviews = any("Review" in t or "AggregateRating" in t for t in schema.detected_types)
        if not has_reviews and soup:
            if soup.find(attrs={"class": re.compile(r"(review|testimonial|testimony)", re.I)}):
                has_reviews = True
            elif soup.find(attrs={"itemprop": "review"}):
                has_reviews = True

        if has_reviews:
            score += 1
            found.append("Customer Reviews / Testimonials Markup Detected (unverified)")
        else:
            missing.append("No Reviews or Testimonials Detected")

        # 5. Knowledge Graph Anchor (Wikipedia/Wikidata) (+1)
        has_kg = any(
            _clean_host(u) in ("wikipedia.org", "wikidata.org") or _clean_host(u).endswith(".wikipedia.org")
            for u in sameas_urls + truly_external_links
        )
        if has_kg:
            score += 1
            found.append("Knowledge Graph Anchor (Wikipedia/Wikidata link)")
        else:
            missing.append("No Knowledge Graph Pillar Link (Wikidata/Wikipedia)")

        return TrustLayerScore(
            name="social",
            label="Social Proof & Reputation Trust (Low Weight)",
            score=min(score, 5),
            max_score=5,
            signals_found=found,
            signals_missing=missing,
        )

    @classmethod
    def _evaluate_academic_trust(
        cls,
        on_page: OnPageEvidence,
        geo: Optional[GeoAeoEvidence],
        soup: Optional[BeautifulSoup],
        truly_external_links: List[str],
        gov_obs: List[GovernmentDomainObservation],
        visible_text: str,
    ) -> TrustLayerScore:
        score = 0
        found = []
        missing = []

        # 1. Quantitative data & statistics (+1) — fix bug where 0.0 stats was labeled "Data-Rich Content"
        stat_density = geo.statistical_density_per_1000 if geo else 0.0
        if stat_density >= 5.0:
            score += 1
            found.append(f"Data-Rich Content ({stat_density:.1f} stats per 1,000 words)")
        else:
            missing.append("Sparse Quantitative Data / Statistics")

        # 2. Truly External Non-Social Sources (+1)
        non_social_ext = [l for l in truly_external_links if _match_social_platform(l) is None]
        if len(non_social_ext) >= 2:
            score += 1
            found.append(f"External Non-Social Citations ({len(non_social_ext)} external http(s) links)")
        else:
            missing.append("Few or No External Non-Social Citations")

        # 3. Authoritative Domain References (.gov, .gov.in, .edu, doi, iso.org) (+1)
        auth_rules_matched = sorted({g.matched_rule for g in gov_obs})
        for l in non_social_ext:
            m = _match_authoritative_host(_clean_host(l))
            if m and m not in auth_rules_matched:
                auth_rules_matched.append(m)

        if auth_rules_matched or (geo and geo.authoritative_citations_count > 0):
            score += 1
            label = ", ".join(auth_rules_matched[:2]) or "Academic/Gov"
            found.append(f"Authoritative External References ({label}; outbound citation only, not endorsement)")
        else:
            missing.append("No Outbound Links to Recognized Authoritative Sources (.gov, .edu, DOI, PubMed)")

        # 4. References / Bibliography Section (+1)
        has_ref = False
        all_headings = on_page.h2_text + on_page.h3_text
        if any(any(ref in h.lower() for ref in REFERENCES_HEADING_PATTERNS) for h in all_headings):
            has_ref = True
        elif soup:
            for tag in soup.find_all(["h2", "h3", "h4"]):
                if any(p in tag.get_text().lower() for p in REFERENCES_HEADING_PATTERNS):
                    has_ref = True
                    break

        if has_ref:
            score += 1
            found.append("Dedicated Sources / References Section")
        else:
            missing.append("No Dedicated References or Sources Section")

        # 5. Formal Statistical Patterns (+1)
        stats_matches = len(STATISTICS_PATTERN.findall(visible_text)) if visible_text else 0
        if stats_matches >= 3:
            score += 1
            found.append(f"Statistical Evidence Patterns ({stats_matches} research/metric instances)")
        else:
            missing.append("Few Formal Statistical Patterns (Percentages / Research Citations)")

        return TrustLayerScore(
            name="academic",
            label="Authoritative References & Evidence Density",
            score=min(score, 5),
            max_score=5,
            signals_found=found,
            signals_missing=missing,
        )

    @classmethod
    def _evaluate_consistency_trust(
        cls,
        on_page: OnPageEvidence,
        schema: SchemaEvidence,
        soup: Optional[BeautifulSoup],
    ) -> TrustLayerScore:
        score = 0
        found = []
        missing = []

        all_links = (on_page.internal_links or []) + (on_page.external_links or [])

        # 1. Privacy Policy (+1)
        has_privacy = any("privacy" in l.lower() or "politica-privacy" in l.lower() for l in all_links)
        if not has_privacy and soup:
            if soup.find("a", href=re.compile(r"privacy", re.I)):
                has_privacy = True
        if has_privacy:
            score += 1
            found.append("Privacy Policy Documented")
        else:
            missing.append("No Privacy Policy Link Detected")

        # 2. Terms of Service / Terms of Use (+1)
        has_terms = any(re.search(r"(terms|conditions|termini)", l.lower()) for l in all_links)
        if not has_terms and soup:
            if soup.find("a", href=re.compile(r"(terms|conditions)", re.I)):
                has_terms = True
        if has_terms:
            score += 1
            found.append("Terms of Service / Terms of Use Documented")
        else:
            missing.append("No Terms of Service Link Detected")

        # 3. Copyright / Current Notice (+1)
        has_copyright = False
        if soup and soup.body:
            body_text = soup.body.get_text()
            if re.search(r"(©|copyright|\(c\))\s*(?:20\d\d)", body_text, re.I):
                has_copyright = True
        if has_copyright:
            score += 1
            found.append("Dated Copyright Notice")
        else:
            missing.append("Missing or Undated Copyright Notice")

        # 4. Canonical consistency (+1)
        if on_page.canonical_url:
            score += 1
            found.append(f"Canonical URL Explicit ({on_page.canonical_url[:40]}...)")
        else:
            missing.append("Missing Canonical Tag")

        # 5. Freshness / Schema Dates (+1)
        has_dates = False
        if soup:
            if soup.find("time") or soup.find(attrs={"property": re.compile(r"date", re.I)}):
                has_dates = True
        if has_dates:
            score += 1
            found.append("Machine-Readable Timestamp / Freshness Signal")
        else:
            missing.append("No Machine-Readable Publication/Modification Timestamps")

        return TrustLayerScore(
            name="consistency",
            label="Consistency & Compliance Trust",
            score=min(score, 5),
            max_score=5,
            signals_found=found,
            signals_missing=missing,
        )
