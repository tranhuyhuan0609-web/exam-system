import type { Metadata } from "next";
import Link from "next/link";
import React, { cache } from "react";
import { PublicSiteHeader } from "@/components/public/PublicSiteHeader";
import { SiteFooter } from "@/components/site/SiteFooter";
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
  subjectHref,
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

const PART_PILLS = [
  { type: "SINGLE_CHOICE", label: "Phần I · Trắc nghiệm", tone: "bg-blue-50 text-blue-700 dark:bg-blue-500/10 dark:text-blue-300" },
  { type: "CLUSTER_TRUE_FALSE", label: "Phần II · Đúng/Sai", tone: "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300" },
  { type: "SHORT_NUMERIC", label: "Phần III · Trả lời ngắn", tone: "bg-amber-50 text-amber-700 dark:bg-amber-400/10 dark:text-amber-300" },
] as const;

const DIFFICULTY_DOT: Readonly<Record<string, string>> = {
  NB: "bg-emerald-500",
  TH: "bg-blue-500",
  VD: "bg-amber-500",
  VDC: "bg-rose-500",
};

const DIFFICULTY_CHIP: Readonly<Record<string, string>> = {
  NB: "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300",
  TH: "bg-blue-50 text-blue-700 dark:bg-blue-500/10 dark:text-blue-300",
  VD: "bg-amber-50 text-amber-700 dark:bg-amber-400/10 dark:text-amber-300",
  VDC: "bg-rose-50 text-rose-700 dark:bg-rose-500/10 dark:text-rose-300",
};

/** One link per published book (Toán 12, Vật lí 11, ...), highest grade first. */
function subjectLinks(versions: readonly PublicCurriculumVersion[]): { href: string; label: string }[] {
  const seen = new Map<string, { href: string; label: string; grade: number }>();
  for (const v of versions) {
    const href = subjectHref(v);
    if (!seen.has(href)) seen.set(href, { href, label: subjectLabelOf(v).short, grade: Number(v.grade_level) || 0 });
  }
  return [...seen.values()]
    .sort((a, b) => b.grade - a.grade || a.label.localeCompare(b.label, "vi"))
    .map(({ href, label }) => ({ href, label }));
}

function topicLabel(versions: readonly PublicCurriculumVersion[], q: PublishedQuestionEntry): string | null {
  const found = curriculumNodeTitle(versions, q.curriculum_node_id);
  return found ? `${subjectLabelOf(found.version).short} · ${found.node.title}` : null;
}

