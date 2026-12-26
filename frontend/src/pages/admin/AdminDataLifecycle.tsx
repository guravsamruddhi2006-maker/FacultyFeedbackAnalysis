import { useState, type ReactNode } from "react";
import { Download, Eye, ShieldCheck, UserMinus, UserX } from "lucide-react";

import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Field,
  Input,
  LoadingBlock,
  Modal,
  PageHeader,
  Select,
  Table,
  Td,
  Textarea,
  Th,
} from "@/components/ui";
import { useToast } from "@/context/ToastContext";
import { useApi } from "@/hooks/useApi";
import { api, ApiError } from "@/lib/api";
import type {
  FacultyLifecycleImpact,
  FacultyLifecycleRow,
  LegacyCleanupPreview,
  LegacyFacultyCleanupRow,
  LegacyStudentCleanupRow,
  LifecycleBlocker,
  LifecycleCleanupHistoryEntry,
  LifecycleDeletionResult,
  LifecycleHistoryEntry,
  StudentLifecycleImpact,
  StudentLifecycleRow,
} from "@/lib/types";

interface PageList<T> {
  items: T[];
  total: number;
}

interface CleanupHistoryResponse {
  items: LifecycleCleanupHistoryEntry[];
}

type EntityType = "student" | "faculty";

interface PreviewTarget {
  type: EntityType;
  id: string | number;
  label: string;
}

interface MarkTarget {
  type: EntityType;
  id: string | number;
  label: string;
}

interface DeleteTarget {
  type: EntityType;
  id: string | number;
  label: string;
  confirmation: string;
  reason: string;
  acknowledged: boolean;
}

interface ExportSummary {
  exportId: string;
  exportedAt?: string;
  entityType?: string;
  counts?: Record<string, number>;
}

interface LegacyCleanupTarget {
  type: EntityType;
  id: string | number;
  label: string;
  requiredConfirmation: string;
  confirmation: string;
  reason: string;
  acknowledgedHistory: boolean;
  acknowledgedDependencies: boolean;
  preservationNotice: string;
  remainingFields: string[];
  blockers: LifecycleBlocker[];
}

type CountRow = [string, number];

function SectionCard({
  title,
  children,
  action,
}: {
  title: string;
  children: ReactNode;
  action?: ReactNode;
}) {
  return (
    <Card>
      <CardHeader className="flex-row items-center justify-between">
        <CardTitle>{title}</CardTitle>
        {action}
      </CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  );
}

function exportKey(type: EntityType, id: string | number) {
  return `${type}:${id}`;
}

function formatDate(value: string | null) {
  return value ? new Date(value).toLocaleDateString() : "—";
}

function formatDateTime(value: string | null) {
  return value ? new Date(value).toLocaleString() : "—";
}

function deletionBreakdown(
  impact: StudentLifecycleImpact | FacultyLifecycleImpact | undefined,
): { toDelete: CountRow[]; toPreserve: CountRow[]; label: string | null } {
  if (!impact) return { toDelete: [], toPreserve: [], label: null };
  if (impact.entity_type === "student") {
    return {
      toDelete: [
        ["Student account and profile", 1],
        ["Roster entries", impact.counts.enrollments],
        ["Password reset tokens", impact.counts.password_reset_tokens],
      ],
      toPreserve: [
        ["Feedback submissions", impact.counts.feedback],
        ["Rating answers", impact.counts.answers],
        ["Comments, subject, year and semester context", impact.counts.feedback],
      ],
      label: null,
    };
  }
  return {
    toDelete: [
      ["Faculty account and profile", 1],
      ["Subject assignments", impact.counts.selections],
      ["Subject requests", impact.counts.subject_requests],
      ["Password reset tokens", impact.counts.password_reset_tokens],
    ],
    toPreserve: [
      ["Course offerings", impact.counts.offerings],
      ["Feedback submissions", impact.counts.feedback],
      ["Rating answers", impact.counts.answers],
      ["Performance reports", impact.counts.performance_reports],
    ],
    label: impact.former_faculty_label,
  };
}

function preservedSummary(result: LifecycleDeletionResult) {
  const preserved = result.preserved ?? {};
  if (result.entity_type === "student") {
    return `${preserved.feedback ?? 0} feedback submissions and ${
      preserved.answers ?? 0
    } rating answers preserved without a student link.`;
  }
  return `${preserved.offerings ?? 0} offerings, ${preserved.feedback ?? 0} feedback submissions and ${
    preserved.performance_reports ?? 0
  } performance reports preserved under ${result.former_faculty_label ?? "a historical label"}.`;
}

function cleanupActionLabel(action: string) {
  if (action === "student.delete") return "Student Graduation Cleanup";
  if (action === "faculty.delete") return "Faculty Departure Cleanup";
  return action;
}

function cleanupDetails(entry: LifecycleCleanupHistoryEntry) {
  const details = entry.details ?? {};
  const counts =
    details.counts && typeof details.counts === "object"
      ? (details.counts as Record<string, number>)
      : {};
  if (entry.action === "student.delete") {
    return `Historical record · ${counts.feedback ?? 0} feedback and ${
      counts.answers ?? 0
    } ratings preserved without a student link`;
  }
  if (entry.action === "faculty.delete") {
    const label =
      (typeof details.former_faculty_label === "string" && details.former_faculty_label) ||
      entry.entity_id ||
      "Historical faculty label";
    return `${label} · ${counts.offerings ?? 0} offerings, ${
      counts.feedback ?? 0
    } feedback and ${counts.performance_reports ?? 0} reports preserved`;
  }
  return "—";
}

