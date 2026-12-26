import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

import { ToastProvider } from "@/context/ToastContext";
import { FacultyPerformanceReportsCard } from "@/pages/faculty/FacultyPerformanceReports";

interface ReportItem {
  report_id: number;
  academic_year: string;
  semester_number: number;
  status: string;
  generated_at: string | null;
  sent_at: string | null;
  overall: { average_rating: number; response_count: number } | null;
  subject_count: number;
}

function stubApi(items: ReportItem[]) {
  vi.stubGlobal(
    "fetch",
    vi.fn(() =>
      Promise.resolve(
        new Response(JSON.stringify({ items }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    ),
  );
}

function renderCard() {
  return render(
    <ToastProvider>
      <FacultyPerformanceReportsCard />
    </ToastProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("FacultyPerformanceReportsCard", () => {
  it("lists only sent reports with a PDF download action", async () => {
    stubApi([
      {
        report_id: 12,
        academic_year: "2026-27",
        semester_number: 5,
        status: "sent",
        generated_at: "2026-11-28T10:00:00+00:00",
        sent_at: "2026-11-29T09:30:00+00:00",
        overall: { average_rating: 4.25, response_count: 8 },
        subject_count: 2,
      },
    ]);
    renderCard();

    expect(await screen.findByText("2026-27 · Semester 5")).toBeInTheDocument();
    expect(screen.getByText(/4\.25 \/ 5 average from 8 responses/)).toBeInTheDocument();
    expect(screen.getByText(/2 subject\(s\)/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Download PDF/i }),
    ).toBeInTheDocument();
    expect(screen.queryByText("No reports sent yet")).not.toBeInTheDocument();
  });

  it("shows an empty state when no report has been sent", async () => {
    stubApi([]);
    renderCard();

    expect(await screen.findByText("No reports sent yet")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Download PDF/i }),
    ).not.toBeInTheDocument();
  });
});
