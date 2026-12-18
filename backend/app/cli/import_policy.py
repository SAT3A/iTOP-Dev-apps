import argparse
from pathlib import Path

from app.main import Policy, Rule, create_policy
from app.cli.status_sections import extract_status_sections


def main():
    parser = argparse.ArgumentParser(description="Import the iTop operations SOP as a draft")
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    sections = extract_status_sections(args.path.read_text(encoding="utf-8-sig"))
    pending = next(section for section in sections if section["ticket_status"] == "pending")
    result = create_policy(Policy(
        slug="it-operations-ticket-documentation-handover",
        title="IT Operations Ticket Documentation & Handover Policy",
        sections=sections,
        rules=[Rule(rule_code="PENDING-03", section_ref=pending["section_ref"], severity="high")],
    ))
    print(f'Draft version ID: {result["draft"]["id"]}')


if __name__ == "__main__":
    main()
