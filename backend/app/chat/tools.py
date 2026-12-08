"""Typed read capabilities and exact-scope workflow proposals for chat."""
from datetime import timedelta
from uuid import UUID

from sqlalchemy import select

from backend.app.api.workspace import read_jobs
from backend.app.chat.contracts import (
    ApprovalCard, EvidenceRecord, ExecutionCard, InboxQuery, JobCard, JobLookup, Proposal, Recommendation,
    ReviewCard, ReviewContext, ReviewPoint, Target, ToolResult, WorkflowRequest, Worklist,
)
from backend.app.chat.storage import contains_secret
from backend.app.chat.models import Conversation, Subscription
from backend.app.db.session import session
from backend.app.execution import store
from backend.app.models.entities import Job, RecoveryExecution, RecoveryPlanVersion, ScheduledWork, VerificationRun
from backend.app.recovery import registry
from backend.app.schemas.investigation import InvestigationResult
from backend.app.services.investigations import get_investigation

CATEGORIES = {
    'client_feedback_delay': 'Client feedback is overdue', 'interview_scheduling_delay': 'Interview scheduling is delayed',
    'missed_recruiter_commitment': 'A recruiter follow-up was missed', 'candidate_followup_delay': 'Candidate follow-up is overdue',
    'offer_approval_delay': 'Offer approval is delayed', 'requirements_conflict': 'Job requirements need clarification',
}
ACTIONS = {
    'CREATE_INTERNAL_TASK': 'Recruiter task', 'CREATE_INTERNAL_NOTE': 'Recruiter note',
    'SEND_CLIENT_EMAIL': 'Client reminder', 'SEND_CANDIDATE_EMAIL': 'Candidate reminder',
    'PREPARE_EMAIL_DRAFT': 'Email draft', 'REQUEST_HUMAN_REVIEW': 'Human review', 'SCHEDULE_VERIFICATION': 'Follow-up check',
}
STATES = {
    'queued': 'Queued', 'running': 'In progress', 'waiting_for_approval': 'Waiting for approval',
    'waiting_for_dependency': 'Waiting for another action', 'waiting_for_verification': 'Following up',
    'resolved': 'Verified resolved', 'unresolved': 'Still open after verification',
    'completed': 'Actions completed', 'partially_completed': 'Some actions completed',
    'blocked': 'Blocked', 'failed': 'Failed', 'cancelled': 'Cancelled', 'expired': 'Expired',
}
NATURE = {'applications': 'Candidate application', 'communication_messages': 'Email correspondence',
          'interviews': 'Interview record', 'tasks': 'Recruiter task', 'client_policies': 'Client policy',
          'agency_policies': 'Agency policy'}
GUIDANCE = {
    'client_feedback_delay': ('The missing feedback leaves the hiring team without all the information it needs to decide what happens next.',
                              'Ask the hiring contact for the remaining feedback and a date they can provide it.'),
    'candidate_followup_delay': ('The candidate is still waiting to hear what happens next.',
                                 'Ask the assigned recruiter to confirm who will contact the candidate and when.'),
    'interview_scheduling_delay': ('The interview is still pending while the scheduling handoff is open.',
                                   'Confirm who owns scheduling and which times the candidate and panel can make.'),
    'offer_approval_delay': ('The offer is still waiting for an approval before it can advance.',
                             'Confirm the current approver and ask when they can review the offer.'),
    'requirements_conflict': ('The team may be working from different expectations about the role.',
                              'Ask the hiring contact to confirm the current requirements before the recruiter continues screening.'),
    'missed_recruiter_commitment': ('The person expecting the follow-up is still waiting for the promised update.',
                                    'Ask the assigned recruiter to follow up and record a new deadline.'),
}
ACTIVE = ('queued', 'running', 'waiting_for_dependency', 'waiting_for_approval', 'waiting_for_verification', 'partially_completed')


def workspace(tenant):
    items = []
    offset = 0
    for _ in range(3):
        page = read_jobs(tenant, 50, offset)
        items.extend(page.records)
        if page.next_offset is None:
            break
        offset = page.next_offset
    return items


