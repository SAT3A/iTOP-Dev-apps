"""Source unit inventory (compiler V2).

Turns the canonical Markdown of one policy snapshot into a list of units that carry stable ids (U000001, U000002, ...).
The model never retypes a quote: it points at unit ids and the backend copies the text from the unit.

Pure Python (markdown-it-py for the block structure). No LLM, no database. Section ids come from app/policy/shared/splitter.py, so
`sec-N` stays what the UI already uses.

Invariants checked by verify_inventory():
  canonical[start_offset:end_offset] == unit.text; content_hash matches; ordinals are 1..n in document order; units never
  overlap; every parent/context key points to an earlier unit; no meaningful text is left outside every unit (manifest
  without gaps). Offsets are Python string indexes (code points), end exclusive. Lines are 1-based, end inclusive.

A unit is not a license to assume everything in it is covered: one unit may state several obligations.
"""
import hashlib
import re
from dataclasses import dataclass, field

import markdown_it
from markdown_it import MarkdownIt

from app.policy.shared.assemble import OBLIGATION_WORDS
from app.policy.shared.splitter import SplitResult, fence_closes, fence_open, split_markdown

PARSER_VERSION = f"markdown-it-py-{markdown_it.__version__}+units-1"
CANONICALIZATION_VERSION = "nl-bom-1"          # BOM removed, CRLF/CR -> LF, nothing else (see splitter.normalize_newlines)

MAX_UNIT_CHARS = 2000                          # RuleSource.quote and not_requirements.quote are limited to 2000 characters
SPLIT_THRESHOLD = 240                          # paragraphs/list items up to this length stay one unit
MIN_FRAGMENT_ALNUM = 12                        # a shorter sentence is merged into its neighbour

KINDS = ("paragraph", "list_item", "heading", "callout", "table_header", "table_row", "code", "image", "link", "html",
         "structural")

EXTRA_CUE = re.compile(r"\b(diharuskan|mewajibkan|melarang|tidak diperkenankan|mandatory|prohibited|must not|shall not)\b",
                       re.IGNORECASE)

CALLOUT_LINE = re.compile(r"^[ \t]*:::[ \t]*([\w-]*)[ \t]*$")
ATX = re.compile(r"^[ \t]*(?:>[ \t]*)*#{1,6}(?:[ \t]+(.*?))??(?:[ \t]+#+)?[ \t]*$")
PREFIX = re.compile(r"^(?:[ \t]*>)*[ \t]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?(?:\[[ xX]\][ \t]+)?")
HR_LINE = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
SETEXT_LINE = re.compile(r"^[ \t]*(?:=+|-+)[ \t]*$")
FENCE_LINE = re.compile(r"^[ \t]*(?:`{3,}|~{3,})[^`]*$")
TABLE_SEPARATOR = re.compile(r"^[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$")
REFERENCE_DEFINITION = re.compile(r"^[ \t]{0,3}\[[^\]]+\]:[ \t]*\S+.*$")
MARKER_ONLY = re.compile(r"^[\s>*+\-#|:]*(?:\d{1,9}[.)])?\s*(?:\[[ xX]\])?[\s>*+\-#|:]*$")
HTML_TAG = re.compile(r"<[^>]*>")
HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)

ABBREVIATIONS = frozenset({
    "dll", "dsb", "dst", "dkk", "yg", "dgn", "mis", "spt", "no", "tgl", "hal", "vs", "etc", "cth", "bpk", "ibu", "dr",
    "mr", "mrs", "ms", "sdr", "pt", "tbk", "cq", "sbb", "dtd", "approx", "inc", "ltd", "fig", "ref", "min", "maks", "sdh",
})
CONTINUATION = re.compile(r"^(?:kecuali|pengecualian|namun|tetapi|tapi|unless|except|otherwise|however|but|provided|"
                          r"dengan\s+(?:ketentuan|syarat))\b", re.IGNORECASE)
