"""Versioned output types. Values are explicit fields, not dynamically registered rules."""

from typing import Literal

from pydantic import AwareDatetime, Field

from .masking import SensitiveData
from .schemas import Availability, SnapshotModel


class Metadata(SnapshotModel):
    schema_version: Literal["1.2"] = "1.2"
    normalizer_version: Literal["1.1"] = "1.1"
    extractor_version: Literal["1.0"] = "1.0"
    ticket_id: int
    ticket_ref: str
    captured_at: AwareDatetime
    evaluation_time: AwareDatetime
    source_timezone: str


class Message(SnapshotModel):
    journal_kind: Literal["public", "private"]
    source_position: int
    original_timestamp: str | None
    timestamp: AwareDatetime | None
    user_id: str | None
    user_login: str | None
    text_source: Literal["MESSAGE", "MESSAGE_HTML", "EMPTY"]
    text: str = Field(repr=False)
    boilerplate_removed: bool


class Normalized(SnapshotModel):
    title: str
    description: str | None
    pending_reason: str | None
    solution: str | None
    public_journals: tuple[Message, ...] | None
    private_journals: tuple[Message, ...] | None


class TicketFacts(SnapshotModel):
    ticket_class: str
    status: str | None
    operational_status: str | None
    priority: str | None
    organization_id: int | None
    assigned_team_id: int | None
    assigned_agent_id: int | None
    has_assigned_agent: bool
    has_assigned_team: bool
    has_attachment: bool
    has_title: bool
    has_description: bool
    has_pending_reason: bool | None
    pending_reason_is_placeholder: bool | None
    has_solution: bool | None
    has_resolution_date: bool | None
    has_resolution_code: bool | None
    has_change_data: bool | None


class JournalFacts(SnapshotModel):
    public_journal_count: int | None
    private_journal_count: int | None
    total_journal_count: int | None
    public_empty_message_count: int | None
    private_empty_message_count: int | None
    empty_message_count: int | None
    public_html_fallback_count: int | None
    private_html_fallback_count: int | None
    html_fallback_count: int | None
    distinct_author_count: int | None


class Timestamps(SnapshotModel):
    created_at: AwareDatetime | None
    last_updated_at: AwareDatetime | None
    resolution_at: AwareDatetime | None
    closed_at: AwareDatetime | None
    first_public_message_at: AwareDatetime | None
    last_public_message_at: AwareDatetime | None
    first_private_message_at: AwareDatetime | None
    last_private_message_at: AwareDatetime | None
    latest_journal_at: AwareDatetime | None


class Durations(SnapshotModel):
    first_public_message_delay_seconds: float | None
    resolution_duration_seconds: float | None
    closure_duration_seconds: float | None


class Quality(SnapshotModel):
    public: Availability
    private: Availability
    aggregate_complete: bool
    missing_author_count: int | None
    invalid_dates: tuple[str, ...]
    missing_dates: tuple[str, ...]
    reasons: dict[str, str]
    upstream_completeness: Literal["UNKNOWN"] = "UNKNOWN"


class StaticFacts(SnapshotModel):
    ticket: TicketFacts
    journals: JournalFacts
    timestamps: Timestamps
    durations: Durations
    evidence: dict[str, tuple[str, ...]]
    data_quality: Quality


class TemporalFacts(SnapshotModel):
    evaluation_time: AwareDatetime
    ticket_age_seconds: float | None
    inactivity_seconds: float | None
    reasons: dict[str, str]
    evidence: dict[str, tuple[str, ...]]


class Stats(SnapshotModel):
    original_characters: int
    normalized_characters: int
    reduction_percent: float
    journal_entries_processed: int
    html_fallback_count: int
    empty_message_count: int
    boilerplate_removals: int
    sensitive_patterns_masked: int
    raw_sensitive_detections: int
    normalized_sensitive_detections: int
    reconciled_sensitive_occurrences: int
    signature_blocks_removed: int
    disclaimer_blocks_removed: int
    decorative_image_url_exclusions: int
    formatting_artifacts_removed: int
    empty_source_messages: int
    image_only_messages: int
    markup_only_messages: int
    attachment_only_messages: int
    empty_after_normalization_messages: int
    unknown_empty_messages: int


class MaskedMessage(SnapshotModel):
    journal_kind: Literal["public", "private"]
    source_position: int
    text_source: Literal["MESSAGE", "MESSAGE_HTML", "EMPTY"]
    text: str = Field(repr=False)


class MaskedNormalized(SnapshotModel):
    title: str
    description: str | None
    pending_reason: str | None
    solution: str | None
    public_journals: tuple[MaskedMessage, ...] | None
    private_journals: tuple[MaskedMessage, ...] | None


class ProcessedTicket(SnapshotModel):
    metadata: Metadata
    normalized: Normalized = Field(repr=False)
    masked_normalized: MaskedNormalized = Field(repr=False)
    facts: StaticFacts
    temporal: TemporalFacts
    normalization_stats: Stats
    sensitive_data: SensitiveData
