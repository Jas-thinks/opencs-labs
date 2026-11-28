#!/usr/bin/env python3
"""Development only: give the demo accounts realistic learning history.

Fills the local database (never run against production) with ~8 weeks of
lesson interactions, completed lessons, practice attempts and a second graded
assignment, so the Progress dashboard and the class Insights have something to
show. Idempotent: re-running replaces the synthetic rows it created.

Usage (after scripts/seed.py, same environment):
    python scripts/demo_activity.py
"""

from __future__ import annotations

import datetime as dt
import random
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import delete, select  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.db.base import utcnow  # noqa: E402
import app.db.registry  # noqa: E402,F401
from app.db.session import SessionLocal  # noqa: E402
from app.courses.models import Course, Enrollment  # noqa: E402
from app.grading.models import (  # noqa: E402
    Assignment,
    GradeCriterionScore,
    Rubric,
    RubricCriterion,
    Submission,
    SubmissionGrade,
)
from app.learning.models import LearningEvent, LearningPath, Lesson, LessonProgress, Module  # noqa: E402
from app.notebooks.models import Notebook, NotebookVersion  # noqa: E402
from app.practice.models import Exercise, PracticeAttempt  # noqa: E402
from app.users.models import User  # noqa: E402

DEMO_TAG = "demo-activity"
PROFILES = {
    # email: (active-day probability, lessons completed, practice skill, assignment skill)
    "student@opencs.local": (0.62, 11, 0.8, 0.86),
    "student2@opencs.local": (0.35, 5, 0.55, 0.68),
}