BOUNDARY = re.compile(r"([.!?]+)([\"'\u201d\u2019)\]]*)([ \t]*\n[ \t]*|[ \t]+)(?=\S)")
NEXT_SKIP = "*_\"'\u201c\u2018([`"


def is_meaningful(text):
    return sum(character.isalnum() for character in text) >= 2


def has_obligation_cue(text):
    return bool(OBLIGATION_WORDS.search(text) or EXTRA_CUE.search(text))


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------- units

@dataclass(frozen=True)
class Unit:
    unit_key: str                      # U000001
    section_id: str                    # sec-N (app/policy/shared/splitter.py)
    ordinal: int                       # 1-based, document order
    kind: str                          # one of KINDS
    parent_unit_key: str | None
    start_offset: int
    end_offset: int
    start_line: int
    end_line: int
    text: str
    content_hash: str
    structural: bool = False           # pure delimiter/separator, with a deterministic reason
    structural_reason: str | None = None
    context_default: bool = False      # heading, table header or list intro WITHOUT an obligation cue: context, not a target
    is_intro: bool = False             # a line ending with ":" that introduces a list, table or code block
    cue: bool = False                  # the text contains an obligation word
    context_keys: tuple = ()           # units sent along as context (heading chain, list intro, table header, parent items)

    @property
    def is_target(self):
        return not self.structural and not self.context_default

    @property
    def oversize(self):
        return len(self.text) > MAX_UNIT_CHARS

    def to_dict(self, with_text=True):
        data = {"unit_key": self.unit_key, "section_id": self.section_id, "ordinal": self.ordinal, "kind": self.kind,
                "parent_unit_key": self.parent_unit_key, "start_offset": self.start_offset,
                "end_offset": self.end_offset, "start_line": self.start_line, "end_line": self.end_line,
                "content_hash": self.content_hash, "structural": self.structural,
                "structural_reason": self.structural_reason, "context_default": self.context_default,
                "cue": self.cue, "context_keys": list(self.context_keys)}
        if with_text:
            data["text"] = self.text
        return data


@dataclass(frozen=True)
class Inventory:
    src: SplitResult
    units: tuple
    gaps: tuple                        # meaningful text the walker did not assign to a unit (a fallback unit was made)
    parser_version: str = PARSER_VERSION
    canonicalization_version: str = CANONICALIZATION_VERSION
    by_key: dict = field(default_factory=dict, repr=False, compare=False)
    dependent_keys: dict = field(default_factory=dict, repr=False, compare=False)   # key -> keys that list it as context

    def get(self, key):
        return self.by_key[key]

    def section_units(self, section_id):
        return [unit for unit in self.units if unit.section_id == section_id]

    def targets(self):
        return [unit for unit in self.units if unit.is_target]

    def context_of(self, unit):
        return [self.by_key[key] for key in unit.context_keys]

    def inheritance(self, unit):
        """What a unit inherits, nearest first: [{"unit", "relation", "distance"}].

        relation: heading, parent_list_intro (a line ending with ":" that introduces the list or code), parent_item (the list item a
        nested item belongs to), table_header, or section_intro (the first paragraph/callout of the section). distance is the rank
        (1 = nearest before the unit). Only units BEFORE the unit in the document, and only through context_keys / parents: a
        sibling is never inherited.
        """
        ancestors, key = set(), unit.parent_unit_key
        while key and key not in ancestors:
            ancestors.add(key)
            key = self.by_key[key].parent_unit_key
        found = {}
        for key in unit.context_keys:
            other = self.by_key[key]
            if other.kind == "heading":
                relation = "heading"
            elif other.kind == "table_header":
                relation = "table_header"
            elif other.is_intro:
                relation = "parent_list_intro"
            elif key in ancestors:
                relation = "parent_item"
            else:
                relation = "context"
            found[key] = relation
        for other in self.units:
            if other.section_id != unit.section_id or other.ordinal >= unit.ordinal:
                continue
            if not other.structural and other.kind in ("paragraph", "callout"):
                if other.unit_key not in found:
                    found[other.unit_key] = "section_intro"
                break
        ordered = sorted(found, key=lambda k: self.by_key[k].ordinal, reverse=True)
        return [{"unit": k, "relation": found[k], "distance": rank} for rank, k in enumerate(ordered, 1)]

    def dependents_of(self, unit, limit=12):
        """Units that carry `unit` as context (list items under an intro, rows under a header, text under a heading), in order."""
        return [self.by_key[key] for key in self.dependent_keys.get(unit.unit_key, ())[:limit]]

    @property
    def manifest_hash(self):
        lines = [f"{u.unit_key}:{u.start_offset}:{u.end_offset}:{u.content_hash}" for u in self.units]
        return sha256_text("\n".join(lines))

    def manifest(self):
        """Compact description of the whole inventory (no text): enough to detect a changed or missing unit."""
        return {"parser_version": self.parser_version, "canonicalization_version": self.canonicalization_version,
                "source_hash": self.src.normalized_hash, "manifest_hash": self.manifest_hash,
                "units": len(self.units), "structural": sum(1 for u in self.units if u.structural),
                "gaps": len(self.gaps)}


