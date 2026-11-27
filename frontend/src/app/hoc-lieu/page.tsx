import type { Metadata } from "next";
import Link from "next/link";
import React from "react";
import { PublicSiteHeader } from "@/components/public/PublicSiteHeader";
import { BOOK_SERIES, bookSeriesOfCode, cleanLessonTitle, lessonHref, type BookSeriesKey } from "@/lib/public-seo-links";
import {
  breadcrumbJsonLd,
  fetchCurriculumVersions,
  fetchFreeLessons,
  jsonLdScript,
  PublicBackendUnavailableError,
  type PublicCurriculumVersion,
  resolveSiteUrl,
  subjectHref,
  subjectLabelOf,
} from "@/lib/public-seo";

export interface StudyDirectoryPageProps {
  searchParams?: Promise<{ type?: string; q?: string; bo?: string }>;
}

const CONTENT_TYPE_LABELS: Readonly<Record<string, string>> = {
  LESSON: "Bài giảng lý thuyết",
  DOCUMENT: "Tài liệu PDF",
  EXAM_SET: "Bộ đề luyện thi",
  WORKSHEET: "Phiếu bài tập",
};
const LESSON_LIST_LIMIT = 60;

export async function generateMetadata({ searchParams }: StudyDirectoryPageProps): Promise<Metadata> {
  const resolved = (await searchParams) ?? {};
  const title = "Kho học liệu miễn phí chuẩn SGK theo từng môn, lớp và bộ sách | H2Edu";
  const description =
    "Lý thuyết tóm tắt, hộp công thức, phương pháp giải và ví dụ mẫu theo SGK Kết nối tri thức, Chân trời sáng tạo, Cánh diều — miễn phí trên H2Edu.";
  const filtered = Boolean(resolved.type || resolved.q || (resolved.bo && resolved.bo !== "kntt"));
  return {
    title,
    description,
    alternates: { canonical: "/hoc-lieu" },
    ...(filtered ? { robots: { index: false, follow: true } } : {}),
    openGraph: { title, description, type: "website", locale: "vi_VN", siteName: "H2Edu" },
  };
}

function gradeGroups(versions: readonly PublicCurriculumVersion[]): [string, PublicCurriculumVersion[]][] {
  const groups = new Map<string, PublicCurriculumVersion[]>();
  for (const v of versions) {
    const grade = String(v.grade_level ?? "");
    const list = groups.get(grade) ?? [];
    list.push(v);
    groups.set(grade, list);
  }
  return [...groups.entries()]
    .sort(([a], [b]) => Number(b) - Number(a)) // lớp 12 first: the exam years
    .map(([g, list]) => [g, list.sort((x, y) => subjectLabelOf(x).subject.localeCompare(subjectLabelOf(y).subject, "vi"))]);
}

