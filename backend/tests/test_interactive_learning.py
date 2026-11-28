"""Stage 2/4: learning events, exercise sandbox (starter, sample tests, submissions)."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.learning.models import LearningEvent
from app.practice.models import Exercise, PracticeAttempt
from app.practice.service import sample_tests, starter_code


def test_record_events_batches_and_clamps(student_client, lesson, db: Session):
    old = (dt.datetime.now(dt.UTC) - dt.timedelta(days=3)).isoformat()
    response = student_client.post(
        "/api/v1/learning/events",
        json={"events": [
            {"lesson_slug": "test-lesson", "stage": "inspect", "block_id": "c1", "kind": "run"},
            {"lesson_slug": "test-lesson", "stage": "practice", "block_id": "ex1", "kind": "check_pass", "at": old},
            {"lesson_slug": "no-such-lesson", "kind": "view"},
        ]},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"accepted": 2}
    rows = list(db.scalars(select(LearningEvent).order_by(LearningEvent.kind)))
    assert [r.kind for r in rows] == ["check_pass", "run"]
    # A timestamp older than 24 h is replaced by "now".
    assert all(
        (dt.datetime.now(dt.UTC) - r.created_at.replace(tzinfo=dt.UTC)).total_seconds() < 60 for r in rows
    )


def test_record_events_validates_kind_and_auth(client, student_client, lesson):
    bad = student_client.post("/api/v1/learning/events", json={"events": [{"lesson_slug": "test-lesson", "kind": "hack"}]})
    assert bad.status_code == 422
    assert client.post("/api/v1/learning/events", json={"events": []}).status_code in (401, 422)


def test_starter_code_flattens_cells():
    code = starter_code({"cells": ["import pandas as pd", {"cell_type": "markdown", "source": "## Step 2\nDo it"}, {"source": "x = 1\n"}]})
    assert code == "import pandas as pd\n\n# ## Step 2\n# Do it\n\nx = 1\n"


def test_sample_tests_policy():
    one = {"tests": [{"id": "a", "code": "assert 1"}]}
    two = {"tests": [{"id": "a", "code": "assert 1"}, {"id": "b", "code": "assert 2"}]}
    flagged = {"tests": [{"id": "a", "code": "assert 1"}, {"id": "b", "code": "assert 2", "sample": True}]}
    assert sample_tests(one) == []
    assert [t["id"] for t in sample_tests(two)] == ["a"]
    assert [t["id"] for t in sample_tests(flagged)] == ["b"]


def _two_test_exercise(db: Session, exercise: Exercise) -> Exercise:
    exercise.evaluation = {
        "type": "python_assertions",
        "tests": [
            {"id": "visible", "description": "df loaded", "code": "assert 'df' in globals()"},
            {"id": "hidden", "description": "secret shape", "code": "assert df.shape == (150, 5)  # HIDDEN"},
        ],
    }
    db.commit()
    return exercise


def test_detail_exposes_starter_and_only_sample_tests(student_client, exercise, db: Session):
    _two_test_exercise(db, exercise)
    body = student_client.get("/api/v1/practice/exercises/test-exercise").json()
    assert "pd.read_csv" in body["starter_code"]
    assert [t["id"] for t in body["sample_tests"]] == ["visible"]
    assert body["hidden_test_count"] == 1
    assert "HIDDEN" not in str(body)


def test_sandbox_submission_grades_all_tests_and_keeps_source(student_client, exercise, grader, db: Session):
    _two_test_exercise(db, exercise)
    response = student_client.post(
        "/api/v1/practice/exercises/test-exercise/submissions", json={"source": "df = 1"}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["passed"] is True and body["mode"] == "sandbox"
    assert {t["id"]: t["sample"] for t in body["tests"]} == {"visible": True, "hidden": False}
    assert grader.calls == 1
    attempt = db.scalar(select(PracticeAttempt))
    assert attempt.mode == "sandbox" and attempt.source == "df = 1" and attempt.notebook_id is None

    grader.passed = False
    second = student_client.post(
        "/api/v1/practice/exercises/test-exercise/submissions", json={"source": "df = 2"}
    ).json()
    assert second["attempt_number"] == 2 and second["passed"] is False
    history = student_client.get("/api/v1/practice/exercises/test-exercise/submissions").json()
    assert [h["attempt_number"] for h in history] == [2, 1]
    # Progress counts sandbox passes.
    detail = student_client.get("/api/v1/practice/exercises/test-exercise").json()
    assert detail["completed"] is True and detail["attempts"] == 2


def test_sandbox_history_is_private(student_client, other_student_client, exercise):
    student_client.post("/api/v1/practice/exercises/test-exercise/submissions", json={"source": "x = 1"})
    assert other_student_client.get("/api/v1/practice/exercises/test-exercise/submissions").json() == []


def test_sandbox_rejects_empty_source(student_client, exercise):
    assert student_client.post("/api/v1/practice/exercises/test-exercise/submissions", json={"source": ""}).status_code == 422
