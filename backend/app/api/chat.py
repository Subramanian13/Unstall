import asyncio
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from backend.app.api.auth import Authenticated, tenant_for_path
from backend.app.api.recovery import storage_call
from backend.app.chat import storage, tools
from backend.app.chat.contracts import ChatView, ConversationView, ExecutionCard, NewConversation, Submit, TurnView, Usage, Worklist
from backend.app.db.session import session
from backend.app.execution import store
from backend.app.models.entities import RecoveryApproval
from backend.app.recovery import registry
from backend.app.schemas.recovery import ApprovalResult

router = APIRouter(prefix='/agencies/{agency_slug}/chat', tags=['Conversations'])


@router.get('/worklist', response_model=Worklist)
def worklist(agency_slug: str, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(tools.worklist, principal)


@router.get('/executions/{execution_id}', response_model=ExecutionCard)
def execution(agency_slug: str, execution_id: UUID, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(tools.get_execution, principal.tenant_id, execution_id)


def read_approval(principal, identity):
    with session() as db, db.begin():
        repo = store.scoped(db, principal.tenant_id)
        request = registry.get(repo, RecoveryApproval, identity)
        plan = registry.locked_plan(repo, request.plan_id)
        version = registry.version_for(repo, plan)
        registry.refresh(repo, plan, version, store.now())
        from backend.app.models.entities import RecoveryPlanVersion
        return registry.public_approval(request, registry.get(repo, RecoveryPlanVersion, request.version_id))


@router.get('/approvals/{approval_id}', response_model=ApprovalResult)
def approval(agency_slug: str, approval_id: UUID, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(read_approval, principal, approval_id)


@router.get('/conversations', response_model=list[ConversationView])
def list_conversations(agency_slug: str, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(storage.listing, principal)


@router.post('/conversations', response_model=ConversationView, status_code=201)
def new_conversation(agency_slug: str, request: NewConversation, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(storage.create, principal, request.id)


@router.get('/conversations/{conversation_id}', response_model=ChatView)
def conversation(agency_slug: str, conversation_id: UUID, principal: Authenticated, before: datetime | None = None):
    tenant_for_path(agency_slug, principal)
    return storage_call(storage.snapshot, principal, conversation_id, before)


@router.post('/conversations/{conversation_id}/turns', response_model=TurnView, status_code=202)
def submit_turn(agency_slug: str, conversation_id: UUID, request: Submit, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(storage.submit, principal, conversation_id, request)


@router.post('/conversations/{conversation_id}/turns/{turn_id}/confirm', response_model=TurnView, status_code=202)
def confirm_workflow(agency_slug: str, conversation_id: UUID, turn_id: UUID, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(storage.confirm, principal, conversation_id, turn_id)


@router.get('/conversations/{conversation_id}/turns/{turn_id}/stream', response_class=StreamingResponse,
            responses={200: {'content': {'text/event-stream': {'schema': {'type': 'string'}}}}})
async def stream_turn(agency_slug: str, conversation_id: UUID, turn_id: UUID, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    initial = await run_in_threadpool(storage_call, storage.read_turn, principal, conversation_id, turn_id)

    async def events():
        turn = initial
        previous = None
        for tick in range(300):
            payload = turn.model_dump_json()
            if payload != previous:
                yield f'data: {payload}\n\n'
                previous = payload
            elif tick % 25 == 0:
                yield ': keep-alive\n\n'
            if turn.status not in storage.ACTIVE:
                return
            await asyncio.sleep(0.4)
            turn = await run_in_threadpool(storage.read_turn, principal, conversation_id, turn_id)

    return StreamingResponse(events(), media_type='text/event-stream',
                             headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


@router.get('/conversations/{conversation_id}/turns/{turn_id}/diagnostics', response_model=Usage)
def diagnostics(agency_slug: str, conversation_id: UUID, turn_id: UUID, principal: Authenticated):
    tenant_for_path(agency_slug, principal)
    return storage_call(storage.diagnostics, principal, conversation_id, turn_id)
