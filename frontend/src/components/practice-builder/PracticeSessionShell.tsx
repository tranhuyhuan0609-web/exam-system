"use client";

import Link from "next/link";
import React, { useCallback, useEffect, useMemo, useState } from "react";
import { H2EduHeader } from "@/components/study-hub/H2EduHeader";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import { WorkspaceApiAlert } from "@/components/workspace/WorkspaceApiAlert";
import { EmptyState, ErrorBoundary, LoadingSkeleton } from "@/components/workspace/WorkspaceStateViews";
import {
  ITEM_TYPE_LABEL,
  LEVEL_LABEL,
  describeExpected,
  problemMessage,
  richText,
  trueFalseAnswer,
  type Level,
  type PracticePaper,
  type SanitizedQuestion,
  type StudentItemType,
} from "@/lib/practice-builder";
import type { UserTier } from "@/lib/ui-state-machine";
import { isUuid, workspaceCall } from "@/lib/workspace-api";

interface ResponseView {
  question_version_id: string;
  response_id: string;
  submitted_answer: string;
  is_correct: boolean | null;
  hints_used: number;
  explanation_md: string | null;
  expected_answer?: string | null;
}

interface SessionView {
  id: string;
  status: string;
  immediate_feedback: boolean;
  responses: ResponseView[];
}

interface CompletionView {
  total_answered: number;
  correct_count: number;
  accuracy: number;
  error_note_question_ids: string[];
}

type TfSheet = Partial<Record<"a" | "b" | "c" | "d", boolean | null>>;

export interface PracticeSessionShellProps {
  sessionId: string;
  initialUserTier?: UserTier;
  fetchFn?: typeof fetch;
  apiBase?: string;
}