def main() -> int:
    if settings.env == "production":
        print("refusing to run in production", file=sys.stderr)
        return 2
    rng = random.Random(7)
    now = utcnow()
    with SessionLocal() as db:
        users = {u.email: u for u in db.scalars(select(User).where(User.email.in_(list(PROFILES))))}
        book_lessons = list(
            db.scalars(
                select(Lesson)
                .join(Module, Module.id == Lesson.module_id)
                .join(LearningPath, LearningPath.id == Module.learning_path_id)
                .where(LearningPath.slug == "book-track")
                .order_by(Module.position, Lesson.position)
            )
        )
        exercises = list(db.scalars(select(Exercise).where(Exercise.slug.like("book-%")).order_by(Exercise.position)))
        if not book_lessons or not exercises:
            print("seed the book track first (scripts/seed.py)", file=sys.stderr)
            return 1

        for email, (p_active, n_done, practice_skill, _skill) in PROFILES.items():
            user = users.get(email)
            if user is None:
                continue
            db.execute(delete(LearningEvent).where(LearningEvent.user_id == user.id))
            db.execute(
                delete(PracticeAttempt).where(PracticeAttempt.user_id == user.id, PracticeAttempt.mode == "sandbox")
            )
            done = book_lessons[:n_done]
            for index, lesson in enumerate(book_lessons[: n_done + 2]):
                progress = db.scalar(
                    select(LessonProgress).where(LessonProgress.user_id == user.id, LessonProgress.lesson_id == lesson.id)
                )
                if progress is None:
                    progress = LessonProgress(user_id=user.id, lesson_id=lesson.id)
                    db.add(progress)
                if lesson in done:
                    progress.status = "completed"
                    progress.completed_at = now - dt.timedelta(days=(n_done - index) * 4 + rng.randint(0, 2))
                else:
                    progress.status = "in_progress"
                    progress.completed_at = None
            # Daily interactions over the last 56 days (denser recently, streak up to today).
            for days_ago in range(56, -1, -1):
                chance = p_active + (0.25 if days_ago < 6 else 0)
                if days_ago > 2 and rng.random() > chance:
                    continue
                lesson = book_lessons[min(len(book_lessons) - 1, max(0, n_done - days_ago // 5))]
                start = (now - dt.timedelta(days=days_ago)).replace(hour=rng.randint(9, 20), minute=rng.randint(0, 59))
                moment = start
                for _ in range(rng.randint(6, 28)):
                    moment += dt.timedelta(seconds=rng.randint(20, 240))
                    if moment > now:
                        break
                    kind = rng.choices(["run", "view", "check_pass", "check_fail", "hint", "quiz_pass"], [8, 3, 2, 1, 1, 1])[0]
                    db.add(LearningEvent(user_id=user.id, lesson_id=lesson.id, stage=rng.choice(
                        ["inspect", "execute", "debug", "practice"]), block_id=DEMO_TAG, kind=kind, created_at=moment))
            # Sandbox practice submissions.
            for index, exercise in enumerate(exercises[: n_done + 3]):
                attempts = rng.randint(1, 3)
                for number in range(1, attempts + 1):
                    passed = number == attempts and rng.random() < practice_skill
                    at = now - dt.timedelta(days=max(0, (n_done + 3 - index) * 3 - number), hours=rng.randint(0, 8))
                    tests = (exercise.evaluation or {}).get("tests", [])
                    db.add(
                        PracticeAttempt(
                            user_id=user.id,
                            exercise_id=exercise.id,
                            attempt_number=number,
                            status="passed" if passed else "failed",
                            score=1.0 if passed else round(rng.uniform(0.25, 0.75), 2),
                            feedback={"tests": [
                                {"id": t.get("id"), "description": t.get("description", ""),
                                 "passed": passed or i == 0, "message": ""}
                                for i, t in enumerate(tests)
                            ]},
                            started_at=at - dt.timedelta(minutes=12),
                            submitted_at=at,
                            completed_at=at if passed else None,
                            mode="sandbox",
                            source="# demo submission\n",
                        )
                    )
        db.commit()
        _graded_assignment(db, users, rng, now)
        db.commit()
    print("demo activity written for", ", ".join(PROFILES))
    return 0


def _graded_assignment(db, users, rng, now) -> None:
    """A past assignment with a 3-criterion rubric, graded and returned for both students."""
    course = db.scalar(select(Course).order_by(Course.created_at))
    instructor = db.scalar(select(User).where(User.email == "instructor@opencs.local"))
    if course is None or instructor is None:
        return
    assignment = db.scalar(select(Assignment).where(Assignment.course_id == course.id, Assignment.slug == "tips-analysis"))
    if assignment is None:
        assignment = Assignment(course_id=course.id, slug="tips-analysis", title="Tips analysis report",
                                created_by=instructor.id, kind="project", max_points=50,
                                description="Group the tips data by day and party size; explain what drives tip percentage.",
                                is_published=True, due_at=now - dt.timedelta(days=9))
        db.add(assignment)
        db.flush()
        rubric = Rubric(assignment_id=assignment.id, title="Analysis rubric", total_points=50, created_by=instructor.id)
        db.add(rubric)
        db.flush()
        for pos, (key, label, pts) in enumerate([("analysis", "Analysis and correctness", 25),
                                                  ("code", "Code quality", 15), ("explain", "Explanation", 10)]):
            db.add(RubricCriterion(rubric_id=rubric.id, key=key, label=label, max_points=pts, position=pos))
        db.flush()
    rubric = db.scalar(select(Rubric).where(Rubric.assignment_id == assignment.id))
    criteria = list(db.scalars(select(RubricCriterion).where(RubricCriterion.rubric_id == rubric.id)))
    for email, (_p, _n, _ps, skill) in PROFILES.items():
        user = users.get(email)
        if user is None or db.scalar(select(Submission.id).where(
                Submission.assignment_id == assignment.id, Submission.user_id == user.id)):
            continue
        notebook = Notebook(user_id=user.id, title="Tips analysis", file_name=f"tips-analysis-{uuid.uuid4().hex[:6]}.ipynb",
                            kind="personal")
        db.add(notebook)
        db.flush()
        version = db.scalar(select(NotebookVersion).order_by(NotebookVersion.created_at).limit(1))
        if version is None:
            return  # needs at least one stored notebook version to reference
        late = rng.random() < 0.4
        submitted = assignment.due_at + dt.timedelta(hours=rng.randint(2, 30)) if late else assignment.due_at - dt.timedelta(days=rng.randint(0, 3))
        submission = Submission(assignment_id=assignment.id, user_id=user.id, notebook_id=notebook.id,
                                notebook_version_id=version.id, attempt_number=1, status="graded", is_late=late,
                                submitted_at=submitted, graded_at=submitted + dt.timedelta(days=2))
        db.add(submission)
        db.flush()
        points = {c.id: round(c.max_points * min(1, max(0.3, rng.gauss(skill, 0.08))) * 2) / 2 for c in criteria}
        total = sum(points.values())
        grade = SubmissionGrade(submission_id=submission.id, revision=1, rubric_id=rubric.id, total_points=total,
                                feedback="Clear grouping; explain the outliers next time.", graded_by=instructor.id,
                                published_at=submission.graded_at, released_at=submission.graded_at, final_score=total)
        db.add(grade)
        db.flush()
        for criterion in criteria:
            db.add(GradeCriterionScore(submission_grade_id=grade.id, criterion_id=criterion.id, points=points[criterion.id]))
        submission.final_score = total
        submission.score_source = "manual"


if __name__ == "__main__":
    raise SystemExit(main())
