import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ToastProvider } from "@/context/ToastContext";
import { AdminManagement } from "@/pages/admin/AdminManagement";

let user = userEvent.setup({ delay: null });

const STUDENT = {
  student_id: "4UB26CS001",
  name: "Test Student",
  department_id: 1,
  department_name: "Computer Science and Engineering",
  section: "A",
  created_at: "2026-07-01T10:00:00+00:00",
  feedback_count: 2,
  is_active: true,
  recovery_email: "student.recovery@example.test",
};

const STUDENT_IMPACT = {
  entity_type: "student",
  student_id: STUDENT.student_id,
  name: STUDENT.name,
  department_id: 1,
  department_name: STUDENT.department_name,
  section: "A",
  is_active: true,
  graduated_at: null,
  deidentified_at: null,
  latest_enrollment: {
    academic_year: "2026-27",
    semester_number: 5,
    section: "A",
  },
  counts: { feedback: 2, answers: 10, enrollments: 1, password_reset_tokens: 0 },
  open_period_enrollments: [],
  blockers: [],
  can_delete: true,
  required_confirmation: STUDENT.student_id,
  export_window_minutes: 30,
  deletion_notice:
    "Student account and personal data are permanently deleted. Historical feedback is preserved without a student link.",
};

const EXPORT_PAYLOAD = {
  export_id: "abc123def456abc123def456abc123de",
  exported_at: "2026-07-03T10:05:00+00:00",
  entity_type: "student",
  counts: { feedback: 2 },
  feedback: [],
};

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

function requestBody(call: unknown): Record<string, unknown> {
  const init = (call as [RequestInfo | URL, RequestInit | undefined])[1];
  return JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
}

function mockStudentApis(overrides?: { impact?: unknown; deleteStatus?: number }) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    if (url.includes("/admin/students") && url.includes("/deletion-impact")) {
      return jsonResponse(overrides?.impact ?? STUDENT_IMPACT);
    }
    if (url.includes("/admin/lifecycle/students") && url.includes("/export")) {
      return jsonResponse(EXPORT_PAYLOAD, 200, {
        "Content-Disposition":
          "attachment; filename*=UTF-8''lifecycle-student-4UB26CS001-20260703-1005.json",
      });
    }
    if (url.includes("/admin/students") && method === "DELETE") {
      if (overrides?.deleteStatus && overrides.deleteStatus >= 400) {
        return jsonResponse({ detail: "Permanent deletion was refused." }, overrides.deleteStatus);
      }
      return jsonResponse({
        entity_type: "student",
        deleted: true,
        deleted_at: "2026-07-03T10:06:00+00:00",
        counts: STUDENT_IMPACT.counts,
        preserved: { feedback: 2, answers: 10 },
        audit_logs_removed: 1,
        message:
          "Student personal data was permanently deleted. Historical feedback, ratings and verbatim comments were preserved without a student link.",
      });
    }
    if (url.includes("/catalog/departments")) {
      return jsonResponse([{ id: 1, name: STUDENT.department_name, code: "CSE" }]);
    }
    if (url.includes("/admin/students")) {
      return jsonResponse({
        items: [STUDENT],
        total: 1,
        page: 1,
        page_size: 100,
      });
    }
    return jsonResponse({});
  });
}

