"""End-of-semester faculty performance reports.

Covers snapshot generation, per-faculty isolation, the generate -> preview ->
send lifecycle, status tracking and PDF export.
"""

from __future__ import annotations

import json
import re

from fastapi.testclient import TestClient

from .conftest import submit_feedback
from .pdf_text import extract_pdf_text

YEAR = "2026-27"
SEMESTER = 5


def _generate(
    client: TestClient,
    headers: dict,
    *,
    faculty_id: int | None = None,
    former_faculty_id: int | None = None,
    year: str = YEAR,
    semester: int = SEMESTER,
    section: str | None = None,
):
    payload: dict = {
        "academic_year": year,
        "semester_number": semester,
    }
    if faculty_id is not None:
        payload["faculty_id"] = faculty_id
    if former_faculty_id is not None:
        payload["former_faculty_id"] = former_faculty_id
    if section is not None:
        payload["section"] = section
    return client.post(
        "/api/reports/admin/faculty-performance/generate",
        headers=headers,
        json=payload,
    )


def _status(
    client: TestClient,
    headers: dict,
    *,
    year: str = YEAR,
    semester: int = SEMESTER,
    section: str | None = None,
):
    params = {"academic_year": year, "semester_number": semester}
    if section is not None:
        params["section"] = section
    return client.get(
        "/api/reports/admin/faculty-performance",
        headers=headers,
        params=params,
    )