# ----------------------------------------------------------- sentence splitting

def _safe_boundary(text, match):
    """Is the whitespace after this punctuation a real sentence boundary? Conservative: when in doubt, do not split."""
    prefix = text[:match.end(2)]
    if prefix.count("`") % 2 == 1:
        return False                                   # inside an inline code span
    if prefix.count("(") > prefix.count(")") or prefix.count("[") > prefix.count("]"):
        return False                                   # inside parentheses or a link
    if match.group(1) == ".":
        found = re.search(r"(\S+)$", text[:match.start(1)])
        word = (found.group(1) if found else "").strip("*_`\"'([{").lower()
        if word.rstrip(".") in ABBREVIATIONS or re.fullmatch(r"(?:[a-z]\.)*[a-z]", word) or (word.isdigit() and len(word) <= 2):
            return False                               # dll. / e.g. / "A." / "versi 2."
    after = text[match.end():].lstrip(NEXT_SKIP)
    if not after or not after[0].isalpha() or not after[0].isupper():
        return False                                   # the next sentence must start with a capital letter
    if CONTINUATION.match(after):
        return False                                   # "Kecuali ..." / "Namun ..." belongs to the sentence before
    return True


def sentence_spans(text):
    """(start, end) spans of the sentences of text, trimmed. Never returns an empty list for non-blank text."""
    spans, begin = [], 0
    for match in BOUNDARY.finditer(text):
        if _safe_boundary(text, match):
            spans.append((begin, match.end(2)))
            begin = match.end()
    spans.append((begin, len(text)))
    merged = []
    for start, end in spans:
        if merged and sum(c.isalnum() for c in text[start:end]) < MIN_FRAGMENT_ALNUM:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    if len(merged) > 1 and sum(c.isalnum() for c in text[merged[0][0]:merged[0][1]]) < MIN_FRAGMENT_ALNUM:
        merged[1] = (merged[0][0], merged[1][1])
        merged.pop(0)
    result = []
    for start, end in merged:
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if start < end:
            result.append((start, end))
    return result


# ------------------------------------------------------------------ callouts

def scan_callouts(lines):
    """Outline `:::info ... :::` blocks. Returns (delimiter line indexes, [(open index, close index)])."""
    delimiters, ranges, fence, opened = set(), [], None, None
    for index, line in enumerate(lines):
        if fence is not None:
            if fence_closes(line, fence):
                fence = None
            continue
        marker = fence_open(line)
        if marker:
            fence = marker
            continue
        match = CALLOUT_LINE.match(line)
        if not match:
            continue
        delimiters.add(index)
        if opened is None:
            opened = index
        elif not match.group(1):
            ranges.append((opened, index))
            opened = None
    if opened is not None:
        ranges.append((opened, len(lines)))
    return delimiters, ranges


# ------------------------------------------------------------------ manifest

