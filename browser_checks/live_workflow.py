"""Live acceptance checks. Run with pytest after installing the wheel. No HTTP mocks."""
import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing, contextmanager
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PYTHON = os.environ.get("RTRS_RUNTIME_PYTHON", sys.executable)
SERVER = """
from pathlib import Path
import threading, time, uvicorn, app
assert 'site-packages' in app.__file__
server = uvicorn.Server(uvicorn.Config('app.main:app', host='127.0.0.1', port=0))
thread = threading.Thread(target=server.run)
thread.start()
while not server.started:
    if not thread.is_alive():
        raise RuntimeError("Startup failed")
    time.sleep(.05)
Path("port").write_text(str(server.servers[0].sockets[0].getsockname()[1]))
while not Path("stop").exists():
    time.sleep(.1)
server.should_exit = True
thread.join(15)
assert not thread.is_alive()
"""


def query(db, sql):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        return conn.execute(sql).fetchall()


def run(home, *args, stdin=None, **env):
    return subprocess.run([PYTHON, "-I", *args], cwd=home, check=True, text=True,
                          input=stdin, env=dict(os.environ, **env), timeout=60)


@contextmanager
def instance(home, password, ttl=28800):
    home.mkdir()
    for file in ("alembic.ini", ".env.example"):
        shutil.copy(ROOT / file, home)
    shutil.copytree(ROOT / "alembic", home / "alembic")
    settings = (home / ".env.example").read_text(encoding="utf8")
    settings = settings.replace("replace-with-a-long-random-secret-before-use", secrets.token_hex(32))
    settings = settings.replace("review_studio.db", "fresh studio.sqlite").replace("28800", str(ttl))
    (home / ".env").write_text(settings, encoding="utf8")
    db = home / "data" / "fresh studio.sqlite"
    assert not db.exists()
    run(home, "-m", "alembic", "upgrade", "head")
    assert query(db, "select * from alembic_version") == [("d6e8f2a4b901",)]
    # Provide both interactive answers via stdin without passing credentials in argv.
    run(home, "-c", "import sys,io; sys.stdin=io.StringIO(sys.stdin.read()); "
        "from app.cli import main; main()", "bootstrap-admin", "--username", "admin",
        stdin=f"{password}\n{password}\n")
    with (home / "server.log").open("w") as log, subprocess.Popen(
        [PYTHON, "-I", "-c", SERVER], cwd=home, stdout=log, stderr=log
    ) as proc:
        try:
            for _ in range(400):
                if (home / "port").exists() and (home / "port").read_text():
                    break
                assert proc.poll() is None, (home / "server.log").read_text()[-900:]
                time.sleep(.1)
            base = "http://127.0.0.1:" + (home / "port").read_text()
            assert httpx.get(base + "/health/live", trust_env=False).json() == {"status": "ok"}
            assert httpx.get(base + "/health/ready", trust_env=False).json()["status"] == "ready"
            assert httpx.get(base + "/static/app.css", trust_env=False).status_code == 200
            yield base, db
        finally:
            (home / "stop").touch()
            if proc.wait(30) != 0:
                raise RuntimeError((home / "server.log").read_text()[-900:])


def test_session_timeout(tmp_path):
    pw = secrets.token_urlsafe(24)
    with instance(tmp_path / "expiry", pw, 2) as (url, _), httpx.Client(
        base_url=url, trust_env=False
    ) as client:
        client.get("/login")
        login = client.post("/api/v1/auth/login", json={"username": "admin", "password": pw},
                            headers={"X-CSRF-Token": client.cookies["rtrs_csrf"]})
        assert login.status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 200
        time.sleep(3.1)
        assert client.get("/api/v1/auth/me").status_code == 401


