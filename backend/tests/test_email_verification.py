"""Email verification for self-service registration."""

from __future__ import annotations

import datetime as dt
import hashlib

import pytest
from sqlalchemy.orm import Session

from app.core.config import settings
from app.users.models import EmailVerification, User
from tests.conftest import login
from tests.fakes import FakeMailer

PARTIAL = {
    "full_name": "Verified Student",
    "email": "verified.student@test.local",
    "password": "opencs-demo1",
    "accept_terms": True,
}


@pytest.fixture()
def verification_on(monkeypatch):
    monkeypatch.setattr(settings, "email_verification_required", True)
    yield
    monkeypatch.undo()


def test_register_unverified_sets_no_session(client, db: Session, mailer: FakeMailer, verification_on):
    response = client.post("/api/v1/auth/register", json=PARTIAL)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["verification_required"] is True
    assert "set-cookie" not in {key.lower() for key in response.headers}

    user = db.query(User).filter_by(email=PARTIAL["email"]).one()
    assert user.email_verified_at is None

    assert len(mailer.sent) == 1
    assert mailer.sent[0]["to"] == PARTIAL["email"]
    raw = mailer.last_token()

    record = db.query(EmailVerification).filter_by(user_id=user.id).one()
    # Only the digest is stored, so a database read cannot be replayed.
    assert record.token_hash == hashlib.sha256(raw.encode()).hexdigest()
    assert record.token_hash != raw
    assert record.consumed_at is None


def test_unverified_account_cannot_sign_in(client, db: Session, mailer: FakeMailer, verification_on):
    client.post("/api/v1/auth/register", json=PARTIAL)
    response = client.post(
        "/api/v1/auth/login",
        json={"email": PARTIAL["email"], "password": PARTIAL["password"]},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"


def test_verify_email_signs_the_user_in(client, db: Session, mailer: FakeMailer, verification_on):
    client.post("/api/v1/auth/register", json=PARTIAL)
    token = mailer.last_token()

    response = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert response.status_code == 200, response.text
    assert response.json()["user"]["email"] == PARTIAL["email"]
    assert "set-cookie" in {key.lower() for key in response.headers}
    assert client.get("/api/v1/me").status_code == 200

    user = db.query(User).filter_by(email=PARTIAL["email"]).one()
    assert user.email_verified_at is not None

    # The same link cannot be used twice.
    again = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "INVALID_VERIFICATION_TOKEN"


def test_expired_token_is_rejected(client, db: Session, mailer: FakeMailer, verification_on):
    client.post("/api/v1/auth/register", json=PARTIAL)
    token = mailer.last_token()

    user = db.query(User).filter_by(email=PARTIAL["email"]).one()
    record = db.query(EmailVerification).filter_by(user_id=user.id).one()
    record.expires_at = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=1)
    db.commit()

    response = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert response.status_code == 400


def test_unknown_and_used_tokens_share_one_message(client, db: Session, mailer: FakeMailer, verification_on):
    unknown = client.post("/api/v1/auth/verify-email", json={"token": "not-a-real-token"})
    assert unknown.status_code == 400

    client.post("/api/v1/auth/register", json=PARTIAL)
    token = mailer.last_token()
    first = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert first.status_code == 200
    used = client.post("/api/v1/auth/verify-email", json={"token": token})

    assert unknown.json()["error"]["message"] == used.json()["error"]["message"]


def test_resend_rotates_the_token_and_invalidates_the_old_one(
    client, db: Session, mailer: FakeMailer, verification_on
):
    client.post("/api/v1/auth/register", json=PARTIAL)
    old_token = mailer.last_token()

    resend = client.post(
        "/api/v1/auth/resend-verification", json={"email": PARTIAL["email"]}
    )
    assert resend.status_code == 200
    assert resend.json() == {"ok": True}
    assert len(mailer.sent) == 2
    new_token = mailer.last_token()
    assert new_token != old_token

    stale = client.post("/api/v1/auth/verify-email", json={"token": old_token})
    assert stale.status_code == 400
    fresh = client.post("/api/v1/auth/verify-email", json={"token": new_token})
    assert fresh.status_code == 200


def test_resend_does_not_reveal_whether_an_account_exists(client, mailer: FakeMailer, verification_on):
    response = client.post(
        "/api/v1/auth/resend-verification", json={"email": "nobody@test.local"}
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert mailer.sent == []


def test_resend_is_rate_limited(client, mailer: FakeMailer, verification_on):
    client.post("/api/v1/auth/register", json=PARTIAL)
    limit = settings.rate_limit_resend_verification_per_minute
    for _ in range(limit):
        assert (
            client.post(
                "/api/v1/auth/resend-verification", json={"email": PARTIAL["email"]}
            ).status_code
            == 200
        )
    blocked = client.post("/api/v1/auth/resend-verification", json={"email": PARTIAL["email"]})
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "RATE_LIMITED"


def test_mail_failure_rolls_the_account_back(client, db: Session, mailer: FakeMailer, verification_on):
    mailer.failure = RuntimeError("relay down")
    response = client.post("/api/v1/auth/register", json=PARTIAL)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"
    assert db.query(User).filter_by(email=PARTIAL["email"]).count() == 0


def test_verification_off_still_grants_a_session(client):
    response = client.post("/api/v1/auth/register", json=PARTIAL)
    assert response.status_code == 201
    assert response.json()["verification_required"] is False
    assert client.get("/api/v1/me").status_code == 200


def test_existing_verified_accounts_are_not_locked_out(client, users, db: Session, monkeypatch):
    # The migration backfills email_verified_at for accounts that existed before
    # verification shipped; this models the resulting row.
    for user in users.values():
        user.email_verified_at = dt.datetime.now(dt.UTC)
    db.commit()

    monkeypatch.setattr(settings, "email_verification_required", True)
    try:
        login(client, "student1@test.local")
        assert client.get("/api/v1/me").status_code == 200
    finally:
        monkeypatch.undo()