def line_residuals(src, spans):
    """(line index, text outside every span, partially covered?) for each non-blank line with uncovered characters."""
    mask = bytearray(len(src.text))
    for start, end in spans:
        mask[start:end] = b"\x01" * (end - start)
    found = []
    for index, line in enumerate(src.lines):
        if not line.strip():
            continue
        start = src.line_starts[index]
        covered = any(mask[start:start + len(line)])
        residual = "".join(src.text[i] for i in range(start, start + len(line)) if not mask[i])
        if residual.strip():
            found.append((index, residual, covered))
    return found


def find_gaps(inventory):
    """Meaningful text that no unit covers, recomputed from the unit list alone (independent of the builder)."""
    gaps = []
    for index, residual, partial in line_residuals(inventory.src, [(u.start_offset, u.end_offset) for u in inventory.units]):
        if is_meaningful(residual) and not (partial and MARKER_ONLY.match(residual)):
            gaps.append({"line": index + 1, "text": residual.strip()[:80]})
    return gaps


# -------------------------------------------------------------------- builder

class _Builder:
    def __init__(self, src, callouts):
        self.src, self.text, self.lines, self.starts = src, src.text, src.lines, src.line_starts
        self.callouts = callouts
        self.raw = []
        self.chain = []                                # [(level, raw id)] of the current headings

    # raw unit = dict; ids are indexes in self.raw until keys are assigned
    def add(self, kind, start, end, *, parent=None, ctx=(), structural=False, reason=None, intro=False):
        if start >= end:
            return None
        self.raw.append({"kind": kind, "start": start, "end": end, "parent": parent, "ctx": tuple(ctx),
                         "structural": structural, "reason": reason, "intro": intro})
        return len(self.raw) - 1

    def in_callout(self, line_index):
        return any(opened < line_index < closed for opened, closed in self.callouts)

    def heading_ctx(self):
        return [item[1] for item in self.chain]

    def context(self, containers, extra=()):
        ids = self.heading_ctx()
        for container in containers:
            if container["type"] == "list" and container["intro"] is not None:
                ids.append(container["intro"])
            elif container["type"] == "item" and container["first"] is not None:
                ids.append(container["first"])
        ids.extend(item for item in extra if item is not None)
        return list(dict.fromkeys(ids))

    def claim_intro(self, previous, level):
        found = previous.get(level)
        if found and found[0] == "p" and found[2]:
            self.raw[found[1]]["intro"] = True
            return found[1]
        return None

    # ------------------------------------------------------------- leaves
    def heading(self, token):
        index = token.map[0]
        line = self.lines[index]
        if token.markup in ("=", "-"):
            start = self.starts[index] + len(line) - len(line.lstrip())
            end = self.starts[index] + len(line.rstrip())
        else:
            match = ATX.match(line)
            if not match or match.group(1) is None:
                return
            start, end = self.starts[index] + match.start(1), self.starts[index] + match.end(1)
        level = int(token.tag[1])
        parent = next((item[1] for item in reversed(self.chain) if item[0] < level), None)
        ctx = [item[1] for item in self.chain if item[0] < level]
        text = self.text[start:end]
        if not is_meaningful(text):
            self.add("structural", start, end, structural=True, reason="no_text")
            return
        uid = self.add("heading", start, end, parent=parent, ctx=ctx)
        self.chain = [item for item in self.chain if item[0] < level] + [(level, uid)]

    def paragraph(self, token, inline, containers):
        first_line, last_line = token.map
        line = self.lines[first_line]
        start = self.starts[first_line] + PREFIX.match(line).end()
        end = self.starts[last_line - 1] + len(self.lines[last_line - 1].rstrip())
        while end > start and self.text[end - 1].isspace():
            end -= 1
        if start >= end:
            return None, None, False
        text = self.text[start:end]
        children = [c for c in (inline.children or []) if not (c.type in ("softbreak", "hardbreak")
                                                               or (c.type == "text" and not c.content.strip()))]
        types = [c.type for c in children]
        in_item = bool(containers) and containers[-1]["type"] == "item"
        if types and set(types) == {"image"}:
            kind = "image"
        elif types and types[0] == "link_open" and types[-1] == "link_close" and types.count("link_open") == 1:
            kind = "link"
        elif in_item:
            kind = "list_item"
        elif self.in_callout(first_line):
            kind = "callout"
        else:
            kind = "paragraph"
        item = containers[-1] if in_item else None
        ctx = self.context(containers)
        if item is not None and item["first"] is None:
            outer = [c for c in containers[:-1] if c["type"] == "item" and c["first"] is not None]
            parent = outer[-1]["first"] if outer else (self.chain[-1][1] if self.chain else None)
        elif item is not None:
            parent = item["first"]
        else:
            parent = self.chain[-1][1] if self.chain else None
        spans = sentence_spans(text) if (kind in ("paragraph", "list_item", "callout") and len(text) > SPLIT_THRESHOLD) \
            else [(0, len(text))]
        ids = [self.add(kind, start + a, start + b, parent=parent, ctx=ctx) for a, b in spans]
        ids = [uid for uid in ids if uid is not None]
        if item is not None and item["first"] is None and ids:
            item["first"] = ids[0]
        last = ids[-1] if ids else None
        return (ids[0] if ids else None), last, bool(last is not None and self.text[start:end].rstrip().endswith(":"))

    def fence(self, token, intro, containers):
        opened, closed = token.map
        marker = self.lines[opened].strip()[:1]
        last = closed - 1
        has_closing = last > opened and set(self.lines[last].strip()) == {marker} and len(self.lines[last].strip()) >= 3
        first_content, last_content = opened + 1, (last - 1 if has_closing else last)
        while first_content <= last_content and not self.lines[first_content].strip():
            first_content += 1
        while last_content >= first_content and not self.lines[last_content].strip():
            last_content -= 1
        if first_content > last_content:
            return
        start = self.starts[first_content]
        end = self.starts[last_content] + len(self.lines[last_content].rstrip())
        parent = self.chain[-1][1] if self.chain else None
        if not is_meaningful(self.text[start:end]):
            self.add("structural", start, end, structural=True, reason="no_text", parent=parent)
            return
        self.add("code", start, end, parent=parent, ctx=self.context(containers, [intro]))

    def code_block(self, token, intro, containers):
        first, last = token.map[0], token.map[1] - 1
        while last > first and not self.lines[last].strip():
            last -= 1
        start = self.starts[first]
        end = self.starts[last] + len(self.lines[last].rstrip())
        parent = self.chain[-1][1] if self.chain else None
        if is_meaningful(self.text[start:end]):
            self.add("code", start, end, parent=parent, ctx=self.context(containers, [intro]))

    def html_block(self, token, containers):
        first, last = token.map[0], token.map[1] - 1
        while last > first and not self.lines[last].strip():
            last -= 1
        start = self.starts[first] + (len(self.lines[first]) - len(self.lines[first].lstrip()))
        end = self.starts[last] + len(self.lines[last].rstrip())
        visible = HTML_TAG.sub(" ", self.text[start:end].replace("<!--", " ").replace("-->", " "))
        parent = self.chain[-1][1] if self.chain else None
        if is_meaningful(visible):
            self.add("html", start, end, parent=parent, ctx=self.context(containers))
        else:
            self.add("structural", start, end, structural=True, reason="html_markup_only", parent=parent)

    def table(self, tokens, index, intro, containers):
        header = None
        base = self.context(containers, [intro])
        parent = self.chain[-1][1] if self.chain else None
        part = None
        while tokens[index].type != "table_close":
            token = tokens[index]
            if token.type == "thead_open":
                part = "head"
            elif token.type == "tbody_open":
                part = "body"
            elif token.type == "tr_open" and token.map:
                line = self.lines[token.map[0]]
                start = self.starts[token.map[0]] + len(line) - len(line.lstrip())
                end = self.starts[token.map[0]] + len(line.rstrip())
                if not is_meaningful(self.text[start:end]):
                    pass
                elif part == "head":
                    header = self.add("table_header", start, end, parent=parent, ctx=base)
                else:
                    self.add("table_row", start, end, parent=header if header is not None else parent,
                             ctx=base + ([header] if header is not None else []))
            index += 1
        return index + 1

    # ------------------------------------------------------------------ walk
    def walk(self, tokens):
        previous, containers, index = {}, [], 0
        while index < len(tokens):
            token = tokens[index]
            kind, level = token.type, token.level
            if kind in ("bullet_list_open", "ordered_list_open"):
                containers.append({"type": "list", "intro": self.claim_intro(previous, level)})
                previous[level] = ("o",)
            elif kind in ("bullet_list_close", "ordered_list_close"):
                containers.pop()
                previous[level] = ("o",)
            elif kind == "list_item_open":
                containers.append({"type": "item", "first": None})
                previous[level + 1] = ("o",)
            elif kind == "list_item_close":
                containers.pop()
            elif kind == "blockquote_open":
                previous[level + 1] = ("o",)
            elif kind == "heading_open":
                self.heading(token)
                previous[level] = ("o",)
            elif kind == "paragraph_open":
                _, last, colon = self.paragraph(token, tokens[index + 1], containers)
                previous[level] = ("p", last, colon) if last is not None else ("o",)
            elif kind == "table_open":
                intro = self.claim_intro(previous, level)
                index = self.table(tokens, index, intro, containers)
                previous[level] = ("o",)
                continue
            elif kind == "fence":
                self.fence(token, self.claim_intro(previous, level), containers)
                previous[level] = ("o",)
            elif kind == "code_block":
                self.code_block(token, self.claim_intro(previous, level), containers)
                previous[level] = ("o",)
            elif kind == "html_block":
                self.html_block(token, containers)
                previous[level] = ("o",)
            elif kind == "hr":
                previous[level] = ("o",)
            index += 1

    # ------------------------------------------------------------ gap sweep
    def sweep(self):
        """Every character not inside a unit must be markup. Whole lines that are pure delimiters become STRUCTURAL
        units (reason recorded). Meaningful text nobody claimed becomes a fallback unit and is reported as a gap."""
        gaps = []
        for index, residual, partial in line_residuals(self.src, [(i["start"], i["end"]) for i in self.raw]):
            line, start = self.lines[index], self.starts[index]
            if partial:
                if is_meaningful(residual) and not MARKER_ONLY.match(residual):
                    gaps.append({"line": index + 1, "text": residual.strip()[:80], "unit": None})
                continue
            first = start + len(line) - len(line.lstrip())
            last = start + len(line.rstrip())
            reason = None
            if index in self.callout_delimiters:
                reason = "callout_delimiter"
            elif HR_LINE.match(line):
                reason = "horizontal_rule"
            elif FENCE_LINE.match(line):
                reason = "code_fence_delimiter"
            elif TABLE_SEPARATOR.match(line) and ("|" in line or "-" in line):
                reason = "table_separator" if "|" in line else "setext_underline"
            elif SETEXT_LINE.match(line):
                reason = "setext_underline"
            elif REFERENCE_DEFINITION.match(line):
                reason = "link_reference_definition"
            elif not is_meaningful(line):
                reason = "no_text"
            if reason:
                self.add("structural", first, last, structural=True, reason=reason)
            else:
                self.add("paragraph", first, last, parent=self.chain[-1][1] if self.chain else None,
                         ctx=self.heading_ctx())
                gaps.append({"line": index + 1, "text": line.strip()[:80], "unit": "fallback"})
        return gaps

    callout_delimiters = frozenset()


