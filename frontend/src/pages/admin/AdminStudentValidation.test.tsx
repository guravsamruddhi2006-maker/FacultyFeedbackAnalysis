import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ToastProvider } from "@/context/ToastContext";
import { AdminManagement } from "@/pages/admin/AdminManagement";
import { AdminRostersPage } from "@/pages/admin/AdminRosters";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function requestBody(call: unknown): Record<string, unknown> {
  const init = (call as [RequestInfo | URL, RequestInit | undefined])[1];
  return JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("admin student USN validation", () => {
  it("rejects empty and malformed USNs before creating a student account", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/catalog/departments")) {
        return jsonResponse([{ id: 1, name: "Computer Science and Engineering", code: "CSE" }]);
      }
      if (url.includes("/admin/students") && init?.method === "POST") {
        return jsonResponse({ message: "Student account created." }, 201);
      }
      if (url.includes("/admin/students")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ToastProvider>
        <AdminManagement section="students" />
      </ToastProvider>,
    );
    await screen.findByRole("button", { name: /add student/i });
    fireEvent.click(screen.getByRole("button", { name: /add student/i }));
    await screen.findByRole("option", { name: /computer science/i });

    fireEvent.change(screen.getByLabelText("Full name"), { target: { value: "New Student" } });
    fireEvent.change(screen.getByLabelText("Department"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("Section"), { target: { value: "A" } });
    fireEvent.change(screen.getByLabelText("Temporary password"), {
      target: { value: "Student1Pass" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create student account" }));

    await screen.findByText(/usn is required/i);
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);

    fireEvent.change(screen.getByLabelText("Student ID / USN"), {
      target: { value: "4UB26CS01" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create student account" }));

    await screen.findByText(/usn must be 10 characters in the format 4UB26CS001/i);
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });

  it("normalizes the USN and reports a duplicate student account", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/catalog/departments")) {
        return jsonResponse([{ id: 1, name: "Computer Science and Engineering", code: "CSE" }]);
      }
      if (url.includes("/admin/students") && init?.method === "POST") {
        return jsonResponse({ detail: "A student with this USN already exists." }, 409);
      }
      if (url.includes("/admin/students")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 100 });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ToastProvider>
        <AdminManagement section="students" />
      </ToastProvider>,
    );
    await screen.findByRole("button", { name: /add student/i });
    fireEvent.click(screen.getByRole("button", { name: /add student/i }));
    await screen.findByRole("option", { name: /computer science/i });

    fireEvent.change(screen.getByLabelText("Student ID / USN"), {
      target: { value: " 4ub26cs001 " },
    });
    fireEvent.change(screen.getByLabelText("Full name"), { target: { value: "Duplicate Student" } });
    fireEvent.change(screen.getByLabelText("Department"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("Section"), { target: { value: "A" } });
    fireEvent.change(screen.getByLabelText("Temporary password"), {
      target: { value: "Student1Pass" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create student account" }));

    await screen.findByText(/a student with this usn already exists/i);
    const postCall = fetchMock.mock.calls.find(
      ([input, init]) =>
        String(input).includes("/admin/students") && (init as RequestInit | undefined)?.method === "POST",
    );
    expect(postCall).toBeTruthy();
    expect(requestBody(postCall)).toMatchObject({ student_id: "4UB26CS001" });
  });
});

describe("admin roster USN validation", () => {
  function mockCatalogAndRoster() {
    return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/catalog/academic-years")) {
        return jsonResponse([{ academic_year: "2026-27" }]);
      }
      if (url.includes("/catalog/semesters")) {
        return jsonResponse([{ semester_number: 5 }]);
      }
      if (url.includes("/catalog/subjects")) {
        return jsonResponse([
          { subject_code: "CS501", subject_name: "Data Structures", semester_number: 5 },
        ]);
      }
      if (url.includes("/admin/enrollments/bulk") && init?.method === "POST") {
        return jsonResponse({
          message: "Added students to the verified roster.",
          added_count: 2,
          skipped_existing: 0,
          unknown: [],
          inactive: [],
          section_mismatch: [],
        });
      }
      if (url.includes("/admin/enrollments") && init?.method === "POST") {
        return jsonResponse({ message: "Student added to the verified roster.", created: true }, 201);
      }
      if (url.includes("/admin/enrollments")) {
        return jsonResponse({
          scope: {
            subject_code: "CS501",
            subject_name: "Data Structures",
            academic_year: "2026-27",
            semester_number: 5,
            section: null,
          },
          items: [],
          total: 0,
          methodology: "Verified roster.",
        });
      }
      return jsonResponse({});
    });
  }

  it("rejects an invalid single USN before enrolling", async () => {
    const fetchMock = mockCatalogAndRoster();
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ToastProvider>
        <AdminRostersPage />
      </ToastProvider>,
    );
    const input = await screen.findByLabelText("Student USN");
    fireEvent.change(input, { target: { value: "invalid-usn" } });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /add to roster/i })).not.toBeDisabled(),
    );
    fireEvent.click(screen.getByRole("button", { name: /add to roster/i }));

    await screen.findByText(/usn must be 10 characters in the format 4UB26CS001/i);
    expect(
      fetchMock.mock.calls.some(
        ([inputUrl, init]) =>
          String(inputUrl).includes("/admin/enrollments") &&
          (init as RequestInit | undefined)?.method === "POST",
      ),
    ).toBe(false);
  });

  it("rejects invalid bulk USNs before enrolling", async () => {
    const fetchMock = mockCatalogAndRoster();
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ToastProvider>
        <AdminRostersPage />
      </ToastProvider>,
    );
    const textarea = await screen.findByLabelText("Student USNs");
    fireEvent.change(textarea, { target: { value: "4UB26CS001, bad-usn" } });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /add all to roster/i })).not.toBeDisabled(),
    );
    fireEvent.click(screen.getByRole("button", { name: /add all to roster/i }));

    await screen.findByText(/invalid usn format: bad-usn/i);
    expect(
      fetchMock.mock.calls.some(
        ([inputUrl, init]) =>
          String(inputUrl).includes("/admin/enrollments/bulk") &&
          (init as RequestInit | undefined)?.method === "POST",
      ),
    ).toBe(false);
  });

  it("normalizes and de-duplicates bulk USNs before enrolling", async () => {
    const fetchMock = mockCatalogAndRoster();
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ToastProvider>
        <AdminRostersPage />
      </ToastProvider>,
    );
    const textarea = await screen.findByLabelText("Student USNs");
    fireEvent.change(textarea, {
      target: { value: "4ub26cs001, 4UB26CS001\n4ub26cs002" },
    });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /add all to roster/i })).not.toBeDisabled(),
    );
    fireEvent.click(screen.getByRole("button", { name: /add all to roster/i }));

    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([inputUrl, init]) =>
            String(inputUrl).includes("/admin/enrollments/bulk") &&
            (init as RequestInit | undefined)?.method === "POST",
        ),
      ).toBe(true),
    );
    const postCall = fetchMock.mock.calls.find(
      ([inputUrl, init]) =>
        String(inputUrl).includes("/admin/enrollments/bulk") &&
        (init as RequestInit | undefined)?.method === "POST",
    );
    expect(requestBody(postCall)).toMatchObject({
      student_ids: ["4UB26CS001", "4UB26CS002"],
    });
  });
});
