import { Badge, Button, Card, CardContent, CardHeader, CardTitle, EmptyState, LoadingBlock } from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import { useToast } from "@/context/ToastContext";
import { ApiError, downloadReport } from "@/lib/api";

interface FacultyReportSummary {
  report_id: number;
  academic_year: string;
  semester_number: number;
  section?: string | null;
  status: string;
  generated_at: string | null;
  sent_at: string | null;
  overall: { average_rating: number; response_count: number } | null;
  subject_count: number;
}

interface ReportsResponse {
  items: FacultyReportSummary[];
}

/**
 * Reports an administrator has explicitly sent to the signed-in faculty member.
 * Generated-but-unsent reports never appear here.
 */
export function FacultyPerformanceReportsCard() {
  const reports = useApi<ReportsResponse>("/reports/faculty/me/performance-reports");
  const { notify } = useToast();

  const download = async (report: FacultyReportSummary) => {
    try {
      await downloadReport(
        `/reports/faculty/me/performance-reports/${report.report_id}/pdf`,
        "pdf",
        `faculty-performance-${report.academic_year}-sem-${report.semester_number}${
          report.section ? `-sec-${report.section}` : ""
        }.pdf`,
      );
      notify("Report downloaded.", "success");
    } catch (error) {
      notify(error instanceof ApiError ? error.message : "The report could not be downloaded.", "error");
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Semester performance reports</CardTitle>
        <p className="text-sm text-slate-500">
          Individual end-of-semester reports sent to you by the department. Download any report as a PDF.
        </p>
      </CardHeader>
      <CardContent>
        {reports.error ? (
          <p className="text-sm text-red-600">{reports.error}</p>
        ) : reports.loading ? (
          <LoadingBlock label="Loading your reports…" />
        ) : reports.data?.items.length ? (
          <div className="divide-y rounded-lg border">
            {reports.data.items.map((report) => (
              <div
                key={report.report_id}
                className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between"
              >
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="font-semibold text-slate-900">
                      {report.academic_year} · Semester {report.semester_number}
                      {report.section ? ` · Section ${report.section}` : ""}
                    </p>
                    <Badge variant="success">{report.status}</Badge>
                  </div>
                  <p className="mt-1 text-xs text-slate-500">
                    {report.overall?.response_count
                      ? `${report.overall.average_rating.toFixed(2)} / 5 average from ${report.overall.response_count} responses`
                      : "No feedback responses recorded"}
                    {report.subject_count ? ` · ${report.subject_count} subject(s)` : ""}
                  </p>
                  {report.sent_at ? (
                    <p className="mt-1 text-xs text-slate-500">
                      Sent {new Date(report.sent_at).toLocaleString()}
                    </p>
                  ) : null}
                </div>
                <Button size="sm" variant="outline" onClick={() => void download(report)}>
                  Download PDF
                </Button>
              </div>
            ))}
          </div>
        ) : (
          <EmptyState
            title="No reports sent yet"
            description="Your end-of-semester performance reports will appear here once the department sends them."
          />
        )}
      </CardContent>
    </Card>
  );
}
