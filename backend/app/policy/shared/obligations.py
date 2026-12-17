"""Modal (obligation) classes: the ONE place that defines which words count as which kind of obligation.

Used only to police what the MODEL ADDS in a rule's `requirement` (app.policy.v2.units_check.check_extract, code UNSUPPORTED_OBLIGATION).
It is not the obligation-word safeguard of the pipeline: that one (assemble.OBLIGATION_WORDS and units.EXTRA_CUE, which decide
`Unit.cue`) is unchanged and no cue is added to it here.

Classes (a word is matched whole, case-insensitively, no Unicode change; "harus" does not match inside "diharuskan", which has
its own entry):
  REQUIRE   harus, wajib, perlu, mesti, diharuskan, diwajibkan, mewajibkan, must, shall, required, "is required to", mandatory
  PROHIBIT  dilarang, tidak boleh, jangan, tidak diperkenankan, tidak diperbolehkan, melarang, must not, shall not, prohibited
  RESTRICT  hanya boleh  (limits what is allowed: accepted where either REQUIRE or PROHIBIT is accepted, and satisfied by PROHIBIT)
  ADVISE    sebaiknya, disarankan, should
  OPTIONAL  boleh, dapat, may   (and the negated duties "tidak wajib", "tidak harus", "tidak perlu", "tidak diwajibkan", "not required")

Rules (requirement vs sources = the primary units, their support and everything they inherit):
  - a class in the requirement is acceptable when a source has the SAME polarity and an EQUAL OR STRONGER class
    (strength: REQUIRE = PROHIBIT = RESTRICT = 3 > ADVISE = 2 > OPTIONAL = 1). "harus" for a source "wajib" is fine;
    "harus" for a source "sebaiknya" is not;
  - polarity must agree: a prohibition in the source cannot become a positive duty, and the other way round;
  - OPTIONAL words in the requirement ("dapat", "boleh", "may") assert no duty and are never policed ("Ticket harus dapat dipahami");
  - a requirement without any REQUIRE/PROHIBIT/RESTRICT/ADVISE word is never refused here, whatever the sources say.
"""
import re

CLASS_WORDS = {
    "REQUIRE": ("harus", "wajib", "perlu", "mesti", "diharuskan", "diwajibkan", "mewajibkan", "must", "shall", "required",
                "is required to", "mandatory"),
    "PROHIBIT": ("dilarang", "tidak boleh", "jangan", "tidak diperkenankan", "tidak diperbolehkan", "melarang", "must not",
                 "shall not", "prohibited"),
    "RESTRICT": ("hanya boleh",),
    "ADVISE": ("sebaiknya", "disarankan", "should"),
    "OPTIONAL": ("boleh", "dapat", "may", "tidak wajib", "tidak harus", "tidak perlu", "tidak diwajibkan", "not required",
                 "is not required to"),
}
STRENGTH = {"REQUIRE": 3, "PROHIBIT": 3, "RESTRICT": 3, "ADVISE": 2, "OPTIONAL": 1}
# which polarity a class can stand for ("hanya boleh" limits what is allowed, so it fits either)
POLARITY = {"REQUIRE": {"+"}, "PROHIBIT": {"-"}, "RESTRICT": {"+", "-"}, "ADVISE": {"+"}, "OPTIONAL": {"+"}}
POLICED = ("REQUIRE", "PROHIBIT", "RESTRICT", "ADVISE")

_PHRASES = sorted(((phrase, name) for name, words in CLASS_WORDS.items() for phrase in words), key=lambda item: -len(item[0]))
_CLASS_OF = {phrase: name for phrase, name in _PHRASES}
_PATTERN = re.compile(r"(?<!\w)(?:" + "|".join(r"\s+".join(map(re.escape, phrase.split())) for phrase, _ in _PHRASES) + r")(?!\w)",
                      re.IGNORECASE)


def modal_classes(text):
    """The set of classes whose words occur in the text (longest phrase first, so "tidak boleh" is not also "boleh")."""
    found = set()
    for match in _PATTERN.finditer(text or ""):
        found.add(_CLASS_OF[" ".join(match.group(0).lower().split())])
    return found


def _accepted_by(wanted, source_classes):
    """Is a requirement's class `wanted` backed by some source class (same polarity, equal or stronger)?"""
    for source in source_classes:
        if STRENGTH[source] < STRENGTH[wanted]:
            continue
        if wanted == "RESTRICT":
            if source in ("RESTRICT", "PROHIBIT"):
                return True
            continue
        if POLARITY[wanted] & POLARITY[source]:
            return True
    return False


def added_obligation(requirement, source_texts):
    """None when the requirement adds no obligation beyond its sources, else (reason, message).

    reason: NO_SOURCE_MODAL (the sources write no obligation word at all), POLARITY (duty vs prohibition disagree) or
    STRONGER (the requirement is stronger than anything the sources write).
    """
    wanted = [name for name in modal_classes(requirement) if name in POLICED]
    if not wanted:
        return None
    sources = set()
    for text in source_texts:
        sources |= modal_classes(text)
    if not sources:
        return ("NO_SOURCE_MODAL", "requirement memakai kata kewajiban yang tidak ada di unit sumber maupun di pengantar/heading "
                "yang diwariskan; pernyataan tujuan tanpa dasar kewajiban dilaporkan sebagai unresolved, bukan rule")
    for name in sorted(wanted):
        if _accepted_by(name, sources):
            continue
        backed_by_opposite = any(POLARITY[name].isdisjoint(POLARITY[s]) for s in sources)
        if backed_by_opposite and not any(POLARITY[name] & POLARITY[s] for s in sources):
            return ("POLARITY", f"requirement menyatakan {name} tetapi sumber menulis {', '.join(sorted(sources))}: "
                    "kewajiban dan larangan tidak boleh dibalik")
        return ("STRONGER", f"requirement menyatakan {name} yang lebih kuat daripada sumber ({', '.join(sorted(sources))}); "
                "ikuti kekuatan kata di sumber")
    return None
