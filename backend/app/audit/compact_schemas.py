"""Transient Task 05.T.2 contracts. Only CandidatePayload is an AI input candidate."""

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from .schemas import Availability, SnapshotModel

Kind = Literal["public", "private"]
Mode = Literal["grouped", "inline"]


class Projection(SnapshotModel):
    artifact_id: UUID
    compaction_version: Literal["1.0"] = "1.0"
    cleanup: bool
    omit_quotes: bool
    include_chronology: bool
    force_grouped: bool


class TicketText(SnapshotModel):
    ticket_class: str
    status: str | None
    title: str
    description: str | None
    pending_reason: str | None
    solution: str | None


class Definition(SnapshotModel):
    id: str
    text: str = Field(repr=False)
    occurrences: int | None = Field(default=None, exclude_if=lambda v: v is None)


class SequenceItem(SnapshotModel):
    id: str | None
    timestamp: AwareDatetime | None


class Unavailable(SnapshotModel):
    availability: Literal[
        Availability.ACCESS_DENIED,
        Availability.UNKNOWN,
        Availability.MISSING,
        Availability.NOT_APPLICABLE,
    ]


class JournalText(SnapshotModel):
    availability: Literal[Availability.AVAILABLE, Availability.EMPTY]
    mode: Mode
    total_entries: int
    text_entries: int
    unique_text_count: int
    messages: tuple[Definition, ...]
    source_order: tuple[SequenceItem, ...] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )


class Journals(SnapshotModel):
    public: JournalText | Unavailable
    private: JournalText | Unavailable


class CandidatePayload(SnapshotModel):
    ticket: TicketText
    journals: Journals


class Occurrence(SnapshotModel):
    source_position: int
    text_source: Literal["MESSAGE", "MESSAGE_HTML", "EMPTY"]
    timestamp: AwareDatetime | None
    detection_indices: tuple[int, ...]
    omitted: Literal["NO_STORED_TEXT", "FOOTER_ONLY", "VERIFIED_QUOTE"] | None
    quoted_from: str | None
    signature_blocks: int
    disclaimer_blocks: int


class EvidenceGroup(SnapshotModel):
    journal_kind: Kind
    occurrences: tuple[Occurrence, ...]


class EvidenceMap(SnapshotModel):
    scope: Projection
    messages: dict[str, EvidenceGroup]
    without_text: dict[Kind, tuple[Occurrence, ...]]
    ticket_cleanup: dict[Literal["description", "solution"], tuple[int, int]]
    empty_reasons: dict[str, int]
    timestamp_references: dict[str, str]


class JournalStats(SnapshotModel):
    mode: Mode
    total_entries: int
    original_text_entries: int
    empty_entries: int
    projected_text_entries: int
    unique_text_count: int
    repeats_beyond_first: int
    largest_repeated_group: int
    original_chars: int
    after_cleanup_chars: int
    after_quotes_chars: int
    after_grouping_chars: int
    signature_blocks_removed: int
    disclaimer_blocks_removed: int
    verified_quotes_omitted: int


class Size(SnapshotModel):
    characters: int
    utf8_bytes: int


class CompactStats(SnapshotModel):
    compaction_version: Literal["1.0"] = "1.0"
    journals: dict[Kind, JournalStats | Unavailable]
    authorized_entries: int
    original_text_entries: int
    empty_entries: int
    empty_reasons: dict[str, int]
    unique_text_count: int
    repeats_beyond_first: int
    largest_repeated_group: int
    original_chars: int
    after_cleanup_chars: int
    after_quotes_chars: int
    after_grouping_chars: int
    projected_chars: int
    grouping_reduction_percent: float
    signature_blocks_removed: int
    disclaimer_blocks_removed: int
    verified_quotes_omitted: int
    baseline: Size
    grouped: Size
    compact: Size
    mapping: Size
    serialized_character_reduction_percent: float
    serialized_byte_reduction_percent: float
    evidence_occurrences: int


class CompactTicketInput(SnapshotModel):
    payload: CandidatePayload
    evidence: EvidenceMap
    stats: CompactStats
