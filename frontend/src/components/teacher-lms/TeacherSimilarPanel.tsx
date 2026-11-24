"use client";

import Link from "next/link";
import React, { useEffect, useMemo, useState } from "react";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import { getProblemReason } from "@/lib/auth-client";
import { workspaceCall } from "@/lib/workspace-api";
import { AssessmentPdfDownloadButtons } from "./AssessmentPdfDownloadButtons";
import type { TeacherClassOption, TeacherPdfPaperResult } from "./TeacherPdfUploadPanel";

const STORAGE_KEY_SIMILAR_DRAFT = "h2edu_similar_draft_v1";
const VALID_DURATIONS = [15, 30, 45, 60, 90, 120, 150, 180] as const;

export interface SimilarOptionItem {
  readonly key: string;
  readonly text: string;
}

export interface SimilarQuestionPayload {
  readonly item_type: string;
  readonly stem_text: string;
  readonly options: readonly SimilarOptionItem[];
  readonly answer_schema: Record<string, unknown>;
  readonly solution_steps: string | null;
  readonly difficulty_level: string;
  readonly taxonomy_node_id: string | null;
  readonly content_hash?: string | null;
  readonly structural_hash?: string | null;
}

export interface SimilarCandidateItem {
  readonly variant_no: number;
  readonly question: SimilarQuestionPayload;
  readonly verification_flag: "VERIFIED" | "DISPUTED" | "UNVERIFIED" | "INVALID" | string;
  readonly dispute_reasons: readonly string[];
  readonly checker_answer: Record<string, unknown> | null;
  readonly numeric_check: string | null;
}

export interface SimilarSlotItem {
  readonly slot_no: number;
  readonly section_code: string;
  readonly item_type: string;
  readonly points: string | number;
  readonly has_figure: boolean;
  readonly figure_asset_ids: readonly string[];
  readonly slot_flag: string | null;
  readonly original_label: string;
  readonly original: SimilarQuestionPayload;
  readonly candidates: readonly SimilarCandidateItem[];
}

export interface SimilarDraftResponse {
  readonly source_filename: string;
  readonly subject_code: string;
  readonly grade_band: string;
  readonly variation_count: number;
  readonly slot_count: number;
  readonly total_points: string | number;
  readonly sections: ReadonlyArray<{
    readonly section_code: string;
    readonly item_type: string;
    readonly question_count: number;
    readonly points: string | number;
  }>;
  readonly slots: readonly SimilarSlotItem[];
  readonly warnings: readonly string[];
}

interface SlotEditableDecision {
  readonly mode: "candidate" | "original";
  readonly variantNo: number;
  readonly stemText: string;
  readonly options: readonly SimilarOptionItem[];
  readonly correctOption: string;
  readonly difficultyLevel: string;
  readonly solutionSteps: string;
  readonly answerSchema: Record<string, unknown>;
  readonly reviewedByTeacher: boolean;
}

export interface TeacherSimilarPanelProps {
  readonly classes: readonly TeacherClassOption[];
  readonly fetchFn?: typeof fetch;
  readonly apiBase?: string;
  readonly onPaperCreated?: (paper: TeacherPdfPaperResult) => void;
}

function buildInitialDecision(slot: SimilarSlotItem): SlotEditableDecision {
  const firstCandidate = slot.candidates[0];
  const useOriginal = slot.slot_flag === "HAS_FIGURE" || !firstCandidate;
  const sourceQ = useOriginal ? slot.original : firstCandidate.question;
  const correctOpt =
    typeof sourceQ.answer_schema?.correct_option === "string"
      ? sourceQ.answer_schema.correct_option
      : "A";
  return {
    mode: useOriginal ? "original" : "candidate",
    variantNo: firstCandidate?.variant_no ?? 1,
    stemText: sourceQ.stem_text,
    options: sourceQ.options ?? [],
    correctOption: correctOpt,
    difficultyLevel: sourceQ.difficulty_level || "TH",
    solutionSteps: sourceQ.solution_steps ?? "",
    answerSchema: sourceQ.answer_schema ?? {},
    reviewedByTeacher: useOriginal,
  };
}

