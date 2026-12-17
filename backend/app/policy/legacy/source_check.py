"""Source-level checks for extractor output: quote validation, section accounting and coverage.

Pure Python: no LLM, no database. The extractor (LLM or mock) proposes; this module only checks the
proposal against the Markdown source. A quote that cannot be found in its section invalidates the rule
it belongs to (baseline C3: no rule without a verifiable source).
"""
import re
from dataclasses import dataclass, field

from app.policy.shared.contract import collect_labeled_quotes, map_quotes
from app.policy.shared.splitter import FENCE, HEADING, fence_closes, fence_open, locate, split_markdown

HR = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
CALLOUT = re.compile(r"^[ \t]*:::[\w-]*[ \t]*$")
TABLE_SEPARATOR = re.compile(r"^[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$")
LIST_PREFIX = re.compile(r"^(?:>[ \t]?)*[ \t]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?(?:\[[ xX]\][ \t]+)?")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=\S)")
MIN_ALNUM = 2


def is_meaningful(text):
    return sum(character.isalnum() for character in text) >= MIN_ALNUM


# ----------------------------------------------------------------- coverage units

@dataclass(frozen=True)
class Unit:
    """A piece of source text that must be accounted for (a sentence, a code block or a table row)."""

    section_id: str
    start: int
    end: int
    line: int
    kind: str                  # "text", "code" or "table_row"
    text: str


def _sentence_spans(line, begin):
    spans, position = [], begin
    for match in SENTENCE_END.finditer(line, begin):
        spans.append((position, match.start()))
        position = match.end()
    spans.append((position, len(line)))
    result = []
    for start, end in spans:
        while start < end and line[start].isspace():
            start += 1
        while end > start and line[end - 1].isspace():
            end -= 1
        if start < end:
            result.append((start, end))
    return result


def build_units(src, section):
    """Auditable pieces of one section. Headings, blank lines, rules, callout markers and table headers are skipped."""
    units, lines, starts = [], src.lines, src.line_starts
    index, fence, block = section.start_line - 1, None, []

    def emit_block():
        if not block:
            return
        start = starts[block[0]]
        end = starts[block[-1]] + len(lines[block[-1]])
        text = src.text[start:end]
        if is_meaningful(text):
            units.append(Unit(section.section_id, start, end, block[0] + 1, "code", text))

    while index < len(lines) and starts[index] < section.end_offset:
        line, offset = lines[index], starts[index]
        if fence is not None:
            if fence_closes(line, fence):
                emit_block()
                fence, block = None, []
            else:
                block.append(index)
            index += 1
            continue
        opened = fence_open(line)
        if opened:
            fence, block = opened, []
            index += 1
            continue
        index += 1
        if not line.strip() or HEADING.match(line) or HR.match(line) or CALLOUT.match(line):
            continue
        if "|" in line:
            if TABLE_SEPARATOR.match(line):
                continue
            following = lines[index] if index < len(lines) else ""
            if "|" in following and TABLE_SEPARATOR.match(following):
                continue                                   # table header row
            start = offset + len(line) - len(line.lstrip())
            end = offset + len(line.rstrip())
            if is_meaningful(src.text[start:end]):
                units.append(Unit(section.section_id, start, end, index, "table_row", src.text[start:end]))
            continue
        for start, end in _sentence_spans(line, LIST_PREFIX.match(line).end()):
            if is_meaningful(line[start:end]):
                units.append(Unit(section.section_id, offset + start, offset + end, index, "text", line[start:end]))
    if fence is not None:
        emit_block()                                       # unclosed fence runs to the end of the section
    return units


@dataclass
class SectionCoverage:
    section_id: str
    units: int
    covered: int
    uncovered: list = field(default_factory=list)


@dataclass
class CoverageReport:
    sections: dict

    @property
    def uncovered_total(self):
        return sum(len(item.uncovered) for item in self.sections.values())

    @property
    def incomplete(self):
        return self.uncovered_total > 0

    def to_dict(self):
        return {
            "incomplete": self.incomplete, "uncovered_total": self.uncovered_total,
            "sections": {sid: {"units": c.units, "covered": c.covered, "uncovered": c.uncovered}
                         for sid, c in self.sections.items()},
        }


