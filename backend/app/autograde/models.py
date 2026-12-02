"""Autograder persistence: specs, runs, and reference blobs."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UUIDPrimaryKeyMixin, utcnow

SPEC_STATUSES = ("draft", "verified")
RUN_STATUSES = ("queued", "running", "done", "error", "cancelled")
RUN_TRIGGERS = ("submit", "rerun", "bulk", "manual", "try", "seed")
AUTOGRADE_MODES = ("off", "review", "auto_release")


class AutogradeSpec(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "autograde_specs"
    __table_args__ = (
        UniqueConstraint("assignment_id", "version", name="uq_autograde_spec_version"),
        Index("ix_autograde_specs_assignment_status", "assignment_id", "status"),
    )

    assignment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("assignments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    spec: Mapped[dict] = mapped_column(nullable=False)
    solution_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("notebook_versions.id", ondelete="SET NULL")
    )
    reference_sha256: Mapped[str | None] = mapped_column(String(64))
    verify_report: Mapped[dict | None] = mapped_column()
    rubric_proposal: Mapped[dict | None] = mapped_column()
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    verified_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class AutogradeRun(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "autograde_runs"
    __table_args__ = (
        Index("ix_autograde_runs_submission_created", "submission_id", "created_at"),
        Index("ix_autograde_runs_assignment_status", "assignment_id", "status"),
        Index("ix_autograde_runs_user_trigger", "user_id", "trigger", "created_at"),
        CheckConstraint(
            "(trigger = 'try') = (submission_id IS NULL)",
            name="ck_autograde_try_has_no_submission",
        ),
    )

    assignment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("assignments.id", ondelete="CASCADE"), nullable=False
    )
    submission_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("submissions.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    notebook_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("notebook_versions.id"), nullable=False
    )
    spec_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("autograde_specs.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)
    cancel_reason: Mapped[str | None] = mapped_column(String(40))
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id")
    )
    queued_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    duration_s: Mapped[float | None] = mapped_column(Float)
    runner_version: Mapped[str | None] = mapped_column(String(20))
    sandbox: Mapped[str | None] = mapped_column(String(16))
    notebook_status: Mapped[str | None] = mapped_column(String(24))
    score: Mapped[float | None] = mapped_column(Float)
    max_score: Mapped[float | None] = mapped_column(Float)
    criteria: Mapped[dict | None] = mapped_column()
    results: Mapped[dict | None] = mapped_column()
    cells: Mapped[dict | None] = mapped_column()
    notes: Mapped[dict | None] = mapped_column()
    error: Mapped[str | None] = mapped_column(Text)
    grade_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("submission_grades.id", ondelete="SET NULL")
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class AutogradeBlob(Base):
    __tablename__ = "autograde_blobs"

    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
