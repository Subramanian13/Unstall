from datetime import timedelta
from uuid import uuid4

from sqlalchemy import and_, or_, select

from backend.app.db.session import session
from backend.app.execution.store import now
from backend.app.models.entities import ScheduledWork

LEASE_SECONDS = 210


def claim_due(limit=25):
    with session() as db, db.begin():
        timestamp = now()
        rows = db.scalars(select(ScheduledWork).where(
            ScheduledWork.due_at <= timestamp,
            or_(ScheduledWork.status == "pending",
                and_(ScheduledWork.status.in_(("published", "running")), ScheduledWork.lease_until <= timestamp)),
        ).order_by(ScheduledWork.due_at, ScheduledWork.id).limit(limit).with_for_update(skip_locked=True)).all()
        claims = []
        for row in rows:
            row.status, row.lease_token = "published", uuid4()
            row.lease_until = timestamp + timedelta(seconds=LEASE_SECONDS)
            row.dispatch_count += 1
            claims.append((str(row.tenant_id), str(row.id), str(row.lease_token)))
        return claims


def fetch_claim(db, tenant, work_id, token, status):
    return db.scalar(select(ScheduledWork).where(
        ScheduledWork.tenant_id == tenant, ScheduledWork.id == work_id,
        ScheduledWork.lease_token == token, ScheduledWork.status == status,
    ).with_for_update())


def take(tenant, work_id, token):
    with session() as db, db.begin():
        row = fetch_claim(db, tenant, work_id, token, "published")
        if not row or row.lease_until <= now():
            return None
        row.status = "running"
        return row.kind


def reschedule(row, due):
    row.status, row.due_at, row.lease_token, row.lease_until = "pending", due, None, None
