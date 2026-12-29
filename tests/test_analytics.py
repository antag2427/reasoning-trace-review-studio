from app.security import make_session


def _as(client, user_id):
    client.cookies.set("rtrs_session", make_session(user_id, 1))


def _submit(client, revision_id, user, step_id, category, suffix):
    _as(client, user["id"])
    saved = client.put(f"/api/v1/revisions/{revision_id}/my-annotation", json={
        "outcome": "wrong_step", "first_wrong_step_id": step_id,
        "error_category": category, "expected_version": None,
        "idempotency_key": f"analytics-draft-{suffix}"})
    assert saved.status_code == 200, saved.text
    submitted = client.post(f"/api/v1/revisions/{revision_id}/my-annotation/submit", json={
        "expected_version": 1, "idempotency_key": f"analytics-submit-{suffix}"})
    assert submitted.status_code == 200, submitted.text
    return submitted.json()


def test_checker_metrics_are_unavailable_without_adjudicated_labels(client):
    response = client.get("/api/v1/analytics/dashboard")
    assert response.status_code == 200
    checker = response.json()["checker"]
    assert checker["candidate"]["evaluated_revisions"] == 0
    assert checker["consensus"]["evaluated_revisions"] == 0
    assert checker["consensus"]["by_type"]["arithmetic"]["precision"] is None
    assert checker["consensus"]["by_type"]["arithmetic"]["recall"] is None


def test_dashboard_uses_adjudicated_labels_and_exact_step_checker_flags(client):
    admin = client.get("/api/v1/auth/me").json()["user"]
    problem = client.post("/api/v1/problems", json={"question": "What is 12 times 4?", "reference_answer": "48"}).json()
    trace = client.post("/api/v1/traces", json={"problem_id": problem["id"], "model_name": "analytics-model",
        "raw_trace": "Step 1: 12 * 4 = 50\nStep 2: The answer is 50."}).json()
    revision_id = trace["current_revision_id"]
    users = []
    for username in ("analytics-reviewer-a", "analytics-reviewer-b"):
        result = client.post("/api/v1/users", json={"username": username,
            "password": "Strong-Analytics-Password-1!", "role": "annotator"})
        assert result.status_code == 201, result.text
        users.append(result.json())
    adjudicator = client.post("/api/v1/users", json={"username": "analytics-adjudicator",
        "password": "Strong-Analytics-Password-2!", "role": "adjudicator"}).json()
    assigned = client.post(f"/api/v1/revisions/{revision_id}/review-assignments",
        json={"reviewer_user_ids": [users[0]["id"], users[1]["id"]]})
    assert assigned.status_code == 201, assigned.text
    _as(client, users[0]["id"])
    workspace = client.get(f"/api/v1/revisions/{revision_id}/annotation-workspace").json()
    step_id = workspace["steps"][0]["id"]
    checker = client.post(f"/api/v1/revisions/{revision_id}/checker-runs")
    assert checker.status_code == 200, checker.text
    assert any(x["checker_type"] == "arithmetic" and x["status"] == "flagged" and x["step_id"] == step_id
               for x in checker.json()["results"])
    _submit(client, revision_id, users[0], step_id, "arithmetic", "a")
    _submit(client, revision_id, users[1], step_id, "logic", "b")
    _as(client, adjudicator["id"])
    resolution = client.post(f"/api/v1/revisions/{revision_id}/resolution", json={
        "outcome": "wrong_step", "first_wrong_step_id": step_id,
        "error_category": "arithmetic", "rationale": "The first step contains an incorrect multiplication result."})
    assert resolution.status_code == 200, resolution.text
    # Candidate designation is explicit and admin-controlled; it is not inferred.
    _as(client, admin["id"])
    settings = client.patch("/api/v1/settings/project", json={"candidate_reviewer_user_id": users[0]["id"]})
    assert settings.status_code == 200, settings.text
    assert settings.json()["candidate_reviewer"]["id"] == users[0]["id"]
    report = client.get("/api/v1/analytics/dashboard")
    assert report.status_code == 200, report.text
    data = report.json()
    assert "pairs" not in data["agreement"]  # Dashboard must not leak blind peer labels.
    assert data["totals"]["adjudicated_revisions"] == 1
    assert data["labels_by_model"][0]["model"] == "analytics-model"
    assert data["labels_by_model"][0]["arithmetic"] == 1
    assert data["checker"]["candidate_reviewer"]["id"] == users[0]["id"]
    candidate_metric = data["checker"]["candidate"]["by_type"]["arithmetic"]
    assert candidate_metric["true_positive"] == 1 and candidate_metric["recall"] == 1.0
    arithmetic = data["checker"]["consensus"]["by_type"]["arithmetic"]
    assert arithmetic["true_positive"] == 1 and arithmetic["false_positive"] == 0
    assert arithmetic["false_negative"] == 0 and arithmetic["precision"] == 1.0 and arithmetic["recall"] == 1.0
    unit = data["checker"]["consensus"]["by_type"]["unit"]
    assert unit["true_negative"] >= 1 and unit["support"] == 0
    _as(client, adjudicator["id"])
    page = client.get("/")
    assert page.status_code == 200
    assert "Checker performance" in page.text and "analytics-model" in page.text
    assert "Low sample size" in page.text


