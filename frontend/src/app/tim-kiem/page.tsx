import type { Metadata } from "next";
import Link from "next/link";
import React from "react";
import { PublicSiteHeader } from "@/components/public/PublicSiteHeader";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import { balancedMathSnippet, lessonHref, questionHref, searchHref } from "@/lib/public-seo-links";
import { PublicBackendUnavailableError, SEARCH_SUBJECTS, searchPublic, type PublicSearchHit } from "@/lib/public-seo";

export interface PublicSearchPageProps {
  searchParams?: Promise<{ q?: string; loai?: string; mon?: string; trang?: string }>;
}

const PAGE_SIZE = 20;
const TYPES = [
  { key: "", label: "Tất cả" },
  { key: "bai-hoc", label: "Bài học" },
  { key: "cau-hoi", label: "Câu hỏi" },
] as const;
const DOC_TYPE: Readonly<Record<string, "CONTENT" | "QUESTION">> = { "bai-hoc": "CONTENT", "cau-hoi": "QUESTION" };

function parse(raw: Awaited<PublicSearchPageProps["searchParams"]> | undefined) {
  const q = (raw?.q ?? "").trim().slice(0, 200);
  const loai = raw?.loai && raw.loai in DOC_TYPE ? raw.loai : "";
  const mon = SEARCH_SUBJECTS.some((s) => s.key === raw?.mon) ? (raw?.mon as string) : "";
  const page = Math.min(Math.max(Number.parseInt(raw?.trang ?? "1", 10) || 1, 1), 50);
  return { q, loai, mon, page };
}

function hitHref(hit: PublicSearchHit): string | null {
  if (hit.doc_type === "CONTENT") return hit.slug ? lessonHref(hit.slug) : null;
  return questionHref(hit.entity_id, hit.title);
}

/** Search results are not pages of their own for a search engine: followed (their links are), never indexed. */
export async function generateMetadata({ searchParams }: PublicSearchPageProps): Promise<Metadata> {
  const { q } = parse(await searchParams);
  return {
    title: q ? `Tìm kiếm “${q}” | H2Edu` : "Tìm kiếm bài học và câu hỏi | H2Edu",
    description: "Tìm bài học lý thuyết và câu hỏi luyện thi miễn phí trên H2Edu.",
    robots: { index: false, follow: true },
    alternates: { canonical: "/tim-kiem" },
  };
}

export default async function PublicSearchPage({ searchParams }: PublicSearchPageProps) {
  const { q, loai, mon, page } = parse(await searchParams);
  let results: { readonly items: readonly PublicSearchHit[]; readonly total: number } | null = null;
  if (q) {
    const read = await searchPublic({
      q, docType: DOC_TYPE[loai] ?? null, subject: mon || null, offset: (page - 1) * PAGE_SIZE, limit: PAGE_SIZE,
    });  // prettier-ignore
    if (read.status === "error") throw new PublicBackendUnavailableError("/tim-kiem", read.httpStatus);
    results = read.status === "ok" ? { items: read.data.items, total: read.data.total_count } : { items: [], total: 0 };
  }
  const lastPage = results ? Math.max(1, Math.ceil(results.total / PAGE_SIZE)) : 1;
  const chip = (active: boolean) =>
    `rounded-full px-3 py-1 text-xs font-bold transition ${
      active ? "bg-blue-700 text-white" : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
    }`;

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <PublicSiteHeader active="tim-kiem" query={q} />
      <main data-testid="tim-kiem-main" className="mx-auto max-w-5xl space-y-5 px-4 py-8">
        <h1 className="text-2xl font-extrabold tracking-tight">
          {q ? <>Kết quả cho “{q}”</> : "Tìm bài học và câu hỏi"}
        </h1>

        <div className="space-y-2" aria-label="Bộ lọc tìm kiếm">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-bold text-slate-500">Loại:</span>
            {TYPES.map((t) => (
              <Link key={t.key || "all"} href={searchHref({ q, loai: t.key, mon })} className={chip(loai === t.key)}>
                {t.label}
              </Link>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-bold text-slate-500">Môn:</span>
            <Link href={searchHref({ q, loai })} className={chip(!mon)}>
              Mọi môn
            </Link>
            {SEARCH_SUBJECTS.map((s) => (
              <Link key={s.key} href={searchHref({ q, loai, mon: s.key })} className={chip(mon === s.key)}>
                {s.label}
              </Link>
            ))}
          </div>
        </div>

        {!q ? (
          <p data-testid="tim-kiem-empty-query" className="rounded-2xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
            Nhập từ khóa vào ô tìm kiếm phía trên, ví dụ: <em>đạo hàm</em>, <em>định luật Newton</em>, <em>este</em>.
          </p>
        ) : results && results.items.length === 0 ? (
          <p data-testid="tim-kiem-no-result" className="rounded-2xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
            Không tìm thấy kết quả phù hợp. Thử từ khóa ngắn hơn hoặc bỏ bớt bộ lọc.
          </p>
        ) : (
          <>
            <p className="text-xs text-slate-500" data-testid="tim-kiem-count">
              {results?.total ?? 0} kết quả
            </p>
            <ol className="space-y-3">
              {results?.items.map((hit) => {
                const href = hitHref(hit);
                return (
                  <li
                    key={`${hit.doc_type}-${hit.entity_id}`}
                    data-testid={`tim-kiem-hit-${hit.entity_id}`}
                    className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs"
                  >
                    <span className="rounded-full bg-indigo-50 px-2 py-0.5 text-[11px] font-bold text-indigo-800">
                      {hit.doc_type === "CONTENT" ? "Bài học" : "Câu hỏi"}
                    </span>
                    <h2 className="mt-2 text-sm font-bold text-slate-900">
                      {href ? (
                        <Link href={href} className="hover:text-blue-700 hover:underline">
                          <QuestionContent text={hit.title} kind="stem" />
                        </Link>
                      ) : (
                        <QuestionContent text={hit.title} kind="stem" />
                      )}
                    </h2>
                    {hit.snippet && hit.snippet !== hit.title && (
                      <div className="mt-1 text-xs text-slate-600">
                        <QuestionContent text={balancedMathSnippet(hit.snippet)} kind="explanation" />
                      </div>
                    )}
                  </li>
                );
              })}
            </ol>
            {lastPage > 1 && (
              <nav aria-label="Phân trang" className="flex justify-between text-sm">
                {page > 1 ? (
                  <Link href={`${searchHref({ q, loai, mon })}&trang=${page - 1}`} rel="prev" className="font-bold text-blue-700">
                    ← Trang trước
                  </Link>
                ) : (
                  <span />
                )}
                {page < lastPage && (
                  <Link href={`${searchHref({ q, loai, mon })}&trang=${page + 1}`} rel="next" className="font-bold text-blue-700">
                    Trang sau →
                  </Link>
                )}
              </nav>
            )}
          </>
        )}
      </main>
    </div>
  );
}