def compute_coverage(src, ranges):
    """A unit is covered when any accepted quote overlaps it.

    A text line ending in ":" that introduces a covered unit (for example "Contoh standar:" before a code block)
    counts as covered.
    """
    report = {}
    for section in src.sections:
        units = build_units(src, section)
        covered = [any(start < unit.end and unit.start < end for start, end in ranges) for unit in units]
        original = list(covered)
        for position, unit in enumerate(units):
            if (not original[position] and unit.kind == "text" and unit.text.rstrip().endswith(":")
                    and position + 1 < len(units) and original[position + 1]):
                covered[position] = True
        uncovered = [{"line": unit.line, "kind": unit.kind, "text": unit.text[:200]}
                     for unit, flag in zip(units, covered) if not flag]
        report[section.section_id] = SectionCoverage(section.section_id, len(units), covered.count(True), uncovered)
    return CoverageReport(report)


# ------------------------------------------------------------------- validation

@dataclass(frozen=True)
class Problem:
    code: str                  # MISSING_SECTION, UNKNOWN_SECTION, QUOTE_NOT_FOUND, QUOTE_WRONG_SECTION, QUOTE_WHITESPACE
    section_id: str | None = None
    role: str | None = None
    owner: str | None = None
    quote: str | None = None
    message: str = ""
    found_in: str | None = None      # for QUOTE_WRONG_SECTION: the section that really contains the quote
    hint: str | None = None          # for QUOTE_NOT_FOUND: where the quote stops matching (a spliced quote, or a changed word)

    def to_dict(self):
        return {"code": self.code, "section_id": self.section_id, "role": self.role, "owner": self.owner,
                "quote": self.quote[:200] if self.quote else None, "message": self.message, "found_in": self.found_in, "hint": self.hint}


@dataclass
class SourceCheck:
    ok: bool
    problems: list
    warnings: list
    invalid_rule_keys: set
    rule_lines: dict           # local_key -> (first line, last line) of the primary quote
    coverage: CoverageReport
    ranges: list = field(default_factory=list)
    sections: tuple = ()
    source_hash: str = ""

    @property
    def coverage_incomplete(self):
        return self.coverage.incomplete

    def to_dict(self):
        return {
            "ok": self.ok, "source_hash": self.source_hash,
            "problems": [problem.to_dict() for problem in self.problems],
            "warnings": [warning.to_dict() for warning in self.warnings],
            "invalid_rule_keys": sorted(self.invalid_rule_keys),
            "rule_lines": {key: list(value) for key, value in self.rule_lines.items()},
            "coverage": self.coverage.to_dict(),
        }


def _find(src, by_id, item):
    """Return (match, problem_code). Section-bound quotes are searched only inside their section."""
    if item.section_id is None:
        match = locate(src.text, item.quote)
        return match, None if match else "QUOTE_NOT_FOUND"
    section = by_id.get(item.section_id)
    if section is None:
        return None, "UNKNOWN_SECTION"
    match = locate(src.text, item.quote, section.start_offset, section.end_offset)
    if match:
        return match, None
    return None, "QUOTE_WRONG_SECTION" if locate(src.text, item.quote) else "QUOTE_NOT_FOUND"


def explain_missing(src, section, quote):
    """Why does a quote not match inside its section? Finds the longest run of leading lines that DOES match.

    Typical cause seen with real models: two passages joined into one quote. Returns a short Indonesian hint, or None.
    """
    lines = quote.split("\n")
    for count in range(len(lines) - 1, 0, -1):
        head = "\n".join(lines[:count]).strip()
        if len(head) >= 8 and locate(src.text, head, section.start_offset, section.end_offset):
            rest = "\n".join(lines[count:]).strip()
            if not rest:
                return None
            where = section_containing(src, rest)
            place = f"Bagian itu justru ada di {where}." if where and where != section.section_id else "Bagian itu tidak ada di dokumen."
            return (f"Bagian awal kutipan ({count} baris pertama) memang ada di section itu, tetapi lanjutannya "
                    f"{rest[:70]!r} tidak. {place} Jangan menyambung dua tempat menjadi satu kutipan; kutip satu bagian yang utuh.")
    words = quote.split()
    for cut in range(len(words) - 1, 3, -1):
        head = " ".join(words[:cut])
        if locate(src.text, head, section.start_offset, section.end_offset):
            return (f"Kutipan cocok sampai kata ke-{cut} ({head[-40:]!r}), lalu berbeda dari sumber: "
                    f"{' '.join(words[cut:cut + 6])!r}. Salin persis dari sumber, tanpa mengubah kata.")
    return None


