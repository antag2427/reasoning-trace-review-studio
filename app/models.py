from datetime import UTC, datetime
from typing import ClassVar
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, synonym

from app.database import Base


def uid() -> str:
    return str(uuid4())


def utcnow() -> datetime:
    return datetime.now(UTC)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("(account_type = 'local_account' AND password_hash IS NOT NULL) OR (account_type = 'external_identity' AND password_hash IS NULL)", name="ck_user_account_credentials"),
        CheckConstraint("session_version > 0", name="ck_user_session_version_positive"),
        CheckConstraint("role IN ('admin', 'annotator', 'adjudicator')", name="ck_user_role"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)
    account_type: Mapped[str] = mapped_column(String(24), default="local_account")
    session_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    export_label: Mapped[str] = mapped_column(String(80), default="Reviewer")
    role: Mapped[str] = mapped_column(String(20), default="annotator")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ProjectSettings(Base):
    __tablename__ = "project_settings"
    __table_args__ = (CheckConstraint("id = 1", name="ck_project_settings_singleton"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    candidate_reviewer_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    updated_by_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class Problem(Base):
    __tablename__ = "problems"
    __table_args__ = (UniqueConstraint("source_namespace", "external_id", name="uq_problem_source_external"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    source_namespace: Mapped[str | None] = mapped_column(String(120), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    question: Mapped[str] = mapped_column(Text)
    reference_answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    source_license: Mapped[str | None] = mapped_column(String(160), nullable=True)
    source_revision: Mapped[str | None] = mapped_column(String(160), nullable=True)
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    traces: Mapped[list["Trace"]] = relationship(back_populates="problem")


class Trace(Base):
    __tablename__ = "traces"
    __table_args__ = (UniqueConstraint("source_namespace", "external_id", name="uq_trace_source_external"), UniqueConstraint("generation_key", name="uq_trace_generation_key"), ForeignKeyConstraint(["id", "current_revision_id"], ["trace_revisions.trace_id", "trace_revisions.id"], name="fk_trace_current_revision_same_trace", use_alter=True))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problems.id", ondelete="RESTRICT"), index=True)
    source_namespace: Mapped[str | None] = mapped_column(String(120), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    generation_key: Mapped[str | None] = mapped_column(String(256), nullable=True)
    model_name: Mapped[str] = mapped_column(String(160))
    model_version: Mapped[str | None] = mapped_column(String(160), nullable=True)
    generation_source: Mapped[str] = mapped_column(String(40), default="imported")
    generation_metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    original_trace_text: Mapped[str] = mapped_column(Text)
    current_revision_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    problem: Mapped[Problem] = relationship(back_populates="traces")
    revisions: Mapped[list["TraceRevision"]] = relationship(back_populates="trace", foreign_keys="TraceRevision.trace_id", cascade="all, delete-orphan")


class TraceRevision(Base):
    __tablename__ = "trace_revisions"
    __table_args__ = (UniqueConstraint("trace_id", "revision_number", name="uq_trace_revision_number"), UniqueConstraint("trace_id", "id", name="uq_trace_revision_trace_id"), CheckConstraint("revision_number > 0", name="ck_trace_revision_positive"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    trace_id: Mapped[str] = mapped_column(ForeignKey("traces.id", ondelete="RESTRICT"), index=True)
    revision_number: Mapped[int] = mapped_column(Integer)
    raw_text_snapshot: Mapped[str] = mapped_column(Text)
    splitter_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    edit_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    trace: Mapped[Trace] = relationship(back_populates="revisions", foreign_keys=[trace_id])
    steps: Mapped[list["TraceStep"]] = relationship(back_populates="revision", cascade="all, delete-orphan", order_by="TraceStep.step_number")


class TraceStep(Base):
    __tablename__ = "trace_steps"
    __table_args__ = (UniqueConstraint("trace_revision_id", "step_number", name="uq_step_number_revision"), UniqueConstraint("trace_revision_id", "id", name="uq_step_revision_id"), CheckConstraint("step_number > 0", name="ck_step_positive"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    trace_revision_id: Mapped[str] = mapped_column(ForeignKey("trace_revisions.id", ondelete="RESTRICT"), index=True)
    step_number: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revision: Mapped[TraceRevision] = relationship(back_populates="steps")


class ImportJob(Base):
    __tablename__ = "import_export_jobs"
    __table_args__ = (
        CheckConstraint("job_type IN ('problems', 'traces', 'generation', 'export')", name="ck_job_type"),
        CheckConstraint("status IN ('queued', 'running', 'completed', 'completed_with_errors', 'partial', 'failed', 'interrupted')", name="ck_job_status"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    job_type: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24), default="completed")
    initiated_by_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_by_user_id = synonym("initiated_by_user_id")
    accepted_count: Mapped[int] = mapped_column(Integer, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, default=0)
    duplicate_count: Mapped[int] = mapped_column(Integer, default=0)
    unresolved_count: Mapped[int] = mapped_column(Integer, default=0)
    conflict_count: Mapped[int] = mapped_column(Integer, default=0)
    report_json: Mapped[str] = mapped_column(Text, default="{}")
    model_tag: Mapped[str | None] = mapped_column(String(160), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    parameters_json: Mapped[str] = mapped_column(Text, default="{}")
    requested_count: Mapped[int] = mapped_column(Integer, default=0)
    success_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    generation_items: Mapped[list["GenerationJobItem"]] = relationship(back_populates="job", cascade="all, delete-orphan")


# A generation job is a typed import/export job with additional persisted model configuration.
GenerationJob = ImportJob


class GenerationJobItem(Base):
    __tablename__ = "generation_job_items"
    __table_args__ = (
        UniqueConstraint("job_id", "problem_id", name="uq_generation_job_problem"),
        CheckConstraint("status IN ('pending', 'running', 'succeeded', 'failed', 'skipped')", name="ck_generation_item_status"),
        CheckConstraint("status != 'succeeded' OR trace_id IS NOT NULL", name="ck_generation_item_success_trace"),
        CheckConstraint("attempt_count >= 0 AND attempt_count <= 3", name="ck_generation_item_attempt_count"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    job_id: Mapped[str] = mapped_column(ForeignKey("import_export_jobs.id", ondelete="RESTRICT"), index=True)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problems.id", ondelete="RESTRICT"), index=True)
    generation_key: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(24), default="pending")
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    trace_id: Mapped[str | None] = mapped_column(ForeignKey("traces.id", ondelete="RESTRICT"), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    error_summary = synonym("last_error")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    job: Mapped[ImportJob] = relationship(back_populates="generation_items")

class Annotation(Base):
    __tablename__ = "annotations"
    __table_args__ = (
        Index("ix_annotations_annotation_owner", "annotator_user_id", "trace_revision_id"),
        UniqueConstraint("trace_revision_id", "annotator_user_id", name="uq_annotation_revision_annotator"),
        UniqueConstraint("trace_revision_id", "id", name="uq_annotation_revision_id"),
        UniqueConstraint("id", "trace_revision_id", name="uq_annotation_id_revision_scope"),
        ForeignKeyConstraint(["trace_revision_id", "first_wrong_step_id"], ["trace_steps.trace_revision_id", "trace_steps.id"], ondelete="RESTRICT", name="fk_annotation_step_same_revision"),
        ForeignKeyConstraint(["trace_revision_id", "annotator_user_id"], ["review_assignments.trace_revision_id", "review_assignments.annotator_user_id"], ondelete="RESTRICT", name="fk_annotation_assignment_scope"),
        CheckConstraint("status IN ('draft', 'submitted', 'withdrawn')", name="ck_annotation_status"),
        CheckConstraint("outcome IS NULL OR outcome IN ('wrong_step', 'no_error', 'unclear', 'unannotatable')", name="ck_annotation_outcome"),
        CheckConstraint("error_category IS NULL OR error_category IN ('arithmetic', 'unit', 'logic', 'misread')", name="ck_annotation_category"),
        CheckConstraint("(status = 'submitted' AND ((outcome = 'wrong_step' AND first_wrong_step_id IS NOT NULL AND error_category IS NOT NULL) OR (outcome = 'no_error' AND first_wrong_step_id IS NULL AND error_category IS NULL))) OR (status = 'draft' AND ((outcome = 'wrong_step') OR (outcome IN ('no_error', 'unclear', 'unannotatable') AND first_wrong_step_id IS NULL AND error_category IS NULL) OR (outcome IS NULL AND first_wrong_step_id IS NULL AND error_category IS NULL))) OR status = 'withdrawn'", name="ck_annotation_outcome_fields"),
        CheckConstraint("version > 0", name="ck_annotation_version_positive"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    trace_revision_id: Mapped[str] = mapped_column(ForeignKey("trace_revisions.id", ondelete="RESTRICT"), nullable=False, index=True)
    annotator_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    outcome: Mapped[str | None] = mapped_column(String(24), nullable=True)
    first_wrong_step_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    error_category: Mapped[str | None] = mapped_column(String(24), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __mapper_args__: ClassVar[dict] = {"version_id_col": version, "version_id_generator": False}


class AnnotationRevision(Base):
    __tablename__ = "annotation_revisions"
    __table_args__ = (
        Index("ix_annotation_revisions_trace_revision_id", "trace_revision_id", "created_at"),
        UniqueConstraint("annotation_id", "revision_number", name="uq_annotation_revision_number"),
        Index("uq_annotation_revision_trace_id", "trace_revision_id", "id", unique=True),
        UniqueConstraint("idempotency_key", name="uq_annotation_revision_idempotency"),
        ForeignKeyConstraint(["annotation_id", "trace_revision_id"], ["annotations.id", "annotations.trace_revision_id"], ondelete="RESTRICT", name="fk_annotation_revision_parent_scope"),
        ForeignKeyConstraint(["trace_revision_id", "first_wrong_step_id"], ["trace_steps.trace_revision_id", "trace_steps.id"], ondelete="RESTRICT", name="fk_annotation_revision_step_scope"),
        CheckConstraint("status IN ('draft', 'submitted')", name="ck_annotation_revision_status"),
        CheckConstraint("outcome IS NULL OR outcome IN ('wrong_step', 'no_error', 'unclear', 'unannotatable')", name="ck_annotation_revision_outcome"),
        CheckConstraint("error_category IS NULL OR error_category IN ('arithmetic', 'unit', 'logic', 'misread')", name="ck_annotation_revision_category"),
        CheckConstraint("revision_number > 0", name="ck_annotation_revision_number_positive"),
        CheckConstraint("(status = 'submitted' AND ((outcome = 'wrong_step' AND first_wrong_step_id IS NOT NULL AND error_category IS NOT NULL) OR (outcome = 'no_error' AND first_wrong_step_id IS NULL AND error_category IS NULL))) OR (status = 'draft' AND ((outcome = 'wrong_step') OR (outcome IN ('no_error', 'unclear', 'unannotatable') AND first_wrong_step_id IS NULL AND error_category IS NULL) OR (outcome IS NULL AND first_wrong_step_id IS NULL AND error_category IS NULL)))", name="ck_annotation_revision_outcome_fields"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    annotation_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    trace_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    outcome: Mapped[str | None] = mapped_column(String(24), nullable=True)
    first_wrong_step_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    error_category: Mapped[str | None] = mapped_column(String(24), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    schema_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

class ReviewAssignment(Base):
    __tablename__ = "review_assignments"
    __table_args__ = (
        UniqueConstraint("trace_revision_id", "annotator_user_id", name="uq_review_assignment_reviewer"),
        UniqueConstraint("trace_revision_id", "review_slot", name="uq_review_assignment_slot"),
        CheckConstraint("review_slot IN (1, 2)", name="ck_review_assignment_slot"),
        CheckConstraint("status IN ('assigned', 'in_progress', 'submitted', 'cancelled')", name="ck_review_assignment_status"),
        CheckConstraint("assignment_source IN ('admin', 'legacy_backfill')", name="ck_review_assignment_source"),
        Index("ix_review_assignments_reviewer_status", "annotator_user_id", "status"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    trace_revision_id: Mapped[str] = mapped_column(ForeignKey("trace_revisions.id", ondelete="RESTRICT"), nullable=False)
    annotator_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    review_slot: Mapped[int] = mapped_column(Integer, nullable=False)
    assigned_by_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    assignment_source: Mapped[str] = mapped_column(String(24), default="admin", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="assigned", nullable=False)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Resolution(Base):
    __tablename__ = "resolutions"
    __table_args__ = (
        Index("ix_resolutions_trace_revision_id", "trace_revision_id"),
        UniqueConstraint("trace_revision_id", name="uq_resolution_trace_revision"),
        UniqueConstraint("id", "trace_revision_id", name="uq_resolution_id_revision"),
        ForeignKeyConstraint(["trace_revision_id", "source_annotation_a_revision_id"], ["annotation_revisions.trace_revision_id", "annotation_revisions.id"], ondelete="RESTRICT", name="fk_resolution_source_a_scope"),
        ForeignKeyConstraint(["trace_revision_id", "source_annotation_b_revision_id"], ["annotation_revisions.trace_revision_id", "annotation_revisions.id"], ondelete="RESTRICT", name="fk_resolution_source_b_scope"),
        ForeignKeyConstraint(["trace_revision_id", "final_first_wrong_step_id"], ["trace_steps.trace_revision_id", "trace_steps.id"], ondelete="RESTRICT", name="fk_resolution_step_scope"),
        CheckConstraint("final_outcome IN ('wrong_step', 'no_error')", name="ck_resolution_outcome"),
        CheckConstraint("(final_outcome = 'wrong_step' AND final_first_wrong_step_id IS NOT NULL AND final_error_type IN ('arithmetic','unit','logic','misread')) OR (final_outcome = 'no_error' AND final_first_wrong_step_id IS NULL AND final_error_type IS NULL)", name="ck_resolution_outcome_fields"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    trace_revision_id: Mapped[str] = mapped_column(ForeignKey("trace_revisions.id", ondelete="RESTRICT"), nullable=False)
    adjudicator_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    source_annotation_a_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    source_annotation_b_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    current_revision_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    final_outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    final_first_wrong_step_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    final_error_type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class ResolutionRevision(Base):
    __tablename__ = "resolution_revisions"
    __table_args__ = (
        Index("ix_resolution_revisions_trace_revision", "trace_revision_id", "created_at"),
        UniqueConstraint("resolution_id", "revision_number", name="uq_resolution_revision_number"),
        ForeignKeyConstraint(["resolution_id", "trace_revision_id"], ["resolutions.id", "resolutions.trace_revision_id"], ondelete="RESTRICT", name="fk_resolution_revision_parent_scope"),
        ForeignKeyConstraint(["trace_revision_id", "source_annotation_a_revision_id"], ["annotation_revisions.trace_revision_id", "annotation_revisions.id"], ondelete="RESTRICT", name="fk_resolution_source_a_scope"),
        ForeignKeyConstraint(["trace_revision_id", "source_annotation_b_revision_id"], ["annotation_revisions.trace_revision_id", "annotation_revisions.id"], ondelete="RESTRICT", name="fk_resolution_source_b_scope"),
        ForeignKeyConstraint(["trace_revision_id", "final_first_wrong_step_id"], ["trace_steps.trace_revision_id", "trace_steps.id"], ondelete="RESTRICT", name="fk_resolution_revision_step_scope"),
        CheckConstraint("revision_number > 0", name="ck_resolution_revision_number"),
        CheckConstraint("(revision_number = 1 AND (change_reason IS NULL OR length(trim(change_reason)) = 0)) OR (revision_number > 1 AND length(trim(change_reason)) > 0)", name="ck_resolution_change_reason"),
        CheckConstraint("(final_outcome = 'wrong_step' AND final_first_wrong_step_id IS NOT NULL AND final_error_type IN ('arithmetic','unit','logic','misread')) OR (final_outcome = 'no_error' AND final_first_wrong_step_id IS NULL AND final_error_type IS NULL)", name="ck_resolution_revision_fields"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    resolution_id: Mapped[str] = mapped_column(String(36), nullable=False)
    trace_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    source_annotation_a_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    source_annotation_b_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    final_outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    final_first_wrong_step_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    final_error_type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    changed_by_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    change_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class CheckerRun(Base):
    __tablename__ = "checker_runs"
    __table_args__ = (
        CheckConstraint("status IN ('completed', 'failed')", name="ck_checker_run_status"),
        UniqueConstraint("id", "trace_revision_id", name="uq_checker_run_revision_scope"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    trace_revision_id: Mapped[str] = mapped_column(ForeignKey("trace_revisions.id", ondelete="RESTRICT"), nullable=False, index=True)
    checker_version: Mapped[str] = mapped_column(String(40), nullable=False)
    config_version: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    summary_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class CheckerResult(Base):
    __tablename__ = "checker_results"
    __table_args__ = (
        ForeignKeyConstraint(["checker_run_id", "trace_revision_id"], ["checker_runs.id", "checker_runs.trace_revision_id"], ondelete="RESTRICT", name="fk_checker_result_run_revision"),
        ForeignKeyConstraint(["trace_revision_id", "step_id"], ["trace_steps.trace_revision_id", "trace_steps.id"], ondelete="RESTRICT", name="fk_checker_result_step_revision"),
        CheckConstraint("checker_type IN ('arithmetic', 'unit')", name="ck_checker_result_type"),
        CheckConstraint("status IN ('flagged', 'clear', 'no_candidate', 'inconclusive')", name="ck_checker_result_status"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    checker_run_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    trace_revision_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    step_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    checker_type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    candidate_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_offset: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_offset: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expression: Mapped[str | None] = mapped_column(Text, nullable=True)
    observed_value: Mapped[str | None] = mapped_column(String(100), nullable=True)
    calculated_value: Mapped[str | None] = mapped_column(String(100), nullable=True)
    finding_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    details_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class DatasetRelease(Base):
    """Imported immutable dataset release manifest and integrity metadata."""
    __tablename__ = "dataset_releases"
    __table_args__ = (
        UniqueConstraint("release_id", name="uq_dataset_release_external_id"),
        CheckConstraint("schema_version > 0", name="ck_dataset_release_schema_version"),
        CheckConstraint("record_count >= 0", name="ck_dataset_release_record_count"),
        CheckConstraint("length(content_sha256) = 64", name="ck_dataset_release_sha256_length"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    release_id: Mapped[str] = mapped_column(String(80), nullable=False)
    dataset_name: Mapped[str] = mapped_column(String(120), nullable=False)
    dataset_version: Mapped[str] = mapped_column(String(32), nullable=False)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    record_count: Mapped[int] = mapped_column(Integer, nullable=False)
    imported_by_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    source_exported_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source_exported_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    manifest_json: Mapped[str] = mapped_column(Text, nullable=False)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class DatasetReleaseRecord(Base):
    """Immutable archival JSONL record belonging to one imported release."""
    __tablename__ = "dataset_release_records"
    __table_args__ = (
        UniqueConstraint("release_id", "ordinal", name="uq_dataset_release_record_ordinal"),
        CheckConstraint("ordinal > 0", name="ck_dataset_release_record_ordinal"),
        CheckConstraint("record_type IN ('reviewer_identity', 'project_settings', 'trace_revision')", name="ck_dataset_release_record_type"),
        ForeignKeyConstraint(["release_id"], ["dataset_releases.id"], ondelete="RESTRICT"),
        Index("ix_dataset_release_records_release", "release_id", "ordinal"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    release_id: Mapped[str] = mapped_column(String(36), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    record_type: Mapped[str] = mapped_column(String(40), nullable=False)
    record_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
