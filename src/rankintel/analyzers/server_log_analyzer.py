"""
Milestone 8 - Server Log Intelligence Analyzer (`ServerLogIntelligenceAnalyzer`).

Deterministic, read-only analyzer for explicitly supplied web-server and CDN
access logs (Apache/Nginx Combined, JSON Lines, Custom Nginx formats, and
streaming gzip files).

Strictly enforces:
- Privacy-preserving IP pseudonymization (per-run ephemeral HMAC-SHA256 salt)
- Sensitive URL / referer query redaction and credential stripping
- Safe bounded streaming & path-traversal / archive guards
- Explicit separation of claimed vs independently verified crawler identities
- Honest temporal & coverage semantics (NOT_OBSERVED_IN_SUPPLIED_LOG_WINDOW)
- Zero automatic filesystem scanning, zero network calls, zero GSC OAuth triggers
- Formula invariance (overall/technical/GEO/trust/performance scores unchanged)
"""

from __future__ import annotations

import gzip
import hashlib
import hmac
import ipaddress
import json
import os
import random
import re
import shlex
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple, Union
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from rankintel.analyzers.indexability_engine import IndexabilityEngine
from rankintel.crawler.normalizer import TRACKING_QUERY_PARAMS, UrlNormalizer
from rankintel.models.schema import (
    CrawlEfficiencyEvidence,
    CrawlRecord,
    CrawlerClientCategory,
    CrawlerIdentityState,
    CrawlStatus,
    IndexabilityStatus,
    OnPageEvidence,
    ServerLogCrawlerIdentity,
    ServerLogCrawlCoverageEvidence,
    ServerLogDatasetMetadata,
    ServerLogFieldMapping,
    ServerLogFinding,
    ServerLogFormat,
    ServerLogIntelligenceEvidence,
    ServerLogParseEvidence,
    ServerLogRecord,
    ServerLogRequestSummary,
    ServerLogStatus,
    ServerLogTemporalSummary,
    ServerLogThresholds,
    ServerLogUrlSummary,
    SiteCrawlResult,
    TrustedProxyConfig,
)


_SENSITIVE_PARAM_NAMES = {
    "token", "access_token", "refresh_token", "id_token", "auth", "authorization",
    "api_key", "apikey", "key", "secret", "client_secret", "password", "passwd",
    "pwd", "session", "sessionid", "sess", "jsessionid", "phpsessid", "sid",
    "cookie", "sig", "signature", "credential", "private", "bearer", "jwt",
    "email", "e-mail", "mail", "phone", "mobile", "tel", "otp", "code",
    "verify", "verification", "reset_code", "ssn", "uid", "user_id", "account_id",
}

_SENSITIVE_PARAM_SUBSTRINGS = (
    "token", "passwd", "password", "pwd", "secret", "apikey", "api_key",
    "session", "auth", "credential", "jwt", "cookie", "otp", "email", "phone", "ssn",
)

_EMAIL_VALUE_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_JWT_VALUE_RE = re.compile(r"^eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
_ARCHIVE_EXTENSIONS = (".zip", ".tar", ".tgz", ".tar.gz", ".rar", ".7z", ".bz2", ".xz")

_COMBINED_LOG_RE = re.compile(
    r'^(?P<remote_addr>\S+)\s+(?P<ident>\S+)\s+(?P<remote_user>\S+)\s+'
    r'\[(?P<timestamp>[^\]]+)\]\s+"(?P<request>[^"]*)"\s+'
    r'(?P<status>\d{3}|-)\s+(?P<bytes>\d+|-)'
    r'(?:\s+"(?P<referer>[^"]*)"\s+"(?P<user_agent>[^"]*)")?'
    r'(?P<trailing>.*)$'
)


# ==============================================================================
# Stage 2: Privacy, Redaction & Safe File Access Guards
# ==============================================================================


class ServerLogPrivacyFilter:
    """Enforces IP pseudonymization, URL/referer redaction, and safe input validation."""

    def __init__(self, hash_salt: Optional[Union[str, bytes]] = None) -> None:
        if isinstance(hash_salt, str) and hash_salt:
            self._salt_bytes = hash_salt.encode("utf-8")
        elif isinstance(hash_salt, bytes) and hash_salt:
            self._salt_bytes = hash_salt
        else:
            # Per-run ephemeral cryptographic salt — never stored or printed
            self._salt_bytes = os.urandom(32)

    def pseudonymize_ip(self, raw_ip: Optional[str]) -> str:
        """Compute keyed HMAC-SHA256 pseudonym; raw IP is never emitted."""
        cleaned = (raw_ip or "").strip()
        if not cleaned or cleaned == "-":
            return "ip:unavailable"
        digest = hmac.new(self._salt_bytes, cleaned.encode("utf-8", errors="replace"), hashlib.sha256).hexdigest()
        return f"ip_hmac:{digest[:16]}"

    @staticmethod
    def parse_ip_safe(raw_val: Optional[str]) -> Optional[Union[ipaddress.IPv4Address, ipaddress.IPv6Address]]:
        if not raw_val:
            return None
        s = raw_val.strip()
        if not s or s == "-":
            return None
        if s.startswith("[") and "]" in s:
            s = s[1:s.index("]")]
        elif s.count(":") == 1 and "." in s:
            s = s.split(":", 1)[0]
        try:
            return ipaddress.ip_address(s)
        except ValueError:
            return None

    @staticmethod
    def anonymize_network_prefix(ip_obj: Optional[Union[ipaddress.IPv4Address, ipaddress.IPv6Address]]) -> Optional[str]:
        """Return safe coarse prefix (/24 IPv4, /48 IPv6) or None; never raw IP."""
        if ip_obj is None:
            return None
        try:
            if isinstance(ip_obj, ipaddress.IPv4Address):
                net = ipaddress.ip_network(f"{ip_obj}/24", strict=False)
                return str(net)
            net = ipaddress.ip_network(f"{ip_obj}/48", strict=False)
            return str(net)
        except ValueError:
            return None

    @classmethod
    def sanitize_url(cls, raw_url: Optional[str]) -> Tuple[str, int]:
        """
        Redact userinfo, sensitive query values, email/JWT literals, and fragments.
        Preserves safe parameter names and path structure.
        Returns (sanitized_url, redacted_param_count).
        """
        if not raw_url:
            return "", 0
        text = str(raw_url).strip()
        if not text or text == "-":
            return "", 0

        redacted_count = 0
        try:
            sp = urlsplit(text)
            netloc = sp.netloc
            if "@" in netloc:
                _, host = netloc.rsplit("@", 1)
                netloc = host
                redacted_count += 1

            query = ""
            if sp.query:
                redacted_pairs: List[Tuple[str, str]] = []
                for k, v in parse_qsl(sp.query, keep_blank_values=True):
                    k_low = k.lower().strip()
                    is_sens_key = (
                        k_low in _SENSITIVE_PARAM_NAMES
                        or any(tok in k_low for tok in _SENSITIVE_PARAM_SUBSTRINGS)
                    )
                    is_sens_val = bool(_EMAIL_VALUE_RE.match(v) or _JWT_VALUE_RE.match(v))
                    if is_sens_key or is_sens_val:
                        redacted_pairs.append((k, "[REDACTED]"))
                        redacted_count += 1
                    else:
                        redacted_pairs.append((k, v))
                query = urlencode(redacted_pairs)

            # Fragment dropped intentionally for privacy & canonical aggregation
            sanitized = urlunsplit((sp.scheme, netloc, sp.path or ("/" if netloc else ""), query, ""))
            return sanitized, redacted_count
        except Exception:
            return text[:180], redacted_count

    @staticmethod
    def validate_log_path(
        raw_path: Union[str, Path],
        allowed_base_dir: Optional[Union[str, Path]] = None,
        max_file_size_bytes: int = 100 * 1024 * 1024,
    ) -> Tuple[Optional[Path], Optional[str]]:
        """
        Validate explicit file path safely.
        Blocks null bytes, traversal segments, directories, archives, and oversized files.
        """
        raw_str = str(raw_path or "").strip()
        if not raw_str:
            return None, "Empty log path provided."
        if "\x00" in raw_str:
            return None, "Rejected unsafe path containing null byte."

        # Check explicit '..' traversal components before resolving
        raw_parts = Path(raw_str).parts
        if ".." in raw_parts:
            return None, f"Rejected path traversal segment ('..') in supplied path basename '{Path(raw_str).name}'."

        low_name = Path(raw_str).name.lower()
        if any(low_name.endswith(ext) for ext in _ARCHIVE_EXTENSIONS):
            return None, f"Rejected unsupported archive '{Path(raw_str).name}': extract explicitly; automatic archive extraction is disabled."

        try:
            p = Path(raw_str).resolve()
        except Exception:
            return None, "Unable to resolve supplied path safely."

        if allowed_base_dir is not None:
            try:
                base_resolved = Path(allowed_base_dir).resolve()
                p.relative_to(base_resolved)
            except Exception:
                return None, f"Rejected path outside configured allowed directory ('{p.name}')."

        if not p.exists():
            return None, f"Log file does not exist: '{p.name}'."
        if p.is_dir():
            return None, f"Rejected directory '{p.name}': recursive directory scanning is disabled; supply explicit file paths."
        if not p.is_file():
            return None, f"Rejected non-regular file: '{p.name}'."

        try:
            sz = p.stat().st_size
            if sz > max_file_size_bytes:
                return None, f"Rejected file '{p.name}' ({sz:,} bytes exceeds max_file_size_bytes={max_file_size_bytes:,})."
        except Exception as exc:
            return None, f"Unable to inspect file metadata for '{p.name}': {exc}."

        return p, None


# ==============================================================================
# Stage 3: Crawler Identity Classifier (User-Agent vs Verification Evidence)
# ==============================================================================


class CrawlerIdentityClassifier:
    """
    Deterministic UA family classifier + independent IP/CIDR verification.
    A User-Agent string NEVER establishes BOT_VERIFIED without verification data.
    """

    SEARCH_CRAWLER_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
        ("Google-InspectionTool", re.compile(r"Google-InspectionTool", re.I)),
        ("Storebot-Google", re.compile(r"Storebot-Google", re.I)),
        ("AdsBot-Google", re.compile(r"AdsBot-Google", re.I)),
        ("Googlebot", re.compile(r"\bGooglebot\b|Googlebot-", re.I)),
        ("Bingbot", re.compile(r"\bbingbot\b|msnbot|BingPreview", re.I)),
        ("Applebot", re.compile(r"Applebot(?!-Extended)", re.I)),
        ("DuckDuckBot", re.compile(r"DuckDuckBot", re.I)),
        ("Yahoo Slurp", re.compile(r"Yahoo!\s*Slurp|\bSlurp\b", re.I)),
        ("YandexBot", re.compile(r"YandexBot|YandexImages", re.I)),
        ("Baiduspider", re.compile(r"Baiduspider", re.I)),
    ]

    AI_CRAWLER_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
        ("OAI-SearchBot", re.compile(r"OAI-SearchBot", re.I)),
        ("ChatGPT-User", re.compile(r"ChatGPT-User", re.I)),
        ("GPTBot", re.compile(r"GPTBot", re.I)),
        ("PerplexityBot", re.compile(r"PerplexityBot|Perplexity-User", re.I)),
        ("Claude-SearchBot", re.compile(r"Claude-SearchBot", re.I)),
        ("ClaudeBot", re.compile(r"ClaudeBot|Claude-User", re.I)),
        ("Google-Extended", re.compile(r"Google-Extended", re.I)),
        ("Applebot-Extended", re.compile(r"Applebot-Extended", re.I)),
        ("CCBot", re.compile(r"\bCCBot\b", re.I)),
        ("FacebookBot", re.compile(r"FacebookBot|meta-externalagent", re.I)),
        ("cohere-ai", re.compile(r"cohere-ai", re.I)),
        ("Bytespider", re.compile(r"Bytespider", re.I)),
    ]

    OTHER_BOT_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
        ("AhrefsBot", re.compile(r"AhrefsBot", re.I)),
        ("SemrushBot", re.compile(r"SemrushBot", re.I)),
        ("MJ12bot", re.compile(r"MJ12bot", re.I)),
        ("DotBot", re.compile(r"DotBot", re.I)),
        ("PetalBot", re.compile(r"PetalBot", re.I)),
        ("Screaming Frog", re.compile(r"Screaming Frog", re.I)),
        ("curl", re.compile(r"^curl/|\bcurl/", re.I)),
        ("python-requests", re.compile(r"python-requests|python-urllib|httpx/", re.I)),
        ("Scrapy", re.compile(r"Scrapy/", re.I)),
    ]

    _GENERIC_BOT_RE = re.compile(r"bot\b|crawler|spider|scraper|headlesschrome", re.I)
    _BROWSER_LIKE_RE = re.compile(r"Mozilla/5\.0.*(?:Chrome/|Safari/|Firefox/|Edg/)", re.I)

    @classmethod
    def detect_ua_family(cls, user_agent: str) -> Tuple[str, CrawlerClientCategory]:
        ua = (user_agent or "").strip()
        if not ua or ua == "-":
            return "Unknown", CrawlerClientCategory.UNKNOWN_CLIENT

        for fam, pat in cls.AI_CRAWLER_PATTERNS:
            if pat.search(ua):
                return fam, CrawlerClientCategory.AI_CRAWLER

        for fam, pat in cls.SEARCH_CRAWLER_PATTERNS:
            if pat.search(ua):
                return fam, CrawlerClientCategory.SEARCH_CRAWLER

        for fam, pat in cls.OTHER_BOT_PATTERNS:
            if pat.search(ua):
                return fam, CrawlerClientCategory.OTHER_BOT

        if cls._GENERIC_BOT_RE.search(ua):
            return "GenericBot", CrawlerClientCategory.OTHER_BOT

        if cls._BROWSER_LIKE_RE.search(ua):
            # Explicitly NOT "confirmed human traffic" — only Browser-Like UA
            return "Browser-Like", CrawlerClientCategory.BROWSER_LIKE

        return "Unknown", CrawlerClientCategory.UNKNOWN_CLIENT

    @classmethod
    def classify(
        cls,
        user_agent: str,
        client_ip: Optional[Union[ipaddress.IPv4Address, ipaddress.IPv6Address]],
        trusted_networks_by_family: Dict[str, List[Union[ipaddress.IPv4Network, ipaddress.IPv6Network]]],
        verification_ip_set_by_family: Dict[str, Set[str]],
    ) -> ServerLogCrawlerIdentity:
        family, cat = cls.detect_ua_family(user_agent)

        if cat in (CrawlerClientCategory.SEARCH_CRAWLER, CrawlerClientCategory.AI_CRAWLER, CrawlerClientCategory.OTHER_BOT):
            fam_key = family.lower()
            nets = trusted_networks_by_family.get(fam_key) or []
            ip_set = verification_ip_set_by_family.get(fam_key) or set()

            if nets or ip_set:
                if client_ip is None:
                    return ServerLogCrawlerIdentity(
                        crawler_family=family,
                        client_category=cat,
                        verification_state=CrawlerIdentityState.IDENTITY_UNVERIFIED,
                        verification_method="missing_client_ip_for_verification",
                        spoofed_ua_suspected=False,
                    )
                ip_str = str(client_ip)
                in_set = ip_str in ip_set
                in_cidr = any(client_ip.version == n.version and client_ip in n for n in nets)
                if in_set or in_cidr:
                    method = "verification_dataset" if in_set else "user_supplied_trusted_cidr"
                    return ServerLogCrawlerIdentity(
                        crawler_family=family,
                        client_category=cat,
                        verification_state=CrawlerIdentityState.BOT_VERIFIED,
                        verification_method=method,
                        spoofed_ua_suspected=False,
                    )
                # Explicit trusted ranges exist for this family and this IP did NOT match -> suspected spoof!
                return ServerLogCrawlerIdentity(
                    crawler_family=family,
                    client_category=cat,
                    verification_state=CrawlerIdentityState.BOT_CLAIMED,
                    verification_method="failed_user_supplied_cidr_verification",
                    spoofed_ua_suspected=True,
                )

            # No verification dataset/CIDRs configured -> BOT_CLAIMED (never BOT_VERIFIED!)
            return ServerLogCrawlerIdentity(
                crawler_family=family,
                client_category=cat,
                verification_state=CrawlerIdentityState.BOT_CLAIMED,
                verification_method=None,
                spoofed_ua_suspected=False,
            )

        if cat == CrawlerClientCategory.UNKNOWN_CLIENT:
            return ServerLogCrawlerIdentity(
                crawler_family=family,
                client_category=cat,
                verification_state=CrawlerIdentityState.IDENTITY_UNVERIFIED,
            )

        return ServerLogCrawlerIdentity(
            crawler_family=family,
            client_category=cat,
            verification_state=CrawlerIdentityState.NON_BOT_OR_UNKNOWN,
        )