def section_containing(src, quote):
    """Id of the first section whose text contains the quote, or None."""
    for section in src.sections:
        if locate(src.text, quote, section.start_offset, section.end_offset):
            return section.section_id
    return None


def validate_compile_output(markdown, output):
    """Check a CompileOutput against its source Markdown.

    Python decides: sections must match the splitter, every quote must exist (in its section), rules with a bad
    quote are invalid, and coverage counts only quotes of valid rules. Unresolved-item quotes never cover text.
    """
    src = split_markdown(markdown)
    by_id = {section.section_id: section for section in src.sections}
    problems, warnings = [], []
    output_ids = {section.section_id for section in output.sections}

    for section in src.sections:
        if section.section_id not in output_ids and build_units(src, section):
            problems.append(Problem("MISSING_SECTION", section.section_id,
                                    message=f"Section {section.section_id} ({section.heading}) tidak ada di output"))
    for section_id in sorted(output_ids - set(by_id)):
        problems.append(Problem("UNKNOWN_SECTION", section_id, message="Section tidak ada di sumber"))

    located = []
    for item in collect_labeled_quotes(output):
        match, code = _find(src, by_id, item)
        if code:
            section = by_id.get(item.section_id) if item.section_id else None
            problems.append(Problem(code, item.section_id, item.role, item.owner, item.quote,
                                    "Kutipan tidak ditemukan di section yang dirujuk",
                                    found_in=section_containing(src, item.quote) if code == "QUOTE_WRONG_SECTION" else None,
                                    hint=explain_missing(src, section, item.quote) if code == "QUOTE_NOT_FOUND" and section else None))
        else:
            located.append((item, match))
            if match.mode == "whitespace":
                warnings.append(Problem("QUOTE_WHITESPACE", item.section_id, item.role, item.owner, item.quote,
                                        "Kutipan cocok setelah spasi dan baris baru disamakan"))

    invalid = {problem.owner for problem in problems if problem.owner}
    ranges, rule_lines = [], {}
    for item, match in located:
        if item.owner in invalid or item.role == "unresolved":
            continue
        ranges.append((match.start, match.end))
        if item.role == "rule_source":
            rule_lines[item.owner] = (src.line_of(match.start), src.line_of(match.end - 1))
    return SourceCheck(
        ok=not problems, problems=problems, warnings=warnings, invalid_rule_keys=invalid,
        rule_lines=rule_lines, coverage=compute_coverage(src, ranges), ranges=ranges,
        sections=src.sections, source_hash=src.normalized_hash,
    )


def validate_document_map(markdown, document_map):
    """Section ids and quotes of the global-pass map must match the source."""
    src = split_markdown(markdown)
    by_id = {section.section_id: section for section in src.sections}
    problems = []
    map_ids = {section.section_id for section in document_map.sections}
    for section_id in sorted(set(by_id) - map_ids):
        if build_units(src, by_id[section_id]):
            problems.append(Problem("MISSING_SECTION", section_id, message="Section tidak ada di peta"))
    for section_id in sorted(map_ids - set(by_id)):
        problems.append(Problem("UNKNOWN_SECTION", section_id, message="Section tidak ada di sumber"))
    for section_id, quote in map_quotes(document_map):
        section = by_id.get(section_id)
        if section is not None and not locate(src.text, quote, section.start_offset, section.end_offset):
            problems.append(Problem("QUOTE_NOT_FOUND", section_id, "map", None, quote,
                                    "Kutipan peta tidak ditemukan di section"))
    return problems


def check_omission(markdown, report, check=None):
    """Split omission findings into accepted (quote exists in its section) and rejected (not verifiable).

    With a SourceCheck, an accepted finding also says whether its text is already covered by a rule.
    """
    src = split_markdown(markdown)
    by_id = {section.section_id: section for section in src.sections}
    accepted, rejected = [], []
    for finding in report.findings:
        section = by_id.get(finding.section_id)
        match = locate(src.text, finding.quote, section.start_offset, section.end_offset) if section else None
        if not match:
            rejected.append({"section_id": finding.section_id, "quote": finding.quote[:200],
                             "description": finding.description})
            continue
        entry = {"section_id": finding.section_id, "line": src.line_of(match.start),
                 "quote": finding.quote[:200], "description": finding.description}
        if check is not None:
            entry["already_covered"] = any(start < match.end and match.start < end for start, end in check.ranges)
        accepted.append(entry)
    return accepted, rejected
