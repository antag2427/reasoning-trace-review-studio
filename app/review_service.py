"""Phase 4 independent review, agreement and adjudication services."""
import json
from collections import Counter

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Annotation,
    AnnotationRevision,
    Resolution,
    ResolutionRevision,
    ReviewAssignment,
    TraceRevision,
    TraceStep,
    User,
    utcnow,
)


class ReviewConflict(Exception): pass
class ReviewInvalid(Exception): pass
class ReviewForbidden(Exception): pass
class ReviewNotFound(Exception): pass


def assign_reviewers(db: Session, revision_id: str, reviewer_ids: list[str], admin: User):
    if not db.get(TraceRevision, revision_id): raise ReviewNotFound("Trace revision not found.")
    if len(reviewer_ids) not in (1, 2) or len(set(reviewer_ids)) != len(reviewer_ids):
        raise ReviewInvalid("Assign one or two distinct reviewers.")
    existing = db.scalars(select(ReviewAssignment).where(ReviewAssignment.trace_revision_id == revision_id).order_by(ReviewAssignment.review_slot)).all()
    users = db.scalars(select(User).where(User.id.in_(reviewer_ids), User.is_active.is_(True), User.account_type == "local_account", User.role.in_(["annotator", "admin"]))).all()
    if {u.id for u in users} != set(reviewer_ids): raise ReviewInvalid("Every reviewer must be an active local annotator or administrator account.")
    now = utcnow()
    if not existing:
        rows = [ReviewAssignment(trace_revision_id=revision_id, annotator_user_id=rid, review_slot=i,
                assigned_by_user_id=admin.id, status="assigned", assigned_at=now) for i, rid in enumerate(reviewer_ids, 1)]
    elif len(existing) == 1 and existing[0].review_slot == 1 and existing[0].status != "cancelled" and len(reviewer_ids) == 1:
        if reviewer_ids[0] == existing[0].annotator_user_id:
            raise ReviewConflict("The second reviewer must be a different account from reviewer slot 1.")
        rows = [ReviewAssignment(trace_revision_id=revision_id, annotator_user_id=reviewer_ids[0], review_slot=2,
                assigned_by_user_id=admin.id, status="assigned", assigned_at=now)]
    else:
        raise ReviewConflict("Reviewer slots already exist or are cancelled. Slots cannot be silently reassigned.")
    db.add_all(rows)
    try: db.commit()
    except IntegrityError as exc:
        db.rollback(); raise ReviewConflict("Review slots changed concurrently. Reload and retry.") from exc
    return rows


def my_assignment(db: Session, revision_id: str, user: User):
    return db.scalar(select(ReviewAssignment).where(ReviewAssignment.trace_revision_id == revision_id,
        ReviewAssignment.annotator_user_id == user.id, ReviewAssignment.status != "cancelled"))


def assignment_queue(db: Session, user: User, status: str | None = None):
    stmt = select(ReviewAssignment).where(ReviewAssignment.annotator_user_id == user.id, ReviewAssignment.status != "cancelled").order_by(ReviewAssignment.assigned_at, ReviewAssignment.review_slot)
    if status: stmt = stmt.where(ReviewAssignment.status == status)
    return db.scalars(stmt).all()


