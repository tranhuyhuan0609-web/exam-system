"use client";

import Link from "next/link";
import React, { useEffect, useRef, useState } from "react";
import { QuestionFigures } from "@/components/exam-room/QuestionFigures";
import { shouldHydrateLive, workspaceCall } from "@/lib/workspace-api";
import { AssessmentPdfDownloadButtons } from "./AssessmentPdfDownloadButtons";
import { TeacherPdfDraftReview, type DraftQuestionPatchPayload } from "./TeacherPdfDraftReview";
import {
  formatSkippedReason,
  type TeacherPaperDraftResponse,
  type TeacherPaperSkippedQuestion,
} from "./types";

const STORAGE_KEY_PDF_DRAFT_TOKEN = "h2edu_pdf_draft_token_v1";

export interface TeacherClassOption {
  readonly id: string;
  readonly name: string;
  readonly invite_code?: string | null;
}

export interface TeacherPdfPaperResult {
  readonly assessment_id: string;
  readonly assessment_version_id: string;
  readonly assignment_id: string | null;
  readonly title: string;
  readonly question_count: number;
  readonly skipped_question_count: number;
  readonly duration_minutes: number;
  readonly exam_room_url: string | null;
  readonly assignment_url: string | null;
  readonly share_code?: string | null;
  readonly share_url?: string | null;
  readonly skipped_questions?: readonly TeacherPaperSkippedQuestion[];
}

export interface TeacherPdfUploadPanelProps {
  readonly classes: readonly TeacherClassOption[];
  readonly fetchFn?: typeof fetch;
  readonly apiBase?: string;
  readonly onPaperCreated?: (paper: TeacherPdfPaperResult) => void;
}

const VALID_DURATIONS = [15, 30, 45, 60, 90, 120, 150, 180] as const;

const ACCEPTED_EXTENSIONS = [".pdf", ".docx", ".png", ".jpg", ".jpeg", ".webp"] as const;
const ACCEPTED_MIME_TYPES = new Set([
  "application/pdf",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  "image/png",
  "image/jpeg",
  "image/webp",
]);

function isSupportedExamFile(file: File): boolean {
  const lower = file.name.toLowerCase();
  if (ACCEPTED_EXTENSIONS.some((ext) => lower.endsWith(ext))) {
    return true;
  }
  return Boolean(file.type && ACCEPTED_MIME_TYPES.has(file.type));
}

function stripExamFileExtension(filename: string): string {
  return filename.replace(/\.(pdf|docx|png|jpe?g|webp)$/i, "");
}

function readStoredDraftToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage.getItem(STORAGE_KEY_PDF_DRAFT_TOKEN);
  } catch {
    return null;
  }
}

function writeStoredDraftToken(token: string | null): void {
  if (typeof window === "undefined") return;
  try {
    if (token) {
      window.sessionStorage.setItem(STORAGE_KEY_PDF_DRAFT_TOKEN, token);
    } else {
      window.sessionStorage.removeItem(STORAGE_KEY_PDF_DRAFT_TOKEN);
    }
  } catch {
    // Ignore restricted sessionStorage environments.
  }
}

const SUBJECT_OPTIONS = [
  { code: "math", label: "Toán học (Trọng tâm)" },
  { code: "physics", label: "Vật lí" },
  { code: "chemistry", label: "Hóa học" },
  { code: "biology", label: "Sinh học" },
] as const;

const GRADE_OPTIONS = [
  { code: "GRADE_12", label: "Lớp 12 / THPTQG" },
  { code: "GRADE_11", label: "Lớp 11" },
  { code: "GRADE_10", label: "Lớp 10" },
] as const;

function isDraftResponse(
  payload: TeacherPdfPaperResult | TeacherPaperDraftResponse,
): payload is TeacherPaperDraftResponse {
  return (
    typeof payload === "object" &&
    payload !== null &&
    "draft_token" in payload &&
    typeof payload.draft_token === "string"
  );
}