MARKDOWN = MarkdownIt("commonmark").enable("table")


def build_inventory(markdown):
    """Inventory of a Markdown string (or of an existing splitter.SplitResult)."""
    src = markdown if isinstance(markdown, SplitResult) else split_markdown(markdown)
    delimiters, callouts = scan_callouts(src.lines)
    parse_copy = "\n".join("" if index in delimiters else line for index, line in enumerate(src.lines))
    builder = _Builder(src, callouts)
    builder.callout_delimiters = frozenset(delimiters)
    builder.walk(MARKDOWN.parse(parse_copy))
    gaps = builder.sweep()

    order = sorted(range(len(builder.raw)), key=lambda i: (builder.raw[i]["start"], builder.raw[i]["end"], i))
    keys = {raw_id: f"U{number:06d}" for number, raw_id in enumerate(order, 1)}
    units = []
    for number, raw_id in enumerate(order, 1):
        item = builder.raw[raw_id]
        start, end = item["start"], item["end"]
        text = src.text[start:end]
        section = src.section_at(start) or src.sections[0]
        structural = item["structural"]
        cue = False if structural else has_obligation_cue(text)
        context_default = (not structural and not cue
                           and (item["kind"] in ("heading", "table_header") or item["intro"]))
        units.append(Unit(
            unit_key=keys[raw_id], section_id=section.section_id, ordinal=number, kind=item["kind"],
            parent_unit_key=keys.get(item["parent"]) if item["parent"] is not None else None,
            start_offset=start, end_offset=end, start_line=src.line_of(start), end_line=src.line_of(end - 1),
            text=text, content_hash=sha256_text(text), structural=structural, structural_reason=item["reason"],
            context_default=context_default, is_intro=bool(item["intro"]), cue=cue,
            context_keys=tuple(keys[c] for c in item["ctx"] if c in keys and keys[c] != keys[raw_id])))
    dependents = {}
    for unit in units:
        for key in unit.context_keys:
            dependents.setdefault(key, []).append(unit.unit_key)
    return Inventory(src=src, units=tuple(units), gaps=tuple(gaps), by_key={u.unit_key: u for u in units},
                     dependent_keys={key: tuple(items) for key, items in dependents.items()})


