"""Pluggable email delivery for password recovery.

The application has no email provider baked in. ``EMAIL_PROVIDER`` selects one
of:

* ``none``   - default; nothing is sent and the API reports that honestly.
* ``resend`` - HTTPS API, requires ``RESEND_API_KEY`` and ``EMAIL_FROM``.
* ``smtp``   - plain SMTP/STARTTLS/SSL, requires ``SMTP_HOST`` and ``EMAIL_FROM``.

Only :func:`send_email` talks to a provider. It returns ``True`` solely when the
provider accepted the message; failures are logged without the message body,
the reset token or any credential.
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage as MimeMessage
from email.utils import formataddr

import httpx

from app.core.config import is_local_hostname, settings

logger = logging.getLogger("facultyinsight.email")

SUPPORTED_PROVIDERS = ("none", "resend", "smtp")


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    text: str
    html: str | None = None


def provider_name() -> str:
    provider = (settings.email_provider or "none").strip().lower()
    return provider if provider in SUPPORTED_PROVIDERS else "none"


def is_configured() -> bool:
    """True only when the selected provider has everything it needs safely."""
    provider = provider_name()
    if provider == "resend":
        return bool(settings.resend_api_key and settings.email_from)
    if provider == "smtp":
        if not (settings.smtp_host and settings.email_from):
            return False
        if settings.app_env == "production":
            # Fail closed: a production deployment must never relay through a
            # local mail catcher or send credentials over an unencrypted link.
            return (
                not is_local_hostname(settings.smtp_host)
                and (settings.smtp_use_tls or settings.smtp_use_ssl)
                and bool(settings.smtp_username and settings.smtp_password)
            )
        return True
    return False


def send_email(message: OutgoingEmail) -> bool:
    provider = provider_name()
    if not is_configured():
        logger.warning(
            "Email delivery is not configured (EMAIL_PROVIDER=%s); no message was sent.",
            provider,
        )
        return False
    try:
        if provider == "resend":
            return _send_resend(message)
        return _send_smtp(message)
    except smtplib.SMTPResponseException as exc:
        # Log only the provider and SMTP status code. Never log the message
        # body, reset link/token, recipient or provider credentials.
        logger.error(
            "Email delivery failed via %s (SMTP status %s).", provider, exc.smtp_code
        )
        return False
    except Exception as exc:  # noqa: BLE001 - delivery must never break the API
        # Log only the exception class: messages from libraries may include
        # request details, addresses or provider responses.
        logger.error(
            "Email delivery failed via %s (%s).", provider, type(exc).__name__
        )
        return False


def _from_header() -> str:
    if settings.email_from_name:
        return formataddr((settings.email_from_name, settings.email_from))
    return settings.email_from


def _send_resend(message: OutgoingEmail) -> bool:
    payload = {
        "from": _from_header(),
        "to": [message.to],
        "subject": message.subject,
        "text": message.text,
    }
    if message.html:
        payload["html"] = message.html
    response = httpx.post(
        "https://api.resend.com/emails",
        headers={
            "Authorization": f"Bearer {settings.resend_api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=10.0,
    )
    if response.status_code >= 400:
        logger.error("Resend rejected the message (status %s).", response.status_code)
        return False
    return True


def _send_smtp(message: OutgoingEmail) -> bool:
    mime = MimeMessage()
    mime["From"] = _from_header()
    mime["To"] = message.to
    mime["Subject"] = message.subject
    mime.set_content(message.text)
    if message.html:
        mime.add_alternative(message.html, subtype="html")

    context = ssl.create_default_context()
    if settings.smtp_use_ssl:
        with smtplib.SMTP_SSL(
            settings.smtp_host, settings.smtp_port, timeout=10, context=context
        ) as server:
            if settings.smtp_username:
                server.login(settings.smtp_username, settings.smtp_password)
            server.send_message(mime)
        return True

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
        server.ehlo()
        if settings.smtp_use_tls:
            server.starttls(context=context)
            server.ehlo()
        if settings.smtp_username:
            server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(mime)
    return True
