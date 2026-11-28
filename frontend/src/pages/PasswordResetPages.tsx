import { useEffect, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { GraduationCap, ShieldCheck, UserRound } from "lucide-react";

import { AuthShell } from "@/components/Layout";
import { Alert, Button, Field, Input, PasswordInput } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import type { Role } from "@/lib/types";

const roleLabels: Record<Role, string> = {
  student: "Student",
  faculty: "Faculty",
  admin: "Administrator",
};

const roleIcons = { student: UserRound, faculty: GraduationCap, admin: ShieldCheck };

const GENERIC_MESSAGE =
  "If an account matches the information provided, password recovery instructions will be sent.";

const emailPattern = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

const passwordRule = z
  .string()
  .min(8, "Use at least 8 characters.")
  .regex(/[A-Za-z]/, "Include at least one letter.")
  .regex(/\d/, "Include at least one number.");

function isRole(value: unknown): value is Role {
  return value === "student" || value === "faculty" || value === "admin";
}

function RoleTabs({ role, onChange }: { role: Role; onChange: (role: Role) => void }) {
  return (
    <div className="mb-5 grid grid-cols-3 gap-1 rounded-lg bg-slate-100 p-1">
      {(Object.keys(roleLabels) as Role[]).map((item) => {
        const Icon = roleIcons[item];
        return (
          <button
            key={item}
            type="button"
            onClick={() => onChange(item)}
            className={`flex items-center justify-center gap-1.5 rounded-md px-2 py-2 text-xs font-medium transition ${
              role === item ? "bg-white text-primary shadow-sm" : "text-slate-500 hover:text-slate-800"
            }`}
          >
            <Icon className="h-3.5 w-3.5" />
            {roleLabels[item]}
          </button>
        );
      })}
    </div>
  );
}

const requestSchema = z.object({
  identifier: z.string().min(1, "This field is required."),
  recovery_email: z
    .string()
    .optional()
    .refine((value) => !value || emailPattern.test(value.trim()), "Enter a valid email address."),
});
type RequestForm = z.infer<typeof requestSchema>;

interface Availability {
  email_configured: boolean;
  provider: string;
  token_minutes: number;
}

export function ForgotPasswordPage() {
  const location = useLocation();
  const requestedRole = (location.state as { role?: unknown } | null)?.role;
  const [role, setRole] = useState<Role>(isRole(requestedRole) ? requestedRole : "student");
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [availability, setAvailability] = useState<Availability | null>(null);

  const {
    register,
    handleSubmit,
    setError: setFieldError,
    formState: { errors },
  } = useForm<RequestForm>({ resolver: zodResolver(requestSchema) });

  useEffect(() => {
    let active = true;
    api<Availability>("/auth/password-reset/availability")
      .then((value) => {
        if (active) setAvailability(value);
      })
      .catch(() => {
        if (active) setAvailability(null);
      });
    return () => {
      active = false;
    };
  }, []);

  const onSubmit = async (values: RequestForm) => {
    if (role === "student" && !values.recovery_email?.trim()) {
      setFieldError("recovery_email", {
        message: "Enter the recovery email saved on your student account.",
      });
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const response = await api<{ message: string; email_configured: boolean }>(
        "/auth/password-reset/request",
        {
          method: "POST",
          body: {
            role,
            identifier: values.identifier.trim(),
            recovery_email: role === "student" ? values.recovery_email?.trim() : null,
          },
        },
      );
      setAvailability((current) =>
        current ? { ...current, email_configured: response.email_configured } : current,
      );
      setSent(true);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "Unable to send recovery instructions. Please try again.",
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthShell
      title="Reset your password"
      subtitle="Choose your role, then tell us how to reach your account."
    >
      <RoleTabs
        role={role}
        onChange={(next) => {
          setRole(next);
          setError(null);
          setSent(false);
        }}
      />

      {availability && !availability.email_configured ? (
        <div className="mb-4">
          <Alert variant="warning">
            Email delivery is not configured on this server, so recovery emails cannot be sent yet.
            An administrator must set <code>EMAIL_PROVIDER</code>, <code>EMAIL_FROM</code> and{" "}
            <code>PASSWORD_RESET_URL_BASE</code>.
          </Alert>
        </div>
      ) : null}

      {sent ? (
        <div className="space-y-4">
          <Alert variant="success">{GENERIC_MESSAGE}</Alert>
          <p className="text-sm text-slate-600">
            If the details match an account, check the inbox for the address on file. The link
            expires in {availability?.token_minutes ?? 30} minutes and can be used once.
          </p>
          {role === "student" ? (
            <p className="text-xs text-slate-500">
              No recovery email on your student account? Ask an administrator to add one from
              Student management.
            </p>
          ) : null}
          <Link
            to="/login"
            state={{ role }}
            className="inline-flex h-10 items-center justify-center rounded-md border border-input bg-white px-4 text-sm font-medium hover:bg-slate-50"
          >
            Back to sign in
          </Link>
        </div>
      ) : (
        <form className="space-y-4" onSubmit={handleSubmit(onSubmit)}>
          {error ? <Alert variant="error">{error}</Alert> : null}
          <Field
            label={role === "student" ? "USN" : "Email address"}
            htmlFor="reset-identifier"
            error={errors.identifier?.message}
          >
            <Input
              id="reset-identifier"
              autoComplete={role === "student" ? "username" : "email"}
              placeholder={role === "student" ? "4UB26CS001" : "you@college.edu"}
              {...register("identifier")}
            />
          </Field>
          {role === "student" ? (
            <Field
              label="Recovery email"
              htmlFor="recovery-email"
              error={errors.recovery_email?.message}
              hint="The recovery email saved on your student account."
            >
              <Input
                id="recovery-email"
                type="email"
                autoComplete="email"
                placeholder="you@example.com"
                {...register("recovery_email")}
              />
            </Field>
          ) : null}
          <Button type="submit" className="w-full" size="lg" loading={submitting}>
            Send recovery link
          </Button>
          <p className="text-center text-sm text-slate-500">
            <Link to="/login" state={{ role }} className="font-medium text-primary hover:underline">
              Back to sign in
            </Link>
          </p>
        </form>
      )}
    </AuthShell>
  );
}

const resetSchema = z
  .object({
    new_password: passwordRule,
    confirm_password: z.string(),
  })
  .refine((values) => values.new_password === values.confirm_password, {
    path: ["confirm_password"],
    message: "Passwords do not match.",
  });
type ResetForm = z.infer<typeof resetSchema>;

export function ResetPasswordPage() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<ResetForm>({ resolver: zodResolver(resetSchema) });

  const onSubmit = async (values: ResetForm) => {
    setSubmitting(true);
    setError(null);
    try {
      await api("/auth/password-reset/confirm", {
        method: "POST",
        body: {
          token,
          new_password: values.new_password,
          confirm_password: values.confirm_password,
        },
      });
      setDone(true);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Unable to reset your password. Request a new link and try again.",
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthShell
      title="Choose a new password"
      subtitle="Your reset link is single-use and expires shortly after it is issued."
    >
      {done ? (
        <div className="space-y-4">
          <Alert variant="success">
            Your password has been reset. Sign in with your new password.
          </Alert>
          <Link
            to="/login"
            className="inline-flex h-10 items-center justify-center rounded-md bg-primary px-4 text-sm font-medium text-primary-foreground shadow-sm hover:bg-[hsl(222_47%_14%)]"
          >
            Go to sign in
          </Link>
        </div>
      ) : !token ? (
        <div className="space-y-4">
          <Alert variant="error">
            This password reset link is missing or invalid. Request a new one.
          </Alert>
          <Link to="/forgot-password" className="font-medium text-primary hover:underline">
            Request a new link
          </Link>
        </div>
      ) : (
        <form className="space-y-4" onSubmit={handleSubmit(onSubmit)}>
          {error ? (
            <Alert variant="error">
              <p>{error}</p>
              <p className="mt-1">
                <Link to="/forgot-password" className="font-medium underline">
                  Request a new link
                </Link>
              </p>
            </Alert>
          ) : null}
          <Field label="New password" htmlFor="new-password" error={errors.new_password?.message}>
            <PasswordInput id="new-password" autoComplete="new-password" {...register("new_password")} />
          </Field>
          <Field
            label="Confirm new password"
            htmlFor="confirm-password"
            error={errors.confirm_password?.message}
          >
            <PasswordInput
              id="confirm-password"
              autoComplete="new-password"
              {...register("confirm_password")}
            />
          </Field>
          <p className="text-xs text-slate-500">
            Use at least 8 characters, including one letter and one number.
          </p>
          <Button type="submit" className="w-full" size="lg" loading={submitting}>
            Save new password
          </Button>
        </form>
      )}
    </AuthShell>
  );
}
