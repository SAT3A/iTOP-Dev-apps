"""Inspect local markup without following any resource or retaining a URL."""

import re
from collections import Counter
from html.parser import HTMLParser

from .masking import _matches

# Only a redundant public asset label, never an opaque ID or external host.
_DECORATIVE = re.compile(r"/static/mail/(logo|signature)\.png\?key=\1")
_SIGNATURE = {"gmail_signature", "email-signature", "corporate-signature"}


class _Images(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.lines = [0] + [m.end() for m in re.finditer("\n", source)]
        self.divs = []
        self.offsets = []
        self.counts = Counter()

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "div":
            self.divs.append(
                len(values) == len(attrs) and values.get("class") in _SIGNATURE
            )
        if tag != "img":
            return
        src = values.get("src") or ""
        if "?" not in src:
            return
        self.counts["image_with_query"] += 1
        self.counts["url_secret_candidates_in_image_src"] += sum(
            category == "URL_SECRET"
            for _, _, category, _, _ in _matches(src, markup=True)
        )
        if re.search(
            r"[?&](?:x-amz-signature|signature|sig|token|access_token|api[_-]?key|password)=",
            src,
            re.IGNORECASE,
        ):
            self.counts["access_parameter_image"] += 1
        if re.search(r"\?key=[^&#]+$", src, re.IGNORECASE):
            self.counts["single_key_image"] += 1
        if not self.divs or not self.divs[-1]:
            return
        self.counts["signature_image_with_query"] += 1
        match = _DECORATIVE.fullmatch(src)
        raw = self.get_starttag_text()
        if (
            not match
            or len(values) != len(attrs)
            or set(values) != {"src", "alt"}
            or values["alt"]
            not in {"Company logo", "Corporate logo", "Email signature"}
            or raw.count(src) != 1
        ):
            return
        line, col = self.getpos()
        self.offsets.append(
            self.lines[line - 1] + col + raw.index(src) + src.index("?key=")
        )

    def handle_endtag(self, tag):
        if tag == "div" and self.divs:
            self.divs.pop()


def inspect_images(source):
    if "<img" not in source.lower() or "?" not in source:
        return source, Counter()
    parser = _Images(source)
    try:
        parser.feed(source)
        parser.close()
    except (ValueError, AssertionError):
        return source, Counter({"invalid_markup": 1})
    if not parser.offsets:
        return source, parser.counts
    # Change only the delimiter of the exact URL_SECRET occurrence in the
    # detector's transient input. Other attributes and links remain scannable.
    parts = []
    start = 0
    for position in parser.offsets:
        parts.append(source[start:position])
        parts.append("?asset=")
        start = position + 5
    parts.append(source[start:])
    parser.counts["decorative_image_url_exclusions"] = len(parser.offsets)
    return "".join(parts), parser.counts