export function PracticeSessionShell({
  sessionId,
  initialUserTier = "FREE",
  fetchFn,
  apiBase = "",
}: PracticeSessionShellProps) {
  const [userTier, setUserTier] = useState<UserTier>(initialUserTier);
  const [paper, setPaper] = useState<PracticePaper | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<{ message: string; status: number | null } | null>(null);
  const [responses, setResponses] = useState<Record<string, ResponseView>>({});
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [tf, setTf] = useState<Record<string, TfSheet>>({});
  const [short, setShort] = useState<Record<string, string>>({});
  const [hints, setHints] = useState<Record<string, string[]>>({});
  const [pending, setPending] = useState<string | null>(null);
  const [completion, setCompletion] = useState<CompletionView | null>(null);

  const fail = useCallback((res: { status: number; error: string; problem: { detail?: string; title?: string } }) => {
    setError({ message: problemMessage(res.problem, res.error), status: res.status });
  }, []);

  useEffect(() => {
    if (!isUuid(sessionId)) {
      setLoading(false);
      setError({ message: "Mã phiên luyện tập không hợp lệ.", status: 404 });
      return;
    }
    let cancelled = false;
    void Promise.all([
      workspaceCall<PracticePaper>({
        url: `/api/v1/practice-sessions/${encodeURIComponent(sessionId)}/paper`,
        method: "GET",
        fetchFn,
        apiBase,
      }),
      workspaceCall<SessionView>({
        url: `/api/v1/practice-sessions/${encodeURIComponent(sessionId)}`,
        method: "GET",
        fetchFn,
        apiBase,
      }),
    ]).then(([paperRes, sessionRes]) => {
      if (cancelled) return;
      setLoading(false);
      if (!paperRes.ok) return fail(paperRes);
      setPaper(paperRes.data ?? null);
      if (sessionRes.ok && sessionRes.data) {
        // resume: the answers already given, latest per question
        const byQuestion: Record<string, ResponseView> = {};
        for (const r of sessionRes.data.responses ?? []) byQuestion[r.question_version_id] = r;
        setResponses(byQuestion);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [sessionId, fetchFn, apiBase, fail]);

  const meta = useMemo(
    () => Object.fromEntries((paper?.items ?? []).map((i) => [i.question_version_id, i])),
    [paper],
  );
  const answered = Object.keys(responses).length;
  const correct = Object.values(responses).filter((r) => r.is_correct).length;

  const answerOf = (q: SanitizedQuestion): string | null => {
    if (q.item_type === "SINGLE_CHOICE") return choice[q.question_version_id] ?? null;
    if (q.item_type === "CLUSTER_TRUE_FALSE") return trueFalseAnswer(tf[q.question_version_id] ?? {});
    const typed = (short[q.question_version_id] ?? "").trim();
    return typed || null;
  };

  const submit = async (q: SanitizedQuestion) => {
    const value = answerOf(q);
    if (!value) return;
    setPending(q.question_version_id);
    const res = await workspaceCall<ResponseView>({
      url: `/api/v1/practice-sessions/${encodeURIComponent(sessionId)}/responses`,
      json: {
        question_version_id: q.question_version_id,
        response_id: `${q.question_version_id}:${Date.now()}`,
        submitted_answer: value,
        hints_used: hints[q.question_version_id]?.length ?? 0,
      },
      fetchFn,
      apiBase,
    });
    setPending(null);
    if (!res.ok || !res.data) return res.ok ? undefined : fail(res);
    const view = res.data;
    setResponses((prev) => ({ ...prev, [q.question_version_id]: view }));
  };

  const hint = async (q: SanitizedQuestion) => {
    const res = await workspaceCall<{ hint_text: string | null }>({
      url: `/api/v1/practice-sessions/${encodeURIComponent(sessionId)}/hints`,
      json: { question_version_id: q.question_version_id },
      fetchFn,
      apiBase,
    });
    if (!res.ok) {
      if (res.status === 409) {
        setHints((prev) => ({ ...prev, [q.question_version_id]: [...(prev[q.question_version_id] ?? []), "Đã hết gợi ý."] }));
        return;
      }
      return fail(res);
    }
    const text = res.data?.hint_text;
    if (text) setHints((prev) => ({ ...prev, [q.question_version_id]: [...(prev[q.question_version_id] ?? []), text] }));
  };

  const finish = async () => {
    const res = await workspaceCall<CompletionView>({
      url: `/api/v1/practice-sessions/${encodeURIComponent(sessionId)}/complete`,
      fetchFn,
      apiBase,
    });
    if (!res.ok) return fail(res);
    setCompletion(res.data ?? null);
  };

  return (
    <ErrorBoundary>
      <div className="min-h-screen bg-slate-50">
        <H2EduHeader activeRoute="luyen-de" userTier={userTier} onTierChange={setUserTier} />
        <main className="mx-auto max-w-[960px] space-y-4 px-4 py-6" data-testid="practice-session">
          {error && (
            <WorkspaceApiAlert message={error.message} status={error.status} onDismiss={() => setError(null)} />
          )}
          {loading ? (
            <LoadingSkeleton title="Đang tải đề luyện tập..." />
          ) : !paper || paper.questions.length === 0 ? (
            <EmptyState
              title="Không tìm thấy đề luyện tập"
              description="Phiên luyện tập không tồn tại hoặc không thuộc về bạn."
              actionLabel="Tạo đề mới"
              onAction={() => window.location.assign("/luyen-de")}
            />
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                <div>
                  <h1 className="text-lg font-extrabold text-slate-900">{paper.title}</h1>
                  <p className="text-xs text-slate-500">
                    {paper.questions.length} câu · đã làm {answered} · đúng {correct}
                  </p>
                </div>
                {paper.status !== "COMPLETED" && !completion && (
                  <button
                    type="button"
                    data-testid="practice-finish"
                    onClick={() => void finish()}
                    className="rounded-lg bg-blue-700 px-4 py-2 text-sm font-semibold text-white shadow-xs"
                  >
                    Kết thúc &amp; lưu câu sai
                  </button>
                )}
              </div>

              {paper.warnings.length > 0 && (
                <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                  {paper.warnings.map((w) => (
                    <p key={w}>⚠ {w}</p>
                  ))}
                </div>
              )}

              {completion && (
                <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-950" data-testid="practice-summary">
                  <p className="font-bold">
                    Hoàn thành: đúng {completion.correct_count}/{completion.total_answered} câu (
                    {Math.round(completion.accuracy * 100)}%).
                  </p>
                  {completion.error_note_question_ids.length > 0 && (
                    <p className="mt-1">
                      {completion.error_note_question_ids.length} câu sai đã được lưu vào{" "}
                      <Link href="/so-tay-cau-sai" className="font-semibold underline">
                        Sổ tay câu sai
                      </Link>
                      .
                    </p>
                  )}
                  <Link href="/luyen-de" className="mt-2 inline-block font-semibold text-blue-800 underline">
                    Tạo đề khác
                  </Link>
                </div>
              )}

              {paper.questions.map((q, index) => {
                const qid = q.question_version_id;
                const done = responses[qid];
                const info = meta[qid];
                const locked = !!done || !!completion || paper.status === "COMPLETED";
                return (
                  <article
                    key={qid}
                    data-testid={`practice-question-${index + 1}`}
                    className={`rounded-xl border bg-white p-4 shadow-xs ${
                      done ? (done.is_correct ? "border-emerald-300" : "border-rose-300") : "border-slate-200"
                    }`}
                  >
                    <div className="mb-2 flex flex-wrap items-center gap-2 text-xs">
                      <span className="rounded-full bg-slate-900 px-2 py-0.5 font-bold text-white">Câu {index + 1}</span>
                      <span className="rounded-full bg-slate-100 px-2 py-0.5 text-slate-700">
                        {ITEM_TYPE_LABEL[q.item_type as StudentItemType] ?? q.item_type}
                      </span>
                      {info?.difficulty_level && (
                        <span className="rounded-full bg-blue-50 px-2 py-0.5 text-blue-800">
                          {LEVEL_LABEL[info.difficulty_level as Level] ?? info.difficulty_level}
                        </span>
                      )}
                    </div>
                    {q.stimulus_json && (
                      <div className="mb-2 rounded-lg bg-slate-50 p-3">
                        <QuestionContent text={richText(q.stimulus_json)} media={q.stimulus_json} />
                      </div>
                    )}
                    <QuestionContent text={richText(q.stem_json) || `Câu ${index + 1}`} media={q.stem_json} />

                    {q.item_type === "SINGLE_CHOICE" && (
                      <div className="mt-3 grid gap-2">
                        {q.options.map((o) => (
                          <label
                            key={o.display_label}
                            className={`flex cursor-pointer items-start gap-2 rounded-lg border px-3 py-2 text-sm ${
                              choice[qid] === o.display_label ? "border-blue-400 bg-blue-50" : "border-slate-200"
                            }`}
                          >
                            <input
                              type="radio"
                              name={`q-${qid}`}
                              disabled={locked}
                              checked={(done?.submitted_answer ?? choice[qid]) === o.display_label}
                              onChange={() => setChoice((prev) => ({ ...prev, [qid]: o.display_label }))}
                            />
                            <b>{o.display_label}.</b>
                            <QuestionContent kind="option" text={richText(o.content_json)} />
                          </label>
                        ))}
                      </div>
                    )}

                    {q.item_type === "CLUSTER_TRUE_FALSE" && (
                      <div className="mt-3 space-y-2">
                        {q.options.map((o) => {
                          const key = o.display_label as "a" | "b" | "c" | "d";
                          const sheet = tf[qid] ?? {};
                          return (
                            <div key={key} className="flex flex-wrap items-center gap-3 rounded-lg border border-slate-200 px-3 py-2 text-sm">
                              <b>{key})</b>
                              <span className="min-w-0 flex-1">
                                <QuestionContent kind="option" text={richText(o.content_json)} />
                              </span>
                              {[true, false].map((v) => (
                                <label key={String(v)} className="flex items-center gap-1 text-xs">
                                  <input
                                    type="radio"
                                    name={`q-${qid}-${key}`}
                                    disabled={locked}
                                    checked={sheet[key] === v}
                                    onChange={() => setTf((prev) => ({ ...prev, [qid]: { ...sheet, [key]: v } }))}
                                  />
                                  {v ? "Đúng" : "Sai"}
                                </label>
                              ))}
                            </div>
                          );
                        })}
                      </div>
                    )}

                    {q.item_type === "SHORT_NUMERIC" && (
                      <input
                        type="text"
                        inputMode="decimal"
                        disabled={locked}
                        aria-label={`Đáp án câu ${index + 1}`}
                        value={done?.submitted_answer ?? short[qid] ?? ""}
                        onChange={(e) => setShort((prev) => ({ ...prev, [qid]: e.target.value }))}
                        placeholder="Nhập đáp số, ví dụ 2,5"
                        className="mt-3 w-48 rounded-lg border border-slate-300 px-3 py-2 text-sm"
                      />
                    )}

                    {(hints[qid] ?? []).map((h, i) => (
                      <p key={`${qid}-hint-${i}`} className="mt-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">
                        💡 Gợi ý {i + 1}: <QuestionContent kind="explanation" text={h} />
                      </p>
                    ))}

                    {done ? (
                      <div
                        className={`mt-3 rounded-lg px-3 py-2 text-sm ${
                          done.is_correct ? "bg-emerald-50 text-emerald-900" : "bg-rose-50 text-rose-900"
                        }`}
                        data-testid={`practice-feedback-${index + 1}`}
                      >
                        <p className="font-bold">
                          {done.is_correct ? "Chính xác!" : "Chưa đúng."}
                          {done.expected_answer && !done.is_correct && (
                            <> Đáp án: {describeExpected(q.item_type, done.expected_answer)}</>
                          )}
                        </p>
                        {done.explanation_md && (
                          <div className="mt-1">
                            <QuestionContent kind="explanation" text={done.explanation_md} />
                          </div>
                        )}
                      </div>
                    ) : (
                      !locked && (
                        <div className="mt-3 flex gap-2">
                          <button
                            type="button"
                            disabled={!answerOf(q) || pending === qid}
                            onClick={() => void submit(q)}
                            className="rounded-lg bg-blue-700 px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-50"
                          >
                            {pending === qid ? "Đang chấm…" : "Kiểm tra"}
                          </button>
                          <button
                            type="button"
                            onClick={() => void hint(q)}
                            className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-sm font-semibold text-amber-900"
                          >
                            Gợi ý
                          </button>
                        </div>
                      )
                    )}
                  </article>
                );
              })}
            </>
          )}
        </main>
      </div>
    </ErrorBoundary>
  );
}
