"""Autograder unit tests: scoring, spec validation, and the run pipeline."""

from __future__ import annotations

import pytest

from app.autograde import service as autograde_service
from app.autograde.models import AutogradeRun, AutogradeSpec
from app.autograde.scoring import score_run
from app.autograde.service import AutogradeService
from app.autograde.spec import build_function_calls, validate_spec
from app.core.errors import Conflict
from app.core.time import now_utc
from app.db.base import utcnow
from app.grading.models import Assignment, Rubric, RubricCriterion, Submission, SubmissionGrade
from app.notebooks.models import Notebook
from app.notebooks.versions import NotebookVersionService


class _Crit:
    def __init__(self, id, key, max_points):
        self.id, self.key, self.max_points = id, key, max_points


def test_scoring_rounds_and_scales_proportionally():
    criteria = [_Crit("c1", "q1", 5.0)]
    spec = {"criteria": {"q1": {"checks": [
        {"id": "a", "points": 1},
        {"id": "b", "points": 1},
    ]}}}
    results = [{"id": "a", "outcome": "passed"}, {"id": "b", "outcome": "failed"}]
    scored = score_run(results, spec, criteria)
    assert scored["auto_score"] == 2.5
    assert scored["auto_max"] == 5.0


def test_scoring_all_or_nothing_and_manual():
    criteria = [_Crit("c1", "q1", 4.0), _Crit("c2", "q2", 6.0)]
    spec = {"criteria": {
        "q1": {"all_or_nothing": True, "checks": [{"id": "a", "points": 1},
                                                  {"id": "b", "points": 1}]},
        "q2": {"manual": True, "checks": []},
    }}
    results = [{"id": "a", "outcome": "passed"}, {"id": "b", "outcome": "failed"}]
    scored = score_run(results, spec, criteria)
    assert scored["criteria"]["c1"] == 0.0
    assert scored["criteria"]["c2"] is None
    assert scored["auto_score"] == 0.0
    assert scored["auto_max"] == 4.0


def test_spec_validation_rejects_duplicates_and_bad_coverage():
    spec = {"criteria": {"q1": {"checks": [
        {"id": "x", "kind": "value", "name": "v", "points": 1},
        {"id": "x", "kind": "value", "name": "w", "points": 1},
    ]}}}
    with pytest.raises(Conflict) as exc:
        validate_spec(spec, rubric_keys={"q1"}, dataset_slugs=set())
    assert exc.value.code == "SPEC_DUPLICATE_CHECK_ID"

    full = {"criteria": {"q1": {"manual": True, "hints": []}}}
    with pytest.raises(Conflict) as exc:
        validate_spec(full, rubric_keys={"q1", "q2"}, dataset_slugs=set(),
                      autograde_mode="auto_release")
    assert exc.value.code == "AUTO_RELEASE_NEEDS_FULL_COVERAGE"


def test_hidden_calls_are_deterministic():
    spec = {"criteria": {"q1": {"checks": [{
        "id": "f", "kind": "function", "name": "f", "points": 1,
        "cases": [{"id": "c1", "args": [2, 3], "kwargs": {}}],
        "hidden": {"count": 5, "generators": [
            {"kind": "int", "lo": 1, "hi": 9},
            {"kind": "int", "lo": 1, "hi": 9}]},
    }]}}}
    first = build_function_calls(spec, 1)
    second = build_function_calls(spec, 1)
    assert first == second
    assert len([c for c in first if c["case_id"].startswith("hidden-")]) == 5


def _seed_assignment(db, users, course):
    instructor = users["instructor@test.local"]
    assignment = Assignment(
        course_id=course.id, slug="ag-test", title="Autograde test",
        created_by=instructor.id, autograde_mode="review",
    )
    db.add(assignment)
    db.flush()
    rubric = Rubric(assignment_id=assignment.id, title="Rubric", total_points=2,
                    created_by=instructor.id)
    db.add(rubric)
    db.flush()
    criterion = RubricCriterion(rubric_id=rubric.id, key="q1", label="Q1",
                                max_points=2, position=0)
    db.add(criterion)
    db.flush()
    spec = AutogradeSpec(
        assignment_id=assignment.id, version=1, status="verified",
        spec={"criteria": {"q1": {"section": "q1", "checks": [
            {"id": "q1-x", "kind": "value", "name": "x", "at": "q1", "points": 2}]}}},
        created_by=instructor.id,
    )
    db.add(spec)
    db.flush()
    assignment.autograde_spec_id = spec.id
    student = users["student1@test.local"]
    notebook = Notebook(user_id=student.id, title="sub", kind="upload",
                        file_name="sub.ipynb")
    db.add(notebook)
    db.flush()
    version, _ = NotebookVersionService(db).create_version(
        notebook, {"nbformat": 4, "nbformat_minor": 5, "metadata": {}, "cells": []},
        kind="submission", commit=False)
    submission = Submission(
        assignment_id=assignment.id, user_id=student.id, notebook_id=notebook.id,
        notebook_version_id=version.id, attempt_number=1, submitted_at=now_utc(),
    )
    db.add(submission)
    db.flush()
    run = AutogradeRun(
        assignment_id=assignment.id, submission_id=submission.id, user_id=student.id,
        notebook_version_id=version.id, status="queued", trigger="manual",
        queued_at=utcnow(),
    )
    db.add(run)
    db.commit()
    return assignment, submission, run


def test_execute_run_creates_unreleased_auto_draft(db, users, course, monkeypatch):
    _assignment, submission, run = _seed_assignment(db, users, course)
    service = AutogradeService(db)
    monkeypatch.setattr(service, "_document", lambda _vid: {"nbformat": 4, "cells": []})
    payload = {
        "status": "ok",
        "checks": [{"id": "q1-x", "outcome": "passed"}],
        "cells": [], "sections": {}, "notes": [], "duration_s": 0.5,
        "runner_version": "2.0.0", "process": {"exit": "done"},
    }
    monkeypatch.setattr(service, "_execute", lambda *a, **k: (payload, b"zip", None))
    monkeypatch.setattr(autograde_service.reference_mod, "load_reference",
                        lambda db, sha: b"zip")
    service.execute_run(run.id)
    db.refresh(run)
    db.refresh(submission)
    assert run.status == "done"
    assert run.score == 2.0
    assert submission.auto_score == 2.0
    grade = db.query(SubmissionGrade).filter_by(submission_id=submission.id).one()
    assert grade.source == "auto"
    assert grade.released_at is None
