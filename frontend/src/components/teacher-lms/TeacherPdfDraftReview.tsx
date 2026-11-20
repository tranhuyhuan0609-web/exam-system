"use client";

import React, { useRef, useState } from "react";
import { QuestionFigures } from "@/components/exam-room/QuestionFigures";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import {
  extractEditableAnswerValue,
  formatDraftAnswerLabel,
  formatSkippedReason,
  type TeacherPaperDraftQuestion,
  type TeacherPaperDraftResponse,
} from "./types";

export interface DraftQuestionPatchPayload {
  readonly stem_text: string;
  readonly options: string[];
  readonly answer: string;
}

export interface TeacherPdfDraftReviewProps {
  readonly draft: TeacherPaperDraftResponse;
  readonly confirming: boolean;
  readonly savingPosition: number | null;
  readonly errorMsg: string | null;
  readonly onSaveEdit: (position: number, payload: DraftQuestionPatchPayload) => Promise<boolean>;
  readonly onConfirm: () => Promise<void>;
  readonly onDiscard: () => void;
}

const CHOICE_KEYS = ["A", "B", "C", "D", "E", "F", "G", "H"] as const;
const TF_KEYS = ["a", "b", "c", "d"] as const;

export function TeacherPdfDraftReview({
  draft,
  confirming,
  savingPosition,
  errorMsg,
  onSaveEdit,
  onConfirm,
  onDiscard,
}: TeacherPdfDraftReviewProps) {
  const [editingPos, setEditingPos] = useState<number | null>(null);
  const [editStem, setEditStem] = useState("");
  const [editOptions, setEditOptions] = useState<string[]>([]);
  const [editAnswer, setEditAnswer] = useState("");
  const confirmLockRef = useRef(false);

  const needsReviewCount = draft.questions.filter((q) => q.needs_review).length;
  const skippedList = draft.skipped_questions ?? [];

  const startEdit = (q: TeacherPaperDraftQuestion) => {
    setEditingPos(q.position);
    setEditStem(q.stem_text);
    setEditOptions([...q.options]);
    setEditAnswer(extractEditableAnswerValue(q.item_type, q.answer));
  };

  const cancelEdit = () => {
    setEditingPos(null);
    setEditStem("");
    setEditOptions([]);
    setEditAnswer("");
  };

  const handleSave = async (position: number) => {
    const ok = await onSaveEdit(position, {
      stem_text: editStem,
      options: editOptions,
      answer: editAnswer,
    });
    if (ok) {
      cancelEdit();
    }
  };

  const handleConfirmClick = async () => {
    if (confirmLockRef.current || confirming || savingPosition !== null) {
      return;
    }
    confirmLockRef.current = true;
    try {
      await onConfirm();
    } finally {
      confirmLockRef.current = false;
    }
  };

  const toggleTfChar = (index: number) => {
    const chars = (editAnswer.padEnd(4, "S").slice(0, 4)).split("");
    chars[index] = chars[index] === "Đ" ? "S" : "Đ";
    setEditAnswer(chars.join(""));
  };

  return (
    <div
      data-testid="teacher-pdf-draft-review"
      className="mt-5 space-y-4 rounded-2xl border border-indigo-200 bg-indigo-50/40 p-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-indigo-200/80 pb-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded-md bg-indigo-700 px-2 py-0.5 text-[10px] font-extrabold uppercase text-white">
              Bản nháp chờ duyệt (DRAFT)
            </span>
            <h3 className="text-sm font-extrabold text-slate-900">{draft.title}</h3>
          </div>
          <p className="mt-1 text-xs text-slate-600">
            Sẽ đưa vào đề: <strong>{draft.question_count} câu</strong> · Bị loại:{" "}
            <strong>{draft.skipped_question_count} câu</strong> · Thời lượng:{" "}
            <strong>{draft.duration_minutes} phút</strong>
            {needsReviewCount > 0 && (
              <span className="ml-2 rounded bg-amber-100 px-2 py-0.5 font-bold text-amber-900">
                {needsReviewCount} câu cần kiểm tra lại
              </span>
            )}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={confirming || savingPosition !== null}
            onClick={onDiscard}
            data-testid="teacher-pdf-discard-draft-btn"
            className="rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            Hủy bản nháp
          </button>
          <button
            type="button"
            disabled={confirming || savingPosition !== null}
            onClick={() => void handleConfirmClick()}
            data-testid="teacher-pdf-confirm-btn"
            className="rounded-xl bg-emerald-700 px-4 py-2 text-xs font-extrabold text-white shadow-xs transition hover:bg-emerald-800 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {confirming ? "Đang xuất bản đề..." : "Xác nhận & Xuất bản đề"}
          </button>
        </div>
      </div>

      {errorMsg && (
        <div
          role="alert"
          data-testid="teacher-pdf-draft-error"
          className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-semibold text-rose-900"
        >
          {errorMsg}
        </div>
      )}

      {(skippedList.length > 0 || draft.skipped_question_count > 0) && (
        <div
          data-testid="teacher-pdf-skipped-panel"
          className="rounded-xl border border-amber-300 bg-amber-50 p-3.5 text-xs text-amber-950"
        >
          <h4 className="font-extrabold text-amber-900">
            Câu bị loại chưa đưa vào đề ({draft.skipped_question_count})
          </h4>
          {skippedList.length > 0 ? (
            <ul className="mt-2 space-y-2.5">
              {skippedList.map((sq, idx) => (
                <li
                  key={`${sq.label ?? "skip"}-${idx}`}
                  data-testid={`teacher-pdf-skipped-item-${idx}`}
                  className="rounded-lg border border-amber-200 bg-white/80 p-2.5"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-bold text-slate-900">{sq.label || `Câu #${idx + 1}`}</span>
                    {sq.section_code && (
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600">
                        {sq.section_code}
                      </span>
                    )}
                    <span className="font-semibold text-amber-800">{formatSkippedReason(sq.reason)}</span>
                  </div>
                  {sq.image_asset_id && (
                    <div className="mt-2">
                      <QuestionFigures
                        figures={[
                          {
                            assetId: sq.image_asset_id,
                            alt: `Ảnh cắt ${sq.label || `câu #${idx + 1}`}`,
                          },
                        ]}
                      />
                    </div>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-1 text-amber-900">
              Có {draft.skipped_question_count} câu chưa đủ điều kiện hoặc chưa xác định được đáp án chắc chắn.
            </p>
          )}
        </div>
      )}

      <div className="space-y-3">
        {draft.questions.map((q) => {
          const isEditing = editingPos === q.position;
          const isSaving = savingPosition === q.position;
          const upperType = q.item_type.toUpperCase();
          const keyLabels = upperType === "CLUSTER_TRUE_FALSE" ? TF_KEYS : CHOICE_KEYS;
          const correctOpt =
            upperType === "SINGLE_CHOICE" && typeof q.answer?.correct_option === "string"
              ? q.answer.correct_option
              : null;

          return (
            <article
              key={q.position}
              data-testid={`teacher-pdf-draft-q-${q.position}`}
              className={`rounded-xl border bg-white p-4 shadow-2xs ${
                q.needs_review ? "border-amber-300" : "border-slate-200"
              }`}
            >
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2">
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="rounded bg-slate-900 px-2 py-0.5 font-bold text-white">
                    Câu {q.position}
                  </span>
                  {q.label && <span className="font-semibold text-slate-600">({q.label})</span>}
                  <span className="rounded bg-blue-50 px-2 py-0.5 font-semibold text-blue-800">{q.item_type}</span>
                  <span className="rounded bg-slate-100 px-2 py-0.5 font-semibold text-slate-700">{q.points}đ</span>
                  <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600">
                    {q.source === "EXISTING" ? "Đáp án từ file" : `AI (${q.confidence})`}
                  </span>
                  {q.needs_review && (
                    <span className="rounded bg-amber-100 px-2 py-0.5 font-bold text-amber-900">Cần rà soát</span>
                  )}
                </div>

                {!isEditing && (
                  <button
                    type="button"
                    disabled={confirming || savingPosition !== null}
                    onClick={() => startEdit(q)}
                    data-testid={`teacher-pdf-edit-btn-${q.position}`}
                    className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                  >
                    Sửa câu / đáp án
                  </button>
                )}
              </div>

              {isEditing ? (
                <div className="space-y-3" data-testid={`teacher-pdf-edit-form-${q.position}`}>
                  <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                    <div>
                      <label className="mb-1 block text-[11px] font-bold uppercase text-slate-600">
                        Nội dung câu hỏi (Markdown + LaTeX `$...$`)
                      </label>
                      <textarea
                        rows={4}
                        value={editStem}
                        onChange={(e) => setEditStem(e.target.value)}
                        data-testid={`teacher-pdf-edit-stem-${q.position}`}
                        className="w-full rounded-xl border border-slate-300 p-2.5 font-mono text-xs text-slate-900"
                      />
                    </div>
                    <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                      <div className="mb-1 text-[11px] font-bold uppercase text-slate-500">Xem trước KaTeX</div>
                      <div className="text-sm text-slate-900">
                        <QuestionContent text={editStem} kind="stem" />
                      </div>
                    </div>
                  </div>

                  {editOptions.length > 0 && (
                    <div className="space-y-2">
                      <div className="text-[11px] font-bold uppercase text-slate-600">Các lựa chọn</div>
                      <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                        {editOptions.map((optText, idx) => (
                          <div key={idx} className="flex items-center gap-2">
                            <span className="w-6 shrink-0 text-center text-xs font-extrabold text-slate-700">
                              {keyLabels[idx] ?? idx + 1}.
                            </span>
                            <input
                              type="text"
                              value={optText}
                              data-testid={`teacher-pdf-edit-opt-${q.position}-${idx}`}
                              onChange={(e) => {
                                const next = [...editOptions];
                                next[idx] = e.target.value;
                                setEditOptions(next);
                              }}
                              className="w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs text-slate-900"
                            />
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  <div>
                    <label className="mb-1 block text-[11px] font-bold uppercase text-slate-600">Đáp án chuẩn</label>
                    {upperType === "SINGLE_CHOICE" ? (
                      <select
                        value={editAnswer}
                        onChange={(e) => setEditAnswer(e.target.value)}
                        data-testid={`teacher-pdf-edit-answer-${q.position}`}
                        className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-bold text-slate-900"
                      >
                        {editOptions.map((_, idx) => {
                          const key = CHOICE_KEYS[idx] ?? String(idx + 1);
                          return (
                            <option key={key} value={key}>
                              Đáp án {key}
                            </option>
                          );
                        })}
                      </select>
                    ) : upperType === "CLUSTER_TRUE_FALSE" ? (
                      <div className="flex flex-wrap gap-2" data-testid={`teacher-pdf-edit-answer-${q.position}`}>
                        {TF_KEYS.map((tfKey, idx) => {
                          const ch = editAnswer.padEnd(4, "S")[idx] === "Đ" ? "Đ" : "S";
                          return (
                            <button
                              key={tfKey}
                              type="button"
                              onClick={() => toggleTfChar(idx)}
                              className={`rounded-lg border px-3 py-1 text-xs font-bold ${
                                ch === "Đ"
                                  ? "border-emerald-500 bg-emerald-50 text-emerald-900"
                                  : "border-rose-300 bg-rose-50 text-rose-900"
                              }`}
                            >
                              ý {tfKey}: {ch === "Đ" ? "Đúng" : "Sai"}
                            </button>
                          );
                        })}
                      </div>
                    ) : (
                      <input
                        type="text"
                        value={editAnswer}
                        onChange={(e) => setEditAnswer(e.target.value)}
                        data-testid={`teacher-pdf-edit-answer-${q.position}`}
                        placeholder={
                          upperType === "SHORT_NUMERIC"
                            ? "Nhập số (tối đa 4 ký tự, VD: -0.5)"
                            : "Nhập hướng dẫn chấm / đáp án mẫu"
                        }
                        className="w-full max-w-md rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-900"
                      />
                    )}
                  </div>

                  <div className="flex items-center gap-2 pt-1">
                    <button
                      type="button"
                      disabled={isSaving || confirming}
                      onClick={() => void handleSave(q.position)}
                      data-testid={`teacher-pdf-save-edit-btn-${q.position}`}
                      className="rounded-lg bg-blue-700 px-3.5 py-1.5 text-xs font-bold text-white hover:bg-blue-800 disabled:opacity-50"
                    >
                      {isSaving ? "Đang lưu..." : "Lưu chỉnh sửa"}
                    </button>
                    <button
                      type="button"
                      disabled={isSaving}
                      onClick={cancelEdit}
                      className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                    >
                      Hủy
                    </button>
                  </div>
                </div>
              ) : (
                <div className="space-y-2.5">
                  <div className="text-sm text-slate-900">
                    <QuestionContent text={q.stem_text} kind="stem" />
                  </div>

                  {q.figure_asset_ids.length > 0 && (
                    <QuestionFigures
                      figures={q.figure_asset_ids.map((id, idx) => ({
                        assetId: id,
                        alt: `Hình ${q.label || `Câu ${q.position}`}${q.figure_asset_ids.length > 1 ? ` (${idx + 1})` : ""}`,
                      }))}
                    />
                  )}

                  {q.options.length > 0 && (
                    <ul className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                      {q.options.map((optText, idx) => {
                        const key = keyLabels[idx] ?? String(idx + 1);
                        const isRight = correctOpt === key;
                        return (
                          <li
                            key={idx}
                            className={`flex items-baseline gap-2 rounded-lg border px-3 py-1.5 text-xs ${
                              isRight
                                ? "border-emerald-400 bg-emerald-50 font-semibold text-emerald-950"
                                : "border-slate-200 bg-slate-50/70 text-slate-800"
                            }`}
                          >
                            <span className="font-extrabold">{key}.</span>
                            <QuestionContent text={optText} kind="option" />
                          </li>
                        );
                      })}
                    </ul>
                  )}

                  <div className="rounded-lg bg-emerald-50 px-3 py-1.5 text-xs font-bold text-emerald-900">
                    {formatDraftAnswerLabel(q.item_type, q.answer)}
                  </div>
                </div>
              )}
            </article>
          );
        })}
      </div>
    </div>
  );
}