def cancel_assignment(db: Session, assignment_id: str, admin: User):
    row = db.get(ReviewAssignment, assignment_id)
    if not row: raise ReviewNotFound("Assignment not found.")
    if row.status == "submitted": raise ReviewConflict("A submitted assignment cannot be cancelled.")
    if row.status == "cancelled": return row
    ann = db.scalar(select(Annotation).where(Annotation.trace_revision_id == row.trace_revision_id, Annotation.annotator_user_id == row.annotator_user_id))
    if ann and ann.status == "submitted": raise ReviewConflict("A submitted annotation cannot be cancelled.")
    if ann:
        ann.status = "withdrawn"; ann.version += 1; ann.updated_at = utcnow()
        ann.submitted_at = None
        n = (db.scalar(select(AnnotationRevision.revision_number).where(AnnotationRevision.annotation_id == ann.id).order_by(AnnotationRevision.revision_number.desc()).limit(1)) or 0) + 1
        snap = {"schema_version":1,"annotation_id":ann.id,"trace_revision_id":ann.trace_revision_id,"revision_number":n,"status":"withdrawn","outcome":ann.outcome,"first_wrong_step_id":ann.first_wrong_step_id,"error_category":ann.error_category,"review_note":ann.review_note,"actor_user_id":admin.id,"withdrawn":True}
        db.add(AnnotationRevision(annotation_id=ann.id, trace_revision_id=ann.trace_revision_id, revision_number=n, status="draft", outcome=ann.outcome, first_wrong_step_id=ann.first_wrong_step_id, error_category=ann.error_category, review_note=ann.review_note, actor_user_id=admin.id, schema_version=1, snapshot_json=json.dumps(snap,sort_keys=True)))
    row.status = "cancelled"; db.commit(); db.refresh(row); return row


def _latest_snapshot(db: Session, assignment: ReviewAssignment):
    ann = db.scalar(select(Annotation).where(Annotation.trace_revision_id == assignment.trace_revision_id,
        Annotation.annotator_user_id == assignment.annotator_user_id))
    if not ann:
        return None
    snap = db.scalar(select(AnnotationRevision).where(AnnotationRevision.annotation_id == ann.id)
        .order_by(AnnotationRevision.revision_number.desc()).limit(1))
    if not snap or snap.revision_number != ann.version:
        return None
    return ann, snap


def _latest_submitted(db: Session, assignment: ReviewAssignment):
    latest = _latest_snapshot(db, assignment)
    if not latest:
        return None
    ann, snap = latest
    if ann.status != "submitted" or snap.status != "submitted" or snap.outcome not in ("wrong_step", "no_error"):
        return None
    return ann, snap


def _kappa(a: list[str], b: list[str]):
    n = len(a)
    if n == 0: return None, None, None
    observed = sum(x == y for x,y in zip(a,b)) / n
    ca, cb = Counter(a), Counter(b)
    expected = sum((ca[k]/n)*(cb[k]/n) for k in set(ca)|set(cb))
    if abs(1.0 - expected) < 1e-12: return observed, expected, None
    return observed, expected, (observed - expected) / (1.0 - expected)


