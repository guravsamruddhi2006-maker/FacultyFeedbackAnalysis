export type Role = "admin" | "faculty" | "student";

/** A class section is A or B. `null` means legacy data awaiting admin verification. */
export type Section = "A" | "B";

export interface AuthUser {
  id: string;
  role: Role;
  name: string;
  email?: string | null;
  department_id?: number | null;
  status?: string | null;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_at: string;
  user: AuthUser;
}

export interface Department {
  id: number;
  name: string;
  code: string;
  faculty_count?: number;
  student_count?: number;
}

export interface Subject {
  subject_code: string;
  subject_name: string;
  semester_number: number;
}

export interface FacultySelection {
  selection_id: number;
  faculty_id: number;
  subject_code: string;
  subject_name: string;
  academic_year: string;
  semester_number: number;
  section: Section | null;
  is_active: boolean;
  offering_id: number | null;
  response_count: number;
  period_open: boolean;
  created_at?: string;
  updated_at?: string | null;
}

export interface SubjectRequest {
  request_id: number;
  faculty_id: number;
  faculty_name?: string;
  faculty_email?: string;
  subject_code: string;
  subject_name: string;
  semester_number: number;
  status: "pending" | "approved" | "rejected";
  admin_note?: string | null;
  reviewed_by?: number | null;
  reviewed_by_name?: string | null;
  reviewed_at?: string | null;
  created_at: string;
  in_catalog?: boolean;
}

export interface FacultyMember {
  faculty_id: number;
  name: string;
  email: string;
  department_id: number;
  department_name?: string;
  status: string;
  created_at?: string;
  offering_count?: number;
  response_count?: number;
}

export interface StudentRow {
  student_id: string;
  name: string;
  department_id: number;
  department_name?: string;
  section?: Section | null;
  created_at?: string;
  feedback_count?: number;
  is_active?: boolean;
  recovery_email?: string | null;
}

export interface Offering {
  offering_id: number;
  academic_year: string;
  semester_number: number;
  subject_code: string;
  subject_name: string;
  faculty_id: number | null;
  former_faculty_id?: number | null;
  faculty_name: string;
  section?: Section | null;
  start_date?: string | null;
  end_date?: string | null;
  period_open?: boolean;
  feedback_id?: number | null;
  submitted_at?: string | null;
  status?: "submitted" | "pending" | "closed";
  response_count?: number;
}

export interface Question {
  question_id: number;
  question_text: string;
  is_active?: boolean;
}

export interface FeedbackPeriod {
  academic_year: string;
  semester_number: number;
  start_date: string;
  end_date: string;
  is_open: boolean;
}

export interface QuestionStat {
  question_id: number;
  question_text: string;
  average_rating: number;
  response_count: number;
}

export interface RatingBucket {
  rating: number;
  label: string;
  count: number;
  percentage: number;
}

export interface CommentRow {
  feedback_id: number;
  comment: string;
  submitted_at: string;
  academic_year: string;
  semester_number: number;
  subject_code: string;
  subject_name: string;
  section?: Section | null;
  sentiment: {
    label: "positive" | "neutral" | "negative";
    score: number;
    confidence: number;
    method: string;
    limitations: string;
    matched_terms: string[];
  };
}

export interface SentimentSummary {
  total_comments: number;
  positive: number;
  neutral: number;
  negative: number;
  positive_pct: number;
  neutral_pct: number;
  negative_pct: number;
  method: string;
  limitations: string;
}

export interface Analytics {
  faculty_id?: number;
  overall: { average_rating: number; response_count: number };
  question_stats: QuestionStat[];
  rating_distribution: RatingBucket[];
  subject_summary: Array<{
    academic_year: string;
    semester_number: number;
    subject_code: string;
    subject_name: string;
    section?: Section | null;
    response_count: number;
    average_rating: number;
  }>;
  trend: Array<{ academic_year?: string; label?: string; average_rating: number; response_count: number }>;
  comments: CommentRow[];
  strengths: Array<{ title: string; evidence: string; average_rating: number; response_count: number }>;
  improvement_areas: Array<{ title: string; evidence: string; average_rating: number; response_count: number }>;
  sentiment: {
    summary: SentimentSummary;
    positive_comments: CommentRow[];
    negative_comments: CommentRow[];
    topics: Array<{ topic: string; mentions: number; positive: number; neutral: number; negative: number }>;
    keywords: Array<{ keyword: string; weight: number }>;
  };
  filter_options: FilterOptions;
  privacy_notice: string;
  insights?: {
    generated_at: string | null;
    overall_average_rating: number;
    response_count: number;
    strengths: Array<{
      area: string;
      average_rating: number;
      response_count: number;
      strength: boolean;
    }>;
    improvement_areas: Array<{
      area: string;
      average_rating: number;
      response_count: number;
      recommendation: string;
    }>;
    recommendations: Array<{
      area: string;
      average_rating: number;
      response_count: number;
      recommendation: string;
      rationale: string;
      evidence_level: string;
      threshold_met: boolean;
    }>;
    trend_insights: Array<Record<string, unknown>>;
    sentiment: SentimentSummary & { topics: Array<{ topic: string; mentions: number; positive: number; neutral: number; negative: number }> };
    methodology: {
      rating_averaging: string;
      strength_threshold: string;
      improvement_threshold: string;
      evidence_required: boolean;
    };
  };
}

