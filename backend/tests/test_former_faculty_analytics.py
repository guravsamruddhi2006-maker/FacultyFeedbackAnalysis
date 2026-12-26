"""Former-faculty analytics and report filtering after permanent deletion.

P2 keeps historical feedback, offerings and stored reports readable under a
stable ``Former Faculty Member NNN`` label. These tests verify that admins can
filter dashboards and exports by ``former_faculty_id`` and that deleted faculty
identity is never returned.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from .conftest import submit_feedback
from .pdf_text import extract_pdf_text

ALPHA_NAME = "Faculty Alpha"
ALPHA_EMAIL = "alpha@test.local"
COMMENT = "Clear structure and useful lab exercises throughout the semester."


def _close_period(db, *, year: str = "2026-27", semester: int = 5) -> None:
    with db.cursor() as cur:
        cur.execute(
            """
            UPDATE feedback_periods
            SET start_date = CURRENT_TIMESTAMP - INTERVAL '20 days',
                end_date = CURRENT_TIMESTAMP - INTERVAL '10 days'
            WHERE academic_year = %s AND semester_number = %s
            """,
            (year, semester),
        )
    db.commit()


def _mark_departed(client: TestClient, headers: dict, faculty_id: int):
    return client.post(
        f"/api/admin/lifecycle/faculty/{faculty_id}/departure",
        headers=headers,
        json={"reason": "Left the college at the end of the academic year."},
    )


def _export_faculty(client: TestClient, headers: dict, faculty_id: int) -> dict:
    response = client.get(
        f"/api/admin/lifecycle/faculty/{faculty_id}/export", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _delete_faculty(
    client: TestClient, headers: dict, faculty_id: int, export_id: str
):
    return client.request(
        "DELETE",
        f"/api/admin/lifecycle/faculty/{faculty_id}",
        headers=headers,
        json={
            "export_id": export_id,
            "confirmation": ALPHA_EMAIL,
            "reason": "Faculty member departed and the account was permanently deleted.",
            "acknowledge_history": True,
        },
    )


def _delete_faculty_a(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    student_headers: dict,
    db,
) -> tuple[int, int, str, int]:
    faculty_id = data["faculty"]["a"]
    submit_feedback(
        client, data, student_headers, offering_key="a", score=5, comment=COMMENT
    )
    generated = client.post(
        "/api/reports/admin/faculty-performance/generate",
        headers=admin_headers,
        json={
            "faculty_id": faculty_id,
            "academic_year": "2026-27",
            "semester_number": 5,
        },
    )
    assert generated.status_code == 200, generated.text
    report_id = generated.json()["report_id"]

    _close_period(db)
    assert _mark_departed(client, admin_headers, faculty_id).status_code == 200
    export = _export_faculty(client, admin_headers, faculty_id)
    deleted = _delete_faculty(
        client, admin_headers, faculty_id, export["export_id"]
    )
    assert deleted.status_code == 200, deleted.text
    body = deleted.json()
    return faculty_id, body["former_faculty_id"], body["former_faculty_label"], report_id


def test_former_faculty_analytics_filtering_and_detail_never_expose_identity(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    student_headers: dict,
    db,
) -> None:
    faculty_id, former_id, label, _ = _delete_faculty_a(
        client, data, admin_headers, student_headers, db
    )
    assert label == "Former Faculty Member 001"

    # Unfiltered admin analytics includes the historical label and no deleted identity.
    overview = client.get("/api/analytics/admin", headers=admin_headers)
    assert overview.status_code == 200, overview.text
    assert ALPHA_NAME not in overview.text
    assert ALPHA_EMAIL not in overview.text
    entries = overview.json()["faculty_performance"]
    former_entries = [row for row in entries if row["former_faculty_id"] == former_id]
    assert len(former_entries) == 1
    former_entry = former_entries[0]
    assert former_entry["faculty_id"] is None
    assert former_entry["is_former"] is True
    assert former_entry["name"] == label
    assert former_entry["email"] is None
    assert former_entry["offering_count"] == 2
    assert former_entry["response_count"] == 1
    assert former_entry["average_rating"] == 5.0

    options = overview.json()["filter_options"]["faculty"]
    former_option = next(
        row for row in options if row["former_faculty_id"] == former_id
    )
    assert former_option == {
        "faculty_id": None,
        "former_faculty_id": former_id,
        "name": label,
        "is_former": True,
    }

    # Filtering the department dashboard by former_faculty_id works for every aggregate.
    filtered = client.get(
        "/api/analytics/admin",
        headers=admin_headers,
        params={"former_faculty_id": former_id},
    )
    assert filtered.status_code == 200, filtered.text
    assert ALPHA_NAME not in filtered.text
    assert ALPHA_EMAIL not in filtered.text
    body = filtered.json()
    assert body["filters"]["former_faculty_id"] == former_id
    assert body["filters"]["former_faculty_label"] == label
    assert body["filters"]["faculty_id"] is None
    assert body["counts"]["offering_count"] == 2
    assert body["counts"]["feedback_count"] == 1
    assert body["counts"]["average_rating"] == 5.0
    assert [row["former_faculty_id"] for row in body["faculty_performance"]] == [
        former_id
    ]
    assert body["faculty_performance"][0]["name"] == label
    assert COMMENT in filtered.text
    assert body["question_stats"] and all(
        row["response_count"] == 1 for row in body["question_stats"]
    )
    assert body["academic_year_comparison"][0]["academic_year"] == "2026-27"
    assert body["semester_analytics"][0]["semester_number"] == 5

    # The explicit former-faculty detail endpoint works without a live faculty row.
    detail = client.get(
        f"/api/analytics/admin/former-faculty/{former_id}",
        headers=admin_headers,
    )
    assert detail.status_code == 200, detail.text
    assert ALPHA_NAME not in detail.text
    assert ALPHA_EMAIL not in detail.text
    detail_body = detail.json()
    assert detail_body["faculty"] == {
        "faculty_id": None,
        "former_faculty_id": former_id,
        "name": label,
        "email": None,
        "department_id": None,
        "status": "former",
        "is_former": True,
    }
    assert detail_body["former_faculty_id"] == former_id
    assert detail_body["faculty_id"] is None
    assert detail_body["is_former"] is True
    assert detail_body["overall"] == {"average_rating": 5.0, "response_count": 1}
    assert any(
        row["subject_code"] == "CS501" and row["average_rating"] == 5.0
        for row in detail_body["subject_summary"]
    )
    assert [row["comment"] for row in detail_body["comments"]] == [COMMENT]
    assert detail_body["privacy_notice"]

    # Live-id routes cannot accidentally resolve a deleted faculty account.
    assert (
        client.get(
            f"/api/analytics/admin/faculty/{faculty_id}", headers=admin_headers
        ).status_code
        == 404
    )
    assert (
        client.get(
            "/api/analytics/admin/former-faculty/999999", headers=admin_headers
        ).status_code
        == 404
    )
    both = client.get(
        "/api/analytics/admin",
        headers=admin_headers,
        params={"faculty_id": data["faculty"]["b"], "former_faculty_id": former_id},
    )
    assert both.status_code == 400
    assert "either faculty_id or former_faculty_id" in both.json()["detail"]

    # The live-faculty filter remains mutually exclusive and only returns live rows.
    live = client.get(
        "/api/analytics/admin",
        headers=admin_headers,
        params={"faculty_id": data["faculty"]["b"]},
    )
    assert live.status_code == 200, live.text
    live_body = live.json()
    assert all(row["faculty_id"] == data["faculty"]["b"] for row in live_body["faculty_performance"])
    assert all(row["former_faculty_id"] is None for row in live_body["faculty_performance"])


def test_former_faculty_admin_reports_and_stored_reports_use_the_label(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    student_headers: dict,
    db,
) -> None:
    faculty_id, former_id, label, report_id = _delete_faculty_a(
        client, data, admin_headers, student_headers, db
    )

    csv_response = client.get(
        "/api/reports/admin",
        headers=admin_headers,
        params={"format": "csv", "former_faculty_id": former_id},
    )
    assert csv_response.status_code == 200, csv_response.text
    csv_text = csv_response.text
    assert label in csv_text
    assert f"Former faculty: {label}" in csv_text
    assert "5.0" in csv_text
    assert ALPHA_NAME not in csv_text
    assert ALPHA_EMAIL not in csv_text

    pdf_response = client.get(
        "/api/reports/admin",
        headers=admin_headers,
        params={"format": "pdf", "former_faculty_id": former_id},
    )
    assert pdf_response.status_code == 200, pdf_response.text
    assert pdf_response.content.startswith(b"%PDF")
    pdf_text = extract_pdf_text(pdf_response.content)
    assert label in pdf_text
    assert f"Former faculty: {label}" in pdf_text
    assert ALPHA_NAME not in pdf_text
    assert ALPHA_EMAIL not in pdf_text

    both = client.get(
        "/api/reports/admin",
        headers=admin_headers,
        params={
            "format": "csv",
            "faculty_id": data["faculty"]["b"],
            "former_faculty_id": former_id,
        },
    )
    assert both.status_code == 400

    # Stored end-of-semester report list/detail/PDF keep working under the label.
    status = client.get(
        "/api/reports/admin/faculty-performance",
        headers=admin_headers,
        params={
            "academic_year": "2026-27",
            "semester_number": 5,
        },
    )
    assert status.status_code == 200, status.text
    assert ALPHA_NAME not in status.text
    assert ALPHA_EMAIL not in status.text
    former_status = next(
        row for row in status.json()["faculty"] if row["former_faculty_id"] == former_id
    )
    assert former_status["faculty_id"] is None
    assert former_status["is_former"] is True
    assert former_status["name"] == label
    assert former_status["email"] is None
    assert former_status["report_id"] == report_id

    detail = client.get(
        f"/api/reports/admin/faculty-performance/{report_id}",
        headers=admin_headers,
    )
    assert detail.status_code == 200, detail.text
    assert ALPHA_NAME not in detail.text
    assert ALPHA_EMAIL not in detail.text
    assert detail.json()["is_former"] is True
    assert detail.json()["snapshot"]["faculty"]["former_faculty_label"] == label

    detail_pdf = client.get(
        f"/api/reports/admin/faculty-performance/{report_id}/pdf",
        headers=admin_headers,
    )
    assert detail_pdf.status_code == 200, detail_pdf.text
    assert detail_pdf.content.startswith(b"%PDF")
    report_text = extract_pdf_text(detail_pdf.content)
    assert label in report_text
    assert ALPHA_NAME not in report_text
    assert ALPHA_EMAIL not in report_text
