import json

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.models import Problem, Trace, TraceRevision, TraceStep
from app.schemas import ProblemCreate, TraceCreate
from app.splitter import SPLITTER_VERSION, split_trace


class ConflictError(Exception): pass
class NotFoundError(Exception): pass


def create_problem(db: Session, data: ProblemCreate) -> Problem:
    row = Problem(source_namespace=data.source_namespace, external_id=data.external_id,
        question=data.question, reference_answer=data.reference_answer, source_name=data.source_name,
        source_license=data.source_license, source_revision=data.source_revision,
        metadata_json=json.dumps(data.metadata, ensure_ascii=False, sort_keys=True))
    db.add(row)
    try: db.commit()
    except IntegrityError:
        db.rollback(); raise ConflictError("A problem with this source namespace and external ID already exists.")
    db.refresh(row); return row


def resolve_problem(db: Session, data: TraceCreate) -> Problem:
    if data.problem_id:
        row = db.get(Problem, data.problem_id)
        if not row: raise NotFoundError("Referenced problem ID does not exist.")
        return row
    if data.problem_source_namespace and data.problem_external_id:
        matches = db.scalars(select(Problem).where(Problem.source_namespace == data.problem_source_namespace, Problem.external_id == data.problem_external_id)).all()
        if len(matches) == 1: return matches[0]
        if not matches: raise NotFoundError("Referenced problem source ID does not exist.")
        raise ConflictError("Problem reference is ambiguous.")
    raise ValueError("Provide problem_id or both problem_source_namespace and problem_external_id.")


def _create_revision(db: Session, trace: Trace, steps: list[str], raw_snapshot: str, reason: str | None, user_id: str | None, splitter_version: str | None) -> TraceRevision:
    latest_number = db.scalar(select(func.max(TraceRevision.revision_number)).where(TraceRevision.trace_id == trace.id)) or 0
    revision = TraceRevision(revision_number=latest_number + 1,
        raw_text_snapshot=raw_snapshot, splitter_version=splitter_version,
        edit_reason=reason, created_by_user_id=user_id)
    trace.revisions.append(revision)
    db.flush()
    for i, content in enumerate(steps, 1):
        revision.steps.append(TraceStep(step_number=i, content=content))
    db.flush()
    trace.current_revision_id = revision.id
    return revision


def create_trace(db: Session, data: TraceCreate, commit: bool = True) -> Trace:
    problem = resolve_problem(db, data)
    split = split_trace(data.raw_trace)
    settings = get_settings()
    if len(split.steps) > settings.max_steps_per_revision:
        raise ValueError(f"Trace splitter produced more than {settings.max_steps_per_revision} steps; review or simplify the source trace before import.")
    if any(len(step) > settings.max_step_chars for step in split.steps):
        raise ValueError(f"A split step exceeds the configured {settings.max_step_chars}-character limit.")
    trace = Trace(problem_id=problem.id, source_namespace=data.source_namespace,
        external_id=data.external_id, generation_key=data.generation_key,
        model_name=data.model_name, model_version=data.model_version,
        generation_source=data.generation_source,
        generation_metadata_json=json.dumps(data.generation_metadata, ensure_ascii=False, sort_keys=True),
        original_trace_text=data.raw_trace)
    try:
        db.add(trace); db.flush()
        _create_revision(db, trace, split.steps, data.raw_trace, None, None, SPLITTER_VERSION)
        if commit: db.commit()
        else: db.flush()
    except IntegrityError:
        db.rollback(); raise ConflictError("A trace with this source ID or generation key already exists.")
    return db.scalar(select(Trace).options(joinedload(Trace.revisions).joinedload(TraceRevision.steps)).where(Trace.id == trace.id))


def create_revision(db: Session, trace_id: str, expected_current_revision_id: str, steps: list[str], reason: str | None, user_id: str) -> TraceRevision:
    trace = db.scalar(select(Trace).options(joinedload(Trace.revisions)).where(Trace.id == trace_id))
    if not trace: raise NotFoundError("Trace not found.")
    if trace.current_revision_id != expected_current_revision_id:
        raise ConflictError("This trace has changed since it was opened. Reload before saving edits.")
    # Revision snapshots preserve the original raw text; edited step structure is stored separately.
    revision = _create_revision(db, trace, steps, trace.original_trace_text, reason, user_id, None)
    db.commit(); db.refresh(revision); return revision
