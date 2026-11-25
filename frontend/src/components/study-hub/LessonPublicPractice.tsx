import Link from "next/link";
import React from "react";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import { lessonHref, questionHref, type LessonNeighbors, type PublishedQuestionEntry } from "@/lib/public-seo-links";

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
  questions: readonly PublishedQuestionEntry[];
}

/** The real public questions of a lesson's topic, each a crawlable link to its own page (/cau-hoi/[id]). */
export function LessonPublicPractice({ questions }: LessonPublicPracticeProps) {
  return (
    <div data-testid="lesson-public-practice" className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
      <div className="border-b border-slate-200 pb-3">
        <h2 className="text-base font-bold text-slate-900">Câu hỏi luyện tập cùng bài</h2>
        <p className="text-xs text-slate-500">
          Câu hỏi đã kiểm duyệt cùng chuyên đề, mở từng câu để xem đề đầy đủ, đáp án và hướng dẫn giải.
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
            <li key={q.id} data-testid={`lesson-question-${q.id}`} className="rounded-xl border border-slate-200 p-3">
              <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-bold">
                <span className="text-slate-500">Câu {idx + 1}</span>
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
              <Link
                href={questionHref(q.id)}
                className="mt-2 inline-block text-xs font-bold text-blue-700 hover:underline"
              >
                Làm câu này và xem lời giải →
              </Link>
            </li>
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
