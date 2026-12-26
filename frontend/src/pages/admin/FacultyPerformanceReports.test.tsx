import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ToastProvider } from "@/context/ToastContext";
import { AdminFacultyPerformanceReports } from "@/pages/admin/FacultyPerformanceReports";

let user = userEvent.setup({ delay: null });

const LIVE_ROW = {
  faculty_id: 7,
  former_faculty_id: null,
  is_former: false,
  name: "Faculty Alpha",
  email: "alpha@test.local",
  department_name: "Computer Science",
  offering_count: 3,
  response_count: 3,
  report_id: 11,
  section: null,
  status: "generated",
  generated_at: "2026-12-23T08:00:00Z",
  sent_at: null,
};

const FORMER_ROW = {
  faculty_id: null,
  former_faculty_id: 3,
  is_former: true,
  name: "Former Faculty Member 001",
  email: null,
  department_name: "Computer Science",
  offering_count: 1,
  response_count: 1,
  report_id: null,
  section: null,
  status: "pending",
  generated_at: null,
  sent_at: null,
};

function json(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function statusResponse(faculty: unknown[]) {
  return {
    academic_year: "2026-27",
    semester_number: 5,
    section: null,
    counts: {
      total: faculty.length,
      pending: faculty.filter((row) => (row as { status: string }).status === "pending").length,
      generated: faculty.filter((row) => (row as { status: string }).status === "generated").length,
      sent: faculty.filter((row) => (row as { status: string }).status === "sent").length,
    },
    faculty,
  };
}

function liveSnapshot(commentCount: number) {
  return {
    faculty: {
      faculty_id: 7,
      name: "Faculty Alpha",
      email: "alpha@test.local",
      department: "Computer Science",
    },
    academic_year: "2026-27",
    semester_number: 5,
    section: null,
    generated_at: "2026-12-23T08:00:00Z",
    overall: { average_rating: 3.62, response_count: 10 },
    subject_summary: [
      {
        subject_code: "BCS501",
        subject_name: "Software Engineering and Management",
        academic_year: "2026-27",
        semester_number: 5,
        section: "A",
        average_rating: 3.4,
        response_count: 4,
      },
      {
        subject_code: "BCS501",
        subject_name: "Software Engineering and Management",
        academic_year: "2026-27",
        semester_number: 5,
        section: "B",
        average_rating: 3.6,
        response_count: 3,
      },
      {
        subject_code: "BCS502",
        subject_name: "Database Systems",
        academic_year: "2026-27",
        semester_number: 5,
        section: "A",
        average_rating: 3.93,
        response_count: 3,
      },
    ],
    question_stats: [
      { question_text: "Explains concepts clearly", average_rating: 3.6, response_count: 10 },
    ],
    rating_distribution: [],
    strengths: [],
    improvement_areas: [],
    recommendations: [],
    sentiment: {
      summary: {
        total_comments: commentCount,
        positive: commentCount,
        neutral: 0,
        negative: 0,
        method: "lexicon-v1",
        limitations: "Lexicon based.",
      },
      topics: [],
    },
    comments: Array.from({ length: commentCount }, (_, index) => ({
      subject_code: "BCS501",
      subject_name: "Software Engineering and Management",
      comment: `Comment marker ${index + 1}`,
      sentiment: "positive",
      submitted_at: "2026-11-10T09:00:00Z",
    })),
    privacy_notice: "Student account identifiers are not included.",
  };
}

function liveDetail() {
  return {
    report_id: 11,
    faculty_id: 7,
    former_faculty_id: null,
    is_former: false,
    academic_year: "2026-27",
    semester_number: 5,
    section: null,
    status: "generated",
    generated_at: "2026-12-23T08:00:00Z",
    sent_at: null,
    overall: { average_rating: 3.62, response_count: 10 },
    subject_count: 2,
    snapshot: liveSnapshot(10),
  };
}

function formerDetail() {
  return {
    report_id: 77,
    faculty_id: null,
    former_faculty_id: 3,
    is_former: true,
    academic_year: "2026-27",
    semester_number: 5,
    section: null,
    status: "generated",
    generated_at: "2026-12-23T08:00:00Z",
    sent_at: null,
    overall: { average_rating: 4, response_count: 1 },
    subject_count: 1,
    snapshot: {
      faculty: {
        name: "Former Faculty Member 001",
        former_faculty_label: "Former Faculty Member 001",
      },
      academic_year: "2026-27",
      semester_number: 5,
      section: null,
      generated_at: "2026-12-23T08:00:00Z",
      overall: { average_rating: 4, response_count: 1 },
      subject_summary: [
        {
          subject_code: "CS502",
          subject_name: "Operating Systems",
          academic_year: "2026-27",
          semester_number: 5,
          section: "A",
          average_rating: 4,
          response_count: 1,
        },
      ],
      question_stats: [],
      rating_distribution: [],
      strengths: [],
      improvement_areas: [],
      recommendations: [],
      sentiment: {
        summary: {
          total_comments: 1,
          positive: 1,
          neutral: 0,
          negative: 0,
        },
        topics: [],
      },
      comments: [
        {
          subject_code: "CS502",
          subject_name: "Operating Systems",
          comment: "Historical comment retained verbatim.",
          sentiment: "positive",
        },
      ],
      privacy_notice: "Former faculty reports retain historical comments verbatim.",
    },
  };
}

function stubApi(options: {
  faculty: unknown[];
  detail: () => unknown;
  generateResponse?: () => unknown;
}) {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    if (url.includes("/catalog/academic-years")) {
      return Promise.resolve(json([{ academic_year: "2026-27" }]));
    }
    if (url.includes("/catalog/semesters")) {
      return Promise.resolve(json([{ semester_number: 5 }]));
    }
    if (url.includes("/reports/admin/faculty-performance/generate")) {
      return Promise.resolve(json((options.generateResponse ?? options.detail)()));
    }
    if (url.includes("/reports/admin/faculty-performance/") && url.includes("/pdf")) {
      return Promise.resolve(
        new Response("pdf", {
          status: 200,
          headers: {
            "Content-Type": "application/pdf",
            "Content-Disposition": "attachment; filename=\"report.pdf\"",
          },
        }),
      );
    }
    if (url.includes("/reports/admin/faculty-performance/")) {
      return Promise.resolve(json(options.detail()));
    }
    if (url.includes("/reports/admin/faculty-performance?")) {
      return Promise.resolve(json(statusResponse(options.faculty)));
    }
    return Promise.resolve(json({ detail: `Unexpected ${url}` }));
  });
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, calls };
}

