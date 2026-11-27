"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import { WorkspaceApiAlert } from "@/components/workspace/WorkspaceApiAlert";
import {
  EmptyState,
  ErrorBoundary,
  LoadingSkeleton,
  LockedProPreview,
  OfflineRetryBanner,
  SequenceConflictModal,
} from "@/components/workspace/WorkspaceStateViews";
import { hasAuthToken, isDemoModeClient } from "@/lib/auth-client";
import { resolveWorkspaceUiState, type UserTier, type WorkspaceUiInput } from "@/lib/ui-state-machine";
import {
  isUuid,
  shouldHydrateLive,
  shouldSyncLiveEntity,
  triggerBlobDownload,
  workspaceCall,
} from "@/lib/workspace-api";
import { TeacherHeader } from "./TeacherHeader";
import { LiveProctorPanel } from "./LiveProctorPanel";
import {
  createDemoTeacherClassData,
  createEmptyTeacherClassData,
  type ClassAssignmentOption,
  type ClassItemAnalysisRow,
  type CopilotRemediationCluster,
  type PublishedPaperOption,
  type StudentGradeRow,
  type TeacherClassLmsData,
} from "./types";

export interface TeacherClassLmsShellProps {
  classId: string;
  initialData?: TeacherClassLmsData;
  initialUserTier?: UserTier;
  initialUiOverrides?: Partial<WorkspaceUiInput>;
  fetchFn?: typeof fetch;
  apiBase?: string;
}

export function buildGradebookCsv(students: readonly StudentGradeRow[]): string {
  const header = ["student_code", "student_name", "status", "submitted_at", "score"].join(",");
  const rows = students.map((s) => {
    const status = !s.submitted ? "NOT_SUBMITTED" : s.isLate ? "LATE" : "ON_TIME";
    const safeName = `"${s.studentName.replace(/"/g, '""')}"`;
    return [s.studentCode, safeName, status, s.submittedAt ?? "", s.score !== null ? s.score.toFixed(2) : ""].join(
      ",",
    );
  });
  return [header, ...rows].join("\n");
}

interface BackendGradebookRow {
  membership_id?: string;
  student_label?: string;
  score?: string;
  submitted_at?: string | null;
  due_at?: string | null;
}

/** Gradebook rows of `GET /classes/{id}/gradebook` as the table rows; a row without `submitted_at` has no score yet. */
export function mapGradebookRows(rows: readonly BackendGradebookRow[]): StudentGradeRow[] {
  return rows.map((row, idx) => {
    const submittedAt = row.submitted_at ?? null;
    const dueAt = row.due_at ?? null;
    const score = Number(row.score);
    return {
      studentId: row.membership_id ?? `mem-${idx + 1}`,
      studentCode: (row.membership_id ?? `HS${idx + 1}`).slice(0, 8),
      studentName: row.student_label || `Học sinh ${idx + 1}`,
      submitted: submittedAt !== null,
      submittedAt,
      isLate: submittedAt !== null && dueAt !== null && new Date(submittedAt) > new Date(dueAt),
      score: submittedAt !== null && Number.isFinite(score) ? score : null,
      attemptId: null,
      weakTopicIds: [],
    };
  });
}

interface BackendHardQuestion {
  question_id?: string;
  attempt_count?: number;
  wrong_count?: number;
  error_rate?: string | number;
  top_wrong_distractor?: string | null;
}

/** `top_5_hardest_questions` of `GET /classes/{id}/item-analysis` as cards (the API gives counts, not stems or per-option shares). */
export function mapItemAnalysis(rows: readonly BackendHardQuestion[]): ClassItemAnalysisRow[] {
  return rows.map((row, idx) => {
    const id = row.question_id ?? `q-${idx + 1}`;
    const rate = Number(row.error_rate);
    const top = String(row.top_wrong_distractor ?? "").trim().toUpperCase();
    return {
      questionId: id,
      stableCode: id.slice(0, 8),
      topicName: `${row.wrong_count ?? 0}/${row.attempt_count ?? 0} lượt làm sai`,
      stemMd: "",
      totalResponses: row.attempt_count ?? 0,
      wrongRatePct: Number.isFinite(rate) ? Math.round(rate * 1000) / 10 : 0,
      topDistractorKey: top === "A" || top === "B" || top === "C" || top === "D" ? top : "A",
      distractors: [],
    };
  });
}

