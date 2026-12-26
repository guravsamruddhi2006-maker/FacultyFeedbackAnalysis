import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import type { ReactNode } from "react";

import { LoginPage } from "@/pages/AuthPages";
import { ForgotPasswordPage, ResetPasswordPage } from "@/pages/PasswordResetPages";
import { AuthProvider } from "@/context/AuthContext";
import { ToastProvider } from "@/context/ToastContext";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPage(page: ReactNode, initialEntries: string[] = ["/"]) {
  return render(
    <AuthProvider>
      <ToastProvider>
        <MemoryRouter initialEntries={initialEntries}>{page}</MemoryRouter>
      </ToastProvider>
    </AuthProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("password recovery pages", () => {
  it("links to password recovery from the sign-in page", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ completed: true })));
    renderPage(<LoginPage />);

    const link = await screen.findByRole("link", { name: /forgot password/i });
    expect(link).toHaveAttribute("href", "/forgot-password");
  });

  it("sends a generic student recovery request", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/auth/password-reset/availability")) {
        return jsonResponse({ email_configured: true, provider: "smtp", token_minutes: 30 });
      }
      if (url.includes("/auth/password-reset/request")) {
        return jsonResponse(
          {
            message:
              "If an account matches the information provided, password recovery instructions will be sent.",
            email_configured: true,
          },
          202,
        );
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderPage(<ForgotPasswordPage />, ["/forgot-password"]);
    fireEvent.change(screen.getByLabelText(/usn/i), { target: { value: "4UB26CS001" } });
    fireEvent.change(screen.getByLabelText(/recovery email/i), {
      target: { value: "student@example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: /send recovery link/i }));

    await screen.findByText(/if an account matches the information provided/i);

    const requestCall = fetchMock.mock.calls.find(([input]) =>
      String(input).includes("/auth/password-reset/request"),
    );
    expect(requestCall).toBeTruthy();
    const body = JSON.parse(String((requestCall?.[1] as RequestInit | undefined)?.body));
    expect(body).toMatchObject({
      role: "student",
      identifier: "4UB26CS001",
      recovery_email: "student@example.com",
    });
  });

  it("warns when email delivery is not configured", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
        if (String(input).includes("/auth/password-reset/availability")) {
          return jsonResponse({ email_configured: false, provider: "none", token_minutes: 30 });
        }
        return jsonResponse({});
      }),
    );

    renderPage(<ForgotPasswordPage />, ["/forgot-password"]);
    await screen.findByText(/email delivery is not configured/i);
  });

  it("explains the student recovery-email requirement", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse({ email_configured: true, provider: "smtp", token_minutes: 30 }),
      ),
    );

    renderPage(<ForgotPasswordPage />, ["/forgot-password"]);
    expect(
      await screen.findByText(/ask an administrator to add one from student management/i),
    ).toBeInTheDocument();
  });

  it("validates the student USN before sending a request", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      if (String(input).includes("/auth/password-reset/availability")) {
        return jsonResponse({ email_configured: true, provider: "smtp", token_minutes: 30 });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderPage(<ForgotPasswordPage />, ["/forgot-password"]);
    fireEvent.change(screen.getByLabelText(/usn/i), { target: { value: "invalid usn!" } });
    fireEvent.change(screen.getByLabelText(/recovery email/i), {
      target: { value: "student@example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: /send recovery link/i }));

    await screen.findByText(/usn must be 10 characters in the format 4UB26CS001/i);
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes("/auth/password-reset/request"),
      ),
    ).toBe(false);
  });

  it("requires a student USN before sending a request", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      if (String(input).includes("/auth/password-reset/availability")) {
        return jsonResponse({ email_configured: true, provider: "smtp", token_minutes: 30 });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderPage(<ForgotPasswordPage />, ["/forgot-password"]);
    fireEvent.change(screen.getByLabelText(/recovery email/i), {
      target: { value: "student@example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: /send recovery link/i }));

    await screen.findByText(/this field is required/i);
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes("/auth/password-reset/request"),
      ),
    ).toBe(false);
  });

  it("normalizes a lowercase student USN before sending a request", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/auth/password-reset/availability")) {
        return jsonResponse({ email_configured: true, provider: "smtp", token_minutes: 30 });
      }
      if (url.includes("/auth/password-reset/request")) {
        return jsonResponse(
          {
            message:
              "If an account matches the information provided, password recovery instructions will be sent.",
            email_configured: true,
          },
          202,
        );
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderPage(<ForgotPasswordPage />, ["/forgot-password"]);
    fireEvent.change(screen.getByLabelText(/usn/i), { target: { value: " 4ub26cs001 " } });
    fireEvent.change(screen.getByLabelText(/recovery email/i), {
      target: { value: "student@example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: /send recovery link/i }));

    await screen.findByText(/if an account matches the information provided/i);
    const requestCall = fetchMock.mock.calls.find(([input]) =>
      String(input).includes("/auth/password-reset/request"),
    );
    const body = JSON.parse(String((requestCall?.[1] as RequestInit | undefined)?.body));
    expect(body).toMatchObject({ role: "student", identifier: "4UB26CS001" });
  });

  it("validates a faculty email address before sending a request", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      if (String(input).includes("/auth/password-reset/availability")) {
        return jsonResponse({ email_configured: true, provider: "smtp", token_minutes: 30 });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderPage(<ForgotPasswordPage />, ["/forgot-password"]);
    fireEvent.click(screen.getByRole("button", { name: /faculty/i }));
    fireEvent.change(screen.getByLabelText(/email address/i), {
      target: { value: "not-an-email" },
    });
    fireEvent.click(screen.getByRole("button", { name: /send recovery link/i }));

    await screen.findByText(/enter a valid email address/i);
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes("/auth/password-reset/request"),
      ),
    ).toBe(false);
  });

  it("submits the reset token and new password", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      if (String(input).includes("/auth/password-reset/confirm")) {
        return jsonResponse({
          message: "Your password has been reset. Sign in with your new password.",
        });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderPage(<ResetPasswordPage />, ["/reset-password?token=abc123tokenvalue"]);
    fireEvent.change(screen.getByLabelText(/^new password$/i), {
      target: { value: "FreshPass123" },
    });
    fireEvent.change(screen.getByLabelText(/confirm new password/i), {
      target: { value: "FreshPass123" },
    });
    fireEvent.click(screen.getByRole("button", { name: /save new password/i }));

    await screen.findByText(/your password has been reset/i);
    expect(screen.getByRole("link", { name: /go to sign in/i })).toHaveAttribute("href", "/login");
    const body = JSON.parse(
      String((fetchMock.mock.calls[0]?.[1] as RequestInit | undefined)?.body),
    );
    expect(body).toMatchObject({
      token: "abc123tokenvalue",
      new_password: "FreshPass123",
      confirm_password: "FreshPass123",
    });
  });

  it("blocks mismatched password confirmation", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({}));
    vi.stubGlobal("fetch", fetchMock);

    renderPage(<ResetPasswordPage />, ["/reset-password?token=abc123tokenvalue"]);
    fireEvent.change(screen.getByLabelText(/^new password$/i), {
      target: { value: "FreshPass123" },
    });
    fireEvent.change(screen.getByLabelText(/confirm new password/i), {
      target: { value: "OtherPass123" },
    });
    fireEvent.click(screen.getByRole("button", { name: /save new password/i }));

    await screen.findByText(/passwords do not match/i);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("reports a missing reset token", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({})));
    renderPage(<ResetPasswordPage />, ["/reset-password"]);

    await screen.findByText(/reset link is missing or invalid/i);
  });

  it("shows the backend error for an expired token", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse(
          {
            detail:
              "This password reset link is invalid or has expired. Request a new one.",
          },
          400,
        ),
      ),
    );

    renderPage(<ResetPasswordPage />, ["/reset-password?token=abc123tokenvalue"]);
    fireEvent.change(screen.getByLabelText(/^new password$/i), {
      target: { value: "FreshPass123" },
    });
    fireEvent.change(screen.getByLabelText(/confirm new password/i), {
      target: { value: "FreshPass123" },
    });
    fireEvent.click(screen.getByRole("button", { name: /save new password/i }));

    await screen.findByText(/invalid or has expired/i);
  });
});
