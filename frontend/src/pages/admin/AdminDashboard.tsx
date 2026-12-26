import { useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { BookOpen, GraduationCap, MessageSquareText, Users } from "lucide-react";

import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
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
import { ApiError, downloadReport } from "@/lib/api";

interface FacultyOption {
  faculty_id: number | null;
  former_faculty_id?: number | null;
  is_former?: boolean;
  name: string;
}

interface AdminAnalytics {
  counts: {
    total_students: number;
    total_faculty: number;
    pending_faculty: number;
    total_subjects: number;
    total_course_offerings: number;
    active_feedback_periods: number;
    offering_count: number;
    feedback_count: number;
    average_rating: number;
  };
  filters?: {
    academic_year: string | null;
    semester_number: number | null;
    subject_code: string | null;
    faculty_id: number | null;
    former_faculty_id: number | null;
    former_faculty_label: string | null;
    section: string | null;
  };
  submission_rate: number;
  submission_rate_note: string;
  faculty_performance: Array<{
    faculty_id: number | null;
    former_faculty_id?: number | null;
    is_former?: boolean;
    name: string;
    email?: string | null;
    offering_count: number;
    response_count: number;
    average_rating: number;
  }>;
  semester_analytics: Array<{ semester_number: number; response_count: number; average_rating: number }>;
  academic_year_comparison: Array<{ academic_year: string; response_count: number; average_rating: number }>;
  question_stats: Array<{ question_id: number; question_text: string; average_rating: number; response_count: number }>;
  improvement_areas: Array<{ title: string; evidence: string; average_rating: number; response_count: number }>;
  filter_options: {
    academic_years: string[];
    semesters: number[];
    sections: string[];
    subjects: Array<{ subject_code: string; subject_name: string }>;
    faculty: FacultyOption[];
  };
  privacy_notice: string;
}

interface AdminFacultyDetail {
  faculty_id: number | null;
  former_faculty_id: number | null;
  is_former: boolean;
  faculty: {
    faculty_id: number | null;
    former_faculty_id?: number | null;
    name: string;
    email: string | null;
    department_id: number | null;
    status?: string;
    is_former?: boolean;
  };
  overall: { average_rating: number; response_count: number };
  question_stats: Array<{
    question_id: number;
    question_text: string;
    average_rating: number;
    response_count: number;
  }>;
  subject_summary: Array<{
    subject_code: string;
    subject_name: string;
    semester_number: number;
    section?: string | null;
    average_rating: number;
    response_count: number;
    offering_count?: number;
  }>;
  comments: Array<{
    feedback_id: number;
    comment: string;
    submitted_at: string;
    academic_year: string;
    semester_number: number;
    subject_code: string;
    subject_name: string;
    section?: string | null;
    sentiment: { label: string; confidence?: number };
  }>;
  privacy_notice: string;
}

interface DashboardFilters {
  year: string;
  semester: string;
  subject: string;
  section: string;
  faculty: string;
}

function facultyOptionValue(option: FacultyOption) {
  return option.is_former || option.faculty_id == null
    ? `former:${option.former_faculty_id}`
    : `live:${option.faculty_id}`;
}

function appendFilterParams(
  params: URLSearchParams,
  filters: DashboardFilters,
  { includeFaculty = true }: { includeFaculty?: boolean } = {},
) {
  if (filters.year) params.set("academic_year", filters.year);
  if (filters.semester) params.set("semester_number", filters.semester);
  if (filters.subject) params.set("subject_code", filters.subject);
  if (filters.section) params.set("section", filters.section);
  if (includeFaculty && filters.faculty) {
    if (filters.faculty.startsWith("live:")) {
      params.set("faculty_id", filters.faculty.slice("live:".length));
    } else if (filters.faculty.startsWith("former:")) {
      params.set("former_faculty_id", filters.faculty.slice("former:".length));
    }
  }
}

function asQuery(params: URLSearchParams) {
  const value = params.toString();
  return value ? `?${value}` : "";
}

export function AdminDashboard() {
  const [filters, setFilters] = useState<DashboardFilters>({
    year: "",
    semester: "",
    subject: "",
    section: "",
    faculty: "",
  });
  const [detailKey, setDetailKey] = useState<string | null>(null);
  const query = useMemo(() => {
    const params = new URLSearchParams();
    appendFilterParams(params, filters);
    return asQuery(params);
  }, [filters]);
  const detailQuery = useMemo(() => {
    const params = new URLSearchParams();
    appendFilterParams(params, filters, { includeFaculty: false });
    return asQuery(params);
  }, [filters]);
  const { data, loading, error } = useApi<AdminAnalytics>(`/analytics/admin${query}`);
  const detailPath = detailKey
    ? detailKey.startsWith("former:")
      ? `/analytics/admin/former-faculty/${detailKey.slice("former:".length)}${detailQuery}`
      : `/analytics/admin/faculty/${detailKey.slice("live:".length)}${detailQuery}`
    : null;
  const detail = useApi<AdminFacultyDetail>(detailPath);
  const { notify } = useToast();
  const [exporting, setExporting] = useState<"csv" | "pdf" | null>(null);

  const exportReport = async (format: "csv" | "pdf") => {
    const params = new URLSearchParams();
    appendFilterParams(params, filters);
    const queryStringValue = params.toString();
    setExporting(format);
    try {
      await downloadReport(
        `/reports/admin${queryStringValue ? `?${queryStringValue}` : ""}`,
        format,
        `department-analytics.${format}`,
      );
      notify(`Department report exported as ${format.toUpperCase()}.`, "success");
    } catch (err) {
      notify(err instanceof ApiError ? err.message : "The report could not be exported.", "error");
    } finally {
      setExporting(null);
    }
  };

  if (loading && !data) return <LoadingBlock label="Loading department analytics…" />;

  const selectedFacultyOption = data?.filter_options.faculty.find(
    (option) => facultyOptionValue(option) === filters.faculty,
  );

  return (
    <div className="space-y-6">
      <PageHeader
        title="Department overview"
        description="Department-wide feedback coverage and performance, shown only as aggregate data."
        actions={
          <div className="flex gap-2">
            <Button size="sm" variant="outline" loading={exporting === "csv"} onClick={() => void exportReport("csv")}>
              Export CSV
            </Button>
            <Button size="sm" variant="outline" loading={exporting === "pdf"} onClick={() => void exportReport("pdf")}>
              Export PDF
            </Button>
          </div>
        }
      />
      {error ? <Alert variant="error">{error}</Alert> : null}

      {data ? (
        <>
          <Card>
            <CardContent className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
              <Select
                aria-label="Filter by academic year"
                value={filters.year}
                onChange={(event) => setFilters({ ...filters, year: event.target.value })}
              >
                <option value="">All academic years</option>
                {data.filter_options.academic_years.map((year) => (
                  <option key={year} value={year}>{year}</option>
                ))}
              </Select>
              <Select
                aria-label="Filter by semester"
                value={filters.semester}
                onChange={(event) => setFilters({ ...filters, semester: event.target.value })}
              >
                <option value="">All semesters</option>
                {data.filter_options.semesters.map((semester) => (
                  <option key={semester} value={semester}>Semester {semester}</option>
                ))}
              </Select>
              <Select
                aria-label="Filter by subject"
                value={filters.subject}
                onChange={(event) => setFilters({ ...filters, subject: event.target.value })}
              >
                <option value="">All subjects</option>
                {data.filter_options.subjects.map((subject) => (
                  <option key={subject.subject_code} value={subject.subject_code}>
                    {subject.subject_code} · {subject.subject_name}
                  </option>
                ))}
              </Select>
              <Select
                aria-label="Filter by section"
                value={filters.section}
                onChange={(event) => setFilters({ ...filters, section: event.target.value })}
              >
                <option value="">All sections</option>
                {data.filter_options.sections.map((section) => (
                  <option key={section} value={section}>Section {section}</option>
                ))}
              </Select>
              <Select
                aria-label="Filter by faculty"
                value={filters.faculty}
                onChange={(event) => setFilters({ ...filters, faculty: event.target.value })}
              >
                <option value="">All faculty</option>
                {data.filter_options.faculty.map((option) => (
                  <option key={facultyOptionValue(option)} value={facultyOptionValue(option)}>
                    {option.name}
                    {option.is_former || option.faculty_id == null ? " (former faculty)" : ""}
                  </option>
                ))}
              </Select>
            </CardContent>
          </Card>

          {filters.faculty && selectedFacultyOption ? (
            <Alert variant="info">
              Showing analytics for <strong>{selectedFacultyOption.name}</strong>
              {selectedFacultyOption.is_former || selectedFacultyOption.faculty_id == null
                ? " under its stable historical faculty label. The original faculty account identity is not available."
                : "."}
            </Alert>
          ) : null}

          {loading ? <LoadingBlock label="Updating analytics…" /> : null}

          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard label="Students" value={data.counts.total_students} icon={<Users className="h-5 w-5" />} />
            <StatCard
              label="Faculty"
              value={data.counts.total_faculty}
              hint={`${data.counts.pending_faculty} awaiting review`}
              icon={<GraduationCap className="h-5 w-5" />}
              tone="violet"
            />
            <StatCard
              label="Subjects"
              value={data.counts.total_subjects}
              hint={`${data.counts.total_course_offerings} course offerings`}
              icon={<BookOpen className="h-5 w-5" />}
              tone="emerald"
            />
            <StatCard
              label="Feedback responses"
              value={data.counts.feedback_count}
              hint={`${data.submission_rate}% coverage indicator`}
              icon={<MessageSquareText className="h-5 w-5" />}
              tone="amber"
            />
          </div>

          <Alert variant="info">{data.privacy_notice} {data.submission_rate_note}</Alert>

          <div className="grid gap-6 xl:grid-cols-2">
            <Card>
              <CardHeader><CardTitle>Performance by academic year</CardTitle></CardHeader>
              <CardContent className="h-80">
                {data.academic_year_comparison.length ? (
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={data.academic_year_comparison}>
                      <CartesianGrid strokeDasharray="3 3" />
                      <XAxis dataKey="academic_year" />
                      <YAxis domain={[0, 5]} />
                      <Tooltip />
                      <Bar dataKey="average_rating" name="Average rating" fill="#2563eb" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                ) : <EmptyState title="No year-level feedback data" />}
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle>Feedback responses by semester</CardTitle></CardHeader>
              <CardContent className="h-80">
                {data.semester_analytics.length ? (
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={data.semester_analytics}>
                      <CartesianGrid strokeDasharray="3 3" />
                      <XAxis dataKey="semester_number" tickFormatter={(value) => `Sem ${value}`} />
                      <YAxis allowDecimals={false} />
                      <Tooltip />
                      <Bar dataKey="response_count" name="Responses" fill="#0f766e" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                ) : <EmptyState title="No semester-level feedback data" />}
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader><CardTitle>Faculty performance</CardTitle></CardHeader>
            <CardContent>
              {data.faculty_performance.length ? (
                <Table>
                  <thead>
                    <tr>
                      <Th>Faculty</Th>
                      <Th>Offerings</Th>
                      <Th>Responses</Th>
                      <Th>Average rating</Th>
                      <Th className="text-right">Details</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.faculty_performance.map((faculty) => {
                      const former = Boolean(faculty.is_former || faculty.faculty_id == null);
                      const key = former
                        ? `former:${faculty.former_faculty_id ?? faculty.name}`
                        : `live:${faculty.faculty_id}`;
                      return (
                        <tr key={key}>
                          <Td>
                            {faculty.name}
                            {former ? (
                              <Badge variant="outline" className="ml-2">
                                Former faculty
                              </Badge>
                            ) : null}
                          </Td>
                          <Td>{faculty.offering_count}</Td>
                          <Td>{faculty.response_count}</Td>
                          <Td>{faculty.response_count ? `${faculty.average_rating.toFixed(2)} / 5` : "—"}</Td>
                          <Td className="text-right">
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => setDetailKey(key)}
                            >
                              View analytics
                            </Button>
                          </Td>
                        </tr>
                      );
                    })}
                  </tbody>
                </Table>
              ) : <EmptyState title="No faculty performance data" description="Performance appears after feedback is submitted." />}
            </CardContent>
          </Card>

          {detailPath ? (
            <Card>
              <CardHeader className="flex-row items-start justify-between gap-3">
                <div>
                  <CardTitle>
                    {detail.data ? detail.data.faculty.name : "Faculty analytics"}
                  </CardTitle>
                  {detail.data ? (
                    <p className="mt-1 text-sm text-slate-500">
                      {detail.data.is_former
                        ? "Historical former-faculty record · original account identity permanently deleted"
                        : detail.data.faculty.email}
                    </p>
                  ) : null}
                </div>
                <Button size="sm" variant="ghost" onClick={() => setDetailKey(null)}>
                  Close
                </Button>
              </CardHeader>
              <CardContent className="space-y-5">
                {detail.loading && !detail.data ? (
                  <LoadingBlock label="Loading faculty analytics…" />
                ) : detail.error ? (
                  <Alert variant="error">{detail.error}</Alert>
                ) : detail.data ? (
                  <>
                    {detail.data.is_former ? (
                      <Alert variant="info">
                        Displaying the stable historical label{" "}
                        <strong>{detail.data.faculty.name}</strong>. Verbatim comments and
                        historical context may still identify a person.
                      </Alert>
                    ) : null}
                    <div className="grid gap-4 sm:grid-cols-2">
                      <StatCard
                        label="Average rating"
                        value={
                          detail.data.overall.response_count
                            ? `${detail.data.overall.average_rating.toFixed(2)} / 5`
                            : "—"
                        }
                      />
                      <StatCard
                        label="Feedback responses"
                        value={detail.data.overall.response_count}
                      />
                    </div>

                    <div className="grid gap-6 xl:grid-cols-2">
                      <div>
                        <h3 className="mb-2 text-sm font-semibold text-slate-900">Subjects</h3>
                        {detail.data.subject_summary.length ? (
                          <Table>
                            <thead>
                              <tr><Th>Subject</Th><Th>Semester</Th><Th>Average</Th><Th>Responses</Th></tr>
                            </thead>
                            <tbody>
                              {detail.data.subject_summary.map((row) => (
                                <tr key={`${row.subject_code}-${row.semester_number}-${row.section ?? "all"}`}>
                                  <Td>{row.subject_code} · {row.subject_name}{row.section ? ` · Section ${row.section}` : ""}</Td>
                                  <Td>{row.semester_number}</Td>
                                  <Td>{row.response_count ? row.average_rating.toFixed(2) : "—"}</Td>
                                  <Td>{row.response_count}</Td>
                                </tr>
                              ))}
                            </tbody>
                          </Table>
                        ) : <EmptyState title="No subjects recorded" />}
                      </div>
                      <div>
                        <h3 className="mb-2 text-sm font-semibold text-slate-900">Question averages</h3>
                        {detail.data.question_stats.length ? (
                          <Table>
                            <thead>
                              <tr><Th>Question</Th><Th>Average</Th><Th>Ratings</Th></tr>
                            </thead>
                            <tbody>
                              {detail.data.question_stats.map((row) => (
                                <tr key={row.question_id}>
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

                    <div>
                      <h3 className="mb-2 text-sm font-semibold text-slate-900">
                        Student comments ({detail.data.comments.length})
                      </h3>
                      {detail.data.comments.length ? (
                        <div className="divide-y rounded-lg border">
                          {detail.data.comments.map((comment) => (
                            <article key={comment.feedback_id} className="space-y-1 p-3">
                              <div className="flex flex-wrap items-center gap-2">
                                <Badge variant="outline">{comment.subject_code}</Badge>
                                <span className="text-xs text-slate-500">
                                  {comment.academic_year} · Semester {comment.semester_number}
                                  {comment.section ? ` · Section ${comment.section}` : ""}
                                </span>
                                <Badge
                                  variant={
                                    comment.sentiment.label === "positive"
                                      ? "success"
                                      : comment.sentiment.label === "negative"
                                        ? "warning"
                                        : "default"
                                  }
                                >
                                  {comment.sentiment.label === "negative"
                                    ? "Needs Improvement"
                                    : comment.sentiment.label}
                                </Badge>
                              </div>
                              <p className="text-sm text-slate-700">{comment.comment}</p>
                            </article>
                          ))}
                        </div>
                      ) : <EmptyState title="No comments submitted" />}
                    </div>

                    <p className="text-xs text-slate-500">{detail.data.privacy_notice}</p>
                  </>
                ) : null}
              </CardContent>
            </Card>
          ) : null}

          <div className="grid gap-6 xl:grid-cols-2">
            <Card>
              <CardHeader><CardTitle>Question-level averages</CardTitle></CardHeader>
              <CardContent className="h-80">
                {data.question_stats.length ? (
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={data.question_stats} layout="vertical" margin={{ left: 16, right: 16 }}>
                      <CartesianGrid strokeDasharray="3 3" />
                      <XAxis type="number" domain={[0, 5]} />
                      <YAxis type="category" dataKey="question_text" width={150} tick={{ fontSize: 11 }} />
                      <Tooltip />
                      <Bar dataKey="average_rating" name="Average rating" fill="#7c3aed" radius={[0, 4, 4, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                ) : <EmptyState title="No question ratings yet" />}
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle>Department improvement opportunities</CardTitle></CardHeader>
              <CardContent className="space-y-3">
                {data.improvement_areas.length ? data.improvement_areas.map((item) => (
                  <div className="rounded-lg bg-amber-50 p-3" key={item.title}>
                    <p className="text-sm font-semibold text-amber-900">{item.title}</p>
                    <p className="mt-1 text-xs text-amber-800">{item.evidence}</p>
                  </div>
                )) : <EmptyState title="No improvement areas identified" />}
              </CardContent>
            </Card>
          </div>
        </>
      ) : error ? null : <EmptyState title="No analytics data" />}
    </div>
  );
}