def api(page, path, data=None, method=None, status=None, upload=None):
    token = next((c["value"] for c in page.context.cookies() if c["name"] == "rtrs_csrf"), "")
    kwargs = {}
    if upload is not None:
        kwargs["multipart"] = {"file": {"name": "test.jsonl", "mimeType": "application/jsonl",
                                        "buffer": upload}}
    elif data is not None:
        kwargs["data"] = data
    r = page.request.fetch("/api/v1/" + path, method=method or ("POST" if kwargs else "GET"),
                           headers={"X-CSRF-Token": token}, **kwargs)
    assert r.status == status if status else r.ok, (path, r.status, r.text()[:300])
    if r.ok and r.status != 204:
        return r.json()


def login(browser, base, name, pw, errors, mobile=False):
    page = browser.new_page(base_url=base, viewport={"width": 390, "height": 844} if mobile
                            else {"width": 1440, "height": 950})
    page.set_default_timeout(10000)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append((m.text,m.location)) if m.type == "error" else None)
    page.on("requestfailed", lambda r: errors.append((r.url, r.failure)))
    page.on("response", lambda r: errors.append((r.url, r.status)) if r.status >= 400 else None)
    page.goto("/login")
    page.fill("[name=username]", name)
    page.fill("[name=password]", pw)
    page.click("button")
    expect(page.locator("h1")).to_have_text("Review dashboard")
    return page


def upload_form(page, kind, file):
    page.set_input_files(f"#{kind}-form input", file)
    page.click(f"#{kind}-form button")
    expect(page.locator(f"#{kind}-form button")).to_be_enabled()
    result = page.inner_text(f"#{kind}-result")
    assert result.startswith("{"), (kind, result)
    return json.loads(result)


def submit(page):
    page.keyboard.press("Control+Enter")
    expect(page.locator("#submit-dialog")).to_be_visible()
    page.click("#confirm-submit")
    expect(page.locator("#save-state")).to_contain_text("Submitted")
    expect(page.locator("#submit-annotation")).to_be_disabled()


def check_width(page):
    width = page.evaluate("document.documentElement.scrollWidth")
    print("layout", page.url.split("/")[-1][:12], width, page.viewport_size["width"])
    assert width <= page.viewport_size["width"], page.evaluate(
        "Array.from(document.querySelectorAll('body *')).filter(e=>e.getBoundingClientRect().right>"
        "innerWidth && !e.closest('.table-wrap')).slice(0,6).map(e=>[e.tagName,e.className])")


def compare_rows(source, target, tables):
    assert query(target, "PRAGMA integrity_check") == [("ok",)]
    assert query(target, "PRAGMA foreign_key_check") == []
    for table in tables:
        sql = f"select * from {table} order by id"
        left, right = query(source, sql), query(target, sql)
        assert left == right, (table, len(left), len(right), [
            column[1] for column in query(source, f"pragma table_info({table})")
            if any(a[column[0]] != b[column[0]] for a, b in zip(left, right))
        ])


