from uuid import UUID

from mcp.server.fastmcp import Context
from sqlalchemy import or_

from backend.app.mcp_servers.runtime import build_app, read, server
from backend.app.models.entities import AgencyPolicy, ClientPolicy, Playbook
from backend.app.schemas.evidence import Limit, Offset, Query, ToolResult
from backend.app.services.evidence import page, single

mcp = server("knowledge")
POLICY_FIELDS = ("feedback_sla_hours", "escalation", "approval_requirements")


@mcp.tool()
async def get_client_policy(company_id: UUID, ctx: Context) -> ToolResult:
    """Get a visible client's feedback SLA in hours, escalation path and approval requirements."""
    return await read(ctx, lambda repo: single(
        "knowledge", repo.find(ClientPolicy, ClientPolicy.company_id == company_id),
        ("company_id", *POLICY_FIELDS),
    ))


@mcp.tool()
async def get_agency_policy(ctx: Context) -> ToolResult:
    """Get the authenticated agency's default feedback SLA, escalation path and approval requirements."""
    return await read(ctx, lambda repo: single("knowledge", repo.find(AgencyPolicy), POLICY_FIELDS))


@mcp.tool()
async def search_playbooks(query: Query, ctx: Context, limit: Limit = 20, offset: Offset = 0) -> ToolResult:
    """Search tenant playbook titles and instructions by literal case-insensitive substring."""
    return await read(ctx, lambda repo: page(
        "knowledge",
        repo.page(Playbook, or_(Playbook.title.icontains(query, autoescape=True),
                                Playbook.body.icontains(query, autoescape=True)), limit=limit, offset=offset),
        ("title", "body"),
    ))


app = build_app(mcp)
