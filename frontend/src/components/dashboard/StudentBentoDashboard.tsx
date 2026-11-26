"use client";

import Link from "next/link";
import React, { useEffect, useState } from "react";
import { H2EduHeader } from "@/components/study-hub/H2EduHeader";
import { hasAuthToken } from "@/lib/auth-client";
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
}

export function StudentBentoDashboard({ fetchFn, apiBase = "" }: StudentBentoDashboardProps) {
  const [dueCount, setDueCount] = useState<number>(0);
  const [errorCount, setErrorCount] = useState<number>(0);
  const [planTasksCount, setPlanTasksCount] = useState<number>(0);
  const [papers, setPapers] = useState<readonly PublishedPaperItem[]>([]);
  const [loggedIn, setLoggedIn] = useState(false);

  useEffect(() => {
    setLoggedIn(hasAuthToken());
    let active = true;

    void workspaceCall<{ items?: PublishedPaperItem[] }>({
      url: "/api/v1/assessments/published?limit=4",
      method: "GET",
      fetchFn,
      apiBase,
      redirectOn401: false,
    }).then((res) => {
      if (active && res.ok && Array.isArray(res.data?.items)) {
        setPapers(res.data.items.slice(0, 4));
      }
    });

    if (hasAuthToken() || fetchFn) {
      void workspaceCall<{ due_count?: number }>({
        url: "/api/v1/flashcards/due-today",
        method: "GET",
        fetchFn,
        apiBase,
        redirectOn401: false,
      }).then((res) => {
        if (active && res.ok && typeof res.data?.due_count === "number") {
          setDueCount(res.data.due_count);
        }
      });

      void workspaceCall<{ items?: unknown[]; total?: number }>({
        url: "/api/v1/error-notebook",
        method: "GET",
        fetchFn,
        apiBase,
        redirectOn401: false,
      }).then((res) => {
        if (active && res.ok) {
          setErrorCount(res.data?.total ?? res.data?.items?.length ?? 0);
        }
      });

      void workspaceCall<Array<{ tasks?: unknown[] }>>({
        url: "/api/v1/learning-plans",
        method: "GET",
        fetchFn,
        apiBase,
        redirectOn401: false,
      }).then((res) => {
        if (active && res.ok && Array.isArray(res.data) && res.data[0]?.tasks) {
          setPlanTasksCount(res.data[0].tasks.length);
        }
      });
    }

    return () => {
      active = false;
    };
  }, [apiBase, fetchFn]);

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <H2EduHeader activeRoute="lo-trinh" userTier="FREE" showTierSwitcher={false} />

      <main className="mx-auto max-w-6xl space-y-6 px-4 py-7 sm:px-6">
        {/* Bento Row 1: Hero (8 cols) + FSRS Card (4 cols) */}
        <div className="grid gap-5 lg:grid-cols-12">
          <section className="bento-card relative overflow-hidden rounded-3xl p-6 sm:p-7 lg:col-span-8">
            <div className="pointer-events-none absolute -right-16 -top-16 h-48 w-48 rounded-full bg-indigo-100/70 blur-2xl" />
            <span className="inline-flex rounded-full bg-indigo-50 px-3 py-1 text-xs font-bold text-indigo-700">
              Tổng quan Năng lực &amp; Nhiệm vụ Hôm nay
            </span>
            <h1 className="mt-3 text-2xl font-extrabold tracking-tight text-slate-900 sm:text-3xl">
              {loggedIn ? "Sẵn sàng cho phiên học bứt phá hôm nay" : "Bảng điều khiển Học tập Cá nhân hóa"}
            </h1>
            <p className="mt-2 max-w-xl text-sm text-slate-600">
              Theo dõi đồng thời tiến độ học liệu 3 bộ sách, thẻ ghi nhớ FSRS v5, sổ tay câu sai D05 và các đề thi thử chuẩn hóa.
            </p>
            <div className="mt-5 flex flex-wrap gap-2.5">
              <Link
                href="/lo-trinh"
                className="rounded-xl bg-indigo-600 px-4 py-2.5 text-xs font-bold text-white shadow-xs transition hover:bg-indigo-700"
              >
                Mở Lộ trình Học ({planTasksCount} nhiệm vụ)
              </Link>
              <Link
                href="/hoc-lieu"
                className="rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-xs font-bold text-slate-800 transition hover:bg-slate-50"
              >
                Vào Kho Học liệu
              </Link>
              <Link
                href="/ngoai-ngu"
                className="rounded-xl border border-teal-200 bg-teal-50 px-4 py-2.5 text-xs font-bold text-teal-800 transition hover:bg-teal-100"
              >
                Học Ngoại ngữ 4 Kỹ năng
              </Link>
            </div>
          </section>

          <section className="bento-card flex flex-col justify-between rounded-3xl p-6 lg:col-span-4">
            <div>
              <div className="flex items-center justify-between">
                <span className="text-xs font-bold uppercase tracking-wider text-teal-700">Ôn tập FSRS v5</span>
                <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-[11px] font-bold text-amber-900">
                  Hàng ngày
                </span>
              </div>
              <div className="mt-4 text-4xl font-extrabold tabular-nums text-slate-900">{dueCount}</div>
              <p className="mt-1 text-xs text-slate-600">Thẻ công thức &amp; từ vựng đến hạn ôn hôm nay</p>
            </div>
            <Link
              href="/flashcards"
              className="mt-5 inline-flex w-full items-center justify-center rounded-xl bg-teal-700 px-4 py-2.5 text-xs font-bold text-white transition hover:bg-teal-800"
            >
              Ôn Flashcards ngay →
            </Link>
          </section>
        </div>

        {/* Bento Row 2: Error Notebook (5 cols) + Published Papers (7 cols) */}
        <div className="grid gap-5 lg:grid-cols-12">
          <section className="bento-card flex flex-col justify-between rounded-3xl p-6 lg:col-span-5">
            <div>
              <span className="rounded-full bg-rose-50 px-2.5 py-0.5 text-xs font-bold text-rose-800">
                Sổ tay Câu sai (D05)
              </span>
              <h2 className="mt-3 text-lg font-extrabold text-slate-900">
                {errorCount > 0 ? `${errorCount} lỗ hổng kiến thức cần xử lý` : "Sổ tay câu sai đang sạch"}
              </h2>
              <p className="mt-1 text-xs leading-relaxed text-slate-600">
                Hệ thống tự động ghi nhận câu làm sai và yêu cầu làm đúng liên tiếp 2 câu tương tự để đóng lỗ hổng.
              </p>
            </div>
            <Link
              href="/so-tay-cau-sai"
              className="mt-5 inline-flex items-center text-xs font-bold text-indigo-700 hover:underline"
            >
              Mở Sổ tay Câu sai →
            </Link>
          </section>

          <section className="bento-card rounded-3xl p-6 lg:col-span-7">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-base font-extrabold text-slate-900">Đề Thi Thử Chuẩn Hóa Mới Nhất</h2>
              <Link href="/de-thi" className="text-xs font-bold text-indigo-700 hover:underline">
                Xem tất cả →
              </Link>
            </div>
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              {papers.length === 0 ? (
                <div className="col-span-2 rounded-2xl border border-dashed border-slate-200 p-4 text-xs text-slate-500">
                  Chưa tải được danh sách đề thi công khai.
                </div>
              ) : (
                papers.map((paper) => (
                  <Link
                    key={paper.id}
                    href={`/de-thi/${encodeURIComponent(paper.slug || paper.id)}`}
                    className="rounded-2xl border border-slate-200/90 bg-slate-50/70 p-3.5 transition hover:border-indigo-300 hover:bg-white"
                  >
                    <div className="text-[11px] font-bold text-teal-700">
                      {paper.subject_code ?? "THPTQG"} {paper.question_count ? `· ${paper.question_count} câu` : ""}
                    </div>
                    <div className="mt-1 line-clamp-2 text-xs font-bold text-slate-900">{paper.title}</div>
                  </Link>
                ))
              )}
            </div>
          </section>
        </div>
      </main>
    </div>
  );
}

