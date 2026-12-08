"""Initial recruitment sandbox."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'agencies',
        sa.Column('slug', sa.String(length=50), nullable=False),
        sa.Column('name', sa.String(length=160), nullable=False),
        sa.Column('specialty', sa.String(length=80), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_agencies')),
        sa.UniqueConstraint('slug', name=op.f('uq_agencies_slug'))
    )
    op.create_table(
        'agency_policies',
        sa.Column('feedback_sla_hours', sa.Integer(), nullable=False),
        sa.Column('escalation', sa.Text(), nullable=False),
        sa.Column('approval_requirements', sa.Text(), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('feedback_sla_hours > 0', name=op.f('ck_agency_policies_positive_sla')),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_agency_policies_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_agency_policies')),
        sa.UniqueConstraint('tenant_id', name=op.f('uq_agency_policies_tenant_id'))
    )
    op.create_table(
        'agency_users',
        sa.Column('name', sa.String(length=160), nullable=False),
        sa.Column('email', sa.String(length=254), nullable=False),
        sa.Column('role', sa.String(length=80), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_agency_users_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_agency_users')),
        sa.UniqueConstraint('tenant_id', 'email', name=op.f('uq_agency_users_tenant_id_email')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_agency_users_tenant_id_id'))
    )
    op.create_table(
        'audit_events',
        sa.Column('attempt_id', sa.Uuid(), nullable=False),
        sa.Column('actor', sa.String(length=160), nullable=False),
        sa.Column('operation', sa.String(length=50), nullable=False),
        sa.Column('idempotency_key', sa.String(length=100), nullable=False),
        sa.Column('payload_hash', sa.String(length=64), nullable=False),
        sa.Column('outcome', sa.String(length=20), nullable=False),
        sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("outcome IN ('attempted', 'succeeded', 'replayed', 'denied', 'failed')", name=op.f('ck_audit_events_outcome')),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_audit_events_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_events'))
    )
    op.create_index(op.f('ix_audit_events_tenant_id_attempt_id'), 'audit_events', ['tenant_id', 'attempt_id'], unique=False)
    op.create_index('uq_audit_success_key', 'audit_events', ['tenant_id', 'actor', 'operation', 'idempotency_key'], unique=True, postgresql_where=sa.text("outcome = 'succeeded'"))
    op.create_table(
        'candidates',
        sa.Column('name', sa.String(length=160), nullable=False),
        sa.Column('email', sa.String(length=254), nullable=False),
        sa.Column('focus', sa.String(length=160), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_candidates_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_candidates')),
        sa.UniqueConstraint('tenant_id', 'email', name=op.f('uq_candidates_tenant_id_email')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_candidates_tenant_id_id'))
    )
    op.create_table(
        'client_companies',
        sa.Column('name', sa.String(length=160), nullable=False),
        sa.Column('industry', sa.String(length=80), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_client_companies_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_client_companies')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_client_companies_tenant_id_id')),
        sa.UniqueConstraint('tenant_id', 'name', name=op.f('uq_client_companies_tenant_id_name'))
    )
    op.create_table(
        'recovery_playbooks',
        sa.Column('title', sa.String(length=160), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_recovery_playbooks_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_recovery_playbooks')),
        sa.UniqueConstraint('tenant_id', 'title', name=op.f('uq_recovery_playbooks_tenant_id_title'))
    )
    op.create_table(
        'client_contacts',
        sa.Column('company_id', sa.Uuid(), nullable=False),
        sa.Column('name', sa.String(length=160), nullable=False),
        sa.Column('email', sa.String(length=254), nullable=False),
        sa.Column('role', sa.String(length=80), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id', 'company_id'], ['client_companies.tenant_id', 'client_companies.id'], name=op.f('fk_client_contacts_tenant_id_company_id_client_companies')),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_client_contacts_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_client_contacts')),
        sa.UniqueConstraint('tenant_id', 'email', name=op.f('uq_client_contacts_tenant_id_email')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_client_contacts_tenant_id_id'))
    )
    op.create_index(op.f('ix_client_contacts_tenant_id_company_id'), 'client_contacts', ['tenant_id', 'company_id'], unique=False)
    op.create_table(
        'client_policies',
        sa.Column('company_id', sa.Uuid(), nullable=False),
        sa.Column('feedback_sla_hours', sa.Integer(), nullable=False),
        sa.Column('escalation', sa.Text(), nullable=False),
        sa.Column('approval_requirements', sa.Text(), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('feedback_sla_hours > 0', name=op.f('ck_client_policies_positive_sla')),
        sa.ForeignKeyConstraint(['tenant_id', 'company_id'], ['client_companies.tenant_id', 'client_companies.id'], name=op.f('fk_client_policies_tenant_id_company_id_client_companies')),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_client_policies_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_client_policies')),
        sa.UniqueConstraint('tenant_id', 'company_id', name=op.f('uq_client_policies_tenant_id_company_id')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_client_policies_tenant_id_id'))
    )
    op.create_table(
        'jobs',
        sa.Column('company_id', sa.Uuid(), nullable=False),
        sa.Column('recruiter_id', sa.Uuid(), nullable=False),
        sa.Column('title', sa.String(length=160), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('requirements', sa.Text(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("status IN ('open', 'paused', 'closed')", name=op.f('ck_jobs_status')),
        sa.ForeignKeyConstraint(['tenant_id', 'company_id'], ['client_companies.tenant_id', 'client_companies.id'], name=op.f('fk_jobs_tenant_id_company_id_client_companies')),
        sa.ForeignKeyConstraint(['tenant_id', 'recruiter_id'], ['agency_users.tenant_id', 'agency_users.id'], name=op.f('fk_jobs_tenant_id_recruiter_id_agency_users')),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_jobs_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_jobs')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_jobs_tenant_id_id'))
    )
    op.create_index(op.f('ix_jobs_tenant_id_company_id'), 'jobs', ['tenant_id', 'company_id'], unique=False)
    op.create_index(op.f('ix_jobs_tenant_id_recruiter_id'), 'jobs', ['tenant_id', 'recruiter_id'], unique=False)
    op.create_index(op.f('ix_jobs_tenant_id_status_id'), 'jobs', ['tenant_id', 'status', 'id'], unique=False)
    op.create_table(
        'activities',
        sa.Column('job_id', sa.Uuid(), nullable=False),
        sa.Column('actor', sa.String(length=160), nullable=False),
        sa.Column('kind', sa.String(length=40), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id', 'job_id'], ['jobs.tenant_id', 'jobs.id'], name=op.f('fk_activities_tenant_id_job_id_jobs')),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_activities_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_activities')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_activities_tenant_id_id'))
    )
    op.create_index(op.f('ix_activities_tenant_id_job_id'), 'activities', ['tenant_id', 'job_id'], unique=False)
    op.create_table(
        'applications',
        sa.Column('job_id', sa.Uuid(), nullable=False),
        sa.Column('candidate_id', sa.Uuid(), nullable=False),
        sa.Column('stage', sa.String(length=40), nullable=False),
        sa.Column('stage_entered_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id', 'candidate_id'], ['candidates.tenant_id', 'candidates.id'], name=op.f('fk_applications_tenant_id_candidate_id_candidates')),
        sa.ForeignKeyConstraint(['tenant_id', 'job_id'], ['jobs.tenant_id', 'jobs.id'], name=op.f('fk_applications_tenant_id_job_id_jobs')),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_applications_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_applications')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_applications_tenant_id_id')),
        sa.UniqueConstraint('tenant_id', 'job_id', 'candidate_id', name=op.f('uq_applications_tenant_id_job_id_candidate_id'))
    )
    op.create_index(op.f('ix_applications_tenant_id_candidate_id'), 'applications', ['tenant_id', 'candidate_id'], unique=False)
    op.create_table(
        'communication_threads',
        sa.Column('job_id', sa.Uuid(), nullable=False),
        sa.Column('subject', sa.String(length=160), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id', 'job_id'], ['jobs.tenant_id', 'jobs.id'], name=op.f('fk_communication_threads_tenant_id_job_id_jobs')),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_communication_threads_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_communication_threads')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_communication_threads_tenant_id_id'))
    )
    op.create_index(op.f('ix_communication_threads_tenant_id_job_id'), 'communication_threads', ['tenant_id', 'job_id'], unique=False)
    op.create_table(
        'tasks',
        sa.Column('job_id', sa.Uuid(), nullable=False),
        sa.Column('assignee_id', sa.Uuid(), nullable=False),
        sa.Column('title', sa.String(length=160), nullable=False),
        sa.Column('due_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("status IN ('open', 'done', 'cancelled')", name=op.f('ck_tasks_status')),
        sa.ForeignKeyConstraint(['tenant_id', 'assignee_id'], ['agency_users.tenant_id', 'agency_users.id'], name=op.f('fk_tasks_tenant_id_assignee_id_agency_users')),
        sa.ForeignKeyConstraint(['tenant_id', 'job_id'], ['jobs.tenant_id', 'jobs.id'], name=op.f('fk_tasks_tenant_id_job_id_jobs')),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_tasks_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_tasks')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_tasks_tenant_id_id'))
    )
    op.create_index(op.f('ix_tasks_tenant_id_assignee_id'), 'tasks', ['tenant_id', 'assignee_id'], unique=False)
    op.create_index(op.f('ix_tasks_tenant_id_job_id'), 'tasks', ['tenant_id', 'job_id'], unique=False)
    op.create_table(
        'application_stage_history',
        sa.Column('application_id', sa.Uuid(), nullable=False),
        sa.Column('stage', sa.String(length=40), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id', 'application_id'], ['applications.tenant_id', 'applications.id'], name=op.f('fk_application_stage_history_tenant_id_application_id_applications')),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_application_stage_history_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_application_stage_history')),
        sa.UniqueConstraint('tenant_id', 'application_id', 'created_at', name=op.f('uq_application_stage_history_tenant_id_application_id_created_at')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_application_stage_history_tenant_id_id'))
    )
    op.create_table(
        'communication_messages',
        sa.Column('thread_id', sa.Uuid(), nullable=False),
        sa.Column('sender', sa.String(length=254), nullable=False),
        sa.Column('recipient', sa.String(length=254), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('state', sa.String(length=30), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("state IN ('received', 'historical_outbound', 'draft')", name=op.f('ck_communication_messages_state')),
        sa.ForeignKeyConstraint(['tenant_id', 'thread_id'], ['communication_threads.tenant_id', 'communication_threads.id'], name=op.f('fk_communication_messages_tenant_id_thread_id_communication_threads')),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_communication_messages_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_communication_messages')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_communication_messages_tenant_id_id'))
    )
    op.create_index(op.f('ix_communication_messages_tenant_id_thread_id_created_at_id'), 'communication_messages', ['tenant_id', 'thread_id', 'created_at', 'id'], unique=False)
    op.create_table(
        'interviews',
        sa.Column('application_id', sa.Uuid(), nullable=False),
        sa.Column('recruiter_id', sa.Uuid(), nullable=False),
        sa.Column('title', sa.String(length=160), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('starts_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('ends_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("(status = 'pending' AND starts_at IS NULL AND ends_at IS NULL) OR (status <> 'pending' AND starts_at IS NOT NULL AND ends_at IS NOT NULL AND ends_at > starts_at)", name=op.f('ck_interviews_time_range')),
        sa.CheckConstraint("status IN ('pending', 'scheduled', 'completed', 'cancelled')", name=op.f('ck_interviews_status')),
        sa.ForeignKeyConstraint(['tenant_id', 'application_id'], ['applications.tenant_id', 'applications.id'], name=op.f('fk_interviews_tenant_id_application_id_applications')),
        sa.ForeignKeyConstraint(['tenant_id', 'recruiter_id'], ['agency_users.tenant_id', 'agency_users.id'], name=op.f('fk_interviews_tenant_id_recruiter_id_agency_users')),
        sa.ForeignKeyConstraint(['tenant_id'], ['agencies.id'], name=op.f('fk_interviews_tenant_id_agencies'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_interviews')),
        sa.UniqueConstraint('tenant_id', 'id', name=op.f('uq_interviews_tenant_id_id'))
    )
    op.create_index(op.f('ix_interviews_tenant_id_application_id'), 'interviews', ['tenant_id', 'application_id'], unique=False)
    op.create_index(op.f('ix_interviews_tenant_id_recruiter_id_starts_at'), 'interviews', ['tenant_id', 'recruiter_id', 'starts_at'], unique=False)


def downgrade():
    op.drop_index(op.f('ix_interviews_tenant_id_recruiter_id_starts_at'), table_name='interviews')
    op.drop_index(op.f('ix_interviews_tenant_id_application_id'), table_name='interviews')
    op.drop_table('interviews')
    op.drop_index(op.f('ix_communication_messages_tenant_id_thread_id_created_at_id'), table_name='communication_messages')
    op.drop_table('communication_messages')
    op.drop_table('application_stage_history')
    op.drop_index(op.f('ix_tasks_tenant_id_job_id'), table_name='tasks')
    op.drop_index(op.f('ix_tasks_tenant_id_assignee_id'), table_name='tasks')
    op.drop_table('tasks')
    op.drop_index(op.f('ix_communication_threads_tenant_id_job_id'), table_name='communication_threads')
    op.drop_table('communication_threads')
    op.drop_index(op.f('ix_applications_tenant_id_candidate_id'), table_name='applications')
    op.drop_table('applications')
    op.drop_index(op.f('ix_activities_tenant_id_job_id'), table_name='activities')
    op.drop_table('activities')
    op.drop_index(op.f('ix_jobs_tenant_id_status_id'), table_name='jobs')
    op.drop_index(op.f('ix_jobs_tenant_id_recruiter_id'), table_name='jobs')
    op.drop_index(op.f('ix_jobs_tenant_id_company_id'), table_name='jobs')
    op.drop_table('jobs')
    op.drop_table('client_policies')
    op.drop_index(op.f('ix_client_contacts_tenant_id_company_id'), table_name='client_contacts')
    op.drop_table('client_contacts')
    op.drop_table('recovery_playbooks')
    op.drop_table('client_companies')
    op.drop_table('candidates')
    op.drop_index('uq_audit_success_key', table_name='audit_events', postgresql_where=sa.text("outcome = 'succeeded'"))
    op.drop_index(op.f('ix_audit_events_tenant_id_attempt_id'), table_name='audit_events')
    op.drop_table('audit_events')
    op.drop_table('agency_users')
    op.drop_table('agency_policies')
    op.drop_table('agencies')
