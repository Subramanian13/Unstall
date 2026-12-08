"""Bounded sandbox monitoring and follow-up. Generation is opt-in."""
import asyncio
import os
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select

from backend.app.agent.config import evaluation_clock, settings_from_environment
from backend.app.core.identity import AGENCY_SLUGS, Principal, active_operator, fixture_id, investigation_reader
from backend.app.db.session import session
from backend.app.execution import outbox, store
from backend.app.integrations.mcp_client import MCPClientError, SandboxMCPClient, server_urls
from backend.app.models.entities import Investigation, RecoveryExecution, ScheduledWork
from backend.app.recovery import registry
from backend.app.recovery.workflow import PlanningWorkflow
from backend.app.services.investigations import InvestigationService

MAX_JOBS = 10
MONITOR_DAILY_MAX = 2


def schedule_scan(principal):
    registry.require_planner(principal)
    return request_scan(principal.tenant_id, principal.name)


def request_scan(tenant_id, actor):
    timestamp = store.now()
    bucket = int(timestamp.timestamp() // 3600)
    with session() as db, db.begin():
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"monitor:{tenant_id}", 0))))
        row = store.work(store.scoped(db, tenant_id), "monitor", f"monitor:{bucket}", timestamp,
                         data={"requested_by": actor})
        if row.status == "done" and row.data.get("error"):
            if actor == "sandbox-monitor":
                return {"scan_id": row.id, "status": "failed"}
            row.data = {"requested_by": actor}
            outbox.reschedule(row, timestamp)
        return {"scan_id": row.id, "status": row.status}


def scheduled_tenants():
    if os.getenv("UNSTALL_MONITOR_ENABLED") != "1":
        return
    for slug in set(os.getenv("UNSTALL_MONITOR_AGENCIES", "").split(",")) & set(AGENCY_SLUGS):
        request_scan(fixture_id(slug), "sandbox-monitor")


async def risk_scan(tenant):
    client = SandboxMCPClient(server_urls(), investigation_reader(tenant))
    reference = evaluation_clock().now()
    page = await client.call("recruitment", "list_jobs", {"status": "open", "limit": MAX_JOBS})
    if page.status != "ok":
        raise MCPClientError("recruitment", "list_jobs", "source_unavailable")
    candidates = []
    for job in page.records:
        if reference - job.timestamp < timedelta(hours=48):
            continue
        pipeline = await client.call("recruitment", "get_pipeline", {"job_id": str(job.record_id), "limit": 5})
        if pipeline.status not in {"ok", "not_found"}:
            raise MCPClientError("recruitment", "get_pipeline", "source_unavailable")
        if pipeline.status == "ok" and any(
            row.content.get("stage") in {"feedback", "offer_review", "scheduling"}
            and reference - row.timestamp >= timedelta(hours=48) for row in pipeline.records
        ):
            candidates.append(job.record_id)
    return candidates


def scan_source_failure(row, timestamp):
    failures = row.data.get("source_failures", 0) + 1
    row.data = {**row.data, "source_failures": failures}
    if failures >= 3:
        row.status = "done"
        row.data = {**row.data, "error": "recruitment_sources_unavailable"}
    else:
        outbox.reschedule(row, timestamp + timedelta(seconds=5 * failures))


