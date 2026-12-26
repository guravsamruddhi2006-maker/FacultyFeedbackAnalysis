export interface ReminderMessageInput {
  subjectCode: string;
  subjectName: string;
  academicYear: string;
  semesterNumber: number;
  section?: string | null;
  eligibleCount: number;
  submittedCount: number;
  pendingCount: number;
  completionPercentage: number;
}

/**
 * Build a reminder that contains aggregate counts only.
 *
 * It deliberately never includes student names, USNs, phone numbers, ratings or
 * comments. The faculty member decides whether to share it, and attaches the PDF
 * manually if they want the pending list.
 */
export function buildReminderMessage(input: ReminderMessageInput): string {
  const percentage = input.completionPercentage.toFixed(1);
  const progress = `${input.submittedCount} of ${input.eligibleCount} enrolled students have submitted (${percentage}%).`;
  const remaining =
    input.pendingCount > 0
      ? `${input.pendingCount} student${input.pendingCount === 1 ? "" : "s"} still pending.`
      : "All enrolled students have submitted.";

  const section = input.section ? `, Section ${input.section}` : "";

  return [
    "Hello,",
    "",
    `This is a reminder about anonymous faculty feedback for ${input.subjectCode} — ${input.subjectName} (${input.academicYear}, Semester ${input.semesterNumber}${section}).`,
    "",
    `Progress: ${progress}`,
    remaining,
    "",
    "Please submit before the feedback period closes. Responses are anonymous: faculty never see who submitted which rating or comment.",
    "",
    "Thank you.",
  ].join("\n");
}

export function whatsappShareUrl(message: string): string {
  return `https://wa.me/?text=${encodeURIComponent(message)}`;
}

export interface PendingListEntry {
  student_id: string;
  name: string;
  department_name?: string;
}

export interface PendingListInput extends ReminderMessageInput {
  pendingStudents: PendingListEntry[];
}

/**
 * Build the optional, explicit pending list.
 *
 * Unlike the aggregate reminder, this message contains student names and USNs.
 * The caller must show it to the faculty member for review before it is copied
 * or shared, and it still contains no ratings or comments.
 */
export function buildPendingListMessage(input: PendingListInput): string {
  const section = input.section ? `, Section ${input.section}` : "";
  const lines = [
    "Students Who Have Not Submitted Feedback",
    `${input.subjectCode} — ${input.subjectName} (${input.academicYear}, Semester ${input.semesterNumber}${section})`,
    "",
    `Pending: ${input.pendingCount} of ${input.eligibleCount} enrolled students.`,
    "This list contains student names and USNs. Review it before sharing.",
    "",
  ];

  if (!input.pendingStudents.length) {
    return [...lines, "No pending students. Every enrolled student has submitted."].join("\n");
  }

  input.pendingStudents.forEach((student, index) => {
    lines.push(`${index + 1}. ${student.student_id} — ${student.name}`);
  });
  lines.push("", "Responses remain anonymous; this list only shows who has not submitted.");
  return lines.join("\n");
}

export async function copyToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall through to the legacy path.
  }

  try {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const copied = document.execCommand("copy");
    area.remove();
    return copied;
  } catch {
    return false;
  }
}
