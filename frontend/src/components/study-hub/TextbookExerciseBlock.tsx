"use client";

import React, { useState } from "react";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import { TEXTBOOK_SERIES_NAMES } from "@/lib/public-seo-links";
import type { StudyBlock } from "./types";

export interface TextbookExerciseBlockProps {
  block: StudyBlock;
}

/** A worked exercise of a textbook (SGK) or its workbook (SBT): which book, exercise and page, the statement, and the
 * answer with its solution steps behind "Xem lời giải" (a learner tries first, then checks). */
export function TextbookExerciseBlock({ block }: TextbookExerciseBlockProps) {
  const [open, setOpen] = useState(false);
  const meta = block.exercise;
  const series = meta ? (TEXTBOOK_SERIES_NAMES[meta.bookSeries] ?? meta.bookSeries) : "";
  const steps = block.steps ?? [];
  const hasSolution = steps.length > 0 || Boolean(block.solutionContent) || Boolean(meta?.answer);

  return (
    <article
      data-testid="study-block-TEXTBOOK_EXERCISE_QA"
      className="rounded-2xl border border-teal-200 bg-white p-5 shadow-xs"
    >
      <div className="flex flex-wrap items-center gap-1.5 text-xs font-bold" data-testid="textbook-exercise-meta">
        <span className="rounded-full bg-teal-100 px-2.5 py-0.5 text-teal-900">
          Giải {meta?.bookKind === "SBT" ? "SBT" : "SGK"}
        </span>
        {series && <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-slate-700">{series}</span>}
        {meta?.exerciseLabel && <span className="text-slate-900">{meta.exerciseLabel}</span>}
        {meta?.page ? <span className="font-semibold text-slate-500">· trang {meta.page}</span> : null}
      </div>
      <div className="mt-3 text-sm leading-relaxed text-slate-900">
        <QuestionContent text={block.content} kind="stem" />
      </div>
      {hasSolution && (
        <div className="mt-4">
          <button
            type="button"
            data-testid={`toggle-textbook-solution-${block.id}`}
            aria-expanded={open}
            onClick={() => setOpen((v) => !v)}
            className="rounded-lg border border-teal-300 bg-teal-50 px-3 py-1.5 text-xs font-bold text-teal-900 hover:bg-teal-100"
          >
            {open ? "Ẩn lời giải" : "Xem lời giải"}
          </button>
          {!open && <p className="mt-1 text-[11px] text-slate-500">Tự làm ra nháp trước, rồi bấm để đối chiếu.</p>}
          {open && (
            <div
              data-testid={`textbook-solution-${block.id}`}
              className="mt-3 space-y-2 rounded-xl border border-teal-100 bg-teal-50/50 p-4 text-sm text-slate-800"
            >
              {meta?.answer && (
                <div className="flex gap-1.5">
                  <span className="font-bold">Đáp số:</span>
                  <QuestionContent text={meta.answer} kind="explanation" />
                </div>
              )}
              {steps.length > 0 && (
                <ol className="list-decimal space-y-1 pl-5">
                  {steps.map((step, idx) => (
                    <li key={idx}>
                      <QuestionContent text={step} kind="explanation" />
                    </li>
                  ))}
                </ol>
              )}
              {block.solutionContent && <QuestionContent text={block.solutionContent} kind="explanation" />}
            </div>
          )}
        </div>
      )}
    </article>
  );
}
