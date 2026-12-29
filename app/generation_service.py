import hashlib
import json
import logging
import threading

import httpx
from sqlalchemy import select

from app.config import get_settings
from app.database import SessionLocal
from app.models import GenerationJob, GenerationJobItem, Problem, Trace, utcnow
from app.schemas import TraceCreate
from app.services import create_trace

logger = logging.getLogger("rtrs.generation")
MAX_ATTEMPTS = get_settings().max_generation_attempts
HEARTBEAT_INTERVAL_SECONDS = get_settings().generation_heartbeat_seconds
_WORKER_LOCK = threading.Lock()


def _prompt(problem: Problem) -> str:
    return (
        "Solve the following school-level maths word problem. Write a clear worked solution "
        "for an external evaluation dataset. Use numbered steps, show calculations and units, "
        "and end with a concise final answer. Do not claim to reveal private internal reasoning.\n\n"
        f"Problem:\n{problem.question}\n\nWorked solution:"
    )


def _generation_key(problem_id: str, model_tag: str, prompt_version: str, parameters: dict) -> str:
    payload = json.dumps({"problem_id": problem_id, "model_tag": model_tag,
                          "prompt_version": prompt_version, "parameters": parameters}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def create_generation_job(db, problem_ids: list[str], model_tag: str, prompt_version: str, parameters: dict, user_id: str) -> GenerationJob:
    problems = db.scalars(select(Problem).where(Problem.id.in_(problem_ids))).all()
    by_id = {p.id: p for p in problems}
    missing = [pid for pid in problem_ids if pid not in by_id]
    if missing: raise ValueError(f"Unknown problem ID(s): {', '.join(missing[:5])}")
    job = GenerationJob(job_type="generation", status="queued", model_tag=model_tag, prompt_version=prompt_version,
        parameters_json=json.dumps(parameters, sort_keys=True), requested_count=len(problem_ids), created_by_user_id=user_id, completed_at=None)
    db.add(job); db.flush()
    for problem_id in problem_ids:
        key = _generation_key(problem_id, model_tag, prompt_version, parameters)
        existing = db.scalar(select(Trace.id).where(Trace.generation_key == key))
        prior_item = db.scalar(select(GenerationJobItem).where(GenerationJobItem.generation_key == key))
        if prior_item:
            if prior_item.status in {"pending", "running", "failed"}:
                raise ValueError("A generation job already owns this problem/model/configuration. Resume that job instead.")
            raise ValueError("This problem/model/prompt configuration has already been processed. Inspect the existing job or change the configuration.")
        item = GenerationJobItem(job_id=job.id, problem_id=problem_id, generation_key=key,
            status="skipped" if existing else "pending", completed_at=utcnow() if existing else None)
        db.add(item)
        if existing: job.skipped_count += 1
    if job.skipped_count == job.requested_count:
        job.status = "completed"; job.completed_at = utcnow()
    db.commit(); db.refresh(job)
    return job


def _update_job_counts(db, job: GenerationJob):
    items = db.scalars(select(GenerationJobItem).where(GenerationJobItem.job_id == job.id)).all()
    job.success_count = sum(x.status == "succeeded" for x in items)
    job.failed_count = sum(x.status == "failed" for x in items)
    job.skipped_count = sum(x.status == "skipped" for x in items)
    pending = any(x.status in {"pending", "running"} for x in items)
    if not pending:
        job.status = "completed" if job.failed_count == 0 else ("partial" if job.success_count or job.skipped_count else "failed")
        job.completed_at = utcnow()
    else:
        job.status = "interrupted" if not any(x.status == "running" for x in items) else "running"
        job.heartbeat_at = utcnow()
    db.commit()


def _heartbeat_worker(session_factory, job_id: str, item_id: str, stop_event: threading.Event) -> None:
    while not stop_event.wait(HEARTBEAT_INTERVAL_SECONDS):
        try:
            with session_factory() as db:
                job = db.get(GenerationJob, job_id)
                item = db.get(GenerationJobItem, item_id)
                if not job or not item or item.status != "running": return
                now = utcnow()
                job.heartbeat_at = now
                item.heartbeat_at = now
                db.commit()
        except Exception as exc:
            logger.exception("Generation heartbeat update failed", extra={"event": "generation_heartbeat_error",
                "job_id": job_id, "item_id": item_id, "exception_type": type(exc).__name__})


def _run_generation_job(job_id: str, session_factory=SessionLocal, client_factory=httpx.Client) -> None:
    """Process pending generation items; every item is committed independently and resumable."""
    settings = get_settings()
    with session_factory() as db:
        job = db.get(GenerationJob, job_id)
        if not job or job.job_type != "generation": return
        job.status = "running"; job.started_at = job.started_at or utcnow(); job.heartbeat_at = utcnow(); db.commit()
        job_snapshot = {"model_tag": job.model_tag, "prompt_version": job.prompt_version,
                        "parameters": json.loads(job.parameters_json)}
    try:
        with client_factory(timeout=httpx.Timeout(settings.ollama_timeout_seconds, connect=min(5.0, settings.ollama_timeout_seconds))) as client, session_factory() as db:
            items = db.scalars(select(GenerationJobItem).where(GenerationJobItem.job_id == job_id,
                GenerationJobItem.status == "pending", GenerationJobItem.attempt_count < MAX_ATTEMPTS).order_by(GenerationJobItem.id)).all()
            for item in items:
                # Re-check before every request: a crash after trace commit but before item commit is idempotent.
                existing = db.scalar(select(Trace.id).where(Trace.generation_key == item.generation_key))
                if existing:
                    item.status = "succeeded"; item.trace_id = existing; item.completed_at = utcnow(); item.error_summary = None
                    db.commit(); _update_job_counts(db, db.get(GenerationJob, job_id)); continue
                problem = db.get(Problem, item.problem_id)
                if not problem:
                    item.status = "failed"; item.error_summary = "Problem record no longer exists."; item.attempt_count = MAX_ATTEMPTS
                    db.commit(); _update_job_counts(db, db.get(GenerationJob, job_id)); continue
                item.status = "running"; item.attempt_count += 1; item.started_at = item.started_at or utcnow(); item.heartbeat_at = utcnow(); db.commit()
                stop_heartbeat = threading.Event()
                heartbeat_thread = threading.Thread(target=_heartbeat_worker,
                    args=(session_factory, job_id, item.id, stop_heartbeat), daemon=True)
                heartbeat_thread.start()
                try:
                    response = client.post(f"{settings.ollama_base_url}/api/generate", json={
                        "model": job_snapshot["model_tag"], "prompt": _prompt(problem), "stream": False,
                        "options": job_snapshot["parameters"]})
                    response.raise_for_status()
                    payload = response.json()
                    raw = payload.get("response")
                    if not isinstance(raw, str) or not raw.strip(): raise ValueError("Ollama returned an empty response.")
                    trace_data = TraceCreate(problem_id=problem.id, source_namespace="ollama:" + job_snapshot["model_tag"][:110],
                        external_id=item.generation_key, generation_key=item.generation_key,
                        model_name=job_snapshot["model_tag"], model_version=payload.get("model"), generation_source="ollama",
                        raw_trace=raw, generation_metadata={"job_id": job_id, "prompt_version": job_snapshot["prompt_version"],
                            "parameters": job_snapshot["parameters"], "created_at": utcnow().isoformat()})
                    trace = create_trace(db, trace_data, commit=False)
                    item = db.get(GenerationJobItem, item.id)
                    item.status = "succeeded"; item.trace_id = trace.id; item.completed_at = utcnow(); item.heartbeat_at = utcnow(); item.error_summary = None
                    db.commit()
                except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                    db.rollback(); item = db.get(GenerationJobItem, item.id)
                    item.status = "pending" if item.attempt_count < MAX_ATTEMPTS else "failed"
                    item.error_summary = str(exc).replace(settings.secret_key, "[redacted]")[:500]
                    item.heartbeat_at = utcnow()
                    db.commit()
                finally:
                    stop_heartbeat.set()
                    heartbeat_thread.join(timeout=1.0)
                _update_job_counts(db, db.get(GenerationJob, job_id))
    except Exception as exc:
        logger.exception("Generation job worker failed", extra={"event": "generation_worker_error",
            "job_id": job_id, "exception_type": type(exc).__name__})
        with session_factory() as db:
            job = db.get(GenerationJob, job_id)
            if job:
                job.status = "interrupted"; job.heartbeat_at = utcnow()
                for item in db.scalars(select(GenerationJobItem).where(GenerationJobItem.job_id == job_id, GenerationJobItem.status == "running")).all():
                    item.status = "failed" if item.attempt_count >= MAX_ATTEMPTS else "pending"
                    item.error_summary = "Worker interrupted; safe to resume." if item.status == "pending" else "Worker stopped during the final permitted attempt."
                db.commit()
        return
    with session_factory() as db:
        job = db.get(GenerationJob, job_id)
        if job:
            _update_job_counts(db, job)


def run_generation_job(job_id: str, session_factory=SessionLocal, client_factory=httpx.Client) -> None:
    """Serialize generation work through one worker lock in this application process."""
    with _WORKER_LOCK:
        _run_generation_job(job_id, session_factory=session_factory, client_factory=client_factory)
