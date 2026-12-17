"""Pure helpers for policy source text (no database or network access)."""
import re

IMAGE_MARKDOWN = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)>?[^)]*\)")
IMAGE_HTML = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)


def find_image_refs(markdown):
    """Image references still to be handled by a later multimodal step."""
    refs = []
    for pattern in (IMAGE_MARKDOWN, IMAGE_HTML):
        for match in pattern.finditer(markdown):
            if match[1] not in refs:
                refs.append(match[1])
    return refs


def slugify(title):
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:90].strip("-")


def make_preview(markdown, max_lines=25, max_chars=1500):
    """First lines of the Markdown, as plain text, plus size information."""
    lines = markdown.replace("\r\n", "\n").split("\n")
    preview = "\n".join(lines[:max_lines])
    truncated = len(lines) > max_lines or len(preview) > max_chars
    return {
        "preview": preview[:max_chars].rstrip(),
        "preview_truncated": truncated,
        "line_count": len(lines),
        "char_count": len(markdown),
    }
