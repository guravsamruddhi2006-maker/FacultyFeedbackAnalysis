import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ToastProvider } from "@/context/ToastContext";
import { AdminFacultyAssignments } from "@/pages/admin/AdminFacultyAssignments";
import type { FacultyAssignment, FacultyMember, Subject } from "@/lib/types";

const FACULTY: FacultyMember[] = [
  {
    faculty_id: 7,
    name: "Faculty Alpha",
    email: "alpha@test.local",
    department_id: 1,
    status: "approved",
  },
];

const SUBJECTS: Subject[] = [
  { subject_code: "CS501", subject_name: "Data Structures", semester_number: 5 },
];

function assignment(overrides: Partial<FacultyAssignment> = {}): FacultyAssignment {
  return {
    selection_id: 1,
    faculty_id: 7,
    faculty_name: "Faculty Alpha",
    faculty_email: "alpha@test.local",
    subject_code: "CS501",
    subject_name: "Data Structures",
    academic_year: "2026-27",
    semester_number: 5,
    section: "A",
    is_active: true,
    origin: "admin",
    response_count: 1,
    offering_id: 3,
    ...overrides,
  };
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function stubApi(assignments: FacultyAssignment[] = [assignment()]) {
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    if (url.includes("/admin/faculty?page_size=100")) {
      return Promise.resolve(json({ items: FACULTY, total: FACULTY.length }));
    }
    if (url.includes("/catalog/subjects")) return Promise.resolve(json(SUBJECTS));
    if (url.includes("/catalog/academic-years")) {
      return Promise.resolve(json([{ academic_year: "2026-27" }]));
    }
    if (url.includes("/catalog/semesters")) {
      return Promise.resolve(json([{ semester_number: 5 }]));
    }
    if (url.includes("/admin/faculty-selections") && method === "GET") {
      return Promise.resolve(json(assignments));
    }
    if (url.includes("/admin/faculty-selections") && method === "POST") {
      return Promise.resolve(json({ message: "Assignment created." }, 201));
    }
    if (url.includes("/admin/faculty-selections") && method === "PATCH") {
      return Promise.resolve(json({ message: "Section corrected to B." }));
    }
    if (url.includes("/admin/faculty-selections") && method === "DELETE") {
      return Promise.resolve(json({ message: "Assignment removed." }));
    }
    return Promise.resolve(json({ detail: `Unexpected ${method} ${url}` }, 500));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderPage() {
  return render(
    <ToastProvider>
      <AdminFacultyAssignments />
    </ToastProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("AdminFacultyAssignments", () => {
  it("shows section badges and warns about legacy assignments without a section", async () => {
    stubApi([
      assignment(),
      assignment({
        selection_id: 2,
        subject_code: "CS502",
        subject_name: "Operating Systems",
        section: null,
      }),
    ]);
    renderPage();

    expect((await screen.findAllByText("Faculty Alpha")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Section A").length).toBeGreaterThan(0);
    expect(screen.getByText("Not assigned")).toBeInTheDocument();
    expect(
      screen.getByText(/Legacy assignments need a section/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/CS502/)).toBeInTheDocument();
  });

  it("creates an assignment with the selected section", async () => {
    const fetchMock = stubApi();
    renderPage();
    await screen.findAllByText("Faculty Alpha");

    await userEvent.selectOptions(screen.getByLabelText("Faculty"), "7");
    await userEvent.selectOptions(screen.getByLabelText("Subject"), "CS501");
    await userEvent.selectOptions(screen.getByLabelText("Academic year"), "2026-27");
    await userEvent.selectOptions(screen.getByLabelText("Semester"), "5");
    await userEvent.selectOptions(screen.getByLabelText("Section"), "B");
    await userEvent.click(screen.getByRole("button", { name: "Create assignment" }));

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).endsWith("/admin/faculty-selections") &&
          (init as RequestInit | undefined)?.method === "POST",
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(String((call?.[1] as RequestInit).body))).toMatchObject({
        faculty_id: 7,
        subject_code: "CS501",
        academic_year: "2026-27",
        semester_number: 5,
        section: "B",
      });
    });
  });

  it("corrects a legacy section through the dedicated endpoint", async () => {
    const fetchMock = stubApi([assignment({ section: null })]);
    renderPage();
    await screen.findAllByText("Faculty Alpha");

    await userEvent.click(screen.getByRole("button", { name: "Set section" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.selectOptions(within(dialog).getByLabelText("Section"), "B");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save section" }));

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).includes("/admin/faculty-selections/1/section") &&
          (init as RequestInit | undefined)?.method === "PATCH",
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(String((call?.[1] as RequestInit).body))).toEqual({
        section: "B",
      });
    });
  });

  it("removes an assignment after confirmation", async () => {
    const fetchMock = stubApi();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderPage();
    await screen.findAllByText("Faculty Alpha");

    await userEvent.click(screen.getByRole("button", { name: "Remove" }));

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).includes("/admin/faculty-selections/1") &&
          (init as RequestInit | undefined)?.method === "DELETE",
      );
      expect(call).toBeTruthy();
    });
  });
});
