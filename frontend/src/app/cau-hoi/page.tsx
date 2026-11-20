import type { Metadata } from "next";
import Link from "next/link";
import React from "react";
import { getBackendBaseUrl } from "@/lib/backend-proxy";

export interface PublicQuestionDirectoryPageProps {
  searchParams?: Promise<{ type?: string; difficulty?: string }>;
}

interface PublishedQuestionEntry {
  readonly id: string;
  readonly stable_code: string;
  readonly item_type: string;
  readonly difficulty_level: string;
  readonly created_at?: string;
}

interface PublishedQuestionPageResponse {
  readonly items?: readonly PublishedQuestionEntry[];
  readonly next_cursor?: string | null;
  readonly has_more?: boolean;
  readonly limit?: number;
}

const ITEM_TYPE_LABELS: Readonly<Record<string, string>> = {
  SINGLE_CHOICE: "Trắc nghiệm (Phần I)",
  MULTIPLE_SELECT: "Nhiều lựa chọn",
  CLUSTER_TRUE_FALSE: "Đúng / Sai 4 ý (Phần II)",
  SHORT_NUMERIC: "Trả lời ngắn (Phần III)",
  ESSAY: "Tự luận",
  GROUP_STEM: "Câu hỏi chùm",
};

const DIFFICULTY_LABELS: Readonly<Record<string, string>> = {
  NB: "Nhận biết",
  TH: "Thông hiểu",
  VD: "Vận dụng",
  VDC: "Vận dụng cao",
};

const FALLBACK_PUBLIC_QUESTIONS: readonly PublishedQuestionEntry[] = [
  {
    id: "demo-q-bayes-1",
    stable_code: "DEMO_C01_MCQ_001",
    item_type: "SINGLE_CHOICE",
    difficulty_level: "TH",
    created_at: "2026-11-15T00:00:00Z",
  },
];

function resolveSiteUrl(): string {
  return (process.env.NEXT_PUBLIC_SITE_URL || process.env.SITE_URL || "https://h2edu.vn").replace(
    /\/+$/,
    "",
  );
}

async function fetchPublicQuestionsDirectory(): Promise<readonly PublishedQuestionEntry[]> {
  const endpoint = `${getBackendBaseUrl()}/api/v1/questions/published?limit=500`;
  try {
    const res = await fetch(endpoint, {
      next: { revalidate: 300 },
      headers: { Accept: "application/json" },
      ...(typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function"
        ? { signal: AbortSignal.timeout(2500) }
        : {}),
    });
    if (res.ok) {
      const payload = (await res.json()) as PublishedQuestionPageResponse;
      if (Array.isArray(payload.items) && payload.items.length > 0) {
        return payload.items.filter((q) => typeof q.id === "string" && q.id.trim().length > 0);
      }
    }
  } catch {
    // Backend offline -> emit safe fallback question directory
  }
  return FALLBACK_PUBLIC_QUESTIONS;
}

export async function generateMetadata(): Promise<Metadata> {
  const title = "Ngân hàng câu hỏi luyện thi THPTQG chuẩn hóa | H2Edu";
  const description =
    "Tra cứu và luyện tập câu hỏi trắc nghiệm 3 phần chuẩn cấu trúc Bộ GD&ĐT 2025+ (Phần I trắc nghiệm, Phần II Đúng/Sai 4 ý, Phần III trả lời ngắn) trên H2Edu.";

  return {
    title,
    description,
    alternates: { canonical: "/cau-hoi" },
    openGraph: {
      title,
      description,
      type: "website",
      locale: "vi_VN",
      siteName: "H2Edu",
    },
  };
}

