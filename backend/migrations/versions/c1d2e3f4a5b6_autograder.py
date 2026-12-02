"""autograder: specs, runs, reference blobs, and the system user

Revision ID: c1d2e3f4a5b6
Revises: b9c0d1e2f3a4
Create Date: 2026-12-02 12:00:00.000000

Additive only: new tables and nullable/defaulted columns. The autograder job
columns (priority, heartbeat_at) keep the existing outbox worker compatible.
"""

from __future__ import annotations

import uuid

from alembic import op
import sqlalchemy as sa

revision = "c1d2e3f4a5b6"
down_revision = "b9c0d1e2f3a4"
branch_labels = None
depends_on = None

SYSTEM_EMAIL = "autograder@opencs.local"


def upgrade() -> None:
    op.create_table(
        "autograde_specs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("assignment_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
        sa.Column("spec", sa.JSON(), nullable=False),
        sa.Column("solution_version_id", sa.Uuid(), nullable=True),
        sa.Column("reference_sha256", sa.String(length=64), nullable=True),
        sa.Column("verify_report", sa.JSON(), nullable=True),
        sa.Column("rubric_proposal", sa.JSON(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["assignment_id"], ["assignments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["solution_version_id"], ["notebook_versions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("assignment_id", "version", name="uq_autograde_spec_version"),
    )
    op.create_index("ix_autograde_specs_assignment_id", "autograde_specs", ["assignment_id"])
    op.create_index("ix_autograde_specs_assignment_status", "autograde_specs",
                    ["assignment_id", "status"])

    op.create_table(
        "autograde_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("assignment_id", sa.Uuid(), nullable=False),
        sa.Column("submission_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("notebook_version_id", sa.Uuid(), nullable=False),
        sa.Column("spec_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="queued"),
        sa.Column("trigger", sa.String(length=16), nullable=False),
        sa.Column("cancel_reason", sa.String(length=40), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_s", sa.Float(), nullable=True),
        sa.Column("runner_version", sa.String(length=20), nullable=True),
        sa.Column("sandbox", sa.String(length=16), nullable=True),
        sa.Column("notebook_status", sa.String(length=24), nullable=True),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("max_score", sa.Float(), nullable=True),
        sa.Column("criteria", sa.JSON(), nullable=True),
        sa.Column("results", sa.JSON(), nullable=True),
        sa.Column("cells", sa.JSON(), nullable=True),
        sa.Column("notes", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("grade_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["assignment_id"], ["assignments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["submission_id"], ["submissions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["notebook_version_id"], ["notebook_versions.id"]),
        sa.ForeignKeyConstraint(["spec_id"], ["autograde_specs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["grade_id"], ["submission_grades.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("(trigger = 'try') = (submission_id IS NULL)",
                           name="ck_autograde_try_has_no_submission"),
    )
    op.create_index("ix_autograde_runs_submission_created", "autograde_runs",
                    ["submission_id", "created_at"])
    op.create_index("ix_autograde_runs_assignment_status", "autograde_runs",
                    ["assignment_id", "status"])
    op.create_index("ix_autograde_runs_user_trigger", "autograde_runs",
                    ["user_id", "trigger", "created_at"])

    op.create_table(
        "autograde_blobs",
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("sha256"),
    )

    with op.batch_alter_table("assignments") as batch:
        batch.add_column(sa.Column("autograde_mode", sa.String(length=16),
                                   nullable=False, server_default="off"))
        batch.add_column(sa.Column("autograde_spec_id", sa.Uuid(), nullable=True))

    with op.batch_alter_table("submissions") as batch:
        batch.add_column(sa.Column("auto_max_score", sa.Float(), nullable=True))
        batch.add_column(sa.Column("autograde_status", sa.String(length=16), nullable=True))

    with op.batch_alter_table("submission_grades") as batch:
        batch.add_column(sa.Column("source", sa.String(length=16),
                                   nullable=False, server_default="manual"))
        batch.add_column(sa.Column("autograde_run_id", sa.Uuid(), nullable=True))

    with op.batch_alter_table("jobs") as batch:
        batch.add_column(sa.Column("priority", sa.Integer(), nullable=False, server_default="100"))
        batch.add_column(sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_jobs_claim", "jobs", ["status", "priority", "run_at"])

    bind = op.get_bind()
    exists = bind.execute(
        sa.text("SELECT 1 FROM users WHERE email = :email"), {"email": SYSTEM_EMAIL}
    ).first()
    if not exists:
        users = sa.table(
            "users",
            sa.column("id", sa.Uuid()),
            sa.column("email", sa.String()),
            sa.column("display_name", sa.String()),
            sa.column("role", sa.String()),
            sa.column("hub_username", sa.String()),
            sa.column("password_hash", sa.String()),
            sa.column("is_active", sa.Boolean()),
            sa.column("preferences", sa.JSON()),
            sa.column("created_at", sa.DateTime(timezone=True)),
            sa.column("updated_at", sa.DateTime(timezone=True)),
        )
        now = sa.func.now()
        bind.execute(
            users.insert().values(
                id=uuid.uuid4(), email=SYSTEM_EMAIL, display_name="Autograder",
                role="system", hub_username="autograder-system", password_hash=None,
                is_active=False, preferences={}, created_at=now, updated_at=now,
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    # SQLite cannot recreate a table while a view selects from it, so drop the
    # reporting views first and recreate them at the end.
    view_sql: list[str] = []
    recreate: list[str] = []
    if bind.dialect.name == "sqlite":
        rows = bind.execute(
            sa.text("SELECT name, sql FROM sqlite_master WHERE type='view'")
        ).all()
        for name, sql in rows:
            bind.execute(sa.text(f'DROP VIEW IF EXISTS "{name}"'))
            if sql:
                recreate.append(sql)
    elif bind.dialect.name == "postgresql":
        rows = bind.execute(
            sa.text("SELECT viewname, definition FROM pg_views WHERE schemaname='public'")
        ).all()
        for name, definition in rows:
            bind.execute(sa.text(f'DROP VIEW IF EXISTS "{name}" CASCADE'))
            recreate.append(f'CREATE VIEW "{name}" AS {definition}')
    bind.execute(
        sa.text(
            "DELETE FROM users WHERE email = :email AND id NOT IN "
            "(SELECT graded_by FROM submission_grades)"
        ),
        {"email": SYSTEM_EMAIL},
    )
    op.drop_index("ix_jobs_claim", table_name="jobs")
    with op.batch_alter_table("jobs") as batch:
        batch.drop_column("heartbeat_at")
        batch.drop_column("priority")
    with op.batch_alter_table("submission_grades") as batch:
        batch.drop_column("autograde_run_id")
        batch.drop_column("source")
    with op.batch_alter_table("submissions") as batch:
        batch.drop_column("autograde_status")
        batch.drop_column("auto_max_score")
    with op.batch_alter_table("assignments") as batch:
        batch.drop_column("autograde_spec_id")
        batch.drop_column("autograde_mode")
    op.drop_table("autograde_blobs")
    op.drop_index("ix_autograde_runs_user_trigger", table_name="autograde_runs")
    op.drop_index("ix_autograde_runs_assignment_status", table_name="autograde_runs")
    op.drop_index("ix_autograde_runs_submission_created", table_name="autograde_runs")
    op.drop_table("autograde_runs")
    op.drop_index("ix_autograde_specs_assignment_status", table_name="autograde_specs")
    op.drop_index("ix_autograde_specs_assignment_id", table_name="autograde_specs")
    op.drop_table("autograde_specs")
    for statement in recreate:
        bind.execute(sa.text(statement))