export interface FilterOptions {
  academic_years: string[];
  semesters: number[];
  sections: string[];
  subjects: Array<{ subject_code: string; subject_name: string }>;
  faculty: Array<{
    faculty_id: number | null;
    former_faculty_id?: number | null;
    is_former?: boolean;
    name: string;
  }>;
}

export interface CompletionPeriod {
  start_date: string | null;
  end_date: string | null;
  is_open: boolean;
}

export interface PendingStudent {
  student_id: string;
  name: string;
  section?: Section | null;
  department_name: string;
}

export interface CompletionSummary {
  subject_code: string;
  subject_name: string;
  academic_year: string;
  semester_number: number;
  section: Section | null;
  period: CompletionPeriod | null;
  roster_available: boolean;
  eligible_count: number;
  submitted_count: number;
  pending_count: number;
  completion_percentage: number;
  pending_students: PendingStudent[];
  privacy_notice: string;
  methodology: string;
}

export interface EnrollmentRow {
  enrollment_id: number;
  student_id: string;
  name: string;
  section: Section | null;
  student_section: Section | null;
  department_id: number;
  department_name: string;
  is_active: boolean;
  created_at: string | null;
}

export interface EnrollmentListResponse {
  scope: {
    subject_code: string;
    subject_name: string;
    academic_year: string;
    semester_number: number;
    section: Section | null;
  };
  items: EnrollmentRow[];
  total: number;
  methodology: string;
}

export interface EnrollmentBulkResult {
  message: string;
  added: string[];
  added_count: number;
  skipped_existing: number;
  unknown: string[];
  inactive: string[];
  section_mismatch: string[];
}

/** Administrator view of one faculty/subject/section assignment. */
export interface FacultyAssignment {
  selection_id: number;
  faculty_id: number;
  faculty_name: string;
  faculty_email: string;
  subject_code: string;
  subject_name: string;
  academic_year: string;
  semester_number: number;
  section: Section | null;
  is_active: boolean;
  origin: string;
  response_count: number;
  offering_id: number | null;
  created_at?: string;
  updated_at?: string | null;
}

// ---------------------------------------------------------------------------
// Administrator data lifecycle (graduation / departure / permanent deletion)
// ---------------------------------------------------------------------------

export type LifecycleScope = "all" | "graduated" | "departed" | "deidentified";

export interface StudentLifecycleRow {
  student_id: string;
  name: string;
  department_id: number;
  department_name: string;
  section: Section | null;
  is_active: boolean;
  graduated_at: string | null;
  deidentified_at: string | null;
  feedback_count: number;
  has_open_period_enrollment: boolean;
}

export interface FacultyLifecycleRow {
  faculty_id: number;
  name: string;
  email: string;
  department_id: number;
  department_name: string;
  status: string;
  departed_at: string | null;
  deidentified_at: string | null;
  offering_count: number;
  response_count: number;
  report_count: number;
}

export interface LifecycleBlocker {
  code: string;
  message: string;
}

export interface LifecycleHistoryEntry {
  action: string;
  actor_role: string;
  actor_id: string;
  details: Record<string, unknown>;
  created_at: string | null;
}

export interface StudentDeletionImpact {
  entity_type: "student";
  student_id: string;
  name: string;
  department_id: number;
  department_name: string;
  section: Section | null;
  is_active: boolean;
  graduated_at: string | null;
  deidentified_at: string | null;
  latest_enrollment: {
    academic_year: string;
    semester_number: number;
    section: Section | null;
  } | null;
  counts: {
    feedback: number;
    answers: number;
    enrollments: number;
    password_reset_tokens: number;
  };
  open_period_enrollments: Array<{
    academic_year: string;
    semester_number: number;
    subject_code: string;
    section: Section | null;
  }>;
  blockers: LifecycleBlocker[];
  can_delete: boolean;
  required_confirmation: string;
  export_window_minutes: number;
  deletion_notice: string;
}

