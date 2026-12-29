import json
import logging
import time
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, joinedload
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.analytics_service import dashboard_analytics, set_candidate_reviewer
from app.analytics_service import project_settings as get_project_settings
from app.annotation_service import (
    AnnotationConflict,
    AnnotationForbidden,
    AnnotationInvalid,
    AnnotationNotFound,
    save_draft,
    submit_annotation,
    workspace_data,
)
from app.body_limit import RequestBodyLimitMiddleware
from app.checker_service import (
    latest_results,
    run_checker,
)
from app.config import get_settings
from app.database import get_db
from app.dataset_service import (
    DatasetConflictError,
    DatasetFormatError,
    build_archived_release_jsonl,
    build_dataset_jsonl,
    import_dataset_release,
    list_dataset_releases,
)
from app.dependencies import (
    adjudicator_user,
    admin_user,
    annotation_user,
    current_user,
    require_csrf,
)
from app.generation_service import create_generation_job, run_generation_job
from app.importer import import_problems, import_traces
from app.logging_config import configure_logging
from app.models import (
    Annotation,
    AnnotationRevision,
    GenerationJob,
    GenerationJobItem,
    ImportJob,
    Problem,
    Resolution,
    ResolutionRevision,
    ReviewAssignment,
    Trace,
    TraceRevision,
    TraceStep,
    User,
    utcnow,
)
from app.review_service import (
    ReviewConflict,
    ReviewForbidden,
    ReviewInvalid,
    ReviewNotFound,
    agreement_report,
    assign_reviewers,
    assignment_queue,
    cancel_assignment,
    create_or_update_resolution,
    resolution_is_stale,
    review_pair_data,
)
from app.schemas import (
    AnnotationDraftInput,
    AnnotationSubmitInput,
    GenerationJobCreate,
    LoginRequest,
    PasswordReset,
    ProblemCreate,
    ProblemUpdate,
    ResolutionInput,
    ReviewAssignmentInput,
    RevisionCreate,
    TraceCreate,
    UserCreate,
    UserUpdate,
)
from app.security import (
    _DUMMY_PASSWORD_HASH,
    LoginRateLimiter,
    hash_password,
    login_rate_key,
    make_session,
    new_csrf_token,
    verify_password,
)
from app.services import ConflictError, NotFoundError, create_problem, create_revision, create_trace

_ADJUDICATOR_USER_DEPENDENCY = Depends(adjudicator_user)
_ADMIN_USER_DEPENDENCY = Depends(admin_user)
_ANNOTATION_USER_DEPENDENCY = Depends(annotation_user)
_CURRENT_USER_DEPENDENCY = Depends(current_user)
_GET_DB_DEPENDENCY = Depends(get_db)
_REQUIRE_CSRF_DEPENDENCY = Depends(require_csrf)
_UPLOAD_FILE = File(...)

settings = get_settings()
configure_logging(settings.log_level)
logger = logging.getLogger("rtrs")
login_limiter = LoginRateLimiter(settings.login_max_attempts, settings.login_window_seconds)
login_ip_limiter = LoginRateLimiter(settings.login_max_attempts * 4, settings.login_window_seconds)
app = FastAPI(title="Reasoning Trace Review Studio", version=settings.app_version,
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None if settings.is_production else "/redoc",
    openapi_url=None if settings.is_production else "/openapi.json")
if settings.is_production:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_hosts)
app.add_middleware(RequestBodyLimitMiddleware, max_bytes=settings.max_upload_bytes)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


