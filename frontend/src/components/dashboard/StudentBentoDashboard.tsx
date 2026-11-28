"use client";

import {
  ArrowRight,
  BookOpen,
  CalendarClock,
  ClipboardList,
  FileText,
  Flame,
  Layers,
  LogIn,
  NotebookPen,
  PenLine,
  Sparkles,
  Target,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useEffect, useState } from "react";
import { SiteFooter } from "@/components/site/SiteFooter";
import { SiteHeader } from "@/components/site/SiteHeader";
import { getAuthSession, hasAuthToken } from "@/lib/auth-client";
import { workspaceCall } from "@/lib/workspace-api";

export interface StudentBentoDashboardProps {
  fetchFn?: typeof fetch;
  apiBase?: string;
}

interface PublishedPaperItem {
  id: string;
  slug?: string | null;
  title: string;
  subject_code?: string | null;
  question_count?: number | null;
  duration_seconds?: number | null;
}

interface DashboardSummary {
  recent_lessons?: { content_item_id: string; title: string; completion_pct: string }[];
  upcoming_assignments?: { assignment_id: string; title: string; due_at: string; attempts_used: number; max_attempts: number }[];
  chapter_mastery?: { chapter_code: string; chapter_name: string; mastery_estimate: string }[];
  open_error_notes_count?: number;
}

const SUBJECT_LABEL: Record<string, string> = {
  MATH: "Toán",
  PHYSICS: "Vật lí",
  CHEMISTRY: "Hóa học",
  BIOLOGY: "Sinh học",
  ENGLISH: "Tiếng Anh",
};

const QUICK_ACTIONS = [
  { href: "/luyen-de", label: "Tự tạo đề luyện", icon: PenLine, tone: "bg-blue-50 text-blue-600 dark:bg-blue-500/10 dark:text-blue-300" },
  { href: "/de-thi", label: "Làm đề thi thử", icon: FileText, tone: "bg-indigo-50 text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-300" },
  { href: "/hoc-lieu", label: "Học bài theo SGK", icon: BookOpen, tone: "bg-emerald-50 text-emerald-600 dark:bg-emerald-500/10 dark:text-emerald-300" },
  { href: "/cau-hoi", label: "Ngân hàng câu hỏi", icon: Layers, tone: "bg-amber-50 text-amber-600 dark:bg-amber-400/10 dark:text-amber-300" },
] as const;

function firstName(name: string | null | undefined): string | null {
  const parts = (name ?? "").replace(/\(.*?\)/g, "").trim().split(/\s+/).filter(Boolean);
  return parts.length ? parts[parts.length - 1]! : null;
}

function dueLabel(iso: string): string {
  const due = new Date(iso);
  if (Number.isNaN(due.getTime())) return "";
  const days = Math.ceil((due.getTime() - Date.now()) / 86_400_000);
  if (days < 0) return "Đã quá hạn";
  if (days === 0) return "Hạn hôm nay";
  if (days === 1) return "Hạn ngày mai";
  return `Còn ${days} ngày`;
}

/** Lesson progress and chapter mastery both come as ratios 0..1. */
function pct(value: string | number | null | undefined): number {
  const n = Number(value);
  if (!Number.isFinite(n)) return 0;
  return Math.max(0, Math.min(100, Math.round(n * 100)));
}