export interface StudentLifecycleImpact {
  entity_type: "student";
  student_id: string;
  name: string;
  department_id: number;
  department_name: string;
  section: Section | null;
  is_active: boolean;
  graduated_at: string | null;
  deidentified_at: string | null;
  counts: {
    feedback: number;
    answers: number;
    enrollments: number;
    password_reset_tokens: number;
  };
  open_period_enrollments: Array<{
    academic_year: string;
    semester_number: number;
    subject_code: string;
    section: Section | null;
  }>;
  blockers: LifecycleBlocker[];
  can_delete: boolean;
  /** Retained for compatibility with Phase 1 callers; same value as can_delete. */
  can_deidentify: boolean;
  required_confirmation: string | null;
  export_window_minutes: number;
  deletion_notice: string;
  history: LifecycleHistoryEntry[];
}

export interface FacultyLifecycleImpact {
  entity_type: "faculty";
  faculty_id: number;
  name: string;
  email: string;
  department_id: number;
  department_name: string;
  status: string;
  departed_at: string | null;
  deidentified_at: string | null;
  counts: {
    offerings: number;
    feedback: number;
    answers: number;
    selections: number;
    subject_requests: number;
    performance_reports: number;
    password_reset_tokens: number;
  };
  open_period_offerings?: Array<{
    academic_year: string;
    semester_number: number;
    subject_code: string;
    section: Section | null;
  }>;
  blockers: LifecycleBlocker[];
  can_delete: boolean;
  /** Retained for compatibility with Phase 1 callers; same value as can_delete. */
  can_deidentify: boolean;
  former_faculty_label: string;
  required_confirmation: string | null;
  export_window_minutes: number;
  deletion_notice: string;
  history: LifecycleHistoryEntry[];
}

export interface LifecycleDeletionResult {
  entity_type: "student" | "faculty";
  deleted: boolean;
  deleted_at: string;
  former_faculty_id?: number;
  former_faculty_label?: string;
  counts: Record<string, number>;
  preserved: Record<string, number>;
  audit_logs_removed: number;
  message: string;
}

export interface LifecycleCleanupHistoryEntry {
  action: string;
  actor_role: string;
  actor_id: string;
  entity_type: string | null;
  entity_id: string | null;
  details: Record<string, unknown>;
  created_at: string | null;
}

/** Read-only preview of a legacy Phase 1 pseudonymised student record. */
export interface LegacyStudentCleanupRow {
  entity_type: "student";
  student_id: string;
  name: string | null;
  recovery_email: string | null;
  department_id: number;
  department_name: string;
  section: Section | null;
  is_active: boolean;
  graduated_at: string | null;
  deidentified_at: string | null;
  remaining_personal_fields: string[];
  dependencies: {
    feedback: number;
    answers: number;
    enrollments: number;
    password_reset_tokens: number;
    audit_logs: number;
  };
  open_period_enrollments: Array<{
    academic_year: string;
    semester_number: number;
    subject_code: string;
    section: Section | null;
  }>;
  blockers: LifecycleBlocker[];
  can_cleanup: boolean;
  required_confirmation: string;
  preservation_notice: string;
}

/** Read-only preview of a legacy Phase 1 pseudonymised faculty record. */
export interface LegacyFacultyCleanupRow {
  entity_type: "faculty";
  faculty_id: number;
  name: string | null;
  email: string | null;
  department_id: number;
  department_name: string;
  status: string;
  departed_at: string | null;
  deidentified_at: string | null;
  remaining_personal_fields: string[];
  dependencies: {
    offerings: number;
    feedback: number;
    answers: number;
    selections: number;
    subject_requests: number;
    performance_reports: number;
    password_reset_tokens: number;
    audit_logs: number;
  };
  open_period_offerings: Array<{
    academic_year: string;
    semester_number: number;
    subject_code: string;
    section: Section | null;
  }>;
  blockers: LifecycleBlocker[];
  can_cleanup: boolean;
  required_confirmation: string;
  preservation_notice: string;
}

export interface LegacyCleanupPreview {
  generated_at: string;
  summary: {
    students: number;
    faculty: number;
    students_ready: number;
    faculty_ready: number;
  };
  students: LegacyStudentCleanupRow[];
  faculty: LegacyFacultyCleanupRow[];
  automatic_deletion: boolean;
  requires_export_before_cleanup: boolean;
  notice: string;
}
