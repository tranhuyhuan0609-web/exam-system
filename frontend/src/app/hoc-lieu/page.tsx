import type { Metadata } from "next";
import Link from "next/link";
import React from "react";
import { getBackendBaseUrl } from "@/lib/backend-proxy";

export interface StudyDirectoryPageProps {
  searchParams?: Promise<{ type?: string; q?: string }>;
}

interface PublishedContentEntry {
  readonly id: string;
  readonly slug: string;
  readonly title: string;
  readonly content_type: string;
  readonly access_tier: string;
  readonly created_at?: string;
}

interface PublishedContentPageResponse {
  readonly items?: readonly PublishedContentEntry[];
  readonly next_cursor?: string | null;
  readonly has_more?: boolean;
  readonly limit?: number;
}

const CONTENT_TYPE_LABELS: Readonly<Record<string, string>> = {
  LESSON: "Bài giảng lý thuyết",
  DOCUMENT: "Tài liệu PDF",
  EXAM_SET: "Bộ đề luyện thi",
  WORKSHEET: "Phiếu bài tập",
};

const QUICK_SUBJECT_LINKS: readonly { readonly slug: string; readonly label: string }[] = [
  { slug: "toan-12", label: "Toán 12" },
  { slug: "toan-11", label: "Toán 11" },
  { slug: "toan-10", label: "Toán 10" },
  { slug: "vat-li-12", label: "Vật lí 12" },
  { slug: "vat-li-11", label: "Vật lí 11" },
  { slug: "vat-li-10", label: "Vật lí 10" },
];

const FALLBACK_FREE_ITEMS: readonly PublishedContentEntry[] = [
  {
    id: "fallback-bayes",
    slug: "cong-thuc-bayes",
    title: "Công thức Bayes và xác suất hậu nghiệm (Toán 12 - KNTT)",
    content_type: "LESSON",
    access_tier: "FREE",
    created_at: "2026-11-15T00:00:00Z",
  },
  {
    id: "fallback-cond-prob",
    slug: "xac-suat-co-dieu-kien",
    title: "Xác suất có điều kiện và quy tắc nhân xác suất (Toán 12)",
    content_type: "LESSON",
    access_tier: "FREE",
    created_at: "2026-11-15T00:00:00Z",
  },
  {
    id: "fallback-total-prob",
    slug: "cong-thuc-xac-suat-toan-phan",
    title: "Công thức xác suất toàn phần và sơ đồ hình cây (Toán 12)",
    content_type: "LESSON",
    access_tier: "FREE",
    created_at: "2026-11-15T00:00:00Z",
  },
];

function resolveSiteUrl(): string {
  return (process.env.NEXT_PUBLIC_SITE_URL || process.env.SITE_URL || "https://h2edu.vn").replace(
    /\/+$/,
    "",
  );
}

async function fetchFreePublishedContent(): Promise<readonly PublishedContentEntry[]> {
  const endpoint = `${getBackendBaseUrl()}/api/v1/content/published?limit=500`;
  try {
    const res = await fetch(endpoint, {
      next: { revalidate: 300 },
      headers: { Accept: "application/json" },
      ...(typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function"
        ? { signal: AbortSignal.timeout(2500) }
        : {}),
    });
    if (res.ok) {
      const payload = (await res.json()) as PublishedContentPageResponse;
      if (Array.isArray(payload.items)) {
        const freeItems = payload.items.filter(
          (item) =>
            typeof item.slug === "string" &&
            item.slug.trim().length > 0 &&
            typeof item.access_tier === "string" &&
            item.access_tier.trim().toUpperCase() === "FREE",
        );
        if (freeItems.length > 0) {
          return freeItems;
        }
      }
    }
  } catch {
    // Backend offline -> fall back cleanly to core FREE study items
  }
  return FALLBACK_FREE_ITEMS;
}

export async function generateMetadata(): Promise<Metadata> {
  const title = "Kho học liệu THPTQG miễn phí chuẩn SGK | H2Edu";
  const description =
    "Danh mục bài giảng 5 khối chuẩn SGK Kết nối tri thức, công thức đóng khung, phương pháp giải 4 bước và tài liệu ôn thi THPTQG miễn phí trên H2Edu.";

  return {
    title,
    description,
    alternates: { canonical: "/hoc-lieu" },
    openGraph: {
      title,
      description,
      type: "website",
      locale: "vi_VN",
      siteName: "H2Edu",
    },
  };
}

