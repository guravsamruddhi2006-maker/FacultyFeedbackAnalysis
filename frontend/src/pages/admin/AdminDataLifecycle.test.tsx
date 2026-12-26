import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ToastProvider } from "@/context/ToastContext";
import { AdminDataLifecycle } from "@/pages/admin/AdminDataLifecycle";

// Skip user-event's inter-event real-timer delays; they add seconds on Windows
// under parallel suite load without changing the events being exercised.
let user = userEvent.setup({ delay: null });

const STUDENT = {
  student_id: "4UB26CS001",
  name: "Test Student",
  department_id: 1,
  department_name: "Computer Science",
  section: "A",
  is_active: false,
  graduated_at: "2026-06-30T00:00:00+00:00",
  deidentified_at: null,
  feedback_count: 2,
  has_open_period_enrollment: false,
};

const FACULTY = {
  faculty_id: 7,
  name: "Faculty Alpha",
  email: "alpha@test.local",
  department_id: 1,
  department_name: "Computer Science",
  status: "inactive",
  departed_at: "2026-06-30T00:00:00+00:00",
  deidentified_at: null,
  offering_count: 2,
  response_count: 3,
  report_count: 1,
};

const STUDENT_IMPACT = {
  entity_type: "student",
  student_id: STUDENT.student_id,
  name: STUDENT.name,
  department_id: 1,
  department_name: STUDENT.department_name,
  section: "A",
  is_active: false,
  graduated_at: STUDENT.graduated_at,
  deidentified_at: null,
  counts: { feedback: 2, answers: 10, enrollments: 1, password_reset_tokens: 0 },
  open_period_enrollments: [],
  blockers: [],
  can_delete: true,
  can_deidentify: true,
  required_confirmation: STUDENT.student_id,
  export_window_minutes: 30,
  deletion_notice:
    "Personal and account data is permanently deleted. Historical feedback is preserved.",
  history: [
    {
      action: "student.graduation_confirm",
      actor_role: "admin",
      actor_id: "1",
      details: {},
      created_at: "2026-07-01T10:00:00+00:00",
    },
  ],
};

const FACULTY_IMPACT = {
  entity_type: "faculty",
  faculty_id: FACULTY.faculty_id,
  name: FACULTY.name,
  email: FACULTY.email,
  department_id: 1,
  department_name: FACULTY.department_name,
  status: "inactive",
  departed_at: FACULTY.departed_at,
  deidentified_at: null,
  counts: {
    offerings: 2,
    feedback: 3,
    answers: 15,
    selections: 2,
    subject_requests: 1,
    performance_reports: 1,
    password_reset_tokens: 0,
  },
  blockers: [],
  can_delete: true,
  can_deidentify: true,
  former_faculty_label: "Former Faculty Member 001",
  required_confirmation: FACULTY.email,
  export_window_minutes: 30,
  deletion_notice:
    "Personal and account data is permanently deleted. Historical feedback is preserved under a stable historical label.",
  history: [],
};

const STUDENT_DELETE_RESULT = {
  entity_type: "student",
  deleted: true,
  deleted_at: "2026-07-02T10:00:00+00:00",
  counts: { enrollments: 1 },
  preserved: { feedback: 2, answers: 10 },
  audit_logs_removed: 3,
  message: "Student record permanently deleted. Historical Feedback Preserved.",
};

const FACULTY_DELETE_RESULT = {
  entity_type: "faculty",
  deleted: true,
  deleted_at: "2026-07-02T10:00:00+00:00",
  former_faculty_id: 1,
  former_faculty_label: "Former Faculty Member 001",
  counts: { selections: 2, subject_requests: 1 },
  preserved: { offerings: 2, feedback: 3, answers: 15, performance_reports: 1 },
  audit_logs_removed: 4,
  message: "Faculty record permanently deleted. Historical Feedback Preserved.",
};

const CLEANUP_HISTORY = {
  items: [
    {
      action: "faculty.delete",
      actor_role: "admin",
      actor_id: "1",
      entity_type: "faculty",
      entity_id: null,
      details: {
        former_faculty_label: "Former Faculty Member 001",
        counts: { offerings: 2, feedback: 3, performance_reports: 1 },
      },
      created_at: "2026-07-02T10:00:00+00:00",
    },
  ],
};

