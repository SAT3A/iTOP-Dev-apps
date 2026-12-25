"""Two-pass detection scoped to a ticket field or one authorized journal occurrence."""

import re
from collections import Counter
from html import unescape

from .image_urls import inspect_images
from .masking import _MARKS, Coverage, Detection, SensitiveData, _mask, _matches
from .processed import MaskedMessage, MaskedNormalized

# Never copy arbitrary JSON keys to evidence. Unknown keys use snapshot-local
# object member offsets, distinct from array positions.
_SAFE_KEYS = frozenset(
    [
        "reason",
        "approval_comment",
        "acceptance_comment",
        "fallback",
        "impact",
        "notes",
        "steps",
        "description",
        "message",
        "text",
        "details",
        "config",
        "data",
        "credentials",
        "items",
    ]
)
_KEY = re.compile(
    r"(?:(?:database|db)[ _-]?)?(?:password|passwd|pwd)|(?:x[-_])?api[ _-]?key|"
    r"(?:access_|auth_|refresh_|id_|aws_session_)?token|client_secret|"
    r"aws_(?:secret_access_key|access_key_id)",
    re.IGNORECASE,
)


def _change_values(root):
    stack = [("details.change_data", None, root)]
    while stack:
        path, key, value = stack.pop()
        if isinstance(value, dict):
            for index, (name, child) in reversed(list(enumerate(value.items()))):
                suffix = "." + name if name in _SAFE_KEYS else f"{{{index}}}"
                stack.append((path + suffix, name, child))
        elif isinstance(value, list):
            for index in reversed(range(len(value))):
                stack.append((f"{path}[{index}]", key, value[index]))
        else:
            yield path, key, value


def _raw_hits(text, key=None):
    # Decode references without rendering markup or losing attribute values.
    if "&" in text:
        text = unescape(re.sub(r"&(?=[a-zA-Z][\w.-]*=)", "&amp;", text)).replace(
            "\xa0", " "
        )
    hits = Counter(
        (kind, value) for _, _, kind, value, _ in _matches(text, markup=True)
    )
    if not hits and key and _KEY.fullmatch(key) and text.strip():
        # JSON key provides assignment context even for a bare string value.
        kind = next(_matches(key + "=value"))[2]
        return Counter({(kind, text): 1})
    return hits


class Detector:
    """One transient instance per processing call. Only safe summaries escape."""

    def __init__(self):
        self.scanned = Counter()
        self.unavailable = Counter()
        self.empty = Counter()
        self.unsupported = Counter()
        self.normalized_fields = 0
        self.raw_count = self.normalized_count = self.replacements = 0
        self.detections = []
        self.masked = {}
        self.literals = set()
        self.image_exclusions = 0

    def raw(self, field, value, *, key=None, group=None):
        group = group or field
        if value is None:
            self.unavailable[group] += 1
        elif not isinstance(value, str):
            self.unsupported[group] += 1
        elif not value.strip():
            self.empty[group] += 1
        else:
            self.scanned[group] += 1
            if not key and (
                field
                in (
                    "message",
                    "message_html",
                    "ticket.description",
                    "details.solution",
                    "ticket.pending_reason",
                    "ticket.title",
                )
            ):
                value, counts = inspect_images(value)
                self.image_exclusions += counts["decorative_image_url_exclusions"]
            hits = _raw_hits(value, key)
            self.raw_count += hits.total()
            return hits
        return Counter()

    def change_data(self, root):
        group = "details.change_data"
        if root == {}:
            self.empty[group] += 1
        for path, key, value in _change_values(root):
            hits = self.raw(path, value, key=key, group=group)
            if hits:
                self.finish({path: hits}, path, None)

    def finish(self, raw, selected, text, kind=None, position=None):
        """Match equal values by occurrence rank, never across journal entries."""
        post = Counter()
        if text:
            self.normalized_fields += 1
            masked = _mask(text, post)
            if post:
                self.masked[kind, position, selected] = masked
                self.normalized_count += post.total()
                self.replacements += post.total()
        if not post and not any(raw.values()):
            return
        prefix = f"journals.{kind}.entries[{position}]." if kind else ""
        keys = dict.fromkeys(k for hits in (*raw.values(), post) for k in hits)
        groups = Counter()
        unmatched = {k[0] for k in post if not raw[selected][k]}
        for key in keys:
            category, value = key
            if value:
                self.literals.add(value)
            maximum = max(post[key], *(hits[key] for hits in raw.values()))
            for i in range(maximum):
                sources = tuple(field for field, hits in raw.items() if hits[key] > i)
                normalized = post[key] > i
                stage = (
                    "BOTH"
                    if sources and normalized
                    else "NORMALIZED"
                    if normalized
                    else "RAW"
                )
                field = selected if normalized else sources[0]
                refs = tuple(prefix + name for name in dict.fromkeys((*sources, field)))
                uncertain = category in unmatched and bool(raw.get(selected))
                groups[category, field, refs, stage, uncertain] += 1
        for (category, field, refs, stage, uncertain), count in groups.items():
            self.detections.append(
                Detection(
                    type=category,
                    source_field=field,
                    journal_kind=kind,
                    source_position=position,
                    occurrences=count,
                    detection_stage=stage,
                    source_references=refs,
                    uncertain_match=uncertain,
                    masked_evidence=f"{category}: {_MARKS[category]}",
                )
            )

    def summary(self, states):
        total = sum(d.occurrences for d in self.detections)
        return SensitiveData(
            sensitive_data_detected=bool(total),
            total_occurrences=total,
            detections=self.detections,
            coverage=Coverage(
                journals=states,
                scanned=self.scanned,
                empty=self.empty,
                unavailable=self.unavailable,
                unsupported=self.unsupported,
                normalized_fields_scanned=self.normalized_fields,
            ),
        )

    def prepare(self, normalized):
        # Also protect bare echoes (e.g. a link label repeats its query token).
        # Use a transient prefix tree, never a cached regex containing credentials.
        tree = {}
        for value in self.literals:
            node = tree
            for char in value:
                node = node.setdefault(char, {})
            node[None] = True

        def safe(field, text, kind=None, position=None):
            text = self.masked.get((kind, position, field), text)
            if not tree or not text:
                return text
            parts = []
            start = i = 0
            while i < len(text):
                if text.startswith("[REDACTED_", i):
                    marker = next(
                        (
                            m
                            for m in (*_MARKS.values(), "[REDACTED_CREDENTIALS]")
                            if text.startswith(m, i)
                        ),
                        None,
                    )
                    if marker:
                        i += len(marker)
                        continue
                node = tree
                j = end = i
                while j < len(text) and text[j] in node:
                    node = node[text[j]]
                    j += 1
                    if None in node:
                        end = j
                if end > i:
                    parts.extend((text[start:i], "[REDACTED_VALUE]"))
                    self.replacements += 1
                    start = i = end
                else:
                    i += 1
            return "".join((*parts, text[start:])) if parts else text

        def messages(entries):
            if entries is None:
                return None
            return tuple(
                MaskedMessage(
                    journal_kind=e.journal_kind,
                    source_position=e.source_position,
                    text_source=e.text_source,
                    text=safe(
                        e.text_source.lower(), e.text, e.journal_kind, e.source_position
                    ),
                )
                for e in entries
            )

        return MaskedNormalized(
            title=safe("ticket.title", normalized.title),
            description=safe("ticket.description", normalized.description),
            pending_reason=safe("ticket.pending_reason", normalized.pending_reason),
            solution=safe("details.solution", normalized.solution),
            public_journals=messages(normalized.public_journals),
            private_journals=messages(normalized.private_journals),
        )
