"use client";

import Link from "next/link";
import React, { useState } from "react";
import { QuestionContent } from "@/components/workspace/QuestionContent";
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

export interface LessonPublicPracticeProps {
  questions: readonly LessonPracticeQuestion[];
}

/** One practice question: with its options and a public key, a learner picks an answer and checks it here (right /
 * wrong, then the solution); otherwise the start of the stem and a link to its page. Always a crawlable link too. */
function PracticeQuestion({ q, index }: { q: LessonPracticeQuestion; index: number }) {
  const [chosen, setChosen] = useState<string | null>(null);
  const [checked, setChecked] = useState(false);
  const canCheck = Boolean(q.options && q.options.length > 0 && q.correct_option);
  const correct = checked && chosen === q.correct_option;
  const href = questionHref(q.id, q.stem_excerpt);

  return (
    <li data-testid={`lesson-question-${q.id}`} className="rounded-xl border border-slate-200 p-3">
      <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-bold">
        <span className="text-slate-500">Câu {index + 1}</span>
        <span className="rounded-full bg-indigo-50 px-2 py-0.5 text-indigo-800">
          {ITEM_TYPE_LABELS[q.item_type] ?? q.item_type}
        </span>
        <span className="rounded-full bg-blue-50 px-2 py-0.5 text-blue-800">
          {DIFFICULTY_LABELS[q.difficulty_level] ?? q.difficulty_level}
        </span>
      </div>
      <div className="mt-2 text-sm text-slate-800">
        <QuestionContent text={q.stem_excerpt || `Câu hỏi ${q.stable_code}`} kind="stem" />
      </div>
      {canCheck && (
        <fieldset className="mt-2" aria-label={`Chọn đáp án câu ${index + 1}`}>
          <div className="grid gap-1.5 sm:grid-cols-2">
            {q.options!.map((o) => (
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
          <div className="mt-2 flex flex-wrap items-center gap-2">
            {!checked ? (
              <button
                type="button"
                data-testid={`lesson-check-${q.id}`}
                disabled={!chosen}
                onClick={() => setChecked(true)}
                className="rounded-lg bg-blue-700 px-3 py-1.5 text-xs font-bold text-white disabled:cursor-not-allowed disabled:bg-slate-300"
              >
                Kiểm tra
              </button>
            ) : (
              <button
                type="button"
                data-testid={`lesson-retry-${q.id}`}
                onClick={() => {
                  setChecked(false);
                  setChosen(null);
                }}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-bold text-slate-700"
              >
                Làm lại
              </button>
            )}
          </div>
          {checked && (
            <div
              data-testid={`lesson-feedback-${q.id}`}
              data-correct={correct ? "true" : "false"}
              className={`mt-2 rounded-lg border px-3 py-2 text-xs ${
                correct ? "border-emerald-200 bg-emerald-50 text-emerald-900" : "border-rose-200 bg-rose-50 text-rose-900"
              }`}
            >
              <div className="font-bold">
                {correct ? "Chính xác!" : `Chưa đúng: đáp án là ${q.correct_option}.`}
              </div>
              {q.solution_summary && (
                <div className="mt-1 space-y-0.5 text-slate-800">
                  {q.solution_summary.split(/\r?\n/).map((line, i) => (
                    <QuestionContent key={i} text={line} kind="explanation" />
                  ))}
                </div>
              )}
            </div>
          )}
        </fieldset>
      )}
      <Link href={href} className="mt-2 inline-block text-xs font-bold text-blue-700 hover:underline">
        {canCheck ? "Xem trang câu hỏi đầy đủ →" : "Làm câu này và xem lời giải →"}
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
        <p className="text-xs text-slate-500">Chọn đáp án và bấm Kiểm tra để biết đúng sai, kèm hướng dẫn giải.</p>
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
