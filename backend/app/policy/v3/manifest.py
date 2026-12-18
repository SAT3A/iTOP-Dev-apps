"""Pure document locator and asset manifest for FULL_DOCUMENT_V3 (never fetches assets)."""
import hashlib
import html
import re
from urllib.parse import urlsplit, urlunsplit

from app.policy.shared.splitter import HEADING, fence_closes, fence_open, normalize_newlines, split_markdown
from app.policy.shared.batching import estimate_tokens

_MARKDOWN_LINK = re.compile(r"(!?)\[([^\]]*)\]\(\s*(<[^>]+>|(?:\\.|[^)])*)\s*\)")
_HTML_TAG = re.compile(r"<(img|a)\b([^>]*)>", re.IGNORECASE | re.DOTALL)
_HTML_ATTR = re.compile(r"\b(src|href)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", re.IGNORECASE)
_ATTACHMENT_EXTENSIONS = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv",
                          ".zip", ".tar", ".gz", ".json", ".yaml", ".yml", ".log")
_OUTLINE_PATH = re.compile(r"^/(?:doc|documents?|collections?)(?:/|$)", re.IGNORECASE)


def _outside_fences(text):
    lines = text.split("\n")
    offsets, position, fence, active = [], 0, None, []
    for line in lines:
        start = position
        position += len(line) + 1
        if fence is not None:
            if fence_closes(line, fence):
                fence = None
            active.append((start, ""))
            continue
        opened = fence_open(line)
        if opened:
            fence = opened
            active.append((start, ""))
        else:
            active.append((start, line))
    return active


def _heading_paths(text):
    paths, stack, fence = {}, [], None
    for line_number, line in enumerate(text.split("\n"), 1):
        if fence is not None:
            if fence_closes(line, fence):
                fence = None
            continue
        opened = fence_open(line)
        if opened:
            fence = opened
            continue
        match = HEADING.match(line)
        if not match:
            continue
        level, heading = len(match.group(1)), (match.group(2) or "").strip()
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, heading))
        paths[line_number] = (level, heading, " > ".join(title for _, title in stack))
    return paths


def _extract_target(raw):
    target = (raw or "").strip()
    if target.startswith("<") and target.endswith(">"):
        target = target[1:-1]
    else:
        target = re.split(r"\s+['\"]", target, maxsplit=1)[0]
    return html.unescape(target.strip())


def _asset_kind(url, declared_kind):
    path = urlsplit(url).path.lower()
    if path.endswith(_ATTACHMENT_EXTENSIONS):
        return "attachment"
    return declared_kind


def _host_parts(url):
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme.lower() == "app.integrations.outline" or _OUTLINE_PATH.match(parsed.path or ""):
        host_class = "outline_internal"
    elif parsed.scheme or parsed.netloc:
        host_class = "external"
    else:
        host_class = "relative"
    return parsed, host_class, host


def _asset_record(url, kind, line, index):
    parsed, host_class, host = _host_parts(url)
    # Hash a URL with query credentials removed; only non-sensitive URL components are emitted.
    safe_host = f"[{host}]" if ":" in host else host
    try:
        port = parsed.port
    except ValueError:
        port = None
    safe_netloc = safe_host + (f":{port}" if port else "")
    safe_for_hash = urlunsplit((parsed.scheme, safe_netloc, parsed.path, "", parsed.fragment))
    return {
        "ref_key": f"asset-{index:04d}", "kind": _asset_kind(url, kind), "line": line,
        "host_class": host_class, "scheme": parsed.scheme.lower(), "host": host,
        "reference_hash": hashlib.sha256(safe_for_hash.encode("utf-8")).hexdigest(), "status": "PENDING",
    }


def _find_assets(text):
    found = []
    for offset, line in _outside_fences(text):
        if not line:
            continue
        line_number = text.count("\n", 0, offset) + 1
        for match in _MARKDOWN_LINK.finditer(line):
            kind = "image" if match.group(1) else "link"
            found.append((offset + match.start(), _extract_target(match.group(3)), kind, line_number))
        for match in _HTML_TAG.finditer(line):
            tag, attrs = match.group(1).lower(), match.group(2)
            wanted = "src" if tag == "img" else "href"
            for attr in _HTML_ATTR.finditer(attrs):
                if attr.group(1).lower() == wanted:
                    raw = next((value for value in attr.groups()[1:] if value is not None), "")
                    found.append((offset + match.start(), html.unescape(raw), "image" if tag == "img" else "link",
                                  line_number))
                    break
    found.sort(key=lambda item: item[0])
    return [_asset_record(url, kind, line, index) for index, (_, url, kind, line) in enumerate(found, 1) if url]


def build_manifest(markdown, title=""):
    """Index normalized Markdown; manifest source_hash is NOT necessarily the DB snapshot hash.

    This hash is SHA-256 of newline-normalized UTF-8 text. The database hashes source_markdown as stored,
    byte-for-byte after UTF-8 encoding; callers must use the authoritative DB hash for source refs and run input.
    No source URL or asset content is retained.
    """
    split = split_markdown(markdown)
    text = split.text
    paths = _heading_paths(text)
    section_rows = []
    for section in split.sections:
        matching = [(line, values) for line, values in paths.items()
                    if section.start_line <= line <= section.end_line and values[1] == section.heading]
        path = matching[0][1][2] if matching else (section.heading or "")
        section_rows.append({
            "section_id": section.section_id, "position": section.position, "level": section.level,
            "heading": section.heading or "", "heading_path": path, "start_line": section.start_line,
            "end_line": section.end_line, "chars": len(section.text),
        })
    assets = _find_assets(text)
    return {
        "title": title, "source_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "sections": section_rows, "assets": assets,
        "stats": {"chars": len(text), "lines": len(text.split("\n")), "estimated_tokens": estimate_tokens(text)},
    }


def verify_snapshot(source_markdown, source_hash):
    """Return (raw_hash_matches, supplied_hash_matches_normalized_text).

    The raw comparison matches the database source_hash trigger. `normalized_equal` is diagnostic only: it is
    true when the supplied hash also matches splitter-normalized text (which differs for BOM/CRLF snapshots).
    """
    raw_hash = hashlib.sha256(source_markdown.encode("utf-8")).hexdigest()
    normalized_text = normalize_newlines(source_markdown)
    normalized_hash = hashlib.sha256(normalized_text.encode("utf-8")).hexdigest()
    return raw_hash == source_hash, normalized_hash == source_hash


def assets_summary(manifest):
    """Summarize whether asset references exist; no status implies that an asset was inspected."""
    assets = manifest.get("assets", [])
    count = len(assets)
    return {"status": "NO_ASSETS" if count == 0 else "ASSETS_PENDING", "references": count, "pending": count}
