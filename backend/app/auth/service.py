"""Authentication services and request dependencies."""

from __future__ import annotations

import datetime as dt
import hashlib
import logging
import re
import secrets
import uuid

from fastapi import Depends, Request, Response
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import ApiError, Conflict, Forbidden, Unauthenticated, UpstreamUnavailable
from app.core.security import (
    create_session_token,
    decode_session_token,
    hash_password,
    verify_password,
)
from app.db.session import get_db
from app.integrations.mail import Mailer
from app.users.models import EmailVerification, User

logger = logging.getLogger("opencs.auth")

SESSION_COOKIE = settings.session_cookie

INVALID_VERIFICATION_MESSAGE = "This verification link is invalid or has expired"


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=settings.session_ttl_seconds,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
        domain=settings.cookie_domain,
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE,
        path="/",
        domain=settings.cookie_domain,
    )


def issue_session(user: User) -> str:
    return create_session_token(
        user_id=str(user.id),
        hub_username=user.hub_username,
        role=user.role,
        email=user.email,
        display_name=user.display_name,
    )


def authenticate_dev(db: Session, email: str, password: str) -> User | None:
    if settings.auth_mode != "dev":
        return None
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None:
        # Perform a dummy hash comparison so unknown users take similar time.
        verify_password(password, "$2b$12$" + "x" * 53)
        return None
    if not user.is_active or not verify_password(password, user.password_hash):
        return None
    if settings.email_verification_required and user.email_verified_at is None:
        # Safe to disclose: the caller already proved knowledge of the password.
        raise ApiError(
            "EMAIL_NOT_VERIFIED",
            "Verify your email address before signing in",
            status_code=403,
        )
    user.last_login_at = dt.datetime.now(dt.UTC)
    db.commit()
    return user


def _hash_verification_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def issue_email_verification(db: Session, user: User, mailer: Mailer) -> None:
    """Create a single-use token and email it. Invalidates earlier tokens."""
    now = dt.datetime.now(dt.UTC)
    db.execute(
        update(EmailVerification)
        .where(
            EmailVerification.user_id == user.id,
            EmailVerification.consumed_at.is_(None),
        )
        .values(consumed_at=now)
    )
    raw = secrets.token_urlsafe(32)
    record = EmailVerification(
        user_id=user.id,
        token_hash=_hash_verification_token(raw),
        expires_at=now + dt.timedelta(seconds=settings.email_verification_ttl_seconds),
    )
    db.add(record)
    db.commit()

    link = f"{settings.public_origin.rstrip('/')}{settings.email_verify_path}?token={raw}"
    mailer.send_verification(to=user.email, link=link, display_name=user.display_name)


def consume_email_verification(db: Session, raw_token: str) -> User:
    """Mark the account verified and return it.

    Unknown, expired and already-used tokens all raise the same error so a
    token cannot be probed for validity.
    """
    record = db.scalar(
        select(EmailVerification).where(
            EmailVerification.token_hash == _hash_verification_token(raw_token.strip())
        )
    )
    now = dt.datetime.now(dt.UTC)
    if record is None or record.consumed_at is not None:
        raise ApiError("INVALID_VERIFICATION_TOKEN", INVALID_VERIFICATION_MESSAGE, status_code=400)
    expires_at = record.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=dt.UTC)
    if expires_at < now:
        raise ApiError("INVALID_VERIFICATION_TOKEN", INVALID_VERIFICATION_MESSAGE, status_code=400)

    user = db.get(User, record.user_id)
    if user is None or not user.is_active:
        raise ApiError("INVALID_VERIFICATION_TOKEN", INVALID_VERIFICATION_MESSAGE, status_code=400)

    record.consumed_at = now
    user.email_verified_at = now
    db.commit()
    db.refresh(user)
    return user


