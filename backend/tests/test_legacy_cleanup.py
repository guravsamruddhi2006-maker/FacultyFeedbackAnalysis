"""Administrator-controlled legacy Phase 1 record cleanup workflow.

Legacy rows pseudonymised by Phase 1 can still contain personal fields and
links. They are never deleted automatically: an administrator previews the
remaining fields and dependency counts, exports an audited JSON backup, and
explicitly confirms cleanup including dependency acknowledgement.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

LEGACY_STUDENT_ID = "ANONLEGACY002"
LEGACY_STUDENT_NAME = "Legacy Student Name"
LEGACY_STUDENT_EMAIL = "legacy.student@example.test"
LEGACY_FACULTY_EMAIL = "legacy.faculty@test.local"
LEGACY_FACULTY_NAME = "Legacy Faculty Name"
COMMENT = "A preserved historical comment from a legacy submission."


def _scalar(db, sql: str, params: tuple = ()):
    with db.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return next(iter(row.values())) if row else None


def _insert_legacy_student(db, data: dict, *, open_enrollment: bool = False) -> None:
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO students
                (student_id, name, department_id, password_hash, recovery_email,
                 section, is_active, graduated_at, deidentified_at)
            VALUES (%s, %s, %s, 'legacy-disabled-hash', %s, 'A', FALSE,
                    CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """,
            (
                LEGACY_STUDENT_ID,
                LEGACY_STUDENT_NAME,
                data["department_id"],
                LEGACY_STUDENT_EMAIL,
            ),
        )
        cur.execute(
            """
            INSERT INTO student_enrollments
                (student_id, subject_code, academic_year, semester_number, section)
            VALUES (%s, 'CS501', %s, 5, 'A')
            """,
            (LEGACY_STUDENT_ID, "2026-27" if open_enrollment else "2027-28"),
        )
        cur.execute(
            """
            INSERT INTO password_reset_tokens (student_id, token_hash, expires_at)
            VALUES (%s, %s, CURRENT_TIMESTAMP + INTERVAL '1 day')
            """,
            (LEGACY_STUDENT_ID, "e" * 64),
        )
        cur.execute(
            """
            INSERT INTO feedback (student_id, offering_id, comment)
            VALUES (%s, %s, %s)
            RETURNING feedback_id
            """,
            (LEGACY_STUDENT_ID, data["offerings"]["a"], COMMENT),
        )
        feedback_id = cur.fetchone()["feedback_id"]
        cur.execute(
            """
            INSERT INTO feedback_answer (feedback_id, question_id, rating)
            VALUES (%s, %s, 4)
            """,
            (feedback_id, data["question_ids"][0]),
        )
        cur.execute(
            """
            INSERT INTO audit_logs
                (actor_role, actor_id, action, entity_type, entity_id, details)
            VALUES ('student', %s, 'legacy.row', 'student', %s, %s::jsonb)
            """,
            (
                LEGACY_STUDENT_ID,
                LEGACY_STUDENT_ID,
                json.dumps({"note": f"legacy row for {LEGACY_STUDENT_NAME}"}),
            ),
        )
    db.commit()


