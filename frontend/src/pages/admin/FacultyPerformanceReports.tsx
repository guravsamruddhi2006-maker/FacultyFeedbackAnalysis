import { useState } from "react";

import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  EmptyState,
  LoadingBlock,
  PageHeader,
  Select,
  StatCard,
  Table,
  Td,
  Th,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import { useToast } from "@/context/ToastContext";
import { api, ApiError, downloadReport } from "@/lib/api";

type ReportStatus = "pending" | "generated" | "sent";

interface StatusFaculty {
  faculty_id: number | null;
  former_faculty_id: number | null;
  is_former: boolean;
  name: string;
  email: string | null;
  department_name: string;
  offering_count: number;
  response_count: number;
  report_id: number | null;
  section: string | null;
  status: ReportStatus;
  generated_at: string | null;
  sent_at: string | null;
}

interface StatusResponse {
  academic_year: string;
  semester_number: number;
  section: string | null;
  counts: { total: number; pending: number; generated: number; sent: number };
  faculty: StatusFaculty[];
}

interface ReportSnapshot {
  faculty: {
    faculty_id?: number | null;
    former_faculty_id?: number | null;
    former_faculty_label?: string;
    name: string;
    email?: string | null;
    department?: string | null;
  };
  academic_year: string;
  semester_number: number;
  section?: string | null;
  generated_at: string;
  overall: { average_rating: number; response_count: number };
  subject_summary: Array<{
    subject_code: string;
    subject_name: string;
    academic_year?: string;
    semester_number?: number;
    section?: string | null;
    average_rating: number;
    response_count: number;
  }>;
  question_stats: Array<{
    question_text: string;
    average_rating: number;
    response_count: number;
  }>;
  rating_distribution: Array<{
    rating: number;
    label: string;
    count: number;
    percentage: number;
  }>;
  strengths: Array<{ title: string; evidence: string }>;
  improvement_areas: Array<{ title: string; evidence: string; recommendation?: string }>;
  recommendations: Array<{
    area: string;
    average_rating: number;
    response_count: number;
    recommendation: string;
  }>;
  sentiment: {
    summary: {
      total_comments: number;
      positive: number;
      neutral: number;
      negative: number;
      method?: string;
      limitations?: string;
    };
    topics: Array<{
      topic: string;
      mentions: number;
      positive: number;
      neutral: number;
      negative: number;
    }>;
  };
  comments: Array<{
    subject_code: string;
    subject_name: string;
    comment: string;
    sentiment: string;
    submitted_at?: string | null;
  }>;
  privacy_notice: string;
}

interface ReportDetail {
  report_id: number;
  faculty_id: number | null;
  former_faculty_id?: number | null;
  is_former?: boolean;
  academic_year: string;
  semester_number: number;
  section?: string | null;
  status: ReportStatus;
  generated_at: string | null;
  sent_at: string | null;
  overall: { average_rating: number; response_count: number } | null;
  subject_count: number;
  snapshot: ReportSnapshot;
}

const statusVariant: Record<ReportStatus, "outline" | "warning" | "success"> = {
  pending: "outline",
  generated: "warning",
  sent: "success",
};

const statusLabel: Record<ReportStatus, string> = {
  pending: "Pending",
  generated: "Generated",
  sent: "Sent",
};

function formatDate(value: string | null) {
  if (!value) return "—";
  return new Date(value).toLocaleString();
}

function rowKey(item: StatusFaculty) {
  return item.faculty_id != null
    ? `faculty-${item.faculty_id}`
    : `former-${item.former_faculty_id ?? item.name}`;
}

function uniqueSubjectCount(rows: ReportSnapshot["subject_summary"]) {
  return new Set(rows.map((row) => row.subject_code).filter(Boolean)).size;
}

function subjectSectionLabel(
  row: ReportSnapshot["subject_summary"][number],
  reportSection: string | null | undefined,
) {
  const section = row.section ?? reportSection;
  return section ? `Section ${section}` : "All sections";
}