beforeEach(() => {
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    writable: true,
    value: vi.fn(() => "blob:student-export"),
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    writable: true,
    value: vi.fn(),
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("administrator manual student deletion", () => {
  it("shows Delete Permanently alongside existing student actions", async () => {
    const fetchMock = mockStudentApis();
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ToastProvider>
        <AdminManagement section="students" />
      </ToastProvider>,
    );

    await screen.findByText("Test Student");
    expect(screen.getByRole("button", { name: "Edit" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "View submissions" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Archive" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete Permanently" })).toBeInTheDocument();
  });

  it("requires export, reason and exact typed USN before enabling deletion and submits the request", async () => {
    const fetchMock = mockStudentApis();
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ToastProvider>
        <AdminManagement section="students" />
      </ToastProvider>,
    );

    await screen.findByText("Test Student");
    await user.click(screen.getByRole("button", { name: "Delete Permanently" }));

    const dialog = await screen.findByRole("dialog", { name: /delete student permanently/i });
    expect(within(dialog).getByText(/Test Student/)).toBeInTheDocument();
    expect(within(dialog).getByText(/USN: 4UB26CS001/)).toBeInTheDocument();
    expect(within(dialog).getByText(/Computer Science and Engineering/)).toBeInTheDocument();
    expect(within(dialog).getByText(/Section A/)).toBeInTheDocument();
    expect(within(dialog).getByText(/Latest enrollment: 2026-27 semester 5/)).toBeInTheDocument();
    expect(within(dialog).getByText("This action cannot be undone")).toBeInTheDocument();
    expect(within(dialog).getByText("What happens to historical feedback")).toBeInTheDocument();

    const confirmButton = within(dialog).getByRole("button", { name: "Permanently Delete" });
    expect(confirmButton).toBeDisabled();

    await user.click(within(dialog).getByRole("button", { name: /download backup export/i }));
    await within(dialog).findByText(/export verified/i);

    await user.type(within(dialog).getByLabelText(/deletion reason/i), "Incorrect duplicate account.");
    await user.type(within(dialog).getByLabelText(/type 4UB26CS001 to confirm/i), "4UB26CS999");
    expect(confirmButton).toBeDisabled();

    await user.clear(within(dialog).getByLabelText(/type 4UB26CS001 to confirm/i));
    await user.type(within(dialog).getByLabelText(/type 4UB26CS001 to confirm/i), "4ub26cs001");
    await waitFor(() => expect(confirmButton).not.toBeDisabled());

    await user.click(confirmButton);

    await waitFor(() => {
      const deleteCall = fetchMock.mock.calls.find(
        ([input, init]) =>
          String(input).includes("/admin/students/4UB26CS001") &&
          (init as RequestInit | undefined)?.method === "DELETE",
      );
      expect(deleteCall).toBeTruthy();
      expect(requestBody(deleteCall)).toMatchObject({
        export_id: EXPORT_PAYLOAD.export_id,
        confirmation: "4ub26cs001",
        reason: "Incorrect duplicate account.",
        acknowledge_history: true,
      });
    });

    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: /delete student permanently/i })).not.toBeInTheDocument(),
    );
    expect(screen.getByText(/permanently deleted/i)).toBeInTheDocument();
  });

  it("keeps deletion disabled when the impact preview reports a blocker", async () => {
    const fetchMock = mockStudentApis({
      impact: {
        ...STUDENT_IMPACT,
        can_delete: false,
        blockers: [
          {
            code: "open_feedback_period",
            message:
              "The student is on a roster for a feedback period that is currently open: 2026-27 semester 5 CS501 section A. Wait for the period to close before permanent deletion.",
          },
        ],
      },
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ToastProvider>
        <AdminManagement section="students" />
      </ToastProvider>,
    );

    await screen.findByText("Test Student");
    await user.click(screen.getByRole("button", { name: "Delete Permanently" }));
    const dialog = await screen.findByRole("dialog", { name: /delete student permanently/i });

    expect(await within(dialog).findByText(/currently open/i)).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: /download backup export/i })).toBeDisabled();
    expect(within(dialog).getByRole("button", { name: "Permanently Delete" })).toBeDisabled();
  });

  it("cancels without sending a delete request", async () => {
    const fetchMock = mockStudentApis();
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ToastProvider>
        <AdminManagement section="students" />
      </ToastProvider>,
    );

    await screen.findByText("Test Student");
    await user.click(screen.getByRole("button", { name: "Delete Permanently" }));
    const dialog = await screen.findByRole("dialog", { name: /delete student permanently/i });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));

    expect(
      screen.queryByRole("dialog", { name: /delete student permanently/i }),
    ).not.toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([, init]) => init?.method === "DELETE"),
    ).toBe(false);
  });

  it("shows a server error inside the dialog and keeps the account", async () => {
    const fetchMock = mockStudentApis({ deleteStatus: 409 });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ToastProvider>
        <AdminManagement section="students" />
      </ToastProvider>,
    );

    await screen.findByText("Test Student");
    await user.click(screen.getByRole("button", { name: "Delete Permanently" }));
    const dialog = await screen.findByRole("dialog", { name: /delete student permanently/i });
    await user.click(within(dialog).getByRole("button", { name: /download backup export/i }));
    await within(dialog).findByText(/export verified/i);
    await user.type(within(dialog).getByLabelText(/deletion reason/i), "Incorrect duplicate account.");
    await user.type(within(dialog).getByLabelText(/type 4UB26CS001 to confirm/i), "4UB26CS001");
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: "Permanently Delete" })).not.toBeDisabled(),
    );
    await user.click(within(dialog).getByRole("button", { name: "Permanently Delete" }));

    expect(await within(dialog).findByText(/permanent deletion was refused/i)).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: /delete student permanently/i })).toBeInTheDocument();
  });
});
