"""Deterministic Markdown section splitter and quote locator.

No LLM, no database. Sections are cut at H1/H2 headings that are outside code fences.
H3 and deeper stay inside their parent section. Line numbers are 1-based over the
newline-normalized text. Section ids are sequential in document order: sec-0, sec-1, ...
Setext headings (underlined with === or ---) are not recognised; Outline exports ATX headings.
"""
import hashlib
import re
from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache

HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))??(?:[ \t]+#+)?[ \t]*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
SPLIT_LEVELS = (1, 2)


def normalize_newlines(text):
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def fence_open(line):
    """(marker char, length) when the line opens a code fence, else None."""
    match = FENCE.match(line)
    if not match:
        return None
    marker = match.group(1)
    if marker[0] == "`" and "`" in match.group(2):
        return None
    return marker[0], len(marker)


def fence_closes(line, fence):
    match = FENCE.match(line)
    return bool(match) and match.group(1)[0] == fence[0] and len(match.group(1)) >= fence[1] \
        and not match.group(2).strip()


def make_anchor(heading):
    return re.sub(r"\W+", "-", (heading or "").lower()).strip("-") or None


@dataclass(frozen=True)
class Section:
    section_id: str
    position: int
    level: int | None          # None for text before the first heading
    heading: str | None
    anchor: str | None
    start_line: int            # 1-based, inclusive
    end_line: int              # 1-based, inclusive, trailing blank lines trimmed
    start_offset: int          # offsets into SplitResult.text
    end_offset: int
    text: str
    content_hash: str


@dataclass(frozen=True)
class SplitResult:
    text: str                  # newline-normalized source
    lines: tuple
    line_starts: tuple
    sections: tuple
    normalized_hash: str

    def line_of(self, offset):
        """1-based line number containing the character offset."""
        return bisect_right(self.line_starts, offset)

    def section_at(self, offset):
        for section in self.sections:
            if section.start_offset <= offset < section.end_offset:
                return section
        return None


def split_markdown(markdown):
    text = normalize_newlines(markdown)
    lines = text.split("\n")
    line_starts = []
    position = 0
    for line in lines:
        line_starts.append(position)
        position += len(line) + 1

    headings = []
    fence = None
    for index, line in enumerate(lines):
        if fence is not None:
            if fence_closes(line, fence):
                fence = None
            continue
        opened = fence_open(line)
        if opened:
            fence = opened
            continue
        match = HEADING.match(line)
        if match and len(match.group(1)) in SPLIT_LEVELS:
            headings.append((index, len(match.group(1)), (match.group(2) or "").strip()))

    first = headings[0][0] if headings else len(lines)
    boundaries = []
    if "".join(lines[:first]).strip():
        boundaries.append((0, None, None))
    boundaries.extend(headings)

    sections = []
    for number, (start_index, level, heading) in enumerate(boundaries):
        next_index = boundaries[number + 1][0] if number + 1 < len(boundaries) else len(lines)
        start_offset = line_starts[start_index]
        end_offset = line_starts[next_index] if next_index < len(lines) else len(text)
        end_index = next_index - 1
        while end_index > start_index and not lines[end_index].strip():
            end_index -= 1
        body = text[start_offset:end_offset]
        sections.append(Section(
            section_id=f"sec-{number}", position=number, level=level, heading=heading,
            anchor=make_anchor(heading), start_line=start_index + 1, end_line=end_index + 1,
            start_offset=start_offset, end_offset=end_offset, text=body,
            content_hash=hashlib.sha256(body.encode("utf-8")).hexdigest(),
        ))
    return SplitResult(
        text=text, lines=tuple(lines), line_starts=tuple(line_starts), sections=tuple(sections),
        normalized_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


# ---------------------------------------------------------------- quote locator

@dataclass(frozen=True)
class Match:
    start: int
    end: int
    mode: str                  # "exact" or "whitespace" (matched after collapsing whitespace runs)


@lru_cache(maxsize=512)
def _collapsed(text, start, end):
    characters, index_map, previous_space = [], [], True
    for position in range(start, end):
        character = text[position]
        if character.isspace():
            if previous_space:
                continue
            characters.append(" ")
            previous_space = True
        else:
            characters.append(character)
            previous_space = False
        index_map.append(position)
    return "".join(characters), tuple(index_map)


def locate(text, quote, start=0, end=None):
    """First place where quote occurs in text[start:end], or None.

    Exact match first. Otherwise a match that ignores differences in whitespace (line breaks, double spaces),
    reported with mode "whitespace" so the caller can warn.
    """
    end = len(text) if end is None else end
    if not quote or not quote.strip():
        return None
    index = text.find(quote, start, end)
    if index >= 0:
        return Match(index, index + len(quote), "exact")
    wanted = " ".join(quote.split())
    collapsed, index_map = _collapsed(text, start, end)
    index = collapsed.find(wanted)
    if index < 0:
        return None
    return Match(index_map[index], index_map[index + len(wanted) - 1] + 1, "whitespace")
