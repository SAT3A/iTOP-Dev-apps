"""Visible text extraction. Input is untrusted and never rendered or fetched."""

import re
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser

_BLOCKS = {
    "p",
    "div",
    "tr",
    "section",
    "article",
    "footer",
    "header",
    "address",
    "blockquote",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "hr",
}
_INLINE = {
    "span",
    "a",
    "b",
    "strong",
    "em",
    "i",
    "u",
    "s",
    "small",
    "img",
    "font",
    "tbody",
    "thead",
    "table",
    "tfoot",
    "html",
    "body",
    "label",
}
_HIDDEN = {"script", "style", "head", "template"}
_TAG = re.compile(r"<(?:!--|/?[A-Za-z][\w:-]*(?:\s+[A-Za-z_:][^<>]*|\s*/?)>)")
_TECH = re.compile(
    r"^(?:\$ |# |>>> |Traceback |File \"|\d{4}-\d\d-\d\d|"
    r"(?:DEBUG|INFO|WARN|ERROR|FATAL)\b|[\w.-]+\s*[=:]|"
    r"(?:curl|sudo|aws|kubectl|python|ssh|docker|git|psql|export|systemctl|echo|grep|cat|SELECT)\s)"
)


class _Visible(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = []
        self.lists = []
        self.pre = 0
        self.cells = 0
        self.visible = False
        self.image = False

    def put(self, value):
        self.parts.append((value, bool(self.pre), False))

    def handle_starttag(self, tag, attrs):
        if tag in _HIDDEN:
            self.hidden.append(tag)
        if self.hidden:
            return
        if tag == "img":
            self.image = True
        if tag in {"pre", "code"}:
            if tag == "pre":
                self.put("\n")
            self.pre += 1
        elif tag in _BLOCKS or tag == "br":
            self.put("\n")
            if tag == "tr":
                self.cells = 0
        elif tag in {"ul", "ol"}:
            start = dict(attrs).get("start") or "1"
            self.lists.append(
                int(start)
                if tag == "ol" and re.fullmatch(r"[0-9]{1,8}", start)
                else 1
                if tag == "ol"
                else None
            )
        elif tag == "li":
            if self.lists and self.lists[-1] is not None:
                self.put(f"\n{self.lists[-1]}. ")
                self.lists[-1] += 1
            else:
                self.put("\n- ")
        elif tag in {"td", "th"}:
            if self.cells:
                self.parts.append((" | ", bool(self.pre), True))
            self.cells += 1
        elif tag not in _INLINE:
            # Preserve unknown angle-bracket notation such as <host>.
            self.put(self.get_starttag_text())

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return
        if tag in {"pre", "code"}:
            self.pre = max(0, self.pre - 1)
        if tag in {"ul", "ol"} and self.lists:
            self.lists.pop()
        if tag in _BLOCKS or tag in {"pre", "ul", "ol", "table"}:
            self.put("\n")
        elif tag not in _INLINE | _HIDDEN | {"td", "th", "code", "br", "li"}:
            self.put(f"</{tag}>")

    def handle_data(self, data):
        if not self.hidden:
            self.visible |= bool(data.strip())
            self.put(data)


def _lines(raw, info):
    # Avoid HTML5 partial entity decoding of query parameters such as &copy=1.
    raw = re.sub(r"&(?=[a-zA-Z][\w.-]*=)", "&amp;", raw)
    if _TAG.search(raw):
        parser = _Visible()
        try:
            raw = re.sub(r"<(?=[a-zA-Z]\w*\s+(?:&&|\|\||[+*/<>]))", "&lt;", raw)
            parser.feed(raw)
            parser.close()
        except (AssertionError, ValueError):
            # Keep only text parsed before a malformed declaration.
            info.invalid = True
        info.image = parser.image
        info.markup = True
        parts = parser.parts
    else:
        parts = [(unescape(raw), False, False)]
    cells = [[]]
    protected = False

    def render():
        strings = ["".join(cell) for cell in cells]
        if protected or len(strings) == 1:
            return " | ".join(strings)
        filled = [v.strip() for v in strings if v.strip()]
        info.artifacts += len(strings) - len(filled)
        return " | ".join(filled)

    for part, pre, separator in parts:
        if separator:
            cells.append([])
            continue
        for index, text in enumerate(part.split("\n")):
            if index:
                line = render()
                if not info.markup or parser.visible:
                    yield line, protected
                cells, protected = [[]], False
            cells[-1].append(text)
            protected |= pre
    last = render()
    if not info.markup or parser.visible:
        yield last, protected


_GREETING = re.compile(
    r"(?:best regards|kind regards|regards|sincerely|thank you|thanks|salam hormat|"
    r"hormat saya|salam|terima kasih)[,.! ]*|--",
    re.IGNORECASE,
)
_CONTACT = re.compile(
    r"(?:(?:e-?mail|tel(?:epon)?|phone|mobile|fax|hp|wa|web(?:site)?)\s*[:.-]?\s*)?"
    r"(?:[\w.+-]+@[\w.-]+|\+?[\d(). -]{7,}|(?:www\.|https?://)[\w.-]+/?)",
    re.IGNORECASE,
)
_DISCLAIMER = re.compile(
    r"(?:(?:confidentiality notice|disclaimer|pemberitahuan kerahasiaan)\s*[:.-]?\s*)?"
    r"(?:(?:this (?:e-?mail|message)(?: and (?:its |any )?attachments)? "
    r"(?:is confidential|is intended (?:only|solely)|may contain confidential))|"
    r"(?:(?:pesan|e-?mail|surat elektronik) ini (?:bersifat rahasia|hanya ditujukan|"
    r"mengandung informasi rahasia)))"
    r"(?: and (?:is )?intended (?:only )?for the (?:intended )?(?:recipient|addressee)|"
    r" (?:for|to) the (?:intended )?(?:recipient|addressee)|"
    r" dan hanya ditujukan untuk penerima(?: yang dituju)?| untuk penerima(?: yang dituju)?|"
    r" information| password\s*[:=]\s*[^\s]+)?[.!]?|"
    r"(?:please consider the environment before printing this (?:e-?mail|message)|"
    r"mohon pertimbangkan lingkungan sebelum mencetak email ini)[.!]?",
    re.IGNORECASE,
)
_SIGNOFF = re.compile(r"(?:(?:PT|CV)\.? )?[A-Z][\w.-]*(?: [A-Z][\w.-]*){0,5}")
_ACTION = re.compile(
    r"\b(?:approve\w*|approval|restart|deploy|check|please|must|fix|run|error|"
    r"request|follow|disetujui|setuju|tolong|mohon|cek|jalankan|instruksi|periksa)\b",
    re.IGNORECASE,
)


# Remove only known fragments. A postscript or a technical line ends the match.
_PROTECTED = re.compile(
    r"^\[|^(?:re|fw|fwd|ps|p\.s\.|from|to|subject|sent|dari|kepada)\s*[:.]|"
    r"\b(?:reason|waiting|owner|result|finding|pending|follow[- ]?up|action|sla|"
    r"approval|approved|declined|reject\w*|escalat\w*|ditolak|eskalasi|"
    r"incident|http|server|port|failed|investigation|troubleshoot\w*|resolution|"
    r"password|token|api.key|next|contact|hubungi|urgent|rollback|confirm|"
    r"update|tunggu|kirim|jadwal|selesai|ticket|tiket|restore|reboot|cancel|stop|"
    r"test|investigate|disable|enable|start|hold|retry|execute|shutdown|verify|"
    r"approved|rejected|escalated|restart|resolve|rollback|maintenance|disetujui)\b",
    re.IGNORECASE,
)
_LEGAL = re.compile(
    r"(?:if (?:you (?:have )?received (?:this (?:email|message)|it) |received )in error,? "
    r"(?:please )?(?:notify the sender and )?delete (?:it|this (?:email|message))|"
    r"jika (?:anda )?(?:salah menerima|menerima (?:email|pesan) ini karena kesalahan),? "
    r"(?:mohon |harap )?(?:beri tahu pengirim dan )?hapus (?:email|pesan) ini|"
    r"unauthorized (?:use|disclosure|distribution|copying)(?:,? (?:or )?(?:use|disclosure|distribution|copying))* is prohibited)[.!]?",
    re.IGNORECASE,
)
_HEADER = re.compile(
    r"(?:confidentiality notice|disclaimer|pemberitahuan kerahasiaan)\s*:?",
    re.IGNORECASE,
)
_ADDRESS = re.compile(
    r"(?:jl\.?|jalan|gedung|menara|lantai|alamat:|address:)\s+[\w ,.()#/-]{3,100}|"
    r"\d{1,6} [\w .-]{1,55} (?:street|road|avenue|boulevard|lane)(?:, [\w ,.-]{2,45})?",
    re.IGNORECASE,
)
_COMPANY = re.compile(
    r"(?:PT|CV)\.? [\w &.-]{2,70}|[\w &.-]{2,70} (?:Ltd|Inc|LLC|Tbk|Corp)\.?",
    re.IGNORECASE,
)


def _disclaimer(text):
    first, sep, rest = text.partition(". ")
    if sep and _LEGAL.fullmatch(rest):
        text = first + "."
    if not _DISCLAIMER.fullmatch(text):
        return False
    tail = (
        text.lower().removeprefix("please consider").removeprefix("mohon pertimbangkan")
    )
    # Keep instructions, technical context and anything after an unrecognized sentence.
    return not (
        _ACTION.search(tail)
        or _PROTECTED.search(re.sub(r"(?i)password\s*[:=]\s*\S+", "", tail))
        or re.search(r"https?://|@|\d{1,2}:\d{2}", tail)
    )


def _signature_end(lines, start, protected):
    identity = contacts = company = 0
    end = start
    for i in range(start + 1, min(start + 19, len(lines))):
        if i in protected:
            break
        text = lines[i].strip()
        if not text:
            continue
        if _disclaimer(text) or _HEADER.fullmatch(text):
            if identity and _disclaimer(text):
                return i
            break
        if _GREETING.fullmatch(text):
            break
        # A table row is consumed only when every populated cell is recognized.
        for cell in text.split(" | "):
            cell = cell.strip()
            if _CONTACT.fullmatch(cell) and not re.fullmatch(
                r"(?:\d{1,3}\.){3}\d{1,3}", cell
            ):
                contacts += 1
            elif _ACTION.search(cell) or _PROTECTED.search(cell):
                return end
            elif _COMPANY.fullmatch(cell):
                company += 1
            elif _ADDRESS.fullmatch(cell) and (identity or company):
                continue
            elif (
                not contacts
                and not company
                and not identity
                and _SIGNOFF.fullmatch(cell)
            ):
                identity += 1
            else:
                return end
        if contacts and (identity or company):
            end = i + 1
    return end


def _strip_blocks(lines, protected):
    kept = []
    signatures = disclaimers = 0
    i = 0
    while i < len(lines):
        text = lines[i].strip()
        if i not in protected:
            if _GREETING.fullmatch(text):
                end = _signature_end(lines, i, protected)
                if end > i:
                    signatures += 1
                    i = end
                    continue
            first = i
            if _HEADER.fullmatch(text):
                first += 1
                while first < len(lines) and not lines[first]:
                    first += 1
            if (
                first < len(lines)
                and first not in protected
                and _disclaimer(lines[first].strip())
            ):
                disclaimers += 1
                i = first + 1
                while (
                    i < len(lines)
                    and i not in protected
                    and _LEGAL.fullmatch(lines[i].strip())
                ):
                    i += 1
                continue
        if lines[i] or i in protected or (kept and kept[-1]):
            kept.append(lines[i])
        i += 1
    return "\n".join(kept).rstrip(), signatures, disclaimers


@dataclass
class _Source:
    image: bool = False
    markup: bool = False
    invalid: bool = False
    artifacts: int = 0


@dataclass(frozen=True)
class CleanText:
    text: str | None
    removed_footer: bool = False
    signatures: int = 0
    disclaimers: int = 0
    artifacts: int = 0
    image: bool = False
    markup: bool = False
    invalid: bool = False


def normalize_text(value: str | None) -> CleanText:
    if value is None:
        return CleanText(None)
    raw = value.replace("\r\n", "\n").replace("\r", "\n")
    info = _Source()
    protected = set()
    lines = []
    for line, pre in _lines(raw, info):
        line = line.replace("\xa0", " ").rstrip()
        if pre and (line or lines):
            protected.add(len(lines))
        if not line:
            if lines and (lines[-1] or pre):
                lines.append("")
        elif (
            pre
            or _TECH.match(line.lstrip())
            or (line[0].isspace() and (lines or "\n" in raw))
        ):
            lines.append(line)
        else:
            lines.append(re.sub(r"[ \t]+", " ", line).strip())
    text, sig, legal = _strip_blocks(lines, protected)
    return CleanText(
        text,
        bool(sig or legal),
        sig,
        legal,
        info.artifacts,
        info.image,
        info.markup,
        info.invalid,
    )
