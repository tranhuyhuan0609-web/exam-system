"use client";

import {
  ArrowRight,
  BookOpen,
  ClipboardList,
  Copy,
  FileText,
  FileUp,
  GraduationCap,
  Loader2,
  LogIn,
  Send,
  Users,
} from "lucide-react";
import Link from "next/link";
import React, { useEffect, useState } from "react";
import { SiteFooter } from "@/components/site/SiteFooter";
import { SiteHeader } from "@/components/site/SiteHeader";
import { apiFetch, canAccessTeacherLms, getAuthSession, type AuthSession } from "@/lib/auth-client";

interface ClassSummary {
  id: string;
  name: string;
  academic_year: string | null;
  invite_code: string | null;
  status: string;
  active_student_count: number;
}

type Load = { state: "loading" } | { state: "ready"; classes: ClassSummary[] } | { state: "error"; message: string };

const ACTIONS = [
  {
    href: "/teacher/exam-builder",
    title: "Tạo đề từ ngân hàng",
    desc: "Chọn ma trận theo bài, dạng, mức độ; hệ thống bốc câu đã kiểm chứng.",
    icon: ClipboardList,
    tone: "bg-blue-50 text-blue-600 dark:bg-blue-500/10 dark:text-blue-300",
  },
  {
    href: "/teacher/exam-builder?tab=pdf",
    title: "Tạo đề từ file PDF",
    desc: "Tải đề của bạn lên, AI tách câu và đáp án, bạn duyệt rồi giao.",
    icon: FileUp,
    tone: "bg-emerald-50 text-emerald-600 dark:bg-emerald-500/10 dark:text-emerald-300",
  },
  {
    href: "/teacher/exam-builder?tab=similar",
    title: "Đề tương tự từ đề có sẵn",
    desc: "AI viết đề tương tự để giao lớp, kiểm chứng đáp án trước khi dùng.",
    icon: Send,
    tone: "bg-amber-50 text-amber-600 dark:bg-amber-400/10 dark:text-amber-300",
  },
  {
    href: "/de-thi",
    title: "Kho đề thi",
    desc: "Đề thi thử của trường, sở; dùng ngay hoặc làm mẫu.",
    icon: FileText,
    tone: "bg-indigo-50 text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-300",
  },
] as const;

function greetingName(session: AuthSession): string {
  const name = (session.displayName || "").trim();
  return name ? name.split(/\s+/).slice(-1)[0] ?? name : "thầy/cô";
}

