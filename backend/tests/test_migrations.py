"""Migration checks.

The development database is SQLite and production is PostgreSQL. A migration
that only works on one of them is a deployment failure waiting to happen, so
the schema is applied through Alembic (not just ``create_all``) on SQLite.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy import create_engine, inspect

BACKEND = Path(__file__).resolve().parents[1]


def _alembic(database_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "OPENCE_DATABASE_URL": database_url,
            "PYTHONPATH": str(BACKEND),
        },
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize("filename", ["migrate-up.db"])
def test_migration_applies_on_sqlite(tmp_path, filename):
    db_path = tmp_path / filename
    url = f"sqlite:///{db_path}"
    result = _alembic(url, "upgrade", "head")
    assert result.returncode == 0, result.stderr

    engine = create_engine(url)
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    views = set(inspector.get_view_names())
    engine.dispose()

    for expected in {
        "users",
        "courses",
        "enrollments",
        "datasets",
        "dataset_versions",
        "learning_paths",
        "modules",
        "lessons",
        "lesson_progress",
        "exercises",
        "practice_attempts",
        "notebooks",
        "notebook_blobs",
        "notebook_versions",
        "notebook_sessions",
        "assignments",
        "rubrics",
        "rubric_criteria",
        "submissions",
        "submission_grades",
        "grade_criterion_scores",
        "jobs",
        "autograde_specs",
        "autograde_runs",
        "autograde_blobs",
    }:
        assert expected in tables, f"missing table {expected}"

    for expected in {
        "v_latest_submission",
        "v_latest_grade",
        "v_student_assignment",
        "v_criterion_mastery",
    }:
        assert expected in views, f"missing view {expected}"


def test_migration_adds_email_verification(tmp_path):
    db_path = tmp_path / "migrate-verify.db"
    url = f"sqlite:///{db_path}"
    result = _alembic(url, "upgrade", "head")
    assert result.returncode == 0, result.stderr

    engine = create_engine(url)
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    user_columns = {column["name"] for column in inspector.get_columns("users")}
    verification_columns = {
        column["name"] for column in inspector.get_columns("email_verifications")
    }
    engine.dispose()

    assert "email_verifications" in tables
    assert "email_verified_at" in user_columns
    assert "terms_accepted_at" in user_columns
    assert {
        "id",
        "user_id",
        "token_hash",
        "expires_at",
        "consumed_at",
    } <= verification_columns


def test_migration_backfills_existing_accounts_as_verified(tmp_path):
    """Accounts created before verification existed must not be locked out."""
    db_path = tmp_path / "migrate-backfill.db"
    url = f"sqlite:///{db_path}"
    # Stop one revision short, insert a password account, then finish the chain.
    assert _alembic(url, "upgrade", "e5f6a7b8c9d0").returncode == 0

    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, email, display_name, role, hub_username, "
                "password_hash, is_active, preferences, created_at, updated_at) "
                "VALUES (:id, :email, :name, 'student', :hub, :password_hash, 1, '{}', "
                "'2026-01-01 00:00:00', '2026-01-01 00:00:00')"
            ),
            {
                "id": "00000000-0000-0000-0000-000000000001",
                "email": "legacy@test.local",
                "name": "Legacy User",
                "hub": "legacyuser",
                "password_hash": "$2b$12$" + "x" * 53,
            },
        )
    engine.dispose()

    assert _alembic(url, "upgrade", "head").returncode == 0

    engine = create_engine(url)
    with engine.connect() as connection:
        verified = connection.execute(
            sa.text("SELECT email_verified_at FROM users WHERE email = 'legacy@test.local'")
        ).scalar_one()
    engine.dispose()
    assert verified is not None


def test_migration_downgrades_cleanly(tmp_path):
    db_path = tmp_path / "migrate-down.db"
    url = f"sqlite:///{db_path}"
    assert _alembic(url, "upgrade", "head").returncode == 0
    result = _alembic(url, "downgrade", "base")
    assert result.returncode == 0, result.stderr

    engine = create_engine(url)
    tables = set(inspect(engine).get_table_names())
    engine.dispose()
    assert "users" not in tables