export function TeacherClassLmsShell({
  classId,
  initialData,
  initialUserTier = "TEACHER_PRO",
  initialUiOverrides,
  fetchFn,
  apiBase = "",
}: TeacherClassLmsShellProps) {
  const [userTier, setUserTier] = useState<UserTier>(initialUserTier);
  // Sample data only where it is asked for: handed in, a test client, offline, or `?demo=1`. A real session starts empty.
  const sampleAllowed = Boolean(initialData || fetchFn) || apiBase === "__OFFLINE__";
  const [classData, setClassData] = useState<TeacherClassLmsData>(
    () => initialData ?? (sampleAllowed ? createDemoTeacherClassData(classId) : createEmptyTeacherClassData(classId)),
  );
  const [sessionKind, setSessionKind] = useState<"checking" | "live" | "sample" | "signed-out">(
    sampleAllowed ? "sample" : "checking",
  );
  const [liveLoaded, setLiveLoaded] = useState(false);
  const [filterMode, setFilterMode] = useState<"ALL" | "SUBMITTED" | "UNSUBMITTED" | "LATE">("ALL");
  const [confirmingClusterId, setConfirmingClusterId] = useState<string | null>(null);
  const [statusFeedback, setStatusFeedback] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);
  const [apiErrorStatus, setApiErrorStatus] = useState<number | null>(null);
  const [lastExportCsv, setLastExportCsv] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [conflictDismissed, setConflictDismissed] = useState(false);
  const [classAssignments, setClassAssignments] = useState<readonly ClassAssignmentOption[]>([]);
  const [publishedPapers, setPublishedPapers] = useState<readonly PublishedPaperOption[]>([]);
  const [pickedPaperId, setPickedPaperId] = useState("");
  const [isAssigning, setIsAssigning] = useState(false);
  const [activeRevealPolicy, setActiveRevealPolicy] = useState<string>("AFTER_DUE");
  const [isUpdatingReveal, setIsUpdatingReveal] = useState(false);

  /** The assignments of the class (newest first) and the gradebook of the chosen one, from the backend. */
  const loadAssignmentsAndGradebook = useCallback(
    async (liveClassId: string, preferredAssignmentId?: string) => {
      const listed = await workspaceCall<ClassAssignmentOption[]>({
        url: `/api/v1/assignments?class_id=${encodeURIComponent(liveClassId)}`,
        method: "GET",
        fetchFn,
        apiBase,
        redirectOn401: false,
      });
      if (!listed.ok) {
        if (listed.status !== 404 && listed.status !== 422) {
          setApiError(listed.error);
          setApiErrorStatus(listed.status);
        }
        return;
      }
      const assignments = Array.isArray(listed.data) ? listed.data.filter((a) => isUuid(a?.id)) : [];
      setClassAssignments(assignments);
      const active = assignments.find((a) => a.id === preferredAssignmentId) ?? assignments[0];
      if (!active) return;
      setActiveRevealPolicy(active.reveal_policy ?? "AFTER_DUE");
      setClassData((prev) => ({
        ...prev,
        classId: liveClassId,
        activeAssignmentId: active.id,
        assessmentVersionId: active.assessment_version_id,
        activeAssessmentTitle: active.assessment_title || prev.activeAssessmentTitle,
      }));
      const book = await workspaceCall<{ rows?: BackendGradebookRow[] }>({
        url: `/api/v1/classes/${encodeURIComponent(liveClassId)}/gradebook?assignment_id=${encodeURIComponent(active.id)}`,
        method: "GET",
        fetchFn,
        apiBase,
        redirectOn401: false,
      });
      if (!book.ok) {
        if (book.status !== 404 && book.status !== 422) {
          setApiError(book.error);
          setApiErrorStatus(book.status);
        }
        return;
      }
      if (Array.isArray(book.data?.rows) && book.data.rows.length > 0) {
        const rows = mapGradebookRows(book.data.rows);
        setClassData((prev) => ({ ...prev, students: rows }));
      }
      const analysis = await workspaceCall<{ top_5_hardest_questions?: BackendHardQuestion[] }>({
        url: `/api/v1/classes/${encodeURIComponent(liveClassId)}/item-analysis?assignment_id=${encodeURIComponent(active.id)}`,
        method: "GET",
        fetchFn,
        apiBase,
        redirectOn401: false,
      });
      if (analysis.ok && Array.isArray(analysis.data?.top_5_hardest_questions)) {
        const items = mapItemAnalysis(analysis.data.top_5_hardest_questions);
        setClassData((prev) => ({ ...prev, topMissedItems: items }));
      }
    },
    [apiBase, fetchFn],
  );

  // Decide, once the browser is there, what this session is: sample data (`?demo=1`), a signed-in teacher, or neither.
  useEffect(() => {
    if (sessionKind !== "checking") return;
    if (isDemoModeClient()) {
      setClassData(createDemoTeacherClassData(classId));
      setSessionKind("sample");
      return;
    }
    setSessionKind(hasAuthToken() ? "live" : "signed-out");
  }, [sessionKind, classId]);

  useEffect(() => {
    if (sessionKind === "checking") return;
    if (!shouldHydrateLive({ hasInitialData: Boolean(initialData), apiBase, entityIds: [classId] })) {
      setLiveLoaded(true); // nothing to wait for: not signed in, or not a real class id
      return;
    }
    let active = true;
    void workspaceCall<{
      classroom?: { id?: string; name?: string; invite_code?: string };
      members?: Array<{
        membership_id?: string;
        display_name?: string | null;
        role_in_class?: string;
        status?: string;
      }>;
    }>({
      url: `/api/v1/classes/${encodeURIComponent(classId)}`,
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    }).then(async (result) => {
      if (!active) return;
      if (!result.ok) {
        if (result.status !== 404 && result.status !== 422) {
          setApiError(result.error);
          setApiErrorStatus(result.status);
        }
        return;
      }
      const remote = result.data;
      if (!remote?.classroom) return;
      const liveClassId = isUuid(remote.classroom.id) ? remote.classroom.id : classId;
      const studentMembers = (remote.members ?? [])
        .filter((m) => (m.role_in_class ?? "STUDENT") === "STUDENT" && (m.status ?? "ACTIVE") === "ACTIVE")
        .map<StudentGradeRow>((m, idx) => ({
          studentId: m.membership_id ?? `mem-${idx + 1}`,
          studentCode: (m.membership_id ?? `HS${idx + 1}`).slice(0, 8),
          studentName: m.display_name || `Học sinh ${idx + 1}`,
          submitted: false,
          submittedAt: null,
          isLate: false,
          score: null,
          attemptId: null,
          weakTopicIds: [],
        }));
      setClassData((prev) => ({
        ...prev,
        classId: liveClassId,
        className: remote.classroom?.name || prev.className,
        inviteCode: remote.classroom?.invite_code || prev.inviteCode,
        ...(studentMembers.length > 0 ? { students: studentMembers } : {}),
      }));
      // Published papers to hand out, then what is already assigned and how the class did.
      const papers = await workspaceCall<PublishedPaperOption[]>({
        url: "/api/v1/assessments",
        method: "GET",
        fetchFn,
        apiBase,
        redirectOn401: false,
      });
      if (!active) return;
      if (papers.ok && Array.isArray(papers.data)) {
        const usable = papers.data.filter((p) => isUuid(p?.id) && isUuid(p?.current_version_id));
        setPublishedPapers(usable);
        const first = usable[0];
        if (first) {
          setPickedPaperId((prev) => prev || first.id);
          setClassData((prev) =>
            isUuid(prev.assessmentVersionId)
              ? prev
              : { ...prev, assessmentVersionId: first.current_version_id ?? prev.assessmentVersionId },
          );
        }
      }
      await loadAssignmentsAndGradebook(liveClassId);
    }).finally(() => {
      if (active) setLiveLoaded(true);
    });
    return () => {
      active = false;
    };
  }, [apiBase, classId, fetchFn, initialData, loadAssignmentsAndGradebook, sessionKind]);

  const uiResolution = useMemo(
    () =>
      resolveWorkspaceUiState({
        isLoading: sessionKind === "live" && !liveLoaded,
        // A live class with nobody in it yet still shows the page: the teacher can hand out a paper before students join.
        itemCount: sessionKind === "live" ? Math.max(classData.students.length, 1) : classData.students.length,
        requiresProAsset: classData.requiresProAsset,
        userTier,
        previewPdfUrl: classData.previewPdfUrl,
        rawAssetUrl: classData.rawAssetUrl,
        ...initialUiOverrides,
        ...(conflictDismissed ? { isSequenceConflict409: false } : {}),
      }),
    [classData, userTier, initialUiOverrides, conflictDismissed, sessionKind, liveLoaded],
  );

  const unsubmittedStudents = useMemo(
    () => classData.students.filter((s) => !s.submitted),
    [classData.students],
  );

  const filteredStudents = useMemo(() => {
    if (filterMode === "SUBMITTED") return classData.students.filter((s) => s.submitted);
    if (filterMode === "UNSUBMITTED") return unsubmittedStudents;
    if (filterMode === "LATE") return classData.students.filter((s) => s.submitted && s.isLate);
    return classData.students;
  }, [classData.students, unsubmittedStudents, filterMode]);

  const distributionBuckets = useMemo(() => {
    const scored = classData.students.filter((s): s is StudentGradeRow & { score: number } => s.score !== null);
    const defs = [
      { label: "< 5.0", min: 0, max: 4.999 },
      { label: "5.0–6.4", min: 5.0, max: 6.499 },
      { label: "6.5–7.9", min: 6.5, max: 7.999 },
      { label: "8.0–8.9", min: 8.0, max: 8.999 },
      { label: "9.0–10", min: 9.0, max: 10.01 },
    ];
    return defs.map((d) => {
      const count = scored.filter((s) => s.score >= d.min && s.score <= d.max).length;
      const pct = scored.length > 0 ? Math.round((count / scored.length) * 100) : 0;
      return { ...d, count, pct };
    });
  }, [classData.students]);

  const handleExportCsv = async () => {
    setApiError(null);
    setApiErrorStatus(null);
    const localCsv = buildGradebookCsv(classData.students);
    setLastExportCsv(localCsv);
    const targetClassId = classData.classId || classId;
    const csvFilename = `bang-diem-${targetClassId || "lop"}.csv`;
    if (
      !shouldSyncLiveEntity({
        fetchFn,
        apiBase,
        entityIds: [targetClassId, classData.activeAssignmentId],
      })
    ) {
      triggerBlobDownload(new Blob([localCsv], { type: "text/csv;charset=utf-8;" }), csvFilename);
      setStatusFeedback(`Đã xuất bảng điểm CSV demo gồm ${classData.students.length} học sinh (cục bộ).`);
      return;
    }
    const assignmentQuery = isUuid(classData.activeAssignmentId)
      ? `?assignment_id=${encodeURIComponent(classData.activeAssignmentId)}`
      : "";
    const result = await workspaceCall<string>({
      url: `/api/v1/classes/${encodeURIComponent(targetClassId)}/gradebook/export${assignmentQuery}`,
      method: "GET",
      fetchFn,
      apiBase,
    });
    if (!result.ok) {
      setApiError(result.error);
      setApiErrorStatus(result.status);
      setStatusFeedback(null);
      return;
    }
    const csvPayload =
      typeof result.data === "string" && result.data.includes(",") ? result.data : localCsv;
    setLastExportCsv(csvPayload);
    triggerBlobDownload(new Blob([csvPayload], { type: "text/csv;charset=utf-8;" }), csvFilename);
    setStatusFeedback(`Đã xuất bảng điểm CSV gồm ${classData.students.length} học sinh.`);
  };

  const handleAssignPaper = async () => {
    const paper = publishedPapers.find((p) => p.id === pickedPaperId);
    if (!paper?.current_version_id) return;
    setIsAssigning(true);
    setApiError(null);
    setApiErrorStatus(null);
    try {
      const result = await workspaceCall<{ id?: string }>({
        url: "/api/v1/assignments",
        method: "POST",
        json: { class_id: classData.classId, assessment_version_id: paper.current_version_id },
        fetchFn,
        apiBase,
      });
      if (!result.ok) {
        setApiError(result.error);
        setApiErrorStatus(result.status);
        setStatusFeedback(null);
        return;
      }
      await loadAssignmentsAndGradebook(classData.classId, result.data?.id);
      setStatusFeedback(`Đã giao đề "${paper.title}" cho lớp ${classData.className}.`);
    } finally {
      setIsAssigning(false);
    }
  };

  const canAssignLive =
    isUuid(classData.classId) && (Boolean(fetchFn) || shouldSyncLiveEntity({ apiBase, entityIds: [classData.classId] }));

  const handleUpdateRevealPolicy = async (nextPolicy: string) => {
    const activeAssignmentId = classData.activeAssignmentId;
    if (!activeAssignmentId || !isUuid(activeAssignmentId)) return;
    setIsUpdatingReveal(true);
    setApiError(null);
    setApiErrorStatus(null);
    const res = await workspaceCall<{ reveal_policy?: string }>({
      url: `/api/v1/assignments/${encodeURIComponent(activeAssignmentId)}`,
      method: "PATCH",
      json: {
        reveal_policy: nextPolicy,
        ...(nextPolicy === "IMMEDIATE" ? { manually_released: true } : {}),
      },
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setIsUpdatingReveal(false);
    if (!res.ok) {
      setApiError(res.error);
      setApiErrorStatus(res.status);
      return;
    }
    const updatedPolicy = res.data?.reveal_policy ?? nextPolicy;
    setActiveRevealPolicy(updatedPolicy);
    setClassAssignments((prev) =>
      prev.map((a) => (a.id === activeAssignmentId ? { ...a, reveal_policy: updatedPolicy } : a)),
    );
    setStatusFeedback(
      updatedPolicy === "IMMEDIATE"
        ? "Đã công bố điểm cho học sinh xem ngay (IMMEDIATE)."
        : `Đã cập nhật chế độ công bố điểm sang ${updatedPolicy}.`,
    );
  };

  const handleConfirmRemediation = async (cluster: CopilotRemediationCluster) => {
    setIsSubmitting(true);
    setApiError(null);
    setApiErrorStatus(null);
    try {
      const canSync = shouldSyncLiveEntity({
        fetchFn,
        apiBase,
        entityIds: [classData.classId, classData.assessmentVersionId],
      });
      if (canSync) {
        const useStrictAssignmentPayload =
          !fetchFn || (isUuid(classData.classId) && isUuid(classData.assessmentVersionId));
        const result = await workspaceCall({
          url: "/api/v1/assignments",
          method: "POST",
          json: useStrictAssignmentPayload
            ? {
                class_id: classData.classId,
                assessment_version_id: classData.assessmentVersionId,
              }
            : {
                class_id: classData.classId,
                topic_id: cluster.topicId,
                target_student_ids: cluster.studentIds,
                question_count: cluster.recommendedQuestionCount,
                source_copilot_cluster_id: cluster.clusterId,
              },
          fetchFn,
          apiBase,
        });
        if (!result.ok) {
          setApiError(result.error);
          setApiErrorStatus(result.status);
          setStatusFeedback(null);
          return;
        }
      }
      setClassData((prev) => ({
        ...prev,
        copilotClusters: prev.copilotClusters.map((c) =>
          c.clusterId === cluster.clusterId ? { ...c, assigned: true } : c,
        ),
      }));
      setConfirmingClusterId(null);
      const demoSuffix = canSync ? "" : " (mô phỏng demo cục bộ)";
      setStatusFeedback(
        `Đã giao phiếu bài tập khắc phục ${cluster.recommendedQuestionCount} câu chuyên đề "${cluster.topicName}" cho ${cluster.studentNames.length} học sinh.${demoSuffix}`,
      );
    } finally {
      setIsSubmitting(false);
    }
  };

  const renderMainContent = () => {
    if (sessionKind === "checking" || uiResolution.kind === "LoadingSkeleton") {
      return <LoadingSkeleton title="Đang tải sổ điểm lớp học..." />;
    }
    if (sessionKind === "signed-out") {
      return (
        <div data-testid="class-signed-out" className="mx-auto my-12 max-w-lg rounded-2xl border border-slate-200 bg-white p-8 text-center shadow-sm">
          <h1 className="text-lg font-extrabold text-slate-900">Đăng nhập để xem lớp học</h1>
          <p className="mt-2 text-sm text-slate-600">Sổ điểm của lớp chỉ dành cho giáo viên của lớp.</p>
          <a
            href={`/dang-nhap?next=${encodeURIComponent(`/teacher/classes/${classId}`)}`}
            className="mt-5 inline-block rounded-lg bg-blue-700 px-4 py-2 text-sm font-bold text-white hover:bg-blue-800"
          >
            Đăng nhập
          </a>
        </div>
      );
    }
    if (uiResolution.kind === "ErrorBoundary") {
      return (
        <ErrorBoundary
          errorCode={initialUiOverrides?.fatalErrorCode ?? "CLASS_LMS_ERROR"}
          errorMessage={uiResolution.bannerMessage}
        />
      );
    }
    if (uiResolution.kind === "EmptyState") {
      return (
        <EmptyState
          title="Lớp học chưa có học sinh"
          description={`Chia sẻ mã mời ${classData.inviteCode} hoặc import danh sách CSV để bắt đầu.`}
        />
      );
    }
    if (uiResolution.kind === "LockedProPreview") {
      return (
        <LockedProPreview
          title="Phân tích phương án nhiễu & AI Copilot yêu cầu TEACHER_PRO"
          previewPdfUrl={uiResolution.exposedAssetUrl}
          onUpgradeClick={() => setUserTier("TEACHER_PRO")}
        />
      );
    }

    const submittedCount = classData.students.filter((s) => s.submitted).length;

    return (
      <div className="mx-auto max-w-[1600px] space-y-6 px-4 py-5">
        {apiError && (
          <WorkspaceApiAlert
            message={apiError}
            status={apiErrorStatus}
            onDismiss={() => setApiError(null)}
          />
        )}
        {uiResolution.kind === "OfflineRetryBanner" && (
          <OfflineRetryBanner pendingCount={initialUiOverrides?.pendingAutosaveCount ?? 0} />
        )}

        {/* Header summary strip */}
        <section className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
          <div>
            <span className="text-[11px] font-bold uppercase tracking-wider text-blue-700">
              F01–F03 Gradebook &amp; Class Analytics · E06 Teacher AI Copilot
            </span>
            <h1 className="mt-1 text-xl font-extrabold text-slate-900">
              {classData.className} — {classData.activeAssessmentTitle}
            </h1>
            <p className="mt-1 text-xs text-slate-600">
              {classData.subjectName} · Mã mời lớp: <code className="font-bold">{classData.inviteCode}</code>{" "}
              <a
                href={`/lop-hoc/tham-gia/${encodeURIComponent(classData.inviteCode)}`}
                data-testid="class-invite-join-link"
                className="ml-1 font-semibold text-blue-700 underline hover:text-blue-900"
              >
                (Link tham gia)
              </a>{" "}
              · Đã nộp: {submittedCount}/{classData.students.length} học sinh
            </p>
          </div>
          <div className="flex items-center gap-2">
            {statusFeedback && (
              <span
                role="status"
                data-testid="class-lms-feedback"
                className="rounded-lg bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-900"
              >
                {statusFeedback}
              </span>
            )}
            <button
              type="button"
              data-testid="export-gradebook-csv-btn"
              onClick={handleExportCsv}
              className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-bold text-slate-800 transition hover:bg-slate-50"
            >
              Xuất CSV Bảng điểm
            </button>
          </div>
        </section>

        {canAssignLive && publishedPapers.length > 0 && (
          <section
            data-testid="assign-paper-panel"
            className="flex flex-wrap items-end gap-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-xs"
          >
            {classAssignments.length > 1 && (
              <label className="text-xs font-semibold text-slate-700">
                Bài đã giao
                <select
                  data-testid="class-assignment-select"
                  value={classData.activeAssignmentId ?? ""}
                  onChange={(e) => void loadAssignmentsAndGradebook(classData.classId, e.target.value)}
                  className="ml-2 rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
                >
                  {classAssignments.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.assessment_title ?? a.id.slice(0, 8)}
                      {a.due_at ? ` · hạn ${new Date(a.due_at).toLocaleDateString("vi-VN")}` : ""}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label className="text-xs font-semibold text-slate-700">
              Giao đề đã xuất bản cho lớp
              <select
                data-testid="assign-paper-select"
                value={pickedPaperId}
                onChange={(e) => setPickedPaperId(e.target.value)}
                className="ml-2 rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs"
              >
                {publishedPapers.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.title}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              data-testid="assign-paper-btn"
              disabled={isAssigning || !pickedPaperId}
              onClick={handleAssignPaper}
              className="rounded-lg bg-blue-700 px-3.5 py-2 text-xs font-bold text-white transition hover:bg-blue-800 disabled:opacity-50"
            >
              {isAssigning ? "Đang giao..." : "Giao bài"}
            </button>
          </section>
        )}

        {canAssignLive && isUuid(classData.activeAssignmentId) && (
          <section
            data-testid="assignment-reveal-policy-panel"
            className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-indigo-200 bg-indigo-50/40 px-4 py-3 text-xs"
          >
            <div>
              <span className="font-extrabold text-slate-900">Chính sách công bố điểm bài đang chọn: </span>
              <code className="rounded bg-white px-2 py-0.5 font-bold text-indigo-900">{activeRevealPolicy}</code>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <select
                value={activeRevealPolicy}
                disabled={isUpdatingReveal}
                data-testid="assignment-reveal-policy-select"
                onChange={(e) => void handleUpdateRevealPolicy(e.target.value)}
                className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 font-semibold text-slate-800"
              >
                <option value="IMMEDIATE">IMMEDIATE (HS xem điểm ngay)</option>
                <option value="AFTER_DUE">AFTER_DUE (Xem sau hạn nộp)</option>
                <option value="MANUAL_RELEASE">MANUAL_RELEASE (GV công bố tay)</option>
              </select>
              {activeRevealPolicy !== "IMMEDIATE" && (
                <button
                  type="button"
                  disabled={isUpdatingReveal}
                  data-testid="release-assignment-scores-now-btn"
                  onClick={() => void handleUpdateRevealPolicy("IMMEDIATE")}
                  className="rounded-lg bg-emerald-700 px-3 py-1.5 font-bold text-white hover:bg-emerald-800 disabled:opacity-50"
                >
                  {isUpdatingReveal ? "Đang cập nhật..." : "Công bố điểm ngay"}
                </button>
              )}
            </div>
          </section>
        )}

        {canAssignLive && isUuid(classData.activeAssignmentId) && (() => {
          const activeAssignment = classAssignments.find((a) => a.id === classData.activeAssignmentId);
          return activeAssignment?.assessment_id ? (
            <LiveProctorPanel
              assessmentId={activeAssignment.assessment_id}
              fetchFn={fetchFn}
              apiBase={apiBase}
            />
          ) : null;
        })()}

        {/* Distribution + Unsubmitted Students */}
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <section
            data-testid="score-distribution-panel"
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-7"
          >
            <h2 className="text-sm font-extrabold text-slate-900">Phổ điểm lớp học</h2>
            <p className="mt-0.5 text-xs text-slate-500">Tổng hợp trên các lượt nộp bài đã chấm điểm C07.</p>
            <div className="mt-4 space-y-2.5">
              {distributionBuckets.map((bucket) => (
                <div key={bucket.label} className="flex items-center gap-3 text-xs">
                  <span className="w-16 font-bold text-slate-700">{bucket.label}</span>
                  <div className="h-5 flex-1 overflow-hidden rounded-full bg-slate-100">
                    <div
                      className="h-full rounded-full bg-blue-600 transition-all"
                      style={{ width: `${Math.max(bucket.pct, bucket.count > 0 ? 8 : 0)}%` }}
                    />
                  </div>
                  <span className="w-20 text-right font-semibold text-slate-700">
                    {bucket.count} HS ({bucket.pct}%)
                  </span>
                </div>
              ))}
            </div>
          </section>

          <section
            data-testid="unsubmitted-students-panel"
            className="rounded-2xl border border-amber-200 bg-amber-50/70 p-5 shadow-xs lg:col-span-5"
          >
            <h2 className="text-sm font-extrabold text-amber-950">
              Học sinh chưa nộp bài ({unsubmittedStudents.length})
            </h2>
            <p className="mt-0.5 text-xs text-amber-900">
              Theo dõi trạng thái làm bài (F02 Assignment Deadline) mà không xóa lịch sử rời lớp (F01 Soft-Delete).
            </p>
            <ul className="mt-3 space-y-2">
              {unsubmittedStudents.map((stu) => (
                <li
                  key={stu.studentId}
                  className="flex items-center justify-between rounded-xl border border-amber-200 bg-white px-3 py-2 text-xs"
                >
                  <div>
                    <div className="font-bold text-slate-900">{stu.studentName}</div>
                    <div className="text-[11px] text-slate-500">Mã HS: {stu.studentCode}</div>
                  </div>
                  <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-[11px] font-bold text-amber-900">
                    Chưa nộp bài
                  </span>
                </li>
              ))}
              {unsubmittedStudents.length === 0 && (
                <li className="rounded-xl bg-white px-3 py-2 text-xs font-semibold text-emerald-700">
                  100% học sinh trong lớp đã hoàn thành bài thi!
                </li>
              )}
            </ul>
          </section>
        </div>

        {sessionKind === "live" && classData.students.length === 0 && (
          <section
            data-testid="class-no-students-notice"
            className="rounded-2xl border border-blue-200 bg-blue-50 px-4 py-3 text-xs font-semibold text-blue-950"
          >
            Lớp chưa có học sinh. Chia sẻ mã lớp <code className="font-bold">{classData.inviteCode}</code> để học sinh
            tham gia; bạn có thể giao đề trước.
          </section>
        )}

        {/* Teacher AI Copilot (E06): a live class shows it only once there is something to act on */}
        {(sessionKind !== "live" || classData.copilotClusters.length > 0) && (
        <section
          data-testid="teacher-copilot-panel"
          className="rounded-2xl border border-indigo-200 bg-indigo-50/60 p-5 shadow-xs"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <span className="text-[11px] font-bold uppercase tracking-wider text-indigo-700">
                Teacher AI Copilot (E06 · Strict Class RLS)
              </span>
              <h2 className="mt-0.5 text-base font-extrabold text-slate-900">
                Phân cụm lỗi sai &amp; Đề xuất phiếu bài tập phụ đạo (cần GV xác nhận)
              </h2>
            </div>
          </div>

          <div className="mt-4 grid grid-cols-1 gap-4">
            {classData.copilotClusters.map((cluster) => (
              <div
                key={cluster.clusterId}
                className="rounded-xl border border-indigo-200 bg-white p-4 shadow-2xs"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="text-sm font-extrabold text-slate-900">{cluster.topicName}</div>
                    <p className="mt-1 text-xs text-slate-700">{cluster.summary}</p>
                    <p className="mt-1 text-xs font-semibold text-indigo-800">
                      Nhóm học sinh ({cluster.studentNames.length}): {cluster.studentNames.join(", ")}
                    </p>
                  </div>
                  <div className="flex flex-col items-end gap-2">
                    {cluster.assigned ? (
                      <span
                        data-testid={`remediation-assigned-badge-${cluster.clusterId}`}
                        className="rounded-full bg-emerald-100 px-3 py-1 text-xs font-bold text-emerald-800"
                      >
                        Đã giao phiếu {cluster.recommendedQuestionCount} câu (F02)
                      </span>
                    ) : confirmingClusterId === cluster.clusterId ? (
                      <div className="flex items-center gap-2 rounded-lg border border-indigo-300 bg-indigo-50 p-2">
                        <span className="text-xs font-semibold text-indigo-950">Xác nhận giao bài F02?</span>
                        <button
                          type="button"
                          data-testid={`confirm-remediation-btn-${cluster.clusterId}`}
                          disabled={isSubmitting}
                          onClick={() => handleConfirmRemediation(cluster)}
                          className="rounded bg-indigo-700 px-2.5 py-1 text-xs font-bold text-white hover:bg-indigo-800"
                        >
                          Xác nhận giao
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmingClusterId(null)}
                          className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700"
                        >
                          Hủy
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        data-testid={`assign-remediation-btn-${cluster.clusterId}`}
                        onClick={() => setConfirmingClusterId(cluster.clusterId)}
                        className="rounded-lg bg-indigo-700 px-4 py-2 text-xs font-bold text-white transition hover:bg-indigo-800"
                      >
                        Giao phiếu bài tập khắc phục {cluster.recommendedQuestionCount} câu cho nhóm học sinh này
                      </button>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </section>
        )}

        {/* Top 5 Item Analysis + Distractor Breakdown */}
        {(sessionKind !== "live" || classData.topMissedItems.length > 0) && (
        <section
          data-testid="item-analysis-panel"
          className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs"
        >
          <h2 className="text-base font-extrabold text-slate-900">
            Item Analysis — Top {classData.topMissedItems.length} câu lớp sai nhiều nhất &amp; Tỷ lệ chọn phương án
            nhiễu
          </h2>
          <p className="mt-0.5 text-xs text-slate-500">
            Công thức toán học render an toàn qua KaTeX (<code>trust: false, throwOnError: false</code>).
          </p>

          <div className="mt-4 space-y-4">
            {classData.topMissedItems.map((item, idx) => (
              <div
                key={item.questionId}
                data-testid={`item-analysis-card-${item.stableCode}`}
                className="rounded-xl border border-slate-200 bg-slate-50/70 p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="rounded bg-rose-700 px-2 py-0.5 text-xs font-extrabold text-white">
                      #{idx + 1} · {item.stableCode}
                    </span>
                    <span className="text-xs font-bold text-slate-700">{item.topicName}</span>
                  </div>
                  <div className="text-xs font-extrabold text-rose-700">
                    Tỷ lệ sai: {item.wrongRatePct}% · Bẫy nhiều nhất: Phương án {item.topDistractorKey}
                  </div>
                </div>
                {item.stemMd && (
                  <div className="mt-2 rounded-lg bg-white p-3 text-sm text-slate-900">
                    <QuestionContent text={item.stemMd} kind="stem" />
                  </div>
                )}
                <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                  {item.distractors.map((dist) => (
                    <div
                      key={dist.key}
                      className={`rounded-lg border px-3 py-2 text-xs ${
                        dist.isCorrect
                          ? "border-emerald-300 bg-emerald-50 text-emerald-950"
                          : dist.key === item.topDistractorKey
                            ? "border-rose-300 bg-rose-50 text-rose-950"
                            : "border-slate-200 bg-white text-slate-700"
                      }`}
                    >
                      <div className="flex items-center justify-between font-bold">
                        <span>
                          {dist.key} {dist.isCorrect ? "(Đúng)" : dist.key === item.topDistractorKey ? "(Nhiễu cao)" : ""}
                        </span>
                        <span>{dist.selectedPct}%</span>
                      </div>
                      <div className="mt-1 text-[11px] text-slate-600">{dist.selectedCount} lượt chọn</div>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </section>
        )}

        {/* Gradebook Table */}
        <section
          data-testid="gradebook-table-panel"
          className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-base font-extrabold text-slate-900">Bảng điểm chi tiết toàn lớp</h2>
            <div className="flex flex-wrap gap-1.5">
              {(["ALL", "SUBMITTED", "UNSUBMITTED", "LATE"] as const).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => setFilterMode(mode)}
                  className={`rounded-lg px-2.5 py-1 text-xs font-bold ${
                    filterMode === mode
                      ? "bg-slate-900 text-white"
                      : "border border-slate-300 bg-white text-slate-700"
                  }`}
                >
                  {mode === "ALL"
                    ? "Tất cả"
                    : mode === "SUBMITTED"
                      ? "Đã nộp"
                      : mode === "UNSUBMITTED"
                        ? "Chưa nộp"
                        : "Nộp muộn"}
                </button>
              ))}
            </div>
          </div>

          <div className="mt-4 overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50 text-slate-600">
                  <th className="px-3 py-2.5 font-bold">Mã HS</th>
                  <th className="px-3 py-2.5 font-bold">Họ tên</th>
                  <th className="px-3 py-2.5 font-bold">Trạng thái</th>
                  <th className="px-3 py-2.5 font-bold">Thời gian nộp</th>
                  <th className="px-3 py-2.5 font-bold text-right">Điểm (C07)</th>
                </tr>
              </thead>
              <tbody>
                {filteredStudents.map((stu) => (
                  <tr key={stu.studentId} className="border-b border-slate-100">
                    <td className="px-3 py-2.5 font-mono text-[11px] font-bold text-slate-700">
                      {stu.studentCode}
                    </td>
                    <td className="px-3 py-2.5 font-semibold text-slate-900">{stu.studentName}</td>
                    <td className="px-3 py-2.5">
                      {!stu.submitted ? (
                        <span className="rounded bg-amber-100 px-2 py-0.5 text-[11px] font-bold text-amber-900">
                          Chưa nộp
                        </span>
                      ) : stu.isLate ? (
                        <span className="rounded bg-rose-100 px-2 py-0.5 text-[11px] font-bold text-rose-800">
                          Nộp muộn
                        </span>
                      ) : (
                        <span className="rounded bg-emerald-100 px-2 py-0.5 text-[11px] font-bold text-emerald-800">
                          Đúng hạn
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-slate-600">{stu.submittedAt ?? "—"}</td>
                    <td className="px-3 py-2.5 text-right font-extrabold text-slate-900">
                      {stu.score !== null ? stu.score.toFixed(2) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {lastExportCsv && (
            <pre
              data-testid="exported-csv-preview"
              className="mt-4 max-h-36 overflow-auto rounded-lg border border-slate-200 bg-slate-950 p-3 text-[11px] text-emerald-300"
            >
              {lastExportCsv}
            </pre>
          )}
        </section>
      </div>
    );
  };

  return (
    <div className="min-h-screen bg-slate-50">
      <TeacherHeader
        activeRoute="class-lms"
        classId={classId}
        userTier={userTier}
        onTierChange={setUserTier}
      />
      <main>{renderMainContent()}</main>
      {uiResolution.kind === "SequenceConflictModal" && (
        <SequenceConflictModal
          conflict={{
            questionVersionId: "class-lms-sync",
            questionLabel: "Sổ điểm Lớp học & Copilot",
            localPayload: "Nháp giao bài tập khắc phục",
            serverPayload: "Trạng thái lớp học mới nhất",
          }}
          onResolve={() => setConflictDismissed(true)}
        />
      )}
    </div>
  );
}
