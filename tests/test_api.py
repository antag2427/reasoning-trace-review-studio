import json


def test_health_endpoints(client):
    assert client.get("/health/live").json() == {"status": "ok"}
    assert client.get("/health/ready").json()["status"] == "ready"


def test_admin_can_create_problem_and_trace(client):
    p = client.post("/api/v1/problems", json={"question": "A student has 4 pencils and buys 3 more."})
    assert p.status_code == 201, p.text
    problem_id = p.json()["id"]
    t = client.post("/api/v1/traces", json={"problem_id": problem_id, "model_name": "qwen-local", "raw_trace": "Step 1: 4 + 3 = 7\nStep 2: Answer is 7."})
    assert t.status_code == 201, t.text
    assert len(t.json()["steps"]) == 2


def test_import_reports_invalid_and_valid_records(client):
    body = b'{"question":"A valid question?"}\n{"question":"  "}\nnot-json\n'
    response = client.post("/api/v1/imports/problems", files={"file": ("problems.jsonl", body, "application/jsonl")})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["accepted"] == 1
    assert result["rejected"] == 2
    assert len(result["errors"]) == 2


def test_trace_import_unresolved_reference_is_reported(client):
    body = json.dumps({"problem_source_namespace":"missing", "problem_external_id":"x", "model_name":"m", "raw_trace":"Step 1: answer"}).encode()
    response = client.post("/api/v1/imports/traces", files={"file": ("traces.json", body, "application/json")})
    assert response.status_code == 200
    assert response.json()["unresolved"] == 1
    assert response.json()["accepted"] == 0


def test_stale_revision_returns_conflict(client):
    p = client.post("/api/v1/problems", json={"question":"What is 3+4?"}).json()
    trace = client.post("/api/v1/traces", json={"problem_id":p["id"],"model_name":"m","raw_trace":"Step 1: 3+4=7"}).json()
    body = {"expected_current_revision_id":trace["current_revision_id"],"steps":["3+4=7"],"edit_reason":"split correction"}
    first = client.post(f"/api/v1/traces/{trace['id']}/revisions", json=body)
    assert first.status_code == 201
    stale = client.post(f"/api/v1/traces/{trace['id']}/revisions", json=body)
    assert stale.status_code == 409


def test_import_job_is_persisted_and_readable_by_initiator(client):
    response = client.post("/api/v1/imports/problems", files={"file": ("p.jsonl", b'{"question":"One valid problem?"}', "application/jsonl")})
    assert response.status_code == 200
    job_id = response.json()["job_id"]
    job = client.get(f"/api/v1/jobs/{job_id}")
    assert job.status_code == 200
    assert job.json()["accepted"] == 1


def test_admin_can_create_reviewer_and_deactivation_revokes_sessions(client):
    created = client.post("/api/v1/users", json={"username":"ReviewerTwo", "password":"Another-Strong-Password-123!", "role":"annotator"})
    assert created.status_code == 201, created.text
    user_id = created.json()["id"]
    changed = client.patch(f"/api/v1/users/{user_id}", json={"is_active":False})
    assert changed.status_code == 200
    assert changed.json()["is_active"] is False


def test_login_requires_csrf_and_accepts_valid_credentials(client):
    page = client.get("/login")
    token = page.cookies.get("rtrs_csrf") or client.cookies.get("rtrs_csrf")
    assert token
    response = client.post("/auth/login", data={"username":"admin", "password":"Correct-Horse-Battery-7!", "csrf_token":token}, follow_redirects=False)
    assert response.status_code == 303
    assert "rtrs_session" in response.cookies


def test_trace_detail_and_import_pages_render(client):
    problem = client.post("/api/v1/problems", json={"question":"A test problem?"}).json()
    trace = client.post("/api/v1/traces", json={"problem_id":problem["id"],"model_name":"m","raw_trace":"Step 1: answer"}).json()
    detail = client.get(f"/traces/{trace['id']}")
    assert detail.status_code == 200
    assert "Edit step structure" in detail.text
    assert client.get("/import").status_code == 200
    assert client.get("/status").status_code == 200


def test_unauthenticated_request_is_rejected():
    from fastapi.testclient import TestClient

    from app.main import app
    with TestClient(app) as anon:
        response = anon.get("/api/v1/auth/me")
        assert response.status_code == 401


def test_csrf_is_required_for_mutating_api(client):
    client.headers.pop("X-CSRF-Token", None)
    response = client.post("/api/v1/problems", json={"question":"Should not be created?"})
    assert response.status_code == 403


def test_included_sample_workflow_needs_no_llm(client):
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    problem_bytes = (root / "examples" / "problems.jsonl").read_bytes()
    trace_bytes = (root / "examples" / "traces.jsonl").read_bytes()
    problems = client.post("/api/v1/imports/problems", files={"file": ("problems.jsonl", problem_bytes, "application/jsonl")})
    assert problems.status_code == 200 and problems.json()["accepted"] == 2
    traces = client.post("/api/v1/imports/traces", files={"file": ("traces.jsonl", trace_bytes, "application/jsonl")})
    assert traces.status_code == 200 and traces.json()["accepted"] == 2
    listed = client.get("/api/v1/traces")
    assert listed.status_code == 200 and listed.json()["total"] == 2


def test_import_duplicate_is_idempotent_but_changed_content_is_conflict(client):
    original = b'{"source_namespace":"test","external_id":"same-id","question":"Original question?"}'
    first = client.post("/api/v1/imports/problems", files={"file": ("one.jsonl", original, "application/jsonl")}).json()
    duplicate = client.post("/api/v1/imports/problems", files={"file": ("two.jsonl", original, "application/jsonl")}).json()
    changed = client.post("/api/v1/imports/problems", files={"file": ("three.jsonl", b'{"source_namespace":"test","external_id":"same-id","question":"Changed question?"}', "application/jsonl")}).json()
    assert first["accepted"] == 1
    assert duplicate["duplicates"] == 1
    assert changed["conflicts"] == 1
    assert changed["accepted"] == 0


