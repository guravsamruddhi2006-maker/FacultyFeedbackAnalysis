import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

import { ToastProvider } from "@/context/ToastContext";
import { FacultyCompletionPage } from "@/pages/faculty/FacultyCompletion";
import type { CompletionSummary, FacultySelection } from "@/lib/types";

const SELECTION: FacultySelection = {
  selection_id: 1,
  faculty_id: 7,
  subject_code: "CS501",
  subject_name: "Data Structures",
  academic_year: "2026-27",
  semester_number: 5,
  section: "A",
  is_active: true,
  offering_id: 3,
  response_count: 1,
  period_open: true,
};

function completion(overrides: Partial<CompletionSummary> = {}): CompletionSummary {
  return {
    subject_code: "CS501",
    subject_name: "Data Structures",
    academic_year: "2026-27",
    semester_number: 5,
    section: "A",
    period: { start_date: "2026-11-01", end_date: "2026-11-30", is_open: true },
    roster_available: true,
    eligible_count: 2,
    submitted_count: 1,
    pending_count: 1,
    completion_percentage: 50,
    pending_students: [
      {
        student_id: "4UB26CS002",
        name: "Beta Student",
        department_name: "Computer Science and Engineering",
      },
    ],
    privacy_notice:
      "Completion tracking shows only whether a student submitted. Faculty never see who submitted which rating or comment.",
    methodology:
      "Counts use the verified class roster for this subject, year and semester.",
    ...overrides,
  };
}

function stubApi(summary: CompletionSummary) {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      const body = url.includes("/faculty/me/completion") ? summary : [SELECTION];
      return Promise.resolve(
        new Response(JSON.stringify(body), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    }),
  );
}

function renderPage() {
  return render(
    <MemoryRouter>
      <ToastProvider>
        <FacultyCompletionPage />
      </ToastProvider>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("FacultyCompletionPage", () => {
  it("shows completion counts and only the pending students", async () => {
    stubApi(completion());
    renderPage();

    expect(
      await screen.findByText("Students Who Have Not Submitted Feedback"),
    ).toBeInTheDocument();
    expect(await screen.findByText("Beta Student")).toBeInTheDocument();
    expect(screen.getByText("4UB26CS002")).toBeInTheDocument();
    expect(screen.getByText("Computer Science and Engineering")).toBeInTheDocument();
    expect(screen.getByText("S.No")).toBeInTheDocument();
    expect(screen.getByText("Department")).toBeInTheDocument();
    expect(screen.getByText("50.0%")).toBeInTheDocument();
    expect(screen.getByText("1 / 2 (50.0%)")).toBeInTheDocument();

    // The submitted student and feedback content must never appear.
    expect(screen.queryByText("4UB26CS001")).not.toBeInTheDocument();
    expect(screen.queryByText(/The private comment/)).not.toBeInTheDocument();

    expect(
      screen.getByRole("button", { name: /Download pending PDF/i }),
    ).toBeEnabled();
    expect(screen.getByRole("button", { name: /Download CSV/i })).toBeEnabled();
    expect(
      screen.getByRole("button", { name: /Share reminder on WhatsApp/i }),
    ).toBeEnabled();
  });

  it("shows the pending list inline for review before it is copied", async () => {
    stubApi(completion());
    renderPage();

    const review = await screen.findByRole("button", { name: /Review pending list/i });
    expect(review).toHaveAttribute("aria-expanded", "false");

    await userEvent.click(review);

    const preview = (await screen.findByLabelText(
      "Pending list preview",
    )) as HTMLTextAreaElement;
    expect(review).toHaveAttribute("aria-expanded", "true");
    expect(preview.value).toContain("Students Who Have Not Submitted Feedback");
    expect(preview.value).toContain("4UB26CS002 — Beta Student");
    expect(preview.value).toContain("contains student names and USNs");
    // The submitted student must never appear in the review list either.
    expect(preview.value).not.toContain("4UB26CS001");
  });

  it("shows an explicit empty state when everyone has submitted", async () => {
    stubApi(
      completion({
        submitted_count: 2,
        pending_count: 0,
        completion_percentage: 100,
        pending_students: [],
      }),
    );
    renderPage();

    expect(await screen.findByText("Everyone has submitted")).toBeInTheDocument();
    expect(screen.getByText("2 / 2 (100.0%)")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Review pending list/i }),
    ).toBeInTheDocument();
  });

  it("warns when no feedback period is configured", async () => {
    stubApi(completion({ period: null }));
    renderPage();

    expect(
      await screen.findByText("Feedback period not configured"),
    ).toBeInTheDocument();
    expect(screen.getByText("No feedback period")).toBeInTheDocument();
  });

  it("disables exports and explains when no verified roster exists", async () => {
    stubApi(
      completion({
        roster_available: false,
        eligible_count: 0,
        submitted_count: 0,
        pending_count: 0,
        completion_percentage: 0,
        pending_students: [],
      }),
    );
    renderPage();

    expect(
      await screen.findByText("No enrolled students on the verified roster"),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Download pending PDF/i }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Download CSV/i }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Share reminder on WhatsApp/i }),
    ).not.toBeInTheDocument();
  });
});
