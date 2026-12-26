"""API documentation exposure must be local-development only.

Production (including preview/managed Vercel runtimes) must not expose
``/docs``, ``/redoc`` or ``/openapi.json``. The routes are configured when the
FastAPI application is built, so these tests construct isolated applications with
explicit settings instead of mutating the shared development app.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, detect_app_env, normalize_app_env
from app.main import create_app


def _settings(app_env: str) -> Settings:
    return Settings(
        app_env=app_env,
        jwt_secret_key="docs-test-secret-key-0192837465",
        database_url="",
        db_host="localhost",
        db_port=5432,
        db_name="faculty_feedback",
        db_user="postgres",
        db_password="",
        email_provider="none",
        password_reset_url_base="",
    )


def _build(app_env: str, tmp_path: Path):
    missing_frontend = tmp_path / "missing-dist"
    return create_app(_settings(app_env), frontend_dir=missing_frontend)


DOC_PATHS = ("/docs", "/docs/", "/redoc", "/redoc/", "/openapi.json", "/openapi.json/", "/api/docs")


def test_normalize_app_env_handles_case_and_whitespace() -> None:
    assert normalize_app_env(None) == "development"
    assert normalize_app_env("") == "development"
    assert normalize_app_env("   ") == "development"
    assert normalize_app_env(" Development ") == "development"
    assert normalize_app_env("PRODUCTION") == "production"
    assert normalize_app_env("  PrOdUcTiOn\n") == "production"


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, "development"),
        ({"APP_ENV": "development"}, "development"),
        ({"APP_ENV": "production"}, "production"),
        ({"APP_ENV": "  PRODUCTION  "}, "production"),
        ({"APP_ENV": "staging"}, "staging"),
        # Managed Vercel runtimes fail closed even if APP_ENV was left unset
        # or mistakenly set to development.
        ({"VERCEL_ENV": "production"}, "production"),
        ({"VERCEL_ENV": "preview", "APP_ENV": "development"}, "production"),
        ({"VERCEL": "1", "APP_ENV": "development"}, "production"),
        ({"VERCEL": "1", "VERCEL_ENV": "production"}, "production"),
        ({"VERCEL": "1", "VERCEL_ENV": "development", "APP_ENV": "development"}, "development"),
    ],
)
def test_detect_app_env_fails_closed_on_deployed_hosts(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], expected: str
) -> None:
    for key in ("APP_ENV", "VERCEL_ENV", "VERCEL"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert detect_app_env() == expected


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"APP_ENV": "production"}, "production"),
        ({"APP_ENV": "  PRODUCTION "}, "production"),
        ({"APP_ENV": "development"}, "development"),
        ({"APP_ENV": "   "}, "development"),
        ({"VERCEL_ENV": "production", "APP_ENV": "development"}, "production"),
        ({"VERCEL_ENV": "preview"}, "production"),
    ],
)
def test_settings_resolve_normalized_environment(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], expected: str
) -> None:
    for key in ("APP_ENV", "VERCEL_ENV", "VERCEL"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    resolved = Settings(jwt_secret_key="docs-test-secret-key-0192837465")
    assert resolved.app_env == expected
    assert resolved.docs_enabled is (expected == "development")


def test_production_disables_all_api_documentation_routes(tmp_path: Path) -> None:
    application = _build("production", tmp_path)
    with TestClient(application) as client:
        for path in DOC_PATHS:
            response = client.get(path)
            assert response.status_code == 404, f"{path} returned {response.status_code}"
            assert response.headers["content-type"].startswith("application/json")
            assert response.json() == {"detail": "Not Found"}

        root = client.get("/")
        assert root.status_code == 200
        assert root.json() == {
            "name": "FacultyInsight",
            "version": root.json()["version"],
        }
        assert "docs" not in root.json()

        assert client.get("/health").status_code == 200
        assert client.get("/api/health").status_code == 404

        # HSTS is still applied to production responses.
        assert (
            root.headers["strict-transport-security"]
            == "max-age=31536000; includeSubDomains"
        )


@pytest.mark.parametrize("app_env", ["preview", "staging", "PRODUCTION"])
def test_non_development_environments_hide_docs(
    tmp_path: Path, app_env: str
) -> None:
    application = _build(app_env, tmp_path)
    with TestClient(application) as client:
        for path in DOC_PATHS:
            assert client.get(path).status_code == 404
        assert "docs" not in client.get("/").json()


def test_development_keeps_docs_available(tmp_path: Path) -> None:
    application = _build("development", tmp_path)
    with TestClient(application) as client:
        docs = client.get("/docs")
        assert docs.status_code == 200
        assert "text/html" in docs.headers["content-type"]

        redoc = client.get("/redoc")
        assert redoc.status_code == 200

        schema = client.get("/openapi.json")
        assert schema.status_code == 200
        assert schema.json()["info"]["title"] == "FacultyInsight"

        root = client.get("/")
        assert root.status_code == 200
        assert root.json()["docs"] == "/docs"
