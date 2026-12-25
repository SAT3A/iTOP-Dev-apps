"""TES MANUAL: cek service + itop_rest langsung ke iTop, tanpa nyalain FastAPI.

Cara pakai (dari folder backend):
    .\\.venv\\Scripts\\python.exe -m app.fetch_tickets.probe
    .\\.venv\\Scripts\\python.exe -m app.fetch_tickets.probe --status assigned
    .\\.venv\\Scripts\\python.exe -m app.fetch_tickets.probe --ref R-038162
"""
import argparse
import json

from app.envfile import load_env
from app.fetch_tickets import service
from app.fetch_tickets.itop_rest import ItopError

if __name__ == "__main__":
    load_env()
    parser = argparse.ArgumentParser()
    parser.add_argument("--status", default="pending")
    parser.add_argument("--ref")
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    try:
        if args.ref:
            print(json.dumps(service.get_ticket(args.ref), indent=2, ensure_ascii=False))
        else:
            result = service.get_tickets(args.status, args.limit)
            print(f"Total {args.status}: {result['total']}, ditampilkan: {len(result['items'])}\n")
            for row in result["items"]:
                print(f"{row['ref']:<10} {row['title'][:60]}")
                if row.get("pending_reason"):
                    print(f"{'':<10} pending_reason: {row['pending_reason'][:80]}")
    except (ItopError, ValueError) as error:
        raise SystemExit(f"GAGAL: {error}")
