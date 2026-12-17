import csv
import json
import os
import re
from contextlib import contextmanager
from urllib.parse import urlsplit

import httpx


CLASS_AUDIT_STATUSES = {
    "UserRequest": {"new", "assigned", "pending", "resolved", "closed"},
    "Incident": {"new", "assigned", "pending", "resolved", "closed"},
    "Problem": {"new", "assigned", "resolved", "closed"},
    "Change": {"new", "assigned", "closed"},
}


class SourceError(Exception):
    pass


def parse_listing(body):
    if body.strip() == "Found: 0":
        return 0, []
    header = re.search(r"(?m)^\s*(id, [^\r\n]+)", body)
    total = re.search(r"Total number of objects found: (\d+)", body)
    if not header or not total:
        raise SourceError("MCP returned an unexpected ticket listing")
    lines = [line.strip() for line in body.splitlines() if re.match(r"^\s*\d+,", line)]
    rows = list(csv.DictReader(lines, fieldnames=header[1].split(", "), skipinitialspace=True))
    if any(None in row or not all(row.get(key) for key in ("id", "friendlyname", "title")) for row in rows):
        raise SourceError("MCP returned an invalid ticket row")
    return int(total[1]), rows


def pending_reason(body):
    header = re.search(r"(?m)^\s*(id, [^\r\n]+)", body)
    record = re.search(r"(?s)\{\s*\d+,\s*\"(.*)\"\s*\}\s*$", body)
    if not header or not record:
        raise SourceError("MCP returned an unexpected ticket detail")
    fields = header[1].split(", ")
    if "pending_reason" not in fields:
        raise SourceError("MCP detail does not expose pending_reason")
    values = record[1].rsplit('", "', len(fields) - fields.index("pending_reason"))
    if len(values) != len(fields) - fields.index("pending_reason") + 1:
        raise SourceError("MCP detail could not be parsed")
    return values[1]


class ItopMcp:
    def __init__(self):
        self.url = os.getenv("ITOP_MCP_URL", "")
        self.token = os.getenv("ITOP_PAT_TOKEN", "")
        endpoint = urlsplit(self.url)
        if endpoint.scheme != "https" or not endpoint.hostname or not self.token:
            raise SourceError("Set ITOP_MCP_URL (HTTPS) and ITOP_PAT_TOKEN")

    @contextmanager
    def session(self):
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json, text/event-stream"}
        with httpx.Client(timeout=30, headers=headers) as client:
            self.client = client
            protocol = self.call("initialize", {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "itop-audit", "version": "0.1"},
            })
            client.headers["MCP-Protocol-Version"] = protocol["protocolVersion"]
            self.call("notifications/initialized", {}, notification=True)
            yield self

    def call(self, method, params, *, notification=False):
        request = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            request["id"] = 1
        try:
            response = self.client.post(self.url, json=request)
            response.raise_for_status()
            if session_id := response.headers.get("Mcp-Session-Id"):
                self.client.headers["Mcp-Session-Id"] = session_id
            if notification:
                return None
            if "text/event-stream" in response.headers.get("Content-Type", ""):
                for line in response.text.splitlines():
                    if line.startswith("data:"):
                        message = json.loads(line[5:].strip())
                        if message.get("id") == request["id"]:
                            return message["result"]
                raise SourceError("MCP stream ended before the response")
            return response.json()["result"]
        except httpx.HTTPStatusError as error:
            raise SourceError(f"MCP HTTP error {error.response.status_code}") from None
        except (httpx.RequestError, ValueError, KeyError):
            raise SourceError(f"MCP {method} failed") from None

    def tool(self, name, arguments):
        result = self.call("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError") or not result.get("content"):
            raise SourceError(f"MCP tool failed: {name}")
        return "\n".join(item["text"] for item in result["content"] if item["type"] == "text")

    def scan_ticket_ids(self, ref=None, statuses=None):
        if ref and not re.fullmatch(r"[A-Z]{1,12}-\d{1,20}", ref):
            raise SourceError("Invalid ticket reference")
        queries = ["SELECT Ticket WHERE id > 0"]
        if statuses:
            queries = []
            for ticket_class, allowed in CLASS_AUDIT_STATUSES.items():
                matched = sorted(allowed.intersection(statuses))
                if matched:
                    values = ", ".join(f"'{status}'" for status in matched)
                    queries.append(f"SELECT {ticket_class} WHERE status IN ({values})")
        for query in queries:
            if ref:
                query += f" AND ref = '{ref}'"
            yield from self.scan_query_ids(query)

    def scan_query_ids(self, query):
        seen, page, expected = set(), 1, None
        while True:
            body = self.tool("iTop-search-any-object-by-oql", {
                "oql": query, "page": page, "limit": 500,
            })
            if body.strip() == "Found: 0" and page == 1:
                return
            total = re.search(r"Total number of objects found: (\d+)", body)
            ids = re.findall(r"(?m)^\s*(\d+),", body)
            if not total or not ids:
                raise SourceError("MCP returned an unexpected ticket scan page")
            if expected is None:
                expected = int(total[1])
            if int(total[1]) != expected or len(set(ids)) != len(ids) or seen.intersection(ids):
                raise SourceError("Ticket inventory changed while scanning")
            seen.update(ids)
            if len(seen) > expected:
                raise SourceError("Ticket scan count did not reconcile")
            yield ids
            if len(seen) == expected:
                return
            page += 1

    def tickets(self, ref=None):
        query = "SELECT UserRequest WHERE status = 'pending'"
        if ref:
            if not re.fullmatch(r"[A-Z]{1,12}-\d{1,20}", ref):
                raise ValueError("Invalid ticket reference")
            query += f" AND ref = '{ref}'"
        page, seen, expected = 1, set(), None
        while True:
            total, rows = parse_listing(self.tool("iTop-search-any-object-by-oql", {
                "oql": query, "page": page, "limit": 20,
            }))
            if expected is None:
                expected = total
            if total != expected or (not rows and len(seen) < expected):
                raise SourceError("Ticket pagination changed during the audit")
            for row in rows:
                if row["id"] in seen or row["status"] != "pending":
                    raise SourceError("Duplicate ticket or unexpected status from MCP")
                seen.add(row["id"])
                detail = self.tool("iTop-get-object-details-from-id", {
                    "object_class": "UserRequest", "object_id": int(row["id"]),
                })
                yield row, pending_reason(detail)
            if len(seen) == expected:
                break
            if len(seen) > expected:
                raise SourceError("MCP ticket count did not reconcile")
            page += 1
