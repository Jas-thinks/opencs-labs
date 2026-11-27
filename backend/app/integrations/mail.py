"""Transactional email.

Only registration verification uses this today. The seam mirrors the notebook
and grader integrations: a small protocol, a settings-driven real implementation
and a no-op implementation selected by configuration, so tests can override the
FastAPI dependency with a fake and development needs no mail server.

Secrets discipline: ``smtp_password`` and the raw verification token are never
logged. Failures log the recipient domain only.
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Protocol

from app.core.config import settings

logger = logging.getLogger("opencs.mail")


class Mailer(Protocol):
    def send_verification(self, *, to: str, link: str, display_name: str) -> None: ...


def _verification_body(link: str, display_name: str) -> str:
    name = display_name.strip() or "there"
    return (
        f"Hi {name},\n\n"
        "Confirm your OpenCS Labs email address to finish creating your account:\n\n"
        f"{link}\n\n"
        "The link expires in 24 hours and can be used once.\n"
        "If you did not create an account, you can ignore this message.\n"
    )


class SmtpMailer:
    """Plain-text relay delivery. One connection per message; volume is tiny."""

    def send_verification(self, *, to: str, link: str, display_name: str) -> None:
        message = EmailMessage()
        message["From"] = settings.smtp_from
        message["To"] = to
        message["Subject"] = "Confirm your OpenCS Labs email address"
        message.set_content(_verification_body(link, display_name))

        context = ssl.create_default_context()
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as client:
            if settings.smtp_starttls:
                client.starttls(context=context)
            if settings.smtp_username:
                client.login(settings.smtp_username, settings.smtp_password)
            client.send_message(message)


class NullMailer:
    """Used when no SMTP host is configured (development, and tests that do not
    care about mail). Logs that a message was dropped, without the token."""

    def send_verification(self, *, to: str, link: str, display_name: str) -> None:
        domain = to.rsplit("@", 1)[-1]
        logger.info("SMTP is not configured; dropped verification email to %s", domain)


def get_mailer() -> Mailer:
    if settings.smtp_host:
        return SmtpMailer()
    return NullMailer()
