"""
Google Search Console Provider for RankIntel.
"""
from __future__ import annotations
import os
import re
import time
from typing import List, Optional, Dict, Any
from uuid import uuid4

from rankintel.models.schema import (
    ExternalIntelligenceResult,
    ExternalIntelligenceObservation,
    ExternalValidationState,
    GscCannibalizationStatus,
    GscQueryPagePerformance,
    GscRetrievalMetadata,
    GscSearchAnalyticsDataset,
    RemediationRecord,
)
from rankintel.providers.external import ExternalIntelligenceAdapter

try:
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    from google.auth.transport.requests import Request
    GSC_AVAILABLE = True
except ImportError:
    GSC_AVAILABLE = False
    Credentials = None  # type: ignore
    InstalledAppFlow = None  # type: ignore
    build = None  # type: ignore
    Request = None  # type: ignore


def _sanitize_gsc_error(message: str) -> str:
    """Redact potential OAuth secrets, tokens, or JSON payloads from error strings."""
    if not message:
        return ""
    sanitized = re.sub(r"\{.*\}", "[REDACTED_JSON]", message, flags=re.DOTALL)
    sanitized = re.sub(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", r"\1[REDACTED]", sanitized, flags=re.IGNORECASE)
    sanitized = re.sub(r"\bya29\.[A-Za-z0-9\-_]+", "[REDACTED_TOKEN]", sanitized)
    sanitized = re.sub(r"\b1//[A-Za-z0-9\-_]+", "[REDACTED_REFRESH_TOKEN]", sanitized)
    return sanitized


def _normalize_query_text(query: str) -> str:
    import unicodedata
    if not query:
        return ""
    norm = unicodedata.normalize("NFKC", query)
    return re.sub(r"\s+", " ", norm).strip().lower()


class SearchConsoleProvider(ExternalIntelligenceAdapter):
    """
    Provider for Google Search Console first-party intelligence.
    Read-only access via `webmasters.readonly`. Never initiates browser OAuth automatically
    and never retries invalid_grant refresh errors.
    """

    SCOPES = ['https://www.googleapis.com/auth/webmasters.readonly']
    DEFAULT_ROW_LIMIT = 25000
    DEFAULT_MAX_PAGES = 20

    def __init__(
        self,
        property_url: str,
        start_date: str,
        end_date: str,
        data_state: str = "final",
        dimensions: Optional[List[str]] = None,
        search_type: str = "web",
        device_filter: Optional[str] = None,
        country_filter: Optional[str] = None,
        row_limit: int = DEFAULT_ROW_LIMIT,
        max_pagination_pages: int = DEFAULT_MAX_PAGES,
        allow_interactive_oauth: bool = False,
    ):
        self.property_url = property_url
        self.start_date = start_date
        self.end_date = end_date
        self.data_state = data_state if data_state in ("final", "all") else "final"
        self.dimensions = list(dimensions) if dimensions else ['query', 'page']
        self.search_type = (search_type or "web").strip().lower()
        self.device_filter = device_filter.strip().upper() if device_filter else None
        self.country_filter = country_filter.strip().lower() if country_filter else None
        self.row_limit = max(1, min(int(row_limit), 25000))
        self.max_pagination_pages = max(1, int(max_pagination_pages))
        self.allow_interactive_oauth = bool(allow_interactive_oauth)

        self.credentials_path = os.getenv(
            "GSC_CLIENT_SECRET_PATH",
            os.path.join("D:\\", "RankIntel-Secrets", "google-search-console-client.json")
        )
        self.token_path = os.getenv(
            "GSC_TOKEN_PATH",
            os.path.join("D:\\", "RankIntel-Secrets", "gsc-token.json")
        )

        self._last_auth_status: str = "UNAVAILABLE"
        self._last_auth_reason: Optional[str] = None
        self._last_auth_error: Optional[str] = None
        self._last_operator_action: Optional[str] = None
        self._cached_creds: Optional[Any] = None

    def _authenticate(self) -> Optional[Credentials]:
        """
        Authenticate with Google Search Console using local tokens.
        Strictly non-interactive by default: never opens a browser or retries invalid_grant.
        """
        self._last_auth_status = "UNAVAILABLE"
        self._last_auth_reason = None
        self._last_auth_error = None
        self._last_operator_action = None

        if not GSC_AVAILABLE:
            self._last_auth_status = "UNAVAILABLE"
            self._last_auth_error = "Google API Client libraries are not installed."
            return None

        if self._cached_creds is not None and getattr(self._cached_creds, "valid", False):
            self._last_auth_status = "AVAILABLE"
            return self._cached_creds

        token_exists = os.path.exists(self.token_path)
        client_exists = os.path.exists(self.credentials_path)

        creds = None
        if token_exists:
            try:
                creds = Credentials.from_authorized_user_file(self.token_path, self.SCOPES)
            except Exception as e:
                self._last_auth_status = "AUTHORIZATION_REQUIRED"
                self._last_auth_reason = "invalid_token_file"
                self._last_auth_error = (
                    f"AUTHORIZATION_REQUIRED: Unable to load GSC token at {self.token_path}: "
                    f"{_sanitize_gsc_error(str(e))}"
                )
                self._last_operator_action = (
                    f"Re-authorize read-only Google Search Console access outside automated audits "
                    f"to regenerate a valid token file at {self.token_path}."
                )
                return None

        if not creds or not getattr(creds, "valid", False):
            if creds and getattr(creds, "expired", False) and getattr(creds, "refresh_token", None):
                # Perform at most ONE token refresh attempt; never retry invalid_grant.
                try:
                    creds.refresh(Request())
                except Exception as e:
                    err_lower = str(e).lower()
                    is_invalid_grant = "invalid_grant" in err_lower
                    self._last_auth_status = "AUTHORIZATION_REQUIRED"
                    self._last_auth_reason = "invalid_grant" if is_invalid_grant else "refresh_failed"
                    self._last_auth_error = (
                        f"AUTHORIZATION_REQUIRED: GSC OAuth token refresh failed "
                        f"({'invalid_grant: token expired or revoked' if is_invalid_grant else _sanitize_gsc_error(str(e))}). "
                        f"Automatic reauthorization and refresh retries are disabled."
                    )
                    self._last_operator_action = (
                        f"Operator action required: manually run an external read-only OAuth consent flow "
                        f"using client secrets at {self.credentials_path} to refresh {self.token_path}, "
                        f"and verify the authorized Google account has access to '{self.property_url}'."
                    )
                    return None

            if not creds or not getattr(creds, "valid", False):
                if not client_exists and not token_exists:
                    self._last_auth_status = "UNAVAILABLE"
                    self._last_auth_reason = "missing_credentials"
                    self._last_auth_error = f"GSC Authentication failed. Missing or invalid {self.credentials_path}."
                    self._last_operator_action = (
                        f"Place the Google OAuth client secrets JSON at {self.credentials_path} "
                        f"outside the repository and complete manual read-only authorization."
                    )
                    return None

                if not self.allow_interactive_oauth:
                    self._last_auth_status = "AUTHORIZATION_REQUIRED"
                    self._last_auth_reason = "missing_or_expired_token"
                    self._last_auth_error = (
                        f"AUTHORIZATION_REQUIRED: No valid local GSC OAuth token at {self.token_path}. "
                        f"Automated browser OAuth is disabled."
                    )
                    self._last_operator_action = (
                        f"Operator action required: manually authorize read-only GSC access outside "
                        f"automated audits so a valid token is stored at {self.token_path}."
                    )
                    return None

                if not client_exists:
                    self._last_auth_status = "UNAVAILABLE"
                    self._last_auth_error = f"GSC Authentication failed. Missing or invalid {self.credentials_path}."
                    return None

                try:
                    flow = InstalledAppFlow.from_client_secrets_file(
                        self.credentials_path, self.SCOPES
                    )
                    creds = flow.run_local_server(port=0)
                except Exception as e:
                    self._last_auth_status = "UNAVAILABLE"
                    self._last_auth_error = f"GSC OAuth authorization failed: {_sanitize_gsc_error(str(e))}"
                    return None

            if creds and getattr(creds, "valid", False):
                try:
                    token_dir = os.path.dirname(self.token_path)
                    if token_dir:
                        os.makedirs(token_dir, exist_ok=True)
                    with open(self.token_path, 'w', encoding='utf-8') as token:
                        token.write(creds.to_json())
                except Exception:
                    pass

        if creds and getattr(creds, "valid", False):
            self._last_auth_status = "AVAILABLE"
            self._cached_creds = creds
        return creds

    @staticmethod
    def _classify_api_exception(exc: Exception, property_url: str) -> tuple[GscCannibalizationStatus, str, Optional[str]]:
        raw_msg = _sanitize_gsc_error(str(exc))
        lower = raw_msg.lower()

        if "invalid_grant" in lower or "401" in lower or "unauthenticated" in lower or "invalid credentials" in lower:
            return (
                GscCannibalizationStatus.AUTHORIZATION_REQUIRED,
                f"AUTHORIZATION_REQUIRED: GSC authentication rejected ({raw_msg}).",
                f"Operator action required: re-authorize read-only GSC credentials for '{property_url}' outside automated audits.",
            )
        if "403" in lower or "forbidden" in lower or "sufficient permission" in lower:
            return (
                GscCannibalizationStatus.PROPERTY_INACCESSIBLE,
                f"GSC Authorization Error (403). Ensure account has access to {property_url}. Details: {raw_msg}",
                f"Verify the authorized Google account has Read access to exact Search Console property '{property_url}' (note: URL-prefix properties do not cross www/non-www or http/https).",
            )
        if "429" in lower or "quota" in lower or "ratelimit" in lower or "userratelimit" in lower:
            return (
                GscCannibalizationStatus.QUOTA_EXCEEDED,
                f"GSC API Quota/Rate Limit Exceeded: {raw_msg}",
                "Wait for Google Search Console API quota reset or reduce requested pagination/date-window volume.",
            )
        return (
            GscCannibalizationStatus.ERROR,
            f"GSC API Error: {raw_msg}",
            None,
        )

    def _build_dimension_filters(
        self,
        page_url: Optional[str] = None,
        device_filter: Optional[str] = None,
        country_filter: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        filters: List[Dict[str, Any]] = []
        if page_url:
            filters.append({
                'dimension': 'page',
                'operator': 'equals',
                'expression': page_url,
            })
        if device_filter:
            filters.append({
                'dimension': 'device',
                'operator': 'equals',
                'expression': device_filter,
            })
        if country_filter:
            filters.append({
                'dimension': 'country',
                'operator': 'equals',
                'expression': country_filter,
            })
        if not filters:
            return []
        return [{'filters': filters}]

    def _execute_paginated_query(
        self,
        service: Any,
        start_date: str,
        end_date: str,
        dimensions: List[str],
        search_type: str,
        data_state: str,
        page_url: Optional[str] = None,
        device_filter: Optional[str] = None,
        country_filter: Optional[str] = None,
    ) -> tuple[List[Dict[str, Any]], int, bool, bool]:
        """Execute a paginated Search Analytics query returning (rows, pages_fetched, pagination_completed, truncated)."""
        request_body: Dict[str, Any] = {
            'startDate': start_date,
            'endDate': end_date,
            'dimensions': dimensions,
            'type': search_type,
            'dataState': data_state,
            'rowLimit': self.row_limit,
            'startRow': 0,
        }
        filter_groups = self._build_dimension_filters(
            page_url=page_url,
            device_filter=device_filter,
            country_filter=country_filter,
        )
        if filter_groups:
            request_body['dimensionFilterGroups'] = filter_groups

        all_rows: List[Dict[str, Any]] = []
        pages_fetched = 0
        pagination_completed = False
        truncated = False

        while True:
            response = service.searchanalytics().query(
                siteUrl=self.property_url,
                body=dict(request_body),
            ).execute()

            rows = response.get('rows', []) if isinstance(response, dict) else []
            pages_fetched += 1
            all_rows.extend(rows)

            if len(rows) < self.row_limit:
                pagination_completed = True
                break

            if pages_fetched >= self.max_pagination_pages:
                pagination_completed = False
                truncated = True
                break

            request_body['startRow'] += self.row_limit

        return all_rows, pages_fetched, pagination_completed, truncated

    def fetch_cannibalization_dataset(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        include_property_summary: bool = True,
        dimensions: Optional[List[str]] = None,
        search_type: Optional[str] = None,
        data_state: Optional[str] = None,
        device_filter: Optional[str] = None,
        country_filter: Optional[str] = None,
    ) -> GscSearchAnalyticsDataset:
        """
        Fetch property-wide Search Analytics query/page rows (and optional property-level query summary)
        for deterministic cannibalization analysis. Never initiates browser OAuth.
        """
        eff_start = start_date or self.start_date
        eff_end = end_date or self.end_date
        eff_search_type = (search_type or self.search_type or "web").strip().lower()
        eff_data_state = data_state if data_state in ("final", "all") else self.data_state
        eff_device = device_filter.strip().upper() if device_filter else self.device_filter
        eff_country = country_filter.strip().lower() if country_filter else self.country_filter

        eff_dims = list(dimensions or self.dimensions or ["query", "page"])
        if "query" not in eff_dims:
            eff_dims.insert(0, "query")
        if "page" not in eff_dims:
            eff_dims.insert(1, "page")

        retrieval_meta = GscRetrievalMetadata(
            property_url=self.property_url,
            start_date=eff_start,
            end_date=eff_end,
            search_type=eff_search_type,
            data_state=eff_data_state,
            dimensions_requested=eff_dims,
            device_filter=eff_device,
            country_filter=eff_country,
            row_limit=self.row_limit,
            provenance="FIRST_PARTY_SEARCH_CONSOLE",
            retrieval_timestamp=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            known_api_limitations=[
                "Google Search Console omits rare/anonymized queries and low-volume query/page rows for user privacy.",
                "Page/query breakdown totals may differ from property-level query totals due to GSC dimension aggregation.",
                f"dataState='{eff_data_state}': " + (
                    "excludes recent unfinalized dates (typically 2-3 days lag)."
                    if eff_data_state == "final"
                    else "includes fresh unfinalized data subject to revision."
                ),
            ],
        )

        if not GSC_AVAILABLE:
            return GscSearchAnalyticsDataset(
                status=GscCannibalizationStatus.UNAVAILABLE,
                retrieval_metadata=retrieval_meta,
                error_message="Google API Client libraries are not installed.",
            )

        creds = self._authenticate()
        if not creds:
            status = (
                GscCannibalizationStatus.AUTHORIZATION_REQUIRED
                if self._last_auth_status == "AUTHORIZATION_REQUIRED"
                else GscCannibalizationStatus.UNAVAILABLE
            )
            return GscSearchAnalyticsDataset(
                status=status,
                retrieval_metadata=retrieval_meta,
                error_message=self._last_auth_error or f"GSC Authentication failed. Missing or invalid {self.credentials_path}.",
                operator_action_required=self._last_operator_action,
            )

        try:
            service = build('searchconsole', 'v1', credentials=creds, cache_discovery=False)
            raw_rows, pages_fetched, pagination_completed, truncated = self._execute_paginated_query(
                service=service,
                start_date=eff_start,
                end_date=eff_end,
                dimensions=eff_dims,
                search_type=eff_search_type,
                data_state=eff_data_state,
                device_filter=eff_device,
                country_filter=eff_country,
            )
        except Exception as e:
            err_status, err_msg, op_action = self._classify_api_exception(e, self.property_url)
            return GscSearchAnalyticsDataset(
                status=err_status,
                retrieval_metadata=retrieval_meta,
                error_message=err_msg,
                operator_action_required=op_action,
            )

        retrieval_meta.pages_fetched = pages_fetched
        retrieval_meta.returned_rows = len(raw_rows)
        retrieval_meta.pagination_completed = pagination_completed
        retrieval_meta.response_truncated_or_partial = truncated

        if not raw_rows:
            retrieval_meta.query_page_detail_completeness = "EMPTY"
            return GscSearchAnalyticsDataset(
                status=GscCannibalizationStatus.INSUFFICIENT_EVIDENCE,
                rows=[],
                retrieval_metadata=retrieval_meta,
                error_message=f"No GSC query/page data returned for property '{self.property_url}' ({eff_start} to {eff_end}). Empty API response is distinct from an API error.",
            )

        parsed_rows: List[GscQueryPagePerformance] = []
        page_imp_sum = 0
        page_click_sum = 0

        for row in raw_rows:
            keys = row.get('keys', []) or []
            dim_map: Dict[str, str] = {}
            for idx, dim in enumerate(eff_dims):
                if idx < len(keys):
                    dim_map[dim] = str(keys[idx])

            raw_q = dim_map.get("query", "")
            raw_p = dim_map.get("page", "")
            if not raw_q or not raw_p:
                continue

            clicks = int(row.get("clicks", 0) or 0)
            impressions = int(row.get("impressions", 0) or 0)
            ctr_val = row.get("ctr")
            ctr = float(ctr_val) if ctr_val is not None else (clicks / impressions if impressions > 0 else 0.0)
            pos_val = row.get("position")
            position = float(pos_val) if pos_val is not None else None

            page_imp_sum += impressions
            page_click_sum += clicks

            parsed_rows.append(GscQueryPagePerformance(
                raw_query=raw_q,
                normalized_query=_normalize_query_text(raw_q),
                raw_page_url=raw_p,
                normalized_page_url=raw_p,
                clicks=clicks,
                impressions=impressions,
                ctr=ctr,
                position=position,
                date_range_start=eff_start,
                date_range_end=eff_end,
                search_type=eff_search_type,
                data_state=eff_data_state,
                device=dim_map.get("device") or eff_device,
                country=dim_map.get("country") or eff_country,
            ))

        retrieval_meta.page_query_total_impressions = page_imp_sum
        retrieval_meta.page_query_total_clicks = page_click_sum

        # Separate property-level query summary request (when practical)
        prop_summary: Dict[str, Dict[str, Any]] = {}
        if include_property_summary:
            try:
                summary_rows, _, sum_complete, sum_trunc = self._execute_paginated_query(
                    service=service,
                    start_date=eff_start,
                    end_date=eff_end,
                    dimensions=["query"],
                    search_type=eff_search_type,
                    data_state=eff_data_state,
                    device_filter=eff_device,
                    country_filter=eff_country,
                )
                sum_imp = 0
                sum_clicks = 0
                for srow in summary_rows:
                    skeys = srow.get("keys", []) or []
                    if not skeys:
                        continue
                    sq = str(skeys[0])
                    sc = int(srow.get("clicks", 0) or 0)
                    si = int(srow.get("impressions", 0) or 0)
                    sum_imp += si
                    sum_clicks += sc
                    norm_sq = _normalize_query_text(sq)
                    existing = prop_summary.get(norm_sq)
                    if existing:
                        existing["clicks"] += sc
                        existing["impressions"] += si
                    else:
                        prop_summary[norm_sq] = {
                            "raw_query": sq,
                            "clicks": sc,
                            "impressions": si,
                            "ctr": srow.get("ctr"),
                            "position": srow.get("position"),
                        }
                retrieval_meta.property_query_summary_rows = len(summary_rows)
                retrieval_meta.property_query_summary_total_impressions = sum_imp
                retrieval_meta.property_query_summary_total_clicks = sum_clicks
                if sum_imp > 0:
                    retrieval_meta.impression_coverage_ratio = round(page_imp_sum / sum_imp, 4)
                    if sum_imp > page_imp_sum:
                        retrieval_meta.anonymized_or_unattributed_impressions = sum_imp - page_imp_sum
                if not sum_complete or sum_trunc:
                    retrieval_meta.response_truncated_or_partial = True
                    retrieval_meta.known_api_limitations.append(
                        "Property-level query summary pagination reached page cap before full completion."
                    )
            except Exception as sum_exc:
                retrieval_meta.known_api_limitations.append(
                    f"Property-level query summary request could not complete: {_sanitize_gsc_error(str(sum_exc))}"
                )

        # Determine completeness classification without ever overclaiming completeness
        if truncated or not pagination_completed:
            retrieval_meta.query_page_detail_completeness = "PARTIAL_OR_TRUNCATED"
            retrieval_meta.response_truncated_or_partial = True
            status = GscCannibalizationStatus.PARTIAL
        elif retrieval_meta.impression_coverage_ratio is not None and retrieval_meta.impression_coverage_ratio < 0.99:
            retrieval_meta.query_page_detail_completeness = "ANONYMIZED_OR_DIMENSION_LOSS"
            retrieval_meta.response_truncated_or_partial = True
            status = GscCannibalizationStatus.PARTIAL
        else:
            retrieval_meta.query_page_detail_completeness = "COMPLETE_WITHIN_API_LIMITS"
            status = GscCannibalizationStatus.AVAILABLE

        return GscSearchAnalyticsDataset(
            status=status,
            provenance="FIRST_PARTY_SEARCH_CONSOLE",
            rows=parsed_rows,
            property_query_summary=prop_summary,
            retrieval_metadata=retrieval_meta,
        )

    def enrich(self, url: str, remediations: List[RemediationRecord]) -> ExternalIntelligenceResult:
        result = ExternalIntelligenceResult(
            provider="GoogleSearchConsole",
            status=ExternalValidationState.AVAILABLE,
            observations=[],
            provenance="FIRST_PARTY_SEARCH_CONSOLE"
        )

        if not GSC_AVAILABLE:
            result.status = ExternalValidationState.UNAVAILABLE
            result.errors.append("Google API Client libraries are not installed.")
            return result

        creds = self._authenticate()
        if not creds:
            if self._last_auth_status == "AUTHORIZATION_REQUIRED" and self._last_auth_reason == "invalid_grant":
                result.status = ExternalValidationState.AUTHORIZATION_REQUIRED
            else:
                result.status = ExternalValidationState.UNAVAILABLE
            result.errors.append(
                self._last_auth_error or f"GSC Authentication failed. Missing or invalid {self.credentials_path}."
            )
            return result

        try:
            service = build('searchconsole', 'v1', credentials=creds, cache_discovery=False)

            request_body: Dict[str, Any] = {
                'startDate': self.start_date,
                'endDate': self.end_date,
                'dimensions': self.dimensions,
                'type': self.search_type,
                'dataState': self.data_state,
                'dimensionFilterGroups': self._build_dimension_filters(
                    page_url=url,
                    device_filter=self.device_filter,
                    country_filter=self.country_filter,
                ),
                'rowLimit': self.row_limit,
                'startRow': 0
            }

            all_rows = []
            while True:
                response = service.searchanalytics().query(
                    siteUrl=self.property_url,
                    body=request_body
                ).execute()

                rows = response.get('rows', [])
                all_rows.extend(rows)

                if len(rows) < request_body['rowLimit']:
                    break

                request_body['startRow'] += request_body['rowLimit']

            if not all_rows:
                result.status = ExternalValidationState.INSUFFICIENT_EVIDENCE
                result.errors.append(f"No GSC data returned for {url}")
                return result

            for row in all_rows:
                keys = row.get('keys', [])

                dim_map = {}
                for idx, dim in enumerate(self.dimensions):
                    if idx < len(keys):
                        dim_map[dim] = keys[idx]

                query_val = dim_map.get("query", "UNKNOWN")

                obs_result = {
                    "clicks": row.get("clicks", 0),
                    "impressions": row.get("impressions", 0),
                    "ctr": row.get("ctr", 0.0),
                    "position": row.get("position", None),
                    "dataState": self.data_state,
                    "searchType": self.search_type,
                    "startDate": self.start_date,
                    "endDate": self.end_date,
                }
                obs_result.update(dim_map)

                obs = ExternalIntelligenceObservation(
                    provider="GoogleSearchConsole",
                    observation_id=f"OBS-GSC-{uuid4().hex[:8]}",
                    query=f"gsc_analytics:{self.property_url}:{url}:{query_val}",
                    result=obs_result,
                    timestamp=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    provenance="FIRST_PARTY_SEARCH_CONSOLE",
                    status=ExternalValidationState.AVAILABLE
                )
                result.observations.append(obs)

        except Exception as e:
            err_status, err_msg, _ = self._classify_api_exception(e, self.property_url)
            if err_status == GscCannibalizationStatus.AUTHORIZATION_REQUIRED:
                result.status = ExternalValidationState.AUTHORIZATION_REQUIRED
            else:
                result.status = ExternalValidationState.ERROR
            result.errors.append(err_msg)

        return result
