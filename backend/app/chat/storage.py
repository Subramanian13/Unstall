"""Actor-owned transcript and durable turn claims."""
import os
import re
from datetime import timedelta
from uuid import uuid4, uuid5

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert

from backend.app.chat.contracts import Answer, ChatView, ConversationView, NoticeView, Proposal, TurnView
from backend.app.chat.models import Conversation, Notice, Subscription, Turn
from backend.app.core.identity import credentials
from backend.app.db.session import session
from backend.app.execution.store import now
from backend.app.recovery.registry import RegistryError

ACTIVE = ('queued', 'dispatching', 'running')
SECRET = re.compile(r'\bsk-(?:proj-)?[A-Za-z0-9_-]{12,}|\bBearer\s+[A-Za-z0-9._~-]{20,}|://[^\s/:]+:[^\s/@]+@|-----BEGIN [A-Z ]*PRIVATE KEY-----', re.I)


def contains_secret(text):
    keys = [os.getenv(key) for key in ('OPENAI_API_KEY', 'POSTGRES_PASSWORD', 'LANGSMITH_API_KEY')]
    keys.extend(value.decode('ascii') for value, _ in credentials())
    return bool(SECRET.search(text)) or any(key and len(key) >= 8 and key in text for key in keys)


def public_turn(row):
    streaming = row.status == 'running'
    return TurnView(id=row.id, message=row.message, status=row.status, progress=row.progress,
                    confirms_turn_id=(row.command or {}).get('source_turn_id'), answer=None if streaming else row.answer,
                    preview=(row.answer or {}).get('text') if streaming else None, created_at=row.created_at, completed_at=row.completed_at)


def read_turn(principal, conversation_id, turn_id):
    with session() as db:
        conversation = owned(db, principal, conversation_id)
        turn = db.scalar(select(Turn).where(Turn.tenant_id == conversation.tenant_id,
            Turn.conversation_id == conversation.id, Turn.id == turn_id))
        if turn is None:
            raise RegistryError(404, 'turn_not_found')
        return public_turn(turn)


def owned(db, principal, identity, *, lock=False):
    if 'read' not in principal.scopes:
        raise RegistryError(403, 'read_scope_required')
    query = select(Conversation).where(Conversation.tenant_id == principal.tenant_id,
        Conversation.actor == principal.name, Conversation.id == identity)
    if lock:
        query = query.with_for_update()
    row = db.scalar(query)
    if row is None:
        raise RegistryError(404, 'conversation_not_found')
    return row


def create(principal, identity):
    with session() as db, db.begin():
        db.execute(insert(Conversation).values(id=identity, tenant_id=principal.tenant_id, actor=principal.name,
            title='New conversation').on_conflict_do_nothing(index_elements=[Conversation.id]))
        return ConversationView.model_validate(owned(db, principal, identity), from_attributes=True)


def listing(principal):
    with session() as db:
        return [ConversationView.model_validate(row, from_attributes=True) for row in db.scalars(
            select(Conversation).where(Conversation.tenant_id == principal.tenant_id, Conversation.actor == principal.name)
            .order_by(Conversation.updated_at.desc(), Conversation.id).limit(30))]


def snapshot(principal, identity, before=None):
    with session() as db:
        row = owned(db, principal, identity)
        query = select(Turn).where(Turn.tenant_id == row.tenant_id, Turn.conversation_id == row.id)
        if before:
            query = query.where(Turn.created_at < before)
        turns = db.scalars(query.order_by(Turn.created_at.desc(), Turn.id.desc()).limit(41)).all()
        notices = db.scalars(select(Notice).where(Notice.tenant_id == row.tenant_id, Notice.conversation_id == row.id)
                             .order_by(Notice.created_at.desc(), Notice.id.desc()).limit(60)).all() if before is None else []
        return ChatView(conversation=ConversationView.model_validate(row, from_attributes=True),
                        turns=[public_turn(turn) for turn in reversed(turns[:40])],
                        older_than=turns[39].created_at if len(turns) > 40 else None,
                        notices=[NoticeView(id=n.id, created_at=n.created_at, answer=n.document) for n in reversed(notices)])


def add_turn(db, conversation, request_id, message, command=None):
    scope = (Turn.tenant_id == conversation.tenant_id, Turn.conversation_id == conversation.id)
    duplicate = db.scalar(select(Turn).where(*scope, Turn.request_id == request_id))
    if duplicate:
        if duplicate.message != message or duplicate.command != command:
            raise RegistryError(409, 'request_id_conflict')
        return public_turn(duplicate)
    if db.scalar(select(Turn.id).where(*scope, Turn.status.in_(ACTIVE)).limit(1)):
        raise RegistryError(409, 'conversation_busy')
    row = Turn(tenant_id=conversation.tenant_id, conversation_id=conversation.id, request_id=request_id,
               message=message, status='queued', progress='Waiting to start', command=command)
    db.add(row)
    if conversation.title == 'New conversation':
        conversation.title = ' '.join(message.split())[:80]
    conversation.updated_at = now()
    db.flush()
    return public_turn(row)


def submit(principal, identity, request):
    if contains_secret(request.message):
        raise RegistryError(422, 'message_contains_credentials')
    with session() as db, db.begin():
        return add_turn(db, owned(db, principal, identity, lock=True), request.request_id, request.message)