const LEGACY_STUDENT = {
  entity_type: "student",
  student_id: "4UB25CS099",
  name: "Legacy Student",
  recovery_email: "legacy.student@example.test",
  department_id: 1,
  department_name: "Computer Science",
  section: "A",
  is_active: false,
  graduated_at: null,
  deidentified_at: "2026-01-10T10:00:00+00:00",
  remaining_personal_fields: ["student_id", "name", "recovery_email"],
  dependencies: {
    feedback: 1,
    answers: 5,
    enrollments: 1,
    password_reset_tokens: 0,
    audit_logs: 1,
  },
  open_period_enrollments: [],
  blockers: [],
  can_cleanup: true,
  required_confirmation: "4UB25CS099",
  preservation_notice:
    "Cleanup removes the remaining account fields. Feedback, ratings and verbatim comments are preserved without a student link; comments may still identify a person.",
};

const LEGACY_FACULTY = {
  entity_type: "faculty",
  faculty_id: 21,
  name: "Legacy Faculty",
  email: "legacy.faculty@test.local",
  department_id: 1,
  department_name: "Computer Science",
  status: "inactive",
  departed_at: null,
  deidentified_at: "2026-01-10T10:00:00+00:00",
  remaining_personal_fields: ["faculty_id", "name", "email"],
  dependencies: {
    offerings: 2,
    feedback: 1,
    answers: 5,
    selections: 1,
    subject_requests: 0,
    performance_reports: 1,
    password_reset_tokens: 0,
    audit_logs: 1,
  },
  open_period_offerings: [
    {
      academic_year: "2026-27",
      semester_number: 5,
      subject_code: "CS502",
      section: "A",
    },
  ],
  blockers: [
    {
      code: "open_feedback_period",
      message:
        "This faculty member owns offerings in a currently open feedback period: 2026-27 Semester 5 CS502 Section A.",
    },
  ],
  can_cleanup: false,
  required_confirmation: "legacy.faculty@test.local",
  preservation_notice:
    "Cleanup removes the remaining account fields. Offerings, feedback and reports are preserved under a stable historical label; comments may still identify a person.",
};

const LEGACY_PREVIEW = {
  generated_at: "2026-07-03T10:00:00+00:00",
  summary: { students: 1, faculty: 1, students_ready: 1, faculty_ready: 0 },
  students: [LEGACY_STUDENT],
  faculty: [LEGACY_FACULTY],
  automatic_deletion: false,
  requires_export_before_cleanup: true,
  notice:
    "Read-only preview of legacy Phase 1 pseudonymised records. Nothing is deleted automatically.",
};