export default async function StudyLibraryDirectoryPage({
  searchParams,
}: StudyDirectoryPageProps) {
  const resolved = (await searchParams) ?? {};
  const activeType = (resolved.type ?? "").trim().toUpperCase();
  const query = (resolved.q ?? "").trim();
  const queryLower = query.toLowerCase();

  const allItems = await fetchFreePublishedContent();
  const availableTypes = Array.from(
    new Set(allItems.map((i) => i.content_type).filter(Boolean)),
  ).sort();

  const filteredItems = allItems.filter((item) => {
    if (activeType && item.content_type.toUpperCase() !== activeType) {
      return false;
    }
    if (queryLower) {
      const haystack = `${item.title} ${item.slug}`.toLowerCase();
      if (!haystack.includes(queryLower)) return false;
    }
    return true;
  });

  const siteUrl = resolveSiteUrl();
  const jsonLd = {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "CollectionPage",
        name: "Kho học liệu THPTQG miễn phí | H2Edu",
        url: `${siteUrl}/hoc-lieu`,
        inLanguage: "vi",
        mainEntity: {
          "@type": "ItemList",
          numberOfItems: filteredItems.length,
          itemListElement: filteredItems.slice(0, 50).map((item, idx) => ({
            "@type": "ListItem",
            position: idx + 1,
            name: item.title,
            url: `${siteUrl}/hoc-lieu/${encodeURIComponent(item.slug)}`,
          })),
        },
      },
      {
        "@type": "BreadcrumbList",
        itemListElement: [
          { "@type": "ListItem", position: 1, name: "Trang chủ", item: `${siteUrl}/` },
          { "@type": "ListItem", position: 2, name: "Kho học liệu", item: `${siteUrl}/hoc-lieu` },
        ],
      },
    ],
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{
          __html: JSON.stringify(jsonLd).replace(/</g, "\\u003c"),
        }}
      />

      <header className="border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <Link href="/" className="flex items-center gap-2">
            <span className="text-base font-extrabold tracking-tight text-slate-900">H2Edu</span>
            <span className="rounded-full bg-blue-50 px-2 py-0.5 text-[11px] font-bold text-blue-700">
              Kho học liệu 4 cấp
            </span>
          </Link>
          <nav aria-label="Điều hướng học liệu" className="flex items-center gap-4 text-xs font-semibold text-slate-700">
            <Link href="/cau-hoi" className="hover:text-blue-700">
              Ngân hàng câu hỏi
            </Link>
            <Link href="/phong-thi/demo-attempt?demo=1" className="hover:text-blue-700">
              Phòng thi thử
            </Link>
            <Link href="/dang-nhap" className="rounded-lg bg-blue-700 px-3 py-1.5 text-white hover:bg-blue-800">
              Đăng nhập
            </Link>
          </nav>
        </div>
      </header>

      <main data-testid="hoc-lieu-directory-main" className="mx-auto max-w-5xl space-y-6 px-4 py-8">
        <nav aria-label="Breadcrumb" className="flex items-center gap-1.5 text-xs text-slate-500">
          <Link href="/" className="hover:text-blue-700 hover:underline">
            Trang chủ
          </Link>
          <span>/</span>
          <span className="font-semibold text-slate-800">Kho học liệu</span>
        </nav>

        <section className="rounded-3xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
          <div className="flex flex-col justify-between gap-4 md:flex-row md:items-end">
            <div className="max-w-2xl space-y-2">
              <p className="text-xs font-extrabold uppercase tracking-wider text-blue-700">
                Học liệu chuẩn SGK Kết nối tri thức · Miễn phí
              </p>
              <h1 className="text-2xl font-extrabold tracking-tight text-slate-900 sm:text-3xl">
                Kho học liệu ôn thi THPTQG
              </h1>
              <p className="text-sm leading-relaxed text-slate-600">
                Mỗi chuyên đề gồm 5 khối chuẩn hóa: Tóm tắt lý thuyết, Công thức đóng khung KaTeX,
                Phương pháp giải theo bước, Cảnh báo bẫy thường gặp và Ví dụ có lời giải chi tiết.
              </p>
            </div>
            <div className="text-xs font-semibold text-slate-500">
              Đang hiển thị{" "}
              <span data-testid="hoc-lieu-count" className="font-extrabold text-slate-900">
                {filteredItems.length}
              </span>{" "}
              học liệu miễn phí
            </div>
          </div>

          <div
            data-testid="hoc-lieu-subject-strip"
            aria-label="Chọn nhanh theo Môn và Lớp SGK Kết nối tri thức"
            className="mt-5 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-4"
          >
            <span className="text-xs font-bold text-slate-500">Môn &amp; Lớp SGK KNTT:</span>
            {QUICK_SUBJECT_LINKS.map((subj) => (
              <Link
                key={subj.slug}
                href={`/hoc-lieu/mon/${encodeURIComponent(subj.slug)}`}
                className="rounded-full border border-blue-200 bg-blue-50/70 px-3 py-1 text-xs font-bold text-blue-800 transition hover:bg-blue-100"
              >
                {subj.label}
              </Link>
            ))}
          </div>

          <form
            method="GET"
            action="/hoc-lieu"
            className="mt-4 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-4"
          >
            <input
              type="search"
              name="q"
              defaultValue={query}
              placeholder="Tìm theo tên chuyên đề (vd: Bayes, Hàm số, Tích phân)..."
              className="min-w-[220px] flex-1 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none"
            />
            {activeType && <input type="hidden" name="type" value={activeType} />}
            <button
              type="submit"
              className="rounded-xl bg-slate-900 px-4 py-2 text-sm font-bold text-white hover:bg-slate-800"
            >
              Tìm kiếm
            </button>
          </form>

          {availableTypes.length > 0 && (
            <div className="mt-4 flex flex-wrap gap-2" aria-label="Lọc theo loại học liệu">
              <Link
                href={query ? `/hoc-lieu?q=${encodeURIComponent(query)}` : "/hoc-lieu"}
                className={`rounded-full px-3 py-1 text-xs font-bold transition ${
                  !activeType
                    ? "bg-blue-700 text-white"
                    : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                }`}
              >
                Tất cả ({allItems.length})
              </Link>
              {availableTypes.map((typeCode) => {
                const params = new URLSearchParams();
                params.set("type", typeCode);
                if (query) params.set("q", query);
                const isSelected = activeType === typeCode.toUpperCase();
                return (
                  <Link
                    key={typeCode}
                    href={`/hoc-lieu?${params.toString()}`}
                    className={`rounded-full px-3 py-1 text-xs font-bold transition ${
                      isSelected
                        ? "bg-blue-700 text-white"
                        : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                    }`}
                  >
                    {CONTENT_TYPE_LABELS[typeCode] ?? typeCode}
                  </Link>
                );
              })}
            </div>
          )}
        </section>

        {filteredItems.length === 0 ? (
          <section
            data-testid="hoc-lieu-empty"
            className="rounded-3xl border border-slate-200 bg-white p-8 text-center shadow-xs"
          >
            <p className="text-base font-bold text-slate-900">
              Không tìm thấy học liệu phù hợp với bộ lọc hiện tại.
            </p>
            <Link
              href="/hoc-lieu"
              className="mt-4 inline-flex rounded-xl bg-blue-700 px-4 py-2 text-sm font-bold text-white hover:bg-blue-800"
            >
              Xem toàn bộ kho học liệu
            </Link>
          </section>
        ) : (
          <section aria-label="Danh sách học liệu" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {filteredItems.map((item) => (
              <article
                key={item.id}
                data-testid={`hoc-lieu-card-${item.slug}`}
                className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-xs transition hover:border-blue-300 hover:shadow-sm"
              >
                <div className="space-y-2.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="rounded-full bg-indigo-50 px-2.5 py-0.5 text-[11px] font-bold text-indigo-800">
                      {CONTENT_TYPE_LABELS[item.content_type] ?? item.content_type}
                    </span>
                    <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-[11px] font-bold text-emerald-800">
                      Miễn phí
                    </span>
                  </div>
                  <h2 className="text-base font-extrabold leading-snug text-slate-900">
                    <Link
                      href={`/hoc-lieu/${encodeURIComponent(item.slug)}`}
                      className="hover:text-blue-700 hover:underline"
                    >
                      {item.title}
                    </Link>
                  </h2>
                </div>
                <div className="mt-4 flex items-center justify-between border-t border-slate-100 pt-3 text-xs">
                  <span className="font-mono text-[11px] text-slate-400">/{item.slug}</span>
                  <Link
                    href={`/hoc-lieu/${encodeURIComponent(item.slug)}`}
                    className="font-bold text-blue-700 hover:underline"
                  >
                    Học ngay →
                  </Link>
                </div>
              </article>
            ))}
          </section>
        )}

        <section className="rounded-3xl border border-blue-200 bg-gradient-to-br from-blue-50 via-white to-indigo-50 p-6 shadow-xs">
          <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
            <div>
              <h2 className="text-lg font-extrabold text-slate-900">
                Luyện trực tiếp với ngân hàng câu hỏi chuẩn THPTQG 2025+
              </h2>
              <p className="mt-1 text-xs text-slate-600">
                Xem đề trắc nghiệm 3 phần, Đúng/Sai 4 ý và Trả lời ngắn đã được kiểm chứng công thức.
              </p>
            </div>
            <Link
              href="/cau-hoi"
              className="inline-flex shrink-0 items-center rounded-xl bg-blue-700 px-4 py-2.5 text-sm font-bold text-white hover:bg-blue-800"
            >
              Mở ngân hàng câu hỏi →
            </Link>
          </div>
        </section>
      </main>
    </div>
  );
}
