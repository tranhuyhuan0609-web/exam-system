import { BookOpen, FileText, Globe2, HelpCircle, Search, Sparkles } from "lucide-react";
import Link from "next/link";
import React from "react";
import { ThemeToggleButton } from "./ThemeToggleButton";

export interface PublicSiteHeaderProps {
  /** The section the page belongs to (highlighted in the navigation). */
  active?: "hoc-lieu" | "cau-hoi" | "de-thi" | "tim-kiem" | "ngoai-ngu" | "tong-quan" | null;
  /** The query to show in the search box (the search page passes its own). */
  query?: string;
}

const NAV: readonly {
  readonly key: NonNullable<PublicSiteHeaderProps["active"]>;
  readonly href: string;
  readonly label: string;
  readonly icon: React.ComponentType<{ className?: string }>;
}[] = [
  { key: "hoc-lieu", href: "/hoc-lieu", label: "Học liệu", icon: BookOpen },
  { key: "ngoai-ngu", href: "/ngoai-ngu", label: "Ngoại ngữ", icon: Globe2 },
  { key: "cau-hoi", href: "/cau-hoi", label: "Câu hỏi", icon: HelpCircle },
  { key: "de-thi", href: "/de-thi", label: "Đề thi thử", icon: FileText },
  { key: "tong-quan", href: "/tong-quan", label: "Trợ lý AI", icon: Sparkles },
];

/** The header of the public pages: brand, sections and a quick search (a plain GET form: works without JavaScript and
 * can be crawled). */
export function PublicSiteHeader({ active = null, query = "" }: PublicSiteHeaderProps) {
  return (
    <header
      className="sticky top-0 z-30 border-b border-slate-200/90 bg-white/95 backdrop-blur dark:border-slate-800 dark:bg-slate-900/95"
      data-testid="public-site-header"
    >
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 xl:flex-nowrap">
        <Link href="/" className="flex shrink-0 items-center gap-2.5">
          <img
            src="/img/logo_transparent_128.png"
            alt="H2Edu Logo"
            className="h-9 w-9 rounded-xl object-contain"
          />
          <div>
            <span className="text-base font-extrabold tracking-tight text-slate-900 dark:text-white">H2Edu</span>
            <p className="hidden text-[10px] font-semibold text-slate-500 sm:block dark:text-slate-400">
              Học thông minh · Thi bứt phá
            </p>
          </div>
        </Link>

        <form
          action="/tim-kiem"
          method="get"
          role="search"
          className="order-3 flex w-full items-center gap-2 md:order-none md:w-auto md:min-w-[240px] md:flex-1 md:max-w-sm"
        >
          <label htmlFor="public-search-q" className="sr-only">
            Tìm bài học, câu hỏi
          </label>
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              id="public-search-q"
              data-testid="public-search-input"
              type="search"
              name="q"
              defaultValue={query}
              maxLength={200}
              placeholder="Tìm bài học, công thức, từ vựng..."
              className="w-full rounded-xl border border-slate-200 bg-slate-50/80 py-2 pl-9 pr-3 text-sm outline-none transition focus:border-blue-600 focus:bg-white focus:ring-2 focus:ring-blue-100 dark:border-slate-700 dark:bg-slate-800 dark:text-white dark:focus:border-blue-400"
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
          className="flex flex-wrap items-center gap-1.5 text-xs font-semibold text-slate-700 sm:gap-2 dark:text-slate-200"
        >
          {NAV.map((item) => {
            const Icon = item.icon;
            const isActive = active === item.key;
            return (
              <Link
                key={item.key}
                href={item.href}
                aria-current={isActive ? "page" : undefined}
                className={`inline-flex items-center gap-1.5 rounded-xl px-2.5 py-1.5 whitespace-nowrap transition ${
                  isActive
                    ? "bg-blue-50 font-bold text-blue-700 ring-1 ring-blue-200 dark:bg-blue-950/60 dark:text-blue-300 dark:ring-blue-800"
                    : "hover:bg-slate-100 hover:text-blue-700 dark:hover:bg-slate-800 dark:hover:text-blue-300"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{item.label}</span>
              </Link>
            );
          })}
          <ThemeToggleButton />
          <Link
            href="/dang-nhap"
            className="rounded-xl bg-slate-900 px-3.5 py-2 text-xs font-bold text-white transition hover:bg-slate-800 dark:bg-blue-600 dark:hover:bg-blue-500"
          >
            Đăng nhập
          </Link>
        </nav>
      </div>
    </header>
  );
}
