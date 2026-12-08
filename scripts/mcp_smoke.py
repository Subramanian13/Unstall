import asyncio
import json
import logging
import os

from backend.app.integrations.mcp_client import SandboxMCPClient, server_urls


async def smoke():
    token = os.getenv("UNSTALL_SMOKE_TOKEN")
    if token is None:
        token = next(
            entry["token"] for entry in json.loads(os.environ["UNSTALL_CREDENTIALS"])
            if entry["agency"] == "meridian-search" and entry["name"] == "reader"
        )
    client = SandboxMCPClient(server_urls(), token)
    calls = {
        "recruitment": ("list_jobs", {"limit": 1}),
        "communication": ("search_emails", {"query": "thread", "limit": 1}),
        "calendar": ("list_interviews", {"limit": 1}),
        "knowledge": ("get_agency_policy", {}),
    }

    async def check(server, tool, arguments):
        catalog = await client.discover(server)
        names = sorted(entry.name for entry in catalog)
        if tool not in names:
            raise RuntimeError(f"{server} did not advertise {tool}")
        result = await client.call(server, tool, arguments)
        if result.status != "ok" or not result.records:
            raise RuntimeError(f"{server}/{tool} did not return evidence")
        return f"{server}: {', '.join(names)} | {tool} returned {len(result.records)} evidence record(s)"

    for line in await asyncio.gather(*(check(server, *call) for server, call in calls.items())):
        print(line)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    asyncio.run(smoke())
