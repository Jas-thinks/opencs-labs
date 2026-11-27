"""Self-service registration tests."""

from __future__ import annotations

import datetime as dt

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import verify_password
from app.users.models import User
from tests.conftest import login

VALID = {
    "full_name": "New Student",
    "email": "new.student@test.local",
    "password": "opencs-demo1",
    "accept_terms": True,
}


def test_register_creates_student_with_session(client, db: Session):
    response = client.post("/api/v1/auth/register", json=VALID)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["user"]["email"] == "new.student@test.local"
    assert body["user"]["display_name"] == "New Student"
    assert body["user"]["role"] == "student"
    assert body["user"]["hub_username"]
    assert body["expires_in"] > 0
    cookie = response.headers.get("set-cookie", "")
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie or "samesite=lax" in cookie.lower()
    assert "password" not in response.text
    assert "password_hash" not in response.text

    user = db.query(User).filter_by(email="new.student@test.local").one()
    assert user.terms_accepted_at is not None
    assert user.password_hash is not None
    assert user.password_hash != VALID["password"]
    assert verify_password(VALID["password"], user.password_hash)


def test_registered_user_can_use_session_and_log_in(client, db: Session):
    client.post("/api/v1/auth/register", json=VALID)
    me = client.get("/api/v1/me")
    assert me.status_code == 200
    assert me.json()["email"] == "new.student@test.local"

    client.post("/api/v1/auth/logout")
    assert client.get("/api/v1/me").status_code == 401

    again = client.post(
        "/api/v1/auth/login",
        json={"email": VALID["email"], "password": VALID["password"]},
    )
    assert again.status_code == 200
    assert again.json()["user"]["email"] == "new.student@test.local"


def test_duplicate_email_is_rejected(client, users):
    response = client.post("/api/v1/auth/register", json=VALID)
    assert response.status_code == 201

    duplicate = client.post("/api/v1/auth/register", json=VALID)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "EMAIL_TAKEN"


def test_existing_seeded_email_is_rejected(client, users):
    payload = {**VALID, "email": "student1@test.local"}
    response = client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "EMAIL_TAKEN"


