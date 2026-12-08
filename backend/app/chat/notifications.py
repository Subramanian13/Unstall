"""Persist idempotent, evidence-backed updates in the verification transaction."""
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.app.chat.contracts import Answer, Outcome
from backend.app.chat.models import Conversation, Notice, Subscription
from backend.app.chat.tools import execution_card
from backend.app.execution import store
from backend.app.models.entities import Job
from backend.app.recovery.registry import get


def publish(db, execution, check, conversation_id=None):
    tenant = execution.tenant_id
    scope = (Subscription.tenant_id == tenant, Subscription.execution_id == execution.id)
    subscriptions = select(Subscription.conversation_id).where(*scope)
    if conversation_id is not None:
        subscriptions = subscriptions.where(Subscription.conversation_id == conversation_id)
    conversations = db.scalars(subscriptions).all()
    if not conversations:
        return
    job = get(store.scoped(db, tenant), Job, execution.job_id)
    view = execution_card(db, execution, job)
    if check.outcome == 'resolved':
        simulated = any(item['evidence']['evidence_id'].startswith('recruitment:synthetic_observations:')
                        and item['evidence']['content'].get('kind') not in ('no_response','contradictory_response',None)
                        for item in check.evidence)
        text = ('A simulated response helped verify that a blocker cleared.' if simulated
                else 'New recruitment records verified that a blocker cleared.')
    elif check.outcome == 'unresolved':
        text = ('The check found no response. The issue remains open.' if any(
            item['evidence']['content'].get('kind') == 'no_response' for item in check.evidence)
                else 'The latest check found the issue still open.')
    else:
        text = 'The latest check could not confirm that the issue cleared.'
    if view.next_check and check.outcome != 'resolved':
        text += ' Another check is scheduled.'
    elif execution.followup.get('status') == 'requested' and check.outcome != 'resolved':
        text += ' A follow-up review has been requested.'
    result = Outcome(**view.model_dump(exclude={'kind'}), summary=text, verification_outcome=check.outcome,
                     observed_at=check.created_at)
    answer = Answer(text=f'Update on {job.title}. {text}', attachments=[result]).model_dump(mode='json')
    for identity in conversations:
        inserted = db.execute(insert(Notice).values(tenant_id=tenant, conversation_id=identity, execution_id=execution.id,
            source_key=f'verification:{check.id}', document=answer, created_at=check.created_at)
            .on_conflict_do_nothing(index_elements=['conversation_id','source_key']).returning(Notice.id)).scalar_one_or_none()
        if inserted:
            conversation = db.get(Conversation, identity)
            if conversation and conversation.tenant_id == tenant:
                conversation.updated_at = max(conversation.updated_at, check.created_at)
