"""Phase 4 reviewer assignments, independent annotations and adjudication."""
import sqlalchemy as sa

from alembic import op

revision = "b91d6f3a2c10"
down_revision = "8a7c1d9e2f40"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("review_assignments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("trace_revision_id", sa.String(36), sa.ForeignKey("trace_revisions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("annotator_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("review_slot", sa.Integer(), nullable=False),
        sa.Column("assigned_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("assignment_source", sa.String(24), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("trace_revision_id", "annotator_user_id", name="uq_review_assignment_reviewer"),
        sa.UniqueConstraint("trace_revision_id", "review_slot", name="uq_review_assignment_slot"),
        sa.CheckConstraint("review_slot IN (1,2)", name="ck_review_assignment_slot"),
        sa.CheckConstraint("status IN ('assigned','in_progress','submitted','cancelled')", name="ck_review_assignment_status"),
        sa.CheckConstraint("assignment_source IN ('admin','legacy_backfill')", name="ck_review_assignment_source"),
    )
    op.create_index("ix_review_assignments_reviewer_status", "review_assignments", ["annotator_user_id", "status"])
    # Preserve every existing Phase 2 annotation as the first reviewer slot.
    op.execute("""INSERT INTO review_assignments (id, trace_revision_id, annotator_user_id, review_slot, assigned_by_user_id, assignment_source, status, assigned_at, started_at, completed_at)
        SELECT lower(hex(randomblob(4))) || '-' || lower(hex(randomblob(2))) || '-4' || substr(lower(hex(randomblob(2))),2) || '-' || substr('89ab', abs(random()) % 4 + 1, 1) || substr(lower(hex(randomblob(2))),2) || '-' || lower(hex(randomblob(6))),
        trace_revision_id, annotator_user_id, 1, NULL, 'legacy_backfill',
        CASE WHEN status='submitted' THEN 'submitted' ELSE 'in_progress' END, CURRENT_TIMESTAMP, created_at, submitted_at FROM annotations""")

    # SQLite must defer the annotation-history FK while Alembic rebuilds the parent table.
    op.execute("PRAGMA defer_foreign_keys=ON")
    with op.batch_alter_table("annotations") as batch:
        batch.drop_constraint("uq_annotation_trace_revision", type_="unique")
        batch.create_unique_constraint("uq_annotation_revision_annotator", ["trace_revision_id", "annotator_user_id"])
        batch.create_unique_constraint("uq_annotation_id_revision_scope", ["id", "trace_revision_id"])
        batch.create_foreign_key("fk_annotation_assignment_scope", "review_assignments", ["trace_revision_id", "annotator_user_id"], ["trace_revision_id", "annotator_user_id"], ondelete="RESTRICT")
    # Verify the rebuilt parent/child keys before ending the deferred-FK window.
    violations = op.get_bind().exec_driver_sql("PRAGMA foreign_key_check").all()
    if violations:
        raise RuntimeError(f"Phase 4 annotation migration produced foreign-key violations: {violations}")
    op.execute("PRAGMA defer_foreign_keys=OFF")
    # Composite references from resolutions must be able to prove the source
    # snapshot belongs to the same immutable trace revision.
    op.create_index("uq_annotation_revision_trace_id", "annotation_revisions", ["trace_revision_id", "id"], unique=True)
    # Annotation history remains draft/submitted at the relational status level;
    # cancellation is recorded as a draft snapshot with an explicit withdrawn marker.

    op.create_table("resolutions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("trace_revision_id", sa.String(36), sa.ForeignKey("trace_revisions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("adjudicator_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("source_annotation_a_revision_id", sa.String(36), nullable=False),
        sa.Column("source_annotation_b_revision_id", sa.String(36), nullable=False),
        sa.Column("current_revision_number", sa.Integer(), nullable=False),
        sa.Column("final_outcome", sa.String(24), nullable=False),
        sa.Column("final_first_wrong_step_id", sa.String(36)),
        sa.Column("final_error_type", sa.String(24)),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("trace_revision_id", name="uq_resolution_trace_revision"),
        sa.UniqueConstraint("id", "trace_revision_id", name="uq_resolution_id_revision"),
        sa.ForeignKeyConstraint(["trace_revision_id", "source_annotation_a_revision_id"], ["annotation_revisions.trace_revision_id", "annotation_revisions.id"], ondelete="RESTRICT", name="fk_resolution_source_a_scope"),
        sa.ForeignKeyConstraint(["trace_revision_id", "source_annotation_b_revision_id"], ["annotation_revisions.trace_revision_id", "annotation_revisions.id"], ondelete="RESTRICT", name="fk_resolution_source_b_scope"),
        sa.ForeignKeyConstraint(["trace_revision_id", "final_first_wrong_step_id"], ["trace_steps.trace_revision_id", "trace_steps.id"], ondelete="RESTRICT", name="fk_resolution_step_scope"),
        sa.CheckConstraint("final_outcome IN ('wrong_step','no_error')", name="ck_resolution_outcome"),
        sa.CheckConstraint("(final_outcome='wrong_step' AND final_first_wrong_step_id IS NOT NULL AND final_error_type IN ('arithmetic','unit','logic','misread')) OR (final_outcome='no_error' AND final_first_wrong_step_id IS NULL AND final_error_type IS NULL)", name="ck_resolution_outcome_fields"),
    )
    op.create_index("ix_resolutions_trace_revision_id", "resolutions", ["trace_revision_id"])
    op.create_table("resolution_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("resolution_id", sa.String(36), nullable=False),
        sa.Column("trace_revision_id", sa.String(36), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("source_annotation_a_revision_id", sa.String(36), nullable=False),
        sa.Column("source_annotation_b_revision_id", sa.String(36), nullable=False),
        sa.Column("final_outcome", sa.String(24), nullable=False),
        sa.Column("final_first_wrong_step_id", sa.String(36)),
        sa.Column("final_error_type", sa.String(24)),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("snapshot_json", sa.Text(), nullable=False),
        sa.Column("changed_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("change_reason", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("resolution_id", "revision_number", name="uq_resolution_revision_number"),
        sa.ForeignKeyConstraint(["resolution_id", "trace_revision_id"], ["resolutions.id", "resolutions.trace_revision_id"], ondelete="RESTRICT", name="fk_resolution_revision_parent_scope"),
        sa.ForeignKeyConstraint(["trace_revision_id", "source_annotation_a_revision_id"], ["annotation_revisions.trace_revision_id", "annotation_revisions.id"], ondelete="RESTRICT", name="fk_resolution_source_a_scope"),
        sa.ForeignKeyConstraint(["trace_revision_id", "source_annotation_b_revision_id"], ["annotation_revisions.trace_revision_id", "annotation_revisions.id"], ondelete="RESTRICT", name="fk_resolution_source_b_scope"),
        sa.ForeignKeyConstraint(["trace_revision_id", "final_first_wrong_step_id"], ["trace_steps.trace_revision_id", "trace_steps.id"], ondelete="RESTRICT", name="fk_resolution_revision_step_scope"),
        sa.CheckConstraint("revision_number > 0", name="ck_resolution_revision_number"),
        sa.CheckConstraint("(revision_number=1 AND (change_reason IS NULL OR length(trim(change_reason))=0)) OR (revision_number>1 AND length(trim(change_reason))>0)", name="ck_resolution_change_reason"),
        sa.CheckConstraint("(final_outcome='wrong_step' AND final_first_wrong_step_id IS NOT NULL AND final_error_type IN ('arithmetic','unit','logic','misread')) OR (final_outcome='no_error' AND final_first_wrong_step_id IS NULL AND final_error_type IS NULL)", name="ck_resolution_revision_fields"),
    )
    op.create_index("ix_resolution_revisions_trace_revision", "resolution_revisions", ["trace_revision_id", "created_at"])
    op.execute("CREATE TRIGGER trg_resolution_revisions_no_update BEFORE UPDATE ON resolution_revisions BEGIN SELECT RAISE(ABORT, 'resolution history is immutable'); END")
    op.execute("CREATE TRIGGER trg_resolution_revisions_no_delete BEFORE DELETE ON resolution_revisions BEGIN SELECT RAISE(ABORT, 'resolution history is immutable'); END")


def downgrade():
    existing = op.get_bind().exec_driver_sql("SELECT 1 FROM annotations LIMIT 1").first()
    if existing:
        raise RuntimeError("Cannot downgrade Phase 4 while annotation records exist; preserve reviewer assignments and histories by keeping the forward migration applied.")
    op.execute("DROP TRIGGER IF EXISTS trg_resolution_revisions_no_delete")
    op.execute("DROP TRIGGER IF EXISTS trg_resolution_revisions_no_update")
    op.drop_index("ix_resolution_revisions_trace_revision", table_name="resolution_revisions")
    op.drop_table("resolution_revisions")
    op.drop_index("ix_resolutions_trace_revision_id", table_name="resolutions")
    op.drop_table("resolutions")
    # SQLite defers annotation-history references while the annotation parent is rebuilt.
    op.execute("PRAGMA defer_foreign_keys=ON")
    with op.batch_alter_table("annotations") as batch:
        batch.drop_constraint("uq_annotation_revision_annotator", type_="unique")
        batch.drop_constraint("fk_annotation_assignment_scope", type_="foreignkey")
        batch.drop_constraint("uq_annotation_id_revision_scope", type_="unique")
        batch.create_unique_constraint("uq_annotation_trace_revision", ["trace_revision_id"])
    violations = op.get_bind().exec_driver_sql("PRAGMA foreign_key_check").all()
    if violations:
        raise RuntimeError(f"Phase 4 downgrade produced foreign-key violations: {violations}")
    op.execute("PRAGMA defer_foreign_keys=OFF")
    op.drop_index("uq_annotation_revision_trace_id", table_name="annotation_revisions")
    op.drop_index("ix_review_assignments_reviewer_status", table_name="review_assignments")
    op.drop_table("review_assignments")
