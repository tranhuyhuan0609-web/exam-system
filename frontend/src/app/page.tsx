import { BookOpen, Bot, FileText, Globe2, Search } from "lucide-react";
import Link from "next/link";
import React from "react";
import { AuthStatusBadge } from "@/components/auth/AuthStatusBadge";
import { HomeDirectorySections } from "@/components/auth/HomeDirectorySections";
import { LiveWorkspacePanel } from "@/components/auth/LiveWorkspacePanel";
import { H2EduInteractiveHome } from "@/components/home/H2EduInteractiveHome";
import { ThemeToggleButton } from "@/components/public/ThemeToggleButton";

export default function HomePage() {
  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <header className="sticky top-0 z-30 border-b border-slate-200/80 bg-white/95 backdrop-blur dark:border-slate-800 dark:bg-slate-900/95">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6 xl:flex-nowrap">
          <Link href="/" className="flex shrink-0 items-center gap-2.5">
            <img
              src="/img/logo_transparent_128.png"
              alt="H2Edu Logo"
              className="h-10 w-10 rounded-xl object-contain"
            />
            <div>
              <div className="text-base font-extrabold tracking-tight text-slate-900 dark:text-white">H2Edu</div>
              <p className="text-[11px] font-medium text-slate-500 dark:text-slate-400">Học thông minh - Thi bứt phá</p>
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
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
              <input
                id="home-search-q"
                data-testid="home-search-input"
                type="search"
                name="q"
                maxLength={200}
                placeholder="Tìm bài học, công thức, câu hỏi..."
                className="w-full rounded-xl border border-slate-300 bg-slate-50/70 py-2 pl-9 pr-3 text-sm outline-none transition focus:border-blue-600 focus:bg-white focus:ring-2 focus:ring-blue-100 dark:border-slate-700 dark:bg-slate-800 dark:text-white"
              />
            </div>
            <button
              type="submit"
              className="shrink-0 rounded-xl bg-blue-600 px-3.5 py-2 text-sm font-bold text-white transition hover:bg-blue-700"
            >
              Tìm
            </button>
          </form>

          <nav
            aria-label="Điều hướng chính"
            className="hidden items-center gap-3 whitespace-nowrap text-xs font-bold text-slate-700 lg:flex dark:text-slate-200"
          >
            <Link href="/hoc-lieu" className="inline-flex items-center gap-1 transition hover:text-blue-600">
              <BookOpen className="h-3.5 w-3.5 text-blue-600" />
              <span>Phổ thông Lớp 1-12</span>
            </Link>
            <Link href="/ngoai-ngu" className="inline-flex items-center gap-1 transition hover:text-emerald-600">
              <Globe2 className="h-3.5 w-3.5 text-emerald-600" />
              <span>Ngoại ngữ &amp; Chứng chỉ</span>
            </Link>
            <Link href="/de-thi" className="inline-flex items-center gap-1 transition hover:text-blue-600">
              <FileText className="h-3.5 w-3.5 text-indigo-600" />
              <span>Đề thi &amp; Câu hỏi</span>
            </Link>
            <Link href="/tong-quan" className="inline-flex items-center gap-1 transition hover:text-blue-600">
              <Bot className="h-3.5 w-3.5 text-amber-500" />
              <span>Trợ lý AI</span>
            </Link>
          </nav>

          <div className="flex shrink-0 items-center gap-2">
            <ThemeToggleButton />
            <AuthStatusBadge compact={false} />
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-8 px-4 py-8 sm:px-6">
        <H2EduInteractiveHome />

        <section className="bento-card rounded-3xl p-6 sm:p-8">
          <div className="border-b border-slate-200/80 pb-4 dark:border-slate-700">
            <h2 className="text-lg font-extrabold text-slate-900 dark:text-white">
              Không gian Làm việc &amp; Thao tác Nhanh (Học sinh · Giáo viên · Studio)
            </h2>
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              Truy cập trực tiếp lớp học, ngân hàng câu hỏi, ma trận tạo đề hoặc vào phòng thi ngay.
            </p>
          </div>
          <LiveWorkspacePanel />
          <HomeDirectorySections />
        </section>
      </main>

      <footer className="mt-12 border-t border-slate-200 bg-white/80 py-10 text-xs text-slate-600 dark:border-slate-800 dark:bg-slate-900/90 dark:text-slate-300">
        <div className="mx-auto grid max-w-7xl gap-8 px-4 sm:grid-cols-2 sm:px-6 lg:grid-cols-4">
          <div>
            <div className="text-base font-extrabold text-slate-900 dark:text-white">H2Edu</div>
            <p className="mt-2 leading-relaxed">
              Siêu nền tảng học tập Phổ thông 1–12, Luyện thi THPTQG/ĐGNL và Ngoại ngữ tương tác thế hệ mới — sạch sẽ, chuẩn hóa, bảo mật dữ liệu học sinh.
            </p>
          </div>
          <div>
            <h3 className="font-extrabold uppercase tracking-wider text-slate-900 dark:text-white">Tài liệu Phổ thông</h3>
            <ul className="mt-2.5 space-y-1.5">
              <li><Link href="/hoc-lieu" className="hover:text-blue-600">Kho học liệu 3 bộ sách SGK</Link></li>
              <li><Link href="/cau-hoi" className="hover:text-blue-600">Ngân hàng câu hỏi KaTeX</Link></li>
              <li><Link href="/de-thi" className="hover:text-blue-600">Đề thi thử THPTQG 2025+</Link></li>
              <li><Link href="/dgnl" className="hover:text-blue-600">Luyện thi ĐGNL HSA · V-ACT · TSA</Link></li>
            </ul>
          </div>
          <div>
            <h3 className="font-extrabold uppercase tracking-wider text-slate-900 dark:text-white">Ngoại ngữ &amp; Đại học</h3>
            <ul className="mt-2.5 space-y-1.5">
              <li><Link href="/ngoai-ngu" className="hover:text-emerald-600">Tiếng Anh THPT · IELTS · TOEIC</Link></li>
              <li><Link href="/flashcards" className="hover:text-emerald-600">Flashcards Từ vựng FSRS v5</Link></li>
              <li><Link href="/dai-hoc" className="hover:text-emerald-600">Học phần Đại học Đại cương</Link></li>
              <li><Link href="/tong-quan" className="hover:text-blue-600">Bảng điều khiển &amp; Radar Năng lực</Link></li>
            </ul>
          </div>
          <div>
            <h3 className="font-extrabold uppercase tracking-wider text-slate-900 dark:text-white">Thông tin &amp; Pháp lý</h3>
            <ul className="mt-2.5 space-y-1.5">
              <li><Link href="/goi-dich-vu" className="hover:text-blue-600">Bảng giá Học sinh &amp; Nhà trường</Link></li>
              <li><Link href="/tai-khoan/bao-mat" className="hover:text-blue-600">Quyền riêng tư (Nghị định 13)</Link></li>
              <li><Link href="/xac-nhan-phu-huynh" className="hover:text-blue-600">Xác nhận Phụ huynh (&lt; 16 tuổi)</Link></li>
              <li><Link href="/teacher/exam-builder" className="hover:text-blue-600">Cổng Giáo viên &amp; Studio PDF</Link></li>
            </ul>
          </div>
        </div>
      </footer>
    </div>
  );
}
