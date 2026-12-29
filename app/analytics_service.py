"""Auditable dashboard cohorts and step-level checker evaluation."""
from collections import Counter, defaultdict
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    CheckerResult,
    CheckerRun,
    Problem,
    ProjectSettings,
    Resolution,
    ReviewAssignment,
    Trace,
    TraceRevision,
    TraceStep,
    User,
)
from app.review_service import _latest_submitted, agreement_report, resolution_is_stale

CHECKER_TYPES = ("arithmetic", "unit")


def _ratio(numerator: int, denominator: int):
    return numerator / denominator if denominator else None


def project_settings(db: Session):
    row = db.get(ProjectSettings, 1)
    return row


def set_candidate_reviewer(db: Session, reviewer_id: str | None, admin: User):
    reviewer = None
    if reviewer_id:
        reviewer = db.scalar(select(User).where(User.id == reviewer_id, User.is_active.is_(True),
            User.account_type == "local_account", User.role.in_(["annotator", "admin"])))
        if not reviewer:
            raise ValueError("Candidate reviewer must be an active local annotator or administrator account.")
    row = db.get(ProjectSettings, 1)
    if row is None:
        row = ProjectSettings(id=1, candidate_reviewer_user_id=reviewer_id, updated_by_user_id=admin.id)
        db.add(row)
    else:
        row.candidate_reviewer_user_id = reviewer_id
        row.updated_by_user_id = admin.id
        row.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(row)
    return row


def _latest_completed_run(db: Session, revision_id: str):
    return db.scalar(select(CheckerRun).where(CheckerRun.trace_revision_id == revision_id,
        CheckerRun.status == "completed").order_by(CheckerRun.created_at.desc(), CheckerRun.id.desc()).limit(1))


def _label(outcome, step_id=None, category=None):
    return {"outcome": outcome, "step_id": step_id, "category": category}


def _candidate_labels(db: Session, reviewer_id: str):
    assignments = db.scalars(select(ReviewAssignment).where(
        ReviewAssignment.annotator_user_id == reviewer_id, ReviewAssignment.status != "cancelled")).all()
    labels = {}
    for assignment in assignments:
        latest = _latest_submitted(db, assignment)
        if latest:
            snapshot = latest[1]
            labels[assignment.trace_revision_id] = _label(snapshot.outcome,
                snapshot.first_wrong_step_id, snapshot.error_category)
    return labels


def _consensus_labels(db: Session):
    labels = {}
    resolutions = db.scalars(select(Resolution)).all()
    for resolution in resolutions:
        if not resolution_is_stale(db, resolution):
            labels[resolution.trace_revision_id] = _label(resolution.final_outcome,
                resolution.final_first_wrong_step_id, resolution.final_error_type)
    assignments = db.scalars(select(ReviewAssignment).where(
        ReviewAssignment.status != "cancelled").order_by(ReviewAssignment.trace_revision_id,
        ReviewAssignment.review_slot)).all()
    grouped = defaultdict(dict)
    for assignment in assignments:
        grouped[assignment.trace_revision_id][assignment.review_slot] = assignment
    for revision_id, slots in grouped.items():
        if revision_id in labels or 1 not in slots or 2 not in slots:
            continue
        left, right = _latest_submitted(db, slots[1]), _latest_submitted(db, slots[2])
        if not left or not right:
            continue
        a, b = left[1], right[1]
        same = a.outcome == b.outcome and (a.outcome == "no_error" or
            (a.first_wrong_step_id == b.first_wrong_step_id and a.error_category == b.error_category))
        if same:
            labels[revision_id] = _label(a.outcome, a.first_wrong_step_id, a.error_category)
    return labels


