import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";

import { ToastProvider } from "@/context/ToastContext";
import { FeedbackFormPage } from "@/pages/student/FeedbackForm";

const QUESTIONS = [
  { question_id: 1, question_text: "Explains concepts clearly" },
  { question_id: 2, question_text: "Has good subject knowledge" },
  { question_id: 3, question_text: "Encourages student participation" },
  { question_id: 4, question_text: "Uses practical examples" },
  { question_id: 5, question_text: "Completes the syllabus" },
];

const FORM = {
  offering: {
    offering_id: 1,
    academic_year: "2026-27",
    semester_number: 5,
    subject_code: "CS501",
    subject_name: "Data Structures",
    faculty_name: "Faculty Alpha",
    start_date: "2026-11-01",
    end_date: "2026-11-30",
    period_open: true,
  },
  questions: QUESTIONS,
  existing_feedback: null,
  editable: true,
};

function jsonResponse(body: unknown, status = 200) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    }),
  );
}

function stubFetch() {
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (init?.method === "POST" && url.endsWith("/api/students/me/feedback")) {
      return jsonResponse({ feedback_id: 99 }, 201);
    }
    if (url.endsWith("/api/students/me/feedback/1")) {
      return jsonResponse(FORM);
    }
    return jsonResponse({});
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderForm() {
  return render(
    <MemoryRouter initialEntries={["/student/feedback/1"]}>
      <ToastProvider>
        <Routes>
          <Route path="/student/feedback/:offeringId" element={<FeedbackFormPage />} />
          <Route path="/student" element={<div>Student dashboard</div>} />
        </Routes>
      </ToastProvider>
    </MemoryRouter>,
  );
}

async function rateEveryStatement() {
  await screen.findByText("Rate each statement");
  const excellent = screen.getAllByRole("button", { name: /Excellent/i });
  for (const button of excellent) {
    await userEvent.click(button);
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Student feedback comment section", () => {
  it("renders the simplified layout without the old heading or divider", async () => {
    stubFetch();
    renderForm();

    expect(
      await screen.findByRole("heading", { name: "Your comment" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Be specific and constructive. Between 10 and 1000 characters.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("What worked well, and what could be improved?"),
    ).not.toBeInTheDocument();
    expect(
      screen.getByPlaceholderText("Write your feedback here..."),
    ).toBeInTheDocument();
    expect(screen.getByText("0/1000 characters")).toBeInTheDocument();
  });

  it("updates the live character counter as the student types", async () => {
    stubFetch();
    renderForm();

    const textarea = await screen.findByRole("textbox", { name: "Your comment" });
    await userEvent.type(textarea, "Great teaching");
    expect(screen.getByText("14/1000 characters")).toBeInTheDocument();

    fireEvent.change(textarea, { target: { value: "" } });
    expect(screen.getByText("0/1000 characters")).toBeInTheDocument();
  });

  it("rejects comments shorter than 10 characters", async () => {
    const fetchMock = stubFetch();
    renderForm();

    await rateEveryStatement();
    const textarea = await screen.findByRole("textbox", { name: "Your comment" });
    await userEvent.type(textarea, "Short");
    await userEvent.click(
      screen.getByRole("button", { name: "Submit anonymous feedback" }),
    );

    expect(
      screen.getByText("Please write at least 10 characters in your comment."),
    ).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([, init]) => init?.method === "POST"),
    ).toBe(false);
  });

  it("rejects comments longer than 1000 characters", async () => {
    const fetchMock = stubFetch();
    renderForm();

    await rateEveryStatement();
    const textarea = await screen.findByRole("textbox", { name: "Your comment" });
    fireEvent.change(textarea, { target: { value: "a".repeat(1001) } });
    await userEvent.click(
      screen.getByRole("button", { name: "Submit anonymous feedback" }),
    );

    expect(
      screen.getByText("Comments cannot exceed 1000 characters."),
    ).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([, init]) => init?.method === "POST"),
    ).toBe(false);
    expect(textarea).toHaveAttribute("maxLength", "1000");
  });

  it("submits a valid comment with all ratings", async () => {
    const fetchMock = stubFetch();
    renderForm();

    await rateEveryStatement();
    const textarea = await screen.findByRole("textbox", { name: "Your comment" });
    const comment = "Clear explanations and useful practical examples.";
    await userEvent.type(textarea, comment);
    expect(
      screen.getByText(`${comment.length}/1000 characters`),
    ).toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", { name: "Submit anonymous feedback" }),
    );

    await waitFor(() => {
      const post = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
      expect(post).toBeDefined();
      const body = JSON.parse(String(post?.[1]?.body));
      expect(body.comment).toBe(comment);
      expect(body.ratings).toHaveLength(5);
      expect(body.offering_id).toBe(1);
    });
  });
});