/** The learner's home after sign-in: what to do today, from their real data only (no sample numbers). */
export function StudentBentoDashboard({ fetchFn, apiBase = "" }: StudentBentoDashboardProps) {
  const [dueCount, setDueCount] = useState(0);
  const [errorCount, setErrorCount] = useState(0);
  const [streak, setStreak] = useState(0);
  const [summary, setSummary] = useState<DashboardSummary>({});
  const [papers, setPapers] = useState<readonly PublishedPaperItem[]>([]);
  const [papersLoaded, setPapersLoaded] = useState(false);
  const [loggedIn, setLoggedIn] = useState(false);
  const [name, setName] = useState<string | null>(null);
  const [starting, setStarting] = useState<string | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  const router = useRouter();

  // an assignment opens its paper: find the paper behind it, start a sitting tied to the assignment, enter the room
  const startAssignment = async (assignmentId: string) => {
    setStarting(assignmentId);
    setStartError(null);
    const list = await workspaceCall<{ id: string; assessment_id: string | null }[]>({
      url: "/api/v1/assignments",
      method: "GET",
      fetchFn,
      apiBase,
    });
    const assessmentId = list.ok ? list.data?.find((a) => a.id === assignmentId)?.assessment_id : null;
    if (!assessmentId) {
      setStarting(null);
      setStartError(list.ok ? "Không tìm thấy đề của bài được giao." : list.error);
      return;
    }
    const started = await workspaceCall<{ attempt_id?: string }>({
      url: "/api/v1/exam-sessions/start",
      method: "POST",
      json: { assessment_id: assessmentId, assignment_id: assignmentId },
      fetchFn,
      apiBase,
    });
    setStarting(null);
    if (!started.ok || !started.data?.attempt_id) {
      setStartError(started.ok ? "Máy chủ không mở được phòng thi." : started.error);
      return;
    }
    router.push(`/phong-thi/${encodeURIComponent(started.data.attempt_id)}`);
  };

  useEffect(() => {
    const session = getAuthSession();
    setLoggedIn(hasAuthToken());
    setName(firstName(session?.displayName));
    let active = true;
    const call = { method: "GET" as const, fetchFn, apiBase, redirectOn401: false };

    void workspaceCall<{ items?: PublishedPaperItem[] }>({ url: "/api/v1/assessments/published?limit=4", ...call }).then(
      (res) => {
        if (!active) return;
        if (res.ok && Array.isArray(res.data?.items)) setPapers(res.data.items.slice(0, 4));
        setPapersLoaded(true);
      },
    );

    if (hasAuthToken() || fetchFn) {
      void workspaceCall<{ due_count?: number }>({ url: "/api/v1/flashcards/due-today", ...call }).then((res) => {
        if (active && res.ok && typeof res.data?.due_count === "number") setDueCount(res.data.due_count);
      });
      void workspaceCall<{ streak_days?: number; summary_json?: DashboardSummary }>({
        url: "/api/v1/learners/me/dashboard",
        ...call,
      }).then((res) => {
        if (!active || !res.ok || !res.data) return;
        setStreak(res.data.streak_days ?? 0);
        setSummary(res.data.summary_json ?? {});
        // the open error notes, counted by the same projection as the rest of the page
        setErrorCount(res.data.summary_json?.open_error_notes_count ?? 0);
      });
    }

    return () => {
      active = false;
    };
  }, [apiBase, fetchFn]);

  const assignments = summary.upcoming_assignments ?? [];
  const lessons = summary.recent_lessons ?? [];
  const mastery = summary.chapter_mastery ?? [];

  const kpis = [
    {
      label: "Chuỗi ngày học",
      value: streak,
      unit: "ngày",
      icon: Flame,
      tone: "text-orange-500",
      href: "/lo-trinh",
      hint: streak > 0 ? "Giữ chuỗi bằng 1 bài hôm nay" : "Học 1 bài hôm nay để bắt đầu",
    },
    {
      label: "Thẻ cần ôn hôm nay",
      value: dueCount,
      unit: "thẻ",
      icon: Sparkles,
      tone: "text-teal-500",
      href: "/flashcards",
      hint: dueCount > 0 ? "Ôn ngay để nhớ lâu" : "Không có thẻ đến hạn",
    },
    {
      label: "Câu sai cần sửa",
      value: errorCount,
      unit: "câu",
      icon: NotebookPen,
      tone: "text-rose-500",
      href: "/so-tay-cau-sai",
      hint: errorCount > 0 ? "Làm lại để đóng lỗ hổng" : "Sổ câu sai đang sạch",
    },
    {
      label: "Bài được giao",
      value: assignments.length,
      unit: "bài",
      icon: ClipboardList,
      tone: "text-blue-500",
      href: "#bai-duoc-giao",
      hint: assignments.length > 0 ? "Xem hạn nộp bên dưới" : "Thầy cô chưa giao bài",
    },
  ];

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)]">
      <SiteHeader active="tong-quan" />

      <main className="container-x space-y-6 py-6 sm:py-8" data-testid="student-dashboard">
        {!loggedIn && (
          <div className="card flex flex-wrap items-center justify-between gap-3 border-blue-200 p-4 dark:border-blue-500/30">
            <p className="text-sm">
              <b>Đăng nhập</b> để lưu tiến độ, chuỗi ngày học và câu sai của bạn.
            </p>
            <Link href="/dang-nhap?next=/tong-quan" className="btn btn-primary btn-sm">
              <LogIn className="h-4 w-4" />
              Đăng nhập
            </Link>
          </div>
        )}

        <section className="card relative overflow-hidden p-6 sm:p-8">
          <div className="grid-dots pointer-events-none absolute inset-0 opacity-30" aria-hidden />
          <div className="relative flex flex-col justify-between gap-6 lg:flex-row lg:items-center">
            <div>
              <p className="text-xs font-extrabold uppercase tracking-[0.14em] text-blue-600 dark:text-blue-400">
                Góc học tập của bạn
              </p>
              <h1 className="h-page mt-2">{name ? `Chào ${name}, hôm nay học gì nhỉ?` : "Hôm nay học gì nhỉ?"}</h1>
              <p className="muted mt-1 text-sm">Chọn một việc bên dưới, mỗi ngày một chút là đủ.</p>
            </div>
            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4 lg:w-[560px]">
              {QUICK_ACTIONS.map((a) => {
                const Icon = a.icon;
                return (
                  <Link key={a.href} href={a.href} className="card card-hover group flex flex-col items-center gap-2 p-4 text-center">
                    <span className={`flex h-11 w-11 items-center justify-center rounded-xl ${a.tone}`}>
                      <Icon className="h-5 w-5" />
                    </span>
                    <span className="text-xs font-extrabold group-hover:text-blue-600 dark:group-hover:text-blue-400">{a.label}</span>
                  </Link>
                );
              })}
            </div>
          </div>
        </section>

        <section aria-label="Chỉ số hôm nay" className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          {kpis.map((k) => {
            const Icon = k.icon;
            return (
              <Link key={k.label} href={k.href} className="card card-hover p-5">
                <div className="flex items-center justify-between">
                  <span className="muted text-xs font-bold">{k.label}</span>
                  <Icon className={`h-5 w-5 ${k.tone}`} />
                </div>
                <p className="mt-2 text-3xl font-extrabold tabular-nums">
                  {k.value}
                  <span className="muted ml-1 text-sm font-semibold">{k.unit}</span>
                </p>
                <p className="muted mt-1 text-xs">{k.hint}</p>
              </Link>
            );
          })}
        </section>

        <div className="grid gap-6 lg:grid-cols-2">
          <section id="bai-duoc-giao" className="card scroll-mt-32 p-5 sm:p-6" aria-label="Bài được giao">
            <div className="flex items-center justify-between">
              <h2 className="flex items-center gap-2 text-base font-extrabold">
                <CalendarClock className="h-5 w-5 text-blue-500" />
                Bài thầy cô giao
              </h2>
            </div>
            {startError && (
              <p role="alert" className="mt-3 rounded-xl bg-rose-50 px-3 py-2 text-xs font-semibold text-rose-700 dark:bg-rose-500/10 dark:text-rose-300">
                {startError}
              </p>
            )}
            {assignments.length === 0 ? (
              <div className="mt-4 rounded-2xl border border-dashed border-slate-200 p-5 text-center text-sm dark:border-slate-700">
                <p className="font-semibold">Chưa có bài nào được giao.</p>
                <p className="muted mt-1 text-xs">Khi thầy cô giao bài cho lớp, bài sẽ hiện ở đây kèm hạn nộp.</p>
              </div>
            ) : (
              <ul className="mt-4 divide-y divide-slate-100 dark:divide-slate-800">
                {assignments.slice(0, 5).map((a) => (
                  <li key={a.assignment_id} className="flex items-center justify-between gap-3 py-3">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-bold">{a.title}</p>
                      <p className="muted text-xs">
                        {dueLabel(a.due_at)} · đã làm {a.attempts_used}/{a.max_attempts} lượt
                      </p>
                    </div>
                    <button
                      type="button"
                      disabled={starting !== null || a.attempts_used >= a.max_attempts}
                      onClick={() => void startAssignment(a.assignment_id)}
                      className="btn btn-primary btn-sm shrink-0 disabled:opacity-50"
                    >
                      {starting === a.assignment_id ? "Đang mở…" : a.attempts_used >= a.max_attempts ? "Hết lượt" : "Làm bài"}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="card p-5 sm:p-6" aria-label="Tiếp tục học">
            <h2 className="flex items-center gap-2 text-base font-extrabold">
              <BookOpen className="h-5 w-5 text-emerald-500" />
              Tiếp tục học
            </h2>
            {lessons.length === 0 ? (
              <div className="mt-4 rounded-2xl border border-dashed border-slate-200 p-5 text-center text-sm dark:border-slate-700">
                <p className="font-semibold">Bạn chưa mở bài học nào.</p>
                <p className="muted mt-1 text-xs">Chọn môn và lớp để bắt đầu với lý thuyết, ví dụ và bài tập theo dạng.</p>
                <Link href="/hoc-lieu" className="btn btn-soft btn-sm mt-3">
                  Chọn bài học
                </Link>
              </div>
            ) : (
              <ul className="mt-4 space-y-3">
                {lessons.slice(0, 4).map((l) => {
                  const p = pct(l.completion_pct);
                  return (
                    <li key={l.content_item_id}>
                      <div className="flex items-center justify-between gap-3 text-sm">
                        <span className="truncate font-bold">{l.title}</span>
                        <span className="muted shrink-0 text-xs font-semibold">{p}%</span>
                      </div>
                      <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                        <div className="h-full rounded-full bg-emerald-500" style={{ width: `${p}%` }} />
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        </div>

        <div className="grid gap-6 lg:grid-cols-12">
          <section className="card p-5 sm:p-6 lg:col-span-5" aria-label="Mức thành thạo theo chương">
            <h2 className="flex items-center gap-2 text-base font-extrabold">
              <Target className="h-5 w-5 text-indigo-500" />
              Mức thành thạo theo chương
            </h2>
            {mastery.length === 0 ? (
              <div className="mt-4 rounded-2xl border border-dashed border-slate-200 p-5 text-center text-sm dark:border-slate-700">
                <p className="font-semibold">Chưa đủ bài làm để đánh giá.</p>
                <p className="muted mt-1 text-xs">Làm vài đề luyện, hệ thống sẽ cho biết chương nào bạn vững, chương nào cần ôn.</p>
                <Link href="/luyen-de" className="btn btn-soft btn-sm mt-3">
                  Làm đề luyện đầu tiên
                </Link>
              </div>
            ) : (
              <ul className="mt-4 space-y-3" data-testid="dashboard-mastery">
                {mastery.slice(0, 6).map((m) => {
                  const p = pct(m.mastery_estimate);
                  const bar = p >= 75 ? "bg-emerald-500" : p >= 50 ? "bg-amber-500" : "bg-rose-500";
                  return (
                    <li key={m.chapter_code}>
                      <div className="flex items-center justify-between gap-3 text-sm">
                        <span className="truncate font-semibold">{m.chapter_name}</span>
                        <span className="muted shrink-0 text-xs font-bold">{p}%</span>
                      </div>
                      <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                        <div className={`h-full rounded-full ${bar}`} style={{ width: `${p}%` }} />
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>

          <section className="card p-5 sm:p-6 lg:col-span-7" aria-label="Đề thi mới">
            <div className="flex items-center justify-between gap-2">
              <h2 className="flex items-center gap-2 text-base font-extrabold">
                <FileText className="h-5 w-5 text-indigo-500" />
                Đề thi mới
              </h2>
              <Link href="/de-thi" className="text-xs font-bold text-blue-600 hover:underline dark:text-blue-400">
                Xem tất cả →
              </Link>
            </div>
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              {papers.length === 0 ? (
                <p className="muted col-span-2 rounded-2xl border border-dashed border-slate-200 p-4 text-xs dark:border-slate-700">
                  {papersLoaded ? "Chưa có đề thi công khai." : "Đang tải đề thi…"}
                </p>
              ) : (
                papers.map((paper) => (
                  <Link
                    key={paper.id}
                    href={`/de-thi/${encodeURIComponent(paper.slug || paper.id)}`}
                    className="group rounded-2xl border border-slate-200 p-4 transition hover:border-blue-300 hover:bg-blue-50/40 dark:border-slate-700 dark:hover:border-blue-500/40 dark:hover:bg-blue-500/5"
                  >
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="chip bg-indigo-50 text-indigo-700 dark:bg-indigo-500/10 dark:text-indigo-300">
                        {SUBJECT_LABEL[paper.subject_code ?? ""] ?? paper.subject_code ?? "THPTQG"}
                      </span>
                      {paper.question_count ? <span className="muted text-[11px] font-semibold">{paper.question_count} câu</span> : null}
                      {paper.duration_seconds ? (
                        <span className="muted text-[11px] font-semibold">· {Math.round(paper.duration_seconds / 60)} phút</span>
                      ) : null}
                    </div>
                    <p className="mt-2 line-clamp-2 text-sm font-bold group-hover:text-blue-700 dark:group-hover:text-blue-300">
                      {paper.title}
                    </p>
                    <span className="mt-2 inline-flex items-center gap-1 text-xs font-bold text-blue-600 dark:text-blue-400">
                      Làm đề <ArrowRight className="h-3.5 w-3.5" />
                    </span>
                  </Link>
                ))
              )}
            </div>
          </section>
        </div>
      </main>

      <SiteFooter />
    </div>
  );
}
