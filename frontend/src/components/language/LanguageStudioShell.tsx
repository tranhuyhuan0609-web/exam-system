"use client";

import Link from "next/link";
import React, { useEffect, useState } from "react";
import { H2EduHeader } from "@/components/study-hub/H2EduHeader";
import { workspaceCall } from "@/lib/workspace-api";
import type { DeckSummaryDto } from "@/components/flashcards/FlashcardFsrsShell";

const SKILLS = [
  {
    code: "VOCAB",
    badge: "FSRS v5 + IPA + Audio",
    title: "Từ vựng Thông minh",
    desc: "Học từ theo chủ đề THPT, IELTS, TOEIC với phiên âm IPA, phát âm chuẩn và lịch ôn tập FSRS v5.",
    href: "/flashcards",
    cta: "Mở Flashcards Từ vựng",
  },
  {
    code: "LISTENING",
    badge: "Audio MP3 + Transcript",
    title: "Luyện Nghe (Listening)",
    desc: "Luyện nghe hội thoại và bài giảng kèm câu hỏi trắc nghiệm chuẩn kỳ thi.",
    href: "/de-thi?subject=ENGLISH",
    cta: "Làm đề Nghe & Đọc",
  },
  {
    code: "READING",
    badge: "Split-View Reading",
    title: "Đọc hiểu (Reading)",
    desc: "Đọc đoạn văn chuẩn CEFR B1–C1 kết hợp câu hỏi True/False/Not Given và điền từ.",
    href: "/hoc-lieu",
    cta: "Xem Học liệu Tiếng Anh",
  },
  {
    code: "WRITING",
    badge: "AI Rubric Grading",
    title: "Luyện Viết (Writing)",
    desc: "Luyện viết đoạn văn / bài luận theo thang tiêu chí Task Response, Coherence, Lexical & Grammar.",
    href: "/luyen-de",
    cta: "Luyện tập Tự luận",
  },
] as const;

export interface LanguageStudioShellProps {
  initialDecks?: readonly DeckSummaryDto[];
  fetchFn?: typeof fetch;
  apiBase?: string;
}

export function LanguageStudioShell({
  initialDecks = [],
  fetchFn,
  apiBase = "",
}: LanguageStudioShellProps) {
  const [decks, setDecks] = useState<readonly DeckSummaryDto[]>(initialDecks);

  useEffect(() => {
    if (initialDecks.length > 0) return;
    let active = true;
    void workspaceCall<{ items?: DeckSummaryDto[] }>({
      url: "/api/v1/flashcards/public-decks",
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    }).then((res) => {
      if (active && res.ok && Array.isArray(res.data?.items)) {
        setDecks(res.data.items);
      }
    });
    return () => {
      active = false;
    };
  }, [apiBase, fetchFn, initialDecks.length]);

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <H2EduHeader activeRoute="ngoai-ngu" userTier="FREE" showTierSwitcher={false} />

      <main className="mx-auto max-w-6xl space-y-6 px-4 py-7 sm:px-6">
        <section className="bento-card rounded-3xl p-6 sm:p-8">
          <span className="inline-flex rounded-full bg-teal-50 px-3 py-1 text-xs font-bold text-teal-800">
            H2Edu Languages • Tiếng Anh THPT · IELTS · TOEIC
          </span>
          <h1 className="mt-3 text-2xl font-extrabold tracking-tight text-slate-900 sm:text-3xl">
            Trung tâm Luyện Ngoại ngữ 4 Kỹ năng &amp; Từ vựng FSRS v5
          </h1>
          <p className="mt-2 max-w-2xl text-sm text-slate-600">
            Kết hợp kho từ vựng có phiên âm IPA, audio phát âm, bài đọc hiểu phân tầng CEFR và phòng thi Listening chuẩn hóa.
          </p>

          <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {SKILLS.map((skill) => (
              <Link
                key={skill.code}
                href={skill.href}
                className="group flex flex-col justify-between rounded-2xl border border-slate-200/90 bg-slate-50/60 p-4 transition hover:-translate-y-0.5 hover:border-indigo-300 hover:bg-white hover:shadow-sm"
              >
                <div>
                  <span className="inline-flex rounded-full bg-indigo-50 px-2.5 py-0.5 text-[11px] font-bold text-indigo-700">
                    {skill.badge}
                  </span>
                  <h2 className="mt-2.5 text-base font-bold text-slate-900 group-hover:text-indigo-700">
                    {skill.title}
                  </h2>
                  <p className="mt-1 text-xs leading-relaxed text-slate-600">{skill.desc}</p>
                </div>
                <span className="mt-4 text-xs font-bold text-teal-700">{skill.cta} →</span>
              </Link>
            ))}
          </div>
        </section>

        <section className="bento-card rounded-3xl p-6">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-extrabold text-slate-900">Bộ Từ vựng Ngoại ngữ Nổi bật</h2>
            <Link href="/flashcards" className="text-xs font-bold text-indigo-700 hover:underline">
              Vào chế độ Ôn thẻ FSRS →
            </Link>
          </div>
          {decks.length === 0 ? (
            <p className="mt-3 text-xs text-slate-500">
              Đang tải danh sách bộ thẻ từ vựng hoặc chưa có bộ thẻ công khai.
            </p>
          ) : (
            <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {decks.map((d) => (
                <Link
                  key={d.id}
                  href="/flashcards"
                  className="rounded-2xl border border-slate-200 bg-slate-50/70 p-4 transition hover:border-teal-300 hover:bg-white"
                >
                  <div className="text-[11px] font-bold text-teal-700">{d.card_count} từ vựng</div>
                  <div className="mt-1 text-sm font-bold text-slate-900">{d.title}</div>
                  {d.description && <p className="mt-1 text-xs text-slate-600">{d.description}</p>}
                </Link>
              ))}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}

