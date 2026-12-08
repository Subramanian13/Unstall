from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models.entities import TenantRecord


class TenantRepository:
    def __init__(self, db: Session, tenant_id: UUID):
        self.db = db
        self.tenant_id = tenant_id

    def _select[T: TenantRecord](self, model: type[T]):
        return select(model).where(model.tenant_id == self.tenant_id)

    def select_ids[T: TenantRecord](self, model: type[T], *filters):
        return select(model.id).where(model.tenant_id == self.tenant_id, *filters)

    def find[T: TenantRecord](self, model: type[T], *filters) -> T | None:
        return self.db.scalars(self._select(model).where(*filters)).one_or_none()

    def get[T: TenantRecord](self, model: type[T], record_id: UUID) -> T | None:
        return self.find(model, model.id == record_id)

    def page[T: TenantRecord](
        self, model: type[T], *filters, limit: int, offset: int, order: Sequence = (),
    ) -> tuple[list[T], int | None]:
        rows = self.db.scalars(
            self._select(model).where(*filters).order_by(*order, model.id).offset(offset).limit(limit + 1)
        ).all()
        next_offset = offset + limit
        return list(rows[:limit]), next_offset if len(rows) > limit and next_offset <= 10_000 else None

    def add[T: TenantRecord](self, model: type[T], **data) -> T:
        row = model(tenant_id=self.tenant_id, **data)
        self.db.add(row)
        self.db.flush()
        return row
