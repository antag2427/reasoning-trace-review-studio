import httpx
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.generation_service import create_generation_job, run_generation_job
from app.models import GenerationJob, GenerationJobItem, Trace
from app.schemas import ProblemCreate
from app.services import create_problem


class FakeResponse:
    def raise_for_status(self): pass
    def json(self): return {"model":"fixture-model", "response":"Step 1: 6 + 2 = 8.\nStep 2: The answer is 8."}


class FakeClient:
    def __init__(self, **kwargs): pass
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def post(self, url, json):
        assert url.endswith("/api/generate")
        assert json["stream"] is False
        assert "Problem:" in json["prompt"]
        return FakeResponse()


class OfflineClient(FakeClient):
    def post(self, url, json): raise httpx.ConnectError("Ollama is offline")


def setup_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'generation.sqlite'}")
    @event.listens_for(engine, "connect")
    def _fk(conn, _record): conn.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, expire_on_commit=False)


def test_ollama_job_persists_trace_and_progress(tmp_path):
    engine, factory = setup_db(tmp_path)
    with factory() as db:
        problem = create_problem(db, ProblemCreate(question="A child has 6 marbles and gets 2 more."))
        job = create_generation_job(db, [problem.id], "fixture-model", "math-trace-v1", {"temperature":0.2,"num_predict":128}, None)
        job_id = job.id
        assert job.completed_at is None
    run_generation_job(job_id, session_factory=factory, client_factory=FakeClient)
    with factory() as db:
        job = db.get(GenerationJob, job_id)
        item = db.scalar(select(GenerationJobItem).where(GenerationJobItem.job_id == job_id))
        trace = db.scalar(select(Trace).where(Trace.generation_key == item.generation_key))
        assert job.status == "completed"
        assert job.success_count == 1 and job.failed_count == 0
        assert item.status == "succeeded" and item.attempt_count == 1
        assert trace is not None and trace.generation_source == "ollama"
        assert item.trace_id == trace.id
        assert trace.current_revision_id is not None
    engine.dispose()


def test_failed_generation_is_resumable_without_duplicate_output(tmp_path):
    engine, factory = setup_db(tmp_path)
    with factory() as db:
        problem = create_problem(db, ProblemCreate(question="What is 9 minus 4?"))
        job = create_generation_job(db, [problem.id], "fixture-model", "math-trace-v1", {"temperature":0.2}, None)
        job_id = job.id
    run_generation_job(job_id, session_factory=factory, client_factory=OfflineClient)
    with factory() as db:
        job = db.get(GenerationJob, job_id)
        item = db.scalar(select(GenerationJobItem).where(GenerationJobItem.job_id == job_id))
        assert job.status == "interrupted"
        assert item.status == "pending" and item.attempt_count == 1
    run_generation_job(job_id, session_factory=factory, client_factory=FakeClient)
    with factory() as db:
        job = db.get(GenerationJob, job_id)
        item = db.scalar(select(GenerationJobItem).where(GenerationJobItem.job_id == job_id))
        traces = db.scalars(select(Trace)).all()
        assert job.status == "completed"
        assert item.status == "succeeded" and item.attempt_count == 2
        assert item.trace_id == traces[0].id
        assert len(traces) == 1
    engine.dispose()


def test_interrupted_item_with_persisted_trace_is_reconciled_on_resume(tmp_path):
    import pytest

    from app.schemas import TraceCreate
    from app.services import create_trace
    engine, factory = setup_db(tmp_path)
    with factory() as db:
        problem = create_problem(db, ProblemCreate(question="A generation recovery fixture."))
        job = create_generation_job(db, [problem.id], "fixture-model", "math-trace-v1", {"temperature":0.2}, None)
        job_id = job.id
        item = db.scalar(select(GenerationJobItem).where(GenerationJobItem.job_id == job_id))
        key = item.generation_key
        create_trace(db, TraceCreate(problem_id=problem.id, model_name="fixture-model", generation_key=key, raw_trace="Step 1: fixture output"))
        with pytest.raises(ValueError):
            create_generation_job(db, [problem.id], "fixture-model", "math-trace-v1", {"temperature":0.2}, None)
        db.rollback()
    run_generation_job(job_id, session_factory=factory, client_factory=OfflineClient)
    with factory() as db:
        item = db.scalar(select(GenerationJobItem).where(GenerationJobItem.job_id == job_id))
        job = db.get(GenerationJob, job_id)
        assert item.status == "succeeded"
        assert job.status == "completed"
        assert len(db.scalars(select(Trace)).all()) == 1
    engine.dispose()


def test_generation_worker_emits_periodic_heartbeats(tmp_path, monkeypatch):
    import time

    import app.generation_service as generation
    engine, factory = setup_db(tmp_path)
    with factory() as db:
        problem = create_problem(db, ProblemCreate(question="Heartbeat fixture question"))
        job = create_generation_job(db, [problem.id], "fixture-model", "math-trace-v1", {"temperature":0.2}, None)
        job_id = job.id
    monkeypatch.setattr(generation, "HEARTBEAT_INTERVAL_SECONDS", 0.01)

    class SlowClient(FakeClient):
        def post(self, url, json):
            time.sleep(0.06)
            with factory() as db:
                item = db.scalar(select(GenerationJobItem).where(GenerationJobItem.job_id == job_id))
                job = db.get(GenerationJob, job_id)
                assert item.heartbeat_at is not None
                assert job.heartbeat_at is not None
            return FakeResponse()

    run_generation_job(job_id, session_factory=factory, client_factory=SlowClient)
    engine.dispose()
