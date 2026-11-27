from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.core.validation import EmailAddress, StrongPassword


class TeachingSummary(BaseModel):
    """Drives the teacher vs student experience in the UI. Computed server-side;
    every endpoint still enforces course-scoped permissions on its own."""

    is_teacher: bool = False
    staff_course_count: int = 0
    student_course_count: int = 0
    can_create_courses: bool = False


class UserOut(BaseModel):
    id: uuid.UUID
    email: EmailAddress
    display_name: str
    role: str
    hub_username: str
    preferences: dict = Field(default_factory=dict)
    teaching: TeachingSummary = Field(default_factory=TeachingSummary)

    model_config = {"from_attributes": True}


class LoginRequest(BaseModel):
    email: EmailAddress
    password: str = Field(min_length=1, max_length=200)


class RegisterRequest(BaseModel):
    """Self-service sign-up payload.

    Exactly four client-settable fields. ``role``, ``hub_username``,
    ``is_active``, ``password_hash`` and the verification timestamps are decided
    server-side, so they can never be assigned from the request body.
    """

    full_name: str = Field(min_length=2, max_length=120)
    email: EmailAddress
    password: StrongPassword
    accept_terms: bool

    @field_validator("full_name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 2:
            raise ValueError("please enter your full name")
        return cleaned

    @field_validator("accept_terms")
    @classmethod
    def _must_accept(cls, value: bool) -> bool:
        if not value:
            raise ValueError("you must accept the terms of service")
        return value


class LoginResponse(BaseModel):
    user: UserOut
    expires_in: int
    # True when the account was created but cannot sign in until the emailed
    # link is used. No session cookie is set in that case.
    verification_required: bool = False


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=1, max_length=512)


class ResendVerificationRequest(BaseModel):
    email: EmailAddress


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class PreferencesUpdate(BaseModel):
    theme: Literal["dark", "light", "system"] | None = None
    editor_font_size: int | None = Field(default=None, ge=10, le=28)
    default_notebook_profile: Literal["standard", "medium", "heavy"] | None = None
