from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv


_LOCAL_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "host.docker.internal",
}


def is_local_hostname(host: str | None) -> bool:
    """Return True for loopback, private or local-only hostnames.

    Production email and password-reset links must never target a local mail
    catcher or localhost. Development keeps using localhost.
    """
    normalized = (host or "").strip().lower().strip("[]")
    if not normalized:
        return False
    if normalized in _LOCAL_HOSTNAMES:
        return True
    if normalized.endswith(".localhost") or normalized.endswith(".local"):
        return True
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        return False
    return not address.is_global


def is_https_public_url(value: str | None) -> bool:
    """True only for an absolute HTTPS URL whose host is not local."""
    if not value:
        return False
    parsed = urlparse(value)
    return (
        parsed.scheme == "https"
        and bool(parsed.netloc)
        and bool(parsed.hostname)
        and not is_local_hostname(parsed.hostname)
    )


BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_DIR = BACKEND_DIR.parent
for candidate in (PROJECT_DIR / ".env", BACKEND_DIR / ".env"):
    if candidate.exists():
        load_dotenv(candidate, override=False)


def _csv_env(name: str, default: str) -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


def normalize_app_env(value: str | None) -> str:
    """Normalise APP_ENV so casing and whitespace cannot change behaviour."""
    normalized = (value or "").strip().lower()
    return normalized or "development"


def detect_app_env() -> str:
    """Resolve the effective environment, failing closed on deployed hosts.

    Vercel sets ``VERCEL_ENV`` to ``production``, ``preview`` or ``development``.
    A production or preview deployment must not expose API documentation merely
    because ``APP_ENV`` was omitted or left at ``development``. Any managed
    Vercel runtime that does not identify itself as development is treated as
    production.
    """
    configured = normalize_app_env(os.getenv("APP_ENV"))
    vercel_env = (os.getenv("VERCEL_ENV") or "").strip().lower()
    if vercel_env in {"production", "preview"}:
        return "production"
    if not vercel_env and os.getenv("VERCEL") == "1":
        return "production"
    return configured


