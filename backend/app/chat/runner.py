"""Run one durable turn or one explicitly confirmed existing business workflow."""
import asyncio
import logging
from time import monotonic
from traceback import extract_tb
from uuid import UUID

from fastapi import HTTPException

from backend.app.agent.model import ModelUnavailable
from backend.app.api import recovery
from backend.app.api.workspace import read_jobs
from backend.app.chat import agent, storage, tools
from backend.app.chat.contracts import Answer, Proposal, Usage
from backend.app.execution import store
from backend.app.recovery import registry
from backend.app.recovery.workflow import PlanningWorkflow
from backend.app.services.investigations import InvestigationError, InvestigationService


async def workflow(principal, command, on_progress, *, question='', on_preview=None, provenance='confirmed_workflow',
                   investigation_factory=None, plan_factory=PlanningWorkflow):
    usage = Usage(provenance=provenance)
    if not {'read', 'write'} <= principal.scopes:
        return Answer(text='Your credential cannot start recruitment workflows.'), usage
    job = read_jobs(principal.tenant_id, job_id=command.job_id).job
    if job.status != 'open':
        return Answer(text='This job is no longer open. The workflow did not run.', attachments=[tools.job_card(job)]), usage
    if command.operation == 'investigate':
        if job.review_status in ('completed', 'partial') and job.reviewed_at and (store.now()-job.reviewed_at).total_seconds() < 86_400:
            data = tools.inspect_job(principal, command)
            on_progress('Putting together what the records mean for this job')
            return await agent.explain_review(data, usage, question, on_preview=on_preview), usage
        on_progress('Reviewing recruitment records and supporting evidence')
        service = InvestigationService(investigation_factory) if investigation_factory else InvestigationService()
        result = await service.start(principal, job.id, None)
        usage.model_calls, usage.tool_calls = result.metrics.model_calls, result.metrics.tool_calls
        usage.input_tokens, usage.output_tokens = result.metrics.input_tokens, result.metrics.output_tokens
        usage.estimated_cost_usd = result.metrics.estimated_cost_usd or 0
        usage.metering_complete = result.metrics.usage_complete
        data = tools.inspect_job(principal, command)
        if result.status not in ('completed','partial'):
            return Answer(text='The review could not finish. Check the latest job records before deciding what to do next.',
                          attachments=data.attachments), usage
        on_progress('Putting together what the records mean for this job')
        return await agent.explain_review(data, usage, question, on_preview=on_preview), usage
    if not job.investigation_id or not any(issue.outcome != 'resolved' for issue in job.issues):
        return Answer(text='I need a confirmed open issue before preparing recovery.', attachments=[tools.job_card(job)]), usage
    plan_id = job.plan_id or registry.plan_id_for(job.investigation_id)
    if not registry.existing_plan(principal, plan_id):
        on_progress('Preparing permitted recovery actions')
        source = registry.fetch_investigation(principal, job.investigation_id)
        plan = await recovery.create(principal, source, plan_id, 1, None, plan_factory)
        complete = next((event for event in reversed(plan.trace) if event.get('input_tokens') is not None), {})
        usage.input_tokens, usage.output_tokens = complete.get('input_tokens', 0), complete.get('output_tokens', 0)
        usage.estimated_cost_usd = complete.get('estimated_cost_usd') or 0
        usage.metering_complete = complete.get('usage_complete', False)
        usage.model_calls = sum(event.get('event') == 'model' or event.get('node') == 'model' for event in plan.trace)
    else:
        plan = registry.fetch_plan(principal, plan_id)
    text = 'Here are the proposed recovery actions and any approvals they need.'
    if not plan.actions or plan.status not in ('ready_for_execution','awaiting_approval','partially_approved'):
        text = 'The current plan has no executable recovery actions. It needs review before work can start.'
    elif command.operation == 'recover':
        on_progress('Starting work through the existing approval and policy checks')
        receipt = store.begin(principal, plan.id, plan.version)
        view = tools.get_execution(principal.tenant_id, receipt['id'])
        text = f'The recovery is {view.status.lower()}. Each action will show its actual progress below.'
    result = tools.inspect_job(principal, command)
    return Answer(text=text, attachments=result.attachments), usage


async def process(principal, conversation, message, command, history, progress, preview=None):
    if principal is None:
        return Answer(text='This credential no longer has access.'), Usage(provenance='confirmed_workflow'), True
    try:
        if command:
            proposal = Proposal.model_validate({key:value for key,value in command.items() if key != 'source_turn_id'})
            source_id = command.get('source_turn_id')
            question = next((turn.message for turn in history if str(turn.id) == source_id), message)
            kwargs = {'question': question, 'on_preview': preview}
            if agent.scripted_mode():
                from backend.app.chat.test_provider import factories
                kwargs.update(factories(principal, proposal))
            answer, usage = await workflow(principal, proposal, progress, **kwargs)
        else:
            selection = None
            if agent.scripted_mode():
                from backend.app.chat.test_provider import select_turn
                selection = select_turn
            answer, usage = await agent.converse(principal, message, history, progress, selection=selection, on_preview=preview)
        return answer, usage, False
    except ModelUnavailable as error:
        return (Answer(text='The assistant model is unavailable. Your conversation is saved. You can retry this message once the local model is configured.'),
                Usage(provenance='live', error=error.reason), True)
    except (registry.RegistryError, InvestigationError, HTTPException):
        return (Answer(text='This workflow could not continue with the current job state or credential. Check the job before retrying.'),
                Usage(provenance='confirmed_workflow', metering_complete=False, error='workflow_unavailable'), True)


def execute(turn, claim):
    identity, lease = UUID(turn), UUID(claim)
    data = storage.begin(identity, lease)
    if data is None:
        return
    started = monotonic()
    try:
        answer, usage, failed = asyncio.run(process(*data,
            lambda text: storage.progress(identity, lease, text),
            lambda text: storage.progress(identity, lease, preview=text)))
    except Exception as error:
        frame = extract_tb(error.__traceback__)[-1]
        logging.getLogger(__name__).warning('chat turn failed (%s) at %s:%s', type(error).__name__, frame.name, frame.lineno)
        answer = Answer(text='This request was interrupted. Check the latest job state before trying any action again.')
        usage, failed = Usage(provenance='confirmed_workflow' if data[3] else 'live', metering_complete=False,
                              error='turn_interrupted'), True
    usage.elapsed_ms = int((monotonic()-started)*1000)
    storage.finish(identity, lease, answer, usage, failed=failed)