export default async function StudyLibraryDirectoryPage({ searchParams }: StudyDirectoryPageProps) {
  const resolved = (await searchParams) ?? {};
  const activeType = (resolved.type ?? "").trim().toUpperCase();
  const query = (resolved.q ?? "").trim().slice(0, 100);
  const series: BookSeriesKey = BOOK_SERIES.some((b) => b.key === resolved.bo) ? (resolved.bo as BookSeriesKey) : "kntt";

  const [versionsRead, lessonsRead] = await Promise.all([fetchCurriculumVersions(), fetchFreeLessons()]);
  if (lessonsRead.status !== "ok") throw new PublicBackendUnavailableError("/hoc-lieu");
  const versions = versionsRead.status === "ok" ? versionsRead.data : [];
  const seriesVersions = versions.filter((v) => bookSeriesOfCode(v.code) === series);
  const seriesAvailable = new Set(versions.map((v) => bookSeriesOfCode(v.code)));

  const allItems = lessonsRead.data;
  const availableTypes = Array.from(new Set(allItems.map((i) => i.content_type).filter(Boolean))).sort();
  const queryLower = query.toLowerCase();
  const filteredItems = allItems.filter((item) => {
    if (activeType && item.content_type.toUpperCase() !== activeType) return false;
    if (queryLower && !`${item.title} ${item.slug}`.toLowerCase().includes(queryLower)) return false;
    return true;
  });
  const shown = filteredItems.slice(0, LESSON_LIST_LIMIT);

  const siteUrl = resolveSiteUrl();
  const jsonLd = {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "CollectionPage",
        name: "Kho học liệu miễn phí | H2Edu",
        url: `${siteUrl}/hoc-lieu`,
        inLanguage: "vi",
        mainEntity: {
          "@type": "ItemList",
          numberOfItems: filteredItems.length,
          itemListElement: shown.slice(0, 50).map((item, idx) => ({
            "@type": "ListItem",
            position: idx + 1,
            name: cleanLessonTitle(item.title),
            url: `${siteUrl}${lessonHref(item.slug)}`,
          })),
        },
      },
      breadcrumbJsonLd(siteUrl, [
        { name: "Trang chủ", path: "/" },
        { name: "Kho học liệu", path: "/hoc-lieu" },
      ]),
    ],
  };
  const chip = (active: boolean) =>
    `rounded-full px-3 py-1 text-xs font-bold transition ${
      active ? "bg-blue-700 text-white" : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
    }`;
  const hrefWith = (params: { type?: string; bo?: string }) => {
    const qs = new URLSearchParams();
    const bo = params.bo ?? series;
    const type = params.type ?? activeType;
    if (bo !== "kntt") qs.set("bo", bo);
    if (type) qs.set("type", type);
    if (query) qs.set("q", query);
    const s = qs.toString();
    return s ? `/hoc-lieu?${s}` : "/hoc-lieu";
  };

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <script type="application/ld+json" dangerouslySetInnerHTML={jsonLdScript(jsonLd)} />
      <PublicSiteHeader active="hoc-lieu" />
      <main data-testid="hoc-lieu-directory-main" className="mx-auto max-w-5xl space-y-6 px-4 py-8">
        <nav aria-label="Breadcrumb" className="flex items-center gap-1.5 text-xs text-slate-500 dark:text-slate-400">
          <Link href="/" className="hover:text-blue-600 hover:underline">
            Trang chủ
          </Link>
          <span>/</span>
          <span className="font-semibold text-slate-800 dark:text-slate-200">Kho học liệu</span>
        </nav>

        <section className="bento-card rounded-3xl p-6 sm:p-8">
          <h1 className="text-2xl font-extrabold tracking-tight text-slate-900 sm:text-3xl dark:text-white">
            Kho học liệu miễn phí chuẩn SGK
          </h1>
          <p className="mt-2 max-w-2xl text-sm text-slate-600 dark:text-slate-300">
            Chọn bộ sách và môn học để học theo đúng mục lục SGK: tóm tắt lý thuyết, hộp công thức, các bước giải và ví dụ
            mẫu có lời giải.
          </p>
          <div className="mt-5 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-4 dark:border-slate-800" aria-label="Chọn bộ sách" data-testid="hoc-lieu-series">
            <span className="text-xs font-bold text-slate-500">Bộ sách:</span>
            {BOOK_SERIES.map((b) =>
              seriesAvailable.has(b.key) ? (
                <Link key={b.key} href={hrefWith({ bo: b.key })} className={chip(series === b.key)} aria-current={series === b.key ? "page" : undefined}>
                  {b.name}
                </Link>
              ) : (
                <span
                  key={b.key}
                  data-testid={`hoc-lieu-series-pending-${b.key}`}
                  title="Mục lục bộ sách này đang được biên tập viên đối chiếu"
                  className="rounded-full border border-dashed border-slate-200 px-3 py-1 text-xs font-semibold text-slate-400"
                >
                  {b.name} · đang biên tập
                </span>
              ),
            )}
          </div>
        </section>

        <section aria-label="Môn học theo lớp" data-testid="hoc-lieu-subjects" className="space-y-4">
          {gradeGroups(seriesVersions).map(([grade, list]) => (
            <div key={grade} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-xs">
              <h2 className="text-sm font-extrabold text-slate-900">Lớp {grade}</h2>
              <div className="mt-2 flex flex-wrap gap-2">
                {list.map((v) => (
                  <Link key={v.id} href={subjectHref(v)} className="rounded-xl border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:border-blue-300 hover:text-blue-700">
                    {subjectLabelOf(v).subject}
                  </Link>
                ))}
              </div>
            </div>
          ))}
        </section>

        <section aria-label="Bài học miễn phí" className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-lg font-extrabold">Bài học mới nhất</h2>
            <div className="flex flex-wrap items-center gap-2" aria-label="Lọc theo loại tài liệu">
              <Link href={hrefWith({ type: "" })} className={chip(!activeType)}>
                Tất cả
              </Link>
              {availableTypes.map((t) => (
                <Link key={t} href={hrefWith({ type: t })} className={chip(activeType === t)}>
                  {CONTENT_TYPE_LABELS[t] ?? t}
                </Link>
              ))}
            </div>
          </div>
          {shown.length === 0 ? (
            <p data-testid="hoc-lieu-directory-empty" className="rounded-2xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
              Không có học liệu khớp bộ lọc.
            </p>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {shown.map((item) => (
                <article
                  key={item.id}
                  data-testid={`hoc-lieu-card-${item.slug}`}
                  className="bento-card flex flex-col justify-between rounded-2xl p-4 transition hover:border-blue-400 hover:shadow-sm"
                >
                  <div>
                    <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-[11px] font-bold text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300">
                      {CONTENT_TYPE_LABELS[item.content_type] ?? item.content_type} · Miễn phí
                    </span>
                    <h3 className="mt-2.5 text-sm font-extrabold leading-snug text-slate-900 dark:text-white">
                      <Link href={lessonHref(item.slug)} className="hover:text-blue-600 hover:underline">
                        {cleanLessonTitle(item.title)}
                      </Link>
                    </h3>
                  </div>
                  <div className="mt-4 flex items-center justify-between border-t border-slate-100 pt-2.5 text-xs dark:border-slate-800">
                    <span className="font-mono text-[10px] text-slate-400">SGK CHUẨN</span>
                    <Link href={lessonHref(item.slug)} className="font-bold text-blue-600 hover:underline dark:text-blue-400">
                      Xem lý thuyết →
                    </Link>
                  </div>
                </article>
              ))}
            </div>
          )}
          {filteredItems.length > shown.length && (
            <p className="text-xs text-slate-500">
              Đang hiện {shown.length}/{filteredItems.length} bài. Chọn môn ở trên để xem đủ mục lục, hoặc{" "}
              <Link href="/tim-kiem" className="font-bold text-blue-700">
                tìm kiếm
              </Link>
              .
            </p>
          )}
        </section>
      </main>
    </div>
  );
}
