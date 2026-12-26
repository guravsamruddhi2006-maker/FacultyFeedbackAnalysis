import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import type { ReactNode } from "react";

import { AuthProvider } from "@/context/AuthContext";
import { ToastProvider } from "@/context/ToastContext";
import { AdminSetupPage, LoginPage, RegisterPage } from "@/pages/AuthPages";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPage(page: ReactNode) {
  return render(
    <AuthProvider>
      <ToastProvider>
        <MemoryRouter>{page}</MemoryRouter>
      </ToastProvider>
    </AuthProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("authentication pages", () => {
  it("does not show marketing copy on the sign-in page", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ completed: false })));
    renderPage(<LoginPage />);

    expect(screen.getByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.getByText("FacultyInsight")).toBeInTheDocument();
    expect(screen.queryByText(/Turning student feedback/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Better teaching, together/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Academic feedback platform/i)).not.toBeInTheDocument();
    await screen.findByText("Create the first admin");
  });

  it("hides the first-admin link once setup is complete", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ completed: true }));
    vi.stubGlobal("fetch", fetchMock);
    renderPage(<LoginPage />);

    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(screen.queryByText("Create the first admin")).not.toBeInTheDocument();
  });

  it("replaces the setup form with a sign-in option when setup is complete", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ completed: true })));
    renderPage(<AdminSetupPage />);

    expect(await screen.findByRole("heading", { name: "Setup already completed" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create administrator" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Go to sign in" })).toBeInTheDocument();
  });

  it("shows the setup form only while setup is still required", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ completed: false })));
    renderPage(<AdminSetupPage />);

    expect(await screen.findByRole("button", { name: "Create administrator" })).toBeInTheDocument();
  });

  it("toggles the sign-in password without changing its value", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ completed: true })));
    renderPage(<LoginPage />);

    const password = screen.getByLabelText("Password") as HTMLInputElement;
    fireEvent.change(password, { target: { value: "Secret1Pass" } });
    expect(password).toHaveAttribute("type", "password");

    fireEvent.click(screen.getByRole("button", { name: "Show password" }));
    expect(password).toHaveAttribute("type", "text");
    expect(password.value).toBe("Secret1Pass");

    fireEvent.click(screen.getByRole("button", { name: "Hide password" }));
    expect(password).toHaveAttribute("type", "password");
    expect(password.value).toBe("Secret1Pass");
  });

  it("toggles registration password fields independently", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse([])));
    renderPage(<RegisterPage kind="student" />);

    const password = screen.getByLabelText("Password") as HTMLInputElement;
    const confirmPassword = screen.getByLabelText("Confirm password") as HTMLInputElement;
    fireEvent.change(password, { target: { value: "Secret1Pass" } });
    fireEvent.change(confirmPassword, { target: { value: "Secret1Pass" } });

    const [firstToggle] = screen.getAllByRole("button", { name: "Show password" });
    fireEvent.click(firstToggle);

    expect(password).toHaveAttribute("type", "text");
    expect(confirmPassword).toHaveAttribute("type", "password");
    expect(password.value).toBe("Secret1Pass");
    expect(confirmPassword.value).toBe("Secret1Pass");
  });

  it("toggles setup password fields independently", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ completed: false })));
    renderPage(<AdminSetupPage />);

    const password = await screen.findByLabelText("Password");
    const confirmPassword = screen.getByLabelText("Confirm password");
    fireEvent.change(password, { target: { value: "Secret1Pass" } });
    fireEvent.change(confirmPassword, { target: { value: "Secret1Pass" } });

    const [, secondToggle] = screen.getAllByRole("button", { name: "Show password" });
    fireEvent.click(secondToggle);

    expect(password).toHaveAttribute("type", "password");
    expect(confirmPassword).toHaveAttribute("type", "text");
    expect(password).toHaveValue("Secret1Pass");
    expect(confirmPassword).toHaveValue("Secret1Pass");
  });

  it("validates and normalizes the student USN before sign-in", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/auth/setup-status")) {
        return jsonResponse({ completed: true });
      }
      if (url.includes("/auth/student/login")) {
        return jsonResponse(
          {
            access_token: "token",
            token_type: "bearer",
            expires_at: "2030-01-01T00:00:00+00:00",
            user: {
              id: "4UB26CS001",
              role: "student",
              name: "Test Student",
              department_id: 1,
            },
          },
        );
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);
    renderPage(<LoginPage />);

    fireEvent.change(screen.getByLabelText(/usn/i), { target: { value: "bad usn!" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "Student1Pass" } });
    fireEvent.click(screen.getByRole("button", { name: /sign in as student/i }));

    await screen.findByText(/usn must be 10 characters in the format 4UB26CS001/i);
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes("/auth/student/login"))).toBe(false);

    fireEvent.change(screen.getByLabelText(/usn/i), { target: { value: " 4ub26cs001 " } });
    fireEvent.click(screen.getByRole("button", { name: /sign in as student/i }));

    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([input]) => String(input).includes("/auth/student/login"))).toBe(true),
    );
    const loginCall = fetchMock.mock.calls.find(([input]) =>
      String(input).includes("/auth/student/login"),
    );
    const body = JSON.parse(String((loginCall?.[1] as RequestInit | undefined)?.body));
    expect(body).toMatchObject({ student_id: "4UB26CS001", password: "Student1Pass" });
  });

  it("links an unregistered student sign-in attempt to registration", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/auth/setup-status")) {
        return jsonResponse({ completed: true });
      }
      if (url.includes("/auth/student/login")) {
        return jsonResponse(
          { detail: "No student account was found for this USN. Please create an account first." },
          401,
        );
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);
    renderPage(<LoginPage />);

    fireEvent.change(screen.getByLabelText(/usn/i), { target: { value: "4UB26CS999" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "Student1Pass" } });
    fireEvent.click(screen.getByRole("button", { name: /sign in as student/i }));

    await screen.findByText(/no student account was found/i);
    expect(screen.getByRole("link", { name: /create a student account/i })).toHaveAttribute(
      "href",
      "/register/student",
    );
  });

  it("validates and normalizes student registration USNs", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/catalog/public/departments")) {
        return jsonResponse([{ id: 1, name: "Computer Science and Engineering", code: "CSE" }]);
      }
      if (url.includes("/auth/student/register")) {
        return jsonResponse({ message: "Student account created. You can sign in now." }, 201);
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);
    renderPage(<RegisterPage kind="student" />);
    await screen.findByRole("option", { name: /computer science/i });

    fireEvent.change(screen.getByLabelText("Full name"), { target: { value: "New Student" } });
    fireEvent.change(screen.getByLabelText("USN"), { target: { value: "4UB26CS01" } });
    fireEvent.change(screen.getByLabelText("Department"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("Section"), { target: { value: "A" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "Student1Pass" } });
    fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: "Student1Pass" } });
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));

    await screen.findByText(/usn must be 10 characters in the format 4UB26CS001/i);
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes("/auth/student/register"))).toBe(false);

    fireEvent.change(screen.getByLabelText("USN"), { target: { value: " 4ub26cs099 " } });
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));

    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([input]) => String(input).includes("/auth/student/register"))).toBe(true),
    );
    const registerCall = fetchMock.mock.calls.find(([input]) =>
      String(input).includes("/auth/student/register"),
    );
    const body = JSON.parse(String((registerCall?.[1] as RequestInit | undefined)?.body));
    expect(body).toMatchObject({ student_id: "4UB26CS099", section: "A" });
  });

  it("explains a duplicate student USN and links to sign-in", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/catalog/public/departments")) {
        return jsonResponse([{ id: 1, name: "Computer Science and Engineering", code: "CSE" }]);
      }
      if (url.includes("/auth/student/register")) {
        return jsonResponse(
          { detail: "A student account with this USN already exists. Sign in instead of registering again." },
          409,
        );
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);
    renderPage(<RegisterPage kind="student" />);
    await screen.findByRole("option", { name: /computer science/i });

    fireEvent.change(screen.getByLabelText("Full name"), { target: { value: "Duplicate Student" } });
    fireEvent.change(screen.getByLabelText("USN"), { target: { value: "4UB26CS001" } });
    fireEvent.change(screen.getByLabelText("Department"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("Section"), { target: { value: "A" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "Student1Pass" } });
    fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: "Student1Pass" } });
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));

    await screen.findByText(/already exists/i);
    expect(screen.getByRole("link", { name: /go to student sign in/i })).toHaveAttribute(
      "href",
      "/login",
    );
  });
});