/** The teacher's home: what a teacher does every day, and their real classes. */
export function TeacherHome({ fetchFn }: { fetchFn?: typeof fetch }) {
  const [session, setSession] = useState<AuthSession | null>(null);
  const [ready, setReady] = useState(false);
  const [load, setLoad] = useState<Load>({ state: "loading" });
  const [copied, setCopied] = useState<string | null>(null);

  useEffect(() => {
    const current = getAuthSession();
    setSession(current);
    setReady(true);
    if (!current || !canAccessTeacherLms(current)) return;
    let alive = true;
    apiFetch("/api/v1/classes", { fetchFn, redirectOn401: false })
      .then((r) => r.json() as Promise<ClassSummary[]>)
      .then((classes) => alive && setLoad({ state: "ready", classes }))
      .catch((e: unknown) => alive && setLoad({ state: "error", message: e instanceof Error ? e.message : String(e) }));
    return () => {
      alive = false;
    };
  }, [fetchFn]);

  const allowed = session !== null && canAccessTeacherLms(session);

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)]">
      <SiteHeader />
      <main className="container-x py-10" data-testid="teacher-home">
        {!ready ? null : !allowed ? (
          <div className="card mx-auto max-w-lg p-8 text-center">
            <GraduationCap className="mx-auto h-10 w-10 text-emerald-500" />
            <h1 className="mt-3 text-xl font-extrabold">Không gian giáo viên</h1>
            <p className="muted mt-2 text-sm">Đăng nhập bằng tài khoản giáo viên để quản lý lớp, tạo đề và giao bài.</p>
            <Link href="/dang-nhap?next=/giao-vien" className="btn btn-primary mt-5">
              <LogIn className="h-4 w-4" />
              Đăng nhập giáo viên
            </Link>
          </div>
        ) : (
          <>
            <p className="text-xs font-extrabold uppercase tracking-[0.14em] text-emerald-600 dark:text-emerald-400">
              Không gian giáo viên
            </p>
            <h1 className="h-page mt-2">Chào {greetingName(session)}, hôm nay mình dạy gì?</h1>
            <p className="muted mt-1 text-sm">Tạo đề, giao bài và theo dõi lớp ở một nơi.</p>

            <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {ACTIONS.map((a) => {
                const Icon = a.icon;
                return (
                  <Link key={a.title} href={a.href} className="card card-hover group flex flex-col p-5">
                    <span className={`flex h-11 w-11 items-center justify-center rounded-xl ${a.tone}`}>
                      <Icon className="h-5 w-5" />
                    </span>
                    <span className="mt-4 text-sm font-extrabold group-hover:text-blue-600 dark:group-hover:text-blue-400">
                      {a.title}
                    </span>
                    <span className="muted mt-1 text-xs leading-relaxed">{a.desc}</span>
                  </Link>
                );
              })}
            </div>

            <section id="lop-hoc" className="mt-12 scroll-mt-32" aria-label="Lớp học của tôi">
              <div className="flex flex-wrap items-end justify-between gap-3">
                <div>
                  <p className="flex items-center gap-1.5 text-xs font-extrabold uppercase tracking-[0.14em] text-emerald-600 dark:text-emerald-400">
                    <Users className="h-3.5 w-3.5" />
                    Lớp học của tôi
                  </p>
                  <h2 className="mt-2 text-2xl font-extrabold tracking-tight">Lớp đang dạy</h2>
                </div>
                <Link href="/hoc-lieu" className="btn btn-ghost btn-sm">
                  <BookOpen className="h-4 w-4" />
                  Học liệu để dạy
                </Link>
              </div>

              {load.state === "loading" && (
                <p className="muted mt-6 flex items-center gap-2 text-sm">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Đang tải danh sách lớp…
                </p>
              )}
              {load.state === "error" && (
                <p className="mt-6 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300">
                  Chưa tải được danh sách lớp: {load.message}
                </p>
              )}
              {load.state === "ready" && load.classes.length === 0 && (
                <div className="card mt-6 p-8 text-center">
                  <p className="font-bold">Bạn chưa có lớp nào.</p>
                  <p className="muted mt-1 text-sm">Nhà trường tạo lớp và gán giáo viên; lớp sẽ hiện ở đây.</p>
                </div>
              )}
              {load.state === "ready" && load.classes.length > 0 && (
                <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-3" data-testid="teacher-class-list">
                  {load.classes.map((c) => (
                    <div key={c.id} className="card card-hover flex flex-col p-5">
                      <div className="flex items-start justify-between gap-3">
                        <div>
                          <p className="text-base font-extrabold">{c.name}</p>
                          <p className="muted text-xs">{c.academic_year ?? "Năm học hiện tại"}</p>
                        </div>
                        <span className="chip bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300">
                          {c.active_student_count} học sinh
                        </span>
                      </div>
                      {c.invite_code && (
                        <button
                          type="button"
                          onClick={() => {
                            void navigator.clipboard?.writeText(c.invite_code ?? "");
                            setCopied(c.id);
                          }}
                          className="mt-4 flex items-center justify-between rounded-xl bg-slate-50 px-3 py-2 text-left text-xs font-bold dark:bg-slate-800"
                          title="Chép mã mời gửi học sinh"
                        >
                          <span>
                            Mã mời: <span className="font-mono">{c.invite_code}</span>
                          </span>
                          <span className="muted flex items-center gap-1">
                            <Copy className="h-3.5 w-3.5" />
                            {copied === c.id ? "Đã chép" : "Chép"}
                          </span>
                        </button>
                      )}
                      <Link href={`/teacher/classes/${encodeURIComponent(c.id)}`} className="btn btn-primary btn-sm mt-4 self-start">
                        Vào lớp
                        <ArrowRight className="h-3.5 w-3.5" />
                      </Link>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </>
        )}
      </main>
      <SiteFooter />
    </div>
  );
}
