import type { Metadata } from "next";
import Link from "next/link";
import React, { cache } from "react";
import { QuestionContent } from "@/components/workspace/QuestionContent";
import {
  breadcrumbJsonLd,
  curriculumNodeTitle,
  cursorPageLinks,
  fetchCurriculumVersions,
  fetchPublishedQuestions,
  jsonLdScript,
  parseTrail,
  PublicBackendUnavailableError,
  type PublicCurriculumVersion,
  type PublishedQuestionEntry,
  questionHref,
  resolveSiteUrl,
  subjectLabelOf,
} from "@/lib/public-seo";

export interface PublicQuestionDirectoryPageProps {
  searchParams?: Promise<{ type?: string; difficulty?: string; cursor?: string; trail?: string }>;
}

const PAGE_SIZE = 30;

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

const FILTER_TYPES = ["SINGLE_CHOICE", "CLUSTER_TRUE_FALSE", "SHORT_NUMERIC", "ESSAY"] as const;
const FILTER_DIFFICULTIES = ["NB", "TH", "VD", "VDC"] as const;

interface DirectoryQuery {
  readonly type: string;
  readonly difficulty: string;
  readonly cursor: string | null;
  readonly trail: readonly string[];
}

function parseQuery(raw: Awaited<PublicQuestionDirectoryPageProps["searchParams"]> | undefined): DirectoryQuery {
  const type = (raw?.type ?? "").trim().toUpperCase();
  const difficulty = (raw?.difficulty ?? "").trim().toUpperCase();
  const cursor = (raw?.cursor ?? "").trim();
  return {
    type: (FILTER_TYPES as readonly string[]).includes(type) ? type : "",
    difficulty: (FILTER_DIFFICULTIES as readonly string[]).includes(difficulty) ? difficulty : "",
    cursor: cursor && cursor.length <= 2048 ? cursor : null,
    trail: parseTrail(raw?.trail),
  };
}

function directoryHref(query: {
  readonly type?: string;
  readonly difficulty?: string;
  readonly cursor?: string | null;
  readonly trail?: readonly string[];
}): string {
  const params = new URLSearchParams();
  if (query.type) params.set("type", query.type);
  if (query.difficulty) params.set("difficulty", query.difficulty);
  if (query.cursor) params.set("cursor", query.cursor);
  if (query.cursor && query.trail && query.trail.length > 0) params.set("trail", query.trail.join(","));
  const qs = params.toString();
  return qs ? `/cau-hoi?${qs}` : "/cau-hoi";
}

/** One page of questions (404 is not a thing here: a failed read is a 5xx) and the SGK tree for the topic labels. */
const loadDirectory = cache(async (type: string, difficulty: string, cursor: string | null) => {
  const [page, versions] = await Promise.all([
    fetchPublishedQuestions({ limit: PAGE_SIZE, cursor, itemType: type || null, difficulty: difficulty || null }),
    fetchCurriculumVersions(),
  ]);
  if (page.status !== "ok") {
    // a cursor that is no longer valid (422) sends the reader back to the first page rather than an error
    if (cursor && page.status === "error" && page.httpStatus === 422) return null;
    throw new PublicBackendUnavailableError("/cau-hoi", page.status === "error" ? page.httpStatus : 404);
  }
  return { page: page.data, versions: versions.status === "ok" ? versions.data : [] };
});

function topicLabel(versions: readonly PublicCurriculumVersion[], q: PublishedQuestionEntry): string | null {
  const found = curriculumNodeTitle(versions, q.curriculum_node_id);
  return found ? `${subjectLabelOf(found.version).short} · ${found.node.title}` : null;
}

export async function generateMetadata({ searchParams }: PublicQuestionDirectoryPageProps = {}): Promise<Metadata> {
  const query = parseQuery(await searchParams);
  const title = "Ngân hàng câu hỏi luyện thi THPTQG chuẩn hóa | H2Edu";
  const description =
    "Tra cứu và luyện tập câu hỏi trắc nghiệm 3 phần chuẩn cấu trúc Bộ GD&ĐT 2025+ (Phần I trắc nghiệm, Phần II Đúng/Sai 4 ý, Phần III trả lời ngắn) kèm đáp án và hướng dẫn giải trên H2Edu.";
  const isFirstUnfilteredPage = !query.cursor && !query.type && !query.difficulty;
  return {
    title,
    description,
    alternates: { canonical: "/cau-hoi" },
    // a cursor or filter page is a way through the bank, not a page of its own: followed, not indexed
    ...(isFirstUnfilteredPage ? {} : { robots: { index: false, follow: true } }),
    openGraph: { title, description, type: "website", locale: "vi_VN", siteName: "H2Edu" },
  };
}