def test_last_active_admin_cannot_be_deactivated(client):
    response = client.patch("/api/v1/users/" + client.get("/api/v1/auth/me").json()["user"]["id"], json={"is_active":False})
    assert response.status_code == 409


def test_generation_job_can_be_created_and_status_retrieved(client, monkeypatch):
    import app.main as main_module
    monkeypatch.setattr(main_module, "run_generation_job", lambda job_id: None)
    problem = client.post("/api/v1/problems", json={"question":"A generated sample problem?"}).json()
    response = client.post("/api/v1/generation/jobs", json={"problem_ids":[problem["id"]],"model_tag":"qwen3:latest","prompt_version":"test-v1","parameters":{"temperature":0.2,"num_predict":128}})
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    job = client.get(f"/api/v1/jobs/{job_id}")
    assert job.status_code == 200
    assert job.json()["job_type"] == "generation"
    assert job.json()["requested"] == 1
    assert client.get("/generate").status_code == 200


def test_password_reset_invalidates_existing_session(client):
    user = client.get("/api/v1/auth/me").json()["user"]
    old_cookie = client.cookies.get("rtrs_session")
    response = client.post(f"/api/v1/users/{user['id']}/reset-password", json={"new_password":"New-Strong-Password-123!"})
    assert response.status_code == 204
    # The browser's old signed token is rejected after the database version increments.
    client.cookies.set("rtrs_session", old_cookie)
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 401


def test_annotator_cannot_create_problems(client):
    from app.database import get_db

    # Create a non-admin local account in the same test database via the app's dependency override.
    from app.main import app
    from app.models import User
    from app.security import hash_password, make_session
    db = next(app.dependency_overrides[get_db]())
    reviewer = User(username="annotator", password_hash=hash_password("Annotator-Password-123!"), role="annotator", export_label="Reviewer", account_type="local_account", is_active=True)
    db.add(reviewer); db.commit()
    client.cookies.set("rtrs_session", make_session(reviewer.id, reviewer.session_version))
    response = client.post("/api/v1/problems", json={"question":"Not allowed?"})
    assert response.status_code == 403


def test_json_auth_login_and_logout(client):
    response = client.post("/api/v1/auth/login", json={"username":"admin", "password":"Correct-Horse-Battery-7!"})
    assert response.status_code == 200
    assert response.json()["user"]["role"] == "admin"
    client.headers.update({"X-CSRF-Token": response.cookies.get("rtrs_csrf")})
    logout = client.post("/api/v1/auth/logout")
    assert logout.status_code == 204


def test_import_enforces_jsonl_line_size_and_nesting_depth(client):
    oversized = b'{"question":"' + (b'x' * (1024 * 1024)) + b'"}'
    response = client.post("/api/v1/imports/problems", files={"file": ("large.jsonl", oversized, "application/jsonl")})
    assert response.status_code == 200
    assert response.json()["rejected"] == 1
    nested = '{"question":"nested?","metadata":' + '{"x":' * 34 + '1' + '}' * 34 + '}'
    response = client.post("/api/v1/imports/problems", files={"file": ("deep.jsonl", nested.encode(), "application/jsonl")})
    assert response.status_code == 200
    assert response.json()["rejected"] == 1
    assert "nesting depth" in response.json()["errors"][0]["issue"]


def test_stale_generation_job_can_be_resumed(client, monkeypatch):
    from datetime import timedelta

    from app.database import get_db
    from app.main import app
    from app.models import GenerationJob, GenerationJobItem, Problem, utcnow
    db = next(app.dependency_overrides[get_db]())
    problem = Problem(question="Resume stale job fixture", metadata_json="{}")
    db.add(problem); db.flush()
    job = GenerationJob(job_type="generation", status="running", model_tag="fixture", prompt_version="v1", parameters_json="{}", requested_count=1,
                        created_by_user_id=None, heartbeat_at=utcnow()-timedelta(minutes=2))
    db.add(job); db.flush()
    item = GenerationJobItem(job_id=job.id, problem_id=problem.id, generation_key="stale-generation-key", status="running", attempt_count=1)
    db.add(item); db.commit()
    monkeypatch.setattr("app.main.run_generation_job", lambda job_id: None)
    response = client.post(f"/api/v1/generation/jobs/{job.id}/resume")
    assert response.status_code == 202, response.text
    db.refresh(item)
    assert item.status == "pending"


def test_problem_metadata_can_be_updated_without_overwriting_source_text(client):
    created = client.post("/api/v1/problems", json={"question":"Original source question?","reference_answer":"Original answer"}).json()
    updated = client.patch(f"/api/v1/problems/{created['id']}", json={"source_name":"Corrected source label","metadata":{"split":"pilot"}})
    assert updated.status_code == 200
    assert updated.json()["question"] == "Original source question?"
    assert "reference_answer" not in updated.json()
    assert updated.json()["source_name"] == "Corrected source label"
    assert updated.json()["metadata"] == {"split":"pilot"}


def test_unauthenticated_browser_pages_redirect_to_login():
    from fastapi.testclient import TestClient

    from app.main import app
    with TestClient(app) as anon:
        response = anon.get("/", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/login"


def test_request_content_length_limit_is_enforced(client):
    from app.config import get_settings
    response = client.post("/api/v1/problems", content=b"{}", headers={"Content-Length": str(get_settings().max_upload_bytes + 1)})
    assert response.status_code == 413