def verify_inventory(inventory):
    """Invariant violations as readable strings (empty list = the manifest is sound)."""
    errors, src = [], inventory.src
    previous_end, seen = 0, set()
    for position, unit in enumerate(inventory.units, 1):
        where = unit.unit_key
        if unit.ordinal != position or unit.unit_key != f"U{position:06d}":
            errors.append(f"{where}: ordinal/key tidak berurutan")
        if src.text[unit.start_offset:unit.end_offset] != unit.text:
            errors.append(f"{where}: teks tidak sama dengan irisan sumber")
        if sha256_text(unit.text) != unit.content_hash:
            errors.append(f"{where}: hash tidak cocok")
        if unit.start_offset >= unit.end_offset:
            errors.append(f"{where}: rentang kosong")
        if unit.start_offset < previous_end:
            errors.append(f"{where}: tumpang tindih dengan unit sebelumnya")
        previous_end = max(previous_end, unit.end_offset)
        section = next((s for s in src.sections if s.section_id == unit.section_id), None)
        if section is None or not (section.start_offset <= unit.start_offset < section.end_offset):
            errors.append(f"{where}: section {unit.section_id} tidak memuat unit")
        if src.line_of(unit.start_offset) != unit.start_line or src.line_of(unit.end_offset - 1) != unit.end_line:
            errors.append(f"{where}: nomor baris salah")
        for key in ([unit.parent_unit_key] if unit.parent_unit_key else []) + list(unit.context_keys):
            if key not in seen:
                errors.append(f"{where}: rujukan {key} bukan unit sebelumnya")
        seen.add(unit.unit_key)
        if unit.kind not in KINDS:
            errors.append(f"{where}: kind {unit.kind} tidak dikenal")
        if unit.structural and not unit.structural_reason:
            errors.append(f"{where}: unit structural tanpa alasan")
    errors.extend(f"gap baris {gap['line']}: {gap['text']!r}" for gap in find_gaps(inventory))
    errors.extend(f"gap (unit cadangan) baris {gap['line']}: {gap['text']!r}" for gap in inventory.gaps)
    return errors
