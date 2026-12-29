import pytest
from sqlalchemy import select

from app.models import TraceRevision, TraceStep
from app.schemas import ProblemCreate, TraceCreate
from app.services import ConflictError, create_problem, create_revision, create_trace


def test_create_problem_trace_and_initial_split(test_db):
    problem = create_problem(test_db, ProblemCreate(question="A box has 3 red and 2 blue balls.", source_namespace="demo", external_id="p1"))
    trace = create_trace(test_db, TraceCreate(problem_id=problem.id, model_name="local-demo", raw_trace="Step 1: 3 + 2 = 5\nStep 2: There are 5 balls."))
    assert trace.original_trace_text.startswith("Step 1")
    assert trace.current_revision_id
    revision = test_db.scalar(select(TraceRevision).where(TraceRevision.id == trace.current_revision_id))
    steps = test_db.scalars(select(TraceStep).where(TraceStep.trace_revision_id == revision.id).order_by(TraceStep.step_number)).all()
    assert [s.content for s in steps] == ["3 + 2 = 5", "There are 5 balls."]


def test_edit_creates_new_revision_without_mutating_original(test_db):
    p = create_problem(test_db, ProblemCreate(question="What is 2+2?"))
    trace = create_trace(test_db, TraceCreate(problem_id=p.id, model_name="demo", raw_trace="Step 1: 2 + 2 = 4"))
    original_id = trace.current_revision_id
    original_step = test_db.scalar(select(TraceStep).where(TraceStep.trace_revision_id == original_id))
    original_content = original_step.content
    revision = create_revision(test_db, trace.id, original_id, ["Calculate 2 + 2 = 4", "Answer: 4"], "Improve split", None)
    assert revision.revision_number == 2
    assert trace.current_revision_id == revision.id
    test_db.refresh(original_step)
    assert original_step.content == original_content
    assert test_db.scalar(select(TraceRevision).where(TraceRevision.id == original_id)) is not None


def test_stale_revision_update_conflicts(test_db):
    p = create_problem(test_db, ProblemCreate(question="What is 1+1?"))
    trace = create_trace(test_db, TraceCreate(problem_id=p.id, model_name="demo", raw_trace="1+1=2"))
    create_revision(test_db, trace.id, trace.current_revision_id, ["1 + 1 = 2"], "first edit", None)
    with pytest.raises(ConflictError):
        create_revision(test_db, trace.id, "stale-revision-id", ["wrong stale edit"], "stale", None)


def test_current_revision_must_belong_to_same_trace(test_db):
    from sqlalchemy.exc import IntegrityError

    p = create_problem(test_db, ProblemCreate(question="Shared test problem?"))
    first = create_trace(test_db, TraceCreate(problem_id=p.id, model_name="m1", raw_trace="1 + 1 = 2"))
    second = create_trace(test_db, TraceCreate(problem_id=p.id, model_name="m2", raw_trace="2 + 2 = 4"))
    second.current_revision_id = first.current_revision_id
    with pytest.raises(IntegrityError):
        test_db.commit()
    test_db.rollback()


def test_trace_with_more_than_500_split_steps_is_rejected(test_db):
    p = create_problem(test_db, ProblemCreate(question="Large step count fixture"))
    raw = "\n".join(f"{i}. calculate {i} + 1" for i in range(1, 502))
    with pytest.raises(ValueError, match="500 steps"):
        create_trace(test_db, TraceCreate(problem_id=p.id, model_name="fixture", raw_trace=raw))


def test_research_trace_records_are_not_cascade_deleted(test_db):
    from sqlalchemy.exc import IntegrityError

    p = create_problem(test_db, ProblemCreate(question="Do not cascade delete fixture"))
    trace = create_trace(test_db, TraceCreate(problem_id=p.id, model_name="fixture", raw_trace="Step 1: preserve"))
    test_db.delete(trace)
    with pytest.raises(IntegrityError):
        test_db.commit()
    test_db.rollback()
