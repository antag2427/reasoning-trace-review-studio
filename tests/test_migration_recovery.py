import os
import sqlite3
import subprocess
import sys
from contextlib import closing

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.backup import create_backup, restore_backup, verify_backup
from app.models import Annotation, AnnotationRevision, User
from app.schemas import ProblemCreate, TraceCreate
from app.services import create_problem, create_trace


def test_legacy_review_and_recovery(tmp_path):
    path = tmp_path / "legacy.sqlite"
    url = "sqlite:///" + path.as_posix()

    def migrate(dest):
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", dest],
                       env=dict(os.environ, DATABASE_URL=url), check=True)

    migrate("4f2c9a71d8b3")
    engine = create_engine(url)
    with Session(engine) as db:
        user = User(username="legacy", role="annotator", export_label="Legacy",
                    password_hash="disabled", account_type="local_account", is_active=False)
        db.add(user)
        problem = create_problem(db, ProblemCreate(question="How many are two plus three?"))
        trace = create_trace(db, TraceCreate(problem_id=problem.id, model_name="fixture",
                                            raw_trace="Step 1: 2 + 3 = 5"))
        revision = trace.current_revision_id
        owner = user.id
        row = Annotation(trace_revision_id=revision, annotator_user_id=owner,
                         status="draft", outcome="no_error")
        db.add(row)
        db.flush()
        db.add(AnnotationRevision(annotation_id=row.id, trace_revision_id=revision,
                                  actor_user_id=owner, revision_number=1, status="draft",
                                  outcome="no_error", snapshot_json='{"outcome":"no_error"}'))
        db.commit()
    engine.dispose()
    migrate("head")
    backup = tmp_path / "copy.sqlite"
    restored = tmp_path / "restored.sqlite"
    create_backup(path, backup)
    verify_backup(backup, require_manifest=True)
    restore_backup(backup, restored)
    for file in (path, restored):
        with closing(sqlite3.connect(file)) as con:
            assert not con.execute("pragma foreign_key_check").fetchall()
            assert con.execute("select review_slot, annotator_user_id, trace_revision_id "
                               "from review_assignments").fetchall() == [(1, owner, revision)]
            assert con.execute("select outcome from annotation_revisions").fetchall() == [("no_error",)]
