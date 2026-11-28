"""Stage 6: rubric and total marks on create; open a submission copy to run it."""

from __future__ import annotations

RUBRIC = {
    "title": "Analysis rubric",
    "criteria": [
        {"key": "analysis", "label": "Analysis", "max_points": 20},
        {"key": "code", "label": "Code quality", "max_points": 15, "description": "Readable"},
        {"key": "explain", "label": "Explanation", "max_points": 5},
    ],
}


def _post(client, course, **payload):
    return client.post(
        f"/api/v1/courses/{course.id}/assignments",
        json={"title": "Wrangle tips", "is_published": True, **payload},
    )


def test_create_with_rubric_derives_total(instructor_client, course):
    response = _post(instructor_client, course, rubric=RUBRIC)
    assert response.status_code == 201, response.text
    assignment = response.json()
    assert assignment["max_points"] == 40
    rubric = instructor_client.get(f"/api/v1/assignments/{assignment['id']}/rubric").json()
    assert rubric["title"] == "Analysis rubric"
    assert rubric["total_points"] == 40
    assert [(c["key"], c["max_points"], c["position"]) for c in rubric["criteria"]] == [
        ("analysis", 20, 0),
        ("code", 15, 1),
        ("explain", 5, 2),
    ]


def test_create_with_matching_explicit_total(instructor_client, course):
    response = _post(instructor_client, course, rubric=RUBRIC, max_points=40)
    assert response.status_code == 201, response.text


def test_create_rejects_mismatched_total_and_duplicate_keys(instructor_client, course):
    mismatch = _post(instructor_client, course, rubric=RUBRIC, max_points=50)
    assert mismatch.status_code == 409
    assert mismatch.json()["error"]["code"] == "RUBRIC_TOTAL_MISMATCH"
    dupe = {"title": "x", "criteria": [{"key": "a", "label": "A", "max_points": 1}] * 2}
    duplicate = _post(instructor_client, course, rubric=dupe)
    assert duplicate.status_code == 409
    zero = _post(instructor_client, course, rubric={"title": "x", "criteria": [{"key": "a", "label": "A", "max_points": 0}]})
    assert zero.status_code == 409
    # Nothing half-created.
    listed = instructor_client.get(f"/api/v1/courses/{course.id}/assignments").json()["assignments"]
    assert listed == []


def test_rubric_edit_updates_total_until_graded(instructor_client, course):
    assignment = _post(instructor_client, course, rubric=RUBRIC).json()
    put = instructor_client.put(
        f"/api/v1/assignments/{assignment['id']}/rubric",
        json={"title": "Two parts", "criteria": [
            {"key": "a", "label": "A", "max_points": 30},
            {"key": "b", "label": "B", "max_points": 20},
        ]},
    )
    assert put.status_code == 200, put.text
    assert instructor_client.get(f"/api/v1/assignments/{assignment['id']}").json()["max_points"] == 50


def test_default_rubric_unchanged_without_rubric(instructor_client, course):
    assignment = _post(instructor_client, course, max_points=12).json()
    rubric = instructor_client.get(f"/api/v1/assignments/{assignment['id']}/rubric").json()
    assert assignment["max_points"] == 12
    assert [c["key"] for c in rubric["criteria"]] == ["overall"]


def _submit(student_client, assignment_id):
    notebook = student_client.post("/api/v1/notebooks", json={"title": "Work"}).json()
    response = student_client.post(
        f"/api/v1/assignments/{assignment_id}/submissions", json={"notebook_id": notebook["id"]}
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_open_copy_is_staff_only_and_idempotent(instructor_client, ta_client, student_client, course):
    assignment = _post(instructor_client, course, max_points=10).json()
    submission = _submit(student_client, assignment["id"])

    first = instructor_client.post(f"/api/v1/submissions/{submission['id']}/open-copy")
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["created"] is True and body["url"]
    assert "attempt1" in body["title"]
    again = instructor_client.post(f"/api/v1/submissions/{submission['id']}/open-copy").json()
    assert again["created"] is False and again["notebook_id"] == body["notebook_id"]

    # TAs are staff too; the student (owner) gets 403, not a copy.
    assert ta_client.post(f"/api/v1/submissions/{submission['id']}/open-copy").status_code == 200
    assert student_client.post(f"/api/v1/submissions/{submission['id']}/open-copy").status_code == 403

    # The copy lives in the teacher's workspace, not the student's.
    mine = [n["id"] for n in instructor_client.get("/api/v1/notebooks").json()["notebooks"]]
    assert body["notebook_id"] in mine
    theirs = [n["id"] for n in student_client.get("/api/v1/notebooks").json()["notebooks"]]
    assert body["notebook_id"] not in theirs
