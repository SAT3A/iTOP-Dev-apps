"""Pure candidate quality checks; findings are reported without deleting or rewriting candidates."""
import re
from dataclasses import dataclass

from app.policy.shared.obligations import POLARITY, POLICED, STRENGTH, added_obligation, modal_classes

_WORD = re.compile(r"\b[\w]+\b", re.UNICODE)
_LEADING_HEADING_NUMBER = re.compile(r"^\s*(?:(?:\d+(?:\.\d+)*\.?)|(?:[ivxlcdm]+\.?)|(?:[a-z]\)))\s+", re.IGNORECASE)
_TRAILING_PUNCTUATION = re.compile(r"[\W_]+$", re.UNICODE)
_FRAGMENT_START = {"dan", "atau", "serta", "karena", "jika", "dengan", "yang", "kecuali", "namun", "tetapi"}
_FRAGMENT_END = {"dan", "atau", "serta", "dengan", "untuk", "terhadap", "pada", "di", "ke", "yang", "karena"}
_PURPOSE_SCOPE = {"tujuan", "scope", "ruang lingkup", "cakupan", "purpose", "introduction", "pendahuluan"}
_OBLIGATION_CLASS = {"MUST": "REQUIRE", "MUST_NOT": "PROHIBIT", "SHOULD": "ADVISE", "MAY": "OPTIONAL"}


@dataclass(frozen=True)
class QualityIssue:
    candidate_key: str
    kind: str
    issue_code: str
    description: str
    duplicate_of: str = ""


def _get(item, key, default=None):
    return item.get(key, default) if isinstance(item, dict) else getattr(item, key, default)


def check_standalone(requirement):
    """Return (is_standalone, concise_reason); conservative heuristic, not a language-model judgment."""
    text = " ".join((requirement or "").split())
    words = _WORD.findall(text)
    if len(words) < 4:
        return False, "Requirement kurang dari empat kata."
    if text.endswith(":"):
        return False, "Requirement berakhir dengan pengantar daftar (:)."
    if words[0].lower() in _FRAGMENT_START:
        return False, "Requirement dimulai dengan penghubung sehingga tampak sebagai potongan."
    if words[-1].lower() in _FRAGMENT_END:
        return False, "Requirement berakhir dengan frasa yang menggantung."
    return True, ""


def _compatible(wanted, source_classes):
    wanted_strength = STRENGTH[wanted]
    wanted_polarity = POLARITY[wanted]
    for source in source_classes:
        if STRENGTH[source] < wanted_strength:
            continue
        if wanted == "RESTRICT":
            if source in {"RESTRICT", "PROHIBIT"}:
                return True
        elif wanted_polarity & POLARITY[source]:
            return True
    return False


def _grounded_source_texts(grounded):
    refs = _get(grounded, "source_refs", []) or []
    return [(ref, str(_get(ref, "exact_quote", "") or "")) for ref in refs]


def _normalize_section_heading(heading):
    normalized = " ".join(str(heading or "").casefold().split())
    normalized = _LEADING_HEADING_NUMBER.sub("", normalized)
    normalized = _TRAILING_PUNCTUATION.sub("", normalized).strip()
    return " ".join(normalized.split())


def _title_without_source_modal(grounded):
    texts = _grounded_source_texts(grounded)
    by_section = {}
    for ref, text in texts:
        by_section.setdefault(str(_get(ref, "section_id", "")), []).append(text)
    headings = _get(grounded, "section_headings", {}) or {}
    for section_id, section_texts in by_section.items():
        heading = _normalize_section_heading(headings.get(section_id, ""))
        if not any(heading == phrase or heading.startswith(phrase + " ") for phrase in _PURPOSE_SCOPE):
            continue
        if not modal_classes(" ".join(section_texts)):
            return True
    return False


