"""Turn a finished run into a grade revision (§15.2)."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import select

from app.autograde.scoring import round2
from app.core.jobs import enqueue
from app.db.base import utcnow
from app.grading.models import GradeCriterionScore, Submission, SubmissionGrade


def _latest_revision(db, submission_id):
    return db.scalar(
        select(SubmissionGrade)
        .where(SubmissionGrade.submission_id == submission_id)
        .order_by(SubmissionGrade.revision.desc())
        .limit(1)
    )


def apply_grade_policy(db, run, assignment, rubric_criteria, system_user) -> SubmissionGrade | None:
    submission = db.get(Submission, run.submission_id) if run.submission_id else None
    if submission is None:
        return None
    submission.auto_score = run.score
    submission.auto_max_score = run.max_score
    submission.autograde_status = run.status

    newer = db.scalar(
        select(Submission)
        .where(Submission.assignment_id == submission.assignment_id,
               Submission.user_id == submission.user_id,
               Submission.attempt_number > submission.attempt_number)
        .limit(1)
    )
    if newer is not None:
        return None

    latest = _latest_revision(db, submission.id)
    if latest is not None and latest.source != "auto":
        notes = list(run.notes or [])
        notes.append({"code": "teacher_grade_exists", "detail": ""})
        run.notes = notes
        return None

    criteria_points = run.criteria or {}
    complete = all(value is not None for value in criteria_points.values()) and bool(criteria_points)
    if assignment.autograde_mode != "auto_release" or not complete:
        return _create_revision(db, run, submission, latest, system_user, release=False)

    grade = _create_revision(db, run, submission, latest, system_user, release=True)
    if grade is not None and submission.is_late and assignment.late_penalty_pct:
        pct = assignment.late_penalty_pct
        grade.final_score = round2(grade.total_points * (1 - pct / 100))
        grade.override_reason = f"Late penalty {pct}%"
        submission.final_score = grade.final_score
    return grade


def _create_revision(db, run, submission, latest, system_user, *, release: bool):
    by_id = {}
    for crit in getattr(run, "_rubric_criteria", []) or []:
        by_id[str(crit.id)] = crit
    total = 0.0
    scores = []
    for criterion_id, points in (run.criteria or {}).items():
        if points is None:
            continue
        criterion = by_id.get(str(criterion_id))
        if criterion is None:
            continue
        total += float(points)
        scores.append((criterion, float(points)))
    total = round2(total)
    revision = (latest.revision + 1) if latest is not None else 1
    grade = SubmissionGrade(
        submission_id=submission.id,
        revision=revision,
        rubric_id=(latest.rubric_id if latest is not None else submission_rubric_id(db, submission)),
        total_points=total,
        feedback=_feedback(run),
        graded_by=system_user.id,
        source="auto",
        autograde_run_id=run.id,
        final_score=None,
        released_at=None,
    )
    db.add(grade)
    db.flush()
    for criterion, points in scores:
        db.add(GradeCriterionScore(
            submission_grade_id=grade.id, criterion_id=criterion.id, points=points,
            comment=_criterion_comment(run, criterion.key),
        ))
    submission.status = "graded"
    submission.score_source = "auto"
    run.grade_id = grade.id
    if release:
        now = utcnow()
        grade.released_at = now
        grade.final_score = total
        submission.final_score = total
        submission.status = "returned"
        submission.graded_at = now
        submission.score_source = "auto"
        if run.submission_id:
            enqueue(db, "notify_grade", {"submission_id": str(submission.id),
                                         "user_id": str(submission.user_id)})
    return grade


def submission_rubric_id(db, submission) -> "object":
    from app.grading.models import Assignment, Rubric

    assignment = db.get(Assignment, submission.assignment_id)
    rubric = db.scalar(select(Rubric).where(Rubric.assignment_id == assignment.id))
    return rubric.id


def _feedback(run) -> str:
    if not run.results:
        return "Automatic grading completed."
    checks = run.results.get("checks") or []
    passed = sum(1 for c in checks if c.get("outcome") == "passed")
    return f"Automatically graded: {passed}/{len(checks)} checks passed."


def _criterion_comment(run, key: str) -> str:
    checks = (run.results or {}).get("checks") or []
    mine = [c for c in checks if (c.get("criterion_key") == key)]
    if not mine:
        return ""
    passed = sum(1 for c in mine if c.get("outcome") == "passed")
    failed = [c for c in mine if c.get("outcome") != "passed"]
    if not failed:
        return f"{passed}/{len(mine)} checks passed"
    first = failed[0]
    return f"{passed}/{len(mine)} checks passed: ✗ {first.get('id')} — {first.get('message') or first.get('outcome')}"
