import React from "react";
import Link from "next/link";
import { AuthStatusBadge } from "@/components/auth/AuthStatusBadge";
import { HomeDirectorySections } from "@/components/auth/HomeDirectorySections";
import { LiveWorkspacePanel } from "@/components/auth/LiveWorkspacePanel";

export default function HomePage() {
  return (
    <div className="min-h-screen bg-slate-50">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <Link href="/" className="flex items-center gap-2.5">
            <img
              src="/img/logo_transparent_128.png"
              alt="H2Edu Logo"
              className="h-10 w-10 rounded-xl object-contain"
            />
            <div>
              <div className="text-base font-extrabold tracking-tight text-slate-900">H2Edu</div>
              <p className="text-[11px] font-medium text-slate-500">Học thông minh - Thi bứt phá</p>
            </div>
          </Link>

          <form action="/tim-kiem" method="get" role="search" className="order-3 flex w-full gap-2 md:order-none md:w-auto md:flex-1 md:max-w-sm">
            <label htmlFor="home-search-q" className="sr-only">
              Tìm bài học, câu hỏi
            </label>
            <input
              id="home-search-q"
              data-testid="home-search-input"
              type="search"
              name="q"
              maxLength={200}
              placeholder="Tìm bài học, công thức, câu hỏi..."
              className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm outline-none focus:border-blue-500"
            />
            <button type="submit" className="rounded-xl bg-blue-700 px-3 py-2 text-sm font-bold text-white hover:bg-blue-800">
              Tìm
            </button>
          </form>

          <nav aria-label="Điều hướng chính" className="hidden items-center gap-4 text-sm font-semibold text-slate-700 md:flex">
            <Link href="/hoc-lieu" className="hover:text-blue-700">
              Kho học liệu
            </Link>
            <Link href="/cau-hoi" className="hover:text-blue-700">
              Ngân hàng câu hỏi
            </Link>
            <Link href="/phong-thi/demo-attempt?demo=1" className="hover:text-blue-700">
              Luyện đề
            </Link>
            <Link href="/de-thi" className="hover:text-blue-700">
              Đề thi thử
            </Link>
            <Link href="/lo-trinh" className="hover:text-blue-700">
              Lộ trình học
            </Link>
            <Link href="/teacher/exam-builder" className="hover:text-blue-700">
              Giáo viên LMS
            </Link>
          </nav>

          <AuthStatusBadge compact={false} />
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
        <div className="rounded-3xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
          <div className="flex flex-col gap-5 lg:flex-row lg:items-center lg:justify-between">
            <div className="max-w-2xl">
              <div className="inline-flex items-center gap-2 rounded-full bg-blue-50 px-3 py-1 text-xs font-bold text-blue-700">
                H2Edu • Nền tảng Ôn thi Toán 12 &amp; THPTQG 2025
              </div>
              <h1 className="mt-3 text-2xl font-extrabold tracking-tight text-slate-900 sm:text-3xl">
                Cổng học liệu &amp; Phòng thi THPTQG chuẩn hóa
              </h1>
              <p className="mt-2 text-sm text-slate-600">
                Học lý thuyết theo chuyên đề SGK Kết nối tri thức, làm đề chuẩn 3 phần có lưu bài tự động 2 tầng, xem
                báo cáo phân tích điểm yếu và công cụ tạo đề nhanh cho Giáo viên.
              </p>
            </div>

            <div className="flex flex-wrap gap-2.5">
              <Link
                href="/hoc-lieu"
                className="inline-flex items-center rounded-xl bg-blue-700 px-4 py-2.5 text-sm font-bold text-white shadow-xs transition hover:bg-blue-800"
              >
                Kho học liệu miễn phí
              </Link>
              <Link
                href="/cau-hoi"
                className="inline-flex items-center rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-2.5 text-sm font-bold text-indigo-800 transition hover:bg-indigo-100"
              >
                Ngân hàng câu hỏi
              </Link>
              <Link
                href="/hoc-lieu/cong-thuc-bayes"
                className="inline-flex items-center rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-bold text-slate-800 transition hover:bg-slate-50"
              >
                Bắt đầu học Toán 12
              </Link>
              <Link
                href="/dang-nhap"
                className="inline-flex items-center rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-bold text-slate-800 transition hover:bg-slate-50"
              >
                Đăng nhập tài khoản
              </Link>
            </div>
          </div>

          <LiveWorkspacePanel />
          <HomeDirectorySections />
        </div>
      </main>
    </div>
  );
}