def check_obligation_support(candidate, grounded):
    """Return (supported, reason) using the shared obligation vocabulary and inherited CONTEXT evidence."""
    if grounded is None:
        return False, "Kutipan sumber terverifikasi tidak tersedia."
    obligation = str(_get(candidate, "obligation", "") or "")
    wanted = _OBLIGATION_CLASS.get(obligation)
    if wanted is None:
        return False, "Kelas kewajiban kandidat tidak dikenal."
    refs_and_text = _grounded_source_texts(grounded)
    source_texts = [text for _, text in refs_and_text]
    classes = set()
    for text in source_texts:
        classes.update(modal_classes(text))
    if _title_without_source_modal(grounded):
        return False, "Sumber pada section tujuan/ruang lingkup tidak memuat kata kewajiban."
    if not classes:
        return False, "Kutipan sumber dan konteks warisan tidak memuat kata kewajiban."
    if not _compatible(wanted, classes):
        # Reuse the shared classifier to distinguish a polarity reversal from a stronger unsupported class.
        policy_reason = added_obligation(_get(candidate, "requirement", ""), source_texts)
        if policy_reason and policy_reason[0] == "POLARITY":
            return False, policy_reason[1]
        if wanted in {"PROHIBIT", "REQUIRE"} and any(
                not (POLARITY[wanted] & POLARITY[source]) for source in classes):
            return False, "Polaritas kewajiban kandidat berlawanan dengan sumber."
        return False, "Kelas kewajiban kandidat lebih kuat atau tidak didukung sumber."
    requirement = str(_get(candidate, "requirement", "") or "")
    added = added_obligation(requirement, source_texts)
    if added:
        return False, added[1]
    return True, ""


def _norm_requirement(text):
    return " ".join((text or "").casefold().split())


def find_duplicates(candidates, grounded):
    """Report every later candidate duplicating an earlier one; never remove either candidate."""
    grounded_by_key = {_get(item, "candidate_key", ""): item for item in grounded}
    seen_requirement, seen_source = {}, {}
    issues = []
    for candidate in candidates:
        key = str(_get(candidate, "candidate_key", "") or "")
        requirement = _norm_requirement(str(_get(candidate, "requirement", "") or ""))
        grounded_item = grounded_by_key.get(key)
        primary = _get(grounded_item, "primary", {}) if grounded_item is not None else {}
        quote_hash = _get(primary, "quote_hash", "") if primary else ""
        obligation = str(_get(candidate, "obligation", "") or "")
        source_key = (quote_hash, obligation) if quote_hash else None
        duplicate_of = seen_requirement.get(requirement) if requirement else None
        duplicate_reason = "Requirement ternormalisasi sama dengan kandidat lain."
        if duplicate_of is None and source_key and source_key in seen_source:
            duplicate_of = seen_source[source_key]
            duplicate_reason = "Kutipan PRIMARY dan obligation sama dengan kandidat lain."
        if duplicate_of is not None:
            issues.append(QualityIssue(key, "AMBIGUITY", "DUPLICATE_CANDIDATE",
                                       duplicate_reason, duplicate_of))
        if requirement:
            seen_requirement.setdefault(requirement, key)
        if source_key:
            seen_source.setdefault(source_key, key)
    return issues


def quality_issues(candidates, grounded):
    """Return quality findings; all input candidates remain available for human review."""
    grounded_by_key = {_get(item, "candidate_key", ""): item for item in grounded}
    issues = []
    for candidate in candidates:
        key = str(_get(candidate, "candidate_key", "") or "")
        standalone, reason = check_standalone(str(_get(candidate, "requirement", "") or ""))
        if not standalone:
            issues.append(QualityIssue(key, "AMBIGUITY", "NOT_STANDALONE", reason))
        supported, reason = check_obligation_support(candidate, grounded_by_key.get(key))
        if not supported:
            issues.append(QualityIssue(key, "AMBIGUITY", "OBLIGATION_UNSUPPORTED", reason))
    issues.extend(find_duplicates(candidates, grounded))
    return issues
