"""Pydantic v2 request/response schemas and canonical enums matching docs/CONTRACTS.md."""

import re
from typing import Any, Literal, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator, model_validator

_BUILTIN_SLUG_HOST_RE = re.compile(r"^(?:www\.)?builtin[a-z]*\.(?:com|org)$", re.IGNORECASE)


def _validate_optional_builtin_slug(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("builtin_slug must be a string")
    cleaned = value.strip()
    if not cleaned:
        return None
    if "\\" in cleaned or any(ch in cleaned for ch in ("\r", "\n", "\x00", "?", "#")):
        raise ValueError("builtin_slug must not contain backslashes, query strings, or fragments")
    candidate = cleaned if "://" in cleaned else f"https://{cleaned}"
    try:
        parsed = urlparse(candidate)
    except ValueError as exc:
        raise ValueError("Invalid builtin_slug URL") from exc
    if (parsed.scheme or "").lower() not in {"http", "https"}:
        raise ValueError("builtin_slug must use http or https")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("builtin_slug must not contain credentials")
    if parsed.port not in (None, 80, 443):
        raise ValueError("builtin_slug must not specify a non-standard port")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not _BUILTIN_SLUG_HOST_RE.match(host):
        raise ValueError("builtin_slug must be a valid Built In domain (e.g. builtinchicago.org)")
    return cleaned

WorkMode = Literal["Remote", "Hybrid", "Onsite", "Unknown"]

SourceKey = Literal["jobspy", "builtin", "watchlists", "usajobs", "remotive"]

DEFAULT_ENABLED_SOURCES: dict[SourceKey, bool] = {
    "jobspy": True,
    "builtin": True,
    "watchlists": True,
    "usajobs": True,
    "remotive": True,
}


def _validate_optional_http_url(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("URL must be a string")
    cleaned = value.strip()
    if not cleaned:
        return None
    if not cleaned.lower().startswith(("http://", "https://")):
        raise ValueError("URL must start with http:// or https://")
    return cleaned

JobStatus = Literal[
    "Inbox",
    "Applied",
    "Waiting",
    "Interview",
    "Offer",
    "Rejected",
    "Ignored",
    "Archived",
]

FilterReason = Literal[
    "blocked_title",
    "blocked_cohort",
    "yoe_mismatch",
    "location_mismatch",
    "clearance_mismatch",
    "below_threshold",
    "user_ignored",
]

ClearanceStatus = Literal[
    "None",
    "Public Trust",
    "Secret",
    "Top Secret",
    "TS/SCI",
]


class HealthResponse(BaseModel):
    status: str = "ok"


class LocationCreate(BaseModel):
    name: str = Field(..., min_length=1)
    search_terms: list[str]
    enabled: bool = True
    builtin_slug: Optional[str] = None
    location_notes: str = ""

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Location name cannot be blank")
        return cleaned

    @field_validator("builtin_slug", mode="before")
    @classmethod
    def validate_builtin_slug(cls, value: Any) -> Optional[str]:
        return _validate_optional_builtin_slug(value)


class LocationUpdate(BaseModel):
    name: Optional[str] = None
    search_terms: Optional[list[str]] = None
    enabled: Optional[bool] = None
    builtin_slug: Optional[str] = None
    location_notes: Optional[str] = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Location name cannot be blank")
        return cleaned

    @field_validator("builtin_slug", mode="before")
    @classmethod
    def validate_builtin_slug(cls, value: Any) -> Optional[str]:
        return _validate_optional_builtin_slug(value)


class LocationOut(BaseModel):
    id: int
    name: str
    search_terms: list[str]
    enabled: bool
    builtin_slug: Optional[str] = None
    location_notes: str
    created_at: str
    inbox_count: int


class LocationDeleteResponse(BaseModel):
    deleted: bool = True
    id: int


class ConfigUpdate(BaseModel):
    target_roles: list[str]
    experience_range: str
    blocked_titles: list[str]
    blocked_cohorts: list[str]
    confidence_threshold: int = Field(..., ge=50, le=95)
    lookback_hours: int = Field(..., ge=1)
    global_scoring_notes: str = ""
    clearance_status: ClearanceStatus = "None"
    company_watchlists: list[str] = Field(default_factory=list)
    notification_threshold: Optional[int] = Field(default=None, ge=50, le=100)
    webhook_url: Optional[str] = None
    enabled_sources: dict[SourceKey, bool] = Field(
        default_factory=lambda: dict(DEFAULT_ENABLED_SOURCES)
    )
    followup_days: int = Field(default=7, ge=1, le=90)

    @field_validator("webhook_url", mode="before")
    @classmethod
    def validate_webhook_url(cls, value: Any) -> Optional[str]:
        return _validate_optional_http_url(value)

    @field_validator("enabled_sources", mode="before")
    @classmethod
    def validate_enabled_sources(cls, value: Any) -> dict[SourceKey, bool]:
        merged: dict[SourceKey, bool] = dict(DEFAULT_ENABLED_SOURCES)
        if value is None:
            return merged
        if not isinstance(value, dict):
            raise ValueError("enabled_sources must be an object")
        for key, val in value.items():
            if key in DEFAULT_ENABLED_SOURCES:
                merged[key] = bool(val)
        return merged


class ConfigOut(ConfigUpdate):
    updated_at: str


class ResumeUpdate(BaseModel):
    content: str
    filename: Optional[str] = None


class ResumeOut(BaseModel):
    content: str
    filename: str
    updated_at: str


class JobOut(BaseModel):
    id: int
    fingerprint: str
    url: str
    title: str
    company: str
    location_id: int
    location_name: str
    work_mode: WorkMode
    source_board: str
    status: JobStatus
    confidence_score: int
    clearance_mentioned: bool
    summary: str
    strengths: list[str]
    gaps: list[str]
    extracted_yoe: str
    extracted_salary: Optional[str] = None
    description: str
    user_notes: str
    posted_at: Optional[str] = None
    created_at: str
    last_activity_at: str


class JobUpdate(BaseModel):
    status: Optional[JobStatus] = None
    user_notes: Optional[str] = None


class ManualJobCreate(BaseModel):
    url: str = ""
    description: str = ""
    title: str = ""
    company: str = ""
    location_id: int
    work_mode: Optional[WorkMode] = None

    @model_validator(mode="after")
    def validate_manual_job(self) -> "ManualJobCreate":
        self.url = self.url.strip()
        self.description = self.description.strip()
        self.title = self.title.strip()
        self.company = self.company.strip()
        if not self.url and not self.description:
            raise ValueError("Provide either a job URL or a job description.")
        if self.url and not self.url.lower().startswith(("http://", "https://")):
            raise ValueError("URL must start with http:// or https://")
        return self


class JobBulkStatusRequest(BaseModel):
    job_ids: list[int] = Field(..., min_length=1)
    status: JobStatus


class JobBulkStatusResponse(BaseModel):
    updated_count: int
    updated_ids: list[int]
    status: JobStatus


class JobBatchItem(BaseModel):
    fingerprint: str = Field(..., min_length=1)
    url: str
    title: str
    company: str
    location_id: int
    work_mode: WorkMode = "Unknown"
    source_board: str
    confidence_score: int = Field(..., ge=0, le=100)
    clearance_mentioned: bool = False
    summary: str = ""
    strengths: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    extracted_yoe: str = ""
    extracted_salary: Optional[str] = None
    description: str = ""
    posted_at: Optional[str] = None

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned.lower().startswith(("http://", "https://")):
            raise ValueError("Job URL must start with http:// or https://")
        return cleaned


class JobBatchRequest(BaseModel):
    jobs: list[JobBatchItem]


class JobBatchResponse(BaseModel):
    added_count: int
    skipped_count: int
    added_ids: list[int]


class FingerprintsResponse(BaseModel):
    fingerprints: list[str]
    urls: list[str]


class FilteredJobItem(BaseModel):
    fingerprint: str = Field(..., min_length=1)
    url: str = ""
    reason: FilterReason


class FilteredJobsRequest(BaseModel):
    items: list[FilteredJobItem]


class FilteredJobsResponse(BaseModel):
    recorded_count: int


class ScrapeRunCreate(BaseModel):
    locations_run: list[str] = Field(default_factory=list)
    scraped_count: int = Field(0, ge=0)
    added_count: int = Field(0, ge=0)
    filtered_count: int = Field(0, ge=0)
    errors: list[str] = Field(default_factory=list)
    ran_at: Optional[str] = None


class ScrapeRunOut(BaseModel):
    id: int
    ran_at: str
    locations_run: list[str]
    scraped_count: int
    added_count: int
    filtered_count: int
    errors: list[str]


class ScrapeStartRequest(BaseModel):
    hours: Optional[int] = Field(default=None, ge=1, le=720)
    location: Optional[str] = None
    sites: Optional[str] = None
    sources: Optional[list[SourceKey]] = None
    results: Optional[int] = Field(default=None, ge=1, le=100)
    dry_run: bool = False


class ScrapeStatusOut(BaseModel):
    running: bool
    cancelled: bool = False
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    exit_code: Optional[int] = None
    last_line: str = ""
    logs: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)


class WebhookTestRequest(BaseModel):
    webhook_url: Optional[str] = None

    @field_validator("webhook_url", mode="before")
    @classmethod
    def validate_webhook_url(cls, value: Any) -> Optional[str]:
        return _validate_optional_http_url(value)


class WebhookTestResponse(BaseModel):
    ok: bool
    provider: Literal["discord", "slack", "ntfy"]
    detail: str


class AnalyticsScope(BaseModel):
    location_id: Optional[int] = None
    days: Optional[int] = None


class AnalyticsSummary(BaseModel):
    total_scraped: int
    total_jobs: int
    inbox_count: int
    applied_count: int
    waiting_count: int
    interview_count: int
    offer_count: int
    rejected_count: int
    ignored_count: int
    archived_count: int
    apply_rate_pct: float
    interview_rate_pct: float
    offer_rate_pct: float


class FunnelStage(BaseModel):
    stage: str
    count: int
    conversion_pct: float


class ResponseTimelines(BaseModel):
    inbox_to_applied_avg_days: Optional[float] = None
    inbox_to_applied_median_days: Optional[float] = None
    applied_to_response_avg_days: Optional[float] = None
    applied_to_response_median_days: Optional[float] = None
    applied_to_interview_avg_days: Optional[float] = None
    applied_to_interview_median_days: Optional[float] = None
    response_sample_size: int = 0
    interview_sample_size: int = 0


class SourceBoardMetric(BaseModel):
    source_board: str
    total: int
    applied: int
    interviews: int
    offers: int
    avg_score: float


class ScoreBandMetric(BaseModel):
    band: str
    total: int
    applied: int
    interviews: int
    interview_rate_pct: float


class FilterReasonMetric(BaseModel):
    reason: str
    count: int


class WeeklyActivityPoint(BaseModel):
    week_start: str
    added: int
    applied: int
    interviews: int


class AnalyticsOut(BaseModel):
    scope: AnalyticsScope
    summary: AnalyticsSummary
    funnel: list[FunnelStage]
    response_timelines: ResponseTimelines
    by_source_board: list[SourceBoardMetric]
    by_score_band: list[ScoreBandMetric]
    filter_reasons: list[FilterReasonMetric]
    weekly_activity: list[WeeklyActivityPoint]
