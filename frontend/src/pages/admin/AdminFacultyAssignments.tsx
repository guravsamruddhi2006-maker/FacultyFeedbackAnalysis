import { useEffect, useMemo, useState, type FormEvent } from "react";

import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Field,
  LoadingBlock,
  Modal,
  PageHeader,
  Select,
  Table,
  Td,
  Th,
} from "@/components/ui";
import { useToast } from "@/context/ToastContext";
import { useApi } from "@/hooks/useApi";
import { api, ApiError } from "@/lib/api";
import type { FacultyAssignment, FacultyMember, Section, Subject } from "@/lib/types";

interface PageList<T> {
  items: T[];
  total: number;
}

interface AssignmentForm {
  faculty_id: string;
  subject_code: string;
  academic_year: string;
  semester_number: string;
  section: string;
}

const emptyForm: AssignmentForm = {
  faculty_id: "",
  subject_code: "",
  academic_year: "",
  semester_number: "",
  section: "",
};

function sectionText(section: Section | null) {
  return section ? `Section ${section}` : "Not assigned";
}

function subjectSemester(subjects: Subject[], code: string): string {
  const subject = subjects.find((item) => item.subject_code === code);
  return subject ? String(subject.semester_number) : "";
}

/**
 * Administrator management of faculty/subject/section assignments.
 *
 * A section belongs to each assignment, not to a faculty account, so the same
 * faculty member can teach the same subject to both sections or different
 * subjects in different sections. Duplicates and history-breaking edits are
 * rejected by the API; this page only surfaces those errors.
 */
