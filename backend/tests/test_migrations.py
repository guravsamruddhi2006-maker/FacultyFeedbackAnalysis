"""Migration consistency for 011 ownership constraints, 012 completion history,
013 former-faculty completion ownership and 014 case-insensitive USN uniqueness.

These tests operate on temporary schemas inside the isolated local test
database, never on ``public`` data or any remote database. They verify that:

* fresh installs (``database/schema.sql``) and an existing database upgraded
  through the SQL migration files reach the same schema state,
* each migration is additive, tracked and idempotent,
* invalid legacy ownership rows make 011 fail loudly without silently repairing
  or deleting data,
* pre-existing case-variant USN duplicates make 014 fail loudly without
  rewriting or deleting student rows,
* the runtime migration path in ``app.schema`` applies and tracks 011-014.
"""

from __future__ import annotations

import importlib
import inspect
import logging
import uuid
from typing import Any

import psycopg
import pytest
from psycopg.rows import dict_row

from .conftest import PROJECT_DIR, SCHEMA_FILE, _statements, _test_params

MIGRATIONS_DIR = PROJECT_DIR / "database" / "migrations"
OWNERSHIP_FILE = MIGRATIONS_DIR / "011_ownership_constraints.sql"
COMPLETION_FILE = MIGRATIONS_DIR / "012_completion_history.sql"
COMPLETION_FORMER_FILE = MIGRATIONS_DIR / "013_completion_history_former_faculty.sql"
USN_UNIQUE_FILE = MIGRATIONS_DIR / "014_student_usn_upper_unique.sql"


def _open(schema: str | None = None, *, autocommit: bool = True) -> psycopg.Connection:
    conn = psycopg.connect(
        **_test_params(), autocommit=autocommit, row_factory=dict_row
    )
    if schema:
        with conn.cursor() as cur:
            cur.execute(f'SET search_path TO "{schema}"')
        if not autocommit:
            conn.commit()
    return conn


def _temp_schema_name() -> str:
    return f"migration_test_{uuid.uuid4().hex[:12]}"


def _load_fresh_schema(conn: psycopg.Connection, schema: str) -> None:
    with conn.cursor() as cur:
        cur.execute(f'CREATE SCHEMA "{schema}"')
        cur.execute(f'SET search_path TO "{schema}"')
        for statement in _statements(SCHEMA_FILE.read_text(encoding="utf-8")):
            cur.execute(statement)


def _drop_migration_artifacts(conn: psycopg.Connection) -> None:
    """Turn the fresh schema into a pre-011/012/013/014 legacy schema."""
    with conn.cursor() as cur:
        cur.execute(
            "ALTER TABLE course_offerings "
            "DROP CONSTRAINT IF EXISTS course_offerings_one_owner_check"
        )
        cur.execute(
            "ALTER TABLE faculty_performance_reports "
            "DROP CONSTRAINT IF EXISTS faculty_performance_reports_one_owner_check"
        )
        cur.execute("DROP TABLE IF EXISTS completion_history CASCADE")
        cur.execute("DROP INDEX IF EXISTS uq_students_usn_upper")
        cur.execute("DROP TABLE IF EXISTS schema_migrations CASCADE")


def _apply_file(conn: psycopg.Connection, path) -> None:
    sql = path.read_text(encoding="utf-8")
    with conn.cursor() as cur:
        cur.execute(sql)


