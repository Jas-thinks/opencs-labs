from __future__ import annotations

import datetime as dt
import uuid
from typing import Literal

from pydantic import BaseModel, Field

AssignmentKind = Literal["practice", "project", "exam"]
SubmissionStatus = Literal["submitted", "graded", "returned"]
INSTRUCTIONS_MAX = 20000


class AssignmentCreate(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    slug: str | None = Field(default=None, max_length=120)
    exercise_slug: str | None = Field(default=None, max_length=120)
    kind: AssignmentKind = "practice"
    description: str = Field(default="", max_length=INSTRUCTIONS_MAX)
    topic: str | None = Field(default=None, max_length=120)
    due_at: dt.datetime | None = None
    publish_at: dt.datetime | None = None
    max_points: float = Field(default=100, gt=0)
    weight: float = Field(default=1, ge=0)
    allow_late: bool = True
    late_penalty_pct: int = Field(default=0, ge=0, le=100)
    is_published: bool = False
    # One of the instructor's own notebooks; snapshotted immutably as the
    # starter every student copies.
    starter_notebook_id: uuid.UUID | None = None
    # Optional custom rubric created in the same transaction. Total marks
    # (max_points) is derived from its criteria; an explicit max_points must
    # match the sum. Omitted: a single "Overall" criterion worth max_points.
    rubric: "RubricUpsert | None" = None


class AssignmentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    slug: str | None = Field(default=None, max_length=120)
    exercise_slug: str | None = Field(default=None, max_length=120)
    kind: AssignmentKind | None = None
    description: str | None = Field(default=None, max_length=INSTRUCTIONS_MAX)
    topic: str | None = Field(default=None, max_length=120)
    due_at: dt.datetime | None = None
    publish_at: dt.datetime | None = None
    starter_notebook_id: uuid.UUID | None = None
    clear_starter: bool = False
    max_points: float | None = Field(default=None, gt=0)
    weight: float | None = Field(default=None, ge=0)
    allow_late: bool | None = None
    late_penalty_pct: int | None = Field(default=None, ge=0, le=100)
    is_published: bool | None = None
    autograde_mode: Literal["off", "review", "auto_release"] | None = None


class AssignmentOut(BaseModel):
    id: uuid.UUID
    course_id: uuid.UUID
    exercise_id: uuid.UUID | None = None
    exercise_slug: str | None = None
    slug: str
    kind: str
    title: str
    description: str
    topic: str | None = None
    due_at: dt.datetime | None = None
    publish_at: dt.datetime | None = None
    archived_at: dt.datetime | None = None
    max_points: float
    weight: float
    allow_late: bool
    late_penalty_pct: int
    is_published: bool
    # Autograding mode and whether a verified spec is active (staff view).
    autograde_mode: str = "off"
    autograde_ready: bool = False
    # published, not archived and past publish_at: what students actually see
    is_visible: bool = False
    has_starter: bool = False
    created_by: uuid.UUID
    created_at: dt.datetime
    updated_at: dt.datetime
    # Staff-only counters (None for students).
    submission_count: int | None = None
    # Student-only: my latest submission for this assignment.
    my_submission: "MySubmissionRef | None" = None


class MySubmissionRef(BaseModel):
    id: uuid.UUID
    attempt_number: int
    status: str
    is_late: bool
    final_score: float | None = None
    submitted_at: dt.datetime


class OpenCopyOut(BaseModel):
    notebook_id: uuid.UUID
    title: str
    url: str
    created: bool


class AssignmentListResponse(BaseModel):
    assignments: list[AssignmentOut]


class RubricCriterionIn(BaseModel):
    id: uuid.UUID | None = None
    key: str = Field(min_length=1, max_length=60)
    label: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=1000)
    max_points: float = Field(ge=0)
    position: int = 0


