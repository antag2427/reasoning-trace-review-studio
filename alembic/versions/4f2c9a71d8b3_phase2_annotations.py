"""Phase 2 annotations and immutable annotation history.

Revision ID: 4f2c9a71d8b3
Revises: 06bdae75949e
"""
import sqlalchemy as sa

from alembic import op

revision = "4f2c9a71d8b3"
down_revision = "06bdae75949e"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "annotations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("trace_revision_id", sa.String(36), sa.ForeignKey("trace_revisions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("annotator_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("outcome", sa.String(24)),
        sa.Column("first_wrong_step_id", sa.String(36)),
        sa.Column("error_category", sa.String(24)),
        sa.Column("review_note", sa.Text()),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("trace_revision_id", name="uq_annotation_trace_revision"),
        sa.UniqueConstraint("trace_revision_id", "id", name="uq_annotation_revision_id"),
        sa.ForeignKeyConstraint(["trace_revision_id", "first_wrong_step_id"], ["trace_steps.trace_revision_id", "trace_steps.id"], ondelete="RESTRICT", name="fk_annotation_step_same_revision"),
        sa.CheckConstraint("status IN ('draft', 'submitted', 'withdrawn')", name="ck_annotation_status"),
        sa.CheckConstraint("outcome IS NULL OR outcome IN ('wrong_step', 'no_error', 'unclear', 'unannotatable')", name="ck_annotation_outcome"),
        sa.CheckConstraint("error_category IS NULL OR error_category IN ('arithmetic', 'unit', 'logic', 'misread')", name="ck_annotation_category"),
        sa.CheckConstraint("(status = 'submitted' AND ((outcome = 'wrong_step' AND first_wrong_step_id IS NOT NULL AND error_category IS NOT NULL) OR (outcome = 'no_error' AND first_wrong_step_id IS NULL AND error_category IS NULL))) OR (status = 'draft' AND ((outcome = 'wrong_step') OR (outcome IN ('no_error', 'unclear', 'unannotatable') AND first_wrong_step_id IS NULL AND error_category IS NULL) OR (outcome IS NULL AND first_wrong_step_id IS NULL AND error_category IS NULL))) OR status = 'withdrawn'", name="ck_annotation_outcome_fields"),
        sa.CheckConstraint("version > 0", name="ck_annotation_version_positive"),
    )
    op.create_index("ix_annotations_trace_revision_id", "annotations", ["trace_revision_id"])
    op.create_index("ix_annotations_annotation_owner", "annotations", ["annotator_user_id", "trace_revision_id"])

    op.create_table(
        "annotation_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("annotation_id", sa.String(36), nullable=False),
        sa.Column("trace_revision_id", sa.String(36), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("outcome", sa.String(24)),
        sa.Column("first_wrong_step_id", sa.String(36)),
        sa.Column("error_category", sa.String(24)),
        sa.Column("review_note", sa.Text()),
        sa.Column("actor_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("idempotency_key", sa.String(100)),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("snapshot_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("annotation_id", "revision_number", name="uq_annotation_revision_number"),
        sa.UniqueConstraint("idempotency_key", name="uq_annotation_revision_idempotency"),
        sa.ForeignKeyConstraint(["annotation_id", "trace_revision_id"], ["annotations.id", "annotations.trace_revision_id"], ondelete="RESTRICT", name="fk_annotation_revision_parent_scope"),
        sa.ForeignKeyConstraint(["trace_revision_id", "first_wrong_step_id"], ["trace_steps.trace_revision_id", "trace_steps.id"], ondelete="RESTRICT", name="fk_annotation_revision_step_scope"),
        sa.CheckConstraint("status IN ('draft', 'submitted')", name="ck_annotation_revision_status"),
        sa.CheckConstraint("outcome IS NULL OR outcome IN ('wrong_step', 'no_error', 'unclear', 'unannotatable')", name="ck_annotation_revision_outcome"),
        sa.CheckConstraint("error_category IS NULL OR error_category IN ('arithmetic', 'unit', 'logic', 'misread')", name="ck_annotation_revision_category"),
        sa.CheckConstraint("revision_number > 0", name="ck_annotation_revision_number_positive"),
        sa.CheckConstraint("(status = 'submitted' AND ((outcome = 'wrong_step' AND first_wrong_step_id IS NOT NULL AND error_category IS NOT NULL) OR (outcome = 'no_error' AND first_wrong_step_id IS NULL AND error_category IS NULL))) OR (status = 'draft' AND ((outcome = 'wrong_step') OR (outcome IN ('no_error', 'unclear', 'unannotatable') AND first_wrong_step_id IS NULL AND error_category IS NULL) OR (outcome IS NULL AND first_wrong_step_id IS NULL AND error_category IS NULL)))", name="ck_annotation_revision_outcome_fields"),
    )
    op.create_index("ix_annotation_revisions_annotation_id", "annotation_revisions", ["annotation_id"])
    op.create_index("ix_annotation_revisions_trace_revision_id", "annotation_revisions", ["trace_revision_id", "created_at"])
    # Annotation history is append-only at the database boundary, not merely by convention.
    op.execute("CREATE TRIGGER trg_annotation_revisions_no_update BEFORE UPDATE ON annotation_revisions BEGIN SELECT RAISE(ABORT, 'annotation history is immutable'); END")
    op.execute("CREATE TRIGGER trg_annotation_revisions_no_delete BEFORE DELETE ON annotation_revisions BEGIN SELECT RAISE(ABORT, 'annotation history is immutable'); END")


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_annotation_revisions_no_delete")
    op.execute("DROP TRIGGER IF EXISTS trg_annotation_revisions_no_update")
    op.drop_index("ix_annotation_revisions_trace_revision_id", table_name="annotation_revisions")
    op.drop_index("ix_annotation_revisions_annotation_id", table_name="annotation_revisions")
    op.drop_table("annotation_revisions")
    op.drop_index("ix_annotations_annotation_owner", table_name="annotations")
    op.drop_index("ix_annotations_trace_revision_id", table_name="annotations")
    op.drop_table("annotations")
