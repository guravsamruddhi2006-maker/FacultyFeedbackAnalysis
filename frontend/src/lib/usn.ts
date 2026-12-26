// Institutional USN format used by the backend API validator: one digit,
// two-letter college code, two-digit admission year, two-letter branch code and
// three-digit roll number (for example 4UB26CS001).
export const USN_PATTERN = /^[0-9][A-Z]{2}[0-9]{2}[A-Z]{2}[0-9]{3}$/;
export const USN_REQUIRED_MESSAGE = "USN is required.";
export const USN_FORMAT_MESSAGE =
  "USN must be 10 characters in the format 4UB26CS001 (1 digit, 2 letters, 2 digits, 2 letters, 3 digits).";

export function normalizeUsn(value: string): string {
  return value.trim().toUpperCase();
}

// This project compiles with `strict: false`, where discriminated unions are
// not narrowed by boolean literal fields. Keep the fields optional instead so
// callers can safely read `usn` on success and `message` on failure.
export interface UsnValidationResult {
  ok: boolean;
  usn?: string;
  message?: string;
}

export function validateUsn(value: string): UsnValidationResult {
  const usn = normalizeUsn(value);
  if (!usn) {
    return { ok: false, message: USN_REQUIRED_MESSAGE };
  }
  if (!USN_PATTERN.test(usn)) {
    return { ok: false, message: USN_FORMAT_MESSAGE };
  }
  return { ok: true, usn };
}

export function isValidUsn(value: string): boolean {
  return validateUsn(value).ok;
}
