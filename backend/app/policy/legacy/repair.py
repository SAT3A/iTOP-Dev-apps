"""Deterministic repair of structural noise in a model answer, applied BEFORE strict validation.

Why: the Bedrock wire schema makes every property required (a Bedrock limit), so a model fills fields that do not apply
to the case at hand, for example a description on a FIELD condition, or labels a section HAS_RULES while giving no rules.
Those values carry no policy content. The repairs below drop or derive them. They never invent content, never touch quotes,
requirements or criteria, and every repair is counted so it can be shown to the reviewer.

Not repaired on purpose (the validator must still reject them and the model is asked to correct them): missing or empty
criteria, bad quotes, unknown section ids, duplicate keys.
"""


def repair_compile_output(data):
    """Return (data, repairs) where repairs maps a repair code to how many times it was applied. Mutates data."""
    repairs = {}

    def count(code):
        repairs[code] = repairs.get(code, 0) + 1

    if not isinstance(data, dict):
        return data, repairs
    for section in data.get("sections") or []:
        if not isinstance(section, dict):
            continue
        rules = [rule for rule in (section.get("rules") or []) if isinstance(rule, dict)]
        others = [item for item in (section.get("not_requirements") or []) if isinstance(item, dict)]
        wanted = "HAS_RULES" if rules else "NOT_REQUIREMENT"
        if section.get("disposition") in ("HAS_RULES", "NOT_REQUIREMENT") and section["disposition"] != wanted:
            section["disposition"] = wanted
            count("DISPOSITION_DERIVED")
        for item in others:
            if item.get("reason") == "DUPLICATE" and not item.get("duplicate_of"):
                item["reason"], item["duplicate_of"] = "OTHER", None
                count("DUPLICATE_WITHOUT_TARGET")
            elif item.get("reason") != "DUPLICATE" and item.get("duplicate_of"):
                item["duplicate_of"] = None
                count("DUPLICATE_OF_IGNORED")
        for rule in rules:
            applicability = rule.get("applicability")
            for condition in (applicability.get("conditions") or []) if isinstance(applicability, dict) else []:
                if not isinstance(condition, dict):
                    continue
                if condition.get("kind") == "FIELD":
                    if condition.get("description") is not None or condition.get("quote") is not None:
                        condition["description"], condition["quote"] = None, None
                        count("FIELD_CONDITION_TEXT_DROPPED")
                elif condition.get("kind") == "SEMANTIC":
                    if condition.get("field") is not None or condition.get("op") is not None or condition.get("values"):
                        condition["field"], condition["op"], condition["values"] = None, None, []
                        count("SEMANTIC_CONDITION_FIELD_DROPPED")
            evaluation = rule.get("evaluation")
            if isinstance(evaluation, dict):
                has_validator = bool(evaluation.get("validator"))
                needs = bool(evaluation.get("needs_validator"))
                if evaluation.get("type") == "SEMANTIC":
                    if has_validator or needs:
                        evaluation["validator"], evaluation["needs_validator"] = None, False
                        count("SEMANTIC_VALIDATOR_DROPPED")
                elif has_validator and needs:
                    evaluation["needs_validator"] = False
                    count("VALIDATOR_FLAG_CLEARED")
                elif not has_validator and not needs and evaluation.get("type") in ("DETERMINISTIC", "HYBRID"):
                    evaluation["validator"], evaluation["needs_validator"] = None, True
                    count("NEEDS_VALIDATOR_SET")
            proposal = rule.get("proposal")
            if isinstance(proposal, dict) and not proposal.get("basis_quote"):
                if any(proposal.get(key) is not None for key in ("severity", "mandatory", "weight")):
                    proposal["severity"], proposal["mandatory"], proposal["weight"] = None, None, None
                    count("PROPOSAL_WITHOUT_BASIS_DROPPED")
    return data, repairs
