import Link from "next/link";
import React from "react";

export interface PublicSiteHeaderProps {
  /** The section the page belongs to (highlighted in the navigation). */
  active?: "hoc-lieu" | "cau-hoi" | "de-thi" | "tim-kiem" | null;
  /** The query to show in the search box (the search page passes its own). */
  query?: string;
}

const NAV: readonly { readonly key: NonNullable<PublicSiteHeaderProps["active"]>; readonly href: string; readonly label: string }[] = [
  { key: "hoc-lieu", href: "/hoc-lieu", label: "Học liệu" },
  { key: "cau-hoi", href: "/cau-hoi", label: "Câu hỏi" },
  { key: "de-thi", href: "/de-thi", label: "Đề thi thử" },
];

/** The header of the public pages: brand, sections and a quick search (a plain GET form: works without JavaScript and
 * can be crawled). A Server Component, so it imports nothing that reaches the backend. */
export function PublicSiteHeader({ active = null, query = "" }: PublicSiteHeaderProps) {
  return (
    <header className="border-b border-slate-200 bg-white/95 backdrop-blur" data-testid="public-site-header">
      <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3">
        <Link href="/" className="flex items-center gap-2">
          <span className="text-base font-extrabold tracking-tight text-slate-900">H2Edu</span>
        </Link>
        <form
          action="/tim-kiem"
          method="get"
          role="search"
          className="order-3 flex w-full items-center gap-2 sm:order-none sm:w-auto sm:flex-1 sm:justify-center"
        >
          <label htmlFor="public-search-q" className="sr-only">
            Tìm bài học, câu hỏi
          </label>
          <input
            id="public-search-q"
            data-testid="public-search-input"
            type="search"
            name="q"
            defaultValue={query}
            maxLength={200}
            placeholder="Tìm bài học, công thức, câu hỏi..."
            className="w-full max-w-md rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
          />
          <button
            type="submit"
            className="shrink-0 rounded-xl bg-blue-700 px-3 py-2 text-sm font-bold text-white hover:bg-blue-800"
          >
            Tìm
          </button>
        </form>
        <nav aria-label="Điều hướng chính" className="flex items-center gap-4 text-xs font-semibold text-slate-700">
          {NAV.map((item) => (
            <Link
              key={item.key}
              href={item.href}
              aria-current={active === item.key ? "page" : undefined}
              className={active === item.key ? "text-blue-700" : "hover:text-blue-700"}
            >
              {item.label}
            </Link>
          ))}
          <Link href="/dang-nhap" className="rounded-lg bg-slate-900 px-3 py-1.5 text-white hover:bg-slate-700">
            Đăng nhập
          </Link>
        </nav>
      </div>
    </header>
  );
}
