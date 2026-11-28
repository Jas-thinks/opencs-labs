"""Stage 5/6c: learner dashboard and class insights."""

from __future__ import annotations

import datetime as dt

from app.analytics.learning import session_minutes, streaks


def test_streaks_and_sessions():
    today = dt.date(2026, 11, 28)
    days = {today - dt.timedelta(days=n) for n in (1, 2, 3, 7, 8)}
    assert streaks(days, today) == (3, 3)
    assert streaks(days | {today}, today) == (4, 4)
    assert streaks(set(), today) == (0, 0)
    t0 = dt.datetime(2026, 1, 1, 10, 0)
    times = [t0, t0 + dt.timedelta(minutes=5), t0 + dt.timedelta(minutes=9), t0 + dt.timedelta(hours=2)]
    assert session_minutes(times) == 9 + 1


def test_learner_dashboard(student_client, lesson, exercise):
    student_client.post("/api/v1/learning/events", json={"events": [
        {"lesson_slug": "test-lesson", "stage": "inspect", "kind": "run"},
        {"lesson_slug": "test-lesson", "stage": "inspect", "kind": "check_pass"},
    ]})
    student_client.post("/api/v1/learning/lessons/test-lesson/progress", json={"status": "completed"})
    student_client.post("/api/v1/practice/exercises/test-exercise/submissions", json={"source": "df = 1"})
    body = student_client.get("/api/v1/analytics/me/learning").json()
    k = body["kpis"]
    assert k["lessons_completed"] == 1 and k["lessons_total"] == 1
    assert k["problems_solved"] == 1 and k["current_streak"] == 1
    assert body["activity"][-1]["runs"] == 1 and body["activity"][-1]["completed"] == 1
    assert body["modules"][0]["completed"] == 1
    assert body["practice"][0] == {"topic": "Pandas", "total": 1, "solved": 1, "attempted": 1}
    assert len(body["time_per_week"]) == 12


def test_course_insights_staff_only(instructor_client, student_client, other_student_client, course):
    created = instructor_client.post(
        f"/api/v1/courses/{course.id}/assignments", json={"title": "A1", "max_points": 10, "is_published": True}
    ).json()
    notebook = student_client.post("/api/v1/notebooks", json={"title": "W"}).json()
    sub = student_client.post(
        f"/api/v1/assignments/{created['id']}/submissions", json={"notebook_id": notebook["id"]}
    ).json()
    rubric = instructor_client.get(f"/api/v1/assignments/{created['id']}/rubric").json()
    instructor_client.post(
        f"/api/v1/submissions/{sub['id']}/grade",
        json={"criteria": [{"criterion_id": rubric["criteria"][0]["id"], "points": 7}], "release": True},
    )
    body = instructor_client.get(f"/api/v1/analytics/courses/{course.id}/insights").json()
    assert body["funnel"]["submitted"] == 1 and body["funnel"]["graded"] == 1
    assert body["timeline"][0]["on_time"] + body["timeline"][0]["late"] == 1
    assert body["criteria"][0]["key"] == "overall"
    assert any(row["submitted"] == 1 for row in body["students"])
    assert student_client.get(f"/api/v1/analytics/courses/{course.id}/insights").status_code == 403