def test_checker_metrics_exclude_steps_after_first_wrong_step(client):
    problem = client.post("/api/v1/problems", json={"question": "Three calculations", "reference_answer": ""}).json()
    trace = client.post("/api/v1/traces", json={"problem_id": problem["id"], "model_name": "step-boundary-model",
        "raw_trace": "Step 1: 2 + 2 = 4\nStep 2: 3 * 3 = 8\nStep 3: 4 * 4 = 20"}).json()
    revision_id = trace["current_revision_id"]
    users = []
    for username in ("step-boundary-a", "step-boundary-b"):
        users.append(client.post("/api/v1/users", json={"username": username,
            "password": "Strong-Step-Boundary-Password-1!", "role": "annotator"}).json())
    assigned = client.post(f"/api/v1/revisions/{revision_id}/review-assignments",
        json={"reviewer_user_ids": [users[0]["id"], users[1]["id"]]})
    assert assigned.status_code == 201
    _as(client, users[0]["id"])
    steps = client.get(f"/api/v1/revisions/{revision_id}/annotation-workspace").json()["steps"]
    first_wrong = steps[1]["id"]
    checker = client.post(f"/api/v1/revisions/{revision_id}/checker-runs")
    assert checker.status_code == 200
    _submit(client, revision_id, users[0], first_wrong, "arithmetic", "step-a")
    _submit(client, revision_id, users[1], first_wrong, "arithmetic", "step-b")
    report = client.get("/api/v1/analytics/dashboard").json()["checker"]["consensus"]
    assert report["eligible_revisions"] == 1
    assert report["evaluated_revisions"] == 1
    assert report["excluded_downstream_steps"] == 1
    assert report["by_type"]["arithmetic"]["true_positive"] == 1
    assert report["by_type"]["arithmetic"]["true_negative"] == 1
    assert report["by_type"]["arithmetic"]["false_positive"] == 0
    assert report["by_type"]["arithmetic"]["false_negative"] == 0


def test_candidate_reviewer_settings_reject_invalid_accounts_and_non_admin(client):
    admin = client.get("/api/v1/auth/me").json()["user"]
    denied_user = client.post("/api/v1/users", json={"username": "settings-adjudicator",
        "password": "Strong-Settings-Password-1!", "role": "adjudicator"}).json()
    _as(client, denied_user["id"])
    assert client.patch("/api/v1/settings/project", json={"candidate_reviewer_user_id": admin["id"]}).status_code == 403
    _as(client, admin["id"])
    invalid = client.patch("/api/v1/settings/project", json={"candidate_reviewer_user_id": "missing-user"})
    assert invalid.status_code == 422
    cleared = client.patch("/api/v1/settings/project", json={"candidate_reviewer_user_id": None})
    assert cleared.status_code == 200 and cleared.json()["candidate_reviewer"] is None
    page = client.get("/settings/project")
    assert page.status_code == 200 and "Candidate reviewer" in page.text