def job_card(job):
    if job.status == 'paused':
        health = 'Paused'
    elif job.status == 'closed':
        health = 'Closed'
    elif not job.investigation_id:
        health = 'Not reviewed'
    elif job.health == 'healthy' and job.review_status == 'completed':
        health = 'On track'
    elif any(issue.outcome != 'resolved' for issue in job.issues):
        health = 'Needs attention'
    elif job.issues:
        health = 'Previously identified issues resolved'
    else:
        health = 'More information needed'
    return JobCard(job_id=job.id, title=job.title, client=job.client, health=health,
                   issues=[CATEGORIES.get(issue.category, 'Operational issue') for issue in job.issues if issue.outcome != 'resolved'],
                   investigation_id=job.investigation_id, plan_id=job.plan_id)


def review_card(tenant, job):
    if job.investigation_id is None:
        return None, None
    row = get_investigation(tenant, job.investigation_id)
    data = InvestigationResult.model_validate(row.result)
    references = {(reference.evidence_id, reference.snapshot_hash) for finding in data.findings for reference in finding.evidence}
    excerpt = {(value.reference.evidence_id, value.reference.snapshot_hash): value.text[:500]
               for finding in data.findings for value in finding.excerpts}
    records = []
    sources = {}
    for item in row.evidence:
        record = item['evidence']
        key = record['evidence_id'], item['snapshot_hash']
        if key not in references:
            continue
        source = record['evidence_id'].split(':')[1]
        evidence = EvidenceRecord(source=NATURE.get(source, 'Recruitment record'), recorded_at=record['timestamp'],
                                  excerpt=excerpt.get(key))
        records.append(evidence)
        sources[key] = (evidence, record['content'])
    explanation = [CATEGORIES.get(finding.category, 'Confirmed operational issue') for finding in data.findings]
    status = job_card(job).health
    questions = [question.question for question in data.missing_information[:4] if not contains_secret(question.question)]
    active = {issue.category for issue in job.issues if issue.outcome != 'resolved'}
    points = []
    for finding in data.findings:
        if finding.category not in active or finding.category not in GUIDANCE:
            continue
        support = [sources[key] for ref in finding.evidence if (key := (ref.evidence_id, ref.snapshot_hash)) in sources]
        observation = max((record for record, _ in support if record.excerpt and not contains_secret(record.excerpt)),
                          key=lambda record: record.recorded_at, default=None)
        basis = finding.explanation
        if finding.category == 'client_feedback_delay':
            hours = next((content['feedback_sla_hours'] for record, content in support
                          if record.source in ('Client policy', 'Agency policy') and type(content.get('feedback_sla_hours')) is int), None)
            basis = (f'The application was still at the feedback stage after the {hours}-hour response window.'
                     if hours else 'The application was still at the feedback stage after the agreed response window.')
        impact, next_step = GUIDANCE[finding.category]
        points.append(ReviewPoint(issue=CATEGORIES[finding.category], basis=basis, impact=impact,
                                  next_step=next_step, observation=observation))
    next_step = suggested_question = None
    if points:
        if job.pending_decisions:
            next_step = 'There is already an action waiting for approval below. Review that request before preparing another one.'
        elif job.execution_status == 'waiting_for_verification':
            next_step = 'A follow-up check is already scheduled. Check for the latest response before repeating the action.'
            suggested_question = f'Has there been a response for {job.title}?'
        elif job.execution_status in ('queued', 'running', 'waiting_for_dependency'):
            next_step = 'Recovery is already in progress. Check its status before starting another action.'
            suggested_question = f'What is the latest recovery status for {job.title}?'
        elif job.status == 'open' and points[0].issue == CATEGORIES['client_feedback_delay']:
            suggested_question = f'Help me draft a feedback reminder for {job.title}.'
        elif job.status == 'open':
            suggested_question = f'What should the recruiter do next for {job.title}?'
    return (ReviewCard(job_id=job.id, title=job.title, investigation_id=row.id, status=status,
                       explanation=explanation, questions=questions, records=records[:10]),
            ReviewContext(title=job.title, client=job.client, status=status, reviewed_at=job.reviewed_at,
                          points=points[:3], questions=questions[:2], next_step=next_step, suggested_question=suggested_question))


