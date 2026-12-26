import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

import { ToastProvider } from "@/context/ToastContext";
import { FacultyCommentsPage, FacultyDashboard } from "@/pages/faculty/FacultyDashboard";
import type { Analytics, CommentRow } from "@/lib/types";

// Recharts needs a real layout engine, so render lightweight stand-ins. The
// sentiment labels under test live in summary cards and the topic list, not
// inside the chart SVG itself.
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

const NEGATIVE_COMMENT: CommentRow = {
  feedback_id: 1,
  comment: "The lectures were confusing and rushed.",
  submitted_at: "2026-11-10T09:00:00Z",
  academic_year: "2026-27",
  semester_number: 5,
  subject_code: "CS501",
  subject_name: "Data Structures",
  sentiment: {
    label: "negative",
    score: -0.4,
    confidence: 0.8,
    method: "lexicon-v1",
    limitations: "Heuristic lexicon baseline.",
    matched_terms: ["confusing", "rushed"],
  },
};

function analytics(): Analytics {
  return {
    faculty_id: 7,
    overall: { average_rating: 3.5, response_count: 2 },
    question_stats: [
      { question_id: 1, question_text: "Clarity", average_rating: 3.5, response_count: 2 },
    ],
    rating_distribution: [
      { rating: 4, label: "Good", count: 1, percentage: 50 },
      { rating: 3, label: "Average", count: 1, percentage: 50 },
    ],
    subject_summary: [
      {
        academic_year: "2026-27",
        semester_number: 5,
        subject_code: "CS501",
        subject_name: "Data Structures",
        response_count: 2,
        average_rating: 3.5,
      },
    ],
    trend: [{ academic_year: "2026-27", average_rating: 3.5, response_count: 2 }],
    comments: [NEGATIVE_COMMENT],
    strengths: [],
    improvement_areas: [],
    sentiment: {
      summary: {
        total_comments: 1,
        positive: 0,
        neutral: 0,
        negative: 1,
        positive_pct: 0,
        neutral_pct: 0,
        negative_pct: 100,
        method: "lexicon-v1",
        limitations: "Heuristic lexicon baseline.",
      },
      positive_comments: [],
      negative_comments: [NEGATIVE_COMMENT],
      topics: [
        { topic: "pace", mentions: 1, positive: 0, neutral: 0, negative: 1 },
      ],
      keywords: [],
    },
    filter_options: {
      academic_years: ["2026-27"],
      semesters: [5],
      sections: ["A"],
      subjects: [{ subject_code: "CS501", subject_name: "Data Structures" }],
      faculty: [{ faculty_id: 7, name: "Faculty Alpha" }],
    },
    privacy_notice: "Student identities are never shown.",
  };
}

function stubFetch() {
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    let body: unknown;
    if (url.includes("/faculty/me/dashboard")) body = analytics();
    else if (url.includes("/faculty/me/offerings")) body = [];
    else if (url.includes("/faculty/me/trends")) {
      body = { comparison: [], delta: null, direction: "flat", note: "No history." };
    } else if (url.includes("/faculty/me/filter-options")) {
      body = analytics().filter_options;
    } else if (url.includes("/faculty/me/comments")) {
      body = {
        items: [NEGATIVE_COMMENT],
        total: 1,
        page: 1,
        page_size: 20,
        privacy_notice: "Student identities are never shown.",
      };
    } else {
      body = {};
    }
    return Promise.resolve(
      new Response(JSON.stringify(body), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

function renderWithProviders(node: ReactNode) {
  return render(
    <MemoryRouter>
      <ToastProvider>{node}</ToastProvider>
    </MemoryRouter>,
  );
}

describe("faculty sentiment display labels", () => {
  it("shows Needs Improvement in the summary and topic list while hiding Negative", async () => {
    stubFetch();
    renderWithProviders(<FacultyDashboard />);

    const labels = await screen.findAllByText("Needs Improvement");
    expect(labels.length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/1 needs improvement/)).toBeInTheDocument();
    expect(screen.queryByText("Negative")).not.toBeInTheDocument();
    // The internal value is still used for the numeric count.
    expect(screen.getByText("(100%)")).toBeInTheDocument();
  });

  it("keeps the negative filter value while showing the new label", async () => {
    const fetchMock = stubFetch();
    renderWithProviders(<FacultyCommentsPage />);

    const filter = await screen.findByLabelText("Filter comments by sentiment");
    const option = Array.from((filter as HTMLSelectElement).options).find(
      (item) => item.value === "negative",
    );
    expect(option).toBeDefined();
    expect(option?.textContent).toBe("Needs Improvement");

    await waitFor(() => expect(screen.getByText("The lectures were confusing and rushed.")).toBeInTheDocument());
    expect(screen.getAllByText("Needs Improvement").length).toBeGreaterThan(0);

    await userEvent.selectOptions(filter, "negative");
    await waitFor(() => {
      const urls = fetchMock.mock.calls.map(([input]) => String(input));
      expect(urls.some((url) => url.includes("sentiment=negative"))).toBe(true);
    });
  });
});