def monitor_work(tenant, work_id, token):
    try:
        candidates = asyncio.run(risk_scan(tenant))
    except (MCPClientError, LookupError):
        with session() as db, db.begin():
            row = outbox.fetch_claim(db, tenant, work_id, token, "running")
            if row:
                scan_source_failure(row, store.now())
        return
    with session() as db, db.begin():
        row = outbox.fetch_claim(db, tenant, work_id, token, "running")
        if not row:
            return
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"monitor:{tenant}", 0))))
        timestamp = store.now()
        count = db.scalar(select(func.count()).select_from(ScheduledWork).where(
            ScheduledWork.tenant_id == tenant, ScheduledWork.kind == "investigate",
            ScheduledWork.created_at >= timestamp - timedelta(days=1),
        ))
        enabled = os.getenv("UNSTALL_MONITOR_MODEL") == "1"
        queued = []
        repo = store.scoped(db, tenant)
        if enabled:
            for job_id in candidates:
                if count >= MONITOR_DAILY_MAX:
                    break
                recent = db.scalar(select(Investigation.id).where(
                    Investigation.tenant_id == tenant, Investigation.job_id == job_id,
                    Investigation.created_at >= timestamp - timedelta(hours=24),
                ).limit(1))
                active = db.scalar(select(RecoveryExecution.id).where(
                    RecoveryExecution.tenant_id == tenant, RecoveryExecution.job_id == job_id,
                    RecoveryExecution.status.not_in(store.TERMINAL_EXECUTIONS),
                ).limit(1))
                if recent or active:
                    continue
                item = store.work(repo, "investigate", f"monitor-job:{job_id}:{timestamp:%Y-%m-%d}", timestamp,
                                  data={"job_id": str(job_id)})
                count += 1
                queued.append(str(item.id))
        row.data = {**row.data, "flagged_jobs": [str(item) for item in candidates], "queued": queued,
                    "model_enabled": enabled, "daily_limit": MONITOR_DAILY_MAX}
        row.status = "done"


def model_work(tenant, work_id, token, kind):
    with session() as db, db.begin():
        row = outbox.fetch_claim(db, tenant, work_id, token, "running")
        if not row:
            return
        repo = store.scoped(db, tenant)
        execution = None
        if kind == "followup":
            _, execution = store.lock_context(repo, row.execution_id)
            if execution.status != "unresolved":
                row.status = "done"
                return
        if execution and not active_operator(tenant, execution.requested_by):
            execution.followup = {"status": "human_review", "reason": "requesting_actor_no_longer_authorized"}
            row.status = "done"
            return
        enabled = os.getenv("UNSTALL_FOLLOWUP_MODEL" if execution else "UNSTALL_MONITOR_MODEL") == "1"
        if not enabled or settings_from_environment().max_cost_usd > .10:
            if execution:
                execution.followup = {"status": "human_review", "reason": "automatic_model_followup_disabled"}
                store.event(repo, execution, "followup_human_review_required")
            row.status = "done"
            return
        if row.data.get("model_budget_claimed"):
            # A crashed model call could have incurred charges, so no blind rerun.
            if execution:
                execution.followup = {"status": "human_review", "reason": "prior_model_attempt_uncertain"}
            row.status = "done"
            return
        row.data = {**row.data, "model_budget_claimed": True}
        operator = execution.requested_by if execution else "sandbox-monitor"
        job_id = execution.job_id if execution else UUID(row.data["job_id"])
        execution_id = execution.id if execution else None
    principal = Principal(operator, tenant, frozenset({"read", "write"}) if execution else frozenset({"read"}))
    try:
        investigation = asyncio.run(InvestigationService().start(principal, job_id, None))
        data = {"status": "investigated", "investigation_id": str(investigation.id),
                "investigation_metrics": investigation.metrics.model_dump(mode="json")}
        if execution_id and investigation.status in {"completed", "partial"}:
            source = registry.fetch_investigation(principal, investigation.id)
            plan_id = registry.plan_id_for(source.id)
            workflow = PlanningWorkflow(principal, plan_id, 1, job_id,
                                        registry.active_fingerprints(principal, job_id, plan_id))
            plan = asyncio.run(workflow.run(source))
            registry.create_version(principal, plan, None)
            data.update(status="next_plan_created", plan_id=str(plan.id), next_cycle=2, planning_metrics=plan.trace[-1])
    except Exception as error:
        data = {"status": "human_review", "reason": type(error).__name__}
    with session() as db, db.begin():
        row = outbox.fetch_claim(db, tenant, work_id, token, "running")
        if not row:
            return
        if execution_id:
            repo = store.scoped(db, tenant)
            _, current = store.lock_context(repo, execution_id)
            current.followup = data
            store.event(repo, current, "followup_result", **data)
        row.data = {**row.data, **data}
        row.status = "done"
