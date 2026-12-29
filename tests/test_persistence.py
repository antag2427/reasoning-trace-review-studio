from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Problem, Trace
from app.schemas import ProblemCreate, TraceCreate
from app.services import create_problem, create_trace


def test_problem_and_trace_survive_database_reopen(tmp_path):
    path = tmp_path / "persistent.sqlite"
    url = f"sqlite:///{path}"
    engine1 = create_engine(url)
    @event.listens_for(engine1, "connect")
    def _fk1(conn, _record): conn.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(engine1)
    with Session(engine1) as db:
        problem = create_problem(db, ProblemCreate(question="Persistence fixture"))
        trace = create_trace(db, TraceCreate(problem_id=problem.id, model_name="fixture", raw_trace="Step 1: persist"))
        problem_id, trace_id = problem.id, trace.id
    engine1.dispose()

    engine2 = create_engine(url)
    @event.listens_for(engine2, "connect")
    def _fk2(conn, _record): conn.execute("PRAGMA foreign_keys=ON")
    with Session(engine2) as db:
        assert db.get(Problem, problem_id) is not None
        stored = db.scalar(select(Trace).where(Trace.id == trace_id))
        assert stored is not None and stored.current_revision_id is not None
    engine2.dispose()
