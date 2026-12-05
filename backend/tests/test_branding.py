"""Public application metadata uses the current product name."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app


def test_public_metadata_uses_current_product_name(client: TestClient) -> None:
    assert app.title == "FacultyInsight"
    schema = client.get("/openapi.json")
    assert schema.status_code == 200
    assert schema.json()["info"]["title"] == "FacultyInsight"