def agreement_report(db: Session):
    assignments = db.scalars(select(ReviewAssignment).where(ReviewAssignment.review_slot.in_([1,2]), ReviewAssignment.status != "cancelled").order_by(ReviewAssignment.trace_revision_id, ReviewAssignment.review_slot)).all()
    grouped = {}
    for a in assignments: grouped.setdefault(a.trace_revision_id, {})[a.review_slot] = a
    outcome_a=[]; outcome_b=[]; cat_a=[]; cat_b=[]; pair_rows=[]
    counts = {"assigned_pairs":0,"eligible_pairs":0,"pending_second_review":0,"one_slot_assignments":0,"non_definitive_pairs":0}
    for revision_id, slots in grouped.items():
        if 1 not in slots or 2 not in slots:
            counts["one_slot_assignments"] += 1; continue
        counts["assigned_pairs"] += 1
        left_latest, right_latest = _latest_snapshot(db, slots[1]), _latest_snapshot(db, slots[2])
        left, right = _latest_submitted(db, slots[1]), _latest_submitted(db, slots[2])
        if not left or not right:
            counts["pending_second_review"] += 1
            if left_latest and right_latest and any(
                pair[1].outcome in ("unclear", "unannotatable") for pair in (left_latest, right_latest)
            ):
                counts["non_definitive_pairs"] += 1
            continue
        counts["eligible_pairs"] += 1
        la, ls = left; ra, rs = right
        _revision = db.get(TraceRevision, revision_id)
        order = {s.id:s.step_number for s in db.scalars(select(TraceStep).where(TraceStep.trace_revision_id == revision_id)).all()}
        def label(s, order=order): return "NO_ERROR" if s.outcome == "no_error" else f"STEP_{order.get(s.first_wrong_step_id, 0)}"
        x,y=label(ls),label(rs); outcome_a.append(x); outcome_b.append(y)
        same_step = (ls.outcome == rs.outcome and (ls.outcome == "no_error" or ls.first_wrong_step_id == rs.first_wrong_step_id))
        same_full = same_step and (ls.outcome == "no_error" or ls.error_category == rs.error_category)
        pair_rows.append({"trace_revision_id":revision_id,"annotation_a_id":la.id,"annotation_b_id":ra.id,
            "snapshot_a_id":ls.id,"snapshot_b_id":rs.id,"outcome_a":x,"outcome_b":y,
            "first_step_agreement":same_step,"full_agreement":same_full,
            "category_comparable":ls.outcome == "wrong_step" and rs.outcome == "wrong_step" and same_step,
            "category_agreement":ls.error_category == rs.error_category if ls.outcome == "wrong_step" and rs.outcome == "wrong_step" and same_step else None})
        if pair_rows[-1]["category_comparable"]:
            cat_a.append(ls.error_category); cat_b.append(rs.error_category)
    observed, expected, kappa = _kappa(outcome_a,outcome_b)
    cat_observed, cat_expected, cat_kappa = _kappa(cat_a,cat_b)
    counts["first_step_exact_numerator"] = sum(r["first_step_agreement"] for r in pair_rows)
    counts["full_exact_numerator"] = sum(r["full_agreement"] for r in pair_rows)
    counts["category_comparable_pairs"] = len(cat_a)
    return {"counts":counts,"first_step":{"numerator":counts["first_step_exact_numerator"],"denominator":len(outcome_a),"exact_agreement":observed,"expected_agreement":expected,"cohens_kappa":kappa},
        "full_annotation":{"numerator":counts["full_exact_numerator"],"denominator":len(outcome_a),"exact_agreement":counts["full_exact_numerator"]/len(outcome_a) if outcome_a else None},
        "category":{"numerator":sum(x==y for x,y in zip(cat_a,cat_b)),"denominator":len(cat_a),"exact_agreement":cat_observed,"expected_agreement":cat_expected,"cohens_kappa":cat_kappa},"pairs":pair_rows}


