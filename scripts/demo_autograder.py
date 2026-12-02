#!/usr/bin/env python3
"""Seed a fully graded demo assignment for the autograder (§20.4).

Idempotent: run it twice and nothing duplicates. ``--remove`` deletes the demo
assignment and the six demo students (when they have no other submissions).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import bcrypt

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

from app.autograde.models import AutogradeSpec  # noqa: E402
from app.autograde.service import AutogradeService  # noqa: E402
from app.courses.models import Course, Enrollment  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.grading.models import Assignment, Rubric, RubricCriterion  # noqa: E402
from app.grading.service import GradingService  # noqa: E402
from app.notebooks.models import Notebook  # noqa: E402
from app.notebooks.uploads import NotebookUpload  # noqa: E402
from app.notebooks.versions import NotebookVersionService  # noqa: E402
from app.users.models import User  # noqa: E402

DEMO = REPO / "content" / "demo" / "autograder"
SLUG = "demo-week5-tips-autograded"
PASSWORD = "opencs-demo"
DEMO_EMAILS = [f"demo.{name}@opencs.local" for name in
               ("ana", "ben", "chen", "dia", "eli", "fay")]
CRITERIA = {
    "q1": ("Q1 · Load the data", 2),
    "q2": ("Q2 · Average tip %", 2),
    "q3": ("Q3 · Filter", 2),
    "q4": ("Q4 · Function", 2),
    "q5": ("Q5 · Group", 2),
    "q6": ("Q6 · Plot", 2),
    "q7": ("Q7 · Interpret", 3),
}


def _hash(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def _load(name: str) -> dict:
    return json.loads((DEMO / name).read_text())


def _ensure_user(db, email: str, display: str) -> User:
    user = db.query(User).filter_by(email=email).one_or_none()
    if user is None:
        user = User(email=email, display_name=display, role="student",
                    hub_username=email.split("@")[0].replace(".", "-"),
                    password_hash=_hash(PASSWORD))
        db.add(user)
        db.flush()
    return user


def _enroll(db, course: Course, user: User) -> None:
    existing = db.query(Enrollment).filter_by(course_id=course.id, user_id=user.id).one_or_none()
    if existing is None:
        db.add(Enrollment(course_id=course.id, user_id=user.id, role_in_course="student"))


def _ensure_version(db, user: User, kind: str, source_ref: str, title: str,
                    document: dict) -> object:
    notebook = db.query(Notebook).filter_by(source_ref=source_ref, kind=kind).one_or_none()
    if notebook is None:
        notebook = Notebook(user_id=user.id, title=title, kind=kind,
                            source_ref=source_ref, file_name=f"{kind}.ipynb")
        db.add(notebook)
        db.flush()
    version, _ = NotebookVersionService(db).create_version(
        notebook, document, kind="manual", actor_id=user.id, commit=False)
    return version


def _ensure_rubric(db, assignment: Assignment, instructor: User) -> Rubric:
    rubric = db.query(Rubric).filter_by(assignment_id=assignment.id).one_or_none()
    if rubric is None:
        rubric = Rubric(assignment_id=assignment.id, title="Week 5 rubric",
                        total_points=15, created_by=instructor.id)
        db.add(rubric)
        db.flush()
        for position, (key, (label, points)) in enumerate(CRITERIA.items()):
            db.add(RubricCriterion(rubric_id=rubric.id, key=key, label=label,
                                   max_points=points, position=position))
        db.flush()
    return rubric


def _ensure_assignment(db, course: Course, instructor: User) -> Assignment:
    assignment = db.query(Assignment).filter_by(course_id=course.id, slug=SLUG).one_or_none()
    if assignment is None:
        assignment = Assignment(
            course_id=course.id, slug=SLUG, kind="practice",
            title="Demo · Week 5 exercise sheet: restaurant tips (auto-graded)",
            description="Auto-graded demo sheet on the tips dataset.",
            due_at=dt.datetime.now(dt.UTC) + dt.timedelta(days=3),
            max_points=15, allow_late=True, late_penalty_pct=10,
            is_published=True, autograde_mode="review", created_by=instructor.id,
        )
        db.add(assignment)
        db.flush()
    return assignment


def seed(db, course_code: str, include_enrolled: bool, no_grade: bool) -> None:
    course = db.query(Course).filter_by(code=course_code).one_or_none()
    if course is None:
        print(f"error: course {course_code} not found", file=sys.stderr)
        return
    instructor = db.query(User).filter_by(email="instructor@opencs.local").one_or_none()
    if instructor is None:
        print("error: run scripts/seed.py first", file=sys.stderr)
        return

    assignment = _ensure_assignment(db, course, instructor)
    rubric = _ensure_rubric(db, assignment, instructor)

    starter_doc = _load("starter.ipynb")
    solution_doc = _load("solution.ipynb")
    starter = _ensure_version(db, instructor, "starter",
                              f"assignment:{assignment.id}:starter",
                              "Demo starter", starter_doc)
    solution = _ensure_version(db, instructor, "solution",
                               f"assignment:{assignment.id}:solution",
                               "Demo solution", solution_doc)
    assignment.starter_version_id = starter.id

    spec_row = (db.query(AutogradeSpec)
                .filter_by(assignment_id=assignment.id)
                .order_by(AutogradeSpec.version.desc()).first())
    if spec_row is None:
        spec_row = AutogradeSpec(
            assignment_id=assignment.id, version=1, status="draft",
            spec=_load("spec.json"), solution_version_id=solution.id,
            created_by=instructor.id,
        )
        db.add(spec_row)
    else:
        spec_row.solution_version_id = solution.id
    db.commit()

    if assignment.autograde_spec_id is None or not no_grade:
        report = AutogradeService(db).execute_verify(assignment.id, spec_row.id)
        db.refresh(assignment)
        print("verify:", "ok" if report.get("ok") else "FAILED")
        for step in report.get("steps") or []:
            print(f"  {step['step']:<16} {step['status']:<5} {step.get('message') or ''}")
        if not report.get("ok"):
            if not no_grade:
                print("warning: verification failed; demo submissions are not created",
                      file=sys.stderr)
                return

    accounts = [
        ("student@opencs.local", ["D-error-q3.ipynb", "A-correct.ipynb"], False),
        ("student2@opencs.local", ["C-partial.ipynb"], False),
        ("demo.ana@opencs.local", ["B-different-style.ipynb"], False),
        ("demo.ben@opencs.local", ["E-infinite-loop.ipynb"], True),
        ("demo.chen@opencs.local", ["F-hardcoded.ipynb"], False),
        ("demo.dia@opencs.local", ["G-untouched.ipynb"], False),
        ("demo.eli@opencs.local", ["H-windows-out-of-order.ipynb"], False),
        ("demo.fay@opencs.local", [], False),
    ]
    if include_enrolled:
        enrolled = db.query(Enrollment).filter_by(course_id=course.id, role_in_course="student")
        for row in enrolled:
            user = db.get(User, row.user_id)
            if user and user.email not in {a for a, _, _ in accounts}:
                accounts.append((user.email, ["A-correct.ipynb"], False))

    display = {"demo.ana@opencs.local": "Demo · Ana", "demo.ben@opencs.local": "Demo · Ben",
               "demo.chen@opencs.local": "Demo · Chen", "demo.dia@opencs.local": "Demo · Dia",
               "demo.eli@opencs.local": "Demo · Eli", "demo.fay@opencs.local": "Demo · Fay"}
    grading = GradingService(db)
    service = AutogradeService(db)
    for email, files, mark_late in accounts:
        user = db.query(User).filter_by(email=email).one_or_none()
        if user is None:
            user = _ensure_user(db, email, display.get(email, email))
        _enroll(db, course, user)
        db.commit()
        for file_name in files:
            document = _load(f"submissions/{file_name}")
            result = grading.submit_upload(user, str(assignment.id),
                                           NotebookUpload(file_name=file_name,
                                                          notebook=document))
            submission_id = result["id"]
            if mark_late:
                from app.grading.models import Submission

                submission = db.get(Submission, submission_id)
                submission.is_late = True
                submission.submitted_at = dt.datetime.now(dt.UTC) - dt.timedelta(hours=5)
                db.commit()
            run = service.latest_run(submission_id)
            if run is not None and not no_grade and email != "demo.eli@opencs.local":
                service.execute_run(run.id)
                db.refresh(run)
                print(f"  {email:<26} {file_name:<30} {run.status} {run.score}/{run.max_score}")
            elif run is not None:
                print(f"  {email:<26} {file_name:<30} queued")

    print("\nDemo ready:")
    print(f"  course    {course.code}")
    print(f"  assignment /grade/{assignment.id}")
    print("  accounts  student@opencs.local, student2@opencs.local, demo.*@opencs.local")
    print(f"  password  {PASSWORD}")


def remove(db, course_code: str) -> None:
    course = db.query(Course).filter_by(code=course_code).one_or_none()
    if course is None:
        return
    assignment = db.query(Assignment).filter_by(course_id=course.id, slug=SLUG).one_or_none()
    if assignment is not None:
        db.delete(assignment)
        db.commit()
        print("removed demo assignment")
    for email in DEMO_EMAILS:
        user = db.query(User).filter_by(email=email).one_or_none()
        if user is not None:
            db.delete(user)
            print("removed", email)
    db.commit()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--course", default="CS-2410")
    parser.add_argument("--include-enrolled", action="store_true")
    parser.add_argument("--no-grade", action="store_true")
    parser.add_argument("--remove", action="store_true")
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    with SessionLocal() as db:
        if args.remove or args.reset:
            remove(db, args.course)
        if not args.remove or args.reset:
            seed(db, args.course, args.include_enrolled, args.no_grade)


if __name__ == "__main__":
    main()
