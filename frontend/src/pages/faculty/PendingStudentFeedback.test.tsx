import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ToastProvider } from "@/context/ToastContext";
import { PendingStudentFeedbackCard } from "@/pages/faculty/PendingStudentFeedback";
import type { FacultySelection } from "@/lib/types";

interface PendingStudentsResponse {
  subject_code: string;
  subject_name: string;
  academic_year: string;
  semester_number: number;
  roster_available: boolean;
  eligible_count: number;
  pending_count: number;
  pending_students: Array<{ name: string; student_id: string }>;
}

function selection(overrides: Partial<FacultySelection> = {}): FacultySelection {
  return {
    selection_id: 1,
    faculty_id: 7,
    subject_code: "CS501",
    subject_name: "Data Structures",
    academic_year: "2026-27",
    semester_number: 5,
    section: "A",
    is_active: true,
    offering_id: 1,
    response_count: 0,
    period_open: true,
    ...overrides,
  };
}

function pending(
  overrides: Partial<PendingStudentsResponse> = {},
): PendingStudentsResponse {
  return {
    subject_code: "CS501",
    subject_name: "Data Structures",
    academic_year: "2026-27",
    semester_number: 5,
    roster_available: true,
    eligible_count: 2,
    pending_count: 1,
    pending_students: [{ name: "Second Student", student_id: "4UB26CS002" }],
    ...overrides,
  };
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function stubApi({
  selections = [selection()],
  pendingResponse = pending(),
  pendingStatus = 200,
}: {
  selections?: FacultySelection[];
  pendingResponse?: PendingStudentsResponse | { detail: string };
  pendingStatus?: number;
} = {}) {
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/faculty/me/selections")) return Promise.resolve(json(selections));
    if (url.includes("/reports/faculty/me/pending-students")) {
      return Promise.resolve(
        new Response("pdf", {
          status: 200,
          headers: {
            "Content-Type": "application/pdf",
            "Content-Disposition": 'attachment; filename="pending-students.pdf"',
          },
        }),
      );
    }
    if (url.includes("/faculty/me/pending-students")) {
      return Promise.resolve(json(pendingResponse, pendingStatus));
    }
    return Promise.resolve(json({ detail: "Unexpected request." }, 500));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderCard() {
  return render(
    <ToastProvider>
      <PendingStudentFeedbackCard />
    </ToastProvider>,
  );
}

const originalCreateObjectURL = URL.createObjectURL;
const originalRevokeObjectURL = URL.revokeObjectURL;

afterEach(() => {
  vi.unstubAllGlobals();
  URL.createObjectURL = originalCreateObjectURL;
  URL.revokeObjectURL = originalRevokeObjectURL;
});

describe("PendingStudentFeedbackCard", () => {
  it("shows only Student Name and Student ID under the required heading", async () => {
    stubApi();
    renderCard();

    expect(
      await screen.findByText("Students Who Have Not Submitted Feedback"),
    ).toBeInTheDocument();
    expect(await screen.findByText("Second Student")).toBeInTheDocument();
    expect(screen.getByText("4UB26CS002")).toBeInTheDocument();

    const headers = screen.getAllByRole("columnheader");
    expect(headers.map((header) => header.textContent)).toEqual([
      "Student Name",
      "Student ID",
    ]);
    expect(screen.queryByRole("columnheader", { name: /status/i })).not.toBeInTheDocument();
    expect(screen.queryByText("Department")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Download PDF/i })).toBeInTheDocument();
  });

  it("shows the empty state and hides the PDF action when everyone submitted", async () => {
    stubApi({
      pendingResponse: pending({
        eligible_count: 2,
        pending_count: 0,
        pending_students: [],
      }),
    });
    renderCard();

    expect(
      await screen.findByText(
        "All registered students have submitted their feedback for this subject.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Download PDF/i }),
    ).not.toBeInTheDocument();
  });

  it("handles faculty with no assigned subjects", async () => {
    stubApi({ selections: [] });
    renderCard();

    expect(await screen.findByText("No subjects assigned")).toBeInTheDocument();
    expect(screen.queryByLabelText("Subject")).not.toBeInTheDocument();
  });

  it("reloads the pending list when the selected subject changes", async () => {
    const selections = [
      selection(),
      selection({
        selection_id: 2,
        subject_code: "CS503",
        subject_name: "Database Systems",
      }),
    ];
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/faculty/me/selections")) {
        return Promise.resolve(json(selections));
      }
      if (url.includes("/faculty/me/pending-students")) {
        const body = url.includes("CS503")
          ? pending({
              subject_code: "CS503",
              subject_name: "Database Systems",
              pending_students: [
                { name: "Third Student", student_id: "4UB26CS003" },
              ],
            })
          : pending();
        return Promise.resolve(json(body));
      }
      return Promise.resolve(json({ detail: "Unexpected request." }, 500));
    });
    vi.stubGlobal("fetch", fetchMock);
    renderCard();

    expect(await screen.findByText("Second Student")).toBeInTheDocument();

    await userEvent.selectOptions(
      screen.getByLabelText("Subject"),
      "CS503|2026-27|5|A",
    );

    expect(await screen.findByText("Third Student")).toBeInTheDocument();
    expect(screen.queryByText("Second Student")).not.toBeInTheDocument();
  });

  it("shows an error when the pending list cannot be loaded", async () => {
    stubApi({
      selections: [selection()],
      pendingStatus: 500,
      pendingResponse: { detail: "Unable to load pending students." },
    });
    renderCard();

    expect(
      await screen.findByText("Unable to load pending students."),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Download PDF/i }),
    ).not.toBeInTheDocument();
  });

  it("downloads the PDF for the selected subject", async () => {
    URL.createObjectURL = vi.fn(() => "blob:mock");
    URL.revokeObjectURL = vi.fn();
    const anchorClick = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    const fetchMock = stubApi();
    renderCard();

    const download = await screen.findByRole("button", { name: /Download PDF/i });
    await userEvent.click(download);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining(
          "/reports/faculty/me/pending-students?subject_code=CS501",
        ),
        expect.anything(),
      );
    });
    anchorClick.mockRestore();
  });
});