class RubricUpsert(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    criteria: list[RubricCriterionIn] = Field(min_length=1, max_length=50)


class RubricCriterionOut(BaseModel):
    id: uuid.UUID
    key: str
    label: str
    description: str = ""
    max_points: float
    position: int


class RubricOut(BaseModel):
    id: uuid.UUID
    assignment_id: uuid.UUID
    title: str
    total_points: float
    criteria: list[RubricCriterionOut]


class SubmissionCreate(BaseModel):
    notebook_id: uuid.UUID


class NotebookVersionRef(BaseModel):
    version_number: int
    sha256: str


class StudentRef(BaseModel):
    id: uuid.UUID
    display_name: str


class StartAssignmentOut(BaseModel):
    notebook_id: uuid.UUID
    title: str
    url: str
    created: bool


class SubmissionOut(BaseModel):
    id: uuid.UUID
    assignment_id: uuid.UUID
    user_id: uuid.UUID
    student: StudentRef | None = None
    notebook_id: uuid.UUID
    attempt_number: int
    status: str
    is_late: bool
    auto_score: float | None = None
    auto_max_score: float | None = None
    final_score: float | None = None
    score_source: str = "none"
    autograde: dict | None = None
    submitted_at: dt.datetime
    graded_at: dt.datetime | None = None
    notebook_version: NotebookVersionRef | None = None
    # Staff-only: a newer grade revision is saved but not yet returned.
    has_draft: bool = False


class SubmissionListResponse(BaseModel):
    submissions: list[SubmissionOut]
    next_cursor: str | None = None


class GradeCriterionIn(BaseModel):
    criterion_id: uuid.UUID
    points: float = Field(ge=0)
    comment: str = Field(default="", max_length=4000)


class GradeRequest(BaseModel):
    criteria: list[GradeCriterionIn] = Field(min_length=1, max_length=50)
    feedback: str = Field(default="", max_length=20000)
    final_score: float | None = Field(default=None, ge=0)
    override_reason: str | None = Field(default=None, max_length=2000)
    # False = save as a draft visible only to course staff. Defaults to True so
    # existing API clients keep the original publish-on-save behaviour.
    release: bool = True
    # Optional evidence link when a teacher accepts an autograder result.
    from_autograde_run_id: uuid.UUID | None = None


class CriterionScoreOut(BaseModel):
    criterion_id: uuid.UUID
    key: str
    label: str
    max_points: float
    points: float
    comment: str = ""


class GradeOut(BaseModel):
    id: uuid.UUID
    submission_id: uuid.UUID
    revision: int
    rubric_id: uuid.UUID
    total_points: float
    final_score: float | None = None
    override_reason: str | None = None
    feedback: str
    graded_by: uuid.UUID
    published_at: dt.datetime
    released_at: dt.datetime | None = None
    state: Literal["draft", "released"] = "released"
    criteria: list[CriterionScoreOut] = Field(default_factory=list)


class GradeListResponse(BaseModel):
    grades: list[GradeOut]


class SubmissionDetailOut(SubmissionOut):
    latest_grade: GradeOut | None = None
    rubric: RubricOut | None = None
    assignment_title: str | None = None
    max_points: float | None = None
    attempts: list["AttemptRef"] = Field(default_factory=list)


class AttemptRef(BaseModel):
    id: uuid.UUID
    attempt_number: int
    submitted_at: dt.datetime
    is_late: bool


class ReturnResult(BaseModel):
    returned: int


class MyGradeOut(BaseModel):
    submission_id: uuid.UUID
    assignment_id: uuid.UUID
    assignment_title: str
    course_id: uuid.UUID
    attempt_number: int
    is_late: bool
    final_score: float | None = None
    max_points: float
    published_at: dt.datetime | None = None
    revision: int | None = None
    feedback: str = ""


class MyGradesResponse(BaseModel):
    grades: list[MyGradeOut]


AssignmentOut.model_rebuild()
SubmissionDetailOut.model_rebuild()


AssignmentCreate.model_rebuild()
