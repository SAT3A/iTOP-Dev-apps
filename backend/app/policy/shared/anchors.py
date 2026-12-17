"""Markdown-aware anchor matching for compiler V2.

An anchor is a short quote the model gives to prove that a unit says what a rule claims. The unit text is raw Markdown
(`**wajib** dicatat`), the model usually writes the rendered words (`wajib dicatat`). Both are projected to a plain form
WITH an offset map back to the raw unit text, then matched.

Ignored (presentational only): emphasis pairs (`**` `__` `*` `_` `~~`), the backticks around a code span, link and image
syntax (the display text is kept), heading marks, list/quote markers, and the backslash before an escaped Markdown character.
Kept verbatim: everything else, in particular wildcards (`*.log`, `host*`), configuration operators (`=`, `!=`, `>=`, `|`),
regex and path text, and the WHOLE content of code spans and fenced code. An unpaired `*` (`2 * 3`) is not emphasis and stays.
A pair whose opener is followed by `.`, `/`, `\\` or `?` looks like a wildcard and is not treated as emphasis.
Other normalisation: Unicode NFC and collapsed whitespace. No casefold, no NFKC.

The match order is: raw exact (what was always accepted), raw with collapsed whitespace, then the projected form.
Offsets are Python code points into the unit text (`rel_*`) and into the canonical source (`abs_*`), end exclusive; they are
always computed here, never taken from the model. `verify_anchor` re-checks the slice against the canonical source.
"""
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from markdown_it import MarkdownIt

from app.policy.shared.splitter import locate

