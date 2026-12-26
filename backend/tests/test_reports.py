"""Report exports and their access controls."""

from __future__ import annotations

import csv
import io

from fastapi.testclient import TestClient

from .conftest import submit_feedback
from .pdf_text import extract_pdf_text


def _csv_rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


def _section_rows(rows: list[list[str]], heading: str) -> list[list[str]]:
    start = next(index for index, row in enumerate(rows) if row == [heading])
    result: list[list[str]] = []
    for row in rows[start + 1 :]:
        if not row:
            break
        result.append(row)
    return result


def _seed_feedback(client: TestClient, data: dict, student_headers: dict) -> None:
    submit_feedback(
        client,
        data,
        student_headers,
        offering_key="a",
        score=4,
        comment="Clear explanations and helpful lab sessions throughout the semester.",
    )


def test_faculty_csv_report(
    client: TestClient, data: dict, student_headers: dict, faculty_a_headers: dict
) -> None:
    _seed_feedback(client, data, student_headers)
    response = client.get("/api/reports/faculty/me", headers=faculty_a_headers, params={"format": "csv"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    text = response.text
    assert "FacultyInsight - Faculty Performance Report" in text
    assert "FacultyInsight AI" not in text
    assert "Faculty" in text or "faculty" in text
    assert "4.0" in text


def test_faculty_csv_metadata_has_faculty_id_label_and_logged_in_value(
    client: TestClient, data: dict, student_headers: dict, faculty_a_headers: dict
) -> None:
    _seed_feedback(client, data, student_headers)
    expected_id = str(data["faculty"]["a"])
    for params in (
        {"format": "csv"},
        {
            "format": "csv",
            "academic_year": "2026-27",
            "semester_number": 5,
            "section": "A",
        },
    ):
        response = client.get(
            "/api/reports/faculty/me", headers=faculty_a_headers, params=params
        )
        assert response.status_code == 200, response.text
        rows = _csv_rows(response.text)
        assert ["Faculty ID", expected_id] in rows
        assert not any(row and row[0] == "Facility ID" for row in rows)

    # An empty-scope export still carries the logged-in faculty identifier.
    empty = client.get(
        "/api/reports/faculty/me",
        headers=faculty_a_headers,
        params={"format": "csv", "academic_year": "2026-27", "section": "B"},
    )
    assert empty.status_code == 200, empty.text
    empty_rows = _csv_rows(empty.text)
    assert ["Faculty ID", expected_id] in empty_rows


def test_faculty_csv_subject_summary_separates_academic_years_and_sections(
    client: TestClient,
    data: dict,
    db,
    admin_headers: dict,
    student_headers: dict,
    second_student_headers: dict,
    faculty_a_headers: dict,
) -> None:
    section_b_password = "Student1Pass"
    registered = client.post(
        "/api/auth/student/register",
        json={
            "student_id": "4UB26CS077",
            "name": "Section B Report Student",
            "department_id": data["department_id"],
            "password": section_b_password,
            "confirm_password": section_b_password,
            "section": "B",
        },
    )
    assert registered.status_code == 201, registered.text
    section_b_login = client.post(
        "/api/auth/student/login",
        json={"student_id": "4UB26CS077", "password": section_b_password},
    )
    assert section_b_login.status_code == 200, section_b_login.text
    section_b_headers = {
        "Authorization": f"Bearer {section_b_login.json()['access_token']}"
    }
    # 2026-27 CS501 section A is offering "a"; add CS501 section B for the
    # same year and CS501 section A again for 2027-28.
    section_b = client.post(
        "/api/admin/faculty-selections",
        headers=admin_headers,
        json={
            "faculty_id": data["faculty"]["a"],
            "subject_code": "CS501",
            "academic_year": "2026-27",
            "semester_number": 5,
            "section": "B",
        },
    )
    assert section_b.status_code == 201, section_b.text
    section_b_id = section_b.json()["assignment"]["offering_id"]
    previous_year = client.post(
        "/api/admin/faculty-selections",
        headers=admin_headers,
        json={
            "faculty_id": data["faculty"]["a"],
            "subject_code": "CS501",
            "academic_year": "2027-28",
            "semester_number": 5,
            "section": "A",
        },
    )
    assert previous_year.status_code == 201, previous_year.text
    previous_year_id = previous_year.json()["assignment"]["offering_id"]
    with db.cursor() as cur:
        cur.execute(
            """
            UPDATE feedback_periods
            SET start_date = CURRENT_TIMESTAMP - INTERVAL '1 day',
                end_date = CURRENT_TIMESTAMP + INTERVAL '7 days'
            WHERE academic_year = '2027-28' AND semester_number = 5
            """
        )
    db.commit()
    data = {
        **data,
        "offerings": {
            **data["offerings"],
            "section_b": section_b_id,
            "previous_year": previous_year_id,
        },
    }

    # Current year section A: 2 responses averaging 4.00.
    submit_feedback(client, data, student_headers, offering_key="a", score=5, comment="Current A one.")
    submit_feedback(
        client,
        data,
        second_student_headers,
        offering_key="a",
        score=3,
        comment="Current A two.",
    )
    # Current year section B: 1 response at 2.00.
    submit_feedback(
        client,
        data,
        section_b_headers,
        offering_key="section_b",
        score=2,
        comment="Current B.",
    )
    # Previous year section A: 1 response at 1.00.
    submit_feedback(
        client,
        data,
        student_headers,
        offering_key="previous_year",
        score=1,
        comment="Previous year A.",
    )

    response = client.get(
        "/api/reports/faculty/me", headers=faculty_a_headers, params={"format": "csv"}
    )
    assert response.status_code == 200, response.text
    rows = _csv_rows(response.text)
    header_and_values = _section_rows(rows, "Subject summary")
    header = header_and_values[0]
    assert "Academic year" in header
    year_index = header.index("Academic year")
    section_index = header.index("Section")
    average_index = header.index("Average")
    responses_index = header.index("Responses")
    values = header_and_values[1:]
    summary = {
        (row[year_index], row[section_index], row[average_index], row[responses_index])
        for row in values
        if row[0] == "CS501"
    }
    assert ("2026-27", "A", "4.0", "2") in summary
    assert ("2026-27", "B", "2.0", "1") in summary
    assert ("2027-28", "A", "1.0", "1") in summary
    # No pooled row combines the two academic years.
    assert all(row[responses_index] != "3" for row in values if row[0] == "CS501")

    # A filtered-year export keeps the academic-year column and its value.
    filtered = client.get(
        "/api/reports/faculty/me",
        headers=faculty_a_headers,
        params={"format": "csv", "academic_year": "2027-28"},
    )
    assert filtered.status_code == 200, filtered.text
    filtered_rows = _csv_rows(filtered.text)
    filtered_header_and_values = _section_rows(filtered_rows, "Subject summary")
    filtered_header = filtered_header_and_values[0]
    assert "Academic year" in filtered_header
    assert filtered_header_and_values[1][filtered_header.index("Academic year")] == "2027-28"


def test_faculty_pdf_report(
    client: TestClient, data: dict, student_headers: dict, faculty_a_headers: dict
) -> None:
    _seed_feedback(client, data, student_headers)
    response = client.get("/api/reports/faculty/me", headers=faculty_a_headers, params={"format": "pdf"})
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
    text = extract_pdf_text(response.content)
    assert "FacultyInsight" in text
    assert "FacultyInsight AI" not in text


def test_admin_reports(
    client: TestClient, data: dict, student_headers: dict, admin_headers: dict
) -> None:
    _seed_feedback(client, data, student_headers)
    csv_response = client.get("/api/reports/admin", headers=admin_headers, params={"format": "csv"})
    assert csv_response.status_code == 200
    assert csv_response.headers["content-type"].startswith("text/csv")
    assert "FacultyInsight - Department Analytics Report" in csv_response.text
    assert "FacultyInsight AI" not in csv_response.text

    pdf_response = client.get("/api/reports/admin", headers=admin_headers, params={"format": "pdf"})
    assert pdf_response.status_code == 200
    assert pdf_response.content.startswith(b"%PDF")
    pdf_text = extract_pdf_text(pdf_response.content)
    assert "FacultyInsight" in pdf_text
    assert "FacultyInsight AI" not in pdf_text


def test_students_cannot_download_reports(client: TestClient, student_headers: dict) -> None:
    assert client.get("/api/reports/faculty/me", headers=student_headers).status_code == 403
    assert client.get("/api/reports/admin", headers=student_headers).status_code == 403


def test_invalid_report_format_is_rejected(
    client: TestClient, faculty_a_headers: dict
) -> None:
    response = client.get(
        "/api/reports/faculty/me", headers=faculty_a_headers, params={"format": "xlsx"}
    )
    assert response.status_code == 422