export function TeacherPdfUploadPanel({
  classes,
  fetchFn,
  apiBase = "",
  onPaperCreated,
}: TeacherPdfUploadPanelProps) {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [subjectCode, setSubjectCode] = useState<string>("math");
  const [gradeBand, setGradeBand] = useState<string>("GRADE_12");
  const [durationMinutes, setDurationMinutes] = useState<number>(45);
  const [selectedClassId, setSelectedClassId] = useState<string>("");
  const [reviewMode, setReviewMode] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [confirming, setConfirming] = useState(false);
  const [savingPosition, setSavingPosition] = useState<number | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [isRetryableError, setIsRetryableError] = useState(false);
  const [lastSubmitUseReview, setLastSubmitUseReview] = useState(false);
  const [draftErrorMsg, setDraftErrorMsg] = useState<string | null>(null);
  const [draft, setDraft] = useState<TeacherPaperDraftResponse | null>(null);
  const [result, setResult] = useState<TeacherPdfPaperResult | null>(null);
  const [previewAttemptId, setPreviewAttemptId] = useState<string | null>(null);
  const [startingPreview, setStartingPreview] = useState(false);

  const submitLockRef = useRef(false);
  const confirmLockRef = useRef(false);

  useEffect(() => {
    if (!submitting) {
      setElapsedSeconds(0);
      return;
    }
    setElapsedSeconds(0);
    const timer = window.setInterval(() => {
      setElapsedSeconds((prev) => prev + 1);
    }, 1000);
    return () => {
      window.clearInterval(timer);
    };
  }, [submitting]);

  useEffect(() => {
    if (fetchFn) return;
    if (!shouldHydrateLive({ hasInitialData: Boolean(draft || result), apiBase })) return;
    const savedToken = readStoredDraftToken();
    if (!savedToken) return;
    let active = true;
    void workspaceCall<TeacherPaperDraftResponse>({
      url: "/api/v1/teacher/assessments/draft/view",
      method: "POST",
      json: { draft_token: savedToken },
      fetchFn,
      apiBase,
      redirectOn401: false,
    }).then((res) => {
      if (!active) return;
      if (res.ok && res.data && isDraftResponse(res.data)) {
        setDraft(res.data);
      } else if (!res.ok) {
        writeStoredDraftToken(null);
      }
    });
    return () => {
      active = false;
    };
  }, [apiBase, draft, fetchFn, result]);

  const handleFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0] ?? null;
    setSelectedFile(file);
    setErrorMsg(null);
    if (file && !title.trim()) {
      setTitle(stripExamFileExtension(file.name));
    }
  };

  const submitPaper = async (useReview: boolean) => {
    if (submitLockRef.current || submitting || confirming) {
      return;
    }
    setErrorMsg(null);
    setIsRetryableError(false);
    setLastSubmitUseReview(useReview);
    setDraftErrorMsg(null);
    setResult(null);
    setPreviewAttemptId(null);

    if (!selectedFile) {
      setErrorMsg("Vui lòng chọn file đề (.pdf, .docx hoặc ảnh đề thi) trước khi gửi.");
      return;
    }

    if (!isSupportedExamFile(selectedFile)) {
      setErrorMsg("Định dạng chưa hỗ trợ: vui lòng chọn file .pdf, .docx hoặc ảnh (.png, .jpg, .webp).");
      return;
    }

    const cleanTitle = title.trim() || stripExamFileExtension(selectedFile.name) || "Đề kiểm tra PDF";

    const formData = new FormData();
    formData.append("file", selectedFile);
    formData.append("title", cleanTitle);
    formData.append("subject_code", subjectCode);
    formData.append("grade_band", gradeBand);
    formData.append("duration_minutes", String(durationMinutes));
    if (useReview) {
      formData.append("review", "true");
    }
    if (selectedClassId) {
      formData.append("class_id", selectedClassId);
    }

    submitLockRef.current = true;
    setSubmitting(true);
    try {
      const res = await workspaceCall<TeacherPdfPaperResult | TeacherPaperDraftResponse>({
        url: "/api/v1/teacher/assessments/from-pdf",
        method: "POST",
        formData,
        fetchFn,
        apiBase,
        redirectOn401: false,
      });

      if (!res.ok) {
        const isRateLimit = res.status === 429;
        const isTransient =
          isRateLimit || res.status === 408 || res.status === 502 || res.status === 503 || res.status === 504 || res.status === 0;
        setIsRetryableError(isTransient);
        if (isRateLimit) {
          setErrorMsg(
            "Hệ thống AI đang quá tải tạm thời (HTTP 429 — Rate Limit). Vui lòng đợi 15–30 giây rồi bấm Thử lại.",
          );
        } else if (res.status === 408 || res.status === 504) {
          setErrorMsg(
            "Quá thời gian tách đề do file dài hoặc có nhiều công thức/hình vẽ (Timeout). Bạn có thể bấm Thử lại ngay.",
          );
        } else {
          setErrorMsg(res.error);
        }
        return;
      }

      if (res.data) {
        if (isDraftResponse(res.data)) {
          setDraft(res.data);
          writeStoredDraftToken(res.data.draft_token);
        } else {
          setDraft(null);
          writeStoredDraftToken(null);
          setResult(res.data);
          onPaperCreated?.(res.data);
        }
      }
    } finally {
      submitLockRef.current = false;
      setSubmitting(false);
    }
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    await submitPaper(reviewMode);
  };

  const handleSaveDraftEdit = async (position: number, patch: DraftQuestionPatchPayload): Promise<boolean> => {
    if (!draft) return false;
    setDraftErrorMsg(null);
    setSavingPosition(position);
    try {
      const res = await workspaceCall<TeacherPaperDraftResponse>({
        url: `/api/v1/teacher/assessments/draft/questions/${position}`,
        method: "PATCH",
        json: {
          draft_token: draft.draft_token,
          stem_text: patch.stem_text,
          options: patch.options,
          answer: patch.answer,
        },
        fetchFn,
        apiBase,
        redirectOn401: false,
      });
      if (!res.ok) {
        setDraftErrorMsg(res.error);
        return false;
      }
      if (res.data && isDraftResponse(res.data)) {
        setDraft(res.data);
        writeStoredDraftToken(res.data.draft_token);
      }
      return true;
    } finally {
      setSavingPosition(null);
    }
  };

  const handleConfirmDraft = async () => {
    if (!draft || confirmLockRef.current || confirming) return;
    confirmLockRef.current = true;
    setConfirming(true);
    setDraftErrorMsg(null);
    const tokenToConfirm = draft.draft_token;
    try {
      const res = await workspaceCall<TeacherPdfPaperResult>({
        url: "/api/v1/teacher/assessments/draft/confirm",
        method: "POST",
        json: { draft_token: tokenToConfirm },
        fetchFn,
        apiBase,
        redirectOn401: false,
      });
      if (!res.ok) {
        setDraftErrorMsg(res.error);
        return;
      }
      if (res.data) {
        writeStoredDraftToken(null);
        setDraft(null);
        setResult(res.data);
        onPaperCreated?.(res.data);
      }
    } finally {
      confirmLockRef.current = false;
      setConfirming(false);
    }
  };

  const handleDiscardDraft = () => {
    writeStoredDraftToken(null);
    setDraft(null);
    setDraftErrorMsg(null);
  };

  const handleStartPreview = async () => {
    if (!result) return;
    setStartingPreview(true);
    setErrorMsg(null);
    // Teacher preview sits the assessment directly without passing assignment_id,
    // avoiding class student roster gates (which would fail with MEMBER_NOT_IN_CLASS).
    const res = await workspaceCall<{ attempt_id?: string }>({
      url: "/api/v1/exam-sessions/start",
      method: "POST",
      json: { assessment_id: result.assessment_id },
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setStartingPreview(false);
    if (!res.ok) {
      setErrorMsg(res.error);
      return;
    }
    if (res.data?.attempt_id) {
      setPreviewAttemptId(res.data.attempt_id);
    }
  };

  return (
    <section
      data-testid="teacher-pdf-upload-panel"
      className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs"
    >
      <div className="mb-4">
        <span className="text-[11px] font-bold uppercase tracking-wider text-blue-700">
          C04 Teacher PDF-to-Exam Room · AI Tự Giải &amp; Xuất Bản Tức Thì
        </span>
        <h2 className="mt-1 text-lg font-extrabold text-slate-900">
          Tải đề PDF lên để AI giải đáp án, tạo đề chuẩn &amp; mở phòng thi
        </h2>
        <p className="mt-1 text-xs text-slate-600">
          Hệ thống tách câu hỏi từ file PDF, ưu tiên đáp án sẵn có hoặc nhờ AI giải + kiểm chứng SymPy, rồi xuất bản
          thành đề thi riêng tư. Giáo viên chỉ nhận lại đề thi &amp; link phòng thi (không mở kho ngân hàng chung).
        </p>
      </div>

      {submitting && (
        <div
          role="status"
          aria-live="polite"
          data-testid="teacher-pdf-progress-banner"
          className="mb-4 rounded-xl border border-blue-200 bg-blue-50 px-4 py-3 text-xs text-blue-950"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 font-bold text-blue-900">
            <span className="inline-flex items-center gap-2">
              <span className="h-2.5 w-2.5 animate-pulse rounded-full bg-blue-600" aria-hidden="true" />
              Đang phân tích công thức, hình vẽ &amp; AI tự giải...
            </span>
            <span data-testid="teacher-pdf-elapsed" className="font-mono text-[11px] text-blue-800">
              Đã xử lý: {elapsedSeconds}s
            </span>
          </div>
          <p className="mt-1 text-[11px] text-blue-800">
            Đề 40–50 câu có nhiều công thức LaTeX hoặc hình vẽ thường mất 30–120 giây. Vui lòng không tải lại trang hoặc bấm gửi lại.
          </p>
        </div>
      )}

      {errorMsg && (
        <div
          role="alert"
          data-testid="teacher-pdf-error"
          className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-semibold text-rose-900"
        >
          <span>{errorMsg}</span>
          {isRetryableError && selectedFile && (
            <button
              type="button"
              disabled={submitting || confirming}
              onClick={() => void submitPaper(lastSubmitUseReview)}
              data-testid="teacher-pdf-retry-btn"
              className="shrink-0 rounded-lg bg-rose-700 px-3 py-1.5 text-xs font-bold text-white transition hover:bg-rose-800 disabled:opacity-50"
            >
              Thử lại ngay
            </button>
          )}
        </div>
      )}

      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div>
            <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
              Chọn file đề (.pdf, .docx, ảnh)
            </label>
            <input
              type="file"
              accept=".pdf,.docx,.png,.jpg,.jpeg,.webp,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,image/png,image/jpeg,image/webp"
              data-testid="teacher-pdf-file-input"
              onChange={handleFileChange}
              className="block w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-1.5 text-xs file:mr-3 file:rounded-lg file:border-0 file:bg-blue-700 file:px-3 file:py-1.5 file:text-xs file:font-bold file:text-white"
            />
          </div>

          <div>
            <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
              Tên bài kiểm tra
            </label>
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="VD: Kiểm tra 45p Xác suất Toán 12"
              data-testid="teacher-pdf-title-input"
              className="w-full rounded-xl border border-slate-300 px-3 py-2 text-xs font-semibold text-slate-900"
            />
          </div>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
              Môn học
            </label>
            <select
              value={subjectCode}
              onChange={(e) => setSubjectCode(e.target.value)}
              data-testid="teacher-pdf-subject-select"
              className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-900"
            >
              {SUBJECT_OPTIONS.map((opt) => (
                <option key={opt.code} value={opt.code}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
              Khối lớp
            </label>
            <select
              value={gradeBand}
              onChange={(e) => setGradeBand(e.target.value)}
              data-testid="teacher-pdf-grade-select"
              className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-900"
            >
              {GRADE_OPTIONS.map((opt) => (
                <option key={opt.code} value={opt.code}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
              Thời gian làm bài
            </label>
            <select
              value={durationMinutes}
              onChange={(e) => setDurationMinutes(Number(e.target.value))}
              data-testid="teacher-pdf-duration-select"
              className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-900"
            >
              {VALID_DURATIONS.map((mins) => (
                <option key={mins} value={mins}>
                  {mins} phút
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1 block text-[11px] font-bold uppercase tracking-wide text-slate-600">
              Giao ngay cho lớp (tùy chọn)
            </label>
            <select
              value={selectedClassId}
              onChange={(e) => setSelectedClassId(e.target.value)}
              data-testid="teacher-pdf-class-select"
              className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-900"
            >
              <option value="">-- Chỉ tạo &amp; xuất bản đề --</option>
              {classes.map((cls) => (
                <option key={cls.id} value={cls.id}>
                  {cls.name} {cls.invite_code ? `(${cls.invite_code})` : ""}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3">
          <div className="space-y-1">
            <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-semibold text-slate-700">
              <input
                type="checkbox"
                checked={reviewMode}
                onChange={(e) => setReviewMode(e.target.checked)}
                data-testid="teacher-pdf-review-toggle"
                className="h-4 w-4 rounded border-slate-300 text-indigo-700"
              />
              <span>Xem trước KaTeX &amp; chỉnh sửa đáp án trước khi mở phòng (review=true)</span>
            </label>
            <div className="text-[11px] text-slate-500">
              * Câu chưa đủ điều kiện hoặc thiếu đáp án sẽ được liệt kê vào mục <code>skipped_question_count</code>.
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={submitting || confirming}
              onClick={() => void submitPaper(true)}
              data-testid="teacher-pdf-review-btn"
              className="rounded-xl border border-indigo-300 bg-indigo-50 px-4 py-2.5 text-xs font-bold text-indigo-900 transition hover:bg-indigo-100 disabled:opacity-50"
            >
              {submitting ? "Đang xử lý đề..." : "Xem trước KaTeX & Duyệt đáp án"}
            </button>
            <button
              type="submit"
              disabled={submitting || confirming}
              data-testid="teacher-pdf-submit-btn"
              className="rounded-xl bg-blue-700 px-5 py-2.5 text-xs font-bold text-white shadow-xs transition hover:bg-blue-800 disabled:opacity-50"
            >
              {submitting ? "Đang tách đề & AI giải..." : "Tách đề, AI tự giải & Mở phòng thi"}
            </button>
          </div>
        </div>
      </form>

      {draft && (
        <TeacherPdfDraftReview
          draft={draft}
          confirming={confirming}
          savingPosition={savingPosition}
          errorMsg={draftErrorMsg}
          onSaveEdit={handleSaveDraftEdit}
          onConfirm={handleConfirmDraft}
          onDiscard={handleDiscardDraft}
        />
      )}

      {result && (
        <div
          data-testid="teacher-pdf-result-panel"
          className="mt-5 rounded-2xl border border-emerald-300 bg-emerald-50 p-4 text-xs text-emerald-950"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-extrabold text-emerald-900">
                Đã tạo &amp; xuất bản đề: {result.title}
              </h3>
              <p className="mt-1">
                Số câu đưa vào đề: <strong>{result.question_count} câu</strong> · Bỏ qua:{" "}
                <strong>{result.skipped_question_count} câu</strong> · Thời lượng:{" "}
                <strong>{result.duration_minutes} phút</strong>
              </p>
              <p className="mt-0.5 font-mono text-[11px] text-emerald-800">
                assessment_id: {result.assessment_id}
                {result.assignment_id ? ` · assignment_id: ${result.assignment_id}` : ""}
              </p>
              {result.share_code && (
                <p className="mt-1 text-xs font-bold text-emerald-950" data-testid="teacher-pdf-share-code">
                  Mã đề cho học sinh:{" "}
                  <code className="rounded bg-white px-2 py-0.5 font-mono text-emerald-900">{result.share_code}</code>
                  {result.share_url && (
                    <>
                      {" "}
                      · Link:{" "}
                      <Link href={result.share_url} className="underline">
                        {result.share_url}
                      </Link>
                    </>
                  )}
                </p>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {result.assignment_url && (
                <Link
                  href={result.assignment_url}
                  data-testid="teacher-pdf-open-class-link"
                  className="rounded-xl bg-emerald-700 px-3.5 py-2 font-bold text-white hover:bg-emerald-800"
                >
                  Mở lớp &amp; Giao bài →
                </Link>
              )}
              <button
                type="button"
                onClick={handleStartPreview}
                disabled={startingPreview}
                data-testid="teacher-pdf-preview-room-btn"
                className="rounded-xl border border-emerald-400 bg-white px-3.5 py-2 font-bold text-emerald-900 hover:bg-emerald-100 disabled:opacity-50"
              >
                {startingPreview ? "Đang tạo lượt thi..." : "Xem thử Phòng thi"}
              </button>
            </div>
          </div>

          {result.skipped_questions && result.skipped_questions.length > 0 && (
            <div
              data-testid="teacher-pdf-result-skipped"
              className="mt-3 rounded-xl border border-amber-300 bg-amber-50 p-3 text-amber-950"
            >
              <div className="font-bold text-amber-900">
                Chi tiết {result.skipped_questions.length} câu bị bỏ qua:
              </div>
              <ul className="mt-1.5 space-y-2">
                {result.skipped_questions.map((sq, idx) => (
                  <li key={`${sq.label ?? "skip"}-${idx}`} className="rounded-lg bg-white/80 p-2">
                    <span className="font-bold">{sq.label || `Câu #${idx + 1}`}:</span>{" "}
                    <span>{formatSkippedReason(sq.reason)}</span>
                    {sq.image_asset_id && (
                      <div className="mt-1.5">
                        <QuestionFigures
                          figures={[{ assetId: sq.image_asset_id, alt: `Ảnh cắt ${sq.label || `#${idx + 1}`}` }]}
                        />
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div className="mt-3 border-t border-emerald-200/80 pt-3">
            <AssessmentPdfDownloadButtons
              assessmentId={result.assessment_id}
              assessmentTitle={result.title}
              fetchFn={fetchFn}
              apiBase={apiBase}
            />
          </div>

          {previewAttemptId && (
            <div className="mt-3 flex items-center justify-between rounded-xl border border-emerald-300 bg-white px-3 py-2">
              <span>Phòng thi thử đã sẵn sàng!</span>
              <Link
                href={`/phong-thi/${previewAttemptId}`}
                data-testid="teacher-pdf-enter-room-link"
                className="font-bold text-blue-700 underline"
              >
                Vào phòng thi /phong-thi/{previewAttemptId} →
              </Link>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