INLINE = MarkdownIt("commonmark").enable(["table", "strikethrough"])
ESCAPABLE = frozenset("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
EMPHASIS = {"strong_open", "em_open", "s_open"}
EMPHASIS_CLOSE = {"strong_close": "strong_open", "em_close": "em_open", "s_close": "s_open"}
WILDCARD_NEXT = "./\\?"
LINE_PREFIX = re.compile(r"(?m)^[ \t]*(?:>[ \t]?)+")
ANCHOR_PREFIX = re.compile(r"(?m)^[ \t]*(?:#{1,6}[ \t]+|(?:[-*+]|\d{1,9}[.)])[ \t]+(?:\[[ xX]\][ \t]+)?|\[[ xX]\][ \t]+|>[ \t]?)")
ENTITY = re.compile(r"&(?:#\d+|#[xX][0-9a-fA-F]+|\w+);")

MIN_ALNUM = 8
MAX_CHARS = 400            # absolute length limit of an anchor (the whole unit is always allowed)


@dataclass(frozen=True)
class Plain:
    """Plain text plus, for every character, the [start, end) range of the raw text it came from."""
    text: str
    starts: tuple
    ends: tuple


class _Misaligned(Exception):
    pass


def _closing_paren(raw, pos):
    """Index just after the ')' that closes the '(' at raw[pos] (nested parentheses and escapes allowed)."""
    depth, index = 0, pos
    while index < len(raw):
        char = raw[index]
        if char == "\\":
            index += 2
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    raise _Misaligned()


def _walk(tokens, raw, pos, out):
    stack = []                                             # emphasis pairs: True when kept literally (wildcard-like)
    for token in tokens:
        kind = token.type
        if kind in EMPHASIS:
            marker = token.markup
            if not raw.startswith(marker, pos):
                raise _Misaligned()
            literal = marker[0] in "*_" and pos + len(marker) < len(raw) and raw[pos + len(marker)] in WILDCARD_NEXT
            stack.append(literal)
            if literal:
                out.extend((c, pos + i, pos + i + 1) for i, c in enumerate(marker))
            pos += len(marker)
        elif kind in EMPHASIS_CLOSE:
            marker = token.markup
            if not raw.startswith(marker, pos):
                raise _Misaligned()
            if stack and stack.pop():
                out.extend((c, pos + i, pos + i + 1) for i, c in enumerate(marker))
            pos += len(marker)
        elif kind == "text":
            for char in token.content:
                while pos < len(raw) and raw[pos] != char and raw[pos].isspace() and not char.isspace():
                    pos += 1                               # whitespace markdown-it collapsed away
                if pos >= len(raw):
                    raise _Misaligned()
                if raw[pos] == "\\" and pos + 1 < len(raw) and raw[pos + 1] == char and char in ESCAPABLE:
                    out.append((char, pos + 1, pos + 2))   # backslash escape: the backslash is markup
                    pos += 2
                elif raw[pos] == char:
                    out.append((char, pos, pos + 1))
                    pos += 1
                else:
                    entity = ENTITY.match(raw, pos)
                    if entity and ENTITY_VALUE(entity.group(0)) == char:
                        out.append((char, pos, entity.end()))
                        pos = entity.end()
                    else:
                        raise _Misaligned()
        elif kind == "code_inline":
            ticks = token.markup
            if not raw.startswith(ticks, pos):
                raise _Misaligned()
            start = pos + len(ticks)
            close, index = -1, start
            while index < len(raw):
                found = raw.find(ticks, index)
                if found < 0:
                    break
                if raw[found + len(ticks):found + len(ticks) + 1] != "`" and (found == start or raw[found - 1] != "`"):
                    close = found
                    break
                index = found + 1
            if close < 0:
                raise _Misaligned()
            out.extend((raw[i], i, i + 1) for i in range(start, close))      # the whole span stays verbatim
            pos = close + len(ticks)
        elif kind in ("softbreak", "hardbreak"):
            start = pos
            while pos < len(raw) and raw[pos] != "\n":
                pos += 1
            if pos >= len(raw):
                raise _Misaligned()
            pos += 1
            out.append((" ", start, pos))
        elif kind == "link_open":
            if token.markup == "autolink":
                if raw[pos:pos + 1] != "<":
                    raise _Misaligned()
            elif raw[pos:pos + 1] != "[":
                raise _Misaligned()
            pos += 1
        elif kind == "link_close":
            if token.markup == "autolink":
                if raw[pos:pos + 1] != ">":
                    raise _Misaligned()
                pos += 1
            else:
                if raw[pos:pos + 1] != "]":
                    raise _Misaligned()
                pos += 1
                if raw[pos:pos + 1] == "(":
                    pos = _closing_paren(raw, pos)
        elif kind == "image":
            if not raw.startswith("![", pos):
                raise _Misaligned()
            pos = _walk(token.children or [], raw, pos + 2, out)
            if raw[pos:pos + 1] != "]":
                raise _Misaligned()
            pos += 1
            if raw[pos:pos + 1] == "(":
                pos = _closing_paren(raw, pos)
        elif kind == "html_inline":
            for i, char in enumerate(token.content):
                out.append((char, pos + i, pos + i + 1))
            pos += len(token.content)
        else:
            raise _Misaligned()
    return pos


def ENTITY_VALUE(entity):
    import html

    return html.unescape(entity)


def _identity(raw):
    return [(char, i, i + 1) for i, char in enumerate(raw)]


def _normalise(pairs):
    """NFC and collapsed whitespace over (char, raw start, raw end) triples."""
    clusters, current = [], None
    for char, start, end in pairs:
        if current is not None and unicodedata.combining(char):
            current[0] += char
            current[2] = end
        else:
            current = [char, start, end]
            clusters.append(current)
    chars, starts, ends = [], [], []
    for text, start, end in clusters:
        for char in unicodedata.normalize("NFC", text):
            if char.isspace():
                if chars and chars[-1] == " ":
                    ends[-1] = end                          # a run of whitespace is one space covering the whole run
                    continue
                chars.append(" ")
            else:
                chars.append(char)
            starts.append(start)
            ends.append(end)
    return Plain("".join(chars), tuple(starts), tuple(ends))


def project(raw, markdown=True):
    """Plain projection of raw text with an offset map. markdown=False keeps every character (code, html units)."""
    if not markdown:
        return _normalise(_identity(raw))
    dropped = set()
    for match in LINE_PREFIX.finditer(raw):
        if match.start() > 0:
            dropped.update(range(match.start(), match.end()))      # quote markers at the start of continuation lines
    try:
        tokens = INLINE.parseInline(raw)
        out = []
        end = _walk(tokens[0].children if tokens else [], raw, 0, out)
        if raw[end:].strip():
            raise _Misaligned()
    except (_Misaligned, IndexError):
        out = _identity(raw)                                       # unexpected shape: never guess, keep the raw text
    return _normalise([item for item in out if item[1] not in dropped])


def _trim(plain):
    start, end = 0, len(plain.text)
    while start < end and plain.text[start] == " ":
        start += 1
    while end > start and plain.text[end - 1] == " ":
        end -= 1
    return Plain(plain.text[start:end], plain.starts[start:end], plain.ends[start:end])


@lru_cache(maxsize=4096)
def unit_plain(text, kind):
    return project(text, markdown=kind not in ("code", "html"))


def anchor_plain(anchor):
    return _trim(project(ANCHOR_PREFIX.sub("", (anchor or "").strip())))


# ------------------------------------------------------------------- matching

@dataclass(frozen=True)
class AnchorMatch:
    ok: bool
    code: str | None = None            # ANCHOR_TOO_SHORT/TOO_LONG/NOT_FOUND/AMBIGUOUS/WRONG_UNIT
    message: str = ""
    mode: str | None = None            # exact, whitespace, markdown
    rel_start: int = -1                # inside the unit text, code points, end exclusive
    rel_end: int = -1
    abs_start: int = -1                # inside the canonical source
    abs_end: int = -1
    hint_unit: str | None = None       # ANCHOR_WRONG_UNIT: the unit that does contain it
    count: int = 0

    def to_dict(self):
        return {"mode": self.mode, "rel_start": self.rel_start, "rel_end": self.rel_end,
                "abs_start": self.abs_start, "abs_end": self.abs_end}


def _occurrences(haystack, needle):
    found, index = [], haystack.find(needle)
    while index >= 0:
        found.append(index)
        index = haystack.find(needle, index + 1)
    return found


def _alnum(text):
    return sum(char.isalnum() for char in text)


def _raw_candidates(anchor, unit):
    """Raw exact matches, else raw whitespace-collapsed (as splitter.locate): list of (start, end, mode)."""
    text = anchor.strip()
    exact = [(i, i + len(text), "exact") for i in _occurrences(unit.text, text)]
    if exact:
        return exact
    first = locate(unit.text, text)
    if first is None:
        return []
    found, start = [], 0
    while True:
        match = locate(unit.text, text, start)
        if match is None:
            return found
        found.append((match.start, match.end, "whitespace"))
        start = match.start + 1


def _projected_candidates(anchor, unit):
    """Anchor read as Markdown first; if that finds nothing, the anchor read literally (a model that copies `**x**`
    that sits inside a code span, or `\\*x\\*` that renders as literal stars). Same unit projection for both."""
    needle = anchor_plain(anchor)
    if not needle.text:
        return [], needle
    plain = unit_plain(unit.text, unit.kind)
    literal = _trim(project(ANCHOR_PREFIX.sub("", (anchor or "").strip()), markdown=False))
    for candidate in (needle, literal):
        found = [(plain.starts[i], plain.ends[i + len(candidate.text) - 1], "markdown") for i in _occurrences(plain.text, candidate.text)]
        if found:
            return found, candidate
    return [], needle


def resolve_anchor(anchor, unit, inventory=None):
    """Find the anchor in the unit. Exactly one position is required. Returns an AnchorMatch (ok or a coded refusal)."""
    text = (anchor or "").strip()
    needle = anchor_plain(anchor)
    whole_unit = needle.text and needle.text == _trim(unit_plain(unit.text, unit.kind)).text
    if not needle.text or (_alnum(needle.text) < MIN_ALNUM and not whole_unit):
        return AnchorMatch(False, "ANCHOR_TOO_SHORT",
                           f"anchor untuk {unit.unit_key} terlalu pendek (minimal {MIN_ALNUM} huruf/angka setelah tanda Markdown dibuang)")
    if len(text) > max(MAX_CHARS, len(unit.text)):
        return AnchorMatch(False, "ANCHOR_TOO_LONG", f"anchor untuk {unit.unit_key} lebih dari {MAX_CHARS} karakter; pakai potongan yang lebih pendek dan unik")
    found = _raw_candidates(text, unit)
    if not found:
        found, _ = _projected_candidates(anchor, unit)
    unique = sorted(set(found))
    if len(unique) > 1:
        return AnchorMatch(False, "ANCHOR_AMBIGUOUS",
                           f"anchor {text[:40]!r} muncul {len(unique)} kali di {unit.unit_key}; pakai potongan lebih panjang/unik",
                           count=len(unique))
    if unique:
        start, end, mode = unique[0]
        return AnchorMatch(True, None, "", mode, start, end, unit.start_offset + start, unit.start_offset + end, None, 1)
    if inventory is not None:
        for other in inventory.units:
            if other.unit_key == unit.unit_key or other.structural:
                continue
            if _raw_candidates(text, other) or _projected_candidates(anchor, other)[0]:
                return AnchorMatch(False, "ANCHOR_WRONG_UNIT",
                                   f"anchor {text[:40]!r} bukan milik {unit.unit_key}; teks itu ada di {other.unit_key}. "
                                   f"Rujuk unit yang benar sebagai primary atau pakai potongan dari {unit.unit_key}",
                                   hint_unit=other.unit_key)
    return AnchorMatch(False, "ANCHOR_NOT_FOUND",
                       f"anchor {text[:60]!r} tidak ditemukan di teks {unit.unit_key}; salin potongan pendek persis dari unit itu")


def verify_anchor(inventory, unit, match):
    """The slice of the canonical source must equal the slice of the stored unit text. Returns an error string or None."""
    if not match.ok:
        return "anchor tidak cocok"
    canonical = inventory.src.text[match.abs_start:match.abs_end]
    if canonical != unit.text[match.rel_start:match.rel_end]:
        return f"offset anchor {unit.unit_key} tidak sama dengan sumber kanonik"
    return None