def test_no_error_steps_are_negative_and_inconclusive_units_are_excluded(client):
    problem = client.post("/api/v1/problems", json={"question": "Compare two units", "reference_answer": ""}).json()
    trace = client.post("/api/v1/traces", json={"problem_id": problem["id"], "model_name": "no-error-model",
        "raw_trace": "Step 1: 2 furlongs = 4 miles"}).json()
    revision_id = trace["current_revision_id"]
    reviewers = []
    for username in ("no-error-reviewer-a", "no-error-reviewer-b"):
        reviewers.append(client.post("/api/v1/users", json={"username": username,
            "password": "Strong-No-Error-Password-1!", "role": "annotator"}).json())
    assigned = client.post(f"/api/v1/revisions/{revision_id}/review-assignments",
        json={"reviewer_user_ids": [reviewers[0]["id"], reviewers[1]["id"]]})
    assert assigned.status_code == 201
    _as(client, reviewers[0]["id"])
    checker = client.post(f"/api/v1/revisions/{revision_id}/checker-runs")
    assert checker.status_code == 200
    for reviewer in reviewers:
        _as(client, reviewer["id"])
        saved = client.put(f"/api/v1/revisions/{revision_id}/my-annotation", json={
            "outcome": "no_error", "expected_version": None,
            "idempotency_key": f"no-error-draft-{reviewer['id']}"})
        assert saved.status_code == 200, saved.text
        submitted = client.post(f"/api/v1/revisions/{revision_id}/my-annotation/submit", json={
            "expected_version": 1, "idempotency_key": f"no-error-submit-{reviewer['id']}"})
        assert submitted.status_code == 200, submitted.text
    report = client.get("/api/v1/analytics/dashboard").json()["checker"]["consensus"]
    assert report["evaluated_revisions"] == 1
    assert report["by_type"]["arithmetic"]["true_negative"] == 1
    assert report["by_type"]["unit"]["true_negative"] == 0
    assert report["excluded_inconclusive_step_type_observations"] == 1
    assert report["by_type"]["unit"]["precision"] is None
    assert report["by_type"]["unit"]["recall"] is None

def test_checker_metrics_zero_f1_with_missed_error(client):
    problem = client.post("/api/v1/problems", json={"question": "Three calculations", "reference_answer": ""}).json()
    trace = client.post("/api/v1/traces", json={"problem_id": problem["id"], "model_name": "step-boundary-model",
        "raw_trace": "Step 1: 2 + 2 = 5\nStep 2: 3 + 3 = 6\nStep 3: 4 * 4 = 20"}).json()
    revision_id = trace["current_revision_id"]
    users = []
    for username in ("step-boundary-a", "step-boundary-b"):
        users.append(client.post("/api/v1/users", json={"username": username,
            "password": "Strong-Step-Boundary-Password-1!", "role": "annotator"}).json())
    assigned = client.post(f"/api/v1/revisions/{revision_id}/review-assignments",
        json={"reviewer_user_ids": [users[0]["id"], users[1]["id"]]})
    assert assigned.status_code == 201
    _as(client, users[0]["id"])
    steps = client.get(f"/api/v1/revisions/{revision_id}/annotation-workspace").json()["steps"]
    first_wrong = steps[1]["id"]
    checker = client.post(f"/api/v1/revisions/{revision_id}/checker-runs")
    assert checker.status_code == 200
    _submit(client, revision_id, users[0], first_wrong, "arithmetic", "step-a")
    _submit(client, revision_id, users[1], first_wrong, "arithmetic", "step-b")
    report = client.get("/api/v1/analytics/dashboard").json()["checker"]["consensus"]
    assert report["eligible_revisions"] == 1
    assert report["evaluated_revisions"] == 1
    assert report["excluded_downstream_steps"] == 1
    assert report["by_type"]["arithmetic"]["f1"] == 0.0