def confirm(principal, identity, turn_id):
    if not {'read', 'write'} <= principal.scopes:
        raise RegistryError(403, 'operator_required')
    with session() as db, db.begin():
        conversation = owned(db, principal, identity, lock=True)
        source = db.scalar(select(Turn).where(Turn.tenant_id == conversation.tenant_id,
            Turn.conversation_id == conversation.id, Turn.id == turn_id, Turn.status == 'completed'))
        proposals = [item for item in Answer.model_validate(source.answer).attachments if isinstance(item, Proposal)] if source else []
        if len(proposals) != 1:
            raise RegistryError(404, 'workflow_confirmation_unavailable')
        proposal = proposals[0]
        identity = uuid5(source.id, 'confirmed-workflow')
        if source.completed_at < now() - timedelta(minutes=20) and db.scalar(select(Turn.id).where(
            Turn.conversation_id == conversation.id, Turn.tenant_id == conversation.tenant_id, Turn.request_id == identity)) is None:
            raise RegistryError(409, 'workflow_confirmation_expired')
        names = {'investigate': 'Review', 'plan': 'Prepare a recovery plan for', 'recover': 'Start permitted recovery for'}
        return add_turn(db, conversation, identity, f'{names[proposal.operation]} {proposal.title}',
                        {**proposal.model_dump(mode='json'), 'source_turn_id': str(source.id)})


def diagnostics(principal, identity, turn_id):
    if not {'write', 'catalog'} & principal.scopes:
        raise RegistryError(403, 'diagnostics_scope_required')
    with session() as db:
        row = owned(db, principal, identity)
        turn = db.scalar(select(Turn).where(Turn.tenant_id == row.tenant_id, Turn.conversation_id == row.id, Turn.id == turn_id))
        if turn is None or turn.diagnostics is None:
            raise RegistryError(404, 'diagnostics_not_available')
        return turn.diagnostics


def claims():
    with session() as db, db.begin():
        timestamp = now()
        stale = db.scalars(select(Turn).where(Turn.status == 'running', Turn.touched_at < timestamp - timedelta(minutes=4))
                           .with_for_update(skip_locked=True).limit(10)).all()
        for turn in stale:
            turn.status, turn.progress, turn.completed_at = 'failed', None, timestamp
            turn.answer = Answer(text='This request was interrupted. Check the current job status before trying again.').model_dump(mode='json')
        queued = db.scalars(select(Turn).where(or_(Turn.status == 'queued', (Turn.status == 'dispatching')
            & (Turn.touched_at < timestamp - timedelta(seconds=45)))).order_by(Turn.created_at)
            .with_for_update(skip_locked=True).limit(4)).all()
        result = []
        for turn in queued:
            turn.status, turn.lease, turn.touched_at = 'dispatching', uuid4(), timestamp
            result.append((str(turn.id), str(turn.lease)))
        return result


def begin(identity, lease):
    with session() as db, db.begin():
        row = db.scalar(select(Turn).where(Turn.id == identity, Turn.lease == lease, Turn.status == 'dispatching').with_for_update())
        if row is None:
            return None
        parent = db.get(Conversation, row.conversation_id)
        principal = next((actor for _, actor in credentials() if actor.name == parent.actor and actor.tenant_id == row.tenant_id
                          and actor.name != 'execution-worker' and 'read' in actor.scopes), None)
        row.status, row.progress, row.touched_at = 'running', 'Understanding your request', now()
        history = db.scalars(select(Turn).where(Turn.conversation_id == row.conversation_id,
            Turn.tenant_id == row.tenant_id, Turn.status == 'completed').order_by(Turn.created_at.desc(), Turn.id.desc()).limit(6)).all()
        return principal, row.conversation_id, row.message, row.command, [public_turn(turn) for turn in reversed(history)]


def progress(identity, lease, message=None, *, preview=None):
    with session() as db, db.begin():
        row = db.scalar(select(Turn).where(Turn.id == identity, Turn.lease == lease, Turn.status == 'running'))
        if row:
            if message is not None:
                row.progress = message
                row.answer = None
            elif preview is not None and not contains_secret(preview):
                row.answer = {'text': preview}
            row.touched_at = now()


def finish(identity, lease, answer, metrics, *, failed=False):
    with session() as db, db.begin():
        row = db.scalar(select(Turn).where(Turn.id == identity, Turn.lease == lease, Turn.status == 'running').with_for_update())
        if row is None:
            return
        answer = answer.model_copy(update={
            'text': 'This reply contained material that could not be displayed.' if contains_secret(answer.text) else answer.text,
            'attachments': [card for card in answer.attachments if not contains_secret(card.model_dump_json())],
        })
        row.answer, row.diagnostics = answer.model_dump(mode='json'), metrics.model_dump(mode='json')
        row.status, row.progress, row.completed_at = ('failed' if failed else 'completed'), None, now()
        parent = db.get(Conversation, row.conversation_id)
        parent.updated_at = row.completed_at
        for card in answer.attachments:
            if card.kind == 'execution':
                db.execute(insert(Subscription).values(tenant_id=row.tenant_id, conversation_id=parent.id,
                    execution_id=card.execution_id).on_conflict_do_nothing(index_elements=['conversation_id','execution_id']))

                # Catch a verification that completed before the turn registered its subscription.
                from backend.app.chat.notifications import publish
                from backend.app.models.entities import RecoveryExecution, VerificationRun
                execution = db.scalar(select(RecoveryExecution).where(RecoveryExecution.id == card.execution_id,
                                                                     RecoveryExecution.tenant_id == row.tenant_id))
                if execution:
                    for check in db.scalars(select(VerificationRun).where(VerificationRun.tenant_id == row.tenant_id,
                                                                         VerificationRun.execution_id == execution.id)
                                            .order_by(VerificationRun.created_at).limit(12)):
                        publish(db, execution, check, parent.id)
