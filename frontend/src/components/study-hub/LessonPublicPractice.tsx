"use client";

import Link from "next/link";
import React, { useState } from "react";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import type { ClusterTrueFalseAnswers } from "@/lib/exam-input-policy";
import { checkClusterTrueFalse, checkShortNumeric, TF_KEYS, type TfKey } from "@/lib/practice-check";
import { lessonHref, questionHref, type LessonNeighbors, type LessonPracticeQuestion } from "@/lib/public-seo-links";

const ITEM_TYPE_LABELS: Readonly<Record<string, string>> = {
  SINGLE_CHOICE: "Trắc nghiệm",
  CLUSTER_TRUE_FALSE: "Đúng / Sai",
  SHORT_NUMERIC: "Trả lời ngắn",
  ESSAY: "Tự luận",
  GROUP_STEM: "Câu hỏi chùm",
};

const DIFFICULTY_LABELS: Readonly<Record<string, string>> = {
  NB: "Nhận biết",
  TH: "Thông hiểu",
  VD: "Vận dụng",
  VDC: "Vận dụng cao",
};

const BTN_PRIMARY =
  "rounded-lg bg-blue-700 px-3 py-1.5 text-xs font-bold text-white disabled:cursor-not-allowed disabled:bg-slate-300";
const BTN_SECONDARY = "rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-bold text-slate-700";

export interface LessonPublicPracticeProps {
  questions: readonly LessonPracticeQuestion[];
}

function statementsOf(q: LessonPracticeQuestion): { key: TfKey; text: string }[] {
  return (q.options ?? [])
    .map((o) => ({ key: o.key.trim().toLowerCase() as TfKey, text: o.text }))
    .filter((o) => (TF_KEYS as readonly string[]).includes(o.key));
}

/** Which inline check a question gets: only when the public payload has what it needs (an open exam withholds the
 * key, and the question then stays a link to its page). */
export function practiceMode(q: LessonPracticeQuestion): "CHOICE" | "NUMERIC" | "TRUE_FALSE" | null {
  if (q.item_type === "SINGLE_CHOICE" && q.options && q.options.length > 0 && q.correct_option) return "CHOICE";
  if (q.item_type === "SHORT_NUMERIC" && q.correct_value) return "NUMERIC";
  if (q.item_type === "CLUSTER_TRUE_FALSE" && q.correct_statements && statementsOf(q).length === 4) return "TRUE_FALSE";
  return null;
}

const viNumber = (raw: string) => raw.replace(".", ",");

/** "Xem / Ẩn hướng dẫn giải": the short solution, offered after a check (try first, then read). */
function SolutionToggle({ q }: { q: LessonPracticeQuestion }) {
  const [open, setOpen] = useState(false);
  if (!q.solution_summary) return null;
  return (
    <div className="mt-1.5">
      <button
        type="button"
        data-testid={`lesson-solution-toggle-${q.id}`}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="text-xs font-bold text-blue-700 hover:underline"
      >
        {open ? "Ẩn hướng dẫn giải" : "Xem hướng dẫn giải"}
      </button>
      {open && (
        <div data-testid={`lesson-solution-${q.id}`} className="mt-1 space-y-0.5 text-slate-800">
          {q.solution_summary.split(/\r?\n/).map((line, i) => (
            <QuestionContent key={i} text={line} kind="explanation" />
          ))}
        </div>
      )}
    </div>
  );
}

function Feedback({ q, correct, children }: { q: LessonPracticeQuestion; correct: boolean; children: React.ReactNode }) {
  return (
    <div
      data-testid={`lesson-feedback-${q.id}`}
      data-correct={correct ? "true" : "false"}
      role="status"
      className={`mt-2 rounded-lg border px-3 py-2 text-xs ${
        correct ? "border-emerald-200 bg-emerald-50 text-emerald-900" : "border-rose-200 bg-rose-50 text-rose-900"
      }`}
    >
      <div className="font-bold">{children}</div>
      <SolutionToggle q={q} />
    </div>
  );
}

