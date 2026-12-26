"""Sentiment display labels are presentation-only.

The API, analytics pipeline and database keep the internal values
``positive``/``neutral``/``negative``. Only exported reports and the UI rename
``negative`` to ``Needs Improvement``.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from .conftest import bearer, submit_feedback
from .pdf_text import extract_pdf_text

POSITIVE_COMMENT = "Excellent and helpful lectures with clear practical examples."
NEUTRAL_COMMENT = "The course covers the syllabus."
NEGATIVE_COMMENT = "The lectures were confusing and rushed."


def _seed_all_three_labels(
    client: TestClient, data: dict, student_headers: dict
) -> None:
    submit_feedback(
        client,
        data,
        student_headers,
        offering_key="a",
        score=5,
        comment=POSITIVE_COMMENT,
    )
    submit_feedback(
        client,
        data,
        student_headers,
        offering_key="a2",
        score=3,
        comment=NEUTRAL_COMMENT,
    )
    submit_feedback(
        client,
        data,
        bearer(data["second_student_id"], "student"),
        offering_key="a",
        score=2,
        comment=NEGATIVE_COMMENT,
    )


def test_dashboard_keeps_internal_sentiment_values(
    client: TestClient, data: dict, student_headers: dict, faculty_a_headers: dict
) -> None:
    _seed_all_three_labels(client, data, student_headers)

    response = client.get("/api/faculty/me/dashboard", headers=faculty_a_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    summary = body["sentiment"]["summary"]

    # Classification and aggregate counts are unchanged.
    assert summary["positive"] == 1
    assert summary["neutral"] == 1
    assert summary["negative"] == 1
    assert summary["negative_pct"] == 33.3

    labels = [item["sentiment"]["label"] for item in body["comments"]]
    assert labels.count("positive") == 1
    assert labels.count("neutral") == 1
    assert labels.count("negative") == 1
    # The display label must never leak into the classification value.
    assert "Needs Improvement" not in labels


def test_faculty_csv_uses_needs_improvement_display_label(
    client: TestClient, data: dict, student_headers: dict, faculty_a_headers: dict
) -> None:
    _seed_all_three_labels(client, data, student_headers)

    response = client.get(
        "/api/reports/faculty/me",
        headers=faculty_a_headers,
        params={"format": "csv"},
    )
    assert response.status_code == 200, response.text
    text = response.text

    assert "Needs Improvement" in text
    assert "Negative" not in text
    # Positive and neutral keep their existing labels.
    assert "Positive" in text
    assert "Neutral" in text
    # The underlying comment and classification remain intact.
    assert NEGATIVE_COMMENT in text


def test_faculty_pdf_uses_needs_improvement_display_label(
    client: TestClient, data: dict, student_headers: dict, faculty_a_headers: dict
) -> None:
    _seed_all_three_labels(client, data, student_headers)

    response = client.get(
        "/api/reports/faculty/me",
        headers=faculty_a_headers,
        params={"format": "pdf"},
    )
    assert response.status_code == 200, response.text
    assert response.content.startswith(b"%PDF")
    text = extract_pdf_text(response.content)

    assert "Needs" in text and "Improvement" in text
    assert "Negative" not in text
    assert "Positive" in text
    assert "Neutral" in text


def test_admin_reports_use_needs_improvement_display_label(
    client: TestClient, data: dict, student_headers: dict, admin_headers: dict
) -> None:
    _seed_all_three_labels(client, data, student_headers)

    csv_response = client.get(
        "/api/reports/admin", headers=admin_headers, params={"format": "csv"}
    )
    assert csv_response.status_code == 200, csv_response.text
    assert "Needs Improvement" in csv_response.text
    assert "Negative" not in csv_response.text

    pdf_response = client.get(
        "/api/reports/admin", headers=admin_headers, params={"format": "pdf"}
    )
    assert pdf_response.status_code == 200, pdf_response.text
    pdf_text = extract_pdf_text(pdf_response.content)
    assert "Needs" in pdf_text and "Improvement" in pdf_text
    assert "Negative" not in pdf_text


def test_negative_filter_still_returns_only_negative_records(
    client: TestClient, data: dict, student_headers: dict, faculty_a_headers: dict
) -> None:
    _seed_all_three_labels(client, data, student_headers)

    response = client.get(
        "/api/faculty/me/comments",
        headers=faculty_a_headers,
        params={"sentiment": "negative"},
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["total"] == 1
    assert [item["sentiment"]["label"] for item in body["items"]] == ["negative"]
    assert body["items"][0]["comment"] == NEGATIVE_COMMENT

    positive_response = client.get(
        "/api/faculty/me/comments",
        headers=faculty_a_headers,
        params={"sentiment": "positive"},
    )
    assert positive_response.status_code == 200, positive_response.text
    positive_body = positive_response.json()
    assert positive_body["total"] == 1
    assert [item["sentiment"]["label"] for item in positive_body["items"]] == [
        "positive"
    ]