def test_invalid_email_is_rejected(client):
    response = client.post("/api/v1/auth/register", json={**VALID, "email": "not-an-email"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_weak_passwords_are_rejected(client):
    for password in ("short1", "allletters", "12345678"):
        response = client.post("/api/v1/auth/register", json={**VALID, "password": password})
        assert response.status_code == 422, password
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_overlong_password_is_rejected(client):
    response = client.post(
        "/api/v1/auth/register", json={**VALID, "password": "a1" + "x" * 80}
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_terms_must_be_accepted(client):
    response = client.post("/api/v1/auth/register", json={**VALID, "accept_terms": False})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_blank_name_is_rejected(client):
    response = client.post("/api/v1/auth/register", json={**VALID, "full_name": "   "})
    assert response.status_code == 422


def test_privilege_fields_are_not_client_settable(client, db: Session):
    payload = {
        **VALID,
        "email": "sneaky@test.local",
        "role": "admin",
        "hub_username": "attacker",
        "is_active": False,
        "password_hash": "plaintext",
    }
    response = client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 201, response.text

    user = db.query(User).filter_by(email="sneaky@test.local").one()
    assert user.role == "student"
    assert user.hub_username != "attacker"
    assert user.is_active is True
    assert verify_password(VALID["password"], user.password_hash)


def test_identical_passwords_get_distinct_hashes(client, db: Session):
    client.post("/api/v1/auth/register", json=VALID)
    client.post("/api/v1/auth/register", json={**VALID, "email": "second@test.local"})
    first = db.query(User).filter_by(email=VALID["email"]).one()
    second = db.query(User).filter_by(email="second@test.local").one()
    assert first.password_hash != second.password_hash


def test_registration_is_rate_limited(client):
    statuses = [
        client.post("/api/v1/auth/register", json={**VALID, "email": f"burst{i}@test.local"}).status_code
        for i in range(settings.rate_limit_register_per_minute + 1)
    ]
    assert statuses[-1] == 429
    body = client.post("/api/v1/auth/register", json={**VALID, "email": "burst-last@test.local"})
    assert body.json()["error"]["code"] == "RATE_LIMITED"
    assert "retry_after_seconds" in body.json()["error"]["details"]


def test_registration_can_be_disabled(client, monkeypatch):
    monkeypatch.setattr(settings, "registration_enabled", False)
    response = client.post("/api/v1/auth/register", json=VALID)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"

    mode = client.get("/api/v1/auth/mode")
    assert mode.status_code == 200
    assert mode.json()["registration"] is False


def test_auth_mode_reports_registration_when_open(client):
    mode = client.get("/api/v1/auth/mode")
    assert mode.json() == {
        "mode": "dev",
        "registration": True,
        "verification_required": False,
    }


def test_registration_refused_for_oidc_mode(client, db: Session, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    response = client.post("/api/v1/auth/register", json=VALID)
    assert response.status_code == 403
    assert db.query(User).filter_by(email=VALID["email"]).count() == 0


def test_registration_refused_in_production(client, monkeypatch):
    monkeypatch.setattr(settings, "env", "production")
    try:
        response = client.post("/api/v1/auth/register", json=VALID)
        assert response.status_code == 403
    finally:
        monkeypatch.undo()


def test_terms_timestamp_is_recent(client, db: Session):
    client.post("/api/v1/auth/register", json=VALID)
    user = db.query(User).filter_by(email=VALID["email"]).one()
    accepted = user.terms_accepted_at
    if accepted.tzinfo is None:
        accepted = accepted.replace(tzinfo=dt.UTC)
    assert dt.datetime.now(dt.UTC) - accepted < dt.timedelta(minutes=5)


def test_seeded_accounts_still_log_in(client, users):
    login(client, "student1@test.local")
    assert client.get("/api/v1/me").status_code == 200


def test_production_opt_in_opens_registration(client, db: Session, monkeypatch):
    monkeypatch.setattr(settings, "env", "production")
    monkeypatch.setattr(settings, "self_registration_in_production", True)
    try:
        response = client.post("/api/v1/auth/register", json=VALID)
        assert response.status_code == 201, response.text
        user = db.query(User).filter_by(email=VALID["email"]).one()
        assert user.role == "student"
    finally:
        monkeypatch.undo()


def test_production_default_still_refuses_registration(client, monkeypatch):
    monkeypatch.setattr(settings, "env", "production")
    try:
        assert client.post("/api/v1/auth/register", json=VALID).status_code == 403
    finally:
        monkeypatch.undo()


def _production_problems(**overrides):
    """validate_runtime() for a deployment whose only variable is registration."""
    base = dict(
        env="production",
        jwt_secret="x" * 48,
        cookie_secure=True,
        notebook_backend="hub",
        jupyterhub_api_token="token",
        grader="kubernetes",
        auth_mode="dev",
        registration_enabled=True,
        self_registration_in_production=False,
        email_verification_required=False,
        smtp_host="",
    )
    base.update(overrides)
    return settings.model_copy(update=base).validate_runtime()


def test_runtime_guard_blocks_dev_auth_in_production_by_default():
    problems = _production_problems()
    assert "dev password authentication cannot be used in production" in problems


def test_runtime_guard_requires_verification_and_smtp_for_opt_in():
    problems = _production_problems(self_registration_in_production=True)
    assert any("OPENCE_EMAIL_VERIFICATION_REQUIRED" in problem for problem in problems)
    assert any("OPENCE_SMTP_HOST" in problem for problem in problems)


def test_runtime_guard_accepts_a_fully_configured_opt_in():
    problems = _production_problems(
        self_registration_in_production=True,
        email_verification_required=True,
        smtp_host="smtp.example.edu",
    )
    assert problems == []


def test_runtime_guard_rejects_opt_in_with_an_oidc_provider():
    problems = _production_problems(
        self_registration_in_production=True,
        email_verification_required=True,
        smtp_host="smtp.example.edu",
        auth_mode="oidc",
    )
    assert any("OPENCE_AUTH_MODE=dev" in problem for problem in problems)


def test_oidc_mode_never_advertises_registration(client, monkeypatch):
    # /auth/mode must not offer a sign-up form that create_account would refuse.
    monkeypatch.setattr(settings, "auth_mode", "oidc")
    monkeypatch.setattr(settings, "env", "production")
    monkeypatch.setattr(settings, "self_registration_in_production", True)
    try:
        assert client.get("/api/v1/auth/mode").json()["registration"] is False
        assert client.post("/api/v1/auth/register", json=VALID).status_code == 403
    finally:
        monkeypatch.undo()