def execution_card(db, execution, job):
    repo = store.scoped(db, execution.tenant_id)
    version = registry.get(repo, RecoveryPlanVersion, execution.version_id)
    names = {action['id']: ACTIONS.get(action['action_type'], 'Recovery action') for action in version.document['actions']}
    def describe(row):
        if row.result.get('response_status') == 'simulated_only' and row.status == 'succeeded':
            return 'Delivered in sandbox'
        return {'succeeded': 'Completed', 'awaiting_approval': 'Waiting for approval', 'skipped': 'Skipped',
                'retry_scheduled': 'Retry scheduled', 'waiting_for_dependency': 'Waiting for another action',
                'executing': 'In progress', 'preflight_running': 'Checking prerequisites'}.get(row.status, STATES.get(row.status, 'Needs review'))
    actions = [f"{names.get(str(row.action_id), 'Recovery action')} · {describe(row)}"
               for row in store.run_rows(repo, execution)]
    due = db.scalar(select(ScheduledWork.due_at).where(ScheduledWork.tenant_id == execution.tenant_id,
        ScheduledWork.execution_id == execution.id, ScheduledWork.kind == 'verify',
        ScheduledWork.status.in_(('pending', 'published', 'running'))).order_by(ScheduledWork.due_at).limit(1))
    status = STATES.get(execution.status, 'Needs review')
    return ExecutionCard(job_id=job.id, execution_id=execution.id, title=job.title, status=status, actions=actions,
                         next_check=due, followup_pending=bool(execution.followup))


def get_execution(tenant, execution_id):
    with session() as db:
        repo = store.scoped(db, tenant)
        execution = registry.get(repo, RecoveryExecution, execution_id)
        return execution_card(db, execution, registry.get(repo, Job, execution.job_id))


def worklist(principal):
    tenant = principal.tenant_id
    jobs = {job.id: job for job in workspace(tenant)}
    approvals = []
    approval_plans = {}
    for job in jobs.values():
        if job.pending_decisions:
            detail = read_jobs(tenant, job_id=job.id)
            for row in detail.approvals:
                if row.status == 'pending' and row.expires_at > store.now():
                    approvals.append(ApprovalCard(job_id=job.id, title=job.title, client=job.client, approval_id=row.id))
                    approval_plans[row.id] = row.plan_id
    now = store.now()
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    with session() as db:
        active = db.scalars(select(RecoveryExecution).where(RecoveryExecution.tenant_id == tenant,
            RecoveryExecution.status.in_(ACTIVE)).order_by(RecoveryExecution.updated_at.desc()).limit(25)).all()
        resolved = db.scalars(select(RecoveryExecution).join(VerificationRun, (VerificationRun.execution_id == RecoveryExecution.id)
            & (VerificationRun.tenant_id == RecoveryExecution.tenant_id)).where(RecoveryExecution.tenant_id == tenant,
            VerificationRun.outcome == 'resolved', VerificationRun.created_at >= monday).distinct()
            .order_by(RecoveryExecution.updated_at.desc()).limit(25)).all()
        links = dict(db.execute(select(Subscription.execution_id, Conversation.id).join(Conversation,
            (Conversation.id == Subscription.conversation_id) & (Conversation.tenant_id == Subscription.tenant_id))
            .where(Conversation.tenant_id == tenant, Conversation.actor == principal.name).order_by(Conversation.updated_at)).all())
        plans = {row.plan_id:links[row.id] for row in db.scalars(select(RecoveryExecution).where(
            RecoveryExecution.tenant_id == tenant, RecoveryExecution.id.in_(links)))}
        approval_links = {identity: plans[plan] for identity, plan in approval_plans.items() if plan in plans}
        return Worklist(approvals=approvals[:25], conversation_links=links, approval_links=approval_links,
            appointments=[execution_card(db, row, jobs[row.job_id]) for row in active if row.job_id in jobs],
            recent_outcomes=[execution_card(db, row, jobs[row.job_id]) for row in resolved if row.job_id in jobs])


