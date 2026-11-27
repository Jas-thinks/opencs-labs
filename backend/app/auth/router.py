"""Authentication endpoints.

The browser uses the HttpOnly session cookie. Programmatic clients (CLI,
load tests) may exchange credentials for a bearer token at ``/auth/token``.

Self-service registration is development-first: enabled when
``OPENCE_REGISTRATION_ENABLED`` is true and ``OPENCE_AUTH_MODE=dev``. A
production deployment must opt in explicitly with
``OPENCE_SELF_REGISTRATION_IN_PRODUCTION``, which also requires email
verification and a working SMTP relay (enforced by ``Settings.validate_runtime``).
Otherwise production authenticates through the institution's identity provider
(see docs/deployment/NETWORK_AND_SECURITY.md).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.schemas import (
    LoginRequest,
    LoginResponse,
    RegisterRequest,
    ResendVerificationRequest,
    TeachingSummary,
    TokenResponse,
    UserOut,
    VerifyEmailRequest,
)
from app.auth.service import (
    authenticate_dev,
    clear_session_cookie,
    consume_email_verification,
    create_account,
    issue_email_verification,
    issue_session,
    set_session_cookie,
)
from app.core.config import settings
from app.core.errors import Forbidden, Unauthenticated
from app.core.rate_limit import enforce_rate_limit
from app.courses.permissions import teaching_summary
from app.db.session import get_db
from app.integrations.mail import get_mailer
from app.users.models import User

router = APIRouter(prefix="/auth", tags=["auth"])


def registration_open() -> bool:
    """Whether self-service sign-up may create accounts in this deployment.

    Self-service registration mints a *password* account, which only works in
    ``auth_mode == "dev"`` (``create_account`` refuses anything else). Keeping
    that condition here too means ``/auth/mode`` never advertises a sign-up form
    that would then refuse the request.
    """
    if not settings.registration_enabled or settings.auth_mode != "dev":
        return False
    return settings.self_registration_in_production or not settings.is_production


def _login_response(db: Session, user: User, *, verification_required: bool = False) -> LoginResponse:
    out = UserOut.model_validate(user)
    out.teaching = TeachingSummary(**teaching_summary(db, user))
    return LoginResponse(
        user=out,
        expires_in=settings.session_ttl_seconds,
        verification_required=verification_required,
    )


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)):
    user = authenticate_dev(db, payload.email, payload.password)
    if user is None:
        raise Unauthenticated("Incorrect email or password")
    token = issue_session(user)
    set_session_cookie(response, token)
    return _login_response(db, user)


@router.post("/register", response_model=LoginResponse, status_code=201)
def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    mailer=Depends(get_mailer),
):
    if not registration_open():
        raise Forbidden("Self-service registration is disabled for this deployment")
    enforce_rate_limit(request, "register", settings.rate_limit_register_per_minute)
    user = create_account(
        db,
        email=payload.email,
        display_name=payload.full_name,
        password=payload.password,
        mailer=mailer,
    )
    if settings.email_verification_required:
        # No session until the emailed link is used.
        return _login_response(db, user, verification_required=True)
    token = issue_session(user)
    set_session_cookie(response, token)
    return _login_response(db, user)


@router.post("/verify-email", response_model=LoginResponse)
def verify_email(
    payload: VerifyEmailRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    user = consume_email_verification(db, payload.token)
    token = issue_session(user)
    set_session_cookie(response, token)
    return _login_response(db, user)


@router.post("/resend-verification")
def resend_verification(
    payload: ResendVerificationRequest,
    request: Request,
    db: Session = Depends(get_db),
    mailer=Depends(get_mailer),
):
    # The response never reveals whether the address exists, so this cannot be
    # used to enumerate accounts.
    if not registration_open():
        raise Forbidden("Self-service registration is disabled for this deployment")
    enforce_rate_limit(
        request, "resend-verification", settings.rate_limit_resend_verification_per_minute
    )
    user = db.scalar(select(User).where(User.email == payload.email))
    if user is not None and user.is_active and user.email_verified_at is None:
        issue_email_verification(db, user, mailer)
    return {"ok": True}


@router.post("/token", response_model=TokenResponse)
def token(payload: LoginRequest, db: Session = Depends(get_db)):
    user = authenticate_dev(db, payload.email, payload.password)
    if user is None:
        raise Unauthenticated("Incorrect email or password")
    return TokenResponse(access_token=issue_session(user), expires_in=settings.session_ttl_seconds)


@router.post("/logout")
def logout(response: Response):
    clear_session_cookie(response)
    return {"ok": True}


@router.get("/mode")
def auth_mode():
    # Safe to expose: only the mode name and whether self-service sign-up is
    # possible, never provider configuration.
    return {
        "mode": settings.auth_mode,
        "registration": registration_open(),
        "verification_required": settings.email_verification_required,
    }
