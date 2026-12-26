"""Unit tests for password-reset email provider safety and SMTP delivery."""

from __future__ import annotations

import logging
import smtplib
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.api import password_reset
from app.core.config import is_https_public_url, is_local_hostname, settings
from app.services import email as email_service
from app.services.email import OutgoingEmail


def production_settings(**overrides):
    values = {
        "app_env": "production",
        "jwt_secret_key": "a" * 48,
        "email_provider": "smtp",
        "email_from": "noreply@facultyinsight.example",
        "email_from_name": "FacultyInsight",
        "resend_api_key": "",
        "smtp_host": "smtp-relay.brevo.com",
        "smtp_port": 587,
        "smtp_username": "brevo-smtp-login",
        "smtp_password": "brevo-smtp-secret",
        "smtp_use_tls": True,
        "smtp_use_ssl": False,
        "password_reset_url_base": "https://facultyinsight.example",
    }
    values.update(overrides)
    return replace(settings, **values)


def test_valid_production_brevo_configuration_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prod = production_settings()
    prod.validate()

    monkeypatch.setattr(email_service, "settings", prod)
    assert email_service.provider_name() == "smtp"
    assert email_service.is_configured() is True


def test_production_rejects_a_local_mail_catcher() -> None:
    local = production_settings(
        smtp_host="127.0.0.1",
        smtp_port=1025,
        smtp_username="",
        smtp_password="",
        smtp_use_tls=False,
    )
    with pytest.raises(RuntimeError, match="local SMTP host"):
        local.validate()


def test_production_rejects_insecure_or_unauthenticated_smtp() -> None:
    with pytest.raises(RuntimeError, match="STARTTLS"):
        production_settings(smtp_use_tls=False, smtp_use_ssl=False).validate()
    with pytest.raises(RuntimeError, match="SMTP_USERNAME"):
        production_settings(smtp_username="", smtp_password="").validate()


def test_production_rejects_local_or_plain_http_reset_base() -> None:
    with pytest.raises(RuntimeError, match="public HTTPS"):
        production_settings(password_reset_url_base="http://localhost:5175").validate()
    with pytest.raises(RuntimeError, match="public HTTPS"):
        production_settings(password_reset_url_base="http://facultyinsight.example").validate()
    with pytest.raises(RuntimeError, match="public HTTPS"):
        production_settings(password_reset_url_base="https://127.0.0.1:5175").validate()


def test_is_configured_fails_closed_for_production_local_catcher(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    local = production_settings(
        smtp_host="127.0.0.1",
        smtp_port=1025,
        smtp_username="",
        smtp_password="",
        smtp_use_tls=False,
    )
    monkeypatch.setattr(email_service, "settings", local)
    assert email_service.is_configured() is False


def test_link_base_requires_https_public_url_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = SimpleNamespace(headers={})
    monkeypatch.setattr(email_service, "settings", production_settings())
    monkeypatch.setattr(password_reset, "settings", production_settings())
    assert password_reset._link_base(request) == "https://facultyinsight.example"

    invalid = production_settings(password_reset_url_base="http://localhost:5175")
    monkeypatch.setattr(password_reset, "settings", invalid)
    assert password_reset._link_base(request) is None

    missing = production_settings(password_reset_url_base="")
    monkeypatch.setattr(password_reset, "settings", missing)
    assert password_reset._link_base(request) is None


def test_local_hostname_and_https_url_helpers() -> None:
    for host in ("localhost", "127.0.0.1", "::1", "10.0.0.2", "mail.local"):
        assert is_local_hostname(host) is True
    assert is_local_hostname("smtp-relay.brevo.com") is False
    assert is_https_public_url("https://faculty-feedback-system.vercel.app") is True
    assert is_https_public_url("http://faculty-feedback-system.vercel.app") is False
    assert is_https_public_url("https://localhost:5175") is False


def test_smtp_delivery_uses_starttls_and_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[object] = []
    sent_messages = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=10):
            calls.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            calls.append("ehlo")

        def starttls(self, context=None):
            calls.append(("starttls", context is not None))

        def login(self, username, password):
            calls.append(("login", username, password))

        def send_message(self, message):
            sent_messages.append(message)

    prod = production_settings()
    monkeypatch.setattr(email_service, "settings", prod)
    monkeypatch.setattr(email_service.smtplib, "SMTP", FakeSMTP)

    delivered = email_service.send_email(
        OutgoingEmail(
            to="recipient@example.com",
            subject="Reset your FacultyInsight password",
            text="Open https://facultyinsight.example/reset-password?token=example",
        )
    )

    assert delivered is True
    assert ("connect", "smtp-relay.brevo.com", 587) in calls
    assert ("starttls", True) in calls
    assert ("login", "brevo-smtp-login", "brevo-smtp-secret") in calls
    assert len(sent_messages) == 1
    assert sent_messages[0]["To"] == "recipient@example.com"


def test_smtp_failure_is_safe_and_does_not_log_secrets(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secret_token = "raw-reset-token-that-must-not-appear"
    reset_url = f"https://facultyinsight.example/reset-password?token={secret_token}"
    smtp_password = "brevo-smtp-secret"

    class FailingSMTP:
        def __init__(self, host, port, timeout=10):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            raise smtplib.SMTPException(
                f"delivery failed with {smtp_password} and {reset_url}"
            )

    prod = production_settings()
    monkeypatch.setattr(email_service, "settings", prod)
    monkeypatch.setattr(email_service.smtplib, "SMTP", FailingSMTP)

    with caplog.at_level(logging.WARNING, logger="facultyinsight.email"):
        delivered = email_service.send_email(
            OutgoingEmail(
                to="recipient@example.com",
                subject="Reset your FacultyInsight password",
                text=reset_url,
            )
        )

    assert delivered is False
    assert secret_token not in caplog.text
    assert reset_url not in caplog.text
    assert smtp_password not in caplog.text
    assert "Email delivery failed via smtp" in caplog.text
