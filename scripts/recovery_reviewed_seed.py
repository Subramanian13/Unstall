"""Refresh synthetic sources and persist a reviewed evaluation input."""
import argparse
import asyncio
from datetime import UTC, datetime
from uuid import uuid4

from backend.app.agent.config import AgentSettings, evaluation_clock
from backend.app.agent.evidence import merge_evidence, snapshot
from backend.app.agent.validation import validate_draft
from backend.app.agent.workflow import InvestigationWorkflow, new_state
from backend.app.core.identity import fixture_id, investigation_reader
from backend.app.integrations.mcp_client import SandboxMCPClient, server_urls
from backend.app.services.investigations import create_row, save


async def seed(agency, index, expected):
    tenant = fixture_id(agency)
    job = fixture_id(f"{agency}/job/{index}")
    client = SandboxMCPClient(server_urls(), investigation_reader(tenant))
    ident, now, settings = uuid4(), datetime.now(UTC), AgentSettings()
    reference = evaluation_clock().now()
    state = new_state(ident, tenant, job, reference, settings)
    observations = []
    for tool, service, args in (
        ("get_job", "recruitment", {"job_id": str(job)}),
        ("get_pipeline", "recruitment", {"job_id": str(job)}),
        ("get_tasks", "recruitment", {"job_id": str(job)}),
        ("list_interviews", "calendar", {"job_id": str(job)}),
        ("search_emails", "communication", {"job_id": str(job)}),
    ):
        result = await client.call(service, tool, args)
        assert result.status == "ok", (tool, result.status)
        observations.extend(snapshot(row, now, tool, uuid4()) for row in result.records)
    company = observations[0].evidence.content["company_id"]
    result = await client.call("knowledge", "get_client_policy", {"company_id": company})
    assert result.status == "ok"
    observations.extend(snapshot(row, now, "get_client_policy", uuid4()) for row in result.records)
    state["evidence"] = merge_evidence([], observations)
    state["risks"] = InvestigationWorkflow.assess(state)
    validated = validate_draft(None, state)
    confirmed = {item["category"] for item in validated["findings"]}
    if confirmed != set(expected):
        raise ValueError("Refreshed records do not match the independently reviewed fixture categories")
    state.update(validated)
    state.update(status="completed", termination_reason="independently_reviewed_fixture", validation_errors=[])
    create_row(tenant, ident, uuid4(), reference, settings, state)
    save(tenant, ident, state, settings)
    return ident


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("agency")
    parser.add_argument("job", type=int)
    parser.add_argument("expected", nargs="+")
    args = parser.parse_args()
    print(asyncio.run(seed(args.agency, args.job, args.expected)))