# ==============================================================================
# Stage 1: Streaming Multi-Format Log Parser
# ==============================================================================


class ServerLogParser:
    """Safe streaming parser for Combined, JSONL, and custom Nginx log formats."""

    _CLF_FORMATS = ("%d/%b/%Y:%H:%M:%S %z", "%d/%b/%Y:%H:%M:%S")
    _COMMON_DT_FORMATS = ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S")

    @classmethod
    def parse_timestamp(
        cls,
        raw_ts: Any,
        configured_tz: Optional[ZoneInfo] = None,
    ) -> Tuple[Optional[datetime], Optional[str], bool, bool]:
        """
        Parse timestamp safely.
        Returns (utc_datetime, original_tz_label, timezone_uncertain, valid).
        """
        if raw_ts is None or str(raw_ts).strip() in ("", "-"):
            return None, None, False, False

        if isinstance(raw_ts, (int, float)):
            try:
                val = float(raw_ts)
                if val > 1e12:
                    val /= 1000.0
                dt_utc = datetime.fromtimestamp(val, tz=timezone.utc)
                return dt_utc, "epoch_utc", False, True
            except Exception:
                return None, None, False, False

        s = str(raw_ts).strip()
        # Numeric epoch string
        if re.match(r"^\d{10}(?:\.\d+)?$", s) or re.match(r"^\d{13}$", s):
            try:
                val = float(s)
                if val > 1e12:
                    val /= 1000.0
                dt_utc = datetime.fromtimestamp(val, tz=timezone.utc)
                return dt_utc, "epoch_utc", False, True
            except Exception:
                return None, None, False, False

        dt: Optional[datetime] = None
        for fmt in cls._CLF_FORMATS + cls._COMMON_DT_FORMATS:
            try:
                dt = datetime.strptime(s, fmt)
                break
            except ValueError:
                continue

        if dt is None:
            try:
                iso_s = s[:-1] + "+00:00" if s.endswith("Z") else s
                dt = datetime.fromisoformat(iso_s)
            except ValueError:
                return None, None, False, False

        if dt.tzinfo is not None:
            orig_tz = dt.tzname() or str(dt.utcoffset())
            return dt.astimezone(timezone.utc), orig_tz, False, True

        # Naive timestamp -> apply configured_tz if supplied, otherwise uncertain
        if configured_tz is not None:
            localized = dt.replace(tzinfo=configured_tz)
            return localized.astimezone(timezone.utc), str(configured_tz), False, True

        return dt.replace(tzinfo=timezone.utc), "UNSPECIFIED", True, True

    @staticmethod
    def _extract_json_field(obj: Dict[str, Any], key_path: str) -> Any:
        if not key_path:
            return None
        if key_path in obj:
            return obj[key_path]
        if "." in key_path:
            cur: Any = obj
            for part in key_path.split("."):
                if isinstance(cur, dict) and part in cur:
                    cur = cur[part]
                else:
                    return None
            return cur
        return None

    @classmethod
    def _resolve_json_with_fallbacks(cls, obj: Dict[str, Any], primary: str, fallbacks: Tuple[str, ...]) -> Any:
        val = cls._extract_json_field(obj, primary)
        if val is not None:
            return val
        for fb in fallbacks:
            val = cls._extract_json_field(obj, fb)
            if val is not None:
                return val
        return None

    @classmethod
    def _parse_combined_line(cls, line: str) -> Optional[Dict[str, Any]]:
        m = _COMBINED_LOG_RE.match(line)
        if not m:
            return None
        req_str = m.group("request") or ""
        parts = req_str.split()
        method = parts[0].upper() if len(parts) >= 1 else ""
        target = parts[1] if len(parts) >= 2 else ""
        if not method or not target:
            return None

        bytes_raw = m.group("bytes")
        resp_bytes: Optional[int] = int(bytes_raw) if (bytes_raw and bytes_raw.isdigit()) else None

        duration_ms: Optional[float] = None
        trailing = (m.group("trailing") or "").strip()
        if trailing:
            # Look for a single optional numeric request_time at trailing end (seconds)
            tok0 = trailing.split()[0].strip('"')
            if re.match(r"^\d+(?:\.\d+)?$", tok0):
                try:
                    duration_ms = round(float(tok0) * 1000.0, 2)
                except ValueError:
                    duration_ms = None

        status_raw = m.group("status")
        if not status_raw or not status_raw.isdigit():
            return None

        return {
            "remote_addr": m.group("remote_addr"),
            "timestamp": m.group("timestamp"),
            "method": method,
            "url": target,
            "status": int(status_raw),
            "response_bytes": resp_bytes,
            "referer": m.group("referer"),
            "user_agent": m.group("user_agent") or "",
            "duration_ms": duration_ms,
            "forwarded_for": None,
        }

    @classmethod
    def _parse_jsonl_line(
        cls,
        line: str,
        mapping: ServerLogFieldMapping,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        try:
            obj = json.loads(line)
        except Exception:
            return None, "malformed_json"
        if not isinstance(obj, dict):
            return None, "malformed_json"

        ts = cls._resolve_json_with_fallbacks(obj, mapping.timestamp, ("time_local", "time_iso8601", "ts", "@timestamp", "time", "date"))
        ip_raw = cls._resolve_json_with_fallbacks(obj, mapping.remote_addr, ("client_ip", "remote_ip", "ip", "clientIp"))
        method_raw = cls._resolve_json_with_fallbacks(obj, mapping.method, ("method", "http_method", "verb"))
        url_raw = cls._resolve_json_with_fallbacks(obj, mapping.url, ("url", "uri", "request_uri", "path", "request"))
        status_raw = cls._resolve_json_with_fallbacks(obj, mapping.status, ("status", "status_code", "response_status"))
        bytes_raw = cls._resolve_json_with_fallbacks(obj, mapping.response_bytes, ("bytes", "response_bytes", "body_bytes_sent", "bytes_sent", "size"))
        ua_raw = cls._resolve_json_with_fallbacks(obj, mapping.user_agent, ("user_agent", "ua", "http_user_agent", "userAgent"))
        ref_raw = cls._resolve_json_with_fallbacks(obj, mapping.referer, ("referer", "referrer", "http_referer"))
        dur_raw = cls._resolve_json_with_fallbacks(obj, mapping.duration, ("request_time", "duration", "latency_ms", "response_time_ms", "upstream_response_time"))
        xff_raw = cls._resolve_json_with_fallbacks(obj, mapping.forwarded_for, ("x_forwarded_for", "http_x_forwarded_for", "X-Forwarded-For"))

        if url_raw is not None and not method_raw and " " in str(url_raw).strip():
            # Handle Nginx JSON `"request": "GET /foo HTTP/1.1"`
            req_parts = str(url_raw).strip().split()
            if len(req_parts) >= 2:
                method_raw = req_parts[0]
                url_raw = req_parts[1]

        if not ts or not url_raw or status_raw is None:
            return None, "missing_required_fields"

        try:
            status_int = int(status_raw)
        except Exception:
            return None, "invalid_status"

        resp_bytes: Optional[int] = None
        if bytes_raw is not None and str(bytes_raw).strip() not in ("", "-"):
            try:
                resp_bytes = int(bytes_raw)
            except Exception:
                resp_bytes = None

        duration_ms: Optional[float] = None
        if dur_raw is not None and str(dur_raw).strip() not in ("", "-"):
            try:
                d_val = float(dur_raw)
                duration_ms = round(d_val if mapping.duration_unit == "ms" else d_val * 1000.0, 2)
            except Exception:
                duration_ms = None

        return {
            "remote_addr": str(ip_raw) if ip_raw is not None else "",
            "timestamp": ts,
            "method": str(method_raw or "GET").upper(),
            "url": str(url_raw),
            "status": status_int,
            "response_bytes": resp_bytes,
            "referer": str(ref_raw) if ref_raw is not None else None,
            "user_agent": str(ua_raw) if ua_raw is not None else "",
            "duration_ms": duration_ms,
            "forwarded_for": str(xff_raw) if xff_raw is not None else None,
        }, None

    @classmethod
    def _parse_custom_nginx_line(
        cls,
        line: str,
        mapping: ServerLogFieldMapping,
        compiled_pattern: Optional[re.Pattern[str]],
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        raw_fields: Dict[str, Any] = {}
        if compiled_pattern is not None:
            m = compiled_pattern.match(line)
            if not m:
                return None, "custom_pattern_mismatch"
            raw_fields = m.groupdict()
        elif mapping.field_order:
            try:
                tokens = shlex.split(line) if mapping.delimiter == " " else line.split(mapping.delimiter)
            except Exception:
                tokens = line.split(mapping.delimiter)
            if len(tokens) < len(mapping.field_order):
                return None, "custom_field_count_mismatch"
            for idx, name in enumerate(mapping.field_order):
                raw_fields[name] = tokens[idx]
        else:
            return None, "custom_nginx_config_missing"

        ts = raw_fields.get(mapping.timestamp) or raw_fields.get("timestamp")
        ip_raw = raw_fields.get(mapping.remote_addr) or raw_fields.get("remote_addr")
        method_raw = raw_fields.get(mapping.method) or raw_fields.get("request_method") or raw_fields.get("method")
        url_raw = raw_fields.get(mapping.url) or raw_fields.get("request_uri") or raw_fields.get("request")
        status_raw = raw_fields.get(mapping.status) or raw_fields.get("status")
        bytes_raw = raw_fields.get(mapping.response_bytes) or raw_fields.get("body_bytes_sent")
        ua_raw = raw_fields.get(mapping.user_agent) or raw_fields.get("http_user_agent") or ""
        ref_raw = raw_fields.get(mapping.referer) or raw_fields.get("http_referer")
        dur_raw = raw_fields.get(mapping.duration) or raw_fields.get("request_time")
        xff_raw = raw_fields.get(mapping.forwarded_for) or raw_fields.get("http_x_forwarded_for")

        if url_raw and not method_raw and " " in str(url_raw):
            p = str(url_raw).split()
            if len(p) >= 2:
                method_raw, url_raw = p[0], p[1]

        if not ts or not url_raw or status_raw is None:
            return None, "missing_required_fields"
        try:
            status_int = int(status_raw)
        except Exception:
            return None, "invalid_status"

        resp_bytes = int(bytes_raw) if (bytes_raw is not None and str(bytes_raw).isdigit()) else None
        duration_ms: Optional[float] = None
        if dur_raw is not None and str(dur_raw).strip() not in ("", "-"):
            try:
                d_val = float(dur_raw)
                duration_ms = round(d_val if mapping.duration_unit == "ms" else d_val * 1000.0, 2)
            except Exception:
                duration_ms = None

        return {
            "remote_addr": str(ip_raw or ""),
            "timestamp": ts,
            "method": str(method_raw or "GET").upper(),
            "url": str(url_raw),
            "status": status_int,
            "response_bytes": resp_bytes,
            "referer": str(ref_raw) if ref_raw is not None else None,
            "user_agent": str(ua_raw or ""),
            "duration_ms": duration_ms,
            "forwarded_for": str(xff_raw) if xff_raw is not None else None,
        }, None

    @staticmethod
    def _open_stream(path: Path) -> Iterable[str]:
        if path.suffix.lower() == ".gz":
            return gzip.open(path, mode="rt", encoding="utf-8", errors="replace")
        return open(path, mode="rt", encoding="utf-8", errors="replace")


# ==============================================================================
# Stage 4-6: Aggregation, Crawl Correlation & Intelligence Analyzer
# ==============================================================================


class ServerLogIntelligenceAnalyzer:
    """Deterministic analyzer correlating operator-supplied access logs with crawl & sitemap evidence."""

    FORMULA_DEFINITIONS: Dict[str, str] = {
        "acceptance_rate": "total_accepted_requests / total_parsed_records (0.0 when 0 parsed)",
        "crawler_share_of_accepted_requests": "crawler_requests / total_accepted_requests",
        "avg_response_time_ms": "mean(duration_ms across duration_measured_requests); UNAVAILABLE when duration_measured_requests == 0 (never 0.0)",
        "p50_and_p95_response_time_ms": "empirical 50th/95th percentiles over measured response durations (bounded reservoir when >20,000 samples)",
        "repeated_url_requests_count": "sum(max(0, count - 1) for normalized URLs requested >1 time in observation window)",
        "bot_verification_rule": "BOT_VERIFIED only when IP matches explicit user-supplied trusted CIDRs/dataset for that crawler family; otherwise BOT_CLAIMED",
    }

    EXPECTED_FORMAT_GUIDE: str = (
        "Supply explicit local log export(s) via `--server-log <path>` (--log-format auto|combined|jsonl|custom_nginx). "
        "Supported formats: (1) Apache/Nginx Combined Access Log (`remote_addr - user [timestamp] \"METHOD /path HTTP/1.1\" status bytes \"referer\" \"user_agent\"`), "
        "(2) Structured JSON Lines (one JSON object per line with configurable field mapping for timestamp, remote_addr, method, url, status, body_bytes_sent, http_user_agent, http_referer, request_time), "
        "(3) Custom Nginx pattern via explicit regex/field_order mapping. Plain text and streaming `.gz` files are supported; no hosting APIs or local directories are scanned automatically."
    )

    @classmethod
    def build_not_configured(
        cls,
        target_url: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> ServerLogIntelligenceEvidence:
        """Return safe NOT_CONFIGURED status when no server-log files were supplied."""
        return ServerLogIntelligenceEvidence(
            status=ServerLogStatus.NOT_CONFIGURED,
            provenance="server_log_intelligence_analyzer",
            dataset_metadata=ServerLogDatasetMetadata(
                provenance="OPERATOR_SUPPLIED_SERVER_LOG",
                file_count=0,
            ),
            formula_definitions=dict(cls.FORMULA_DEFINITIONS),
            facts=[
                "No operator-supplied server or CDN access logs were configured for this audit."
            ],
            unknowns=[
                "Actual crawler hit volume, HTTP status distribution returned to crawlers, and server-side crawl traps are unknown without supplied access logs."
            ],
            unavailable_items=[
                "Server/CDN access-log dataset (requires explicit operator-provided file export)."
            ],
            limitations=[
                reason
                or (
                    f"Server log intelligence is NOT_CONFIGURED for {target_url or 'target site'}. "
                    "Public website crawling does not represent server-log activity, and absence of logs never indicates absence of search-engine crawling."
                )
            ],
            expected_format_guide=cls.EXPECTED_FORMAT_GUIDE,
        )

    @staticmethod
    def _categorize_path(url_path: str) -> str:
        low = (url_path or "/").lower()
        if any(low.endswith(ext) for ext in (".css", ".js", ".mjs", ".png", ".jpg", ".jpeg", ".webp", ".avif", ".svg", ".woff2", ".woff", ".ico")):
            return "static_asset"
        if low.endswith(".xml") or "sitemap" in low:
            return "sitemap_or_feed"
        if low.endswith("robots.txt"):
            return "robots_txt"
        if "/api/" in low or low.startswith("/api"):
            return "api_endpoint"
        return "document_or_route"

    @staticmethod
    def _compile_trusted_cidrs(
        trusted_crawler_cidrs: Optional[Dict[str, List[str]]],
    ) -> Tuple[Dict[str, List[Union[ipaddress.IPv4Network, ipaddress.IPv6Network]]], List[str]]:
        out: Dict[str, List[Union[ipaddress.IPv4Network, ipaddress.IPv6Network]]] = defaultdict(list)
        families: List[str] = []
        for fam, cidr_list in (trusted_crawler_cidrs or {}).items():
            f_low = str(fam).strip().lower()
            if not f_low:
                continue
            families.append(fam)
            for raw_cidr in cidr_list or []:
                try:
                    out[f_low].append(ipaddress.ip_network(str(raw_cidr).strip(), strict=False))
                except ValueError:
                    continue
        return out, sorted(set(families))

    @classmethod
    def analyze_logs(
        cls,
        log_paths: Optional[List[Union[str, Path]]] = None,
        target_url: Optional[str] = None,
        log_format: Union[str, ServerLogFormat] = ServerLogFormat.AUTO,
        field_mapping: Optional[ServerLogFieldMapping] = None,
        configured_timezone: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        compare_start_date: Optional[str] = None,
        compare_end_date: Optional[str] = None,
        trusted_crawler_cidrs: Optional[Dict[str, List[str]]] = None,
        verification_ips: Optional[Dict[str, Set[str]]] = None,
        trusted_proxy_config: Optional[TrustedProxyConfig] = None,
        thresholds: Optional[ServerLogThresholds] = None,
        site_crawl: Optional[SiteCrawlResult] = None,
        crawl_efficiency: Optional[CrawlEfficiencyEvidence] = None,
        on_page: Optional[OnPageEvidence] = None,
        hash_salt: Optional[Union[str, bytes]] = None,
        allowed_base_dir: Optional[Union[str, Path]] = None,
        capture_sample_records: int = 0,
    ) -> ServerLogIntelligenceEvidence:
        """
        Stream, sanitize, classify, aggregate, and correlate explicitly supplied access logs.
        """
        cfg = thresholds or ServerLogThresholds()
        mapping = field_mapping or ServerLogFieldMapping()
        proxy_cfg = trusted_proxy_config or TrustedProxyConfig()
        fmt = ServerLogFormat(log_format.lower()) if isinstance(log_format, str) else log_format

        if not log_paths:
            return cls.build_not_configured(target_url=target_url)

        tz_obj: Optional[ZoneInfo] = None
        tz_error: Optional[str] = None
        if configured_timezone:
            try:
                tz_obj = ZoneInfo(configured_timezone)
            except Exception:
                tz_error = f"Invalid configured timezone '{configured_timezone}'."

        if tz_error:
            return ServerLogIntelligenceEvidence(
                status=ServerLogStatus.ERROR,
                provenance="server_log_intelligence_analyzer",
                formula_definitions=dict(cls.FORMULA_DEFINITIONS),
                limitations=[tz_error],
                unknowns=[tz_error],
            )

        compiled_custom: Optional[re.Pattern[str]] = None
        if mapping.custom_pattern:
            try:
                compiled_custom = re.compile(mapping.custom_pattern)
            except re.error as exc:
                return ServerLogIntelligenceEvidence(
                    status=ServerLogStatus.ERROR,
                    provenance="server_log_intelligence_analyzer",
                    formula_definitions=dict(cls.FORMULA_DEFINITIONS),
                    limitations=[f"Invalid custom_pattern regex: {exc}"],
                )

        privacy = ServerLogPrivacyFilter(hash_salt=hash_salt)
        trusted_nets, trusted_families = cls._compile_trusted_cidrs(trusted_crawler_cidrs)
        ip_sets_norm: Dict[str, Set[str]] = {
            str(k).strip().lower(): {str(x).strip() for x in v}
            for k, v in (verification_ips or {}).items()
        }
        trusted_proxy_nets: List[Union[ipaddress.IPv4Network, ipaddress.IPv6Network]] = []
        for c_str in proxy_cfg.trusted_proxy_cidrs or []:
            try:
                trusted_proxy_nets.append(ipaddress.ip_network(str(c_str).strip(), strict=False))
            except ValueError:
                continue

        # Target origin for resolving relative paths in server logs cleanly
        base_scheme = "https"
        base_netloc = ""
        if target_url:
            sp_t = urlsplit(target_url if target_url.startswith("http") else f"https://{target_url}")
            base_scheme = sp_t.scheme or "https"
            base_netloc = sp_t.netloc

        parse_ev = ServerLogParseEvidence()
        valid_paths: List[Path] = []
        for raw_p in log_paths:
            resolved_p, err = ServerLogPrivacyFilter.validate_log_path(
                raw_p,
                allowed_base_dir=allowed_base_dir,
                max_file_size_bytes=cfg.max_file_size_bytes,
            )
            if err or resolved_p is None:
                parse_ev.rejected_file_errors.append(err or "Invalid log path.")
            else:
                valid_paths.append(resolved_p)

        if not valid_paths:
            return ServerLogIntelligenceEvidence(
                status=ServerLogStatus.ERROR,
                provenance="server_log_intelligence_analyzer",
                dataset_metadata=ServerLogDatasetMetadata(
                    file_count=0,
                    configured_timezone=configured_timezone,
                    record_limit_applied=cfg.max_records,
                    max_file_size_bytes=cfg.max_file_size_bytes,
                ),
                parse_evidence=parse_ev,
                formula_definitions=dict(cls.FORMULA_DEFINITIONS),
                unknowns=["All supplied server-log paths were invalid, rejected, or inaccessible."],
                limitations=list(parse_ev.rejected_file_errors),
                expected_format_guide=cls.EXPECTED_FORMAT_GUIDE,
            )

        # Streaming aggregation accumulators (memory-bounded O(unique_urls + unique_days))
        formats_seen: Set[str] = set()
        min_dt_utc: Optional[datetime] = None
        max_dt_utc: Optional[datetime] = None
        truncated_by_limit = False

        req_by_family: Counter[str] = Counter()
        req_by_ver_state: Counter[str] = Counter()
        req_by_client_cat: Counter[str] = Counter()
        req_by_status_fam: Counter[str] = Counter()
        req_by_status_code: Counter[str] = Counter()
        req_by_method: Counter[str] = Counter()

        bytes_total = 0
        bytes_measured = 0
        bytes_missing = 0

        dur_sum = 0.0
        dur_count = 0
        dur_reservoir: List[float] = []
        _MAX_RESERVOIR = 20_000
        rng = random.Random(42)  # Deterministic reservoir sampling

        redirect_reqs = 0
        err_4xx = 0
        err_5xx = 0
        query_param_reqs = 0
        spoofed_ua_reqs = 0

        url_stats: Dict[str, Dict[str, Any]] = {}
        param_path_variants: Dict[str, Set[str]] = defaultdict(set)
        tracking_param_reqs: Dict[str, int] = Counter()

        req_by_day: Counter[str] = Counter()
        crawler_by_day: Counter[str] = Counter()
        err_by_day: Counter[str] = Counter()
        req_by_hour: Counter[str] = Counter()

        # Baseline vs current temporal buckets (when compare dates are supplied)
        comp_stats = {
            "base_days": set(), "curr_days": set(),
            "base_reqs": 0, "curr_reqs": 0,
            "base_crawler": 0, "curr_crawler": 0,
            "base_err": 0, "curr_err": 0,
        }

        sample_records: List[ServerLogRecord] = []

        for file_path in valid_paths:
            file_label = file_path.name
            active_fmt = fmt
            try:
                with ServerLogParser._open_stream(file_path) as fh:
                    while True:
                        raw_line = fh.readline(cfg.max_line_bytes + 2)
                        if not raw_line:
                            break
                        if parse_ev.total_accepted_records >= cfg.max_records:
                            truncated_by_limit = True
                            break

                        parse_ev.total_lines_read += 1
                        if len(raw_line.encode("utf-8", errors="replace")) > cfg.max_line_bytes:
                            parse_ev.oversized_lines_rejected += 1
                            parse_ev.total_rejected_or_malformed += 1
                            parse_ev.parse_errors_summary["oversized_line"] = (
                                parse_ev.parse_errors_summary.get("oversized_line", 0) + 1
                            )
                            # Flush remaining line tail if newline was not reached
                            while not raw_line.endswith("\n"):
                                chunk = fh.readline(cfg.max_line_bytes + 2)
                                if not chunk:
                                    break
                                raw_line = chunk
                            continue

                        line = raw_line.strip()
                        if not line or line.startswith("#"):
                            continue

                        parse_ev.total_parsed_records += 1

                        if active_fmt == ServerLogFormat.AUTO:
                            if line.startswith("{"):
                                active_fmt = ServerLogFormat.JSONL
                            elif _COMBINED_LOG_RE.match(line):
                                active_fmt = ServerLogFormat.COMBINED
                            elif compiled_custom is not None or mapping.field_order:
                                active_fmt = ServerLogFormat.CUSTOM_NGINX
                            else:
                                parse_ev.total_rejected_or_malformed += 1
                                parse_ev.parse_errors_summary["unsupported_or_unrecognized_format"] = (
                                    parse_ev.parse_errors_summary.get("unsupported_or_unrecognized_format", 0) + 1
                                )
                                continue

                        formats_seen.add(active_fmt.value)

                        parsed_row: Optional[Dict[str, Any]] = None
                        err_code: Optional[str] = None
                        if active_fmt == ServerLogFormat.COMBINED:
                            parsed_row = ServerLogParser._parse_combined_line(line)
                            if parsed_row is None:
                                err_code = "malformed_combined_format"
                        elif active_fmt == ServerLogFormat.JSONL:
                            parsed_row, err_code = ServerLogParser._parse_jsonl_line(line, mapping)
                        elif active_fmt == ServerLogFormat.CUSTOM_NGINX:
                            parsed_row, err_code = ServerLogParser._parse_custom_nginx_line(line, mapping, compiled_custom)

                        if parsed_row is None:
                            parse_ev.total_rejected_or_malformed += 1
                            key = err_code or "parse_error"
                            parse_ev.parse_errors_summary[key] = parse_ev.parse_errors_summary.get(key, 0) + 1
                            if key == "malformed_json":
                                parse_ev.malformed_json_count += 1
                            continue

                        dt_utc, orig_tz, tz_uncertain, ts_valid = ServerLogParser.parse_timestamp(
                            parsed_row["timestamp"], configured_tz=tz_obj
                        )
                        if not ts_valid or dt_utc is None:
                            parse_ev.total_rejected_or_malformed += 1
                            parse_ev.malformed_timestamp_count += 1
                            parse_ev.parse_errors_summary["malformed_timestamp"] = (
                                parse_ev.parse_errors_summary.get("malformed_timestamp", 0) + 1
                            )
                            continue

                        if tz_uncertain:
                            parse_ev.missing_timezone_count += 1

                        day_str = dt_utc.strftime("%Y-%m-%d")
                        # Handle optional date window filtering (inclusive; also capture compare window if distinct!)
                        in_compare_window = bool(
                            compare_start_date and compare_end_date and (compare_start_date <= day_str <= compare_end_date)
                        )
                        in_primary_window = True
                        if start_date and day_str < start_date:
                            in_primary_window = False
                        if end_date and day_str > end_date:
                            in_primary_window = False

                        # Effective client IP (memory-only for verification; NEVER output raw IP)
                        direct_ip = ServerLogPrivacyFilter.parse_ip_safe(parsed_row.get("remote_addr"))
                        effective_ip = direct_ip
                        xff_ignored = False
                        raw_xff = parsed_row.get("forwarded_for")
                        if raw_xff and str(raw_xff).strip() not in ("", "-"):
                            can_trust_xff = False
                            if proxy_cfg.trust_x_forwarded_for:
                                if not trusted_proxy_nets:
                                    can_trust_xff = True
                                elif direct_ip is not None and any(
                                    direct_ip.version == n.version and direct_ip in n for n in trusted_proxy_nets
                                ):
                                    can_trust_xff = True
                            if can_trust_xff:
                                first_hop = str(raw_xff).split(",")[0].strip()
                                parsed_xff = ServerLogPrivacyFilter.parse_ip_safe(first_hop)
                                if parsed_xff is not None:
                                    effective_ip = parsed_xff
                                else:
                                    xff_ignored = True
                            else:
                                xff_ignored = True
                                parse_ev.forwarded_headers_ignored_count += 1

                        # Classify crawler identity in memory before discarding raw IP
                        ua_raw = parsed_row.get("user_agent") or ""
                        identity = CrawlerIdentityClassifier.classify(
                            ua_raw,
                            effective_ip,
                            trusted_nets,
                            ip_sets_norm,
                        )
                        is_crawler_claimed_or_verified = identity.client_category in (
                            CrawlerClientCategory.SEARCH_CRAWLER,
                            CrawlerClientCategory.AI_CRAWLER,
                            CrawlerClientCategory.OTHER_BOT,
                        )
                        status_code = int(parsed_row["status"])
                        if in_compare_window:
                            comp_stats["base_days"].add(day_str)
                            comp_stats["base_reqs"] += 1
                            if is_crawler_claimed_or_verified:
                                comp_stats["base_crawler"] += 1
                            if status_code >= 400:
                                comp_stats["base_err"] += 1
                        if not in_primary_window:
                            parse_ev.filtered_out_by_date_window += 1
                            continue

                        if compare_start_date and compare_end_date:
                            comp_stats["curr_days"].add(day_str)
                            comp_stats["curr_reqs"] += 1
                            if is_crawler_claimed_or_verified:
                                comp_stats["curr_crawler"] += 1
                            if status_code >= 400:
                                comp_stats["curr_err"] += 1

                        parse_ev.total_accepted_records += 1

                        if min_dt_utc is None or dt_utc < min_dt_utc:
                            min_dt_utc = dt_utc
                        if max_dt_utc is None or dt_utc > max_dt_utc:
                            max_dt_utc = dt_utc

                        # Sanitize URL & Referer immediately
                        raw_target_url = str(parsed_row["url"]).strip()
                        if raw_target_url.startswith("/") and base_netloc:
                            resolved_target = urljoin(f"{base_scheme}://{base_netloc}", raw_target_url)
                        else:
                            resolved_target = raw_target_url

                        sanitized_url, red_cnt = ServerLogPrivacyFilter.sanitize_url(resolved_target)
                        parse_ev.sensitive_params_redacted_count += red_cnt

                        norm_url = UrlNormalizer.normalize_for_crawl(sanitized_url) or sanitized_url
                        id_url = UrlNormalizer.get_url_identity(sanitized_url) or norm_url

                        sanitized_ref: Optional[str] = None
                        if parsed_row.get("referer") and str(parsed_row["referer"]).strip() not in ("", "-"):
                            s_ref, ref_red = ServerLogPrivacyFilter.sanitize_url(parsed_row["referer"])
                            sanitized_ref = s_ref or None
                            if ref_red > 0:
                                parse_ev.sensitive_referers_redacted_count += 1

                        sp_u = urlsplit(sanitized_url)
                        url_path = sp_u.path or "/"
                        q_pairs = parse_qsl(sp_u.query, keep_blank_values=True) if sp_u.query else []
                        q_names = sorted({k for k, _ in q_pairs})
                        has_q = bool(sp_u.query)

                        status_fam = (
                            f"{status_code // 100}xx" if 100 <= status_code < 600 else "other"
                        )
                        req_by_family[identity.crawler_family] += 1
                        req_by_ver_state[identity.verification_state.value] += 1
                        req_by_client_cat[identity.client_category.value] += 1
                        req_by_status_fam[status_fam] += 1
                        req_by_status_code[str(status_code)] += 1
                        req_by_method[parsed_row["method"]] += 1

                        if identity.spoofed_ua_suspected:
                            spoofed_ua_reqs += 1
                        if 300 <= status_code < 400:
                            redirect_reqs += 1
                        elif 400 <= status_code < 500:
                            err_4xx += 1
                        elif 500 <= status_code < 600:
                            err_5xx += 1

                        if has_q:
                            query_param_reqs += 1
                            base_p = urlunsplit((sp_u.scheme, sp_u.netloc, url_path, "", ""))
                            param_path_variants[base_p].add(sanitized_url)
                            for k, _ in q_pairs:
                                if k.lower() in TRACKING_QUERY_PARAMS or k.lower().startswith("utm_"):
                                    tracking_param_reqs[norm_url] += 1
                                    break

                        rb = parsed_row.get("response_bytes")
                        if rb is not None:
                            bytes_total += rb
                            bytes_measured += 1
                        else:
                            bytes_missing += 1

                        dur_ms = parsed_row.get("duration_ms")
                        if dur_ms is not None:
                            dur_sum += dur_ms
                            dur_count += 1
                            if len(dur_reservoir) < _MAX_RESERVOIR:
                                dur_reservoir.append(dur_ms)
                            else:
                                j = rng.randint(0, dur_count - 1)
                                if j < _MAX_RESERVOIR:
                                    dur_reservoir[j] = dur_ms

                        req_by_day[day_str] += 1
                        req_by_hour[dt_utc.strftime("%H")] += 1
                        if is_crawler_claimed_or_verified:
                            crawler_by_day[day_str] += 1
                        if status_code >= 400:
                            err_by_day[day_str] += 1

                        # Aggregate URL-level stats keyed by normalized_url (preserving query vs canonical separation)
                        u_key = norm_url
                        bucket = url_stats.get(u_key)
                        if bucket is None:
                            bucket = {
                                "normalized_url": u_key,
                                "identity_url": id_url,
                                "url_path": url_path,
                                "total_requests": 0,
                                "crawler_requests": 0,
                                "verified_requests": 0,
                                "status_counts": Counter(),
                                "families": Counter(),
                                "bytes_total": 0,
                                "bytes_measured": 0,
                                "dur_sum": 0.0,
                                "dur_cnt": 0,
                                "is_query_variant": has_q,
                            }
                            url_stats[u_key] = bucket

                        bucket["total_requests"] += 1
                        if is_crawler_claimed_or_verified:
                            bucket["crawler_requests"] += 1
                        if identity.verification_state == CrawlerIdentityState.BOT_VERIFIED:
                            bucket["verified_requests"] += 1
                        bucket["status_counts"][str(status_code)] += 1
                        bucket["families"][identity.crawler_family] += 1
                        if rb is not None:
                            bucket["bytes_total"] += rb
                            bucket["bytes_measured"] += 1
                        if dur_ms is not None:
                            bucket["dur_sum"] += dur_ms
                            bucket["dur_cnt"] += 1

                        if capture_sample_records > 0 and len(sample_records) < capture_sample_records:
                            sample_records.append(
                                ServerLogRecord(
                                    timestamp_utc=dt_utc.isoformat(),
                                    original_timezone=orig_tz,
                                    timezone_uncertain=tz_uncertain,
                                    client_pseudonym_id=privacy.pseudonymize_ip(str(effective_ip) if effective_ip else None),
                                    client_network_prefix=ServerLogPrivacyFilter.anonymize_network_prefix(effective_ip),
                                    forwarded_header_ignored=xff_ignored,
                                    method=parsed_row["method"],
                                    sanitized_url=sanitized_url,
                                    normalized_url=norm_url,
                                    identity_url=id_url,
                                    url_path=url_path,
                                    has_query_params=has_q,
                                    query_param_names=q_names,
                                    status_code=status_code,
                                    status_family=status_fam,
                                    response_bytes=rb,
                                    duration_ms=dur_ms,
                                    sanitized_referer=sanitized_ref,
                                    user_agent=ua_raw[:300],
                                    crawler_identity=identity,
                                    source_file_label=file_label,
                                )
                            )
            except Exception as exc:
                parse_ev.rejected_file_errors.append(f"Failed reading '{file_label}': {exc}")

        if parse_ev.total_accepted_records == 0:
            st = (
                ServerLogStatus.ERROR
                if parse_ev.rejected_file_errors and parse_ev.total_parsed_records == 0
                else ServerLogStatus.INSUFFICIENT_EVIDENCE
            )
            return ServerLogIntelligenceEvidence(
                status=st,
                provenance="server_log_intelligence_analyzer",
                dataset_metadata=ServerLogDatasetMetadata(
                    file_names=[p.name for p in valid_paths],
                    file_count=len(valid_paths),
                    format_detected=",".join(sorted(formats_seen)) or fmt.value,
                    configured_timezone=configured_timezone,
                    timestamp_timezone_uncertain=parse_ev.missing_timezone_count > 0,
                    requested_start_date=start_date,
                    requested_end_date=end_date,
                    compare_start_date=compare_start_date,
                    compare_end_date=compare_end_date,
                    record_limit_applied=cfg.max_records,
                    max_file_size_bytes=cfg.max_file_size_bytes,
                    trusted_cidrs_configured_for=trusted_families,
                    trusted_proxy_enabled=proxy_cfg.trust_x_forwarded_for,
                ),
                parse_evidence=parse_ev,
                formula_definitions=dict(cls.FORMULA_DEFINITIONS),
                unknowns=["Zero log records matched acceptance & date-window criteria."],
                limitations=parse_ev.rejected_file_errors + ["No accepted log records were available for aggregation."],
            )

        # Compute percentiles and summary metrics
        avg_dur = round(dur_sum / dur_count, 2) if dur_count > 0 else None
        p50_dur: Optional[float] = None
        p95_dur: Optional[float] = None
        if dur_reservoir:
            sorted_d = sorted(dur_reservoir)
            n_d = len(sorted_d)
            p50_dur = round(sorted_d[min(n_d - 1, int(0.50 * (n_d - 1)))], 2)
            p95_dur = round(sorted_d[min(n_d - 1, int(0.95 * (n_d - 1)))], 2)

        repeated_reqs = sum(max(0, b["total_requests"] - 1) for b in url_stats.values())

        req_summary = ServerLogRequestSummary(
            total_accepted_requests=parse_ev.total_accepted_records,
            distinct_normalized_urls=len(url_stats),
            requests_by_crawler_family=dict(req_by_family.most_common()),
            requests_by_verification_state=dict(req_by_ver_state),
            requests_by_client_category=dict(req_by_client_cat),
            requests_by_status_family=dict(req_by_status_fam),
            requests_by_status_code=dict(req_by_status_code.most_common()),
            requests_by_method=dict(req_by_method.most_common()),
            total_response_bytes=bytes_total if bytes_measured > 0 else None,
            bytes_measured_requests=bytes_measured,
            bytes_missing_requests=bytes_missing,
            response_time_status="AVAILABLE" if dur_count > 0 else "UNAVAILABLE",
            avg_response_time_ms=avg_dur,
            p50_response_time_ms=p50_dur,
            p95_response_time_ms=p95_dur,
            duration_measured_requests=dur_count,
            redirect_requests_count=redirect_reqs,
            error_4xx_count=err_4xx,
            error_5xx_count=err_5xx,
            query_parameter_requests_count=query_param_reqs,
            repeated_url_requests_count=repeated_reqs,
            spoofed_ua_suspected_requests=spoofed_ua_reqs,
        )

        # Temporal analysis (spike detection & period comparison)
        spike_days: List[Dict[str, Any]] = []
        if len(req_by_day) >= 3:
            day_items = sorted(req_by_day.items())
            for d_str, d_cnt in day_items:
                others = sorted(v for k, v in day_items if k != d_str)
                med = others[len(others) // 2] if others else 0
                if med > 0 and d_cnt >= cfg.spike_multiplier_threshold * med and d_cnt >= 5:
                    spike_days.append(
                        {
                            "date": d_str,
                            "request_count": d_cnt,
                            "baseline_median": med,
                            "ratio_to_median": round(d_cnt / med, 2),
                        }
                    )

        period_comp: Optional[Dict[str, Any]] = None
        if compare_start_date and compare_end_date:
            b_days = len(comp_stats["base_days"])
            c_days = len(comp_stats["curr_days"])
            comparable = (
                b_days >= cfg.min_days_for_trend_comparison
                and c_days >= cfg.min_days_for_trend_comparison
                and b_days == c_days
            )
            caveat = (
                "Comparable multi-day windows."
                if comparable
                else (
                    f"Asymmetric or small sample coverage (baseline {b_days} active day(s) vs current {c_days} active day(s)); "
                    "do not infer long-term trends from unequal or partial-day log windows."
                )
            )
            period_comp = {
                "baseline_window": f"{compare_start_date}..{compare_end_date}",
                "current_window": f"{start_date or min_dt_utc.strftime('%Y-%m-%d')}..{end_date or max_dt_utc.strftime('%Y-%m-%d')}",
                "baseline_active_days": b_days,
                "current_active_days": c_days,
                "baseline_requests": comp_stats["base_reqs"],
                "current_requests": comp_stats["curr_reqs"],
                "baseline_crawler_requests": comp_stats["base_crawler"],
                "current_crawler_requests": comp_stats["curr_crawler"],
                "baseline_error_requests": comp_stats["base_err"],
                "current_error_requests": comp_stats["curr_err"],
                "comparable_coverage": comparable,
                "coverage_disclosure": caveat,
            }

        temporal_summary = ServerLogTemporalSummary(
            requests_by_day=dict(sorted(req_by_day.items())),
            crawler_requests_by_day=dict(sorted(crawler_by_day.items())),
            errors_4xx_5xx_by_day=dict(sorted(err_by_day.items())),
            requests_by_hour_utc=dict(sorted(req_by_hour.items())),
            spike_days=spike_days,
            period_comparison=period_comp,
        )

        # ------------------------------------------------------------------
        # Stage 5: Correlate with Sitemap, Crawl & Indexability Evidence
        # ------------------------------------------------------------------
        crawled_map: Dict[str, CrawlRecord] = {}
        noindex_urls: Set[str] = set()
        non_canonical_targets: Dict[str, str] = {}
        redirect_targets: Dict[str, str] = {}
        blocked_crawl_urls: Set[str] = set()
        sitemap_urls: Set[str] = set()

        if site_crawl is not None:
            sr = site_crawl.sitemap_reconciliation
            if sr and sr.sitemap_urls:
                for sm_k, sm_rec in sr.sitemap_urls.items():
                    raw_sm = getattr(sm_rec, "loc", None) or sm_k
                    sm_norm = UrlNormalizer.normalize_for_crawl(raw_sm) or raw_sm
                    sitemap_urls.add(sm_norm)

            for rec in site_crawl.crawl_records or []:
                norm_r = UrlNormalizer.normalize_for_crawl(rec.url) or rec.url
                crawled_map[norm_r] = rec
                if rec.crawl_status == CrawlStatus.BLOCKED or rec.status_code in (403, 429):
                    blocked_crawl_urls.add(norm_r)
                if (300 <= int(rec.status_code or 0) < 400) or rec.redirect_url:
                    redirect_targets[norm_r] = rec.redirect_url or "3xx"
                if rec.raw_html:
                    if any("noindex" in str(d).lower() for d in IndexabilityEngine.parse_meta_robots(rec.raw_html)):
                        noindex_urls.add(norm_r)
                    can = IndexabilityEngine.parse_canonical_tag(rec.raw_html, rec.redirect_url or rec.url)
                    if can:
                        can_n = UrlNormalizer.normalize_for_crawl(can, parent_url=rec.url) or can
                        if can_n != norm_r:
                            non_canonical_targets[norm_r] = can_n
                if rec.response_headers:
                    if any("noindex" in str(d).lower() for d in IndexabilityEngine.parse_x_robots_tag(rec.response_headers)):
                        noindex_urls.add(norm_r)

            for _k, elig in (site_crawl.search_eligibility or {}).items():
                eu = UrlNormalizer.normalize_for_crawl(getattr(elig, "url", ""))
                if eu and getattr(elig, "indexability", None) == IndexabilityStatus.NOINDEX:
                    noindex_urls.add(eu)

            for _k, cc in (site_crawl.canonical_chains or {}).items():
                su = UrlNormalizer.normalize_for_crawl(getattr(cc, "source_url", ""))
                fc = UrlNormalizer.normalize_for_crawl(getattr(cc, "final_canonical", "") or getattr(cc, "declared_canonical", ""))
                if su and fc and fc != su:
                    non_canonical_targets[su] = fc

        if on_page is not None and on_page.url:
            on_norm = UrlNormalizer.normalize_for_crawl(on_page.url) or on_page.url
            if on_page.canonical_url:
                can_n = UrlNormalizer.normalize_for_crawl(on_page.canonical_url) or on_page.canonical_url
                if can_n != on_norm:
                    non_canonical_targets[on_norm] = can_n

        crawl_avail = bool(crawled_map)
        sitemap_avail = bool(sitemap_urls)

        # Build ServerLogUrlSummary list
        url_summaries: List[ServerLogUrlSummary] = []
        observed_log_urls = set(url_stats.keys())
        observed_crawler_urls = {u for u, b in url_stats.items() if b["crawler_requests"] > 0}

        redirect_alias_reqs: List[Dict[str, Any]] = []
        non_canonical_reqs: List[Dict[str, Any]] = []
        noindex_reqs: List[Dict[str, Any]] = []
        param_reqs_list: List[Dict[str, Any]] = []

        for u, b in url_stats.items():
            in_sm = (u in sitemap_urls) if sitemap_avail else None
            in_cr = (u in crawled_map) if crawl_avail else None

            if u in blocked_crawl_urls:
                c_label = "BLOCKED_OR_UNAVAILABLE_TO_RANKINTEL"
            elif b["crawler_requests"] > 0 and in_cr is True:
                c_label = "OBSERVED_CRAWLER_REQUEST"
            elif b["crawler_requests"] > 0 and crawl_avail and in_cr is False:
                c_label = "ABSENT_FROM_CRAWL_EVIDENCE"
            elif b["crawler_requests"] > 0:
                c_label = "OBSERVED_CRAWLER_REQUEST"
            else:
                c_label = "NO_CRAWLER_UA_REQUEST_IN_LOG"

            if not crawl_avail and u not in noindex_urls:
                # Explicitly reflect unknown indexability when no crawl evidence exists
                pass

            usum = ServerLogUrlSummary(
                normalized_url=u,
                url_path=b["url_path"],
                content_category=cls._categorize_path(b["url_path"]),
                total_requests=b["total_requests"],
                crawler_claimed_or_verified_requests=b["crawler_requests"],
                verified_crawler_requests=b["verified_requests"],
                status_counts=dict(b["status_counts"]),
                crawler_families=dict(b["families"]),
                total_response_bytes=b["bytes_total"] if b["bytes_measured"] > 0 else None,
                avg_response_time_ms=round(b["dur_sum"] / b["dur_cnt"], 2) if b["dur_cnt"] > 0 else None,
                is_query_variant=b["is_query_variant"],
                in_sitemap=in_sm,
                in_site_crawl=in_cr,
                crawl_status_label=c_label,
            )
            url_summaries.append(usum)

            # Collect correlation anomalies (for crawler-requested or all redirect/noindex)
            has_3xx = any(sc.startswith("3") for sc in b["status_counts"])
            if b["crawler_requests"] > 0 and (has_3xx or u in redirect_targets):
                redirect_alias_reqs.append(
                    {
                        "url": u,
                        "crawler_requests": b["crawler_requests"],
                        "status_counts": dict(b["status_counts"]),
                        "known_redirect_target": redirect_targets.get(u),
                    }
                )
            if b["crawler_requests"] > 0 and u in non_canonical_targets:
                non_canonical_reqs.append(
                    {
                        "url": u,
                        "crawler_requests": b["crawler_requests"],
                        "canonical_target": non_canonical_targets[u],
                    }
                )
            if b["crawler_requests"] > 0 and u in noindex_urls:
                noindex_reqs.append(
                    {
                        "url": u,
                        "crawler_requests": b["crawler_requests"],
                    }
                )
            if b["is_query_variant"] and b["crawler_requests"] > 0:
                param_reqs_list.append(
                    {
                        "url": u,
                        "crawler_requests": b["crawler_requests"],
                        "total_requests": b["total_requests"],
                    }
                )

        top_requested = sorted(url_summaries, key=lambda x: (-x.total_requests, x.normalized_url))[:25]
        top_crawler = sorted(
            [x for x in url_summaries if x.crawler_claimed_or_verified_requests > 0],
            key=lambda x: (-x.crawler_claimed_or_verified_requests, x.normalized_url),
        )[:25]
        error_urls = sorted(
            [x for x in url_summaries if any(sc.startswith(("4", "5")) for sc in x.status_counts)],
            key=lambda x: (-sum(v for k, v in x.status_counts.items() if k.startswith(("4", "5"))), x.normalized_url),
        )[:25]

        # Important page coverage (sitemap + crawl hub pages with strong internal-link or sitemap priority)
        important_coverage: List[Dict[str, Any]] = []
        important_candidates: List[str] = sorted(sitemap_urls)
        if not important_candidates and crawl_avail:
            important_candidates = sorted(crawled_map.keys())
        for imp_u in important_candidates[:50]:
            in_cr = imp_u in crawled_map if crawl_avail else None
            in_sm = imp_u in sitemap_urls if sitemap_avail else None
            b = url_stats.get(imp_u)
            if b and b["crawler_requests"] > 0:
                cov_state = "OBSERVED_CRAWLER_REQUEST"
            elif imp_u in blocked_crawl_urls:
                cov_state = "BLOCKED_OR_UNAVAILABLE_TO_RANKINTEL"
            else:
                cov_state = "NOT_OBSERVED_IN_SUPPLIED_LOG_WINDOW"
            idx_unknown = (not crawl_avail) or (imp_u not in crawled_map)
            important_coverage.append(
                {
                    "url": imp_u,
                    "coverage_state": cov_state,
                    "crawler_requests_observed": b["crawler_requests"] if b else 0,
                    "in_sitemap": in_sm if sitemap_avail else "NOT_IN_SITEMAP",
                    "in_crawl_evidence": in_cr if crawl_avail else "ABSENT_FROM_CRAWL_EVIDENCE",
                    "indexability": "INDEXABILITY_UNKNOWN" if idx_unknown else ("NOINDEX" if imp_u in noindex_urls else "OBSERVED_INDEXABLE_CANDIDATE"),
                }
            )

        sm_with_reqs = sorted(u for u in sitemap_urls if u in observed_crawler_urls) if sitemap_avail else []
        sm_not_observed = sorted(u for u in sitemap_urls if u not in observed_crawler_urls) if sitemap_avail else []
        cr_with_reqs = sorted(u for u in crawled_map if u in observed_crawler_urls) if crawl_avail else []
        cr_not_observed = sorted(u for u in crawled_map if u not in observed_crawler_urls) if crawl_avail else []
        log_only_not_crawl = sorted(
            u for u in observed_log_urls if crawl_avail and u not in crawled_map
            and cls._categorize_path(url_stats[u]["url_path"]) == "document_or_route"
        )
        log_not_sitemap = sorted(
            u for u in observed_crawler_urls if sitemap_avail and u not in sitemap_urls
            and cls._categorize_path(url_stats[u]["url_path"]) == "document_or_route"
        )

        crawl_coverage = ServerLogCrawlCoverageEvidence(
            crawl_evidence_available=crawl_avail,
            sitemap_evidence_available=sitemap_avail,
            sitemap_urls_with_observed_requests=sm_with_reqs[:50],
            sitemap_urls_not_observed_in_log_window=sm_not_observed[:50],
            crawled_urls_with_observed_requests=cr_with_reqs[:50],
            crawled_urls_not_observed_in_log_window=cr_not_observed[:50],
            log_only_urls_not_in_crawl=log_only_not_crawl[:50],
            log_urls_not_in_sitemap=log_not_sitemap[:50],
            redirect_alias_requests=redirect_alias_reqs[:25],
            non_canonical_url_requests=non_canonical_reqs[:25],
            noindex_url_requests=noindex_reqs[:25],
            parameterized_url_requests=param_reqs_list[:25],
            important_page_coverage=important_coverage,
        )

        # Parameter explosion groups (strict threshold — NEVER triggered by `?` alone)
        param_explosion_groups: List[Dict[str, Any]] = []
        for base_p, variants in sorted(param_path_variants.items()):
            if len(variants) >= cfg.parameter_explosion_distinct_urls_threshold:
                total_var_reqs = sum(url_stats[UrlNormalizer.normalize_for_crawl(v) or v]["total_requests"] for v in variants if (UrlNormalizer.normalize_for_crawl(v) or v) in url_stats)
                param_explosion_groups.append(
                    {
                        "base_path": base_p,
                        "distinct_parameterized_urls": len(variants),
                        "total_requests": total_var_reqs,
                        "sample_urls": sorted(variants)[:10],
                    }
                )

        # ------------------------------------------------------------------
        # Stage 6: Deterministic Findings & Epistemic Statements
        # ------------------------------------------------------------------
        obs_window_str = (
            f"{min_dt_utc.strftime('%Y-%m-%dT%H:%M:%SZ')}..{max_dt_utc.strftime('%Y-%m-%dT%H:%M:%SZ')}"
            if (min_dt_utc and max_dt_utc)
            else "UNSPECIFIED"
        )
        completeness_label = (
            "PARTIAL"
            if (parse_ev.total_rejected_or_malformed > 0 or parse_ev.missing_timezone_count > 0 or truncated_by_limit)
            else "COMPLETE_SUPPLIED_EXPORT"
        )

        findings: List[ServerLogFinding] = []
        facts: List[str] = []
        observed: List[str] = []
        analyses: List[str] = []
        recommendations: List[str] = []
        unknowns: List[str] = []
        unavailable: List[str] = []
        limitations: List[str] = [
            "Server-log requests represent supplied HTTP log records only — NOT Google Search Console impressions, clicks, rankings, or index confirmations."
        ]

        facts.append(
            f"Parsed {parse_ev.total_accepted_records:,} accepted request(s) across {len(valid_paths)} log file(s) "
            f"({parse_ev.total_rejected_or_malformed:,} rejected/malformed; distinct normalized URLs: {len(url_stats):,})."
        )
        verified_cnt = req_by_ver_state.get(CrawlerIdentityState.BOT_VERIFIED.value, 0)
        claimed_cnt = req_by_ver_state.get(CrawlerIdentityState.BOT_CLAIMED.value, 0)
        observed.append(
            f"Crawler breakdown: {claimed_cnt:,} BOT_CLAIMED, {verified_cnt:,} BOT_VERIFIED, "
            f"{req_by_status_fam.get('4xx', 0):,} 4xx, {req_by_status_fam.get('5xx', 0):,} 5xx, {redirect_reqs:,} 3xx redirect response(s)."
        )

        if dur_count == 0:
            unavailable.append("Response duration / latency telemetry was absent from the supplied log records (reported as UNAVAILABLE).")
        if bytes_measured == 0:
            unavailable.append("Response byte counts were absent or '-' across supplied log records.")

        if claimed_cnt > 0 and verified_cnt == 0:
            unknowns.append(
                f"All {claimed_cnt:,} crawler-UA request(s) remain BOT_CLAIMED / unverified because no trusted crawler CIDR or IP verification dataset was supplied."
            )
            findings.append(
                ServerLogFinding(
                    finding_id="SLOG-ID-01",
                    code="LOG_UNVERIFIED_CRAWLER_IDENTITIES",
                    evidence_nature="UNKNOWN",
                    severity="INFO",
                    confidence="LOW",
                    title="Crawler identities rely on User-Agent claims without independent IP verification",
                    description=f"Observed {claimed_cnt:,} request(s) matching crawler User-Agent patterns without independent CIDR/IP verification.",
                    observation_window=obs_window_str,
                    request_count=claimed_cnt,
                    crawler_classification="BOT_CLAIMED",
                    verification_state="IDENTITY_UNVERIFIED",
                    data_completeness=completeness_label,
                    limitations=["User-Agent strings alone do not verify legitimate search-engine crawlers."],
                    recommended_action="Supply official or operator-trusted crawler CIDR ranges to verify bot requests.",
                )
            )

        if spoofed_ua_reqs > 0:
            findings.append(
                ServerLogFinding(
                    finding_id="SLOG-ID-02",
                    code="LOG_SUSPECTED_SPOOFED_CRAWLER_UA",
                    evidence_nature="ANALYSIS",
                    severity="HIGH",
                    confidence="HIGH",
                    title="Crawler User-Agent requests originated outside supplied trusted IP/CIDR ranges",
                    description=f"Detected {spoofed_ua_reqs:,} request(s) claiming a verified crawler family whose source IP failed trusted CIDR verification.",
                    observation_window=obs_window_str,
                    request_count=spoofed_ua_reqs,
                    crawler_classification="BOT_CLAIMED",
                    verification_state="BOT_CLAIMED",
                    data_completeness=completeness_label,
                    recommended_action="Investigate non-verified clients spoofing search crawler User-Agents and verify CDN forwarded IP headers.",
                )
            )

        # Repeated 404 / 4xx to crawlers
        rep_404 = [
            u for u in url_summaries
            if u.crawler_claimed_or_verified_requests > 0
            and int(u.status_counts.get("404", 0)) >= cfg.repeated_404_min_count
        ]
        if rep_404:
            tot_404 = sum(int(u.status_counts.get("404", 0)) for u in rep_404)
            findings.append(
                ServerLogFinding(
                    finding_id="SLOG-ERR-03",
                    code="LOG_REPEATED_404_CRAWLER_REQUESTS",
                    evidence_nature="FACT",
                    severity="HIGH",
                    confidence="HIGH",
                    title="Crawlers repeatedly requested URLs returning HTTP 404",
                    description=f"Observed {tot_404} HTTP 404 request(s) across {len(rep_404)} URL(s) with crawler User-Agents.",
                    observation_window=obs_window_str,
                    affected_urls=[u.normalized_url for u in rep_404[:20]],
                    request_count=tot_404,
                    http_response_distribution={"404": tot_404},
                    crawler_classification="BOT_VERIFIED" if all(u.verified_crawler_requests > 0 for u in rep_404) else "BOT_CLAIMED",
                    verification_state="BOT_VERIFIED" if verified_cnt > 0 and claimed_cnt == 0 else "IDENTITY_UNVERIFIED",
                    threshold=cfg.repeated_404_min_count,
                    observed_value=len(rep_404),
                    data_completeness=completeness_label,
                    recommended_action="Remove stale internal/sitemap links pointing to 404 URLs or 301-redirect legitimately moved resources.",
                )
            )
            recommendations.append(f"Resolve {len(rep_404)} URL(s) repeatedly returning HTTP 404 to crawler clients.")

        # Repeated 5xx server errors
        rep_5xx = [
            u for u in url_summaries
            if sum(v for k, v in u.status_counts.items() if k.startswith("5")) >= cfg.repeated_5xx_min_count
        ]
        if rep_5xx:
            tot_5xx = sum(sum(v for k, v in u.status_counts.items() if k.startswith("5")) for u in rep_5xx)
            findings.append(
                ServerLogFinding(
                    finding_id="SLOG-ERR-04",
                    code="LOG_REPEATED_5XX_ERRORS",
                    evidence_nature="FACT",
                    severity="HIGH",
                    confidence="HIGH",
                    title="Repeated HTTP 5xx server errors observed in access logs",
                    description=f"Observed {tot_5xx} HTTP 5xx response(s) across {len(rep_5xx)} URL(s).",
                    observation_window=obs_window_str,
                    affected_urls=[u.normalized_url for u in rep_5xx[:20]],
                    request_count=tot_5xx,
                    http_response_distribution={"5xx": tot_5xx},
                    threshold=cfg.repeated_5xx_min_count,
                    observed_value=tot_5xx,
                    data_completeness=completeness_label,
                    recommended_action="Investigate origin/application server timeouts and error logs on failing routes.",
                )
            )

        # Repeated crawler requests to redirects
        rep_redir = [
            r for r in redirect_alias_reqs if r["crawler_requests"] >= cfg.repeated_redirect_min_count
        ]
        if rep_redir:
            tot_red = sum(r["crawler_requests"] for r in rep_redir)
            findings.append(
                ServerLogFinding(
                    finding_id="SLOG-REDIR-05",
                    code="LOG_REPEATED_REDIRECT_REQUESTS",
                    evidence_nature="FACT",
                    severity="MEDIUM",
                    confidence="HIGH",
                    title="Crawlers repeatedly requesting redirecting URL aliases",
                    description=f"Observed {tot_red} crawler-UA request(s) across {len(rep_redir)} redirecting URL(s).",
                    observation_window=obs_window_str,
                    affected_urls=[r["url"] for r in rep_redir[:20]],
                    request_count=tot_red,
                    threshold=cfg.repeated_redirect_min_count,
                    observed_value=len(rep_redir),
                    data_completeness=completeness_label,
                    recommended_action="Update internal links and XML sitemaps to point directly to final HTTP 200 canonical URLs.",
                )
            )

        # Tracking parameter requests
        heavy_tracking = [(u, c) for u, c in tracking_param_reqs.items() if c >= cfg.repeated_request_min_count]
        if heavy_tracking:
            tot_tr = sum(c for _, c in heavy_tracking)
            findings.append(
                ServerLogFinding(
                    finding_id="SLOG-PARAM-06",
                    code="LOG_TRACKING_PARAMETER_REQUESTS",
                    evidence_nature="FACT",
                    severity="MEDIUM",
                    confidence="HIGH",
                    title="Repeated requests containing campaign/tracking query parameters",
                    description=f"Observed {tot_tr} request(s) with tracking parameters across {len(heavy_tracking)} URL(s).",
                    observation_window=obs_window_str,
                    affected_urls=[u for u, _ in heavy_tracking[:20]],
                    request_count=tot_tr,
                    threshold=cfg.repeated_request_min_count,
                    observed_value=tot_tr,
                    data_completeness=completeness_label,
                    recommended_action="Ensure internal anchors strip UTM/click-ID parameters and maintain self-referencing canonical tags.",
                )
            )

        # Parameter explosion
        if param_explosion_groups:
            tot_pe = sum(g["total_requests"] for g in param_explosion_groups)
            findings.append(
                ServerLogFinding(
                    finding_id="SLOG-TRAP-07",
                    code="LOG_PARAMETER_URL_EXPLOSION",
                    evidence_nature="ANALYSIS",
                    severity="HIGH",
                    confidence="MEDIUM",
                    title="High proliferation of distinct parameterized URLs on the same path",
                    description=(
                        f"{len(param_explosion_groups)} base path(s) generated >= {cfg.parameter_explosion_distinct_urls_threshold} "
                        "distinct query-parameter URL variants in the supplied logs."
                    ),
                    observation_window=obs_window_str,
                    affected_urls=[g["base_path"] for g in param_explosion_groups[:10]],
                    request_count=tot_pe,
                    threshold=cfg.parameter_explosion_distinct_urls_threshold,
                    observed_value=[g["distinct_parameterized_urls"] for g in param_explosion_groups[:5]],
                    data_completeness=completeness_label,
                    limitations=["Distinguish intentional pagination/locale parameters from unbounded filter/calendar combinations."],
                    recommended_action="Review robots/canonical/parameter handling for paths exhibiting combinatorial query URL expansion.",
                )
            )

        if non_canonical_reqs or noindex_reqs:
            findings.append(
                ServerLogFinding(
                    finding_id="SLOG-IDX-08",
                    code="LOG_NON_CANONICAL_OR_NOINDEX_CRAWLING",
                    evidence_nature="FACT",
                    severity="MEDIUM",
                    confidence="HIGH",
                    title="Crawler requests observed on non-canonical or noindex URLs",
                    description=f"Observed crawler-UA requests to {len(non_canonical_reqs)} non-canonical and {len(noindex_reqs)} noindex URL(s).",
                    observation_window=obs_window_str,
                    affected_urls=sorted({x["url"] for x in non_canonical_reqs + noindex_reqs})[:20],
                    request_count=sum(x["crawler_requests"] for x in non_canonical_reqs + noindex_reqs),
                    data_completeness=completeness_label,
                    recommended_action="Review internal link paths so crawlers focus directly on indexable self-canonical URLs.",
                )
            )

        if sitemap_avail and sm_not_observed:
            analyses.append(
                f"{len(sm_not_observed)} sitemap URL(s) were NOT_OBSERVED_IN_SUPPLIED_LOG_WINDOW. "
                "Absence from a bounded log window or CDN cache misses does NOT imply Google has never crawled or indexed those URLs."
            )

        if parse_ev.missing_timezone_count > 0:
            limitations.append(
                f"{parse_ev.missing_timezone_count:,} log timestamp(s) lacked timezone offsets and no --log-timezone was configured; UTC timestamps carry timezone uncertainty."
            )
        if parse_ev.forwarded_headers_ignored_count > 0:
            limitations.append(
                f"Ignored {parse_ev.forwarded_headers_ignored_count:,} unverified X-Forwarded-For header(s) because trusted proxy verification was not enabled."
            )
        if truncated_by_limit:
            limitations.append(
                f"Ingestion stopped at configured max_records={cfg.max_records:,}; remaining log lines were not processed."
            )
        if parse_ev.rejected_file_errors:
            limitations.extend(parse_ev.rejected_file_errors)

        status = (
            ServerLogStatus.PARTIAL
            if (parse_ev.total_rejected_or_malformed > 0 or parse_ev.rejected_file_errors or parse_ev.missing_timezone_count > 0 or truncated_by_limit)
            else ServerLogStatus.SUCCESS
        )

        return ServerLogIntelligenceEvidence(
            status=status,
            provenance="server_log_intelligence_analyzer",
            dataset_metadata=ServerLogDatasetMetadata(
                provenance="OPERATOR_SUPPLIED_SERVER_LOG",
                file_names=[p.name for p in valid_paths],
                file_count=len(valid_paths),
                format_detected=",".join(sorted(formats_seen)) or fmt.value,
                configured_timezone=configured_timezone,
                timestamp_timezone_uncertain=parse_ev.missing_timezone_count > 0,
                observed_start_utc=min_dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ") if min_dt_utc else None,
                observed_end_utc=max_dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ") if max_dt_utc else None,
                requested_start_date=start_date,
                requested_end_date=end_date,
                compare_start_date=compare_start_date,
                compare_end_date=compare_end_date,
                record_limit_applied=cfg.max_records,
                truncated_by_limit=truncated_by_limit,
                max_file_size_bytes=cfg.max_file_size_bytes,
                ephemeral_hash_salt_used=True,
                trusted_cidrs_configured_for=trusted_families,
                trusted_proxy_enabled=proxy_cfg.trust_x_forwarded_for,
            ),
            parse_evidence=parse_ev,
            request_summary=req_summary,
            top_requested_urls=top_requested,
            top_crawler_urls=top_crawler,
            error_urls=error_urls,
            parameter_explosion_groups=param_explosion_groups,
            temporal_summary=temporal_summary,
            crawl_coverage=crawl_coverage,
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
