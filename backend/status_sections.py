import re


STATUS_NAMES = ("new", "assigned", "pending", "resolved", "closed")


def extract_status_sections(markdown):
    sections = []
    headings = list(re.finditer(r"(?m)^##[ \t]+(\d+)\.[ \t]+([^\r\n]+)", markdown))
    for index, heading in enumerate(headings):
        title = heading[2].strip()
        status = title.lower().removeprefix("status ")
        if not title.lower().startswith("status ") or status not in STATUS_NAMES:
            continue
        end = headings[index + 1].start() if index + 1 < len(headings) else len(markdown)
        body = re.sub(r"\n[ \t]*---[ \t]*\s*$", "", markdown[heading.end():end]).strip()
        sections.append({
            "ticket_status": status, "section_ref": f"§{heading[1]}",
            "title": title, "guidance": body,
        })
    if sorted(section["ticket_status"] for section in sections) != sorted(STATUS_NAMES):
        raise ValueError("Expected exactly one SOP section for each of the five ticket statuses")
    return sections