interface CheckButtonsProps {
  id: string;
  checked: boolean;
  canCheck: boolean;
  onCheck: () => void;
  onRetry: () => void;
}

function CheckButtons({ id, checked, canCheck, onCheck, onRetry }: CheckButtonsProps) {
  return (
    <div className="mt-2 flex flex-wrap items-center gap-2">
      {!checked ? (
        <button type="button" data-testid={`lesson-check-${id}`} disabled={!canCheck} onClick={onCheck} className={BTN_PRIMARY}>
          Kiểm tra
        </button>
      ) : (
        <button type="button" data-testid={`lesson-retry-${id}`} onClick={onRetry} className={BTN_SECONDARY}>
          Làm lại
        </button>
      )}
    </div>
  );
}

/** Phần I: pick A/B/C/D, check. */
function ChoiceCheck({ q, index }: { q: LessonPracticeQuestion; index: number }) {
  const [chosen, setChosen] = useState<string | null>(null);
  const [checked, setChecked] = useState(false);
  const correct = checked && chosen === q.correct_option;
  return (
    <fieldset className="mt-2" aria-label={`Chọn đáp án câu ${index + 1}`}>
      <div className="grid gap-1.5 sm:grid-cols-2">
        {(q.options ?? []).map((o) => (
          <label
            key={o.key}
            data-testid={`lesson-option-${q.id}-${o.key}`}
            className={`flex cursor-pointer items-start gap-2 rounded-lg border px-2.5 py-1.5 text-sm ${
              checked && o.key === q.correct_option
                ? "border-emerald-400 bg-emerald-50"
                : checked && o.key === chosen
                  ? "border-rose-300 bg-rose-50"
                  : chosen === o.key
                    ? "border-blue-400 bg-blue-50"
                    : "border-slate-200 hover:bg-slate-50"
            }`}
          >
            <input
              type="radio"
              name={`q-${q.id}`}
              value={o.key}
              checked={chosen === o.key}
              disabled={checked}
              onChange={() => setChosen(o.key)}
              className="mt-1"
            />
            <span className="font-bold">{o.key}.</span>
            <QuestionContent text={o.text} kind="option" />
          </label>
        ))}
      </div>
      <CheckButtons
        id={q.id}
        checked={checked}
        canCheck={Boolean(chosen)}
        onCheck={() => setChecked(true)}
        onRetry={() => {
          setChecked(false);
          setChosen(null);
        }}
      />
      {checked && (
        <Feedback q={q} correct={correct}>
          {correct ? "Chính xác!" : `Chưa đúng: đáp án là ${q.correct_option}.`}
        </Feedback>
      )}
    </fieldset>
  );
}

/** Phần III: type the number (at most 4 characters, comma or dot), checked within 0,01 as the server does. */
function NumericCheck({ q, index }: { q: LessonPracticeQuestion; index: number }) {
  const [raw, setRaw] = useState("");
  const [checked, setChecked] = useState(false);
  const result = checkShortNumeric(raw, q.correct_value ?? "");
  const warning = raw.trim() && result.status === "INVALID" ? result.warning : null;
  const correct = checked && result.status === "CHECKED" && result.correct;
  return (
    <div className="mt-2">
      <label className="flex flex-wrap items-center gap-2 text-sm">
        <span className="text-xs font-semibold text-slate-600">Đáp số (tối đa 4 ký tự):</span>
        <input
          type="text"
          inputMode="decimal"
          autoComplete="off"
          data-testid={`lesson-numeric-${q.id}`}
          aria-label={`Đáp số câu ${index + 1}`}
          value={raw}
          disabled={checked}
          maxLength={8}
          onChange={(e) => setRaw(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && result.status === "CHECKED") setChecked(true);
          }}
          className="w-24 rounded-lg border border-slate-300 px-2 py-1 text-center font-mono outline-none focus:border-blue-500"
        />
      </label>
      {warning && (
        <p data-testid={`lesson-numeric-warning-${q.id}`} className="mt-1 text-[11px] font-semibold text-amber-700">
          {warning}
        </p>
      )}
      <CheckButtons
        id={q.id}
        checked={checked}
        canCheck={result.status === "CHECKED"}
        onCheck={() => setChecked(true)}
        onRetry={() => {
          setChecked(false);
          setRaw("");
        }}
      />
      {checked && (
        <Feedback q={q} correct={correct}>
          {correct ? "Chính xác!" : `Chưa đúng: đáp số là ${viNumber(q.correct_value ?? "")}.`}
        </Feedback>
      )}
    </div>
  );
}