function buildDecisionsMap(slots: readonly SimilarSlotItem[]): Record<number, SlotEditableDecision> {
  const map: Record<number, SlotEditableDecision> = {};
  for (const slot of slots) {
    map[slot.slot_no] = buildInitialDecision(slot);
  }
  return map;
}

function mapSimilarDraftError(reason: string | null, fallback: string): string {
  switch (reason) {
    case "INVALID_FILE":
      return "Định dạng file đề gốc không hợp lệ (chỉ nhận .pdf hoặc .docx).";
    case "NO_QUESTIONS_FOUND":
      return "Không bóc tách được câu hỏi từ đề gốc này. Vui lòng kiểm tra chất lượng file PDF/DOCX.";
    case "FILE_TOO_LARGE":
      return "Kích thước file vượt quá giới hạn cho phép.";
    case "INVALID_VARIATION_COUNT":
      return "Số biến thể cho mỗi câu chỉ từ 1 đến 3.";
    case "INVALID_QUESTION":
    case "INVALID_DURATION":
    case "DUPLICATE_SLOT":
    case "EMPTY_PAPER":
      return fallback;
    default:
      return fallback;
  }
}

export function TeacherSimilarPanel({
  classes,
  fetchFn,
  apiBase = "",
  onPaperCreated,
}: TeacherSimilarPanelProps) {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [subjectCode, setSubjectCode] = useState("math");
  const [gradeBand, setGradeBand] = useState("GRADE_12");
  const [variationCount, setVariationCount] = useState(1);

  const [draft, setDraft] = useState<SimilarDraftResponse | null>(null);
  const [decisions, setDecisions] = useState<Record<number, SlotEditableDecision>>({});
  const [generating, setGenerating] = useState(false);

  const [commitTitle, setCommitTitle] = useState("");
  const [durationMinutes, setDurationMinutes] = useState<number>(90);
  const [selectedClassId, setSelectedClassId] = useState("");
  const [committing, setCommitting] = useState(false);
  const [committedPaper, setCommittedPaper] = useState<TeacherPdfPaperResult | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      const saved = window.sessionStorage.getItem(STORAGE_KEY_SIMILAR_DRAFT);
      if (!saved) return;
      const parsed = JSON.parse(saved) as {
        draft?: SimilarDraftResponse;
        decisions?: Record<number, SlotEditableDecision>;
        commitTitle?: string;
      };
      if (parsed?.draft && Array.isArray(parsed.draft.slots)) {
        setDraft(parsed.draft);
        setDecisions(parsed.decisions ?? buildDecisionsMap(parsed.draft.slots));
        if (parsed.commitTitle) setCommitTitle(parsed.commitTitle);
      }
    } catch {
      // Ignore corrupt sessionStorage
    }
  }, []);

  useEffect(() => {
    if (typeof window === "undefined" || !draft) return;
    try {
      window.sessionStorage.setItem(
        STORAGE_KEY_SIMILAR_DRAFT,
        JSON.stringify({ draft, decisions, commitTitle }),
      );
    } catch {
      // Ignore storage quota
    }
  }, [commitTitle, decisions, draft]);

  const blockingSlots = useMemo(() => {
    if (!draft) return [];
    return draft.slots.filter((slot) => {
      const dec = decisions[slot.slot_no];
      if (!dec || dec.mode === "original" || dec.reviewedByTeacher) return false;
      const cand = slot.candidates.find((c) => c.variant_no === dec.variantNo) ?? slot.candidates[0];
      return cand?.verification_flag === "DISPUTED" || cand?.verification_flag === "INVALID";
    });
  }, [decisions, draft]);

  const handleGenerateDraft = async (event: React.FormEvent) => {
    event.preventDefault();
    setErrorMsg(null);
    setCommittedPaper(null);

    if (!selectedFile) {
      setErrorMsg("Vui lòng chọn file đề gốc (.pdf hoặc .docx) trước khi sinh đề tương tự.");
      return;
    }
    const lower = selectedFile.name.toLowerCase();
    if (!lower.endsWith(".pdf") && !lower.endsWith(".docx")) {
      setErrorMsg("Tính năng SIMILAR chỉ nhận file đề gốc định dạng .pdf hoặc .docx.");
      return;
    }

    const formData = new FormData();
    formData.append("file", selectedFile);
    formData.append("subject_code", subjectCode);
    formData.append("grade_band", gradeBand);
    formData.append("variation_count", String(variationCount));

    setGenerating(true);
    const res = await workspaceCall<SimilarDraftResponse>({
      url: "/api/v1/teacher/assessments/similar/draft",
      method: "POST",
      formData,
      fetchFn,
      apiBase,
      redirectOn401: false,
      timeoutMs: 240_000,
    });
    setGenerating(false);

    if (!res.ok) {
      setErrorMsg(mapSimilarDraftError(getProblemReason(res.problem), res.error));
      return;
    }
    if (res.data) {
      setDraft(res.data);
      setDecisions(buildDecisionsMap(res.data.slots));
      const cleanName = res.data.source_filename.replace(/\.(pdf|docx)$/i, "");
      setCommitTitle(`Đề tương tự — ${cleanName}`);
    }
  };

  const updateDecision = (
    slotNo: number,
    updater: (current: SlotEditableDecision) => SlotEditableDecision,
  ) => {
    setDecisions((prev) => {
      const current = prev[slotNo];
      if (!current) return prev;
      return { ...prev, [slotNo]: updater(current) };
    });
  };

  const switchSlotSource = (slot: SimilarSlotItem, mode: "candidate" | "original", variantNo?: number) => {
    const targetVariant = variantNo ?? decisions[slot.slot_no]?.variantNo ?? 1;
    const cand = slot.candidates.find((c) => c.variant_no === targetVariant) ?? slot.candidates[0];
    const pickedQ = mode === "original" || !cand ? slot.original : cand.question;
    const correctOpt =
      typeof pickedQ.answer_schema?.correct_option === "string"
        ? pickedQ.answer_schema.correct_option
        : "A";
    setDecisions((prev) => ({
      ...prev,
      [slot.slot_no]: {
        mode: mode === "original" || !cand ? "original" : "candidate",
        variantNo: cand?.variant_no ?? 1,
        stemText: pickedQ.stem_text,
        options: pickedQ.options ?? [],
        correctOption: correctOpt,
        difficultyLevel: pickedQ.difficulty_level || "TH",
        solutionSteps: pickedQ.solution_steps ?? "",
        answerSchema: pickedQ.answer_schema ?? {},
        reviewedByTeacher: mode === "original",
      },
    }));
  };

  const handleCommitPaper = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!draft) return;
    if (blockingSlots.length > 0) {
      setErrorMsg(
        `Còn ${blockingSlots.length} câu đang bị DISPUTED/INVALID. Vui lòng sửa lại nội dung hoặc chọn "Giữ câu gốc" trước khi xuất bản.`,
      );
      return;
    }
    setErrorMsg(null);
    setCommitting(true);

    const questionsPayload = draft.slots.map((slot) => {
      const dec = decisions[slot.slot_no] ?? buildInitialDecision(slot);
      const schema =
        slot.item_type === "SINGLE_CHOICE"
          ? { ...dec.answerSchema, correct_option: dec.correctOption }
          : dec.answerSchema;
      return {
        slot_no: slot.slot_no,
        item_type: slot.item_type,
        stem_text: dec.stemText,
        options: dec.options,
        answer_schema: schema,
        points: String(slot.points),
        difficulty_level: dec.difficultyLevel,
        taxonomy_node_id: slot.original.taxonomy_node_id,
        solution_steps: dec.solutionSteps || null,
        figure_asset_ids: dec.mode === "original" ? [...slot.figure_asset_ids] : [],
      };
    });

    const res = await workspaceCall<TeacherPdfPaperResult>({
      url: "/api/v1/teacher/assessments/similar/commit",
      method: "POST",
      json: {
        title: commitTitle.trim() || `Đề tương tự ${draft.source_filename}`,
        subject_code: draft.subject_code,
        grade_band: draft.grade_band,
        duration_minutes: durationMinutes,
        class_id: selectedClassId || null,
        starts_at: null,
        due_at: null,
        questions: questionsPayload,
      },
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    setCommitting(false);

    if (!res.ok) {
      setErrorMsg(mapSimilarDraftError(getProblemReason(res.problem), res.error));
      return;
    }
    if (res.data) {
      setCommittedPaper(res.data);
      onPaperCreated?.(res.data);
      if (typeof window !== "undefined") {
        window.sessionStorage.removeItem(STORAGE_KEY_SIMILAR_DRAFT);
      }
    }
  };

  return (
    <section
      data-testid="teacher-similar-panel"
      className="space-y-5 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <span className="text-[11px] font-bold uppercase tracking-wider text-indigo-700">
            Workflow SIMILAR · Giữ nguyên ma trận, phân bố kiến thức &amp; độ khó đề gốc
          </span>
          <h2 className="mt-1 text-lg font-extrabold text-slate-900">
            Sinh đề tương tự có kiểm chứng đáp án (SymPy + Giải độc lập)
          </h2>
          <p className="mt-0.5 text-xs text-slate-600">
            Upload đề gốc (.pdf / .docx) → hệ thống trích xuất ma trận từng câu, sinh câu biến thể giữ nguyên dạng &amp; độ khó để giáo viên duyệt trước khi lưu thành đề mới.
          </p>
        </div>
        {draft && (
          <button
            type="button"
            onClick={() => {
              setDraft(null);
              setDecisions({});
              setCommittedPaper(null);
              if (typeof window !== "undefined") {
                window.sessionStorage.removeItem(STORAGE_KEY_SIMILAR_DRAFT);
              }
            }}
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-bold text-slate-700 hover:bg-slate-50"
          >
            Làm lại từ file khác
          </button>
        )}
      </div>

      {errorMsg && (
        <div
          role="alert"
          data-testid="similar-error-alert"
          className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-semibold text-rose-900"
        >
          {errorMsg}
        </div>
      )}

      {/* Step 1: Upload & Draft */}
      <form onSubmit={(e) => void handleGenerateDraft(e)} className="grid grid-cols-1 gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 md:grid-cols-5">
        <label className="block text-xs font-bold text-slate-700 md:col-span-2">
          File đề gốc (.pdf, .docx)
          <input
            type="file"
            accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            data-testid="similar-file-input"
            onChange={(e) => {
              setSelectedFile(e.target.files?.[0] ?? null);
              setErrorMsg(null);
            }}
            className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs file:mr-2.5 file:rounded-md file:border-0 file:bg-indigo-700 file:px-2.5 file:py-1 file:text-xs file:font-bold file:text-white"
          />
        </label>
        <label className="block text-xs font-bold text-slate-700">
          Môn học
          <select
            value={subjectCode}
            onChange={(e) => setSubjectCode(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs"
          >
            <option value="math">Toán học</option>
            <option value="physics">Vật lí</option>
            <option value="chemistry">Hóa học</option>
          </select>
        </label>
        <label className="block text-xs font-bold text-slate-700">
          Khối / Biến thể
          <div className="mt-1 flex gap-1.5">
            <select
              value={gradeBand}
              onChange={(e) => setGradeBand(e.target.value)}
              className="w-full rounded-lg border border-slate-300 bg-white px-2 py-2 text-xs"
            >
              <option value="GRADE_12">Lớp 12</option>
              <option value="GRADE_11">Lớp 11</option>
              <option value="GRADE_10">Lớp 10</option>
            </select>
            <select
              aria-label="Số biến thể mỗi câu"
              value={variationCount}
              onChange={(e) => setVariationCount(Number(e.target.value))}
              data-testid="similar-variation-select"
              className="w-20 rounded-lg border border-slate-300 bg-white px-2 py-2 text-xs font-bold"
            >
              <option value={1}>1x</option>
              <option value={2}>2x</option>
              <option value={3}>3x</option>
            </select>
          </div>
        </label>
        <div className="flex items-end">
          <button
            type="submit"
            disabled={generating}
            data-testid="generate-similar-draft-btn"
            className="w-full rounded-xl bg-indigo-700 px-4 py-2 text-xs font-extrabold text-white shadow-xs transition hover:bg-indigo-800 disabled:opacity-60"
          >
            {generating ? "Đang phân tích & sinh đề (1–3p)..." : "Phân tích & Sinh bản nháp"}
          </button>
        </div>
      </form>

      {generating && (
        <div
          role="status"
          data-testid="similar-generating-spinner"
          className="rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-3 text-xs font-semibold text-indigo-950"
        >
          Hệ thống đang bóc tách ma trận đề gốc, sinh biến thể tương đương và kiểm chứng đáp án bằng SymPy + giải độc lập. Quá trình này có thể mất 1–3 phút với đề 40 câu, vui lòng giữ nguyên tab...
        </div>
      )}

      {/* Step 2: Review Blueprint & Slots */}
      {draft && (
        <div className="space-y-4">
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="font-extrabold text-slate-900">
                Ma trận đề gốc: <code>{draft.source_filename}</code> ({draft.slot_count} câu · {draft.total_points} điểm)
              </div>
              {blockingSlots.length > 0 ? (
                <span data-testid="similar-blocking-badge" className="rounded-full bg-rose-100 px-2.5 py-0.5 font-bold text-rose-800">
                  Cần xử lý {blockingSlots.length} câu DISPUTED / INVALID
                </span>
              ) : (
                <span className="rounded-full bg-emerald-100 px-2.5 py-0.5 font-bold text-emerald-800">
                  Sẵn sàng xuất bản
                </span>
              )}
            </div>
            <div className="mt-2 flex flex-wrap gap-2">
              {draft.sections.map((sec) => (
                <span
                  key={`${sec.section_code}-${sec.item_type}`}
                  className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 font-semibold text-slate-700"
                >
                  {sec.section_code} ({sec.item_type}): {sec.question_count} câu · {sec.points}đ
                </span>
              ))}
            </div>
            {draft.warnings.length > 0 && (
              <p className="mt-2 text-[11px] font-semibold text-amber-800">
                Cảnh báo AI: {draft.warnings.join(" | ")}
              </p>
            )}
          </div>

          <div className="space-y-3">
            {draft.slots.map((slot) => {
              const dec = decisions[slot.slot_no] ?? buildInitialDecision(slot);
              const activeCand =
                slot.candidates.find((c) => c.variant_no === dec.variantNo) ?? slot.candidates[0];
              const flag = dec.mode === "original" ? "VERIFIED" : activeCand?.verification_flag ?? "UNVERIFIED";
              const isDisputed = flag === "DISPUTED" || flag === "INVALID";
              const isUnverified = flag === "UNVERIFIED";

              return (
                <article
                  key={slot.slot_no}
                  data-testid={`similar-slot-${slot.slot_no}`}
                  className={`rounded-2xl border p-4 text-xs ${
                    isDisputed && !dec.reviewedByTeacher
                      ? "border-rose-300 bg-rose-50/40"
                      : isUnverified && !dec.reviewedByTeacher
                        ? "border-amber-300 bg-amber-50/30"
                        : "border-slate-200 bg-white"
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded-lg bg-slate-900 px-2.5 py-1 font-bold text-white">
                        Slot #{slot.slot_no} ({slot.original_label})
                      </span>
                      <span className="rounded bg-slate-100 px-2 py-0.5 font-semibold text-slate-700">
                        {slot.item_type} · {slot.points}đ · {dec.difficultyLevel}
                      </span>
                      {slot.slot_flag === "HAS_FIGURE" && (
                        <span className="rounded-full bg-amber-100 px-2.5 py-0.5 font-bold text-amber-900">
                          Có hình vẽ (Giữ câu gốc)
                        </span>
                      )}
                      <span
                        data-testid={`similar-flag-${slot.slot_no}`}
                        className={`rounded-full px-2.5 py-0.5 font-bold ${
                          dec.mode === "original"
                            ? "bg-blue-100 text-blue-900"
                            : flag === "VERIFIED"
                              ? "bg-emerald-100 text-emerald-900"
                              : isDisputed
                                ? "bg-rose-100 text-rose-900"
                                : "bg-amber-100 text-amber-900"
                        }`}
                      >
                        {dec.mode === "original" ? "GIỮ CÂU GỐC" : flag}
                      </span>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                      {slot.candidates.map((cand) => (
                        <button
                          key={cand.variant_no}
                          type="button"
                          onClick={() => switchSlotSource(slot, "candidate", cand.variant_no)}
                          className={`rounded-lg px-2.5 py-1 font-bold ${
                            dec.mode === "candidate" && dec.variantNo === cand.variant_no
                              ? "bg-indigo-700 text-white"
                              : "border border-slate-300 bg-white text-slate-700"
                          }`}
                        >
                          Biến thể #{cand.variant_no} ({cand.verification_flag})
                        </button>
                      ))}
                      <button
                        type="button"
                        data-testid={`keep-original-btn-${slot.slot_no}`}
                        onClick={() => switchSlotSource(slot, "original")}
                        className={`rounded-lg px-2.5 py-1 font-bold ${
                          dec.mode === "original"
                            ? "bg-blue-700 text-white"
                            : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                        }`}
                      >
                        Giữ câu gốc
                      </button>
                    </div>
                  </div>

                  {dec.mode === "candidate" && activeCand && isDisputed && (
                    <div className="mt-2.5 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-rose-900">
                      <strong>Lý do cảnh báo ({activeCand.verification_flag}):</strong>{" "}
                      {activeCand.dispute_reasons.join(", ") || "Đáp án AI không khớp kiểm chứng"}{" "}
                      {activeCand.numeric_check ? `· SymPy: ${activeCand.numeric_check}` : ""}
                    </div>
                  )}

                  <div className="mt-3 grid grid-cols-1 gap-3 lg:grid-cols-2">
                    <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                      <div className="text-[11px] font-bold uppercase text-slate-500">Đề gốc tham chiếu</div>
                      <div className="mt-1 text-slate-800">
                        <QuestionContent text={slot.original.stem_text} kind="stem" />
                      </div>
                    </div>

                    <div className="space-y-2 rounded-xl border border-indigo-200 bg-indigo-50/20 p-3">
                      <div className="flex items-center justify-between">
                        <span className="text-[11px] font-bold uppercase text-indigo-800">
                          Nội dung đưa vào đề mới (có thể chỉnh sửa)
                        </span>
                        <label className="flex items-center gap-1 text-[11px] font-bold text-slate-700">
                          <input
                            type="checkbox"
                            checked={dec.reviewedByTeacher}
                            data-testid={`mark-reviewed-checkbox-${slot.slot_no}`}
                            onChange={(e) =>
                              updateDecision(slot.slot_no, (curr) => ({
                                ...curr,
                                reviewedByTeacher: e.target.checked,
                              }))
                            }
                          />
                          GV đã duyệt câu này
                        </label>
                      </div>
                      <textarea
                        rows={3}
                        value={dec.stemText}
                        onChange={(e) =>
                          updateDecision(slot.slot_no, (curr) => ({
                            ...curr,
                            stemText: e.target.value,
                            reviewedByTeacher: true,
                          }))
                        }
                        data-testid={`slot-stem-input-${slot.slot_no}`}
                        className="w-full rounded-lg border border-slate-300 bg-white p-2 text-xs text-slate-900"
                      />
                      {slot.item_type === "SINGLE_CHOICE" && dec.options.length > 0 && (
                        <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                          {dec.options.map((opt, optIdx) => (
                            <div key={opt.key} className="flex items-center gap-1.5">
                              <input
                                type="radio"
                                name={`similar-ans-${slot.slot_no}`}
                                checked={dec.correctOption === opt.key}
                                onChange={() =>
                                  updateDecision(slot.slot_no, (curr) => ({
                                    ...curr,
                                    correctOption: opt.key,
                                    reviewedByTeacher: true,
                                  }))
                                }
                              />
                              <span className="font-bold">{opt.key}.</span>
                              <input
                                type="text"
                                value={opt.text}
                                onChange={(e) =>
                                  updateDecision(slot.slot_no, (curr) => ({
                                    ...curr,
                                    options: curr.options.map((o, idx) =>
                                      idx === optIdx ? { ...o, text: e.target.value } : o,
                                    ),
                                    reviewedByTeacher: true,
                                  }))
                                }
                                className="flex-1 rounded border border-slate-300 bg-white px-2 py-1 text-xs"
                              />
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                </article>
              );
            })}
          </div>

          {/* Step 3: Commit */}
          <form onSubmit={(e) => void handleCommitPaper(e)} className="grid grid-cols-1 gap-3 rounded-xl border border-emerald-200 bg-emerald-50/40 p-4 md:grid-cols-4">
            <label className="block text-xs font-bold text-slate-800 md:col-span-2">
              Tên đề thi mới
              <input
                type="text"
                required
                value={commitTitle}
                onChange={(e) => setCommitTitle(e.target.value)}
                data-testid="similar-commit-title-input"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold"
              />
            </label>
            <label className="block text-xs font-bold text-slate-800">
              Thời lượng &amp; Giao lớp
              <div className="mt-1 flex gap-1.5">
                <select
                  value={durationMinutes}
                  onChange={(e) => setDurationMinutes(Number(e.target.value))}
                  className="w-24 rounded-lg border border-slate-300 bg-white px-2 py-2 text-xs font-bold"
                >
                  {VALID_DURATIONS.map((m) => (
                    <option key={m} value={m}>
                      {m}p
                    </option>
                  ))}
                </select>
                <select
                  value={selectedClassId}
                  onChange={(e) => setSelectedClassId(e.target.value)}
                  className="flex-1 rounded-lg border border-slate-300 bg-white px-2 py-2 text-xs"
                >
                  <option value="">-- Không giao ngay --</option>
                  {classes.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </div>
            </label>
            <div className="flex items-end">
              <button
                type="submit"
                disabled={committing || blockingSlots.length > 0}
                data-testid="commit-similar-paper-btn"
                className="w-full rounded-xl bg-emerald-700 px-4 py-2 text-xs font-extrabold text-white hover:bg-emerald-800 disabled:cursor-not-allowed disabled:bg-slate-300 disabled:text-slate-600"
              >
                {committing ? "Đang lưu & xuất bản..." : `Lưu & Xuất bản Đề (${draft.slots.length} câu)`}
              </button>
            </div>
          </form>
        </div>
      )}

      {committedPaper && (
        <div
          data-testid="similar-committed-result"
          className="space-y-3 rounded-2xl border border-emerald-300 bg-emerald-50 p-4 text-xs text-emerald-950"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-extrabold text-emerald-900">
                Đã xuất bản đề tương tự: {committedPaper.title}
              </h3>
              <p className="mt-0.5">
                {committedPaper.question_count} câu · {committedPaper.duration_minutes} phút ·{" "}
                <code>{committedPaper.assessment_id}</code>
              </p>
              {committedPaper.share_code && (
                <p className="mt-1 font-bold text-emerald-950">
                  Mã đề cho học sinh:{" "}
                  <code className="rounded bg-white px-2 py-0.5 font-mono text-emerald-900">
                    {committedPaper.share_code}
                  </code>
                  {committedPaper.share_url && (
                    <>
                      {" "}
                      · Link:{" "}
                      <Link href={committedPaper.share_url} className="underline">
                        {committedPaper.share_url}
                      </Link>
                    </>
                  )}
                </p>
              )}
            </div>
            <div className="flex flex-wrap gap-2">
              {committedPaper.assignment_url && (
                <Link
                  href={committedPaper.assignment_url}
                  className="rounded-xl bg-emerald-700 px-3.5 py-2 font-bold text-white hover:bg-emerald-800"
                >
                  Mở lớp &amp; Giao bài →
                </Link>
              )}
              {committedPaper.exam_room_url && (
                <Link
                  href={committedPaper.exam_room_url}
                  className="rounded-xl border border-emerald-400 bg-white px-3.5 py-2 font-bold text-emerald-900"
                >
                  Xem phòng thi →
                </Link>
              )}
            </div>
          </div>
          <AssessmentPdfDownloadButtons
            assessmentId={committedPaper.assessment_id}
            assessmentTitle={committedPaper.title}
            fetchFn={fetchFn}
            apiBase={apiBase}
          />
        </div>
      )}
    </section>
  );
}
