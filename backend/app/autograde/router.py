"""Autograder HTTP API (teacher spec/run endpoints + read-only run view)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.service import get_current_user
from app.autograde.models import AutogradeRun
from app.autograde.schemas import (
    ApplyRubricRequest,
    RerunRequest,
    SolutionUpload,
    SpecSaveRequest,
    TryRequest,
    VerifyRequest,
)
from app.autograde.service import AutogradeService
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.jobs import Job
from app.courses.permissions import course_role, require_course_staff
from app.db.session import get_db
from app.grading.models import Assignment, Rubric, RubricCriterion, Submission
from app.grading.service import GradingService
from app.users.models import User

router = APIRouter(tags=["autograde"])


def _service(db: Session = Depends(get_db)) -> AutogradeService:
    return AutogradeService(db)


def _assignment(db, assignment_id) -> Assignment:
    try:
        assignment = db.get(Assignment, uuid.UUID(str(assignment_id)))
    except ValueError:
        assignment = None
    if assignment is None:
        raise NotFound("assignment", str(assignment_id))
    return assignment


# -- teacher: spec management -------------------------------------------
@router.get("/assignments/{assignment_id}/autograder")
def get_autograder(assignment_id: str, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    return AutogradeService(db).get_spec(user, assignment_id)


@router.put("/assignments/{assignment_id}/autograder")
def put_autograder(assignment_id: str, payload: SpecSaveRequest,
                   user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return AutogradeService(db).save_spec(user, assignment_id, payload.model_dump())


@router.post("/assignments/{assignment_id}/autograder/solution", status_code=201)
def upload_solution(assignment_id: str, payload: SolutionUpload,
                    user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return AutogradeService(db).attach_solution(
        user, assignment_id, payload.notebook, payload.file_name)


@router.post("/assignments/{assignment_id}/autograder/generate", status_code=202)
def generate(assignment_id: str, user: User = Depends(get_current_user),
             db: Session = Depends(get_db)):
    return AutogradeService(db).request_generate(user, assignment_id)


@router.post("/assignments/{assignment_id}/autograder/verify", status_code=202)
def verify(assignment_id: str, payload: VerifyRequest,
           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return AutogradeService(db).request_verify(user, assignment_id)


@router.get("/assignments/{assignment_id}/autograder/tasks/{task_id}")
def task_status(assignment_id: str, task_id: str,
                user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    assignment = _assignment(db, assignment_id)
    require_course_staff(db, user, assignment.course_id)
    try:
        job = db.get(Job, uuid.UUID(str(task_id)))
    except ValueError:
        job = None
    if job is None:
        raise NotFound("task", task_id)
    status = {"pending": "pending", "running": "running", "done": "done",
              "failed": "failed"}.get(job.status, job.status)
    result = None
    from app.autograde.models import AutogradeSpec
    from sqlalchemy import func

    spec = db.scalar(select(AutogradeSpec)
                     .where(AutogradeSpec.assignment_id == assignment.id)
                     .order_by(AutogradeSpec.version.desc()).limit(1))
    if spec is not None:
        result = spec.verify_report if job.kind == "autograde_verify" else spec.rubric_proposal
    return {"task_id": str(job.id), "kind": job.kind, "status": status,
            "result": result, "error": job.last_error}


@router.post("/assignments/{assignment_id}/autograder/apply-rubric")
def apply_rubric(assignment_id: str, payload: ApplyRubricRequest,
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    assignment = _assignment(db, assignment_id)
    require_course_staff(db, user, assignment.course_id)
    from app.autograde.models import AutogradeSpec

    spec = db.scalar(select(AutogradeSpec)
                     .where(AutogradeSpec.assignment_id == assignment.id)
                     .order_by(AutogradeSpec.version.desc()).limit(1))
    if spec is None or not spec.rubric_proposal:
        raise Conflict("NO_PROPOSAL", "Generate the autograder first")
    proposal = spec.rubric_proposal.get("criteria") or []
    payload_dict = {
        "title": assignment.title,
        "criteria": [
            {"key": item["key"], "label": item["label"],
             "max_points": item.get("max_points", 1), "position": index,
             "description": ""}
            for index, item in enumerate(proposal)
        ],
    }
    service = GradingService(db)
    from app.grading.schemas import RubricUpsert

    return service.upsert_rubric(user, str(assignment.id), RubricUpsert(**payload_dict))


@router.post("/assignments/{assignment_id}/autograder/rerun")
def rerun(assignment_id: str, payload: RerunRequest,
          user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return AutogradeService(db).rerun(user, assignment_id, payload.scope)


@router.get("/assignments/{assignment_id}/autograder/stats")
def stats(assignment_id: str, user: User = Depends(get_current_user),
          db: Session = Depends(get_db)):
    assignment = _assignment(db, assignment_id)
    require_course_staff(db, user, assignment.course_id)
    runs = list(db.scalars(select(AutogradeRun).where(
        AutogradeRun.assignment_id == assignment.id, AutogradeRun.status == "done")))
    outcomes: dict[str, dict] = {}
    for run in runs:
        for check in (run.results or {}).get("checks") or []:
            entry = outcomes.setdefault(check.get("id"), {"passed": 0, "total": 0,
                                                          "criterion": check.get("criterion_key")})
            entry["total"] += 1
            if check.get("outcome") == "passed":
                entry["passed"] += 1
    checks = [{"id": cid, "criterion": data["criterion"],
               "pass_rate": (data["passed"] / data["total"]) if data["total"] else 0.0,
               "n": data["total"]}
              for cid, data in outcomes.items()]
    return {"checks": sorted(checks, key=lambda item: item["pass_rate"]),
            "runs": {"done": len(runs)}}


# -- teacher: runs ------------------------------------------------------
@router.post("/submissions/{submission_id}/autograde")
def autograde_submission(submission_id: str, user: User = Depends(get_current_user),
                         db: Session = Depends(get_db)):
    try:
        submission = db.get(Submission, uuid.UUID(str(submission_id)))
    except ValueError:
        submission = None
    if submission is None:
        raise NotFound("submission", submission_id)
    assignment = db.get(Assignment, submission.assignment_id)
    require_course_staff(db, user, assignment.course_id)
    service = AutogradeService(db)
    if assignment.autograde_spec_id is None:
        raise Conflict("AUTOGRADER_NOT_VERIFIED", "Verify the autograder first")
    existing = db.scalar(select(AutogradeRun).where(
        AutogradeRun.submission_id == submission.id,
        AutogradeRun.status.in_(("queued", "running"))).limit(1))
    if existing:
        raise Conflict("RUN_IN_PROGRESS", "A grading run is already pending")
    from app.core.jobs import enqueue
    from app.core.time import now_utc

    run = AutogradeRun(
        assignment_id=assignment.id, submission_id=submission.id,
        user_id=submission.user_id, notebook_version_id=submission.notebook_version_id,
        status="queued", trigger="manual", queued_at=now_utc(), requested_by=user.id)
    db.add(run)
    db.flush()
    enqueue(db, "autograde_submission", {"run_id": str(run.id)}, priority=10)
    submission.autograde_status = "queued"
    db.commit()
    return service.run_out(run)


@router.get("/submissions/{submission_id}/autograde")
def get_submission_autograde(submission_id: str, history: bool = False,
                             user: User = Depends(get_current_user),
                             db: Session = Depends(get_db)):
    try:
        submission = db.get(Submission, uuid.UUID(str(submission_id)))
    except ValueError:
        submission = None
    if submission is None:
        raise NotFound("submission", submission_id)
    if submission.user_id == user.id:
        access = "owner"
    else:
        assignment = db.get(Assignment, submission.assignment_id)
        if course_role(db, user, assignment.course_id) in ("admin", "instructor", "ta", "staff"):
            access = "staff"
        else:
            raise NotFound("submission", submission_id)
    runs = list(db.scalars(select(AutogradeRun)
                           .where(AutogradeRun.submission_id == submission.id)
                           .order_by(AutogradeRun.created_at.desc())))
    if not runs:
        return {"latest": None, "history": []}
    service = AutogradeService(db)
    latest = service.run_out(runs[0])
    if access == "owner":
        # Students only see a run once a released revision exists.
        from app.grading.models import SubmissionGrade

        released = db.scalar(select(SubmissionGrade).where(
            SubmissionGrade.submission_id == submission.id,
            SubmissionGrade.released_at.is_not(None)).limit(1))
        if released is None:
            return {"latest": {"status": runs[0].status}, "history": []}
        latest = _filter_for_student(latest)
    return {"latest": latest,
            "history": [service.run_out(r) for r in runs] if history and access == "staff" else []}


@router.post("/assignments/{assignment_id}/autograder/try", status_code=202)
def try_run(assignment_id: str, payload: TryRequest,
            user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    raise Conflict("TRY_NOT_AVAILABLE",
                   "Check my work is not enabled on this deployment yet")


@router.get("/autograde/runs/{run_id}")
def get_run(run_id: str, user: User = Depends(get_current_user),
            db: Session = Depends(get_db)):
    try:
        run = db.get(AutogradeRun, uuid.UUID(str(run_id)))
    except ValueError:
        run = None
    if run is None:
        raise NotFound("run", run_id)
    if run.user_id != user.id:
        submission = db.get(Submission, run.submission_id) if run.submission_id else None
        assignment = db.get(Assignment, run.assignment_id)
        if course_role(db, user, assignment.course_id) not in ("admin", "instructor", "ta", "staff"):
            raise NotFound("run", run_id)
    out = AutogradeService(db).run_out(run)
    if run.user_id == user.id and not (course_role(db, user, db.get(Assignment, run.assignment_id).course_id)
                                       in ("admin", "instructor", "ta", "staff")):
        out = _filter_for_student(out)
    return out


def _filter_for_student(run: dict) -> dict:
    checks = []
    for check in run.get("checks") or []:
        if check.get("visibility") == "hidden":
            checks.append({"id": check.get("id"), "outcome": "passed" if check.get("outcome") == "passed" else "failed",
                           "description": check.get("description"),
                           "message": None, "diff": None})
        else:
            checks.append(check)
    run = dict(run)
    run["checks"] = checks
    run["error"] = None
    return run
