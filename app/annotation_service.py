import json

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload
from sqlalchemy.orm.exc import StaleDataError

from app.models import (
    Annotation,
    AnnotationRevision,
    ReviewAssignment,
    TraceRevision,
    TraceStep,
    User,
    utcnow,
)


class AnnotationConflict(Exception): pass
class AnnotationNotFound(Exception): pass
class AnnotationForbidden(Exception): pass
class AnnotationInvalid(Exception): pass


def workspace_data(db: Session, revision_id: str, user: User):
    revision = db.scalar(select(TraceRevision).options(joinedload(TraceRevision.steps), joinedload(TraceRevision.trace)).where(TraceRevision.id == revision_id))
    if not revision: raise AnnotationNotFound("Trace revision not found.")
    assignments = db.scalars(select(ReviewAssignment).where(ReviewAssignment.trace_revision_id == revision_id)).all()
    assignment = next((a for a in assignments if a.annotator_user_id == user.id and a.status != "cancelled"), None)
    if not assignment:
        raise AnnotationForbidden("You do not have an active reviewer assignment for this trace revision.")
    annotation = db.scalar(select(Annotation).where(Annotation.trace_revision_id == revision_id, Annotation.annotator_user_id == user.id))
    if assignment and assignment.status == "submitted" and (not annotation or annotation.status != "submitted"):
        raise AnnotationConflict("Assignment state is inconsistent. Contact an administrator.")
    return revision, annotation


def _validate_payload(db: Session, revision_id: str, outcome, step_id, category):
    if outcome == "wrong_step":
        if not step_id or not category: raise AnnotationInvalid("Wrong Step requires a selected step and category before submission.")
        step = db.scalar(select(TraceStep.id).where(TraceStep.id == step_id, TraceStep.trace_revision_id == revision_id))
        if not step: raise AnnotationInvalid("Selected step does not belong to this trace revision.")
    elif outcome == "no_error":
        if step_id is not None or category is not None: raise AnnotationInvalid("No Error cannot include a step or category.")
    else:
        raise AnnotationInvalid("Only Wrong Step or No Error can be submitted as a definitive label.")


def save_draft(db: Session, revision_id: str, user: User, data):
    if not db.get(TraceRevision, revision_id): raise AnnotationNotFound("Trace revision not found.")
    if data.idempotency_key:
        prior = db.scalar(select(AnnotationRevision).where(AnnotationRevision.idempotency_key == data.idempotency_key))
        if prior:
            annotation = db.get(Annotation, prior.annotation_id)
            if annotation and annotation.annotator_user_id == user.id and prior.trace_revision_id == revision_id:
                same_payload = (prior.outcome == data.outcome and prior.first_wrong_step_id == data.first_wrong_step_id
                    and prior.error_category == data.error_category and prior.review_note == data.review_note)
                if same_payload and annotation.version == prior.revision_number:
                    return annotation, prior, True
            raise AnnotationConflict("Idempotency key was already used for a different or superseded operation.")
    if data.outcome == "wrong_step" and data.first_wrong_step_id:
        step = db.scalar(select(TraceStep.id).where(TraceStep.id == data.first_wrong_step_id, TraceStep.trace_revision_id == revision_id))
        if not step: raise AnnotationInvalid("Selected step does not belong to this trace revision.")
    elif data.outcome != "wrong_step" and (data.first_wrong_step_id is not None or data.error_category is not None):
        raise AnnotationInvalid("This outcome cannot include a step or category.")
    assignments = db.scalars(select(ReviewAssignment).where(ReviewAssignment.trace_revision_id == revision_id)).all()
    assignment = next((a for a in assignments if a.annotator_user_id == user.id and a.status != "cancelled"), None)
    if not assignment:
        raise AnnotationForbidden("You do not have an active reviewer assignment for this trace revision.")
    if assignment.status == "submitted":
        # A submitted reviewer may revise their own label; saving returns the slot to in-progress.
        assignment.status = "in_progress"; assignment.completed_at = None
    annotation = db.scalar(select(Annotation).where(Annotation.trace_revision_id == revision_id, Annotation.annotator_user_id == user.id))
    if annotation:
        if data.expected_version != annotation.version:
            raise AnnotationConflict("This annotation changed since you opened it. Reload before saving.")
        annotation.status = "draft"; annotation.outcome = data.outcome
        annotation.first_wrong_step_id = data.first_wrong_step_id; annotation.error_category = data.error_category
        annotation.review_note = data.review_note; annotation.version += 1; annotation.submitted_at = None
        annotation.updated_at = utcnow()
    else:
        if data.expected_version is not None:
            raise AnnotationConflict("Annotation does not yet exist. Reload before saving.")
        annotation = Annotation(trace_revision_id=revision_id, annotator_user_id=user.id, status="draft",
            outcome=data.outcome, first_wrong_step_id=data.first_wrong_step_id, error_category=data.error_category,
            review_note=data.review_note, version=1)
        db.add(annotation)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise AnnotationConflict("Draft creation conflicted. Reload before saving.") from exc
    revision_number = (db.scalar(select(AnnotationRevision.revision_number).where(AnnotationRevision.annotation_id == annotation.id).order_by(AnnotationRevision.revision_number.desc()).limit(1)) or 0) + 1
    snapshot = {"schema_version": 1, "annotation_id": annotation.id, "trace_revision_id": revision_id,
        "revision_number": revision_number, "status": "draft", "outcome": data.outcome,
        "first_wrong_step_id": data.first_wrong_step_id, "error_category": data.error_category,
        "review_note": data.review_note, "actor_user_id": user.id}
    history = AnnotationRevision(annotation_id=annotation.id, trace_revision_id=revision_id, revision_number=revision_number,
        status="draft", outcome=data.outcome, first_wrong_step_id=data.first_wrong_step_id,
        error_category=data.error_category, review_note=data.review_note, actor_user_id=user.id,
        idempotency_key=data.idempotency_key, schema_version=1, snapshot_json=json.dumps(snapshot, ensure_ascii=False, sort_keys=True))
    db.add(history)
    if assignment and assignment.status == "assigned":
        assignment.status = "in_progress"; assignment.started_at = utcnow()
    try: db.commit()
    except (IntegrityError, StaleDataError) as exc:
        db.rollback(); raise AnnotationConflict("Another reviewer saved this trace first, or the annotation changed concurrently. Reload the queue.") from exc
    db.refresh(annotation); db.refresh(history)
    return annotation, history, False


