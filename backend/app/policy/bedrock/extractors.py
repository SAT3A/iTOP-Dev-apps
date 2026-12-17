"""Extractor interface, the heuristic mock (test double) and the extractor factory. The real one is app/policy/bedrock/extractor.py.

An extractor performs the three model-driven stages of a compile run:
    map()             whole document        -> DocumentMap
    extract()         per section, with map -> CompileOutput
    check_omission()  second, independent   -> OmissionReport

The real implementation will call AWS Bedrock (blocked: model id, region, security approval, baseline C8).
HeuristicExtractor is NOT an LLM: it applies keyword rules so the pipeline can run end to end and be tested.
Its output is deliberately plain (mostly SEMANTIC rules, generic criteria) and is marked in `ambiguities`.
Everything it returns is checked by Python exactly like LLM output would be.
"""
import os
import re

from pydantic import ValidationError

from app.policy.shared.contract import CompileOutput, DocumentMap, OmissionReport
from app.policy.legacy.source_check import build_units
from app.policy.shared.splitter import locate

PROMPT_VERSION = "heuristic-1"
DEFAULT_EXTRACTOR = "heuristic-mock"


class ExtractorError(Exception):
    """Message is safe to show to the user."""


class ExtractorUnavailable(ExtractorError):
    pass


OBL_MUST_NOT = re.compile(r"\b(dilarang|tidak boleh|tidak diperbolehkan|jangan|must not|shall not|prohibited)\b", re.I)
OBL_MUST = re.compile(r"\b(wajib|harus|diwajibkan|hanya boleh|must|shall|required)\b", re.I)
OBL_SHOULD = re.compile(r"\b(sebaiknya|disarankan|should|recommended)\b", re.I)
OBL_MAY = re.compile(r"\b(boleh|may|optional)\b", re.I)
BROAD = re.compile(r"\b(harus|wajib|dilarang|jangan|tidak|hanya|setiap|seluruh|semua|sebelum|setelah|minimal|maksimal|"
                   r"perlu|bertanggung jawab)\b", re.I)
INTRO_HEADING = re.compile(r"\b(tujuan|pengantar|pendahuluan|scope|ruang lingkup|introduction|overview)\b", re.I)
STATUS_HEADING = re.compile(r"\bstatus\s+(new|assigned|pending|resolved|closed)\b", re.I)
FOLLOWUP = re.compile(r"follow-?up|tindak lanjut", re.I)
CREDENTIAL = re.compile(r"password|secret|token|credential|api key|private key", re.I)
NOTE = "Dibuat oleh extractor heuristik (bukan LLM); periksa dan lengkapi saat review"


def classify_obligation(text):
    text = text.strip()
    if text.endswith(":"):
        return None
    for pattern, obligation in ((OBL_MUST_NOT, "MUST_NOT"), (OBL_MUST, "MUST"),
                                (OBL_SHOULD, "SHOULD"), (OBL_MAY, "MAY")):
        if pattern.search(text):
            return obligation
    return None


def normalized(text):
    return " ".join(text.split()).lower()


