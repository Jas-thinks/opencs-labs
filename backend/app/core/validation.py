"""Reusable validation types.

Pydantic's ``EmailStr`` rejects reserved development domains such as
``.local``. OpenCS must accept the institution's real addresses and also the
documented demo accounts, so address syntax is validated here and delivery is
never attempted.
"""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import AfterValidator

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")


def validate_email(value: str) -> str:
    value = (value or "").strip().lower()
    if len(value) > 254 or not _EMAIL_RE.match(value):
        raise ValueError("value is not a valid email address")
    local, domain = value.rsplit("@", 1)
    if len(local) > 64 or ".." in value:
        raise ValueError("value is not a valid email address")
    return value


EmailAddress = Annotated[str, AfterValidator(validate_email)]


def validate_password(value: str) -> str:
    """Registration password policy.

    bcrypt hashes at most 72 bytes, so longer input is rejected rather than
    silently truncated.
    """
    if len(value.encode("utf-8")) > 72:
        raise ValueError("password must be at most 72 bytes")
    if len(value) < 8:
        raise ValueError("password must be at least 8 characters")
    if not re.search(r"[A-Za-z]", value) or not re.search(r"\d", value):
        raise ValueError("password must contain a letter and a number")
    return value


StrongPassword = Annotated[str, AfterValidator(validate_password)]