def _create_section_b_offering(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    *,
    faculty_key: str = "a",
    subject_code: str = "CS501",
) -> int:
    created = client.post(
        "/api/admin/faculty-selections",
        headers=admin_headers,
        json={
            "faculty_id": data["faculty"][faculty_key],
            "subject_code": subject_code,
            "academic_year": YEAR,
            "semester_number": SEMESTER,
            "section": "B",
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["assignment"]["offering_id"]


def _delete_faculty_to_former(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    db,
    *,
    faculty_key: str = "b",
) -> tuple[int, int, str]:
    faculty_id = data["faculty"][faculty_key]
    email = "beta@test.local" if faculty_key == "b" else "alpha@test.local"
    with db.cursor() as cur:
        cur.execute(
            """
            UPDATE feedback_periods
            SET start_date = CURRENT_TIMESTAMP - INTERVAL '20 days',
                end_date = CURRENT_TIMESTAMP - INTERVAL '10 days'
            WHERE academic_year = %s AND semester_number = %s
            """,
            (YEAR, SEMESTER),
        )
    db.commit()
    departed = client.post(
        f"/api/admin/lifecycle/faculty/{faculty_id}/departure",
        headers=admin_headers,
        json={"reason": "Left the college at the end of the academic year."},
    )
    assert departed.status_code == 200, departed.text
    export = client.get(
        f"/api/admin/lifecycle/faculty/{faculty_id}/export",
        headers=admin_headers,
    )
    assert export.status_code == 200, export.text
    deleted = client.request(
        "DELETE",
        f"/api/admin/lifecycle/faculty/{faculty_id}",
        headers=admin_headers,
        json={
            "export_id": export.json()["export_id"],
            "confirmation": email,
            "reason": "Faculty member departed and the account was permanently deleted.",
            "acknowledge_history": True,
        },
    )
    assert deleted.status_code == 200, deleted.text
    body = deleted.json()
    return faculty_id, body["former_faculty_id"], body["former_faculty_label"]


def test_status_lists_faculty_and_starts_pending(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    response = _status(client, admin_headers)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["counts"] == {"total": 2, "pending": 2, "generated": 0, "sent": 0}
    by_id = {item["faculty_id"]: item for item in payload["faculty"]}
    assert by_id[data["faculty"]["a"]]["status"] == "pending"
    assert by_id[data["faculty"]["a"]]["report_id"] is None
    assert by_id[data["faculty"]["a"]]["offering_count"] == 2
    assert by_id[data["faculty"]["b"]]["offering_count"] == 1


def test_generate_builds_one_faculty_snapshot_without_student_identifiers(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    student_headers: dict,
    second_student_headers: dict,
) -> None:
    submit_feedback(
        client,
        data,
        student_headers,
        offering_key="a",
        score=5,
        comment="Clear explanations and very useful examples.",
    )
    submit_feedback(
        client,
        data,
        second_student_headers,
        offering_key="a2",
        score=4,
        comment="Good subject knowledge and helpful practical sessions.",
    )

    response = _generate(client, admin_headers, faculty_id=data["faculty"]["a"])
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == "generated"
    assert payload["faculty_id"] == data["faculty"]["a"]

    snapshot = payload["snapshot"]
    assert snapshot["faculty"]["name"] == "Faculty Alpha"
    assert snapshot["faculty"]["department"] == "Computer Science and Engineering"
    assert snapshot["academic_year"] == YEAR
    assert snapshot["semester_number"] == SEMESTER
    assert snapshot["overall"]["response_count"] == 2
    assert {row["subject_code"] for row in snapshot["subject_summary"]} == {"CS501", "CS503"}

    # Anonymous: no identity or internal submission identifier is stored.
    serialized = json.dumps(snapshot)
    assert data["student_id"] not in serialized
    assert data["second_student_id"] not in serialized
    for comment in snapshot["comments"]:
        assert set(comment) == {
            "subject_code",
            "subject_name",
            "comment",
            "sentiment",
            "submitted_at",
        }


def test_reports_are_generated_separately_per_faculty(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    a = _generate(client, admin_headers, faculty_id=data["faculty"]["a"])
    b = _generate(client, admin_headers, faculty_id=data["faculty"]["b"])
    assert a.status_code == 200, a.text
    assert b.status_code == 200, b.text

    a_subjects = {row["subject_code"] for row in a.json()["snapshot"]["subject_summary"]}
    b_subjects = {row["subject_code"] for row in b.json()["snapshot"]["subject_summary"]}
    assert a_subjects == {"CS501", "CS503"}
    assert b_subjects == {"CS502"}
    assert a.json()["report_id"] != b.json()["report_id"]


def test_send_publishes_report_to_its_faculty_member_only(
    client: TestClient, data: dict, admin_headers: dict, faculty_a_headers: dict, faculty_b_headers: dict
) -> None:
    created = _generate(client, admin_headers, faculty_id=data["faculty"]["a"])
    report_id = created.json()["report_id"]

    # Not visible before it is sent.
    before = client.get("/api/reports/faculty/me/performance-reports", headers=faculty_a_headers)
    assert before.status_code == 200
    assert before.json()["items"] == []

    sent = client.post(f"/api/reports/admin/faculty-performance/{report_id}/send", headers=admin_headers)
    assert sent.status_code == 200, sent.text
    assert sent.json()["report"]["status"] == "sent"
    assert sent.json()["already_sent"] is False

    # The owner now sees and can preview it.
    listing = client.get("/api/reports/faculty/me/performance-reports", headers=faculty_a_headers)
    assert [item["report_id"] for item in listing.json()["items"]] == [report_id]
    detail = client.get(
        f"/api/reports/faculty/me/performance-reports/{report_id}", headers=faculty_a_headers
    )
    assert detail.status_code == 200
    assert detail.json()["snapshot"]["faculty"]["name"] == "Faculty Alpha"

    # A different faculty member cannot see or open it.
    other_list = client.get("/api/reports/faculty/me/performance-reports", headers=faculty_b_headers)
    assert other_list.json()["items"] == []
    other_detail = client.get(
        f"/api/reports/faculty/me/performance-reports/{report_id}", headers=faculty_b_headers
    )
    assert other_detail.status_code == 404

    # Sending twice is idempotent.
    again = client.post(f"/api/reports/admin/faculty-performance/{report_id}/send", headers=admin_headers)
    assert again.status_code == 200
    assert again.json()["already_sent"] is True


def test_generated_but_unsent_report_is_not_visible_to_faculty(
    client: TestClient, data: dict, admin_headers: dict, faculty_a_headers: dict
) -> None:
    created = _generate(client, admin_headers, faculty_id=data["faculty"]["a"])
    report_id = created.json()["report_id"]

    detail = client.get(
        f"/api/reports/faculty/me/performance-reports/{report_id}", headers=faculty_a_headers
    )
    assert detail.status_code == 404
    listing = client.get("/api/reports/faculty/me/performance-reports", headers=faculty_a_headers)
    assert listing.json()["items"] == []


def test_sent_report_is_immutable(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    created = _generate(client, admin_headers, faculty_id=data["faculty"]["a"])
    report_id = created.json()["report_id"]
    client.post(f"/api/reports/admin/faculty-performance/{report_id}/send", headers=admin_headers)

    regenerated = _generate(client, admin_headers, faculty_id=data["faculty"]["a"])
    assert regenerated.status_code == 409
    assert "already been sent" in regenerated.json()["detail"]


def test_admin_can_refresh_a_generated_report(
    client: TestClient, data: dict, admin_headers: dict, student_headers: dict
) -> None:
    first = _generate(client, admin_headers, faculty_id=data["faculty"]["a"])
    assert first.status_code == 200
    assert first.json()["snapshot"]["overall"]["response_count"] == 0

    submit_feedback(client, data, student_headers, offering_key="a", score=5)
    refreshed = _generate(client, admin_headers, faculty_id=data["faculty"]["a"])
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["report_id"] == first.json()["report_id"]
    assert refreshed.json()["snapshot"]["overall"]["response_count"] == 1


def test_pdf_export_contains_the_report_and_no_student_identity(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    faculty_a_headers: dict,
    student_headers: dict,
) -> None:
    submit_feedback(
        client,
        data,
        student_headers,
        offering_key="a",
        score=4,
        comment="Well structured lectures and helpful feedback.",
    )
    created = _generate(client, admin_headers, faculty_id=data["faculty"]["a"])
    report_id = created.json()["report_id"]
    client.post(f"/api/reports/admin/faculty-performance/{report_id}/send", headers=admin_headers)

    admin_pdf = client.get(
        f"/api/reports/admin/faculty-performance/{report_id}/pdf", headers=admin_headers
    )
    assert admin_pdf.status_code == 200, admin_pdf.text
    assert admin_pdf.headers["content-type"] == "application/pdf"
    assert admin_pdf.content.startswith(b"%PDF")

    faculty_pdf = client.get(
        f"/api/reports/faculty/me/performance-reports/{report_id}/pdf",
        headers=faculty_a_headers,
    )
    assert faculty_pdf.status_code == 200
    assert faculty_pdf.content.startswith(b"%PDF")

    text = extract_pdf_text(faculty_pdf.content)
    assert "FacultyInsight" in text
    assert "End-of-Semester Faculty Performance Report" in text
    assert "Faculty Alpha" in text
    assert data["student_id"] not in text


def test_report_scope_validation(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    missing_faculty = _generate(client, admin_headers, faculty_id=999999)
    assert missing_faculty.status_code == 404

    bad_year = _generate(client, admin_headers, faculty_id=data["faculty"]["a"], year="2099-00")
    assert bad_year.status_code == 400

    bad_semester = _generate(
        client, admin_headers, faculty_id=data["faculty"]["a"], semester=9
    )
    assert bad_semester.status_code == 422


def test_report_endpoints_enforce_roles(
    client: TestClient, data: dict, student_headers: dict, faculty_a_headers: dict
) -> None:
    assert _status(client, student_headers).status_code == 403
    assert _status(client, faculty_a_headers).status_code == 403
    created = _generate(client, student_headers, faculty_id=data["faculty"]["a"])
    assert created.status_code == 403
    assert (
        client.get("/api/reports/faculty/me/performance-reports", headers=student_headers).status_code
        == 403
    )


def test_generate_and_send_are_audited(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    created = _generate(client, admin_headers, faculty_id=data["faculty"]["a"])
    report_id = created.json()["report_id"]
    client.post(f"/api/reports/admin/faculty-performance/{report_id}/send", headers=admin_headers)

    with db.cursor() as cur:
        cur.execute(
            "SELECT action FROM audit_logs WHERE entity_id = %s ORDER BY log_id",
            (str(report_id),),
        )
        actions = [row["action"] for row in cur.fetchall()]
    assert actions == ["faculty_report.generate", "faculty_report.send"]


def test_status_maps_aggregate_and_section_reports_to_the_matching_scope(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    _create_section_b_offering(client, data, admin_headers)
    faculty_a = data["faculty"]["a"]
    faculty_b = data["faculty"]["b"]

    aggregate_a = _generate(client, admin_headers, faculty_id=faculty_a)
    section_a = _generate(client, admin_headers, faculty_id=faculty_a, section="A")
    section_b = _generate(client, admin_headers, faculty_id=faculty_a, section="B")
    assert aggregate_a.status_code == 200, aggregate_a.text
    assert section_a.status_code == 200, section_a.text
    assert section_b.status_code == 200, section_b.text
    aggregate_a_id = aggregate_a.json()["report_id"]
    section_a_id = section_a.json()["report_id"]
    section_b_id = section_b.json()["report_id"]
    assert len({aggregate_a_id, section_a_id, section_b_id}) == 3

    # Default (all sections) view links only the aggregate report.
    all_status = _status(client, admin_headers)
    assert all_status.status_code == 200, all_status.text
    all_body = all_status.json()
    row_a = next(row for row in all_body["faculty"] if row["faculty_id"] == faculty_a)
    assert row_a["report_id"] == aggregate_a_id
    assert row_a["section"] is None
    assert row_a["status"] == "generated"
    assert row_a["offering_count"] == 3
    assert all_body["counts"]["total"] == len(all_body["faculty"])
    assert all_body["counts"]["generated"] == sum(
        1 for row in all_body["faculty"] if row["status"] == "generated"
    )

    # Explicit section views prefer the exact section report.
    section_a_status = _status(client, admin_headers, section="A").json()
    row_a_sec = next(
        row for row in section_a_status["faculty"] if row["faculty_id"] == faculty_a
    )
    assert row_a_sec["report_id"] == section_a_id
    assert row_a_sec["section"] == "A"
    assert row_a_sec["offering_count"] == 2
    section_b_status = _status(client, admin_headers, section="B").json()
    row_b_sec = next(
        row for row in section_b_status["faculty"] if row["faculty_id"] == faculty_a
    )
    assert row_b_sec["report_id"] == section_b_id
    assert row_b_sec["section"] == "B"
    assert row_b_sec["offering_count"] == 1

    # A section filter with only an aggregate report shows that aggregate
    # report (and its sent status) without mislabeling it as section-specific.
    aggregate_b = _generate(client, admin_headers, faculty_id=faculty_b)
    assert aggregate_b.status_code == 200, aggregate_b.text
    aggregate_b_id = aggregate_b.json()["report_id"]
    sent_b = client.post(
        f"/api/reports/admin/faculty-performance/{aggregate_b_id}/send",
        headers=admin_headers,
    )
    assert sent_b.status_code == 200, sent_b.text
    section_a_with_beta = _status(client, admin_headers, section="A").json()
    row_b = next(
        row for row in section_a_with_beta["faculty"] if row["faculty_id"] == faculty_b
    )
    assert row_b["report_id"] == aggregate_b_id
    assert row_b["section"] is None
    assert row_b["status"] == "sent"
    assert row_b["faculty_id"] == faculty_b
    assert row_b["offering_count"] == 1

    # The aggregate fallback never adds a faculty member to a section where
    # they have no offering or exact-section report.
    section_b_without_beta = _status(client, admin_headers, section="B").json()
    assert all(
        row["faculty_id"] != faculty_b for row in section_b_without_beta["faculty"]
    )

    # Sending the aggregate from the all-sections row keeps all-sections and
    # section-specific status rows on their respective report scopes.
    sent_a = client.post(
        f"/api/reports/admin/faculty-performance/{aggregate_a_id}/send",
        headers=admin_headers,
    )
    assert sent_a.status_code == 200, sent_a.text
    after_all = _status(client, admin_headers).json()
    row_a_after = next(
        row for row in after_all["faculty"] if row["faculty_id"] == faculty_a
    )
    assert row_a_after["report_id"] == aggregate_a_id
    assert row_a_after["section"] is None
    assert row_a_after["status"] == "sent"
    after_sec_a = _status(client, admin_headers, section="A").json()
    row_a_after_sec = next(
        row for row in after_sec_a["faculty"] if row["faculty_id"] == faculty_a
    )
    assert row_a_after_sec["report_id"] == section_a_id
    assert row_a_after_sec["section"] == "A"
    assert row_a_after_sec["status"] == "generated"

    detail = client.get(
        f"/api/reports/admin/faculty-performance/{aggregate_a_id}",
        headers=admin_headers,
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["section"] is None
    assert detail.json()["snapshot"]["section"] is None
    pdf = client.get(
        f"/api/reports/admin/faculty-performance/{aggregate_a_id}/pdf",
        headers=admin_headers,
    )
    assert pdf.status_code == 200, pdf.text
    pdf_text = extract_pdf_text(pdf.content)
    assert "All sections" in pdf_text
    assert "Not assigned" not in pdf_text


def test_aggregate_report_labels_sections_and_counts_unique_subjects_in_api_and_pdf(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    student_headers: dict,
) -> None:
    _create_section_b_offering(client, data, admin_headers)
    submit_feedback(
        client,
        data,
        student_headers,
        offering_key="a",
        score=4,
        comment="Aggregate report comment for unique subject counting.",
    )

    generated = _generate(client, admin_headers, faculty_id=data["faculty"]["a"])
    assert generated.status_code == 200, generated.text
    body = generated.json()
    assert body["subject_count"] == 2
    rows = body["snapshot"]["subject_summary"]
    assert {(row["subject_code"], row["section"]) for row in rows} == {
        ("CS501", "A"),
        ("CS501", "B"),
        ("CS503", "A"),
    }
    assert all(row["academic_year"] == YEAR for row in rows)

    detail = client.get(
        f"/api/reports/admin/faculty-performance/{body['report_id']}",
        headers=admin_headers,
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["subject_count"] == 2

    pdf = client.get(
        f"/api/reports/admin/faculty-performance/{body['report_id']}/pdf",
        headers=admin_headers,
    )
    assert pdf.status_code == 200, pdf.text
    pdf_text = extract_pdf_text(pdf.content)
    assert "(Section) Tj" in pdf_text
    assert "(All sections) Tj" in pdf_text
    # Both section-specific CS501 rows and the unique Subjects count of 2 are
    # rendered, rather than listing three row subjects or omitting sections.
    assert len(re.findall(r"\(CS501\) Tj", pdf_text)) == 2
    assert "(A) Tj" in pdf_text
    assert "(B) Tj" in pdf_text
    summary_start = pdf_text.find("(Overall average)")
    summary_end = pdf_text.find("(Subject performance)")
    assert summary_start != -1 and summary_end > summary_start
    summary_values = re.findall(
        r"\((\d+)\) Tj", pdf_text[summary_start:summary_end]
    )
    # Response count then unique subject count (not the 3 subject-section rows).
    assert summary_values[-2:] == ["1", "2"]


def test_former_faculty_can_generate_preview_and_download_but_never_send(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    db,
    student_headers: dict,
    faculty_a_headers: dict,
) -> None:
    submit_feedback(
        client,
        data,
        student_headers,
        offering_key="b",
        score=5,
        comment="Former faculty historical comment marker.",
    )
    _, former_id, label = _delete_faculty_to_former(
        client, data, admin_headers, db, faculty_key="b"
    )

    pending_status = _status(client, admin_headers).json()
    former_row = next(
        row
        for row in pending_status["faculty"]
        if row["former_faculty_id"] == former_id
    )
    assert former_row["is_former"] is True
    assert former_row["faculty_id"] is None
    assert former_row["email"] is None
    assert former_row["name"] == label
    assert former_row["status"] == "pending"
    assert former_row["offering_count"] == 1
    assert former_row["response_count"] == 1

    generated = _generate(client, admin_headers, former_faculty_id=former_id)
    assert generated.status_code == 200, generated.text
    body = generated.json()
    report_id = body["report_id"]
    assert body["faculty_id"] is None
    assert body["former_faculty_id"] == former_id
    assert body["is_former"] is True
    assert body["faculty_name"] == label
    assert body["status"] == "generated"
    assert body["section"] is None
    assert body["subject_count"] == 1

    snapshot = body["snapshot"]
    assert snapshot["faculty"] == {
        "name": label,
        "former_faculty_label": label,
    }
    assert "faculty_id" not in snapshot["faculty"]
    assert "email" not in snapshot["faculty"]
    assert "department" not in snapshot["faculty"]
    assert snapshot["overall"]["response_count"] == 1
    assert snapshot["section"] is None
    assert "verbatim comments" in snapshot["privacy_notice"]
    assert [row["comment"] for row in snapshot["comments"]] == [
        "Former faculty historical comment marker."
    ]
    assert set(snapshot["comments"][0]) == {
        "subject_code",
        "subject_name",
        "comment",
        "sentiment",
    }
    serialized_snapshot = json.dumps(snapshot)
    assert "submitted_at" not in serialized_snapshot
    assert data["student_id"] not in serialized_snapshot
    assert data["second_student_id"] not in serialized_snapshot
    assert "Faculty Beta" not in serialized_snapshot
    assert "beta@test.local" not in serialized_snapshot

    with db.cursor() as cur:
        cur.execute(
            """
            SELECT faculty_id, former_faculty_id, status
            FROM faculty_performance_reports
            WHERE report_id = %s
            """,
            (report_id,),
        )
        stored = cur.fetchone()
    assert stored["faculty_id"] is None
    assert stored["former_faculty_id"] == former_id
    assert stored["status"] == "generated"

    with db.cursor() as cur:
        cur.execute(
            """
            SELECT details
            FROM audit_logs
            WHERE action = 'faculty_report.generate' AND entity_id = %s
            """,
            (str(report_id),),
        )
        audit_row = cur.fetchone()
    assert audit_row is not None
    audit_details = audit_row["details"]
    assert audit_details["is_former"] is True
    assert "former_faculty_id" not in audit_details
    assert "faculty_id" not in audit_details
    assert "Faculty Beta" not in json.dumps(audit_details)
    assert "beta@test.local" not in json.dumps(audit_details)

    detail = client.get(
        f"/api/reports/admin/faculty-performance/{report_id}",
        headers=admin_headers,
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["is_former"] is True
    assert detail.json()["faculty_name"] == label
    assert detail.json()["snapshot"]["faculty"] == snapshot["faculty"]

    pdf = client.get(
        f"/api/reports/admin/faculty-performance/{report_id}/pdf",
        headers=admin_headers,
    )
    assert pdf.status_code == 200, pdf.text
    pdf_text = extract_pdf_text(pdf.content)
    assert label in pdf_text
    assert "Former faculty historical comment marker." in pdf_text
    assert "CS502" in pdf_text
    assert "Section" in pdf_text
    assert "Faculty Beta" not in pdf_text
    assert "beta@test.local" not in pdf_text
    assert data["student_id"] not in pdf_text

    # Sending to a deleted person remains refused.
    send = client.post(
        f"/api/reports/admin/faculty-performance/{report_id}/send",
        headers=admin_headers,
    )
    assert send.status_code == 404
    with db.cursor() as cur:
        cur.execute(
            "SELECT status FROM faculty_performance_reports WHERE report_id = %s",
            (report_id,),
        )
        assert cur.fetchone()["status"] == "generated"

    after_status = _status(client, admin_headers).json()
    after_row = next(
        row
        for row in after_status["faculty"]
        if row["former_faculty_id"] == former_id
    )
    assert after_row["report_id"] == report_id
    assert after_row["section"] is None
    assert after_row["status"] == "generated"

    # Section-filtered status uses the same aggregate fallback for former rows.
    sec_a_status = _status(client, admin_headers, section="A").json()
    sec_a_former = next(
        row
        for row in sec_a_status["faculty"]
        if row["former_faculty_id"] == former_id
    )
    assert sec_a_former["report_id"] == report_id
    assert sec_a_former["section"] is None
    assert sec_a_former["status"] == "generated"
    sec_b_status = _status(client, admin_headers, section="B").json()
    assert all(
        row["former_faculty_id"] != former_id for row in sec_b_status["faculty"]
    )

    # One owner must be supplied, unknown former ids are 404, and non-admins
    # cannot generate former-faculty reports.
    both = _generate(
        client,
        admin_headers,
        faculty_id=data["faculty"]["a"],
        former_faculty_id=former_id,
    )
    assert both.status_code == 422
    missing = _generate(client, admin_headers, former_faculty_id=999999)
    assert missing.status_code == 404
    assert _generate(client, faculty_a_headers, former_faculty_id=former_id).status_code == 403
    assert _generate(client, student_headers, former_faculty_id=former_id).status_code == 403