class HeuristicExtractor:
    name = DEFAULT_EXTRACTOR
    model_id = None
    prompt_version = PROMPT_VERSION

    # ---------------------------------------------------------------- MAP
    def map(self, src):
        sections, bodies = [], {}
        for section in src.sections:
            units = build_units(src, section)
            requirements = sum(1 for u in units if u.kind == "text" and classify_obligation(u.text))
            others = len(units) - requirements
            if not units:
                classification = "INTRODUCTION" if section.position == 0 else "OTHER"
            elif INTRO_HEADING.search(section.heading or ""):
                classification = "INTRODUCTION"
            elif requirements and others:
                classification = "MIXED"
            elif requirements:
                classification = "REQUIREMENT"
            elif "template" in (section.heading or "").lower():
                classification = "TEMPLATE"
            elif all(u.kind == "code" for u in units):
                classification = "EXAMPLE"
            else:
                classification = "OTHER"
            sections.append({"section_id": section.section_id, "classification": classification})
            body = section.text.split("\n", 1)[1].strip() if "\n" in section.text else ""
            if len(body) > 40:
                bodies.setdefault(normalized(body), []).append(section.section_id)
        duplicates = [{"section_ids": ids, "description": "Isi section identik"}
                      for ids in bodies.values() if len(ids) > 1]
        return _model(DocumentMap, {"schema_version": "1.0", "sections": sections, "duplicates": duplicates})

    # ------------------------------------------------------------ EXTRACT
    def extract(self, src, document_map):
        classes = {item.section_id: item.classification.value for item in document_map.sections}
        seen, results = {}, []
        for section in src.sections:
            units = [u for u in build_units(src, section) if len(u.text.strip()) >= 3]
            if not units:
                continue
            intro = classes.get(section.section_id) == "INTRODUCTION"
            status = STATUS_HEADING.search(section.heading or "")
            rules, others = [], []
            for unit in units:
                quote = unit.text.strip()[:2000]
                obligation = None if intro or unit.kind != "text" else classify_obligation(unit.text)
                if obligation is None:
                    reason = "INTRODUCTION" if intro else {"code": "EXAMPLE", "table_row": "DEFINITION"}.get(unit.kind, "OTHER")
                    others.append({"reason": reason, "quote": quote})
                    continue
                key = normalized(unit.text)
                if key in seen:
                    seen[key]["additional_sources"].append({"section_id": section.section_id, "quote": quote})
                    others.append({"reason": "DUPLICATE", "quote": quote, "duplicate_of": seen[key]["local_key"]})
                    continue
                rule = self._rule(f"r{section.position}_{len(rules) + 1}", section.section_id, quote, obligation, status)
                seen[key] = rule
                rules.append(rule)
            results.append({
                "section_id": section.section_id, "disposition": "HAS_RULES" if rules else "NOT_REQUIREMENT",
                "rules": rules, "not_requirements": others,
            })
        return _model(CompileOutput, {"schema_version": "1.0", "sections": results, "unresolved": []},
                      "Dokumen tidak memuat teks yang bisa diproses")

    @staticmethod
    def _rule(key, section_id, quote, obligation, status):
        requirement = " ".join(quote.split())[:500]
        subject, sources = "TICKET_STATE", ["public_log", "private_log"]
        evaluation = {"type": "SEMANTIC"}
        if obligation == "MUST_NOT" and CREDENTIAL.search(quote):
            subject = "JOURNAL_ENTRY"
            evaluation = {"type": "DETERMINISTIC",
                          "validator": {"name": "pattern_absent", "params": {"pattern_set": "credential"}}}
        elif FOLLOWUP.search(quote):
            sources = ["pending_reason", "public_log", "private_log"]
            evaluation = {"type": "DETERMINISTIC", "validator": {
                "name": "date_or_time_mentioned",
                "params": {"fields": ["pending_reason"], "near_keywords": ["follow-up", "tindak lanjut"]}}}
        conditions = []
        if status:
            conditions.append({"kind": "FIELD", "field": "status", "op": "IN", "values": [status.group(1).lower()]})
        verb = "tidak melanggar larangan" if obligation == "MUST_NOT" else "memenuhi ketentuan"
        return {
            "local_key": key, "source": {"section_id": section_id, "quote": quote}, "additional_sources": [],
            "requirement": requirement, "obligation": obligation, "subject": subject,
            "applicability": {"conditions": conditions}, "evaluation": evaluation, "evidence_sources": sources,
            "criteria": {"pass_when": [f"Ticket {verb}: {requirement[:200]}"],
                         "fail_when": [f"Ticket tidak {verb.replace('tidak ', '', 1)}: {requirement[:200]}"],
                         "unknown_when": ["Isi ticket tidak dapat dibaca"]},
            "examples": [], "depends_on": [], "ambiguities": [NOTE],
        }

    # --------------------------------------------------------- OMISSION
    def check_omission(self, src, output):
        by_id = {section.section_id: section for section in src.sections}
        covered = []
        for result in output.sections:
            for rule in result.rules:
                for source in [rule.source, *rule.additional_sources]:
                    section = by_id.get(source.section_id)
                    match = locate(src.text, source.quote, section.start_offset, section.end_offset) if section else None
                    if match:
                        covered.append((match.start, match.end))
        findings = []
        for section in src.sections:
            for unit in build_units(src, section):
                if unit.kind != "text" or len(unit.text.strip()) < 3 or not BROAD.search(unit.text):
                    continue
                if any(start < unit.end and unit.start < end for start, end in covered):
                    continue
                findings.append({"section_id": section.section_id, "quote": unit.text.strip()[:2000],
                                 "description": "Kalimat tampak seperti ketentuan tetapi belum menjadi rule"})
                if len(findings) >= 50:
                    break
        return _model(OmissionReport, {"schema_version": "1.0", "findings": findings})


def _model(model, data, empty_message=None):
    try:
        return model.model_validate(data)
    except ValidationError as error:
        if empty_message and any("at least 1" in item["msg"] for item in error.errors()):
            raise ExtractorError(empty_message) from None
        raise ExtractorError("Output extractor tidak valid: " + error.errors()[0]["msg"]) from None


def extractor_name():
    """Bedrock is the real extractor. heuristic-mock stays available only when asked for by name (tests)."""
    return (os.getenv("COMPILER_EXTRACTOR") or "bedrock").strip()


def get_extractor(name=None):
    name = name or extractor_name()
    if name == DEFAULT_EXTRACTOR:
        return HeuristicExtractor()
    if name == "bedrock":
        from app.policy.bedrock.extractor import build_bedrock_extractor

        return build_bedrock_extractor()
    raise ExtractorUnavailable(f"Extractor '{name}' tidak dikenal")