export async function generateMetadata({ searchParams }: PublicQuestionDirectoryPageProps): Promise<Metadata> {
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
            url: `${siteUrl}${questionHref(q.id, q.stem_excerpt)}`,
          })),
        },
      },
      breadcrumbJsonLd(siteUrl, [
        { name: "Trang chủ", path: "/" },
        { name: "Ngân hàng câu hỏi", path: "/cau-hoi" },
      ]),
    ],
  };

  const subjects = subjectLinks(versions);
  const activeFilters = [
    query.type ? { label: ITEM_TYPE_LABELS[query.type] ?? query.type, href: directoryHref({ difficulty: query.difficulty }) } : null,
    query.difficulty
      ? { label: DIFFICULTY_LABELS[query.difficulty] ?? query.difficulty, href: directoryHref({ type: query.type }) }
      : null,
  ].filter((f): f is { label: string; href: string } => f !== null);

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)]">
      <script type="application/ld+json" dangerouslySetInnerHTML={jsonLdScript(jsonLd)} />

      <PublicSiteHeader active="cau-hoi" />

      <main data-testid="cau-hoi-directory-main" className="container-x space-y-6 py-6 sm:py-8">
        <nav aria-label="Breadcrumb" className="muted flex items-center gap-1.5 text-xs">
          <Link href="/" className="hover:text-blue-600 hover:underline">
            Trang chủ
          </Link>
          <span aria-hidden>›</span>
          <span className="font-semibold text-slate-800 dark:text-slate-100">Ngân hàng câu hỏi</span>
        </nav>

        <section className="card relative overflow-hidden p-6 sm:p-8">
          <div className="grid-dots pointer-events-none absolute inset-0 opacity-40" aria-hidden />
          <div className="relative flex flex-col justify-between gap-5 md:flex-row md:items-end">
            <div className="max-w-2xl space-y-2">
              <p className="text-xs font-extrabold uppercase tracking-[0.14em] text-blue-600 dark:text-blue-400">
                Chuẩn cấu trúc THPTQG 2025+
              </p>
              <h1 className="h-page">Ngân hàng câu hỏi có lời giải</h1>
              <p className="muted text-sm leading-relaxed">
                Câu hỏi đã kiểm chứng đáp án, trình bày công thức rõ ràng. Mở từng câu để xem đáp án, hướng dẫn giải và
                bài lý thuyết tương ứng.
              </p>
              <div className="flex flex-wrap gap-2 pt-1">
                {PART_PILLS.map((p) => (
                  <Link
                    key={p.type}
                    href={directoryHref({ type: p.type, difficulty: query.difficulty })}
                    className={`pill ${p.tone}`}
                  >
                    {p.label}
                  </Link>
                ))}
              </div>
            </div>
            <div className="flex items-center gap-3">
              <div className="rounded-2xl bg-blue-50 px-4 py-3 text-center dark:bg-blue-500/10">
                <p data-testid="cau-hoi-count" className="text-2xl font-extrabold text-blue-700 dark:text-blue-300">
                  {page.items.length}
                </p>
                <p className="muted text-[11px] font-semibold">câu ở trang này</p>
              </div>
              <Link href="/luyen-de" className="btn btn-primary">
                Luyện đề theo ý
              </Link>
            </div>
          </div>
        </section>

        <div className="grid grid-cols-1 gap-6 lg:grid-cols-[260px_minmax(0,1fr)]">
          {/* phones: the filters as two scrolling chip rows, so the questions stay near the top */}
          <div className="min-w-0 space-y-2 lg:hidden" aria-label="Bộ lọc nhanh">
            {[
              ["", ...FILTER_TYPES].map((t) => ({
                key: `t-${t || "all"}`,
                on: query.type === t,
                label: t ? ITEM_TYPE_LABELS[t] : "Mọi dạng câu",
                href: directoryHref({ type: t, difficulty: query.difficulty }),
              })),
              ["", ...FILTER_DIFFICULTIES].map((d) => ({
                key: `d-${d || "all"}`,
                on: query.difficulty === d,
                label: d ? DIFFICULTY_LABELS[d] : "Mọi mức độ",
                href: directoryHref({ type: query.type, difficulty: d }),
              })),
            ].map((row, i) => (
              <div key={i} className="no-scrollbar -mx-4 flex gap-2 overflow-x-auto px-4">
                {row.map((c) => (
                  <Link
                    key={c.key}
                    href={c.href}
                    className={`chip shrink-0 whitespace-nowrap ${
                      c.on
                        ? "bg-blue-600 text-white"
                        : "border border-slate-200 bg-white text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
                    }`}
                  >
                    {c.label}
                  </Link>
                ))}
              </div>
            ))}
          </div>

          <aside className="hidden space-y-4 lg:sticky lg:top-32 lg:block lg:self-start" aria-label="Bộ lọc câu hỏi">
            <div className="card p-3">
              <p className="px-2.5 pb-1 pt-1 text-[11px] font-extrabold uppercase tracking-wide text-slate-500">Dạng câu</p>
              <div aria-label="Lọc theo dạng câu hỏi">
                {["", ...FILTER_TYPES].map((typeCode) => (
                  <Link
                    key={typeCode || "all"}
                    href={directoryHref({ type: typeCode, difficulty: query.difficulty })}
                    aria-current={query.type === typeCode ? "true" : undefined}
                    className={`menu-item ${
                      query.type === typeCode ? "bg-blue-50 text-blue-700 dark:bg-blue-500/10 dark:text-blue-300" : ""
                    }`}
                  >
                    {typeCode ? ITEM_TYPE_LABELS[typeCode] : "Tất cả dạng câu"}
                  </Link>
                ))}
              </div>
            </div>

            <div className="card p-3">
              <p className="px-2.5 pb-1 pt-1 text-[11px] font-extrabold uppercase tracking-wide text-slate-500">Mức độ</p>
              <div aria-label="Lọc theo mức độ nhận thức">
                {["", ...FILTER_DIFFICULTIES].map((diff) => (
                  <Link
                    key={diff || "all"}
                    href={directoryHref({ type: query.type, difficulty: diff })}
                    aria-current={query.difficulty === diff ? "true" : undefined}
                    className={`menu-item justify-between ${
                      query.difficulty === diff ? "bg-blue-50 text-blue-700 dark:bg-blue-500/10 dark:text-blue-300" : ""
                    }`}
                  >
                    <span>{diff ? DIFFICULTY_LABELS[diff] : "Mọi mức độ"}</span>
                    {diff && <span className={`h-2 w-2 rounded-full ${DIFFICULTY_DOT[diff]}`} aria-hidden />}
                  </Link>
                ))}
              </div>
            </div>

            {subjects.length > 0 && (
              <div className="card p-3" data-testid="cau-hoi-subjects">
                <p className="px-2.5 pb-1 pt-1 text-[11px] font-extrabold uppercase tracking-wide text-slate-500">
                  Học theo môn
                </p>
                <div className="max-h-72 overflow-y-auto">
                  {subjects.map((s) => (
                    <Link key={s.href} href={s.href} className="menu-item">
                      {s.label}
                    </Link>
                  ))}
                </div>
              </div>
            )}
          </aside>

          <div className="space-y-4">
            {activeFilters.length > 0 && (
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <span className="muted font-semibold">Đang lọc:</span>
                {activeFilters.map((f) => (
                  <Link key={f.label} href={f.href} className="chip bg-blue-50 text-blue-700 dark:bg-blue-500/10 dark:text-blue-300">
                    {f.label} ✕
                  </Link>
                ))}
                <Link href="/cau-hoi" className="font-bold text-blue-600 hover:underline dark:text-blue-400">
                  Xóa lọc
                </Link>
              </div>
            )}

            {page.items.length === 0 ? (
              <section data-testid="cau-hoi-directory-empty" className="card p-8 text-center">
                <p className="text-base font-bold">Không có câu hỏi nào khớp với bộ lọc hiện tại.</p>
                <Link href="/cau-hoi" className="btn btn-primary mt-4">
                  Xóa bộ lọc
                </Link>
              </section>
            ) : (
              <section aria-label="Danh sách câu hỏi công khai" className="space-y-3">
                {page.items.map((q, idx) => {
                  const topic = topicLabel(versions, q);
                  const href = questionHref(q.id, q.stem_excerpt);
                  return (
                    <article key={q.id} data-testid={`cau-hoi-card-${q.id}`} className="card card-hover p-4 sm:p-5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-sm font-extrabold text-blue-700 dark:text-blue-300">Câu {idx + 1}.</span>
                        <span className="chip bg-indigo-50 text-indigo-700 dark:bg-indigo-500/10 dark:text-indigo-300">
                          {ITEM_TYPE_LABELS[q.item_type] ?? q.item_type}
                        </span>
                        <span className={`chip ${DIFFICULTY_CHIP[q.difficulty_level] ?? "bg-slate-100 text-slate-700"}`}>
                          {DIFFICULTY_LABELS[q.difficulty_level] ?? q.difficulty_level}
                        </span>
                        {topic && (
                          <span data-testid={`cau-hoi-topic-${q.id}`} className="muted text-[11px] font-semibold">
                            {topic}
                          </span>
                        )}
                      </div>
                      <h2 className="mt-3 text-[15px] font-medium leading-relaxed text-slate-900 dark:text-slate-100">
                        <Link href={href} className="hover:text-blue-700 dark:hover:text-blue-300">
                          <QuestionContent text={q.stem_excerpt || `Câu hỏi ${q.stable_code}`} kind="stem" />
                        </Link>
                      </h2>
                      <div className="mt-4 flex items-center justify-end border-t border-slate-100 pt-3 dark:border-slate-800">
                        <Link href={href} className="btn btn-soft btn-sm">
                          Xem đáp án &amp; lời giải →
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
                    className="btn btn-ghost"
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
                    className="btn btn-primary"
                  >
                    Trang sau →
                  </Link>
                )}
              </nav>
            )}
          </div>
        </div>
      </main>

      <SiteFooter />
    </div>
  );
}
