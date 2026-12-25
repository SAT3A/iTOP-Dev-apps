"""Mask only selected credential formats. No text is sent to a provider."""

import re
from collections import Counter
from typing import Literal

from pydantic import Field

from .schemas import Availability, SnapshotModel

_VALUE = r"""(?:"[^"\n]*"|'[^'\n]*'|(?:Bearer[ \t]+)?[^\s,;'"{boundary}]+)"""
_ASSIGN = r"""["']?[ \t]*[:=][ \t]*"""
_PATTERNS = [
    (
        "PRIVATE_KEY",
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)",
    ),
    (
        "DATABASE_PASSWORD",
        r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|mssql)(?:\+\w+)?://[^/\s:@]+:[^/\s@]+@",
    ),
    (
        "DATABASE_PASSWORD",
        r"\b(?:db|database)[ _-]?(?:password|passwd|pwd)\b" + _ASSIGN + _VALUE,
    ),
    ("PASSWORD", r"\b(?:password|passwd|pwd)\b" + _ASSIGN + _VALUE),
    (
        "AWS_SECRET_ACCESS_KEY",
        r"\b(?:aws[ _-]?)?secret[ _-]?access[ _-]?key\b" + _ASSIGN + _VALUE,
    ),
    ("AWS_ACCESS_KEY", r"\b(?:aws[ _-]?)?access[ _-]?key[ _-]?id\b" + _ASSIGN + _VALUE),
    ("AWS_ACCESS_KEY", r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    ("BEARER_TOKEN", r"\bBearer[ \t]+[A-Za-z0-9._~+/=-]+"),
    ("API_KEY", r"\b(?:x[-_])?api[ _-]?key\b" + _ASSIGN + _VALUE),
    (
        "TOKEN",
        r"\b(?:(?:access|auth|refresh|id|aws_session)[_-]?token|token|client_secret)\b"
        + _ASSIGN
        + _VALUE,
    ),
    (
        "URL_SECRET",
        r"[?&](?:key|secret|sig|signature|x-amz-signature|x-amz-security-token|auth_code|auth|access_token|token|api[_-]?key|password|client_secret)=[^\s&#'\"<>]+",
    ),
]
_EXPRESSION = "|".join(
    f"(?P<p{i}>{pattern})" for i, (_, pattern) in enumerate(_PATTERNS)
)
_PATTERN = re.compile(_EXPRESSION.replace("{boundary}", ""), re.IGNORECASE)
# Raw markup delimits unquoted assignments. A literal angle bracket in normalized
# technical text can instead be part of a credential.
_RAW_PATTERN = re.compile(_EXPRESSION.replace("{boundary}", "<>"), re.IGNORECASE)
_MARKS = {
    "PRIVATE_KEY": "[REDACTED_PRIVATE_KEY]",
    "DATABASE_PASSWORD": "[REDACTED_PASSWORD]",
    "PASSWORD": "[REDACTED_PASSWORD]",
    "AWS_SECRET_ACCESS_KEY": "[REDACTED_SECRET_KEY]",
    "AWS_ACCESS_KEY": "[REDACTED_ACCESS_KEY]",
    "BEARER_TOKEN": "[REDACTED_TOKEN]",
    "API_KEY": "[REDACTED_API_KEY]",
    "TOKEN": "[REDACTED_TOKEN]",
    "URL_SECRET": "[REDACTED_TOKEN]",
}


class Detection(SnapshotModel):
    type: str
    source_field: str
    journal_kind: str | None
    source_position: int | None
    occurrences: int
    masked_evidence: str
    detection_stage: Literal["RAW", "NORMALIZED", "BOTH"] = "NORMALIZED"
    source_references: tuple[str, ...] = ()
    uncertain_match: bool = False


class Coverage(SnapshotModel):
    journals: dict[str, Availability]
    scanned: dict[str, int]
    empty: dict[str, int]
    unavailable: dict[str, int]
    unsupported: dict[str, int]
    normalized_fields_scanned: int


class SensitiveData(SnapshotModel):
    sensitive_data_detected: bool
    total_occurrences: int
    coverage: Coverage
    detections: tuple[Detection, ...]


class MaskedText(SnapshotModel):
    text: str = Field(repr=False)
    detections: tuple[Detection, ...]


def _matches(text, *, markup=False):
    """Yield temporary match information only. No input-derived regex cache."""
    pattern = _RAW_PATTERN if markup else _PATTERN
    for match in pattern.finditer(text):
        kind = _PATTERNS[int(match.lastgroup[1:])][0]
        fragment = match.group()
        marker = _MARKS[kind]
        if kind == "URL_SECRET":
            prefix, _, value = fragment.partition("=")
            replacement = prefix + "=" + marker
        elif kind == "DATABASE_PASSWORD" and re.match(r"^[\w+]+://", fragment):
            scheme, _, credentials = fragment.partition("://")
            value = credentials[:-1].partition(":")[2]
            replacement = scheme + "://[REDACTED_CREDENTIALS]@"
        elif kind == "BEARER_TOKEN":
            value = fragment.split(None, 1)[1]
            replacement = "Bearer " + marker
        elif kind == "PRIVATE_KEY":
            value, replacement = fragment, marker
        else:
            delimiter = re.search(r"[:=][ \t]*", fragment)
            offset = delimiter.end() if delimiter else 0
            value = fragment[offset:]
            if value.startswith(('"', "'")):
                value = value[1:-1]
            replacement = fragment[:offset] + marker
        yield match.start(), match.end(), kind, value, replacement


def _mask(text, hits):
    parts = []
    start = 0
    for left, right, kind, value, replacement in _matches(text):
        hits[kind, value] += 1
        parts.extend((text[start:left], replacement))
        start = right
    if not parts:
        return text
    parts.append(text[start:])
    return "".join(parts)


def mask_sensitive(
    text: str,
    source_field: str = "text",
    *,
    journal_kind: str | None = None,
    source_position: int | None = None,
) -> MaskedText:
    hits = Counter()
    masked = _mask(text, hits)
    counts = Counter()
    for (kind, _), count in hits.items():
        counts[kind] += count
    # Fixed labels keep neighbouring unrecognized values out of evidence.
    detections = tuple(
        Detection(
            type=kind,
            source_field=source_field,
            journal_kind=journal_kind,
            source_position=source_position,
            occurrences=count,
            masked_evidence=f"{kind}: {_MARKS[kind]}",
        )
        for kind, count in counts.items()
    )
    return MaskedText(text=masked, detections=detections)
