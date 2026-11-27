import React from "react";
import Link from "next/link";
import { AuthStatusBadge } from "@/components/auth/AuthStatusBadge";
import { HomeDirectorySections } from "@/components/auth/HomeDirectorySections";
import { LiveWorkspacePanel } from "@/components/auth/LiveWorkspacePanel";

const TRACK_CARDS = [
  {
    badge: "K12 • 3 Bộ Sách",
    title: "Học liệu & Giải SGK Chuẩn Hóa",
    desc: "Kết nối tri thức, Chân trời sáng tạo, Cánh Diều — lý thuyết, công thức KaTeX và bài tập tự giải.",
    href: "/hoc-lieu",
    accent: "border-indigo-200 bg-indigo-50/60 text-indigo-800",
  },
  {
    badge: "Đề chuẩn 2025",
    title: "Ngân hàng Câu hỏi & Đề Thi Thử",
    desc: "Đủ 3 phần Trắc nghiệm ABCD, Đúng/Sai 4 ý, Trả lời ngắn kèm phòng thi Deep Navy 2 tầng chống mất bài.",
    href: "/de-thi",
    accent: "border-teal-200 bg-teal-50/60 text-teal-800",
  },
  {
    badge: "Cá nhân hóa IRT + FSRS",
    title: "Lộ trình Học & Sổ Tay Lỗi Sai",
    desc: "Bản đồ kiến thức theo năng lực thực, tự động gom lỗi sai D05 và nhắc ôn tập ngắt quãng FSRS v5.",
    href: "/lo-trinh",
    accent: "border-amber-200 bg-amber-50/60 text-amber-900",
  },
] as const;

export default function HomePage() {
  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <header className="sticky top-0 z-30 border-b border-slate-200/80 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6 xl:flex-nowrap">
          <Link href="/" className="flex shrink-0 items-center gap-2.5">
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

          <form
            action="/tim-kiem"
            method="get"
            role="search"
            className="order-3 flex w-full gap-2 md:order-none md:min-w-[240px] md:flex-1 md:max-w-[300px]"
          >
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
              className="w-full rounded-xl border border-slate-300 bg-slate-50/70 px-3.5 py-2 text-sm outline-none transition focus:border-indigo-500 focus:bg-white focus:ring-2 focus:ring-indigo-100"
            />
            <button
              type="submit"
              className="shrink-0 rounded-xl bg-indigo-600 px-3.5 py-2 text-sm font-bold text-white transition hover:bg-indigo-700"
            >
              Tìm
            </button>
          </form>

          <nav aria-label="Điều hướng chính" className="hidden items-center gap-3.5 whitespace-nowrap text-sm font-semibold text-slate-700 md:flex">
            <Link href="/hoc-lieu" className="transition hover:text-indigo-700">
              Kho học liệu
            </Link>
            <Link href="/cau-hoi" className="transition hover:text-indigo-700">
              Ngân hàng câu hỏi
            </Link>
            <Link href="/de-thi" className="transition hover:text-indigo-700">
              Đề thi thử
            </Link>
            <Link href="/lo-trinh" className="transition hover:text-indigo-700">
              Lộ trình học
            </Link>
            <Link href="/teacher/exam-builder" className="transition hover:text-indigo-700">
              Giáo viên LMS
            </Link>
          </nav>

          <AuthStatusBadge compact={false} />
        </div>
      </header>

      <main className="mx-auto max-w-6xl space-y-6 px-4 py-8 sm:px-6">
        <section className="bento-card relative overflow-hidden rounded-3xl p-6 sm:p-9">
          <div className="pointer-events-none absolute -right-24 -top-24 h-64 w-64 rounded-full bg-indigo-100/60 blur-3xl" />
          <div className="pointer-events-none absolute -bottom-24 left-1/3 h-56 w-56 rounded-full bg-teal-100/50 blur-3xl" />

          <div className="relative flex flex-col gap-6 lg:flex-row lg:items-center lg:justify-between">
            <div className="max-w-2xl">
              <div className="inline-flex items-center gap-2 rounded-full bg-indigo-50 px-3 py-1 text-xs font-bold text-indigo-700 ring-1 ring-indigo-200/70">
                H2Edu • Nền tảng Học tập &amp; Luyện thi Chuẩn hóa 2025
              </div>
              <h1 className="mt-3.5 text-2xl font-extrabold tracking-tight text-slate-900 sm:text-4xl sm:leading-tight">
                Cổng học liệu K12, Giải SGK &amp; Phòng thi THPTQG chuẩn hóa
              </h1>
              <p className="mt-3 text-sm leading-relaxed text-slate-600 sm:text-base">
                Học lý thuyết theo chuyên đề 3 bộ sách (KNTT, CTST, Cánh Diều), làm đề chuẩn 3 phần có lưu bài tự động
                2 tầng, theo dõi bản đồ năng lực IRT và công cụ bóc đề PDF nhanh cho Giáo viên.
              </p>
            </div>

            <div className="flex flex-wrap gap-2.5 lg:max-w-sm lg:justify-end">
              <Link
                href="/hoc-lieu"
                className="inline-flex items-center rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-bold text-white shadow-xs transition hover:bg-indigo-700"
              >
                Kho học liệu miễn phí
              </Link>
              <Link
                href="/cau-hoi"
                className="inline-flex items-center rounded-xl border border-teal-200 bg-teal-50 px-4 py-2.5 text-sm font-bold text-teal-800 transition hover:bg-teal-100"
              >
                Ngân hàng câu hỏi
              </Link>
              <Link
                href="/de-thi"
                className="inline-flex items-center rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-bold text-slate-800 transition hover:bg-slate-50"
              >
                Thi thử đề 2025
              </Link>
              <Link
                href="/dang-nhap"
                className="inline-flex items-center rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-bold text-slate-800 transition hover:bg-slate-50"
              >
                Đăng nhập tài khoản
              </Link>
            </div>
          </div>

          <div className="relative mt-7 grid gap-4 md:grid-cols-3">
            {TRACK_CARDS.map((card) => (
              <Link
                key={card.href}
                href={card.href}
                className="group rounded-2xl border border-slate-200/90 bg-slate-50/60 p-4 transition hover:-translate-y-0.5 hover:border-indigo-300 hover:bg-white hover:shadow-sm"
              >
                <span className={`inline-flex rounded-full border px-2.5 py-0.5 text-[11px] font-bold ${card.accent}`}>
                  {card.badge}
                </span>
                <h2 className="mt-2.5 text-base font-bold text-slate-900 group-hover:text-indigo-700">{card.title}</h2>
                <p className="mt-1 text-xs leading-relaxed text-slate-600">{card.desc}</p>
              </Link>
            ))}
          </div>

          <LiveWorkspacePanel />
          <HomeDirectorySections />
        </section>
      </main>
    </div>
  );
}
