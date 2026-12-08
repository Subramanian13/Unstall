"""Explicit, no-key integration fixture. Excluded from the production model path."""
from backend.app.api.demo import DemoInvestigator, DemoPlanner
from backend.app.chat.agent import review_fallback
from backend.app.chat.contracts import ReviewContext
from backend.app.core.identity import fixture_id
from backend.app.recovery.workflow import PlanningWorkflow
from scripts.demo import SCENARIOS


async def select_turn(payload):
    message = payload['current_user_request'].casefold()
    history = payload['history']
    results = payload['results']
    refs = next((row['ordered_job_refs'] for row in reversed(history) if row['ordered_job_refs']), [])
    if results:
        evidence = results[-1]['records']
        if review := results[-1].get('review'):
            return None, {}, review_fallback(ReviewContext.model_validate(review))
        if not evidence:
            return None, {}, 'I could not identify a single job from those records.'
        if message.startswith('why') and evidence[0]['kind'] == 'job':
            if results[-1]['tool'] == 'list_recruitment_jobs' and len(evidence)==1:
                return 'get_job_summary', {'job_id': evidence[0]['job_id']}, ''
            return None, {}, 'The latest job assessment is below.'
        return None, {}, 'Here are the relevant workspace records.'
    if 'approval' in message:
        return 'get_operational_worklist', {'view':'approvals'}, ''
    if 'follow-ups' in message:
        return 'get_operational_worklist', {'view':'followups'}, ''
    if 'resolved' in message:
        return 'get_operational_worklist', {'view':'resolved_week'}, ''
    if refs and ('investigate' in message or 'take care' in message or 'handle' in message):
        chosen = refs[min(1, len(refs)-1)] if 'second' in message else refs[0]
        return 'propose_job_workflow', {'job_id':chosen,'operation':'investigate' if 'investigate' in message else 'recover'}, ''
    if refs and 'draft' in message and 'reminder' in message:
        return 'propose_job_workflow', {'job_id':refs[0],'operation':'plan'}, ''
    if refs and any(term in message for term in ('respond', 'response', 'what about', 'do next', 'recovery status')):
        return 'get_job_summary', {'job_id':refs[min(1,len(refs)-1)] if 'second' in message else refs[0]}, ''
    if 'chief operating' in message:
        return 'list_recruitment_jobs', {'query':'Chief Operating Officer'}, ''
    if 'product designer' in message:
        return 'list_recruitment_jobs', {'query':'Product Designer'}, ''
    if 'cloud finops' in message:
        return 'list_recruitment_jobs', {'query':'Cloud FinOps Analyst'}, ''
    return 'list_recruitment_jobs', {'view':'attention' if 'stuck' in message or 'attention' in message else 'all'}, ''


def factories(principal, command):
    key = next((key for key, (agency, index, _) in SCENARIOS.items() if fixture_id(agency) == principal.tenant_id
                and fixture_id(f'{agency}/job/{index}') == command.job_id), None)
    if key is None:
        raise ValueError('Unsupported scripted job')
    return {'provenance':'scripted', 'investigation_factory':lambda _: DemoInvestigator(key),
            'plan_factory':lambda *args, **kwargs: PlanningWorkflow(*args, **kwargs, **{'model_factory': lambda _: DemoPlanner(key)})}