function HistoryTable({ history }: { history: LifecycleHistoryEntry[] }) {
  if (!history.length) {
    return <p className="text-sm text-slate-500">No lifecycle history recorded yet.</p>;
  }
  return (
    <Table>
      <thead>
        <tr>
          <Th>Action</Th>
          <Th>Actor</Th>
          <Th>When</Th>
        </tr>
      </thead>
      <tbody>
        {history.map((entry, index) => (
          <tr key={`${entry.action}-${entry.created_at}-${index}`}>
            <Td>{entry.action}</Td>
            <Td>{entry.actor_role}</Td>
            <Td>{formatDateTime(entry.created_at)}</Td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
}

export function AdminDataLifecycle() {
  const { notify } = useToast();
  const [tab, setTab] = useState<EntityType>("student");
  const [studentSearch, setStudentSearch] = useState("");
  const [facultySearch, setFacultySearch] = useState("");
  const [studentScope, setStudentScope] = useState<"all" | "graduated" | "deidentified">("all");
  const [facultyScope, setFacultyScope] = useState<"all" | "departed" | "deidentified">("all");
  const [preview, setPreview] = useState<PreviewTarget | null>(null);
  const [markTarget, setMarkTarget] = useState<MarkTarget | null>(null);
  const [markReason, setMarkReason] = useState("");
  const [deleteTarget, setDeleteTarget] = useState<DeleteTarget | null>(null);
  const [legacyTarget, setLegacyTarget] = useState<LegacyCleanupTarget | null>(null);
  const [result, setResult] = useState<LifecycleDeletionResult | null>(null);
  const [exportIds, setExportIds] = useState<Record<string, string>>({});
  const [exportMeta, setExportMeta] = useState<Record<string, ExportSummary>>({});
  const [busy, setBusy] = useState(false);

  const students = useApi<PageList<StudentLifecycleRow>>(
    `/admin/lifecycle/students/candidates?scope=${studentScope}&page_size=100`,
  );
  const faculty = useApi<PageList<FacultyLifecycleRow>>(
    `/admin/lifecycle/faculty/candidates?scope=${facultyScope}&page_size=100`,
  );
  const cleanupHistory = useApi<CleanupHistoryResponse>("/admin/lifecycle/history");
  const legacyPreview = useApi<LegacyCleanupPreview>("/admin/lifecycle/legacy/preview");
  const studentImpact = useApi<StudentLifecycleImpact>(
    preview?.type === "student"
      ? `/admin/lifecycle/students/${encodeURIComponent(String(preview.id))}/impact`
      : null,
  );
  const facultyImpact = useApi<FacultyLifecycleImpact>(
    preview?.type === "faculty"
      ? `/admin/lifecycle/faculty/${preview.id}/impact`
      : null,
  );

  const activeImpact = preview?.type === "student" ? studentImpact : facultyImpact;
  const impactData = activeImpact.data;
  const impactError = activeImpact.error;
  const impactLoading = activeImpact.loading;

  const selectedExportId = preview ? exportIds[exportKey(preview.type, preview.id)] : undefined;
  const selectedExportMeta = preview
    ? exportMeta[exportKey(preview.type, preview.id)]
    : undefined;

  const filteredStudents = (students.data?.items ?? []).filter((item) =>
    `${item.student_id} ${item.name} ${item.department_name} ${item.section ?? ""}`
      .toLowerCase()
      .includes(studentSearch.toLowerCase()),
  );
  const filteredFaculty = (faculty.data?.items ?? []).filter((item) =>
    `${item.faculty_id} ${item.name} ${item.email} ${item.department_name} ${item.status}`
      .toLowerCase()
      .includes(facultySearch.toLowerCase()),
  );

  const reloadLists = () => {
    students.reload();
    faculty.reload();
    cleanupHistory.reload();
    legacyPreview.reload();
  };

  const openPreview = (type: EntityType, id: string | number, label: string) => {
    setDeleteTarget(null);
    setPreview({ type, id, label });
  };

  const closePreview = () => {
    setDeleteTarget(null);
    setPreview(null);
  };

  const handleExport = async (type: EntityType, id: string | number, label: string) => {
    setBusy(true);
    const path =
      type === "student"
        ? `/admin/lifecycle/students/${encodeURIComponent(String(id))}/export`
        : `/admin/lifecycle/faculty/${id}/export`;
    try {
      const response = await api<Response>(path, { raw: true });
      const text = await response.text();
      const payload = JSON.parse(text) as {
        export_id?: string;
        exported_at?: string;
        entity_type?: string;
        counts?: Record<string, number>;
      };
      if (!payload.export_id) {
        throw new Error("The export did not return an identifier.");
      }
      const disposition = response.headers.get("content-disposition") || "";
      const match = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
      const filename = match
        ? decodeURIComponent(match[1])
        : `lifecycle-${type}-${String(id)}.json`;
      const blob = new Blob([text], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      setExportIds((previous) => ({ ...previous, [exportKey(type, id)]: payload.export_id as string }));
      setExportMeta((previous) => ({
        ...previous,
        [exportKey(type, id)]: {
          exportId: payload.export_id as string,
          exportedAt: payload.exported_at,
          entityType: payload.entity_type,
          counts:
            payload.counts && typeof payload.counts === "object"
              ? payload.counts
              : undefined,
        },
      }));
      notify(
        `Export downloaded for ${label}. Keep the file secure — it contains personal data. Delete it when no longer needed.`,
        "success",
      );
    } catch (error) {
      notify(
        error instanceof ApiError ? error.message : "The export could not be completed.",
        "error",
      );
    } finally {
      setBusy(false);
    }
  };

  const submitMark = async () => {
    if (!markTarget) return;
    if (markReason.trim().length < 5) {
      notify("Enter a reason of at least 5 characters.", "error");
      return;
    }
    const path =
      markTarget.type === "student"
        ? `/admin/lifecycle/students/${encodeURIComponent(String(markTarget.id))}/graduation`
        : `/admin/lifecycle/faculty/${markTarget.id}/departure`;
    setBusy(true);
    try {
      await api(path, { method: "POST", body: { reason: markReason.trim() } });
      notify(
        markTarget.type === "student" ? "Graduation confirmed." : "Departure confirmed.",
        "success",
      );
      setMarkTarget(null);
      setMarkReason("");
      reloadLists();
      if (preview) activeImpact.reload();
    } catch (error) {
      notify(error instanceof ApiError ? error.message : "The action could not be completed.", "error");
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (type: EntityType, id: string | number, label: string) => {
    const noun = type === "student" ? "graduation" : "departure";
    if (!window.confirm(`Revoke the ${noun} confirmation for ${label}? The account stays archived.`)) {
      return;
    }
    const path =
      type === "student"
        ? `/admin/lifecycle/students/${encodeURIComponent(String(id))}/graduation`
        : `/admin/lifecycle/faculty/${id}/departure`;
    setBusy(true);
    try {
      await api(path, {
        method: "DELETE",
        body: { reason: `Revoked the ${noun} confirmation from the lifecycle page.` },
      });
      notify(`${noun[0].toUpperCase()}${noun.slice(1)} confirmation revoked.`, "success");
      reloadLists();
      if (preview) activeImpact.reload();
    } catch (error) {
      notify(error instanceof ApiError ? error.message : "The action could not be completed.", "error");
    } finally {
      setBusy(false);
    }
  };

  const openDelete = (type: EntityType, id: string | number, label: string) => {
    setDeleteTarget({ type, id, label, confirmation: "", reason: "", acknowledged: false });
  };

  const submitDelete = async () => {
    if (!deleteTarget) return;
    const exportId = exportIds[exportKey(deleteTarget.type, deleteTarget.id)];
    if (!exportId) {
      notify("Export the data before permanently deleting.", "error");
      return;
    }
    const path =
      deleteTarget.type === "student"
        ? `/admin/lifecycle/students/${encodeURIComponent(String(deleteTarget.id))}`
        : `/admin/lifecycle/faculty/${deleteTarget.id}`;
    setBusy(true);
    try {
      const response = await api<LifecycleDeletionResult>(path, {
        method: "DELETE",
        body: {
          export_id: exportId,
          confirmation: deleteTarget.confirmation.trim(),
          reason: deleteTarget.reason.trim(),
          acknowledge_history: true,
        },
      });
      setResult(response);
      setDeleteTarget(null);
      setPreview(null);
      setExportIds((previous) => {
        const next = { ...previous };
        delete next[exportKey(deleteTarget.type, deleteTarget.id)];
        return next;
      });
      setExportMeta((previous) => {
        const next = { ...previous };
        delete next[exportKey(deleteTarget.type, deleteTarget.id)];
        return next;
      });
      reloadLists();
      notify(response.message, "success");
    } catch (error) {
      notify(
        error instanceof ApiError ? error.message : "Permanent deletion could not be completed.",
        "error",
      );
    } finally {
      setBusy(false);
    }
  };

  const openLegacyCleanup = (item: LegacyStudentCleanupRow | LegacyFacultyCleanupRow) => {
    const isStudent = item.entity_type === "student";
    const id = isStudent ? (item as LegacyStudentCleanupRow).student_id : (item as LegacyFacultyCleanupRow).faculty_id;
    const label = item.name ?? (isStudent ? String(id) : `Faculty ${id}`);
    setLegacyTarget({
      type: isStudent ? "student" : "faculty",
      id,
      label: `${label} (${id})`,
      requiredConfirmation: item.required_confirmation,
      confirmation: "",
      reason: "",
      acknowledgedHistory: false,
      acknowledgedDependencies: false,
      preservationNotice: item.preservation_notice,
      remainingFields: item.remaining_personal_fields,
      blockers: item.blockers,
    });
  };

  const legacyRowFor = (type: EntityType, id: string | number) => {
    if (!legacyPreview.data) return null;
    return type === "student"
      ? legacyPreview.data.students.find((item) => item.student_id === id) ?? null
      : legacyPreview.data.faculty.find((item) => item.faculty_id === id) ?? null;
  };

  const legacyConfirmationMatches =
    Boolean(legacyTarget) &&
    legacyTarget!.confirmation.trim().toLowerCase() ===
      legacyTarget!.requiredConfirmation.trim().toLowerCase() &&
    legacyTarget!.requiredConfirmation.length > 0;
  const legacyExportId = legacyTarget
    ? exportIds[exportKey(legacyTarget.type, legacyTarget.id)]
    : undefined;
  const legacyExportMeta = legacyTarget
    ? exportMeta[exportKey(legacyTarget.type, legacyTarget.id)]
    : undefined;
  const canCleanupLegacy =
    Boolean(legacyTarget) &&
    Boolean(legacyExportId) &&
    (legacyTarget?.blockers.length ?? 1) === 0 &&
    legacyConfirmationMatches &&
    (legacyTarget?.reason.trim().length ?? 0) >= 5 &&
    Boolean(legacyTarget?.acknowledgedHistory) &&
    Boolean(legacyTarget?.acknowledgedDependencies);

  const submitLegacyCleanup = async () => {
    if (!legacyTarget) return;
    const exportId = exportIds[exportKey(legacyTarget.type, legacyTarget.id)];
    if (!exportId) {
      notify("Export the legacy record before cleaning it up.", "error");
      return;
    }
    const path =
      legacyTarget.type === "student"
        ? `/admin/lifecycle/legacy/students/${encodeURIComponent(String(legacyTarget.id))}`
        : `/admin/lifecycle/legacy/faculty/${legacyTarget.id}`;
    setBusy(true);
    try {
      const response = await api<LifecycleDeletionResult>(path, {
        method: "DELETE",
        body: {
          export_id: exportId,
          confirmation: legacyTarget.confirmation.trim(),
          reason: legacyTarget.reason.trim(),
          acknowledge_history: true,
          acknowledge_dependencies: true,
        },
      });
      setResult(response);
      setLegacyTarget(null);
      setExportIds((previous) => {
        const next = { ...previous };
        delete next[exportKey(legacyTarget.type, legacyTarget.id)];
        return next;
      });
      setExportMeta((previous) => {
        const next = { ...previous };
        delete next[exportKey(legacyTarget.type, legacyTarget.id)];
        return next;
      });
      reloadLists();
      notify(response.message, "success");
    } catch (error) {
      notify(
        error instanceof ApiError ? error.message : "Legacy cleanup could not be completed.",
        "error",
      );
    } finally {
      setBusy(false);
    }
  };

  const legacyItems: Array<LegacyStudentCleanupRow | LegacyFacultyCleanupRow> = [
    ...(legacyPreview.data?.students ?? []),
    ...(legacyPreview.data?.faculty ?? []),
  ];

  const legacyCleanupSection = (
    <SectionCard title="Legacy Phase 1 records">
      <div className="space-y-4">
        {legacyPreview.error ? <Alert variant="error">{legacyPreview.error}</Alert> : null}
        {legacyPreview.data ? (
          <>
            <Alert variant="info" title="Read-only preview · nothing is deleted automatically">
              {legacyPreview.data.notice}
            </Alert>
            <p className="text-sm text-slate-600">
              {legacyPreview.data.summary.students} legacy student record(s) and{" "}
              {legacyPreview.data.summary.faculty} legacy faculty record(s);{" "}
              {legacyPreview.data.summary.students_ready} student(s) and{" "}
              {legacyPreview.data.summary.faculty_ready} faculty member(s) are ready for cleanup.
            </p>
          </>
        ) : null}
        {legacyPreview.loading && !legacyPreview.data ? (
          <LoadingBlock label="Loading legacy Phase 1 records…" />
        ) : legacyItems.length ? (
          <div className="space-y-3">
            {legacyItems.map((item) => {
              const isStudent = item.entity_type === "student";
              const id = isStudent
                ? (item as LegacyStudentCleanupRow).student_id
                : (item as LegacyFacultyCleanupRow).faculty_id;
              const displayName = item.name ?? (isStudent ? String(id) : `Faculty ${id}`);
              const blockerCount = item.blockers.length;
              return (
                <div key={`${item.entity_type}-${id}`} className="rounded-lg border border-slate-200 p-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <p className="font-medium text-slate-900">
                        {displayName}{" "}
                        <Badge variant="outline" className="ml-1">
                          {isStudent ? "Legacy student" : "Legacy faculty"}
                        </Badge>
                      </p>
                      <p className="text-xs text-slate-500">
                        {isStudent ? "USN" : "Faculty ID"}: {id} · {item.department_name}
                        {!isStudent && (item as LegacyFacultyCleanupRow).email
                          ? ` · ${(item as LegacyFacultyCleanupRow).email}`
                          : ""}
                      </p>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        icon={<Download className="h-3.5 w-3.5" />}
                        loading={busy}
                        onClick={() => void handleExport(item.entity_type, id, displayName)}
                      >
                        Export backup
                      </Button>
                      <Button
                        size="sm"
                        variant="destructive"
                        disabled={!item.can_cleanup || busy}
                        onClick={() => openLegacyCleanup(item)}
                      >
                        Legacy cleanup
                      </Button>
                    </div>
                  </div>

                  <div className="mt-3 space-y-2 text-sm">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                        Remaining personal fields
                      </span>
                      {item.remaining_personal_fields.map((field) => (
                        <Badge key={field} variant="warning">
                          {field}
                        </Badge>
                      ))}
                    </div>
                    <p className="text-xs text-slate-600">
                      Dependencies:{" "}
                      {Object.entries(item.dependencies)
                        .map(([key, value]) => `${key.replace(/_/g, " ")} ${value}`)
                        .join(" · ")}
                    </p>
                    {blockerCount ? (
                      <Alert variant="warning" title="Cleanup is currently blocked">
                        <ul className="list-disc space-y-1 pl-5">
                          {item.blockers.map((blocker) => (
                            <li key={blocker.code}>{blocker.message}</li>
                          ))}
                        </ul>
                      </Alert>
                    ) : (
                      <p className="text-xs text-slate-500">{item.preservation_notice}</p>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        ) : legacyPreview.data ? (
          <EmptyState
            title="No legacy Phase 1 records remain"
            description="Pseudonymised Phase 1 records that still need explicit cleanup will be listed here."
          />
        ) : null}
      </div>
    </SectionCard>
  );

  const requiredConfirmation = impactData?.required_confirmation ?? "";
  const confirmationMatches =
    Boolean(deleteTarget) &&
    deleteTarget!.confirmation.trim().toLowerCase() === requiredConfirmation.trim().toLowerCase() &&
    requiredConfirmation.length > 0;
  const canDelete =
    Boolean(selectedExportId) &&
    Boolean(impactData?.can_delete) &&
    confirmationMatches &&
    (deleteTarget?.reason.trim().length ?? 0) >= 5 &&
    Boolean(deleteTarget?.acknowledged);

  const studentTable = (
    <SectionCard title={`Students (${students.data?.total ?? 0})`}>
      <div className="mb-4 flex flex-wrap gap-3">
        <Input
          aria-label="Search students"
          className="max-w-sm"
          value={studentSearch}
          onChange={(event) => setStudentSearch(event.target.value)}
          placeholder="Search USN, name or department"
        />
        <Select
          aria-label="Student lifecycle filter"
          className="max-w-xs"
          value={studentScope}
          onChange={(event) =>
            setStudentScope(event.target.value as "all" | "graduated" | "deidentified")
          }
        >
          <option value="all">All students</option>
          <option value="graduated">Graduation confirmed</option>
          <option value="deidentified">Legacy de-identified records</option>
        </Select>
      </div>
      {students.error ? <Alert variant="error">{students.error}</Alert> : null}
      {students.loading ? (
        <LoadingBlock label="Loading students…" />
      ) : filteredStudents.length ? (
        <Table>
          <thead>
            <tr>
              <Th>Student</Th>
              <Th>Department</Th>
              <Th>Status</Th>
              <Th>Feedback</Th>
              <Th className="text-right">Actions</Th>
            </tr>
          </thead>
          <tbody>
            {filteredStudents.map((item) => {
              const legacyDeidentified = Boolean(item.deidentified_at);
              return (
                <tr key={item.student_id}>
                  <Td>
                    <p className="font-medium">{item.name}</p>
                    <p className="text-xs text-slate-500">{item.student_id}</p>
                  </Td>
                  <Td>{item.department_name}</Td>
                  <Td>
                    <div className="flex flex-wrap gap-1.5">
                      {legacyDeidentified ? (
                        <Badge variant="outline">Legacy de-identified</Badge>
                      ) : item.graduated_at ? (
                        <Badge variant="success">Graduated</Badge>
                      ) : !item.is_active ? (
                        <Badge variant="default">Archived</Badge>
                      ) : (
                        <Badge>Enrolled</Badge>
                      )}
                      {item.has_open_period_enrollment && !legacyDeidentified ? (
                        <Badge variant="info">Open period</Badge>
                      ) : null}
                    </div>
                    {item.graduated_at ? (
                      <p className="mt-1 text-xs text-slate-500">
                        Confirmed {formatDate(item.graduated_at)}
                      </p>
                    ) : null}
                  </Td>
                  <Td>{item.feedback_count}</Td>
                  <Td>
                    <div className="flex flex-wrap justify-end gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        icon={<Eye className="h-3.5 w-3.5" />}
                        onClick={() => openPreview("student", item.student_id, item.name)}
                      >
                        Preview
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        icon={<Download className="h-3.5 w-3.5" />}
                        disabled={busy}
                        onClick={() => void handleExport("student", item.student_id, item.name)}
                      >
                        Export
                      </Button>
                      {legacyDeidentified ? (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            const row = legacyRowFor("student", item.student_id);
                            if (row) openLegacyCleanup(row);
                            else notify("Reload the legacy preview before cleanup.", "error");
                          }}
                        >
                          Legacy cleanup
                        </Button>
                      ) : null}
                      {!item.graduated_at && !legacyDeidentified ? (
                        <Button
                          size="sm"
                          icon={<UserMinus className="h-3.5 w-3.5" />}
                          onClick={() => {
                            setMarkReason("");
                            setMarkTarget({ type: "student", id: item.student_id, label: item.name });
                          }}
                        >
                          Confirm graduation
                        </Button>
                      ) : null}
                      {item.graduated_at && !legacyDeidentified ? (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => void revoke("student", item.student_id, item.name)}
                        >
                          Revoke
                        </Button>
                      ) : null}
                    </div>
                  </Td>
                </tr>
              );
            })}
          </tbody>
        </Table>
      ) : (
        <EmptyState
          title="No students match this filter"
          description="Graduation is confirmed explicitly here; it is never inferred from a semester or roster."
        />
      )}
    </SectionCard>
  );

  const facultyTable = (
    <SectionCard title={`Faculty (${faculty.data?.total ?? 0})`}>
      <div className="mb-4 flex flex-wrap gap-3">
        <Input
          aria-label="Search faculty"
          className="max-w-sm"
          value={facultySearch}
          onChange={(event) => setFacultySearch(event.target.value)}
          placeholder="Search name, email or department"
        />
        <Select
          aria-label="Faculty lifecycle filter"
          className="max-w-xs"
          value={facultyScope}
          onChange={(event) =>
            setFacultyScope(event.target.value as "all" | "departed" | "deidentified")
          }
        >
          <option value="all">All faculty</option>
          <option value="departed">Departure confirmed</option>
          <option value="deidentified">Legacy de-identified records</option>
        </Select>
      </div>
      {faculty.error ? <Alert variant="error">{faculty.error}</Alert> : null}
      {faculty.loading ? (
        <LoadingBlock label="Loading faculty…" />
      ) : filteredFaculty.length ? (
        <Table>
          <thead>
            <tr>
              <Th>Faculty</Th>
              <Th>Department</Th>
              <Th>Status</Th>
              <Th>Offerings / responses</Th>
              <Th className="text-right">Actions</Th>
            </tr>
          </thead>
          <tbody>
            {filteredFaculty.map((item) => {
              const legacyDeidentified = Boolean(item.deidentified_at);
              return (
                <tr key={item.faculty_id}>
                  <Td>
                    <p className="font-medium">{item.name}</p>
                    <p className="text-xs text-slate-500">{item.email}</p>
                  </Td>
                  <Td>{item.department_name}</Td>
                  <Td>
                    <div className="flex flex-wrap gap-1.5">
                      {legacyDeidentified ? (
                        <Badge variant="outline">Legacy de-identified</Badge>
                      ) : item.departed_at ? (
                        <Badge variant="warning">Departure confirmed</Badge>
                      ) : (
                        <Badge variant={item.status === "approved" ? "success" : "default"}>
                          {item.status}
                        </Badge>
                      )}
                    </div>
                    {item.departed_at ? (
                      <p className="mt-1 text-xs text-slate-500">
                        Confirmed {formatDate(item.departed_at)}
                      </p>
                    ) : null}
                  </Td>
                  <Td>
                    {item.offering_count} / {item.response_count}
                  </Td>
                  <Td>
                    <div className="flex flex-wrap justify-end gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        icon={<Eye className="h-3.5 w-3.5" />}
                        onClick={() => openPreview("faculty", item.faculty_id, item.name)}
                      >
                        Preview
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        icon={<Download className="h-3.5 w-3.5" />}
                        disabled={busy}
                        onClick={() => void handleExport("faculty", item.faculty_id, item.name)}
                      >
                        Export
                      </Button>
                      {legacyDeidentified ? (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            const row = legacyRowFor("faculty", item.faculty_id);
                            if (row) openLegacyCleanup(row);
                            else notify("Reload the legacy preview before cleanup.", "error");
                          }}
                        >
                          Legacy cleanup
                        </Button>
                      ) : null}
                      {!item.departed_at && !legacyDeidentified ? (
                        <Button
                          size="sm"
                          icon={<UserMinus className="h-3.5 w-3.5" />}
                          onClick={() => {
                            setMarkReason("");
                            setMarkTarget({
                              type: "faculty",
                              id: item.faculty_id,
                              label: item.name,
                            });
                          }}
                        >
                          Confirm departure
                        </Button>
                      ) : null}
                      {item.departed_at && !legacyDeidentified ? (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => void revoke("faculty", item.faculty_id, item.name)}
                        >
                          Revoke
                        </Button>
                      ) : null}
                    </div>
                  </Td>
                </tr>
              );
            })}
          </tbody>
        </Table>
      ) : (
        <EmptyState
          title="No faculty match this filter"
          description="Departure is confirmed explicitly here; it is never inferred from assignments."
        />
      )}
    </SectionCard>
  );

  const breakdown = deletionBreakdown(impactData);
  const currentImpactData = impactData;

  const previewPanel = preview ? (
    <SectionCard
      title={`Cleanup preview · ${preview.label}`}
      action={
        <Button variant="ghost" size="sm" onClick={closePreview}>
          Close
        </Button>
      }
    >
      {impactLoading ? (
        <LoadingBlock label="Loading the impact preview…" />
      ) : impactError ? (
        <Alert variant="error">{impactError}</Alert>
      ) : currentImpactData ? (
        <div className="space-y-4">
          {currentImpactData.blockers.length ? (
            <Alert variant="warning" title="Permanent deletion is currently blocked">
              <ul className="list-disc space-y-1 pl-5">
                {currentImpactData.blockers.map((blocker) => (
                  <li key={blocker.code}>{blocker.message}</li>
                ))}
              </ul>
            </Alert>
          ) : (
            <Alert variant="success" title="Ready for permanent deletion">
              The export and confirmation requirements are the only remaining steps.
            </Alert>
          )}

          {currentImpactData.entity_type === "faculty" ? (
            <Alert variant="info" title="Historical faculty label">
              Historical feedback and reports will display as{" "}
              <strong>{currentImpactData.former_faculty_label}</strong>. The original name and
              email are permanently removed.
            </Alert>
          ) : null}

          <div className="grid gap-4 lg:grid-cols-2">
            <div>
              <h3 className="mb-2 text-sm font-semibold text-slate-900">Will be permanently deleted</h3>
              <div className="grid gap-3 sm:grid-cols-2">
                {breakdown.toDelete.map(([label, value]) => (
                  <div key={String(label)} className="rounded-lg border border-red-200 bg-red-50 p-3">
                    <p className="text-xs uppercase tracking-wide text-red-700">{label}</p>
                    <p className="text-lg font-semibold text-red-900">{value}</p>
                  </div>
                ))}
              </div>
            </div>
            <div>
              <h3 className="mb-2 text-sm font-semibold text-slate-900">Historical Feedback Preserved</h3>
              <div className="grid gap-3 sm:grid-cols-2">
                {breakdown.toPreserve.map(([label, value]) => (
                  <div key={String(label)} className="rounded-lg border border-emerald-200 bg-emerald-50 p-3">
                    <p className="text-xs uppercase tracking-wide text-emerald-700">{label}</p>
                    <p className="text-lg font-semibold text-emerald-900">{value}</p>
                  </div>
                ))}
              </div>
            </div>
          </div>

          <Alert variant="warning" title="Permanent deletion cannot be undone">
            {currentImpactData.deletion_notice}
          </Alert>

          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              icon={<Download className="h-4 w-4" />}
              loading={busy}
              onClick={() => void handleExport(preview.type, preview.id, preview.label)}
            >
              Export data
            </Button>
            <Button
              variant="destructive"
              icon={<ShieldCheck className="h-4 w-4" />}
              disabled={!currentImpactData.can_delete || Boolean(currentImpactData.deidentified_at)}
              onClick={() => openDelete(preview.type, preview.id, preview.label)}
            >
              Permanently Delete
            </Button>
          </div>

          {currentImpactData.deidentified_at ? (
            <Alert variant="warning" title="Legacy Phase 1 record">
              This record was pseudonymised in Phase 1 and still contains remaining personal
              fields. Use the Legacy Phase 1 cleanup section below to review its dependencies,
              export it as a backup and confirm legacy cleanup explicitly.
            </Alert>
          ) : null}

          {selectedExportId ? (
            <Alert variant="success">
              <p>
                Export verified. You can permanently delete within{" "}
                {currentImpactData.export_window_minutes} minutes.
              </p>
              {selectedExportMeta ? (
                <p className="mt-1 text-xs">
                  Export ID: <code>{selectedExportMeta.exportId}</code>
                  {selectedExportMeta.exportedAt
                    ? ` · ${formatDateTime(selectedExportMeta.exportedAt)}`
                    : ""}
                </p>
              ) : null}
            </Alert>
          ) : (
            <Alert variant="info">
              Export the data first. Permanent deletion is refused without a recent successful
              export.
            </Alert>
          )}

          <div>
            <h3 className="mb-2 text-sm font-semibold text-slate-900">Record lifecycle history</h3>
            <HistoryTable history={currentImpactData.history} />
          </div>
        </div>
      ) : null}
    </SectionCard>
  ) : null;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Data lifecycle"
        description="Confirm graduation or departure, export the record, then permanently delete personal data while preserving historical feedback and reports under stable historical labels where applicable."
      />

      <Alert variant="warning" title="Permanent deletion is irreversible">
        It never happens automatically. A student or faculty member is only permanently deleted
        after an administrator confirms the lifecycle change, downloads an export and types the
        current identifier. Historical feedback, ratings, comments, offerings and reports are
        preserved without the person's account identity; verbatim comments and historical context
        may still be identifying.
      </Alert>

      {result ? (
        <Alert variant="success" title="Permanent deletion completed">
          <p>{result.message}</p>
          <p className="mt-1">
            Historical Feedback Preserved: {preservedSummary(result)}
            {result.former_faculty_label ? (
              <>
                {" "}
                Historical faculty label: <strong>{result.former_faculty_label}</strong>.
              </>
            ) : null}
          </p>
        </Alert>
      ) : null}

      <div role="tablist" aria-label="Data lifecycle tabs" className="flex flex-wrap gap-2">
        <Button
          role="tab"
          aria-selected={tab === "student"}
          variant={tab === "student" ? "primary" : "outline"}
          icon={<UserX className="h-4 w-4" />}
          onClick={() => {
            setTab("student");
            closePreview();
          }}
        >
          Student Graduation Cleanup
        </Button>
        <Button
          role="tab"
          aria-selected={tab === "faculty"}
          variant={tab === "faculty" ? "primary" : "outline"}
          icon={<UserMinus className="h-4 w-4" />}
          onClick={() => {
            setTab("faculty");
            closePreview();
          }}
        >
          Faculty Departure Cleanup
        </Button>
      </div>

      {tab === "student" ? studentTable : facultyTable}
      {previewPanel}
      {legacyCleanupSection}

      <SectionCard title="Cleanup history">
        <p className="mb-3 text-sm text-slate-600">
          Completed permanent deletions. This history is non-identifying: it stores no names, USNs,
          emails, passwords or tokens.
        </p>
        {cleanupHistory.error ? <Alert variant="error">{cleanupHistory.error}</Alert> : null}
        {cleanupHistory.loading && !cleanupHistory.data ? (
          <LoadingBlock label="Loading cleanup history…" />
        ) : cleanupHistory.data?.items.length ? (
          <Table>
            <thead>
              <tr>
                <Th>Cleanup</Th>
                <Th>Preserved historical data</Th>
                <Th>Completed</Th>
              </tr>
            </thead>
            <tbody>
              {cleanupHistory.data.items.map((entry, index) => (
                <tr key={`${entry.action}-${entry.entity_id}-${entry.created_at}-${index}`}>
                  <Td>{cleanupActionLabel(entry.action)}</Td>
                  <Td>{cleanupDetails(entry)}</Td>
                  <Td>{formatDateTime(entry.created_at)}</Td>
                </tr>
              ))}
            </tbody>
          </Table>
        ) : (
          <EmptyState
            title="No permanent deletions recorded yet"
            description="Cleanup history appears after a student or faculty record is permanently deleted."
          />
        )}
      </SectionCard>

      <Modal
        open={Boolean(markTarget)}
        title={markTarget?.type === "student" ? "Confirm graduation" : "Confirm departure"}
        description={
          markTarget?.type === "student"
            ? "This archives the account and records that graduation was verified by an administrator."
            : "This marks the account inactive and records that departure was verified by an administrator."
        }
        onClose={() => setMarkTarget(null)}
        footer={
          <>
            <Button variant="outline" onClick={() => setMarkTarget(null)}>
              Cancel
            </Button>
            <Button loading={busy} onClick={() => void submitMark()}>
              Confirm
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <p className="text-sm text-slate-600">{markTarget?.label}</p>
          <Field label="Reason" htmlFor="lifecycle-reason" hint="Recorded in the audit log.">
            <Textarea
              id="lifecycle-reason"
              value={markReason}
              onChange={(event) => setMarkReason(event.target.value)}
              placeholder="For example: completed semester 8 in 2025-26"
            />
          </Field>
        </div>
      </Modal>

      <Modal
        open={Boolean(deleteTarget)}
        title={
          deleteTarget?.type === "student"
            ? "Permanently delete student"
            : "Permanently delete faculty member"
        }
        description="This permanently deletes personal records and cannot be undone."
        onClose={() => setDeleteTarget(null)}
        footer={
          <>
            <Button variant="outline" onClick={() => setDeleteTarget(null)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              loading={busy}
              disabled={!canDelete}
              onClick={() => void submitDelete()}
            >
              Permanently Delete
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <p className="text-sm text-slate-600">{deleteTarget?.label}</p>

          <Alert variant="warning" title="What will be permanently deleted">
            {deleteTarget?.type === "student"
              ? "Name, USN, account, recovery email, password hash, roster entries, outstanding reset tokens and identifying audit entries."
              : "Name, email, account, password hash, subject assignments, subject requests, outstanding reset tokens and identifying audit entries."}
          </Alert>
          <Alert variant="info" title="Historical Feedback Preserved">
            {deleteTarget?.type === "student"
              ? "Feedback ratings, comments and subject/year/semester context are preserved without a student link. Verbatim comments may still mention a person. The original student record is removed."
              : `Offerings, feedback ratings and comments, and performance reports are preserved under the stable historical label ${
                  currentImpactData && currentImpactData.entity_type === "faculty"
                    ? currentImpactData.former_faculty_label
                    : "Former Faculty Member ###"
                }. Direct account identity fields are removed from the snapshot; verbatim comments and historical context may still be identifying.`}
          </Alert>

          {deleteTarget?.type === "faculty" && currentImpactData?.entity_type === "faculty" ? (
            <p className="text-sm text-slate-700">
              Historical faculty label:{" "}
              <strong>{currentImpactData.former_faculty_label}</strong>
            </p>
          ) : null}

          {!selectedExportId ? (
            <Alert variant="error">
              No verified export for this record. Use <strong>Export data</strong> first.
            </Alert>
          ) : null}

          <Field
            label={
              deleteTarget?.type === "student"
                ? "Type the student USN to confirm permanent deletion"
                : "Type the faculty email to confirm permanent deletion"
            }
            htmlFor="lifecycle-confirmation"
          >
            <Input
              id="lifecycle-confirmation"
              value={deleteTarget?.confirmation ?? ""}
              onChange={(event) =>
                setDeleteTarget((current) =>
                  current ? { ...current, confirmation: event.target.value } : current,
                )
              }
              autoComplete="off"
            />
          </Field>

          <Field
            label="Reason"
            htmlFor="lifecycle-delete-reason"
            hint="Recorded in the non-identifying cleanup audit log. Known identifiers are redacted."
          >
            <Textarea
              id="lifecycle-delete-reason"
              value={deleteTarget?.reason ?? ""}
              onChange={(event) =>
                setDeleteTarget((current) =>
                  current ? { ...current, reason: event.target.value } : current,
                )
              }
            />
          </Field>

          <label className="flex items-start gap-2 text-sm text-slate-700">
            <input
              type="checkbox"
              className="mt-1 h-4 w-4 rounded border-slate-300"
              checked={Boolean(deleteTarget?.acknowledged)}
              onChange={(event) =>
                setDeleteTarget((current) =>
                  current ? { ...current, acknowledged: event.target.checked } : current,
                )
              }
            />
            I understand that personal data is permanently deleted and cannot be recovered, and that
            historical feedback is preserved without the account link, while verbatim comments and
            historical context may still be identifying.
          </label>
        </div>
      </Modal>

      <Modal
        open={Boolean(legacyTarget)}
        title="Clean up legacy Phase 1 record"
        description="Explicit administrator-controlled cleanup. The exported JSON is your reversible backup; database cleanup cannot be undone."
        onClose={() => setLegacyTarget(null)}
        footer={
          <>
            <Button variant="outline" onClick={() => setLegacyTarget(null)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              loading={busy}
              disabled={!canCleanupLegacy}
              onClick={() => void submitLegacyCleanup()}
            >
              Clean Up Legacy Record
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <p className="text-sm text-slate-600">{legacyTarget?.label}</p>

          <Alert variant="warning" title="Review before cleanup">
            {legacyTarget?.preservationNotice}
          </Alert>

          {legacyTarget?.blockers.length ? (
            <Alert variant="error" title="Cleanup is blocked">
              <ul className="list-disc space-y-1 pl-5">
                {legacyTarget.blockers.map((blocker) => (
                  <li key={blocker.code}>{blocker.message}</li>
                ))}
              </ul>
            </Alert>
          ) : null}

          <div>
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Remaining personal fields to remove
            </p>
            <div className="mt-1 flex flex-wrap gap-1.5">
              {(legacyTarget?.remainingFields ?? []).map((field) => (
                <Badge key={field} variant="warning">
                  {field}
                </Badge>
              ))}
            </div>
          </div>

          {!legacyExportId ? (
            <Alert variant="error">
              No verified export for this legacy record. Use <strong>Export backup</strong> before
              cleanup.
            </Alert>
          ) : (
            <Alert variant="success">
              <p>
                Export verified. The downloaded file is the reversible backup of identifying
                metadata; database cleanup itself cannot be undone.
              </p>
              {legacyExportMeta ? (
                <div className="mt-1 space-y-1 text-xs">
                  <p>
                    Export ID: <code>{legacyExportMeta.exportId}</code>
                    {legacyExportMeta.exportedAt
                      ? ` · ${formatDateTime(legacyExportMeta.exportedAt)}`
                      : ""}
                  </p>
                  {legacyExportMeta.counts ? (
                    <p>
                      Export contents:{" "}
                      {Object.entries(legacyExportMeta.counts)
                        .map(([key, value]) => `${key.replace(/_/g, " ")} ${value}`)
                        .join(" · ")}
                    </p>
                  ) : null}
                </div>
              ) : null}
              <p className="mt-1 text-xs">
                Open the downloaded JSON and verify it contains this record and its linked history
                before cleanup. Keep it encrypted at rest, accessible only to authorised
                administrators, and delete it once the retention requirement is met.
              </p>
            </Alert>
          )}

          <Field
            label={
              legacyTarget?.type === "student"
                ? "Type the student USN to confirm legacy cleanup"
                : "Type the faculty email to confirm legacy cleanup"
            }
            htmlFor="legacy-confirmation"
          >
            <Input
              id="legacy-confirmation"
              value={legacyTarget?.confirmation ?? ""}
              onChange={(event) =>
                setLegacyTarget((current) =>
                  current ? { ...current, confirmation: event.target.value } : current,
                )
              }
              autoComplete="off"
            />
          </Field>

          <Field
            label="Reason"
            htmlFor="legacy-cleanup-reason"
            hint="Recorded in the non-identifying cleanup audit log. Known identifiers are redacted."
          >
            <Textarea
              id="legacy-cleanup-reason"
              value={legacyTarget?.reason ?? ""}
              onChange={(event) =>
                setLegacyTarget((current) =>
                  current ? { ...current, reason: event.target.value } : current,
                )
              }
            />
          </Field>

          <label className="flex items-start gap-2 text-sm text-slate-700">
            <input
              type="checkbox"
              className="mt-1 h-4 w-4 rounded border-slate-300"
              checked={Boolean(legacyTarget?.acknowledgedHistory)}
              onChange={(event) =>
                setLegacyTarget((current) =>
                  current ? { ...current, acknowledgedHistory: event.target.checked } : current,
                )
              }
            />
            I understand legacy cleanup removes the remaining personal fields permanently, cannot be
            undone in the database, and preserved feedback, comments and historical context may
            still identify a person.
          </label>

          <label className="flex items-start gap-2 text-sm text-slate-700">
            <input
              type="checkbox"
              className="mt-1 h-4 w-4 rounded border-slate-300"
              checked={Boolean(legacyTarget?.acknowledgedDependencies)}
              onChange={(event) =>
                setLegacyTarget((current) =>
                  current ? { ...current, acknowledgedDependencies: event.target.checked } : current,
                )
              }
            />
            I reviewed the dependency counts and historical data shown in the legacy preview, and I
            downloaded the audited export before cleanup.
          </label>
        </div>
      </Modal>
    </div>
  );
}