@app.middleware("http")
async def request_guard_and_page_redirect(request: Request, call_next):
    request_id = str(uuid4())
    request.state.request_id = request_id
    started = time.perf_counter()
    content_length = request.headers.get("content-length")
    early_response = None
    if content_length:
        try:
            if int(content_length) > get_settings().max_upload_bytes:
                early_response = JSONResponse({"detail": "Request body exceeds the configured size limit."}, status_code=413)
        except ValueError:
            early_response = JSONResponse({"detail": "Invalid Content-Length header."}, status_code=400)
    if early_response is not None:
        response = early_response
    else:
        response = await call_next(request)
    if response.status_code == 401 and not request.url.path.startswith(("/api/", "/health/", "/login", "/auth/login", "/static/")):
        response = RedirectResponse("/login", status_code=303)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = ("default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; "
        "form-action 'self'; frame-ancestors 'none'")
    response.headers["Cache-Control"] = "no-store"
    if get_settings().is_production:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    logger.info("http_request", extra={"event": "http_request", "request_id": request_id,
        "method": request.method, "path": request.url.path, "status_code": response.status_code,
        "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
    return response


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None: value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _aware_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _set_session(response, user: User):
    response.set_cookie("rtrs_session", make_session(user.id, user.session_version), httponly=True,
        secure=settings.session_https_only, samesite="lax", max_age=settings.session_max_age_seconds, path="/")
    response.set_cookie("rtrs_csrf", new_csrf_token(), httponly=False,
        secure=settings.session_https_only, samesite="lax", max_age=settings.session_max_age_seconds, path="/")


def _clear_session(response):
    response.delete_cookie("rtrs_session", path="/")
    response.delete_cookie("rtrs_csrf", path="/")


def _problem_dict(p: Problem):
    return {"id": p.id, "source_namespace": p.source_namespace, "external_id": p.external_id,
        "question": p.question, "source_name": p.source_name,
        "source_license": p.source_license, "source_revision": p.source_revision,
        "metadata": json.loads(p.metadata_json), "created_at": _iso_utc(p.created_at)}


def _trace_dict(t: Trace, include_steps=True):
    revision = next((r for r in t.revisions if r.id == t.current_revision_id), None)
    result = {"id": t.id, "problem_id": t.problem_id, "model_name": t.model_name,
        "model_version": t.model_version, "generation_source": t.generation_source,
        "original_trace_text": t.original_trace_text, "current_revision_id": t.current_revision_id,
        "current_revision_number": revision.revision_number if revision else None,
        "created_at": _iso_utc(t.created_at)}
    if include_steps and revision:
        result["steps"] = [{"id": s.id, "step_number": s.step_number, "content": s.content} for s in revision.steps]
        result["splitter_version"] = revision.splitter_version
    return result


@app.get("/health/live")
def health_live(): return {"status": "ok"}


@app.get("/health/ready")
def health_ready(db: Session = _GET_DB_DEPENDENCY):
    try:
        db.execute(text("SELECT 1"))
        return {"status": "ready", "database": "ok"}
    except Exception as exc:
        logger.exception("Database readiness check failed", extra={"event": "database_readiness_error",
            "exception_type": type(exc).__name__})
        return JSONResponse(status_code=503, content={"status": "not_ready", "database": "unavailable"})


@app.get("/", response_class=HTMLResponse)
def home(request: Request, user: User = _CURRENT_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    counts = {"problems": db.scalar(select(func.count()).select_from(Problem)) or 0,
              "traces": db.scalar(select(func.count()).select_from(Trace)) or 0,
              "users": db.scalar(select(func.count()).select_from(User).where(User.account_type == "local_account")) or 0}
    traces = db.scalars(select(Trace).options(joinedload(Trace.revisions).joinedload(TraceRevision.steps)).order_by(Trace.created_at.desc()).limit(20)).unique().all()
    analytics = dashboard_analytics(db)
    return templates.TemplateResponse(request, "dashboard.html", {"user": user, "counts": counts, "traces": [_trace_dict(t) for t in traces], "analytics": analytics})


@app.get("/traces/{trace_id}", response_class=HTMLResponse)
def trace_detail_page(trace_id: str, request: Request, user: User = _CURRENT_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    trace = db.scalar(select(Trace).options(joinedload(Trace.revisions).joinedload(TraceRevision.steps)).where(Trace.id == trace_id))
    if not trace: raise HTTPException(404, "Trace not found.")
    revision = next((r for r in trace.revisions if r.id == trace.current_revision_id), None)
    if not revision: raise HTTPException(409, "Trace has no current revision.")
    return templates.TemplateResponse(request, "trace_detail.html", {"user": user, "trace": trace, "problem": trace.problem, "revision": revision})


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    token = new_csrf_token()
    response = templates.TemplateResponse(request, "login.html", {"error": None, "csrf_token": token})
    response.set_cookie("rtrs_csrf", token, httponly=False, secure=settings.session_https_only, samesite="lax", path="/")
    return response


@app.post("/auth/login")
def login(request: Request, username: str = Form(...), password: str = Form(...), csrf_token: str = Form(...), db: Session = _GET_DB_DEPENDENCY):
    csrf_cookie = request.cookies.get("rtrs_csrf", "")
    if not csrf_cookie or not __import__("hmac").compare_digest(csrf_cookie, csrf_token):
        raise HTTPException(403, "CSRF validation failed.")
    normalised = username.strip().lower()
    client_host = request.client.host if request.client else None
    rate_key = login_rate_key(client_host, normalised)
    ip_key = login_rate_key(client_host, "*")
    retry_after = max(login_limiter.retry_after(rate_key), login_ip_limiter.retry_after(ip_key))
    if retry_after:
        response = templates.TemplateResponse(request, "login.html", {"error": "Too many failed attempts. Try again later.", "csrf_token": csrf_cookie}, status_code=429)
        response.headers["Retry-After"] = str(retry_after)
        return response
    user = db.scalar(select(User).where(func.lower(User.username) == normalised))
    eligible = bool(user and user.is_active and user.account_type == "local_account")
    password_ok = verify_password(password, user.password_hash if eligible else _DUMMY_PASSWORD_HASH)
    if not eligible or not password_ok:
        login_limiter.record_failure(rate_key)
        login_ip_limiter.record_failure(ip_key)
        return templates.TemplateResponse(request, "login.html", {"error": "Invalid username or password.", "csrf_token": csrf_cookie}, status_code=401)
    login_limiter.record_success(rate_key)
    login_ip_limiter.record_success(ip_key)
    response = RedirectResponse("/", status_code=303); _set_session(response, user); return response


@app.post("/api/v1/auth/login")
def api_login(request: Request, data: LoginRequest, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    normalised = data.username.strip().lower()
    client_host = request.client.host if request.client else None
    rate_key = login_rate_key(client_host, normalised)
    ip_key = login_rate_key(client_host, "*")
    retry_after = max(login_limiter.retry_after(rate_key), login_ip_limiter.retry_after(ip_key))
    if retry_after:
        raise HTTPException(429, "Too many failed attempts. Try again later.", headers={"Retry-After": str(retry_after)})
    user = db.scalar(select(User).where(func.lower(User.username) == normalised))
    eligible = bool(user and user.is_active and user.account_type == "local_account")
    password_ok = verify_password(data.password, user.password_hash if eligible else _DUMMY_PASSWORD_HASH)
    if not eligible or not password_ok:
        login_limiter.record_failure(rate_key)
        login_ip_limiter.record_failure(ip_key)
        raise HTTPException(401, "Invalid username or password.")
    login_limiter.record_success(rate_key)
    login_ip_limiter.record_success(ip_key)
    response = JSONResponse({"user": {"id": user.id, "username": user.username, "role": user.role}})
    _set_session(response, user)
    return response


@app.post("/api/v1/auth/logout", status_code=204)
def api_logout(_user: User = _CURRENT_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY):
    response = Response(status_code=204); _clear_session(response); return response


@app.post("/auth/logout")
def logout(request: Request, csrf_token: str = Form(""), _user: User = _CURRENT_USER_DEPENDENCY):
    # HTML forms send the token as a field. API logout still requires its header.
    from hmac import compare_digest
    cookie = request.cookies.get("rtrs_csrf", "")
    token = request.headers.get("x-csrf-token", csrf_token)
    if not cookie or not compare_digest(cookie.encode(), token.encode()):
        raise HTTPException(403, "CSRF validation failed.")
    response = RedirectResponse("/login", status_code=303); _clear_session(response); return response


@app.get("/api/v1/auth/me")
def auth_me(user: User = _CURRENT_USER_DEPENDENCY):
    return {"user": {"id": user.id, "username": user.username, "role": user.role}}


@app.get("/api/v1/users")
def list_users(user: User = _ADMIN_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    rows = db.scalars(select(User).where(User.account_type == "local_account").order_by(User.username)).all()
    return {"items": [{"id": u.id, "username": u.username, "role": u.role, "is_active": u.is_active, "created_at": _iso_utc(u.created_at)} for u in rows]}


@app.post("/api/v1/users", status_code=201)
def create_user(data: UserCreate, user: User = _ADMIN_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    if db.scalar(select(User.id).where(func.lower(User.username) == data.username)):
        raise HTTPException(409, "Username already exists.")
    try: password_hash = hash_password(data.password)
    except ValueError as exc: raise HTTPException(422, str(exc)) from exc
    row = User(username=data.username, password_hash=password_hash, account_type="local_account", role=data.role,
               export_label="Reviewer", is_active=True)
    db.add(row); db.commit(); db.refresh(row)
    return {"id": row.id, "username": row.username, "role": row.role, "is_active": row.is_active}


@app.patch("/api/v1/users/{user_id}")
def update_user(user_id: str, data: UserUpdate, user: User = _ADMIN_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    target = db.get(User, user_id)
    if not target or target.account_type != "local_account": raise HTTPException(404, "Local user not found.")
    if target.id == user.id and data.is_active is False: raise HTTPException(409, "You cannot deactivate your own account.")
    if target.role == "admin" and target.is_active and (data.role not in (None, "admin") or data.is_active is False):
        active_admins = db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True), User.account_type == "local_account")) or 0
        if active_admins <= 1: raise HTTPException(409, "The last active administrator cannot be removed or deactivated.")
    if data.role is not None: target.role = data.role
    if data.is_active is not None and data.is_active != target.is_active:
        target.is_active = data.is_active
        target.session_version += 1
    db.commit()
    return {"id": target.id, "username": target.username, "role": target.role, "is_active": target.is_active}


@app.post("/api/v1/users/{user_id}/reset-password", status_code=204)
def reset_user_password(user_id: str, data: PasswordReset, user: User = _ADMIN_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    target = db.get(User, user_id)
    if not target or target.account_type != "local_account": raise HTTPException(404, "Local user not found.")
    try: target.password_hash = hash_password(data.new_password)
    except ValueError as exc: raise HTTPException(422, str(exc)) from exc
    target.session_version += 1
    db.commit()
    return Response(status_code=204)


@app.get("/api/v1/problems")
def list_problems(q: str | None = None, limit: int = 50, offset: int = 0, user: User = _CURRENT_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    limit = max(1, min(limit, 100)); offset = max(0, offset)
    stmt = select(Problem)
    if q: stmt = stmt.where(Problem.question.contains(q[:200]))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Problem.created_at.desc()).offset(offset).limit(limit)).all()
    return {"items": [_problem_dict(p) for p in rows], "total": total, "limit": limit, "offset": offset}


@app.post("/api/v1/problems", status_code=201)
def post_problem(data: ProblemCreate, user: User = _ADMIN_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try: return _problem_dict(create_problem(db, data))
    except ConflictError as exc: raise HTTPException(409, str(exc)) from exc


@app.patch("/api/v1/problems/{problem_id}")
def patch_problem(problem_id: str, data: ProblemUpdate, user: User = _ADMIN_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    row = db.get(Problem, problem_id)
    if not row: raise HTTPException(404, "Problem not found.")
    fields = data.model_fields_set
    if "source_name" in fields: row.source_name = data.source_name
    if "source_license" in fields: row.source_license = data.source_license
    if "source_revision" in fields: row.source_revision = data.source_revision
    if "metadata" in fields and data.metadata is not None:
        row.metadata_json = json.dumps(data.metadata, ensure_ascii=False, sort_keys=True)
    db.commit(); db.refresh(row)
    return _problem_dict(row)


@app.get("/api/v1/problems/{problem_id}")
def get_problem(problem_id: str, user: User = _CURRENT_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    row = db.get(Problem, problem_id)
    if not row: raise HTTPException(404, "Problem not found.")
    return _problem_dict(row)


@app.get("/api/v1/traces")
def list_traces(q: str | None = None, problem_id: str | None = None, model_name: str | None = None,
               limit: int = 50, offset: int = 0, user: User = _CURRENT_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    limit = max(1, min(limit, 100)); offset = max(0, offset)
    stmt = select(Trace).options(joinedload(Trace.revisions).joinedload(TraceRevision.steps))
    if q: stmt = stmt.where(Trace.original_trace_text.contains(q[:200]))
    if problem_id: stmt = stmt.where(Trace.problem_id == problem_id)
    if model_name: stmt = stmt.where(Trace.model_name == model_name[:160])
    count_stmt = select(func.count()).select_from(Trace)
    if q: count_stmt = count_stmt.where(Trace.original_trace_text.contains(q[:200]))
    if problem_id: count_stmt = count_stmt.where(Trace.problem_id == problem_id)
    if model_name: count_stmt = count_stmt.where(Trace.model_name == model_name[:160])
    total = db.scalar(count_stmt) or 0
    rows = db.scalars(stmt.order_by(Trace.created_at.desc()).offset(offset).limit(limit)).unique().all()
    return {"items": [_trace_dict(t) for t in rows], "total": total, "limit": limit, "offset": offset}


@app.post("/api/v1/traces", status_code=201)
def post_trace(data: TraceCreate, user: User = _ADMIN_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try: return _trace_dict(create_trace(db, data))
    except NotFoundError as exc: raise HTTPException(404, str(exc)) from exc
    except ConflictError as exc: raise HTTPException(409, str(exc)) from exc
    except ValueError as exc: raise HTTPException(422, str(exc)) from exc


@app.get("/api/v1/traces/{trace_id}")
def get_trace(trace_id: str, user: User = _CURRENT_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    row = db.scalar(select(Trace).options(joinedload(Trace.revisions).joinedload(TraceRevision.steps)).where(Trace.id == trace_id))
    if not row: raise HTTPException(404, "Trace not found.")
    return _trace_dict(row)


@app.get("/api/v1/traces/{trace_id}/revisions")
def list_revisions(trace_id: str, user: User = _CURRENT_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    if not db.get(Trace, trace_id): raise HTTPException(404, "Trace not found.")
    rows = db.scalars(select(TraceRevision).where(TraceRevision.trace_id == trace_id).order_by(TraceRevision.revision_number)).all()
    return {"items": [{"id": r.id, "revision_number": r.revision_number, "is_current": r.id == db.get(Trace, trace_id).current_revision_id,
        "splitter_version": r.splitter_version, "edit_reason": r.edit_reason, "created_at": _iso_utc(r.created_at)} for r in rows]}


@app.post("/api/v1/traces/{trace_id}/revisions", status_code=201)
def post_revision(trace_id: str, data: RevisionCreate, user: User = _ADMIN_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try:
        revision = create_revision(db, trace_id, data.expected_current_revision_id, data.steps, data.edit_reason, user.id)
        return {"id": revision.id, "trace_id": trace_id, "revision_number": revision.revision_number,
                "steps": [{"id": s.id, "step_number": s.step_number, "content": s.content} for s in revision.steps]}
    except NotFoundError as exc: raise HTTPException(404, str(exc)) from exc
    except ConflictError as exc: raise HTTPException(409, str(exc)) from exc


@app.get("/api/v1/revisions/{revision_id}/steps")
def get_steps(revision_id: str, user: User = _CURRENT_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    revision = db.scalar(select(TraceRevision).options(joinedload(TraceRevision.steps)).where(TraceRevision.id == revision_id))
    if not revision: raise HTTPException(404, "Trace revision not found.")
    return {"revision_id": revision.id, "items": [{"id": s.id, "step_number": s.step_number, "content": s.content} for s in revision.steps]}


async def _upload_bytes(file: UploadFile) -> bytes:
    chunks, size = [], 0
    while chunk := await file.read(1024 * 1024):
        size += len(chunk)
        if size > settings.max_upload_bytes: raise HTTPException(413, "Upload exceeds the configured size limit.")
        chunks.append(chunk)
    return b"".join(chunks)


@app.post("/api/v1/imports/problems")
async def upload_problems(file: UploadFile = _UPLOAD_FILE, user: User = _ADMIN_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try: report = import_problems(db, await _upload_bytes(file))
    except (ValueError, json.JSONDecodeError) as exc: raise HTTPException(422, str(exc)) from exc
    job = ImportJob(job_type="problems", status="completed_with_errors" if report.rejected or report.conflicts else "completed", initiated_by_user_id=user.id,
        accepted_count=report.accepted, rejected_count=report.rejected, duplicate_count=report.duplicates,
        unresolved_count=report.unresolved, conflict_count=report.conflicts, report_json=json.dumps(report.__dict__, ensure_ascii=False), completed_at=utcnow())
    db.add(job); db.commit()
    return {"job_id": job.id, "status": job.status, **report.__dict__}


@app.post("/api/v1/imports/traces")
async def upload_traces(file: UploadFile = _UPLOAD_FILE, user: User = _ADMIN_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try: report = import_traces(db, await _upload_bytes(file))
    except (ValueError, json.JSONDecodeError) as exc: raise HTTPException(422, str(exc)) from exc
    job = ImportJob(job_type="traces", status="completed_with_errors" if report.rejected or report.conflicts else "completed", initiated_by_user_id=user.id,
        accepted_count=report.accepted, rejected_count=report.rejected, duplicate_count=report.duplicates,
        unresolved_count=report.unresolved, conflict_count=report.conflicts, report_json=json.dumps(report.__dict__, ensure_ascii=False), completed_at=utcnow())
    db.add(job); db.commit()
    return {"job_id": job.id, "status": job.status, **report.__dict__}


@app.get("/api/v1/datasets/export")
def export_dataset(user: User = _ADMIN_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try:
        payload, manifest = build_dataset_jsonl(db, user)
    except DatasetFormatError as exc:
        raise HTTPException(413, str(exc)) from exc
    filename = f"rtrs-dataset-v{manifest['dataset_version']}-{manifest['release_id'][:8]}.jsonl"
    return Response(content=payload, media_type="application/x-ndjson; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"',
                             "X-Dataset-Version": manifest["dataset_version"],
                             "X-Dataset-Schema-Version": str(manifest["schema_version"]),
                             "X-Dataset-Record-Count": str(manifest["record_count"])})


@app.post("/api/v1/datasets/import")
async def import_dataset(file: UploadFile = _UPLOAD_FILE, user: User = _ADMIN_USER_DEPENDENCY,
                         _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try:
        result = import_dataset_release(db, await _upload_bytes(file), user)
    except DatasetConflictError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except (DatasetFormatError, json.JSONDecodeError) as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    return result


@app.get("/api/v1/datasets/releases/{release_id}/export")
def export_archived_dataset(release_id: str, user: User = _ADMIN_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try:
        payload, manifest = build_archived_release_jsonl(db, release_id)
    except DatasetFormatError as exc:
        raise HTTPException(404, str(exc)) from exc
    filename = f"rtrs-archived-dataset-{release_id[:8]}.jsonl"
    return Response(content=payload, media_type="application/x-ndjson; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"',
                             "X-Dataset-Version": manifest["dataset_version"],
                             "X-Dataset-Schema-Version": str(manifest["schema_version"])})


@app.get("/api/v1/datasets/releases")
def get_dataset_releases(user: User = _ADMIN_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    return {"items": list_dataset_releases(db)}


@app.get("/api/v1/jobs/{job_id}")
def get_job(job_id: str, user: User = _CURRENT_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    import_job = db.get(ImportJob, job_id)
    if not import_job: raise HTTPException(404, "Job not found.")
    if user.role != "admin" and import_job.initiated_by_user_id != user.id: raise HTTPException(403, "You cannot view this job.")
    if import_job.job_type != "generation":
        return {"id": import_job.id, "job_type": import_job.job_type, "status": import_job.status, "accepted": import_job.accepted_count,
                "rejected": import_job.rejected_count, "duplicates": import_job.duplicate_count, "unresolved": import_job.unresolved_count,
                "conflicts": import_job.conflict_count, "report": json.loads(import_job.report_json), "created_at": _iso_utc(import_job.created_at)}
    generation_job = import_job
    if user.role != "admin" and generation_job.created_by_user_id != user.id: raise HTTPException(403, "You cannot view this job.")
    items = db.scalars(select(GenerationJobItem).where(GenerationJobItem.job_id == job_id)).all()
    return {"id": generation_job.id, "job_type": "generation", "status": generation_job.status,
        "model_tag": generation_job.model_tag, "prompt_version": generation_job.prompt_version,
        "requested": generation_job.requested_count, "succeeded": generation_job.success_count,
        "failed": generation_job.failed_count, "skipped": generation_job.skipped_count,
        "heartbeat_at": _iso_utc(generation_job.heartbeat_at) if generation_job.heartbeat_at else None,
        "items": [{"problem_id": x.problem_id, "trace_id": x.trace_id, "status": x.status, "attempt_count": x.attempt_count, "error": x.error_summary} for x in items],
        "created_at": _iso_utc(generation_job.created_at)}


@app.post("/api/v1/generation/jobs", status_code=202)
def post_generation_job(data: GenerationJobCreate, background_tasks: BackgroundTasks, user: User = _ADMIN_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try:
        job = create_generation_job(db, data.problem_ids, data.model_tag, data.prompt_version, data.parameters, user.id)
    except ValueError as exc:
        db.rollback(); raise HTTPException(422, str(exc)) from exc
    if job.status != "completed": background_tasks.add_task(run_generation_job, job.id)
    return {"job_id": job.id, "status": job.status, "requested": job.requested_count,
            "skipped": job.skipped_count, "message": "Generation runs against the configured local Ollama service."}


@app.post("/api/v1/generation/jobs/{job_id}/resume", status_code=202)
def resume_generation_job(job_id: str, background_tasks: BackgroundTasks, user: User = _ADMIN_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    job = db.get(GenerationJob, job_id)
    if not job or job.job_type != "generation": raise HTTPException(404, "Generation job not found.")
    if job.status == "queued": raise HTTPException(409, "Generation job is already queued.")
    if job.status not in {"running", "interrupted"}: raise HTTPException(409, "This generation job has no resumable work remaining.")
    if job.status == "running":
        age = (utcnow() - _aware_utc(job.heartbeat_at or job.started_at or job.created_at)).total_seconds()
        if age < settings.generation_stale_seconds: raise HTTPException(409, "Generation job is still active. Check its status before resuming.")
        for item in db.scalars(select(GenerationJobItem).where(GenerationJobItem.job_id == job_id, GenerationJobItem.status == "running")).all():
            if item.attempt_count >= 3:
                item.status = "failed"; item.error_summary = "Worker stopped during the final permitted attempt."
            else:
                item.status = "pending"; item.error_summary = "Recovered after stale worker heartbeat."
        db.flush()
    pending = db.scalar(select(func.count()).select_from(GenerationJobItem).where(GenerationJobItem.job_id == job_id, GenerationJobItem.status == "pending", GenerationJobItem.attempt_count < 3)) or 0
    if pending == 0:
        items = db.scalars(select(GenerationJobItem).where(GenerationJobItem.job_id == job_id)).all()
        job.success_count = sum(x.status == "succeeded" for x in items)
        job.failed_count = sum(x.status == "failed" for x in items)
        job.skipped_count = sum(x.status == "skipped" for x in items)
        job.status = "completed" if job.failed_count == 0 else ("partial" if job.success_count or job.skipped_count else "failed")
        job.completed_at = utcnow(); db.commit()
        raise HTTPException(409, "No retryable generation items remain.")
    job.status = "queued"; job.completed_at = None; db.commit()
    background_tasks.add_task(run_generation_job, job.id)
    return {"job_id": job.id, "status": "queued", "retryable_items": pending}


@app.get("/generate", response_class=HTMLResponse)
def generate_page(request: Request, user: User = _ADMIN_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    problems = db.scalars(select(Problem).order_by(Problem.created_at.desc()).limit(500)).all()
    return templates.TemplateResponse(request, "generate.html", {"user": user, "problems": problems})


@app.get("/import", response_class=HTMLResponse)
def import_page(request: Request, user: User = _ADMIN_USER_DEPENDENCY):
    return templates.TemplateResponse(request, "import.html", {"user": user})


@app.get("/guide", response_class=HTMLResponse)
def labelling_guide_page(request: Request, user: User = _CURRENT_USER_DEPENDENCY):
    return templates.TemplateResponse(request, "labelling_guide.html", {"user": user})


@app.get("/status", response_class=HTMLResponse)
def status_page(request: Request, user: User = _ADMIN_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    ready = False
    with suppress(Exception):
        db.execute(text("SELECT 1"))
        ready = True
    counts = {"problems": db.scalar(select(func.count()).select_from(Problem)) or 0, "traces": db.scalar(select(func.count()).select_from(Trace)) or 0}
    recent_imports = db.scalars(select(ImportJob).where(ImportJob.job_type != "generation").order_by(ImportJob.created_at.desc()).limit(3)).all()
    recent_generations = db.scalars(select(GenerationJob).where(GenerationJob.job_type == "generation").order_by(GenerationJob.created_at.desc()).limit(3)).all()
    return templates.TemplateResponse(request, "status.html", {"user": user, "ready": ready, "counts": counts, "version": settings.app_version,
        "recent_imports": recent_imports, "recent_generations": recent_generations})


@app.get("/annotation-queue", response_class=HTMLResponse)
def annotation_queue_page(request: Request, user: User = _ANNOTATION_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY, offset: int = 0, completed: bool = False):
    offset = max(0, offset); limit = 25
    stmt = select(ReviewAssignment).where(ReviewAssignment.annotator_user_id == user.id)
    stmt = stmt.where(ReviewAssignment.status == "submitted") if completed else stmt.where(ReviewAssignment.status.in_(["assigned", "in_progress"]))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    assignments = db.scalars(stmt.order_by(ReviewAssignment.assigned_at.desc(), ReviewAssignment.id).offset(offset).limit(limit)).all()
    items = []
    for assignment in assignments:
        revision = db.get(TraceRevision, assignment.trace_revision_id)
        if not revision: continue
        trace = db.get(Trace, revision.trace_id); problem = db.get(Problem, trace.problem_id) if trace else None
        annotation = db.scalar(select(Annotation).where(Annotation.trace_revision_id == revision.id, Annotation.annotator_user_id == user.id))
        items.append({"revision": revision, "trace": trace, "problem": problem, "annotation": annotation,
            "assignment": assignment,
            "step_count": db.scalar(select(func.count()).select_from(TraceStep).where(TraceStep.trace_revision_id == revision.id)) or 0})
    return templates.TemplateResponse(request, "annotation_queue.html", {"user": user, "items": items,
        "offset": offset, "limit": limit, "total": total, "completed": completed})


@app.get("/annotate/{revision_id}", response_class=HTMLResponse)
def annotation_workspace_page(revision_id: str, request: Request, user: User = _ANNOTATION_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try:
        revision, annotation = workspace_data(db, revision_id, user)
    except AnnotationForbidden as exc: raise HTTPException(403, str(exc)) from exc
    except AnnotationNotFound as exc: raise HTTPException(404, str(exc)) from exc
    trace = db.get(Trace, revision.trace_id); problem = db.get(Problem, trace.problem_id)
    queue_assignments = db.scalars(select(ReviewAssignment).where(ReviewAssignment.annotator_user_id == user.id,
        ReviewAssignment.status.in_(["assigned", "in_progress"])).order_by(ReviewAssignment.assigned_at.desc()).limit(500)).all()
    queue_revision_ids = [item.trace_revision_id for item in queue_assignments]
    next_revision_id = None
    if revision_id in queue_revision_ids:
        index = queue_revision_ids.index(revision_id)
        if index + 1 < len(queue_revision_ids): next_revision_id = queue_revision_ids[index + 1]
    checker_run, checker_results = latest_results(db, revision_id)
    return templates.TemplateResponse(request, "annotation_workspace.html", {"user": user, "revision": revision,
        "trace": trace, "problem": problem, "annotation": annotation, "next_revision_id": next_revision_id,
        "checker_run": checker_run, "checker_results": checker_results})


def _annotation_payload(row):
    return {"id": row.id, "status": row.status, "outcome": row.outcome, "first_wrong_step_id": row.first_wrong_step_id,
        "error_category": row.error_category, "review_note": row.review_note, "version": row.version,
        "submitted_at": _iso_utc(row.submitted_at) if row.submitted_at else None,
        "updated_at": _iso_utc(row.updated_at)}


@app.get("/api/v1/annotation-queue/mine")
def my_annotation_queue(user: User = _ANNOTATION_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY, limit: int = 50, offset: int = 0, completed: bool = False):
    limit = max(1, min(limit, 100)); offset = max(0, offset)
    stmt = select(ReviewAssignment).where(ReviewAssignment.annotator_user_id == user.id,
        ReviewAssignment.status == "submitted" if completed else ReviewAssignment.status.in_(["assigned", "in_progress"]))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    assignments = db.scalars(stmt.order_by(ReviewAssignment.assigned_at.desc(), ReviewAssignment.id).offset(offset).limit(limit)).all()
    items = []
    for assignment in assignments:
        revision = db.get(TraceRevision, assignment.trace_revision_id)
        if not revision: continue
        trace = db.get(Trace, revision.trace_id); problem = db.get(Problem, trace.problem_id)
        annotation = db.scalar(select(Annotation).where(Annotation.trace_revision_id == revision.id, Annotation.annotator_user_id == user.id))
        items.append({"trace_revision_id": revision.id, "revision_number": revision.revision_number,
            "trace_id": trace.id, "model_name": trace.model_name, "problem_preview": problem.question[:240],
            "review_slot": assignment.review_slot, "assignment_status": assignment.status,
            "step_count": db.scalar(select(func.count()).select_from(TraceStep).where(TraceStep.trace_revision_id == revision.id)) or 0,
            "annotation_status": annotation.status if annotation else None,
            "annotation_updated_at": _iso_utc(annotation.updated_at) if annotation else None})
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@app.get("/api/v1/revisions/{revision_id}/annotation-workspace")
def get_annotation_workspace(revision_id: str, user: User = _ANNOTATION_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try: revision, annotation = workspace_data(db, revision_id, user)
    except AnnotationForbidden as exc: raise HTTPException(403, str(exc)) from exc
    except AnnotationNotFound as exc: raise HTTPException(404, str(exc)) from exc
    trace = db.get(Trace, revision.trace_id); problem = db.get(Problem, trace.problem_id)
    return {"revision": {"id": revision.id, "revision_number": revision.revision_number},
        "trace": {"id": trace.id, "model_name": trace.model_name, "model_version": trace.model_version},
        "problem": {"id": problem.id, "question": problem.question},
        "steps": [{"id": s.id, "step_number": s.step_number, "content": s.content} for s in sorted(revision.steps, key=lambda x: x.step_number)],
        "annotation": _annotation_payload(annotation) if annotation else None}


@app.get("/api/v1/revisions/{revision_id}/reference-answer")
def get_reference_answer(revision_id: str, user: User = _ANNOTATION_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try: revision, _annotation = workspace_data(db, revision_id, user)
    except AnnotationForbidden as exc: raise HTTPException(403, str(exc)) from exc
    except AnnotationNotFound as exc: raise HTTPException(404, str(exc)) from exc
    trace = db.get(Trace, revision.trace_id); problem = db.get(Problem, trace.problem_id)
    return {"reference_answer": problem.reference_answer}


@app.get("/api/v1/revisions/{revision_id}/annotation-status")
def get_annotation_status(revision_id: str, user: User = _ANNOTATION_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try: _, annotation = workspace_data(db, revision_id, user)
    except AnnotationForbidden as exc: raise HTTPException(403, str(exc)) from exc
    except AnnotationNotFound as exc: raise HTTPException(404, str(exc)) from exc
    return {"status": annotation.status if annotation else None, "version": annotation.version if annotation else None,
        "updated_at": _iso_utc(annotation.updated_at) if annotation else None}


@app.put("/api/v1/revisions/{revision_id}/my-annotation")
def put_my_annotation(revision_id: str, data: AnnotationDraftInput, user: User = _ANNOTATION_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try:
        annotation, history, replayed = save_draft(db, revision_id, user, data)
        return {"annotation": _annotation_payload(annotation), "snapshot_id": history.id, "replayed": replayed}
    except AnnotationForbidden as exc: raise HTTPException(403, str(exc)) from exc
    except AnnotationNotFound as exc: raise HTTPException(404, str(exc)) from exc
    except AnnotationInvalid as exc: raise HTTPException(422, str(exc)) from exc
    except AnnotationConflict as exc: raise HTTPException(409, str(exc)) from exc


@app.post("/api/v1/revisions/{revision_id}/my-annotation/submit")
def post_my_annotation_submit(revision_id: str, data: AnnotationSubmitInput, user: User = _ANNOTATION_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try:
        annotation, history, replayed = submit_annotation(db, revision_id, user, data.expected_version, data.idempotency_key)
        return {"annotation": _annotation_payload(annotation), "snapshot_id": history.id, "replayed": replayed, "message": "Annotation submitted and recorded."}
    except AnnotationForbidden as exc: raise HTTPException(403, str(exc)) from exc
    except AnnotationNotFound as exc: raise HTTPException(404, str(exc)) from exc
    except AnnotationInvalid as exc: raise HTTPException(422, str(exc)) from exc
    except AnnotationConflict as exc: raise HTTPException(409, str(exc)) from exc


@app.get("/api/v1/annotations/{annotation_id}/history")
def annotation_history(annotation_id: str, user: User = _CURRENT_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    annotation = db.get(Annotation, annotation_id)
    if not annotation: raise HTTPException(404, "Annotation not found.")
    if user.role not in ("admin", "adjudicator") and annotation.annotator_user_id != user.id:
        raise HTTPException(403, "You cannot access another reviewer's annotation history.")
    rows = db.scalars(select(AnnotationRevision).where(AnnotationRevision.annotation_id == annotation_id).order_by(AnnotationRevision.revision_number)).all()
    return {"items": [{"id": r.id, "revision_number": r.revision_number, "status": r.status, "outcome": r.outcome,
        "first_wrong_step_id": r.first_wrong_step_id, "error_category": r.error_category, "review_note": r.review_note,
        "created_at": _iso_utc(r.created_at)} for r in rows]}


@app.post("/api/v1/revisions/{revision_id}/checker-runs")
def post_checker_run(revision_id: str, user: User = _ANNOTATION_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try: workspace_data(db, revision_id, user)
    except AnnotationForbidden as exc: raise HTTPException(403, str(exc)) from exc
    except AnnotationNotFound as exc: raise HTTPException(404, str(exc)) from exc
    try:
        run, results = run_checker(db, revision_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"run": {"id": run.id, "trace_revision_id": run.trace_revision_id, "checker_version": run.checker_version,
        "config_version": run.config_version, "status": run.status, "summary": json.loads(run.summary_json), "created_at": _iso_utc(run.created_at)},
        "results": results, "message": "Checker findings stored. Human annotation remains unchanged."}


@app.get("/api/v1/revisions/{revision_id}/checker-results")
def get_checker_results(revision_id: str, user: User = _ANNOTATION_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try: workspace_data(db, revision_id, user)
    except AnnotationForbidden as exc: raise HTTPException(403, str(exc)) from exc
    except AnnotationNotFound as exc: raise HTTPException(404, str(exc)) from exc
    run, results = latest_results(db, revision_id)
    if not run: return {"run": None, "results": []}
    return {"run": {"id": run.id, "checker_version": run.checker_version, "config_version": run.config_version,
        "status": run.status, "summary": json.loads(run.summary_json), "created_at": _iso_utc(run.created_at)}, "results": results}


@app.get("/review-queue", response_class=HTMLResponse)
def review_queue_page(request: Request, user: User = _ANNOTATION_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    assignments = assignment_queue(db, user)
    rows = []
    for assignment in assignments:
        revision = db.get(TraceRevision, assignment.trace_revision_id)
        if not revision: continue
        trace = db.get(Trace, revision.trace_id); problem = db.get(Problem, trace.problem_id) if trace else None
        rows.append({"assignment": assignment, "revision": revision, "trace": trace, "problem": problem,
                     "step_count": db.scalar(select(func.count()).select_from(TraceStep).where(TraceStep.trace_revision_id == revision.id)) or 0})
    return templates.TemplateResponse(request, "review_queue.html", {"user": user, "items": rows})


@app.post("/api/v1/revisions/{revision_id}/review-assignments", status_code=201)
def post_review_assignments(revision_id: str, data: ReviewAssignmentInput, user: User = _ADMIN_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try:
        rows = assign_reviewers(db, revision_id, data.reviewer_user_ids, user)
    except ReviewNotFound as exc: raise HTTPException(404, str(exc)) from exc
    except ReviewInvalid as exc: raise HTTPException(422, str(exc)) from exc
    except ReviewConflict as exc: raise HTTPException(409, str(exc)) from exc
    return {"items": [{"id":r.id,"trace_revision_id":r.trace_revision_id,"annotator_user_id":r.annotator_user_id,"review_slot":r.review_slot,"status":r.status} for r in rows]}


@app.get("/api/v1/review-assignments/mine")
def get_my_review_assignments(user: User = _ANNOTATION_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    rows = assignment_queue(db, user)
    return {"items": [{"id":r.id,"trace_revision_id":r.trace_revision_id,"review_slot":r.review_slot,"status":r.status,"assigned_at":_iso_utc(r.assigned_at)} for r in rows]}


@app.post("/api/v1/review-assignments/{assignment_id}/cancel")
def post_cancel_review_assignment(assignment_id: str, user: User = _ADMIN_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try: row = cancel_assignment(db, assignment_id, user)
    except ReviewNotFound as exc: raise HTTPException(404, str(exc)) from exc
    except ReviewConflict as exc: raise HTTPException(409, str(exc)) from exc
    return {"id":row.id,"status":row.status}


@app.get("/api/v1/analytics/dashboard")
def get_dashboard_analytics(user: User = _CURRENT_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    return dashboard_analytics(db)


@app.get("/api/v1/settings/project")
def get_project_settings_api(user: User = _ADMIN_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    row = get_project_settings(db)
    candidate = db.get(User, row.candidate_reviewer_user_id) if row and row.candidate_reviewer_user_id else None
    return {"candidate_reviewer": ({"id": candidate.id, "label": candidate.export_label} if candidate else None),
        "updated_at": _iso_utc(row.updated_at) if row else None}


@app.patch("/api/v1/settings/project")
def patch_project_settings_api(data: dict, user: User = _ADMIN_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    reviewer_id = data.get("candidate_reviewer_user_id")
    if reviewer_id is not None and not isinstance(reviewer_id, str):
        raise HTTPException(422, "candidate_reviewer_user_id must be a user ID or null.")
    try:
        row = set_candidate_reviewer(db, reviewer_id, user)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    candidate = db.get(User, row.candidate_reviewer_user_id) if row.candidate_reviewer_user_id else None
    return {"candidate_reviewer": ({"id": candidate.id, "label": candidate.export_label} if candidate else None),
        "updated_at": _iso_utc(row.updated_at)}


@app.get("/settings/project", response_class=HTMLResponse)
def project_settings_page(request: Request, user: User = _ADMIN_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    reviewers = db.scalars(select(User).where(User.is_active.is_(True), User.account_type == "local_account",
        User.role.in_(["annotator", "admin"])).order_by(User.export_label)).all()
    row = get_project_settings(db)
    return templates.TemplateResponse(request, "project_settings.html", {"user": user,
        "reviewers": reviewers, "candidate_id": row.candidate_reviewer_user_id if row else None})


@app.get("/api/v1/agreement")
def get_agreement_report(user: User = _ADJUDICATOR_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    return agreement_report(db)


@app.get("/api/v1/revisions/{revision_id}/review-pair")
def get_review_pair(revision_id: str, user: User = _ADJUDICATOR_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try: return {"items": review_pair_data(db, revision_id)}
    except ReviewConflict as exc: raise HTTPException(409, str(exc)) from exc


@app.get("/agreement", response_class=HTMLResponse)
def agreement_page(request: Request, user: User = _ADJUDICATOR_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    report = agreement_report(db)
    return templates.TemplateResponse(request, "agreement.html", {"user": user, "report": report})


@app.get("/review-admin", response_class=HTMLResponse)
def review_admin_page(request: Request, user: User = _ADMIN_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    revisions = db.scalars(select(TraceRevision).order_by(TraceRevision.created_at.desc()).limit(200)).all()
    rows=[]
    for revision in revisions:
        trace=db.get(Trace,revision.trace_id); problem=db.get(Problem,trace.problem_id) if trace else None
        slots=db.scalars(select(ReviewAssignment).where(ReviewAssignment.trace_revision_id==revision.id).order_by(ReviewAssignment.review_slot)).all()
        rows.append({"revision":revision,"trace":trace,"problem":problem,"slots":slots})
    reviewers=db.scalars(select(User).where(User.is_active.is_(True),User.account_type=="local_account",User.role.in_(["annotator","admin"])).order_by(User.username)).all()
    return templates.TemplateResponse(request,"review_admin.html",{"user":user,"rows":rows,"reviewers":reviewers})


@app.get("/adjudication/{revision_id}", response_class=HTMLResponse)
def adjudication_page(revision_id: str, request: Request, user: User = _ADJUDICATOR_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    revision=db.scalar(select(TraceRevision).options(joinedload(TraceRevision.steps),joinedload(TraceRevision.trace)).where(TraceRevision.id==revision_id))
    if not revision: raise HTTPException(404,"Trace revision not found.")
    trace=revision.trace; problem=db.get(Problem,trace.problem_id)
    return templates.TemplateResponse(request,"adjudication.html",{"user":user,"revision":revision,"trace":trace,"problem":problem})


@app.post("/api/v1/revisions/{revision_id}/resolution")
def post_resolution(revision_id: str, data: ResolutionInput, user: User = _ADJUDICATOR_USER_DEPENDENCY, _csrf: None = _REQUIRE_CSRF_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    try:
        row = create_or_update_resolution(db, revision_id, user, data.outcome, data.first_wrong_step_id, data.error_category, data.rationale, data.change_reason)
    except ReviewNotFound as exc: raise HTTPException(404, str(exc)) from exc
    except ReviewInvalid as exc: raise HTTPException(422, str(exc)) from exc
    except ReviewForbidden as exc: raise HTTPException(403, str(exc)) from exc
    except ReviewConflict as exc: raise HTTPException(409, str(exc)) from exc
    return {"id":row.id,"trace_revision_id":row.trace_revision_id,"revision_number":row.current_revision_number,
        "outcome":row.final_outcome,"first_wrong_step_id":row.final_first_wrong_step_id,"error_category":row.final_error_type,
        "rationale":row.rationale,"source_snapshot_ids":[row.source_annotation_a_revision_id,row.source_annotation_b_revision_id],"stale":False}


@app.get("/api/v1/revisions/{revision_id}/resolution")
def get_resolution(revision_id: str, user: User = _ADJUDICATOR_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    row = db.scalar(select(Resolution).where(Resolution.trace_revision_id==revision_id))
    if not row: return {"resolution":None}
    return {"resolution":{"id":row.id,"revision_number":row.current_revision_number,"outcome":row.final_outcome,
        "first_wrong_step_id":row.final_first_wrong_step_id,"error_category":row.final_error_type,"rationale":row.rationale,
        "source_snapshot_ids":[row.source_annotation_a_revision_id,row.source_annotation_b_revision_id],"stale":resolution_is_stale(db,row)}}


@app.get("/api/v1/revisions/{revision_id}/resolution/history")
def get_resolution_history(revision_id: str, user: User = _ADJUDICATOR_USER_DEPENDENCY, db: Session = _GET_DB_DEPENDENCY):
    resolution = db.scalar(select(Resolution).where(Resolution.trace_revision_id == revision_id))
    if not resolution:
        return {"items": []}
    rows = db.scalars(select(ResolutionRevision).where(ResolutionRevision.resolution_id == resolution.id)
        .order_by(ResolutionRevision.revision_number)).all()
    actor_ids = {row.changed_by_user_id for row in rows}
    actors = {actor.id: actor for actor in db.scalars(select(User).where(User.id.in_(actor_ids))).all()} if actor_ids else {}
    return {"items": [{"id": row.id, "revision_number": row.revision_number,
        "outcome": row.final_outcome, "first_wrong_step_id": row.final_first_wrong_step_id,
        "error_category": row.final_error_type, "rationale": row.rationale,
        "change_reason": row.change_reason, "changed_by_label": actors[row.changed_by_user_id].export_label if row.changed_by_user_id in actors else "Reviewer",
        "source_snapshot_ids": [row.source_annotation_a_revision_id, row.source_annotation_b_revision_id],
        "created_at": _iso_utc(row.created_at)} for row in rows]}


@app.exception_handler(RequestValidationError)
async def sanitised_validation_error(request: Request, exc: RequestValidationError):
    request_id = getattr(request.state, "request_id", str(uuid4()))
    details = [{"loc": list(error.get("loc", ())), "msg": error.get("msg", "Invalid request."),
                "type": error.get("type", "value_error")} for error in exc.errors()]
    logger.info("request_validation_failed", extra={"event": "request_validation_failed", "request_id": request_id,
        "method": request.method, "path": request.url.path, "status_code": 422})
    response = JSONResponse(status_code=422, content={"detail": details})
    response.headers["X-Request-ID"] = request_id
    return response


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    request_id = getattr(request.state, "request_id", str(uuid4()))
    # Do not emit exception text/traceback: database exceptions can include bound
    # trace/problem values. The request ID correlates with server diagnostics.
    logger.error("Unhandled application error", extra={"event": "unhandled_error", "request_id": request_id,
        "method": request.method, "path": request.url.path, "exception_type": type(exc).__name__})
    response = JSONResponse(status_code=500, content={"error": {"code": "INTERNAL_ERROR", "message": "An unexpected error occurred.", "details": [], "request_id": request_id}})
    response.headers["X-Request-ID"] = request_id
    return response