def _schema_fingerprint(conn: psycopg.Connection, schema: str) -> dict[str, Any]:
    """Catalog state for the objects owned by migrations 011-014."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT conname, pg_get_constraintdef(oid) AS definition
            FROM pg_constraint
            WHERE conrelid IN (
                'course_offerings'::regclass,
                'faculty_performance_reports'::regclass
            )
              AND conname IN (
                'course_offerings_one_owner_check',
                'faculty_performance_reports_one_owner_check'
            )
            ORDER BY conname
            """
        )
        constraints = [
            (row["conname"], row["definition"]) for row in cur.fetchall()
        ]

        cur.execute(
            """
            SELECT column_name, data_type, character_maximum_length,
                   is_nullable, column_default
            FROM information_schema.columns
            WHERE table_schema = %s AND table_name = 'completion_history'
            ORDER BY ordinal_position
            """,
            (schema,),
        )
        columns = [
            (
                row["column_name"],
                row["data_type"],
                row["character_maximum_length"],
                row["is_nullable"],
                row["column_default"],
            )
            for row in cur.fetchall()
        ]

        cur.execute(
            """
            SELECT indexname, indexdef
            FROM pg_indexes
            WHERE schemaname = %s AND tablename = 'completion_history'
            ORDER BY indexname
            """,
            (schema,),
        )
        indexes = [
            (
                row["indexname"],
                row["indexdef"].replace(f'"{schema}".', "").replace(
                    f"{schema}.", ""
                ),
            )
            for row in cur.fetchall()
        ]

        cur.execute(
            """
            SELECT conname
            FROM pg_constraint
            WHERE conrelid = 'completion_history'::regclass
            ORDER BY conname
            """
        )
        table_constraints = [row["conname"] for row in cur.fetchall()]

        cur.execute(
            """
            SELECT indexname, indexdef
            FROM pg_indexes
            WHERE schemaname = %s
              AND tablename = 'students'
              AND indexname = 'uq_students_usn_upper'
            ORDER BY indexname
            """,
            (schema,),
        )
        student_usn_indexes = [
            (
                row["indexname"],
                row["indexdef"].replace(f'"{schema}".', "").replace(
                    f"{schema}.", ""
                ),
            )
            for row in cur.fetchall()
        ]

    return {
        "constraints": constraints,
        "columns": columns,
        "indexes": indexes,
        "table_constraints": table_constraints,
        "student_usn_indexes": student_usn_indexes,
    }


def _migration_versions(conn: psycopg.Connection) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT to_regclass('schema_migrations') IS NOT NULL AS present"
        )
        if not cur.fetchone()["present"]:
            return []
        cur.execute("SELECT version FROM schema_migrations ORDER BY version")
        return [row["version"] for row in cur.fetchall()]


def _seed_valid_rows(conn: psycopg.Connection) -> dict[str, int]:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO departments (name, code) VALUES ('CSE', 'CSE') RETURNING id"
        )
        department_id = cur.fetchone()["id"]
        cur.execute("INSERT INTO semesters (semester_number) VALUES (5)")
        cur.execute("INSERT INTO academic_years (academic_year) VALUES ('2026-27')")
        cur.execute(
            "INSERT INTO subjects (subject_code, subject_name, semester_number) "
            "VALUES ('CS501', 'Data Structures', 5)"
        )
        cur.execute(
            """
            INSERT INTO faculty (name, email, password_hash, department_id, status)
            VALUES ('Faculty One', 'one@test.local', 'hash', %s, 'approved')
            RETURNING faculty_id
            """,
            (department_id,),
        )
        faculty_id = cur.fetchone()["faculty_id"]
        cur.execute(
            """
            INSERT INTO course_offerings
                (academic_year, semester_number, subject_code, faculty_id, section)
            VALUES ('2026-27', 5, 'CS501', %s, 'A')
            RETURNING offering_id
            """,
            (faculty_id,),
        )
        offering_id = cur.fetchone()["offering_id"]
    return {"faculty_id": faculty_id, "offering_id": offering_id}