export default async function PublicQuestionDirectoryPage({
  searchParams,
}: PublicQuestionDirectoryPageProps) {
  const resolved = (await searchParams) ?? {};
  const activeType = (resolved.type ?? "").trim().toUpperCase();
  const activeDifficulty = (resolved.difficulty ?? "").trim().toUpperCase();

  const allQuestions = await fetchPublicQuestionsDirectory();
  const filtered = allQuestions.filter((q) => {
    if (activeType && q.item_type.toUpperCase() !== activeType) return false;
    if (activeDifficulty && q.difficulty_level.toUpperCase() !== activeDifficulty) return false;
    return true;
  });

  const buildFilterHref = (nextType: string, nextDifficulty: string): string => {
    const params = new URLSearchParams();
    if (nextType) params.set("type", nextType);
    if (nextDifficulty) params.set("difficulty", nextDifficulty);
    const qs = params.toString();
    return qs ? `/cau-hoi?${qs}` : "/cau-hoi";
  };

  const siteUrl = resolveSiteUrl();
  const jsonLd = {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "CollectionPage",
        name: "Ngân hàng câu hỏi luyện thi THPTQG | H2Edu",
        url: `${siteUrl}/cau-hoi`,
        inLanguage: "vi",
        mainEntity: {
          "@type": "ItemList",
          numberOfItems: filtered.length,
          itemListElement: filtered.slice(0, 50).map((q, idx) => ({
            "@type": "ListItem",
            position: idx + 1,
            name: `Câu hỏi ${q.stable_code}`,
            url: `${siteUrl}/cau-hoi/${encodeURIComponent(q.id)}`,
          })),
        },
      },
      {
        "@type": "BreadcrumbList",
        itemListElement: [
          { "@type": "ListItem", position: 1, name: "Trang chủ", item: `${siteUrl}/` },
          {
            "@type": "ListItem",
            position: 2,
            name: "Ngân hàng câu hỏi",
            item: `${siteUrl}/cau-hoi`,
          },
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
            <span className="rounded-full bg-indigo-50 px-2 py-0.5 text-[11px] font-bold text-indigo-800">
              Ngân hàng câu hỏi công khai
            </span>
          </Link>
          <nav aria-label="Điều hướng câu hỏi" className="flex items-center gap-4 text-xs font-semibold text-slate-700">
            <Link href="/hoc-lieu" className="hover:text-blue-700">
              Kho học liệu 4 cấp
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

      <main data-testid="cau-hoi-directory-main" className="mx-auto max-w-5xl space-y-6 px-4 py-8">
        <nav aria-label="Breadcrumb" className="flex items-center gap-1.5 text-xs text-slate-500">
          <Link href="/" className="hover:text-blue-700 hover:underline">
            Trang chủ
          </Link>
          <span>/</span>
          <span className="font-semibold text-slate-800">Ngân hàng câu hỏi</span>
        </nav>

        <section className="rounded-3xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
          <div className="flex flex-col justify-between gap-4 md:flex-row md:items-end">
            <div className="max-w-2xl space-y-2">
              <p className="text-xs font-extrabold uppercase tracking-wider text-indigo-700">
                Chuẩn cấu trúc THPTQG 2025+ · KaTeX sắc nét
              </p>
              <h1 className="text-2xl font-extrabold tracking-tight text-slate-900 sm:text-3xl">
                Ngân hàng câu hỏi công khai
              </h1>
              <p className="text-sm leading-relaxed text-slate-600">
                Chọn từng câu hỏi để xem đề bài đầy đủ công thức toán học và chuyển nhanh vào phòng
                thi tương tác hoặc chuyên đề lý thuyết tương ứng.
              </p>
            </div>
            <div className="text-xs font-semibold text-slate-500">
              Đang hiển thị{" "}
              <span data-testid="cau-hoi-count" className="font-extrabold text-slate-900">
                {filtered.length}
              </span>{" "}
              câu hỏi đã xuất bản
            </div>
          </div>

          <div className="mt-5 space-y-3 border-t border-slate-100 pt-4">
            <div className="flex flex-wrap items-center gap-2" aria-label="Lọc theo dạng câu hỏi">
              <span className="text-xs font-bold text-slate-500">Dạng câu:</span>
              <Link
                href={buildFilterHref("", activeDifficulty)}
                className={`rounded-full px-3 py-1 text-xs font-bold transition ${
                  !activeType
                    ? "bg-indigo-700 text-white"
                    : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                }`}
              >
                Tất cả
              </Link>
              {(["SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC", "GROUP_STEM"] as const).map(
                (typeCode) => (
                  <Link
                    key={typeCode}
                    href={buildFilterHref(typeCode, activeDifficulty)}
                    className={`rounded-full px-3 py-1 text-xs font-bold transition ${
                      activeType === typeCode
                        ? "bg-indigo-700 text-white"
                        : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                    }`}
                  >
                    {ITEM_TYPE_LABELS[typeCode]}
                  </Link>
                ),
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2" aria-label="Lọc theo mức độ nhận thức">
              <span className="text-xs font-bold text-slate-500">Mức độ:</span>
              <Link
                href={buildFilterHref(activeType, "")}
                className={`rounded-full px-3 py-1 text-xs font-bold transition ${
                  !activeDifficulty
                    ? "bg-blue-700 text-white"
                    : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                }`}
              >
                Mọi mức độ
              </Link>
              {(["NB", "TH", "VD", "VDC"] as const).map((diff) => (
                <Link
                  key={diff}
                  href={buildFilterHref(activeType, diff)}
                  className={`rounded-full px-3 py-1 text-xs font-bold transition ${
                    activeDifficulty === diff
                      ? "bg-blue-700 text-white"
                      : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                  }`}
                >
                  {DIFFICULTY_LABELS[diff]} ({diff})
                </Link>
              ))}
            </div>
          </div>
        </section>

        {filtered.length === 0 ? (
          <section
            data-testid="cau-hoi-directory-empty"
            className="rounded-3xl border border-slate-200 bg-white p-8 text-center shadow-xs"
          >
            <p className="text-base font-bold text-slate-900">
              Không có câu hỏi nào khớp với bộ lọc hiện tại.
            </p>
            <Link
              href="/cau-hoi"
              className="mt-4 inline-flex rounded-xl bg-indigo-700 px-4 py-2 text-sm font-bold text-white hover:bg-indigo-800"
            >
              Xóa bộ lọc
            </Link>
          </section>
        ) : (
          <section aria-label="Danh sách câu hỏi công khai" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {filtered.map((q) => (
              <article
                key={q.id}
                data-testid={`cau-hoi-card-${q.id}`}
                className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-4 shadow-xs transition hover:border-indigo-300 hover:shadow-sm"
              >
                <div className="space-y-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="rounded-full bg-indigo-50 px-2.5 py-0.5 text-[11px] font-bold text-indigo-800">
                      {ITEM_TYPE_LABELS[q.item_type] ?? q.item_type}
                    </span>
                    <span className="rounded-full bg-blue-50 px-2.5 py-0.5 text-[11px] font-bold text-blue-800">
                      {DIFFICULTY_LABELS[q.difficulty_level] ?? q.difficulty_level}
                    </span>
                  </div>
                  <h2 className="font-mono text-sm font-extrabold text-slate-900">
                    <Link
                      href={`/cau-hoi/${encodeURIComponent(q.id)}`}
                      className="hover:text-indigo-700 hover:underline"
                    >
                      Câu hỏi {q.stable_code}
                    </Link>
                  </h2>
                </div>
                <div className="mt-4 flex items-center justify-end border-t border-slate-100 pt-2.5 text-xs">
                  <Link
                    href={`/cau-hoi/${encodeURIComponent(q.id)}`}
                    className="font-bold text-indigo-700 hover:underline"
                  >
                    Xem đề bài →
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
                Cần ôn lại lý thuyết &amp; công thức trước khi làm bài?
              </h2>
              <p className="mt-1 text-xs text-slate-600">
                Mở Kho học liệu 4 cấp để học từng chuyên đề kèm ví dụ minh họa và gia sư AI.
              </p>
            </div>
            <Link
              href="/hoc-lieu"
              className="inline-flex shrink-0 items-center rounded-xl bg-blue-700 px-4 py-2.5 text-sm font-bold text-white hover:bg-blue-800"
            >
              Khám phá kho học liệu →
            </Link>
          </div>
        </section>
      </main>
    </div>
  );
}