def _insert_legacy_faculty(db, data: dict) -> int:
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO faculty
                (name, email, password_hash, department_id, status, departed_at,
                 deidentified_at)
            VALUES (%s, %s, 'legacy-disabled-hash', %s, 'inactive',
                    CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            RETURNING faculty_id
            """,
            (LEGACY_FACULTY_NAME, LEGACY_FACULTY_EMAIL, data["department_id"]),
        )
        faculty_id = cur.fetchone()["faculty_id"]
        cur.execute(
            """
            INSERT INTO course_offerings
                (academic_year, semester_number, subject_code, faculty_id, section)
            VALUES ('2027-28', 5, 'CS501', %s, 'A')
            RETURNING offering_id
            """,
            (faculty_id,),
        )
        offering_id = cur.fetchone()["offering_id"]
        cur.execute(
            """
            INSERT INTO faculty_subject_selections
                (faculty_id, subject_code, academic_year, semester_number, section,
                 is_active)
            VALUES (%s, 'CS501', '2027-28', 5, 'A', FALSE)
            """,
            (faculty_id,),
        )
        cur.execute(
            """
            INSERT INTO subject_requests
                (faculty_id, subject_code, subject_name, semester_number, status,
                 admin_note)
            VALUES (%s, 'CS599', 'Legacy Elective', 5, 'pending', %s)
            """,
            (faculty_id, f"Legacy request from {LEGACY_FACULTY_NAME}"),
        )
        cur.execute(
            """
            INSERT INTO password_reset_tokens (faculty_id, token_hash, expires_at)
            VALUES (%s, %s, CURRENT_TIMESTAMP + INTERVAL '1 day')
            """,
            (faculty_id, "f" * 64),
        )
        cur.execute(
            """
            INSERT INTO feedback (student_id, offering_id, comment)
            VALUES (NULL, %s, %s)
            RETURNING feedback_id
            """,
            (offering_id, COMMENT),
        )
        feedback_id = cur.fetchone()["feedback_id"]
        cur.execute(
            """
            INSERT INTO feedback_answer (feedback_id, question_id, rating)
            VALUES (%s, %s, 4)
            """,
            (feedback_id, data["question_ids"][0]),
        )
        snapshot = {
            "faculty": {
                "faculty_id": faculty_id,
                "name": LEGACY_FACULTY_NAME,
                "email": LEGACY_FACULTY_EMAIL,
                "department_id": data["department_id"],
            },
            "academic_year": "2027-28",
            "semester_number": 5,
            "comments": [
                {
                    "subject_code": "CS501",
                    "comment": COMMENT,
                    "submitted_at": "2026-01-01T00:00:00+00:00",
                }
            ],
        }
        cur.execute(
            """
            INSERT INTO faculty_performance_reports
                (faculty_id, academic_year, semester_number, section, status, snapshot)
            VALUES (%s, '2027-28', 5, 'A', 'generated', %s::jsonb)
            """,
            (faculty_id, json.dumps(snapshot)),
        )
        cur.execute(
            """
            INSERT INTO audit_logs
                (actor_role, actor_id, action, entity_type, entity_id, details)
            VALUES ('faculty', %s, 'legacy.row', 'faculty', %s, %s::jsonb)
            """,
            (
                str(faculty_id),
                str(faculty_id),
                json.dumps({"note": f"legacy row for {LEGACY_FACULTY_NAME}"}),
            ),
        )
    db.commit()
    return faculty_id


def test_legacy_cleanup_preview_reports_remaining_personal_fields_and_dependencies(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    _insert_legacy_student(db, data)
    faculty_id = _insert_legacy_faculty(db, data)

    response = client.get("/api/admin/lifecycle/legacy/preview", headers=admin_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["automatic_deletion"] is False
    assert body["requires_export_before_cleanup"] is True
    assert body["summary"] == {
        "students": 1,
        "faculty": 1,
        "students_ready": 1,
        "faculty_ready": 1,
    }

    student = body["students"][0]
    assert student["student_id"] == LEGACY_STUDENT_ID
    assert student["can_cleanup"] is True
    assert student["required_confirmation"] == LEGACY_STUDENT_ID
    assert student["blockers"] == []
    assert {
        "student_id",
        "name",
        "recovery_email",
        "password_hash",
        "password_reset_tokens",
        "feedback_student_link",
        "student_enrollments",
        "linked_audit_logs",
    } <= set(student["remaining_personal_fields"])
    assert student["dependencies"] == {
        "feedback": 1,
        "answers": 1,
        "enrollments": 1,
        "password_reset_tokens": 1,
        "audit_logs": 1,
    }
    assert "preserved without a student link" in student["preservation_notice"]

    faculty = body["faculty"][0]
    assert faculty["faculty_id"] == faculty_id
    assert faculty["can_cleanup"] is True
    assert faculty["required_confirmation"] == LEGACY_FACULTY_EMAIL
    assert faculty["blockers"] == []
    assert {
        "faculty_id",
        "name",
        "email",
        "password_hash",
        "password_reset_tokens",
        "subject_requests",
        "course_offerings_faculty_link",
        "feedback_link",
        "performance_reports_faculty_link",
        "faculty_subject_selections",
        "linked_audit_logs",
    } <= set(faculty["remaining_personal_fields"])
    assert faculty["dependencies"] == {
        "offerings": 1,
        "feedback": 1,
        "answers": 1,
        "selections": 1,
        "subject_requests": 1,
        "performance_reports": 1,
        "password_reset_tokens": 1,
        "audit_logs": 1,
    }

    # Preview is strictly read-only: every legacy row is still intact.
    assert _scalar(db, "SELECT COUNT(*)::int FROM students WHERE student_id = %s", (LEGACY_STUDENT_ID,)) == 1
    assert _scalar(db, "SELECT COUNT(*)::int FROM faculty WHERE faculty_id = %s", (faculty_id,)) == 1


def test_legacy_exports_contain_recovery_data_without_unrelated_users(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    _insert_legacy_student(db, data)
    faculty_id = _insert_legacy_faculty(db, data)

    student_export = client.get(
        f"/api/admin/lifecycle/students/{LEGACY_STUDENT_ID}/export",
        headers=admin_headers,
    )
    assert student_export.status_code == 200, student_export.text
    student_body = student_export.json()
    assert student_body["export_id"]
    assert student_body["exported_at"]
    assert "Store it securely" in student_body["notice"]
    assert student_body["entity"]["student_id"] == LEGACY_STUDENT_ID
    assert student_body["entity"]["name"] == LEGACY_STUDENT_NAME
    assert student_body["entity"]["recovery_email"] == LEGACY_STUDENT_EMAIL
    assert len(student_body["enrollments"]) == 1
    assert len(student_body["feedback"]) == 1
    assert student_body["feedback"][0]["comment"] == COMMENT
    student_text = json.dumps(student_body)
    # Own record is fully recoverable, but no unrelated account or credential
    # material is included.
    assert data["student_id"] not in student_text
    assert data["second_student_id"] not in student_text
    assert "Test Student" not in student_text
    assert "Second Student" not in student_text
    assert "Faculty Beta" not in student_text
    assert "beta@test.local" not in student_text
    assert "admin@test.local" not in student_text
    assert "Test Administrator" not in student_text
    assert "legacy-disabled-hash" not in student_text
    assert "e" * 64 not in student_text
    assert "student_id" not in student_body["feedback"][0] or (
        student_body["feedback"][0]["student_id"] == LEGACY_STUDENT_ID
    )

    faculty_export = client.get(
        f"/api/admin/lifecycle/faculty/{faculty_id}/export", headers=admin_headers
    )
    assert faculty_export.status_code == 200, faculty_export.text
    faculty_body = faculty_export.json()
    assert faculty_body["export_id"]
    assert faculty_body["exported_at"]
    assert "Store it securely" in faculty_body["notice"]
    assert faculty_body["entity"]["faculty_id"] == faculty_id
    assert faculty_body["entity"]["name"] == LEGACY_FACULTY_NAME
    assert faculty_body["entity"]["email"] == LEGACY_FACULTY_EMAIL
    assert len(faculty_body["selections"]) == 1
    assert len(faculty_body["subject_requests"]) == 1
    assert len(faculty_body["offerings"]) == 1
    assert len(faculty_body["feedback"]) == 1
    assert len(faculty_body["performance_reports"]) == 1
    assert "completion_history" in faculty_body
    faculty_text = json.dumps(faculty_body)
    assert data["student_id"] not in faculty_text
    assert data["second_student_id"] not in faculty_text
    assert "Test Student" not in faculty_text
    assert "Second Student" not in faculty_text
    assert "Faculty Alpha" not in faculty_text
    assert "alpha@test.local" not in faculty_text
    assert "Faculty Beta" not in faculty_text
    assert "beta@test.local" not in faculty_text
    assert "admin@test.local" not in faculty_text
    assert "legacy-disabled-hash" not in faculty_text
    assert "f" * 64 not in faculty_text
    # Faculty feedback is anonymous: no student identifier keys leak through.
    assert all("student_id" not in row for row in faculty_body["feedback"])

    # Exporting does not delete or modify the legacy rows.
    assert _scalar(
        db, "SELECT COUNT(*)::int FROM students WHERE student_id = %s", (LEGACY_STUDENT_ID,)
    ) == 1
    assert _scalar(
        db, "SELECT COUNT(*)::int FROM faculty WHERE faculty_id = %s", (faculty_id,)
    ) == 1


def test_legacy_student_cleanup_requires_export_and_dependency_acknowledgement(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    _insert_legacy_student(db, data)

    # Normal Phase 2 deletion refuses to touch a legacy Phase 1 row.
    normal = client.request(
        "DELETE",
        f"/api/admin/lifecycle/students/{LEGACY_STUDENT_ID}",
        headers=admin_headers,
        json={
            "export_id": "a" * 32,
            "confirmation": LEGACY_STUDENT_ID,
            "reason": "Attempt to delete a legacy row through the Phase 2 path.",
            "acknowledge_history": True,
        },
    )
    assert normal.status_code == 409
    assert "legacy Phase 1" in normal.json()["detail"]

    # Export is the reversible backup path and is audited, even for a legacy row.
    exported = client.get(
        f"/api/admin/lifecycle/students/{LEGACY_STUDENT_ID}/export",
        headers=admin_headers,
    )
    assert exported.status_code == 200, exported.text
    export_body = exported.json()
    assert export_body["entity"]["name"] == LEGACY_STUDENT_NAME
    assert export_body["entity"]["recovery_email"] == LEGACY_STUDENT_EMAIL
    export_id = export_body["export_id"]

    body = {
        "export_id": export_id,
        "confirmation": LEGACY_STUDENT_ID,
        "reason": "Legacy Phase 1 record reviewed and cleaned up.",
        "acknowledge_history": True,
    }

    # Dependency acknowledgement is mandatory.
    missing_ack = client.request(
        "DELETE",
        f"/api/admin/lifecycle/legacy/students/{LEGACY_STUDENT_ID}",
        headers=admin_headers,
        json={**body, "acknowledge_dependencies": False},
    )
    assert missing_ack.status_code == 422

    # A fresh export by the same admin is still required.
    wrong_export = client.request(
        "DELETE",
        f"/api/admin/lifecycle/legacy/students/{LEGACY_STUDENT_ID}",
        headers=admin_headers,
        json={
            **body,
            "export_id": "b" * 32,
            "acknowledge_dependencies": True,
        },
    )
    assert wrong_export.status_code == 409

    # Wrong typed confirmation is refused.
    wrong_confirmation = client.request(
        "DELETE",
        f"/api/admin/lifecycle/legacy/students/{LEGACY_STUDENT_ID}",
        headers=admin_headers,
        json={
            **body,
            "confirmation": "WRONG-USN",
            "acknowledge_dependencies": True,
        },
    )
    assert wrong_confirmation.status_code == 400

    cleaned = client.request(
        "DELETE",
        f"/api/admin/lifecycle/legacy/students/{LEGACY_STUDENT_ID}",
        headers=admin_headers,
        json={**body, "acknowledge_dependencies": True},
    )
    assert cleaned.status_code == 200, cleaned.text
    result = cleaned.json()
    assert result["deleted"] is True
    assert result["legacy_phase1_cleanup"] is True
    assert result["preserved"] == {"feedback": 1, "answers": 1}

    assert _scalar(db, "SELECT COUNT(*)::int FROM students WHERE student_id = %s", (LEGACY_STUDENT_ID,)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM student_enrollments WHERE student_id = %s", (LEGACY_STUDENT_ID,)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM password_reset_tokens WHERE student_id = %s", (LEGACY_STUDENT_ID,)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback WHERE comment = %s AND student_id IS NULL", (COMMENT,)) == 1
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback_answer") == 1

    # Preview no longer lists the cleaned row.
    preview = client.get("/api/admin/lifecycle/legacy/preview", headers=admin_headers)
    assert preview.status_code == 200
    assert preview.json()["students"] == []


def test_legacy_cleanup_is_blocked_while_feedback_period_is_open(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    _insert_legacy_student(db, data, open_enrollment=True)

    preview = client.get("/api/admin/lifecycle/legacy/preview", headers=admin_headers).json()
    student = preview["students"][0]
    assert student["can_cleanup"] is False
    assert {blocker["code"] for blocker in student["blockers"]} == {"open_feedback_period"}
    assert len(student["open_period_enrollments"]) == 1

    export = client.get(
        f"/api/admin/lifecycle/students/{LEGACY_STUDENT_ID}/export",
        headers=admin_headers,
    ).json()
    blocked = client.request(
        "DELETE",
        f"/api/admin/lifecycle/legacy/students/{LEGACY_STUDENT_ID}",
        headers=admin_headers,
        json={
            "export_id": export["export_id"],
            "confirmation": LEGACY_STUDENT_ID,
            "reason": "Attempt to clean up while a feedback period is open.",
            "acknowledge_history": True,
            "acknowledge_dependencies": True,
        },
    )
    assert blocked.status_code == 409
    assert "currently open" in blocked.json()["detail"]
    assert _scalar(db, "SELECT COUNT(*)::int FROM students WHERE student_id = %s", (LEGACY_STUDENT_ID,)) == 1


def test_legacy_faculty_cleanup_preserves_history_under_former_label(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    faculty_id = _insert_legacy_faculty(db, data)

    normal = client.request(
        "DELETE",
        f"/api/admin/lifecycle/faculty/{faculty_id}",
        headers=admin_headers,
        json={
            "export_id": "a" * 32,
            "confirmation": LEGACY_FACULTY_EMAIL,
            "reason": "Attempt to delete a legacy row through the Phase 2 path.",
            "acknowledge_history": True,
        },
    )
    assert normal.status_code == 409
    assert "legacy Phase 1" in normal.json()["detail"]

    exported = client.get(
        f"/api/admin/lifecycle/faculty/{faculty_id}/export", headers=admin_headers
    )
    assert exported.status_code == 200, exported.text
    export_id = exported.json()["export_id"]

    cleaned = client.request(
        "DELETE",
        f"/api/admin/lifecycle/legacy/faculty/{faculty_id}",
        headers=admin_headers,
        json={
            "export_id": export_id,
            "confirmation": LEGACY_FACULTY_EMAIL,
            "reason": "Legacy Phase 1 faculty record reviewed and cleaned up.",
            "acknowledge_history": True,
            "acknowledge_dependencies": True,
        },
    )
    assert cleaned.status_code == 200, cleaned.text
    result = cleaned.json()
    assert result["deleted"] is True
    assert result["legacy_phase1_cleanup"] is True
    assert result["former_faculty_label"] == "Former Faculty Member 001"
    assert result["preserved"]["offerings"] == 1
    assert result["preserved"]["performance_reports"] == 1

    assert _scalar(db, "SELECT COUNT(*)::int FROM faculty WHERE faculty_id = %s", (faculty_id,)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM faculty_subject_selections WHERE faculty_id = %s", (faculty_id,)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM subject_requests WHERE faculty_id = %s", (faculty_id,)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM password_reset_tokens WHERE faculty_id = %s", (faculty_id,)) == 0

    with db.cursor() as cur:
        cur.execute(
            """
            SELECT offering_id, faculty_id, former_faculty_id
            FROM course_offerings WHERE subject_code = 'CS501' AND academic_year = '2027-28'
            """
        )
        offering = cur.fetchone()
        cur.execute(
            """
            SELECT faculty_id, former_faculty_id, snapshot
            FROM faculty_performance_reports
            """
        )
        report = cur.fetchone()
    assert offering["faculty_id"] is None
    assert offering["former_faculty_id"] == result["former_faculty_id"]
    assert report["faculty_id"] is None
    assert report["former_faculty_id"] == result["former_faculty_id"]
    snapshot = report["snapshot"]
    assert snapshot["faculty"] == {
        "name": "Former Faculty Member 001",
        "former_faculty_label": "Former Faculty Member 001",
    }
    for comment in snapshot["comments"]:
        assert "submitted_at" not in comment
    assert LEGACY_FACULTY_NAME not in json.dumps(snapshot)
    assert LEGACY_FACULTY_EMAIL not in json.dumps(snapshot)
    assert COMMENT in json.dumps(snapshot)

    # Identifying audit rows are scrubbed while unrelated deletion audit remains.
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT COUNT(*)::int AS total
            FROM audit_logs
            WHERE actor_role = 'faculty'
               OR entity_type = 'faculty'
               OR details::text ILIKE %s
               OR details::text ILIKE %s
            """,
            (f"%{LEGACY_FACULTY_NAME}%", f"%{LEGACY_FACULTY_EMAIL}%"),
        )
        assert cur.fetchone()["total"] == 0