def submit_annotation(db: Session, revision_id: str, user: User, expected_version: int, idempotency_key: str):
    prior = db.scalar(select(AnnotationRevision).where(AnnotationRevision.idempotency_key == idempotency_key))
    if prior:
        annotation = db.get(Annotation, prior.annotation_id)
        if (annotation and annotation.annotator_user_id == user.id and prior.trace_revision_id == revision_id
                and prior.status == "submitted" and annotation.status == "submitted" and annotation.version == prior.revision_number):
            return annotation, prior, True
        raise AnnotationConflict("Idempotency key was already used for a different or superseded submission.")
    assignments = db.scalars(select(ReviewAssignment).where(ReviewAssignment.trace_revision_id == revision_id)).all()
    assignment = next((a for a in assignments if a.annotator_user_id == user.id and a.status != "cancelled"), None)
    if not assignment:
        raise AnnotationForbidden("You do not have an active reviewer assignment for this trace revision.")
    annotation = db.scalar(select(Annotation).where(Annotation.trace_revision_id == revision_id, Annotation.annotator_user_id == user.id))
    if not annotation: raise AnnotationInvalid("Save a draft before submitting.")
    if annotation.status == "submitted":
        raise AnnotationConflict("This annotation is already submitted. Save a new draft before submitting another revision.")
    if annotation.version != expected_version: raise AnnotationConflict("This annotation changed since you opened it. Reload before submitting.")
    _validate_payload(db, revision_id, annotation.outcome, annotation.first_wrong_step_id, annotation.error_category)
    annotation.status = "submitted"; annotation.submitted_at = utcnow(); annotation.updated_at = utcnow(); annotation.version += 1
    revision_number = (db.scalar(select(AnnotationRevision.revision_number).where(AnnotationRevision.annotation_id == annotation.id).order_by(AnnotationRevision.revision_number.desc()).limit(1)) or 0) + 1
    snapshot = {"schema_version": 1, "annotation_id": annotation.id, "trace_revision_id": revision_id,
        "revision_number": revision_number, "status": "submitted", "outcome": annotation.outcome,
        "first_wrong_step_id": annotation.first_wrong_step_id, "error_category": annotation.error_category,
        "review_note": annotation.review_note, "actor_user_id": user.id}
    history = AnnotationRevision(annotation_id=annotation.id, trace_revision_id=revision_id, revision_number=revision_number,
        status="submitted", outcome=annotation.outcome, first_wrong_step_id=annotation.first_wrong_step_id,
        error_category=annotation.error_category, review_note=annotation.review_note, actor_user_id=user.id,
        idempotency_key=idempotency_key, schema_version=1, snapshot_json=json.dumps(snapshot, ensure_ascii=False, sort_keys=True))
    db.add(history)
    if assignment:
        assignment.status = "submitted"; assignment.completed_at = utcnow()
    try: db.commit()
    except (IntegrityError, StaleDataError) as exc:
        db.rollback(); raise AnnotationConflict("Concurrent submission detected. Reload before retrying.") from exc
    db.refresh(annotation); db.refresh(history)
    return annotation, history, False
