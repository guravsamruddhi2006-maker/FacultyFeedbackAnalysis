"""Feature 4: section-aware assignments, rosters, feedback and reports.

A section belongs to a faculty/subject/year/semester assignment, never to the
faculty account. The same faculty member may therefore teach the same subject to
two sections, or different subjects in different sections, and two faculty
members may teach the same subject in different sections.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from .conftest import ratings
from .pdf_text import extract_pdf_text

YEAR = "2026-27"
SEMESTER = 5
SCOPE = {"academic_year": YEAR, "semester_number": SEMESTER}
STUDENT_PASSWORD = "Student1Pass"


def _error_fields(response) -> set[str]:
    return {
        error["field"]
        for error in response.json().get("errors", [])
    }


def _create_student(
    client: TestClient,
    admin_headers: dict,
    data: dict,
    *,
    student_id: str,
    name: str = "Section B Student",
    section: str | None = "B",
) -> dict:
    payload = {
        "student_id": student_id,
        "name": name,
        "department_id": data["department_id"],
        "password": STUDENT_PASSWORD,
    }
    if section is not None:
        payload["section"] = section
    created = client.post("/api/admin/students", headers=admin_headers, json=payload)
    assert created.status_code == 201, created.text
    login = client.post(
        "/api/auth/student/login",
        json={"student_id": student_id, "password": STUDENT_PASSWORD},
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _create_assignment(
    client: TestClient,
    admin_headers: dict,
    data: dict,
    *,
    faculty_key: str = "a",
    subject_code: str = "CS501",
    section: str = "B",
):
    return client.post(
        "/api/admin/faculty-selections",
        headers=admin_headers,
        json={
            "faculty_id": data["faculty"][faculty_key],
            "subject_code": subject_code,
            **SCOPE,
            "section": section,
        },
    )


def _submit(client: TestClient, headers: dict, offering_id: int, data: dict, score: int = 5):
    return client.post(
        "/api/students/me/feedback",
        headers=headers,
        json={
            "offering_id": offering_id,
            "ratings": ratings(data, score),
            "comment": "Section-aware feedback submission for the section test suite.",
        },
    )


def _dashboard(client: TestClient, headers: dict) -> dict:
    response = client.get("/api/students/me/dashboard", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_registration_requires_a_valid_section(client: TestClient, data: dict) -> None:
    base = {
        "student_id": "4UB26CS077",
        "name": "Registration Section Student",
        "department_id": data["department_id"],
        "password": STUDENT_PASSWORD,
        "confirm_password": STUDENT_PASSWORD,
    }

    missing = client.post("/api/auth/student/register", json=base)
    assert missing.status_code == 422
    assert "section" in _error_fields(missing)

    invalid = client.post(
        "/api/auth/student/register", json={**base, "section": "C"}
    )
    assert invalid.status_code == 422

    created = client.post(
        "/api/auth/student/register", json={**base, "section": "B"}
    )
    assert created.status_code == 201, created.text

    login = client.post(
        "/api/auth/student/login",
        json={"student_id": base["student_id"], "password": STUDENT_PASSWORD},
    )
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    profile = client.get("/api/students/me/profile", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["section"] == "B"
    assert _dashboard(client, headers)["student"]["section"] == "B"


def test_admin_assignment_requires_a_section(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    response = client.post(
        "/api/admin/faculty-selections",
        headers=admin_headers,
        json={
            "faculty_id": data["faculty"]["a"],
            "subject_code": "CS501",
            **SCOPE,
        },
    )
    assert response.status_code == 400
    assert "section A or B" in response.json()["detail"]

    empty = client.post(
        "/api/admin/faculty-selections",
        headers=admin_headers,
        json={
            "faculty_id": data["faculty"]["a"],
            "subject_code": "CS501",
            **SCOPE,
            "section": "",
        },
    )
    assert empty.status_code == 422


def test_same_faculty_can_teach_the_same_subject_in_both_sections(
    client: TestClient, data: dict, admin_headers: dict, faculty_a_headers: dict
) -> None:
    created = _create_assignment(client, admin_headers, data, subject_code="CS501", section="B")
    assert created.status_code == 201, created.text
    assignment = created.json()["assignment"]
    assert assignment["section"] == "B"
    assert assignment["faculty_id"] == data["faculty"]["a"]
    assert assignment["offering_id"] != data["offerings"]["a"]

    duplicate = _create_assignment(client, admin_headers, data, subject_code="CS501", section="B")
    assert duplicate.status_code == 409

    profile = client.get("/api/faculty/me/profile", headers=faculty_a_headers).json()
    cs501_sections = {
        row["section"] for row in profile["offerings"] if row["subject_code"] == "CS501"
    }
    assert cs501_sections == {"A", "B"}

    listing = client.get(
        "/api/admin/faculty-selections",
        headers=admin_headers,
        params={"subject_code": "CS501", **SCOPE, "section": "B"},
    )
    assert listing.status_code == 200
    assert [(row["faculty_id"], row["section"]) for row in listing.json()] == [
        (data["faculty"]["a"], "B")
    ]

    audit = client.get(
        "/api/admin/audit-logs",
        headers=admin_headers,
        params={"action": "faculty_selection.admin_create"},
    )
    assert audit.status_code == 200
    assert audit.json()["total"] >= 1


def test_same_faculty_can_teach_different_subjects_in_different_sections(
    client: TestClient, data: dict, admin_headers: dict, faculty_a_headers: dict
) -> None:
    created = _create_assignment(client, admin_headers, data, subject_code="CS503", section="B")
    assert created.status_code == 201, created.text
    assert created.json()["assignment"]["offering_id"] != data["offerings"]["a2"]

    profile = client.get("/api/faculty/me/profile", headers=faculty_a_headers).json()
    sections_by_subject: dict[str, set[str | None]] = {}
    for row in profile["offerings"]:
        sections_by_subject.setdefault(row["subject_code"], set()).add(row["section"])
    assert sections_by_subject["CS501"] == {"A"}
    assert sections_by_subject["CS503"] == {"A", "B"}


def test_different_faculty_can_teach_the_same_subject_in_different_sections(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    faculty_a_headers: dict,
    faculty_b_headers: dict,
) -> None:
    created = _create_assignment(client, admin_headers, data, faculty_key="b", section="B")
    assert created.status_code == 201, created.text
    assignment = created.json()["assignment"]
    assert assignment["faculty_id"] == data["faculty"]["b"]
    assert assignment["section"] == "B"
    assert assignment["offering_id"] != data["offerings"]["a"]

    alpha = client.get("/api/faculty/me/profile", headers=faculty_a_headers).json()
    assert {
        row["section"] for row in alpha["offerings"] if row["subject_code"] == "CS501"
    } == {"A"}

    beta = client.get("/api/faculty/me/profile", headers=faculty_b_headers).json()
    cs501_beta = [row for row in beta["offerings"] if row["subject_code"] == "CS501"]
    assert [(row["offering_id"], row["section"]) for row in cs501_beta] == [
        (assignment["offering_id"], "B")
    ]

    listing = client.get(
        "/api/admin/faculty-selections",
        headers=admin_headers,
        params={"subject_code": "CS501", **SCOPE},
    )
    assert listing.status_code == 200
    pairs = {(row["faculty_id"], row["section"]) for row in listing.json()}
    assert pairs == {
        (data["faculty"]["a"], "A"),
        (data["faculty"]["b"], "B"),
    }


def test_student_dashboard_only_lists_own_section_offerings(
    client: TestClient, data: dict, admin_headers: dict, student_headers: dict
) -> None:
    created = _create_assignment(client, admin_headers, data, section="B")
    section_b_offering = created.json()["assignment"]["offering_id"]

    alpha = _dashboard(client, student_headers)
    assert alpha["student"]["section"] == "A"
    offering_ids = {row["offering_id"] for row in alpha["offerings"]}
    assert section_b_offering not in offering_ids
    assert {row["section"] for row in alpha["offerings"]} == {"A"}

    beta_headers = _create_student(client, admin_headers, data, student_id="4UB26CS003")
    beta = _dashboard(client, beta_headers)
    assert beta["student"]["section"] == "B"
    assert [(row["offering_id"], row["section"]) for row in beta["offerings"]] == [
        (section_b_offering, "B")
    ]

    # A forged section query parameter must never widen or change the scope.
    forged = client.get(
        "/api/students/me/dashboard",
        headers=beta_headers,
        params={"section": "A", "academic_year": YEAR, "semester_number": SEMESTER},
    )
    assert forged.status_code == 200
    forged_body = forged.json()
    assert forged_body["student"]["section"] == "B"
    assert {row["section"] for row in forged_body["offerings"]} == {"B"}
    assert section_b_offering in {
        row["offering_id"] for row in forged_body["offerings"]
    }


def test_cross_section_feedback_is_rejected(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    student_headers: dict,
) -> None:
    created = _create_assignment(client, admin_headers, data, section="B")
    section_b_offering = created.json()["assignment"]["offering_id"]

    own = _submit(client, student_headers, data["offerings"]["a"], data)
    assert own.status_code == 201, own.text

    forged_form = client.get(
        f"/api/students/me/feedback/{section_b_offering}", headers=student_headers
    )
    assert forged_form.status_code == 403
    assert "different section" in forged_form.json()["detail"]

    forged_submit = _submit(client, student_headers, section_b_offering, data)
    assert forged_submit.status_code == 403
    assert "different section" in forged_submit.json()["detail"]

    beta_headers = _create_student(client, admin_headers, data, student_id="4UB26CS003")
    cross_back = _submit(client, beta_headers, data["offerings"]["a"], data)
    assert cross_back.status_code == 403

    allowed = _submit(client, beta_headers, section_b_offering, data)
    assert allowed.status_code == 201, allowed.text


def test_roster_enrollment_is_section_specific(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    created = _create_assignment(client, admin_headers, data, section="B")
    section_b_offering = created.json()["assignment"]["offering_id"]
    beta_headers = _create_student(client, admin_headers, data, student_id="4UB26CS003")
    gamma_headers = _create_student(client, admin_headers, data, student_id="4UB26CS004")

    mismatch = client.post(
        "/api/admin/enrollments",
        headers=admin_headers,
        json={
            "student_id": data["student_id"],
            "subject_code": "CS501",
            **SCOPE,
            "section": "B",
        },
    )
    assert mismatch.status_code == 400
    assert "assigned to section A" in mismatch.json()["detail"]

    # Omitting the section uses the student's own verified section.
    enrolled_beta = client.post(
        "/api/admin/enrollments",
        headers=admin_headers,
        json={"student_id": "4UB26CS003", "subject_code": "CS501", **SCOPE},
    )
    assert enrolled_beta.status_code == 201, enrolled_beta.text
    enrolled_alpha = client.post(
        "/api/admin/enrollments",
        headers=admin_headers,
        json={"student_id": data["student_id"], "subject_code": "CS501", **SCOPE},
    )
    assert enrolled_alpha.status_code == 201, enrolled_alpha.text

    listing_b = client.get(
        "/api/admin/enrollments",
        headers=admin_headers,
        params={"subject_code": "CS501", **SCOPE, "section": "B"},
    )
    assert listing_b.status_code == 200
    assert {row["student_id"] for row in listing_b.json()["items"]} == {"4UB26CS003"}
    assert all(row["section"] == "B" for row in listing_b.json()["items"])

    not_rostered = _submit(client, gamma_headers, section_b_offering, data)
    assert not_rostered.status_code == 403
    assert "verified class roster" in not_rostered.json()["detail"]

    submitted = _submit(client, beta_headers, section_b_offering, data)
    assert submitted.status_code == 201, submitted.text

    completion_b = client.get(
        "/api/faculty/me/completion",
        headers=_faculty_headers(data),
        params={"subject_code": "CS501", **SCOPE, "section": "B"},
    )
    assert completion_b.status_code == 200, completion_b.text
    body_b = completion_b.json()
    assert body_b["section"] == "B"
    assert body_b["eligible_count"] == 1
    assert body_b["submitted_count"] == 1
    assert body_b["pending_count"] == 0

    completion_a = client.get(
        "/api/faculty/me/completion",
        headers=_faculty_headers(data),
        params={"subject_code": "CS501", **SCOPE, "section": "A"},
    )
    assert completion_a.status_code == 200, completion_a.text
    body_a = completion_a.json()
    assert body_a["section"] == "A"
    assert body_a["eligible_count"] == 1
    assert body_a["submitted_count"] == 0
    assert [row["student_id"] for row in body_a["pending_students"]] == [data["student_id"]]

    pending_b = client.get(
        "/api/faculty/me/pending-students",
        headers=_faculty_headers(data),
        params={"subject_code": "CS501", **SCOPE, "section": "B"},
    )
    assert pending_b.status_code == 200
    assert pending_b.json()["pending_students"] == []

    # The section-A pending PDF must contain only the section-A student, never a
    # student from section B. Section B has nobody pending, so its export is a
    # deliberate 409 instead of an empty PDF.
    pdf_a = client.get(
        "/api/reports/faculty/me/pending-students",
        headers=_faculty_headers(data),
        params={"subject_code": "CS501", **SCOPE, "section": "A"},
    )
    assert pdf_a.status_code == 200, pdf_a.text
    pdf_a_text = extract_pdf_text(pdf_a.content)
    assert data["student_id"] in pdf_a_text
    assert "4UB26CS003" not in pdf_a_text
    assert "Section: A" in pdf_a_text

    empty_pdf_b = client.get(
        "/api/reports/faculty/me/pending-students",
        headers=_faculty_headers(data),
        params={"subject_code": "CS501", **SCOPE, "section": "B"},
    )
    assert empty_pdf_b.status_code == 409


def _faculty_headers(data: dict) -> dict:
    from .conftest import bearer

    return bearer(data["faculty"]["a"], "faculty")


def test_completion_csv_and_performance_report_are_section_scoped(
    client: TestClient,
    data: dict,
    admin_headers: dict,
) -> None:
    created = _create_assignment(client, admin_headers, data, section="B")
    section_b_offering = created.json()["assignment"]["offering_id"]
    beta_headers = _create_student(client, admin_headers, data, student_id="4UB26CS003")

    enrolled = client.post(
        "/api/admin/enrollments",
        headers=admin_headers,
        json={"student_id": "4UB26CS003", "subject_code": "CS501", **SCOPE},
    )
    assert enrolled.status_code == 201, enrolled.text
    assert _submit(client, beta_headers, section_b_offering, data).status_code == 201

    csv_b = client.get(
        "/api/reports/faculty/me/completion",
        headers=_faculty_headers(data),
        params={"subject_code": "CS501", **SCOPE, "section": "B", "format": "csv"},
    )
    assert csv_b.status_code == 200, csv_b.text
    assert "-sec-B" in csv_b.headers["content-disposition"]
    csv_body = csv_b.content.decode("utf-8")
    assert "Section" in csv_body
    assert "4UB26CS003" not in csv_body  # the only section-B student already submitted

    pdf_b = client.get(
        "/api/reports/faculty/me/completion",
        headers=_faculty_headers(data),
        params={"subject_code": "CS501", **SCOPE, "section": "B", "format": "pdf"},
    )
    assert pdf_b.status_code == 200, pdf_b.text
    assert "Section: B" in extract_pdf_text(pdf_b.content)

    generated_b = client.post(
        "/api/reports/admin/faculty-performance/generate",
        headers=admin_headers,
        json={"faculty_id": data["faculty"]["a"], **SCOPE, "section": "B"},
    )
    assert generated_b.status_code == 200, generated_b.text
    snapshot_b = generated_b.json()["snapshot"]
    assert snapshot_b["section"] == "B"
    assert snapshot_b["overall"]["response_count"] == 1
    assert {row["subject_code"] for row in snapshot_b["subject_summary"]} == {"CS501"}

    generated_a = client.post(
        "/api/reports/admin/faculty-performance/generate",
        headers=admin_headers,
        json={"faculty_id": data["faculty"]["a"], **SCOPE, "section": "A"},
    )
    assert generated_a.status_code == 200, generated_a.text
    assert generated_a.json()["report_id"] != generated_b.json()["report_id"]
    assert generated_a.json()["snapshot"]["section"] == "A"
    assert generated_a.json()["snapshot"]["overall"]["response_count"] == 0

    status_b = client.get(
        "/api/reports/admin/faculty-performance",
        headers=admin_headers,
        params={**SCOPE, "section": "B"},
    )
    assert status_b.status_code == 200, status_b.text
    rows = status_b.json()["faculty"]
    assert [(row["faculty_id"], row["offering_count"], row["response_count"]) for row in rows] == [
        (data["faculty"]["a"], 1, 1)
    ]
    assert rows[0]["section"] == "B"

    # Asking for all sections must list each faculty member once, not once per
    # generated section report.
    all_sections = client.get(
        "/api/reports/admin/faculty-performance",
        headers=admin_headers,
        params=SCOPE,
    )
    assert all_sections.status_code == 200, all_sections.text
    faculty_ids = [row["faculty_id"] for row in all_sections.json()["faculty"]]
    assert faculty_ids.count(data["faculty"]["a"]) == 1


def test_legacy_null_section_is_never_treated_as_section_a(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    created = _create_assignment(client, admin_headers, data, section="B")
    section_b_offering = created.json()["assignment"]["offering_id"]

    legacy_headers = _create_student(
        client, admin_headers, data, student_id="4UB26CS010", section=None
    )
    legacy = _dashboard(client, legacy_headers)
    assert legacy["student"]["section"] is None
    # Until an administrator classifies the account it stays NULL/unscoped; it is
    # not silently narrowed to section A.
    assert {row["section"] for row in legacy["offerings"]} == {"A", "B"}

    updated = client.patch(
        f"/api/admin/students/4UB26CS010",
        headers=admin_headers,
        json={"name": "Legacy Student", "department_id": data["department_id"], "section": "A"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["section"] == "A"

    reclassified = _dashboard(client, legacy_headers)
    assert reclassified["student"]["section"] == "A"
    assert section_b_offering not in {row["offering_id"] for row in reclassified["offerings"]}
    assert {row["section"] for row in reclassified["offerings"]} == {"A"}


def test_faculty_cannot_read_another_section_or_unassigned_subject(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    faculty_a_headers: dict,
    faculty_b_headers: dict,
) -> None:
    created = _create_assignment(
        client, admin_headers, data, faculty_key="b", subject_code="CS501", section="B"
    )
    assert created.status_code == 201, created.text

    # Faculty A teaches CS501 only to section A. Requesting section B must fail
    # even though the same subject exists for another faculty member.
    for endpoint in (
        "/api/faculty/me/completion",
        "/api/faculty/me/pending-students",
    ):
        cross = client.get(
            endpoint,
            headers=faculty_a_headers,
            params={"subject_code": "CS501", **SCOPE, "section": "B"},
        )
        assert cross.status_code == 404, (endpoint, cross.text)

    # Faculty B teaches CS501 section B and CS502 section A. The other section
    # and any unassigned subject are both out of scope.
    for subject, section in (("CS501", "A"), ("CS502", "B"), ("CS503", "A")):
        denied = client.get(
            "/api/faculty/me/completion",
            headers=faculty_b_headers,
            params={"subject_code": subject, **SCOPE, "section": section},
        )
        assert denied.status_code == 404, (subject, section, denied.text)

    for fmt in ("csv", "pdf"):
        cross_report = client.get(
            "/api/reports/faculty/me/completion",
            headers=faculty_a_headers,
            params={"subject_code": "CS501", **SCOPE, "section": "B", "format": fmt},
        )
        assert cross_report.status_code == 404, (fmt, cross_report.text)

    own = client.get(
        "/api/faculty/me/completion",
        headers=faculty_b_headers,
        params={"subject_code": "CS501", **SCOPE, "section": "B"},
    )
    assert own.status_code == 200, own.text
    assert own.json()["section"] == "B"


def test_admin_can_correct_section_in_place_without_losing_feedback(
    client: TestClient,
    data: dict,
    admin_headers: dict,
) -> None:
    created = _create_assignment(
        client, admin_headers, data, faculty_key="b", subject_code="CS503", section="B"
    )
    assert created.status_code == 201, created.text
    assignment = created.json()["assignment"]
    beta_headers = _create_student(client, admin_headers, data, student_id="4UB26CS003")

    enrolled = client.post(
        "/api/admin/enrollments",
        headers=admin_headers,
        json={"student_id": "4UB26CS003", "subject_code": "CS503", **SCOPE},
    )
    assert enrolled.status_code == 201, enrolled.text
    assert _submit(client, beta_headers, assignment["offering_id"], data).status_code == 201

    corrected = client.patch(
        f"/api/admin/faculty-selections/{assignment['selection_id']}/section",
        headers=admin_headers,
        json={"section": "A"},
    )
    assert corrected.status_code == 200, corrected.text
    corrected_assignment = corrected.json()["assignment"]
    assert corrected_assignment["section"] == "A"
    assert corrected_assignment["offering_id"] == assignment["offering_id"]
    assert corrected_assignment["response_count"] == 1

    audit = client.get(
        "/api/admin/audit-logs",
        headers=admin_headers,
        params={"action": "faculty_selection.section_update"},
    )
    assert audit.status_code == 200
    assert audit.json()["total"] >= 1

    # A second B assignment can be created, but correcting it onto the existing
    # section A must be refused rather than creating a duplicate scope.
    second_b = _create_assignment(
        client, admin_headers, data, faculty_key="b", subject_code="CS503", section="B"
    )
    assert second_b.status_code == 201, second_b.text
    duplicate = client.patch(
        f"/api/admin/faculty-selections/{second_b.json()['assignment']['selection_id']}/section",
        headers=admin_headers,
        json={"section": "A"},
    )
    assert duplicate.status_code == 409


def test_admin_student_edit_preserves_section_when_omitted(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    payload = {"name": "Renamed Student", "department_id": data["department_id"]}
    updated = client.patch(
        f"/api/admin/students/{data['student_id']}",
        headers=admin_headers,
        json=payload,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["section"] == "A"

    changed = client.patch(
        f"/api/admin/students/{data['student_id']}",
        headers=admin_headers,
        json={**payload, "section": "B"},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["section"] == "B"


def test_bulk_enrollment_reports_unknown_and_archived_separately(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    archived = client.patch(
        f"/api/admin/students/{data['second_student_id']}/status",
        headers=admin_headers,
        json={"is_active": False},
    )
    assert archived.status_code == 200, archived.text

    response = client.post(
        "/api/admin/enrollments/bulk",
        headers=admin_headers,
        json={
            "student_ids": [data["student_id"], data["second_student_id"], "4UB26CS999"],
            "subject_code": "CS501",
            **SCOPE,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["added"] == [data["student_id"]]
    assert body["unknown"] == ["4UB26CS999"]
    assert body["inactive"] == [data["second_student_id"]]
    assert body["section_mismatch"] == []
    assert body["skipped_existing"] == 0
