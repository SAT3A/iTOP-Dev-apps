"""Optional, conservative operations on storage-safe text only."""

import re

_GREETING = re.compile(
    r"(?:best regards|kind regards|regards|sincerely|hormat saya|salam hormat|terima kasih)[,.! ]*",
    re.IGNORECASE,
)
_NAME = re.compile(r"[A-Z][a-z'-]+(?: [A-Z][a-z'-]+){1,3}")
_JOB = re.compile(
    r"(?:(?:senior|junior|technical|it|cloud|support|operations|service|network|account|system|systems|infrastructure|customer|sales|business|development|project|layanan|teknis|staf|tim|manajer|teknisi|teknologi|informasi) ){1,4}(?:engineer|manager|specialist|analyst|support|lead|officer|teknis|operasional|pelanggan|jaringan)",
    re.IGNORECASE,
)
_COMPANY = re.compile(
    r"(?:(?:PT|CV)\.? [\w &.-]{2,65}|[\w &.-]{2,65} (?:Ltd|LLC|Inc|Corp|Tbk)\.?)"
)
_ADDRESS = re.compile(
    r"(?:(?:jalan|jl\.?|gedung|menara|lantai|alamat:|address:)\s+[\w .,#/-]{3,90}|\d{1,5} [\w .-]{1,50} (?:street|road|lane|avenue))",
    re.IGNORECASE,
)
_PHONE = re.compile(
    r"(?:tel(?:epon)?|phone|fax|mobile|hp|wa|t|f)\s*[:.]?\s*\+?[\d ()-]{7,26}",
    re.IGNORECASE,
)
_WEB = re.compile(
    r"(?:(?:web(?:site)?|email|e-mail)\s*:\s*)?(?:https?://|www\.|[\w.+-]+@)[\w.-]+\.[A-Za-z]{2,12}/?",
    re.IGNORECASE,
)
_GUARD = re.compile(
    r"\b(?:approval|approved|approve|rejected|reject|follow|owner|request|action|pending|responsible|hubungi|mohon|tolong|please|call|contact|error|sla|http|urgent|ditolak|disetujui|restart|server|check|cek|waiting|standby|restore|escalate|investigate|incident|confirm|update|rollback|schedule|deadline|result|deploy|kirim|retry|review|reboot|stop|start|disable|enable|cmd|run)\b|\d{1,2}:\d{2}|\d{4}[-/]\d|\d+\.\d+\.\d+\.",
    re.IGNORECASE,
)
_LEGAL = re.compile(
    r"(?:(?:disclaimer|confidentiality notice|pemberitahuan kerahasiaan)\s*[:.-]\s*)?"
    r"(?:this (?:e-?mail|message)(?: and (?:any|its) attachments)? "
    r"(?:is confidential|are confidential|may contain confidential information)"
    r"(?: and (?:is )?intended (?:only |solely )?for (?:the )?(?:named |intended )?(?:recipient|addressee))?"
    r"|(?:e-?mail|pesan|surat elektronik) ini(?: (?:dan|beserta) (?:seluruh )?lampirannya)? "
    r"(?:bersifat rahasia|mengandung informasi rahasia)"
    r"(?: dan hanya (?:ditujukan|diperuntukkan) (?:untuk|bagi) penerima(?: yang dituju)?)?)[.!]?",
    re.IGNORECASE,
)
_BOUNDARY = re.compile(
    r"(?:(?:on|pada) .{1,200} (?:wrote|menulis):|"
    r"(?:from|sent|to|subject|dari|dikirim|kepada|subjek|perihal):.*|"
    r"-*\s*(?:original message|forwarded message|pesan asli|pesan diteruskan|pesan yang diteruskan)\s*-*)",
    re.IGNORECASE,
)


def _signature(lines, start):
    """Require an entire ordered identity/job/company/contact pattern."""
    fields = []
    for i in range(start + 1, min(len(lines), start + 30)):
        line = lines[i].strip()
        if not line:
            continue
        if _GUARD.search(line):
            break
        if len(fields) < 3:
            if not (_NAME, _JOB, _COMPANY)[len(fields)].fullmatch(line):
                return start
        elif not (
            _ADDRESS.fullmatch(line) or _PHONE.fullmatch(line) or _WEB.fullmatch(line)
        ):
            break
        fields.append((i, line))
    contacts = [
        i for i, line in fields[3:] if _PHONE.fullmatch(line) or _WEB.fullmatch(line)
    ]
    if len(contacts) >= 2 and any(_PHONE.fullmatch(line) for _, line in fields[3:]):
        return contacts[-1] + 1
    return start


def cleanup_text(text):
    if not text:
        return text, 0, 0
    lines = text.split("\n")
    kept = []
    i = signatures = disclaimers = 0
    while i < len(lines):
        line = lines[i]
        # Do not strip indented command output or material inside quotes.
        if line and not line[0].isspace():
            if _GREETING.fullmatch(line):
                end = _signature(lines, i)
                if end > i:
                    signatures += 1
                    i = end
                    continue
            if _LEGAL.fullmatch(line.strip('“”‘’" ')):
                disclaimers += 1
                i += 1
                continue
        kept.append(line)
        i += 1
    if not (signatures or disclaimers):
        return text, 0, 0
    return "\n".join(kept).strip("\n"), signatures, disclaimers


def quote_candidate(text):
    """Return prefix and a single terminal, non-nested quote. Retain transport headers."""
    if not text or (
        ">" not in text
        and ":" not in text
        and "message" not in text.lower()
        and "pesan" not in text.lower()
    ):
        return None
    lines = text.split("\n")
    quoted = [i for i, line in enumerate(lines) if line.startswith(">")]
    headers = [i for i, line in enumerate(lines) if _BOUNDARY.fullmatch(line)]
    if quoted:
        start = quoted[0]
        if len(quoted) < 2 and not (start and start - 1 in headers):
            return None
        if any(not line.startswith(">") for line in lines[start:]):
            return None
        block = [line[1:].removeprefix(" ") for line in lines[start:]]
        if any(
            line.lstrip().startswith(">") or _BOUNDARY.fullmatch(line) for line in block
        ):
            return None
    elif headers and headers[-1] + 1 < len(lines):
        start = headers[-1] + 1
        if headers != list(range(headers[0], start)):
            return None
        block = lines[start:]
    else:
        return None
    body = "\n".join(block).strip("\n")
    if not body:
        return None
    return "\n".join(lines[:start]).rstrip("\n"), body