def _evaluate_cohort(db: Session, labels: dict, cohort_name: str):
    cells = {kind: Counter(tp=0, fp=0, fn=0, tn=0) for kind in CHECKER_TYPES}
    counts = Counter(eligible_revisions=len(labels), evaluated_revisions=0,
        excluded_without_checker_run=0, known_steps=0, excluded_downstream_steps=0,
        excluded_inconclusive_steps=0, excluded_missing_checker_result_steps=0)
    for revision_id, human in labels.items():
        revision = db.get(TraceRevision, revision_id)
        if not revision:
            continue
        run = _latest_completed_run(db, revision_id)
        if not run:
            counts["excluded_without_checker_run"] += 1
            continue
        steps = db.scalars(select(TraceStep).where(TraceStep.trace_revision_id == revision_id)
            .order_by(TraceStep.step_number)).all()
        if human["outcome"] == "wrong_step":
            positions = [i for i, step in enumerate(steps) if step.id == human["step_id"]]
            if not positions:
                continue
            known_steps = steps[:positions[0] + 1]
            counts["excluded_downstream_steps"] += len(steps) - len(known_steps)
        else:
            known_steps = steps
        result_rows = db.scalars(select(CheckerResult).where(
            CheckerResult.checker_run_id == run.id)).all()
        by_step_type = defaultdict(list)
        for result in result_rows:
            by_step_type[(result.step_id, result.checker_type)].append(result.status)
        counts["evaluated_revisions"] += 1
        for step in known_steps:
            for kind in CHECKER_TYPES:
                statuses = by_step_type.get((step.id, kind), [])
                if not statuses:
                    counts["excluded_missing_checker_result_steps"] += 1
                    continue
                flagged = "flagged" in statuses
                inconclusive_only = "inconclusive" in statuses and not flagged and not any(
                    status in ("clear", "no_candidate") for status in statuses)
                if inconclusive_only:
                    counts["excluded_inconclusive_steps"] += 1
                    continue
                gold = (human["outcome"] == "wrong_step" and human["step_id"] == step.id
                    and human["category"] == kind)
                if gold and flagged: cells[kind]["tp"] += 1
                elif gold and not flagged: cells[kind]["fn"] += 1
                elif not gold and flagged: cells[kind]["fp"] += 1
                else: cells[kind]["tn"] += 1
                counts["known_steps"] += 1
    by_type = {}
    for kind, c in cells.items():
        precision = _ratio(c["tp"], c["tp"] + c["fp"])
        recall = _ratio(c["tp"], c["tp"] + c["fn"])
        f1 = _ratio(2 * c["tp"], 2 * c["tp"] + c["fp"] + c["fn"])
        by_type[kind] = {"true_positive": c["tp"], "false_positive": c["fp"],
            "false_negative": c["fn"], "true_negative": c["tn"],
            "support": c["tp"] + c["fn"], "precision": precision, "recall": recall, "f1": f1}
    return {"cohort": cohort_name, "eligible_revisions": counts["eligible_revisions"],
        "evaluated_revisions": counts["evaluated_revisions"],
        "excluded_without_checker_run": counts["excluded_without_checker_run"],
        "known_step_type_observations": counts["known_steps"],
        "excluded_downstream_steps": counts["excluded_downstream_steps"],
        "excluded_inconclusive_step_type_observations": counts["excluded_inconclusive_steps"],
        "excluded_missing_checker_result_step_type_observations": counts["excluded_missing_checker_result_steps"],
        "by_type": by_type}


def checker_evaluation(db: Session):
    settings = project_settings(db)
    candidate = None
    candidate_labels = {}
    if settings and settings.candidate_reviewer_user_id:
        candidate = db.get(User, settings.candidate_reviewer_user_id)
        if candidate and candidate.is_active:
            candidate_labels = _candidate_labels(db, candidate.id)
    consensus_labels = _consensus_labels(db)
    return {"evaluation_unit": "known trace-revision steps × checker type; steps after first wrong step are excluded",
        "candidate_reviewer": ({"id": candidate.id, "label": candidate.export_label} if candidate else None),
        "candidate": _evaluate_cohort(db, candidate_labels, "Candidate reviewer labels"),
        "consensus": _evaluate_cohort(db, consensus_labels, "Adjudicated or unanimous consensus labels")}


def dashboard_analytics(db: Session):
    traces = db.scalars(select(Trace).order_by(Trace.created_at.desc())).all()
    consensus = _consensus_labels(db)
    model_by_category = defaultdict(Counter)
    for revision_id, human in consensus.items():
        revision = db.get(TraceRevision, revision_id)
        trace = db.get(Trace, revision.trace_id) if revision else None
        model = trace.model_name if trace else "Unknown model"
        category = human["category"] if human["outcome"] == "wrong_step" else "no_error"
        model_by_category[model][category] += 1
    categories = ("arithmetic", "unit", "logic", "misread", "no_error")
    by_model = [{"model": model, "total": sum(counts.values()),
        **{category: counts.get(category, 0) for category in categories}}
        for model, counts in sorted(model_by_category.items(), key=lambda x: x[0].casefold())]
    assignment_rows = db.scalars(select(ReviewAssignment).where(ReviewAssignment.status != "cancelled")).all()
    by_reviewer = defaultdict(Counter)
    for assignment in assignment_rows:
        by_reviewer[assignment.annotator_user_id]["assigned"] += 1
        if assignment.status == "submitted":
            by_reviewer[assignment.annotator_user_id]["submitted"] += 1
    progress = []
    for reviewer_id, counts in by_reviewer.items():
        reviewer = db.get(User, reviewer_id)
        if reviewer:
            progress.append({"reviewer": reviewer.export_label, "assigned": counts["assigned"],
                "submitted": counts["submitted"], "pending": counts["assigned"] - counts["submitted"]})
    progress.sort(key=lambda item: item["reviewer"].casefold())
    full_agreement = agreement_report(db)
    # Dashboard roles must never receive the pair-level labels exposed by the
    # adjudicator-only /api/v1/agreement endpoint.
    agreement_summary = {"counts": full_agreement["counts"],
        "first_step": full_agreement["first_step"],
        "full_annotation": full_agreement["full_annotation"],
        "category": full_agreement["category"]}
    return {"totals": {"problems": db.query(Problem).count(), "traces": len(traces), "adjudicated_revisions": len(consensus),
            "assigned_revisions": len({a.trace_revision_id for a in assignment_rows}),
            "reviewer_slots_submitted": sum(1 for a in assignment_rows if a.status == "submitted")},
        "labels_by_model": by_model, "reviewer_progress": progress,
        "checker": checker_evaluation(db), "agreement": agreement_summary,
        "label_status": "human submitted labels only; no synthetic labels included"}
