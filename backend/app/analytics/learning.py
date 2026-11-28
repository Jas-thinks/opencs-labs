"""Learning analytics: the learner's own dashboard and class-level insights.

Sources: lesson progress, learning events (page interactions), practice
attempts and the grading tables. Everything is computed on demand with
indexed, user- or course-scoped queries (target scale: <= 1,000 students).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections import Counter, defaultdict
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.time import ensure_utc, now_utc
from app.courses.models import Enrollment
from app.courses.permissions import get_course, require_course_staff
from app.grading.models import (
    Assignment,
    GradeCriterionScore,
    RubricCriterion,
    Submission,
    SubmissionGrade,
)
from app.learning.models import LearningEvent, LearningPath, Lesson, LessonProgress, Module
from app.practice.models import Exercise, PracticeAttempt
from app.users.models import User

#: Gaps between consecutive events longer than this end a study session.
SESSION_GAP = dt.timedelta(minutes=15)
#: Credit for a lone event (a session of one interaction).
MIN_SESSION = dt.timedelta(minutes=1)
BOOK_PATH = "book-track"


def topic_key(topic: str) -> tuple:
    """Natural order for practice topics: book chapters numerically, appendix last."""
    import re

    match = re.match(r"Book (Ch|App) (\w+)", topic)
    if not match:
        return (2, topic)
    kind, number = match.groups()
    return (0 if kind == "Ch" else 1, int(number) if number.isdigit() else 0, topic)


def _day(value: dt.datetime) -> dt.date:
    return ensure_utc(value).date()


def streaks(days: set[dt.date], today: dt.date) -> tuple[int, int]:
    """(current, longest) runs of consecutive active days. Today may be pending."""
    if not days:
        return 0, 0
    ordered = sorted(days)
    longest = run = 1
    for prev, cur in zip(ordered, ordered[1:]):
        run = run + 1 if (cur - prev).days == 1 else 1
        longest = max(longest, run)
    current = 0
    cursor = today if today in days else today - dt.timedelta(days=1)
    while cursor in days:
        current += 1
        cursor -= dt.timedelta(days=1)
    return current, longest


def session_minutes(times: list[dt.datetime]) -> float:
    """Estimated active minutes from a sorted list of event times."""
    if not times:
        return 0.0
    total = dt.timedelta()
    start = prev = times[0]
    for moment in times[1:]:
        if moment - prev > SESSION_GAP:
            total += max(prev - start, MIN_SESSION)
            start = moment
        prev = moment
    total += max(prev - start, MIN_SESSION)
    return total.total_seconds() / 60


class LearningAnalytics:
    def __init__(self, db: Session) -> None:
        self.db = db

    # -- shared --------------------------------------------------------------
    def _modules(self) -> list[dict[str, Any]]:
        rows = self.db.execute(
            select(LearningPath, Module, Lesson)
            .join(Module, Module.learning_path_id == LearningPath.id)
            .join(Lesson, Lesson.module_id == Module.id)
            .where(LearningPath.is_published, Module.is_published, Lesson.is_published)
            .order_by(LearningPath.position, Module.position, Lesson.position)
        ).all()
        modules: dict[uuid.UUID, dict[str, Any]] = {}
        for path, module, lesson in rows:
            entry = modules.setdefault(
                module.id,
                {
                    "path_slug": path.slug,
                    "path_title": path.title,
                    "module_slug": module.slug,
                    "title": module.title,
                    "lessons": [],
                },
            )
            entry["lessons"].append({"id": lesson.id, "slug": lesson.slug, "title": lesson.title})
        return list(modules.values())

    # -- the learner's own dashboard ----------------------------------------
    def learner(self, user: User, days: int = 365) -> dict[str, Any]:
        now = now_utc()
        today = now.date()
        since = now - dt.timedelta(days=days)

        events = self.db.execute(
            select(LearningEvent.created_at, LearningEvent.kind, LearningEvent.lesson_id)
            .where(LearningEvent.user_id == user.id, LearningEvent.created_at >= since)
            .order_by(LearningEvent.created_at)
        ).all()
        attempts = self.db.execute(
            select(PracticeAttempt, Exercise.topic, Exercise.title, Exercise.slug)
            .join(Exercise, Exercise.id == PracticeAttempt.exercise_id)
            .where(PracticeAttempt.user_id == user.id)
        ).all()
        progress = {
            row.lesson_id: row
            for row in self.db.scalars(select(LessonProgress).where(LessonProgress.user_id == user.id))
        }
        lesson_titles = dict(self.db.execute(select(Lesson.id, Lesson.title)).all())

        # Activity calendar ------------------------------------------------
        per_day: dict[dt.date, dict[str, Any]] = defaultdict(
            lambda: {"events": 0, "runs": 0, "checks_passed": 0, "practice": 0, "completed": 0, "lessons": set()}
        )
        times_by_day: dict[dt.date, list[dt.datetime]] = defaultdict(list)
        for created_at, kind, lesson_id in events:
            moment = ensure_utc(created_at)
            day = per_day[moment.date()]
            day["events"] += 1
            day["runs"] += kind == "run"
            day["checks_passed"] += kind in ("check_pass", "quiz_pass")
            day["lessons"].add(lesson_titles.get(lesson_id, ""))
            times_by_day[moment.date()].append(moment)
        for attempt, _topic, title, _slug in attempts:
            moment = ensure_utc(attempt.submitted_at or attempt.started_at)
            if moment and moment >= since:
                day = per_day[moment.date()]
                day["practice"] += 1
                day["lessons"].add(f"Practice: {title}")
                times_by_day[moment.date()].append(moment)
        for row in progress.values():
            if row.completed_at and ensure_utc(row.completed_at) >= since:
                day = per_day[_day(row.completed_at)]
                day["completed"] += 1
                day["lessons"].add(lesson_titles.get(row.lesson_id, ""))
        activity = [
            {
                "date": day.isoformat(),
                "count": values["events"] + values["practice"] + values["completed"],
                "runs": values["runs"],
                "checks_passed": values["checks_passed"],
                "practice": values["practice"],
                "completed": values["completed"],
                "items": sorted(t for t in values["lessons"] if t)[:6],
            }
            for day, values in sorted(per_day.items())
        ]
        active_days = {day for day, values in per_day.items() if values["events"] or values["practice"] or values["completed"]}
        current_streak, longest_streak = streaks(active_days, today)

        # Time on task per ISO week ----------------------------------------
        weekly: dict[dt.date, float] = defaultdict(float)
        for day, times in times_by_day.items():
            weekly[day - dt.timedelta(days=day.weekday())] += session_minutes(sorted(times))
        last_weeks = [today - dt.timedelta(days=today.weekday() + 7 * i) for i in range(11, -1, -1)]
        time_per_week = [{"week": w.isoformat(), "minutes": round(weekly.get(w, 0.0))} for w in last_weeks]

        # Curriculum progress ----------------------------------------------
        modules = self._modules()
        next_lesson = None
        module_rows = []
        for module in modules:
            done = [l for l in module["lessons"] if progress.get(l["id"]) and progress[l["id"]].status == "completed"]
            started = [l for l in module["lessons"] if l["id"] in progress]
            upcoming = next((l for l in module["lessons"] if l not in done), None)
            if next_lesson is None and upcoming and module["path_slug"] == BOOK_PATH:
                next_lesson = {"slug": upcoming["slug"], "title": upcoming["title"], "module": module["title"]}
            module_rows.append(
                {
                    "path_slug": module["path_slug"],
                    "path_title": module["path_title"],
                    "module_slug": module["module_slug"],
                    "title": module["title"],
                    "total": len(module["lessons"]),
                    "completed": len(done),
                    "started": len(started),
                    "next_lesson": upcoming["slug"] if upcoming else None,
                }
            )

        # Practice by topic --------------------------------------------------
        exercises = self.db.execute(
            select(Exercise.id, Exercise.topic).where(Exercise.is_published.is_(True))
        ).all()
        total_by_topic = Counter(topic for _id, topic in exercises)
        solved: dict[str, set] = defaultdict(set)
        tried: dict[str, set] = defaultdict(set)
        submissions_total = 0
        accepted_total = 0
        for attempt, topic, _title, _slug in attempts:
            tried[topic].add(attempt.exercise_id)
            if attempt.submitted_at:
                submissions_total += 1
                accepted_total += attempt.status == "passed"
            if attempt.status == "passed":
                solved[topic].add(attempt.exercise_id)
        practice = [
            {
                "topic": topic,
                "total": total,
                "solved": len(solved.get(topic, ())),
                "attempted": len(tried.get(topic, ())),
            }
            for topic, total in sorted(total_by_topic.items(), key=lambda item: topic_key(item[0]))
        ]
        weakest = sorted(
            (p for p in practice if p["attempted"] > p["solved"]),
            key=lambda p: (p["solved"] / max(p["attempted"], 1), -p["attempted"]),
        )[:3]

        # Assignment scores (latest returned grade per assignment) -----------
        scored = self.db.execute(
            select(Submission, Assignment)
            .join(Assignment, Assignment.id == Submission.assignment_id)
            .where(Submission.user_id == user.id, Submission.final_score.is_not(None))
            .order_by(Submission.submitted_at)
        ).all()
        latest_scores: dict[uuid.UUID, tuple[Submission, Assignment]] = {}
        for submission, assignment in scored:
            latest_scores[assignment.id] = (submission, assignment)
        score_trend = [
            {
                "assignment_id": str(assignment.id),
                "title": assignment.title,
                "percent": round(float(submission.final_score) / assignment.max_points * 100, 1)
                if assignment.max_points
                else None,
                "date": ensure_utc(submission.submitted_at).isoformat(),
                "due_at": ensure_utc(assignment.due_at).isoformat() if assignment.due_at else None,
            }
            for submission, assignment in latest_scores.values()
        ]
        percents = [row["percent"] for row in score_trend if row["percent"] is not None]

        completed_lessons = sum(1 for row in progress.values() if row.status == "completed")
        return {
            "kpis": {
                "lessons_completed": completed_lessons,
                "lessons_total": sum(len(m["lessons"]) for m in modules),
                "problems_solved": sum(p["solved"] for p in practice),
                "problems_attempted": sum(p["attempted"] for p in practice),
                "acceptance_rate": round(accepted_total / submissions_total, 3) if submissions_total else None,
                "current_streak": current_streak,
                "longest_streak": longest_streak,
                "average_score": round(sum(percents) / len(percents), 1) if percents else None,
                "active_days_30": sum(1 for d in active_days if (today - d).days < 30),
                "minutes_this_week": time_per_week[-1]["minutes"] if time_per_week else 0,
            },
            "activity": activity,
            "time_per_week": time_per_week,
            "modules": module_rows,
            "practice": practice,
            "score_trend": score_trend,
            "next_lesson": next_lesson,
            "weakest_topics": [p["topic"] for p in weakest],
        }

    # -- class insights -------------------------------------------------------
    def course_insights(self, user: User, course_id: str, assignment_id: str | None = None) -> dict[str, Any]:
        course = get_course(self.db, course_id)
        require_course_staff(self.db, user, course.id)
        students = self.db.execute(
            select(User.id, User.display_name)
            .join(Enrollment, Enrollment.user_id == User.id)
            .where(Enrollment.course_id == course.id, Enrollment.role_in_course == "student")
            .order_by(User.display_name)
        ).all()
        names = {uid: name for uid, name in students}
        student_ids = list(names)

        assignments = list(
            self.db.scalars(
                select(Assignment).where(
                    Assignment.course_id == course.id,
                    Assignment.archived_at.is_(None),
                    Assignment.is_published.is_(True),
                )
            )
        )
        by_id = {a.id: a for a in assignments}
        subs = list(
            self.db.scalars(
                select(Submission).where(
                    Submission.assignment_id.in_(list(by_id) or [uuid.uuid4()]),
                    Submission.user_id.in_(student_ids or [uuid.uuid4()]),
                )
            )
        )
        latest: dict[tuple[uuid.UUID, uuid.UUID], Submission] = {}
        for submission in sorted(subs, key=lambda s: (s.attempt_number, ensure_utc(s.submitted_at))):
            latest[(submission.assignment_id, submission.user_id)] = submission
        graded_ids = set(
            self.db.scalars(
                select(SubmissionGrade.submission_id).where(
                    SubmissionGrade.submission_id.in_([s.id for s in latest.values()] or [uuid.uuid4()])
                )
            )
        )

        # Funnel (selected assignment or all) ---------------------------------
        scope = [a for a in assignments if not assignment_id or str(a.id) == str(assignment_id)]
        scope_ids = {a.id for a in scope}
        scoped = [s for (aid, _uid), s in latest.items() if aid in scope_ids]
        funnel = {
            "assigned": len(student_ids) * len(scope),
            "submitted": len(scoped),
            "graded": sum(1 for s in scoped if s.id in graded_ids),
            "returned": sum(1 for s in scoped if s.final_score is not None),
        }

        # Submissions over time (every attempt), late flagged -------------------
        timeline_counter: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for submission in subs:
            if submission.assignment_id not in scope_ids:
                continue
            key = _day(submission.submitted_at).isoformat()
            timeline_counter[key][0] += 1
            timeline_counter[key][1] += bool(submission.is_late)
        timeline = [
            {"date": day, "on_time": total - late, "late": late}
            for day, (total, late) in sorted(timeline_counter.items())
        ]
        due_dates = [
            {"assignment_id": str(a.id), "title": a.title, "due_at": ensure_utc(a.due_at).isoformat()}
            for a in scope
            if a.due_at
        ]

        # Per-student score points (histogram drill-down, scatter) -------------
        scores = []
        per_student_pct: dict[uuid.UUID, list[float]] = defaultdict(list)
        for (aid, uid), submission in latest.items():
            if submission.final_score is None or not by_id[aid].max_points:
                continue
            pct = round(float(submission.final_score) / by_id[aid].max_points * 100, 1)
            per_student_pct[uid].append(pct)
            if aid in scope_ids:
                scores.append({"assignment_id": str(aid), "user_id": str(uid), "name": names.get(uid, ""), "percent": pct})

        # Learning signals per student ------------------------------------------
        modules = self._modules()
        book_modules = [m for m in modules if m["path_slug"] == BOOK_PATH]
        lesson_module = {l["id"]: m["module_slug"] for m in modules for l in m["lessons"]}
        module_sizes = {m["module_slug"]: len(m["lessons"]) for m in modules}
        completed_rows = self.db.execute(
            select(LessonProgress.user_id, LessonProgress.lesson_id).where(
                LessonProgress.user_id.in_(student_ids or [uuid.uuid4()]),
                LessonProgress.status == "completed",
            )
        ).all()
        completed_by_student: dict[uuid.UUID, Counter] = defaultdict(Counter)
        for uid, lesson_id in completed_rows:
            if lesson_id in lesson_module:
                completed_by_student[uid][lesson_module[lesson_id]] += 1
        total_lessons = sum(module_sizes.values()) or 1
        solved_rows = self.db.execute(
            select(PracticeAttempt.user_id, func.count(func.distinct(PracticeAttempt.exercise_id)))
            .where(PracticeAttempt.user_id.in_(student_ids or [uuid.uuid4()]), PracticeAttempt.status == "passed")
            .group_by(PracticeAttempt.user_id)
        ).all()
        solved = dict(solved_rows)
        student_rows = []
        for uid in student_ids:
            pcts = per_student_pct.get(uid, [])
            done = sum(completed_by_student[uid].values())
            student_rows.append(
                {
                    "user_id": str(uid),
                    "name": names[uid],
                    "average_percent": round(sum(pcts) / len(pcts), 1) if pcts else None,
                    "submitted": sum(1 for (aid, u) in latest if u == uid),
                    "lessons_completed": done,
                    "lesson_completion": round(done / total_lessons * 100, 1),
                    "practice_solved": int(solved.get(uid, 0)),
                }
            )
        book_progress = {
            "modules": [{"slug": m["module_slug"], "title": m["title"], "lessons": len(m["lessons"])} for m in book_modules],
            "students": [
                {
                    "user_id": str(uid),
                    "name": names[uid],
                    "percent": {
                        m["module_slug"]: round(
                            completed_by_student[uid][m["module_slug"]] / max(len(m["lessons"]), 1) * 100
                        )
                        for m in book_modules
                    },
                }
                for uid in student_ids
            ],
        }

        # Criterion mastery with weakest students -------------------------------
        scoped_graded = [s.id for s in scoped if s.id in graded_ids]
        grade_rows = self.db.execute(
            select(SubmissionGrade.submission_id, SubmissionGrade.revision, SubmissionGrade.id).where(
                SubmissionGrade.submission_id.in_(scoped_graded or [uuid.uuid4()])
            )
        ).all()
        newest: dict[uuid.UUID, tuple[int, uuid.UUID]] = {}
        for submission_id, revision, grade_id in grade_rows:
            if submission_id not in newest or revision > newest[submission_id][0]:
                newest[submission_id] = (revision, grade_id)
        owner = {s.id: s.user_id for s in scoped}
        grade_owner = {grade_id: owner[sid] for sid, (_rev, grade_id) in newest.items()}
        criterion_rows = self.db.execute(
            select(GradeCriterionScore.submission_grade_id, GradeCriterionScore.points, RubricCriterion.key,
                   RubricCriterion.label, RubricCriterion.max_points)
            .join(RubricCriterion, RubricCriterion.id == GradeCriterionScore.criterion_id)
            .where(GradeCriterionScore.submission_grade_id.in_(list(grade_owner) or [uuid.uuid4()]))
        ).all()
        crit: dict[tuple[str, str], dict[str, Any]] = {}
        for grade_id, points, key, label, max_points in criterion_rows:
            entry = crit.setdefault((key, label), {"earned": 0.0, "max": 0.0, "students": defaultdict(lambda: [0.0, 0.0])})
            entry["earned"] += float(points)
            entry["max"] += float(max_points)
            pair = entry["students"][grade_owner[grade_id]]
            pair[0] += float(points)
            pair[1] += float(max_points)
        criteria = []
        for (key, label), entry in sorted(crit.items()):
            per = [
                {"user_id": str(uid), "name": names.get(uid, ""), "percent": round(e / m * 100, 1) if m else None}
                for uid, (e, m) in entry["students"].items()
            ]
            per.sort(key=lambda row: (row["percent"] is None, row["percent"]))
            criteria.append(
                {
                    "key": key,
                    "label": label,
                    "average_percent": round(entry["earned"] / entry["max"] * 100, 1) if entry["max"] else None,
                    "weakest": per[:5],
                }
            )

        return {
            "course_id": str(course.id),
            "assignment_id": str(assignment_id) if assignment_id else None,
            "assignments": [
                {"id": str(a.id), "title": a.title, "max_points": a.max_points,
                 "due_at": ensure_utc(a.due_at).isoformat() if a.due_at else None}
                for a in sorted(assignments, key=lambda a: (a.due_at is None, ensure_utc(a.due_at) or now_utc()))
            ],
            "funnel": funnel,
            "timeline": timeline,
            "due_dates": due_dates,
            "scores": scores,
            "students": student_rows,
            "criteria": criteria,
            "book_progress": book_progress,
        }
