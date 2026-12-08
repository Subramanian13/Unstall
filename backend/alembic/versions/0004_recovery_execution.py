"""Authoritative execution, durable scheduled work and synthetic outcomes."""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint("uq_recovery_approvals_tenant_id_id", "recovery_approvals", ["tenant_id", "id"])
    op.execute("""CREATE TABLE recovery_executions (
	plan_id UUID NOT NULL, 
	version_id UUID NOT NULL, 
	job_id UUID NOT NULL, 
	requested_by VARCHAR(160) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	reason VARCHAR(100) NOT NULL, 
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	cycle INTEGER NOT NULL, 
	followup JSONB NOT NULL, 
	tenant_id UUID NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_recovery_executions PRIMARY KEY (id), 
	CONSTRAINT uq_recovery_executions_tenant_id_id UNIQUE (tenant_id, id), 
	CONSTRAINT uq_recovery_executions_tenant_id_version_id UNIQUE (tenant_id, version_id), 
	CONSTRAINT uq_recovery_executions_tenant_id_id_job_id UNIQUE (tenant_id, id, job_id), 
	CONSTRAINT fk_recovery_executions_tenant_id_version_id_plan_id_rec_df52 FOREIGN KEY(tenant_id, version_id, plan_id) REFERENCES recovery_plan_versions (tenant_id, id, plan_id), 
	CONSTRAINT fk_recovery_executions_tenant_id_job_id_jobs FOREIGN KEY(tenant_id, job_id) REFERENCES jobs (tenant_id, id), 
	CONSTRAINT ck_recovery_executions_status CHECK (status IN ('queued','running','waiting_for_approval','waiting_for_dependency','waiting_for_verification','partially_completed','completed','resolved','unresolved','blocked','failed','cancelled','expired')), 
	CONSTRAINT fk_recovery_executions_tenant_id_agencies FOREIGN KEY(tenant_id) REFERENCES agencies (id) ON DELETE CASCADE
)""")
    op.execute("""CREATE INDEX ix_recovery_executions_tenant_id_job_id_status ON recovery_executions (tenant_id, job_id, status)""")
    op.execute("""CREATE TABLE execution_events (
	execution_id UUID NOT NULL, 
	event VARCHAR(64) NOT NULL, 
	details JSONB NOT NULL, 
	tenant_id UUID NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_execution_events PRIMARY KEY (id), 
	CONSTRAINT fk_execution_events_tenant_id_execution_id_recovery_executions FOREIGN KEY(tenant_id, execution_id) REFERENCES recovery_executions (tenant_id, id), 
	CONSTRAINT fk_execution_events_tenant_id_agencies FOREIGN KEY(tenant_id) REFERENCES agencies (id) ON DELETE CASCADE
)""")
    op.execute("""CREATE INDEX ix_execution_events_tenant_id_execution_id_created_at ON execution_events (tenant_id, execution_id, created_at)""")
    op.execute("""CREATE TABLE recovery_action_runs (
	execution_id UUID NOT NULL, 
	version_id UUID NOT NULL, 
	action_id UUID NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	reason VARCHAR(100) NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	intent JSONB NOT NULL, 
	dispatched_at TIMESTAMP WITH TIME ZONE, 
	completed_at TIMESTAMP WITH TIME ZONE, 
	result JSONB NOT NULL, 
	attempts INTEGER NOT NULL, 
	tenant_id UUID NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_recovery_action_runs PRIMARY KEY (id), 
	CONSTRAINT uq_recovery_action_runs_tenant_id_id UNIQUE (tenant_id, id), 
	CONSTRAINT fk_recovery_action_runs_tenant_id_execution_id_recovery_3a8c FOREIGN KEY(tenant_id, execution_id) REFERENCES recovery_executions (tenant_id, id), 
	CONSTRAINT uq_recovery_action_runs_tenant_id_execution_id_action_id UNIQUE (tenant_id, execution_id, action_id), 
	CONSTRAINT uq_recovery_action_runs_tenant_id_id_execution_id UNIQUE (tenant_id, id, execution_id), 
	CONSTRAINT fk_recovery_action_runs_tenant_id_version_id_action_id__486f FOREIGN KEY(tenant_id, version_id, action_id, payload_hash) REFERENCES recovery_actions (tenant_id, version_id, id, payload_hash), 
	CONSTRAINT ck_recovery_action_runs_status CHECK (status IN ('queued','awaiting_approval','waiting_for_dependency','preflight_running','executing','succeeded','retry_scheduled','blocked','failed','cancelled','skipped','outcome_unknown')), 
	CONSTRAINT fk_recovery_action_runs_tenant_id_agencies FOREIGN KEY(tenant_id) REFERENCES agencies (id) ON DELETE CASCADE
)""")
    op.execute("""CREATE TABLE synthetic_observations (
	execution_id UUID NOT NULL, 
	job_id UUID NOT NULL, 
	finding_id UUID NOT NULL, 
	kind VARCHAR(40) NOT NULL, 
	body TEXT NOT NULL, 
	tenant_id UUID NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_synthetic_observations PRIMARY KEY (id), 
	CONSTRAINT fk_synthetic_observations_tenant_id_execution_id_job_id_8f49 FOREIGN KEY(tenant_id, execution_id, job_id) REFERENCES recovery_executions (tenant_id, id, job_id), 
	CONSTRAINT fk_synthetic_observations_tenant_id_agencies FOREIGN KEY(tenant_id) REFERENCES agencies (id) ON DELETE CASCADE
)""")
    op.execute("""CREATE INDEX ix_synthetic_observations_tenant_id_execution_id_finding_id ON synthetic_observations (tenant_id, execution_id, finding_id)""")
    op.execute("""CREATE TABLE verification_runs (
	execution_id UUID NOT NULL, 
	finding_id UUID NOT NULL, 
	attempt INTEGER NOT NULL, 
	outcome VARCHAR(32) NOT NULL, 
	evidence JSONB NOT NULL, 
	tenant_id UUID NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_verification_runs PRIMARY KEY (id), 
	CONSTRAINT fk_verification_runs_tenant_id_execution_id_recovery_executions FOREIGN KEY(tenant_id, execution_id) REFERENCES recovery_executions (tenant_id, id), 
	CONSTRAINT uq_verification_runs_tenant_id_execution_id_finding_id_attempt UNIQUE (tenant_id, execution_id, finding_id, attempt), 
	CONSTRAINT fk_verification_runs_tenant_id_agencies FOREIGN KEY(tenant_id) REFERENCES agencies (id) ON DELETE CASCADE
)""")
    op.execute("""CREATE TABLE approval_consumptions (
	approval_id UUID NOT NULL, 
	action_run_id UUID NOT NULL, 
	binding JSONB NOT NULL, 
	tenant_id UUID NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_approval_consumptions PRIMARY KEY (id), 
	CONSTRAINT fk_approval_consumptions_tenant_id_approval_id_recovery_4d83 FOREIGN KEY(tenant_id, approval_id) REFERENCES recovery_approvals (tenant_id, id), 
	CONSTRAINT fk_approval_consumptions_tenant_id_action_run_id_recove_2c27 FOREIGN KEY(tenant_id, action_run_id) REFERENCES recovery_action_runs (tenant_id, id), 
	CONSTRAINT uq_approval_consumptions_tenant_id_approval_id UNIQUE (tenant_id, approval_id), 
	CONSTRAINT uq_approval_consumptions_tenant_id_action_run_id UNIQUE (tenant_id, action_run_id), 
	CONSTRAINT fk_approval_consumptions_tenant_id_agencies FOREIGN KEY(tenant_id) REFERENCES agencies (id) ON DELETE CASCADE
)""")
    op.execute("""CREATE TABLE scheduled_work (
	execution_id UUID, 
	action_run_id UUID, 
	kind VARCHAR(24) NOT NULL, 
	due_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	lease_until TIMESTAMP WITH TIME ZONE, 
	lease_token UUID, 
	status VARCHAR(16) NOT NULL, 
	dispatch_count INTEGER NOT NULL, 
	deduplication_key VARCHAR(160) NOT NULL, 
	data JSONB NOT NULL, 
	tenant_id UUID NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_scheduled_work PRIMARY KEY (id), 
	CONSTRAINT fk_scheduled_work_tenant_id_execution_id_recovery_executions FOREIGN KEY(tenant_id, execution_id) REFERENCES recovery_executions (tenant_id, id), 
	CONSTRAINT fk_scheduled_work_tenant_id_action_run_id_execution_id__fa7b FOREIGN KEY(tenant_id, action_run_id, execution_id) REFERENCES recovery_action_runs (tenant_id, id, execution_id), 
	CONSTRAINT uq_scheduled_work_tenant_id_deduplication_key UNIQUE (tenant_id, deduplication_key), 
	CONSTRAINT ck_scheduled_work_status CHECK (status IN ('pending','published','running','done')), 
	CONSTRAINT ck_scheduled_work_kind CHECK (kind IN ('action','verify','followup','monitor','investigate')), 
	CONSTRAINT fk_scheduled_work_tenant_id_agencies FOREIGN KEY(tenant_id) REFERENCES agencies (id) ON DELETE CASCADE
)""")
    op.execute("""CREATE INDEX ix_scheduled_work_status_due_at ON scheduled_work (status, due_at)""")
    op.execute("""CREATE INDEX ix_scheduled_work_status_lease_until ON scheduled_work (status, lease_until)""")
    op.execute("""CREATE TABLE synthetic_deliveries (
	execution_id UUID NOT NULL, 
	action_run_id UUID NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL,
	deduplication_key VARCHAR(64) NOT NULL, 
	payload JSONB NOT NULL, 
	tenant_id UUID NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_synthetic_deliveries PRIMARY KEY (id), 
	CONSTRAINT fk_synthetic_deliveries_tenant_id_execution_id_recovery_6110 FOREIGN KEY(tenant_id, execution_id) REFERENCES recovery_executions (tenant_id, id), 
	CONSTRAINT fk_synthetic_deliveries_tenant_id_action_run_id_recover_0982 FOREIGN KEY(tenant_id, action_run_id) REFERENCES recovery_action_runs (tenant_id, id), 
	CONSTRAINT uq_synthetic_deliveries_tenant_id_action_run_id UNIQUE (tenant_id, action_run_id),
	CONSTRAINT uq_synthetic_deliveries_tenant_id_deduplication_key UNIQUE (tenant_id, deduplication_key), 
	CONSTRAINT fk_synthetic_deliveries_tenant_id_agencies FOREIGN KEY(tenant_id) REFERENCES agencies (id) ON DELETE CASCADE
)""")


def downgrade():
    op.drop_table("synthetic_deliveries")
    op.drop_table("scheduled_work")
    op.drop_table("approval_consumptions")
    op.drop_table("verification_runs")
    op.drop_table("synthetic_observations")
    op.drop_table("recovery_action_runs")
    op.drop_table("execution_events")
    op.drop_table("recovery_executions")
    op.drop_constraint("uq_recovery_approvals_tenant_id_id", "recovery_approvals", type_="unique")