def test_sql_migrations_match_fresh_schema_and_are_idempotent() -> None:
    fresh = _temp_schema_name()
    migrated = _temp_schema_name()
    admin = _open()
    try:
        with admin.cursor() as cur:
            cur.execute(f'CREATE SCHEMA "{fresh}"')
            cur.execute(f'CREATE SCHEMA "{migrated}"')

        fresh_conn = _open(fresh)
        migrated_conn = _open(migrated)
        try:
            # Fresh install comes directly from database/schema.sql.
            with fresh_conn.cursor() as cur:
                cur.execute(f'SET search_path TO "{fresh}"')
                for statement in _statements(
                    SCHEMA_FILE.read_text(encoding="utf-8")
                ):
                    cur.execute(statement)

            # Simulate an existing local database created before 011/012.
            with migrated_conn.cursor() as cur:
                cur.execute(f'SET search_path TO "{migrated}"')
                for statement in _statements(
                    SCHEMA_FILE.read_text(encoding="utf-8")
                ):
                    cur.execute(statement)
            _drop_migration_artifacts(migrated_conn)

            _apply_file(migrated_conn, OWNERSHIP_FILE)
            _apply_file(migrated_conn, COMPLETION_FILE)
            _apply_file(migrated_conn, COMPLETION_FORMER_FILE)
            _apply_file(migrated_conn, USN_UNIQUE_FILE)

            assert _schema_fingerprint(fresh_conn, fresh) == _schema_fingerprint(
                migrated_conn, migrated
            )
            assert _migration_versions(migrated_conn) == [
                "011_ownership_constraints",
                "012_completion_history",
                "013_completion_history_former_faculty",
                "014_student_usn_upper_unique",
            ]

            # Re-applying all migrations is a no-op and preserves data.
            data = _seed_valid_rows(migrated_conn)
            with migrated_conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO completion_history
                        (faculty_id, subject_code, academic_year,
                         semester_number, section,
                         archived_eligible_count, archived_submitted_count)
                    VALUES (%s, 'CS501', '2026-27', 5, 'A', 2, 1)
                    """,
                    (data["faculty_id"],),
                )

            before = _schema_fingerprint(migrated_conn, migrated)
            _apply_file(migrated_conn, OWNERSHIP_FILE)
            _apply_file(migrated_conn, COMPLETION_FILE)
            _apply_file(migrated_conn, COMPLETION_FORMER_FILE)
            _apply_file(migrated_conn, USN_UNIQUE_FILE)
            _apply_file(migrated_conn, OWNERSHIP_FILE)
            _apply_file(migrated_conn, COMPLETION_FILE)
            _apply_file(migrated_conn, COMPLETION_FORMER_FILE)
            _apply_file(migrated_conn, USN_UNIQUE_FILE)

            assert _schema_fingerprint(migrated_conn, migrated) == before
            assert _migration_versions(migrated_conn) == [
                "011_ownership_constraints",
                "012_completion_history",
                "013_completion_history_former_faculty",
                "014_student_usn_upper_unique",
            ]
            with migrated_conn.cursor() as cur:
                cur.execute("SELECT COUNT(*)::int AS n FROM course_offerings")
                assert cur.fetchone()["n"] == 1
                cur.execute(
                    "SELECT COUNT(*)::int AS n FROM completion_history "
                    "WHERE archived_eligible_count = 2 AND archived_submitted_count = 1"
                )
                assert cur.fetchone()["n"] == 1
                cur.execute(
                    "SELECT COUNT(*)::int AS n FROM pg_constraint "
                    "WHERE conrelid IN ('course_offerings'::regclass, "
                    "'faculty_performance_reports'::regclass) "
                    "AND conname IN ('course_offerings_one_owner_check', "
                    "'faculty_performance_reports_one_owner_check')"
                )
                assert cur.fetchone()["n"] == 2
        finally:
            fresh_conn.close()
            migrated_conn.close()
    finally:
        with admin.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{fresh}" CASCADE')
            cur.execute(f'DROP SCHEMA IF EXISTS "{migrated}" CASCADE')
        admin.close()


def test_ownership_migration_fails_loudly_and_never_repairs_invalid_legacy_rows() -> None:
    schema = _temp_schema_name()
    admin = _open()
    try:
        with admin.cursor() as cur:
            cur.execute(f'CREATE SCHEMA "{schema}"')
        conn = _open(schema)
        try:
            with conn.cursor() as cur:
                cur.execute(f'SET search_path TO "{schema}"')
                for statement in _statements(
                    SCHEMA_FILE.read_text(encoding="utf-8")
                ):
                    cur.execute(statement)
            _drop_migration_artifacts(conn)

            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO departments (name, code) VALUES ('CSE', 'CSE') RETURNING id"
                )
                department_id = cur.fetchone()["id"]
                cur.execute("INSERT INTO semesters (semester_number) VALUES (5)")
                cur.execute("INSERT INTO academic_years (academic_year) VALUES ('2026-27')")
                cur.execute(
                    "INSERT INTO subjects (subject_code, subject_name, semester_number) "
                    "VALUES ('CS501', 'Data Structures', 5)"
                )
                cur.execute(
                    """
                    INSERT INTO faculty (name, email, password_hash, department_id, status)
                    VALUES ('Faculty One', 'one@test.local', 'hash', %s, 'approved')
                    RETURNING faculty_id
                    """,
                    (department_id,),
                )
                faculty_id = cur.fetchone()["faculty_id"]
                cur.execute(
                    "INSERT INTO former_faculty (label) VALUES ('Former Faculty Member 001') "
                    "RETURNING former_faculty_id"
                )
                former_id = cur.fetchone()["former_faculty_id"]
                # Ownerless offering and double-owned report: both invalid.
                cur.execute(
                    """
                    INSERT INTO course_offerings
                        (academic_year, semester_number, subject_code,
                         faculty_id, former_faculty_id, section)
                    VALUES ('2026-27', 5, 'CS501', NULL, NULL, 'A')
                    RETURNING offering_id
                    """
                )
                offering_id = cur.fetchone()["offering_id"]
                cur.execute(
                    """
                    INSERT INTO faculty_performance_reports
                        (faculty_id, former_faculty_id, academic_year,
                         semester_number, section, snapshot)
                    VALUES (%s, %s, '2026-27', 5, 'A', '{}'::jsonb)
                    RETURNING report_id
                    """,
                    (faculty_id, former_id),
                )
                report_id = cur.fetchone()["report_id"]

            with pytest.raises(psycopg.errors.RaiseException) as excinfo:
                _apply_file(conn, OWNERSHIP_FILE)
            conn.rollback()
            message = str(excinfo.value)
            assert "Cannot add exactly-one-owner constraints" in message
            assert "1 course_offerings and 1 faculty_performance_reports" in message

            # The failed migration is atomic: no constraint, no version row,
            # and the invalid rows remain untouched for an operator to resolve.
            assert _migration_versions(conn) == []
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*)::int AS n FROM pg_constraint "
                    "WHERE conrelid IN ('course_offerings'::regclass, "
                    "'faculty_performance_reports'::regclass) "
                    "AND conname IN ('course_offerings_one_owner_check', "
                    "'faculty_performance_reports_one_owner_check')"
                )
                assert cur.fetchone()["n"] == 0
                cur.execute(
                    "SELECT faculty_id, former_faculty_id FROM course_offerings "
                    "WHERE offering_id = %s",
                    (offering_id,),
                )
                offering = cur.fetchone()
                assert offering == {"faculty_id": None, "former_faculty_id": None}
                cur.execute(
                    "SELECT faculty_id, former_faculty_id FROM faculty_performance_reports "
                    "WHERE report_id = %s",
                    (report_id,),
                )
                report = cur.fetchone()
                assert report == {
                    "faculty_id": faculty_id,
                    "former_faculty_id": former_id,
                }

            # Once the operator explicitly fixes the owners, the migration
            # succeeds and preserves the rows.
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE course_offerings SET faculty_id = %s WHERE offering_id = %s",
                    (faculty_id, offering_id),
                )
                cur.execute(
                    "UPDATE faculty_performance_reports "
                    "SET former_faculty_id = NULL WHERE report_id = %s",
                    (report_id,),
                )
            _apply_file(conn, OWNERSHIP_FILE)
            assert _migration_versions(conn) == ["011_ownership_constraints"]
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*)::int AS n FROM pg_constraint "
                    "WHERE conrelid IN ('course_offerings'::regclass, "
                    "'faculty_performance_reports'::regclass) "
                    "AND conname IN ('course_offerings_one_owner_check', "
                    "'faculty_performance_reports_one_owner_check')"
                )
                assert cur.fetchone()["n"] == 2
                cur.execute(
                    "SELECT COUNT(*)::int AS n FROM course_offerings WHERE offering_id = %s",
                    (offering_id,),
                )
                assert cur.fetchone()["n"] == 1
                cur.execute(
                    "SELECT COUNT(*)::int AS n FROM faculty_performance_reports WHERE report_id = %s",
                    (report_id,),
                )
                assert cur.fetchone()["n"] == 1
        finally:
            conn.close()
    finally:
        with admin.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin.close()


def test_migration_numbering_and_runtime_registration_are_consistent() -> None:
    schema_module = importlib.import_module("app.schema")

    migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    assert [path.name for path in migration_files[-4:]] == [
        "011_ownership_constraints.sql",
        "012_completion_history.sql",
        "013_completion_history_former_faculty.sql",
        "014_student_usn_upper_unique.sql",
    ]
    numbers = [path.name.split("_", 1)[0] for path in migration_files]
    assert len(numbers) == len(set(numbers))
    assert numbers == sorted(numbers)
    assert numbers[-4:] == ["011", "012", "013", "014"]

    assert schema_module._OWNERSHIP_CONSTRAINTS_SUPPORT == "011_ownership_constraints"
    assert schema_module._COMPLETION_HISTORY_SUPPORT == "012_completion_history"
    assert (
        schema_module._COMPLETION_HISTORY_FORMER_SUPPORT
        == "013_completion_history_former_faculty"
    )
    assert schema_module._STUDENT_USN_UNIQUE_SUPPORT == "014_student_usn_upper_unique"
    assert "'011_ownership_constraints'" in schema_module._OWNERSHIP_CONSTRAINTS_SQL
    assert "'012_completion_history'" in schema_module._COMPLETION_HISTORY_SQL
    assert (
        "'013_completion_history_former_faculty'"
        in schema_module._COMPLETION_HISTORY_FORMER_SQL
    )
    assert "'014_student_usn_upper_unique'" in schema_module._STUDENT_USN_UNIQUE_SQL

    for path, version in (
        (OWNERSHIP_FILE, "011_ownership_constraints"),
        (COMPLETION_FILE, "012_completion_history"),
        (COMPLETION_FORMER_FILE, "013_completion_history_former_faculty"),
        (USN_UNIQUE_FILE, "014_student_usn_upper_unique"),
    ):
        sql = path.read_text(encoding="utf-8")
        assert f"VALUES ('{version}')" in sql
        assert "ON CONFLICT (version) DO NOTHING" in sql

    source = inspect.getsource(schema_module.ensure_runtime_schema)
    assert "_migration_applied(conn, _OWNERSHIP_CONSTRAINTS_SUPPORT)" in source
    assert "_migration_applied(conn, _COMPLETION_HISTORY_SUPPORT)" in source
    assert "_migration_applied(conn, _COMPLETION_HISTORY_FORMER_SUPPORT)" in source
    assert "_migration_applied(conn, _STUDENT_USN_UNIQUE_SUPPORT)" in source
    assert "facultyinsight_schema_015" in source


def test_runtime_schema_applies_and_tracks_011_to_014_on_existing_database(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    schema_module = importlib.import_module("app.schema")
    schema = _temp_schema_name()
    admin = _open()
    try:
        with admin.cursor() as cur:
            cur.execute(f'CREATE SCHEMA "{schema}"')

        setup = _open(schema)
        try:
            with setup.cursor() as cur:
                cur.execute(f'SET search_path TO "{schema}"')
                for statement in _statements(
                    SCHEMA_FILE.read_text(encoding="utf-8")
                ):
                    cur.execute(statement)
            _drop_migration_artifacts(setup)
            with setup.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE schema_migrations (
                        version     VARCHAR(80) PRIMARY KEY,
                        applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                for version in (
                    "003_deactivate_backfilled_selections",
                    "004_student_archive_support",
                    "004_student_enrollment_roster",
                    "005_password_recovery",
                    "006_audit_cleanup",
                    "007_faculty_performance_reports",
                    "008_sections",
                    "009_data_lifecycle",
                    "010_permanent_deletion",
                ):
                    cur.execute(
                        "INSERT INTO schema_migrations (version) VALUES (%s)",
                        (version,),
                    )
        finally:
            setup.close()

        def _fake_connect() -> psycopg.Connection:
            return _open(schema, autocommit=False)

        monkeypatch.setattr(schema_module, "connect", _fake_connect)
        monkeypatch.setattr(schema_module, "_schema_ready", False)

        caplog.set_level(logging.ERROR, logger="facultyinsight.schema")
        schema_module.ensure_runtime_schema()

        assert "Could not apply" not in caplog.text
        assert schema_module._schema_ready is True

        check = _open(schema)
        try:
            assert _migration_versions(check) == [
                "003_deactivate_backfilled_selections",
                "004_student_archive_support",
                "004_student_enrollment_roster",
                "005_password_recovery",
                "006_audit_cleanup",
                "007_faculty_performance_reports",
                "008_sections",
                "009_data_lifecycle",
                "010_permanent_deletion",
                "011_ownership_constraints",
                "012_completion_history",
                "013_completion_history_former_faculty",
                "014_student_usn_upper_unique",
            ]
            fingerprint = _schema_fingerprint(check, schema)
            assert [index[0] for index in fingerprint["student_usn_indexes"]] == [
                "uq_students_usn_upper"
            ]
            assert dict(fingerprint["constraints"]) == {
                "course_offerings_one_owner_check": (
                    "CHECK (((faculty_id IS NOT NULL) <> "
                    "(former_faculty_id IS NOT NULL)))"
                ),
                "faculty_performance_reports_one_owner_check": (
                    "CHECK (((faculty_id IS NOT NULL) <> "
                    "(former_faculty_id IS NOT NULL)))"
                ),
            }
            assert [column[0] for column in fingerprint["columns"]] == [
                "history_id",
                "faculty_id",
                "subject_code",
                "academic_year",
                "semester_number",
                "section",
                "archived_eligible_count",
                "archived_submitted_count",
                "created_at",
                "updated_at",
                "former_faculty_id",
            ]
            index_names = [index[0] for index in fingerprint["indexes"]]
            assert "uq_completion_history_scope" in index_names
            assert "uq_completion_history_former_scope" in index_names
            assert "idx_completion_history_faculty" in index_names
            assert "idx_completion_history_former_faculty" in index_names
            assert set(fingerprint["table_constraints"]) >= {
                "completion_history_section_check",
                "completion_history_counts_check",
                "completion_history_one_owner_check",
            }
        finally:
            check.close()
    finally:
        with admin.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin.close()


def test_fresh_schema_enforces_case_insensitive_usn_uniqueness_and_keeps_legacy_rows() -> None:
    schema = _temp_schema_name()
    admin = _open()
    try:
        with admin.cursor() as cur:
            cur.execute(f'CREATE SCHEMA "{schema}"')
        conn = _open(schema)
        try:
            with conn.cursor() as cur:
                cur.execute(f'SET search_path TO "{schema}"')
                for statement in _statements(
                    SCHEMA_FILE.read_text(encoding="utf-8")
                ):
                    cur.execute(statement)
                cur.execute(
                    "INSERT INTO departments (name, code) "
                    "VALUES ('CSE', 'CSE') RETURNING id"
                )
                department_id = cur.fetchone()["id"]
                cur.execute(
                    "INSERT INTO students "
                    "(student_id, name, department_id, password_hash) "
                    "VALUES ('4UB26CS001', 'One Student', %s, 'hash')",
                    (department_id,),
                )
                with pytest.raises(psycopg.errors.UniqueViolation):
                    cur.execute(
                        "INSERT INTO students "
                        "(student_id, name, department_id, password_hash) "
                        "VALUES ('4ub26cs001', 'Case Variant', %s, 'hash')",
                        (department_id,),
                    )

                # Legacy pseudonymised rows remain valid and untouched by the
                # API-only strict USN format check.
                cur.execute(
                    "INSERT INTO students "
                    "(student_id, name, department_id, password_hash) "
                    "VALUES ('ANONLEGACY001', 'Legacy Student', %s, 'hash')",
                    (department_id,),
                )
                cur.execute(
                    "SELECT student_id FROM students ORDER BY student_id"
                )
                assert [row["student_id"] for row in cur.fetchall()] == [
                    "4UB26CS001",
                    "ANONLEGACY001",
                ]
        finally:
            conn.close()
    finally:
        with admin.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin.close()


def test_usn_uniqueness_migration_fails_loudly_on_case_duplicates_and_preserves_rows() -> None:
    schema = _temp_schema_name()
    admin = _open()
    try:
        with admin.cursor() as cur:
            cur.execute(f'CREATE SCHEMA "{schema}"')
        conn = _open(schema)
        try:
            with conn.cursor() as cur:
                cur.execute(f'SET search_path TO "{schema}"')
                for statement in _statements(
                    SCHEMA_FILE.read_text(encoding="utf-8")
                ):
                    cur.execute(statement)
            _drop_migration_artifacts(conn)

            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO departments (name, code) "
                    "VALUES ('CSE', 'CSE') RETURNING id"
                )
                department_id = cur.fetchone()["id"]
                cur.execute(
                    "INSERT INTO students "
                    "(student_id, name, department_id, password_hash) "
                    "VALUES ('4UB26CS001', 'One Student', %s, 'hash'), "
                    "('4ub26cs001', 'Case Variant', %s, 'hash')",
                    (department_id, department_id),
                )

            with pytest.raises(psycopg.errors.RaiseException) as excinfo:
                _apply_file(conn, USN_UNIQUE_FILE)
            conn.rollback()
            message = str(excinfo.value)
            assert "Cannot add case-insensitive student USN uniqueness" in message
            assert "1 duplicate USN groups" in message

            # The failed migration is atomic: no index, no version row and the
            # existing rows are untouched for an operator to resolve.
            assert _migration_versions(conn) == []
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*)::int AS n FROM students"
                )
                assert cur.fetchone()["n"] == 2
                cur.execute(
                    "SELECT COUNT(*)::int AS n FROM pg_indexes "
                    "WHERE schemaname = %s AND tablename = 'students' "
                    "AND indexname = 'uq_students_usn_upper'",
                    (schema,),
                )
                assert cur.fetchone()["n"] == 0

            # Once the operator fixes the duplicate, the migration succeeds,
            # preserves the rows and blocks further case-variant duplicates.
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE students SET student_id = '4UB26CS002' "
                    "WHERE student_id = '4ub26cs001'"
                )
            _apply_file(conn, USN_UNIQUE_FILE)
            assert _migration_versions(conn) == ["014_student_usn_upper_unique"]
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*)::int AS n FROM students")
                assert cur.fetchone()["n"] == 2
                with pytest.raises(psycopg.errors.UniqueViolation):
                    cur.execute(
                        "INSERT INTO students "
                        "(student_id, name, department_id, password_hash) "
                        "VALUES ('4UB26CS001', 'Duplicate', %s, 'hash')",
                        (department_id,),
                    )
                cur.execute(
                    "INSERT INTO students "
                    "(student_id, name, department_id, password_hash) "
                    "VALUES ('ANONLEGACY001', 'Legacy Student', %s, 'hash')",
                    (department_id,),
                )
                cur.execute(
                    "SELECT COUNT(*)::int AS n FROM students "
                    "WHERE student_id = 'ANONLEGACY001'"
                )
                assert cur.fetchone()["n"] == 1
        finally:
            conn.close()
    finally:
        with admin.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin.close()
