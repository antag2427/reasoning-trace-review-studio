import os
import subprocess
import sys
from pathlib import Path

import pytest

from app import config
from app.checker_service import check_step
from app.models import TraceStep


def test_html_signout_uses_form_csrf(client):
    del client.headers["X-CSRF-Token"]
    for data in ({}, {"csrf_token": "different"}):
        assert client.post("/auth/logout", data=data, follow_redirects=False).status_code == 403
    response = client.post("/auth/logout", data={"csrf_token": client.cookies["rtrs_csrf"]},
                           follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    assert "rtrs_session=" in response.headers["set-cookie"]


def test_runtime_dotenv_outside_package(tmp_path):
    (tmp_path / ".env").write_text("DATABASE_URL=sqlite:///./portable.sqlite\n", encoding="utf-8")
    env = os.environ.copy()
    env.pop("DATABASE_URL", None)
    script = tmp_path / "check_runtime.py"
    script.write_text(
        f"import runpy\nsettings = runpy.run_path({str(Path(config.__file__).resolve())!r})['Settings']()\n"
        "assert settings.database_url == 'sqlite:///./portable.sqlite'\n",
        encoding="utf-8",
    )
    subprocess.run([sys.executable, "-I", str(script)], check=True, cwd=tmp_path, env=env)


@pytest.mark.parametrize(("text", "status"), [
    ("2 + 2 = 4 + 1", "inconclusive"),
    ("1 + 1 = 2/3", "inconclusive"),
    ("sqrt(9) = 3", "inconclusive"),
    ("−4 + 1 = −3", "clear"),
    ("- 4 + 1 = -3", "clear"),
    ("−2 − 5 = −7", "clear"),
    ("7 − 2 = 6", "flagged"),
    ("(2 + 3)^2 = 25", "clear"),
])
def test_expression_boundaries(text, status):
    results = check_step(TraceStep(id="step", content=text))
    assert [r["status"] for r in results if r["checker_type"] == "arithmetic"] == [status]


def test_equality_does_not_borrow_another_conversion():
    rows = check_step(TraceStep(id="step", content="1 m = 100 cm and 2 + 2 = 5 and 2 kg = 2000 g"))
    assert [r["status"] for r in rows if r["checker_type"] == "unit"] == ["clear", "clear"]
    assert [r["status"] for r in rows if r["checker_type"] == "arithmetic"] == ["flagged"]


def test_compound_quantity_not_treated_as_one_conversion():
    rows = check_step(TraceStep(id="step", content="1 m + 50 cm = 150 cm"))
    assert [r["status"] for r in rows if r["checker_type"] == "unit"] == ["inconclusive"]


def test_import_discloses_identity_provenance(client):
    page = client.get("/import")
    assert "reviewer identities omitted" not in page.text
    assert "reviewer IDs" in page.text and "export labels" in page.text


def test_trace_reimport_preserves_problem_and_generation_identity(client):
    import json

    first, other = [client.post("/api/v1/problems", json={"question": question}).json()["id"]
                    for question in ("What is two plus two?", "What is three plus one?")]
    row = {"problem_id": first, "source_namespace": "fixture", "external_id": "one",
               "model_name": "test", "raw_trace": "2 + 2 = 4", "generation_key": "initial"}

    def upload(**changes):
        raw = json.dumps(row | changes).encode()
        result = client.post("/api/v1/imports/traces", files={"file": ("fixture.jsonl", raw)})
        assert result.status_code == 200
        return result.json()

    assert upload()["accepted"] == 1
    assert upload()["duplicates"] == 1
    assert upload(problem_id=other)["conflicts"] == 1
    assert upload(generation_key="new")["conflicts"] == 1
    assert client.post("/api/v1/traces", json=row).status_code == 409
    assert upload(external_id="two", generation_key="two")["accepted"] == 1


def test_dashboard_links_follow_roles(client):
    from app.security import make_session

    admin = client.get("/").text
    assert 'href="/agreement"' in admin and 'href="/settings/project"' in admin
    user = client.post("/api/v1/users", json={"username": "assigned", "role": "annotator",
                       "password": "Test-Only-Passphrase-25!"}).json()
    client.cookies.set("rtrs_session", make_session(user["id"], 1))
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert 'href="/agreement"' not in dashboard.text
    assert 'href="/settings/project"' not in dashboard.text
    assert 'href="/import"' not in dashboard.text


def test_compact_metadata_reimports_as_duplicate(client, test_db):
    from app.models import Problem, Trace

    for kind, model, column in [("problems", Problem, "metadata_json"),
                                ("traces", Trace, "generation_metadata_json")]:
        sample = Path(__file__).resolve().parents[1] / "examples" / (kind + ".jsonl")
        files = {"file": (sample.name, sample.read_bytes())}
        assert client.post(f"/api/v1/imports/{kind}", files=files).json()["accepted"] == 2
        for item in test_db.query(model).all():
            setattr(item, column, getattr(item, column).replace(": ", ":").replace(", ", ","))
        test_db.commit()
        assert client.post(f"/api/v1/imports/{kind}", files=files).json()["duplicates"] == 2