def _hub_username_for(db: Session, email: str) -> str:
    """Generate a unique workspace identity.

    ``hub_username`` is the JupyterHub identity and pins the user's hub shard,
    so it is always produced here, never taken from browser input (see
    ``app/users/models.py``).
    """
    local = email.split("@", 1)[0].lower()
    slug = re.sub(r"[^a-z0-9]+", "-", local).strip("-")[:24] or "user"
    for _ in range(10):
        candidate = f"{slug}-{uuid.uuid4().hex[:8]}"
        exists = db.scalar(select(User.id).where(User.hub_username == candidate))
        if exists is None:
            return candidate
    raise Conflict("HUB_USERNAME_TAKEN", "Could not allocate a workspace name; try again")


def create_account(
    db: Session,
    *,
    email: str,
    display_name: str,
    password: str,
    mailer: Mailer | None = None,
) -> User:
    """Create a self-service student account.

    When ``email_verification_required`` is on the account starts unverified and
    the caller must not grant a session. ``mailer`` is then required; if the
    message cannot be sent the account is rolled back so nobody is stranded in
    an unverifiable state.
    """
    if settings.auth_mode != "dev":
        raise Forbidden("Self-service registration is not available for this identity provider")
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise Conflict("EMAIL_TAKEN", "An account with this email already exists")

    now = dt.datetime.now(dt.UTC)
    needs_verification = settings.email_verification_required
    user = User(
        email=email,
        display_name=display_name,
        role="student",
        hub_username=_hub_username_for(db, email),
        password_hash=hash_password(password),
        is_active=True,
        preferences={"theme": "dark"},
        terms_accepted_at=now,
        email_verified_at=None if needs_verification else now,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        # Lost a race against a concurrent signup. Only claim a duplicate email
        # when the email is actually taken; otherwise the workspace identity
        # collided and the client should retry.
        db.rollback()
        if db.scalar(select(User.id).where(User.email == email)) is not None:
            raise Conflict("EMAIL_TAKEN", "An account with this email already exists") from exc
        raise Conflict(
            "HUB_USERNAME_TAKEN", "Could not allocate a workspace name; try again"
        ) from exc
    db.refresh(user)

    if needs_verification:
        if mailer is None:
            raise RuntimeError("email verification is enabled but no mailer was supplied")
        try:
            issue_email_verification(db, user, mailer)
        except Exception as exc:  # noqa: BLE001 - any delivery failure is upstream
            logger.warning("verification email failed for user %s: %s", user.id, type(exc).__name__)
            db.delete(user)
            db.commit()
            raise UpstreamUnavailable(
                "We could not send the verification email. Try again in a moment."
            ) from exc

    return user


def _extract_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header.split(" ", 1)[1].strip()
    return request.cookies.get(SESSION_COOKIE)


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = _extract_token(request)
    if not token:
        raise Unauthenticated()
    try:
        payload = decode_session_token(token)
    except Exception as exc:  # noqa: BLE001 - normalise any JWT failure
        raise Unauthenticated("Session expired or invalid; sign in again") from exc

    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except (ValueError, KeyError) as exc:
        raise Unauthenticated("Session expired or invalid; sign in again") from exc

    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise Unauthenticated("Account is not active")
    if user.hub_username != payload.get("hub"):
        # The identity mapping must stay stable for the life of a session.
        raise Unauthenticated("Session identity mismatch; sign in again")
    request.state.user = user
    return user


def get_optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    token = _extract_token(request)
    if not token:
        return None
    try:
        payload = decode_session_token(token)
    except Exception:  # noqa: BLE001
        return None
    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except (ValueError, KeyError):
        return None
    user = db.get(User, user_id)
    if user and user.is_active and user.hub_username == payload.get("hub"):
        request.state.user = user
        return user
    return None


def require_roles(*roles: str):
    def _dependency(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise Forbidden(f"This action requires one of: {', '.join(roles)}")
        return user

    return _dependency


require_admin = require_roles("admin")
require_staff = require_roles("admin", "instructor")


def assert_owner(resource_user_id, user: User) -> None:
    if str(resource_user_id) != str(user.id):
        raise Forbidden("You do not own this resource")
