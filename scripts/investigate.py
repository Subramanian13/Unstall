import argparse
import json
import os
from uuid import UUID

import httpx

from backend.app.core.identity import AGENCY_SLUGS, fixture_id


def api_client(agency):
    token = next(
        entry["token"] for entry in json.loads(os.environ["UNSTALL_CREDENTIALS"])
        if entry["agency"] == agency and entry["name"] == "reader"
    )
    base = os.getenv("UNSTALL_API_URL", "http://127.0.0.1:8100")
    url = httpx.URL(base)
    if url.scheme != "http" or url.host not in {"api", "localhost", "127.0.0.1"} or url.userinfo:
        raise ValueError("Use a local sandbox API URL")
    return httpx.Client(base_url=base, headers={"Authorization": f"Bearer {token}"},
                        timeout=310, trust_env=False)


def list_pages(client, url, limit=50):
    offset = 0
    while offset is not None:
        response = client.get(url, params={"limit": limit, "offset": offset})
        response.raise_for_status()
        page = response.json()
        yield from page["records"]
        offset = page["next_offset"]


def print_trace(client, path):
    for event in list_pages(client, f"{path}/trace"):
        suffix = f" {event['tool']}" if "tool" in event else ""
        if "evidence_count" in event:
            suffix += f" ({event['evidence_count']} records)"
        print(f"[{event['node']}] {event['outcome']}{suffix}")


def main():
    parser = argparse.ArgumentParser(description="Run or inspect a sandbox investigation.")
    parser.add_argument("agency", choices=AGENCY_SLUGS)
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--job-id", type=UUID)
    selector.add_argument("--job-index", type=int, choices=range(8))
    selector.add_argument("--trace", type=UUID)
    selector.add_argument("--resume", type=UUID)
    args = parser.parse_args()
    path = f"/agencies/{args.agency}/investigations"
    with api_client(args.agency) as client:
        if args.trace:
            print_trace(client, f"{path}/{args.trace}")
            return
        if args.resume:
            response = client.post(f"{path}/{args.resume}/resume")
        else:
            job_id = args.job_id or fixture_id(f"{args.agency}/job/{args.job_index}")
            response = client.post(path, json={"job_id": str(job_id)})
        body = response.json()
        if "id" in body:
            print_trace(client, f"{path}/{body['id']}")
        print(json.dumps(body, indent=2))
        if not response.is_success:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
