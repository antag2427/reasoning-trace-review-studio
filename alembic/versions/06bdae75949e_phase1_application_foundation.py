"""Phase 1 application foundation and trace data model.

Revision ID: 06bdae75949e
Revises:
"""
import sqlalchemy as sa

from alembic import op

revision = "06bdae75949e"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "users",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("username", sa.String(80), nullable=False),
        sa.Column("password_hash", sa.String(256)),
        sa.Column("account_type", sa.String(24), nullable=False),
        sa.Column("session_version", sa.Integer(), nullable=False),
        sa.Column("export_label", sa.String(80), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("(account_type = 'local_account' AND password_hash IS NOT NULL) OR (account_type = 'external_identity' AND password_hash IS NULL)", name="ck_user_account_credentials"),
        sa.CheckConstraint("session_version > 0", name="ck_user_session_version_positive"),
        sa.CheckConstraint("role IN ('admin', 'annotator', 'adjudicator')", name="ck_user_role"),
    )
    op.create_index("ix_users_username", "users", ["username"], unique=True)

    # One job parent table supports import, export and generation job types.
    op.create_table(
        "import_export_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("job_type", sa.String(24), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("initiated_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("accepted_count", sa.Integer(), nullable=False),
        sa.Column("rejected_count", sa.Integer(), nullable=False),
        sa.Column("duplicate_count", sa.Integer(), nullable=False),
        sa.Column("unresolved_count", sa.Integer(), nullable=False),
        sa.Column("conflict_count", sa.Integer(), nullable=False),
        sa.Column("report_json", sa.Text(), nullable=False),
        sa.Column("model_tag", sa.String(160)),
        sa.Column("prompt_version", sa.String(80)),
        sa.Column("parameters_json", sa.Text(), nullable=False),
        sa.Column("requested_count", sa.Integer(), nullable=False),
        sa.Column("success_count", sa.Integer(), nullable=False),
        sa.Column("failed_count", sa.Integer(), nullable=False),
        sa.Column("skipped_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("job_type IN ('problems', 'traces', 'generation', 'export')", name="ck_job_type"),
        sa.CheckConstraint("status IN ('queued', 'running', 'completed', 'completed_with_errors', 'partial', 'failed', 'interrupted')", name="ck_job_status"),
    )

    op.create_table(
        "problems",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("source_namespace", sa.String(120)),
        sa.Column("external_id", sa.String(160)),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("reference_answer", sa.Text()),
        sa.Column("source_name", sa.String(160)),
        sa.Column("source_license", sa.String(160)),
        sa.Column("source_revision", sa.String(160)),
        sa.Column("metadata_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("source_namespace", "external_id", name="uq_problem_source_external"),
    )

    # SQLite permits a forward FK reference; the composite FK guarantees that
    # the current revision belongs to this same trace once both tables exist.
    op.create_table(
        "traces",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("problem_id", sa.String(36), sa.ForeignKey("problems.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("source_namespace", sa.String(120)),
        sa.Column("external_id", sa.String(160)),
        sa.Column("generation_key", sa.String(256)),
        sa.Column("model_name", sa.String(160), nullable=False),
        sa.Column("model_version", sa.String(160)),
        sa.Column("generation_source", sa.String(40), nullable=False),
        sa.Column("generation_metadata_json", sa.Text(), nullable=False),
        sa.Column("original_trace_text", sa.Text(), nullable=False),
        sa.Column("current_revision_id", sa.String(36)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("source_namespace", "external_id", name="uq_trace_source_external"),
        sa.UniqueConstraint("generation_key", name="uq_trace_generation_key"),
        sa.ForeignKeyConstraint(["id", "current_revision_id"], ["trace_revisions.trace_id", "trace_revisions.id"], name="fk_trace_current_revision_same_trace"),
    )
    op.create_index("ix_traces_problem_id", "traces", ["problem_id"])
    op.create_index("ix_traces_current_revision_id", "traces", ["current_revision_id"])

    op.create_table(
        "trace_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("trace_id", sa.String(36), sa.ForeignKey("traces.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("raw_text_snapshot", sa.Text(), nullable=False),
        sa.Column("splitter_version", sa.String(40)),
        sa.Column("edit_reason", sa.Text()),
        sa.Column("created_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("revision_number > 0", name="ck_trace_revision_positive"),
        sa.UniqueConstraint("trace_id", "revision_number", name="uq_trace_revision_number"),
        sa.UniqueConstraint("trace_id", "id", name="uq_trace_revision_trace_id"),
    )
    op.create_index("ix_trace_revisions_trace_id", "trace_revisions", ["trace_id"])

    op.create_table(
        "trace_steps",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("trace_revision_id", sa.String(36), sa.ForeignKey("trace_revisions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("step_number", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("step_number > 0", name="ck_step_positive"),
        sa.UniqueConstraint("trace_revision_id", "step_number", name="uq_step_number_revision"),
        sa.UniqueConstraint("trace_revision_id", "id", name="uq_step_revision_id"),
    )
    op.create_index("ix_trace_steps_trace_revision_id", "trace_steps", ["trace_revision_id"])

    op.create_table(
        "generation_job_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("import_export_jobs.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("problem_id", sa.String(36), sa.ForeignKey("problems.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("generation_key", sa.String(64), nullable=False, unique=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("trace_id", sa.String(36), sa.ForeignKey("traces.id", ondelete="RESTRICT")),
        sa.Column("last_error", sa.String(500)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'running', 'succeeded', 'failed', 'skipped')", name="ck_generation_item_status"),
        sa.CheckConstraint("status != 'succeeded' OR trace_id IS NOT NULL", name="ck_generation_item_success_trace"),
        sa.CheckConstraint("attempt_count >= 0 AND attempt_count <= 3", name="ck_generation_item_attempt_count"),
        sa.UniqueConstraint("job_id", "problem_id", name="uq_generation_job_problem"),
    )
    op.create_index("ix_generation_job_items_job_id", "generation_job_items", ["job_id"])
    op.create_index("ix_generation_job_items_problem_id", "generation_job_items", ["problem_id"])


def downgrade():
    op.drop_index("ix_generation_job_items_problem_id", table_name="generation_job_items")
    op.drop_index("ix_generation_job_items_job_id", table_name="generation_job_items")
    op.drop_table("generation_job_items")
    op.drop_index("ix_trace_steps_trace_revision_id", table_name="trace_steps")
    op.drop_table("trace_steps")
    op.drop_index("ix_trace_revisions_trace_id", table_name="trace_revisions")
    op.drop_table("trace_revisions")
    op.drop_index("ix_traces_current_revision_id", table_name="traces")
    op.drop_index("ix_traces_problem_id", table_name="traces")
    op.drop_table("traces")
    op.drop_table("problems")
    op.drop_table("import_export_jobs")
    op.drop_index("ix_users_username", table_name="users")
    op.drop_table("users")
