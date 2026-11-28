"""interactive learning: learning_events, sandbox practice submissions

Revision ID: b9c0d1e2f3a4
Revises: a7b8c9d0e1f2
Create Date: 2026-11-28 12:00:00.000000

Additive only (one new table, two columns with defaults), so the rolling-deploy
contract holds: migrate first, then restart API nodes one at a time.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "b9c0d1e2f3a4"
down_revision = "a7b8c9d0e1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "learning_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("lesson_id", sa.Uuid(), nullable=False),
        sa.Column("stage", sa.String(length=40), nullable=False, server_default=""),
        sa.Column("block_id", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["lesson_id"], ["lessons.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_learning_events_user_created", "learning_events", ["user_id", "created_at"])
    op.create_index("ix_learning_events_lesson", "learning_events", ["lesson_id"])
    with op.batch_alter_table("practice_attempts") as batch:
        batch.add_column(
            sa.Column("mode", sa.String(length=16), nullable=False, server_default="notebook")
        )
        batch.add_column(sa.Column("source", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("practice_attempts") as batch:
        batch.drop_column("source")
        batch.drop_column("mode")
    op.drop_index("ix_learning_events_lesson", table_name="learning_events")
    op.drop_index("ix_learning_events_user_created", table_name="learning_events")
    op.drop_table("learning_events")
