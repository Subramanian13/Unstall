"""Redis carries lease identifiers. PostgreSQL owns work and results."""
import os
from uuid import UUID

from celery import Celery
from kombu.exceptions import OperationalError
from redis.exceptions import RedisError

from backend.app.chat import runner as chat_runner, storage as chat_storage
from backend.app.execution import monitor, outbox, verification, worker

app = Celery("unstall", broker=os.getenv("UNSTALL_BROKER_URL", "redis://redis:6379/0"))
app.conf.update(
    task_serializer="json", accept_content=["json"], result_serializer="json", task_ignore_result=True,
    task_acks_late=True, task_reject_on_worker_lost=True, worker_prefetch_multiplier=1,
    task_soft_time_limit=175, task_time_limit=195,
    broker_transport_options={"visibility_timeout": 240, "socket_timeout": 3, "socket_connect_timeout": 3},
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "dispatch-postgres-work": {"task": "execution.dispatch", "schedule": 2.0, "options": {"expires": 3}},
        "monitor-configured-tenants": {"task": "execution.schedule_monitor", "schedule": 60.0,
                                       "options": {"expires": 60}},
    },
)


@app.task(name="execution.dispatch")
def dispatch_due():
    for claim in outbox.claim_due():
        try:
            execute_work.apply_async(args=claim, task_id=claim[-1], retry=False)
        except (OperationalError, RedisError):
            # Expired claims are rediscovered by the same dispatcher.
            break

    for claim in chat_storage.claims():
        try:
            execute_chat.apply_async(args=claim, task_id=claim[-1], retry=False)
        except (OperationalError, RedisError):
            break


@app.task(name="chat.turn")
def execute_chat(turn_id, lease_id):
    chat_runner.execute(turn_id, lease_id)


@app.task(name="execution.schedule_monitor")
def schedule_monitor():
    monitor.scheduled_tenants()


@app.task(name="execution.work")
def execute_work(tenant_id, work_id, lease_id):
    tenant, work, token = UUID(tenant_id), UUID(work_id), UUID(lease_id)
    kind = outbox.take(tenant, work, token)
    if kind == "action":
        worker.action_work(tenant, work, token)
    elif kind == "verify":
        verification.verification_work(tenant, work, token)
    elif kind == "monitor":
        monitor.monitor_work(tenant, work, token)
    elif kind in {"investigate", "followup"}:
        monitor.model_work(tenant, work, token, kind)
