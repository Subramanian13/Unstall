from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from backend.app.core.identity import fixture_id
from backend.app.db.session import session
from backend.app.models import entities as m
from backend.app.repositories.tenant import TenantRepository

pytestmark = pytest.mark.integration


def test_persisted_fixture_counts():
    with session() as db:
        counts = {
            model.__tablename__: db.scalar(select(func.count()).select_from(model))
            for model in (m.Agency, m.AgencyUser, m.ClientCompany, m.Job, m.Candidate, m.Application, m.Interview)
        }
        assert counts == {"agencies": 3, "agency_users": 12, "client_companies": 9, "jobs": 24,
                          "candidates": 120, "applications": 168, "interviews": 48}
        assert db.scalar(select(func.count()).select_from(m.Message).where(m.Message.state != "draft")) == 120


def test_tenant_repository_scope():
    with session() as db:
        repo = TenantRepository(db, fixture_id("meridian-search"))
        rows, next_offset = repo.page(m.Job, limit=10, offset=0)
        assert len(rows) == 8 and next_offset is None
        assert all(row.tenant_id == repo.tenant_id for row in rows)
        assert repo.get(m.Job, fixture_id("copperbyte-staffing/job/0")) is None


def test_database_rejects_cross_tenant_application():
    with pytest.raises(IntegrityError) as error, session() as db, db.begin():
        db.add(m.Application(
            tenant_id=fixture_id("meridian-search"), job_id=fixture_id("meridian-search/job/0"),
            candidate_id=fixture_id("copperbyte-staffing/candidate/0"), stage="screen",
            stage_entered_at=datetime.now(UTC),
        ))
        db.flush()
    assert error.value.orig.sqlstate == "23503"


def test_database_rejects_duplicate_application():
    with pytest.raises(IntegrityError) as error, session() as db, db.begin():
        existing = db.scalars(select(m.Application).limit(1)).one()
        db.add(m.Application(
            tenant_id=existing.tenant_id, job_id=existing.job_id, candidate_id=existing.candidate_id,
            stage=existing.stage, stage_entered_at=existing.stage_entered_at,
        ))
        db.flush()
    assert error.value.orig.sqlstate == "23505"


def test_database_rejects_invalid_interview_range():
    with pytest.raises(IntegrityError) as error, session() as db, db.begin():
        existing = db.scalars(select(m.Interview).limit(1)).one()
        now = datetime.now(UTC)
        db.add(m.Interview(
            tenant_id=existing.tenant_id, application_id=existing.application_id, recruiter_id=existing.recruiter_id,
            title="Invalid test range", status="scheduled", starts_at=now, ends_at=now - timedelta(hours=1),
        ))
        db.flush()
    assert error.value.orig.sqlstate == "23514"
