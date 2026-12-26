import { useEffect, useMemo, useState } from "react";

import {
  Alert,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Label,
  LoadingBlock,
  Select,
  Table,
  Td,
  Th,
} from "@/components/ui";
import { useToast } from "@/context/ToastContext";
import { useApi } from "@/hooks/useApi";
import { ApiError, downloadReport } from "@/lib/api";
import type { FacultySelection } from "@/lib/types";

interface PendingStudent {
  name: string;
  student_id: string;
}

interface PendingStudentsResponse {
  subject_code: string;
  subject_name: string;
  academic_year: string;
  semester_number: number;
  section: string | null;
  roster_available: boolean;
  eligible_count: number;
  pending_count: number;
  pending_students: PendingStudent[];
}

function selectionKey(selection: FacultySelection) {
  return `${selection.subject_code}|${selection.academic_year}|${selection.semester_number}|${selection.section ?? ""}`;
}

/**
 * Subject-wise list of registered students who have not submitted feedback.
 *
 * The backend recalculates the list on every request, so a student disappears
 * as soon as their feedback is recorded. Only students on the verified roster
 * for the selected subject, academic year and semester are ever returned.
 */
export function PendingStudentFeedbackCard() {
  const { notify } = useToast();
  const selections = useApi<FacultySelection[]>("/faculty/me/selections");
  const [selectedKey, setSelectedKey] = useState("");
  const [downloading, setDownloading] = useState(false);

  const activeSelections = useMemo(
    () => (selections.data ?? []).filter((item) => item.is_active),
    [selections.data],
  );

  useEffect(() => {
    if (!activeSelections.length) {
      if (selectedKey) setSelectedKey("");
      return;
    }
    if (activeSelections.some((item) => selectionKey(item) === selectedKey)) return;
    setSelectedKey(selectionKey(activeSelections[0]));
  }, [activeSelections, selectedKey]);

  const selected =
    activeSelections.find((item) => selectionKey(item) === selectedKey) ?? null;

  const query = useMemo(() => {
    if (!selected) return null;
    const params = new URLSearchParams({
      subject_code: selected.subject_code,
      academic_year: selected.academic_year,
      semester_number: String(selected.semester_number),
    });
    if (selected.section) params.set("section", selected.section);
    return `/faculty/me/pending-students?${params.toString()}`;
  }, [selected]);

  const pending = useApi<PendingStudentsResponse>(query);
  const data = pending.data;
  const hasPendingStudents = Boolean(data && data.pending_students.length > 0);
  const canDownload = Boolean(data?.roster_available && hasPendingStudents);

  const downloadPdf = async () => {
    if (!selected || !canDownload) return;
    setDownloading(true);
    try {
      const params = new URLSearchParams({
        subject_code: selected.subject_code,
        academic_year: selected.academic_year,
        semester_number: String(selected.semester_number),
      });
      if (selected.section) params.set("section", selected.section);
      await downloadReport(
        `/reports/faculty/me/pending-students?${params.toString()}`,
        "pdf",
        `pending-students-${selected.subject_code}-${selected.academic_year}-sem-${selected.semester_number}${
          selected.section ? `-sec-${selected.section}` : ""
        }.pdf`,
      );
      notify("Pending student report downloaded.", "success");
    } catch (error) {
      notify(
        error instanceof ApiError
          ? error.message
          : "The pending student report could not be downloaded.",
        "error",
      );
    } finally {
      setDownloading(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Pending Student Feedback</CardTitle>
        <p className="text-sm text-slate-500">
          See which registered students still need to submit feedback for one of your subjects.
        </p>
      </CardHeader>
      <CardContent className="space-y-4">
        {selections.error ? <Alert variant="error">{selections.error}</Alert> : null}

        {selections.loading && !selections.data ? (
          <LoadingBlock label="Loading your subjects…" />
        ) : activeSelections.length ? (
          <>
            <div className="max-w-xl space-y-1">
              <Label htmlFor="pending-subject">Subject</Label>
              <Select
                id="pending-subject"
                value={selectedKey}
                onChange={(event) => setSelectedKey(event.target.value)}
              >
                {activeSelections.map((item) => (
                  <option key={selectionKey(item)} value={selectionKey(item)}>
                    {item.subject_code} · {item.subject_name} · {item.academic_year} · Semester{" "}
                    {item.semester_number}
                    {item.section ? ` · Section ${item.section}` : " · Section not assigned"}
                  </option>
                ))}
              </Select>
            </div>

            {pending.error ? <Alert variant="error">{pending.error}</Alert> : null}

            {pending.loading && !data ? (
              <LoadingBlock label="Checking pending students…" />
            ) : data ? (
              <>
                <h3 className="text-base font-semibold text-slate-900">
                  Students Who Have Not Submitted Feedback
                  {data.section ? ` · Section ${data.section}` : ""}
                </h3>

                {!data.roster_available ? (
                  <EmptyState
                    title="No verified roster is available"
                    description="An administrator must add the enrolled students for this subject before pending students can be listed."
                  />
                ) : data.pending_students.length ? (
                  <>
                    <div className="flex justify-end">
                      <Button
                        size="sm"
                        variant="outline"
                        loading={downloading}
                        onClick={() => void downloadPdf()}
                      >
                        Download PDF
                      </Button>
                    </div>
                    <Table>
                      <thead>
                        <tr>
                          <Th>Student Name</Th>
                          <Th>Student ID</Th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.pending_students.map((student) => (
                          <tr key={student.student_id}>
                            <Td className="font-medium text-slate-900">{student.name}</Td>
                            <Td>{student.student_id}</Td>
                          </tr>
                        ))}
                      </tbody>
                    </Table>
                  </>
                ) : (
                  <EmptyState title="All registered students have submitted their feedback for this subject." />
                )}
              </>
            ) : null}
          </>
        ) : (
          <EmptyState
            title="No subjects assigned"
            description="Add a subject under My subjects and set the academic year and semester. Pending students will then appear here."
          />
        )}
      </CardContent>
    </Card>
  );
}
