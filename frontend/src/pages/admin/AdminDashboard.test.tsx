import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ToastProvider } from "@/context/ToastContext";
import { AdminDashboard } from "@/pages/admin/AdminDashboard";

// Skip user-event's inter-event real-timer delays; they add seconds on Windows
// under parallel suite load without changing the events being exercised.
let user = userEvent.setup({ delay: null });

vi.mock("recharts", () => {
  const Container = ({ children }: { children?: ReactNode }) => <div>{children}</div>;
  const Empty = () => null;
  return {
    ResponsiveContainer: Container,
    BarChart: Container,
    Bar: Empty,
    CartesianGrid: Empty,
    XAxis: Empty,
    YAxis: Empty,
    Tooltip: Empty,
  };
});

const LIVE_FACULTY = {
  faculty_id: 7,
  former_faculty_id: null,
  is_former: false,
  name: "Faculty Alpha",
  email: "alpha@test.local",
  offering_count: 1,
  response_count: 1,
  average_rating: 4,
};

const FORMER_FACULTY = {
  faculty_id: null,
  former_faculty_id: 2,
  is_former: true,
  name: "Former Faculty Member 001",
  email: null,
  offering_count: 2,
  response_count: 2,
  average_rating: 4.5,
};

function analytics(facultyPerformance = [LIVE_FACULTY, FORMER_FACULTY]) {
  return {
    counts: {
      total_students: 10,
      total_faculty: 1,
      pending_faculty: 0,
      total_subjects: 2,
      total_course_offerings: 3,
      active_feedback_periods: 0,
      offering_count: 3,
      feedback_count: 3,
      average_rating: 4.33,
    },
    filters: {
      academic_year: null,
      semester_number: null,
      subject_code: null,
      faculty_id: null,
      former_faculty_id: null,
      former_faculty_label: null,
      section: null,
    },
    submission_rate: 30,
    submission_rate_note: "Coverage indicator.",
    faculty_performance: facultyPerformance,
    semester_analytics: [],
    academic_year_comparison: [],
    question_stats: [],
    improvement_areas: [],
    filter_options: {
      academic_years: ["2026-27"],
      semesters: [5],
      sections: ["A"],
      subjects: [{ subject_code: "CS501", subject_name: "Data Structures" }],
      faculty: [
        {
          faculty_id: 7,
          former_faculty_id: null,
          is_former: false,
          name: "Faculty Alpha",
        },
        {
          faculty_id: null,
          former_faculty_id: 2,
          is_former: true,
          name: "Former Faculty Member 001",
        },
      ],
    },
    privacy_notice:
      "Aggregates never include student identifiers. Historical comments are kept verbatim and may mention a person.",
  };
}

function formerDetail() {
  return {
    faculty_id: null,
    former_faculty_id: 2,
    is_former: true,
    faculty: {
      faculty_id: null,
      former_faculty_id: 2,
      name: "Former Faculty Member 001",
      email: null,
      department_id: null,
      status: "former",
      is_former: true,
    },
    overall: { average_rating: 4.5, response_count: 2 },
    question_stats: [
      { question_id: 1, question_text: "Clarity", average_rating: 4.5, response_count: 2 },
    ],
    subject_summary: [
      {
        subject_code: "CS501",
        subject_name: "Data Structures",
        semester_number: 5,
        section: "A",
        average_rating: 4.5,
        response_count: 2,
      },
    ],
    comments: [
      {
        feedback_id: 1,
        comment: "A preserved historical comment.",
        submitted_at: "2026-11-10T09:00:00Z",
        academic_year: "2026-27",
        semester_number: 5,
        subject_code: "CS501",
        subject_name: "Data Structures",
        section: "A",
        sentiment: { label: "positive", confidence: 0.9 },
      },
    ],
    privacy_notice:
      "No student identifiers are returned. Historical comments are kept verbatim and may mention a person.",
  };
}

function json(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function stubApi() {
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/analytics/admin/former-faculty/2")) {
      return Promise.resolve(json(formerDetail()));
    }
    if (url.includes("/analytics/admin/faculty/7")) {
      return Promise.resolve(json({ ...formerDetail(), is_former: false, faculty: LIVE_FACULTY }));
    }
    if (url.includes("/analytics/admin") && url.includes("former_faculty_id=2")) {
      return Promise.resolve(json(analytics([FORMER_FACULTY])));
    }
    if (url.includes("/analytics/admin") && url.includes("faculty_id=7")) {
      return Promise.resolve(json(analytics([LIVE_FACULTY])));
    }
    if (url.includes("/analytics/admin")) {
      return Promise.resolve(json(analytics()));
    }
    if (url.includes("/reports/admin")) {
      return Promise.resolve(
        new Response("report", {
          status: 200,
          headers: {
            "Content-Type": "text/csv",
            "Content-Disposition": "attachment; filename*=UTF-8''department.csv",
          },
        }),
      );
    }
    return Promise.resolve(json({ detail: `Unexpected ${url}` }));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderPage() {
  return render(
    <ToastProvider>
      <AdminDashboard />
    </ToastProvider>,
  );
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

describe("AdminDashboard former-faculty analytics", () => {
  it("filters by former faculty and opens historical detail without identity", async () => {
    const fetchMock = stubApi();
    renderPage();

    const facultyFilter = await screen.findByLabelText("Filter by faculty");
    expect(
      screen.getByRole("option", { name: "Former Faculty Member 001 (former faculty)" }),
    ).toBeInTheDocument();

    await user.selectOptions(facultyFilter, "former:2");

    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([url]) => String(url).includes("former_faculty_id=2")),
      ).toBe(true);
    });
    expect(
      await screen.findByText(/Showing analytics for/),
    ).toBeInTheDocument();
    expect(screen.queryByText("alpha@test.local")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "View analytics" }));
    expect(await screen.findByText(/Historical former-faculty record/)).toBeInTheDocument();
    expect(screen.getAllByText("Former Faculty Member 001").length).toBeGreaterThan(0);
    expect(screen.getByText("A preserved historical comment.")).toBeInTheDocument();
    expect(
      screen.getByText(/Verbatim comments and historical context may still identify a person/),
    ).toBeInTheDocument();
    expect(screen.queryByText("alpha@test.local")).not.toBeInTheDocument();
  });

  it("forwards the former-faculty filter to report exports", async () => {
    const fetchMock = stubApi();
    renderPage();

    await user.selectOptions(await screen.findByLabelText("Filter by faculty"), "former:2");
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([url]) => String(url).includes("former_faculty_id=2")),
      ).toBe(true);
    });

    await user.click(screen.getByRole("button", { name: "Export CSV" }));
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([url]) =>
          String(url).includes("/reports/admin?former_faculty_id=2&format=csv"),
        ),
      ).toBe(true);
    });
  });
});