@dataclass(frozen=True)
class Settings:
    app_name: str = "FacultyInsight"
    app_env: str = field(default_factory=detect_app_env)
    api_prefix: str = "/api"
    jwt_secret_key: str = field(default_factory=lambda: os.getenv("JWT_SECRET_KEY", ""))
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = field(default_factory=lambda: int(os.getenv("ACCESS_TOKEN_MINUTES", "30")))
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", ""))
    db_host: str = field(default_factory=lambda: os.getenv("DB_HOST", "localhost"))
    db_port: int = field(default_factory=lambda: int(os.getenv("DB_PORT", "5432")))
    db_name: str = field(default_factory=lambda: os.getenv("DB_NAME", "faculty_feedback"))
    db_user: str = field(default_factory=lambda: os.getenv("DB_USER", "postgres"))
    db_password: str = field(default_factory=lambda: os.getenv("DB_PASSWORD", ""))
    cors_origins: list[str] = field(
        default_factory=lambda: _csv_env(
            "CORS_ORIGINS",
            "http://localhost:5173,http://localhost:4173,http://localhost:3000,http://localhost:8080",
        )
    )
    login_rate_limit: int = field(default_factory=lambda: int(os.getenv("LOGIN_RATE_LIMIT", "12")))
    login_rate_window_seconds: int = field(
        default_factory=lambda: int(os.getenv("LOGIN_RATE_WINDOW_SECONDS", "300"))
    )
    # Password recovery. Tokens are short-lived and single-use; the email
    # provider is optional so the app still starts (and reports honestly) when
    # delivery is not configured.
    password_reset_token_minutes: int = field(
        default_factory=lambda: int(os.getenv("PASSWORD_RESET_TOKEN_MINUTES", "30"))
    )
    password_reset_rate_limit: int = field(
        default_factory=lambda: int(os.getenv("PASSWORD_RESET_RATE_LIMIT", "5"))
    )
    password_reset_rate_window_seconds: int = field(
        default_factory=lambda: int(os.getenv("PASSWORD_RESET_RATE_WINDOW_SECONDS", "900"))
    )
    password_reset_account_limit: int = field(
        default_factory=lambda: int(os.getenv("PASSWORD_RESET_ACCOUNT_LIMIT", "3"))
    )
    # Public base URL used in the reset link. Production requires an explicit
    # public HTTPS URL; development falls back to the request Origin or
    # http://localhost:5173.
    password_reset_url_base: str = field(
        default_factory=lambda: os.getenv("PASSWORD_RESET_URL_BASE", "").rstrip("/")
    )
    email_provider: str = field(
        default_factory=lambda: os.getenv("EMAIL_PROVIDER", "none").strip().lower()
    )
    email_from: str = field(default_factory=lambda: os.getenv("EMAIL_FROM", "").strip())
    email_from_name: str = field(
        default_factory=lambda: os.getenv("EMAIL_FROM_NAME", "FacultyInsight").strip()
    )
    resend_api_key: str = field(default_factory=lambda: os.getenv("RESEND_API_KEY", "").strip())
    smtp_host: str = field(default_factory=lambda: os.getenv("SMTP_HOST", "").strip())
    smtp_port: int = field(default_factory=lambda: int(os.getenv("SMTP_PORT", "587")))
    smtp_username: str = field(default_factory=lambda: os.getenv("SMTP_USERNAME", "").strip())
    smtp_password: str = field(default_factory=lambda: os.getenv("SMTP_PASSWORD", ""))
    smtp_use_tls: bool = field(
        default_factory=lambda: os.getenv("SMTP_USE_TLS", "true").strip().lower()
        not in {"0", "false", "no", "off"}
    )
    smtp_use_ssl: bool = field(
        default_factory=lambda: os.getenv("SMTP_USE_SSL", "false").strip().lower()
        in {"1", "true", "yes", "on"}
    )
    db_connect_timeout: int = field(default_factory=lambda: int(os.getenv("DB_CONNECT_TIMEOUT", "10")))
    db_connect_retries: int = field(default_factory=lambda: int(os.getenv("DB_CONNECT_RETRIES", "2")))
    # Calendar boundaries for scheduled retention jobs. The default matches the
    # institution's local calendar; the Vercel cron expression itself is UTC.
    app_timezone: str = field(
        default_factory=lambda: os.getenv("APP_TIMEZONE", "Asia/Kolkata").strip() or "Asia/Kolkata"
    )
    max_page_size: int = 100

    def validate(self) -> None:
        if not self.jwt_secret_key or len(self.jwt_secret_key) < 16:
            raise RuntimeError(
                "JWT_SECRET_KEY must be set to a random value of at least 16 characters."
            )
        if self.app_env == "production":
            if "change-me" in self.jwt_secret_key.lower():
                raise RuntimeError("Refusing to start production with the example JWT secret.")
            if self.email_provider and self.email_provider not in {"none", "resend", "smtp"}:
                raise RuntimeError(
                    "EMAIL_PROVIDER must be one of: none, resend, smtp."
                )
            if self.email_provider == "smtp" and self.smtp_host:
                if is_local_hostname(self.smtp_host):
                    raise RuntimeError(
                        "Refusing to start production with a local SMTP host. "
                        "Configure a real SMTP provider; local mail catchers are development-only."
                    )
                if not (self.smtp_use_tls or self.smtp_use_ssl):
                    raise RuntimeError(
                        "Production SMTP must use STARTTLS (SMTP_USE_TLS=true) or implicit TLS "
                        "(SMTP_USE_SSL=true)."
                    )
                if not (self.smtp_username and self.smtp_password):
                    raise RuntimeError(
                        "Production SMTP requires SMTP_USERNAME and SMTP_PASSWORD."
                    )
            if self.password_reset_url_base and not is_https_public_url(
                self.password_reset_url_base
            ):
                raise RuntimeError(
                    "PASSWORD_RESET_URL_BASE must be a public HTTPS URL in production."
                )

    @property
    def is_development(self) -> bool:
        return self.app_env == "development"

    @property
    def docs_enabled(self) -> bool:
        """API documentation is only for local development, never deployed hosts."""
        return self.is_development

    @property
    def db_conninfo(self) -> dict[str, object]:
        if self.database_url:
            return {"conninfo": self.database_url}
        return {
            "host": self.db_host,
            "port": self.db_port,
            "dbname": self.db_name,
            "user": self.db_user,
            "password": self.db_password,
        }


settings = Settings()
