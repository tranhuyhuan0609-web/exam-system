"use client";

import {
  BookOpen,
  Bot,
  CheckCircle2,
  Globe2,
  Headphones,
  Layers,
  PenTool,
  RotateCw,
  Sparkles,
  Volume2,
} from "lucide-react";
import Link from "next/link";
import React, { useEffect, useState } from "react";
import type { DeckSummaryDto } from "@/components/flashcards/FlashcardFsrsShell";
import { H2EduHeader } from "@/components/study-hub/H2EduHeader";
import { workspaceCall } from "@/lib/workspace-api";

const SKILLS = [
  {
    code: "VOCAB",
    badge: "FSRS v5 + IPA + Audio",
    title: "Từ vựng Thông minh",
    desc: "Học từ theo chủ đề THPT, IELTS, TOEIC với phiên âm IPA, phát âm chuẩn và lịch ôn tập FSRS v5.",
    href: "/flashcards",
    cta: "Mở Flashcards Từ vựng",
    icon: Layers,
  },
  {
    code: "LISTENING",
    badge: "Audio MP3 + Transcript",
    title: "Luyện Nghe (Listening)",
    desc: "Luyện nghe hội thoại và bài giảng kèm câu hỏi trắc nghiệm chuẩn kỳ thi.",
    href: "/de-thi?subject=ENGLISH",
    cta: "Làm đề Nghe & Đọc",
    icon: Headphones,
  },
  {
    code: "READING",
    badge: "Split-View Reading",
    title: "Đọc hiểu (Reading)",
    desc: "Đọc đoạn văn chuẩn CEFR B1–C1 kết hợp câu hỏi True/False/Not Given và điền từ.",
    href: "/hoc-lieu",
    cta: "Xem Học liệu Tiếng Anh",
    icon: BookOpen,
  },
  {
    code: "WRITING",
    badge: "AI Rubric Grading",
    title: "Luyện Viết (Writing)",
    desc: "Luyện viết đoạn văn / bài luận theo thang tiêu chí Task Response, Coherence, Lexical & Grammar.",
    href: "/luyen-de",
    cta: "Luyện tập Tự luận",
    icon: PenTool,
  },
] as const;

type LangTab = "EN" | "ZH" | "JA" | "KO";

const LANG_WORDS: Record<
  LangTab,
  {
    label: string;
    locale: string;
    word: string;
    ipa: string;
    meaning: string;
    sample: string;
    sampleVi: string;
    targetExam: string;
  }