def create_or_update_resolution(db: Session, revision_id: str, adjudicator: User, outcome: str,
        step_id: str | None, category: str | None, rationale: str, change_reason: str | None = None):
    if outcome not in ("wrong_step","no_error"): raise ReviewInvalid("Resolution must be Wrong Step or No Error.")
    if not rationale.strip() or len(rationale)>5000: raise ReviewInvalid("A rationale of 1–5,000 characters is required.")
    if outcome == "wrong_step":
        if not step_id or category not in ("arithmetic","unit","logic","misread"): raise ReviewInvalid("Wrong Step requires a step and valid category.")
        if not db.scalar(select(TraceStep.id).where(TraceStep.id==step_id, TraceStep.trace_revision_id==revision_id)): raise ReviewInvalid("Selected step does not belong to this revision.")
    elif step_id is not None or category is not None: raise ReviewInvalid("No Error cannot include a step or category.")
    slots = db.scalars(select(ReviewAssignment).where(ReviewAssignment.trace_revision_id==revision_id, ReviewAssignment.status!="cancelled").order_by(ReviewAssignment.review_slot)).all()
    if len(slots)!=2 or {x.review_slot for x in slots}!={1,2}: raise ReviewConflict("Adjudication requires two active reviewer slots.")
    a,b = _latest_submitted(db,slots[0]),_latest_submitted(db,slots[1])
    if not a or not b: raise ReviewConflict("Both reviewers must submit definitive labels before adjudication.")
    la,lb=a[1],b[1]
    disagreement = la.outcome != lb.outcome or (la.outcome == "wrong_step" and (la.first_wrong_step_id != lb.first_wrong_step_id or la.error_category != lb.error_category))
    if not disagreement: raise ReviewConflict("The two current definitive labels agree; adjudication is not required.")
    if adjudicator.id in {slots[0].annotator_user_id,slots[1].annotator_user_id}: raise ReviewForbidden("An assigned annotator cannot adjudicate their own pair.")
    res = db.scalar(select(Resolution).where(Resolution.trace_revision_id==revision_id))
    n = 1 if not res else res.current_revision_number+1
    if res and (not change_reason or not change_reason.strip()): raise ReviewInvalid("A change reason is required when correcting an existing resolution.")
    if not res:
        res=Resolution(trace_revision_id=revision_id,adjudicator_user_id=adjudicator.id,source_annotation_a_revision_id=a[1].id,source_annotation_b_revision_id=b[1].id,
            current_revision_number=1,final_outcome=outcome,final_first_wrong_step_id=step_id,final_error_type=category,rationale=rationale.strip())
        db.add(res); db.flush()
    else:
        res.adjudicator_user_id=adjudicator.id; res.source_annotation_a_revision_id=a[1].id; res.source_annotation_b_revision_id=b[1].id
        res.current_revision_number=n; res.final_outcome=outcome; res.final_first_wrong_step_id=step_id; res.final_error_type=category; res.rationale=rationale.strip(); res.updated_at=utcnow()
    payload={"schema_version":1,"resolution_id":res.id,"trace_revision_id":revision_id,"revision_number":n,
        "source_annotation_a_revision_id":a[1].id,"source_annotation_b_revision_id":b[1].id,"final_outcome":outcome,
        "final_first_wrong_step_id":step_id,"final_error_type":category,"rationale":rationale.strip(),"changed_by_user_id":adjudicator.id,"change_reason":change_reason}
    db.add(ResolutionRevision(resolution_id=res.id,trace_revision_id=revision_id,revision_number=n,
        source_annotation_a_revision_id=a[1].id,source_annotation_b_revision_id=b[1].id,final_outcome=outcome,
        final_first_wrong_step_id=step_id,final_error_type=category,rationale=rationale.strip(),snapshot_json=json.dumps(payload,sort_keys=True),
        changed_by_user_id=adjudicator.id,change_reason=change_reason))
    try: db.commit()
    except IntegrityError as exc:
        db.rollback(); raise ReviewConflict("Resolution changed concurrently or failed integrity validation.") from exc
    db.refresh(res); return res


def resolution_is_stale(db: Session, resolution: Resolution):
    slots=db.scalars(select(ReviewAssignment).where(ReviewAssignment.trace_revision_id==resolution.trace_revision_id, ReviewAssignment.status!="cancelled")).all()
    current={}
    for slot in slots:
        latest=_latest_submitted(db,slot)
        if latest: current[slot.review_slot]=latest[1].id
    return current.get(1)!=resolution.source_annotation_a_revision_id or current.get(2)!=resolution.source_annotation_b_revision_id


def review_pair_data(db: Session, revision_id: str):
    slots = db.scalars(select(ReviewAssignment).where(ReviewAssignment.trace_revision_id == revision_id,
        ReviewAssignment.status != "cancelled").order_by(ReviewAssignment.review_slot)).all()
    if len(slots) != 2 or {s.review_slot for s in slots} != {1,2}:
        raise ReviewConflict("This trace revision does not have two active reviewer slots.")
    items=[]
    for slot in slots:
        latest=_latest_submitted(db,slot)
        if not latest: raise ReviewConflict("Both reviewers must submit definitive labels before adjudication.")
        ann,snap=latest; reviewer=db.get(User,slot.annotator_user_id)
        step=db.get(TraceStep,snap.first_wrong_step_id) if snap.first_wrong_step_id else None
        items.append({"slot":slot.review_slot,"reviewer_label":reviewer.export_label if reviewer else "Reviewer",
            "annotation_id":ann.id,"snapshot_id":snap.id,"outcome":snap.outcome,
            "first_wrong_step_id":snap.first_wrong_step_id,"step_number":step.step_number if step else None,
            "error_category":snap.error_category,"review_note":snap.review_note,"submitted_at":snap.created_at.isoformat()})
    return items
