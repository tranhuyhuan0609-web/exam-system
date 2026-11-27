"use client";

import { RotateCw, Sparkles, Volume2 } from "lucide-react";
import Link from "next/link";
import React, { useCallback, useEffect, useState } from "react";
import { H2EduHeader } from "@/components/study-hub/H2EduHeader";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import { WorkspaceApiAlert } from "@/components/workspace/WorkspaceApiAlert";
import { hasAuthToken } from "@/lib/auth-client";
import { workspaceCall } from "@/lib/workspace-api";

export interface FlashcardItemDto {
  id: string;
  deck_id: string;
  front_md: string;
  back_md: string;
  headword?: string | null;
  part_of_speech?: string | null;
  cefr_level?: string | null;
  audio_asset_id?: string | null;
  lexical?: Record<string, string>;
}

export interface DueCardDto {
  schedule_id: string;
  card: FlashcardItemDto;
  deck_title: string;
  reps: number;
  lapses: number;
  due_at: string;
  is_new: boolean;
}

export interface DeckSummaryDto {
  id: string;
  title: string;
  description?: string | null;
  visibility_scope: string;
  access_tier: string;
  pack_code?: string | null;
  card_count: number;
  due_count: number;
}

export interface FlashcardFsrsShellProps {
  initialDueCards?: readonly DueCardDto[];
  initialPublicDecks?: readonly DeckSummaryDto[];
  fetchFn?: typeof fetch;
  apiBase?: string;
}

const RATING_BUTTONS = [
  { rating: 1, keyHint: "1", label: "Quên", sub: "Ôn lại ngay", style: "border-rose-200 bg-rose-50 text-rose-800 hover:bg-rose-100" },
  { rating: 2, keyHint: "2", label: "Khó", sub: "Nhắc sớm", style: "border-amber-200 bg-amber-50 text-amber-900 hover:bg-amber-100" },
  { rating: 3, keyHint: "3", label: "Tốt", sub: "Đúng nhịp FSRS", style: "border-teal-200 bg-teal-50 text-teal-900 hover:bg-teal-100" },
  { rating: 4, keyHint: "4", label: "Dễ", sub: "Giãn lịch dài", style: "border-indigo-200 bg-indigo-50 text-indigo-800 hover:bg-indigo-100" },
] as const;