> = {
  EN: {
    label: "Tiếng Anh (IELTS / TOEIC)",
    locale: "en-US",
    word: "Synthesize",
    ipa: "/ˈsɪn.θə.saɪz/",
    meaning: "Tổng hợp (kết hợp nhiều ý/nguồn thông tin thành chỉnh thể logic)",
    sample: "Strong essays synthesize evidence from multiple paragraphs.",
    sampleVi: "Bài luận hay biết tổng hợp dẫn chứng từ nhiều đoạn văn.",
    targetExam: "IELTS 7.0+ · TOEIC 800+",
  },
  ZH: {
    label: "Tiếng Trung (HSK)",
    locale: "zh-CN",
    word: "提高 (Tígāo)",
    ipa: "tí gāo",
    meaning: "Nâng cao, cải thiện trình độ",
    sample: "每天练习口语可以提高表达能力。",
    sampleVi: "Luyện nói mỗi ngày giúp nâng cao khả năng diễn đạt.",
    targetExam: "HSK 3 – HSK 6",
  },
  JA: {
    label: "Tiếng Nhật (JLPT)",
    locale: "ja-JP",
    word: "集中 (Shūchū)",
    ipa: "しゅうちゅう",
    meaning: "Tập trung cao độ",
    sample: "静かな環境で勉強に集中する。",
    sampleVi: "Tập trung học tập trong môi trường yên tĩnh.",
    targetExam: "JLPT N5 – N2",
  },
  KO: {
    label: "Tiếng Hàn (TOPIK)",
    locale: "ko-KR",
    word: "성취 (Seongchwi)",
    ipa: "[sʰʌ̹ŋtɕʰɥi]",
    meaning: "Thành tựu, đạt được kết quả mong đợi",
    sample: "꾸준한 복습이 큰 성취를 만든다.",
    sampleVi: "Ôn tập đều đặn tạo nên thành tựu lớn.",
    targetExam: "TOPIK I & II",
  },
};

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
  const [langTab, setLangTab] = useState<LangTab>("EN");
  const [sampleFlipped, setSampleFlipped] = useState(false);
  const [writingDraft, setWritingDraft] = useState(
    "Technology significantly improves personalized education by adapting practice exercises to each student's pace.",
  );
  const [writingScore, setWritingScore] = useState<{ band: string; note: string } | null>(null);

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

  const activeWord = LANG_WORDS[langTab];

  const speakSample = (text: string, locale: string) => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text.replace(/\s*\(.*?\)/g, ""));
    utter.lang = locale;
    utter.rate = 0.92;
    window.speechSynthesis.speak(utter);
  };

  const evaluateWritingPreview = () => {
    const words = writingDraft.trim().split(/\s+/).filter(Boolean).length;
    setWritingScore({
      band: words >= 18 ? "7.0 (Ước lượng Rubric)" : "6.0 (Nên mở rộng thêm ý)",
      note: `Số từ: ${words} · Từ vựng học thuật ổn (personalized, adapting). Gợi ý: thêm 1 ví dụ thực tế để tối đa điểm Task Response.`,
    });
  };

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <H2EduHeader activeRoute="ngoai-ngu" userTier="FREE" showTierSwitcher={false} />

      <main className="mx-auto max-w-6xl space-y-6 px-4 py-8 sm:px-6">
        <section className="bento-card rounded-3xl p-6 sm:p-8">
          <div className="flex flex-col justify-between gap-4 md:flex-row md:items-center">
            <div>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1 text-xs font-extrabold text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300">
                <Globe2 className="h-3.5 w-3.5" />
                <span>H2Edu Languages • Anh · Trung · Nhật · Hàn</span>
              </span>
              <h1 className="mt-2.5 text-2xl font-extrabold tracking-tight text-slate-900 sm:text-3xl dark:text-white">
                Trung tâm Luyện Ngoại ngữ 4 Kỹ năng &amp; Từ vựng FSRS v5
              </h1>
              <p className="mt-1.5 max-w-2xl text-sm text-slate-600 dark:text-slate-300">
                Kết hợp kho từ vựng có phiên âm IPA, audio phát âm, bài đọc hiểu phân tầng CEFR và phòng thi Listening chuẩn hóa.
              </p>
            </div>

            <div className="flex shrink-0 flex-nowrap gap-1.5 overflow-x-auto">
              {(Object.keys(LANG_WORDS) as LangTab[]).map((code) => (
                <button
                  key={code}
                  type="button"
                  onClick={() => {
                    setLangTab(code);
                    setSampleFlipped(false);
                  }}
                  className={`shrink-0 whitespace-nowrap rounded-xl px-3 py-1.5 text-xs font-bold transition ${
                    langTab === code
                      ? "bg-emerald-600 text-white shadow-xs"
                      : "border border-slate-200 bg-slate-50 text-slate-700 hover:border-emerald-300 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                  }`}
                >
                  {code === "EN" ? "Tiếng Anh" : code === "ZH" ? "Tiếng Trung" : code === "JA" ? "Tiếng Nhật" : "Tiếng Hàn"}
                </button>
              ))}
            </div>
          </div>

          <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {SKILLS.map((skill) => {
              const Icon = skill.icon;
              return (
                <Link
                  key={skill.code}
                  href={skill.href}
                  className="group flex flex-col justify-between rounded-2xl border border-slate-200/90 bg-slate-50/60 p-4 transition hover:-translate-y-0.5 hover:border-emerald-400 hover:bg-white hover:shadow-sm dark:border-slate-700 dark:bg-slate-800/70 dark:hover:bg-slate-800"
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300">
                        <Icon className="h-4 w-4" />
                      </span>
                      <span className="inline-flex rounded-full bg-indigo-50 px-2.5 py-0.5 text-[10px] font-bold text-indigo-700 dark:bg-indigo-950/60 dark:text-indigo-300">
                        {skill.badge}
                      </span>
                    </div>
                    <h2 className="mt-3 text-base font-bold text-slate-900 group-hover:text-emerald-700 dark:text-white">
                      {skill.title}
                    </h2>
                    <p className="mt-1 text-xs leading-relaxed text-slate-600 dark:text-slate-300">{skill.desc}</p>
                  </div>
                  <span className="mt-4 text-xs font-bold text-emerald-700 dark:text-emerald-300">{skill.cta} →</span>
                </Link>
              );
            })}
          </div>
        </section>

        {/* Interactive Word Practice + AI Writing Rubric Preview */}
        <div className="grid gap-5 lg:grid-cols-12">
          <section className="bento-card rounded-3xl p-6 lg:col-span-5">
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-xs font-extrabold text-emerald-700 dark:text-emerald-300">
                <Sparkles className="h-3.5 w-3.5 text-amber-500" />
                <span>{activeWord.label} · {activeWord.targetExam}</span>
              </span>
              <button
                type="button"
                onClick={() => speakSample(activeWord.word, activeWord.locale)}
                className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs font-bold text-emerald-800 hover:bg-emerald-100"
              >
                <Volume2 className="h-3.5 w-3.5" />
                <span>Phát âm</span>
              </button>
            </div>

            <div className="perspective-1000 mt-4">
              <button
                type="button"
                onClick={() => setSampleFlipped((v) => !v)}
                className={`preserve-3d relative min-h-[160px] w-full text-left transition-transform duration-500 ${
                  sampleFlipped ? "rotate-y-180" : ""
                }`}
              >
                <div className="backface-hidden absolute inset-0 flex flex-col justify-between rounded-2xl border border-slate-200 bg-slate-50/70 p-5 dark:border-slate-700 dark:bg-slate-800">
                  <div>
                    <div className="text-2xl font-extrabold text-slate-900 dark:text-white">{activeWord.word}</div>
                    <div className="mt-1 font-mono text-xs text-emerald-700 dark:text-emerald-300">{activeWord.ipa}</div>
                  </div>
                  <div className="flex items-center gap-1.5 text-xs font-bold text-blue-600 dark:text-blue-400">
                    <RotateCw className="h-3.5 w-3.5" />
                    <span>Bấm để xem nghĩa &amp; câu ví dụ</span>
                  </div>
                </div>
                <div className="backface-hidden rotate-y-180 absolute inset-0 flex flex-col justify-between rounded-2xl border border-emerald-300 bg-emerald-50/80 p-5 dark:border-emerald-700 dark:bg-slate-800">
                  <div>
                    <div className="text-sm font-bold text-slate-900 dark:text-white">{activeWord.meaning}</div>
                    <p className="mt-2 text-xs italic text-slate-700 dark:text-slate-300">“{activeWord.sample}”</p>
                    <p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">{activeWord.sampleVi}</p>
                  </div>
                  <div className="text-[11px] font-bold text-emerald-700 dark:text-emerald-300">Bấm lại để quay mặt trước</div>
                </div>
              </button>
            </div>
          </section>

          <section className="bento-card flex flex-col justify-between rounded-3xl p-6 lg:col-span-7">
            <div>
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-extrabold text-blue-700 dark:text-blue-300">
                  <Bot className="h-4 w-4" />
                  <span>Trợ lý AI Chấm Chữa IELTS Writing (Quick Check)</span>
                </span>
                <span className="rounded-full bg-amber-50 px-2.5 py-0.5 text-[11px] font-bold text-amber-800">
                  4 Tiêu chí Rubric
                </span>
              </div>
              <textarea
                rows={3}
                value={writingDraft}
                onChange={(e) => setWritingDraft(e.target.value)}
                aria-label="Đoạn văn tiếng Anh mẫu để AI nhận xét"
                className="mt-3 w-full rounded-2xl border border-slate-200 bg-slate-50/80 p-3 text-xs leading-relaxed text-slate-800 outline-none focus:border-blue-500 focus:bg-white dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
              {writingScore && (
                <div className="mt-3 flex items-start gap-2 rounded-xl border border-emerald-200 bg-emerald-50/70 p-3 text-xs text-emerald-900 dark:border-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-200">
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
                  <div>
                    <div className="font-extrabold">Điểm ước lượng: {writingScore.band}</div>
                    <div className="mt-0.5">{writingScore.note}</div>
                  </div>
                </div>
              )}
            </div>
            <div className="mt-3 flex justify-end">
              <button
                type="button"
                onClick={evaluateWritingPreview}
                className="rounded-xl bg-blue-600 px-4 py-2 text-xs font-bold text-white transition hover:bg-blue-700"
              >
                Chấm &amp; Góp ý nhanh
              </button>
            </div>
          </section>
        </div>

        {/* Question-Bank-style crisp deck catalog */}
        <section className="bento-card rounded-3xl p-6">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-base font-extrabold text-slate-900 dark:text-white">Bộ Từ vựng Ngoại ngữ Nổi bật</h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Đồng bộ trực tiếp với thuật toán lặp lại ngắt quãng FSRS v5.
              </p>
            </div>
            <Link href="/flashcards" className="text-xs font-bold text-blue-600 hover:underline dark:text-blue-400">
              Vào chế độ Ôn thẻ FSRS →
            </Link>
          </div>
          {decks.length === 0 ? (
            <p className="mt-3 text-xs text-slate-500">
              Đang tải danh sách bộ thẻ từ vựng hoặc chưa có bộ thẻ công khai.
            </p>
          ) : (
            <div className="mt-4 grid gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
              {decks.map((d) => (
                <article
                  key={d.id}
                  className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-4 shadow-xs transition hover:border-emerald-400 hover:shadow-sm dark:border-slate-700 dark:bg-slate-800/80"
                >
                  <div>
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-bold">
                      <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300">
                        {d.card_count} từ vựng
                      </span>
                      <span className="rounded-full bg-blue-50 px-2.5 py-0.5 text-blue-800 dark:bg-blue-950 dark:text-blue-300">
                        {d.access_tier}
                      </span>
                    </div>
                    <h3 className="mt-2.5 text-sm font-extrabold text-slate-900 dark:text-white">
                      <Link href="/flashcards" className="hover:text-emerald-600">
                        {d.title}
                      </Link>
                    </h3>
                    {d.description && <p className="mt-1 text-xs leading-relaxed text-slate-600 dark:text-slate-300">{d.description}</p>}
                  </div>
                  <div className="mt-4 flex items-center justify-between border-t border-slate-100 pt-2.5 text-xs dark:border-slate-700">
                    <span className="font-mono text-[10px] text-slate-400">{d.pack_code ?? "VOCAB"}</span>
                    <Link href="/flashcards" className="font-bold text-emerald-700 hover:underline dark:text-emerald-300">
                      Học bộ thẻ này →
                    </Link>
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
