"""Local snapshot contract. Source dates remain offset-free."""

from enum import StrEnum
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, NaiveDatetime


class SnapshotModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class SnapshotMetadata(SnapshotModel):
    schema_version: Literal["1.0"] = "1.0"
    captured_at: AwareDatetime
    synced_at: AwareDatetime
    ticket_id: int
    itop_ticket_id: int
    ticket_ref: str


class Ticket(SnapshotModel):
    id: int
    itop_ticket_id: int
    ticket_ref: str
    ticket_class: str
    title: str
    description: str | None
    status: str | None
    operational_status: str | None
    priority: str | None
    pending_reason: str | None
    itop_org_id: int | None
    itop_caller_id: int | None
    itop_team_id: int | None
    itop_agent_id: int | None
    start_date: NaiveDatetime | None
    last_update: NaiveDatetime | None
    end_date: NaiveDatetime | None
    close_date: NaiveDatetime | None
    synced_at: AwareDatetime
    has_attachment: bool


class Details(SnapshotModel):
    resolution_date: NaiveDatetime | None
    resolution_code: str | None
    solution: str | None
    change_data: dict[str, Any] | None


class Availability(StrEnum):
    AVAILABLE = "AVAILABLE"
    EMPTY = "EMPTY"
    MISSING = "MISSING"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    ACCESS_DENIED = "ACCESS_DENIED"
    UNKNOWN = "UNKNOWN"


class Journal(SnapshotModel):
    availability: Availability
    entries: tuple[dict[str, Any], ...] | None = Field(default=None, repr=False)
    count: int | None = None


class Journals(SnapshotModel):
    public: Journal
    private: Journal


class Observation(SnapshotModel):
    id: int
    previous_status: str | None
    new_status: str
    source_last_update: NaiveDatetime | None
    observed_at: AwareDatetime


class DataQuality(SnapshotModel):
    detail_row: Literal["PRESENT", "MISSING"]
    applicable_detail_fields: tuple[str, ...] | None
    upstream_completeness: Literal["UNKNOWN"] = "UNKNOWN"


class TicketSnapshot(SnapshotModel):
    snapshot_metadata: SnapshotMetadata
    ticket: Ticket
    details: Details | None
    journals: Journals
    status_history: tuple[Observation, ...]
    data_quality: DataQuality
