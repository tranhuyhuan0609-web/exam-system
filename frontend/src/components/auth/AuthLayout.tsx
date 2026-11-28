import { BookOpenCheck, CheckCircle2, ClipboardList, GraduationCap, Sparkles, Users } from "lucide-react";
import Link from "next/link";
import React from "react";

const ROLE_CARDS = [
  {
    icon: GraduationCap,
    title: "Học sinh",
    tone: "bg-blue-500/15 text-blue-100",
    points: ["Bài học, lời giải SGK từng dạng", "Tự tạo đề và thi thử bấm giờ", "Theo dõi tiến độ, chuỗi ngày học"],
  },
  {
    icon: Users,
    title: "Giáo viên",
    tone: "bg-emerald-500/15 text-emerald-100",
    points: ["Tạo đề từ ngân hàng hoặc file PDF", "Giao bài cho lớp, chấm tự động", "Xem điểm và câu sai của cả lớp"],
  },
] as const;

/** The sign-in and sign-up frame: what each role gets on the left (wide screens), the form on the right. */
export function AuthLayout({
  title,
  subtitle,
  aside,
  children,
}: {
  title: string;
  subtitle: string;
  /** a link under the title, e.g. "Chưa có tài khoản? Đăng ký" */
  aside?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] lg:grid lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <section
        aria-label="Giới thiệu H2Edu"
        className="relative hidden overflow-hidden bg-gradient-to-br from-blue-700 via-indigo-700 to-violet-800 p-10 text-white lg:flex lg:flex-col lg:justify-between xl:p-14"
      >
        <div className="grid-dots pointer-events-none absolute inset-0 opacity-20" aria-hidden />
        <Link href="/" className="relative flex items-center gap-2.5">
          <img src="/img/logo_transparent_128.png" alt="" className="h-10 w-10 rounded-xl bg-white/10 object-contain p-1" />
          <span>
            <span className="block text-lg font-extrabold leading-tight">H2Edu</span>
            <span className="block text-xs text-blue-100">Học thông minh · Thi bứt phá</span>
          </span>
        </Link>

        <div className="relative max-w-lg">
          <p className="flex items-center gap-2 text-xs font-extrabold uppercase tracking-[0.16em] text-blue-200">
            <Sparkles className="h-4 w-4" />
            Một tài khoản, đúng không gian của bạn
          </p>
          <h2 className="mt-3 text-3xl font-extrabold leading-tight xl:text-4xl">
            Đăng nhập là vào thẳng không gian của mình
          </h2>
          <p className="mt-3 text-sm leading-relaxed text-blue-100">
            Học sinh và giáo viên thấy giao diện riêng, chỉ những gì mình cần, không rối mắt.
          </p>
          <div className="mt-8 grid gap-4 xl:grid-cols-2">
            {ROLE_CARDS.map((r) => {
              const Icon = r.icon;
              return (
                <div key={r.title} className="rounded-2xl bg-white/10 p-5 ring-1 ring-white/15 backdrop-blur">
                  <span className={`flex h-10 w-10 items-center justify-center rounded-xl ${r.tone}`}>
                    <Icon className="h-5 w-5" />
                  </span>
                  <p className="mt-3 font-extrabold">{r.title}</p>
                  <ul className="mt-2 space-y-1.5 text-xs text-blue-50">
                    {r.points.map((p) => (
                      <li key={p} className="flex gap-1.5">
                        <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-300" />
                        {p}
                      </li>
                    ))}
                  </ul>
                </div>
              );
            })}
          </div>
        </div>

        <div className="relative flex flex-wrap gap-x-6 gap-y-2 text-xs text-blue-100">
          <span className="flex items-center gap-1.5">
            <BookOpenCheck className="h-4 w-4" />
            Học liệu chuẩn GDPT 2018
          </span>
          <span className="flex items-center gap-1.5">
            <ClipboardList className="h-4 w-4" />
            Đề chuẩn cấu trúc THPTQG 2025+
          </span>
        </div>
      </section>

      <main className="flex min-h-screen flex-col px-4 py-8 sm:px-8 lg:min-h-0 lg:justify-center lg:py-12">
        <div className="mx-auto w-full max-w-md">
          <div className="mb-8 flex items-center justify-between lg:hidden">
            <Link href="/" className="flex items-center gap-2">
              <img src="/img/logo_transparent_128.png" alt="" className="h-9 w-9 object-contain" />
              <span className="text-base font-extrabold">H2Edu</span>
            </Link>
          </div>
          <Link href="/" className="muted text-xs font-semibold hover:text-blue-600">
            ← Về trang chủ
          </Link>
          <h1 className="mt-3 text-2xl font-extrabold tracking-tight sm:text-3xl">{title}</h1>
          <p className="muted mt-1.5 text-sm">{subtitle}</p>
          {aside && <div className="mt-2 text-sm">{aside}</div>}
          <div className="mt-6">{children}</div>
        </div>
      </main>
    </div>
  );
}