async function renderAndLoadStatus() {
  render(
    <ToastProvider>
      <AdminFacultyPerformanceReports />
    </ToastProvider>,
  );
  await screen.findByRole("option", { name: "2026-27" });
  await screen.findByRole("option", { name: "Semester 5" });
  await user.selectOptions(screen.getByLabelText("Academic year"), "2026-27");
  await user.selectOptions(screen.getByLabelText("Semester"), "5");
  await screen.findByText("Faculty Alpha");
}

beforeEach(() => {
  user = userEvent.setup({ delay: null });
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: vi.fn(() => "blob:report"),
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    value: vi.fn(),
  });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("AdminFacultyPerformanceReports", () => {
  it("renders every preview comment and labels duplicate subjects by section with a unique subject count", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    stubApi({ faculty: [LIVE_ROW], detail: liveDetail });
    await renderAndLoadStatus();

    expect(screen.getByRole("columnheader", { name: "Offerings" })).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Subjects" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Preview" }));
    const previewHeading = await screen.findByText("Report preview");
    const preview = within(previewHeading.closest(".rounded-xl") as HTMLElement);
    expect(preview.getByText("Student comments (verbatim) (10)")).toBeInTheDocument();
    expect(preview.getAllByRole("article")).toHaveLength(10);
    expect(preview.getByText("Comment marker 10")).toBeInTheDocument();
    expect(preview.getByRole("columnheader", { name: "Section" })).toBeInTheDocument();
    expect(preview.getAllByText("Section A")).toHaveLength(2);
    expect(preview.getAllByText("Section B")).toHaveLength(1);
    expect(preview.getAllByText(/BCS501 · Software Engineering and Management/)).toHaveLength(2);
    expect(preview.getByText("Subjects").parentElement).toHaveTextContent("Subjects2");

    const duplicateKeyWarnings = consoleError.mock.calls.filter((args) =>
      String(args[0]).includes("same key"),
    );
    expect(duplicateKeyWarnings).toHaveLength(0);
  });

  it("generates and previews a former faculty report through former_faculty_id and hides send", async () => {
    const { calls } = stubApi({
      faculty: [FORMER_ROW],
      detail: formerDetail,
      generateResponse: formerDetail,
    });
    render(
      <ToastProvider>
        <AdminFacultyPerformanceReports />
      </ToastProvider>,
    );
    await screen.findByRole("option", { name: "2026-27" });
    await screen.findByRole("option", { name: "Semester 5" });
    await user.selectOptions(screen.getByLabelText("Academic year"), "2026-27");
    await user.selectOptions(screen.getByLabelText("Semester"), "5");
    await screen.findByText("Former Faculty Member 001");

    expect(screen.getByText("Former faculty")).toBeInTheDocument();
    const generate = screen.getByRole("button", { name: "Generate" });
    expect(generate).toBeEnabled();
    await user.click(generate);

    await screen.findByText("Report preview");
    const generateCall = calls.find((call) =>
      call.url.includes("/reports/admin/faculty-performance/generate"),
    );
    expect(generateCall).toBeDefined();
    const body = JSON.parse(String(generateCall?.init?.body));
    expect(body.former_faculty_id).toBe(3);
    expect(body).not.toHaveProperty("faculty_id");
    expect(body.academic_year).toBe("2026-27");
    expect(body.semester_number).toBe(5);

    expect(
      screen.getByText("Former faculty · original account deleted"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Historical report for a former faculty member/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Send to faculty" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Send" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Download PDF" }));
    await waitFor(() => {
      expect(
        calls.some((call) =>
          call.url.includes("/reports/admin/faculty-performance/77/pdf?format=pdf"),
        ),
      ).toBe(true);
    });
  });
});
