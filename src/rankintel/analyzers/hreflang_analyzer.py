"""
Hreflang Validation Engine (Milestone 6).

Deterministic validation of multilingual and multiregional alternate-page relationships
across HTML <head>, HTTP Link headers, and XML sitemap xhtml:link annotations.

Zero redundant HTTP requests. Strictly read-only and advisory.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from rankintel.analyzers.indexability_engine import IndexabilityEngine
from rankintel.crawler.normalizer import UrlNormalizer
from rankintel.models.schema import (
    CrawlRecord,
    CrawlStatus,
    HreflangAlternateTarget,
    HreflangAnnotation,
    HreflangClusterClassification,
    HreflangClusterEvidence,
    HreflangFinding,
    HreflangFindingCode,
    HreflangPageEvidence,
    HreflangPairwiseLinkStatus,
    HreflangSourceMethod,
    HreflangValidationEvidence,
    HreflangValidationStatus,
    OnPageEvidence,
    SiteCrawlResult,
    SitemapUrlRecord,
)

# Official ISO 639-1 two-letter language codes (183 codes)
ISO_639_1_CODES: Set[str] = {
    "aa", "ab", "ae", "af", "ak", "am", "an", "ar", "as", "av", "ay", "az",
    "ba", "be", "bg", "bi", "bm", "bn", "bo", "br", "bs",
    "ca", "ce", "ch", "co", "cr", "cs", "cu", "cv", "cy",
    "da", "de", "dv", "dz",
    "ee", "el", "en", "eo", "es", "et", "eu",
    "fa", "ff", "fi", "fj", "fo", "fr", "fy",
    "ga", "gd", "gl", "gn", "gu", "gv",
    "ha", "he", "hi", "ho", "hr", "ht", "hu", "hy", "hz",
    "ia", "id", "ie", "ig", "ii", "ik", "io", "is", "it", "iu",
    "ja", "jv",
    "ka", "kg", "ki", "kj", "kk", "kl", "km", "kn", "ko", "kr", "ks", "ku", "kv", "kw", "ky",
    "la", "lb", "lg", "li", "ln", "lo", "lt", "lu", "lv",
    "mg", "mh", "mi", "mk", "ml", "mn", "mr", "ms", "mt", "my",
    "na", "nb", "nd", "ne", "ng", "nl", "nn", "no", "nr", "nv", "ny",
    "oc", "oj", "om", "or", "os",
    "pa", "pi", "pl", "ps", "pt",
    "qu",
    "rm", "rn", "ro", "ru", "rw",
    "sa", "sc", "sd", "se", "sg", "si", "sk", "sl", "sm", "sn", "so", "sq", "sr", "ss", "st", "su", "sv", "sw",
    "ta", "te", "tg", "th", "ti", "tk", "tl", "tn", "to", "tr", "ts", "tt", "tw", "ty",
    "ug", "uk", "ur", "uz",
    "ve", "vi", "vo",
    "wa", "wo",
    "xh",
    "yi", "yo",
    "za", "zh", "zu",
    # Legacy ISO 639-1 aliases occasionally recognized in web systems
    "iw", "in", "ji",
}

# Official ISO 3166-1 Alpha-2 country/region codes (249 assigned codes; note 'GB' is valid, 'UK' is invalid)
ISO_3166_1_ALPHA2_CODES: Set[str] = {
    "AD", "AE", "AF", "AG", "AI", "AL", "AM", "AO", "AQ", "AR", "AS", "AT", "AU", "AW", "AX", "AZ",
    "BA", "BB", "BD", "BE", "BF", "BG", "BH", "BI", "BJ", "BL", "BM", "BN", "BO", "BQ", "BR", "BS", "BT", "BV", "BW", "BY", "BZ",
    "CA", "CC", "CD", "CF", "CG", "CH", "CI", "CK", "CL", "CM", "CN", "CO", "CR", "CU", "CV", "CW", "CX", "CY", "CZ",
    "DE", "DJ", "DK", "DM", "DO", "DZ",
    "EC", "EE", "EG", "EH", "ER", "ES", "ET",
    "FI", "FJ", "FK", "FM", "FO", "FR",
    "GA", "GB", "GD", "GE", "GF", "GG", "GH", "GI", "GL", "GM", "GN", "GP", "GQ", "GR", "GS", "GT", "GU", "GW", "GY",
    "HK", "HM", "HN", "HR", "HT", "HU",
    "ID", "IE", "IL", "IM", "IN", "IO", "IQ", "IR", "IS", "IT",
    "JE", "JM", "JO", "JP",
    "KE", "KG", "KH", "KI", "KM", "KN", "KP", "KR", "KW", "KY", "KZ",
    "LA", "LB", "LC", "LI", "LK", "LR", "LS", "LT", "LU", "LV", "LY",
    "MA", "MC", "MD", "ME", "MF", "MG", "MH", "MK", "ML", "MM", "MN", "MO", "MP", "MQ", "MR", "MS", "MT", "MU", "MV", "MW", "MX", "MY", "MZ",
    "NA", "NC", "NE", "NF", "NG", "NI", "NL", "NO", "NP", "NR", "NU", "NZ",
    "OM",
    "PA", "PE", "PF", "PG", "PH", "PK", "PL", "PM", "PN", "PR", "PS", "PT", "PW", "PY",
    "QA",
    "RE", "RO", "RS", "RU", "RW",
    "SA", "SB", "SC", "SD", "SE", "SG", "SH", "SI", "SJ", "SK", "SL", "SM", "SN", "SO", "SR", "SS", "ST", "SV", "SX", "SY", "SZ",
    "TC", "TD", "TF", "TG", "TH", "TJ", "TK", "TL", "TM", "TN", "TO", "TR", "TT", "TV", "TW", "TZ",
    "UA", "UG", "UM", "US", "UY", "UZ",
    "VA", "VC", "VE", "VG", "VI", "VN", "VU",
    "WF", "WS",
    "YE", "YT",
    "ZA", "ZM", "ZW",
}

_SUPPORTED_SCRIPT_COMBINATIONS: Dict[str, Set[str]] = {
    "zh": {"Hans", "Hant"},
    "sr": {"Latn", "Cyrl"},
    "uz": {"Latn", "Cyrl"},
    "az": {"Latn", "Cyrl"},
    "bs": {"Latn", "Cyrl"},
}


def validate_hreflang_code(raw_code: str) -> Tuple[bool, str, Optional[str], Optional[str], bool, Optional[HreflangFindingCode], Optional[str]]:
    """
    Validate a raw hreflang tag value against Google's supported format:
    ISO 639-1 language, optional ISO 3166-1 Alpha-2 region (or supported script), or 'x-default'.

    Returns:
        (is_valid, normalized_code, language_code, region_code, is_x_default, error_code, error_message)
    """
    if raw_code is None:
        return False, "", None, None, False, HreflangFindingCode.MALFORMED_LOCALE_SYNTAX, "Missing hreflang attribute value."

    trimmed = raw_code.strip()
    if not trimmed:
        return False, "", None, None, False, HreflangFindingCode.MALFORMED_LOCALE_SYNTAX, "Empty hreflang attribute value."

    lower = trimmed.lower()
    if lower == "x-default":
        return True, "x-default", None, None, True, None, None

    if "x-default" in lower or "x_default" in lower:
        return (
            False,
            lower,
            None,
            None,
            True,
            HreflangFindingCode.INVALID_X_DEFAULT,
            f"Invalid x-default hreflang syntax '{raw_code}'. Only exact 'x-default' is permitted.",
        )

    if "_" in trimmed or any(ch.isspace() for ch in trimmed):
        return (
            False,
            trimmed,
            None,
            None,
            False,
            HreflangFindingCode.MALFORMED_LOCALE_SYNTAX,
            f"Malformed separator in hreflang '{raw_code}'. Use a hyphen '-' (e.g. 'en-IN'), not underscores or spaces.",
        )

    if trimmed.startswith("-") or trimmed.endswith("-") or "--" in trimmed:
        return (
            False,
            trimmed,
            None,
            None,
            False,
            HreflangFindingCode.MALFORMED_LOCALE_SYNTAX,
            f"Malformed hyphen placement in hreflang '{raw_code}' (missing language or region subtag).",
        )

    parts = trimmed.split("-")
    if len(parts) == 1:
        lang = parts[0].lower()
        if not (len(lang) == 2 and lang.isascii() and lang.isalpha()):
            return (
                False,
                lang,
                None,
                None,
                False,
                HreflangFindingCode.INVALID_LANGUAGE_CODE,
                f"Invalid language code '{raw_code}'. Expected 2-letter ISO 639-1 language code.",
            )
        if lang not in ISO_639_1_CODES:
            hint = " (looks like a region/country code without a language code)" if lang.upper() in ISO_3166_1_ALPHA2_CODES else ""
            return (
                False,
                lang,
                lang,
                None,
                False,
                HreflangFindingCode.INVALID_LANGUAGE_CODE,
                f"Unsupported ISO 639-1 language code '{raw_code}'{hint}.",
            )
        return True, lang, lang, None, False, None, None

    if len(parts) == 2:
        lang = parts[0].lower()
        second = parts[1]
        if not (len(lang) == 2 and lang.isascii() and lang.isalpha() and lang in ISO_639_1_CODES):
            return (
                False,
                f"{lang}-{second}",
                lang,
                second.upper(),
                False,
                HreflangFindingCode.INVALID_LANGUAGE_CODE,
                f"Invalid ISO 639-1 language code '{parts[0]}' in '{raw_code}'.",
            )

        # Check script subtag (e.g. zh-Hans, zh-Hant)
        if len(second) == 4 and second.isascii() and second.isalpha():
            script = second.title()
            if script in _SUPPORTED_SCRIPT_COMBINATIONS.get(lang, set()):
                return True, f"{lang}-{script}", lang, None, False, None, None
            return (
                False,
                f"{lang}-{script}",
                lang,
                None,
                False,
                HreflangFindingCode.INVALID_REGION_CODE,
                f"Unsupported language-script combination '{raw_code}'.",
            )

        reg = second.upper()
        if not (len(reg) == 2 and reg.isascii() and reg.isalpha()):
            return (
                False,
                f"{lang}-{reg}",
                lang,
                reg,
                False,
                HreflangFindingCode.INVALID_REGION_CODE,
                f"Invalid region code '{parts[1]}' in '{raw_code}'. Expected 2-letter ISO 3166-1 Alpha-2 code.",
            )
        if reg not in ISO_3166_1_ALPHA2_CODES:
            extra = " Use 'GB' instead of 'UK' per ISO 3166-1 Alpha-2." if reg == "UK" else ""
            return (
                False,
                f"{lang}-{reg}",
                lang,
                reg,
                False,
                HreflangFindingCode.INVALID_REGION_CODE,
                f"Invalid ISO 3166-1 Alpha-2 region code '{parts[1]}' in '{raw_code}'.{extra}",
            )
        return True, f"{lang}-{reg}", lang, reg, False, None, None

    if len(parts) == 3:
        lang = parts[0].lower()
        script = parts[1].title()
        reg = parts[2].upper()
        if (
            lang in _SUPPORTED_SCRIPT_COMBINATIONS
            and script in _SUPPORTED_SCRIPT_COMBINATIONS[lang]
            and len(reg) == 2
            and reg in ISO_3166_1_ALPHA2_CODES
        ):
            return True, f"{lang}-{script}-{reg}", lang, reg, False, None, None

    return (
        False,
        trimmed,
        None,
        None,
        False,
        HreflangFindingCode.MALFORMED_LOCALE_SYNTAX,
        f"Unsupported or malformed hreflang tag '{raw_code}'.",
    )


def validate_hreflang_url(raw_href: str, base_url: str) -> Tuple[bool, Optional[str], Optional[str], Optional[str]]:
    """
    Validate an hreflang href URL.
    Google requires fully qualified HTTP/HTTPS URLs (scheme + host).
    Relative and protocol-relative URLs fail strict syntax validation while still returning
    resolved_href for downstream target lookup.
    """
    if raw_href is None or not str(raw_href).strip():
        return False, None, None, "Empty href attribute in hreflang declaration."

    trimmed = str(raw_href).strip()
    lower = trimmed.lower()

    if lower.startswith(("javascript:", "mailto:", "tel:", "data:", "#")):
        return False, None, None, f"Non-HTTP(S) hreflang URL '{trimmed}'."

    if trimmed.startswith("//"):
        resolved = urljoin(base_url, trimmed)
        ident = UrlNormalizer.get_url_identity(resolved)
        return False, resolved, ident, f"Protocol-relative URL '{trimmed}' is invalid; hreflang requires explicit https:// or http:// scheme."

    parsed = urlparse(trimmed)
    if not parsed.scheme or not parsed.netloc:
        resolved = urljoin(base_url, trimmed)
        ident = UrlNormalizer.get_url_identity(resolved)
        return False, resolved, ident, f"Relative URL '{trimmed}' is invalid; hreflang requires a fully qualified HTTP/HTTPS URL."

    if parsed.scheme.lower() not in ("http", "https"):
        return False, None, None, f"Unsupported scheme '{parsed.scheme}' in hreflang URL '{trimmed}'."

    ident = UrlNormalizer.get_url_identity(trimmed)
    return True, trimmed, ident, None


def _split_link_header_entries(header_values: List[str]) -> List[str]:
    """Split HTTP Link header strings on commas outside <...> and quoted strings."""
    entries: List[str] = []
    for raw_val in header_values:
        if not raw_val:
            continue
        buf: List[str] = []
        in_angles = False
        in_quotes = False
        quote_char = ""
        for ch in raw_val:
            if ch == "<" and not in_quotes:
                in_angles = True
            elif ch == ">" and not in_quotes:
                in_angles = False
            elif ch in ('"', "'") and not in_angles:
                if not in_quotes:
                    in_quotes = True
                    quote_char = ch
                elif ch == quote_char:
                    in_quotes = False
            if ch == "," and not in_angles and not in_quotes:
                item = "".join(buf).strip()
                if item:
                    entries.append(item)
                buf = []
            else:
                buf.append(ch)
        tail = "".join(buf).strip()
        if tail:
            entries.append(tail)
    return entries


def _parse_link_params(param_str: str) -> Dict[str, str]:
    params: Dict[str, str] = {}
    for m in re.finditer(r'([A-Za-z0-9_-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^;\s]+))', param_str):
        key = m.group(1).strip().lower()
        val = m.group(2) if m.group(2) is not None else (m.group(3) if m.group(3) is not None else (m.group(4) or ""))
        params[key] = val.strip()
    return params


def _extract_html_lang(soup: BeautifulSoup) -> Optional[str]:
    html_tag = soup.find("html")
    if html_tag and html_tag.get("lang"):
        val = str(html_tag.get("lang")).strip()
        if val:
            return val
    return None


@dataclass
class _CrawledPageInfo:
    url: str
    canonical_identity: str
    status_code: int = 200
    crawl_status: CrawlStatus = CrawlStatus.FETCHED
    raw_html: Optional[str] = None
    response_headers: Optional[Dict[str, Any]] = None
    headers_collected: bool = False
    html_lang_attr: Optional[str] = None
    declared_canonical: Optional[str] = None
    redirect_target: Optional[str] = None
    is_noindex: bool = False
    indexability_status: str = "INDEXABLE"
    title: Optional[str] = None
    h1: Optional[str] = None


class HreflangValidationAnalyzer:
    """
    Deterministic multi-source hreflang validation analyzer (Milestone 6).
    Inspects HTML <head>, HTTP Link headers, and XML sitemap xhtml:link declarations
    strictly from already-collected crawl, on-page, and sitemap evidence.
    """

    @classmethod
    def parse_html_annotations(
        cls,
        raw_html: Optional[str],
        page_url: str,
    ) -> Tuple[Optional[str], List[HreflangAnnotation]]:
        """Parse <html lang> (advisory) and <link rel='alternate' hreflang='...'> from HTML."""
        if not raw_html:
            return None, []

        soup = BeautifulSoup(raw_html, "html.parser")
        html_lang = _extract_html_lang(soup)
        annotations: List[HreflangAnnotation] = []
        page_ident = UrlNormalizer.get_url_identity(page_url)

        for link in soup.find_all("link"):
            rel_raw = link.get("rel", [])
            if isinstance(rel_raw, str):
                rel_parts = [r.strip().lower() for r in rel_raw.split() if r.strip()]
            elif isinstance(rel_raw, list):
                rel_parts = [str(r).strip().lower() for r in rel_raw if str(r).strip()]
            else:
                rel_parts = []

            if "alternate" not in rel_parts:
                continue
            if not link.has_attr("hreflang"):
                continue  # Unrelated rel="alternate" (RSS/Atom/mobile/media)

            raw_hl = str(link.get("hreflang") or "")
            raw_href = str(link.get("href") or "")
            in_head = any(getattr(p, "name", None) == "head" for p in link.parents)

            loc_ok, norm_hl, lang_code, reg_code, is_xdef, _, loc_err = validate_hreflang_code(raw_hl)
            url_ok, resolved_href, canon_href, url_err = validate_hreflang_url(raw_href, page_url)
            is_self = bool(canon_href and canon_href == page_ident)

            annotations.append(
                HreflangAnnotation(
                    source_url=page_url,
                    source_method=HreflangSourceMethod.HTML_HEAD,
                    raw_hreflang=raw_hl,
                    normalized_hreflang=norm_hl,
                    language_code=lang_code,
                    region_code=reg_code,
                    is_x_default=is_xdef,
                    raw_href=raw_href,
                    resolved_href=resolved_href,
                    canonical_identity_href=canon_href,
                    is_valid_locale=loc_ok,
                    locale_validation_error=loc_err,
                    is_valid_url=url_ok,
                    url_validation_error=url_err,
                    is_self_reference=is_self,
                    in_head=in_head,
                    raw_source_snippet=str(link)[:240],
                    source_document="HTML <head>" if in_head else "HTML <body> (outside <head>)",
                )
            )

        return html_lang, annotations

    @classmethod
    def parse_http_link_headers(
        cls,
        response_headers: Optional[Dict[str, Any]],
        page_url: str,
    ) -> Tuple[bool, List[HreflangAnnotation]]:
        """
        Parse HTTP Link: <URL>; rel="alternate"; hreflang="..." headers.
        Returns (headers_collected, annotations).
        """
        if not response_headers:
            return False, []

        raw_link_vals: List[str] = []
        for k, v in response_headers.items():
            if str(k).strip().lower() == "link" and v is not None:
                if isinstance(v, list):
                    raw_link_vals.extend(str(item) for item in v if item is not None)
                else:
                    raw_link_vals.append(str(v))

        if not raw_link_vals:
            return True, []

        annotations: List[HreflangAnnotation] = []
        page_ident = UrlNormalizer.get_url_identity(page_url)

        for entry in _split_link_header_entries(raw_link_vals):
            m = re.match(r"^\s*<([^>]*)>\s*(?:;(.*))?$", entry)
            if not m:
                # Malformed Link header entry mentioning hreflang
                if "hreflang" in entry.lower() and "alternate" in entry.lower():
                    params = _parse_link_params(entry)
                    raw_hl = params.get("hreflang", "")
                    loc_ok, norm_hl, lang_code, reg_code, is_xdef, _, loc_err = validate_hreflang_code(raw_hl)
                    annotations.append(
                        HreflangAnnotation(
                            source_url=page_url,
                            source_method=HreflangSourceMethod.HTTP_HEADER,
                            raw_hreflang=raw_hl,
                            normalized_hreflang=norm_hl,
                            language_code=lang_code,
                            region_code=reg_code,
                            is_x_default=is_xdef,
                            raw_href=entry.split(";", 1)[0].strip(),
                            is_valid_locale=loc_ok,
                            locale_validation_error=loc_err,
                            is_valid_url=False,
                            url_validation_error=f"Malformed HTTP Link header target syntax in '{entry}'; expected '<URL>'.",
                            raw_source_snippet=entry[:240],
                            source_document="HTTP Link header",
                        )
                    )
                continue

            raw_href = m.group(1).strip()
            params = _parse_link_params(m.group(2) or "")
            rel_val = params.get("rel", "")
            rel_parts = [r.strip().lower() for r in rel_val.split() if r.strip()]
            if "alternate" not in rel_parts or "hreflang" not in params:
                continue

            raw_hl = params.get("hreflang", "")
            loc_ok, norm_hl, lang_code, reg_code, is_xdef, _, loc_err = validate_hreflang_code(raw_hl)
            url_ok, resolved_href, canon_href, url_err = validate_hreflang_url(raw_href, page_url)
            is_self = bool(canon_href and canon_href == page_ident)

            annotations.append(
                HreflangAnnotation(
                    source_url=page_url,
                    source_method=HreflangSourceMethod.HTTP_HEADER,
                    raw_hreflang=raw_hl,
                    normalized_hreflang=norm_hl,
                    language_code=lang_code,
                    region_code=reg_code,
                    is_x_default=is_xdef,
                    raw_href=raw_href,
                    resolved_href=resolved_href,
                    canonical_identity_href=canon_href,
                    is_valid_locale=loc_ok,
                    locale_validation_error=loc_err,
                    is_valid_url=url_ok,
                    url_validation_error=url_err,
                    is_self_reference=is_self,
                    in_head=None,
                    raw_source_snippet=entry[:240],
                    source_document="HTTP Link header",
                )
            )

        return True, annotations

    @classmethod
    def parse_sitemap_annotations(
        cls,
        sitemap_urls: Optional[Dict[str, SitemapUrlRecord]],
    ) -> Dict[str, List[HreflangAnnotation]]:
        """Extract sitemap xhtml:link hreflang annotations grouped by canonical page URL identity."""
        by_page: Dict[str, List[HreflangAnnotation]] = defaultdict(list)
        if not sitemap_urls:
            return by_page

        for s_rec in sitemap_urls.values():
            if not getattr(s_rec, "hreflang_links", None):
                continue
            page_url = s_rec.loc
            page_ident = s_rec.identity_url or UrlNormalizer.get_url_identity(page_url)
            for xl in s_rec.hreflang_links:
                rel_parts = [r.strip().lower() for r in (xl.rel or "").split() if r.strip()]
                if "alternate" not in rel_parts:
                    continue
                loc_ok, norm_hl, lang_code, reg_code, is_xdef, _, loc_err = validate_hreflang_code(xl.hreflang)
                url_ok, resolved_href, canon_href, url_err = validate_hreflang_url(xl.href, page_url)
                is_self = bool(canon_href and canon_href == page_ident)

                by_page[page_ident].append(
                    HreflangAnnotation(
                        source_url=page_url,
                        source_method=HreflangSourceMethod.XML_SITEMAP,
                        raw_hreflang=xl.hreflang,
                        normalized_hreflang=norm_hl,
                        language_code=lang_code,
                        region_code=reg_code,
                        is_x_default=is_xdef,
                        raw_href=xl.href,
                        resolved_href=resolved_href,
                        canonical_identity_href=canon_href,
                        is_valid_locale=loc_ok,
                        locale_validation_error=loc_err,
                        is_valid_url=url_ok,
                        url_validation_error=url_err,
                        is_self_reference=is_self,
                        in_head=None,
                        raw_source_snippet=(xl.raw_tag or "")[:240],
                        source_document=s_rec.source_sitemap,
                    )
                )
        return by_page

    @classmethod
    def evaluate_page(
        cls,
        url: str,
        raw_html: Optional[str] = None,
        on_page: Optional[OnPageEvidence] = None,
        response_headers: Optional[Dict[str, Any]] = None,
        sitemap_urls: Optional[Dict[str, SitemapUrlRecord]] = None,
    ) -> HreflangValidationEvidence:
        """Evaluate hreflang for a single page audit without extra network requests."""
        eff_html = raw_html if raw_html is not None else (on_page.raw_html if on_page else None)
        eff_headers = response_headers if response_headers is not None else (on_page.response_headers if on_page else None)
        eff_status = on_page.status_code if on_page else (200 if eff_html else 0)

        if not eff_html and not eff_headers and not sitemap_urls:
            return HreflangValidationEvidence(
                status=HreflangValidationStatus.INSUFFICIENT_EVIDENCE,
                scope="single_page",
                classification=HreflangClusterClassification.INSUFFICIENT_EVIDENCE,
                pages_inspected=0,
                facts=[f"No HTML, HTTP headers, or sitemap evidence was available to inspect hreflang on {url}."],
                unknowns=["Hreflang declarations could not be evaluated because page content and headers were unavailable."],
                unavailable_items=["HTML document and HTTP response headers unavailable for single-page hreflang inspection."],
            )

        rec = CrawlRecord(
            url=url,
            normalized_url=UrlNormalizer.normalize_for_crawl(url),
            identity_url=UrlNormalizer.get_url_identity(url),
            crawl_status=CrawlStatus.FETCHED if (eff_status == 0 or eff_status < 400) else CrawlStatus.FAILED,
            depth=0,
            status_code=eff_status or 200,
            raw_html=eff_html or "",
            response_headers=dict(eff_headers or {}),
        )
        synthetic_crawl = SiteCrawlResult(pages_crawled=1, crawl_records=[rec])
        ev = cls.analyze_site(synthetic_crawl, sitemap_urls=sitemap_urls, assign_to_crawl=False)
        ev.scope = "single_page"
        ev.limitations.append(
            "Single-page scope: reciprocal return links on alternate URLs require multi-page crawl or sitemap evidence (--deep-crawl)."
        )
        return ev

    @classmethod
    def analyze_site(
        cls,
        site_crawl: SiteCrawlResult,
        sitemap_urls: Optional[Dict[str, SitemapUrlRecord]] = None,
        assign_to_crawl: bool = True,
    ) -> HreflangValidationEvidence:
        """
        Validate hreflang declarations across all crawled pages and sitemap entries.
        Zero network requests. Preserves strict epistemic separation.
        """
        eff_sitemap_urls = sitemap_urls
        if eff_sitemap_urls is None and site_crawl.sitemap_reconciliation:
            eff_sitemap_urls = site_crawl.sitemap_reconciliation.sitemap_urls

        sitemap_ann_by_page = cls.parse_sitemap_annotations(eff_sitemap_urls)

        # Build lookup of crawled pages
        crawled_pages: Dict[str, _CrawledPageInfo] = {}
        for rec in site_crawl.crawl_records:
            ident = UrlNormalizer.get_url_identity(rec.url)
            headers_collected = bool(rec.response_headers)
            canon_tag = IndexabilityEngine.parse_canonical_tag(rec.raw_html, rec.url) if rec.raw_html else None
            meta_robots = IndexabilityEngine.parse_meta_robots(rec.raw_html) if rec.raw_html else []
            x_robots = IndexabilityEngine.parse_x_robots_tag(rec.response_headers)
            is_noindex = bool((set(meta_robots) | set(x_robots)) & IndexabilityEngine.NOINDEX_DIRECTIVES)

            redir_target = None
            r_chain = site_crawl.redirect_chains.get(rec.url) or site_crawl.redirect_chains.get(ident)
            if r_chain and r_chain.final_url and UrlNormalizer.get_url_identity(r_chain.final_url) != ident:
                redir_target = r_chain.final_url
            elif rec.redirect_url:
                redir_target = rec.redirect_url

            idx_status = "INDEXABLE"
            if rec.crawl_status == CrawlStatus.BLOCKED:
                idx_status = "BLOCKED"
            elif rec.crawl_status == CrawlStatus.REDIRECTED or (300 <= rec.status_code <= 399):
                idx_status = "REDIRECTED"
            elif rec.status_code >= 400 or rec.crawl_status == CrawlStatus.FAILED:
                idx_status = "UNAVAILABLE"
            elif is_noindex:
                idx_status = "NOINDEX"
            elif canon_tag and UrlNormalizer.get_url_identity(canon_tag) != ident:
                idx_status = "CANONICALIZED_ELSEWHERE"

            title = None
            h1 = None
            html_lang = None
            if rec.raw_html:
                soup = BeautifulSoup(rec.raw_html, "html.parser")
                html_lang = _extract_html_lang(soup)
                if soup.title:
                    title = re.sub(r"\s+", " ", soup.title.get_text()).strip() or None
                h1_el = soup.find("h1")
                if h1_el:
                    h1 = re.sub(r"\s+", " ", h1_el.get_text()).strip() or None

            crawled_pages[ident] = _CrawledPageInfo(
                url=rec.url,
                canonical_identity=ident,
                status_code=rec.status_code,
                crawl_status=rec.crawl_status,
                raw_html=rec.raw_html,
                response_headers=rec.response_headers,
                headers_collected=headers_collected,
                html_lang_attr=html_lang,
                declared_canonical=canon_tag,
                redirect_target=redir_target,
                is_noindex=is_noindex,
                indexability_status=idx_status,
                title=title,
                h1=h1,
            )

        if not crawled_pages and site_crawl.pages:
            for p in site_crawl.pages:
                ident = UrlNormalizer.get_url_identity(p.url)
                crawled_pages[ident] = _CrawledPageInfo(
                    url=p.url,
                    canonical_identity=ident,
                    status_code=p.status_code,
                    crawl_status=CrawlStatus.REDIRECTED if 300 <= p.status_code <= 399 else (CrawlStatus.FETCHED if p.status_code == 200 else CrawlStatus.FAILED),
                    headers_collected=False,
                    indexability_status="INDEXABLE" if p.status_code == 200 else ("REDIRECTED" if 300 <= p.status_code <= 399 else "UNAVAILABLE"),
                    title=p.title or None,
                )

        if not crawled_pages and not sitemap_ann_by_page:
            ev = HreflangValidationEvidence(
                status=HreflangValidationStatus.INSUFFICIENT_EVIDENCE,
                scope="site",
                classification=HreflangClusterClassification.INSUFFICIENT_EVIDENCE,
                facts=["No crawled pages or sitemap hreflang declarations were available."],
                unknowns=["Hreflang implementation could not be assessed without crawl or sitemap records."],
            )
            if assign_to_crawl:
                site_crawl.hreflang_intelligence = ev
            return ev

        # Collect annotations per page across all 3 sources
        all_page_idents = sorted(set(crawled_pages.keys()) | set(sitemap_ann_by_page.keys()))
        page_evidences: List[HreflangPageEvidence] = []
        findings: List[HreflangFinding] = []
        finding_seq = 0

        def _add_finding(
            code: HreflangFindingCode,
            severity: str,
            confidence: str,
            evidence_nature: str,
            title: str,
            description: str,
            affected_urls: List[str],
            source_methods: List[HreflangSourceMethod],
            source_evidence: Dict[str, Any],
            recommended_action: str,
            limitations: Optional[List[str]] = None,
        ) -> None:
            nonlocal finding_seq
            finding_seq += 1
            findings.append(
                HreflangFinding(
                    finding_id=f"HREFLANG-{finding_seq:04d}",
                    code=code,
                    severity=severity,
                    confidence=confidence,
                    evidence_nature=evidence_nature,
                    title=title,
                    description=description,
                    affected_urls=sorted(set(u for u in affected_urls if u)),
                    source_methods=list(dict.fromkeys(source_methods)),
                    source_evidence=source_evidence,
                    limitations=limitations or [],
                    recommended_action=recommended_action,
                )
            )

        # Lookup structures for reciprocal and cluster analysis
        page_ev_by_ident: Dict[str, HreflangPageEvidence] = {}
        headers_unavailable_count = 0
        blocked_count = 0
        methods_global: Set[HreflangSourceMethod] = set()
        locales_global: Set[str] = set()
        x_default_urls: Set[str] = set()
        total_annotations = 0

        for ident in all_page_idents:
            c_info = crawled_pages.get(ident)
            page_url = c_info.url if c_info else (sitemap_ann_by_page[ident][0].source_url if ident in sitemap_ann_by_page else ident)

            if c_info and c_info.crawl_status == CrawlStatus.BLOCKED:
                blocked_count += 1

            html_lang, html_anns = (
                cls.parse_html_annotations(c_info.raw_html, page_url)
                if (c_info and c_info.raw_html)
                else (c_info.html_lang_attr if c_info else None, [])
            )
            headers_ok, hdr_anns = (
                cls.parse_http_link_headers(c_info.response_headers, page_url)
                if c_info
                else (False, [])
            )
            if c_info and not headers_ok and c_info.crawl_status == CrawlStatus.FETCHED:
                headers_unavailable_count += 1

            sm_anns = sitemap_ann_by_page.get(ident, [])
            combined_anns = html_anns + hdr_anns + sm_anns
            total_annotations += len(combined_anns)

            methods_here = list(dict.fromkeys(a.source_method for a in combined_anns))
            methods_global.update(methods_here)

            for a in combined_anns:
                if a.is_valid_locale and a.normalized_hreflang:
                    locales_global.add(a.normalized_hreflang)
                if a.is_x_default and a.resolved_href:
                    x_default_urls.add(a.resolved_href)

            # Check per-page syntax, duplicates, conflicts, head placement, self-reference
            has_self: Optional[bool] = None
            xdef_target: Optional[str] = None
            method_disagreements: List[str] = []

            if combined_anns:
                has_self = any(a.is_self_reference for a in combined_anns)
                if not has_self:
                    _add_finding(
                        code=HreflangFindingCode.MISSING_SELF_REFERENCE,
                        severity="HIGH",
                        confidence="HIGH",
                        evidence_nature="FACT",
                        title="Missing self-referencing hreflang annotation",
                        description=f"Page '{page_url}' declares {len(combined_anns)} hreflang annotation(s) but does not include a self-referencing link.",
                        affected_urls=[page_url],
                        source_methods=methods_here,
                        source_evidence={"declared_locales": [a.normalized_hreflang for a in combined_anns]},
                        recommended_action="Advisory: Include a self-referencing hreflang annotation pointing to this page's canonical URL.",
                    )

                # Per-annotation syntax & placement checks
                for a in combined_anns:
                    if a.in_head is False:
                        _add_finding(
                            code=HreflangFindingCode.ANNOTATION_OUTSIDE_HEAD,
                            severity="HIGH",
                            confidence="HIGH",
                            evidence_nature="FACT",
                            title="Hreflang link placed outside HTML <head>",
                            description=f"Hreflang '{a.raw_hreflang}' -> '{a.raw_href}' on '{page_url}' was found outside <head>.",
                            affected_urls=[page_url],
                            source_methods=[a.source_method],
                            source_evidence={"snippet": a.raw_source_snippet},
                            recommended_action="Advisory: Move <link rel='alternate' hreflang='...'> tags inside the <head> element.",
                        )
                    if not a.is_valid_locale:
                        err_code = (
                            HreflangFindingCode.INVALID_X_DEFAULT
                            if a.is_x_default
                            else (
                                HreflangFindingCode.INVALID_REGION_CODE
                                if "region" in (a.locale_validation_error or "").lower() or "script" in (a.locale_validation_error or "").lower()
                                else (
                                    HreflangFindingCode.MALFORMED_LOCALE_SYNTAX
                                    if "malformed" in (a.locale_validation_error or "").lower() or "missing" in (a.locale_validation_error or "").lower() or "empty" in (a.locale_validation_error or "").lower()
                                    else HreflangFindingCode.INVALID_LANGUAGE_CODE
                                )
                            )
                        )
                        _add_finding(
                            code=err_code,
                            severity="HIGH",
                            confidence="HIGH",
                            evidence_nature="FACT",
                            title=f"Invalid hreflang locale '{a.raw_hreflang}'",
                            description=a.locale_validation_error or f"Invalid locale '{a.raw_hreflang}' on '{page_url}'.",
                            affected_urls=[page_url],
                            source_methods=[a.source_method],
                            source_evidence={"raw_hreflang": a.raw_hreflang, "raw_href": a.raw_href},
                            recommended_action="Advisory: Use valid ISO 639-1 language codes, optional ISO 3166-1 Alpha-2 region codes (e.g. 'en-IN', 'en-GB'), or 'x-default'.",
                        )
                    if not a.is_valid_url:
                        _add_finding(
                            code=HreflangFindingCode.INVALID_ALTERNATE_URL,
                            severity="HIGH",
                            confidence="HIGH",
                            evidence_nature="FACT",
                            title=f"Invalid or non-absolute hreflang URL '{a.raw_href}'",
                            description=a.url_validation_error or f"Invalid alternate URL '{a.raw_href}' on '{page_url}'.",
                            affected_urls=[page_url],
                            source_methods=[a.source_method],
                            source_evidence={"raw_hreflang": a.raw_hreflang, "raw_href": a.raw_href},
                            recommended_action="Advisory: Specify fully qualified absolute HTTP/HTTPS URLs (e.g. 'https://example.com/...').",
                        )

                # Duplicate and conflicting locale checks within each method
                by_method: Dict[HreflangSourceMethod, List[HreflangAnnotation]] = defaultdict(list)
                for a in combined_anns:
                    by_method[a.source_method].append(a)

                for m_name, m_anns in by_method.items():
                    seen_loc_urls: Dict[str, Set[str]] = defaultdict(set)
                    loc_counts: Dict[str, int] = defaultdict(int)
                    for a in m_anns:
                        if not a.is_valid_locale or not a.normalized_hreflang:
                            continue
                        loc_key = a.normalized_hreflang
                        loc_counts[loc_key] += 1
                        target_key = a.canonical_identity_href or a.resolved_href or a.raw_href
                        seen_loc_urls[loc_key].add(target_key)

                    for loc_key, cnt in loc_counts.items():
                        targets_for_loc = sorted(seen_loc_urls[loc_key])
                        if len(targets_for_loc) > 1:
                            code = HreflangFindingCode.INVALID_X_DEFAULT if loc_key == "x-default" else HreflangFindingCode.CONFLICTING_ALTERNATE_MAPPING
                            _add_finding(
                                code=code,
                                severity="HIGH",
                                confidence="HIGH",
                                evidence_nature="FACT",
                                title=f"Conflicting URLs mapped to locale '{loc_key}'",
                                description=f"On '{page_url}' ({m_name.value}), locale '{loc_key}' maps to multiple different URLs: {', '.join(targets_for_loc)}.",
                                affected_urls=[page_url] + targets_for_loc,
                                source_methods=[m_name],
                                source_evidence={"locale": loc_key, "conflicting_urls": targets_for_loc},
                                recommended_action=f"Advisory: Assign exactly one canonical URL per locale ('{loc_key}').",
                            )
                        elif cnt > 1:
                            _add_finding(
                                code=HreflangFindingCode.DUPLICATE_LOCALE,
                                severity="MEDIUM",
                                confidence="HIGH",
                                evidence_nature="FACT",
                                title=f"Duplicate hreflang declaration for '{loc_key}'",
                                description=f"On '{page_url}' ({m_name.value}), locale '{loc_key}' is declared {cnt} times.",
                                affected_urls=[page_url],
                                source_methods=[m_name],
                                source_evidence={"locale": loc_key, "count": cnt},
                                recommended_action=f"Advisory: Remove duplicate '{loc_key}' hreflang entries.",
                            )

                # Cross-method consistency checks (HTML vs Sitemap, HTTP Header vs HTML)
                method_maps: Dict[HreflangSourceMethod, Dict[str, Set[str]]] = {}
                for m_name, m_anns in by_method.items():
                    mp: Dict[str, Set[str]] = defaultdict(set)
                    for a in m_anns:
                        if a.is_valid_locale and a.normalized_hreflang and (a.canonical_identity_href or a.resolved_href):
                            mp[a.normalized_hreflang].add(a.canonical_identity_href or a.resolved_href or "")
                    method_maps[m_name] = {k: v for k, v in mp.items()}

                if HreflangSourceMethod.HTML_HEAD in method_maps and HreflangSourceMethod.XML_SITEMAP in method_maps:
                    html_m = method_maps[HreflangSourceMethod.HTML_HEAD]
                    sm_m = method_maps[HreflangSourceMethod.XML_SITEMAP]
                    if html_m != sm_m:
                        diffs = cls._diff_method_maps("HTML", html_m, "XML_SITEMAP", sm_m)
                        method_disagreements.extend(diffs)
                        _add_finding(
                            code=HreflangFindingCode.SITEMAP_HTML_DISAGREEMENT,
                            severity="HIGH",
                            confidence="HIGH",
                            evidence_nature="FACT",
                            title="HTML and XML sitemap hreflang declarations disagree",
                            description=f"For '{page_url}', HTML <head> and XML sitemap hreflang mappings differ: {'; '.join(diffs)}",
                            affected_urls=[page_url],
                            source_methods=[HreflangSourceMethod.HTML_HEAD, HreflangSourceMethod.XML_SITEMAP],
                            source_evidence={
                                "html": {k: sorted(v) for k, v in html_m.items()},
                                "xml_sitemap": {k: sorted(v) for k, v in sm_m.items()},
                            },
                            recommended_action="Advisory: Align HTML <head> and XML sitemap hreflang mappings or maintain a single authoritative implementation method.",
                        )

                if HreflangSourceMethod.HTTP_HEADER in method_maps and HreflangSourceMethod.HTML_HEAD in method_maps:
                    hdr_m = method_maps[HreflangSourceMethod.HTTP_HEADER]
                    html_m = method_maps[HreflangSourceMethod.HTML_HEAD]
                    if hdr_m != html_m:
                        diffs = cls._diff_method_maps("HTTP_HEADER", hdr_m, "HTML", html_m)
                        method_disagreements.extend(diffs)
                        _add_finding(
                            code=HreflangFindingCode.HTTP_HTML_DISAGREEMENT,
                            severity="HIGH",
                            confidence="HIGH",
                            evidence_nature="FACT",
                            title="HTTP Link header and HTML hreflang declarations disagree",
                            description=f"For '{page_url}', HTTP Link headers and HTML <head> hreflang mappings differ: {'; '.join(diffs)}",
                            affected_urls=[page_url],
                            source_methods=[HreflangSourceMethod.HTTP_HEADER, HreflangSourceMethod.HTML_HEAD],
                            source_evidence={
                                "http_header": {k: sorted(v) for k, v in hdr_m.items()},
                                "html": {k: sorted(v) for k, v in html_m.items()},
                            },
                            recommended_action="Advisory: Reconcile HTTP Link header and HTML <head> hreflang declarations.",
                        )

                for a in combined_anns:
                    if a.is_x_default and a.resolved_href:
                        xdef_target = a.resolved_href
                        break

            p_ev = HreflangPageEvidence(
                url=page_url,
                canonical_identity=ident,
                html_lang_attr=html_lang,
                indexability_status=c_info.indexability_status if c_info else "UNVERIFIED",
                declared_canonical=c_info.declared_canonical if c_info else None,
                headers_collected=headers_ok,
                methods_observed=methods_here,
                annotations=combined_anns,
                has_self_reference=has_self,
                x_default_target=xdef_target,
                method_disagreements=method_disagreements,
            )
            page_evidences.append(p_ev)
            page_ev_by_ident[ident] = p_ev

        # Evaluate target integrity, canonical conflicts, and pairwise reciprocal links
        valid_mutual_pairs = 0
        missing_return_links = 0
        unverified_targets = 0
        emitted_target_issues: Set[Tuple[str, str, str]] = set()
        emitted_missing_returns: Set[Tuple[str, str]] = set()
        pairwise_by_edge: Dict[Tuple[str, str], HreflangPairwiseLinkStatus] = {}

        # Build map of page_ident -> set of declared target canonical identities and self-locale(s)
        page_declared_targets: Dict[str, Dict[str, HreflangAnnotation]] = {}
        page_self_locales: Dict[str, Set[str]] = defaultdict(set)
        for p_ev in page_evidences:
            tmap: Dict[str, HreflangAnnotation] = {}
            for a in p_ev.annotations:
                t_id = a.canonical_identity_href or a.resolved_href
                if t_id:
                    tmap[t_id] = a
                if a.is_self_reference and a.is_valid_locale and a.normalized_hreflang:
                    page_self_locales[p_ev.canonical_identity].add(a.normalized_hreflang)
            page_declared_targets[p_ev.canonical_identity] = tmap

        for p_ev in page_evidences:
            if not p_ev.annotations:
                continue
            src_ident = p_ev.canonical_identity
            src_host = (urlparse(p_ev.url).hostname or "").lower()

            # Group annotations by target identity to construct HreflangAlternateTarget
            by_target: Dict[str, List[HreflangAnnotation]] = defaultdict(list)
            for a in p_ev.annotations:
                t_key = a.canonical_identity_href or a.resolved_href or a.raw_href
                by_target[t_key].append(a)

            for t_key, anns in by_target.items():
                primary_ann = anns[0]
                t_methods = list(dict.fromkeys(a.source_method for a in anns))
                t_resolved = primary_ann.resolved_href
                t_canon_id = primary_ann.canonical_identity_href
                t_host = (urlparse(t_resolved).hostname or "").lower() if t_resolved else ""
                is_cross_domain = bool(t_host and src_host and t_host != src_host)

                c_target = crawled_pages.get(t_canon_id) if t_canon_id else None
                target_pe = page_ev_by_ident.get(t_canon_id) if t_canon_id else None

                reachability = "UNVERIFIED"
                http_status = None
                redirects_to = None
                is_noindex = None
                idx_status = "UNVERIFIED"
                decl_canon = None
                canon_conflict = False
                canon_conflict_note = None
                target_html_lang = None
                lang_agree = "UNVERIFIED"
                reciprocal_ok: Optional[bool] = None

                if c_target is not None:
                    http_status = c_target.status_code
                    decl_canon = c_target.declared_canonical
                    target_html_lang = c_target.html_lang_attr
                    is_noindex = c_target.is_noindex
                    idx_status = c_target.indexability_status

                    if c_target.crawl_status == CrawlStatus.BLOCKED:
                        reachability = "BLOCKED"
                    elif c_target.crawl_status == CrawlStatus.REDIRECTED or (300 <= c_target.status_code <= 399):
                        reachability = "REDIRECTED"
                        redirects_to = c_target.redirect_target
                        sig_key = ("ALTERNATE_REDIRECT", p_ev.url, t_resolved or primary_ann.raw_href)
                        if sig_key not in emitted_target_issues:
                            emitted_target_issues.add(sig_key)
                            _add_finding(
                                code=HreflangFindingCode.ALTERNATE_REDIRECT,
                                severity="HIGH",
                                confidence="HIGH",
                                evidence_nature="FACT",
                                title="Hreflang points to redirecting URL",
                                description=f"Hreflang '{primary_ann.normalized_hreflang}' on '{p_ev.url}' points to redirecting URL '{t_resolved}' (HTTP {c_target.status_code} -> '{redirects_to or 'unknown'}').",
                                affected_urls=[p_ev.url, t_resolved or primary_ann.raw_href],
                                source_methods=t_methods,
                                source_evidence={"status_code": c_target.status_code, "redirect_target": redirects_to},
                                recommended_action="Advisory: Update hreflang annotations to point directly to the final 200 OK canonical URL.",
                            )
                    elif c_target.status_code >= 400 or c_target.crawl_status == CrawlStatus.FAILED:
                        reachability = "ERROR_4XX_5XX" if c_target.status_code >= 400 else "UNAVAILABLE"
                    else:
                        reachability = "REACHABLE_200"

                    if c_target.is_noindex:
                        sig_key = ("ALTERNATE_NOINDEX", p_ev.url, t_resolved or primary_ann.raw_href)
                        if sig_key not in emitted_target_issues:
                            emitted_target_issues.add(sig_key)
                            _add_finding(
                                code=HreflangFindingCode.ALTERNATE_NOINDEX,
                                severity="HIGH",
                                confidence="HIGH",
                                evidence_nature="FACT",
                                title="Hreflang points to noindex URL",
                                description=f"Hreflang '{primary_ann.normalized_hreflang}' on '{p_ev.url}' points to '{t_resolved}' which has a noindex directive.",
                                affected_urls=[p_ev.url, t_resolved or primary_ann.raw_href],
                                source_methods=t_methods,
                                source_evidence={"indexability_status": c_target.indexability_status},
                                recommended_action="Advisory: Remove noindex from valid localized pages or exclude non-indexable pages from hreflang annotations.",
                            )

                    # Canonical & language alignment check on target
                    if decl_canon and t_canon_id and UrlNormalizer.get_url_identity(decl_canon) != t_canon_id:
                        canon_target_id = UrlNormalizer.get_url_identity(decl_canon)
                        canon_target_crawl = crawled_pages.get(canon_target_id)
                        target_lang_base = primary_ann.language_code
                        canon_lang_base = None
                        if canon_target_crawl and canon_target_crawl.html_lang_attr:
                            canon_lang_base = canon_target_crawl.html_lang_attr.split("-")[0].lower()
                        elif canon_target_id in page_self_locales:
                            first_loc = next(iter(page_self_locales[canon_target_id]))
                            if first_loc != "x-default":
                                canon_lang_base = first_loc.split("-")[0].lower()

                        if target_lang_base and canon_lang_base and target_lang_base != canon_lang_base:
                            canon_conflict = True
                            canon_conflict_note = (
                                f"Alternate URL '{t_resolved}' ({primary_ann.normalized_hreflang}) declares canonical '{decl_canon}' "
                                f"(observed language '{canon_lang_base}')."
                            )
                            sig_key = ("CANONICAL_CONFLICT", t_resolved or "", decl_canon)
                            if sig_key not in emitted_target_issues:
                                emitted_target_issues.add(sig_key)
                                _add_finding(
                                    code=HreflangFindingCode.CANONICAL_LANGUAGE_CONFLICT,
                                    severity="HIGH",
                                    confidence="HIGH",
                                    evidence_nature="OBSERVED_MEASUREMENT",
                                    title="Canonical and hreflang language conflict",
                                    description=canon_conflict_note,
                                    affected_urls=[p_ev.url, t_resolved or "", decl_canon],
                                    source_methods=t_methods,
                                    source_evidence={
                                        "alternate_locale": primary_ann.normalized_hreflang,
                                        "declared_canonical": decl_canon,
                                        "canonical_observed_lang": canon_lang_base,
                                    },
                                    recommended_action="Advisory: Ensure localized pages canonicalize to themselves (or a canonical page in the same language).",
                                )
                        else:
                            canon_conflict = True
                            canon_conflict_note = (
                                f"Alternate URL '{t_resolved}' canonicalizes elsewhere to '{decl_canon}'."
                            )
                            sig_key = ("CANONICAL_CONFLICT_UNRELATED", t_resolved or "", decl_canon)
                            if sig_key not in emitted_target_issues:
                                emitted_target_issues.add(sig_key)
                                _add_finding(
                                    code=HreflangFindingCode.CANONICAL_LANGUAGE_CONFLICT,
                                    severity="MEDIUM",
                                    confidence="MEDIUM",
                                    evidence_nature="ANALYSIS",
                                    title="Alternate URL canonicalizes to another URL",
                                    description=canon_conflict_note + " Non-self-canonicalized URLs should generally not be listed as independent hreflang alternates unless they represent the intended canonical page.",
                                    affected_urls=[p_ev.url, t_resolved or "", decl_canon],
                                    source_methods=t_methods,
                                    source_evidence={"declared_canonical": decl_canon},
                                    recommended_action="Advisory: Reference canonical URLs in hreflang annotations and verify same-language canonicalization.",
                                )

                    if target_html_lang and primary_ann.language_code:
                        t_html_base = target_html_lang.split("-")[0].lower()
                        lang_agree = "CONSISTENT" if t_html_base == primary_ann.language_code else "MISMATCH"

                # Reciprocal check (only for non-self targets)
                if t_canon_id and t_canon_id != src_ident:
                    if target_pe is not None and (c_target is None or c_target.crawl_status == CrawlStatus.FETCHED):
                        target_out_map = page_declared_targets.get(t_canon_id, {})
                        if src_ident in target_out_map:
                            ret_ann = target_out_map[src_ident]
                            src_self_locs = page_self_locales.get(src_ident, set())
                            if src_self_locs and ret_ann.is_valid_locale and ret_ann.normalized_hreflang not in src_self_locs:
                                reciprocal_ok = False
                                pairwise_by_edge[(src_ident, t_canon_id)] = HreflangPairwiseLinkStatus(
                                    source_url=p_ev.url,
                                    source_hreflang=next(iter(src_self_locs)),
                                    target_url=t_resolved or primary_ann.raw_href,
                                    target_hreflang=primary_ann.normalized_hreflang,
                                    status="CONFLICTING_RETURN_LOCALE",
                                    detail=f"Target '{t_resolved}' links back to '{p_ev.url}' as '{ret_ann.normalized_hreflang}', conflicting with source self-locale {sorted(src_self_locs)}.",
                                )
                            else:
                                reciprocal_ok = True
                                valid_mutual_pairs += 1
                                pairwise_by_edge[(src_ident, t_canon_id)] = HreflangPairwiseLinkStatus(
                                    source_url=p_ev.url,
                                    source_hreflang=next(iter(src_self_locs)) if src_self_locs else None,
                                    target_url=t_resolved or primary_ann.raw_href,
                                    target_hreflang=primary_ann.normalized_hreflang,
                                    status="MUTUAL_VALID",
                                    detail=f"Mutual hreflang link verified between '{p_ev.url}' and '{t_resolved}'.",
                                )
                        else:
                            reciprocal_ok = False
                            missing_return_links += 1
                            pairwise_by_edge[(src_ident, t_canon_id)] = HreflangPairwiseLinkStatus(
                                source_url=p_ev.url,
                                source_hreflang=next(iter(page_self_locales.get(src_ident, set())), None),
                                target_url=t_resolved or primary_ann.raw_href,
                                target_hreflang=primary_ann.normalized_hreflang,
                                status="MISSING_RETURN_LINK",
                                detail=f"Target '{t_resolved}' was inspected and omits a return hreflang link to '{p_ev.url}'.",
                            )
                            if (src_ident, t_canon_id) not in emitted_missing_returns:
                                emitted_missing_returns.add((src_ident, t_canon_id))
                                _add_finding(
                                    code=HreflangFindingCode.MISSING_RETURN_LINK,
                                    severity="HIGH",
                                    confidence="HIGH",
                                    evidence_nature="FACT",
                                    title="Missing reciprocal hreflang return link",
                                    description=f"'{p_ev.url}' declares '{t_resolved}' ({primary_ann.normalized_hreflang}), but '{t_resolved}' does not include a reciprocal return hreflang annotation back to '{p_ev.url}'.",
                                    affected_urls=[p_ev.url, t_resolved or primary_ann.raw_href],
                                    source_methods=t_methods,
                                    source_evidence={"source_url": p_ev.url, "target_url": t_resolved, "locale": primary_ann.normalized_hreflang},
                                    recommended_action=f"Advisory: Add a reciprocal hreflang annotation on '{t_resolved}' referencing '{p_ev.url}'.",
                                )
                    else:
                        # Uncrawled (e.g. cross-domain or outside max_pages) or blocked/unavailable
                        unverified_targets += 1
                        p_status = "TARGET_BLOCKED_OR_UNAVAILABLE" if (c_target and c_target.crawl_status in (CrawlStatus.BLOCKED, CrawlStatus.FAILED)) else "TARGET_UNVERIFIED"
                        pairwise_by_edge[(src_ident, t_canon_id)] = HreflangPairwiseLinkStatus(
                            source_url=p_ev.url,
                            source_hreflang=next(iter(page_self_locales.get(src_ident, set())), None),
                            target_url=t_resolved or primary_ann.raw_href,
                            target_hreflang=primary_ann.normalized_hreflang,
                            status=p_status,
                            detail=f"Alternate target '{t_resolved}' was not crawled or was blocked/unavailable; reciprocal link unverified.",
                        )
                        sig_key = ("UNVERIFIED_TARGET", p_ev.url, t_resolved or primary_ann.raw_href)
                        if sig_key not in emitted_target_issues:
                            emitted_target_issues.add(sig_key)
                            _add_finding(
                                code=HreflangFindingCode.UNVERIFIED_ALTERNATE_TARGET,
                                severity="INFO",
                                confidence="LOW",
                                evidence_nature="UNKNOWN",
                                title="Alternate hreflang target not crawled / unverified",
                                description=(
                                    f"Alternate target '{t_resolved or primary_ann.raw_href}' ({primary_ann.normalized_hreflang}) "
                                    f"{'belongs to an external domain and ' if is_cross_domain else ''}was not crawled in the current pass; "
                                    f"its HTTP status, indexability, and reciprocal return link are UNVERIFIED."
                                ),
                                affected_urls=[p_ev.url, t_resolved or primary_ann.raw_href],
                                source_methods=t_methods,
                                source_evidence={"cross_domain": is_cross_domain, "reachability_status": reachability},
                                recommended_action="Advisory: Verify reciprocal hreflang and 200 OK indexability on external or uncrawled alternate targets if full cluster verification is desired.",
                            )

                p_ev.targets.append(
                    HreflangAlternateTarget(
                        raw_href=primary_ann.raw_href,
                        resolved_url=t_resolved,
                        canonical_identity=t_canon_id,
                        hreflang=primary_ann.normalized_hreflang or primary_ann.raw_hreflang,
                        is_cross_domain=is_cross_domain,
                        discovered_in_crawl=(c_target is not None),
                        reachability_status=reachability,
                        http_status=http_status,
                        redirects_to=redirects_to,
                        is_noindex=is_noindex,
                        indexability_status=idx_status,
                        declared_canonical=decl_canon,
                        canonical_conflict=canon_conflict,
                        canonical_conflict_note=canon_conflict_note,
                        declared_html_lang=target_html_lang,
                        language_agreement_status=lang_agree,
                        reciprocal_verified=reciprocal_ok,
                        source_methods=t_methods,
                    )
                )

        # Build confirmed hreflang clusters (connected components)
        clusters: List[HreflangClusterEvidence] = []
        pages_with_hreflang = [p for p in page_evidences if p.annotations]

        if pages_with_hreflang:
            clusters = cls._build_confirmed_clusters(pages_with_hreflang, pairwise_by_edge)
            overall_classification = HreflangClusterClassification.CONFIRMED_HREFLANG_CLUSTER
        else:
            # No hreflang annotations anywhere: evaluate whether plausible localized variants exist
            potential_clusters, site_lang_class = cls._detect_potential_localized_clusters(crawled_pages)
            clusters = potential_clusters
            overall_classification = site_lang_class
            if site_lang_class == HreflangClusterClassification.POTENTIAL_LOCALIZED_VARIANT_CLUSTER:
                for cl in potential_clusters:
                    _add_finding(
                        code=HreflangFindingCode.POTENTIAL_LOCALIZED_CLUSTER_WITHOUT_HREFLANG,
                        severity="LOW",
                        confidence="MEDIUM",
                        evidence_nature="ANALYSIS",
                        title="Potential localized page variants detected without hreflang",
                        description=(
                            f"Detected {len(cl.pages)} pages with distinct language signals ({', '.join(cl.locales_observed)}) "
                            f"and parallel URL/content structure without hreflang annotations."
                        ),
                        affected_urls=cl.pages,
                        source_methods=[],
                        source_evidence={"locales_observed": cl.locales_observed, "pages": cl.pages},
                        recommended_action="Advisory: If these pages serve equivalent content in different languages/regions, consider adding reciprocal hreflang annotations.",
                    )

        # Determine overall status accurately
        has_high_or_med = any(f.severity in ("HIGH", "MEDIUM") for f in findings)
        if not pages_with_hreflang:
            if overall_classification == HreflangClusterClassification.POTENTIAL_LOCALIZED_VARIANT_CLUSTER:
                overall_status = HreflangValidationStatus.SUCCESS
            elif blocked_count == len(crawled_pages) and blocked_count > 0:
                overall_status = HreflangValidationStatus.BLOCKED
            elif overall_classification in (HreflangClusterClassification.SINGLE_LANGUAGE_SITE, HreflangClusterClassification.NOT_APPLICABLE):
                overall_status = HreflangValidationStatus.NOT_APPLICABLE
            else:
                overall_status = HreflangValidationStatus.INSUFFICIENT_EVIDENCE
        else:
            if unverified_targets > 0 or headers_unavailable_count > 0:
                overall_status = HreflangValidationStatus.PARTIAL
            elif blocked_count > 0:
                overall_status = HreflangValidationStatus.PARTIAL
            else:
                overall_status = HreflangValidationStatus.SUCCESS

        # Epistemic summaries
        facts = [
            f"Inspected {len(page_evidences)} page(s) across HTML <head>, HTTP Link headers, and XML sitemaps.",
            f"Observed {total_annotations} hreflang annotation(s) on {len(pages_with_hreflang)} page(s) using method(s): {', '.join(m.value for m in sorted(methods_global, key=lambda x: x.value)) or 'None'}.",
        ]
        observed_measurements = [
            f"Locales observed: {', '.join(sorted(locales_global)) or 'None'} | x-default present: {bool(x_default_urls)}.",
            f"Pairwise links: {valid_mutual_pairs} mutual valid, {missing_return_links} missing return link(s), {unverified_targets} unverified target(s).",
        ]
        analyses: List[str] = []
        if not pages_with_hreflang:
            if overall_classification in (HreflangClusterClassification.SINGLE_LANGUAGE_SITE, HreflangClusterClassification.NOT_APPLICABLE):
                analyses.append(
                    "No hreflang annotations were observed and no multilingual/equivalent localized page clusters were detected; hreflang is not applicable."
                )
            elif overall_classification == HreflangClusterClassification.POTENTIAL_LOCALIZED_VARIANT_CLUSTER:
                analyses.append(
                    f"Detected {len(clusters)} candidate multilingual/localized cluster(s) without hreflang annotations."
                )
        else:
            analyses.append(
                f"Identified {len(clusters)} hreflang cluster(s) with {len([f for f in findings if f.severity in ('HIGH', 'MEDIUM')])} validation issue(s)."
            )

        unknowns: List[str] = []
        if unverified_targets > 0:
            unknowns.append(f"{unverified_targets} alternate hreflang target(s) were not crawled (cross-domain or outside crawl budget); reachability and reciprocal return links remain UNVERIFIED.")

        unavailable_items: List[str] = []
        if headers_unavailable_count > 0:
            unavailable_items.append(
                f"HTTP response headers were not collected for {headers_unavailable_count} page(s); HTTP Link header hreflang declarations on those pages are UNAVAILABLE."
            )

        limitations = [
            "HTML lang attributes are treated as advisory context only and not definitive language proof.",
            "Canonical observations reflect declared <link rel='canonical'> tags only and do not expose Google's internally selected canonical.",
        ]
        if site_crawl.completeness_status != "CRAWL_COMPLETE":
            limitations.append(
                f"Crawl completeness is '{site_crawl.completeness_status}'; uncrawled URLs may contain additional hreflang declarations or return links."
            )

        recommendations = list(dict.fromkeys(f.recommended_action for f in findings if f.recommended_action and f.severity in ("HIGH", "MEDIUM", "LOW")))

        ev = HreflangValidationEvidence(
            status=overall_status,
            scope="site",
            classification=overall_classification,
            provenance="hreflang_validation_analyzer",
            pages_inspected=len(page_evidences),
            pages_with_hreflang=len(pages_with_hreflang),
            pages_with_headers_unavailable=headers_unavailable_count,
            total_annotations_found=total_annotations,
            methods_observed=sorted(methods_global, key=lambda x: x.value),
            locales_observed=sorted(locales_global),
            has_x_default=bool(x_default_urls),
            x_default_urls=sorted(x_default_urls),
            valid_mutual_pairs_count=valid_mutual_pairs,
            missing_return_links_count=missing_return_links,
            unverified_targets_count=unverified_targets,
            page_evidences=page_evidences,
            clusters=clusters,
            findings=findings,
            facts=facts,
            observed_measurements=observed_measurements,
            analyses=analyses,
            recommendations=recommendations,
            unknowns=unknowns,
            unavailable_items=unavailable_items,
            limitations=limitations,
        )

        if assign_to_crawl:
            site_crawl.hreflang_intelligence = ev
        return ev

    @staticmethod
    def _diff_method_maps(
        name_a: str,
        map_a: Dict[str, Set[str]],
        name_b: str,
        map_b: Dict[str, Set[str]],
    ) -> List[str]:
        diffs: List[str] = []
        for loc in sorted(set(map_a.keys()) | set(map_b.keys())):
            va = sorted(map_a.get(loc, set()))
            vb = sorted(map_b.get(loc, set()))
            if va != vb:
                diffs.append(f"locale '{loc}': {name_a}={va or 'MISSING'} vs {name_b}={vb or 'MISSING'}")
        return diffs

    @staticmethod
    def _build_confirmed_clusters(
        pages_with_hreflang: List[HreflangPageEvidence],
        pairwise_by_edge: Dict[Tuple[str, str], HreflangPairwiseLinkStatus],
    ) -> List[HreflangClusterEvidence]:
        adj: Dict[str, Set[str]] = defaultdict(set)
        page_map = {p.canonical_identity: p for p in pages_with_hreflang}
        for p in pages_with_hreflang:
            u = p.canonical_identity
            adj[u].add(u)
            for t in p.targets:
                if t.canonical_identity:
                    adj[u].add(t.canonical_identity)
                    adj[t.canonical_identity].add(u)

        visited: Set[str] = set()
        clusters: List[HreflangClusterEvidence] = []
        cid = 0
        for node in sorted(page_map.keys()):
            if node in visited:
                continue
            cid += 1
            comp: List[str] = []
            stack = [node]
            while stack:
                curr = stack.pop()
                if curr in visited:
                    continue
                visited.add(curr)
                comp.append(curr)
                for nxt in sorted(adj.get(curr, set())):
                    if nxt not in visited:
                        stack.append(nxt)

            comp_sorted = sorted(comp)
            comp_set = set(comp_sorted)
            locales: Set[str] = set()
            methods: Set[HreflangSourceMethod] = set()
            xdef_url: Optional[str] = None
            self_ok = True

            for u in comp_sorted:
                pe = page_map.get(u)
                if pe:
                    methods.update(pe.methods_observed)
                    if pe.has_self_reference is False:
                        self_ok = False
                    if pe.x_default_target and not xdef_url:
                        xdef_url = pe.x_default_target
                    for a in pe.annotations:
                        if a.is_valid_locale and a.normalized_hreflang:
                            locales.add(a.normalized_hreflang)

            rels = [
                rel for (s, t), rel in sorted(pairwise_by_edge.items())
                if s in comp_set and t in comp_set
            ]
            mutual_cnt = sum(1 for r in rels if r.status == "MUTUAL_VALID")
            missing_cnt = sum(1 for r in rels if r.status in ("MISSING_RETURN_LINK", "CONFLICTING_RETURN_LOCALE"))
            unver_cnt = sum(1 for r in rels if r.status in ("TARGET_UNVERIFIED", "TARGET_BLOCKED_OR_UNAVAILABLE"))

            clusters.append(
                HreflangClusterEvidence(
                    cluster_id=f"HREFLANG-CLUSTER-{cid:03d}",
                    classification=HreflangClusterClassification.CONFIRMED_HREFLANG_CLUSTER,
                    pages=comp_sorted,
                    locales_observed=sorted(locales),
                    methods_observed=sorted(methods, key=lambda x: x.value),
                    x_default_url=xdef_url,
                    self_reference_complete=self_ok,
                    reciprocal_complete=(missing_cnt == 0 and unver_cnt == 0 and (len(rels) > 0 or (len(comp_sorted) == 1 and self_ok))),
                    valid_mutual_pairs_count=mutual_cnt,
                    missing_return_links_count=missing_cnt,
                    unverified_pairs_count=unver_cnt,
                    pairwise_relationships=rels,
                )
            )
        return clusters

    @staticmethod
    def _detect_potential_localized_clusters(
        crawled_pages: Dict[str, _CrawledPageInfo],
    ) -> Tuple[List[HreflangClusterEvidence], HreflangClusterClassification]:
        """
        Conservatively distinguish single-language sites (including regional city pages in the same language)
        from genuine multi-language localized variants missing hreflang.
        """
        if not crawled_pages:
            return [], HreflangClusterClassification.INSUFFICIENT_EVIDENCE

        # Collect base HTML language tags and explicit language path prefixes (/en/, /hi/, /fr/, /de/, /es/)
        base_langs: Set[str] = set()
        pages_by_stripped_path: Dict[str, List[Tuple[str, str]]] = defaultdict(list)

        for ident, info in crawled_pages.items():
            if info.crawl_status != CrawlStatus.FETCHED or info.status_code != 200:
                continue
            html_base = None
            if info.html_lang_attr:
                cand = info.html_lang_attr.split("-")[0].strip().lower()
                if cand in ISO_639_1_CODES:
                    html_base = cand
                    base_langs.add(cand)

            parsed = urlparse(info.url)
            segs = [s for s in parsed.path.split("/") if s]
            if segs:
                first_low = segs[0].lower()
                first_lang = first_low.split("-")[0]
                # Only treat first path segment as locale prefix if it is a valid ISO language AND
                # either matches html_lang or uses lang-region syntax (not city names)
                is_lang_prefix = (
                    (first_lang in ISO_639_1_CODES and len(first_low) == 2 and (html_base is None or html_base == first_lang))
                    or (
                        "-" in first_low
                        and len(first_low.split("-")) == 2
                        and first_low.split("-")[0] in ISO_639_1_CODES
                        and first_low.split("-")[1].upper() in ISO_3166_1_ALPHA2_CODES
                    )
                )
                if is_lang_prefix:
                    remainder = "/" + "/".join(segs[1:])
                    pages_by_stripped_path[remainder].append((first_low, ident))
                    base_langs.add(first_lang)

        # Require >= 2 distinct languages AND parallel localized URL structure to suggest a potential cluster
        clusters: List[HreflangClusterEvidence] = []
        cid = 0
        for remainder, items in sorted(pages_by_stripped_path.items()):
            distinct_locs = {loc for loc, _ in items}
            if len(distinct_locs) >= 2:
                cid += 1
                clusters.append(
                    HreflangClusterEvidence(
                        cluster_id=f"POTENTIAL-LOC-{cid:03d}",
                        classification=HreflangClusterClassification.POTENTIAL_LOCALIZED_VARIANT_CLUSTER,
                        pages=sorted(u for _, u in items),
                        locales_observed=sorted(distinct_locs),
                        notes=[f"Parallel localized path '{remainder}' observed across locales {sorted(distinct_locs)} without hreflang tags."],
                    )
                )

        if clusters:
            return clusters, HreflangClusterClassification.POTENTIAL_LOCALIZED_VARIANT_CLUSTER

        if len(base_langs) <= 1:
            return [], HreflangClusterClassification.SINGLE_LANGUAGE_SITE

        # Multiple html lang values observed without clear parallel path equivalence -> do not overclaim
        return [], HreflangClusterClassification.NOT_APPLICABLE