export default async function PublicQuestionDirectoryPage({ searchParams }: PublicQuestionDirectoryPageProps) {
  const query = parseQuery(await searchParams);
  // an expired or foreign cursor (422) falls back to the first page instead of an error page
  const atCursor = query.cursor ? await loadDirectory(query.type, query.difficulty, query.cursor) : null;
  const usedCursor = atCursor ? query.cursor : null;
  const loaded = atCursor ?? (await loadDirectory(query.type, query.difficulty, null));
  if (!loaded) throw new PublicBackendUnavailableError("/cau-hoi");
  const { page, versions } = loaded;
  const links = cursorPageLinks(usedCursor, usedCursor ? query.trail : [], page.has_more ? page.next_cursor : null);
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
          numberOfItems: page.items.length,
          itemListElement: page.items.map((q, idx) => ({
            "@type": "ListItem",
            position: idx + 1,
            name: q.stem_excerpt || `Câu hỏi ${q.stable_code}`,
            url: `${siteUrl}${questionHref(q.id)}`,
          })),
        },
      },
      breadcrumbJsonLd(siteUrl, [
        { name: "Trang chủ", path: "/" },
        { name: "Ngân hàng câu hỏi", path: "/cau-hoi" },
      ]),
    ],
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <script type="application/ld+json" dangerouslySetInnerHTML={jsonLdScript(jsonLd)} />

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
              Kho học liệu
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
                Mở từng câu để xem đề đầy đủ công thức toán học, đáp án và hướng dẫn giải, rồi học tiếp bài lý thuyết
                tương ứng.
              </p>
            </div>
            <div className="text-xs font-semibold text-slate-500">
              Trang này có{" "}
              <span data-testid="cau-hoi-count" className="font-extrabold text-slate-900">
                {page.items.length}
              </span>{" "}
              câu hỏi
            </div>
          </div>

          <div className="mt-5 space-y-3 border-t border-slate-100 pt-4">
            <div className="flex flex-wrap items-center gap-2" aria-label="Lọc theo dạng câu hỏi">
              <span className="text-xs font-bold text-slate-500">Dạng câu:</span>
              {["", ...FILTER_TYPES].map((typeCode) => (
                <Link
                  key={typeCode || "all"}
                  href={directoryHref({ type: typeCode, difficulty: query.difficulty })}
                  className={`rounded-full px-3 py-1 text-xs font-bold transition ${
                    query.type === typeCode
                      ? "bg-indigo-700 text-white"
                      : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                  }`}
                >
                  {typeCode ? ITEM_TYPE_LABELS[typeCode] : "Tất cả"}
                </Link>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-2" aria-label="Lọc theo mức độ nhận thức">
              <span className="text-xs font-bold text-slate-500">Mức độ:</span>
              {["", ...FILTER_DIFFICULTIES].map((diff) => (
                <Link
                  key={diff || "all"}
                  href={directoryHref({ type: query.type, difficulty: diff })}
                  className={`rounded-full px-3 py-1 text-xs font-bold transition ${
                    query.difficulty === diff
                      ? "bg-blue-700 text-white"
                      : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                  }`}
                >
                  {diff ? `${DIFFICULTY_LABELS[diff]} (${diff})` : "Mọi mức độ"}
                </Link>
              ))}
            </div>
          </div>
        </section>

        {page.items.length === 0 ? (
          <section
            data-testid="cau-hoi-directory-empty"
            className="rounded-3xl border border-slate-200 bg-white p-8 text-center shadow-xs"
          >
            <p className="text-base font-bold text-slate-900">Không có câu hỏi nào khớp với bộ lọc hiện tại.</p>
            <Link
              href="/cau-hoi"
              className="mt-4 inline-flex rounded-xl bg-indigo-700 px-4 py-2 text-sm font-bold text-white hover:bg-indigo-800"
            >
              Xóa bộ lọc
            </Link>
          </section>
        ) : (
          <section aria-label="Danh sách câu hỏi công khai" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {page.items.map((q) => {
              const topic = topicLabel(versions, q);
              return (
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
                    {topic && (
                      <p data-testid={`cau-hoi-topic-${q.id}`} className="text-[11px] font-semibold text-slate-500">
                        {topic}
                      </p>
                    )}
                    <h2 className="text-sm font-semibold leading-relaxed text-slate-900">
                      <Link href={questionHref(q.id)} className="hover:text-indigo-700">
                        <QuestionContent text={q.stem_excerpt || `Câu hỏi ${q.stable_code}`} kind="stem" />
                      </Link>
                    </h2>
                  </div>
                  <div className="mt-4 flex items-center justify-between border-t border-slate-100 pt-2.5 text-xs">
                    <span className="font-mono text-[10px] text-slate-400">{q.stable_code}</span>
                    <Link href={questionHref(q.id)} className="font-bold text-indigo-700 hover:underline">
                      Xem đề &amp; lời giải →
                    </Link>
                  </div>
                </article>
              );
            })}
          </section>
        )}

        {(links.previous || links.next) && (
          <nav aria-label="Phân trang" data-testid="cau-hoi-pagination" className="flex justify-between gap-3 text-sm">
            {links.previous ? (
              <Link
                rel="prev"
                data-testid="cau-hoi-page-previous"
                href={directoryHref({ type: query.type, difficulty: query.difficulty, ...links.previous })}
                className="rounded-xl border border-slate-300 bg-white px-4 py-2 font-bold text-slate-800 hover:bg-slate-50"
              >
                ← Trang trước
              </Link>
            ) : (
              <span />
            )}
            {links.next && (
              <Link
                rel="next"
                data-testid="cau-hoi-page-next"
                href={directoryHref({ type: query.type, difficulty: query.difficulty, ...links.next })}
                className="rounded-xl bg-indigo-700 px-4 py-2 font-bold text-white hover:bg-indigo-800"
              >
                Trang sau →
              </Link>
            )}
          </nav>
        )}
      </main>
    </div>
  );
}
