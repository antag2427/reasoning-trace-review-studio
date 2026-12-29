"""Phase 3 deterministic arithmetic and unit checker runs/results."""
import sqlalchemy as sa

from alembic import op

revision = "8a7c1d9e2f40"
down_revision = "4f2c9a71d8b3"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("checker_runs",
        sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("trace_revision_id",sa.String(36),sa.ForeignKey("trace_revisions.id",ondelete="RESTRICT"),nullable=False),
        sa.Column("checker_version",sa.String(40),nullable=False),sa.Column("config_version",sa.String(80),nullable=False),
        sa.Column("status",sa.String(20),nullable=False),sa.Column("summary_json",sa.Text(),nullable=False),sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("id","trace_revision_id",name="uq_checker_run_revision_scope"),
        sa.CheckConstraint("status IN ('completed', 'failed')",name="ck_checker_run_status"))
    op.create_index("ix_checker_runs_trace_revision_id","checker_runs",["trace_revision_id"])
    op.create_table("checker_results",
        sa.Column("id",sa.String(36),primary_key=True),sa.Column("checker_run_id",sa.String(36),nullable=False),
        sa.Column("trace_revision_id",sa.String(36),nullable=False),sa.Column("step_id",sa.String(36),nullable=False),
        sa.Column("checker_type",sa.String(20),nullable=False),sa.Column("status",sa.String(20),nullable=False),
        sa.Column("candidate_text",sa.Text()),sa.Column("start_offset",sa.Integer()),sa.Column("end_offset",sa.Integer()),
        sa.Column("expression",sa.Text()),sa.Column("observed_value",sa.String(100)),sa.Column("calculated_value",sa.String(100)),
        sa.Column("finding_code",sa.String(80)),sa.Column("explanation",sa.Text()),sa.Column("details_json",sa.Text(),nullable=False),sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["checker_run_id","trace_revision_id"],["checker_runs.id","checker_runs.trace_revision_id"],ondelete="RESTRICT",name="fk_checker_result_run_revision"),
        sa.ForeignKeyConstraint(["trace_revision_id","step_id"],["trace_steps.trace_revision_id","trace_steps.id"],ondelete="RESTRICT",name="fk_checker_result_step_revision"),
        sa.CheckConstraint("checker_type IN ('arithmetic', 'unit')",name="ck_checker_result_type"),
        sa.CheckConstraint("status IN ('flagged', 'clear', 'no_candidate', 'inconclusive')",name="ck_checker_result_status"))
    for col in ("checker_run_id","trace_revision_id","step_id"):
        op.create_index(f"ix_checker_results_{col}","checker_results",[col])

def downgrade():
    for col in ("checker_run_id","trace_revision_id","step_id"): op.drop_index(f"ix_checker_results_{col}",table_name="checker_results")
    op.drop_table("checker_results"); op.drop_index("ix_checker_runs_trace_revision_id",table_name="checker_runs"); op.drop_table("checker_runs")