export function FlashcardFsrsShell({
  initialDueCards = [],
  initialPublicDecks = [],
  fetchFn,
  apiBase = "",
}: FlashcardFsrsShellProps) {
  const [dueCards, setDueCards] = useState<readonly DueCardDto[]>(initialDueCards);
  const [publicDecks, setPublicDecks] = useState<readonly DeckSummaryDto[]>(initialPublicDecks);
  const [flipped, setFlipped] = useState(false);
  const [reviewedCount, setReviewedCount] = useState(0);
  const [submittingRating, setSubmittingRating] = useState(false);
  const [loading, setLoading] = useState(initialDueCards.length === 0 && initialPublicDecks.length === 0);
  const [notice, setNotice] = useState<string | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);

  const hydrate = useCallback(async () => {
    setLoading(true);
    setApiError(null);
    const publicRes = await workspaceCall<{ items?: DeckSummaryDto[] }>({
      url: "/api/v1/flashcards/public-decks",
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    if (publicRes.ok && Array.isArray(publicRes.data?.items)) {
      setPublicDecks(publicRes.data.items);
    }

    if (hasAuthToken() || fetchFn) {
      const dueRes = await workspaceCall<{ items?: DueCardDto[] }>({
        url: "/api/v1/flashcards/due-today",
        method: "GET",
        fetchFn,
        apiBase,
        redirectOn401: false,
      });
      if (dueRes.ok && Array.isArray(dueRes.data?.items)) {
        setDueCards(dueRes.data.items);
      } else if (!dueRes.ok && dueRes.status !== 401) {
        setApiError(dueRes.error);
      }
    }
    setLoading(false);
  }, [apiBase, fetchFn]);

  useEffect(() => {
    if (initialDueCards.length > 0 || initialPublicDecks.length > 0) return;
    void hydrate();
  }, [hydrate, initialDueCards.length, initialPublicDecks.length]);

  const currentDue = dueCards[0] ?? null;

  const speakWord = (text: string) => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = "en-US";
    utter.rate = 0.92;
    window.speechSynthesis.speak(utter);
  };

  const handleReview = useCallback(
    async (rating: 1 | 2 | 3 | 4) => {
      if (!currentDue || submittingRating) return;
      setSubmittingRating(true);
      setApiError(null);
      const res = await workspaceCall<{ next_review_date?: string }>({
        url: `/api/v1/flashcards/${encodeURIComponent(currentDue.card.id)}/review`,
        method: "POST",
        json: { rating },
        fetchFn,
        apiBase,
        redirectOn401: false,
      });
      setSubmittingRating(false);
      if (!res.ok) {
        setApiError(res.error);
        return;
      }
      setReviewedCount((c) => c + 1);
      setFlipped(false);
      setDueCards((prev) => prev.slice(1));
      setNotice(
        res.data?.next_review_date
          ? `Đã lưu đánh giá FSRS v5 • Lịch ôn tiếp theo: ${res.data.next_review_date}`
          : "Đã ghi nhận lượt ôn tập FSRS v5.",
      );
    },
    [apiBase, currentDue, fetchFn, submittingRating],
  );

  const handleSubscribe = async (deckId: string) => {
    setApiError(null);
    const res = await workspaceCall<{ deck?: DeckSummaryDto }>({
      url: `/api/v1/flashcards/public-decks/${encodeURIComponent(deckId)}/subscribe`,
      method: "POST",
      fetchFn,
      apiBase,
      redirectOn401: false,
    });
    if (!res.ok) {
      setApiError(res.error);
      return;
    }
    setNotice("Đã thêm bộ thẻ vào lịch ôn FSRS hôm nay của bạn.");
    await hydrate();
  };

  useEffect(() => {
    if (typeof window === "undefined" || !currentDue) return;
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target?.tagName === "INPUT" || target?.tagName === "TEXTAREA") return;
      if (e.code === "Space") {
        e.preventDefault();
        setFlipped((v) => !v);
      } else if (flipped && (e.key === "1" || e.key === "2" || e.key === "3" || e.key === "4")) {
        e.preventDefault();
        void handleReview(Number(e.key) as 1 | 2 | 3 | 4);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [currentDue, flipped, handleReview]);

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <H2EduHeader activeRoute="flashcards" userTier="FREE" showTierSwitcher={false} />

      <main className="mx-auto max-w-5xl space-y-6 px-4 py-7 sm:px-6">
        <div className="bento-card flex flex-wrap items-center justify-between gap-4 rounded-2xl p-5">
          <div>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-bold text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300">
              <Sparkles className="h-3.5 w-3.5 text-amber-500" />
              <span>FSRS v5 • Ghi nhớ Ngắt quãng</span>
            </span>
            <h1 className="mt-1.5 text-2xl font-extrabold tracking-tight text-slate-900 dark:text-white">
              Flashcards Công thức &amp; Từ vựng Thông minh
            </h1>
            <p className="mt-1 text-xs text-slate-600">
              Phím tắt: <kbd className="rounded border bg-slate-100 px-1.5 py-0.5 font-mono">Space</kbd> lật thẻ ·{" "}
              <kbd className="rounded border bg-slate-100 px-1.5 py-0.5 font-mono">1–4</kbd> chấm mức độ nhớ.
            </p>
          </div>
          <div className="flex items-center gap-3">
            <div className="rounded-xl border border-teal-200 bg-teal-50 px-3.5 py-2 text-center">
              <div className="text-lg font-extrabold tabular-nums text-teal-800">{dueCards.length}</div>
              <div className="text-[11px] font-semibold text-teal-700">Cần ôn hôm nay</div>
            </div>
            <div className="rounded-xl border border-indigo-200 bg-indigo-50 px-3.5 py-2 text-center">
              <div className="text-lg font-extrabold tabular-nums text-indigo-800">{reviewedCount}</div>
              <div className="text-[11px] font-semibold text-indigo-700">Đã ôn phiên này</div>
            </div>
          </div>
        </div>

        {apiError && <WorkspaceApiAlert message={apiError} />}
        {notice && (
          <div className="rounded-xl border border-teal-200 bg-teal-50 px-4 py-2.5 text-xs font-semibold text-teal-900">
            {notice}
          </div>
        )}

        {loading ? (
          <div className="bento-card rounded-2xl p-10 text-center text-sm text-slate-500">
            Đang tải hàng đợi ôn tập FSRS v5...
          </div>
        ) : currentDue ? (
          <section className="bento-card rounded-3xl p-6 sm:p-8" data-testid="fsrs-active-card">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-bold text-slate-700">
                  {currentDue.deck_title}
                </span>
                {currentDue.card.cefr_level && (
                  <span className="rounded-full bg-indigo-100 px-2 py-0.5 font-bold text-indigo-800">
                    {currentDue.card.cefr_level}
                  </span>
                )}
                {currentDue.card.part_of_speech && (
                  <span className="rounded-full bg-teal-50 px-2 py-0.5 font-semibold text-teal-800">
                    {currentDue.card.part_of_speech}
                  </span>
                )}
              </div>
              {currentDue.card.headword && (
                <button
                  type="button"
                  onClick={() => speakWord(currentDue.card.headword!)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-bold text-emerald-800 transition hover:bg-emerald-100"
                >
                  <Volume2 className="h-3.5 w-3.5" />
                  <span>Nghe phát âm</span>
                </button>
              )}
            </div>

            <div className="mt-6 min-h-[180px] rounded-2xl border border-slate-200/90 bg-slate-50/70 p-6">
              <div className="text-center">
                {currentDue.card.headword && (
                  <div className="text-2xl font-extrabold text-slate-900">{currentDue.card.headword}</div>
                )}
                {currentDue.card.lexical?.phonetic_ipa && (
                  <div className="mt-1 font-mono text-sm text-indigo-700">
                    {currentDue.card.lexical.phonetic_ipa}
                  </div>
                )}
                <div className="mt-3 text-base text-slate-900">
                  <QuestionContent text={currentDue.card.front_md} kind="stem" />
                </div>
              </div>

              {flipped && (
                <div
                  data-testid="fsrs-card-back"
                  className="mt-6 border-t border-slate-200 pt-5 text-sm text-slate-800"
                >
                  <QuestionContent text={currentDue.card.back_md} kind="explanation" />
                  {currentDue.card.lexical?.example_sentence && (
                    <div className="mt-3 rounded-xl border border-indigo-100 bg-white p-3 text-xs">
                      <div className="font-semibold text-slate-900">
                        {currentDue.card.lexical.example_sentence}
                      </div>
                      {currentDue.card.lexical.example_translation && (
                        <div className="mt-1 text-slate-600">
                          {currentDue.card.lexical.example_translation}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="mt-5">
              {!flipped ? (
                <button
                  type="button"
                  data-testid="fsrs-flip-btn"
                  onClick={() => setFlipped(true)}
                  className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-blue-600 py-3 text-sm font-bold text-white shadow-xs transition hover:bg-blue-700"
                >
                  <RotateCw className="h-4 w-4" />
                  <span>Lật xem đáp án / nghĩa (Space)</span>
                </button>
              ) : (
                <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                  {RATING_BUTTONS.map((btn) => (
                    <button
                      key={btn.rating}
                      type="button"
                      disabled={submittingRating}
                      data-testid={`fsrs-rate-${btn.rating}`}
                      onClick={() => void handleReview(btn.rating)}
                      className={`rounded-xl border px-3 py-2.5 text-left transition ${btn.style}`}
                    >
                      <div className="flex items-center justify-between text-xs font-extrabold">
                        <span>{btn.label}</span>
                        <span className="rounded bg-white/70 px-1.5 py-0.5 font-mono text-[10px]">
                          {btn.keyHint}
                        </span>
                      </div>
                      <div className="mt-0.5 text-[11px] opacity-85">{btn.sub}</div>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </section>
        ) : (
          <section className="bento-card rounded-2xl p-6 text-center">
            <h2 className="text-lg font-bold text-slate-900">
              {hasAuthToken()
                ? "Bạn đã hoàn thành hết thẻ đến hạn hôm nay!"
                : "Đăng nhập để lưu tiến độ ghi nhớ FSRS v5"}
            </h2>
            <p className="mt-1 text-xs text-slate-600">
              Chọn thêm bộ thẻ từ vựng / công thức công khai bên dưới để thêm vào lịch ôn tập hàng ngày.
            </p>
            {!hasAuthToken() && (
              <Link
                href="/dang-nhap?next=/flashcards"
                className="mt-3 inline-flex rounded-xl bg-indigo-600 px-4 py-2 text-xs font-bold text-white hover:bg-indigo-700"
              >
                Đăng nhập ngay
              </Link>
            )}
          </section>
        )}

        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-extrabold text-slate-900">Kho Bộ Thẻ Công Khai (Từ vựng &amp; Công thức)</h2>
            <Link href="/ngoai-ngu" className="text-xs font-bold text-indigo-700 hover:underline">
              Mở cổng Ngoại ngữ →
            </Link>
          </div>
          {publicDecks.length === 0 ? (
            <div className="bento-card rounded-2xl p-5 text-xs text-slate-500">
              Chưa có bộ thẻ công khai nào được xuất bản.
            </div>
          ) : (
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {publicDecks.map((deck) => (
                <article key={deck.id} className="bento-card flex flex-col justify-between rounded-2xl p-4">
                  <div>
                    <div className="flex items-center justify-between gap-2 text-[11px] font-bold">
                      <span className="rounded-full bg-teal-50 px-2 py-0.5 text-teal-800">
                        {deck.card_count} thẻ
                      </span>
                      <span className="rounded-full bg-slate-100 px-2 py-0.5 text-slate-600">
                        {deck.access_tier}
                      </span>
                    </div>
                    <h3 className="mt-2 text-sm font-bold text-slate-900">{deck.title}</h3>
                    {deck.description && <p className="mt-1 text-xs text-slate-600">{deck.description}</p>}
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleSubscribe(deck.id)}
                    className="mt-4 w-full rounded-xl border border-indigo-200 bg-indigo-50 py-2 text-xs font-bold text-indigo-800 transition hover:bg-indigo-100"
                  >
                    + Thêm vào lịch ôn FSRS
                  </button>
                </article>
              ))}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}