/** Phần II: Đúng / Sai for each of the four statements, graded once all four are answered (THPTQG 2025 scale). */
function TrueFalseCheck({ q }: { q: LessonPracticeQuestion }) {
  const [answers, setAnswers] = useState<ClusterTrueFalseAnswers>({});
  const [checked, setChecked] = useState(false);
  const statements = statementsOf(q);
  const result = checkClusterTrueFalse(answers, q.correct_statements ?? {});
  const graded = checked && result.status === "CHECKED" ? result : null;
  return (
    <div className="mt-2">
      <table className="w-full text-left text-sm">
        <thead className="text-[11px] text-slate-500">
          <tr>
            <th className="py-1">Ý</th>
            <th className="py-1 text-center">Đúng</th>
            <th className="py-1 text-center">Sai</th>
          </tr>
        </thead>
        <tbody>
          {statements.map((s) => {
            const ok = graded ? graded.perStatement[s.key] : null;
            return (
              <tr key={s.key} data-testid={`lesson-tf-${q.id}-${s.key}`} className="border-t border-slate-100 align-top">
                <td className="py-1.5 pr-2">
                  <span className="font-bold">{s.key})</span> <QuestionContent text={s.text} kind="option" />
                  {ok !== null && (
                    <span
                      data-testid={`lesson-tf-mark-${q.id}-${s.key}`}
                      data-ok={ok ? "true" : "false"}
                      className={`ml-1 font-bold ${ok ? "text-emerald-700" : "text-rose-700"}`}
                    >
                      {ok ? "✓" : `✗ (${q.correct_statements?.[s.key] ? "Đúng" : "Sai"})`}
                    </span>
                  )}
                </td>
                {([true, false] as const).map((value) => (
                  <td key={String(value)} className="py-1.5 text-center">
                    <input
                      type="radio"
                      name={`tf-${q.id}-${s.key}`}
                      aria-label={`Ý ${s.key}: ${value ? "Đúng" : "Sai"}`}
                      checked={answers[s.key] === value}
                      disabled={checked}
                      onChange={() => setAnswers((prev) => ({ ...prev, [s.key]: value }))}
                    />
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
      {!checked && result.status === "INCOMPLETE" && result.answered > 0 && (
        <p className="mt-1 text-[11px] font-semibold text-amber-700" data-testid={`lesson-tf-progress-${q.id}`}>
          Đã chọn {result.answered}/4 ý: chọn đủ 4 ý để kiểm tra.
        </p>
      )}
      <CheckButtons
        id={q.id}
        checked={checked}
        canCheck={result.status === "CHECKED"}
        onCheck={() => setChecked(true)}
        onRetry={() => {
          setChecked(false);
          setAnswers({});
        }}
      />
      {graded && (
        <Feedback q={q} correct={graded.matched === 4}>
          {graded.matched === 4 ? "Chính xác cả 4 ý!" : `Đúng ${graded.matched}/4 ý`} · đạt{" "}
          {String(graded.share).replace(".", ",")} điểm (thang THPTQG 1 điểm/câu)
        </Feedback>
      )}
    </div>
  );
}

/** One practice question: checked here when the public payload allows it (Phần I, II, III), otherwise the start of
 * the stem and a link to its page. Always a crawlable link to the full question too. */
function PracticeQuestion({ q, index }: { q: LessonPracticeQuestion; index: number }) {
  const mode = practiceMode(q);
  const href = questionHref(q.id, q.stem_excerpt);
  return (
    <li data-testid={`lesson-question-${q.id}`} data-practice={mode ?? "LINK"} className="rounded-xl border border-slate-200 p-3">
      <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-bold">
        <span className="text-slate-500">Câu {index + 1}</span>
        <span className="rounded-full bg-indigo-50 px-2 py-0.5 text-indigo-800">{ITEM_TYPE_LABELS[q.item_type] ?? q.item_type}</span>
        <span className="rounded-full bg-blue-50 px-2 py-0.5 text-blue-800">
          {DIFFICULTY_LABELS[q.difficulty_level] ?? q.difficulty_level}
        </span>
      </div>
      <div className="mt-2 text-sm text-slate-800">
        <QuestionContent text={(mode && q.stem_text) || q.stem_excerpt || `Câu hỏi ${q.stable_code}`} kind="stem" />
      </div>
      {mode === "CHOICE" && <ChoiceCheck q={q} index={index} />}
      {mode === "NUMERIC" && <NumericCheck q={q} index={index} />}
      {mode === "TRUE_FALSE" && <TrueFalseCheck q={q} />}
      <Link href={href} className="mt-2 inline-block text-xs font-bold text-blue-700 hover:underline">
        {mode ? "Xem trang câu hỏi đầy đủ →" : "Làm câu này và xem lời giải →"}
      </Link>
    </li>
  );
}

/** The real public questions of a lesson's topic (inline check when possible), each also a link to its own page. */
export function LessonPublicPractice({ questions }: LessonPublicPracticeProps) {
  return (
    <div data-testid="lesson-public-practice" className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
      <div className="border-b border-slate-200 pb-3">
        <h2 className="text-base font-bold text-slate-900">Làm thử ngay: câu hỏi cùng bài</h2>
        <p className="text-xs text-slate-500">
          Trả lời rồi bấm Kiểm tra để biết đúng sai ngay (trắc nghiệm, Đúng/Sai 4 ý, trả lời ngắn), kèm hướng dẫn giải.
        </p>
      </div>
      {questions.length === 0 ? (
        <p
          data-testid="lesson-public-practice-empty"
          className="mt-4 rounded-xl border border-dashed border-slate-200 p-4 text-sm text-slate-500"
        >
          Chưa có câu hỏi công khai cho bài này.{" "}
          <Link href="/cau-hoi" className="font-bold text-blue-700 hover:underline">
            Xem ngân hàng câu hỏi
          </Link>
        </p>
      ) : (
        <ol className="mt-4 space-y-3">
          {questions.map((q, idx) => (
            <PracticeQuestion key={q.id} q={q} index={idx} />
          ))}
        </ol>
      )}
    </div>
  );
}

export interface LessonNavigationProps {
  neighbors: LessonNeighbors;
  subjectLink?: { readonly href: string; readonly label: string } | null;
}

/** Bài trước / Bài sau in the SGK order of the subject, and the way back up to the subject page. */
export function LessonNavigation({ neighbors, subjectLink = null }: LessonNavigationProps) {
  if (!neighbors.previous && !neighbors.next && !subjectLink) return null;
  return (
    <nav
      aria-label="Điều hướng bài học"
      data-testid="lesson-navigation"
      className="flex flex-wrap items-stretch justify-between gap-3 rounded-2xl border border-slate-200 bg-white p-4 text-sm shadow-xs"
    >
      {neighbors.previous ? (
        <Link
          href={lessonHref(neighbors.previous.slug)}
          rel="prev"
          data-testid="lesson-nav-previous"
          className="max-w-[45%] font-semibold text-blue-700 hover:underline"
        >
          ← Bài trước: {neighbors.previous.title}
        </Link>
      ) : (
        <span />
      )}
      {subjectLink && (
        <Link href={subjectLink.href} data-testid="lesson-nav-subject" className="text-xs font-bold text-slate-600 hover:underline">
          Mục lục {subjectLink.label}
        </Link>
      )}
      {neighbors.next ? (
        <Link
          href={lessonHref(neighbors.next.slug)}
          rel="next"
          data-testid="lesson-nav-next"
          className="max-w-[45%] text-right font-semibold text-blue-700 hover:underline"
        >
          Bài sau: {neighbors.next.title} →
        </Link>
      ) : (
        <span />
      )}
    </nav>
  );
}
