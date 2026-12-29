"""Versioned, immutable JSONL dataset release export/import."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    Annotation,
    AnnotationRevision,
    CheckerResult,
    CheckerRun,
    DatasetRelease,
    DatasetReleaseRecord,
    Problem,
    ProjectSettings,
    Resolution,
    ResolutionRevision,
    ReviewAssignment,
    Trace,
    TraceRevision,
    TraceStep,
    User,
)

DATASET_NAME = "reasoning-trace-review-studio"
DATASET_VERSION = "1.0.0"
SCHEMA_VERSION = 1


class DatasetFormatError(ValueError):
    pass


class DatasetConflictError(ValueError):
    pass


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _safe_export_label(user: User | None) -> str:
    if user is None:
        return "Reviewer"
    label = (user.export_label or "Reviewer").strip()[:80]
    username = (user.username or "").strip()
    if username and username.casefold() in label.casefold():
        return {"admin": "Administrator", "adjudicator": "Adjudicator", "annotator": "Reviewer"}.get(user.role, "Reviewer")
    return label or "Reviewer"


def _snapshot_record(db: Session, revision: TraceRevision) -> dict:
    trace = db.get(Trace, revision.trace_id)
    problem = db.get(Problem, trace.problem_id) if trace else None
    if trace is None or problem is None:
        raise DatasetFormatError(f"Trace revision {revision.id} has missing source records.")
    steps = db.scalars(select(TraceStep).where(TraceStep.trace_revision_id == revision.id).order_by(TraceStep.step_number)).all()
    assignments = db.scalars(select(ReviewAssignment).where(ReviewAssignment.trace_revision_id == revision.id).order_by(ReviewAssignment.review_slot)).all()
    review_records = []
    for assignment in assignments:
        annotation = db.scalar(select(Annotation).where(
            Annotation.trace_revision_id == revision.id,
            Annotation.annotator_user_id == assignment.annotator_user_id,
        ))
        snapshots = []
        if annotation:
            rows = db.scalars(select(AnnotationRevision).where(
                AnnotationRevision.annotation_id == annotation.id
            ).order_by(AnnotationRevision.revision_number)).all()
            snapshots = [{
                "source_annotation_revision_id": row.id,
                "revision_number": row.revision_number,
                "status": row.status,
                "outcome": row.outcome,
                "first_wrong_step_id": row.first_wrong_step_id,
                "error_category": row.error_category,
                "review_note": row.review_note,
                "schema_version": row.schema_version,
                "actor_reviewer_id": row.actor_user_id,
                "idempotency_key": row.idempotency_key,
                "snapshot_json": row.snapshot_json,
                "created_at": _dt(row.created_at),
            } for row in rows]
        reviewer = db.get(User, assignment.annotator_user_id)
        review_records.append({
            "source_assignment_id": assignment.id,
            "review_slot": assignment.review_slot,
            "reviewer": {
                "reviewer_id": assignment.annotator_user_id,
                "export_label": _safe_export_label(reviewer),
                "role": reviewer.role if reviewer else "annotator",
            },
            "assignment_status": assignment.status,
            "assignment_source": assignment.assignment_source,
            "assigned_by_reviewer_id": assignment.assigned_by_user_id,
            "assigned_at": _dt(assignment.assigned_at),
            "started_at": _dt(assignment.started_at),
            "completed_at": _dt(assignment.completed_at),
            "annotation": ({
                "source_annotation_id": annotation.id,
                "status": annotation.status,
                "outcome": annotation.outcome,
                "first_wrong_step_id": annotation.first_wrong_step_id,
                "error_category": annotation.error_category,
                "review_note": annotation.review_note,
                "version": annotation.version,
                "created_at": _dt(annotation.created_at),
                "updated_at": _dt(annotation.updated_at),
                "submitted_at": _dt(annotation.submitted_at),
            } if annotation else None),
            "annotation_revisions": snapshots,
        })
    resolution = db.scalar(select(Resolution).where(Resolution.trace_revision_id == revision.id))
    resolution_data = None
    if resolution:
        history = db.scalars(select(ResolutionRevision).where(
            ResolutionRevision.resolution_id == resolution.id
        ).order_by(ResolutionRevision.revision_number)).all()
        resolution_data = {
            "adjudicator": {
                "reviewer_id": resolution.adjudicator_user_id,
                "export_label": (_safe_export_label(db.get(User, resolution.adjudicator_user_id))),
                "role": "adjudicator",
            },
            "source_resolution_id": resolution.id,
            "current_revision_number": resolution.current_revision_number,
            "source_annotation_a_revision_id": resolution.source_annotation_a_revision_id,
            "source_annotation_b_revision_id": resolution.source_annotation_b_revision_id,
            "outcome": resolution.final_outcome,
            "first_wrong_step_id": resolution.final_first_wrong_step_id,
            "error_category": resolution.final_error_type,
            "rationale": resolution.rationale,
            "created_at": _dt(resolution.created_at),
            "updated_at": _dt(resolution.updated_at),
            "history": [{
                "source_resolution_revision_id": row.id,
                "revision_number": row.revision_number,
                "outcome": row.final_outcome,
                "first_wrong_step_id": row.final_first_wrong_step_id,
                "error_category": row.final_error_type,
                "rationale": row.rationale,
                "change_reason": row.change_reason,
                "changed_by_reviewer_id": row.changed_by_user_id,
                "snapshot_json": row.snapshot_json,
                "created_at": _dt(row.created_at),
            } for row in history],
        }
    checker_runs = db.scalars(select(CheckerRun).where(
        CheckerRun.trace_revision_id == revision.id
    ).order_by(CheckerRun.created_at, CheckerRun.id)).all()
    checker_data = []
    for run in checker_runs:
        results = db.scalars(select(CheckerResult).where(
            CheckerResult.checker_run_id == run.id
        ).order_by(CheckerResult.step_id, CheckerResult.checker_type, CheckerResult.id)).all()
        checker_data.append({
            "source_checker_run_id": run.id,
            "checker_version": run.checker_version,
            "config_version": run.config_version,
            "status": run.status,
            "summary": json.loads(run.summary_json),
            "created_at": _dt(run.created_at),
            "results": [{
                "source_checker_result_id": result.id,
                "step_id": result.step_id,
                "checker_type": result.checker_type,
                "status": result.status,
                "candidate_text": result.candidate_text,
                "start_offset": result.start_offset,
                "end_offset": result.end_offset,
                "expression": result.expression,
                "observed_value": result.observed_value,
                "calculated_value": result.calculated_value,
                "finding_code": result.finding_code,
                "explanation": result.explanation,
                "details": json.loads(result.details_json),
                "created_at": _dt(result.created_at),
            } for result in results],
        })
    return {
        "record_type": "trace_revision",
        "source_ids": {"problem_id": problem.id, "trace_id": trace.id, "trace_revision_id": revision.id},
        "problem": {
            "source_namespace": problem.source_namespace,
            "external_id": problem.external_id,
            "question": problem.question,
            "reference_answer": problem.reference_answer,
            "source_name": problem.source_name,
            "source_license": problem.source_license,
            "source_revision": problem.source_revision,
            "metadata": json.loads(problem.metadata_json),
            "created_at": _dt(problem.created_at),
        },
        "trace": {
            "source_namespace": trace.source_namespace,
            "external_id": trace.external_id,
            "generation_key": trace.generation_key,
            "model_name": trace.model_name,
            "model_version": trace.model_version,
            "generation_source": trace.generation_source,
            "generation_metadata": json.loads(trace.generation_metadata_json),
            "original_trace_text": trace.original_trace_text,
            "current_revision_id": trace.current_revision_id,
            "created_at": _dt(trace.created_at),
        },
        "revision": {
            "revision_number": revision.revision_number,
            "raw_text_snapshot": revision.raw_text_snapshot,
            "splitter_version": revision.splitter_version,
            "edit_reason": revision.edit_reason,
            "created_by_user_id": revision.created_by_user_id,
            "created_at": _dt(revision.created_at),
        },
        "steps": [{"source_step_id": step.id, "step_number": step.step_number, "content": step.content,
                   "created_at": _dt(step.created_at)} for step in steps],
        "reviews": review_records,
        "resolution": resolution_data,
        "checker_runs": checker_data,
    }


def build_dataset_jsonl(db: Session, actor: User) -> tuple[bytes, dict]:
    revisions = db.scalars(select(TraceRevision).order_by(TraceRevision.created_at, TraceRevision.id)).all()
    trace_records = [_snapshot_record(db, revision) for revision in revisions]
    identity_ids: set[str] = set()
    for record in trace_records:
        for review in record.get("reviews", []):
            identity_ids.add(review["reviewer"]["reviewer_id"])
            if review.get("assigned_by_reviewer_id"):
                identity_ids.add(review["assigned_by_reviewer_id"])
            for snapshot in review.get("annotation_revisions", []):
                if snapshot.get("actor_reviewer_id"):
                    identity_ids.add(snapshot["actor_reviewer_id"])
        if record["revision"].get("created_by_user_id"):
            identity_ids.add(record["revision"]["created_by_user_id"])
        resolution = record.get("resolution")
        if resolution:
            identity_ids.add(resolution["adjudicator"]["reviewer_id"])
            for history in resolution.get("history", []):
                if history.get("changed_by_reviewer_id"):
                    identity_ids.add(history["changed_by_reviewer_id"])
    project_settings = db.get(ProjectSettings, 1)
    if project_settings:
        if project_settings.candidate_reviewer_user_id:
            identity_ids.add(project_settings.candidate_reviewer_user_id)
        if project_settings.updated_by_user_id:
            identity_ids.add(project_settings.updated_by_user_id)
    identity_records = []
    for identity_id in sorted(identity_ids):
        identity = db.get(User, identity_id)
        if identity is None:
            raise DatasetFormatError(f"Referenced reviewer identity {identity_id} is missing.")
        identity_records.append({"record_type": "reviewer_identity", "reviewer_id": identity.id,
                                 "export_label": _safe_export_label(identity), "role": identity.role})
    settings_records = ([{
        "record_type": "project_settings",
        "candidate_reviewer_user_id": project_settings.candidate_reviewer_user_id,
        "updated_by_user_id": project_settings.updated_by_user_id,
        "updated_at": _dt(project_settings.updated_at),
    }] if project_settings else [])
    records = identity_records + settings_records + trace_records
    if len(records) > get_settings().max_import_records:
        raise DatasetFormatError("Dataset export exceeds the configured record-count limit; narrow the dataset before exporting.")
    data_lines = [_json(record) for record in records]
    if any(len(line.encode("utf-8")) > get_settings().max_jsonl_line_bytes for line in data_lines):
        raise DatasetFormatError("A dataset record exceeds the configured JSONL line limit and cannot be safely re-imported.")
    content = ("\n".join(data_lines) + ("\n" if data_lines else "")).encode("utf-8")
    content_hash = hashlib.sha256(content).hexdigest()
    manifest = {
        "record_type": "manifest",
        "dataset_name": DATASET_NAME,
        "dataset_version": f"{DATASET_VERSION}+sha256.{content_hash[:12]}",
        "schema_version": SCHEMA_VERSION,
        "release_id": str(uuid4()),
        "exported_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "exported_by": _safe_export_label(actor),
        "record_count": len(records),
        "content_sha256": content_hash,
        "identity_policy": "opaque-non-login-reviewer-identities",
    }
    manifest_line = _json(manifest)
    if len(manifest_line.encode("utf-8")) > get_settings().max_jsonl_line_bytes:
        raise DatasetFormatError("Dataset manifest exceeds the configured JSONL line limit.")
    payload = (manifest_line + "\n").encode("utf-8") + content
    if len(payload) > get_settings().max_upload_bytes:
        raise DatasetFormatError("Dataset export exceeds the configured file-size limit and cannot be re-imported under current settings.")
    return payload, manifest


def _validate_record(record: object, line: int) -> dict:
    if not isinstance(record, dict):
        raise DatasetFormatError(f"Line {line}: record must be a JSON object.")
    if record.get("record_type") == "reviewer_identity":
        if (not isinstance(record.get("reviewer_id"), str) or not record["reviewer_id"].strip()
                or not isinstance(record.get("export_label"), str)
                or record.get("role") not in {"admin", "annotator", "adjudicator"}):
            raise DatasetFormatError(f"Line {line}: invalid reviewer identity record.")
        if len(_json(record).encode("utf-8")) > get_settings().max_jsonl_line_bytes:
            raise DatasetFormatError(f"Line {line}: record exceeds the configured JSONL line limit.")
        return record
    if record.get("record_type") == "project_settings":
        for field in ("candidate_reviewer_user_id", "updated_by_user_id"):
            if record.get(field) is not None and not isinstance(record[field], str):
                raise DatasetFormatError(f"Line {line}: invalid project settings identity reference.")
        if len(_json(record).encode("utf-8")) > get_settings().max_jsonl_line_bytes:
            raise DatasetFormatError(f"Line {line}: record exceeds the configured JSONL line limit.")
        return record
    if record.get("record_type") != "trace_revision":
        raise DatasetFormatError(f"Line {line}: expected reviewer_identity, project_settings or trace_revision record.")
    for field in ("source_ids", "problem", "trace", "revision"):
        if not isinstance(record.get(field), dict):
            raise DatasetFormatError(f"Line {line}: {field} must be an object.")
    source_ids = record["source_ids"]
    if any(not isinstance(source_ids.get(key), str) or not source_ids[key].strip()
           for key in ("problem_id", "trace_id", "trace_revision_id")):
        raise DatasetFormatError(f"Line {line}: source_ids must contain problem_id, trace_id and trace_revision_id.")
    revision_data = record["revision"]
    if (not isinstance(revision_data.get("revision_number"), int)
            or isinstance(revision_data.get("revision_number"), bool)
            or revision_data["revision_number"] < 1
            or not isinstance(revision_data.get("raw_text_snapshot"), str)):
        raise DatasetFormatError(f"Line {line}: invalid trace revision metadata.")
    if not isinstance(record.get("steps"), list) or not record["steps"]:
        raise DatasetFormatError(f"Line {line}: steps must be a non-empty array.")
    if len(record["steps"]) > get_settings().max_steps_per_revision:
        raise DatasetFormatError(f"Line {line}: too many steps.")
    step_ids = set()
    for index, step in enumerate(record["steps"], 1):
        if (not isinstance(step, dict) or not isinstance(step.get("step_number"), int)
                or isinstance(step.get("step_number"), bool) or not isinstance(step.get("content"), str)
                or not step["content"].strip() or not isinstance(step.get("source_step_id"), str)
                or not step["source_step_id"].strip()):
            raise DatasetFormatError(f"Line {line}: invalid step {index}.")
        if step["step_number"] != index or step["source_step_id"] in step_ids:
            raise DatasetFormatError(f"Line {line}: step numbers must be consecutive and source step IDs unique.")
        if len(step["content"]) > get_settings().max_step_chars:
            raise DatasetFormatError(f"Line {line}: step {index} exceeds the configured text limit.")
        step_ids.add(step["source_step_id"])
    problem, trace = record["problem"], record["trace"]
    if not isinstance(problem.get("question"), str) or not problem["question"].strip():
        raise DatasetFormatError(f"Line {line}: problem.question is required.")
    if len(problem["question"]) > get_settings().max_question_chars:
        raise DatasetFormatError(f"Line {line}: problem.question exceeds the configured text limit.")
    if not isinstance(trace.get("model_name"), str) or not trace["model_name"].strip():
        raise DatasetFormatError(f"Line {line}: trace.model_name is required.")
    if not isinstance(trace.get("original_trace_text"), str) or not trace["original_trace_text"].strip():
        raise DatasetFormatError(f"Line {line}: trace.original_trace_text is required.")
    if len(trace["original_trace_text"]) > get_settings().max_trace_chars:
        raise DatasetFormatError(f"Line {line}: trace.original_trace_text exceeds the configured text limit.")
    reviews = record.get("reviews", [])
    if not isinstance(reviews, list) or len(reviews) > 2:
        raise DatasetFormatError(f"Line {line}: reviews must be an array with at most two reviewer slots.")
    slots = set()
    for review in reviews:
        if not isinstance(review, dict) or review.get("review_slot") not in (1, 2):
            raise DatasetFormatError(f"Line {line}: invalid reviewer slot.")
        if review["review_slot"] in slots:
            raise DatasetFormatError(f"Line {line}: duplicate reviewer slot.")
        slots.add(review["review_slot"])
        reviewer = review.get("reviewer")
        if (not isinstance(reviewer, dict) or not isinstance(reviewer.get("reviewer_id"), str)
                or not reviewer["reviewer_id"].strip() or reviewer.get("role") not in {"admin", "annotator", "adjudicator"}
                or not isinstance(review.get("source_assignment_id"), str) or not review["source_assignment_id"].strip()):
            raise DatasetFormatError(f"Line {line}: reviewer attribution or assignment ID is missing.")
        if (review.get("assignment_status") not in {"assigned", "in_progress", "submitted", "cancelled"}
                or review.get("assignment_source") not in {"admin", "legacy_backfill"}):
            raise DatasetFormatError(f"Line {line}: invalid assignment status or source.")
        annotation = review.get("annotation")
        if annotation is not None:
            if (not isinstance(annotation, dict) or not isinstance(annotation.get("source_annotation_id"), str)
                    or annotation.get("status") not in {"draft", "submitted", "withdrawn"}
                    or not isinstance(annotation.get("version"), int) or isinstance(annotation.get("version"), bool)
                    or annotation["version"] < 1):
                raise DatasetFormatError(f"Line {line}: invalid current annotation record.")
            current_step = annotation.get("first_wrong_step_id")
            if current_step is not None and current_step not in step_ids:
                raise DatasetFormatError(f"Line {line}: current annotation points to a step outside this revision.")
        snapshots = review.get("annotation_revisions", [])
        if not isinstance(snapshots, list):
            raise DatasetFormatError(f"Line {line}: annotation_revisions must be an array.")
        for snapshot in snapshots:
            if (not isinstance(snapshot, dict) or snapshot.get("status") not in {"draft", "submitted"}
                    or not isinstance(snapshot.get("source_annotation_revision_id"), str)):
                raise DatasetFormatError(f"Line {line}: invalid annotation snapshot.")
            outcome = snapshot.get("outcome")
            if outcome not in {None, "wrong_step", "no_error", "unclear", "unannotatable"}:
                raise DatasetFormatError(f"Line {line}: invalid annotation outcome.")
            wrong_step = snapshot.get("first_wrong_step_id")
            if wrong_step is not None and wrong_step not in step_ids:
                raise DatasetFormatError(f"Line {line}: annotation points to a step outside this revision.")
            if snapshot.get("error_category") not in {None, "arithmetic", "unit", "logic", "misread"}:
                raise DatasetFormatError(f"Line {line}: invalid annotation error category.")
            if snapshot["status"] == "submitted":
                valid_wrong = (outcome == "wrong_step" and wrong_step in step_ids and snapshot.get("error_category") is not None)
                valid_none = (outcome == "no_error" and wrong_step is None and snapshot.get("error_category") is None)
                if not (valid_wrong or valid_none):
                    raise DatasetFormatError(f"Line {line}: submitted annotation is not a definitive valid label.")
    resolution = record.get("resolution")
    if resolution is not None:
        if (not isinstance(resolution, dict) or resolution.get("outcome") not in {"wrong_step", "no_error"}
                or not isinstance(resolution.get("source_resolution_id"), str)
                or not isinstance(resolution.get("adjudicator"), dict)
                or not isinstance(resolution["adjudicator"].get("reviewer_id"), str)):
            raise DatasetFormatError(f"Line {line}: invalid adjudication resolution.")
        wrong_step = resolution.get("first_wrong_step_id")
        if resolution["outcome"] == "wrong_step":
            if wrong_step not in step_ids or resolution.get("error_category") not in {"arithmetic", "unit", "logic", "misread"}:
                raise DatasetFormatError(f"Line {line}: invalid wrong-step resolution.")
        elif wrong_step is not None or resolution.get("error_category") is not None:
            raise DatasetFormatError(f"Line {line}: No Error resolution cannot include a step or category.")
        if not isinstance(resolution.get("history", []), list):
            raise DatasetFormatError(f"Line {line}: resolution history must be an array.")
        for history in resolution.get("history", []):
            if (not isinstance(history, dict) or not isinstance(history.get("source_resolution_revision_id"), str)
                    or history.get("outcome") not in {"wrong_step", "no_error"}):
                raise DatasetFormatError(f"Line {line}: invalid resolution history snapshot.")
    checker_runs = record.get("checker_runs", [])
    if not isinstance(checker_runs, list):
        raise DatasetFormatError(f"Line {line}: checker_runs must be an array.")
    for run in checker_runs:
        if (not isinstance(run, dict) or not isinstance(run.get("results", []), list)
                or not isinstance(run.get("source_checker_run_id"), str)):
            raise DatasetFormatError(f"Line {line}: invalid checker run.")
        for result in run.get("results", []):
            if (not isinstance(result, dict) or result.get("step_id") not in step_ids
                    or not isinstance(result.get("source_checker_result_id"), str)
                    or result.get("checker_type") not in {"arithmetic", "unit"}
                    or result.get("status") not in {"flagged", "clear", "no_candidate", "inconclusive"}):
                raise DatasetFormatError(f"Line {line}: invalid checker result or cross-revision step reference.")
    try:
        encoded = _json(record).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise DatasetFormatError(f"Line {line}: record contains invalid JSON values.") from exc
    if len(encoded) > get_settings().max_jsonl_line_bytes:
        raise DatasetFormatError(f"Line {line}: record exceeds the configured JSONL line limit.")
    return record


def _parse_dt(value: str | None) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise DatasetFormatError("Timestamp fields must be ISO-8601 strings or null.")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise DatasetFormatError("Dataset contains an invalid ISO-8601 timestamp.") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _ensure_external_identity(db: Session, identity_id: str | None, label: str, role: str) -> None:
    if not identity_id:
        return
    if role not in {"admin", "annotator", "adjudicator"}:
        raise DatasetFormatError("Dataset contains an unsupported reviewer role.")
    existing = db.get(User, identity_id)
    if existing:
        # Existing local accounts retain their credentials and login state, but an
        # opaque-ID collision is accepted only when attribution metadata agrees.
        if existing.role != role or _safe_export_label(existing) != label:
            raise DatasetConflictError("An imported reviewer identity conflicts with an existing local/external identity.")
        return
    db.add(User(id=identity_id, username=f"external-{identity_id}", password_hash=None,
                account_type="external_identity", session_version=1, export_label=(label or "Reviewer")[:80],
                role=role, is_active=False))
    db.flush()


def _same(existing, values: dict) -> bool:
    for key, value in values.items():
        current = getattr(existing, key)
        if isinstance(value, datetime) and isinstance(current, datetime):
            if _dt(current) != _dt(value):
                return False
        elif key.endswith("_json") and isinstance(current, str) and isinstance(value, str):
            try:
                if _json(json.loads(current)) != _json(json.loads(value)):
                    return False
            except (ValueError, TypeError):
                if current != value:
                    return False
        elif current != value:
            return False
    return True


def _insert_or_compare(db: Session, model, row_id: str, values: dict, label: str) -> None:
    existing = db.get(model, row_id)
    if existing:
        if not _same(existing, values):
            raise DatasetConflictError(f"Conflicting {label} ID {row_id}; existing data was not overwritten.")
        return
    db.add(model(id=row_id, **values))
    db.flush()


def _restore_operational_records(db: Session, records: list[dict]) -> None:
    """Restore exact source IDs and relationships, preserving local credentials."""
    try:
        trace_records = [record for record in records if record.get("record_type") == "trace_revision"]
        identities: dict[str, tuple[str, str]] = {
            record["reviewer_id"]: (record["export_label"], record["role"])
            for record in records if record.get("record_type") == "reviewer_identity"
        }
        for record in records:
            if record.get("record_type") == "project_settings":
                for field in ("candidate_reviewer_user_id", "updated_by_user_id"):
                    if record.get(field) and record[field] not in identities:
                        raise DatasetFormatError("Project settings reference a missing reviewer identity.")
        for record in trace_records:
            for review in record.get("reviews", []):
                reviewer = review["reviewer"]
                reviewer_identity = (reviewer.get("export_label", "Reviewer"), reviewer.get("role", "annotator"))
                if reviewer["reviewer_id"] in identities and identities[reviewer["reviewer_id"]] != reviewer_identity:
                    raise DatasetFormatError("Reviewer identity records disagree within the dataset.")
                identities.setdefault(reviewer["reviewer_id"], reviewer_identity)
                assigned_by = review.get("assigned_by_reviewer_id")
                if assigned_by:
                    identities.setdefault(assigned_by, ("Imported administrator", "admin"))
                for snapshot in review.get("annotation_revisions", []):
                    actor_id = snapshot.get("actor_reviewer_id")
                    if actor_id:
                        identities.setdefault(actor_id, ("Reviewer", "annotator"))
            resolution = record.get("resolution")
            if resolution:
                adjudicator = resolution.get("adjudicator", {})
                if adjudicator.get("reviewer_id"):
                    adjudicator_identity = (adjudicator.get("export_label", "Adjudicator"), "adjudicator")
                    if adjudicator["reviewer_id"] in identities and identities[adjudicator["reviewer_id"]] != adjudicator_identity:
                        raise DatasetFormatError("Adjudicator identity records disagree within the dataset.")
                    identities.setdefault(adjudicator["reviewer_id"], adjudicator_identity)
                for history in resolution.get("history", []):
                    changed_by = history.get("changed_by_reviewer_id")
                    if changed_by:
                        identities.setdefault(changed_by, ("Adjudicator", "adjudicator"))
            created_by = record.get("revision", {}).get("created_by_user_id")
            if created_by:
                identities.setdefault(created_by, ("Imported administrator", "admin"))
        for identity_id, (label, role) in identities.items():
            _ensure_external_identity(db, identity_id, label, role)
        for settings_record in (row for row in records if row.get("record_type") == "project_settings"):
            values = {"candidate_reviewer_user_id": settings_record.get("candidate_reviewer_user_id"),
                      "updated_by_user_id": settings_record.get("updated_by_user_id"),
                      "updated_at": _parse_dt(settings_record.get("updated_at")) or datetime.now(UTC)}
            existing_settings = db.get(ProjectSettings, 1)
            if existing_settings:
                if not _same(existing_settings, values):
                    raise DatasetConflictError("Project settings conflict with the imported dataset; existing settings were not overwritten.")
            else:
                db.add(ProjectSettings(id=1, **values)); db.flush()

        current_revision_targets: dict[str, str | None] = {}
        for record in trace_records:
            ids = record["source_ids"]
            problem_data, trace_data, revision_data = record["problem"], record["trace"], record["revision"]
            problem_id, trace_id, revision_id = ids["problem_id"], ids["trace_id"], ids["trace_revision_id"]
            problem_values = {
                "source_namespace": problem_data.get("source_namespace"), "external_id": problem_data.get("external_id"),
                "question": problem_data["question"], "reference_answer": problem_data.get("reference_answer"),
                "source_name": problem_data.get("source_name"), "source_license": problem_data.get("source_license"),
                "source_revision": problem_data.get("source_revision"),
                "metadata_json": json.dumps(problem_data.get("metadata", {}), ensure_ascii=False, sort_keys=True),
                "created_at": _parse_dt(problem_data.get("created_at")) or datetime.now(UTC),
            }
            _insert_or_compare(db, Problem, problem_id, problem_values, "problem")
            trace_values = {
                "problem_id": problem_id, "source_namespace": trace_data.get("source_namespace"),
                "external_id": trace_data.get("external_id"), "generation_key": trace_data.get("generation_key"),
                "model_name": trace_data["model_name"], "model_version": trace_data.get("model_version"),
                "generation_source": trace_data.get("generation_source", "imported"),
                "generation_metadata_json": json.dumps(trace_data.get("generation_metadata", {}), ensure_ascii=False, sort_keys=True),
                "original_trace_text": trace_data["original_trace_text"], "current_revision_id": None,
                "created_at": _parse_dt(trace_data.get("created_at")) or datetime.now(UTC),
            }
            existing_trace = db.get(Trace, trace_id)
            if existing_trace:
                compare = dict(trace_values)
                compare.pop("current_revision_id")
                if not _same(existing_trace, compare):
                    raise DatasetConflictError(f"Conflicting trace ID {trace_id}; existing data was not overwritten.")
            else:
                db.add(Trace(id=trace_id, **trace_values)); db.flush()
            current_target = trace_data.get("current_revision_id")
            if current_target:
                previous = current_revision_targets.setdefault(trace_id, current_target)
                if previous != current_target:
                    raise DatasetFormatError("Trace records disagree about their current revision pointer.")
            revision_values = {
                "trace_id": trace_id, "revision_number": revision_data["revision_number"],
                "raw_text_snapshot": revision_data["raw_text_snapshot"],
                "splitter_version": revision_data.get("splitter_version"),
                "edit_reason": revision_data.get("edit_reason"),
                "created_by_user_id": revision_data.get("created_by_user_id"),
                "created_at": _parse_dt(revision_data.get("created_at")) or datetime.now(UTC),
            }
            _insert_or_compare(db, TraceRevision, revision_id, revision_values, "trace revision")
            for step in record["steps"]:
                step_values = {"trace_revision_id": revision_id, "step_number": step["step_number"],
                               "content": step["content"],
                               "created_at": _parse_dt(step.get("created_at")) or datetime.now(UTC)}
                _insert_or_compare(db, TraceStep, step["source_step_id"], step_values, "trace step")

        # Restore assignments before annotation rows because annotations are assignment-scoped.
        for record in trace_records:
            revision_id = record["source_ids"]["trace_revision_id"]
            for review in record.get("reviews", []):
                reviewer = review["reviewer"]
                assignment_values = {
                    "trace_revision_id": revision_id, "annotator_user_id": reviewer["reviewer_id"],
                    "review_slot": review["review_slot"], "assigned_by_user_id": review.get("assigned_by_reviewer_id"),
                    "assignment_source": review.get("assignment_source", "admin"),
                    "status": review["assignment_status"], "assigned_at": _parse_dt(review.get("assigned_at")) or datetime.now(UTC),
                    "started_at": _parse_dt(review.get("started_at")), "completed_at": _parse_dt(review.get("completed_at")),
                }
                _insert_or_compare(db, ReviewAssignment, review["source_assignment_id"], assignment_values, "review assignment")
                annotation = review.get("annotation")
                if annotation:
                    annotation_values = {
                        "trace_revision_id": revision_id, "annotator_user_id": reviewer["reviewer_id"],
                        "status": annotation["status"], "outcome": annotation.get("outcome"),
                        "first_wrong_step_id": annotation.get("first_wrong_step_id"),
                        "error_category": annotation.get("error_category"), "review_note": annotation.get("review_note"),
                        "version": annotation["version"],
                        "created_at": _parse_dt(annotation.get("created_at")) or datetime.now(UTC),
                        "updated_at": _parse_dt(annotation.get("updated_at")) or datetime.now(UTC),
                        "submitted_at": _parse_dt(annotation.get("submitted_at")),
                    }
                    _insert_or_compare(db, Annotation, annotation["source_annotation_id"], annotation_values, "annotation")
                for snapshot in review.get("annotation_revisions", []):
                    snapshot_values = {
                        "annotation_id": annotation["source_annotation_id"], "trace_revision_id": revision_id,
                        "revision_number": snapshot["revision_number"], "status": snapshot["status"],
                        "outcome": snapshot.get("outcome"), "first_wrong_step_id": snapshot.get("first_wrong_step_id"),
                        "error_category": snapshot.get("error_category"), "review_note": snapshot.get("review_note"),
                        "actor_user_id": snapshot.get("actor_reviewer_id") or reviewer["reviewer_id"],
                        "idempotency_key": snapshot.get("idempotency_key"),
                        "schema_version": snapshot.get("schema_version", 1),
                        "snapshot_json": snapshot.get("snapshot_json") or "{}",
                        "created_at": _parse_dt(snapshot.get("created_at")) or datetime.now(UTC),
                    }
                    _insert_or_compare(db, AnnotationRevision, snapshot["source_annotation_revision_id"], snapshot_values, "annotation revision")

        for record in trace_records:
            revision_id = record["source_ids"]["trace_revision_id"]
            for run in record.get("checker_runs", []):
                run_values = {"trace_revision_id": revision_id, "checker_version": run["checker_version"],
                              "config_version": run["config_version"], "status": run["status"],
                              "summary_json": json.dumps(run.get("summary", {}), ensure_ascii=True, sort_keys=True),
                              "created_at": _parse_dt(run.get("created_at")) or datetime.now(UTC)}
                _insert_or_compare(db, CheckerRun, run["source_checker_run_id"], run_values, "checker run")
                for result in run.get("results", []):
                    result_values = {"checker_run_id": run["source_checker_run_id"], "trace_revision_id": revision_id,
                        "step_id": result["step_id"], "checker_type": result["checker_type"], "status": result["status"],
                        "candidate_text": result.get("candidate_text"), "start_offset": result.get("start_offset"),
                        "end_offset": result.get("end_offset"), "expression": result.get("expression"),
                        "observed_value": result.get("observed_value"), "calculated_value": result.get("calculated_value"),
                        "finding_code": result.get("finding_code"), "explanation": result.get("explanation"),
                        "details_json": json.dumps(result.get("details", {}), ensure_ascii=True, sort_keys=True),
                        "created_at": _parse_dt(result.get("created_at")) or datetime.now(UTC)}
                    _insert_or_compare(db, CheckerResult, result["source_checker_result_id"], result_values, "checker result")

        for record in trace_records:
            revision_id = record["source_ids"]["trace_revision_id"]
            resolution = record.get("resolution")
            if not resolution:
                continue
            adjudicator = resolution["adjudicator"]
            resolution_values = {
                "trace_revision_id": revision_id, "adjudicator_user_id": adjudicator["reviewer_id"],
                "source_annotation_a_revision_id": resolution["source_annotation_a_revision_id"],
                "source_annotation_b_revision_id": resolution["source_annotation_b_revision_id"],
                "current_revision_number": resolution.get("current_revision_number", 1),
                "final_outcome": resolution["outcome"], "final_first_wrong_step_id": resolution.get("first_wrong_step_id"),
                "final_error_type": resolution.get("error_category"), "rationale": resolution["rationale"],
                "created_at": _parse_dt(resolution.get("created_at")) or datetime.now(UTC),
                "updated_at": _parse_dt(resolution.get("updated_at")) or _parse_dt(resolution.get("created_at")) or datetime.now(UTC),
            }
            _insert_or_compare(db, Resolution, resolution["source_resolution_id"], resolution_values, "resolution")
            for history in resolution.get("history", []):
                history_values = {
                    "resolution_id": resolution["source_resolution_id"], "trace_revision_id": revision_id,
                    "revision_number": history["revision_number"],
                    "source_annotation_a_revision_id": resolution["source_annotation_a_revision_id"],
                    "source_annotation_b_revision_id": resolution["source_annotation_b_revision_id"],
                    "final_outcome": history["outcome"], "final_first_wrong_step_id": history.get("first_wrong_step_id"),
                    "final_error_type": history.get("error_category"), "rationale": history["rationale"],
                    "snapshot_json": history.get("snapshot_json") or "{}",
                    "changed_by_user_id": history.get("changed_by_reviewer_id") or adjudicator["reviewer_id"],
                    "change_reason": history.get("change_reason"),
                    "created_at": _parse_dt(history.get("created_at")) or datetime.now(UTC),
                }
                _insert_or_compare(db, ResolutionRevision, history["source_resolution_revision_id"], history_values, "resolution revision")

        for trace_id, current_revision_id in current_revision_targets.items():
            if current_revision_id and db.get(TraceRevision, current_revision_id) is None:
                raise DatasetFormatError("Trace current_revision_id does not resolve to an imported or existing revision.")
            trace = db.get(Trace, trace_id)
            if trace and current_revision_id:
                if trace.current_revision_id not in (None, current_revision_id):
                    raise DatasetConflictError(f"Trace {trace_id} has a different current revision pointer.")
                trace.current_revision_id = current_revision_id
        db.flush()
    except (DatasetFormatError, DatasetConflictError):
        raise
    except Exception as exc:
        raise DatasetConflictError("Dataset records conflict with existing database constraints or identities; no records were overwritten.") from exc


def import_dataset_release(db: Session, raw: bytes, actor: User) -> dict:
    settings = get_settings()
    if len(raw) > settings.max_upload_bytes:
        raise DatasetFormatError(f"Upload exceeds the {settings.max_upload_bytes}-byte limit.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DatasetFormatError("Dataset must be valid UTF-8.") from exc
    lines = text.splitlines()
    if not lines or not lines[0].strip():
        raise DatasetFormatError("Dataset is empty or missing its manifest.")
    if any(not line.strip() for line in lines):
        raise DatasetFormatError("Blank lines are not allowed in a canonical dataset JSONL file.")
    if len(lines[0].encode("utf-8")) > settings.max_jsonl_line_bytes:
        raise DatasetFormatError("Manifest exceeds the configured JSONL line limit.")
    if len(lines) - 1 > settings.max_import_records:
        raise DatasetFormatError("Dataset exceeds the configured record limit.")
    try:
        manifest = json.loads(lines[0], parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise DatasetFormatError("The first JSONL line must be a valid manifest.") from exc
    if not isinstance(manifest, dict) or manifest.get("record_type") != "manifest":
        raise DatasetFormatError("The first JSONL line must be a dataset manifest.")
    if (manifest.get("dataset_name") != DATASET_NAME or isinstance(manifest.get("schema_version"), bool)
            or manifest.get("schema_version") != SCHEMA_VERSION):
        raise DatasetFormatError("Unsupported dataset name or schema version. This installation accepts schema version 1 only.")
    dataset_version = manifest.get("dataset_version")
    if not isinstance(dataset_version, str) or not dataset_version.startswith(f"{DATASET_VERSION}+sha256.") or len(dataset_version) != len(f"{DATASET_VERSION}+sha256.") + 12:
        raise DatasetFormatError("Unsupported dataset version; expected a content-addressed 1.0.0 release.")
    release_id = manifest.get("release_id")
    if not isinstance(release_id, str) or not release_id or len(release_id) > 80:
        raise DatasetFormatError("Manifest release_id is missing or invalid.")
    records = []
    for line_no, line in enumerate(lines[1:], 2):
        if len(line.encode("utf-8")) > settings.max_jsonl_line_bytes:
            raise DatasetFormatError(f"Line {line_no}: exceeds the configured JSONL line limit.")
        try:
            record = json.loads(line, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
        except (json.JSONDecodeError, ValueError, RecursionError) as exc:
            raise DatasetFormatError(f"Line {line_no}: invalid JSON.") from exc
        stack = [(record, 1)]
        while stack:
            node, depth = stack.pop()
            if depth > settings.max_json_depth:
                raise DatasetFormatError(f"Line {line_no}: JSON nesting exceeds the configured depth limit.")
            if isinstance(node, dict): stack.extend((child, depth + 1) for child in node.values())
            elif isinstance(node, list): stack.extend((child, depth + 1) for child in node)
        records.append(_validate_record(record, line_no))
    declared_identities = {}
    seen_settings = False
    seen_trace_revision = False
    seen_revision_ids = set()
    seen_revision_numbers = set()
    for record in records:
        kind = record.get("record_type")
        if kind == "reviewer_identity":
            if seen_settings or seen_trace_revision:
                raise DatasetFormatError("Reviewer identity records must precede settings and trace records.")
            identity_id = record["reviewer_id"]
            identity_value = (record["export_label"], record["role"])
            if identity_id in declared_identities:
                raise DatasetFormatError("Duplicate reviewer identity record.")
            declared_identities[identity_id] = identity_value
        elif kind == "project_settings":
            if seen_trace_revision or seen_settings:
                raise DatasetFormatError("Dataset may contain at most one project_settings record before trace records.")
            seen_settings = True
        elif kind == "trace_revision":
            seen_trace_revision = True
            revision_id = record["source_ids"]["trace_revision_id"]
            revision_key = (record["source_ids"]["trace_id"], record["revision"]["revision_number"])
            if revision_id in seen_revision_ids or revision_key in seen_revision_numbers:
                raise DatasetFormatError("Dataset contains duplicate trace revision IDs or revision numbers.")
            seen_revision_ids.add(revision_id)
            seen_revision_numbers.add(revision_key)
    for record in records:
        if record.get("record_type") == "project_settings":
            for field in ("candidate_reviewer_user_id", "updated_by_user_id"):
                if record.get(field) and record[field] not in declared_identities:
                    raise DatasetFormatError("Dataset is missing a project-settings reviewer identity record.")
            continue
        if record.get("record_type") != "trace_revision":
            continue
        referenced = set()
        for review in record.get("reviews", []):
            referenced.add(review["reviewer"]["reviewer_id"])
            if review.get("assigned_by_reviewer_id"):
                referenced.add(review["assigned_by_reviewer_id"])
            for snapshot in review.get("annotation_revisions", []):
                if snapshot.get("actor_reviewer_id"):
                    referenced.add(snapshot["actor_reviewer_id"])
        if record["revision"].get("created_by_user_id"):
            referenced.add(record["revision"]["created_by_user_id"])
        resolution = record.get("resolution")
        if resolution:
            referenced.add(resolution["adjudicator"]["reviewer_id"])
            referenced.update(history["changed_by_reviewer_id"] for history in resolution.get("history", []) if history.get("changed_by_reviewer_id"))
        if not referenced.issubset(declared_identities):
            raise DatasetFormatError("Dataset is missing one or more referenced reviewer identity records.")
    if isinstance(manifest.get("record_count"), bool) or not isinstance(manifest.get("record_count"), int) or manifest.get("record_count") != len(records):
        raise DatasetFormatError("Manifest record_count does not match the dataset body.")
    body = ("\n".join(_json(record) for record in records) + ("\n" if records else "")).encode("utf-8")
    digest = hashlib.sha256(body).hexdigest()
    if manifest.get("content_sha256") != digest:
        raise DatasetFormatError("Dataset checksum mismatch; file may be truncated or modified.")
    expected_dataset_version = f"{DATASET_VERSION}+sha256.{digest[:12]}"
    if manifest.get("dataset_version") != expected_dataset_version:
        raise DatasetFormatError("Dataset version does not match the content checksum.")
    existing = db.scalar(select(DatasetRelease).where(DatasetRelease.release_id == release_id))
    if existing:
        if existing.content_sha256 == digest:
            return {"release_id": existing.release_id, "status": "duplicate", "record_count": existing.record_count, "schema_version": existing.schema_version}
        raise DatasetConflictError("A release with this release_id already exists with different content.")
    try:
        _restore_operational_records(db, records)
        release = DatasetRelease(
            release_id=release_id, dataset_name=DATASET_NAME,
            dataset_version=manifest["dataset_version"], schema_version=SCHEMA_VERSION,
            content_sha256=digest, record_count=len(records),
            imported_by_user_id=actor.id, source_exported_at=manifest.get("exported_at"),
            source_exported_by=manifest.get("exported_by"), manifest_json=_json(manifest),
        )
        db.add(release)
        db.flush()
        for ordinal, record in enumerate(records, 1):
            db.add(DatasetReleaseRecord(release_id=release.id, ordinal=ordinal,
                                        record_type=record["record_type"], record_json=_json(record)))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"release_id": release.release_id, "status": "imported", "record_count": release.record_count, "schema_version": release.schema_version, "content_sha256": release.content_sha256}


def list_dataset_releases(db: Session) -> list[dict]:
    rows = db.scalars(select(DatasetRelease).order_by(DatasetRelease.imported_at.desc(), DatasetRelease.id)).all()
    return [{"release_id": row.release_id, "dataset_name": row.dataset_name,
             "dataset_version": row.dataset_version, "schema_version": row.schema_version,
             "record_count": row.record_count, "content_sha256": row.content_sha256,
             "imported_at": _dt(row.imported_at), "source_exported_at": row.source_exported_at,
             "source_exported_by": row.source_exported_by} for row in rows]


def build_archived_release_jsonl(db: Session, release_id: str) -> tuple[bytes, dict]:
    release = db.scalar(select(DatasetRelease).where(DatasetRelease.release_id == release_id))
    if release is None:
        raise DatasetFormatError("Dataset release not found.")
    rows = db.scalars(select(DatasetReleaseRecord).where(
        DatasetReleaseRecord.release_id == release.id
    ).order_by(DatasetReleaseRecord.ordinal)).all()
    manifest = json.loads(release.manifest_json)
    body = "\n".join(row.record_json for row in rows) + ("\n" if rows else "")
    if hashlib.sha256(body.encode("utf-8")).hexdigest() != release.content_sha256:
        raise DatasetConflictError("Archived release failed its stored checksum verification.")
    return (_json(manifest) + "\n" + body).encode("utf-8"), manifest