def lookup(tenant, args):
    rows = workspace(tenant)
    words = args.query.casefold().split()
    matches = [row for row in rows if all(word in f'{row.title} {row.client}'.casefold() for word in words)]
    category = {'feedback':'client_feedback_delay','commitments':'missed_recruiter_commitment'}.get(args.view)
    if category:
        matches = [row for row in matches if any(issue.category == category and issue.outcome != 'resolved' for issue in row.issues)]
    if args.view == 'attention':
        matches = [row for row in matches if row.status == 'open' and job_card(row).health == 'Needs attention']
        matches.sort(key=lambda row: (row.pending_decisions > 0, len(job_card(row).issues), row.last_activity), reverse=True)
    if args.view == 'unresolved':
        matches = [row for row in matches if row.execution_status == 'unresolved']
    cards = [job_card(row) for row in matches[:8]]
    unreviewed = sum(row.status == 'open' and row.investigation_id is None for row in rows) if args.view == 'attention' and not args.query else 0
    return ToolResult(text=f'{len(matches)} matching jobs in the workspace records checked.', attachments=cards,
                      unreviewed_open_jobs=unreviewed)


def inspect_job(principal, args):
    detail = read_jobs(principal.tenant_id, job_id=args.job_id)
    job = detail.job
    cards = [job_card(job)]
    review, context = review_card(principal.tenant_id, job)
    if review:
        cards.append(review)
    if job.plan_id:
        plan = registry.fetch_plan(principal, job.plan_id)
        cards.append(Recommendation(job_id=job.id, plan_id=plan.id, title=job.title,
                                    actions=[ACTIONS.get(action.action_type, 'Recovery action') for action in plan.actions]))
    cards.extend(ApprovalCard(job_id=job.id, title=job.title, client=job.client, approval_id=row.id)
                 for row in detail.approvals if row.status in ('pending', 'approved', 'revoked') and row.expires_at > store.now())
    if job.execution_id:
        cards.append(get_execution(principal.tenant_id, job.execution_id))
    return ToolResult(text='Current job records.', attachments=cards, review_context=context)


def inbox(principal, args):
    result = worklist(principal)
    cards = {'approvals': result.approvals, 'followups': result.appointments, 'resolved_week': result.recent_outcomes}[args.view]
    note = ('An execution can have verified progress on one issue and remain open on another.' if args.view == 'resolved_week'
            else 'Current workspace records.')
    return ToolResult(text=note, attachments=cards[:8])


def propose(principal, args, job_ids, ambiguous):
    if 'write' not in principal.scopes:
        return ToolResult(text='An operator credential is required for this workflow.')
    if ambiguous or args.job_id not in job_ids:
        return ToolResult(text='Ask which job the user wants to work on before proposing a workflow.')
    job = read_jobs(principal.tenant_id, job_id=args.job_id).job
    if job.status != 'open':
        return ToolResult(text='This job is not open. No workflow can be proposed.')
    if args.operation != 'investigate' and not job.issues:
        return ToolResult(text='A confirmed issue is required before preparing or starting recovery.')
    card = Proposal(**args.model_dump(), title=job.title)
    return ToolResult(text='Explicit confirmation is required before this workflow runs.', attachments=[card])


TOOL_INPUTS = {'list_recruitment_jobs': JobLookup, 'get_job_summary': Target,
               'get_operational_worklist': InboxQuery, 'propose_job_workflow': WorkflowRequest}
TOOL_DESCRIPTIONS = {
    'list_recruitment_jobs': 'Search by job or client. Use views for confirmed attention, client feedback, missed commitments, or unresolved work.',
    'get_job_summary': 'Obtain current issue, supporting records, pending approval and recovery or follow-up for a known job identifier.',
    'get_operational_worklist': 'Read current approvals, active follow-ups, or verified operational results since Monday UTC.',
    'propose_job_workflow': 'Prepare an explicit in-chat confirmation for one identified job to investigate, prepare recommendations, or start permitted recovery. It never executes the operation or approves a payload.',
}