def test_live_workflow(tmp_path):
    pw = secrets.token_urlsafe(24)
    home = tmp_path / "Studio A"
    errors = []
    with instance(home, pw) as (base, db), sync_playwright() as driver:
        chromium = driver.chromium.launch(channel="chrome")
        print("Chrome", chromium.version)
        admin = login(chromium, base, "admin", pw, errors)
        check_width(admin)
        users = {}
        for name, role in [("first", "annotator"), ("second", "annotator"),
                           ("judge", "adjudicator"), ("spare", "annotator")]:
            users[name] = api(admin, "users", {"username": name, "password": pw, "role": role})["id"]
        spare = login(chromium, base, "spare", pw, errors)
        target = "users/" + users["spare"]
        new_pw = secrets.token_urlsafe(24)
        api(admin, target + "/reset-password", {"new_password": new_pw}, status=204)
        api(spare, "auth/me", status=401)
        spare = login(chromium, base, "spare", new_pw, errors)
        api(admin, target, {"is_active": False}, method="PATCH")
        api(spare, "auth/me", status=401)
        api(spare, "auth/login", {"username": "spare", "password": new_pw}, status=401)
        print("accounts, session revocation and inactive login passed")
        admin.click('nav a[href="/import"]')
        for kind in ["problem", "trace"]:
            sample = ROOT / "examples" / f"{kind}s.jsonl"
            assert upload_form(admin, kind, sample)["accepted"] == 2
            assert upload_form(admin, kind, sample)["duplicates"] == 2
        assert api(admin, "imports/problems", upload=b"not-json\n")["rejected"] == 1
        prob = api(admin, "problems", {"question": "What is 7 minus 2, then add 1?",
                                      "reference_answer": "Answer fixture six"})
        trace = api(admin, "traces", {"problem_id": prob["id"], "model_name": "verification",
                                      "raw_trace": "Step 1: 7 - 2 = 5\nStep 2: 5 + 1 = 7"})
        assert len(trace["steps"]) == 2
        trace_id = trace["id"]
        admin.goto("/traces/" + trace_id)
        lines = ["7 - 2 = 5", "5 + 1 = 7", "−3 + 1 = −2", "(2 + 3)^2 = 25", "1/0 = 0",
                 "1 m = 100 cm", "2 kg = 20 g", "sqrt(9) = 3", "<<2+2=5>>5"]
        admin.fill("#steps-input", "\n\n".join(lines))
        admin.fill("#edit-reason", "Exercise immutable revision")
        with admin.expect_navigation():
            admin.click("#revision-form button")
        rev = admin.input_value("#expected-revision")
        assert rev != trace["current_revision_id"]
        assert len(api(admin, f"traces/{trace_id}/revisions")["items"]) == 2
        assert len(api(admin, "revisions/" + trace["current_revision_id"] + "/steps")["items"]) == 2
        path = f"revisions/{rev}/"
        steps = api(admin, path + "steps")["items"]
        assert [s["content"] for s in steps] == lines
        admin.goto("/review-admin")
        row = admin.locator(f'[data-revision-id="{rev}"]')
        row.locator(".reviewer-one").select_option(users["first"])
        row.locator(".reviewer-two").select_option(users["second"])
        row.locator("button").click()
        expect(row.locator(".assignment-status")).to_contain_text("Assigned.")
        api(admin, "settings/project", {"candidate_reviewer_user_id": users["first"]}, method="PATCH")
        print("uploads, import validation, revision and reviewer assignment passed")
        a = login(chromium, base, "first", pw, errors, True)
        b = login(chromium, base, "second", pw, errors)
        for page in [a, b]:
            check_width(page)
            api(page, "users", status=403)
            api(page, path + "review-pair", status=403)
            page.click('nav a[href="/annotation-queue"]')
            page.click(f'a[href="/annotate/{rev}"]')
            expect(page.locator(".annotation-step")).to_have_count(len(lines))
            assert "Answer fixture six" not in page.content()
            check_width(page)
        a.click("#reference-answer-details summary")
        expect(a.locator("#reference-answer-content")).to_have_text("Answer fixture six")
        a.locator(".annotation-step").first.click()
        a.keyboard.press("ArrowDown")
        expect(a.locator("#selected-step")).to_have_value(steps[1]["id"])
        for key, category in [(2, "unit"), (3, "logic"), (4, "misread"), (1, "arithmetic")]:
            a.keyboard.press(str(key))
            expect(a.locator(f'input[value="{category}"]')).to_be_checked()
        a.fill("#review-note", "private fixture A")
        a.click('nav a[href="/guide"]')
        expect(a.locator("#unsaved-dialog")).to_be_visible()
        a.click("#nav-stay")
        a.keyboard.press("Control+s")
        expect(a.locator("#save-state")).to_contain_text("Draft saved")
        a.reload()
        expect(a.locator("#review-note")).to_have_value("private fixture A")
        before = api(a, path + "annotation-workspace")["annotation"]
        history_path = "annotations/" + before["id"] + "/history"
        api(b, history_path, status=403)
        assert api(b, path + "annotation-workspace")["annotation"] is None
        assert api(a, "annotations/" + before["id"] + "/history")["items"][0]["status"] == "draft"
        a.click("#run-checker")
        expect(a.locator("#checker-state")).to_contain_text("saved")
        rows = api(a, path + "checker-results")["results"]
        for index, expected in enumerate(["clear", "flagged", "clear", "clear", "inconclusive",
                                          "clear", "flagged", "inconclusive", "flagged"]):
            kind = "unit" if index in (5, 6) else "arithmetic"
            observed = [r["status"] for r in rows
                        if r["step_id"] == steps[index]["id"] and r["checker_type"] == kind]
            assert observed == [expected], (lines[index], observed)
        assert api(a, path + "annotation-workspace")["annotation"] == before
        assert len(api(a, history_path)["items"]) == 1
        submit(a)
        a.fill("#review-note", "private fixture A updated")
        expect(a.locator("#submit-annotation")).to_be_enabled()
        submit(a)
        assert [r["status"] for r in api(a, history_path)["items"]] == [
            "draft", "submitted", "draft", "submitted"]
        b.reload()
        assert "private fixture" not in b.content()
        assert api(b, path + "annotation-workspace")["annotation"] is None
        b.keyboard.press("n")
        expect(b.locator("#selected-step")).to_be_disabled()
        submit(b)
        assert api(a, path + "annotation-workspace")["annotation"]["outcome"] == "wrong_step"
        print("checker, draft privacy, shortcuts, independent submissions and history passed")
        judge = login(chromium, base, "judge", pw, errors)
        judge.click('nav a[href="/agreement"]')
        stats = api(judge, "agreement")
        assert stats["first_step"]["denominator"] == 1 and stats["first_step"]["exact_agreement"] == 0
        judge.click(f'a[href="/adjudication/{rev}"]')
        expect(judge.locator(".reviewer-submission")).to_have_count(2)
        judge.select_option("#resolution-step", steps[1]["id"])
        judge.select_option("#resolution-category", "arithmetic")
        judge.fill("#resolution-rationale", "Fixture arithmetic mismatch")
        judge.click("#save-resolution")
        expect(judge.locator("#resolution-status")).to_contain_text("revision 1 saved")
        judge.fill("#resolution-change-reason", "Clarify explanation")
        judge.fill("#resolution-rationale", "The sum is six.")
        judge.click("#save-resolution")
        expect(judge.locator("#resolution-history article")).to_have_count(2)
        assert len(api(judge, path + "resolution/history")["items"]) == 2
        dashboard = api(admin, "analytics/dashboard")
        for table in ["problems", "traces"]:
            assert dashboard["totals"][table] == query(db, f"select count(*) from {table}")[0][0] == 3
        assert query(db, "select count(distinct annotator_user_id) from review_assignments "
                         "where status='submitted'") == [(2,)]
        assert [(r["assigned"], r["submitted"]) for r in dashboard["reviewer_progress"]] == [(1, 1)] * 2
        assert query(db, "select t.model_name, r.final_error_type from resolutions r "
                         "join trace_revisions v on r.trace_revision_id=v.id "
                         "join traces t on t.id=v.trace_id") == [("verification", "arithmetic")]
        assert dashboard["labels_by_model"][0]["arithmetic"] == 1
        assert dashboard["labels_by_model"][0]["model"] == "verification"
        assert dashboard["agreement"]["first_step"] == stats["first_step"]
        assert query(db, "select distinct outcome from annotations order by outcome") == [
            ("no_error",), ("wrong_step",)]
        assert query(db, "select s.step_number, c.status from checker_results c join trace_steps s "
                         "on c.step_id=s.id where c.checker_type='arithmetic' and s.step_number<=2 "
                         "order by s.step_number") == [(1, "clear"), (2, "flagged")]
        for cohort in ("candidate", "consensus"):
            metric = dashboard["checker"][cohort]["by_type"]["arithmetic"]
            assert metric["precision"] == metric["recall"] == 1
            assert metric["true_negative"] == metric["true_positive"] == 1
        admin.goto("/")
        expect(admin.locator(".stats strong")).to_have_text(["3", "3", "1", "1"])
        expect(admin.locator("body")).to_contain_text("verification")
        print("adjudication and database reconciliation passed")
        dataset = tmp_path / "release.jsonl"
        admin.goto("/import")
        with admin.expect_download() as download:
            admin.click('a[href="/api/v1/datasets/export"]')
        assert download.value.failure() is None
        download.value.save_as(dataset)
        manifest_raw, body = dataset.read_bytes().split(b"\n", 1)
        manifest = json.loads(manifest_raw)
        digest = hashlib.sha256(body).hexdigest()
        assert manifest["content_sha256"] == digest
        assert manifest["dataset_version"] == "1.0.0+sha256." + digest[:12]
        assert manifest["record_count"] == len(body.splitlines())
        tables = ("problems", "traces", "trace_revisions", "trace_steps", "annotations",
                  "annotation_revisions", "review_assignments", "resolutions", "resolution_revisions",
                  "checker_runs", "checker_results", "project_settings")
        with instance(tmp_path / "Studio B", secrets_b := secrets.token_urlsafe(24)) as (dest, second):
            receiver = login(chromium, dest, "admin", secrets_b, errors)
            receiver.goto("/import")
            assert upload_form(receiver, "dataset", dataset)["status"] == "imported"
            expect(receiver.locator("#release-list a")).to_have_count(1)
            with receiver.expect_download() as archived:
                receiver.click("#release-list a")
            assert archived.value.failure() is None
            assert archived.value.path().read_bytes() == dataset.read_bytes()
            assert upload_form(receiver, "dataset", dataset)["status"] == "duplicate"
            compare_rows(db, second, tables)
            for kind in ["problems", "traces"]:
                original = (ROOT / "examples" / (kind + ".jsonl")).read_bytes()
                assert api(receiver, "imports/" + kind, upload=original)["duplicates"] == 2
            assert query(second, "select count(*) from users where is_active=1") == [(1,)]
            manifest["content_sha256"] = "0" * 64
            api(receiver, "datasets/import", upload=json.dumps(manifest).encode() + b"\n" + body,
                status=422)
            changed = body.replace(b'"model_name":"verification"', b'"model_name":"conflicting"')
            assert changed != body
            checksum = hashlib.sha256(changed).hexdigest()
            manifest.update(release_id=secrets.token_hex(16), content_sha256=checksum,
                            dataset_version="1.0.0+sha256." + checksum[:12])
            api(receiver, "datasets/import", upload=json.dumps(manifest).encode() + b"\n" + changed,
                status=409)
            assert query(second, "select count(*) from dataset_releases") == [(1,)]
            compare_rows(db, second, tables)
            print("dataset checksum, archive, duplicate, conflict and rollback passed")
        backup = tmp_path / "verified copy.sqlite"
        run(home, "-m", "app.cli", "backup", "--output", str(backup))
        run(home, "-m", "app.cli", "verify-backup", "--file", str(backup))
        run(home, "-m", "app.cli", "restore", "--file", str(backup),
            DATABASE_URL="sqlite:///./restored.sqlite")
        compare_rows(db, home / "restored.sqlite", tables + ("users", "import_export_jobs"))
        admin.click('form[action="/auth/logout"] button')
        expect(admin.locator("h1")).to_have_text("Sign in to your workspace")
        api(admin, "auth/me", status=401)
        chromium.close()
        print("Browser errors", errors)
        assert not errors, errors
        print("backup, restore, logout, console and network checks passed")