const LEGACY_STUDENT_DELETE_RESULT = {
  entity_type: "student",
  deleted: true,
  deleted_at: "2026-07-03T11:00:00+00:00",
  counts: { enrollments: 1 },
  preserved: { feedback: 1, answers: 5 },
  audit_logs_removed: 1,
  legacy_phase1_cleanup: true,
  message: "Legacy student record cleaned up. Historical Feedback Preserved.",
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function file() {
  return new Response(
    JSON.stringify({
      export_id: "abc123def456abc123def456abc123de",
      exported_at: "2026-07-03T10:05:00+00:00",
      entity_type: "student",
      counts: { feedback: 1, answers: 5, enrollments: 1 },
    }),
    {
      status: 200,
      headers: {
        "Content-Type": "application/json",
        "Content-Disposition": "attachment; filename*=UTF-8''lifecycle-student.json",
      },
    },
  );
}

function stubApi(options: { deleteStatus?: number } = {}) {
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";

    if (url.includes("/admin/lifecycle/students/candidates")) {
      return Promise.resolve(json({ items: [STUDENT], total: 1 }));
    }
    if (url.includes("/admin/lifecycle/faculty/candidates")) {
      return Promise.resolve(json({ items: [FACULTY], total: 1 }));
    }
    if (url.includes("/admin/lifecycle/history")) {
      return Promise.resolve(json(CLEANUP_HISTORY));
    }
    if (url.includes("/admin/lifecycle/legacy/preview")) {
      return Promise.resolve(json(LEGACY_PREVIEW));
    }
    if (method === "DELETE" && url.includes("/admin/lifecycle/legacy/students/")) {
      return Promise.resolve(json(LEGACY_STUDENT_DELETE_RESULT));
    }
    if (method === "DELETE" && url.includes("/admin/lifecycle/legacy/faculty/")) {
      return Promise.resolve(json(FACULTY_DELETE_RESULT));
    }
    if (url.includes("/export")) {
      return Promise.resolve(file());
    }
    if (url.includes("/students/") && url.includes("/impact")) {
      return Promise.resolve(json(STUDENT_IMPACT));
    }
    if (url.includes("/faculty/") && url.includes("/impact")) {
      return Promise.resolve(json(FACULTY_IMPACT));
    }
    if (method === "POST" && url.includes("/graduation")) {
      return Promise.resolve(json({ message: "Graduation confirmed." }));
    }
    if (method === "DELETE" && url.includes("/graduation")) {
      return Promise.resolve(json({ message: "Graduation revoked." }));
    }
    if (method === "DELETE" && /\/admin\/lifecycle\/students\/[^/]+$/.test(url)) {
      if (options.deleteStatus && options.deleteStatus !== 200) {
        return Promise.resolve(
          json(
            {
              detail:
                "A successful export from this administrator account is required before permanent deletion.",
            },
            options.deleteStatus,
          ),
        );
      }
      return Promise.resolve(json(STUDENT_DELETE_RESULT));
    }
    if (method === "DELETE" && /\/admin\/lifecycle\/faculty\/[^/]+$/.test(url)) {
      return Promise.resolve(json(FACULTY_DELETE_RESULT));
    }
    return Promise.resolve(json({ detail: `Unexpected ${method} ${url}` }, 500));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderPage() {
  return render(
    <ToastProvider>
      <AdminDataLifecycle />
    </ToastProvider>,
  );
}

async function openStudentPreview() {
  await screen.findAllByText("Test Student");
  await user.click(screen.getAllByRole("button", { name: "Preview" })[0]);
  await screen.findByText(/Cleanup preview · Test Student/);
  await screen.findByText("Ready for permanent deletion");
}

async function exportData() {
  await user.click(screen.getByRole("button", { name: "Export data" }));
  await screen.findByText(/Export downloaded/);
}

async function fillStudentConfirmation() {
  fireEvent.change(
    screen.getByLabelText("Type the student USN to confirm permanent deletion"),
    { target: { value: STUDENT.student_id } },
  );
  fireEvent.change(screen.getByLabelText("Reason"), {
    target: { value: "Graduated and left the college." },
  });
  await user.click(screen.getByRole("checkbox"));
}

beforeEach(() => {
  user = userEvent.setup({ delay: null });
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: vi.fn(() => "blob:lifecycle"),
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

describe("AdminDataLifecycle", () => {
  it("shows student graduation cleanup and faculty departure cleanup on separate tabs", async () => {
    stubApi();
    renderPage();

    expect(await screen.findByText("Graduated")).toBeInTheDocument();
    expect(screen.getByText("4UB26CS001")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Student Graduation Cleanup" })).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Faculty Departure Cleanup" }));

    expect(await screen.findByText("Faculty Alpha")).toBeInTheDocument();
    expect(screen.getAllByText("Departure confirmed").length).toBeGreaterThan(0);
  });

  it("previews records to delete and historical feedback preserved before any change", async () => {
    stubApi();
    renderPage();
    await openStudentPreview();

    expect(screen.getByText("Will be permanently deleted")).toBeInTheDocument();
    expect(screen.getByText("Historical Feedback Preserved")).toBeInTheDocument();
    expect(screen.getByText("Student account and profile")).toBeInTheDocument();
    expect(screen.getByText("Roster entries")).toBeInTheDocument();
    expect(screen.getByText("Feedback submissions")).toBeInTheDocument();
    expect(screen.getByText("Rating answers")).toBeInTheDocument();
    expect(screen.getByText(/Permanent deletion cannot be undone/)).toBeInTheDocument();
    expect(screen.getByText(/Personal and account data is permanently deleted/)).toBeInTheDocument();
    expect(screen.getByText("Record lifecycle history")).toBeInTheDocument();
    expect(screen.getByText("student.graduation_confirm")).toBeInTheDocument();
  });

  it("shows the stable historical faculty label and preserved counts for faculty cleanup", async () => {
    stubApi();
    renderPage();
    await screen.findByText("Graduated");
    await user.click(screen.getByRole("tab", { name: "Faculty Departure Cleanup" }));
    await screen.findByText("Faculty Alpha");
    await user.click(screen.getAllByRole("button", { name: "Preview" })[0]);
    await screen.findByText(/Cleanup preview · Faculty Alpha/);

    expect(
      await screen.findByText("Former Faculty Member 001"),
    ).toBeInTheDocument();
    expect(screen.getByText("Historical faculty label")).toBeInTheDocument();
    expect(screen.getByText("Course offerings")).toBeInTheDocument();
    expect(screen.getByText("Performance reports")).toBeInTheDocument();
  });

  it("keeps the confirmation button disabled until export, typed confirmation and acknowledgement", async () => {
    stubApi();
    renderPage();
    await openStudentPreview();

    await exportData();
    await user.click(screen.getByRole("button", { name: "Permanently Delete" }));

    const dialog = await screen.findByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: "Permanently Delete" });
    expect(confirm).toBeDisabled();

    const confirmInput = within(dialog).getByLabelText(
      "Type the student USN to confirm permanent deletion",
    );
    fireEvent.change(confirmInput, { target: { value: "WRONG-USN" } });
    fireEvent.change(within(dialog).getByLabelText("Reason"), {
      target: { value: "Graduated and left the college." },
    });
    await user.click(within(dialog).getByRole("checkbox"));
    expect(confirm).toBeDisabled();

    fireEvent.change(confirmInput, { target: { value: STUDENT.student_id } });
    expect(confirm).toBeEnabled();
  });

  it("refuses permanent deletion when no export has been downloaded", async () => {
    stubApi();
    renderPage();
    await openStudentPreview();

    await user.click(screen.getByRole("button", { name: "Permanently Delete" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(
      within(dialog).getByLabelText("Type the student USN to confirm permanent deletion"),
      { target: { value: STUDENT.student_id } },
    );
    fireEvent.change(within(dialog).getByLabelText("Reason"), {
      target: { value: "Graduated and left the college." },
    });
    await user.click(within(dialog).getByRole("checkbox"));

    expect(within(dialog).getByRole("button", { name: "Permanently Delete" })).toBeDisabled();
    expect(within(dialog).getByText(/No verified export/)).toBeInTheDocument();
  });

  it("submits the export identifier with the permanent deletion request and shows preserved counts", async () => {
    const fetchMock = stubApi();
    renderPage();
    await openStudentPreview();
    await exportData();

    await user.click(screen.getByRole("button", { name: "Permanently Delete" }));
    const dialog = await screen.findByRole("dialog");
    await fillStudentConfirmation();
    await user.click(within(dialog).getByRole("button", { name: "Permanently Delete" }));

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(
        ([url, init]) =>
          /\/admin\/lifecycle\/students\/[^/]+$/.test(String(url)) &&
          (init as RequestInit | undefined)?.method === "DELETE",
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(String((call?.[1] as RequestInit).body))).toMatchObject({
        export_id: "abc123def456abc123def456abc123de",
        confirmation: STUDENT.student_id,
        reason: "Graduated and left the college.",
        acknowledge_history: true,
      });
    });
    expect(await screen.findByText("Permanent deletion completed")).toBeInTheDocument();
    expect(
      screen.getByText(/2 feedback submissions and 10 rating answers preserved without a student link/),
    ).toBeInTheDocument();
  });

  it("submits faculty permanent deletion and reports the historical label", async () => {
    const fetchMock = stubApi();
    renderPage();
    await screen.findByText("Graduated");
    await user.click(screen.getByRole("tab", { name: "Faculty Departure Cleanup" }));
    await screen.findByText("Faculty Alpha");
    await user.click(screen.getAllByRole("button", { name: "Preview" })[0]);
    await screen.findByText(/Cleanup preview · Faculty Alpha/);
    await user.click(screen.getByRole("button", { name: "Export data" }));
    await screen.findByText(/Export downloaded/);

    await user.click(screen.getByRole("button", { name: "Permanently Delete" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(
      within(dialog).getByLabelText("Type the faculty email to confirm permanent deletion"),
      { target: { value: FACULTY.email } },
    );
    fireEvent.change(within(dialog).getByLabelText("Reason"), {
      target: { value: "Faculty member departed." },
    });
    await user.click(within(dialog).getByRole("checkbox"));
    await user.click(within(dialog).getByRole("button", { name: "Permanently Delete" }));

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(
        ([url, init]) =>
          /\/admin\/lifecycle\/faculty\/[^/]+$/.test(String(url)) &&
          (init as RequestInit | undefined)?.method === "DELETE",
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(String((call?.[1] as RequestInit).body))).toMatchObject({
        export_id: "abc123def456abc123def456abc123de",
        confirmation: FACULTY.email,
        reason: "Faculty member departed.",
        acknowledge_history: true,
      });
    });

    expect(await screen.findByText("Permanent deletion completed")).toBeInTheDocument();
    expect(
      screen.getByText(/preserved under Former Faculty Member 001/),
    ).toBeInTheDocument();
    expect(screen.getByText("Former Faculty Member 001")).toBeInTheDocument();
  });

  it("renders non-identifying cleanup history", async () => {
    stubApi();
    renderPage();

    expect(await screen.findByText("Cleanup history")).toBeInTheDocument();
    expect(
      await screen.findByText(/Former Faculty Member 001 · 2 offerings, 3 feedback and 1 reports preserved/),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Faculty Departure Cleanup").length).toBeGreaterThan(0);
  });

  it("surfaces backend refusals instead of reporting success", async () => {
    stubApi({ deleteStatus: 409 });
    renderPage();
    await openStudentPreview();
    await exportData();

    await user.click(screen.getByRole("button", { name: "Permanently Delete" }));
    const dialog = await screen.findByRole("dialog");
    await fillStudentConfirmation();
    await user.click(within(dialog).getByRole("button", { name: "Permanently Delete" }));

    expect(
      await screen.findByText(/successful export from this administrator account is required/i),
    ).toBeInTheDocument();
    expect(screen.queryByText("Permanent deletion completed")).not.toBeInTheDocument();
  });

  it("previews legacy Phase 1 personal fields and dependencies without deleting anything", async () => {
    const fetchMock = stubApi();
    renderPage();

    expect(await screen.findByText("Legacy Phase 1 records")).toBeInTheDocument();
    expect(screen.getByText(/Legacy Student/)).toBeInTheDocument();
    expect(screen.getByText(/Legacy Faculty/)).toBeInTheDocument();
    expect(screen.getByText("recovery_email")).toBeInTheDocument();
    expect(screen.getByText(/feedback 1 · answers 5 · enrollments 1/)).toBeInTheDocument();
    expect(screen.getByText(/Cleanup is currently blocked/)).toBeInTheDocument();
    expect(screen.getByText(/CS502 Section A/)).toBeInTheDocument();

    const cleanupButtons = screen.getAllByRole("button", { name: "Legacy cleanup" });
    expect(cleanupButtons[0]).toBeEnabled();
    expect(cleanupButtons[1]).toBeDisabled();

    const deleteCalls = fetchMock.mock.calls.filter(
      ([, init]) => (init as RequestInit | undefined)?.method === "DELETE",
    );
    expect(deleteCalls).toHaveLength(0);
  });

  it("requires an export, typed confirmation and both acknowledgements for legacy cleanup", async () => {
    const fetchMock = stubApi();
    renderPage();
    await screen.findByText("Legacy Student");

    await user.click(screen.getAllByRole("button", { name: "Export backup" })[0]);
    await screen.findByText(/Export downloaded/);

    await user.click(screen.getAllByRole("button", { name: "Legacy cleanup" })[0]);
    const dialog = await screen.findByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: "Clean Up Legacy Record" });
    expect(confirm).toBeDisabled();
    expect(within(dialog).getByText(/Feedback, ratings and verbatim comments are preserved/)).toBeInTheDocument();
    expect(within(dialog).getByText(/Export verified/)).toBeInTheDocument();
    expect(within(dialog).getByText(/abc123def456abc123def456abc123de/)).toBeInTheDocument();
    expect(within(dialog).getByText(/feedback 1/)).toBeInTheDocument();
    expect(
      within(dialog).getByText(/Open the downloaded JSON and verify it contains this record/),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByText(/database cleanup itself cannot be undone/),
    ).toBeInTheDocument();

    const legacyConfirmation = within(dialog).getByLabelText(
      "Type the student USN to confirm legacy cleanup",
    );
    fireEvent.change(legacyConfirmation, { target: { value: "WRONG-USN" } });
    fireEvent.change(within(dialog).getByLabelText("Reason"), {
      target: { value: "Legacy Phase 1 record reviewed." },
    });
    const checkboxes = within(dialog).getAllByRole("checkbox");
    await user.click(checkboxes[0]);
    await user.click(checkboxes[1]);
    expect(confirm).toBeDisabled();

    fireEvent.change(legacyConfirmation, { target: { value: LEGACY_STUDENT.student_id } });
    expect(confirm).toBeEnabled();

    await user.click(confirm);
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(
        ([url, init]) =>
          String(url).includes(`/admin/lifecycle/legacy/students/${LEGACY_STUDENT.student_id}`) &&
          (init as RequestInit | undefined)?.method === "DELETE",
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(String((call?.[1] as RequestInit).body))).toMatchObject({
        export_id: "abc123def456abc123def456abc123de",
        confirmation: LEGACY_STUDENT.student_id,
        reason: "Legacy Phase 1 record reviewed.",
        acknowledge_history: true,
        acknowledge_dependencies: true,
      });
    });
    expect(
      (await screen.findAllByText("Legacy student record cleaned up. Historical Feedback Preserved.")).length,
    ).toBeGreaterThan(0);
  });
});