function ReportPreview({
  report,
  sending,
  onClose,
  onSend,
  onDownload,
}: {
  report: ReportDetail;
  sending: boolean;
  onClose: () => void;
  onSend: () => void;
  onDownload: () => void;
}) {
  const snapshot = report.snapshot;
  const sentiment = snapshot.sentiment.summary;
  const isFormer = Boolean(report.is_former || report.faculty_id == null);
  const facultyLabel = snapshot.faculty.former_faculty_label ?? snapshot.faculty.name;

  return (
    <Card>
      <CardContent className="space-y-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wide text-primary">Report preview</p>
            <h2 className="mt-1 text-lg font-semibold text-slate-900">{facultyLabel}</h2>
            {isFormer ? <Badge variant="outline">Former faculty · original account deleted</Badge> : null}
            {isFormer ? (
              <p className="mt-1 text-xs text-slate-500">
                Historical report for a former faculty member. It cannot be sent because the original
                account was permanently deleted.
              </p>
            ) : null}
            <p className="text-sm text-slate-500">
              {[
                snapshot.faculty.department,
                snapshot.academic_year,
                `Semester ${snapshot.semester_number}`,
                snapshot.section ? `Section ${snapshot.section}` : "All sections",
              ]
                .filter(Boolean)
                .join(" · ")}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant={statusVariant[report.status]}>{statusLabel[report.status]}</Badge>
            <Button size="sm" variant="outline" onClick={onDownload}>Download PDF</Button>
            {report.status === "generated" && !isFormer ? (
              <Button size="sm" loading={sending} onClick={onSend}>Send to faculty</Button>
            ) : null}
            <Button size="sm" variant="ghost" onClick={onClose}>Close</Button>
          </div>
        </div>

        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <StatCard
            label="Overall average"
            value={snapshot.overall.response_count ? `${snapshot.overall.average_rating.toFixed(2)} / 5` : "—"}
          />
          <StatCard label="Responses" value={snapshot.overall.response_count} />
          <StatCard label="Subjects" value={uniqueSubjectCount(snapshot.subject_summary)} />
          <StatCard label="Comments" value={sentiment.total_comments} />
        </div>

        <div className="grid gap-6 xl:grid-cols-2">
          <div>
            <h3 className="mb-2 text-sm font-semibold text-slate-900">Subject performance</h3>
            {snapshot.subject_summary.length ? (
              <Table>
                <thead><tr><Th>Subject</Th><Th>Section</Th><Th>Average</Th><Th>Responses</Th></tr></thead>
                <tbody>
                  {snapshot.subject_summary.map((row) => (
                    <tr
                      key={`${row.academic_year ?? snapshot.academic_year}-${
                        row.semester_number ?? snapshot.semester_number
                      }-${row.subject_code}-${row.section ?? "all"}`}
                    >
                      <Td>{row.subject_code} · {row.subject_name}</Td>
                      <Td>{subjectSectionLabel(row, snapshot.section)}</Td>
                      <Td>{row.response_count ? row.average_rating.toFixed(2) : "—"}</Td>
                      <Td>{row.response_count}</Td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            ) : <EmptyState title="No subjects recorded" />}
          </div>

          <div>
            <h3 className="mb-2 text-sm font-semibold text-slate-900">Question-wise ratings</h3>
            {snapshot.question_stats.length ? (
              <Table>
                <thead><tr><Th>Question</Th><Th>Average</Th><Th>Ratings</Th></tr></thead>
                <tbody>
                  {snapshot.question_stats.map((row) => (
                    <tr key={row.question_text}>
                      <Td className="whitespace-normal">{row.question_text}</Td>
                      <Td>{row.response_count ? row.average_rating.toFixed(2) : "—"}</Td>
                      <Td>{row.response_count}</Td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            ) : <EmptyState title="No question ratings" />}
          </div>
        </div>

        <div className="grid gap-6 xl:grid-cols-2">
          <div>
            <h3 className="mb-2 text-sm font-semibold text-slate-900">Strengths</h3>
            {snapshot.strengths.length ? (
              <ul className="space-y-2">
                {snapshot.strengths.map((item) => (
                  <li key={item.title} className="rounded-lg bg-emerald-50 p-3">
                    <p className="text-sm font-semibold text-emerald-900">{item.title}</p>
                    <p className="mt-1 text-xs text-emerald-800">{item.evidence}</p>
                  </li>
                ))}
              </ul>
            ) : <p className="text-sm text-slate-500">No strength reached the reporting threshold.</p>}
          </div>
          <div>
            <h3 className="mb-2 text-sm font-semibold text-slate-900">Areas for improvement</h3>
            {snapshot.improvement_areas.length ? (
              <ul className="space-y-2">
                {snapshot.improvement_areas.map((item) => (
                  <li key={item.title} className="rounded-lg bg-amber-50 p-3">
                    <p className="text-sm font-semibold text-amber-900">{item.title}</p>
                    <p className="mt-1 text-xs text-amber-800">{item.evidence}</p>
                    {item.recommendation ? (
                      <p className="mt-1 text-xs text-amber-800">{item.recommendation}</p>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : <p className="text-sm text-slate-500">No improvement area reached the reporting threshold.</p>}
          </div>
        </div>

        <div>
          <h3 className="mb-2 text-sm font-semibold text-slate-900">Student sentiment</h3>
          <div className="grid gap-3 sm:grid-cols-3">
            <div className="rounded-lg bg-emerald-50 p-3">
              <p className="text-xs uppercase tracking-wide text-emerald-700">Positive</p>
              <p className="mt-1 text-xl font-semibold text-emerald-900">{sentiment.positive}</p>
            </div>
            <div className="rounded-lg bg-slate-100 p-3">
              <p className="text-xs uppercase tracking-wide text-slate-600">Neutral</p>
              <p className="mt-1 text-xl font-semibold text-slate-800">{sentiment.neutral}</p>
            </div>
            <div className="rounded-lg bg-amber-50 p-3">
              <p className="text-xs uppercase tracking-wide text-amber-700">Needs Improvement</p>
              <p className="mt-1 text-xl font-semibold text-amber-900">{sentiment.negative}</p>
            </div>
          </div>
          {sentiment.method ? (
            <p className="mt-2 text-xs text-slate-500">Method: {sentiment.method}. {sentiment.limitations}</p>
          ) : null}
        </div>

        <div>
          <h3 className="mb-2 text-sm font-semibold text-slate-900">Student comments (verbatim) ({snapshot.comments.length})</h3>
          {snapshot.comments.length ? (
            <div className="divide-y rounded-lg border">
              {snapshot.comments.map((comment, index) => (
                <article
                  key={`${comment.subject_code}-${comment.sentiment}-${index}`}
                  className="space-y-1 p-3"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="outline">{comment.subject_code}</Badge>
                    <Badge variant={comment.sentiment === "positive" ? "success" : comment.sentiment === "negative" ? "warning" : "default"}>
                      {comment.sentiment === "negative" ? "Needs Improvement" : comment.sentiment}
                    </Badge>
                  </div>
                  <p className="text-sm text-slate-700">{comment.comment}</p>
                </article>
              ))}
            </div>
          ) : <p className="text-sm text-slate-500">No comments were submitted for this semester.</p>}
        </div>

        <p className="text-xs text-slate-500">{snapshot.privacy_notice}</p>
      </CardContent>
    </Card>
  );
}

export function AdminFacultyPerformanceReports() {
  const [year, setYear] = useState("");
  const [semester, setSemester] = useState("");
  const [section, setSection] = useState("");
  const [preview, setPreview] = useState<ReportDetail | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const { notify } = useToast();

  const years = useApi<Array<{ academic_year: string }>>("/catalog/academic-years");
  const semesters = useApi<Array<{ semester_number: number }>>("/catalog/semesters");

  const ready = Boolean(year && semester);
  const query = ready
    ? `/reports/admin/faculty-performance?academic_year=${encodeURIComponent(year)}&semester_number=${semester}${
        section ? `&section=${section}` : ""
      }`
    : null;
  const status = useApi<StatusResponse>(query);

  const generate = async (item: StatusFaculty) => {
    const isFormer = Boolean(item.is_former || item.faculty_id == null);
    if (isFormer ? item.former_faculty_id == null : item.faculty_id == null) return;
    const key = rowKey(item);
    setBusy(`generate-${key}`);
    try {
      const detail = await api<ReportDetail>("/reports/admin/faculty-performance/generate", {
        method: "POST",
        body: isFormer
          ? {
              former_faculty_id: item.former_faculty_id,
              academic_year: year,
              semester_number: Number(semester),
              section: section || null,
            }
          : {
              faculty_id: item.faculty_id,
              academic_year: year,
              semester_number: Number(semester),
              section: section || null,
            },
      });
      setPreview(detail);
      status.reload();
      notify(
        isFormer
          ? `Historical report generated for ${item.name}. It cannot be sent because the original account was deleted.`
          : `Report generated for ${item.name}. Review it before sending.`,
        "success",
      );
    } catch (error) {
      notify(error instanceof ApiError ? error.message : "The report could not be generated.", "error");
    } finally {
      setBusy(null);
    }
  };

  const openPreview = async (item: StatusFaculty) => {
    if (!item.report_id) return;
    setBusy(`preview-${rowKey(item)}`);
    try {
      setPreview(await api<ReportDetail>(`/reports/admin/faculty-performance/${item.report_id}`));
    } catch (error) {
      notify(error instanceof ApiError ? error.message : "The report could not be loaded.", "error");
    } finally {
      setBusy(null);
    }
  };

  const send = async (report: ReportDetail) => {
    if (
      !window.confirm(
        `Send the ${report.academic_year} semester ${report.semester_number} ${
          report.section ? `section ${report.section}` : "all-sections"
        } report to this faculty member? Sent reports cannot be changed.`,
      )
    ) {
      return;
    }
    setBusy(`send-${report.report_id}`);
    try {
      const result = await api<{ message: string; report: ReportDetail }>(
        `/reports/admin/faculty-performance/${report.report_id}/send`,
        { method: "POST" },
      );
      setPreview((current) => (current ? { ...current, status: "sent", sent_at: result.report.sent_at } : current));
      status.reload();
      notify(result.message, "success");
    } catch (error) {
      notify(error instanceof ApiError ? error.message : "The report could not be sent.", "error");
    } finally {
      setBusy(null);
    }
  };

  const download = async (reportId: number, reportSection?: string | null) => {
    setBusy(`download-${reportId}`);
    try {
      const suffix = reportSection ?? null;
      await downloadReport(
        `/reports/admin/faculty-performance/${reportId}/pdf`,
        "pdf",
        `faculty-performance${suffix ? `-sec-${suffix}` : ""}.pdf`,
      );
    } catch (error) {
      notify(error instanceof ApiError ? error.message : "The PDF could not be downloaded.", "error");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Faculty Performance Reports"
        description="Generate, review and send an individual end-of-semester report to each faculty member."
      />
      {years.error ? <Alert variant="error">{years.error}</Alert> : null}
      {semesters.error ? <Alert variant="error">{semesters.error}</Alert> : null}
      {status.error ? <Alert variant="error">{status.error}</Alert> : null}

      <Card>
        <CardContent className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <Select
            aria-label="Academic year"
            value={year}
            onChange={(event) => { setYear(event.target.value); setPreview(null); }}
          >
            <option value="">Select academic year</option>
            {(years.data ?? []).map((item) => (
              <option key={item.academic_year} value={item.academic_year}>{item.academic_year}</option>
            ))}
          </Select>
          <Select
            aria-label="Semester"
            value={semester}
            onChange={(event) => { setSemester(event.target.value); setPreview(null); }}
          >
            <option value="">Select semester</option>
            {(semesters.data ?? []).map((item) => (
              <option key={item.semester_number} value={item.semester_number}>Semester {item.semester_number}</option>
            ))}
          </Select>
          <Select
            aria-label="Section"
            value={section}
            onChange={(event) => { setSection(event.target.value); setPreview(null); }}
          >
            <option value="">All sections</option>
            <option value="A">Section A</option>
            <option value="B">Section B</option>
          </Select>
        </CardContent>
      </Card>

      {!ready ? (
        <EmptyState
          title="Select an academic year and semester"
          description="Reports are generated per faculty member for one semester."
        />
      ) : status.loading && !status.data ? (
        <LoadingBlock label="Loading faculty reports…" />
      ) : status.data ? (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard label="Faculty in scope" value={status.data.counts.total} />
            <StatCard label="Pending" value={status.data.counts.pending} tone="amber" />
            <StatCard label="Generated" value={status.data.counts.generated} tone="violet" />
            <StatCard label="Sent" value={status.data.counts.sent} tone="emerald" />
          </div>

          <Card>
            <CardContent>
              {status.data.faculty.length ? (
                <Table>
                  <thead>
                    <tr>
                      <Th>Faculty</Th>
                      <Th>Department</Th>
                      <Th>Section</Th>
                      <Th>Offerings</Th>
                      <Th>Responses</Th>
                      <Th>Status</Th>
                      <Th>Generated</Th>
                      <Th>Sent</Th>
                      <Th className="text-right">Actions</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {status.data.faculty.map((item) => {
                      const key = rowKey(item);
                      const isFormer = Boolean(item.is_former || item.faculty_id == null);
                      return (
                      <tr key={key}>
                        <Td>
                          <p className="font-medium text-slate-900">{item.name}</p>
                          <p className="text-xs text-slate-500">
                            {isFormer ? "Former faculty · original account permanently deleted" : item.email}
                          </p>
                          {isFormer ? <Badge variant="outline">Former faculty</Badge> : null}
                        </Td>
                        <Td>{item.department_name}</Td>
                        <Td>
                          {item.section ? (
                            <Badge variant="info">Section {item.section}</Badge>
                          ) : (
                            <span className="text-xs text-slate-500">All sections</span>
                          )}
                        </Td>
                        <Td>{item.offering_count}</Td>
                        <Td>{item.response_count}</Td>
                        <Td><Badge variant={statusVariant[item.status]}>{statusLabel[item.status]}</Badge></Td>
                        <Td>{formatDate(item.generated_at)}</Td>
                        <Td>{formatDate(item.sent_at)}</Td>
                        <Td className="text-right">
                          <div className="flex flex-wrap justify-end gap-2">
                            {item.report_id ? (
                              <Button
                                size="sm"
                                variant="outline"
                                loading={busy === `preview-${key}`}
                                onClick={() => void openPreview(item)}
                              >
                                Preview
                              </Button>
                            ) : null}
                            {item.status !== "sent" ? (
                              <Button
                                size="sm"
                                loading={busy === `generate-${key}`}
                                onClick={() => void generate(item)}
                              >
                                {item.status === "generated" ? "Regenerate" : "Generate"}
                              </Button>
                            ) : null}
                            {item.report_id ? (
                              <Button
                                size="sm"
                                variant="outline"
                                loading={busy === `download-${item.report_id}`}
                                onClick={() => void download(item.report_id as number, item.section)}
                              >
                                PDF
                              </Button>
                            ) : null}
                            {item.status === "generated" && item.report_id && !isFormer ? (
                              <Button
                                size="sm"
                                loading={busy === `send-${item.report_id}`}
                                onClick={async () => {
                                  try {
                                    const detail = await api<ReportDetail>(`/reports/admin/faculty-performance/${item.report_id}`);
                                    setPreview(detail);
                                    await send(detail);
                                  } catch (error) {
                                    notify(error instanceof ApiError ? error.message : "The report could not be sent.", "error");
                                  }
                                }}
                              >
                                Send
                              </Button>
                            ) : null}
                          </div>
                        </Td>
                      </tr>
                      );
                    })}
                  </tbody>
                </Table>
              ) : (
                <EmptyState
                  title="No faculty in this scope"
                  description={`No approved faculty have offerings in the selected academic year, semester${
                    section ? ` and section ${section}` : ""
                  }.`}
                />
              )}
            </CardContent>
          </Card>
        </>
      ) : null}

      {preview ? (
        <ReportPreview
          report={preview}
          sending={busy === `send-${preview.report_id}`}
          onClose={() => setPreview(null)}
          onSend={() => void send(preview)}
          onDownload={() => void download(preview.report_id, preview.section)}
        />
      ) : null}
    </div>
  );
}