export function AdminFacultyAssignments() {
  const { notify } = useToast();
  const faculty = useApi<PageList<FacultyMember>>("/admin/faculty?page_size=100");
  const subjects = useApi<Subject[]>("/catalog/subjects");
  const years = useApi<Array<{ academic_year: string }>>("/catalog/academic-years");
  const semesters = useApi<Array<{ semester_number: number }>>("/catalog/semesters");

  const [form, setForm] = useState<AssignmentForm>(emptyForm);
  const [saving, setSaving] = useState(false);
  const [filterFaculty, setFilterFaculty] = useState("");
  const [filterSection, setFilterSection] = useState("");
  const [editing, setEditing] = useState<FacultyAssignment | null>(null);
  const [editForm, setEditForm] = useState<AssignmentForm>(emptyForm);
  const [editSaving, setEditSaving] = useState(false);
  const [correcting, setCorrecting] = useState<FacultyAssignment | null>(null);
  const [correctSection, setCorrectSection] = useState("");
  const [correctSaving, setCorrectSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);

  const facultyOptions = faculty.data?.items ?? [];
  const yearOptions = [...(years.data ?? [])].sort((a, b) => a.academic_year.localeCompare(b.academic_year));
  const semesterOptions = (
    semesters.data?.length
      ? semesters.data.map((item) => item.semester_number)
      : Array.from({ length: 8 }, (_, index) => index + 1)
  ).sort((a, b) => a - b);

  useEffect(() => {
    if (!form.academic_year && years.data?.length) {
      const preferred = years.data.find((year) => year.academic_year === "2026-27") ?? years.data[0];
      setForm((current) => ({ ...current, academic_year: preferred.academic_year }));
    }
  }, [form.academic_year, years.data]);

  const query = useMemo(() => {
    const params = new URLSearchParams();
    if (filterFaculty) params.set("faculty_id", filterFaculty);
    if (filterSection) params.set("section", filterSection);
    const value = params.toString();
    return `/admin/faculty-selections${value ? `?${value}` : ""}`;
  }, [filterFaculty, filterSection]);
  const assignments = useApi<FacultyAssignment[]>(query);

  const chooseSubject = (code: string, current: AssignmentForm, update: (next: AssignmentForm) => void) => {
    update({
      ...current,
      subject_code: code,
      semester_number: subjectSemester(subjects.data ?? [], code) || current.semester_number,
    });
  };

  const create = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!form.faculty_id || !form.subject_code || !form.academic_year || !form.semester_number) {
      notify("Choose faculty, subject, academic year and semester.", "error");
      return;
    }
    if (!form.section) {
      notify("Select section A or B. Every assignment needs a section.", "error");
      return;
    }
    setSaving(true);
    try {
      const result = await api<{ message: string }>("/admin/faculty-selections", {
        method: "POST",
        body: {
          faculty_id: Number(form.faculty_id),
          subject_code: form.subject_code,
          academic_year: form.academic_year,
          semester_number: Number(form.semester_number),
          section: form.section,
        },
      });
      notify(result.message, "success");
      setForm((current) => ({ ...current, subject_code: "", semester_number: "", section: "" }));
      assignments.reload();
    } catch (error) {
      notify(error instanceof ApiError ? error.message : "The assignment could not be created.", "error");
    } finally {
      setSaving(false);
    }
  };

  const openEdit = (assignment: FacultyAssignment) => {
    setEditing(assignment);
    setEditForm({
      faculty_id: String(assignment.faculty_id),
      subject_code: assignment.subject_code,
      academic_year: assignment.academic_year,
      semester_number: String(assignment.semester_number),
      section: assignment.section ?? "",
    });
  };

  const saveEdit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!editing) return;
    if (!editForm.section) {
      notify("Select section A or B. Every assignment needs a section.", "error");
      return;
    }
    setEditSaving(true);
    try {
      const result = await api<{ message: string }>(`/admin/faculty-selections/${editing.selection_id}`, {
        method: "PATCH",
        body: {
          subject_code: editForm.subject_code,
          academic_year: editForm.academic_year,
          semester_number: Number(editForm.semester_number),
          section: editForm.section,
        },
      });
      notify(result.message, "success");
      setEditing(null);
      assignments.reload();
    } catch (error) {
      notify(error instanceof ApiError ? error.message : "The assignment could not be updated.", "error");
    } finally {
      setEditSaving(false);
    }
  };

  const openCorrect = (assignment: FacultyAssignment) => {
    setCorrecting(assignment);
    setCorrectSection(assignment.section ?? "");
  };

  const saveCorrect = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!correcting) return;
    if (!correctSection) {
      notify("Select section A or B.", "error");
      return;
    }
    setCorrectSaving(true);
    try {
      const result = await api<{ message: string }>(
        `/admin/faculty-selections/${correcting.selection_id}/section`,
        { method: "PATCH", body: { section: correctSection } },
      );
      notify(result.message, "success");
      setCorrecting(null);
      assignments.reload();
    } catch (error) {
      notify(error instanceof ApiError ? error.message : "The section could not be corrected.", "error");
    } finally {
      setCorrectSaving(false);
    }
  };

  const remove = async (assignment: FacultyAssignment) => {
    if (
      !window.confirm(
        `Remove ${assignment.subject_code} (${sectionText(assignment.section)}) for ${assignment.faculty_name}? ` +
          "The assignment is deactivated and any existing feedback is preserved.",
      )
    ) {
      return;
    }
    setBusyId(assignment.selection_id);
    try {
      const result = await api<{ message: string }>(`/admin/faculty-selections/${assignment.selection_id}`, {
        method: "DELETE",
      });
      notify(result.message, "success");
      assignments.reload();
    } catch (error) {
      notify(error instanceof ApiError ? error.message : "The assignment could not be removed.", "error");
    } finally {
      setBusyId(null);
    }
  };

  const legacyCount = (assignments.data ?? []).filter((item) => !item.section).length;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Faculty assignments"
        description="Assign each faculty member to a subject, academic year, semester and section. A section belongs to the assignment, not the faculty account."
      />

      {[faculty, subjects, years, semesters].map((resource) =>
        resource.error ? <Alert variant="error" key={resource.error}>{resource.error}</Alert> : null,
      )}
      {assignments.error ? <Alert variant="error">{assignments.error}</Alert> : null}

      {legacyCount ? (
        <Alert variant="warning" title="Legacy assignments need a section">
          {legacyCount} assignment{legacyCount === 1 ? "" : "s"}{" "}
          {legacyCount === 1 ? "has" : "have"} no section. Students only see sectioned
          offerings, so verify these and set section A or B. Existing feedback is preserved.
        </Alert>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Assign a subject</CardTitle>
          <p className="text-sm text-slate-500">
            The same faculty member can be assigned the same subject in both sections, or different
            subjects in different sections.
          </p>
        </CardHeader>
        <CardContent>
          <form className="space-y-4" onSubmit={create}>
            <div className="grid gap-4 md:grid-cols-2">
              <Field label="Faculty" htmlFor="assignment-faculty">
                <Select
                  id="assignment-faculty"
                  value={form.faculty_id}
                  required
                  onChange={(event) => setForm({ ...form, faculty_id: event.target.value })}
                >
                  <option value="">Select faculty</option>
                  {facultyOptions.map((member) => (
                    <option key={member.faculty_id} value={member.faculty_id}>
                      {member.name} · {member.email}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Subject" htmlFor="assignment-subject">
                <Select
                  id="assignment-subject"
                  value={form.subject_code}
                  required
                  onChange={(event) => chooseSubject(event.target.value, form, setForm)}
                >
                  <option value="">Select subject</option>
                  {(subjects.data ?? []).map((subject) => (
                    <option key={subject.subject_code} value={subject.subject_code}>
                      {subject.subject_code} · {subject.subject_name} (Sem {subject.semester_number})
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Academic year" htmlFor="assignment-year">
                <Select
                  id="assignment-year"
                  value={form.academic_year}
                  required
                  onChange={(event) => setForm({ ...form, academic_year: event.target.value })}
                >
                  <option value="">Select year</option>
                  {yearOptions.map((year) => (
                    <option key={year.academic_year} value={year.academic_year}>
                      {year.academic_year}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Semester" htmlFor="assignment-semester">
                <Select
                  id="assignment-semester"
                  value={form.semester_number}
                  required
                  onChange={(event) => setForm({ ...form, semester_number: event.target.value })}
                >
                  <option value="">Select semester</option>
                  {semesterOptions.map((semester) => (
                    <option key={semester} value={semester}>
                      Semester {semester}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Section" htmlFor="assignment-section" hint="Required. A and B are separate assignments.">
                <Select
                  id="assignment-section"
                  value={form.section}
                  required
                  onChange={(event) => setForm({ ...form, section: event.target.value })}
                >
                  <option value="">Select section</option>
                  <option value="A">Section A</option>
                  <option value="B">Section B</option>
                </Select>
              </Field>
            </div>
            <Button type="submit" loading={saving}>Create assignment</Button>
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <CardTitle>Active assignments</CardTitle>
              <p className="mt-1 text-sm text-slate-500">
                {assignments.data?.length ?? 0} active assignment
                {(assignments.data?.length ?? 0) === 1 ? "" : "s"}.
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Select
                aria-label="Filter assignments by faculty"
                value={filterFaculty}
                onChange={(event) => setFilterFaculty(event.target.value)}
                className="min-w-[180px]"
              >
                <option value="">All faculty</option>
                {facultyOptions.map((member) => (
                  <option key={member.faculty_id} value={member.faculty_id}>
                    {member.name}
                  </option>
                ))}
              </Select>
              <Select
                aria-label="Filter assignments by section"
                value={filterSection}
                onChange={(event) => setFilterSection(event.target.value)}
                className="min-w-[140px]"
              >
                <option value="">All sections</option>
                <option value="A">Section A</option>
                <option value="B">Section B</option>
              </Select>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          {assignments.loading && !assignments.data ? (
            <LoadingBlock label="Loading faculty assignments…" />
          ) : assignments.data?.length ? (
            <Table>
              <thead>
                <tr>
                  <Th>Faculty</Th>
                  <Th>Subject</Th>
                  <Th>Academic year</Th>
                  <Th>Semester</Th>
                  <Th>Section</Th>
                  <Th>Source</Th>
                  <Th>Responses</Th>
                  <Th className="text-right">Actions</Th>
                </tr>
              </thead>
              <tbody>
                {assignments.data.map((assignment) => (
                  <tr key={assignment.selection_id}>
                    <Td>
                      <p className="font-medium text-slate-900">{assignment.faculty_name}</p>
                      <p className="text-xs text-slate-500">{assignment.faculty_email}</p>
                    </Td>
                    <Td>
                      <p className="font-medium text-slate-900">{assignment.subject_code}</p>
                      <p className="text-xs text-slate-500">{assignment.subject_name}</p>
                    </Td>
                    <Td>{assignment.academic_year}</Td>
                    <Td>{assignment.semester_number}</Td>
                    <Td>
                      <Badge variant={assignment.section ? "info" : "warning"}>
                        {sectionText(assignment.section)}
                      </Badge>
                    </Td>
                    <Td className="text-xs text-slate-500">{assignment.origin}</Td>
                    <Td>{assignment.response_count}</Td>
                    <Td className="text-right">
                      <div className="flex flex-wrap justify-end gap-2">
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => openEdit(assignment)}
                        >
                          Edit
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => openCorrect(assignment)}
                        >
                          Set section
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          loading={busyId === assignment.selection_id}
                          onClick={() => void remove(assignment)}
                        >
                          Remove
                        </Button>
                      </div>
                    </Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          ) : (
            <EmptyState
              title="No faculty assignments"
              description="Create an assignment above so students in the matching section can see the subject."
            />
          )}
        </CardContent>
      </Card>

      <Modal
        open={Boolean(editing)}
        title="Edit faculty assignment"
        description="Changing the subject, year, semester or section moves the offering. Assignments with feedback keep their history and must be corrected with Set section instead."
        onClose={() => setEditing(null)}
      >
        <form className="space-y-4" onSubmit={saveEdit}>
          <Field label="Subject" htmlFor="edit-assignment-subject">
            <Select
              id="edit-assignment-subject"
              value={editForm.subject_code}
              required
              onChange={(event) => chooseSubject(event.target.value, editForm, setEditForm)}
            >
              <option value="">Select subject</option>
              {(subjects.data ?? []).map((subject) => (
                <option key={subject.subject_code} value={subject.subject_code}>
                  {subject.subject_code} · {subject.subject_name} (Sem {subject.semester_number})
                </option>
              ))}
            </Select>
          </Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Academic year" htmlFor="edit-assignment-year">
              <Select
                id="edit-assignment-year"
                value={editForm.academic_year}
                required
                onChange={(event) => setEditForm({ ...editForm, academic_year: event.target.value })}
              >
                <option value="">Select year</option>
                {yearOptions.map((year) => (
                  <option key={year.academic_year} value={year.academic_year}>
                    {year.academic_year}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Semester" htmlFor="edit-assignment-semester">
              <Select
                id="edit-assignment-semester"
                value={editForm.semester_number}
                required
                onChange={(event) => setEditForm({ ...editForm, semester_number: event.target.value })}
              >
                <option value="">Select semester</option>
                {semesterOptions.map((semester) => (
                  <option key={semester} value={semester}>
                    Semester {semester}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
          <Field label="Section" htmlFor="edit-assignment-section">
            <Select
              id="edit-assignment-section"
              value={editForm.section}
              required
              onChange={(event) => setEditForm({ ...editForm, section: event.target.value })}
            >
              <option value="">Select section</option>
              <option value="A">Section A</option>
              <option value="B">Section B</option>
            </Select>
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setEditing(null)}>Cancel</Button>
            <Button type="submit" loading={editSaving}>Save changes</Button>
          </div>
        </form>
      </Modal>

      <Modal
        open={Boolean(correcting)}
        title="Set or correct section"
        description="This updates the existing offering in place, so every feedback record keeps pointing at the same offering and remains anonymous."
        onClose={() => setCorrecting(null)}
      >
        <form className="space-y-4" onSubmit={saveCorrect}>
          <p className="text-sm text-slate-600">
            {correcting
              ? `${correcting.faculty_name} · ${correcting.subject_code} · ${correcting.academic_year} · Semester ${correcting.semester_number}`
              : ""}
          </p>
          <Field label="Section" htmlFor="correct-section">
            <Select
              id="correct-section"
              value={correctSection}
              required
              onChange={(event) => setCorrectSection(event.target.value)}
            >
              <option value="">Select section</option>
              <option value="A">Section A</option>
              <option value="B">Section B</option>
            </Select>
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setCorrecting(null)}>Cancel</Button>
            <Button type="submit" loading={correctSaving}>Save section</Button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
